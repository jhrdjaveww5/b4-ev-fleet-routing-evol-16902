"""Manifest registry backing dispatch history and depot search.

Every manifest the API issues is recorded here with a lifecycle status.
The store is intentionally simple because Postgres remains the durable
record; this view serves the running process and its health checks.
"""

import copy
import threading

from app.errors import ConflictProblem, UnknownResourceProblem
from app.validation import page_slice

MANIFEST_STATUSES = ("issued", "accepted", "en_route", "delivered", "cancelled")
_TRANSITIONS = {
    "issued": {"accepted", "cancelled"},
    "accepted": {"en_route", "cancelled"},
    "en_route": {"delivered"},
    "delivered": set(),
    "cancelled": set(),
}


class ManifestStore:
    def __init__(self, capacity=10000):
        self.capacity = int(capacity)
        self._records = {}
        self._order = []
        self._lock = threading.Lock()

    def record(self, manifest):
        manifest_id = manifest.get("manifest_id")
        if not manifest_id:
            raise ValueError("manifest needs a manifest_id")
        stored = copy.deepcopy(manifest)
        stored.setdefault("status", "issued")
        with self._lock:
            existing = self._records.get(manifest_id)
            if existing is not None:
                # Reissuing an identical manifest keeps its lifecycle.
                stored["status"] = existing["status"]
                self._records[manifest_id] = stored
                return copy.deepcopy(stored)
            if len(self._order) >= self.capacity:
                oldest = self._order.pop(0)
                self._records.pop(oldest, None)
            self._records[manifest_id] = stored
            self._order.append(manifest_id)
        return copy.deepcopy(stored)

    def get(self, manifest_id):
        with self._lock:
            record = self._records.get(manifest_id)
        if record is None:
            raise UnknownResourceProblem("manifest", manifest_id)
        return copy.deepcopy(record)

    def transition(self, manifest_id, next_status):
        if next_status not in MANIFEST_STATUSES:
            raise ValueError("unknown manifest status: %s" % next_status)
        with self._lock:
            record = self._records.get(manifest_id)
            if record is None:
                raise UnknownResourceProblem("manifest", manifest_id)
            current = record["status"]
            if next_status != current and next_status not in _TRANSITIONS[current]:
                raise ConflictProblem(
                    "manifest %s cannot move from %s to %s"
                    % (manifest_id, current, next_status))
            record["status"] = next_status
            return copy.deepcopy(record)

    def search(self, api_version=None, vehicle_type=None, status=None,
               origin=None, destination=None, limit=50, offset=0):
        with self._lock:
            rows = [copy.deepcopy(self._records[mid]) for mid in self._order]
        filters = (
            ("api_version", api_version),
            ("vehicle_type", vehicle_type),
            ("status", status),
            ("origin", origin),
            ("destination", destination),
        )
        for field_name, wanted in filters:
            if wanted is not None:
                rows = [row for row in rows if row.get(field_name) == wanted]
        rows.reverse()
        return page_slice(rows, limit, offset)

    def summary(self):
        with self._lock:
            rows = [dict(self._records[mid]) for mid in self._order]
        by_status = {status: 0 for status in MANIFEST_STATUSES}
        by_version = {}
        for row in rows:
            by_status[row["status"]] += 1
            version = row.get("api_version", "unknown")
            by_version[version] = by_version.get(version, 0) + 1
        return {
            "manifests": len(rows),
            "by_status": by_status,
            "by_api_version": dict(sorted(by_version.items())),
            "parcel_mass_kg": round(
                sum(float(r.get("parcel_mass_kg", 0.0)) for r in rows), 3),
        }
