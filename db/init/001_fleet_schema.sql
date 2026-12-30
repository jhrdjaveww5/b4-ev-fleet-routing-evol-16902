-- EV fleet routing schema for PostgreSQL 16.4.
-- Single initialisation file: schema, indexes, views and reference rows.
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

CREATE TABLE IF NOT EXISTS depots (
    depot_id     TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    node_id      TEXT REFERENCES road_nodes (node_id)
);

CREATE TABLE IF NOT EXISTS tariff_plans (
    plan_id      TEXT PRIMARY KEY,
    label        TEXT NOT NULL,
    rate_per_kwh NUMERIC(8, 3) NOT NULL CHECK (rate_per_kwh >= 0),
    session_fee  NUMERIC(8, 2) NOT NULL DEFAULT 0 CHECK (session_fee >= 0),
    currency     TEXT NOT NULL DEFAULT 'EUR'
);

CREATE TABLE IF NOT EXISTS service_settings (
    setting_key   TEXT PRIMARY KEY,
    setting_value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS charging_sessions (
    session_id    TEXT PRIMARY KEY,
    reservation_id TEXT REFERENCES bay_reservations (reservation_id),
    vehicle_id    TEXT NOT NULL,
    bay_id        TEXT NOT NULL REFERENCES charger_bays (bay_id),
    started_at    TIMESTAMPTZ NOT NULL,
    ended_at      TIMESTAMPTZ,
    energy_kwh    NUMERIC(8, 3) CHECK (energy_kwh IS NULL OR energy_kwh >= 0),
    cost_total    NUMERIC(10, 2) CHECK (cost_total IS NULL OR cost_total >= 0),
    CHECK (ended_at IS NULL OR ended_at > started_at)
);

CREATE TABLE IF NOT EXISTS manifest_events (
    event_id    BIGSERIAL PRIMARY KEY,
    manifest_id TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('issued', 'accepted', 'en_route', 'delivered', 'cancelled')),
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    detail      JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS telemetry_events (
    event_id    BIGSERIAL PRIMARY KEY,
    kind        TEXT NOT NULL,
    value       DOUBLE PRECISION,
    tags        JSONB NOT NULL DEFAULT '{}'::jsonb,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS maintenance_windows (
    window_id   TEXT PRIMARY KEY,
    bay_id      TEXT REFERENCES charger_bays (bay_id),
    vehicle_id  TEXT,
    starts_at   TIMESTAMPTZ NOT NULL,
    ends_at     TIMESTAMPTZ NOT NULL,
    reason      TEXT NOT NULL DEFAULT 'scheduled service',
    CHECK (ends_at > starts_at),
    CHECK (bay_id IS NOT NULL OR vehicle_id IS NOT NULL)
);

ALTER TABLE vehicles
    ADD COLUMN IF NOT EXISTS depot_id TEXT REFERENCES depots (depot_id);
ALTER TABLE vehicles
    ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'available';
ALTER TABLE vehicles
    ADD COLUMN IF NOT EXISTS payload_capacity_kg NUMERIC(8, 2) NOT NULL DEFAULT 800;
ALTER TABLE bay_reservations
    ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'confirmed';
ALTER TABLE dispatch_manifests
    ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'issued';
ALTER TABLE dispatch_manifests
    ADD COLUMN IF NOT EXISTS issued_at TIMESTAMPTZ NOT NULL DEFAULT now();

CREATE INDEX IF NOT EXISTS idx_bay_reservations_bay_window
    ON bay_reservations (bay_id, arrive_ts, depart_ts);
CREATE INDEX IF NOT EXISTS idx_bay_reservations_vehicle
    ON bay_reservations (vehicle_id, arrive_ts);
CREATE INDEX IF NOT EXISTS idx_manifests_version_status
    ON dispatch_manifests (api_version, status);
CREATE INDEX IF NOT EXISTS idx_manifest_events_manifest
    ON manifest_events (manifest_id, recorded_at);
CREATE INDEX IF NOT EXISTS idx_telemetry_kind_time
    ON telemetry_events (kind, recorded_at);
CREATE INDEX IF NOT EXISTS idx_charging_sessions_vehicle
    ON charging_sessions (vehicle_id, started_at);
CREATE INDEX IF NOT EXISTS idx_road_edges_destination
    ON road_edges (to_node, from_node);

CREATE OR REPLACE VIEW charger_bay_status AS
SELECT b.bay_id, b.node_id, b.power_kw,
       count(r.reservation_id) AS reservation_count,
       coalesce(sum(extract(epoch FROM (r.depart_ts - r.arrive_ts)) / 60.0), 0) AS booked_minutes
FROM charger_bays b
LEFT JOIN bay_reservations r ON r.bay_id = b.bay_id
GROUP BY b.bay_id, b.node_id, b.power_kw;

CREATE OR REPLACE VIEW manifest_daily_totals AS
SELECT date_trunc('day', issued_at) AS issued_day,
       api_version,
       count(*) AS manifests,
       coalesce(sum(parcel_mass_kg), 0) AS parcel_mass_kg,
       coalesce(sum(energy_kwh), 0) AS energy_kwh
FROM dispatch_manifests
GROUP BY date_trunc('day', issued_at), api_version;

-- Reference rows for depot operations. Road graph rows load from the
-- deterministic Python fixture through persistence.seed_statements.

INSERT INTO depots (depot_id, display_name, node_id)
VALUES ('DEPOT-CENTRAL', 'Central depot', NULL)
ON CONFLICT (depot_id) DO NOTHING;

INSERT INTO tariff_plans (plan_id, label, rate_per_kwh, session_fee, currency)
VALUES
    ('off_peak', 'Off peak charging', 0.240, 1.20, 'EUR'),
    ('standard', 'Standard charging', 0.340, 1.20, 'EUR'),
    ('peak', 'Peak charging', 0.490, 1.20, 'EUR')
ON CONFLICT (plan_id) DO NOTHING;

INSERT INTO service_settings (setting_key, setting_value)
VALUES
    ('graph_seed', '416902'),
    ('soc_floor_pct', '15.0'),
    ('charge_cap_pct', '90.0'),
    ('booking_horizon_days', '14')
ON CONFLICT (setting_key) DO NOTHING;
