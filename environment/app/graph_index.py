"""Indexed views over the seeded road graph.

Routing code walks adjacency lists on every request. This module builds
those indexes once, answers structural questions for the ops tools and
checks graph integrity after a seed or fixture change.
"""

from collections import deque

from app.geo import distance_km, nearest_nodes


class GraphIndex:
    """Precomputed adjacency, edge lookup and charger views."""

    def __init__(self, graph):
        self.graph = graph
        self.nodes = graph["nodes"]
        self.edges = list(graph["edges"])
        self.adjacency = {}
        self.reverse_adjacency = {}
        self._edge_by_pair = {}
        for edge in self.edges:
            self.adjacency.setdefault(edge["from"], []).append(edge)
            self.reverse_adjacency.setdefault(edge["to"], []).append(edge)
            self._edge_by_pair[(edge["from"], edge["to"])] = edge
        for outgoing in self.adjacency.values():
            outgoing.sort(key=lambda e: (e["to"], e["distance_km"]))
        for incoming in self.reverse_adjacency.values():
            incoming.sort(key=lambda e: (e["from"], e["distance_km"]))

    def node(self, node_id):
        try:
            return self.nodes[node_id]
        except KeyError:
            raise ValueError("unknown node_id: %s" % node_id)

    def edge_between(self, origin, destination):
        return self._edge_by_pair.get((origin, destination))

    def neighbours(self, node_id):
        self.node(node_id)
        return [edge["to"] for edge in self.adjacency.get(node_id, [])]

    def degree(self, node_id):
        self.node(node_id)
        return len(self.adjacency.get(node_id, []))

    def charger_ids(self):
        return sorted(n for n, v in self.nodes.items() if v.get("charger_kw", 0) > 0)

    def charger_power(self, node_id):
        return self.node(node_id).get("charger_kw", 0)

    def nearest_chargers(self, node_id, limit=3):
        origin = self.node(node_id)
        return nearest_nodes(
            origin, self.nodes.values(), limit=limit,
            predicate=lambda node: node.get("charger_kw", 0) > 0)

    def reachable(self, origin, max_hops=None):
        """Breadth first reachability, optionally bounded by hop count."""
        self.node(origin)
        seen = {origin}
        queue = deque([(origin, 0)])
        while queue:
            node_id, hops = queue.popleft()
            if max_hops is not None and hops >= max_hops:
                continue
            for edge in self.adjacency.get(node_id, []):
                nxt = edge["to"]
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append((nxt, hops + 1))
        return sorted(seen)

    def hop_distance(self, origin, destination):
        self.node(origin)
        self.node(destination)
        if origin == destination:
            return 0
        seen = {origin: 0}
        queue = deque([origin])
        while queue:
            node_id = queue.popleft()
            for edge in self.adjacency.get(node_id, []):
                nxt = edge["to"]
                if nxt not in seen:
                    seen[nxt] = seen[node_id] + 1
                    if nxt == destination:
                        return seen[nxt]
                    queue.append(nxt)
        return None

    def summary(self):
        chargers = self.charger_ids()
        speeds = [edge["speed_kmh"] for edge in self.edges]
        distances = [edge["distance_km"] for edge in self.edges]
        return {
            "nodes": len(self.nodes),
            "edges": len(self.edges),
            "chargers": len(chargers),
            "charger_power_kw": sorted({self.nodes[c]["charger_kw"] for c in chargers}),
            "mean_edge_km": round(sum(distances) / len(distances), 3) if distances else 0.0,
            "speeds_kmh": sorted(set(speeds)),
            "manifests": len(self.graph.get("manifests", [])),
        }

    def integrity_problems(self):
        """Structural checks used after importing a new graph fixture."""
        problems = []
        for edge in self.edges:
            if edge["from"] not in self.nodes:
                problems.append("edge from unknown node %s" % edge["from"])
            if edge["to"] not in self.nodes:
                problems.append("edge to unknown node %s" % edge["to"])
            if edge["distance_km"] <= 0:
                problems.append("non-positive edge %s to %s" % (edge["from"], edge["to"]))
            if edge["speed_kmh"] <= 0:
                problems.append("non-positive speed %s to %s" % (edge["from"], edge["to"]))
            reverse = self._edge_by_pair.get((edge["to"], edge["from"]))
            if reverse is None:
                problems.append("missing reverse edge %s to %s" % (edge["to"], edge["from"]))
        for node_id, node in self.nodes.items():
            if node.get("charger_kw", 0) < 0:
                problems.append("negative charger power at %s" % node_id)
            straight = distance_km(node, node)
            if straight != 0.0:
                problems.append("coordinate fault at %s" % node_id)
        return problems
