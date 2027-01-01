"""Build and execute destination-aware travel-knowledge retrieval plans."""
from __future__ import annotations

from typing import Any


def _clean(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _add_query(queries: list[dict], seen: set, destination: str | None,
               country: str | None, *, include_region_cities: bool = False,
               scope: str) -> None:
    destination = _clean(destination)
    country = _clean(country)
    if not destination:
        return
    key = (destination.casefold(), (country or "").casefold(), include_region_cities)
    if key in seen:
        return
    seen.add(key)
    queries.append({
        "destination": destination,
        "country": country,
        "include_region_cities": include_region_cities,
        "scope": scope,
    })


def build_destination_aware_queries(request_result: dict | None,
                                    research_destinations: list | None = None) -> list[dict]:
    """Create city/region/country filters from verified request metadata.

    City and region filters are retained separately from country-wide retrieval,
    so broad country knowledge can complement rather than replace local material.
    """
    request_result = request_result if isinstance(request_result, dict) else {}
    queries: list[dict] = []
    seen: set = set()
    countries: dict[str, str] = {}

    for item in request_result.get("verified_country_contexts", []) or []:
        if isinstance(item, dict):
            name = _clean(item.get("country_name"))
            if name:
                countries[name.casefold()] = name

    for item in request_result.get("verified_countries", []) or []:
        if not isinstance(item, dict):
            continue
        matches = item.get("matches") or []
        match = matches[0] if len(matches) == 1 and isinstance(matches[0], dict) else {}
        name = _clean(item.get("country_name") or match.get("country_name") or match.get("name") or item.get("requested_name"))
        if name:
            countries[name.casefold()] = name

    for item in request_result.get("verified_cities", []) or []:
        if not isinstance(item, dict) or item.get("status") not in (None, "identified"):
            continue
        matches = item.get("matches") or []
        match = matches[0] if len(matches) == 1 and isinstance(matches[0], dict) else {}
        city = _clean(item.get("requested_name") or match.get("name"))
        country = _clean(item.get("country_name") or match.get("country_name"))
        if city:
            _add_query(queries, seen, city, country, scope="city")
        if country:
            countries[country.casefold()] = country

    for item in request_result.get("verified_regions", []) or []:
        if not isinstance(item, dict) or item.get("status") not in (None, "identified"):
            continue
        matches = item.get("matches") or []
        match = matches[0] if len(matches) == 1 and isinstance(matches[0], dict) else {}
        region = _clean(item.get("requested_name") or match.get("name"))
        country = _clean(item.get("country_context") or match.get("country_name"))
        if region:
            _add_query(queries, seen, region, country,
                       include_region_cities=True, scope="region")
        if country:
            countries[country.casefold()] = country

    # Research destinations provide a safe fallback and cover hub-based country
    # expansion where the request itself contains only a country selection.
    for item in research_destinations or []:
        if not isinstance(item, dict):
            continue
        name = _clean(item.get("name"))
        country = _clean(item.get("country_name"))
        scope = item.get("destination_scope")
        if name and scope == "city":
            _add_query(queries, seen, name, country, scope="city")
        if country:
            countries[country.casefold()] = country

    # Country-level chunks contain country-wide guidance and are useful for
    # city and regional trips as well as country-only requests.
    for country in countries.values():
        _add_query(queries, seen, country, country, scope="country")

    # For legacy/test destination records without destination_scope, still use
    # the known destination and country rather than reverting to global search.
    if not queries:
        for item in research_destinations or []:
            if isinstance(item, dict):
                _add_query(queries, seen, item.get("name"), item.get("country_name"), scope="destination")

    return queries


def retrieve_destination_aware(service, query: str, request_result: dict | None,
                               research_destinations: list | None = None,
                               *, top_k: int = 5) -> dict:
    """Run scoped searches, merge duplicates and return at most ``top_k``."""
    filters = build_destination_aware_queries(request_result, research_destinations)
    if not filters:
        return {
            "success": True, "status": "no_destination_filters", "query": query,
            "filters": [], "result_count": 0, "results": [], "error": None,
        }

    merged: dict[tuple, dict] = {}
    failures = []
    for item in filters:
        try:
            response = service.search(
                query=query,
                destination=item["destination"],
                country=item["country"],
                include_region_cities=item["include_region_cities"],
                top_k=top_k,
            )
        except Exception as error:
            failures.append({"filter": item, "error": f"{type(error).__name__}: {error}"})
            continue
        if not isinstance(response, dict) or not response.get("success"):
            failures.append({"filter": item, "error": (response or {}).get("error") if isinstance(response, dict) else "invalid response"})
            continue
        for raw in response.get("results", []) or []:
            if not isinstance(raw, dict):
                continue
            result = dict(raw)
            result.setdefault("retrieval_scope", item["scope"])
            source = result.get("source") or {}
            identity = (source.get("url"), source.get("revision_id"),
                        result.get("destination"), result.get("city"),
                        result.get("content"))
            if identity not in merged or float(result.get("similarity") or 0) > float(merged[identity].get("similarity") or 0):
                merged[identity] = result

    results = sorted(merged.values(), key=lambda item: float(item.get("similarity") or 0), reverse=True)[:top_k]
    success = bool(results) or not failures
    status = "partial_failure" if failures and results else ("failed" if failures else "completed")
    return {
        "success": success,
        "status": status,
        "query": query,
        "filters": filters,
        "result_count": len(results),
        "results": results,
        "warnings": (["Some destination-aware knowledge searches failed."] if failures else []),
        "failed_filters": failures,
        "error": None if success else {"code": "DESTINATION_RETRIEVAL_FAILED", "message": "Destination-aware retrieval failed."},
    }
