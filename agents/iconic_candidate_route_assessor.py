"""Conservative route-feasibility assessment for country-wide iconic candidates.

Routes are calculated from the nearest verified research-destination coordinate.
That coordinate is explicitly a research-centre proxy, never a hotel or overnight
base. Route evidence does not prove public access, opening status, seasonality,
or itinerary eligibility.
"""

from __future__ import annotations

import math
from typing import Any, Callable


MAX_STRAIGHT_LINE_SCREENING_DISTANCE_KM = 100.0
ROUTE_MODES = {"driving": "auto", "walking": "pedestrian"}


def _valid_coordinate(latitude: Any, longitude: Any) -> bool:
    if isinstance(latitude, bool) or isinstance(longitude, bool):
        return False
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError):
        return False
    return (
        math.isfinite(lat)
        and math.isfinite(lon)
        and -90 <= lat <= 90
        and -180 <= lon <= 180
    )


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def _default_route_function():
    # Lazy import keeps this module easy to unit-test without initialising the
    # rest of the travel-research agent until real routing is requested.
    from agents.travel_research_agent_v1 import calculate_route
    return calculate_route


def _default_plausibility_validator(distance_km, duration_minutes, mode):
    from agents.travel_research_agent_v1 import route_plausibility_issue
    return route_plausibility_issue(distance_km, duration_minutes, mode)


def assess_iconic_candidate_route_feasibility(
    research_result: dict,
    route_fn: Callable | None = None,
    plausibility_fn: Callable | None = None,
    max_straight_line_distance_km: float = MAX_STRAIGHT_LINE_SCREENING_DISTANCE_KM,
) -> dict:
    """Assess walking/driving route evidence without promoting itinerary eligibility.

    ``route_fn`` follows the existing ``calculate_route`` contract:
    (origin_lat, origin_lon, destination_lat, destination_lon, costing_model).
    Inject it in tests to avoid network calls.
    """
    if not isinstance(research_result, dict):
        return {
            "status": "unavailable",
            "candidate_count": 0,
            "route_assessed_total": 0,
            "candidates": [],
            "warnings": ["Research result was not a dictionary."],
        }

    if (
        isinstance(max_straight_line_distance_km, bool)
        or not isinstance(max_straight_line_distance_km, (int, float))
        or not math.isfinite(float(max_straight_line_distance_km))
        or max_straight_line_distance_km <= 0
    ):
        raise ValueError("max_straight_line_distance_km must be a positive finite number.")

    raw_candidates = research_result.get("iconic_candidates", [])
    candidates = raw_candidates if isinstance(raw_candidates, list) else []
    anchors = []

    raw_destinations = research_result.get("destination_results", [])
    if isinstance(raw_destinations, list):
        for item in raw_destinations:
            if not isinstance(item, dict):
                continue
            destination = item.get("destination")
            if not isinstance(destination, dict):
                continue
            lat, lon = destination.get("latitude"), destination.get("longitude")
            if not _valid_coordinate(lat, lon):
                continue
            anchors.append({
                "name": destination.get("name") or destination.get("display_name") or "Research destination",
                "latitude": float(lat),
                "longitude": float(lon),
                "origin_type": "research_centre_proxy",
            })

    assessed = []
    route_assessed_total = 0
    route_unavailable_total = 0
    deferred_total = 0

    for original in candidates:
        if not isinstance(original, dict):
            continue
        candidate = dict(original)
        candidate["itinerary_eligible"] = False
        candidate["route_feasibility"] = {
            "status": "not_assessed",
            "origin_type": None,
            "origin_name": None,
            "straight_line_distance_km": None,
            "routes": {},
            "visitor_access_confirmed": False,
            "itinerary_eligible": False,
            "note": (
                "A calculated route is not proof of public visitor access, "
                "opening status, seasonal operation, or hotel-to-attraction travel."
            ),
        }

        if not _valid_coordinate(candidate.get("latitude"), candidate.get("longitude")):
            candidate["route_feasibility"].update({
                "status": "deferred",
                "reason": "Candidate has no valid coordinates; route calculation was not attempted.",
            })
            deferred_total += 1
            assessed.append(candidate)
            continue

        if not anchors:
            candidate["route_feasibility"].update({
                "status": "deferred",
                "reason": "No verified research-destination coordinate is available as a route-origin proxy.",
            })
            deferred_total += 1
            assessed.append(candidate)
            continue

        nearest = min(
            anchors,
            key=lambda anchor: _haversine_km(
                float(candidate["latitude"]), float(candidate["longitude"]),
                anchor["latitude"], anchor["longitude"]
            ),
        )
        straight_distance = _haversine_km(
            float(candidate["latitude"]), float(candidate["longitude"]),
            nearest["latitude"], nearest["longitude"]
        )
        candidate["route_feasibility"].update({
            "origin_type": "research_centre_proxy",
            "origin_name": nearest["name"],
            "straight_line_distance_km": round(straight_distance, 1),
        })

        if straight_distance > float(max_straight_line_distance_km):
            candidate["route_feasibility"].update({
                "status": "deferred",
                "reason": (
                    f"Candidate is more than {float(max_straight_line_distance_km):g} km "
                    "in straight-line distance from the nearest research destination; "
                    "a separate regional journey needs assessment."
                ),
            })
            deferred_total += 1
            assessed.append(candidate)
            continue

        calculate = route_fn or _default_route_function()
        validate = plausibility_fn or _default_plausibility_validator
        routes = {}
        successful_modes = 0

        for mode, costing_model in ROUTE_MODES.items():
            try:
                route = calculate(
                    nearest["latitude"],
                    nearest["longitude"],
                    float(candidate["latitude"]),
                    float(candidate["longitude"]),
                    costing_model,
                )
                if route is None:
                    routes[mode] = {
                        "status": "unavailable",
                        "reason": "Routing provider returned no route.",
                    }
                    continue
                if not isinstance(route, dict):
                    routes[mode] = {
                        "status": "invalid_provider_response",
                        "reason": "Routing provider returned an unexpected response shape.",
                    }
                    continue

                distance = route.get("distance_km")
                duration = route.get("duration_minutes")
                issue = validate(distance, duration, mode)
                if issue:
                    routes[mode] = {
                        "status": "rejected_as_implausible",
                        "reason": issue,
                    }
                    continue

                routes[mode] = {
                    "status": "calculated",
                    "distance_km": round(float(distance), 2),
                    "duration_minutes": int(round(float(duration))),
                    "provider": "Valhalla via existing calculate_route",
                }
                successful_modes += 1
            except Exception as exc:  # provider failures must not destroy research
                routes[mode] = {
                    "status": "provider_error",
                    "reason": f"{type(exc).__name__}: {exc}",
                }

        candidate["route_feasibility"]["routes"] = routes
        if successful_modes:
            candidate["route_feasibility"].update({
                "status": "route_evidence_available",
                "reason": (
                    "At least one plausible route was calculated from a research-centre "
                    "proxy. This is not a verified overnight-base route or visitor-access confirmation."
                ),
            })
            route_assessed_total += 1
        else:
            candidate["route_feasibility"].update({
                "status": "route_unavailable",
                "reason": "No plausible walking or driving route could be established from the research-centre proxy.",
            })
            route_unavailable_total += 1

        assessed.append(candidate)

    return {
        "status": "completed" if assessed else "no_candidates",
        "candidate_count": len(assessed),
        "route_assessed_total": route_assessed_total,
        "route_unavailable_total": route_unavailable_total,
        "deferred_total": deferred_total,
        "itinerary_eligible_total": 0,
        "candidates": assessed,
        "method_note": (
            "Routes use the nearest verified research-destination coordinate as a proxy origin, "
            "not a hotel or overnight base. Walking/driving route evidence does not establish "
            "public visitor access, opening hours, seasonal availability, public transport, "
            "or itinerary eligibility."
        ),
        "warnings": (
            ["Route feasibility was assessed from research-centre proxy coordinates, not verified overnight bases."]
            if assessed else []
        ),
    }
