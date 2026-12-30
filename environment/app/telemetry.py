"""Operational telemetry collected inside the routing process.

Events are kept in a bounded ring buffer and summarised for the health
endpoint. The buffer is deliberately small: durable reporting belongs
in the warehouse pipeline, while this view answers what the process has
seen since it started.
"""

import threading
import time
from collections import deque


class TelemetryBuffer:
    def __init__(self, capacity=2000):
        if capacity < 10:
            raise ValueError("capacity must be at least 10")
        self._events = deque(maxlen=int(capacity))
        self._lock = threading.Lock()
        self._dropped = 0

    def record(self, kind, value=None, tags=None):
        event = {
            "kind": str(kind),
            "value": value,
            "tags": dict(tags or {}),
            "recorded_at": round(time.time(), 3),
        }
        with self._lock:
            if len(self._events) == self._events.maxlen:
                self._dropped += 1
            self._events.append(event)
        return dict(event)

    def snapshot(self):
        with self._lock:
            return [dict(event) for event in self._events]

    def counts_by_kind(self):
        counts = {}
        for event in self.snapshot():
            counts[event["kind"]] = counts.get(event["kind"], 0) + 1
        return dict(sorted(counts.items()))

    def values(self, kind):
        return [e["value"] for e in self.snapshot()
                if e["kind"] == kind and isinstance(e["value"], (int, float))]

    def summary(self):
        events = self.snapshot()
        return {
            "events": len(events),
            "dropped": self._dropped,
            "kinds": self.counts_by_kind(),
            "oldest_at": events[0]["recorded_at"] if events else None,
            "newest_at": events[-1]["recorded_at"] if events else None,
        }


def percentile(values, pct):
    """Nearest rank percentile for latency style measurements."""
    if not values:
        raise ValueError("percentile needs at least one value")
    if pct < 0 or pct > 100:
        raise ValueError("pct must be between 0 and 100")
    ordered = sorted(float(v) for v in values)
    rank = max(1, int(round(pct / 100.0 * len(ordered))))
    return ordered[min(rank, len(ordered)) - 1]


def describe(values):
    if not values:
        return {"count": 0, "mean": None, "p50": None, "p95": None, "max": None}
    numbers = [float(v) for v in values]
    return {
        "count": len(numbers),
        "mean": round(sum(numbers) / len(numbers), 3),
        "p50": round(percentile(numbers, 50), 3),
        "p95": round(percentile(numbers, 95), 3),
        "max": round(max(numbers), 3),
        "min": round(min(numbers), 3),
    }


def histogram(values, bucket_width):
    if bucket_width <= 0:
        raise ValueError("bucket_width must be positive")
    buckets = {}
    for value in values:
        start = int(float(value) // bucket_width) * bucket_width
        label = "%s-%s" % (start, start + bucket_width)
        buckets[label] = buckets.get(label, 0) + 1
    return dict(sorted(buckets.items(), key=lambda item: float(item[0].split("-")[0])))
