"""Build research inputs from uniquely verified geographic records.

MVP policy: use no more than two overnight research bases. Country and
region hubs are selected from GeoNames populated places. Population is used
as an initial settlement-relevance signal, while geographical separation is
used to avoid selecting overlapping hubs. Coordinates are never fabricated.
"""

from __future__ import annotations

from math import asin, cos, radians, sin, sqrt
from typing import Any

MAX_MVP_RESEARCH_BASES = 2
HUB_CANDIDATE_POOL_SIZE = 12
MIN_HUB_SEPARATION_KM = 25.0


def _destination_key(item: dict[str, Any]) -> tuple[str, str]:
    geoname_id = item.get("geoname_id")
    if geoname_id is not None:
        return ("geoname", str(geoname_id))
    return (
        str(item.get("country_code") or "").upper(),
        str(item.get("name") or "").casefold(),
    )


def _append_unique(destinations: list[dict[str, Any]], item: dict[str, Any]) -> bool:
    key = _destination_key(item)
    if any(_destination_key(existing) == key for existing in destinations):
        return False
    destinations.append(item)
    return True


def _valid_coordinates(item: dict[str, Any]) -> bool:
    try:
        latitude = float(item.get("latitude"))
        longitude = float(item.get("longitude"))
    except (TypeError, ValueError):
        return False
    return -90 <= latitude <= 90 and -180 <= longitude <= 180


def _distance_km(first: dict[str, Any], second: dict[str, Any]) -> float:
    """Calculate great-circle distance between two verified coordinate records."""
    lat1, lon1 = radians(float(first["latitude"])), radians(float(first["longitude"]))
    lat2, lon2 = radians(float(second["latitude"])), radians(float(second["longitude"]))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    haversine = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    return 6371.0088 * 2 * asin(sqrt(min(1.0, haversine)))


def _population(item: dict[str, Any]) -> int:
    try:
        return max(0, int(item.get("population") or 0))
    except (TypeError, ValueError):
        return 0


def _select_diverse_hubs(
    candidates: list[dict[str, Any]],
    existing_destinations: list[dict[str, Any]] | None = None,
    slots: int = MAX_MVP_RESEARCH_BASES,
    min_separation_km: float = MIN_HUB_SEPARATION_KM,
) -> list[dict[str, Any]]:
    """Select high-population hubs while requiring spatial separation.

    The first hub is the highest-population candidate. Each additional hub is
    the candidate with the greatest distance from its nearest already-selected
    base, provided that distance meets the minimum separation threshold.
    Population breaks ties. Existing explicit city bases participate in the
    separation calculation but are never returned as newly selected hubs.
    """
    if slots <= 0:
        return []

    existing = [item for item in (existing_destinations or []) if _valid_coordinates(item)]
    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for candidate in candidates:
        if not _valid_coordinates(candidate):
            continue
        unique.setdefault(_destination_key(candidate), candidate)

    existing_keys = {_destination_key(item) for item in existing}
    pool = [item for key, item in unique.items() if key not in existing_keys]
    pool.sort(key=lambda item: (-_population(item), str(item.get("geoname_id") or "")))

    selected: list[dict[str, Any]] = []
    anchors = list(existing)

    while pool and len(selected) < slots:
        if not anchors:
            chosen = pool.pop(0)
        else:
            ranked = []
            for candidate in pool:
                nearest_distance = min(_distance_km(candidate, anchor) for anchor in anchors)
                ranked.append((nearest_distance, _population(candidate), candidate))
            eligible = [entry for entry in ranked if entry[0] >= min_separation_km]
            if not eligible:
                break
            # Maximise geographic coverage; population is the tie-breaker.
            _, _, chosen = max(eligible, key=lambda entry: (entry[0], entry[1]))
            pool.remove(chosen)

        selected.append(chosen)
        anchors.append(chosen)

    return selected


def _as_research_destination(hub: dict[str, Any], country_name: str | None,
                             country_code: str, scope: str,
                             region_name: str | None = None,
                             admin1_code: str | None = None) -> dict[str, Any]:
    result = {
        "name": hub.get("name"),
        "country_name": hub.get("country_name") or country_name,
        "country_code": country_code,
        "latitude": hub.get("latitude"),
        "longitude": hub.get("longitude"),
        "geoname_id": hub.get("geoname_id"),
        "destination_scope": scope,
    }
    if region_name is not None:
        result["region_name"] = region_name
        result["region_admin1_code"] = admin1_code
    return result


def build_research_destinations(travel_request_result: dict[str, Any]):
    """Build verified city destinations or expand region/country-only requests.

    Explicitly requested cities take precedence. Broad region/country requests
    are expanded to at most two geographically complementary research bases.
    """
    verified_countries = travel_request_result.get("verified_countries", []) or []
    verified_cities = travel_request_result.get("verified_cities", []) or []
    verified_country_contexts = travel_request_result.get("verified_country_contexts", []) or []
    verified_regions = travel_request_result.get("verified_regions", []) or []

    country_records: dict[str, dict[str, Any]] = {}
    for country in verified_countries:
        if country.get("status") == "identified" and len(country.get("matches", [])) == 1:
            match = country["matches"][0]
            code = str(match.get("country_code") or "").upper()
            if code:
                country_records[code] = {
                    "country_code": code,
                    "country_name": country.get("country_name") or match.get("country_name") or match.get("name"),
                }
    for context in verified_country_contexts:
        code = str(context.get("country_code") or "").upper()
        if code:
            country_records.setdefault(code, {
                "country_code": code,
                "country_name": context.get("country_name"),
            })

    destinations: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []

    # Explicit city selections remain authoritative and are never re-ranked.
    for city in verified_cities:
        requested_name = city.get("requested_name")
        matches = city.get("matches", []) or []
        if city.get("status") != "identified" or len(matches) != 1:
            skipped.append({"destination": str(requested_name), "reason": f"City was not uniquely verified (status={city.get('status')!r}, matches={len(matches)})."})
            continue
        match = matches[0]
        if not _valid_coordinates(match):
            skipped.append({"destination": str(requested_name), "reason": "Verified city record has no valid coordinates."})
            continue
        code = str(match.get("country_code") or city.get("country_code") or "").upper()
        country_name = city.get("country_name") or match.get("country_name") or country_records.get(code, {}).get("country_name")
        _append_unique(destinations, {
            "name": match.get("name") or requested_name,
            "country_name": country_name,
            "country_code": code,
            "latitude": match.get("latitude"),
            "longitude": match.get("longitude"),
            "geoname_id": match.get("geoname_id"),
            "destination_scope": "city",
        })

    if len(destinations) > MAX_MVP_RESEARCH_BASES:
        raise RuntimeError(
            "The MVP currently supports a maximum of two explicitly selected city bases. "
            "Please narrow the request to two cities or fewer."
        )

    # Region expansion: retrieve a broad candidate pool, then select diverse hubs.
    if verified_regions and len(destinations) < MAX_MVP_RESEARCH_BASES:
        from tools.destination_resolver import search_region_hubs
        for region in verified_regions:
            slots = MAX_MVP_RESEARCH_BASES - len(destinations)
            if slots <= 0:
                break
            matches = region.get("matches", []) or []
            if region.get("status") != "identified" or len(matches) != 1:
                skipped.append({"destination": str(region.get("requested_name")), "reason": "Administrative region was not uniquely verified."})
                continue
            match = matches[0]
            code, admin1 = str(match.get("country_code") or "").upper(), match.get("admin1_code")
            candidates = search_region_hubs(
                admin1, code,
                limit=HUB_CANDIDATE_POOL_SIZE,
                min_population=10000,
            )
            hubs = _select_diverse_hubs(candidates, destinations, slots=slots)
            if not hubs:
                skipped.append({"destination": str(region.get("requested_name")), "reason": "No eligible geographically distinct populated research hub with verified coordinates was found."})
                continue
            for hub in hubs:
                _append_unique(destinations, _as_research_destination(
                    hub, match.get("country_name"), code, "region_hub",
                    region_name=match.get("name"), admin1_code=admin1,
                ))

    # Country-only expansion: only when no explicit city or region was supplied.
    if not destinations and not verified_cities and not verified_regions and country_records:
        from tools.destination_resolver import search_country_hubs
        for code, country in country_records.items():
            slots = MAX_MVP_RESEARCH_BASES - len(destinations)
            if slots <= 0:
                break
            candidates = search_country_hubs(
                code, limit=HUB_CANDIDATE_POOL_SIZE, min_population=50000
            )
            hubs = _select_diverse_hubs(candidates, destinations, slots=slots)
            if not hubs:
                skipped.append({"destination": country.get("country_name") or code, "reason": "No eligible geographically distinct populated research hubs with verified coordinates were found."})
                continue
            for hub in hubs:
                _append_unique(destinations, _as_research_destination(
                    hub, country.get("country_name"), code, "country_hub"
                ))

    if not destinations:
        raise RuntimeError(
            "No uniquely verified cities were available. No uniquely verified "
            "research locations with database coordinates were available. "
            "No coordinates have been guessed."
        )

    return destinations, skipped
