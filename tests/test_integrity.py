"""Package integrity and hygiene checks.

These checks guard the delivered layout itself: container isolation,
licence posture, milestone structure and the size of the
starting codebase. They pass on the starting tree and on both solved
variants, while the behaviour suite carries the functional gradient.
"""

import difflib
import json
import os
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

SENSITIVE_PATTERNS = [
    re.compile(r"\bcph_[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"-----BEGIN (?:OPENSSH|RSA|EC|PRIVATE) KEY-----"),
]
BANNED_PACKAGES = ["psycopg2", "httpx", "certifi", "mysqlclient"]
# Phrases are assembled from parts so this scanner file does not itself
# carry the wording it rejects in the starting source.
SPOILER_PHRASES = [
    "baseline behavior" + " note",
    "hardening" + " work",
    "intentional" + " bug",
    "todo" + ": fix",
    "pre" + "-evolution",
    "not yet" + " modelled",
    "not yet" + " modeled",
    "awaiting ev" + " evolution",
]


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def package_files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in (".git", "__pycache__", ".pytest_cache", ".ruff_cache")
               for part in path.parts):
            continue
        yield path


class IntegrityTests(unittest.TestCase):
    def test_no_sensitive_material_in_package(self):
        for path in package_files():
            if path.suffix not in (".py", ".md", ".txt", ".json", ".jsonl",
                                   ".yaml", ".yml", ".sh", ".sql", ".patch"):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for pattern in SENSITIVE_PATTERNS:
                self.assertIsNone(
                    pattern.search(text),
                    "%s matches a sensitive pattern" % path.name)

    def test_requirements_have_no_copyleft_or_excluded_packages(self):
        requirements = read("requirements.lock").lower()
        for package in BANNED_PACKAGES:
            self.assertNotIn(package, requirements)
        for marker in ("gpl", "agpl", "lgpl", "mpl"):
            self.assertNotIn(marker, requirements)

    def test_solve_container_is_isolated_from_grading_material(self):
        dockerfile = read("Dockerfile")
        for excluded in ("COPY tests", "COPY solution", "COPY audit",
                         "COPY checkpoints", "COPY milestones",
                         "COPY verification", "COPY verifier"):
            self.assertNotIn(excluded, dockerfile)
        self.assertIn("COPY environment/", dockerfile)
        self.assertIn("COPY db/init/", dockerfile)
        self.assertIn("COPY fixtures/", dockerfile)
        self.assertIn("COPY instruction.md", dockerfile)
        compose = read("docker-compose.yml")
        solve_block = compose.split("  solve:", 1)[1].split("  verify:", 1)[0]
        self.assertNotIn("./tests", solve_block)
        self.assertNotIn("./solution", solve_block)
        self.assertNotIn("./audit", solve_block)

    def test_compose_declares_real_services_and_internal_network(self):
        compose = read("docker-compose.yml")
        self.assertIn("postgres:16.4-alpine", compose)
        self.assertIn("redis:7.2-alpine", compose)
        self.assertIn("healthcheck:", compose)
        self.assertIn("fleet_internal", compose)
        self.assertIn("internal: true", compose)
        self.assertNotIn("network_mode: none", compose)
        self.assertIn("./db/init:/docker-entrypoint-initdb.d:ro", compose)
        schema = read("db/init/001_fleet_schema.sql")
        self.assertIn("CREATE TABLE IF NOT EXISTS bay_reservations", schema)
        self.assertIn("CREATE OR REPLACE VIEW charger_bay_status", schema)

    def test_solution_artifacts_present_and_nonempty(self):
        for rel in ("solution/solve.sh", "solution/apply_patch.py",
                    "solution/reference.patch", "solution/alt_impl.patch",
                    "task.yaml", "instruction.md", "LICENSE",
                    "LICENSE_AND_PROVENANCE.md", "tests/test.sh"):
            path = ROOT / rel
            self.assertTrue(path.is_file(), rel)
            self.assertGreater(path.stat().st_size, 50, rel)
        solve = read("solution/solve.sh")
        self.assertIn("ALT", solve)
        self.assertIn("apply_patch.py", solve)
        self.assertNotIn("git apply", solve)

    def test_app_source_has_no_test_specific_branches(self):
        for path in (ROOT / "environment" / "app").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("test_outputs", text, path.name)
            self.assertNotIn("unittest", text, path.name)
            self.assertNotIn("EXPECTED_", text, path.name)

    def test_starting_source_reads_as_production_code(self):
        for path in (ROOT / "environment" / "app").glob("*.py"):
            lowered = path.read_text(encoding="utf-8").lower()
            for phrase in SPOILER_PHRASES:
                self.assertNotIn(phrase, lowered, "%s: %s" % (path.name, phrase))

    def test_starting_codebase_has_real_module_depth(self):
        sources = sorted((ROOT / "environment" / "app").glob("*.py"))
        total = sum(path.stat().st_size for path in sources)
        self.assertGreaterEqual(len(sources), 14)
        self.assertGreaterEqual(total, 55000)
        lines = []
        for path in sources:
            for line in path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped:
                    lines.append(stripped)
        duplicate_rate = 1.0 - len(set(lines)) / float(len(lines))
        self.assertLessEqual(duplicate_rate, 0.20)

    def test_reference_patch_touches_all_four_modules(self):
        patch = read("solution/reference.patch")
        for module in ("energy_model.py", "ev_router.py",
                       "charger_scheduler.py", "dispatch_api.py"):
            self.assertIn(module, patch)

    def test_dual_patches_are_distinct_implementations(self):
        reference = read("solution/reference.patch")
        alternative = read("solution/alt_impl.patch")
        similarity = difflib.SequenceMatcher(
            None, reference, alternative).ratio()
        self.assertLess(similarity, 0.45)

    def test_milestone_dag_and_checkpoint_scripts(self):
        dag = json.loads(read("milestones/DAG.json"))
        ids = [entry["id"] for entry in dag["milestones"]]
        self.assertEqual(ids, ["M1", "M2", "M3", "M4"])
        for entry in dag["milestones"]:
            checkpoint = ROOT / entry["checkpoint"]
            self.assertTrue(checkpoint.is_dir(), entry["checkpoint"])
            script = checkpoint / "verify.sh"
            self.assertTrue(script.is_file(), str(script))
            self.assertTrue(os.access(script, os.X_OK), str(script))
            self.assertTrue(
                script.read_text(encoding="utf-8").startswith("#!"), str(script))

    def test_no_fake_trial_artifacts(self):
        for rel in ("audit/run_model_trial.py", "audit/model_trial.py"):
            self.assertFalse((ROOT / rel).exists(), rel)
        log = ROOT / "audit" / "model_trial_log.jsonl"
        if log.exists():
            rows = [json.loads(line) for line in
                    log.read_text(encoding="utf-8").splitlines()
                    if line.strip()]
            self.assertGreater(
                sum(int(row.get("input_tokens", 0)) for row in rows), 0)
            self.assertGreater(
                sum(int(row.get("output_tokens", 0)) for row in rows), 0)
            diff = ROOT / "audit" / "model_trial_diff.patch"
            self.assertTrue(diff.is_file())
            self.assertGreater(diff.stat().st_size, 0)

    def test_package_text_avoids_excluded_punctuation(self):
        excluded = ["\u2014", "\u2013", "\u2022", "\u2192", "\u2190"]
        bold_label = re.compile(r"^\s*[-*]\s+\*\*[^*]+:\*\*", re.M)
        for path in package_files():
            if path.suffix not in (".py", ".md", ".txt", ".json", ".jsonl",
                                   ".yaml", ".yml", ".sh", ".sql", ".patch"):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for char in excluded:
                self.assertNotIn(char, text, "%s contains excluded punctuation" % path)
            self.assertIsNone(bold_label.search(text), str(path))


if __name__ == "__main__":
    unittest.main()
