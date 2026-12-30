"""Planar geometry helpers for the synthetic road grid.

Node coordinates are kilometres on a local grid rather than latitude and
longitude, so distances are Euclidean. The helpers here serve charger
lookup, depot catchment reporting and map tile bucketing in the ops
dashboard.
"""

import math


def distance_km(a, b):
    return math.hypot(a["x_km"] - b["x_km"], a["y_km"] - b["y_km"])


def bearing_degrees(a, b):
    """Compass bearing from a to b, where north is the positive y axis."""
    dx = b["x_km"] - a["x_km"]
    dy = b["y_km"] - a["y_km"]
    if dx == 0 and dy == 0:
        return 0.0
    return round((math.degrees(math.atan2(dx, dy)) + 360.0) % 360.0, 3)


def midpoint(a, b):
    return {
        "x_km": round((a["x_km"] + b["x_km"]) / 2.0, 3),
        "y_km": round((a["y_km"] + b["y_km"]) / 2.0, 3),
    }


def bounding_box(nodes):
    if not nodes:
        raise ValueError("bounding box needs at least one node")
    xs = [node["x_km"] for node in nodes]
    ys = [node["y_km"] for node in nodes]
    return {
        "min_x_km": min(xs),
        "max_x_km": max(xs),
        "min_y_km": min(ys),
        "max_y_km": max(ys),
        "width_km": round(max(xs) - min(xs), 3),
        "height_km": round(max(ys) - min(ys), 3),
    }


def centroid(nodes):
    if not nodes:
        raise ValueError("centroid needs at least one node")
    return {
        "x_km": round(sum(n["x_km"] for n in nodes) / len(nodes), 3),
        "y_km": round(sum(n["y_km"] for n in nodes) / len(nodes), 3),
    }


def grid_cell(node, cell_km=5.0):
    """Bucket a node into a dashboard grid cell label."""
    if cell_km <= 0:
        raise ValueError("cell_km must be positive")
    col = int(math.floor(node["x_km"] / cell_km))
    row = int(math.floor(node["y_km"] / cell_km))
    return "G%d-%d" % (col, row)


def nearest_nodes(origin, nodes, limit=5, predicate=None):
    """Return the closest nodes to origin, ties broken by node id."""
    ranked = []
    for node in nodes:
        if node["id"] == origin["id"]:
            continue
        if predicate is not None and not predicate(node):
            continue
        ranked.append((round(distance_km(origin, node), 6), node["id"], node))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [
        {"node_id": node["id"], "distance_km": round(dist, 3),
         "charger_kw": node.get("charger_kw", 0)}
        for dist, _node_id, node in ranked[:limit]
    ]


def within_radius(origin, nodes, radius_km):
    if radius_km < 0:
        raise ValueError("radius_km must be non-negative")
    return [row for row in nearest_nodes(origin, nodes, limit=len(nodes))
            if row["distance_km"] <= radius_km]


def polyline_length_km(points):
    total = 0.0
    for first, second in zip(points, points[1:]):
        total += distance_km(first, second)
    return round(total, 3)


def interpolate(a, b, fraction):
    if fraction < 0.0 or fraction > 1.0:
        raise ValueError("fraction must be between 0 and 1")
    return {
        "x_km": round(a["x_km"] + (b["x_km"] - a["x_km"]) * fraction, 3),
        "y_km": round(a["y_km"] + (b["y_km"] - a["y_km"]) * fraction, 3),
    }


def segment_projection(point, start, end):
    """Project a point onto a segment and report the closest position."""
    dx = end["x_km"] - start["x_km"]
    dy = end["y_km"] - start["y_km"]
    length_sq = dx * dx + dy * dy
    if length_sq == 0.0:
        fraction = 0.0
    else:
        fraction = ((point["x_km"] - start["x_km"]) * dx
                    + (point["y_km"] - start["y_km"]) * dy) / length_sq
    fraction = max(0.0, min(1.0, fraction))
    closest = interpolate(start, end, fraction)
    return {
        "fraction": round(fraction, 6),
        "closest": closest,
        "distance_km": round(distance_km(point, closest), 6),
    }


def polyline_projection(point, points):
    """Find the closest segment of a polyline to a point."""
    if len(points) < 2:
        raise ValueError("polyline projection needs at least two points")
    best = None
    for index in range(len(points) - 1):
        candidate = segment_projection(point, points[index], points[index + 1])
        candidate["segment_index"] = index
        if best is None or candidate["distance_km"] < best["distance_km"]:
            best = candidate
    return best


def corridor_nodes(points, nodes, width_km):
    """List nodes within a corridor width of a route polyline."""
    if width_km < 0:
        raise ValueError("width_km must be non-negative")
    rows = []
    for node in nodes:
        projection = polyline_projection(node, points)
        if projection["distance_km"] <= width_km:
            rows.append({
                "node_id": node["id"],
                "distance_km": projection["distance_km"],
                "segment_index": projection["segment_index"],
                "charger_kw": node.get("charger_kw", 0),
            })
    rows.sort(key=lambda row: (row["distance_km"], row["node_id"]))
    return rows


def simplify_polyline(points, tolerance_km):
    """Drop interior points that sit within tolerance of the chord."""
    if tolerance_km < 0:
        raise ValueError("tolerance_km must be non-negative")
    if len(points) <= 2:
        return list(points)
    kept = [points[0]]
    anchor = points[0]
    for point in points[1:-1]:
        if distance_km(anchor, point) > tolerance_km:
            kept.append(point)
            anchor = point
    kept.append(points[-1])
    return kept


def route_extent(points):
    """Summarise the spatial extent of a route polyline."""
    box = bounding_box(points)
    centre = centroid(points)
    return {
        "bounding_box": box,
        "centroid": centre,
        "length_km": round(polyline_length_km(points), 3),
        "points": len(points),
        "diagonal_km": round(math.hypot(
            box["width_km"], box["height_km"]), 3),
    }
