"""Cache access for graph, tariff, manifest and reservation lookups.

When REDIS_HOST is present this module uses the real redis.Redis client
over TCP, including ping, setex, get, delete and sadd. The in-process
TtlCache with the same surface covers runs with no Redis environment
configured, such as focused unit tests. Every Redis client opened by
the health helper is closed in a finally block.
"""

import json
import os
import threading
import time

KEY_PREFIX = "fleet"
DEFAULT_TTL_SECONDS = 300


def manifest_key(manifest_id):
    return "%s:manifest:%s" % (KEY_PREFIX, manifest_id)


def reservation_key(reservation_id):
    return "%s:reservation:%s" % (KEY_PREFIX, reservation_id)


def bay_key(bay_id):
    return "%s:bay:%s" % (KEY_PREFIX, bay_id)


def manifests_index_key():
    return "%s:manifests" % KEY_PREFIX


def reservations_index_key():
    return "%s:reservations" % KEY_PREFIX



class TtlCache:
    def __init__(self, max_entries=512, default_ttl_seconds=300.0, clock=None):
        if max_entries < 1:
            raise ValueError("max_entries must be positive")
        self.max_entries = int(max_entries)
        self.default_ttl_seconds = float(default_ttl_seconds)
        self._clock = clock or time.monotonic
        self._entries = {}
        self._hits = 0
        self._misses = 0
        self._lock = threading.Lock()

    def _purge_expired_locked(self, now):
        expired = [key for key, (_value, expiry) in self._entries.items()
                   if expiry is not None and expiry <= now]
        for key in expired:
            del self._entries[key]
        return len(expired)

    def get(self, key, default=None):
        now = self._clock()
        with self._lock:
            self._purge_expired_locked(now)
            entry = self._entries.get(key)
            if entry is None:
                self._misses += 1
                return default
            self._hits += 1
            value = entry[0]
            # Refresh recency by reinserting at the tail.
            del self._entries[key]
            self._entries[key] = entry
            return value

    def set(self, key, value, ttl_seconds=None):
        ttl = self.default_ttl_seconds if ttl_seconds is None else float(ttl_seconds)
        expiry = None if ttl <= 0 else self._clock() + ttl
        with self._lock:
            self._purge_expired_locked(self._clock())
            if key in self._entries:
                del self._entries[key]
            while len(self._entries) >= self.max_entries:
                oldest = next(iter(self._entries))
                del self._entries[oldest]
            self._entries[key] = (value, expiry)
        return value

    def get_or_set(self, key, producer, ttl_seconds=None):
        sentinel = object()
        cached = self.get(key, sentinel)
        if cached is not sentinel:
            return cached
        produced = producer()
        return self.set(key, produced, ttl_seconds=ttl_seconds)

    def delete(self, key):
        with self._lock:
            return self._entries.pop(key, None) is not None

    def clear(self):
        with self._lock:
            removed = len(self._entries)
            self._entries.clear()
            return removed

    def keys(self, prefix=""):
        with self._lock:
            self._purge_expired_locked(self._clock())
            return sorted(k for k in self._entries if str(k).startswith(prefix))

    def ping(self):
        return True

    def setex(self, key, ttl_seconds, value):
        self.set(key, value, ttl_seconds=float(ttl_seconds))
        return True

    def sadd(self, key, *members):
        current = self.get(key, None)
        bucket = set(current) if isinstance(current, (set, list, tuple)) else set()
        before = len(bucket)
        bucket.update(str(member) for member in members)
        self.set(key, sorted(bucket))
        return len(bucket) - before

    def smembers(self, key):
        current = self.get(key, None)
        return set(current) if isinstance(current, (set, list, tuple)) else set()

    def ttl(self, key):
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return -2
            if entry[1] is None:
                return -1
            return max(0, int(entry[1] - self._clock()))

    def set_json(self, key, payload, ttl_seconds=None):
        return self.set(key, json.dumps(payload, sort_keys=True),
                        ttl_seconds=ttl_seconds)

    def get_json(self, key):
        raw = self.get(key)
        return json.loads(raw) if isinstance(raw, str) else raw

    def close(self):
        return None

    def stats(self):
        with self._lock:
            self._purge_expired_locked(self._clock())
            total = self._hits + self._misses
            return {
                "entries": len(self._entries),
                "max_entries": self.max_entries,
                "hits": self._hits,
                "misses": self._misses,
                "hit_rate": round(self._hits / total, 4) if total else 0.0,
            }


class RedisCache:
    """Real Redis cache backed by redis.Redis over a TCP connection."""

    def __init__(self, client=None, environ=None):
        self.hits = 0
        self.misses = 0
        if client is not None:
            self._client = client
            return
        import redis

        env = os.environ if environ is None else environ
        self._client = redis.Redis(
            host=env.get("REDIS_HOST", "cache"),
            port=int(env.get("REDIS_PORT", "6379")),
            db=int(env.get("REDIS_DB", "0")),
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5)

    def ping(self):
        return bool(self._client.ping())

    def set(self, key, value, ttl_seconds=DEFAULT_TTL_SECONDS):
        if ttl_seconds is None:
            return bool(self._client.set(key, value))
        return bool(self._client.setex(key, int(ttl_seconds), value))

    def setex(self, key, ttl_seconds, value):
        return bool(self._client.setex(key, int(ttl_seconds), value))

    def get(self, key, default=None):
        value = self._client.get(key)
        if value is None:
            self.misses += 1
            return default
        self.hits += 1
        return value

    def delete(self, key):
        return int(self._client.delete(key))

    def sadd(self, key, *members):
        return int(self._client.sadd(key, *members))

    def smembers(self, key):
        return set(self._client.smembers(key))

    def ttl(self, key):
        return int(self._client.ttl(key))

    def set_json(self, key, payload, ttl_seconds=DEFAULT_TTL_SECONDS):
        return self.set(key, json.dumps(payload, sort_keys=True), ttl_seconds)

    def get_json(self, key):
        raw = self.get(key)
        return json.loads(raw) if raw is not None else None

    def stats(self):
        total = self.hits + self.misses
        return {
            "entries": int(self._client.dbsize()),
            "max_entries": 0,
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 4) if total else 0.0,
        }

    def close(self):
        self._client.close()


def cache_from_env(environ=None):
    """Return RedisCache when REDIS_HOST is set, else TtlCache."""
    env = os.environ if environ is None else environ
    if env.get("REDIS_HOST"):
        return RedisCache(environ=env)
    return TtlCache()


def redis_health(environ=None):
    """Ping Redis through redis.Redis and always close the client."""
    env = os.environ if environ is None else environ
    if not env.get("REDIS_HOST"):
        return False
    client = RedisCache(environ=env)
    try:
        return client.ping()
    finally:
        client.close()
