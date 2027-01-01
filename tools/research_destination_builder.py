"""Build research inputs from uniquely verified geographic records.

MVP policy: select no more than two research hubs. Candidate generation is
hybrid: population-ranked settlements plus geographically distributed
settlements. Population is an initial settlement-relevance signal; geographic
separation improves spatial coverage. Coordinates are never fabricated.
Research hubs are discovery anchors, not necessarily overnight bases.
"""

from __future__ import annotations

from math import asin, cos, radians, sin, sqrt
from typing import Any
import importlib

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


def _merge_candidate_pools(*candidate_pools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Combine population and geographic pools without duplicating GeoNames places."""
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for pool in candidate_pools:
        for candidate in pool or []:
            if not isinstance(candidate, dict) or not _valid_coordinates(candidate):
                continue
            key = _destination_key(candidate)
            if key not in merged:
                merged[key] = candidate
            elif _population(candidate) > _population(merged[key]):
                merged[key] = candidate
    return list(merged.values())


def _get_hybrid_region_candidate_pools(resolver: Any, admin1: str, code: str):
    """Return population and geographic pools separately.

    Geographic candidates supplement a valid population result; they do not
    turn an empty primary lookup into a successful destination expansion.
    """
    population_candidates = resolver.search_region_hubs(
        admin1, code, limit=HUB_CANDIDATE_POOL_SIZE, min_population=10000
    ) or []
    valid_population = [item for item in population_candidates
                        if isinstance(item, dict) and _valid_coordinates(item)]
    geographic_candidates = []
    geographic_search = getattr(resolver, "search_region_geographic_hubs", None)
    if valid_population and callable(geographic_search):
        geographic_candidates = geographic_search(
            admin1, code, limit=HUB_CANDIDATE_POOL_SIZE, min_population=10000
        ) or []
    return valid_population, _merge_candidate_pools(geographic_candidates)


def _get_hybrid_country_candidate_pools(resolver: Any, code: str):
    """Return population and geographic pools separately for a country."""
    population_candidates = resolver.search_country_hubs(
        code, limit=HUB_CANDIDATE_POOL_SIZE, min_population=50000
    ) or []
    valid_population = [item for item in population_candidates
                        if isinstance(item, dict) and _valid_coordinates(item)]
    geographic_candidates = []
    geographic_search = getattr(resolver, "search_country_geographic_hubs", None)
    if valid_population and callable(geographic_search):
        geographic_candidates = geographic_search(
            code, limit=HUB_CANDIDATE_POOL_SIZE, min_population=50000
        ) or []
    return valid_population, _merge_candidate_pools(geographic_candidates)


def _select_population_first_hubs(
    population_candidates: list[dict[str, Any]],
    geographic_candidates: list[dict[str, Any]],
    existing_destinations: list[dict[str, Any]] | None = None,
    slots: int = MAX_MVP_RESEARCH_BASES,
) -> list[dict[str, Any]]:
    """Preserve population-ranked choices; use geographic candidates only to fill gaps."""
    if slots <= 0:
        return []

    anchors = [item for item in (existing_destinations or []) if _valid_coordinates(item)]
    selected: list[dict[str, Any]] = []
    existing_keys = {_destination_key(item) for item in anchors}

    population = _merge_candidate_pools(population_candidates)
    population.sort(key=lambda item: (-_population(item), str(item.get("geoname_id") or "")))
    for candidate in population:
        if len(selected) >= slots:
            break
        if _destination_key(candidate) in existing_keys:
            continue
        if anchors and min(_distance_km(candidate, anchor) for anchor in anchors) < MIN_HUB_SEPARATION_KM:
            continue
        selected.append(candidate)
        anchors.append(candidate)
        existing_keys.add(_destination_key(candidate))

    if len(selected) < slots:
        geographic = _merge_candidate_pools(geographic_candidates)
        geographic.sort(key=lambda item: (-_population(item), str(item.get("geoname_id") or "")))
        for candidate in geographic:
            if len(selected) >= slots:
                break
            if _destination_key(candidate) in existing_keys:
                continue
            if anchors and min(_distance_km(candidate, anchor) for anchor in anchors) < MIN_HUB_SEPARATION_KM:
                continue
            selected.append(candidate)
            anchors.append(candidate)
            existing_keys.add(_destination_key(candidate))

    return selected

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
        "name": hub.get("ascii_name") or hub.get("name"),
        "country_name": hub.get("country_name") or country_name,
        "country_code": country_code,
        "latitude": hub.get("latitude"),
        "longitude": hub.get("longitude"),
        "geoname_id": hub.get("geoname_id"),
        "population": _population(hub),
        "destination_scope": scope,
    }
    if region_name is not None:
        result["region_name"] = region_name
        result["region_admin1_code"] = admin1_code
    return result



def select_default_departure_hub(research_destinations: list[dict[str, Any]]) -> str | None:
    """Choose the most populous verified research hub as the default gateway.

    GeoNames population is the deterministic popularity signal available in the
    MVP geography database. This does not claim airport/rail service; the hub
    must already be a verified research destination so the final morning can
    use its researched city inventory.
    """
    candidates = [item for item in (research_destinations or [])
                  if isinstance(item, dict) and isinstance(item.get("name"), str)
                  and item["name"].strip()]
    if not candidates:
        return None
    chosen = max(enumerate(candidates),
                key=lambda pair: (_population(pair[1]), -pair[0]))[1]
    return chosen["name"].strip()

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
            "population": _population(match),
            "destination_scope": "city",
        })

    if len(destinations) > MAX_MVP_RESEARCH_BASES:
        raise RuntimeError(
            "The MVP currently supports a maximum of two explicitly selected city bases. "
            "Please narrow the request to two cities or fewer."
        )

    # An explicitly supplied return city is a real destination requirement,
    # not a hint to silently replace. Resolve and research it when it is not
    # already among the selected cities, using the same country context.
    trip_details = travel_request_result.get("trip_details", {}) or {}
    explicit_departure_city = trip_details.get("return_departure_city")
    if isinstance(explicit_departure_city, str) and explicit_departure_city.strip():
        already_present = any(
            str(item.get("name") or "").casefold() == explicit_departure_city.strip().casefold()
            for item in destinations
        )
        if not already_present:
            if len(destinations) >= MAX_MVP_RESEARCH_BASES:
                raise RuntimeError(
                    f"The specified return departure city '{explicit_departure_city}' cannot be added "
                    "because the MVP supports at most two researched city bases. Please choose it "
                    "as one of the two trip cities."
                )
            resolver = importlib.import_module("tools.destination_resolver")
            country_code = (destinations[0].get("country_code") if destinations else None)
            if not country_code and country_records:
                country_code = next(iter(country_records))
            matches = resolver.search_places(explicit_departure_city.strip(), country_code=country_code, limit=10) if country_code else []
            exact_matches = [item for item in matches if
                str(item.get("name") or "").casefold() == explicit_departure_city.strip().casefold()
                and _valid_coordinates(item)
                and (not country_code or str(item.get("country_code") or "").upper() == str(country_code).upper())]
            if len(exact_matches) != 1:
                raise RuntimeError(
                    f"The specified return departure city '{explicit_departure_city}' could not be uniquely "
                    "verified in the destination country. Please check the city name or select it as a trip destination."
                )
            match = exact_matches[0]
            _append_unique(destinations, {
                "name": match.get("ascii_name") or match.get("name"),
                "country_name": match.get("country_name") or (country_records.get(str(country_code).upper(), {}) or {}).get("country_name"),
                "country_code": str(match.get("country_code") or country_code).upper(),
                "latitude": match.get("latitude"),
                "longitude": match.get("longitude"),
                "geoname_id": match.get("geoname_id"),
                "population": _population(match),
                "destination_scope": "departure_hub",
            })

    # Region expansion: retrieve a broad candidate pool, then select diverse hubs.
    if verified_regions and len(destinations) < MAX_MVP_RESEARCH_BASES:
        resolver = importlib.import_module("tools.destination_resolver")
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
            population_candidates, geographic_candidates = _get_hybrid_region_candidate_pools(resolver, admin1, code)
            hubs = _select_population_first_hubs(population_candidates, geographic_candidates, destinations, slots=slots)
            if not hubs:
                skipped.append({"destination": str(region.get("requested_name")), "reason": "No eligible geographically distinct populated research hub with verified coordinates was found."})
                continue
            for hub in hubs:
                _append_unique(destinations, _as_research_destination(
                    hub, match.get("country_name"), code, "region_hub",
                    region_name=match.get("name"), admin1_code=admin1,
                ))

    # Country-only expansion: only when no explicit city or region was supplied.
    if country_records and not verified_cities and not verified_regions and len(destinations) < MAX_MVP_RESEARCH_BASES:
        resolver = importlib.import_module("tools.destination_resolver")
        for code, country in country_records.items():
            slots = MAX_MVP_RESEARCH_BASES - len(destinations)
            if slots <= 0:
                break
            population_candidates, geographic_candidates = _get_hybrid_country_candidate_pools(resolver, code)
            hubs = _select_population_first_hubs(population_candidates, geographic_candidates, destinations, slots=slots)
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
