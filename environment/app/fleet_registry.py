"""Vehicle registry for depot operations.

The registry tracks which vans exist, where they are based and whether
they can accept work. Dispatch consults it before assigning a manifest
so a van in maintenance never receives a route.
"""

import threading

from app.errors import ConflictProblem, UnknownResourceProblem, ValidationProblem
from app.validation import bounded_number, choice, clean_identifier

VEHICLE_STATUSES = ("available", "on_route", "charging", "maintenance", "retired")
POWERTRAINS = ("ICE", "EV")

_ALLOWED_TRANSITIONS = {
    "available": {"on_route", "charging", "maintenance", "retired"},
    "on_route": {"available", "charging", "maintenance"},
    "charging": {"available", "maintenance"},
    "maintenance": {"available", "retired"},
    "retired": set(),
}


class FleetRegistry:
    """Thread safe in-memory vehicle catalogue for one process."""

    def __init__(self):
        self._vehicles = {}
        self._lock = threading.Lock()

    def register(self, vehicle_id, powertrain, depot_id, battery_kwh=None,
                 payload_capacity_kg=800.0):
        vehicle_id = clean_identifier(vehicle_id, "vehicle_id")
        powertrain = choice(powertrain, "powertrain", POWERTRAINS)
        depot_id = clean_identifier(depot_id, "depot_id")
        capacity = bounded_number(
            payload_capacity_kg, "payload_capacity_kg", 1.0, 5000.0)
        if powertrain == "EV":
            if battery_kwh is None:
                raise ValidationProblem("EV vehicles need battery_kwh")
            battery = bounded_number(battery_kwh, "battery_kwh", 5.0, 500.0)
        else:
            battery = None
        record = {
            "vehicle_id": vehicle_id,
            "powertrain": powertrain,
            "depot_id": depot_id,
            "battery_kwh": battery,
            "payload_capacity_kg": capacity,
            "status": "available",
            "completed_manifests": 0,
        }
        with self._lock:
            if vehicle_id in self._vehicles:
                raise ConflictProblem("vehicle already registered: %s" % vehicle_id)
            self._vehicles[vehicle_id] = record
        return dict(record)

    def get(self, vehicle_id):
        with self._lock:
            record = self._vehicles.get(vehicle_id)
        if record is None:
            raise UnknownResourceProblem("vehicle", vehicle_id)
        return dict(record)

    def transition(self, vehicle_id, next_status):
        next_status = choice(next_status, "status", VEHICLE_STATUSES)
        with self._lock:
            record = self._vehicles.get(vehicle_id)
            if record is None:
                raise UnknownResourceProblem("vehicle", vehicle_id)
            current = record["status"]
            if next_status != current and next_status not in _ALLOWED_TRANSITIONS[current]:
                raise ConflictProblem(
                    "vehicle %s cannot move from %s to %s"
                    % (vehicle_id, current, next_status))
            record["status"] = next_status
            if current == "on_route" and next_status == "available":
                record["completed_manifests"] += 1
            return dict(record)

    def available(self, powertrain=None, depot_id=None, min_capacity_kg=0.0):
        rows = []
        with self._lock:
            snapshot = [dict(r) for r in self._vehicles.values()]
        for record in snapshot:
            if record["status"] != "available":
                continue
            if powertrain is not None and record["powertrain"] != powertrain:
                continue
            if depot_id is not None and record["depot_id"] != depot_id:
                continue
            if record["payload_capacity_kg"] < min_capacity_kg:
                continue
            rows.append(record)
        rows.sort(key=lambda r: (r["completed_manifests"], r["vehicle_id"]))
        return rows

    def pick_for_manifest(self, parcel_mass_kg, powertrain="EV", depot_id=None):
        """Choose the least recently used suitable van, if any."""
        candidates = self.available(
            powertrain=powertrain, depot_id=depot_id,
            min_capacity_kg=float(parcel_mass_kg))
        return candidates[0] if candidates else None

    def summary(self):
        with self._lock:
            snapshot = [dict(r) for r in self._vehicles.values()]
        by_status = {status: 0 for status in VEHICLE_STATUSES}
        by_powertrain = {kind: 0 for kind in POWERTRAINS}
        for record in snapshot:
            by_status[record["status"]] += 1
            by_powertrain[record["powertrain"]] += 1
        return {
            "vehicles": len(snapshot),
            "by_status": by_status,
            "by_powertrain": by_powertrain,
            "completed_manifests": sum(r["completed_manifests"] for r in snapshot),
        }
