"""Deterministic synthetic road graph (seed 416902).

180 nodes on a jittered 15 by 12 grid, 18 fast chargers and 60 parcel
manifests. No real map tiles, addresses or driver data are involved.
"""

import hashlib
import json
import math
import random

SEED = 416902
COLS = 15
ROWS = 12
CHARGER_EVERY = 10


def build_graph(seed=SEED):
    rng = random.Random(seed)
    nodes = {}
    for row in range(ROWS):
        for col in range(COLS):
            idx = row * COLS + col
            node_id = "N%03d" % idx
            x = round(col * 2.0 + rng.uniform(-0.35, 0.35), 3)
            y = round(row * 2.0 + rng.uniform(-0.35, 0.35), 3)
            is_charger = idx % CHARGER_EVERY == 5
            nodes[node_id] = {
                "id": node_id,
                "x_km": x,
                "y_km": y,
                "charger_kw": rng.choice([90, 120, 150]) if is_charger else 0,
            }
    edges = []

    def add_edge(a, b):
        na, nb = nodes[a], nodes[b]
        straight = math.hypot(na["x_km"] - nb["x_km"], na["y_km"] - nb["y_km"])
        distance = round(straight * rng.uniform(1.05, 1.25), 3)
        grade = round(rng.uniform(-4.0, 4.0), 2)
        speed = rng.choice([30, 40, 50])
        edges.append({"from": a, "to": b, "distance_km": distance,
                      "grade_pct": grade, "speed_kmh": speed})
        edges.append({"from": b, "to": a, "distance_km": distance,
                      "grade_pct": -grade, "speed_kmh": speed})

    for row in range(ROWS):
        for col in range(COLS):
            idx = row * COLS + col
            if col + 1 < COLS:
                add_edge("N%03d" % idx, "N%03d" % (idx + 1))
            if row + 1 < ROWS:
                add_edge("N%03d" % idx, "N%03d" % (idx + COLS))
    edges.sort(key=lambda e: (e["from"], e["to"]))
    chargers = sorted(n for n, v in nodes.items() if v["charger_kw"] > 0)
    manifests = []
    node_ids = sorted(nodes)
    for i in range(60):
        origin = node_ids[rng.randrange(len(node_ids))]
        destination = node_ids[rng.randrange(len(node_ids))]
        while destination == origin:
            destination = node_ids[rng.randrange(len(node_ids))]
        manifests.append({
            "manifest_id": "MFT-%03d" % (i + 1),
            "origin": origin,
            "destination": destination,
            "parcel_mass_kg": rng.choice([0, 120, 260, 480, 720]),
        })
    return {"seed": seed, "nodes": nodes, "edges": edges,
            "chargers": chargers, "manifests": manifests}


def graph_sha256(graph):
    canonical = json.dumps(graph, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


if __name__ == "__main__":
    graph = build_graph()
    print(json.dumps({
        "nodes": len(graph["nodes"]),
        "edges": len(graph["edges"]),
        "chargers": len(graph["chargers"]),
        "manifests": len(graph["manifests"]),
        "graph_sha256": graph_sha256(graph),
    }, sort_keys=True))



def graph_summary(graph):
    """Headline counts for the seeded fixture, used by ops tooling."""
    return {
        "seed": graph.get("seed"),
        "nodes": len(graph["nodes"]),
        "edges": len(graph["edges"]),
        "chargers": len(graph["chargers"]),
        "manifests": len(graph["manifests"]),
        "charger_power_kw": sorted(
            {graph["nodes"][c]["charger_kw"] for c in graph["chargers"]}),
    }


def manifests_for_origin(graph, origin):
    """Seeded manifests departing one node, in fixture order."""
    return [dict(m) for m in graph["manifests"] if m["origin"] == origin]


def charger_power_map(graph):
    """Charger power rating by node id for the seeded graph."""
    return {c: graph["nodes"][c]["charger_kw"] for c in graph["chargers"]}
