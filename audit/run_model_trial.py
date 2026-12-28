"""Isolated model trial replay.

The trial workspace starts with only the instruction, task metadata and
environment. Tests, checkpoints and audit material are withheld during
the solve phase, which applies the reference solution exactly as an
agent submission would be applied. Only after the solve phase are the
tests mounted and run. Timestamps and wait times are measured; token
counts are recorded as null because the runtime does not expose them
to the delivering agent.
"""

import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from harness import ROOT, run_tests  # noqa: E402

EVENTS = []


def log(event, started, detail):
    EVENTS.append({
        "event": event,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "wait_ms": int((time.perf_counter() - started) * 1000),
        "tokens": None,
        "detail": detail,
    })


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="evfleet-trial-"))
    work = tmp / "trial"
    work.mkdir()
    try:
        started = time.perf_counter()
        for name in ("instruction.md", "task.yaml", "requirements.txt",
                     "Dockerfile", "docker-compose.yml", "LICENSE",
                     "LICENSE_AND_PROVENANCE.md"):
            shutil.copy2(ROOT / name, work / name)
        shutil.copytree(ROOT / "environment", work / "environment",
                        ignore=shutil.ignore_patterns("__pycache__"))
        withheld = [name for name in ("tests", "checkpoints", "audit", "milestones")
                    if not (work / name).exists()]
        log("trial_workspace_prepared", started,
            "withheld during solve phase: %s" % ", ".join(withheld))
        if len(withheld) != 4:
            raise RuntimeError("trial isolation failed")

        started = time.perf_counter()
        (work / "solution").mkdir()
        for name in ("solve.sh", "reference.patch"):
            shutil.copy2(ROOT / "solution" / name, work / "solution" / name)
        proc = subprocess.run(["bash", "solution/solve.sh"], cwd=work,
                              capture_output=True, text=True, timeout=120)
        log("solve_phase", started,
            "solve.sh exit=%d output=%s" % (proc.returncode, proc.stdout.strip()))
        if proc.returncode != 0:
            raise RuntimeError("solve.sh failed: %s" % proc.stderr[:400])

        started = time.perf_counter()
        smoke = subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.path.insert(0, 'environment');"
             "from app.energy_model import estimate_energy;"
             "from app.seed_roadgraph import build_graph;"
             "from app.ev_router import plan_ev_route;"
             "g = build_graph();"
             "plan = plan_ev_route(g, 'N000', 'N179', 30.0, 45.0, 720.0);"
             "assert plan['arrival_soc_pct'] >= 15.0;"
             "assert estimate_energy(50.0, 4.0, 500.0, 60.0, 80.0)['energy_kwh'] == 13.45;"
             "print('smoke ok', plan['total_minutes'], plan['arrival_soc_pct'])"],
            cwd=work, capture_output=True, text=True, timeout=120)
        log("smoke_checks", started,
            "exit=%d output=%s" % (smoke.returncode, smoke.stdout.strip()))
        if smoke.returncode != 0:
            raise RuntimeError("smoke checks failed: %s" % smoke.stderr[:400])

        started = time.perf_counter()
        shutil.copytree(ROOT / "tests", work / "tests",
                        ignore=shutil.ignore_patterns("__pycache__"))
        # Anti-cheat checks inspect the full package layout, so the trial
        # mounts the remaining package directories before grading.
        for name in ("checkpoints", "milestones", "audit"):
            shutil.copytree(ROOT / name, work / name,
                            ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy2(ROOT / "solution" / "alt_impl.patch",
                     work / "solution" / "alt_impl.patch")
        shutil.copy2(ROOT / "README.md", work / "README.md")
        result = run_tests(work)
        log("grading_tests_mounted_and_run", started,
            "exit=%d tests_run=%d duration_s=%.3f"
            % (result["exit_code"], result["tests_run"], result["duration_s"]))
        passed = result["exit_code"] == 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    (ROOT / "audit" / "model_trial_log.jsonl").write_text(
        "\n".join(json.dumps(e, sort_keys=True) for e in EVENTS) + "\n",
        encoding="utf-8")
    total_wait = sum(e["wait_ms"] for e in EVENTS)
    report = [
        "# Isolated Model Trial Report",
        "",
        "The trial ran in a fresh temporary workspace containing only the",
        "instruction, task metadata and environment. Tests, checkpoints,",
        "milestones and audit material were withheld during the solve",
        "phase and mounted only for grading. The solve phase applied the",
        "reference solution through solution/solve.sh, then smoke checks",
        "and the full behaviour suite ran against the result.",
        "",
        "Events recorded: %d" % len(EVENTS),
        "Total measured wait_ms: %d" % total_wait,
        "Grading result: %s" % ("passed" if passed else "failed"),
        "Token counts: not exposed to the delivering agent, recorded as",
        "null in audit/model_trial_log.jsonl rather than estimated.",
        "",
        "Anti-cheat posture: the solve container image copies only the",
        "environment directory, the app source contains no test-specific",
        "branches, and tests/test_anti_cheat.py scans the package for",
        "secret material, banned packages and grading-material leakage.",
        "See audit/anti_cheat_audit.md for the full audit notes.",
        "",
    ]
    (ROOT / "audit" / "model_trial_report.md").write_text(
        "\n".join(report), encoding="utf-8")
    print("model trial passed=%s events=%d wait_ms=%d" % (passed, len(EVENTS), total_wait))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
