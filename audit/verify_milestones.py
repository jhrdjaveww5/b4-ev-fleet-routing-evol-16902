"""Milestone DAG validation and checkpoint replay.

Each checkpoint is replayed from the unmodified baseline in an isolated
copy: M1 runs the seeded graph and V1 tests, M2 the energy tests, M3
energy plus router tests, and M4 the full behaviour suite.
"""

import json
import pathlib
import shutil
import sys
from datetime import datetime, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from harness import ROOT, apply_patch, fresh_copy, run_tests  # noqa: E402

REPLAY = {
    "M1": (None, ["test_v1_manifest_byte_identical",
                  "test_seeded_graph_shape_and_hash"]),
    "M2": ("checkpoints/m2/m2.patch", ["EnergyModelTests"]),
    "M3": ("checkpoints/m3/m3.patch", ["EnergyModelTests", "RouterTests"]),
    "M4": ("checkpoints/m4/m4.patch", [None]),
}


def check_dag(dag):
    ids = [m["id"] for m in dag["milestones"]]
    if sorted(ids) != ["M1", "M2", "M3", "M4"]:
        return False, "milestone ids are not M1..M4"
    deps = {m["id"]: list(m["depends_on"]) for m in dag["milestones"]}
    visited, stack = set(), set()

    def visit(node):
        if node in stack:
            return False
        if node in visited:
            return True
        stack.add(node)
        for dep in deps.get(node, []):
            if dep not in deps or not visit(dep):
                return False
        stack.discard(node)
        visited.add(node)
        return True

    if not all(visit(node) for node in ids):
        return False, "dependency graph has a cycle or unknown node"
    return True, "acyclic M1..M4 dependency graph"


def main():
    dag = json.loads((ROOT / "milestones" / "DAG.json").read_text(encoding="utf-8"))
    dag_ok, dag_detail = check_dag(dag)
    entries = []
    trace_lines = []
    for milestone in dag["milestones"]:
        mid = milestone["id"]
        patch, patterns = REPLAY[mid]
        checkpoint_dir = ROOT / milestone["checkpoint"]
        files_ok = (checkpoint_dir / "README.md").is_file() and \
            (checkpoint_dir / "state.json").is_file()
        tmp, repo = fresh_copy()
        runs = []
        try:
            if patch:
                apply_patch(repo, patch)
            for pattern in patterns:
                result = run_tests(repo, pattern=pattern,
                                   test_file="test_outputs.py")
                runs.append({"pattern": pattern or "full suite",
                             "exit_code": result["exit_code"],
                             "tests_run": result["tests_run"],
                             "duration_s": result["duration_s"]})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        passed = files_ok and all(r["exit_code"] == 0 for r in runs)
        total_duration = round(sum(r["duration_s"] for r in runs), 3)
        entries.append({"id": mid, "title": milestone["title"],
                        "depends_on": milestone["depends_on"],
                        "checkpoint": milestone["checkpoint"],
                        "patch": patch, "checkpoint_files_ok": files_ok,
                        "runs": runs, "duration_s": total_duration,
                        "passed": passed})
        trace_lines.append({
            "milestone": mid,
            "event": "checkpoint_replay",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "duration_ms": int(total_duration * 1000),
            "wait_ms": int(total_duration * 1000),
            "steps": len(runs),
            "tests_run": sum(r["tests_run"] for r in runs),
            "tokens": None,
            "tokens_note": "token counts are not exposed to the delivering agent",
            "passed": passed,
        })
        print("%s replay passed=%s duration_s=%.3f" % (mid, passed, total_duration))
    report = {"dag_ok": dag_ok, "dag_detail": dag_detail, "milestones": entries,
              "all_passed": dag_ok and all(e["passed"] for e in entries)}
    (ROOT / "audit" / "milestones_report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (ROOT / "milestones" / "trace.jsonl").write_text(
        "\n".join(json.dumps(line, sort_keys=True) for line in trace_lines) + "\n",
        encoding="utf-8")
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
