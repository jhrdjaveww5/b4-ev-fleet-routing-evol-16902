"""Charging tariff and session cost calculations.

Depot finance reconciles charger invoices against dispatch records, so
session pricing lives in one auditable place. Rates vary by time of day
and a small session fee covers bay turnaround.
"""

from decimal import Decimal, ROUND_HALF_UP

PEAK_START_HOUR = 16
PEAK_END_HOUR = 20
OFF_PEAK_RATE = Decimal("0.24")
STANDARD_RATE = Decimal("0.34")
PEAK_RATE = Decimal("0.49")
SESSION_FEE = Decimal("1.20")
IDLE_FEE_PER_MINUTE = Decimal("0.10")
IDLE_GRACE_MINUTES = 10


def _money(value):
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def rate_for_hour(hour):
    """Return the per kWh rate label and value for a local hour."""
    if hour < 0 or hour > 23:
        raise ValueError("hour must be between 0 and 23")
    if PEAK_START_HOUR <= hour < PEAK_END_HOUR:
        return "peak", PEAK_RATE
    if hour < 6 or hour >= 22:
        return "off_peak", OFF_PEAK_RATE
    return "standard", STANDARD_RATE


def session_cost(energy_kwh, start_hour, idle_minutes=0.0):
    if energy_kwh < 0:
        raise ValueError("energy_kwh must be non-negative")
    if idle_minutes < 0:
        raise ValueError("idle_minutes must be non-negative")
    label, rate = rate_for_hour(int(start_hour))
    energy_charge = Decimal(str(energy_kwh)) * rate
    billable_idle = max(0.0, float(idle_minutes) - IDLE_GRACE_MINUTES)
    idle_charge = Decimal(str(billable_idle)) * IDLE_FEE_PER_MINUTE
    total = energy_charge + idle_charge + (SESSION_FEE if energy_kwh > 0 else Decimal("0"))
    return {
        "tariff": label,
        "rate_per_kwh": float(rate),
        "energy_kwh": round(float(energy_kwh), 3),
        "energy_charge": _money(energy_charge),
        "idle_minutes": round(float(idle_minutes), 3),
        "idle_charge": _money(idle_charge),
        "session_fee": _money(SESSION_FEE if energy_kwh > 0 else Decimal("0")),
        "total": _money(total),
        "currency": "EUR",
    }


def estimate_route_charging_cost(charging_stops, start_hour):
    """Price every stop on a route, advancing the clock between stops."""
    lines = []
    hour = int(start_hour)
    for stop in charging_stops:
        line = session_cost(stop.get("energy_kwh", 0.0), hour)
        line["node_id"] = stop.get("node_id")
        lines.append(line)
        elapsed_hours = int(stop.get("charge_minutes", 0.0) // 60)
        hour = (hour + elapsed_hours) % 24
    return {
        "stops": lines,
        "total": _money(sum(Decimal(str(line["total"])) for line in lines)),
        "energy_kwh": round(sum(line["energy_kwh"] for line in lines), 3),
        "currency": "EUR",
    }


def monthly_statement(sessions):
    """Aggregate priced sessions into a finance statement."""
    by_tariff = {}
    total_energy = 0.0
    total_cost = Decimal("0")
    for session in sessions:
        label = session["tariff"]
        bucket = by_tariff.setdefault(
            label, {"sessions": 0, "energy_kwh": 0.0, "total": Decimal("0")})
        bucket["sessions"] += 1
        bucket["energy_kwh"] += session["energy_kwh"]
        bucket["total"] += Decimal(str(session["total"]))
        total_energy += session["energy_kwh"]
        total_cost += Decimal(str(session["total"]))
    return {
        "sessions": len(sessions),
        "energy_kwh": round(total_energy, 3),
        "total": _money(total_cost),
        "currency": "EUR",
        "by_tariff": {
            label: {"sessions": b["sessions"],
                    "energy_kwh": round(b["energy_kwh"], 3),
                    "total": _money(b["total"])}
            for label, b in sorted(by_tariff.items())
        },
    }
