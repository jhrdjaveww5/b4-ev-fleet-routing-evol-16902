"""Behaviour tests for the operational platform modules.

Config, registry, tariff, telemetry, cache, manifest history and the
reporting helpers run in every variant of the package, so these tests
pass on the starting tree and keep passing after either solution.
"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "environment"))

from app.cache_store import TtlCache  # noqa: E402
from app.charger_scheduler import BayStore, reservations_for_vehicle, summarise_reservations  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.dispatch_api import handle_request, service_snapshot  # noqa: E402
from app.energy_model import charge_duration_minutes, charge_energy_kwh, usable_energy_kwh  # noqa: E402
from app.errors import ConflictProblem, error_body, status_for_code  # noqa: E402
from app.ev_router import charger_nodes, route_distance_km, route_is_connected  # noqa: E402
from app.fleet_registry import FleetRegistry  # noqa: E402
from app.geo import bearing_degrees, bounding_box, grid_cell, nearest_nodes  # noqa: E402
from app.graph_index import GraphIndex  # noqa: E402
from app.health import service_health  # noqa: E402
from app.manifest_store import ManifestStore  # noqa: E402
from app.metrics import MetricsRegistry  # noqa: E402
from app.persistence import charger_bay_rows, manifest_row, seed_statements  # noqa: E402
from app.reservation_policy import occupancy_report, rank_bays, suggested_departure, validate_booking_window  # noqa: E402
from app.route_report import consistency_problems, leg_rows, render_text, summarise  # noqa: E402
from app.seed_roadgraph import build_graph, charger_power_map, graph_summary  # noqa: E402
from app.tariff import estimate_route_charging_cost, monthly_statement, rate_for_hour, session_cost  # noqa: E402
from app.telemetry import TelemetryBuffer, describe, histogram, percentile  # noqa: E402
from app.time_windows import free_gaps, merge_windows, overlaps, utilisation  # noqa: E402
from app.validation import clean_identifier, page_slice, pagination_params, percentage  # noqa: E402


class ConfigAndValidationTests(unittest.TestCase):
    def test_settings_defaults_and_redaction(self):
        settings = load_settings({})
        self.assertEqual(settings.port, 8000)
        self.assertEqual(settings.graph_seed, 416902)
        view = settings.redacted()
        self.assertFalse(view["database_configured"])
        self.assertEqual(view["depot_ids"], ["DEPOT-CENTRAL"])

    def test_settings_parse_environment(self):
        settings = load_settings({
            "PORT": "9001", "METRICS_ENABLED": "off",
            "FLEET_DEPOT_IDS": "DEPOT-A, DEPOT-B", "LOG_LEVEL": "debug",
        })
        self.assertEqual(settings.port, 9001)
        self.assertFalse(settings.metrics_enabled)
        self.assertEqual(settings.depot_ids, ("DEPOT-A", "DEPOT-B"))
        self.assertEqual(settings.log_level, "DEBUG")

    def test_settings_reject_bad_values(self):
        with self.assertRaises(ValueError):
            load_settings({"PORT": "not-a-port"})
        with self.assertRaises(ValueError):
            load_settings({"LOG_LEVEL": "chatty"})

    def test_validation_helpers(self):
        self.assertEqual(clean_identifier(" EV-12 ", "vehicle_id"), "EV-12")
        with self.assertRaises(ValueError):
            clean_identifier("bad id!", "vehicle_id")
        self.assertEqual(percentage(55), 55.0)
        with self.assertRaises(ValueError):
            percentage(101)
        self.assertEqual(pagination_params({"limit": 5, "offset": 2}), (5, 2))
        page = page_slice(list(range(10)), 3, 6)
        self.assertEqual(page["items"], [6, 7, 8])
        self.assertTrue(page["has_more"])

    def test_error_mapping(self):
        status, body = error_body(ConflictProblem("bay busy"))
        self.assertEqual(status, 409)
        self.assertEqual(body["error"], "conflict")
        self.assertEqual(status_for_code("bay_conflict"), 409)
        status, body = error_body(KeyError("origin"))
        self.assertEqual((status, body["error"]), (422, "missing_field"))


class GeoAndGraphTests(unittest.TestCase):
    def setUp(self):
        self.graph = build_graph()
        self.index = GraphIndex(self.graph)

    def test_graph_summary_and_index(self):
        summary = graph_summary(self.graph)
        self.assertEqual(summary["nodes"], 180)
        self.assertEqual(summary["chargers"], 18)
        self.assertEqual(len(charger_power_map(self.graph)), 18)
        index_summary = self.index.summary()
        self.assertEqual(index_summary["manifests"], 60)
        self.assertEqual(self.index.integrity_problems(), [])
        self.assertEqual(self.index.hop_distance("N000", "N000"), 0)
        self.assertIn("N001", self.index.reachable("N000", max_hops=1))

    def test_geo_helpers(self):
        origin = self.graph["nodes"]["N000"]
        nearest = nearest_nodes(origin, self.graph["nodes"].values(), limit=3)
        self.assertEqual(len(nearest), 3)
        self.assertLessEqual(nearest[0]["distance_km"], nearest[1]["distance_km"])
        box = bounding_box(list(self.graph["nodes"].values()))
        self.assertGreater(box["width_km"], 20)
        self.assertTrue(grid_cell(origin).startswith("G"))
        north = {"x_km": origin["x_km"], "y_km": origin["y_km"] + 5}
        self.assertEqual(bearing_degrees(origin, north), 0.0)
        chargers = self.index.nearest_chargers("N000", limit=2)
        self.assertTrue(all(row["charger_kw"] > 0 for row in chargers))

    def test_route_helpers(self):
        route = ["N000", "N001", "N002"]
        self.assertTrue(route_is_connected(self.graph, route))
        self.assertGreater(route_distance_km(self.graph, route), 0)
        self.assertFalse(route_is_connected(self.graph, ["N000", "N179"]))
        rows = charger_nodes(self.graph)
        self.assertEqual(len(rows), 18)
        legs = leg_rows(self.graph, route)
        self.assertEqual(len(legs), 2)
        self.assertGreater(legs[0]["drive_minutes"], 0)


class FleetAndManifestTests(unittest.TestCase):
    def test_fleet_registry_lifecycle(self):
        registry = FleetRegistry()
        registry.register("EV-1", "EV", "DEPOT-CENTRAL", battery_kwh=60)
        registry.register("ICE-1", "ICE", "DEPOT-CENTRAL")
        with self.assertRaises(ConflictProblem):
            registry.register("EV-1", "EV", "DEPOT-CENTRAL", battery_kwh=60)
        picked = registry.pick_for_manifest(300, powertrain="EV")
        self.assertEqual(picked["vehicle_id"], "EV-1")
        registry.transition("EV-1", "on_route")
        self.assertEqual(registry.available(powertrain="EV"), [])
        done = registry.transition("EV-1", "available")
        self.assertEqual(done["completed_manifests"], 1)
        registry.transition("EV-1", "on_route")
        with self.assertRaises(ConflictProblem):
            registry.transition("EV-1", "retired")
        registry.transition("EV-1", "available")
        summary = registry.summary()
        self.assertEqual(summary["vehicles"], 2)
        self.assertEqual(summary["by_powertrain"]["EV"], 1)

    def test_ev_registration_needs_battery(self):
        registry = FleetRegistry()
        with self.assertRaises(ValueError):
            registry.register("EV-9", "EV", "DEPOT-CENTRAL")

    def test_manifest_store_search_and_lifecycle(self):
        store = ManifestStore()
        store.record({"manifest_id": "ICE-1", "api_version": "v1",
                      "vehicle_type": "ICE", "origin": "N000",
                      "destination": "N010", "parcel_mass_kg": 120})
        store.record({"manifest_id": "EV-1", "api_version": "v2",
                      "vehicle_type": "EV", "origin": "N000",
                      "destination": "N020", "parcel_mass_kg": 260})
        page = store.search(api_version="v2")
        self.assertEqual(page["total"], 1)
        self.assertEqual(page["items"][0]["manifest_id"], "EV-1")
        store.transition("EV-1", "accepted")
        store.transition("EV-1", "en_route")
        delivered = store.transition("EV-1", "delivered")
        self.assertEqual(delivered["status"], "delivered")
        with self.assertRaises(ConflictProblem):
            store.transition("EV-1", "accepted")
        summary = store.summary()
        self.assertEqual(summary["manifests"], 2)
        self.assertEqual(summary["parcel_mass_kg"], 380.0)


class TariffAndPolicyTests(unittest.TestCase):
    def test_tariff_bands_and_session_cost(self):
        self.assertEqual(rate_for_hour(3)[0], "off_peak")
        self.assertEqual(rate_for_hour(10)[0], "standard")
        self.assertEqual(rate_for_hour(17)[0], "peak")
        priced = session_cost(20.0, 10, idle_minutes=25)
        self.assertEqual(priced["tariff"], "standard")
        self.assertGreater(priced["idle_charge"], 0)
        self.assertEqual(session_cost(0.0, 10)["total"], 0.0)

    def test_route_charging_cost_and_statement(self):
        stops = [{"node_id": "N005", "energy_kwh": 12.0, "charge_minutes": 30.0},
                 {"node_id": "N015", "energy_kwh": 8.0, "charge_minutes": 20.0}]
        priced = estimate_route_charging_cost(stops, 9)
        self.assertEqual(priced["energy_kwh"], 20.0)
        self.assertGreater(priced["total"], 0)
        statement = monthly_statement([session_cost(10.0, 3), session_cost(10.0, 17)])
        self.assertEqual(statement["sessions"], 2)
        self.assertIn("peak", statement["by_tariff"])

    def test_booking_policy(self):
        window = validate_booking_window(
            "2027-01-01T08:00:00Z", "2027-01-01T08:30:00Z")
        self.assertEqual(window["minutes"], 30.0)
        with self.assertRaises(ValueError):
            validate_booking_window("2027-01-01T08:00:00Z", "2027-01-01T08:05:00Z")
        suggestion = suggested_departure("2027-01-01T08:00:00Z", 30.0, 120)
        self.assertEqual(suggestion["charge_minutes"], 15.0)
        bays = [{"bay_id": "BAY-1", "node_id": "N005", "power_kw": 90},
                {"bay_id": "BAY-2", "node_id": "N015", "power_kw": 150}]
        ranked = rank_bays(bays, [], "2027-01-01T08:00:00Z", "2027-01-01T08:30:00Z")
        self.assertEqual(ranked[0]["bay_id"], "BAY-2")
        report = occupancy_report(
            [{"bay_id": "BAY-1", "arrive_ts": "2027-01-01T08:00:00Z",
              "depart_ts": "2027-01-01T09:00:00Z"}],
            "2027-01-01T00:00:00Z", "2027-01-02T00:00:00Z")
        self.assertEqual(report["BAY-1"]["busy_minutes"], 60.0)


class TelemetryCacheMetricsTests(unittest.TestCase):
    def test_telemetry_buffer_and_stats(self):
        buffer = TelemetryBuffer(capacity=10)
        for value in (10, 20, 30, 40):
            buffer.record("route_ms", value)
        self.assertEqual(buffer.counts_by_kind()["route_ms"], 4)
        stats = describe(buffer.values("route_ms"))
        self.assertEqual(stats["mean"], 25.0)
        self.assertEqual(percentile([1, 2, 3, 4], 50), 2.0)
        self.assertEqual(histogram([1, 2, 11], 10)["0-10"], 2)

    def test_ttl_cache_expiry_and_eviction(self):
        now = [100.0]
        cache = TtlCache(max_entries=2, default_ttl_seconds=10,
                         clock=lambda: now[0])
        cache.set("a", 1)
        cache.set("b", 2)
        self.assertEqual(cache.get("a"), 1)
        cache.set("c", 3)
        self.assertIsNone(cache.get("b"))
        now[0] += 11
        self.assertIsNone(cache.get("a"))
        self.assertEqual(cache.get_or_set("d", lambda: 4), 4)
        self.assertGreaterEqual(cache.stats()["hits"], 1)

    def test_metrics_rendering(self):
        metrics = MetricsRegistry()
        metrics.increment("fleet_requests_total", labels={"path": "/health"})
        metrics.increment("fleet_requests_total", labels={"path": "/health"})
        metrics.set_gauge("bay_occupancy", 0.5)
        metrics.observe_latency("route_plan", 12.0)
        self.assertEqual(
            metrics.counter_value("fleet_requests_total", {"path": "/health"}), 2.0)
        text = metrics.render_text()
        self.assertIn("fleet_requests_total", text)
        self.assertIn("bay_occupancy", text)
        self.assertEqual(metrics.snapshot()["latencies_ms"]["route_plan"]["count"], 1)


class TimeWindowTests(unittest.TestCase):
    def test_merge_gaps_and_utilisation(self):
        windows = [("2027-01-01T08:00:00Z", "2027-01-01T09:00:00Z"),
                   ("2027-01-01T08:30:00Z", "2027-01-01T10:00:00Z"),
                   ("2027-01-01T12:00:00Z", "2027-01-01T12:30:00Z")]
        merged = merge_windows(windows)
        self.assertEqual(len(merged), 2)
        self.assertFalse(overlaps(merged[0], merged[1]))
        gaps = free_gaps(windows, "2027-01-01T07:00:00Z",
                         "2027-01-01T13:00:00Z", min_minutes=30)
        self.assertTrue(any(gap["minutes"] == 120.0 for gap in gaps))
        load = utilisation(windows, "2027-01-01T08:00:00Z",
                           "2027-01-01T13:00:00Z")
        self.assertEqual(load["busy_minutes"], 150.0)
        self.assertEqual(load["utilisation_pct"], 50.0)


class OpsSurfaceTests(unittest.TestCase):
    def setUp(self):
        self.graph = build_graph()
        self.store = BayStore(["BAY-N005"])

    def test_health_and_metrics_endpoints(self):
        status, body = handle_request("GET", "/health", {}, self.graph, self.store)
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "healthy")
        status, body = handle_request("GET", "/metrics", {}, self.graph, self.store)
        self.assertEqual(status, 200)
        self.assertIn("counters", body)
        health = service_health(self.graph, self.store)
        self.assertEqual(health["degraded"], [])

    def test_manifest_history_endpoint(self):
        status, _body = handle_request(
            "POST", "/api/v1/dispatch",
            {"origin": "N000", "destination": "N010", "parcel_mass_kg": 10},
            self.graph, self.store)
        self.assertEqual(status, 200)
        status, page = handle_request(
            "GET", "/api/v1/manifests", {"api_version": "v1"},
            self.graph, self.store)
        self.assertEqual(status, 200)
        self.assertGreaterEqual(page["total"], 1)
        snapshot = service_snapshot(self.graph, self.store)
        self.assertEqual(snapshot["health"]["status"], "healthy")
        self.assertIn("telemetry", snapshot)

    def test_energy_and_scheduler_helpers(self):
        self.assertEqual(charge_energy_kwh(20.0, 80.0, 50.0), 30.0)
        self.assertEqual(charge_duration_minutes(20.0, 80.0, 50.0, 100), 18.0)
        self.assertEqual(usable_energy_kwh(50.0, 65.0), 25.0)
        rows = [
            {"reservation_id": "RES-1", "bay_id": "BAY-1", "vehicle_id": "EV-1",
             "arrive_ts": "2027-01-01T08:00:00+00:00",
             "depart_ts": "2027-01-01T08:30:00+00:00"},
            {"reservation_id": "RES-2", "bay_id": "BAY-1", "vehicle_id": "EV-2",
             "arrive_ts": "2027-01-01T09:00:00+00:00",
             "depart_ts": "2027-01-01T09:30:00+00:00"},
        ]
        summary = summarise_reservations(rows)
        self.assertEqual(summary["BAY-1"]["booked_minutes"], 60.0)
        self.assertEqual(len(reservations_for_vehicle(rows, "EV-2")), 1)

    def test_persistence_row_mapping(self):
        batches = seed_statements(self.graph)
        self.assertEqual(len(batches[0][1]), 180)
        self.assertEqual(len(charger_bay_rows(self.graph)), 18)
        row = manifest_row({"manifest_id": "ICE-1", "api_version": "v1",
                            "origin": "N000", "destination": "N010"})
        self.assertEqual(row[0], "ICE-1")
        self.assertIn("ICE-1", row[-1])

    def test_route_report_rendering(self):
        plan = {
            "route": ["N000", "N001"],
            "charging_stops": [],
            "distance_km": 2.0, "drive_minutes": 3.0,
            "charge_minutes": 0.0, "total_minutes": 3.0,
            "energy_kwh": 0.33, "arrival_soc_pct": 80.0,
        }
        self.assertEqual(consistency_problems(plan), [])
        summary = summarise(self.graph, plan)
        self.assertIn("route N000 > N001", render_text(summary))


if __name__ == "__main__":
    unittest.main()
