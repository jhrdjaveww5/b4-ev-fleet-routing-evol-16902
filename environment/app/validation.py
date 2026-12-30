"""Input validation helpers shared by the API and domain services.

Each helper returns a cleaned value or raises ValueError with a field
specific message. Keeping the checks here means the HTTP adapter, the
batch importer and the test fixtures all enforce identical bounds.
"""

import math
import re

_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$")


def require_fields(payload, fields):
    """Raise KeyError for the first absent field, preserving order."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    for name in fields:
        if name not in payload or payload[name] is None:
            raise KeyError(name)
    return payload


def clean_identifier(value, field_name):
    text = str(value).strip()
    if not _IDENTIFIER_RE.match(text):
        raise ValueError("%s must be a plain identifier" % field_name)
    return text


def clean_text(value, field_name, max_length=200):
    text = " ".join(str(value).split())
    if not text:
        raise ValueError("%s must not be empty" % field_name)
    if len(text) > max_length:
        raise ValueError("%s exceeds %d characters" % (field_name, max_length))
    return text


def finite_number(value, field_name):
    if isinstance(value, bool):
        raise ValueError("%s must be a number" % field_name)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError("%s must be a number" % field_name)
    if not math.isfinite(number):
        raise ValueError("%s must be finite" % field_name)
    return number


def bounded_number(value, field_name, minimum, maximum, inclusive_min=True):
    number = finite_number(value, field_name)
    below = number < minimum if inclusive_min else number <= minimum
    if below or number > maximum:
        raise ValueError(
            "%s must be between %s and %s" % (field_name, minimum, maximum))
    return number


def positive_number(value, field_name, maximum=1000000.0):
    return bounded_number(value, field_name, 0.0, maximum, inclusive_min=False)


def non_negative_number(value, field_name, maximum=1000000.0):
    return bounded_number(value, field_name, 0.0, maximum, inclusive_min=True)


def percentage(value, field_name="soc_pct"):
    return bounded_number(value, field_name, 0.0, 100.0)


def whole_number(value, field_name, minimum, maximum):
    if isinstance(value, bool):
        raise ValueError("%s must be a whole number" % field_name)
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError("%s must be a whole number" % field_name)
    if float(value) != number:
        raise ValueError("%s must be a whole number" % field_name)
    if number < minimum or number > maximum:
        raise ValueError(
            "%s must be between %d and %d" % (field_name, minimum, maximum))
    return number


def choice(value, field_name, allowed):
    text = str(value).strip()
    if text not in allowed:
        raise ValueError(
            "%s must be one of %s" % (field_name, ", ".join(sorted(allowed))))
    return text


def coordinate_pair(x_km, y_km):
    """Validate a planar grid coordinate used by the road graph."""
    x_value = bounded_number(x_km, "x_km", -1000.0, 1000.0)
    y_value = bounded_number(y_km, "y_km", -1000.0, 1000.0)
    return x_value, y_value


def pagination_params(payload, default_limit=50, max_limit=500):
    payload = payload or {}
    limit = whole_number(payload.get("limit", default_limit), "limit", 1, max_limit)
    offset = whole_number(payload.get("offset", 0), "offset", 0, 1000000)
    return limit, offset


def page_slice(rows, limit, offset):
    """Return one page plus the total count for list endpoints."""
    total = len(rows)
    page = rows[offset:offset + limit]
    return {
        "items": page,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(page) < total,
    }


def dispatch_payload(payload):
    """Validate and normalise a dispatch request mapping."""
    require_fields(payload, ("origin", "destination"))
    return {
        "origin": clean_identifier(payload["origin"], "origin"),
        "destination": clean_identifier(payload["destination"], "destination"),
        "parcel_mass_kg": non_negative_number(
            payload.get("parcel_mass_kg", 0.0), "parcel_mass_kg",
            maximum=5000.0),
    }


def ev_dispatch_payload(payload):
    """Validate and normalise an EV dispatch request mapping."""
    base = dispatch_payload(payload)
    require_fields(payload, ("battery_kwh", "start_soc_pct"))
    base["battery_kwh"] = positive_number(
        payload["battery_kwh"], "battery_kwh", maximum=500.0)
    base["start_soc_pct"] = percentage(payload["start_soc_pct"], "start_soc_pct")
    return base


def energy_payload(payload):
    """Validate and normalise an energy estimate request mapping."""
    require_fields(payload, ("distance_km", "battery_kwh", "start_soc_pct"))
    return {
        "distance_km": positive_number(payload["distance_km"], "distance_km"),
        "grade_pct": bounded_number(
            payload.get("grade_pct", 0.0), "grade_pct", -30.0, 30.0),
        "parcel_mass_kg": non_negative_number(
            payload.get("parcel_mass_kg", 0.0), "parcel_mass_kg",
            maximum=5000.0),
        "battery_kwh": positive_number(
            payload["battery_kwh"], "battery_kwh", maximum=500.0),
        "start_soc_pct": percentage(payload["start_soc_pct"], "start_soc_pct"),
    }


def reservation_payload(payload):
    """Validate and normalise a charger bay reservation mapping."""
    require_fields(payload, ("bay_id", "vehicle_id", "arrive_ts", "depart_ts"))
    return {
        "bay_id": clean_identifier(payload["bay_id"], "bay_id"),
        "vehicle_id": clean_identifier(payload["vehicle_id"], "vehicle_id"),
        "arrive_ts": clean_text(payload["arrive_ts"], "arrive_ts", 64),
        "depart_ts": clean_text(payload["depart_ts"], "depart_ts", 64),
    }


def route_payload(payload):
    """Validate and normalise an EV route planning request mapping."""
    return ev_dispatch_payload(payload)
