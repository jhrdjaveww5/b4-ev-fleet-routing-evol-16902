"""Energy estimation for the parcel fleet.

Baseline behaviour (pre-evolution): a flat per-kilometre factor borrowed
from the ICE fuel model. Grade, parcel mass and the state-of-charge floor
are not yet modelled; the EV evolution task adds them.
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
