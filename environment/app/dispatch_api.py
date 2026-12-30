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

from . import cache_store as cache_module
from . import charger_scheduler as scheduler_module
from . import config as config_module
from . import energy_model as energy_module
from . import errors as errors_module
from . import ev_router as router_module
from . import fleet_registry as fleet_module
from . import geo as geo_module
from . import graph_index as graph_index_module
from . import health as health_module
from . import http_service as http_module
from . import live_infra as live_module
from . import manifest_store as manifest_module
from . import metrics as metrics_module
from . import persistence as persistence_module
from . import reservation_policy as policy_module
from . import route_report as report_module
from . import seed_roadgraph as seed_module
from . import tariff as tariff_module
from . import telemetry as telemetry_module
from . import time_windows as windows_module
from . import validation as validation_module
from .cache_store import TtlCache
from .charger_scheduler import BayConflict, BayStore
from .config import load_settings
from .energy_model import SocFloorBreach, estimate_energy
from .ev_router import NoFeasibleRoute, plan_ev_route
from .health import service_health
from .manifest_store import ManifestStore
from .metrics import MetricsRegistry
from .seed_roadgraph import build_graph
from .telemetry import TelemetryBuffer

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
            live = live_module.health_status()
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
            live_module.persist_manifest(body, graph)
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
        "live": live_module.health_status(),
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
    index = graph_index_module.GraphIndex(graph)
    origin_id = sorted(graph["nodes"])[0]
    destination_id = sorted(graph["nodes"])[-1]
    origin = graph["nodes"][origin_id]
    destination = graph["nodes"][destination_id]
    registry = fleet_module.FleetRegistry()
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
    cache = cache_module.cache_from_env({})
    try:
        cache.setex("fleet:platform:probe", 60, "ready")
        cache_value = cache.get("fleet:platform:probe")
        cache.sadd("fleet:platform:bays", *index.charger_ids()[:2])
        cache_members = sorted(cache.smembers("fleet:platform:bays"))
        cache.delete("fleet:platform:probe")
    finally:
        cache.close()
    window = windows_module.make_window(
        "2027-01-01T08:00:00Z", "2027-01-01T09:00:00Z")
    reservations = store.list_reservations()
    bays = [
        {"bay_id": "BAY-%s" % node_id, "node_id": node_id,
         "power_kw": graph["nodes"][node_id]["charger_kw"]}
        for node_id in index.charger_ids()
    ]
    return {
        "version": "3.0.0",
        "settings": config_module.load_settings({}).redacted(),
        "graph": seed_module.graph_summary(graph),
        "graph_sha256": seed_module.graph_sha256(graph),
        "graph_index": index.summary(),
        "graph_problems": index.integrity_problems(),
        "nearest_chargers": [
            row["node_id"] for row in index.nearest_chargers(origin_id, limit=3)],
        "hop_distance": index.hop_distance(origin_id, destination_id),
        "geo": {
            "distance_km": round(geo_module.distance_km(origin, destination), 3),
            "bearing_degrees": round(
                geo_module.bearing_degrees(origin, destination), 3),
            "centroid": geo_module.centroid(graph["nodes"].values()),
            "bounding_box": geo_module.bounding_box(graph["nodes"].values()),
            "grid_cell": geo_module.grid_cell(origin),
        },
        "fleet": registry.summary(),
        "fleet_pick": registry.pick_for_manifest(120.0),
        "energy": {
            "charge_energy_kwh": energy_module.charge_energy_kwh(20.0, 80.0, 60.0),
            "charge_minutes": energy_module.charge_duration_minutes(
                20.0, 80.0, 60.0, 120),
            "usable_kwh": energy_module.usable_energy_kwh(60.0, 80.0),
        },
        "router": {
            "chargers": router_module.charger_nodes(graph),
            "connected": router_module.route_is_connected(graph, [origin_id]),
            "distance_km": router_module.route_distance_km(graph, [origin_id]),
        },
        "scheduler": {
            "reservations": len(reservations),
            "summary": scheduler_module.summarise_reservations(reservations),
        },
        "policy": {
            "window": policy_module.validate_booking_window(
                "2027-01-01T08:00:00Z", "2027-01-01T08:45:00Z"),
            "suggested": policy_module.suggested_departure(
                "2027-01-01T08:00:00Z", 24.0, 120),
            "ranked_bays": policy_module.rank_bays(
                bays, reservations,
                "2027-01-01T08:00:00Z", "2027-01-01T08:45:00Z")[:3],
        },
        "tariff": {
            "rate": [tariff_module.rate_for_hour(8)[0], float(tariff_module.rate_for_hour(8)[1])],
            "session": tariff_module.session_cost(24.0, 8),
            "statement": tariff_module.monthly_statement(
                [tariff_module.session_cost(24.0, 8)]),
        },
        "report": report_module.summarise(graph, sample_plan),
        "report_text": report_module.render_text(
            report_module.summarise(graph, sample_plan)),
        "manifests": manifest_module.ManifestStore().summary(),
        "metrics": metrics_module.MetricsRegistry().snapshot(),
        "telemetry": telemetry_module.describe([1.0, 2.0, 3.0]),
        "health": health_module.service_health(graph, store),
        "cache": {"value": cache_value, "members": cache_members},
        "persistence": {
            "tables": list(persistence_module.TABLES),
            "bay_rows": len(persistence_module.charger_bay_rows(graph)),
            "seed_batches": [
                len(rows)
                for _sql, rows in persistence_module.seed_statements(graph)],
        },
        "validation": {
            "vehicle_id": validation_module.clean_identifier(
                " EV-PLATFORM-1 ", "vehicle_id"),
            "soc_pct": validation_module.percentage(80.0),
            "page": validation_module.page_slice([1, 2, 3], 2, 0),
        },
        "errors": {
            "conflict_status": errors_module.status_for_code("bay_conflict"),
            "client_error": errors_module.is_client_error(409),
        },
        "windows": {
            "minutes": windows_module.duration_minutes(window),
            "overlaps": windows_module.overlaps(window, window),
            "utilisation": windows_module.utilisation(
                [window], "2027-01-01T08:00:00Z", "2027-01-01T10:00:00Z"),
        },
        "http_routes": http_module.route_table(),
        "live": live_module.environment_flags(),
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

    return http_module.make_server(host, port, request_callback)


def serve(host=None, port=None):
    """Seed live reference data when configured, then serve HTTP."""
    settings = load_settings()
    graph = build_graph(settings.graph_seed)
    store = default_store(graph)
    live_module.seed_live_graph(graph)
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
        seeded = live_module.seed_live_graph(graph)
        snapshot = platform_snapshot(graph, store)
        snapshot["seeded"] = seeded
        snapshot["live_health"] = live_module.health_status()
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
