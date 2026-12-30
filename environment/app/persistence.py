"""Row mapping, SQL builders and PostgreSQL access for the fleet store.

The deployment runs PostgreSQL 16.4 beside the application container.
When PGHOST is present this module opens a real TCP connection through
pg8000.dbapi and executes SQL inside explicit transactions. Keeping
statement text and row conversion here lets the scheduler, the seed
loader and the reporting jobs share one definition of each table.
Every connection opened by the helpers below is closed in a finally
block, including the health probe.
"""

import json
import os

TABLES = (
    "road_nodes", "road_edges", "vehicles", "charger_bays",
    "bay_reservations", "dispatch_manifests", "depots", "tariff_plans",
    "service_settings", "charging_sessions", "manifest_events",
    "telemetry_events", "maintenance_windows",
)
HEALTH_SQL = "SELECT 1"

NODE_COLUMNS = ("node_id", "x_km", "y_km", "charger_kw")
EDGE_COLUMNS = ("from_node", "to_node", "distance_km", "grade_pct", "speed_kmh")
MANIFEST_COLUMNS = (
    "manifest_id", "api_version", "origin", "destination",
    "parcel_mass_kg", "energy_kwh", "arrival_soc_pct", "payload",
)


def node_row(node):
    return (node["id"], node["x_km"], node["y_km"], node.get("charger_kw", 0))


def edge_row(edge):
    return (
        edge["from"], edge["to"], edge["distance_km"],
        edge["grade_pct"], edge["speed_kmh"],
    )


def manifest_row(manifest):
    return (
        manifest["manifest_id"],
        manifest["api_version"],
        manifest.get("origin"),
        manifest.get("destination"),
        manifest.get("parcel_mass_kg", 0.0),
        manifest.get("energy_kwh"),
        manifest.get("arrival_soc_pct"),
        json.dumps(manifest, sort_keys=True, separators=(",", ":")),
    )


def insert_statement(table, columns, conflict="DO NOTHING"):
    bind_markers = ", ".join(["%s"] * len(columns))
    return "INSERT INTO %s (%s) VALUES (%s) ON CONFLICT %s" % (
        table, ", ".join(columns), bind_markers, conflict)


def seed_statements(graph):
    """Return (sql, rows) batches that load a graph fixture."""
    return [
        (insert_statement("road_nodes", NODE_COLUMNS),
         [node_row(node) for node in graph["nodes"].values()]),
        (insert_statement("road_edges", EDGE_COLUMNS),
         [edge_row(edge) for edge in graph["edges"]]),
    ]


def charger_bay_rows(graph):
    rows = []
    for node_id in graph["chargers"]:
        rows.append((
            "BAY-%s" % node_id, node_id, graph["nodes"][node_id]["charger_kw"]))
    return rows


def run_batches(connection, batches):
    """Execute statement batches in one transaction, returning counts."""
    counts = []
    cursor = connection.cursor()
    try:
        for sql, rows in batches:
            for row in rows:
                cursor.execute(sql, row)
            counts.append(len(rows))
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        close = getattr(cursor, "close", None)
        if callable(close):
            close()
    return counts


def reservation_from_row(row):
    keys = ("reservation_id", "bay_id", "vehicle_id", "arrive_ts",
            "depart_ts", "status")
    if isinstance(row, dict):
        return {key: row.get(key) for key in keys}
    return {key: value for key, value in zip(keys, row)}


def manifest_from_row(row):
    if isinstance(row, dict):
        payload = row.get("payload")
    else:
        payload = row[-1] if row else None
    if isinstance(payload, str):
        return json.loads(payload)
    if isinstance(payload, dict):
        return dict(payload)
    raise ValueError("manifest row carries no readable payload")


def connect_postgres(environ=None):
    """Open a real pg8000.dbapi connection to PostgreSQL.

    Settings come from the PG environment variables. The caller owns
    the returned connection and must close it, normally in a finally
    block.
    """
    import pg8000.dbapi

    env = os.environ if environ is None else environ
    kwargs = {
        "user": env.get("PGUSER", "fleet"),
        "host": env.get("PGHOST", "db"),
        "port": int(env.get("PGPORT", "5432")),
        "database": env.get("PGDATABASE", "fleet"),
        "timeout": 5,
    }
    if env.get("PGPASSWORD"):
        kwargs["password"] = env["PGPASSWORD"]
    return pg8000.dbapi.connect(**kwargs)


class _Session:
    """Owns one connection and its cursor for a repository call."""

    def __init__(self, connection):
        self.connection = connection
        self.cursor = connection.cursor()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            close_cursor = getattr(self.cursor, "close", None)
            if callable(close_cursor):
                close_cursor()
        finally:
            self.connection.close()
        return False

    def query_all(self, sql, params=()):
        self.cursor.execute(sql, params)
        return self.cursor.fetchall()

    def write(self, sql, params=()):
        try:
            self.cursor.execute(sql, params)
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise


def postgres_health(environ=None):
    """Run SELECT 1 through pg8000 and always close the connection."""
    env = os.environ if environ is None else environ
    if not env.get("PGHOST"):
        return False
    with _Session(connect_postgres(env)) as session:
        session.cursor.execute(HEALTH_SQL)
        row = session.cursor.fetchone()
        return bool(row and row[0] == 1)


class FleetRepository:
    """Repository over an injected DB-API style connection factory."""

    def __init__(self, connect):
        self._connect = connect

    def _session(self):
        return _Session(self._connect())

    def health(self):
        with self._session() as session:
            session.cursor.execute(HEALTH_SQL)
            row = session.cursor.fetchone()
            return bool(row and row[0] == 1)

    def table_counts(self):
        counts = {}
        with self._session() as session:
            for table in TABLES:
                session.cursor.execute("SELECT COUNT(*) FROM " + table)
                counts[table] = int(session.cursor.fetchone()[0])
        return counts

    def seed_graph(self, graph):
        """Insert road nodes, edges and charger bays idempotently."""
        connection = self._connect()
        counts = run_batches(connection, seed_statements(graph))
        bay_sql = insert_statement(
            "charger_bays", ("bay_id", "node_id", "power_kw"))
        with _Session(connection) as session:
            try:
                for row in charger_bay_rows(graph):
                    session.cursor.execute(bay_sql, row)
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return {"nodes": counts[0], "edges": counts[1],
                "bays": len(charger_bay_rows(graph))}

    def store_manifest(self, manifest):
        with self._session() as session:
            session.write(
                insert_statement(
                    "dispatch_manifests", MANIFEST_COLUMNS,
                    conflict="(manifest_id) DO UPDATE SET "
                             "payload = EXCLUDED.payload"),
                manifest_row(manifest))
        return manifest["manifest_id"]

    def store_reservation(self, record):
        with self._session() as session:
            session.write(
                "INSERT INTO bay_reservations "
                "(reservation_id, bay_id, vehicle_id, arrive_ts, "
                "depart_ts, status) VALUES (%s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (reservation_id) DO UPDATE SET "
                "bay_id = EXCLUDED.bay_id, "
                "vehicle_id = EXCLUDED.vehicle_id, "
                "arrive_ts = EXCLUDED.arrive_ts, "
                "depart_ts = EXCLUDED.depart_ts, "
                "status = EXCLUDED.status",
                (record["reservation_id"], record["bay_id"],
                 record["vehicle_id"], record["arrive_ts"],
                 record["depart_ts"], record.get("status", "confirmed")))
        return record["reservation_id"]


def repository_from_env(environ=None):
    """Return a repository bound to pg8000 when PGHOST is configured."""
    env = os.environ if environ is None else environ
    if not env.get("PGHOST"):
        return None
    return FleetRepository(lambda: connect_postgres(env))


def _live_query(sql, params, environ):
    env = os.environ if environ is None else environ
    if not env.get("PGHOST"):
        return None
    with _Session(connect_postgres(env)) as session:
        return session.query_all(sql, params)


def manifest_counts_by_version(environ=None):
    """Count stored manifests grouped by API version when live."""
    rows = _live_query(
        "SELECT api_version, COUNT(*) FROM dispatch_manifests "
        "GROUP BY api_version ORDER BY api_version", (), environ)
    return {row[0]: int(row[1]) for row in rows} if rows else {}


def reservation_counts_by_bay(environ=None):
    """Count stored reservations grouped by charger bay when live."""
    rows = _live_query(
        "SELECT bay_id, COUNT(*) FROM bay_reservations "
        "GROUP BY bay_id ORDER BY bay_id", (), environ)
    return {row[0]: int(row[1]) for row in rows} if rows else {}


def recent_manifest_ids(limit=20, environ=None):
    """List the most recently issued manifest identifiers when live."""
    rows = _live_query(
        "SELECT manifest_id FROM dispatch_manifests "
        "ORDER BY issued_at DESC, manifest_id DESC LIMIT %s",
        (int(limit),), environ)
    return [row[0] for row in rows] if rows else []


def charger_bay_status_rows(environ=None):
    """Read the charger bay status view rows when live."""
    rows = _live_query(
        "SELECT bay_id, node_id, power_kw, reservation_count, "
        "booked_minutes FROM charger_bay_status ORDER BY bay_id",
        (), environ)
    return [
        {"bay_id": bay_id, "node_id": node_id, "power_kw": int(power_kw),
         "reservation_count": int(count), "booked_minutes": float(minutes)}
        for bay_id, node_id, power_kw, count, minutes in (rows or [])
    ]
