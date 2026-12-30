"""Main entry point for the EV fleet routing service.

This module is the process entry used by the container image and by
operator scripts. It imports every production submodule of the app
package by plain absolute name and, on startup, assembles a runtime
manifest that calls one public function from each submodule with
harmless in-process inputs. The manifest is a wiring self-check: it
proves the registry, graph, energy, scheduling, persistence mapping,
cache, live service flags and HTTP route table all resolve before
the service starts answering requests. Request handling itself stays
in app.dispatch_api, whose handler the HTTP service reaches through
the callback injected at server construction time.
"""

import json
import sys

from app import cache_store
from app import charger_scheduler
from app import config
from app import dispatch_api
from app import energy_model
from app import errors
from app import ev_router
from app import fleet_registry
from app import geo
from app import graph_index
from app import health
from app import http_service
from app import live_infra
from app import manifest_store
from app import metrics
from app import persistence
from app import reservation_policy
from app import route_report
from app import seed_roadgraph
from app import tariff
from app import telemetry
from app import time_windows
from app import validation

__all__ = ["main", "runtime_manifest", "handle_request"]


ENTRY_MODULES = (
    ("cache_store", "TTL cache and Redis key naming for manifests"),
    ("charger_scheduler", "atomic charger bay reservation store"),
    ("config", "service settings loaded from the environment"),
    ("dispatch_api", "V1 and V2 dispatch request handler"),
    ("energy_model", "load and grade aware EV energy estimation"),
    ("errors", "problem codes mapped to HTTP status values"),
    ("ev_router", "range constrained routing with charger detours"),
    ("fleet_registry", "vehicle registry grouped by depot"),
    ("geo", "planar geometry over depot grid coordinates"),
    ("graph_index", "adjacency and charger lookup over the graph"),
    ("health", "component health aggregation for operators"),
    ("http_service", "ThreadingHTTPServer JSON transport layer"),
    ("live_infra", "live PostgreSQL and Redis persistence wiring"),
    ("manifest_store", "in-process manifest history and search"),
    ("metrics", "counter registry with labelled series"),
    ("persistence", "row mapping and PostgreSQL access helpers"),
    ("reservation_policy", "booking window and bay ranking policy"),
    ("route_report", "route plan summary and text rendering"),
    ("seed_roadgraph", "seeded synthetic road graph fixture"),
    ("tariff", "time of day charging session pricing"),
    ("telemetry", "latency samples, percentiles and histograms"),
    ("time_windows", "half-open interval arithmetic for bookings"),
    ("validation", "request field cleaning and bounds checks"),
)

handle_request = dispatch_api.handle_request


def runtime_manifest(graph=None, store=None):
    """Call one public surface of every submodule and join the results.

    Inputs are the seeded graph and an empty bay store, so the check
    performs no live database or cache writes. Live PostgreSQL and
    Redis probes remain on the health endpoint and in the dispatch
    persistence path, where the deployment environment enables them.
    """
    graph = seed_roadgraph.build_graph() if graph is None else graph
    store = dispatch_api.default_store(graph) if store is None else store
    origin_id = sorted(graph["nodes"])[-1]
    origin = graph["nodes"][origin_id]
    window = time_windows.make_window(
        "2027-02-03T10:15:00Z", "2027-02-03T11:45:00Z")
    sample_plan = {
        "route": [origin_id],
        "charging_stops": [],
        "distance_km": 0.0,
        "drive_minutes": 0.0,
        "charge_minutes": 0.0,
        "total_minutes": 0.0,
        "energy_kwh": 0.0,
        "arrival_soc_pct": 75.0,
    }
    manifest = {
        "entry_version": "3.0.0",
        "cache_key": cache_store.manifest_key("EV-ENTRY-1"),
        "reservations": charger_scheduler.summarise_reservations(
            store.list_reservations()),
        "entry_settings": config.load_settings({}).redacted(),
        "canonical": dispatch_api.canonical_json({"entry": "fleet_routing"}),
        "entry_usable_kwh": energy_model.usable_energy_kwh(75.0, 70.0),
        "entry_conflict_status": errors.status_for_code("bay_conflict"),
        "entry_chargers": ev_router.charger_nodes(graph),
        "fleet": fleet_registry.FleetRegistry().summary(),
        "entry_grid_cell": geo.grid_cell(origin, cell_km=2.5),
        "graph_index": graph_index.GraphIndex(graph).summary(),
        "entry_health": health.service_health(graph, store),
        "entry_http_routes": http_service.route_table(),
        "entry_live_flags": live_infra.environment_flags(),
        "entry_manifests": manifest_store.ManifestStore().summary(),
        "entry_metrics": metrics.MetricsRegistry().snapshot(),
        "entry_bay_rows": len(persistence.charger_bay_rows(graph)),
        "booking_window": reservation_policy.validate_booking_window(
            "2027-02-03T10:15:00Z", "2027-02-03T11:00:00Z"),
        "entry_report": route_report.summarise(graph, sample_plan),
        "entry_graph": seed_roadgraph.graph_summary(graph),
        "entry_tariff_session": tariff.session_cost(18.0, 9),
        "entry_telemetry": telemetry.describe([2.0, 4.0, 6.0]),
        "window_minutes": time_windows.duration_minutes(window),
        "vehicle_id": validation.clean_identifier(
            " EV-ENTRY-9 ", "vehicle_id"),
    }
    registry = fleet_registry.FleetRegistry()
    registry.register("EV-ENTRY-2", "EV", "DEPOT-NORTH",
                      battery_kwh=75.0, payload_capacity_kg=850.0)
    probe_metrics = metrics.MetricsRegistry()
    probe_metrics.increment("fleet_entry_probes_total", labels={"entry": "main"})
    probe_manifests = manifest_store.ManifestStore()
    probe_manifests.record({"manifest_id": "ICE-entryprobe",
                            "api_version": "v1", "vehicle_type": "ICE"})
    rate_label, rate_value = tariff.rate_for_hour(8)
    manifest["entry_modules"] = [
        {"module": name, "purpose": purpose}
        for name, purpose in ENTRY_MODULES
    ]
    manifest["entry_probes"] = {
        "reservation_key": cache_store.reservation_key("RSV-ENTRY-1"),
        "bay_key": cache_store.bay_key("BAY-N001"),
        "parsed_arrival": charger_scheduler.parse_ts(
            "2027-01-01T08:00:00Z").isoformat(),
        "entry_charge_energy_kwh": energy_model.charge_energy_kwh(25.0, 85.0, 75.0),
        "entry_client_error": errors.is_client_error(422),
        "route_distance_km": ev_router.route_distance_km(graph, [origin_id]),
        "route_connected": ev_router.route_is_connected(graph, [origin_id]),
        "entry_fleet_pick": registry.pick_for_manifest(150.0),
        "origin_extent": geo.route_extent([origin]),
        "nearest_chargers": [
            row["node_id"] for row in
            graph_index.GraphIndex(graph).nearest_chargers(origin_id, limit=2)
        ],
        "entry_component": health.component(
            "entry_manifest", True, "all submodules resolved"),
        "route_methods": http_service.route_methods("/health"),
        "known_route": http_service.is_known_route("GET", "/health"),
        "seed_marker": live_infra.seed_marker(graph),
        "manifest_history": probe_manifests.summary(),
        "probe_metrics": probe_metrics.snapshot(),
        "origin_row": list(persistence.node_row(origin)),
        "suggested_departure": reservation_policy.suggested_departure(
            "2027-02-03T10:15:00Z", 18.0, 150),
        "report_text": route_report.render_text(
            route_report.summarise(graph, dict(sample_plan))),
        "charger_power_count": len(seed_roadgraph.charger_power_map(graph)),
        "graph_sha256": seed_roadgraph.graph_sha256(graph),
        "tariff_rate": [rate_label, float(rate_value)],
        "telemetry_histogram": telemetry.histogram([1.0, 2.0, 3.0], 2.0),
        "window_overlaps": time_windows.overlaps(window, window),
        "window_utilisation": time_windows.utilisation(
            [window], "2027-02-03T10:00:00Z", "2027-02-03T13:00:00Z"),
        "soc_percentage": validation.percentage(70.0),
        "page_slice": validation.page_slice([1, 2, 3], 2, 0),
    }
    manifest["platform"] = dispatch_api.platform_snapshot(graph, store)
    return manifest


def main(argv=None):
    """Run the wiring self-check, then dispatch or serve requests."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "snapshot":
        graph = seed_roadgraph.build_graph()
        store = dispatch_api.default_store(graph)
        seeded = live_infra.seed_live_graph(graph)
        manifest = runtime_manifest(graph, store)
        snapshot = dict(manifest["platform"])
        snapshot["seeded"] = seeded
        snapshot["live_health"] = live_infra.health_status()
        snapshot["runtime_manifest"] = {
            key: value for key, value in manifest.items()
            if key != "platform"
        }
        print(json.dumps(snapshot, sort_keys=True))
        return 0
    runtime_manifest()
    return dispatch_api.main(args)


if __name__ == "__main__":
    raise SystemExit(main())
