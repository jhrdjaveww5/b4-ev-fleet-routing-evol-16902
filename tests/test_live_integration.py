"""Live PostgreSQL, Redis and HTTP integration checks.

These tests run when REQUIRE_LIVE_INFRA=1 or PGHOST is present, which
is the case for docker compose run --rm verify. They use the native
pg8000 and redis clients plus urllib.request, independently of the
application modules, so a passing run proves real rows, real keys and
real TCP HTTP behaviour.
"""

import datetime
import json
import os
import unittest
import urllib.error
import urllib.request
import uuid


def live_required():
    return os.environ.get("REQUIRE_LIVE_INFRA") == "1" or bool(
        os.environ.get("PGHOST"))


class LiveIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not live_required():
            raise unittest.SkipTest("live infrastructure is not required")
        missing = [
            name for name in ("PGHOST", "REDIS_HOST", "API_BASE_URL")
            if not os.environ.get(name)
        ]
        if missing:
            raise AssertionError(
                "live infrastructure environment is missing: "
                + ", ".join(missing))
        cls.suffix = uuid.uuid4().hex[:12]
        cls.vehicle_id = "EV-LIVE-%s" % cls.suffix
        cls.api_base = os.environ["API_BASE_URL"].rstrip("/")

    def pg_connection(self):
        import pg8000.dbapi

        kwargs = {
            "user": os.environ.get("PGUSER", "fleet"),
            "host": os.environ["PGHOST"],
            "port": int(os.environ.get("PGPORT", "5432")),
            "database": os.environ.get("PGDATABASE", "fleet"),
            "timeout": 5,
        }
        if os.environ.get("PGPASSWORD"):
            kwargs["password"] = os.environ["PGPASSWORD"]
        return pg8000.dbapi.connect(**kwargs)

    def redis_client(self):
        import redis

        return redis.Redis(
            host=os.environ["REDIS_HOST"],
            port=int(os.environ.get("REDIS_PORT", "6379")),
            db=int(os.environ.get("REDIS_DB", "0")),
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5,
        )

    def http_json(self, method, path, payload=None):
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.api_base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, json.loads(
                    response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8")
            return exc.code, json.loads(body) if body else {}

    def test_01_postgres_schema_and_reference_rows(self):
        connection = self.pg_connection()
        cursor = connection.cursor()
        try:
            cursor.execute("SHOW server_version")
            version = str(cursor.fetchone()[0])
            self.assertTrue(version.startswith("16.4"), version)
            cursor.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public'")
            tables = {row[0] for row in cursor.fetchall()}
            self.assertTrue({
                "road_nodes", "road_edges", "charger_bays",
                "bay_reservations", "dispatch_manifests", "depots",
                "tariff_plans", "service_settings",
            }.issubset(tables))
            cursor.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "AND table_name = 'bay_reservations'")
            columns = {row[0] for row in cursor.fetchall()}
            self.assertTrue({
                "reservation_id", "bay_id", "vehicle_id",
                "arrive_ts", "depart_ts",
            }.issubset(columns))
            cursor.execute("SELECT COUNT(*) FROM tariff_plans")
            self.assertGreaterEqual(int(cursor.fetchone()[0]), 3)
            cursor.execute("SELECT COUNT(*) FROM service_settings")
            self.assertGreaterEqual(int(cursor.fetchone()[0]), 4)
            cursor.execute("SELECT COUNT(*) FROM road_nodes")
            self.assertGreaterEqual(int(cursor.fetchone()[0]), 180)
            cursor.execute("SELECT COUNT(*) FROM charger_bays")
            self.assertGreaterEqual(int(cursor.fetchone()[0]), 18)
            cursor.execute("SELECT 1")
            self.assertEqual(cursor.fetchone()[0], 1)
        finally:
            try:
                cursor.close()
            finally:
                connection.close()

    def test_02_redis_native_commands_and_stats(self):
        client = self.redis_client()
        probe_key = "fleet:live-probe:%s" % self.suffix
        set_key = "fleet:live-set:%s" % self.suffix
        try:
            self.assertTrue(client.ping())
            before = int(client.info("stats")["total_commands_processed"])
            self.assertTrue(client.setex(probe_key, 60, "ready"))
            self.assertEqual(client.get(probe_key), "ready")
            self.assertGreater(client.ttl(probe_key), 0)
            self.assertEqual(client.sadd(set_key, "alpha", "beta"), 2)
            self.assertEqual(client.smembers(set_key), {"alpha", "beta"})
            self.assertEqual(client.delete(probe_key), 1)
            self.assertIsNone(client.get(probe_key))
            after = int(client.info("stats")["total_commands_processed"])
            self.assertGreater(after, before)
        finally:
            try:
                client.delete(probe_key, set_key)
            finally:
                client.close()

    def test_03_http_dispatch_persists_to_postgres_and_redis(self):
        status, health = self.http_json("GET", "/health")
        self.assertEqual(status, 200, health)
        self.assertTrue(health["ok"], health)
        self.assertTrue(health["postgres"], health)
        self.assertTrue(health["redis"], health)

        status, estimate = self.http_json(
            "POST", "/api/v1/energy/estimate",
            {"distance_km": 100, "grade_pct": 0, "parcel_mass_kg": 0,
             "battery_kwh": 60, "start_soc_pct": 90})
        self.assertEqual(status, 200, estimate)
        self.assertEqual(estimate["energy_kwh"], 16.5)
        self.assertEqual(estimate["arrival_soc_pct"], 62.5)

        mass = 200 + (int(self.suffix[:4], 16) % 400)
        status, manifest = self.http_json(
            "POST", "/api/v2/dispatch",
            {"origin": "N000", "destination": "N179",
             "parcel_mass_kg": mass, "battery_kwh": 60,
             "start_soc_pct": 85})
        self.assertEqual(status, 200, manifest)
        self.assertEqual(manifest["api_version"], "v2")
        self.assertEqual(manifest["vehicle_type"], "EV")
        self.assertEqual(manifest["route"][0], "N000")
        self.assertEqual(manifest["route"][-1], "N179")
        self.assertGreaterEqual(manifest["arrival_soc_pct"], 15.0)
        for stop in manifest["charging_stops"]:
            self.assertLessEqual(stop["depart_soc_pct"], 90.0)

        connection = self.pg_connection()
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT manifest_id, api_version, origin, destination, "
                "payload FROM dispatch_manifests WHERE manifest_id = %s",
                (manifest["manifest_id"],))
            row = cursor.fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row[1], "v2")
            payload = row[4] if isinstance(row[4], dict) else json.loads(row[4])
            self.assertEqual(payload["manifest_id"], manifest["manifest_id"])
            self.assertEqual(payload["route"], manifest["route"])
        finally:
            try:
                cursor.close()
            finally:
                connection.close()

        client = self.redis_client()
        try:
            key = "fleet:manifest:%s" % manifest["manifest_id"]
            raw = client.get(key)
            self.assertIsNotNone(raw)
            self.assertEqual(json.loads(raw)["manifest_id"],
                             manifest["manifest_id"])
            self.assertGreater(client.ttl(key), 0)
            self.assertTrue(client.sismember(
                "fleet:manifests", manifest["manifest_id"]))
        finally:
            client.close()

    def test_04_http_reservation_conflict_and_persistence(self):
        offset = int(self.suffix[:8], 16) % 5000000
        arrive = datetime.datetime(
            2031, 1, 1, tzinfo=datetime.timezone.utc
        ) + datetime.timedelta(minutes=offset)
        depart = arrive + datetime.timedelta(minutes=30)
        payload = {
            "bay_id": "BAY-N005",
            "vehicle_id": self.vehicle_id,
            "arrive_ts": arrive.isoformat().replace("+00:00", "Z"),
            "depart_ts": depart.isoformat().replace("+00:00", "Z"),
        }
        status, record = self.http_json(
            "POST", "/api/v2/chargers/reserve", payload)
        self.assertEqual(status, 201, record)
        overlap = dict(payload, vehicle_id=self.vehicle_id + "-B")
        status, conflict = self.http_json(
            "POST", "/api/v2/chargers/reserve", overlap)
        self.assertEqual(status, 409, conflict)

        connection = self.pg_connection()
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT reservation_id, bay_id, vehicle_id "
                "FROM bay_reservations WHERE vehicle_id = %s",
                (self.vehicle_id,))
            row = cursor.fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row[1], "BAY-N005")
        finally:
            try:
                cursor.close()
            finally:
                connection.close()

        client = self.redis_client()
        try:
            key = "fleet:reservation:%s" % record["reservation_id"]
            raw = client.get(key)
            self.assertIsNotNone(raw)
            self.assertEqual(json.loads(raw)["vehicle_id"], self.vehicle_id)
            self.assertGreater(client.ttl(key), 0)
            self.assertTrue(client.sismember(
                "fleet:reservations", record["reservation_id"]))
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()
