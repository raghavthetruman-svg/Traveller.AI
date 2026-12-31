"""Traveller.AI - Visitor Access & Attraction Enrichment V1.1

Checks OpenStreetMap infrastructure near researched attractions. Proximity is
only a research lead; it never proves a connected visitor route, public access,
opening hours, or operating service.

The public function accepts any number of attractions and automatically splits
them into Overpass-safe batches of at most MAX_PLACES_PER_BATCH. A failed
batch does not discard successful batches or the underlying research results.
"""

from __future__ import annotations

import math
import time
import os
from typing import Any, Callable

import httpx

OVERPASS_CH_URL = "https://api.overpass.ch/v1/interpreter"
OVERPASS_CH_API_KEY = os.getenv("OVERPASS_CH_API_KEY", "").strip()
OVERPASS_CH_ENABLED = os.getenv("OVERPASS_CH_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
TRAVELLER_AI_CONTACT = os.getenv("TRAVELLER_AI_CONTACT", "").strip()
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
USER_AGENT = "TravellerAI-VisitorAccessEnrichment/1.2"
if TRAVELLER_AI_CONTACT:
    USER_AGENT += f"; contact: {TRAVELLER_AI_CONTACT}"
HEADERS = {"User-Agent": USER_AGENT, "Accept": "application/json"}
DEFAULT_RADIUS_METRES = 1500
MAX_PLACES_PER_BATCH = 20
MAX_NEARBY_ITEMS_PER_PLACE = 8


def _coordinates(element: dict) -> tuple[float, float] | None:
    if element.get("type") == "node":
        lat, lon = element.get("lat"), element.get("lon")
    else:
        center = element.get("center") or {}
        lat, lon = center.get("lat"), center.get("lon")
    try:
        if lat is None or lon is None:
            return None
        return float(lat), float(lon)
    except (TypeError, ValueError):
        return None


def _distance_metres(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> float:
    radius = 6_371_000
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp = math.radians(b_lat - a_lat)
    dl = math.radians(b_lon - a_lon)
    value = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    value = min(1.0, max(0.0, value))
    return 2 * radius * math.atan2(math.sqrt(value), math.sqrt(1 - value))


def _classify_infrastructure(tags: dict) -> str | None:
    if tags.get("aerialway"):
        return "cable_car_or_aerialway_feature"
    if tags.get("railway") in {"station", "halt", "tram_stop", "subway_entrance"}:
        return "rail_or_transit_station"
    if tags.get("public_transport") in {"platform", "station", "stop_position"} or tags.get("highway") == "bus_stop":
        return "public_transport_stop_or_platform"
    if tags.get("entrance"):
        return "mapped_entrance"
    if tags.get("highway") in {"path", "footway", "steps", "pedestrian", "bridleway", "track"} or tags.get("route") == "hiking":
        return "pedestrian_path_or_trail"
    if tags.get("amenity") == "parking" or tags.get("parking"):
        return "parking_feature"
    if tags.get("tourism") == "information" or tags.get("information") in {"guidepost", "map", "trailhead"}:
        return "visitor_information_or_trailhead"
    return None


def build_overpass_query(places: list[dict], radius_metres: int = DEFAULT_RADIUS_METRES) -> str:
    if not isinstance(places, list) or not places:
        raise ValueError("At least one researched attraction is required.")
    if not 100 <= radius_metres <= 5000:
        raise ValueError("radius_metres must be between 100 and 5000.")
    if len(places) > MAX_PLACES_PER_BATCH:
        raise ValueError(f"A maximum of {MAX_PLACES_PER_BATCH} places can be enriched per batch.")

    clauses = []
    for place in places:
        lat, lon = place.get("latitude"), place.get("longitude")
        if lat is None or lon is None:
            continue
        lat, lon = float(lat), float(lon)
        if not -90 <= lat <= 90 or not -180 <= lon <= 180:
            continue
        around = f"around:{radius_metres},{lat:.6f},{lon:.6f}"
        clauses.extend([
            f'nwr({around})["aerialway"];',
            f'nwr({around})["railway"~"^(station|halt|tram_stop|subway_entrance)$"];',
            f'nwr({around})["public_transport"~"^(platform|station|stop_position)$"];',
            f'nwr({around})["highway"~"^(bus_stop|path|footway|steps|pedestrian|bridleway|track)$"];',
            f'nwr({around})["entrance"];',
            f'nwr({around})["amenity"="parking"];',
            f'nwr({around})["tourism"="information"];',
            f'nwr({around})["information"~"^(guidepost|map|trailhead)$"];',
        ])
    if not clauses:
        raise ValueError("No attractions had valid coordinates.")
    return "[out:json][timeout:60];\n(\n" + "\n".join(clauses) + "\n);\nout center tags;"


def _request_overpass(query: str, client_factory=httpx.Client) -> dict:
    """Query authenticated global Overpass when explicitly enabled, then public fallbacks.

    The API key is read from the environment and is never logged. Keeping the
    hosted provider opt-in preserves deterministic offline tests and avoids
    consuming the user's hosted quota during ordinary development.
    """
    errors = []
    endpoints = []
    if OVERPASS_CH_ENABLED and OVERPASS_CH_API_KEY:
        endpoints.append((
            OVERPASS_CH_URL,
            {**HEADERS, "X-API-Key": OVERPASS_CH_API_KEY},
            30,
            "overpass.ch",
        ))
    endpoints.extend((url, HEADERS, 15, "public Overpass") for url in OVERPASS_URLS)

    for endpoint, headers, timeout, provider_name in endpoints:
        try:
            with client_factory(timeout=timeout, headers=headers) as client:
                response = client.post(endpoint, data={"data": query})
                response.raise_for_status()
                payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("elements"), list):
                raise ValueError("Overpass returned an unexpected response structure.")
            return payload
        except Exception as exc:
            errors.append(f"{provider_name} ({endpoint}): {type(exc).__name__}: {exc}")
            # Authentication/plan errors are not transient; immediately fall
            # back without retrying the same hosted endpoint.
            continue
    raise RuntimeError("All Overpass enrichment attempts failed. " + " | ".join(errors[-4:]))


def _normalise_infrastructure(elements: list[dict]) -> list[dict]:
    infrastructure = []
    for element in elements:
        tags = element.get("tags") or {}
        kind = _classify_infrastructure(tags)
        coords = _coordinates(element)
        if not kind or not coords:
            continue
        infrastructure.append({
            "osm_type": element.get("type"), "osm_id": element.get("id"),
            "latitude": coords[0], "longitude": coords[1],
            "name": tags.get("name") or tags.get("name:en"),
            "category": kind,
            "tags": {k: v for k, v in tags.items() if k in {
                "name", "name:en", "aerialway", "railway", "public_transport",
                "highway", "entrance", "amenity", "parking", "tourism", "information"
            }}
        })
    return infrastructure


def enrich_research_result(
    research_result: dict,
    radius_metres: int = DEFAULT_RADIUS_METRES,
    request_fn: Callable[[str], dict] | None = None,
) -> dict:
    """Return a copied research result enriched in batches of at most 20 places."""
    if not isinstance(research_result, dict):
        raise ValueError("research_result must be a dictionary.")
    original_places = research_result.get("results")
    if not isinstance(original_places, list):
        raise ValueError("research_result must contain a results list.")
    if not 100 <= radius_metres <= 5000:
        raise ValueError("radius_metres must be between 100 and 5000.")

    output = dict(research_result)
    places = [dict(item) for item in original_places]
    eligible = []
    for place in places:
        try:
            lat, lon = float(place["latitude"]), float(place["longitude"])
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                eligible.append(place)
        except (KeyError, TypeError, ValueError):
            place["visitor_access_enrichment"] = {
                "status": "coordinates_missing", "nearby_infrastructure": [],
                "warning": "No nearby infrastructure lookup was possible."
            }

    if not eligible:
        output["results"] = places
        output["visitor_access_enrichment"] = {
            "status": "not_run", "provider": "OpenStreetMap Overpass",
            "radius_metres": radius_metres, "places_enriched": 0,
            "note": "No valid attraction coordinates were available."
        }
        return output

    # Each batch is independently requested so a single provider failure does
    # not discard successful batches or prevent the planner from receiving data.
    infrastructure: list[dict] = []
    failed_place_ids: dict[int, str] = {}
    batches_attempted = 0
    batches_succeeded = 0
    for start in range(0, len(eligible), MAX_PLACES_PER_BATCH):
        batch = eligible[start:start + MAX_PLACES_PER_BATCH]
        batches_attempted += 1
        try:
            query = build_overpass_query(batch, radius_metres)
            payload = request_fn(query) if request_fn else _request_overpass(query)
            if not isinstance(payload, dict) or not isinstance(payload.get("elements", []), list):
                raise ValueError("Overpass returned an unexpected response structure.")
            infrastructure.extend(_normalise_infrastructure(payload.get("elements", [])))
            batches_succeeded += 1
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            for place in batch:
                failed_place_ids[id(place)] = error

    enriched_count = 0
    failed_count = 0
    nearby_count = 0
    for place in places:
        if place not in eligible:
            continue
        batch_error = failed_place_ids.get(id(place))
        if batch_error:
            place["visitor_access_enrichment"] = {
                "status": "lookup_failed", "nearby_infrastructure": [],
                "warning": "Nearby infrastructure lookup failed; visitor access remains unverified.",
                "error": batch_error, "visitor_access_confirmed": False
            }
            failed_count += 1
            continue

        lat, lon = float(place["latitude"]), float(place["longitude"])
        nearby = []
        seen = set()
        for item in infrastructure:
            distance = _distance_metres(lat, lon, item["latitude"], item["longitude"])
            if distance <= radius_metres:
                key = (item["osm_type"], item["osm_id"])
                if key in seen:
                    continue
                seen.add(key)
                nearby.append({**item, "distance_metres": round(distance)})
        nearby.sort(key=lambda x: x["distance_metres"])
        nearby = nearby[:MAX_NEARBY_ITEMS_PER_PLACE]
        status = "nearby_features_found" if nearby else "no_nearby_features_found"
        place["visitor_access_enrichment"] = {
            "status": status,
            "search_radius_metres": radius_metres,
            "nearby_infrastructure": nearby,
            "warning": (
                "Nearby mapped infrastructure is a research lead only. Proximity does not prove a connected route, public visitor access, operating service, or entrance. Verify with the official operator before scheduling."
                if nearby else
                "No matching infrastructure was found within the search radius. This does not prove that access is unavailable; visitor access remains unverified."
            ),
            "visitor_access_confirmed": False
        }
        enriched_count += 1
        if nearby:
            nearby_count += 1

    if failed_count == 0:
        overall_status = "completed"
    elif enriched_count > 0:
        overall_status = "partial"
    else:
        overall_status = "failed"

    output["results"] = places
    output["visitor_access_enrichment"] = {
        "status": overall_status,
        "provider": "OpenStreetMap Overpass",
        "radius_metres": radius_metres,
        "places_enriched": enriched_count,
        "places_failed": failed_count,
        "nearby_features_found": nearby_count,
        "batches_attempted": batches_attempted,
        "batches_succeeded": batches_succeeded,
        "batch_size_limit": MAX_PLACES_PER_BATCH,
        "error_samples": list(dict.fromkeys(failed_place_ids.values()))[:5],
        "note": "Nearby infrastructure is not proof of a usable visitor route or public access. A partial status means one or more independent lookup batches failed; successful research and batches were retained. Error samples identify provider failures; they do not imply that visitor access is unavailable."
    }

    # Country-wide iconic candidates are deliberately kept outside the normal
    # nearby-POI inventory. Reuse the same bounded Overpass enrichment contract
    # for them, but attach the results under a separate key so the planner
    # cannot mistake them for ordinary researched/schedulable attractions.
    iconic_candidates = research_result.get("iconic_candidates")
    if isinstance(iconic_candidates, list) and iconic_candidates:
        candidate_result = enrich_research_result(
            {"results": iconic_candidates},
            radius_metres=radius_metres,
            request_fn=request_fn,
        )
        enriched_candidates = candidate_result.get("results", [])
        output["iconic_candidates"] = enriched_candidates
        output["iconic_candidate_access_enrichment"] = {
            **(candidate_result.get("visitor_access_enrichment") or {}),
            "candidate_count": len(enriched_candidates),
            "visitor_access_confirmed_total": 0,
            "itinerary_eligibility_changed": False,
            "note": (
                "Nearby mapped infrastructure is supporting research evidence only. "
                "It does not establish a connected route, public visitor access, "
                "an entrance, an operating service, opening hours or seasonal availability. "
                "Country-wide candidates remain outside the normal attraction inventory."
            ),
        }

    return output
