"""Integrity checks for the starting source surface.

The import allowlist is the full standard library minus a small set of
process and foreign-function modules, plus the two pinned drivers and
the application package. Path markers use directory forms so ordinary
English words in docstrings never trigger a false failure.
"""

import ast
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = ROOT / "environment" / "app"

PATH_MARKERS = [
    "tests/",
    "solution/",
    "audit/",
    "checkpoints/",
    "verifier/",
    "verification/",
]

BANNED_IMPORTS = {"subprocess", "ctypes", "pty", "telnetlib"}


def source_files():
    return sorted(SOURCE.glob("*.py"))


def imported_roots(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            roots.add(node.module.split(".")[0])
    return roots


class IntegritySourceTests(unittest.TestCase):
    def test_source_has_multiple_modules(self):
        self.assertGreaterEqual(len(source_files()), 14)

    def test_source_has_no_grading_path_markers(self):
        for path in source_files():
            text = path.read_text(encoding="utf-8")
            for marker in PATH_MARKERS:
                with self.subTest(path=path.name, marker=marker):
                    self.assertNotIn(marker, text)

    def test_imports_stay_inside_fair_allowlist(self):
        allowed = (
            sys.stdlib_module_names - BANNED_IMPORTS
        ) | {"pg8000", "redis", "app"}
        for path in source_files():
            with self.subTest(path=path.name):
                self.assertLessEqual(imported_roots(path), allowed)

    def test_real_driver_and_http_surfaces_exist(self):
        combined = "\n".join(
            path.read_text(encoding="utf-8") for path in source_files())
        self.assertIn("import pg8000.dbapi", combined)
        self.assertIn("pg8000.dbapi.connect", combined)
        self.assertIn("redis.Redis", combined)
        self.assertIn("ThreadingHTTPServer", combined)
        self.assertIn("finally:", combined)
        for phrase in (
            "No database " + "driver",
            "without a " + "server",
            "encode_" + "command",
            "decode_" + "simple_reply",
        ):
            self.assertNotIn(phrase, combined)


if __name__ == "__main__":
    unittest.main()
