"""Real mutation testing against the behaviour suite.

Each mutant is a single semantic edit to the reference implementation,
applied in an isolated copy and executed against tests/test_outputs.py.
A mutant is killed when the suite exits non-zero. The report records
measured durations only.
"""

import argparse
import json
import pathlib
import shutil
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from harness import ROOT, apply_patch, fresh_copy, run_tests  # noqa: E402

ENERGY = "environment/app/energy_model.py"
ROUTER = "environment/app/ev_router.py"
SCHEDULER = "environment/app/charger_scheduler.py"
DISPATCH = "environment/app/dispatch_api.py"
SEED = "environment/app/seed_roadgraph.py"

# id, file, find, replace, replace_all, description
MUTANTS = [
    ("MUT-01", ENERGY, "SOC_FLOOR_PCT = 15.0", "SOC_FLOOR_PCT = 10.0", False, "SoC floor lowered"),
    ("MUT-02", ENERGY, "BASE_KWH_PER_KM = 0.165", "BASE_KWH_PER_KM = 0.150", False, "Base drain reduced"),
    ("MUT-03", ENERGY, "GRADE_KWH_PER_KM_PER_PCT = 0.011", "GRADE_KWH_PER_KM_PER_PCT = 0.0", False, "Grade term removed"),
    ("MUT-04", ENERGY, "MASS_KWH_PER_KM_PER_100KG = 0.012", "MASS_KWH_PER_KM_PER_100KG = 0.0", False, "Mass term removed"),
    ("MUT-05", ENERGY, "MIN_FACTOR_KWH_PER_KM = 0.060", "MIN_FACTOR_KWH_PER_KM = 0.0", False, "Downhill factor floor removed"),
    ("MUT-06", ENERGY, 'Decimal("0.001")', 'Decimal("0.01")', False, "Rounding coarsened to two decimals"),
    ("MUT-07", ENERGY, "if arrival < SOC_FLOOR_PCT - 1e-9:", "if arrival <= SOC_FLOOR_PCT:", False, "Arrival exactly at floor rejected"),
    ("MUT-08", ENERGY, "if distance_km <= 0:", "if distance_km < 0:", False, "Zero distance accepted"),
    ("MUT-09", ENERGY, "start_soc_pct - energy / battery_kwh", "start_soc_pct + energy / battery_kwh", False, "Arrival SoC sign flipped"),
    ("MUT-10", ENERGY, "MAX_SOC_PCT = 90.0", "MAX_SOC_PCT = 70.0", False, "Charge cap lowered to 70 percent"),
    ("MUT-11", ROUTER, "gained_kwh / power_kw * 60.0", "gained_kwh / power_kw * 30.0", False, "Charge minutes halved"),
    ("MUT-12", ROUTER, 'edge["distance_km"] / edge["speed_kmh"] * 60.0', 'edge["distance_km"] / edge["speed_kmh"] * 50.0', False, "Drive minutes understated"),
    ("MUT-13", ROUTER, "if arrival_soc < SOC_FLOOR_PCT - 1e-9:", "if arrival_soc < SOC_FLOOR_PCT - 30.0:", False, "Router ignores SoC floor on edges"),
    ("MUT-14", ROUTER, "targets.add(min(MAX_SOC_PCT, SOC_FLOOR_PCT + need / battery_kwh * 100.0))", "pass", False, "Exact-need charge targets removed"),
    ("MUT-15", ROUTER, 'leg_energy_kwh(edge["distance_km"], edge["grade_pct"], parcel_mass_kg)',
     'leg_energy_kwh(edge["distance_km"], edge["grade_pct"], 0.0)', True, "Router ignores parcel mass"),
    ("MUT-16", ROUTER, "gained_kwh / power_kw", "gained_kwh / 30.0", False, "Charger power rating ignored"),
    ("MUT-17", SCHEDULER, "return a_start < b_end and b_start < a_end",
     "return a_start <= b_end and b_start <= a_end", False, "Half-open adjacency treated as overlap"),
    ("MUT-18", SCHEDULER, "return a_start < b_end and b_start < a_end",
     "return a_start < b_end", False, "Overlap check drops second comparison"),
    ("MUT-19", SCHEDULER, 'if existing["bay_id"] != bay_id:', "if False:", False, "Bay identity ignored in overlap check"),
    ("MUT-20", SCHEDULER, "return len(self._reservations) != before", "return True", False, "Cancel always reports success"),
    ("MUT-21", SCHEDULER, "if depart <= arrive:", "if depart < arrive:", False, "Zero-length window accepted"),
    ("MUT-22", SCHEDULER, "if bay_id not in self.bay_ids:", "if False:", False, "Unknown bay accepted"),
    ("MUT-23", DISPATCH, "FUEL_LITRES_PER_KM = 0.082", "FUEL_LITRES_PER_KM = 0.090", False, "V1 fuel factor drift"),
    ("MUT-24", DISPATCH, "hexdigest()[:12]", "hexdigest()[:8]", False, "V1 manifest id truncated"),
    ("MUT-25", DISPATCH, 'return 422, {"error": "soc_floor_breach"', 'return 200, {"error": "soc_floor_breach"', False, "SoC breach returns 200"),
    ("MUT-26", DISPATCH, 'return 409, {"error": "bay_conflict"', 'return 201, {"error": "bay_conflict"', False, "Bay conflict returns 201"),
    ("MUT-27", DISPATCH, 'return 404, {"error": "not_found"', 'return 200, {"error": "not_found"', False, "Unknown route returns 200"),
    ("MUT-28", DISPATCH, '"eta_minutes": plan["total_minutes"]', '"eta_minutes": plan["drive_minutes"]', False, "V2 eta omits charge minutes"),
    ("MUT-29", DISPATCH, '"arrival_soc_pct": plan["arrival_soc_pct"]', '"arrival_soc_pct": plan["energy_kwh"]', False, "V2 arrival SoC swapped with energy"),
    ("MUT-30", SEED, "CHARGER_EVERY = 10", "CHARGER_EVERY = 9", False, "Seeded charger count changed"),
    ("MUT-31", ENERGY, "SOC_FLOOR_PCT = 15.0", "SOC_FLOOR_PCT = 20.0", False, "SoC floor raised"),
    ("MUT-32", ROUTER, "if power_kw > 0 and soc < MAX_SOC_PCT - 1e-9:", "if power_kw > 120 and soc < MAX_SOC_PCT - 1e-9:", False, "Chargers at or below 120 kW ignored"),
    ("MUT-33", SCHEDULER, '"status": "confirmed"', '"status": "pending"', True, "Reservation status drift"),
    ("MUT-34", DISPATCH, '"vehicle_type": "EV"', '"vehicle_type": "ICE"', False, "V2 vehicle type drift"),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="")
    parser.add_argument("--out-dir", default="")
    args = parser.parse_args()
    started = time.perf_counter()
    base_tmp, base_repo = fresh_copy()
    results = []
    try:
        apply_patch(base_repo, "solution/reference.patch")
        for mutant_id, rel, find, replace, replace_all, description in MUTANTS:
            tmp, repo = fresh_copy()
            try:
                shutil.rmtree(repo)
                shutil.copytree(base_repo, repo)
                target = repo / rel
                text = target.read_text(encoding="utf-8")
                if find not in text:
                    results.append({"id": mutant_id, "description": description,
                                    "file": rel, "status": "anchor_missing",
                                    "killed": False, "exit_code": None,
                                    "duration_s": 0.0})
                    print("%s anchor_missing" % mutant_id)
                    continue
                target.write_text(
                    text.replace(find, replace) if replace_all
                    else text.replace(find, replace, 1), encoding="utf-8")
                result = run_tests(repo, test_file="test_outputs.py")
                killed = result["exit_code"] != 0
                results.append({"id": mutant_id, "description": description,
                                "file": rel,
                                "status": "killed" if killed else "survived",
                                "killed": killed,
                                "exit_code": result["exit_code"],
                                "tests_run": result["tests_run"],
                                "duration_s": result["duration_s"]})
                print("%s %s exit=%d" % (mutant_id, results[-1]["status"],
                                         result["exit_code"]))
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
    finally:
        shutil.rmtree(base_tmp, ignore_errors=True)
    killed = sum(1 for r in results if r["killed"])
    report = {
        "mutants": results,
        "total": len(results),
        "killed": killed,
        "survived": len(results) - killed,
        "kill_rate_pct": round(100.0 * killed / len(results), 2) if results else 0.0,
        "duration_s": round(time.perf_counter() - started, 3),
        "suite": "tests/test_outputs.py via python3 -m unittest",
    }
    out = pathlib.Path(args.out) if args.out else (
        pathlib.Path(args.out_dir) / "mutation_report.json"
        if args.out_dir else ROOT / "audit" / "mutation_report.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("mutants killed %d/%d (%.2f%%) in %.3fs"
          % (killed, len(results), report["kill_rate_pct"], report["duration_s"]))
    return 0 if report["kill_rate_pct"] >= 95.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
