"""Route planning over the seeded road graph.

Baseline behaviour (pre-evolution): fastest direct path by drive time.
Battery state, charger detours and charge time are not yet modelled.
"""

import heapq


class NoFeasibleRoute(ValueError):
    status_code = 422


def _adjacency(graph):
    adj = {}
    for edge in graph["edges"]:
        adj.setdefault(edge["from"], []).append(edge)
    for edges in adj.values():
        edges.sort(key=lambda e: (e["to"], e["distance_km"]))
    return adj


def plan_ev_route(graph, origin, destination, battery_kwh, start_soc_pct, parcel_mass_kg=0.0):
    nodes = graph["nodes"]
    if origin not in nodes or destination not in nodes:
        raise NoFeasibleRoute("unknown origin or destination")
    adj = _adjacency(graph)
    best = {origin: 0.0}
    prev = {}
    heap = [(0.0, origin)]
    while heap:
        minutes, node = heapq.heappop(heap)
        if minutes > best.get(node, float("inf")):
            continue
        if node == destination:
            break
        for edge in adj.get(node, []):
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
    drive = best[destination]
    return {
        "route": path,
        "charging_stops": [],
        "distance_km": round(distance, 3),
        "drive_minutes": round(drive, 3),
        "charge_minutes": 0.0,
        "total_minutes": round(drive, 3),
        "energy_kwh": round(distance * 0.165, 3),
        "arrival_soc_pct": round(start_soc_pct - distance * 0.165 / battery_kwh * 100.0, 3),
    }
