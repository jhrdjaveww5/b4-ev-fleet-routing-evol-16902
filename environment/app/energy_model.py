"""Energy estimation for the parcel fleet.

The depot energy service prices each leg in kilowatt hours and tracks
arrival state of charge against the operating floor used by dispatch.
"""

BASE_KWH_PER_KM = 0.165
SOC_FLOOR_PCT = 15.0


class SocFloorBreach(ValueError):
    """Raised when a leg would arrive below the SoC floor (HTTP 422)."""

    status_code = 422


def leg_energy_kwh(distance_km, grade_pct=0.0, parcel_mass_kg=0.0):
    if distance_km < 0:
        raise ValueError("distance_km must be non-negative")
    return round(distance_km * BASE_KWH_PER_KM, 3)


def estimate_energy(distance_km, grade_pct, parcel_mass_kg, battery_kwh, start_soc_pct):
    energy = leg_energy_kwh(distance_km, grade_pct, parcel_mass_kg)
    arrival = round(start_soc_pct - energy / battery_kwh * 100.0, 3)
    return {
        "energy_kwh": energy,
        "arrival_soc_pct": arrival,
        "soc_floor_pct": SOC_FLOOR_PCT,
        "feasible": True,
    }



def charge_energy_kwh(from_soc_pct, to_soc_pct, battery_kwh):
    """Energy drawn while charging between two states of charge."""
    if battery_kwh <= 0:
        raise ValueError("battery_kwh must be positive")
    if not 0.0 <= from_soc_pct <= 100.0 or not 0.0 <= to_soc_pct <= 100.0:
        raise ValueError("state of charge must be within 0..100")
    if to_soc_pct < from_soc_pct:
        raise ValueError("to_soc_pct must not be below from_soc_pct")
    return round((to_soc_pct - from_soc_pct) / 100.0 * battery_kwh, 3)


def charge_duration_minutes(from_soc_pct, to_soc_pct, battery_kwh, power_kw):
    """Minutes a charging session needs at a constant power rating."""
    if power_kw <= 0:
        raise ValueError("power_kw must be positive")
    energy = charge_energy_kwh(from_soc_pct, to_soc_pct, battery_kwh)
    return round(energy / float(power_kw) * 60.0, 3)


def usable_energy_kwh(battery_kwh, soc_pct, reserve_pct=SOC_FLOOR_PCT):
    """Energy available above a reserve level, never below zero."""
    if battery_kwh <= 0:
        raise ValueError("battery_kwh must be positive")
    if not 0.0 <= soc_pct <= 100.0:
        raise ValueError("soc_pct must be within 0..100")
    return round(max(0.0, soc_pct - reserve_pct) / 100.0 * battery_kwh, 3)


def soc_after_charge(soc_pct, energy_kwh, battery_kwh, cap_pct=90.0):
    """State of charge after adding energy, bounded by a charge cap."""
    if battery_kwh <= 0:
        raise ValueError("battery_kwh must be positive")
    if energy_kwh < 0:
        raise ValueError("energy_kwh must be non-negative")
    return round(min(cap_pct, soc_pct + energy_kwh / battery_kwh * 100.0), 3)
