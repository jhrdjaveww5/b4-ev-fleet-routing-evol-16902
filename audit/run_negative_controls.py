"""Negative controls: weakened variants of the reference must fail tests.

Each control edits one behaviour of the reference implementation in an
isolated copy, records the edit as a patch under audit/negative_controls,
and runs the behaviour suite. A control is rejected only when the suite
exits non-zero.
"""

import argparse
import difflib
import json
import pathlib
import shutil
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from harness import ROOT, apply_patch, fresh_copy, run_tests  # noqa: E402

CONTROLS = [
    ("ignore_grade", "environment/app/energy_model.py",
     "GRADE_KWH_PER_KM_PER_PCT = 0.011", "GRADE_KWH_PER_KM_PER_PCT = 0.0",
     "Energy model ignores road grade"),
    ("soc_floor_removed", "environment/app/energy_model.py",
     "SOC_FLOOR_PCT = 15.0", "SOC_FLOOR_PCT = 5.0",
     "SoC floor lowered so breaching legs pass"),
    ("double_book_bays", "environment/app/charger_scheduler.py",
     "return a_start < b_end and b_start < a_end", "return False",
     "Bay overlap check disabled so windows collide"),
    ("no_charger_detour", "environment/app/ev_router.py",
     "if power_kw > 0 and soc < MAX_SOC_PCT - 1e-9:", "if False:",
     "Router never charges, so range-constrained trips fail"),
    ("v1_manifest_drift", "environment/app/dispatch_api.py",
     "FUEL_LITRES_PER_KM = 0.082", "FUEL_LITRES_PER_KM = 0.090",
     "V1 ICE manifest values drift from the frozen contract"),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default="")
    args = parser.parse_args()
    out_dir = pathlib.Path(args.out_dir) if args.out_dir else ROOT / "audit"
    results = []
    patch_dir = out_dir / "negative_controls"
    patch_dir.mkdir(parents=True, exist_ok=True)
    for name, rel, find, replace, description in CONTROLS:
        tmp, repo = fresh_copy()
        try:
            apply_patch(repo, "solution/reference.patch")
            target = repo / rel
            original = target.read_text(encoding="utf-8")
            if find not in original:
                raise RuntimeError("control %s anchor missing" % name)
            weakened = original.replace(find, replace, 1)
            target.write_text(weakened, encoding="utf-8")
            diff = difflib.unified_diff(
                original.splitlines(keepends=True),
                weakened.splitlines(keepends=True),
                fromfile="a/" + rel, tofile="b/" + rel)
            (patch_dir / (name + ".patch")).write_text("".join(diff), encoding="utf-8")
            result = run_tests(repo, test_file="test_outputs.py")
            rejected = result["exit_code"] != 0
            results.append({
                "control": name, "description": description,
                "patch": "audit/negative_controls/%s.patch" % name,
                "exit_code": result["exit_code"],
                "tests_run": result["tests_run"],
                "duration_s": result["duration_s"],
                "rejected": rejected,
            })
            print("%s: exit=%d rejected=%s" % (name, result["exit_code"], rejected))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    report = {
        "controls": results,
        "total": len(results),
        "rejected": sum(1 for r in results if r["rejected"]),
    }
    lines = ["negative controls: %d/%d rejected" % (report["rejected"], report["total"])]
    for r in results:
        lines.append("%s exit_code=%d tests_run=%d duration_s=%.3f rejected=%s"
                     % (r["control"], r["exit_code"], r["tests_run"],
                        r["duration_s"], str(r["rejected"]).lower()))
    (out_dir / "negative_controls.txt").write_text(
        "\n".join(lines) + "\n", encoding="utf-8")
    (out_dir / "negative_controls.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if report["rejected"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
