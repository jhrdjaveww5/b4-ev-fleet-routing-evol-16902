"""Component health reporting for load balancer and ops checks.

Each component reports a small status record. The aggregate view is
healthy only when every required component is healthy, which matches
how the container orchestrator gates traffic.
"""

import time


def component(name, healthy, detail="", required=True):
    return {
        "name": str(name),
        "status": "healthy" if healthy else "unhealthy",
        "required": bool(required),
        "detail": str(detail),
    }


def graph_component(graph):
    nodes = graph.get("nodes", {}) if isinstance(graph, dict) else {}
    edges = graph.get("edges", []) if isinstance(graph, dict) else []
    chargers = graph.get("chargers", []) if isinstance(graph, dict) else []
    healthy = bool(nodes) and bool(edges)
    detail = "%d nodes, %d edges, %d chargers" % (len(nodes), len(edges), len(chargers))
    return component("road_graph", healthy, detail)


def store_component(store):
    try:
        rows = store.list_reservations()
        return component("bay_store", True, "%d reservations held" % len(rows))
    except Exception as exc:
        return component("bay_store", False, "store check raised %s" % type(exc).__name__)


def settings_component(settings):
    try:
        view = settings.redacted()
        return component("settings", True, "port %s" % view["port"])
    except Exception:
        return component("settings", False, "settings unavailable")


def cache_component(cache, required=False):
    if cache is None:
        return component("cache", True, "not configured", required=required)
    try:
        stats = cache.stats()
        return component(
            "cache", True,
            "%d entries, %d hits" % (stats["entries"], stats["hits"]),
            required=required)
    except Exception as exc:
        return component(
            "cache", False, "cache check raised %s" % type(exc).__name__,
            required=required)


def aggregate(components):
    required = [c for c in components if c["required"]]
    healthy = all(c["status"] == "healthy" for c in required)
    degraded = [c["name"] for c in components if c["status"] != "healthy"]
    return {
        "status": "healthy" if healthy else "unhealthy",
        "checked_at_epoch": round(time.time(), 3),
        "components": components,
        "degraded": degraded,
    }


def service_health(graph, store, settings=None, cache=None, metrics=None):
    parts = [graph_component(graph), store_component(store)]
    if settings is not None:
        parts.append(settings_component(settings))
    parts.append(cache_component(cache))
    if metrics is not None:
        snapshot = metrics.snapshot()
        parts.append(component(
            "metrics", True, "%d counters" % len(snapshot["counters"]),
            required=False))
    return aggregate(parts)
