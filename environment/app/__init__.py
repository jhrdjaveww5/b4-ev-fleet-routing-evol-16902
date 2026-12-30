"""Urban parcel routing engine for depot dispatch operations.

The package surface imports every production submodule by its plain
absolute name so the dispatch entry, the HTTP service and operator
scripts all resolve the same module objects at runtime.
"""

from app import (
    cache_store, charger_scheduler, config,
    dispatch_api, energy_model, errors,
    ev_router, fleet_registry, geo,
    graph_index, health, http_service,
    live_infra, manifest_store, metrics,
    persistence, reservation_policy, route_report,
    seed_roadgraph, tariff, telemetry,
    time_windows, validation,
)

__version__ = "3.0.0"
__all__ = [
    "__version__",
    "cache_store",
    "charger_scheduler",
    "config",
    "dispatch_api",
    "energy_model",
    "errors",
    "ev_router",
    "fleet_registry",
    "geo",
    "graph_index",
    "health",
    "http_service",
    "live_infra",
    "manifest_store",
    "metrics",
    "persistence",
    "reservation_policy",
    "route_report",
    "seed_roadgraph",
    "tariff",
    "telemetry",
    "time_windows",
    "validation",
]
