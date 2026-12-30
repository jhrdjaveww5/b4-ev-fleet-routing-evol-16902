"""Behaviour tests for the EV fleet routing evolution.

Every assertion goes through the public module or API surface. The
unmodified ICE baseline must fail this suite; the reference patch and
the alternative implementation patch must both pass it.
"""

import pathlib
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "environment"))

from app.charger_scheduler import BayConflict, BayStore  # noqa: E402
from app.dispatch_api import canonical_json, handle_request, v1_dispatch  # noqa: E402
from app.energy_model import SocFloorBreach, estimate_energy, leg_energy_kwh  # noqa: E402
from app.ev_router import NoFeasibleRoute, plan_ev_route  # noqa: E402
from app.seed_roadgraph import build_graph, graph_sha256  # noqa: E402

EXPECTED_GRAPH_SHA256 = "dc53c4409c27f17f076a84a59c526db0e9b853821c693be7c832922a9b9a8e84"
EXPECTED_V1_CANONICAL = (
    '{"api_version":"v1","destination":"N179","distance_km":58.002,'
    '"eta_minutes":75.644,"fuel_litres":4.756,"manifest_id":"ICE-8b049c989e50",'
    '"origin":"N000","parcel_mass_kg":260,'
    '"route":["N000","N001","N016","N017","N018","N019","N034","N049","N064",'
    '"N065","N080","N095","N096","N111","N126","N127","N128","N129","N144",'
    '"N159","N160","N161","N162","N163","N178","N179"],"vehicle_type":"ICE"}'
)


def fixture_graph():
    nodes = {
        "A": {"id": "A", "x_km": 0.0, "y_km": 0.0, "charger_kw": 0},
        "B": {"id": "B", "x_km": 30.0, "y_km": 0.0, "charger_kw": 120},
        "C": {"id": "C", "x_km": 60.0, "y_km": 0.0, "charger_kw": 0},
        "D": {"id": "D", "x_km": 30.0, "y_km": 25.0, "charger_kw": 50},
    }
    edges = []
    for a, b, dist in [("A", "B", 30), ("B", "C", 30), ("A", "D", 42),
                       ("D", "C", 42), ("A", "C", 62)]:
        edges.append({"from": a, "to": b, "distance_km": dist,
                      "grade_pct": 0.0, "speed_kmh": 60})
        edges.append({"from": b, "to": a, "distance_km": dist,
                      "grade_pct": 0.0, "speed_kmh": 60})
    return {"nodes": nodes, "edges": edges, "chargers": ["B", "D"], "manifests": []}


def brute_force_best_minutes(graph, origin, destination, battery_kwh, start_soc_pct):
    """Enumerate simple paths and a 0.5 percent charge grid independently."""
    adj = {}
    for edge in graph["edges"]:
        adj.setdefault(edge["from"], []).append(edge)
    best = float("inf")

    def walk(node, soc, minutes, visited):
        nonlocal best
        if minutes >= best:
            return
        if node == destination:
            best = minutes
            return
        power = graph["nodes"][node].get("charger_kw", 0)
        if power > 0 and soc < 90.0:
            target = min(90.0, soc + 0.5)
            gained = (target - soc) / 100.0 * battery_kwh
            walk(node, target, minutes + gained / power * 60.0, visited)
        for edge in adj.get(node, []):
            if edge["to"] in visited:
                continue
            energy = edge["distance_km"] * 0.165
            arrival = soc - energy / battery_kwh * 100.0
            if arrival < 15.0 - 1e-9:
                continue
            walk(edge["to"], arrival,
                 minutes + edge["distance_km"] / edge["speed_kmh"] * 60.0,
                 visited | {edge["to"]})

    walk(origin, start_soc_pct, 0.0, {origin})
    return best


class EnergyModelTests(unittest.TestCase):
    def test_flat_leg_exact(self):
        self.assertEqual(leg_energy_kwh(100.0, 0.0, 0.0), 16.5)

    def test_grade_and_mass_exact(self):
        result = estimate_energy(50.0, 4.0, 500.0, 60.0, 80.0)
        self.assertEqual(result["energy_kwh"], 13.45)
        self.assertEqual(result["arrival_soc_pct"], 57.583)
        self.assertTrue(result["feasible"])

    def test_downhill_factor_floor(self):
        self.assertEqual(leg_energy_kwh(100.0, -10.0, 0.0), 6.0)

    def test_rounding_half_up_three_decimals(self):
        self.assertEqual(leg_energy_kwh(10.1, 0.0, 0.0), 1.667)

    def test_soc_floor_breach_rejected(self):
        with self.assertRaises(SocFloorBreach):
            estimate_energy(48.6, 0.0, 0.0, 40.0, 35.0)

    def test_arrival_exactly_at_floor_passes(self):
        result = estimate_energy(48.485, 0.0, 0.0, 40.0, 35.0)
        self.assertEqual(result["arrival_soc_pct"], 15.0)

    def test_invalid_inputs_rejected(self):
        with self.assertRaises(ValueError):
            leg_energy_kwh(0.0, 0.0, 0.0)
        with self.assertRaises(ValueError):
            leg_energy_kwh(10.0, 0.0, -5.0)
        with self.assertRaises(ValueError):
            estimate_energy(10.0, 0.0, 0.0, 0.0, 80.0)
        with self.assertRaises(ValueError):
            estimate_energy(10.0, 0.0, 0.0, 60.0, 101.0)


class RouterTests(unittest.TestCase):
    def test_direct_route_needs_no_stop(self):
        plan = plan_ev_route(fixture_graph(), "A", "C", 40.0, 80.0)
        self.assertEqual(plan["charging_stops"], [])
        self.assertGreaterEqual(plan["arrival_soc_pct"], 15.0)
        self.assertAlmostEqual(plan["total_minutes"],
                               plan["drive_minutes"] + plan["charge_minutes"], delta=0.002)

    def test_charger_detour_inserted_before_floor(self):
        plan = plan_ev_route(fixture_graph(), "A", "C", 40.0, 35.0)
        self.assertEqual(plan["route"], ["A", "B", "C"])
        self.assertEqual(len(plan["charging_stops"]), 1)
        stop = plan["charging_stops"][0]
        self.assertEqual(stop["node_id"], "B")
        self.assertGreater(stop["depart_soc_pct"], stop["arrive_soc_pct"])
        self.assertGreaterEqual(stop["arrive_soc_pct"], 15.0)
        self.assertGreaterEqual(plan["arrival_soc_pct"], 15.0)
        self.assertAlmostEqual(plan["energy_kwh"], 9.9, places=3)
        expected_charge = (stop["depart_soc_pct"] - stop["arrive_soc_pct"]) \
            / 100.0 * 40.0 / 120.0 * 60.0
        self.assertAlmostEqual(stop["charge_minutes"], expected_charge, delta=0.002)
        self.assertAlmostEqual(stop["energy_kwh"],
                               (stop["depart_soc_pct"] - stop["arrive_soc_pct"])
                               / 100.0 * 40.0, delta=0.002)

    def test_detour_within_two_percent_of_brute_force(self):
        graph = fixture_graph()
        plan = plan_ev_route(graph, "A", "C", 40.0, 35.0)
        brute = brute_force_best_minutes(graph, "A", "C", 40.0, 35.0)
        self.assertLessEqual(plan["total_minutes"], brute * 1.02)
        self.assertGreaterEqual(plan["total_minutes"], brute * 0.95)

    def test_charge_above_seventy_percent_when_leg_demands(self):
        nodes = {
            "A": {"id": "A", "x_km": 0.0, "y_km": 0.0, "charger_kw": 0},
            "B": {"id": "B", "x_km": 10.0, "y_km": 0.0, "charger_kw": 150},
            "C": {"id": "C", "x_km": 160.0, "y_km": 0.0, "charger_kw": 0},
        }
        edges = []
        for a, b, dist in [("A", "B", 10), ("B", "C", 150)]:
            edges.append({"from": a, "to": b, "distance_km": dist,
                          "grade_pct": 0.0, "speed_kmh": 60})
            edges.append({"from": b, "to": a, "distance_km": dist,
                          "grade_pct": 0.0, "speed_kmh": 60})
        graph = {"nodes": nodes, "edges": edges, "chargers": ["B"], "manifests": []}
        plan = plan_ev_route(graph, "A", "C", 40.0, 50.0)
        self.assertEqual(len(plan["charging_stops"]), 1)
        self.assertGreater(plan["charging_stops"][0]["depart_soc_pct"], 70.0)
        self.assertGreaterEqual(plan["arrival_soc_pct"], 15.0)

    def test_infeasible_and_unknown_rejected(self):
        graph = fixture_graph()
        with self.assertRaises(NoFeasibleRoute):
            plan_ev_route(graph, "A", "C", 10.0, 20.0)
        with self.assertRaises(NoFeasibleRoute):
            plan_ev_route(graph, "A", "ZZ", 40.0, 80.0)

    def test_mass_increases_energy(self):
        light = plan_ev_route(fixture_graph(), "A", "C", 60.0, 90.0, 0.0)
        heavy = plan_ev_route(fixture_graph(), "A", "C", 60.0, 90.0, 720.0)
        self.assertGreater(heavy["energy_kwh"], light["energy_kwh"])

    def test_deterministic_repeat(self):
        graph = fixture_graph()
        first = plan_ev_route(graph, "A", "C", 40.0, 35.0)
        second = plan_ev_route(graph, "A", "C", 40.0, 35.0)
        self.assertEqual(first, second)

    def test_seeded_graph_route_with_charging(self):
        graph = build_graph()
        started = time.perf_counter()
        plan = plan_ev_route(graph, "N000", "N179", 30.0, 45.0, 720.0)
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 5.0)
        self.assertEqual(plan["route"][0], "N000")
        self.assertEqual(plan["route"][-1], "N179")
        self.assertGreaterEqual(len(plan["charging_stops"]), 1)
        self.assertGreaterEqual(plan["arrival_soc_pct"], 15.0)
        for stop in plan["charging_stops"]:
            self.assertIn(stop["node_id"], graph["chargers"])
            self.assertLessEqual(stop["depart_soc_pct"], 90.0)


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.store = BayStore(["BAY-1", "BAY-2"])

    def test_reserve_and_overlap_conflict(self):
        record = self.store.reserve("BAY-1", "EV-1",
                                    "2027-01-01T08:00:00Z", "2027-01-01T08:30:00Z")
        self.assertEqual(record["status"], "confirmed")
        self.assertEqual(record["reservation_id"], "RES-0001")
        with self.assertRaises(BayConflict):
            self.store.reserve("BAY-1", "EV-2",
                               "2027-01-01T08:15:00Z", "2027-01-01T08:45:00Z")

    def test_half_open_adjacency_allowed(self):
        self.store.reserve("BAY-1", "EV-1",
                           "2027-01-01T08:00:00Z", "2027-01-01T08:30:00Z")
        record = self.store.reserve("BAY-1", "EV-2",
                                    "2027-01-01T08:30:00Z", "2027-01-01T09:00:00Z")
        self.assertEqual(record["status"], "confirmed")

    def test_earlier_window_after_later_booking_allowed(self):
        self.store.reserve("BAY-1", "EV-1",
                           "2027-01-01T08:30:00Z", "2027-01-01T09:00:00Z")
        record = self.store.reserve("BAY-1", "EV-2",
                                    "2027-01-01T08:00:00Z", "2027-01-01T08:30:00Z")
        self.assertEqual(record["status"], "confirmed")

    def test_other_bay_same_window_allowed(self):
        self.store.reserve("BAY-1", "EV-1",
                           "2027-01-01T08:00:00Z", "2027-01-01T08:30:00Z")
        record = self.store.reserve("BAY-2", "EV-2",
                                    "2027-01-01T08:00:00Z", "2027-01-01T08:30:00Z")
        self.assertEqual(record["bay_id"], "BAY-2")

    def test_cancel_frees_bay(self):
        record = self.store.reserve("BAY-1", "EV-1",
                                    "2027-01-01T08:00:00Z", "2027-01-01T08:30:00Z")
        self.assertTrue(self.store.cancel(record["reservation_id"]))
        again = self.store.reserve("BAY-1", "EV-2",
                                   "2027-01-01T08:00:00Z", "2027-01-01T08:30:00Z")
        self.assertEqual(again["status"], "confirmed")
        self.assertFalse(self.store.cancel("RES-9999"))

    def test_invalid_window_and_bay_rejected(self):
        with self.assertRaises(ValueError):
            self.store.reserve("BAY-1", "EV-1",
                               "2027-01-01T08:30:00Z", "2027-01-01T08:30:00Z")
        with self.assertRaises(ValueError):
            self.store.reserve("BAY-9", "EV-1",
                               "2027-01-01T08:00:00Z", "2027-01-01T08:30:00Z")

    def test_sixteen_parallel_dispatches_one_winner(self):
        def attempt(i):
            try:
                self.store.reserve("BAY-1", "EV-%02d" % i,
                                   "2027-01-01T08:00:00Z", "2027-01-01T08:30:00Z")
                return "created"
            except BayConflict:
                return "conflict"

        with ThreadPoolExecutor(max_workers=16) as pool:
            outcomes = list(pool.map(attempt, range(16)))
        self.assertEqual(outcomes.count("created"), 1)
        self.assertEqual(outcomes.count("conflict"), 15)
        self.assertEqual(len(self.store.list_reservations("BAY-1")), 1)

    def test_postgres_store_maps_exclusion_violation(self):
        from app.charger_scheduler import PostgresBayStore

        class FakeCursor:
            def execute(self, sql, params):
                raise RuntimeError("conflicting key value violates exclusion constraint")

        class FakeConn:
            def cursor(self):
                return FakeCursor()

            def commit(self):
                pass

            def rollback(self):
                pass

            def close(self):
                pass

        store = PostgresBayStore(lambda: FakeConn())
        self.assertIn("bay_reservations", PostgresBayStore.INSERT_SQL)
        with self.assertRaises(BayConflict):
            store.reserve("BAY-1", "EV-1",
                          "2027-01-01T08:00:00Z", "2027-01-01T08:30:00Z")


class DispatchApiTests(unittest.TestCase):
    def setUp(self):
        self.graph = build_graph()
        self.store = BayStore(["BAY-N005", "BAY-N015"])

    def test_v1_manifest_byte_identical(self):
        body = v1_dispatch(self.graph, "N000", "N179", 260)
        self.assertEqual(canonical_json(body), EXPECTED_V1_CANONICAL)

    def test_v1_endpoint_matches_direct_call(self):
        status, body = handle_request(
            "POST", "/api/v1/dispatch",
            {"origin": "N000", "destination": "N179", "parcel_mass_kg": 260},
            self.graph, self.store)
        self.assertEqual(status, 200)
        self.assertEqual(canonical_json(body), EXPECTED_V1_CANONICAL)

    def test_energy_endpoint_floor_breach_is_422(self):
        status, body = handle_request(
            "POST", "/api/v1/energy/estimate",
            {"distance_km": 48.6, "grade_pct": 0.0, "parcel_mass_kg": 0.0,
             "battery_kwh": 40.0, "start_soc_pct": 35.0},
            self.graph, self.store)
        self.assertEqual(status, 422)
        self.assertEqual(body["error"], "soc_floor_breach")

    def test_energy_endpoint_success_values(self):
        status, body = handle_request(
            "POST", "/api/v1/energy/estimate",
            {"distance_km": 50.0, "grade_pct": 4.0, "parcel_mass_kg": 500.0,
             "battery_kwh": 60.0, "start_soc_pct": 80.0},
            self.graph, self.store)
        self.assertEqual(status, 200)
        self.assertEqual(body["energy_kwh"], 13.45)

    def test_reserve_endpoint_201_then_409(self):
        payload = {"bay_id": "BAY-N005", "vehicle_id": "EV-1",
                   "arrive_ts": "2027-01-01T08:00:00Z",
                   "depart_ts": "2027-01-01T08:30:00Z"}
        status, _body = handle_request("POST", "/api/v2/chargers/reserve",
                                       payload, self.graph, self.store)
        self.assertEqual(status, 201)
        payload2 = dict(payload, vehicle_id="EV-2")
        status, body = handle_request("POST", "/api/v2/chargers/reserve",
                                      payload2, self.graph, self.store)
        self.assertEqual(status, 409)
        self.assertEqual(body["error"], "bay_conflict")

    def test_v2_dispatch_fields_consistent_with_router(self):
        payload = {"origin": "N000", "destination": "N179", "battery_kwh": 30.0,
                   "start_soc_pct": 45.0, "parcel_mass_kg": 720.0}
        status, body = handle_request("POST", "/api/v2/dispatch", payload,
                                      self.graph, self.store)
        self.assertEqual(status, 200)
        self.assertEqual(body["api_version"], "v2")
        self.assertEqual(body["vehicle_type"], "EV")
        self.assertGreaterEqual(len(body["charging_stops"]), 1)
        self.assertGreaterEqual(body["arrival_soc_pct"], 15.0)
        plan = plan_ev_route(self.graph, "N000", "N179", 30.0, 45.0, 720.0)
        self.assertEqual(body["energy_kwh"], plan["energy_kwh"])
        self.assertEqual(body["arrival_soc_pct"], plan["arrival_soc_pct"])
        self.assertAlmostEqual(body["eta_minutes"],
                               body["drive_minutes"] + body["charge_minutes"], delta=0.002)

    def test_unknown_route_404_and_missing_field_422(self):
        status, _ = handle_request("POST", "/api/v9/nope", {}, self.graph, self.store)
        self.assertEqual(status, 404)
        status, body = handle_request("POST", "/api/v1/dispatch",
                                      {"origin": "N000"}, self.graph, self.store)
        self.assertEqual(status, 422)
        self.assertEqual(body["error"], "missing_field")


class FixtureAndSchemaTests(unittest.TestCase):
    def test_seeded_graph_shape_and_hash(self):
        graph = build_graph()
        self.assertEqual(len(graph["nodes"]), 180)
        self.assertEqual(len(graph["chargers"]), 18)
        self.assertEqual(len(graph["manifests"]), 60)
        self.assertEqual(graph_sha256(graph), EXPECTED_GRAPH_SHA256)
        self.assertEqual(graph_sha256(build_graph()), EXPECTED_GRAPH_SHA256)

    def test_schema_has_exclusion_constraint(self):
        schema = (ROOT / "db" / "init" / "001_fleet_schema.sql").read_text(encoding="utf-8")
        self.assertIn("btree_gist", schema)
        self.assertIn("EXCLUDE USING gist", schema)
        self.assertIn("tstzrange(arrive_ts, depart_ts, '[)')", schema)
        self.assertIn("NUMERIC(8, 3)", schema)


if __name__ == "__main__":
    unittest.main()
