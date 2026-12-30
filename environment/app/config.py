"""Runtime settings for the fleet routing service.

Settings are read from a plain mapping so container runs, local runs and
unit tests all share one parsing path. Values are validated eagerly at
startup, which keeps misconfiguration visible in the process log instead
of surfacing later as a routing error.
"""

import os
from dataclasses import dataclass, field


def _parse_int(raw, name, minimum, maximum):
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError("%s must be an integer" % name)
    if value < minimum or value > maximum:
        raise ValueError("%s must be between %d and %d" % (name, minimum, maximum))
    return value


def _parse_float(raw, name, minimum, maximum):
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError("%s must be a number" % name)
    if value < minimum or value > maximum:
        raise ValueError("%s must be between %s and %s" % (name, minimum, maximum))
    return value


def _parse_bool(raw, name):
    text = str(raw).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    raise ValueError("%s must be a boolean value" % name)


@dataclass(frozen=True)
class ServiceSettings:
    """Validated process settings with production friendly defaults."""

    host: str = "0.0.0.0"
    port: int = 8000
    database_url: str = ""
    cache_url: str = ""
    graph_seed: int = 416902
    request_timeout_seconds: float = 30.0
    max_parcel_mass_kg: float = 1500.0
    default_battery_kwh: float = 60.0
    metrics_enabled: bool = True
    log_level: str = "INFO"
    depot_ids: tuple = field(default_factory=lambda: ("DEPOT-CENTRAL",))
    pg_host: str = ""
    pg_port: int = 5432
    pg_database: str = "fleet"
    pg_user: str = "fleet"
    pg_password: str = ""
    redis_host: str = ""
    redis_port: int = 6379
    redis_db: int = 0
    cache_ttl_seconds: int = 300
    require_live_infra: bool = False

    def redacted(self):
        """Return a log safe view with connection strings masked."""
        return {
            "host": self.host,
            "port": self.port,
            "database_configured": bool(self.database_url or self.pg_host),
            "cache_configured": bool(self.cache_url or self.redis_host),
            "pg_host": self.pg_host,
            "pg_database": self.pg_database,
            "redis_host": self.redis_host,
            "require_live_infra": self.require_live_infra,
            "graph_seed": self.graph_seed,
            "request_timeout_seconds": self.request_timeout_seconds,
            "max_parcel_mass_kg": self.max_parcel_mass_kg,
            "default_battery_kwh": self.default_battery_kwh,
            "metrics_enabled": self.metrics_enabled,
            "log_level": self.log_level,
            "depot_ids": list(self.depot_ids),
        }


def load_settings(env=None):
    """Build settings from ``env`` or the process environment."""
    source = os.environ if env is None else env
    depots_raw = source.get("FLEET_DEPOT_IDS", "DEPOT-CENTRAL")
    depots = tuple(part.strip() for part in str(depots_raw).split(",") if part.strip())
    if not depots:
        raise ValueError("FLEET_DEPOT_IDS must name at least one depot")
    log_level = str(source.get("LOG_LEVEL", "INFO")).strip().upper()
    if log_level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
        raise ValueError("LOG_LEVEL is not a recognised level")
    return ServiceSettings(
        host=str(source.get("API_HOST", source.get("HOST", "0.0.0.0"))).strip() or "0.0.0.0",
        port=_parse_int(source.get("API_PORT", source.get("PORT", "8000")), "PORT", 1, 65535),
        database_url=str(source.get("DATABASE_URL", "")).strip(),
        cache_url=str(source.get("CACHE_URL", "")).strip(),
        graph_seed=_parse_int(source.get("GRAPH_SEED", "416902"), "GRAPH_SEED", 0, 2147483647),
        request_timeout_seconds=_parse_float(
            source.get("REQUEST_TIMEOUT_SECONDS", "30"), "REQUEST_TIMEOUT_SECONDS", 1, 600),
        max_parcel_mass_kg=_parse_float(
            source.get("MAX_PARCEL_MASS_KG", "1500"), "MAX_PARCEL_MASS_KG", 1, 10000),
        default_battery_kwh=_parse_float(
            source.get("DEFAULT_BATTERY_KWH", "60"), "DEFAULT_BATTERY_KWH", 5, 500),
        metrics_enabled=_parse_bool(source.get("METRICS_ENABLED", "true"), "METRICS_ENABLED"),
        log_level=log_level,
        depot_ids=depots,
        pg_host=str(source.get("PGHOST", "")).strip(),
        pg_port=_parse_int(source.get("PGPORT", "5432"), "PGPORT", 1, 65535),
        pg_database=str(source.get("PGDATABASE", "fleet")).strip() or "fleet",
        pg_user=str(source.get("PGUSER", "fleet")).strip() or "fleet",
        pg_password=str(source.get("PGPASSWORD", "")),
        redis_host=str(source.get("REDIS_HOST", "")).strip(),
        redis_port=_parse_int(source.get("REDIS_PORT", "6379"), "REDIS_PORT", 1, 65535),
        redis_db=_parse_int(source.get("REDIS_DB", "0"), "REDIS_DB", 0, 15),
        cache_ttl_seconds=_parse_int(
            source.get("CACHE_TTL_SECONDS", "300"), "CACHE_TTL_SECONDS", 1, 86400),
        require_live_infra=_parse_bool(
            source.get("REQUIRE_LIVE_INFRA", "false"), "REQUIRE_LIVE_INFRA"),
    )
