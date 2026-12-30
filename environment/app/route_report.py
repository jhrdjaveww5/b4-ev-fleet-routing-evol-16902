"""Human and machine readable summaries of planned routes.

Dispatchers read the leg table, finance reads the charging lines and
the verifier reads the consistency checks. All three views derive from
the same plan dictionary the router returns.
"""

from app.tariff import estimate_route_charging_cost


def leg_rows(graph, route):
    """Expand a node route into per leg distance and drive minutes."""
    edge_by_pair = {(e["from"], e["to"]): e for e in graph["edges"]}
    rows = []
    for origin, destination in zip(route, route[1:]):
        edge = edge_by_pair.get((origin, destination))
        if edge is None:
            raise ValueError("no edge from %s to %s" % (origin, destination))
        rows.append({
            "from": origin,
            "to": destination,
            "distance_km": edge["distance_km"],
            "grade_pct": edge["grade_pct"],
            "speed_kmh": edge["speed_kmh"],
            "drive_minutes": round(
                edge["distance_km"] / edge["speed_kmh"] * 60.0, 3),
        })
    return rows


def stop_rows(plan):
    rows = []
    for index, stop in enumerate(plan.get("charging_stops", []), start=1):
        rows.append({
            "sequence": index,
            "node_id": stop["node_id"],
            "arrive_soc_pct": stop["arrive_soc_pct"],
            "depart_soc_pct": stop["depart_soc_pct"],
            "soc_gain_pct": round(stop["depart_soc_pct"] - stop["arrive_soc_pct"], 3),
            "charge_minutes": stop["charge_minutes"],
            "energy_kwh": stop["energy_kwh"],
        })
    return rows


def consistency_problems(plan):
    """Cross-check the totals a plan reports against its own parts."""
    problems = []
    drive = float(plan.get("drive_minutes", 0.0))
    charge = float(plan.get("charge_minutes", 0.0))
    total = float(plan.get("total_minutes", 0.0))
    if abs((drive + charge) - total) > 0.01:
        problems.append("total minutes differ from drive plus charge")
    stop_charge = sum(s["charge_minutes"] for s in plan.get("charging_stops", []))
    if abs(stop_charge - charge) > 0.01:
        problems.append("charge minutes differ from stop total")
    if float(plan.get("arrival_soc_pct", 0.0)) < 15.0 - 1e-9:
        problems.append("arrival state of charge below the operating floor")
    for stop in plan.get("charging_stops", []):
        if stop["depart_soc_pct"] > 90.0 + 1e-9:
            problems.append("stop %s charges above the cap" % stop["node_id"])
        if stop["depart_soc_pct"] < stop["arrive_soc_pct"]:
            problems.append("stop %s loses charge" % stop["node_id"])
    route = plan.get("route", [])
    if len(route) != len(set(route)):
        problems.append("route revisits a node")
    return problems


def summarise(graph, plan, start_hour=8):
    legs = leg_rows(graph, plan["route"]) if len(plan.get("route", [])) > 1 else []
    pricing = estimate_route_charging_cost(plan.get("charging_stops", []), start_hour)
    return {
        "route": list(plan["route"]),
        "legs": legs,
        "stops": stop_rows(plan),
        "distance_km": plan["distance_km"],
        "drive_minutes": plan["drive_minutes"],
        "charge_minutes": plan["charge_minutes"],
        "total_minutes": plan["total_minutes"],
        "energy_kwh": plan["energy_kwh"],
        "arrival_soc_pct": plan["arrival_soc_pct"],
        "charging_cost": pricing,
        "problems": consistency_problems(plan),
    }


def render_text(summary):
    lines = [
        "route %s" % " > ".join(summary["route"]),
        "distance %.3f km, drive %.3f min, charge %.3f min, total %.3f min" % (
            summary["distance_km"], summary["drive_minutes"],
            summary["charge_minutes"], summary["total_minutes"]),
        "energy %.3f kWh, arrival SoC %.3f%%" % (
            summary["energy_kwh"], summary["arrival_soc_pct"]),
    ]
    for stop in summary["stops"]:
        lines.append(
            "stop %d at %s: %.3f%% to %.3f%% in %.3f min" % (
                stop["sequence"], stop["node_id"], stop["arrive_soc_pct"],
                stop["depart_soc_pct"], stop["charge_minutes"]))
    return "\n".join(lines) + "\n"
