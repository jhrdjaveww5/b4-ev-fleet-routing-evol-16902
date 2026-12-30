"""Shared helpers for audit scripts: isolated copies and test runs."""

import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]


def fresh_copy():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="evfleet-"))
    dest = tmp / "repo"
    shutil.copytree(
        ROOT, dest,
        ignore=shutil.ignore_patterns(
            ".git", "__pycache__", ".pytest_cache", ".ruff_cache"))
    return tmp, dest


def apply_patch(repo, patch_rel):
    patch = repo / patch_rel
    applier = repo / "solution" / "apply_patch.py"
    proc = subprocess.run(
        [sys.executable, str(applier), str(patch), str(repo)],
        cwd=repo, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError("applying %s failed: %s" % (patch_rel, proc.stderr[:400]))
    return proc


def run_tests(repo, pattern=None, test_file=None, timeout=300):
    cmd = [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"]
    if test_file:
        cmd += ["-p", test_file]
    if pattern:
        cmd += ["-k", pattern]
    cmd += ["-v"]
    started = time.perf_counter()
    env = dict(os.environ)
    for name in ("REQUIRE_LIVE_INFRA", "PGHOST", "REDIS_HOST",
                 "API_BASE_URL"):
        env.pop(name, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(cmd, cwd=repo, capture_output=True, text=True,
                          timeout=timeout, env=env)
    elapsed = time.perf_counter() - started
    output = proc.stdout + proc.stderr
    match = re.search(r"Ran (\d+) tests?", output)
    return {
        "command": " ".join(cmd),
        "exit_code": proc.returncode,
        "tests_run": int(match.group(1)) if match else 0,
        "duration_s": round(elapsed, 3),
        "output": output,
    }


def result_text(label, result):
    tail = "\n".join(result["output"].strip().splitlines()[-25:])
    return ("%s\ncommand: %s\nexit_code: %d\ntests_run: %d\nduration_s: %.3f\n"
            "output_tail:\n%s\n" % (label, result["command"], result["exit_code"],
                                    result["tests_run"], result["duration_s"], tail))
