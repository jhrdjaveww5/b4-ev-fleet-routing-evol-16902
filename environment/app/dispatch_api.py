"""Dispatch API surface.

V1 ICE manifests are a frozen contract: field set, values and canonical
JSON bytes must stay identical through the EV evolution. V2 EV dispatch
is the new surface added by the task.
"""

import hashlib
import heapq
import json
import os

from .charger_scheduler import BayConflict, BayStore
from .energy_model import SocFloorBreach, estimate_energy
from .ev_router import NoFeasibleRoute, plan_ev_route
from .seed_roadgraph import build_graph

FUEL_LITRES_PER_KM = 0.082


def _shortest_time_path(graph, origin, destination):
    adj = {}
    for edge in graph["edges"]:
        adj.setdefault(edge["from"], []).append(edge)
    best = {origin: 0.0}
    prev = {}
    heap = [(0.0, origin)]
    while heap:
        minutes, node = heapq.heappop(heap)
        if minutes > best.get(node, float("inf")):
            continue
        if node == destination:
            break
        for edge in sorted(adj.get(node, []), key=lambda e: e["to"]):
            nxt = minutes + edge["distance_km"] / edge["speed_kmh"] * 60.0
            if nxt < best.get(edge["to"], float("inf")):
                best[edge["to"]] = nxt
                prev[edge["to"]] = (node, edge)
                heapq.heappush(heap, (nxt, edge["to"]))
    if destination not in best:
        raise NoFeasibleRoute("no path to destination")
    path = [destination]
    distance = 0.0
    while path[-1] != origin:
        node, edge = prev[path[-1]]
        distance += edge["distance_km"]
        path.append(node)
    path.reverse()
    return path, round(distance, 3), round(best[destination], 3)


def v1_dispatch(graph, origin, destination, parcel_mass_kg=0.0):
    """Frozen ICE manifest. Do not change fields, values or rounding."""
    route, distance, eta = _shortest_time_path(graph, origin, destination)
    digest = hashlib.sha256(
        ("%s|%s|%s" % (origin, destination, parcel_mass_kg)).encode("utf-8")
    ).hexdigest()[:12]
    return {
        "manifest_id": "ICE-" + digest,
        "api_version": "v1",
        "vehicle_type": "ICE",
        "origin": origin,
        "destination": destination,
        "route": route,
        "distance_km": distance,
        "eta_minutes": eta,
        "fuel_litres": round(distance * FUEL_LITRES_PER_KM, 3),
        "parcel_mass_kg": parcel_mass_kg,
    }


def canonical_json(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def handle_request(method, path, payload, graph, store):
    """Framework-free request handler returning (status, body)."""
    payload = payload or {}
    try:
        if method == "POST" and path == "/api/v1/dispatch":
            body = v1_dispatch(graph, payload["origin"], payload["destination"],
                               payload.get("parcel_mass_kg", 0.0))
            return 200, body
        if method == "POST" and path == "/api/v1/energy/estimate":
            body = estimate_energy(
                payload["distance_km"], payload.get("grade_pct", 0.0),
                payload.get("parcel_mass_kg", 0.0), payload["battery_kwh"],
                payload["start_soc_pct"])
            return 200, body
        if method == "POST" and path == "/api/v2/routes/ev":
            body = plan_ev_route(
                graph, payload["origin"], payload["destination"],
                payload["battery_kwh"], payload["start_soc_pct"],
                payload.get("parcel_mass_kg", 0.0))
            return 200, body
        if method == "POST" and path == "/api/v2/chargers/reserve":
            body = store.reserve(payload["bay_id"], payload["vehicle_id"],
                                 payload["arrive_ts"], payload["depart_ts"])
            return 201, body
        if method == "POST" and path == "/api/v2/dispatch":
            return 501, {"error": "ev_dispatch_not_implemented"}
        return 404, {"error": "not_found", "path": path}
    except SocFloorBreach as exc:
        return 422, {"error": "soc_floor_breach", "detail": str(exc)}
    except NoFeasibleRoute as exc:
        return 422, {"error": "no_feasible_route", "detail": str(exc)}
    except BayConflict as exc:
        return 409, {"error": "bay_conflict", "detail": str(exc)}
    except KeyError as exc:
        return 422, {"error": "missing_field", "detail": str(exc)}
    except ValueError as exc:
        return 422, {"error": "invalid_request", "detail": str(exc)}


def default_store(graph):
    return BayStore(["BAY-%s" % node for node in graph["chargers"]])


def create_app():
    """FastAPI adapter for container runs; core logic stays framework-free."""
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse

    graph = build_graph()
    store = default_store(graph)
    app = FastAPI(title="EV Fleet Routing")

    async def dispatch(request: Request):
        payload = await request.json()
        status, body = handle_request(request.method, request.url.path, payload, graph, store)
        return JSONResponse(status_code=status, content=body)

    for route in ("/api/v1/dispatch", "/api/v1/energy/estimate",
                  "/api/v2/routes/ev", "/api/v2/chargers/reserve", "/api/v2/dispatch"):
        app.add_api_route(route, dispatch, methods=["POST"])
    return app


try:
    app = create_app()
except Exception:
    app = None


def main():
    from http.server import BaseHTTPRequestHandler, HTTPServer

    graph = build_graph()
    store = default_store(graph)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8"))
            except ValueError:
                payload = {}
            status, body = handle_request("POST", self.path, payload, graph, store)
            data = canonical_json(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    port = int(os.environ.get("PORT", "8000"))
    HTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
