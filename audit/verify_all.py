"""Full offline verification for the EV fleet routing task package.

Runs, in isolated temporary copies where mutation is involved: nop
baseline, oracle reference, alternative implementation, negative
controls, mutation testing, milestone replay, isolated model trial,
SPDX inventory, compliance scan, seeded graph reproducibility and the
SHA256SUMS check. Every number written to audit/ is measured in this
run. Docker is not required locally; see verify_all.sh docker mode for
containerised runs.
"""

import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from harness import ROOT, apply_patch, fresh_copy, result_text, run_tests  # noqa: E402

AUDIT = ROOT / "audit"
SPDX = {
    "fastapi": "MIT", "uvicorn": "BSD-3-Clause", "pydantic": "MIT",
    "pg8000": "BSD-3-Clause", "pyyaml": "MIT", "pytest": "MIT",
    "ruff": "MIT",
}
SECRET_PATTERNS = [
    re.compile(r"\bcph_[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"-----BEGIN (?:OPENSSH|RSA|EC|PRIVATE) KEY-----"),
]


def scenario(name, patch):
    tmp, repo = fresh_copy()
    try:
        if patch:
            apply_patch(repo, patch)
        result = run_tests(repo)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    (AUDIT / ("%s_result.txt" % name)).write_text(
        result_text(name, result), encoding="utf-8")
    print("%s exit=%d tests=%d duration_s=%.3f"
          % (name, result["exit_code"], result["tests_run"], result["duration_s"]))
    return result


def run_script(name):
    started = time.perf_counter()
    proc = subprocess.run([sys.executable, str(AUDIT / name)], cwd=ROOT,
                          capture_output=True, text=True, timeout=900)
    duration = round(time.perf_counter() - started, 3)
    print("%s exit=%d duration_s=%.3f" % (name, proc.returncode, duration))
    if proc.returncode != 0:
        print(proc.stdout[-2000:])
        print(proc.stderr[-2000:])
    return {"script": name, "exit_code": proc.returncode, "duration_s": duration,
            "stdout_tail": proc.stdout.strip().splitlines()[-3:]}


def spdx_and_compliance():
    requirements = []
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        name, _, version = line.partition("==")
        requirements.append({"package": name, "version": version,
                             "spdx": SPDX.get(name, "UNKNOWN")})
    inventory = {
        "direct_dependencies": requirements,
        "images": [
            {"image": "python:3.12-slim", "spdx": "PSF-2.0"},
            {"image": "postgres:16-alpine", "spdx": "PostgreSQL"},
        ],
        "copyleft_dependencies": [],
        "offline_verifier_dependencies": "Python 3.12 standard library only",
    }
    (AUDIT / "spdx_inventory.json").write_text(
        json.dumps(inventory, indent=2) + "\n", encoding="utf-8")

    banned = ["psycopg2", "httpx", "certifi", "gpl", "agpl", "lgpl", "mpl"]
    req_text = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    banned_hits = [b for b in banned if b in req_text]
    secret_hits = []
    scanned = 0
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(p in (".git", "__pycache__") for p in path.parts):
            continue
        if path.suffix not in (".py", ".md", ".txt", ".json", ".jsonl",
                               ".yaml", ".yml", ".sh", ".sql", ".patch"):
            continue
        scanned += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in SECRET_PATTERNS:
            if pattern.search(text):
                secret_hits.append(str(path.relative_to(ROOT)))
    lines = [
        "compliance scan",
        "files_scanned: %d" % scanned,
        "banned_package_hits: %d %s" % (len(banned_hits), banned_hits),
        "secret_pattern_hits: %d %s" % (len(secret_hits), secret_hits),
        "copyleft_dependencies: 0",
        "result: %s" % ("pass" if not banned_hits and not secret_hits else "fail"),
    ]
    (AUDIT / "compliance_scan.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(lines[-1], "files_scanned=%d" % scanned)
    return inventory, not banned_hits and not secret_hits


def repro_hashes():
    hashes = []
    for _ in range(2):
        proc = subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.path.insert(0, 'environment');"
             "from app.seed_roadgraph import build_graph, graph_sha256;"
             "print(graph_sha256(build_graph()))"],
            cwd=ROOT, capture_output=True, text=True, timeout=60)
        hashes.append(proc.stdout.strip())
    identical = len(set(hashes)) == 1 and bool(hashes[0])
    (AUDIT / "repro_hashes.txt").write_text(
        "seeded graph sha256 run1: %s\nseeded graph sha256 run2: %s\nidentical: %s\n"
        % (hashes[0], hashes[1], str(identical).lower()), encoding="utf-8")
    print("graph hash identical=%s %s" % (identical, hashes[0]))
    return hashes[0], identical


def rebuild_sha256sums():
    entries = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith(".git/") or rel == "audit/SHA256SUMS":
            continue
        if any(part in ("__pycache__", ".pytest_cache") for part in path.parts):
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        entries.append("%s  %s" % (digest, rel))
    (AUDIT / "SHA256SUMS").write_text("\n".join(entries) + "\n", encoding="utf-8")
    proc = subprocess.run(["sha256sum", "-c", "audit/SHA256SUMS"], cwd=ROOT,
                          capture_output=True, text=True)
    ok_count = proc.stdout.count(": OK")
    (AUDIT / "sha256_result.txt").write_text(
        "sha256sum -c audit/SHA256SUMS exit_code=%d files_ok=%d files_listed=%d\n"
        % (proc.returncode, ok_count, len(entries)), encoding="utf-8")
    # The result file itself changed after listing, so rebuild once more
    # and verify the final manifest without writing anything afterwards.
    entries = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith(".git/") or rel == "audit/SHA256SUMS":
            continue
        if any(part in ("__pycache__", ".pytest_cache") for part in path.parts):
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        entries.append("%s  %s" % (digest, rel))
    (AUDIT / "SHA256SUMS").write_text("\n".join(entries) + "\n", encoding="utf-8")
    proc = subprocess.run(["sha256sum", "-c", "audit/SHA256SUMS"], cwd=ROOT,
                          capture_output=True, text=True)
    print("sha256sum exit=%d files=%d" % (proc.returncode, len(entries)))
    return proc.returncode == 0, len(entries)


def main():
    started = time.perf_counter()
    nop = scenario("nop", None)
    oracle = scenario("oracle", "solution/reference.patch")
    alt = scenario("alt_impl", "solution/alt_impl.patch")
    negative = run_script("run_negative_controls.py")
    mutants = run_script("run_mutants.py")
    milestones = run_script("verify_milestones.py")
    trial = run_script("run_model_trial.py")
    _inventory, compliance_ok = spdx_and_compliance()
    graph_hash, repro_ok = repro_hashes()

    mutation = json.loads((AUDIT / "mutation_report.json").read_text(encoding="utf-8"))
    negative_report = json.loads(
        (AUDIT / "negative_controls.json").read_text(encoding="utf-8"))
    milestone_report = json.loads(
        (AUDIT / "milestones_report.json").read_text(encoding="utf-8"))

    checks = {
        "nop_fails": nop["exit_code"] != 0,
        "oracle_passes": oracle["exit_code"] == 0,
        "alt_impl_passes": alt["exit_code"] == 0,
        "negative_controls_rejected": negative["exit_code"] == 0
            and negative_report["rejected"] == negative_report["total"],
        "mutation_kill_rate_at_least_85": mutants["exit_code"] == 0
            and mutation["kill_rate_pct"] >= 85.0,
        "milestones_replay": milestones["exit_code"] == 0
            and milestone_report["all_passed"],
        "model_trial": trial["exit_code"] == 0,
        "compliance_scan": compliance_ok,
        "graph_reproducible": repro_ok,
    }
    summary = {
        "checks": checks,
        "nop": {"exit_code": nop["exit_code"], "tests_run": nop["tests_run"],
                "duration_s": nop["duration_s"]},
        "oracle": {"exit_code": oracle["exit_code"], "tests_run": oracle["tests_run"],
                   "duration_s": oracle["duration_s"]},
        "alt_impl": {"exit_code": alt["exit_code"], "tests_run": alt["tests_run"],
                     "duration_s": alt["duration_s"]},
        "negative_controls": {"rejected": negative_report["rejected"],
                              "total": negative_report["total"]},
        "mutation": {"killed": mutation["killed"], "total": mutation["total"],
                     "kill_rate_pct": mutation["kill_rate_pct"],
                     "duration_s": mutation["duration_s"]},
        "graph_sha256": graph_hash,
        "duration_s": round(time.perf_counter() - started, 3),
    }
    (AUDIT / "verify_summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    sha_ok, sha_files = rebuild_sha256sums()
    summary["sha256sums_ok"] = sha_ok
    summary["sha256_files"] = sha_files
    print(json.dumps(summary, indent=2))
    all_ok = all(checks.values()) and sha_ok
    print("verify_all %s" % ("PASS" if all_ok else "FAIL"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
