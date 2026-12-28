"""Charger bay reservations.

Baseline behaviour (pre-evolution): reservations are appended without an
overlap check, so parallel dispatches can double-book a bay. The Postgres
schema already carries the exclusion constraint; the application layer
must honour the same half-open interval rule atomically.
"""

from datetime import datetime, timezone


class BayConflict(ValueError):
    status_code = 409


def parse_ts(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class BayStore:
    """In-memory bay reservation store used by the offline verifier."""

    def __init__(self, bay_ids):
        self.bay_ids = list(bay_ids)
        self._reservations = []
        self._seq = 0

    def reserve(self, bay_id, vehicle_id, arrive_ts, depart_ts):
        if bay_id not in self.bay_ids:
            raise ValueError("unknown bay_id")
        arrive = parse_ts(arrive_ts)
        depart = parse_ts(depart_ts)
        if depart <= arrive:
            raise ValueError("depart_ts must be after arrive_ts")
        self._seq += 1
        record = {
            "reservation_id": "RES-%04d" % self._seq,
            "bay_id": bay_id,
            "vehicle_id": vehicle_id,
            "arrive_ts": arrive.isoformat(),
            "depart_ts": depart.isoformat(),
            "status": "confirmed",
        }
        self._reservations.append(record)
        return dict(record)

    def cancel(self, reservation_id):
        before = len(self._reservations)
        self._reservations = [r for r in self._reservations if r["reservation_id"] != reservation_id]
        return len(self._reservations) != before

    def list_reservations(self, bay_id=None):
        rows = self._reservations
        if bay_id is not None:
            rows = [r for r in rows if r["bay_id"] == bay_id]
        return [dict(r) for r in rows]
