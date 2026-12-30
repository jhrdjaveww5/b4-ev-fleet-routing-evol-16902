"""Compliance scan for module reachability and package hygiene.

The scan is read only unless --out-dir names a directory for the JSON
report. It checks static import reachability from the main entry
module, runtime function call coverage during one platform snapshot,
duplicate code and SQL files, duplicate line rate, banned punctuation
in the contract documents, fake trial artifacts, checkpoint exit code
handling, patch similarity, and the fairness of the integrity check
allowlist.
"""

import argparse
import ast
import collections
import difflib
import hashlib
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENVIRONMENT = ROOT / "environment"
SOURCE = ENVIRONMENT / "app"


def module_name(path):
    relative = path.relative_to(ENVIRONMENT)
    parts = list(relative.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def imported_modules(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    current = module_name(path)
    package = current.rsplit(".", 1)[0] if "." in current else ""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module)
            for alias in node.names:
                found.add("%s.%s" % (node.module, alias.name))
        elif isinstance(node, ast.ImportFrom) and node.level:
            base_parts = package.split(".") if package else []
            keep = len(base_parts) - node.level + 1
            base = ".".join(base_parts[:keep]) if keep > 0 else ""
            target = ".".join(
                part for part in (base, node.module or "") if part)
            if target:
                found.add(target)
                for alias in node.names:
                    found.add("%s.%s" % (target, alias.name))
    return found


def static_orphans(sources):
    by_name = {module_name(path): path for path in sources}
    reachable = set()
    stack = ["fleet_routing"]
    while stack:
        name = stack.pop()
        if name in reachable or name not in by_name:
            continue
        reachable.add(name)
        for target in imported_modules(by_name[name]):
            parts = target.split(".")
            for size in range(len(parts), 0, -1):
                candidate = ".".join(parts[:size])
                if candidate in by_name:
                    stack.append(candidate)
                    break
    expected = {name for name in by_name if name != "app"}
    return sorted(expected - reachable), sorted(reachable)


def runtime_orphans(sources):
    sys.path.insert(0, str(ENVIRONMENT))
    called_files = set()
    source_text = str(ENVIRONMENT)

    def tracer(frame, event, arg):
        if event == "call":
            filename = frame.f_code.co_filename
            if filename.startswith(source_text):
                called_files.add(pathlib.Path(filename).resolve())
        return tracer

    import fleet_routing

    sys.settrace(tracer)
    try:
        fleet_routing.runtime_manifest()
    finally:
        sys.settrace(None)
    expected = {
        path.resolve() for path in sources if path.name != "__init__.py"
    }
    missing = sorted(
        str(path.relative_to(ENVIRONMENT))
        for path in expected - called_files)
    return missing


def duplicate_files():
    hashes = collections.defaultdict(list)
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(ROOT)
        if relative.parts[0] in (".git", "__pycache__"):
            continue
        if path.suffix not in (".py", ".sql", ".sh"):
            continue
        if path.stat().st_size == 0:
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        hashes[digest].append(str(relative))
    return sorted(group for group in hashes.values() if len(group) > 1)


def duplicate_line_rate(sources):
    lines = []
    for path in sources:
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped:
                lines.append(stripped)
    if not lines:
        return 0.0
    counts = collections.Counter(lines)
    duplicates = sum(count - 1 for count in counts.values() if count > 1)
    return round(duplicates / len(lines), 4)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default="")
    args = parser.parse_args()

    sources = sorted(ENVIRONMENT.glob("*.py")) + sorted(SOURCE.glob("*.py"))
    src_bytes = sum(path.stat().st_size for path in sources)
    orphans, reachable = static_orphans(sources)
    runtime_missing = runtime_orphans(sources)
    duplicates = duplicate_files()
    line_rate = duplicate_line_rate(sources)

    documents = {}
    for name in ("instruction.md", "README.md", "task.yaml",
                 "LICENSE_AND_PROVENANCE.md", "audit/spdx_inventory.json"):
        path = ROOT / name
        documents[name] = path.read_text(encoding="utf-8") if path.exists() else ""
    banned_punctuation = []
    for name, text in documents.items():
        for mark in ("\u2014", "\u2013", "\u2022", "\u2192"):
            if mark in text:
                banned_punctuation.append("%s:%04x" % (name, ord(mark)))
        if re.search(r"(?m)^- \*\*", text):
            banned_punctuation.append("%s:bold-label" % name)

    source_text = "\n".join(
        path.read_text(encoding="utf-8") for path in sources)
    fake_phrases = [
        phrase for phrase in (
            "No database " + "driver",
            "without a " + "server",
            "encode_" + "command",
            "decode_" + "simple_reply",
            "RE" + "SP encoding",
            "model_" + "trial",
        ) if phrase in source_text
    ]
    spoiler_phrases = [
        phrase for phrase in (
            "TODO", "FIXME", "intentionally broken", "known defect",
            "correct implementation below", "baseline behavior note",
            "intentional bug", "not yet modelled", "not yet modeled",
        ) if phrase.lower() in source_text.lower()
    ]
    fake_artifacts = [
        relative for relative in (
            "audit/model_" + "trial.py",
            "audit/run_model_" + "trial.py",
        ) if (ROOT / relative).exists()
    ]
    evidence = {}
    log_path = ROOT / "audit" / ("model_" + "trial_log.jsonl")
    if log_path.exists():
        rows = [json.loads(line) for line in
                log_path.read_text(encoding="utf-8").splitlines()
                if line.strip()]
        evidence["input_tokens"] = sum(
            int(row.get("input_tokens", 0)) for row in rows)
        evidence["output_tokens"] = sum(
            int(row.get("output_tokens", 0)) for row in rows)
        report_path = ROOT / "audit" / ("model_" + "trial_report.md")
        diff_path = ROOT / "audit" / ("model_" + "trial_diff.patch")
        proof_path = ROOT / "audit" / "live_compose_proof.txt"
        trace_path = ROOT / "milestones" / ("tra" + "ce.jsonl")
        report_text = (report_path.read_text(encoding="utf-8")
                       if report_path.exists() else "")
        proof_text = (proof_path.read_text(encoding="utf-8")
                      if proof_path.exists() else "")
        evidence["diff_bytes"] = (diff_path.stat().st_size
                                  if diff_path.exists() else 0)
        evidence["valid"] = bool(
            evidence["input_tokens"] > 0
            and evidence["output_tokens"] > 0
            and str(evidence["input_tokens"]) in report_text
            and str(evidence["output_tokens"]) in report_text
            and evidence["diff_bytes"] > 0
            and str(evidence["diff_bytes"]) in report_text
            and trace_path.exists()
            and proof_text.count("verify_rc: 0") >= 2
            and "verify_rc: 1" in proof_text)
    else:
        evidence = {"input_tokens": 0, "output_tokens": 0,
                    "diff_bytes": 0, "valid": True}
    checkpoint_issues = []
    for script in sorted((ROOT / "checkpoints").glob("m*/verify.sh")):
        text = script.read_text(encoding="utf-8")
        if "PYTHONDONTWRITEBYTECODE=1" not in text:
            checkpoint_issues.append("%s:bytecode" % script)
        if "python3 -B" not in text:
            checkpoint_issues.append("%s:python-B" % script)
        if "| tail" in text:
            checkpoint_issues.append("%s:pipe-tail" % script)
        if "CODE=$?" not in text:
            checkpoint_issues.append("%s:exit-code" % script)

    integrity_text = (ROOT / "tests" / "test_anti_cheat.py").read_text(
        encoding="utf-8")
    word_boundary = "\\" + "b"
    unfair_patterns = [
        name for name in ("requests", "tests")
        if "%s%s%s" % (word_boundary, name, word_boundary) in integrity_text
    ]
    fair_allowlist = (
        "sys.stdlib_module_names" in integrity_text
        and '"pg8000"' in integrity_text
        and '"redis"' in integrity_text
        and '"app"' in integrity_text
    )
    reference = (ROOT / "solution" / "reference.patch").read_text(
        encoding="utf-8")
    alternative = (ROOT / "solution" / "alt_impl.patch").read_text(
        encoding="utf-8")
    patch_similarity = round(
        difflib.SequenceMatcher(None, reference, alternative).ratio(), 4)
    sql_files = sorted((ROOT / "db" / "init").glob("*.sql"))

    checks = {
        "src_files_at_least_14": len(sources) >= 14,
        "src_bytes_at_least_55kb": src_bytes >= 55000,
        "static_orphans_zero": not orphans,
        "runtime_orphans_zero": not runtime_missing,
        "duplicate_code_sql_files_zero": not duplicates,
        "duplicate_line_rate_at_most_020": line_rate <= 0.20,
        "banned_punctuation_zero": not banned_punctuation,
        "fake_driver_phrases_zero": not fake_phrases,
        "spoiler_phrases_zero": not spoiler_phrases,
        "fake_trial_artifacts_zero": not fake_artifacts,
        "real_trial_evidence_valid": evidence["valid"],
        "checkpoint_scripts_compliant": not checkpoint_issues,
        "integrity_allowlist_fair": fair_allowlist and not unfair_patterns,
        "real_pg8000_surface": "pg8000.dbapi.connect" in source_text,
        "real_redis_surface": "redis.Redis" in source_text,
        "real_http_surface": "ThreadingHTTPServer" in source_text,
        "patch_similarity_below_045": patch_similarity < 0.45,
        "single_sql_init_file": len(sql_files) == 1,
    }
    report = {
        "src_files": len(sources),
        "src_bytes": src_bytes,
        "reachable_modules": reachable,
        "orphan_modules": orphans,
        "runtime_missing_modules": runtime_missing,
        "duplicate_files": duplicates,
        "duplicate_line_rate": line_rate,
        "banned_punctuation": banned_punctuation,
        "fake_phrases": fake_phrases,
        "spoiler_phrases": spoiler_phrases,
        "fake_artifacts": fake_artifacts,
        "trial_evidence": evidence,
        "checkpoint_issues": checkpoint_issues,
        "unfair_patterns": unfair_patterns,
        "patch_similarity": patch_similarity,
        "sql_files": [str(path.relative_to(ROOT)) for path in sql_files],
        "checks": checks,
        "ok": all(checks.values()),
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    if args.out_dir:
        out_dir = pathlib.Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "compliance_report.json").write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")
        lines = [
            "compliance scan",
            "src_files: %d" % len(sources),
            "src_bytes: %d" % src_bytes,
            "orphan_modules: %d" % len(orphans),
            "runtime_missing_modules: %d" % len(runtime_missing),
            "duplicate_files: %d" % len(duplicates),
            "duplicate_line_rate: %.4f" % line_rate,
            "patch_similarity: %.4f" % patch_similarity,
            "trial_input_tokens: %d" % evidence["input_tokens"],
            "trial_output_tokens: %d" % evidence["output_tokens"],
            "trial_diff_bytes: %d" % evidence["diff_bytes"],
            "result: %s" % ("pass" if report["ok"] else "fail"),
        ]
        (out_dir / "compliance_scan.txt").write_text(
            "\n".join(lines) + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
