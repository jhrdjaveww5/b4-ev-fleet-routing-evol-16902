"""Process metrics with a Prometheus style text rendering.

Counters track request outcomes, gauges track current occupancy and a
small latency summary covers route planning. Rendering is plain text so
the scrape endpoint needs no extra dependency.
"""

import threading

from app.telemetry import describe


class MetricsRegistry:
    def __init__(self):
        self._counters = {}
        self._gauges = {}
        self._latencies = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(name, labels):
        if not labels:
            return name, ()
        items = tuple(sorted((str(k), str(v)) for k, v in labels.items()))
        return name, items

    def increment(self, name, amount=1.0, labels=None):
        key = self._key(name, labels)
        with self._lock:
            self._counters[key] = self._counters.get(key, 0.0) + float(amount)
            return self._counters[key]

    def set_gauge(self, name, value, labels=None):
        key = self._key(name, labels)
        with self._lock:
            self._gauges[key] = float(value)
            return self._gauges[key]

    def observe_latency(self, name, milliseconds):
        with self._lock:
            bucket = self._latencies.setdefault(name, [])
            bucket.append(float(milliseconds))
            if len(bucket) > 1000:
                del bucket[:len(bucket) - 1000]

    def counter_value(self, name, labels=None):
        with self._lock:
            return self._counters.get(self._key(name, labels), 0.0)

    def snapshot(self):
        with self._lock:
            counters = [
                {"name": name, "labels": dict(labels), "value": value}
                for (name, labels), value in sorted(self._counters.items())
            ]
            gauges = [
                {"name": name, "labels": dict(labels), "value": value}
                for (name, labels), value in sorted(self._gauges.items())
            ]
            latencies = {
                name: describe(values)
                for name, values in sorted(self._latencies.items())
            }
        return {"counters": counters, "gauges": gauges, "latencies_ms": latencies}

    @staticmethod
    def _render_labels(labels):
        if not labels:
            return ""
        inner = ",".join('%s="%s"' % item for item in labels)
        return "{%s}" % inner

    def render_text(self):
        lines = []
        with self._lock:
            counter_items = sorted(self._counters.items())
            gauge_items = sorted(self._gauges.items())
        seen = set()
        for (name, labels), value in counter_items:
            if name not in seen:
                lines.append("# TYPE %s counter" % name)
                seen.add(name)
            lines.append("%s%s %s" % (name, self._render_labels(labels), value))
        for (name, labels), value in gauge_items:
            if name not in seen:
                lines.append("# TYPE %s gauge" % name)
                seen.add(name)
            lines.append("%s%s %s" % (name, self._render_labels(labels), value))
        return "\n".join(lines) + ("\n" if lines else "")
