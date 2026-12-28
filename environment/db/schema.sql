-- EV fleet routing schema (Postgres 16).
-- Bay reservations use a GiST exclusion constraint over half-open
-- tstzrange intervals so overlapping bookings for one bay are rejected
-- by the database itself, even under parallel dispatch.

CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE IF NOT EXISTS road_nodes (
    node_id     TEXT PRIMARY KEY,
    x_km        NUMERIC(8, 3) NOT NULL,
    y_km        NUMERIC(8, 3) NOT NULL,
    charger_kw  INTEGER NOT NULL DEFAULT 0 CHECK (charger_kw >= 0)
);

CREATE TABLE IF NOT EXISTS road_edges (
    from_node   TEXT NOT NULL REFERENCES road_nodes (node_id),
    to_node     TEXT NOT NULL REFERENCES road_nodes (node_id),
    distance_km NUMERIC(8, 3) NOT NULL CHECK (distance_km > 0),
    grade_pct   NUMERIC(5, 2) NOT NULL,
    speed_kmh   INTEGER NOT NULL CHECK (speed_kmh > 0),
    PRIMARY KEY (from_node, to_node)
);

CREATE TABLE IF NOT EXISTS vehicles (
    vehicle_id  TEXT PRIMARY KEY,
    powertrain  TEXT NOT NULL CHECK (powertrain IN ('ICE', 'EV')),
    battery_kwh NUMERIC(6, 2) CHECK (battery_kwh IS NULL OR battery_kwh > 0)
);

CREATE TABLE IF NOT EXISTS charger_bays (
    bay_id      TEXT PRIMARY KEY,
    node_id     TEXT NOT NULL REFERENCES road_nodes (node_id),
    power_kw    INTEGER NOT NULL CHECK (power_kw > 0)
);

CREATE TABLE IF NOT EXISTS bay_reservations (
    reservation_id TEXT PRIMARY KEY,
    bay_id         TEXT NOT NULL REFERENCES charger_bays (bay_id),
    vehicle_id     TEXT NOT NULL,
    arrive_ts      TIMESTAMPTZ NOT NULL,
    depart_ts      TIMESTAMPTZ NOT NULL,
    energy_kwh     NUMERIC(8, 3),
    CHECK (depart_ts > arrive_ts),
    EXCLUDE USING gist (
        bay_id WITH =,
        tstzrange(arrive_ts, depart_ts, '[)') WITH &&
    )
);

CREATE TABLE IF NOT EXISTS dispatch_manifests (
    manifest_id     TEXT PRIMARY KEY,
    api_version     TEXT NOT NULL CHECK (api_version IN ('v1', 'v2')),
    origin          TEXT NOT NULL,
    destination     TEXT NOT NULL,
    parcel_mass_kg  NUMERIC(8, 2) NOT NULL DEFAULT 0,
    energy_kwh      NUMERIC(8, 3),
    arrival_soc_pct NUMERIC(6, 3),
    payload         JSONB NOT NULL
);
