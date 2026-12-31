"""Conservative evaluation of country-wide iconic attraction candidates.

This module deliberately performs screening only. Straight-line proximity and
Wikidata sitelinks are not proof of visitor significance, transport feasibility,
public access, opening hours or seasonal operation. Candidates are therefore
never promoted to the itinerary inventory by this evaluator.
"""

from __future__ import annotations

import math
from typing import Any


def _valid_coordinate(latitude: Any, longitude: Any) -> bool:
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError):
        return False
    return math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def evaluate_countrywide_iconic_candidates(research_result: dict, duration_days: int | None = None) -> dict:
    """Rank candidates for further verification without treating them as itinerary-ready."""
    if not isinstance(research_result, dict):
        return {"status": "unavailable", "evaluated_total": 0, "candidates": [], "warnings": ["Research result was not a dictionary; iconic candidates could not be evaluated."]}

    candidates = research_result.get("iconic_candidates", [])
    if not isinstance(candidates, list):
        candidates = []

    anchors = []
    for item in research_result.get("destination_results", []) or []:
        destination = item.get("destination", {}) if isinstance(item, dict) else {}
        if _valid_coordinate(destination.get("latitude"), destination.get("longitude")):
            anchors.append({
                "name": destination.get("name") or destination.get("display_name") or "Research destination",
                "latitude": float(destination["latitude"]),
                "longitude": float(destination["longitude"]),
            })

    evaluated = []
    for original in candidates:
        if not isinstance(original, dict):
            continue
        candidate = dict(original)
        if not _valid_coordinate(candidate.get("latitude"), candidate.get("longitude")):
            candidate.update({
                "evaluation_status": "deferred",
                "evaluation_reason": "Candidate has no valid coordinates; geographic feasibility cannot be screened.",
                "nearest_research_destination": None,
                "straight_line_distance_to_nearest_research_destination_km": None,
                "itinerary_eligible": False,
            })
            evaluated.append(candidate)
            continue

        if anchors:
            nearest = min(anchors, key=lambda anchor: _haversine_km(
                float(candidate["latitude"]), float(candidate["longitude"]),
                anchor["latitude"], anchor["longitude"]
            ))
            distance = round(_haversine_km(
                float(candidate["latitude"]), float(candidate["longitude"]),
                nearest["latitude"], nearest["longitude"]
            ), 1)
            if distance <= 25:
                proximity = "near_research_destination"
            elif distance <= 100:
                proximity = "regional_distance_from_research_destination"
            else:
                proximity = "long_distance_from_research_destination"
        else:
            nearest, distance, proximity = None, None, "no_verified_research_destination_anchor"

        significance = candidate.get("significance_evidence") or {}
        sitelinks = significance.get("sitelinks")
        try:
            sitelinks = int(sitelinks) if sitelinks is not None else None
        except (TypeError, ValueError):
            sitelinks = None
        if sitelinks is None:
            visibility_signal = "unavailable"
        elif sitelinks >= 100:
            visibility_signal = "stronger_wikidata_visibility_signal"
        elif sitelinks >= 25:
            visibility_signal = "moderate_wikidata_visibility_signal"
        else:
            visibility_signal = "limited_wikidata_visibility_signal"

        if distance is None:
            status = "deferred"
            reason = "No verified research-destination coordinate is available for proximity screening."
        elif distance > 100:
            status = "deferred"
            reason = "Candidate is more than 100 km in straight-line distance from the nearest research destination; a separate regional journey and verified transport assessment are required."
        else:
            status = "requires_route_and_access_verification"
            reason = "Proximity is only a screening signal. A real route, visitor entrance, public access, opening status and seasonal availability remain unverified."

        candidate.update({
            "evaluation_status": status,
            "evaluation_reason": reason,
            "nearest_research_destination": nearest["name"] if nearest else None,
            "straight_line_distance_to_nearest_research_destination_km": distance,
            "geographic_proximity_classification": proximity,
            "wikidata_visibility_signal": visibility_signal,
            "trip_duration_days_considered": duration_days,
            "itinerary_eligible": False,
            "route_status": candidate.get("route_status") or "not_calculated",
            "visitor_access_status": candidate.get("visitor_access_status") or "unverified",
            "opening_status": candidate.get("opening_status") or "unverified",
            "seasonal_availability": candidate.get("seasonal_availability") or "unverified",
        })
        evaluated.append(candidate)

    evaluated.sort(key=lambda item: (
        item.get("evaluation_status") != "requires_route_and_access_verification",
        item.get("straight_line_distance_to_nearest_research_destination_km") is None,
        item.get("straight_line_distance_to_nearest_research_destination_km") or float("inf"),
        -(item.get("significance_evidence") or {}).get("sitelinks", 0),
        str(item.get("name") or "").casefold(),
    ))
    return {
        "status": "completed" if evaluated else "no_candidates",
        "evaluated_total": len(evaluated),
        "requiring_route_and_access_verification": sum(x["evaluation_status"] == "requires_route_and_access_verification" for x in evaluated),
        "deferred_total": sum(x["evaluation_status"] == "deferred" for x in evaluated),
        "itinerary_eligible_total": 0,
        "candidates": evaluated,
        "method_note": "Wikidata sitelinks are a visibility signal, not proof of iconic status. Straight-line distance is not travel time or a route. No candidate is itinerary-eligible until route, visitor access, opening and seasonal evidence are verified.",
        "warnings": (["Country-wide iconic candidates were screened but none were added to the itinerary because route and visitor-access evidence is not yet verified."] if evaluated else []),
    }
