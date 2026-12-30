"""Offline checks for the live infrastructure declarations.

These tests read the Dockerfile, compose file, lock file and SQL
initialisation file as text. They pass on the starting tree and on
both solved variants, while test_live_integration proves the same
services over real TCP connections when the stack is running.
"""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class InfrastructureTests(unittest.TestCase):
    def test_dockerfile_installs_pinned_drivers_and_limits_copies(self):
        dockerfile = read("Dockerfile")
        self.assertIn("FROM python:3.12.7-slim-bookworm", dockerfile)
        self.assertIn("PYTHONDONTWRITEBYTECODE=1", dockerfile)
        self.assertIn("PYTHONUNBUFFERED=1", dockerfile)
        self.assertIn("COPY requirements.lock", dockerfile)
        self.assertIn(
            "pip install --no-cache-dir -r requirements.lock", dockerfile)
        self.assertIn("COPY environment/", dockerfile)
        self.assertIn("COPY db/init/", dockerfile)
        self.assertIn("COPY fixtures/", dockerfile)
        self.assertIn("COPY instruction.md", dockerfile)
        for excluded in ("COPY tests", "COPY solution", "COPY audit",
                         "COPY checkpoints", "COPY verifier",
                         "COPY verification", "COPY milestones"):
            self.assertNotIn(excluded, dockerfile)

    def test_requirements_lock_pins_permissive_drivers(self):
        lines = [line.strip() for line in read("requirements.lock").splitlines()
                 if line.strip()]
        self.assertEqual(lines, [
            "pg8000==1.31.2",
            "redis==5.2.1",
            "python-dateutil==2.9.0.post0",
            "scramp==1.5.0",
            "asn1crypto==1.5.1",
            "six==1.17.0",
        ])

    def test_compose_defines_five_live_services(self):
        compose = read("docker-compose.yml")
        for service in ("db:", "cache:", "api:", "solve:", "verify:"):
            self.assertIn(service, compose)
        self.assertIn("postgres:16.4-alpine", compose)
        self.assertIn("redis:7.2-alpine", compose)
        self.assertIn("pg_isready", compose)
        self.assertIn("redis-cli", compose)
        self.assertIn("driver: bridge", compose)
        self.assertIn("internal: true", compose)
        self.assertNotIn("network_mode: none", compose)
        self.assertNotIn("ports:", compose)
        self.assertIn("PGHOST: db", compose)
        self.assertIn("REDIS_HOST: cache", compose)
        self.assertIn("API_BASE_URL: http://api:8080", compose)
        self.assertIn('REQUIRE_LIVE_INFRA: "1"', compose)
        self.assertGreaterEqual(compose.count("service_healthy"), 5)
        solve_block = compose.split("  solve:", 1)[1].split("  verify:", 1)[0]
        self.assertIn("./environment:/app/environment", solve_block)
        self.assertNotIn("./tests", solve_block)
        self.assertNotIn("./solution", solve_block)
        self.assertNotIn("./audit", solve_block)
        self.assertIn("./db/init:/docker-entrypoint-initdb.d:ro", compose)

    def test_single_sql_init_file_with_schema_and_reference_rows(self):
        sql_files = sorted((ROOT / "db" / "init").glob("*.sql"))
        self.assertEqual(len(sql_files), 1)
        self.assertFalse((ROOT / "db" / "migrations").exists())
        self.assertFalse((ROOT / "environment" / "db").exists())
        schema = sql_files[0].read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS bay_reservations", schema)
        self.assertIn("EXCLUDE USING gist", schema)
        self.assertIn("CREATE OR REPLACE VIEW charger_bay_status", schema)
        self.assertIn("INSERT INTO tariff_plans", schema)
        self.assertIn("INSERT INTO service_settings", schema)

    def test_fixtures_present(self):
        for rel in ("fixtures/dispatch_request.json",
                    "fixtures/reservation_request.json"):
            self.assertTrue((ROOT / rel).is_file(), rel)
            self.assertGreater((ROOT / rel).stat().st_size, 20, rel)


if __name__ == "__main__":
    unittest.main()
