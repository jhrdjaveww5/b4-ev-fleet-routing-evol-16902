"""Full offline verification for the EV fleet routing task package.

Runs, in isolated temporary copies where mutation is involved: nop
starting tree, oracle reference, alternative implementation, negative
controls, mutation testing, milestone replay, compose and SPDX checks,
the compliance scan, seeded graph reproducibility and the SHA256SUMS
check. Outputs go to the directory named by --out-dir; the default is
a temporary directory so the tree stays clean. Set the output
directory to audit to refresh the recorded artifacts, then regenerate
audit/SHA256SUMS. Live PostgreSQL, Redis and HTTP checks run through
docker compose run --rm verify.
"""

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from harness import ROOT, apply_patch, fresh_copy, result_text, run_tests  # noqa: E402

AUDIT = ROOT / "audit"
SENSITIVE_PATTERNS = [
    r"\bcph_[A-Za-z0-9_\-]{12,}\b",
    r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b",
    r"github_pat_[A-Za-z0-9_]{20,}",
    r"-----BEGIN (?:OPENSSH|RSA|EC|PRIVATE) KEY-----",
]


def scenario(name, patch, out_dir):
    tmp, repo = fresh_copy()
    try:
        if patch:
            apply_patch(repo, patch)
        result = run_tests(repo)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    (out_dir / ("%s_result.txt" % name)).write_text(
        result_text(name, result), encoding="utf-8")
    print("%s exit=%d tests=%d duration_s=%.3f"
          % (name, result["exit_code"], result["tests_run"],
             result["duration_s"]))
    return result


def run_script(name, extra_args):
    started = time.perf_counter()
    env = dict(os.environ)
    for key in ("REQUIRE_LIVE_INFRA", "PGHOST", "REDIS_HOST", "API_BASE_URL"):
        env.pop(key, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-B", str(AUDIT / name)] + extra_args, cwd=ROOT,
        capture_output=True, text=True, timeout=900, env=env)
    duration = round(time.perf_counter() - started, 3)
    print("%s exit=%d duration_s=%.3f" % (name, proc.returncode, duration))
    if proc.returncode != 0:
        print(proc.stdout[-3000:])
        print(proc.stderr[-3000:])
    return {"script": name, "exit_code": proc.returncode,
            "duration_s": duration,
            "stdout_tail": proc.stdout.strip().splitlines()[-3:]}


def sensitive_scan(out_dir):
    import re

    patterns = [re.compile(p) for p in SENSITIVE_PATTERNS]
    hits = []
    scanned = 0
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(
                part in (".git", "__pycache__") for part in path.parts):
            continue
        if path.suffix not in (".py", ".md", ".txt", ".json", ".jsonl",
                               ".yaml", ".yml", ".sh", ".sql", ".patch"):
            continue
        scanned += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in patterns:
            if pattern.search(text):
                hits.append(str(path.relative_to(ROOT)))
    lines = [
        "sensitive material scan",
        "files_scanned: %d" % scanned,
        "sensitive_pattern_hits: %d %s" % (len(hits), hits),
        "result: %s" % ("pass" if not hits else "fail"),
    ]
    (out_dir / "sensitive_scan.txt").write_text(
        "\n".join(lines) + "\n", encoding="utf-8")
    return not hits


def repro_hashes(out_dir):
    hashes = []
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for _ in range(2):
        proc = subprocess.run(
            [sys.executable, "-B", "-c",
             "import sys; sys.path.insert(0, 'environment');"
             "from app.seed_roadgraph import build_graph, graph_sha256;"
             "print(graph_sha256(build_graph()))"],
            cwd=ROOT, capture_output=True, text=True, timeout=60, env=env)
        hashes.append(proc.stdout.strip())
    identical = len(set(hashes)) == 1 and bool(hashes[0])
    (out_dir / "repro_hashes.txt").write_text(
        "seeded graph sha256 run1: %s\nseeded graph sha256 run2: %s\n"
        "identical: %s\n"
        % (hashes[0], hashes[1], str(identical).lower()), encoding="utf-8")
    print("graph hash identical=%s %s" % (identical, hashes[0]))
    return hashes[0], identical


def sha256_check(out_dir):
    manifest = AUDIT / "SHA256SUMS"
    entries = []
    bad = []
    if manifest.is_file():
        for line in manifest.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            digest, _, rel = line.partition("  ")
            entries.append(rel)
            path = ROOT / rel
            if not path.is_file() or hashlib.sha256(
                    path.read_bytes()).hexdigest() != digest:
                bad.append(rel)
    ok = bool(entries) and not bad
    (out_dir / "sha256_result.txt").write_text(
        "sha256 manifest files_listed=%d mismatches=%d %s\n"
        % (len(entries), len(bad), bad), encoding="utf-8")
    print("sha256 manifest ok=%s files=%d" % (ok, len(entries)))
    return ok, len(entries)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default="")
    parser.add_argument("--skip-sha", action="store_true")
    args = parser.parse_args()
    out_dir = pathlib.Path(args.out_dir) if args.out_dir else pathlib.Path(
        tempfile.mkdtemp(prefix="evfleet-verify-"))
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    print("verify output: %s" % out_dir)
    started = time.perf_counter()
    nop = scenario("nop", None, out_dir)
    oracle = scenario("oracle", "solution/reference.patch", out_dir)
    alt = scenario("alt_impl", "solution/alt_impl.patch", out_dir)
    negative = run_script(
        "run_negative_controls.py", ["--out-dir", str(out_dir)])
    mutants = run_script("run_mutants.py", ["--out-dir", str(out_dir)])
    milestones = run_script(
        "verify_milestones.py", ["--out-dir", str(out_dir)])
    compose = run_script("check_compose.py", ["--out-dir", str(out_dir)])
    spdx = run_script("check_spdx.py", ["--out-dir", str(out_dir)])
    compliance = run_script(
        "compliance_scan.py", ["--out-dir", str(out_dir)])
    sensitive_ok = sensitive_scan(out_dir)
    graph_hash, repro_ok = repro_hashes(out_dir)
    if args.skip_sha or os.environ.get("SKIP_SHA") == "1":
        sha_ok, sha_files = True, 0
        print("sha256 manifest: skipped")
    else:
        sha_ok, sha_files = sha256_check(out_dir)

    mutation = json.loads(
        (out_dir / "mutation_report.json").read_text(encoding="utf-8"))
    negative_report = json.loads(
        (out_dir / "negative_controls.json").read_text(encoding="utf-8"))
    milestone_report = json.loads(
        (out_dir / "milestones_report.json").read_text(encoding="utf-8"))
    compliance_report = json.loads(
        (out_dir / "compliance_report.json").read_text(encoding="utf-8"))

    checks = {
        "nop_fails": nop["exit_code"] != 0,
        "oracle_passes": oracle["exit_code"] == 0,
        "alt_impl_passes": alt["exit_code"] == 0,
        "negative_controls_rejected": negative["exit_code"] == 0
            and negative_report["rejected"] == negative_report["total"],
        "mutation_kill_rate_at_least_95": mutants["exit_code"] == 0
            and mutation["kill_rate_pct"] >= 95.0
            and mutation["total"] >= 30,
        "milestones_replay": milestones["exit_code"] == 0
            and milestone_report["all_passed"],
        "compose_checks": compose["exit_code"] == 0,
        "spdx_checks": spdx["exit_code"] == 0,
        "compliance_scan": compliance["exit_code"] == 0
            and compliance_report["ok"],
        "sensitive_scan": sensitive_ok,
        "graph_reproducible": repro_ok,
        "sha256_manifest": sha_ok,
    }
    summary = {
        "version": "3.0.0",
        "checks": checks,
        "nop": {"exit_code": nop["exit_code"],
                "tests_run": nop["tests_run"],
                "duration_s": nop["duration_s"]},
        "oracle": {"exit_code": oracle["exit_code"],
                   "tests_run": oracle["tests_run"],
                   "duration_s": oracle["duration_s"]},
        "alt_impl": {"exit_code": alt["exit_code"],
                     "tests_run": alt["tests_run"],
                     "duration_s": alt["duration_s"]},
        "negative_controls": {"rejected": negative_report["rejected"],
                              "total": negative_report["total"]},
        "mutation": {"killed": mutation["killed"],
                     "total": mutation["total"],
                     "kill_rate_pct": mutation["kill_rate_pct"],
                     "duration_s": mutation["duration_s"]},
        "compliance": {
            "src_files": compliance_report["src_files"],
            "src_bytes": compliance_report["src_bytes"],
            "orphan_modules": compliance_report["orphan_modules"],
            "duplicate_line_rate": compliance_report["duplicate_line_rate"],
            "patch_similarity": compliance_report["patch_similarity"],
        },
        "graph_sha256": graph_hash,
        "sha256_files": sha_files,
        "duration_s": round(time.perf_counter() - started, 3),
    }
    (out_dir / "verify_summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    all_ok = all(checks.values())
    print("verify_all %s" % ("PASS" if all_ok else "FAIL"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
