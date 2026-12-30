"""Depot booking policy for charger bays.

Policy decides how far ahead a bay may be booked, how long a session
may run and which bay suits a vehicle. The store enforces occupancy;
this module keeps the business rules beside it for the booking API and
the depot dashboard.
"""

from datetime import timedelta

from app.time_windows import duration_minutes, make_window, parse_instant, utilisation

MIN_SESSION_MINUTES = 10
MAX_SESSION_MINUTES = 240
MAX_ADVANCE_DAYS = 14
TURNAROUND_MINUTES = 5


def validate_booking_window(arrive_ts, depart_ts, now=None):
    window = make_window(arrive_ts, depart_ts)
    minutes = duration_minutes(window)
    if minutes < MIN_SESSION_MINUTES:
        raise ValueError("session must run at least %d minutes" % MIN_SESSION_MINUTES)
    if minutes > MAX_SESSION_MINUTES:
        raise ValueError("session must run at most %d minutes" % MAX_SESSION_MINUTES)
    if now is not None:
        moment = parse_instant(now)
        if window[0] < moment - timedelta(minutes=TURNAROUND_MINUTES):
            raise ValueError("session start is in the past")
        if window[0] > moment + timedelta(days=MAX_ADVANCE_DAYS):
            raise ValueError("session starts beyond the booking horizon")
    return {
        "arrive_ts": window[0].isoformat(),
        "depart_ts": window[1].isoformat(),
        "minutes": minutes,
    }


def suggested_departure(arrive_ts, energy_needed_kwh, power_kw):
    if energy_needed_kwh < 0:
        raise ValueError("energy_needed_kwh must be non-negative")
    if power_kw <= 0:
        raise ValueError("power_kw must be positive")
    charge_minutes = energy_needed_kwh / float(power_kw) * 60.0
    total = max(MIN_SESSION_MINUTES, charge_minutes + TURNAROUND_MINUTES)
    start = parse_instant(arrive_ts)
    return {
        "arrive_ts": start.isoformat(),
        "depart_ts": (start + timedelta(minutes=total)).isoformat(),
        "charge_minutes": round(charge_minutes, 3),
        "booked_minutes": round(total, 3),
    }


def rank_bays(bays, reservations, arrive_ts, depart_ts):
    """Score bays for a window by power and current load that day."""
    window = make_window(arrive_ts, depart_ts)
    day_start = window[0].replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)
    ranked = []
    for bay in bays:
        rows = [r for r in reservations if r["bay_id"] == bay["bay_id"]]
        windows = [(r["arrive_ts"], r["depart_ts"]) for r in rows]
        load = utilisation(windows, day_start, day_end) if windows else {
            "utilisation_pct": 0.0, "busy_minutes": 0.0}
        score = bay["power_kw"] - load["utilisation_pct"]
        ranked.append({
            "bay_id": bay["bay_id"],
            "node_id": bay.get("node_id"),
            "power_kw": bay["power_kw"],
            "booked_minutes_today": load["busy_minutes"],
            "utilisation_pct": load["utilisation_pct"],
            "score": round(score, 3),
        })
    ranked.sort(key=lambda row: (-row["score"], row["bay_id"]))
    return ranked


def occupancy_report(reservations, horizon_start, horizon_end):
    by_bay = {}
    for row in reservations:
        by_bay.setdefault(row["bay_id"], []).append(
            (row["arrive_ts"], row["depart_ts"]))
    report = {}
    for bay_id in sorted(by_bay):
        report[bay_id] = utilisation(by_bay[bay_id], horizon_start, horizon_end)
        report[bay_id]["reservations"] = len(by_bay[bay_id])
    return report
