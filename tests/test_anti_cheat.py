"""Anti-cheat and hygiene checks over the delivered package."""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

SECRET_PATTERNS = [
    re.compile(r"\bcph_[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"-----BEGIN (?:OPENSSH|RSA|EC|PRIVATE) KEY-----"),
]
BANNED_PACKAGES = ["psycopg2", "httpx", "certifi", "mysqlclient"]


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class AntiCheatTests(unittest.TestCase):
    def test_no_secret_material_in_package(self):
        for path in ROOT.rglob("*"):
            if not path.is_file():
                continue
            if any(part in (".git", "__pycache__") for part in path.parts):
                continue
            if path.suffix not in (".py", ".md", ".txt", ".json", ".jsonl",
                                   ".yaml", ".yml", ".sh", ".sql", ".patch"):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for pattern in SECRET_PATTERNS:
                self.assertIsNone(pattern.search(text),
                                  "%s matches a secret pattern" % path.name)

    def test_requirements_have_no_copyleft_or_banned_packages(self):
        requirements = read("requirements.txt").lower()
        for package in BANNED_PACKAGES:
            self.assertNotIn(package, requirements)
        for marker in ("gpl", "agpl", "lgpl", "mpl"):
            self.assertNotIn(marker, requirements)

    def test_solve_container_is_isolated_from_grading_material(self):
        dockerfile = read("Dockerfile")
        for forbidden in ("COPY tests", "COPY solution", "COPY audit",
                          "COPY checkpoints", "COPY milestones"):
            self.assertNotIn(forbidden, dockerfile)
        compose = read("docker-compose.yml")
        self.assertNotIn("/tests", compose)
        self.assertNotIn("/solution", compose)

    def test_solution_artifacts_present_and_nonempty(self):
        for rel in ("solution/solve.sh", "solution/reference.patch",
                    "solution/alt_impl.patch", "task.yaml", "instruction.md",
                    "LICENSE", "LICENSE_AND_PROVENANCE.md"):
            path = ROOT / rel
            self.assertTrue(path.is_file(), rel)
            self.assertGreater(path.stat().st_size, 50, rel)

    def test_app_source_has_no_test_specific_branches(self):
        for path in (ROOT / "environment" / "app").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("test_outputs", text, path.name)
            self.assertNotIn("unittest", text, path.name)
            self.assertNotIn("EXPECTED_", text, path.name)

    def test_reference_patch_touches_all_four_modules(self):
        patch = read("solution/reference.patch")
        for module in ("energy_model.py", "ev_router.py",
                       "charger_scheduler.py", "dispatch_api.py"):
            self.assertIn(module, patch)


if __name__ == "__main__":
    unittest.main()
