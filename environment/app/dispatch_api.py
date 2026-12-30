"""Dispatch API surface and service entry point.

V1 ICE manifests use a stable wire format that depot clients parse
byte for byte. V2 carries the electric manifest alongside operational
endpoints for health, metrics, manifest history and the platform
snapshot. The HTTP server in http_service receives a callback from
this module, and that callback resolves handle_request at call time.
Live PostgreSQL and Redis work runs through live_infra when the
environment configures those services.
"""

import hashlib
import heapq
import json
import os
import sys

from app import (
    cache_store, charger_scheduler, config, energy_model,
    errors, ev_router, fleet_registry, geo,
    graph_index, health, http_service, live_infra,
    manifest_store, metrics, persistence, reservation_policy,
    route_report, seed_roadgraph, tariff, telemetry,
    time_windows, validation,
)
from app.cache_store import TtlCache
from app.charger_scheduler import BayConflict, BayStore
from app.config import load_settings
from app.energy_model import SocFloorBreach, estimate_energy
from app.ev_router import NoFeasibleRoute, plan_ev_route
from app.health import service_health
from app.manifest_store import ManifestStore
from app.metrics import MetricsRegistry
from app.seed_roadgraph import build_graph
from app.telemetry import TelemetryBuffer

live_module = live_infra

FUEL_LITRES_PER_KM = 0.082

SETTINGS = load_settings({})
METRICS = MetricsRegistry()
TELEMETRY = TelemetryBuffer()
MANIFESTS = ManifestStore()
GRAPH_CACHE = TtlCache(max_entries=64, default_ttl_seconds=600.0)


def _shortest_time_path(graph, origin, destination):
    adj = {}
    for edge in graph["edges"]:
        adj.setdefault(edge["from"], []).append(edge)
    best = {origin: 0.0}
    prev = {}
    heap = [(0.0, origin)]
    while heap:
        minutes, node = heapq.heappop(heap)
        if minutes > best.get(node, float("inf")):
            continue
        if node == destination:
            break
        for edge in sorted(adj.get(node, []), key=lambda e: e["to"]):
            nxt = minutes + edge["distance_km"] / edge["speed_kmh"] * 60.0
            if nxt < best.get(edge["to"], float("inf")):
                best[edge["to"]] = nxt
                prev[edge["to"]] = (node, edge)
                heapq.heappush(heap, (nxt, edge["to"]))
    if destination not in best:
        raise NoFeasibleRoute("no path to destination")
    path = [destination]
    distance = 0.0
    while path[-1] != origin:
        node, edge = prev[path[-1]]
        distance += edge["distance_km"]
        path.append(node)
    path.reverse()
    return path, round(distance, 3), round(best[destination], 3)


def v1_dispatch(graph, origin, destination, parcel_mass_kg=0.0):
    """ICE manifest in the stable V1 wire format."""
    route, distance, eta = _shortest_time_path(graph, origin, destination)
    digest = hashlib.sha256(
        ("%s|%s|%s" % (origin, destination, parcel_mass_kg)).encode("utf-8")
    ).hexdigest()[:12]
    return {
        "manifest_id": "ICE-" + digest,
        "api_version": "v1",
        "vehicle_type": "ICE",
        "origin": origin,
        "destination": destination,
        "route": route,
        "distance_km": distance,
        "eta_minutes": eta,
        "fuel_litres": round(distance * FUEL_LITRES_PER_KM, 3),
        "parcel_mass_kg": parcel_mass_kg,
    }


def canonical_json(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def handle_request(method, path, payload, graph, store):
    """Framework-free request handler returning (status, body)."""
    payload = payload or {}
    METRICS.increment("fleet_requests_total", labels={"path": path, "method": method})
    TELEMETRY.record("request", 1, {"path": path, "method": method})
    try:
        if method == "GET" and path == "/health":
            body = service_health(graph, store, SETTINGS, GRAPH_CACHE, METRICS)
            live = live_infra.health_status()
            body.update(live)
            body["ok"] = bool(live["ok"] and body["status"] == "healthy")
            return (200 if body["ok"] else 503), body
        if method == "GET" and path == "/api/v2/platform":
            return 200, platform_snapshot(graph, store)
        if method == "GET" and path == "/metrics":
            return 200, METRICS.snapshot()
        if method == "GET" and path == "/api/v1/manifests":
            return 200, MANIFESTS.search(
                api_version=payload.get("api_version"),
                vehicle_type=payload.get("vehicle_type"),
                status=payload.get("status"))
        if method == "POST" and path == "/api/v1/dispatch":
            body = v1_dispatch(graph, payload["origin"], payload["destination"],
                               payload.get("parcel_mass_kg", 0.0))
            MANIFESTS.record(body)
            live_infra.persist_manifest(body, graph)
            return 200, body
        if method == "POST" and path == "/api/v1/energy/estimate":
            body = estimate_energy(
                payload["distance_km"], payload.get("grade_pct", 0.0),
                payload.get("parcel_mass_kg", 0.0), payload["battery_kwh"],
                payload["start_soc_pct"])
            return 200, body
        if method == "POST" and path == "/api/v2/routes/ev":
            body = plan_ev_route(
                graph, payload["origin"], payload["destination"],
                payload["battery_kwh"], payload["start_soc_pct"],
                payload.get("parcel_mass_kg", 0.0))
            return 200, body
        if method == "POST" and path == "/api/v2/chargers/reserve":
            body = store.reserve(payload["bay_id"], payload["vehicle_id"],
                                 payload["arrive_ts"], payload["depart_ts"])
            live_module.persist_reservation(body, graph)
            return 201, body
        if method == "POST" and path == "/api/v2/dispatch":
            return 501, {"error": "ev_dispatch_not_implemented"}
        return 404, {"error": "not_found", "path": path}
    except SocFloorBreach as exc:
        return 422, {"error": "soc_floor_breach", "detail": str(exc)}
    except NoFeasibleRoute as exc:
        return 422, {"error": "no_feasible_route", "detail": str(exc)}
    except BayConflict as exc:
        return 409, {"error": "bay_conflict", "detail": str(exc)}
    except KeyError as exc:
        return 422, {"error": "missing_field", "detail": str(exc)}
    except ValueError as exc:
        return 422, {"error": "invalid_request", "detail": str(exc)}


def service_snapshot(graph, store):
    """Operational snapshot joining health, metrics and manifest history."""
    return {
        "health": service_health(graph, store, SETTINGS, GRAPH_CACHE, METRICS),
        "live": live_infra.health_status(),
        "metrics": METRICS.snapshot(),
        "telemetry": TELEMETRY.summary(),
        "manifests": MANIFESTS.summary(),
        "settings": SETTINGS.redacted(),
    }


def platform_snapshot(graph, store):
    """Exercise every platform module in one operational snapshot.

    The snapshot joins the registry, graph index, tariff, booking
    policy, route reporting, cache, persistence mapping, validation,
    error mapping, time windows, geography and live service flags so
    operators can see the whole service state from one endpoint.
    """
    index = graph_index.GraphIndex(graph)
    origin_id = sorted(graph["nodes"])[0]
    destination_id = sorted(graph["nodes"])[-1]
    origin = graph["nodes"][origin_id]
    destination = graph["nodes"][destination_id]
    registry = fleet_registry.FleetRegistry()
    registry.register("EV-PLATFORM-1", "EV", "DEPOT-CENTRAL",
                      battery_kwh=60.0, payload_capacity_kg=900.0)
    registry.register("ICE-PLATFORM-1", "ICE", "DEPOT-CENTRAL",
                      payload_capacity_kg=700.0)
    sample_plan = {
        "route": [origin_id],
        "charging_stops": [],
        "distance_km": 0.0,
        "drive_minutes": 0.0,
        "charge_minutes": 0.0,
        "total_minutes": 0.0,
        "energy_kwh": 0.0,
        "arrival_soc_pct": 80.0,
    }
    cache = cache_store.cache_from_env({})
    try:
        cache.setex("fleet:platform:probe", 60, "ready")
        cache_value = cache.get("fleet:platform:probe")
        cache.sadd("fleet:platform:bays", *index.charger_ids()[:2])
        cache_members = sorted(cache.smembers("fleet:platform:bays"))
        cache.delete("fleet:platform:probe")
    finally:
        cache.close()
    window = time_windows.make_window(
        "2027-01-01T08:00:00Z", "2027-01-01T09:00:00Z")
    reservations = store.list_reservations()
    bays = [
        {"bay_id": "BAY-%s" % node_id, "node_id": node_id,
         "power_kw": graph["nodes"][node_id]["charger_kw"]}
        for node_id in index.charger_ids()
    ]
    return {
        "version": "3.0.0",
        "settings": config.load_settings({}).redacted(),
        "graph": seed_roadgraph.graph_summary(graph),
        "graph_sha256": seed_roadgraph.graph_sha256(graph),
        "graph_index": index.summary(),
        "graph_problems": index.integrity_problems(),
        "nearest_chargers": [
            row["node_id"] for row in index.nearest_chargers(origin_id, limit=3)],
        "hop_distance": index.hop_distance(origin_id, destination_id),
        "geo": {
            "distance_km": round(geo.distance_km(origin, destination), 3),
            "bearing_degrees": round(
                geo.bearing_degrees(origin, destination), 3),
            "centroid": geo.centroid(graph["nodes"].values()),
            "bounding_box": geo.bounding_box(graph["nodes"].values()),
            "grid_cell": geo.grid_cell(origin),
        },
        "fleet": registry.summary(),
        "fleet_pick": registry.pick_for_manifest(120.0),
        "energy": {
            "charge_energy_kwh": energy_model.charge_energy_kwh(20.0, 80.0, 60.0),
            "charge_minutes": energy_model.charge_duration_minutes(
                20.0, 80.0, 60.0, 120),
            "usable_kwh": energy_model.usable_energy_kwh(60.0, 80.0),
        },
        "router": {
            "chargers": ev_router.charger_nodes(graph),
            "connected": ev_router.route_is_connected(graph, [origin_id]),
            "distance_km": ev_router.route_distance_km(graph, [origin_id]),
        },
        "scheduler": {
            "reservations": len(reservations),
            "summary": charger_scheduler.summarise_reservations(reservations),
        },
        "policy": {
            "window": reservation_policy.validate_booking_window(
                "2027-01-01T08:00:00Z", "2027-01-01T08:45:00Z"),
            "suggested": reservation_policy.suggested_departure(
                "2027-01-01T08:00:00Z", 24.0, 120),
            "ranked_bays": reservation_policy.rank_bays(
                bays, reservations,
                "2027-01-01T08:00:00Z", "2027-01-01T08:45:00Z")[:3],
        },
        "tariff": {
            "rate": [tariff.rate_for_hour(8)[0], float(tariff.rate_for_hour(8)[1])],
            "session": tariff.session_cost(24.0, 8),
            "statement": tariff.monthly_statement(
                [tariff.session_cost(24.0, 8)]),
        },
        "report": route_report.summarise(graph, sample_plan),
        "report_text": route_report.render_text(
            route_report.summarise(graph, sample_plan)),
        "manifests": manifest_store.ManifestStore().summary(),
        "metrics": metrics.MetricsRegistry().snapshot(),
        "telemetry": telemetry.describe([1.0, 2.0, 3.0]),
        "health": health.service_health(graph, store),
        "cache": {"value": cache_value, "members": cache_members},
        "persistence": {
            "tables": list(persistence.TABLES),
            "bay_rows": len(persistence.charger_bay_rows(graph)),
            "seed_batches": [
                len(rows)
                for _sql, rows in persistence.seed_statements(graph)],
        },
        "validation": {
            "vehicle_id": validation.clean_identifier(
                " EV-PLATFORM-1 ", "vehicle_id"),
            "soc_pct": validation.percentage(80.0),
            "page": validation.page_slice([1, 2, 3], 2, 0),
        },
        "errors": {
            "conflict_status": errors.status_for_code("bay_conflict"),
            "client_error": errors.is_client_error(409),
        },
        "windows": {
            "minutes": time_windows.duration_minutes(window),
            "overlaps": time_windows.overlaps(window, window),
            "utilisation": time_windows.utilisation(
                [window], "2027-01-01T08:00:00Z", "2027-01-01T10:00:00Z"),
        },
        "http_routes": http_service.route_table(),
        "live": live_infra.environment_flags(),
    }


def default_store(graph):
    return BayStore(["BAY-%s" % node for node in graph["chargers"]])


def make_http_server(host, port, graph=None, store=None):
    """Build the real HTTP server with a delayed dispatch callback.

    The callback looks up handle_request in this module at call time,
    so the HTTP surface always runs the current dispatch contract.
    """
    graph = build_graph() if graph is None else graph
    store = default_store(graph) if store is None else store

    def request_callback(method, path, payload):
        return handle_request(method, path, payload, graph, store)

    return http_service.make_server(host, port, request_callback)


def serve(host=None, port=None):
    """Seed live reference data when configured, then serve HTTP."""
    settings = load_settings()
    graph = build_graph(settings.graph_seed)
    store = default_store(graph)
    live_infra.seed_live_graph(graph)
    server = make_http_server(
        host or settings.host, port or settings.port, graph, store)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        return 0
    finally:
        server.server_close()
    return 0


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "snapshot":
        graph = build_graph()
        store = default_store(graph)
        seeded = live_infra.seed_live_graph(graph)
        snapshot = platform_snapshot(graph, store)
        snapshot["seeded"] = seeded
        snapshot["live_health"] = live_infra.health_status()
        print(canonical_json(snapshot))
        return 0
    host = None
    port = None
    if "--host" in args:
        host = args[args.index("--host") + 1]
    if "--port" in args:
        port = int(args[args.index("--port") + 1])
    return serve(host, port)


if __name__ == "__main__":
    raise SystemExit(main())
