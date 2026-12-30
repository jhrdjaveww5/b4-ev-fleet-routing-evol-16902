# EV Fleet Routing Evolution

Version 3.0.0. You inherit a working ICE parcel-routing engine and
must evolve it into an EV-capable system across four coupled modules.
The seeded road graph has 180 nodes, 18 fast chargers and 60 manifests
(seed 416902). All data is synthetic. Work offline inside the compose
network; do not add external network calls or real map data.

## Runtime and backing services

The application image installs the pinned packages in
requirements.lock with pip, including pg8000==1.31.2 for PostgreSQL
access and redis==5.2.1 for Redis access. The compose stack defines
five services on an internal bridge network. The db service runs
postgres:16.4-alpine and loads the single SQL file under db/init. The
cache service runs redis:7.2-alpine. The api service runs the real
ThreadingHTTPServer application on port 8080 through the main entry
environment/fleet_routing.py, which imports every app submodule by
plain absolute name and calls each one while assembling its runtime
manifest on startup. The solve service mounts
only the starting source under environment. The verify service waits
for db, cache and api to report healthy, then runs the full test
suite with REQUIRE_LIVE_INFRA=1, PGHOST=db, REDIS_HOST=cache and
API_BASE_URL=http://api:8080.

When PGHOST is present the persistence module connects through
pg8000.dbapi and executes real SQL. When REDIS_HOST is present the
cache module connects through redis.Redis and runs ping, setex, get,
delete and sadd over TCP. The in-process cache covers runs with no
Redis environment configured. GET /health runs a PostgreSQL SELECT 1
probe and a Redis PING probe and reports both results. Successful
manifest and reservation requests persist to PostgreSQL and cache in
Redis when those services are configured.

## Modules to evolve

1. environment/app/energy_model.py for EV energy estimation.
2. environment/app/ev_router.py for range-constrained routing.
3. environment/app/charger_scheduler.py for charger bay reservations.
4. environment/app/dispatch_api.py for the V1 and V2 API surface.

environment/app/seed_roadgraph.py is a fixture: keep its generated
graph, charger set and manifest set intact. The surrounding platform
modules (config, fleet registry, tariff, telemetry, metrics, health,
manifest history, graph indexing, cache, time windows, reservation
policy, route reporting, persistence, live infrastructure and the HTTP
service) are production services; keep their public behaviour working
while evolving the four modules above. db/init/001_fleet_schema.sql
defines the durable store, including the bay exclusion constraint.

## Energy model contract

Drain per kilometre is max(0.060, 0.165 + 0.011 * grade_pct + 0.012 *
(parcel_mass_kg / 100)) kWh. Leg energy is distance times that factor,
rounded half-up to three decimals, matching NUMERIC(8, 3) storage.
Arrival state of charge is start_soc_pct - energy_kwh / battery_kwh *
100, rounded to three decimals. Arrival below the 15.0 percent floor
must raise SocFloorBreach; arrival exactly at 15.0 percent is legal.
Non-positive distance or battery, negative mass and start SoC outside
0 to 100 are invalid. POST /api/v1/energy/estimate returns 200 with
energy_kwh, arrival_soc_pct, soc_floor_pct and feasible, or 422 with
error soc_floor_breach when the floor would be breached.

## Router contract

plan_ev_route and POST /api/v2/routes/ev minimise drive plus charge
minutes. Driving an edge is legal only when arrival SoC stays at or
above 15.0 percent. Charging happens only at nodes with charger_kw
above zero, never above 90.0 percent SoC, at the node power rating.
When the direct drive would breach the floor, insert charger detours;
the result must stay within 2 percent of the optimal total minutes on
small graphs. Return route, charging_stops (each with node_id,
arrive_soc_pct, depart_soc_pct, charge_minutes, energy_kwh),
distance_km, drive_minutes, charge_minutes, total_minutes,
energy_kwh and arrival_soc_pct. Raise NoFeasibleRoute for unknown
nodes and for trips no charging plan can complete. Results must be
deterministic across repeated calls.

## Bay reservation contract

Reservations occupy half-open intervals [arrive_ts, depart_ts) per bay.
A booking starting exactly when another ends is legal; any true overlap
on the same bay raises BayConflict and the API returns 409. The check
and insert must be atomic: 16 parallel overlapping requests for one bay
yield exactly one success and fifteen conflicts, with no double-booked
bay afterwards. The Postgres schema enforces the same rule with a GiST
exclusion constraint over tstzrange(arrive_ts, depart_ts, '[)');
PostgresBayStore must map that exclusion violation to BayConflict.
Unknown bays and windows with depart at or before arrive are invalid.
Cancelling a reservation frees its window.

## Dispatch contract

POST /api/v1/dispatch is a frozen ICE contract. Its field set, values,
rounding and canonical JSON bytes must remain byte-identical to the
starting implementation for every input. POST /api/v2/dispatch returns
the EV manifest with manifest_id, api_version v2, vehicle_type EV,
route, charging_stops, arrival_soc_pct, energy_kwh, distance_km,
drive_minutes, charge_minutes, eta_minutes and parcel_mass_kg,
consistent with the router and energy model. Unknown routes return
404 and missing fields return 422. GET /api/v2/platform returns the
platform snapshot joining every service module.

## Milestones

M1 is the ICE starting point with seeded graph and V1 regressions. M2
adds the energy model. M3 adds the range-constrained router on top of
M2. M4 adds atomic bay locking and the V2 dispatch surface on top of
M3. Each milestone checkpoint under checkpoints/ carries a verify.sh
script that replays that stage in an isolated copy and reports its
exit code without swallowing failures.
