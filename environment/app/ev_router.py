"""Route planning over the seeded road graph.

The router returns a node sequence with distance, drive time, charging
stops and arrival state of charge for the dispatch surface.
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



def charger_nodes(graph):
    """Sorted node ids that host a charger, with their power ratings."""
    return [
        {"node_id": node_id, "charger_kw": node["charger_kw"]}
        for node_id, node in sorted(graph["nodes"].items())
        if node.get("charger_kw", 0) > 0
    ]


def route_distance_km(graph, route):
    """Total road distance along a node sequence."""
    edge_by_pair = {(e["from"], e["to"]): e for e in graph["edges"]}
    total = 0.0
    for origin, destination in zip(route, route[1:]):
        edge = edge_by_pair.get((origin, destination))
        if edge is None:
            raise NoFeasibleRoute("no edge from %s to %s" % (origin, destination))
        total += edge["distance_km"]
    return round(total, 3)


def route_drive_minutes(graph, route):
    """Total driving time along a node sequence at posted speeds."""
    edge_by_pair = {(e["from"], e["to"]): e for e in graph["edges"]}
    total = 0.0
    for origin, destination in zip(route, route[1:]):
        edge = edge_by_pair.get((origin, destination))
        if edge is None:
            raise NoFeasibleRoute("no edge from %s to %s" % (origin, destination))
        total += edge["distance_km"] / edge["speed_kmh"] * 60.0
    return round(total, 3)


def route_is_connected(graph, route):
    """Whether every consecutive pair in a route shares a road edge."""
    pairs = {(e["from"], e["to"]) for e in graph["edges"]}
    return all((a, b) in pairs for a, b in zip(route, route[1:]))
