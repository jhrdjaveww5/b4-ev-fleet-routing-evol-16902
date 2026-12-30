"""Live PostgreSQL and Redis integration for dispatch operations.

This module bridges the routing surface and the backing services in
docker-compose.yml. PostgreSQL access goes through pg8000.dbapi, Redis
access goes through redis.Redis, and every client opened here is
closed in a finally block. When neither service is configured the
helpers report that state and perform no network work, which keeps
focused unit tests offline.
"""

import os

from app import cache_store
from app import persistence

_SEEDED = set()


def environment_flags(environ=None):
    """Report which live backing services the environment configures."""
    env = os.environ if environ is None else environ
    return {
        "postgres_configured": bool(env.get("PGHOST")),
        "redis_configured": bool(env.get("REDIS_HOST")),
        "live_required": env.get("REQUIRE_LIVE_INFRA") == "1",
        "api_base_url": env.get("API_BASE_URL", ""),
    }


def health_status(environ=None):
    """Check PostgreSQL with SELECT 1 and Redis with PING.

    A service that is not configured reports False for its check and
    does not make the overall status fail unless live infrastructure
    is required by the environment.
    """
    env = os.environ if environ is None else environ
    flags = environment_flags(env)
    postgres_ok = False
    redis_ok = False
    errors = {}
    if flags["postgres_configured"]:
        try:
            postgres_ok = persistence.postgres_health(env)
        except Exception as exc:
            errors["postgres"] = type(exc).__name__
    if flags["redis_configured"]:
        try:
            redis_ok = cache_store.redis_health(env)
        except Exception as exc:
            errors["redis"] = type(exc).__name__
    required_ok = True
    if flags["live_required"]:
        required_ok = bool(
            flags["postgres_configured"]
            and flags["redis_configured"]
            and postgres_ok
            and redis_ok)
    configured_ok = True
    if flags["postgres_configured"] and not postgres_ok:
        configured_ok = False
    if flags["redis_configured"] and not redis_ok:
        configured_ok = False
    return {
        "ok": bool(required_ok and configured_ok),
        "postgres": postgres_ok,
        "redis": redis_ok,
        "postgres_configured": flags["postgres_configured"],
        "redis_configured": flags["redis_configured"],
        "live_required": flags["live_required"],
        "errors": errors,
    }


def seed_live_graph(graph, environ=None):
    """Load graph reference rows and charger index keys when live."""
    env = os.environ if environ is None else environ
    summary = {
        "postgres_configured": bool(env.get("PGHOST")),
        "redis_configured": bool(env.get("REDIS_HOST")),
        "nodes": 0,
        "edges": 0,
        "bays": 0,
        "bays_indexed": 0,
    }
    repository = persistence.repository_from_env(env)
    if repository is not None:
        seeded = _seed_once(repository, graph, env)
        summary.update(seeded)
    if env.get("REDIS_HOST"):
        client = cache_store.cache_from_env(env)
        try:
            if not client.ping():
                raise RuntimeError("cache ping failed")
            bay_ids = ["BAY-%s" % node_id for node_id in graph["chargers"]]
            if bay_ids:
                client.sadd("fleet:bays", *bay_ids)
            summary["bays_indexed"] = len(bay_ids)
        finally:
            client.close()
    return summary


def persist_manifest(manifest, graph=None, environ=None):
    """Persist one manifest to PostgreSQL and cache it in Redis."""
    env = os.environ if environ is None else environ
    summary = {
        "postgres_configured": bool(env.get("PGHOST")),
        "redis_configured": bool(env.get("REDIS_HOST")),
        "manifest_id": manifest.get("manifest_id"),
        "stored": False,
        "cached": False,
    }
    repository = persistence.repository_from_env(env)
    if repository is not None:
        if graph is not None:
            _seed_once(repository, graph, env)
        repository.store_manifest(manifest)
        summary["stored"] = True
    if env.get("REDIS_HOST"):
        client = cache_store.cache_from_env(env)
        try:
            if not client.ping():
                raise RuntimeError("cache ping failed")
            client.setex(
                cache_store.manifest_key(manifest["manifest_id"]),
                cache_store.DEFAULT_TTL_SECONDS,
                _canonical(manifest))
            client.sadd(
                cache_store.manifests_index_key(), manifest["manifest_id"])
            summary["cached"] = True
        finally:
            client.close()
    return summary


def persist_reservation(record, graph=None, environ=None):
    """Persist one bay reservation and index it in Redis."""
    env = os.environ if environ is None else environ
    summary = {
        "postgres_configured": bool(env.get("PGHOST")),
        "redis_configured": bool(env.get("REDIS_HOST")),
        "reservation_id": record.get("reservation_id"),
        "stored": False,
        "cached": False,
    }
    repository = persistence.repository_from_env(env)
    if repository is not None:
        if graph is not None:
            _seed_once(repository, graph, env)
            known_bays = {"BAY-%s" % node_id for node_id in graph["chargers"]}
            if record.get("bay_id") not in known_bays:
                summary["skipped_unknown_bay"] = True
                return summary
        repository.store_reservation(record)
        summary["stored"] = True
    if env.get("REDIS_HOST"):
        client = cache_store.cache_from_env(env)
        try:
            if not client.ping():
                raise RuntimeError("cache ping failed")
            client.setex(
                cache_store.reservation_key(record["reservation_id"]),
                cache_store.DEFAULT_TTL_SECONDS,
                _canonical(record))
            client.sadd(
                cache_store.reservations_index_key(),
                record["reservation_id"])
            client.sadd(cache_store.bay_key(record["bay_id"]),
                        record["reservation_id"])
            summary["cached"] = True
        finally:
            client.close()
    return summary


def read_cached_manifest(manifest_id, environ=None):
    """Read one cached manifest, closing the client in a finally block."""
    env = os.environ if environ is None else environ
    client = cache_store.cache_from_env(env)
    try:
        return client.get_json(cache_store.manifest_key(manifest_id))
    finally:
        client.close()


def delete_cached_manifest(manifest_id, environ=None):
    """Delete one cached manifest, closing the client in a finally block."""
    env = os.environ if environ is None else environ
    client = cache_store.cache_from_env(env)
    try:
        return client.delete(cache_store.manifest_key(manifest_id))
    finally:
        client.close()


def _canonical(payload):
    import json

    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _seed_once(repository, graph, env):
    """Seed graph reference rows once per process and database."""
    key = (env.get("PGHOST", ""), env.get("PGDATABASE", ""),
           seed_marker(graph))
    if key in _SEEDED:
        return {"nodes": len(graph["nodes"]), "edges": len(graph["edges"]),
                "bays": len(graph["chargers"])}
    seeded = repository.seed_graph(graph)
    _SEEDED.add(key)
    return seeded


def seed_marker(graph):
    return "%s:%d:%d" % (graph.get("seed"), len(graph["nodes"]),
                         len(graph["edges"]))


def table_counts(environ=None):
    """Return live table row counts, or an empty map when offline."""
    env = os.environ if environ is None else environ
    repository = persistence.repository_from_env(env)
    if repository is None:
        return {}
    return repository.table_counts()


def cache_index_sizes(environ=None):
    """Return Redis index set sizes for manifests and reservations."""
    env = os.environ if environ is None else environ
    if not env.get("REDIS_HOST"):
        return {}
    client = cache_store.cache_from_env(env)
    try:
        if not client.ping():
            raise RuntimeError("cache ping failed")
        return {
            "manifests": len(client.smembers(
                cache_store.manifests_index_key())),
            "reservations": len(client.smembers(
                cache_store.reservations_index_key())),
            "bays": len(client.smembers("fleet:bays")),
        }
    finally:
        client.close()


def live_summary(graph=None, environ=None):
    """Join health, table counts and cache index sizes for operators."""
    env = os.environ if environ is None else environ
    summary = {
        "flags": environment_flags(env),
        "health": health_status(env),
        "tables": {},
        "cache_indexes": {},
    }
    if env.get("PGHOST"):
        summary["tables"] = table_counts(env)
    if env.get("REDIS_HOST"):
        summary["cache_indexes"] = cache_index_sizes(env)
    if graph is not None:
        summary["graph_nodes"] = len(graph["nodes"])
        summary["graph_chargers"] = len(graph["chargers"])
    return summary
