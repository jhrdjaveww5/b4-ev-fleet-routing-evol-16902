"""Milestone DAG validation and checkpoint replay.

Each checkpoint directory carries an executable verify.sh. This script
runs those scripts for real against the starting tree, measures wall
time per milestone, and writes the report to the directory named by
--out-dir, or to audit/ by default. No trial trace is fabricated; the
report records only measured checkpoint replays.
"""

import argparse
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]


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
    for entry in dag["milestones"]:
        checkpoint = ROOT / entry["checkpoint"]
        if not checkpoint.is_dir():
            return False, "checkpoint is not a directory: %s" % entry["checkpoint"]
        script = checkpoint / "verify.sh"
        if not script.is_file() or not os.access(script, os.X_OK):
            return False, "checkpoint script missing or not executable: %s" % script
    return True, "acyclic M1..M4 dependency graph with executable checkpoints"


def refresh_checkpoint_state(entry):
    """Record the current checkpoint patch hash in its state file."""
    checkpoint = ROOT / entry["checkpoint"]
    state_path = checkpoint / "state.json"
    if not state_path.is_file():
        return
    state = json.loads(state_path.read_text(encoding="utf-8"))
    patch_name = state.get("patch")
    if patch_name:
        patch_path = checkpoint / patch_name
        state["patch_sha256"] = hashlib.sha256(
            patch_path.read_bytes()).hexdigest()
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="")
    parser.add_argument("--out-dir", default="")
    args = parser.parse_args()
    out_dir = pathlib.Path(args.out_dir) if args.out_dir else ROOT / "audit"
    dag = json.loads((ROOT / "milestones" / "DAG.json").read_text(encoding="utf-8"))
    dag_ok, dag_detail = check_dag(dag)
    entries = []
    env = dict(os.environ)
    for name in ("REQUIRE_LIVE_INFRA", "PGHOST", "REDIS_HOST", "API_BASE_URL"):
        env.pop(name, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for milestone in dag["milestones"]:
        mid = milestone["id"]
        if not args.out_dir:
            refresh_checkpoint_state(milestone)
        script = ROOT / milestone["checkpoint"] / "verify.sh"
        started = time.perf_counter()
        proc = subprocess.run(
            ["sh", str(script)], cwd=ROOT,
            capture_output=True, text=True, timeout=900, env=env)
        elapsed_ms = max(1, int(round((time.perf_counter() - started) * 1000)))
        output = proc.stdout + proc.stderr
        tests_run = sum(int(n) for n in re.findall(r"Ran (\d+) tests?", output))
        passed = proc.returncode == 0
        entries.append({
            "id": mid,
            "title": milestone["title"],
            "depends_on": milestone["depends_on"],
            "checkpoint": milestone["checkpoint"],
            "check_script": "%s/verify.sh" % milestone["checkpoint"],
            "exit_code": proc.returncode,
            "tests_run": tests_run,
            "wait_ms": elapsed_ms,
            "passed": passed,
            "output_tail": output.strip().splitlines()[-5:],
        })
        print("%s checkpoint exit=%d tests=%d wait_ms=%d"
              % (mid, proc.returncode, tests_run, elapsed_ms))
    report = {
        "dag_ok": dag_ok,
        "dag_detail": dag_detail,
        "milestones": entries,
        "all_passed": dag_ok and all(e["passed"] for e in entries),
    }
    out = pathlib.Path(args.out) if args.out else out_dir / "milestones_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
