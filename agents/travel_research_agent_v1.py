
"""
Traveller.AI - Travel Research Agent V2.8

New in V1.5:\n- Captures HTTP status, content type and a short response preview for non-JSON Overpass replies.\n- Returns explicit partial/all-failed status so the workflow can stop safely.
- Retries transient Overpass failures and falls back to alternative public endpoints.
- Reports destination research failures without fabricating results.

Retained from V1.3 and V1.8:
- Retains V1.2 walking vs driving recommendations.
- Adds evidence-based accessibility indicators from OpenStreetMap tags.
- Identifies hiking, trail and pedestrian-path indicators.
- Identifies motor-vehicle access tags.
- Identifies cable-car, railway and public-transport tags on the attraction itself.
- Identifies explicit access restrictions.
- Distinguishes general restrictions from mode-specific restrictions.
- Separates pedestrian access, motor-vehicle tags, hiking indicators and mountain-transport feature tags.
- Explicitly warns that a route to a mountain coordinate does not prove vehicle access to the attraction.
- Retains provider HTTP diagnostics and multi-destination research.

Important:
- Route times are estimates, not live traffic predictions.
- A route does not guarantee that the attraction itself is accessible.
- Accessibility labels are based only on tags attached to each attraction.
- Nearby roads, trails, cable cars, railway stations and parking are not spatially analysed; this remains a known limitation.
- Missing OSM tags mean access is unverified, not that access is unavailable.
"""

import math
import copy
import hashlib
import time
import re
import os
from datetime import datetime, timedelta
from typing import Optional

import httpx


# ---------------------------------------------------------
# API CONFIGURATION
# ---------------------------------------------------------

# Hosted global Overpass provider. The API key is read only from the local
# environment; it is never embedded in source code or printed in diagnostics.
OVERPASS_CH_URL = "https://api.overpass.ch/v1/interpreter"
OVERPASS_CH_API_KEY = os.getenv("OVERPASS_CH_API_KEY", "").strip()
OVERPASS_CH_TIMEOUT_SECONDS = 15
# Explicit opt-in keeps existing offline test runs on the established public
# endpoint rotation. Enable only for controlled live research runs.
OVERPASS_CH_ENABLED = os.getenv("OVERPASS_CH_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}

# Public endpoints remain as sequential fallbacks. The Kumi and Private.coffee
# URLs are aliases for the same service, so they are not treated as independent
# capacity, but retaining both preserves compatibility with existing tests and
# deployments while the authenticated global provider is attempted first.
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
OVERPASS_URL = OVERPASS_URLS[0]  # Backwards-compatible public primary endpoint.
VALHALLA_URL = "https://valhalla1.openstreetmap.de/route"
SWISS_TRANSPORT_API_URL = "https://transport.opendata.ch/v1/connections"

# Set TRAVELLER_AI_CONTACT to a project-owned email or public contact URL once
# one exists. Do not put a personal phone number or private contact detail here.
TRAVELLER_AI_CONTACT = os.getenv("TRAVELLER_AI_CONTACT", "").strip()


def _build_user_agent(version: str) -> str:
    """Build an identifiable User-Agent, adding a project contact when configured."""
    base = f"TravellerAI-Capstone/{version} (travel research prototype)"
    if TRAVELLER_AI_CONTACT:
        return f"{base}; contact: {TRAVELLER_AI_CONTACT}"
    return base


HEADERS = {
    "User-Agent": _build_user_agent("2.8"),
    "Accept": "application/json"
}

# V2.4 provider policy: Wikimedia geosearch is enabled only when a legitimate
# project-owned public contact detail is configured in TRAVELLER_AI_CONTACT.
WIKIMEDIA_GEOSEARCH_ENABLED = bool(TRAVELLER_AI_CONTACT)

# V2.3 reliability settings: bounded timeout and provider-wide circuit breaker.
# Endpoints are contacted sequentially and the starting endpoint rotates
# between requests. A short backoff is used between transient failures.
OVERPASS_TIMEOUT_SECONDS = 15
OVERPASS_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
OVERPASS_ENDPOINT_BACKOFF_SECONDS = 0.25
# When every configured endpoint fails, pause all new Overpass queries briefly.
# This prevents each destination hub from repeating the same doomed provider calls.
OVERPASS_PROVIDER_FAILURE_COOLDOWN_SECONDS = 30

# Process-local cache: no files, database writes, or additional dependencies.
OVERPASS_SUCCESS_CACHE_TTL_SECONDS = 15 * 60
OVERPASS_FAILURE_CACHE_TTL_SECONDS = 45
OVERPASS_MAX_CACHE_ENTRIES = 128
_OVERPASS_RESPONSE_CACHE = {}
_OVERPASS_NEXT_ENDPOINT_INDEX = 0
_OVERPASS_PROVIDER_COOLDOWN_UNTIL = 0.0
_OVERPASS_PROVIDER_COOLDOWN_REASON = ""

# Secondary discovery provider. Wikidata is independent of Overpass and can
# supply named, geolocated landmarks/attractions when OSM query endpoints fail.
WIKIDATA_SPARQL_URL = "https://query.wikidata.org/sparql"
WIKIDATA_TIMEOUT_SECONDS = 35
WIKIDATA_MAX_RESULTS = 100
WIKIDATA_USER_AGENT = _build_user_agent("2.8")


# ---------------------------------------------------------
# OVERPASS RELIABILITY: ROTATION, BACKOFF AND CACHING
# ---------------------------------------------------------

def request_overpass(query: str) -> dict:
    """Run an Overpass query with rotating endpoint order and bounded caching.

    Each configured endpoint receives at most one request per query attempt.
    The first endpoint rotates between calls, so a retry does not repeatedly
    start with the same unavailable service. A short sequential backoff avoids
    immediately hammering the next public endpoint after transient failures.

    Successful responses are cached briefly. Failed queries are negatively
    cached for a short cooldown. The cache is process-local only.
    """
    global _OVERPASS_NEXT_ENDPOINT_INDEX
    global _OVERPASS_PROVIDER_COOLDOWN_UNTIL, _OVERPASS_PROVIDER_COOLDOWN_REASON

    if not isinstance(query, str) or not query.strip():
        raise ValueError("Overpass query must be a non-empty string.")
    if not OVERPASS_URLS:
        raise RuntimeError("No Overpass endpoints are configured.")

    now = time.monotonic()
    query_key = hashlib.sha256(query.strip().encode("utf-8")).hexdigest()

    cached = _OVERPASS_RESPONSE_CACHE.get(query_key)
    if cached and cached["expires_at"] > now:
        if cached["status"] == "success":
            print("Using recently cached OpenStreetMap discovery response.")
            return copy.deepcopy(cached["data"])
        remaining = max(1, int(cached["expires_at"] - now))
        raise RuntimeError(
            "This exact Overpass query recently failed across the configured "
            f"endpoints. Skipping duplicate requests for another {remaining}s. "
            "This is a provider-availability cooldown, not evidence that the "
            "destination has no attractions."
        )

    # Query-specific cache is checked first so callers receive its precise status.
    provider_remaining = _OVERPASS_PROVIDER_COOLDOWN_UNTIL - now
    if provider_remaining > 0:
        raise RuntimeError(
            "Overpass providers are in a short provider-wide cooldown after "
            "all configured endpoints failed. Skipping this query rather than "
            f"repeating unavailable requests for {max(1, int(provider_remaining))}s. "
            f"Last provider failure: {_OVERPASS_PROVIDER_COOLDOWN_REASON}. "
            "This is not evidence that the destination has no attractions."
        )

    for key in list(_OVERPASS_RESPONSE_CACHE):
        if _OVERPASS_RESPONSE_CACHE[key]["expires_at"] <= now:
            _OVERPASS_RESPONSE_CACHE.pop(key, None)

    failures = []
    last_retry_after = None
    # The authenticated provider is explicitly opt-in. This preserves the
    # established public endpoint rotation for offline/unit-test runs even
    # when a local API key exists in .env. Enable it for controlled live runs
    # with OVERPASS_CH_ENABLED=true. Requests remain sequential.
    endpoint_configs = []
    if OVERPASS_CH_ENABLED and OVERPASS_CH_API_KEY:
        endpoint_configs.append((
            OVERPASS_CH_URL,
            {**HEADERS, "X-API-Key": OVERPASS_CH_API_KEY},
            OVERPASS_CH_TIMEOUT_SECONDS,
            "overpass.ch",
        ))
    endpoint_configs.extend(
        (endpoint, HEADERS, OVERPASS_TIMEOUT_SECONDS, "public Overpass")
        for endpoint in OVERPASS_URLS
    )

    endpoint_count = len(endpoint_configs)
    start_index = _OVERPASS_NEXT_ENDPOINT_INDEX % endpoint_count
    ordered_endpoints = [
        endpoint_configs[(start_index + offset) % endpoint_count]
        for offset in range(endpoint_count)
    ]

    for endpoint_index, (endpoint, request_headers, request_timeout, provider_name) in enumerate(ordered_endpoints):
        should_backoff = False
        try:
            response = httpx.post(
                endpoint,
                data={"data": query},
                headers=request_headers,
                timeout=request_timeout
            )
            status_code = response.status_code

            # Authentication/plan errors from the hosted provider should not
            # prevent trying the public fallbacks. They are not transient, so
            # move on immediately without waiting.
            if status_code in {401, 403}:
                failures.append(f"{provider_name} ({endpoint}): HTTP {status_code}")
                print(
                    f"{provider_name} rejected the request with HTTP {status_code}; "
                    "trying the next configured provider."
                )
                should_backoff = False
            elif status_code in OVERPASS_RETRYABLE_STATUS_CODES:
                retry_after = response.headers.get("Retry-After")
                if retry_after:
                    try:
                        last_retry_after = max(1, min(float(retry_after), 60))
                    except (TypeError, ValueError):
                        pass
                failures.append(f"{endpoint}: HTTP {status_code}")
                print(
                    f"Overpass endpoint returned HTTP {status_code}; "
                    "rotating to the next endpoint."
                )
                should_backoff = True
            else:
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as error:
                    response_excerpt = (response.text or "").strip().replace("\r", " ").replace("\n", " ")[:500]
                    raise RuntimeError(
                        "Overpass rejected the query with a non-retryable "
                        f"HTTP status: {status_code}. Response: "
                        f"{response_excerpt or 'No response body supplied.'}"
                    ) from error

                try:
                    data = response.json()
                except ValueError:
                    content_type = response.headers.get("Content-Type", "not provided")
                    response_preview = (
                        response.text[:300].replace("\r", " ").replace("\n", " ")
                    )
                    failures.append(
                        f"{endpoint}: HTTP {status_code}, non-JSON response, "
                        f"Content-Type={content_type}, preview={response_preview!r}"
                    )
                    print(
                        "Overpass returned a non-JSON response; "
                        "rotating to the next endpoint."
                    )
                    should_backoff = True
                else:
                    if not isinstance(data, dict):
                        failures.append(f"{endpoint}: unexpected JSON response structure")
                        should_backoff = True
                    elif data.get("remark"):
                        failures.append(
                            f"{endpoint}: Overpass runtime remark: {data['remark']}"
                        )
                        print(
                            "Overpass returned a runtime remark; "
                            "rotating to the next endpoint."
                        )
                        should_backoff = True
                    else:
                        if endpoint_index > 0 or start_index > 0:
                            print(f"{provider_name} rotation/fallback succeeded:", endpoint)
                        elif provider_name == "overpass.ch":
                            print("Authenticated global Overpass provider succeeded:", endpoint)
                        _OVERPASS_RESPONSE_CACHE[query_key] = {
                            "status": "success",
                            "data": copy.deepcopy(data),
                            "expires_at": time.monotonic() + OVERPASS_SUCCESS_CACHE_TTL_SECONDS
                        }
                        while len(_OVERPASS_RESPONSE_CACHE) > OVERPASS_MAX_CACHE_ENTRIES:
                            oldest_key = min(
                                _OVERPASS_RESPONSE_CACHE,
                                key=lambda key: _OVERPASS_RESPONSE_CACHE[key]["expires_at"]
                            )
                            _OVERPASS_RESPONSE_CACHE.pop(oldest_key, None)
                        # Keep the authenticated hosted provider first after
                        # a successful response. If a public fallback was needed,
                        # rotate the next attempt to avoid repeatedly starting
                        # with the provider that just failed.
                        _OVERPASS_NEXT_ENDPOINT_INDEX = (
                            0 if provider_name == "overpass.ch"
                            else (start_index + 1) % endpoint_count
                        )
                        return data

        except (httpx.TimeoutException, httpx.TransportError) as error:
            failures.append(f"{endpoint}: {type(error).__name__}: {error}")
            print(
                f"{provider_name} network/timeout error at {endpoint}; "
                "rotating to the next endpoint."
            )
            should_backoff = True

        if should_backoff and endpoint_index < endpoint_count - 1:
            time.sleep(OVERPASS_ENDPOINT_BACKOFF_SECONDS)

    _OVERPASS_NEXT_ENDPOINT_INDEX = (start_index + 1) % endpoint_count
    failure_summary = " | ".join(failures[-endpoint_count:])
    cooldown = (
        min(max(last_retry_after, OVERPASS_FAILURE_CACHE_TTL_SECONDS), 60)
        if last_retry_after is not None
        else OVERPASS_FAILURE_CACHE_TTL_SECONDS
    )
    _OVERPASS_RESPONSE_CACHE[query_key] = {
        "status": "failure",
        "error": failure_summary,
        "expires_at": time.monotonic() + cooldown
    }
    # Apply a short provider-wide circuit breaker only after every endpoint
    # failed. Successful queries remain usable once the cooldown expires.
    _OVERPASS_PROVIDER_COOLDOWN_UNTIL = time.monotonic() + min(
        OVERPASS_PROVIDER_FAILURE_COOLDOWN_SECONDS, cooldown
    )
    _OVERPASS_PROVIDER_COOLDOWN_REASON = failure_summary
    raise RuntimeError(
        "All configured Overpass endpoints failed during this attempt. "
        "No destination research result was fabricated. "
        f"Retry cooldown: {cooldown}s. Last errors: {failure_summary}"
    )


# ---------------------------------------------------------
# SECONDARY PLACE DISCOVERY: WIKIDATA
# ---------------------------------------------------------

def _wikidata_category(type_label: str) -> str:
    label = (type_label or "").casefold()
    if any(word in label for word in ("museum", "gallery")):
        return "Museum / gallery"
    if any(word in label for word in ("castle", "palace", "monument", "memorial", "archaeological", "historic site", "landmark", "fortification", "monastery", "church", "cathedral")):
        return "Historic landmark"
    if any(word in label for word in ("park", "garden")):
        return "Park / garden"
    if any(word in label for word in ("zoo", "aquarium", "theme park")):
        return "Family attraction"
    if any(word in label for word in ("waterfall", "glacier", "cave", "mountain", "peak", "volcano")):
        return "Natural attraction"
    return "Tourist attraction"


def _wikidata_accessibility(type_label: str) -> dict:
    """Wikidata discovery has no feature-level access tags: never infer access."""
    label = (type_label or "").casefold()
    mountain = any(word in label for word in ("mountain", "peak", "glacier", "volcano", "waterfall", "cave"))
    note = (
        "Discovered from Wikidata. Wikidata does not provide verified visitor-access permissions here; "
        "access, opening status, trail/road connection and transport must be checked independently."
    )
    return {
        "classification": "Natural feature — visitor access unverified" if mountain else "Visitor access unverified",
        "status": "mountain_access_unverified" if mountain else "access_unverified",
        "visitor_access_mode": "unknown",
        "pedestrian_access_tag": "unspecified",
        "motor_vehicle_access_tag": "unspecified",
        "is_mountain_or_natural_feature": mountain,
        "hiking_or_trail_tags_present": False,
        "mountain_transport_tags_present": False,
        "evidence": [note],
        "relevant_osm_tags": {},
        "requires_on_site_verification": True,
        "confidence_note": note,
        "data_source": "Wikidata"
    }



def _parse_countrywide_iconic_wikidata_bindings(payload: dict, country_code: str) -> list:
    """Parse country-scoped Wikidata candidates without implying local access or routing."""
    bindings = (payload or {}).get("results", {}).get("bindings", [])
    places_by_identity = {}
    for binding in bindings:
        name = (binding.get("itemLabel", {}).get("value") or "").strip()
        point = binding.get("location", {}).get("value", "")
        type_label = (binding.get("typeLabel", {}).get("value") or "").strip()
        item_uri = binding.get("item", {}).get("value", "")
        match = re.search(r"Point\(\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\)", point)
        if not name or re.fullmatch(r"Q\d+", name, flags=re.IGNORECASE) or not match:
            continue
        try:
            place_lon, place_lat = float(match.group(1)), float(match.group(2))
            sitelinks = int(float(binding.get("sitelinks", {}).get("value", 0) or 0))
        except (TypeError, ValueError):
            continue
        if not (-90 <= place_lat <= 90 and -180 <= place_lon <= 180):
            continue
        qid = item_uri.rsplit("/", 1)[-1] if item_uri else None
        if not qid or not re.fullmatch(r"Q\d+", qid):
            continue
        candidate = {
            "name": name,
            "category": _wikidata_category(type_label),
            "accessibility": _wikidata_accessibility(type_label),
            "latitude": place_lat,
            "longitude": place_lon,
            "osm_type": None,
            "osm_id": None,
            "tags": {},
            "data_source": "Wikidata",
            "wikidata_id": qid,
            "wikidata_uri": item_uri,
            "source_type_label": type_label,
            "country_code": country_code.upper(),
            "discovery_scope": "countrywide_iconic_candidate",
            "significance_evidence": {
                "source": "Wikidata",
                "sitelinks": sitelinks,
                "basis": "Country membership and a recognised attraction/heritage/nature class; sitelinks are a visibility signal, not a quality guarantee."
            },
            "visitor_access_status": "unverified",
            "opening_status": "unverified",
            "seasonal_availability": "unverified",
            "route_status": "not_calculated",
            "straight_line_distance_km": None,
            "source_distance_km": None,
        }
        existing = places_by_identity.get(qid)
        if existing is None or sitelinks > existing.get("significance_evidence", {}).get("sitelinks", 0):
            places_by_identity[qid] = candidate
    return sorted(
        places_by_identity.values(),
        key=lambda item: (
            -item["significance_evidence"]["sitelinks"],
            _wikidata_selection_priority(item),
            item["name"].casefold()
        )
    )


def discover_countrywide_iconic_places_wikidata(
    country_code: str,
    max_results: int = 100
) -> list:
    """Discover notable attraction candidates across a country, not around a city hub.

    Country membership is matched through Wikidata's ISO 3166-1 alpha-2 country
    code (P297) and the attraction's country property (P17). The output is a
    separate candidate pool: no route, access, opening or seasonal availability
    is inferred.
    """
    code = str(country_code or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{2}", code):
        raise ValueError("country_code must be a two-letter ISO alpha-2 code.")
    if not isinstance(max_results, int) or not 1 <= max_results <= 200:
        raise ValueError("max_results must be an integer between 1 and 200.")

    query = f"""
PREFIX bd: <http://www.bigdata.com/rdf#>
PREFIX wikibase: <http://wikiba.se/ontology#>
PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX geo: <http://www.opengis.net/ont/geosparql#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT DISTINCT ?item ?itemLabel ?location ?typeLabel ?sitelinks WHERE {{
  ?country wdt:P297 "{code}" .
  ?item wdt:P17 ?country ;
        wdt:P625 ?location ;
        wdt:P31 ?instanceType .
  ?instanceType wdt:P279* ?type .
  VALUES ?type {{
    wd:Q570116 wd:Q33506 wd:Q839954 wd:Q23413 wd:Q4989906
    wd:Q22698 wd:Q207694 wd:Q1007870 wd:Q43501 wd:Q2281788
    wd:Q34038 wd:Q35509 wd:Q5003624 wd:Q1329623 wd:Q1200957
    wd:Q39816 wd:Q8502 wd:Q23397 wd:Q12280 wd:Q16560 wd:Q46169
  }}
  ?instanceType rdfs:label ?typeLabel .
  FILTER(LANG(?typeLabel) = "en")
  ?item wikibase:sitelinks ?sitelinks .
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
}}
ORDER BY DESC(?sitelinks)
LIMIT {max_results}
"""
    response = httpx.get(
        WIKIDATA_SPARQL_URL,
        params={"query": query, "format": "json"},
        headers={
            "User-Agent": WIKIDATA_USER_AGENT,
            "Accept": "application/sparql-results+json"
        },
        timeout=WIKIDATA_TIMEOUT_SECONDS
    )
    try:
        response.raise_for_status()
        payload = response.json()
    except httpx.HTTPStatusError as error:
        raise RuntimeError(
            f"Country-wide Wikidata discovery returned HTTP {response.status_code}."
        ) from error
    except ValueError as error:
        raise RuntimeError("Country-wide Wikidata discovery returned a non-JSON response.") from error

    places = _parse_countrywide_iconic_wikidata_bindings(payload, code)
    if not places:
        raise RuntimeError(
            f"Country-wide Wikidata discovery returned no usable candidates for {code}; "
            "this does not establish that the country has no iconic attractions."
        )
    print(f"Country-wide Wikidata candidates for {code}:", len(places))
    return places

def discover_nearby_places_wikidata(
    latitude: float,
    longitude: float,
    radius_metres: int
) -> list:
    """Find nearby named attractions using Wikidata as an independent fallback.

    The query is deliberately limited to well-known attraction/heritage/nature
    classes. This source is less complete than OSM and must not be interpreted
    as an exhaustive local POI inventory.
    """
    radius_km = max(0.1, min(float(radius_metres) / 1000.0, 50.0))
    query = f"""\nPREFIX bd: <http://www.bigdata.com/rdf#>\nPREFIX geo: <http://www.opengis.net/ont/geosparql#>\nPREFIX wikibase: <http://wikiba.se/ontology#>\nPREFIX wd: <http://www.wikidata.org/entity/>\nPREFIX wdt: <http://www.wikidata.org/prop/direct/>\nPREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\nSELECT DISTINCT ?item ?itemLabel ?location ?typeLabel ?distance WHERE {{\n  SERVICE wikibase:around {{\n    ?item wdt:P625 ?location .\n    bd:serviceParam wikibase:center "Point({longitude} {latitude})"^^geo:wktLiteral .\n    bd:serviceParam wikibase:radius "{radius_km}" .\n    bd:serviceParam wikibase:distance ?distance .\n  }}\n  VALUES ?type {{ wd:Q33506 wd:Q570116 wd:Q23413 wd:Q4989906 wd:Q22698 wd:Q207694 wd:Q1007870 wd:Q43501 wd:Q2281788 wd:Q34038 wd:Q35509 wd:Q839954 wd:Q5003624 wd:Q1329623 wd:Q1200957 wd:Q39816 wd:Q8502 }}\n  ?item wdt:P31/wdt:P279* ?type .\n  ?item wdt:P31 ?instanceType .\n  ?instanceType rdfs:label ?typeLabel .\n  FILTER(LANG(?typeLabel) = "en")\n  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}\n}}\nORDER BY ?distance\nLIMIT {WIKIDATA_MAX_RESULTS}\n"""
    response = httpx.get(
        WIKIDATA_SPARQL_URL,
        params={"query": query, "format": "json"},
        headers={
            "User-Agent": WIKIDATA_USER_AGENT,
            "Accept": "application/sparql-results+json"
        },
        timeout=WIKIDATA_TIMEOUT_SECONDS
    )
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as error:
        response_excerpt = (response.text or "").strip().replace("\r", " ").replace("\n", " ")[:700]
        raise RuntimeError(
            f"Wikidata SPARQL returned HTTP {response.status_code}. "
            f"Response: {response_excerpt or 'No response body supplied.'}"
        ) from error
    try:
        payload = response.json()
    except ValueError as error:
        response_excerpt = (response.text or "").strip().replace("\r", " ").replace("\n", " ")[:700]
        raise RuntimeError(
            "Wikidata SPARQL returned a non-JSON response. "
            f"Content-Type={response.headers.get('Content-Type', 'not provided')}; "
            f"response={response_excerpt or 'empty response'}"
        ) from error
    bindings = payload.get("results", {}).get("bindings", [])
    places_by_identity = {}

    for binding in bindings:
        name = (binding.get("itemLabel", {}).get("value") or "").strip()
        point = binding.get("location", {}).get("value", "")
        type_label = binding.get("typeLabel", {}).get("value", "")
        item_uri = binding.get("item", {}).get("value", "")
        match = re.search(r"Point\(\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\)", point)
        # Wikidata occasionally returns the entity identifier as its label.
        # Never expose raw Q-IDs as attraction names in a travel shortlist.
        if not name or re.fullmatch(r"Q\d+", name, flags=re.IGNORECASE) or not match:
            continue
        try:
            place_lon = float(match.group(1))
            place_lat = float(match.group(2))
        except (TypeError, ValueError):
            continue
        if not (-90 <= place_lat <= 90 and -180 <= place_lon <= 180):
            continue
        qid = item_uri.rsplit("/", 1)[-1] if item_uri else None
        identity = qid or (name.casefold(), round(place_lat, 5), round(place_lon, 5))
        candidate = {
            "name": name,
            "category": _wikidata_category(type_label),
            "accessibility": _wikidata_accessibility(type_label),
            "latitude": place_lat,
            "longitude": place_lon,
            "osm_type": None,
            "osm_id": None,
            "tags": {},
            "data_source": "Wikidata",
            "wikidata_id": qid,
            "wikidata_uri": item_uri or None,
            "source_type_label": type_label,
            "source_distance_km": float(binding.get("distance", {}).get("value", 0) or 0)
        }
        existing = places_by_identity.get(identity)
        if existing is None or _wikidata_selection_priority(candidate) < _wikidata_selection_priority(existing):
            places_by_identity[identity] = candidate

    places = list(places_by_identity.values())
    if not places:
        raise RuntimeError(
            "Wikidata fallback returned no usable nearby attraction records. "
            "This does not establish that the destination has no attractions."
        )
    print("Wikidata fallback places found:", len(places))
    return places


# ---------------------------------------------------------
# EXPLORATION SETTINGS
# ---------------------------------------------------------

DEFAULT_SEARCH_RADIUS_METRES = 25000
MAX_SEARCH_RADIUS_METRES = 50000

MAX_POIS_TO_ROUTE = 16
# Discovery should be wider than the shortlist so relevant attractions are not
# lost to an arbitrary 40-record Overpass response ceiling.
MAX_DISCOVERY_CANDIDATES = 200

SECONDS_BETWEEN_ROUTE_REQUESTS = 1.1

SUPPORTED_MODES = {
    "driving": "auto",
    "walking": "pedestrian"
}


# ---------------------------------------------------------
# TRANSPORT RECOMMENDATION SETTINGS
# ---------------------------------------------------------

WALKING_DISTANCE_PREFERRED_KM = 1.5
WALKING_TIME_PREFERRED_MINUTES = 20

WALKING_DISTANCE_PRACTICAL_KM = 3.0
WALKING_TIME_PRACTICAL_MINUTES = 45

MINIMUM_DRIVING_TIME_SAVING_MINUTES = 10

# Conservative sanity checks for routing-provider output. These are not
# recommended travel speeds; they detect obviously corrupt route estimates.
WALKING_MAX_PLAUSIBLE_SPEED_KMH = 7.0
DRIVING_MAX_PLAUSIBLE_SPEED_KMH = 180.0


# ---------------------------------------------------------
# DISTANCE CALCULATION
# ---------------------------------------------------------

def calculate_straight_line_distance(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float
) -> float:

    """Calculate straight-line distance in kilometres."""

    earth_radius_km = 6371.0

    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)

    delta_lat = math.radians(lat2 - lat1)
    delta_lon = math.radians(lon2 - lon1)

    a = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1_rad)
        * math.cos(lat2_rad)
        * math.sin(delta_lon / 2) ** 2
    )

    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

    return round(earth_radius_km * c, 2)


# ---------------------------------------------------------
# PLACE CATEGORY
# ---------------------------------------------------------

def get_place_category(tags: dict) -> str:

    category_mapping = [
        ("tourism", "Tourist attraction"),
        ("historic", "Historic place"),
        ("natural", "Natural attraction"),
        ("leisure", "Leisure and recreation")
    ]

    for key, label in category_mapping:

        if tags.get(key):
            return label

    return "Point of interest"


# ---------------------------------------------------------
# ACCESSIBILITY CLASSIFICATION
# ---------------------------------------------------------

def classify_accessibility(tags: dict) -> dict:
    """Classify visitor-access clues explicitly tagged on an OSM feature.

    This is an evidence summary, not a claim that the attraction can be
    reached by a particular transport mode. Nearby roads, parking, trailheads,
    lifts and stations are not spatially linked to the attraction in this
    version. OSM access tags describe legal permissions/restrictions and may
    be incomplete; see the OSM access documentation.
    """

    tags = tags or {}
    evidence = []

    def value(key):
        raw = tags.get(key)
        return str(raw).strip().lower() if raw is not None else ""

    access = value("access")
    foot = value("foot")
    vehicle = value("vehicle")
    motor_vehicle = value("motor_vehicle")
    motorcar = value("motorcar")
    highway = value("highway")
    natural = value("natural")
    tourism = value("tourism")
    railway = value("railway")
    aerialway = value("aerialway")
    public_transport = value("public_transport")

    # Specific access tags override the general access value where supplied.
    foot_status = foot or access or "unspecified"
    vehicle_status = motorcar or motor_vehicle or vehicle or access or "unspecified"

    allowed_values = {"yes", "designated", "permissive"}
    limited_values = {"customers", "permit", "destination", "delivery"}
    denied_values = {"no", "private"}

    if access in denied_values:
        if foot in allowed_values and vehicle_status in denied_values:
            overall_status = "pedestrian_only_access_tagged"
            classification = "Pedestrian access tagged; general access restricted"
            evidence.append(
                "The general access tag is restricted, while foot access is explicitly permitted."
            )
        else:
            overall_status = "general_access_restricted"
            classification = "General access restricted by OSM tag"
            evidence.append(
                "The general access tag is no/private; verify the feature and local rules before visiting."
            )
    elif vehicle_status in denied_values and foot_status in allowed_values:
        overall_status = "motor_vehicle_restricted_pedestrian_access_tagged"
        classification = "Motor vehicles restricted; pedestrian access tagged"
        evidence.append(
            "A mode-specific tag restricts vehicles while pedestrian access is explicitly permitted."
        )
    elif foot_status in denied_values and vehicle_status in allowed_values:
        overall_status = "pedestrian_access_restricted_vehicle_access_tagged"
        classification = "Pedestrian access restricted; vehicle access tagged"
        evidence.append(
            "Pedestrian access is restricted while vehicle access is explicitly tagged."
        )
    elif access in limited_values or foot in limited_values or vehicle_status in limited_values:
        overall_status = "conditional_access"
        classification = "Conditional or limited access tagged"
        evidence.append(
            "One or more access tags indicate conditional, destination-only, permit or customer access."
        )
    else:
        overall_status = "access_unverified"
        classification = "Access unverified"

    if foot_status in allowed_values:
        evidence.append("Pedestrian access is explicitly permitted/designated on this feature.")
    elif foot_status == "unspecified":
        evidence.append("No explicit pedestrian-access permission was found on this feature.")

    if vehicle_status in allowed_values:
        evidence.append(
            "A vehicle-access tag is present on this feature; this does not prove public car parking or road access to the attraction entrance."
        )
    elif vehicle_status in denied_values:
        evidence.append("Motor-vehicle access is tagged as restricted on this feature.")
    else:
        evidence.append("No explicit motor-vehicle permission was found on this feature.")

    hiking_keys = ("sac_scale", "via_ferrata_scale", "trail_visibility", "hiking")
    hiking_tags = {key: tags[key] for key in hiking_keys if tags.get(key)}
    if tags.get("route") == "hiking":
        hiking_tags["route"] = tags["route"]
    if highway in {"path", "footway", "steps", "bridleway", "pedestrian"}:
        hiking_tags["highway"] = tags["highway"]
    if hiking_tags:
        evidence.append("Hiking, trail or pedestrian-path tags are present on the attraction feature.")

    transport_tags = {
        key: tags[key]
        for key in ("aerialway", "railway", "public_transport")
        if tags.get(key)
    }
    if transport_tags:
        evidence.append(
            "This attraction feature itself has aerialway/railway/public-transport tags; this does not establish a connection to another attraction."
        )

    mountain_feature = natural in {"peak", "volcano", "glacier", "ridge", "cliff"}
    if mountain_feature:
        evidence.append(
            "This is a mountain/natural feature. The OSM tags do not establish whether visitors reach it by road, trail, lift or railway."
        )

    if overall_status == "general_access_restricted":
        visitor_access_mode = "restricted_or_permission_required"
    elif overall_status in {
        "pedestrian_only_access_tagged",
        "motor_vehicle_restricted_pedestrian_access_tagged",
    }:
        visitor_access_mode = "pedestrian_access_tagged_vehicle_restricted"
    elif overall_status == "pedestrian_access_restricted_vehicle_access_tagged":
        visitor_access_mode = "vehicle_access_tagged_pedestrian_restricted"
    elif hiking_tags:
        visitor_access_mode = "hiking_or_trail_indicated"
    elif transport_tags:
        visitor_access_mode = "transport_feature_tagged_not_linked"
    elif vehicle_status in allowed_values:
        visitor_access_mode = "vehicle_access_tagged_not_verified"
    elif foot_status in allowed_values:
        visitor_access_mode = "pedestrian_access_tagged"
    else:
        visitor_access_mode = "unknown"

    if mountain_feature and not hiking_tags and not transport_tags:
        classification = "Mountain / natural feature — access method unverified"
        overall_status = "mountain_access_unverified"

    relevant_keys = (
        "access", "foot", "vehicle", "motor_vehicle", "motorcar",
        "highway", "natural", "tourism", "sac_scale",
        "via_ferrata_scale", "trail_visibility", "hiking", "route",
        "aerialway", "railway", "public_transport", "surface",
        "parking", "entrance", "fee", "opening_hours"
    )
    relevant_tags = {key: tags[key] for key in relevant_keys if key in tags}

    return {
        "classification": classification,
        "status": overall_status,
        "visitor_access_mode": visitor_access_mode,
        "pedestrian_access_tag": foot_status,
        "motor_vehicle_access_tag": vehicle_status,
        "is_mountain_or_natural_feature": mountain_feature,
        "hiking_or_trail_tags_present": bool(hiking_tags),
        "mountain_transport_tags_present": bool(transport_tags),
        "evidence": evidence,
        "relevant_osm_tags": relevant_tags,
        "requires_on_site_verification": True,
        "confidence_note": (
            "OSM tags are clues attached to this feature, not proof of a complete visitor route. "
            "Traveller.AI has not spatially verified a road, parking area, trailhead, cable car or station reaching it. "
            "A driving route to the feature's map coordinate must not be interpreted as proof that the attraction is car-accessible."
        )
    }


# ---------------------------------------------------------
# OPENSTREETMAP PLACE DISCOVERY
# ---------------------------------------------------------

def discover_nearby_places_wikimedia_geosearch(
    latitude: float,
    longitude: float,
    radius_metres: int
) -> list:
    """Last-resort discovery from geotagged English Wikipedia pages.

    Disabled until Traveller.AI has a legitimate project contact detail for
    compliant automated identification. The function remains available for
    future re-enablement after that contact is configured.
    """
    if not WIKIMEDIA_GEOSEARCH_ENABLED:
        raise RuntimeError(
            "Wikimedia geosearch is disabled until TRAVELLER_AI_CONTACT is "
            "configured with a project-owned public email address or contact URL."
        )
    radius = max(100, min(int(radius_metres), 50000))
    response = httpx.get(
        "https://en.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "generator": "geosearch",
            "ggscoord": f"{latitude}|{longitude}",
            "ggsradius": radius,
            "ggslimit": 100,
            "prop": "coordinates|pageprops",
            "ppprop": "wikibase_item",
            "format": "json",
        },
        headers={
            "User-Agent": _build_user_agent("2.8"),
            "Accept": "application/json",
        },
        timeout=25,
    )
    response.raise_for_status()
    payload = response.json()
    pages = payload.get("query", {}).get("pages", {})
    places = []
    seen = set()
    for page in pages.values():
        name = str(page.get("title") or "").strip()
        coords = page.get("coordinates") or []
        if not name or not coords:
            continue
        try:
            place_lat = float(coords[0]["lat"])
            place_lon = float(coords[0]["lon"])
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if not (-90 <= place_lat <= 90 and -180 <= place_lon <= 180):
            continue
        key = (name.casefold(), round(place_lat, 5), round(place_lon, 5))
        if key in seen:
            continue
        seen.add(key)
        qid = (page.get("pageprops") or {}).get("wikibase_item")
        places.append({
            "name": name,
            "category": "Wikimedia geosearch candidate (unverified)",
            "accessibility": _wikidata_accessibility("Wikipedia geosearch candidate"),
            "latitude": place_lat,
            "longitude": place_lon,
            "osm_type": None,
            "osm_id": None,
            "tags": {},
            "data_source": "Wikimedia geosearch",
            "wikidata_id": qid,
            "wikidata_uri": f"https://www.wikidata.org/wiki/{qid}" if qid else None,
        })
    if not places:
        raise RuntimeError("Wikimedia geosearch returned no usable geotagged pages.")
    print("Wikimedia geosearch candidates found:", len(places))
    return places


def discover_nearby_places(
    latitude: float,
    longitude: float,
    radius_metres: int
) -> list:
    """Discover named places via OSM, falling back to Wikidata on provider failure.

    OSM remains the primary source because it supplies rich feature tags.
    Wikidata is a secondary, less-complete source and all its results retain
    explicitly unverified visitor access.
    """
    query = f"""
    [out:json][timeout:25];

    (
      nwr(around:{radius_metres},{latitude},{longitude})
      [~"^name(:en)?$"~"."]
      ["tourism"~"^(attraction|museum|viewpoint|gallery|artwork|zoo|aquarium|theme_park)$"];

      nwr(around:{radius_metres},{latitude},{longitude})
      [~"^name(:en)?$"~"."]
      ["historic"~"^(castle|monument|memorial|archaeological_site|bridge|fort|ruins)$"];

      /* Named lakes and other mapped water features are useful destination
         candidates, but their visitor suitability is assessed separately. */
      nwr(around:{radius_metres},{latitude},{longitude})
      [~"^name(:en)?$"~"."]
      ["natural"~"^(water|lake|waterfall|peak|glacier|cave|beach|hot_spring)$"];

      nwr(around:{radius_metres},{latitude},{longitude})
      [~"^name(:en)?$"~"."]
      ["water"="lake"];

      /* Some significant bridges are mapped as man_made rather than historic. */
      nwr(around:{radius_metres},{latitude},{longitude})
      [~"^name(:en)?$"~"."]
      ["man_made"="bridge"];

      nwr(around:{radius_metres},{latitude},{longitude})
      [~"^name(:en)?$"~"."]
      ["amenity"="place_of_worship"];

      nwr(around:{radius_metres},{latitude},{longitude})
      [~"^name(:en)?$"~"."]
      ["leisure"~"^(park|garden)$"];

      /* Named shopping destinations and useful retail venues for a short final-day visit. */
      nwr(around:{radius_metres},{latitude},{longitude})
      [~"^name(:en)?$"~"."]
      ["shop"~"^(mall|department_store|supermarket|marketplace|clothes|books|gift|general|shopping_centre)$"];

      /* Named cafés and restaurants are researched as real mapped venues, not invented itinerary filler. */
      nwr(around:{radius_metres},{latitude},{longitude})
      [~"^name(:en)?$"~"."]
      ["amenity"~"^(cafe|restaurant|food_court)$"];
    );

    out center {MAX_DISCOVERY_CANDIDATES};
    """

    print("\nSearching OpenStreetMap for nearby places...")
    try:
        data = request_overpass(query)
    except (RuntimeError, httpx.HTTPError) as primary_error:
        print(
            "OpenStreetMap discovery unavailable; attempting independent "
            "Wikidata fallback."
        )
        try:
            return discover_nearby_places_wikidata(
                latitude, longitude, radius_metres
            )
        except Exception as secondary_error:
            print("Wikidata SPARQL fallback failed.")
            if WIKIMEDIA_GEOSEARCH_ENABLED:
                try:
                    return discover_nearby_places_wikimedia_geosearch(
                        latitude, longitude, radius_metres
                    )
                except Exception as tertiary_error:
                    raise RuntimeError(
                        "OpenStreetMap discovery failed, and the secondary Wikidata provider also failed; "
                        "Wikimedia geosearch also returned no usable results. "
                        "No destination research result was fabricated. "
                        f"OSM error: {primary_error}. "
                        f"Wikidata error: {type(secondary_error).__name__}: {secondary_error}. "
                        f"Wikimedia error: {type(tertiary_error).__name__}: {tertiary_error}"
                    ) from tertiary_error
            raise RuntimeError(
                "OpenStreetMap discovery failed, and the secondary Wikidata provider also failed. "
                "Wikimedia geosearch is intentionally disabled until a project contact is configured. "
                "No destination research result was fabricated. "
                f"OSM error: {primary_error}. "
                f"Wikidata error: {type(secondary_error).__name__}: {secondary_error}"
            ) from secondary_error

    elements = data.get("elements", [])
    places = []
    seen_places = set()

    for element in elements:
        tags = element.get("tags", {})
        name = tags.get("name") or tags.get("name:en")
        if not name:
            continue

        if element.get("type") == "node":
            place_lat = element.get("lat")
            place_lon = element.get("lon")
        else:
            center = element.get("center", {})
            place_lat = center.get("lat")
            place_lon = center.get("lon")

        if place_lat is None or place_lon is None:
            continue

        unique_key = (name.strip().lower(), round(place_lat, 5), round(place_lon, 5))
        if unique_key in seen_places:
            continue
        seen_places.add(unique_key)

        places.append({
            "name": name,
            "category": get_place_category(tags),
            "feature_profile": _place_feature_profile({"tags": tags}),
            "feature_type": _place_feature_profile({"tags": tags})["label"],
            "accessibility": classify_accessibility(tags),
            "experience_profile": _place_experience_profile({"tags": tags, "accessibility": classify_accessibility(tags)}),
            "latitude": place_lat,
            "longitude": place_lon,
            "osm_type": element.get("type"),
            "osm_id": element.get("id"),
            "tags": tags,
            "data_source": "OpenStreetMap"
        })

    print("Named places found:", len(places))
    if not places:
        print(
            "OpenStreetMap returned no usable named attractions; "
            "checking the secondary Wikidata source."
        )
        try:
            return discover_nearby_places_wikidata(
                latitude, longitude, radius_metres
            )
        except Exception as secondary_error:
            if WIKIMEDIA_GEOSEARCH_ENABLED:
                try:
                    return discover_nearby_places_wikimedia_geosearch(
                        latitude, longitude, radius_metres
                    )
                except Exception as tertiary_error:
                    raise RuntimeError(
                        "OpenStreetMap returned no usable named attractions, and "
                        "Wikidata and Wikimedia discovery failed. "
                        f"Wikidata error: {type(secondary_error).__name__}: {secondary_error}. "
                        f"Wikimedia error: {type(tertiary_error).__name__}: {tertiary_error}"
                    ) from tertiary_error
            raise RuntimeError(
                "OpenStreetMap returned no usable named attractions; "
                "the secondary Wikidata provider also failed. "
                "Wikimedia geosearch is intentionally disabled until a project "
                "contact is configured. No destination research result was fabricated. "
                f"Wikidata error: {type(secondary_error).__name__}: {secondary_error}"
            ) from secondary_error
    return places


# ---------------------------------------------------------
# ROUTE CALCULATION - DRIVING OR WALKING
# ---------------------------------------------------------

def calculate_route(
    origin_latitude: float,
    origin_longitude: float,
    destination_latitude: float,
    destination_longitude: float,
    costing_model: str
) -> Optional[dict]:

    """Calculate a route using Valhalla."""

    if costing_model not in SUPPORTED_MODES.values():
        raise ValueError(
            f"Unsupported routing mode: {costing_model}"
        )

    payload = {
        "locations": [
            {
                "lat": origin_latitude,
                "lon": origin_longitude
            },
            {
                "lat": destination_latitude,
                "lon": destination_longitude
            }
        ],
        "costing": costing_model,
        "units": "kilometers",
        "directions_type": "none"
    }

    response = httpx.post(
        VALHALLA_URL,
        json=payload,
        headers=HEADERS,
        timeout=40
    )

    response.raise_for_status()

    data = response.json()

    summary = data.get("trip", {}).get("summary")

    if not summary:
        return None

    return {
        "distance_km": round(float(summary["length"]), 2),
        "duration_minutes": round(float(summary["time"]) / 60)
    }


# ---------------------------------------------------------
# TRANSPORT MODE COMPARISON
# ---------------------------------------------------------

def compare_transport_modes(
    origin_latitude: float,
    origin_longitude: float,
    destination_latitude: float,
    destination_longitude: float
) -> dict:

    """Calculate walking and driving routes independently."""

    comparison = {
        "driving": None,
        "walking": None,
        "suggested_mode": None,
        "recommendation_reason": None,
        "comparison_status": "incomplete"
    }

    for mode_name, costing_model in SUPPORTED_MODES.items():

        print(f"  Checking {mode_name} route...")

        try:

            route = calculate_route(
                origin_latitude,
                origin_longitude,
                destination_latitude,
                destination_longitude,
                costing_model
            )

            if route is not None:

                comparison[mode_name] = route

                print(
                    f"  {mode_name.title()}: "
                    f"{route['distance_km']} km, "
                    f"{route['duration_minutes']} minutes"
                )

            else:

                print(f"  {mode_name.title()}: No route returned.")

        except Exception as error:

            print(
                f"  {mode_name.title()} route unavailable: "
                f"{type(error).__name__}: {error}"
            )

        time.sleep(SECONDS_BETWEEN_ROUTE_REQUESTS)

    available_routes = [
        mode
        for mode in SUPPORTED_MODES
        if comparison[mode] is not None
    ]

    if len(available_routes) == 2:
        comparison["comparison_status"] = "complete"

    elif len(available_routes) == 1:
        comparison["comparison_status"] = "partial"

    else:
        comparison["comparison_status"] = "unavailable"

    return comparison


# ---------------------------------------------------------
# SMART TRANSPORT RECOMMENDATION
# ---------------------------------------------------------

def recommend_transport_mode(comparison: dict) -> dict:

    """
    Choose a practical transport mode using simple rules.

    Rules:
    1. Prefer walking for short journeys up to 1.5 km
       and 20 minutes.
    2. For walking journeys up to 3 km and 45 minutes,
       prefer walking if driving saves less than 10 minutes.
    3. Otherwise, prefer driving if available.
    4. If only one mode is available, use that mode.
    5. If neither is available, return no recommendation.

    These are initial product rules, not universal advice.
    """

    driving = comparison.get("driving")
    walking = comparison.get("walking")

    if walking is None and driving is None:

        return {
            "mode": None,
            "reason": "No valid route is available."
        }

    if walking is None:

        return {
            "mode": "driving",
            "reason": "Walking route unavailable; driving route available."
        }

    if driving is None:

        return {
            "mode": "walking",
            "reason": "Driving route unavailable; walking route available."
        }

    walking_distance = walking["distance_km"]
    walking_time = walking["duration_minutes"]
    driving_time = driving["duration_minutes"]

    # Rule 1: Short urban journeys.
    if (
        walking_distance <= WALKING_DISTANCE_PREFERRED_KM
        and walking_time <= WALKING_TIME_PREFERRED_MINUTES
    ):

        return {
            "mode": "walking",
            "reason": (
                "Walking is preferred because the attraction is "
                "within 1.5 km and 20 minutes on foot."
            )
        }

    # Rule 2: Practical walking journeys.
    driving_time_saved = driving_time - walking_time

    if (
        walking_distance <= WALKING_DISTANCE_PRACTICAL_KM
        and walking_time <= WALKING_TIME_PRACTICAL_MINUTES
        and driving_time_saved < MINIMUM_DRIVING_TIME_SAVING_MINUTES
    ):

        return {
            "mode": "walking",
            "reason": (
                "Walking is practical, and driving saves "
                "less than 10 minutes."
            )
        }

    # Rule 3: Driving is more time-efficient.
    return {
        "mode": "driving",
        "reason": (
            "Driving is preferred because walking is outside "
            "the short-walk criteria or driving offers a "
            "significant time saving."
        )
    }


# ---------------------------------------------------------
# TRAVEL TIME GROUPING
# ---------------------------------------------------------

def get_travel_time_band(minutes: int) -> str:

    if minutes <= 15:
        return "Within 15 minutes"

    if minutes <= 30:
        return "15-30 minutes"

    if minutes <= 45:
        return "30-45 minutes"

    if minutes <= 75:
        return "45-75 minutes"

    if minutes <= 120:
        return "1-2 hours"

    return "More than 2 hours"


# ---------------------------------------------------------
# MAIN TRAVEL RESEARCH AGENT
# ---------------------------------------------------------

def _place_feature_profile(place: dict) -> dict:
    """Describe the OSM feature using its specific tags, not the broad UI category.

    OSM's tourism=attraction tag is deliberately broad. Treating every such
    record as equally important caused incidental features and generic POIs
    to outrank established visitor destinations. This profile is a ranking
    aid only: it does not assert popularity, opening hours, ticketing or access.
    """
    tags = place.get("tags") or {}
    value = lambda key: str(tags.get(key, "")).strip().casefold()
    tourism = value("tourism")
    historic = value("historic")
    natural = value("natural")
    leisure = value("leisure")
    amenity = value("amenity")
    attraction = value("attraction")
    building = value("building")
    man_made = value("man_made")
    religion = value("religion")
    shop = value("shop")

    # Lower tier number means stronger visitor-oriented evidence.
    if tourism == "museum":
        tier, label = 0, "Museum"
    elif tourism in {"gallery", "zoo", "aquarium", "theme_park"}:
        tier, label = 1, tourism.replace("_", " ").title()
    elif historic == "castle":
        tier, label = 1, "Historic castle"
    elif amenity == "place_of_worship" or building in {
        "temple", "church", "cathedral", "mosque", "synagogue", "shrine"
    } or historic == "wayside_shrine":
        tier, label = 2, "Religious site"
    elif natural == "beach":
        tier, label = 2, "Beach"
    elif natural in {"water", "lake"} and (value("water") in {"lake", "reservoir"} or natural == "lake"):
        tier, label = 3, "Lake or water attraction"
    elif historic == "bridge" or man_made == "bridge":
        tier, label = 4, "Named bridge or landmark"
    elif tourism == "attraction" and attraction not in {"statue", "wayside_shrine", "wayside_cross"}:
        tier, label = 2, "Mapped visitor attraction"
    elif historic in {"archaeological_site", "ruins", "fort", "city_gate"}:
        tier, label = 2, "Historic site"
    elif natural in {"waterfall", "cave", "hot_spring"}:
        tier, label = 2, "Natural attraction"
    elif leisure in {"park", "garden"}:
        tier, label = 3, "Park or garden"
    elif shop in {"mall", "department_store", "marketplace", "shopping_centre"}:
        tier, label = 4, "Shopping destination"
    elif shop in {"clothes", "books", "gift", "general", "supermarket"}:
        tier, label = 5, "Retail shop"
    elif amenity in {"cafe", "restaurant", "food_court"}:
        tier, label = 4, "Cafe or restaurant"
    elif amenity in {"arts_centre", "theatre"}:
        tier, label = 3, "Arts and culture"
    elif tourism == "viewpoint":
        tier, label = 4, "Mapped viewpoint"
    elif historic in {"monument", "memorial"} or tourism == "artwork" or attraction in {"statue", "wayside_shrine", "wayside_cross"}:
        tier, label = 5, "Monument or public artwork"
    elif natural in {"peak", "glacier", "ridge", "cliff"}:
        tier, label = 8, "Natural feature; visitor suitability unverified"
    else:
        tier, label = 6, "Other mapped point of interest"

    access = str(tags.get("access", "")).casefold()
    foot = str(tags.get("foot", "")).casefold()
    if access in {"no", "private"} and foot not in {"yes", "designated", "permissive"}:
        access_flag = "explicitly_restricted"
    elif foot in {"yes", "designated", "permissive"}:
        access_flag = "pedestrian_access_tagged"
    else:
        access_flag = "unknown"

    # Add a caution flag for records whose primary tag is a feature rather
    # than a visitor facility. Keep them as research candidates, but rank low.
    incidental = bool(
        (building and tourism not in {"museum", "gallery", "attraction", "zoo", "aquarium", "theme_park"})
        or (man_made and tourism not in {"museum", "gallery", "attraction", "zoo", "aquarium", "theme_park"})
    )
    return {
        "tier": tier,
        "label": label,
        "access_evidence": access_flag,
        "incidental_feature": incidental,
        "tag_summary": {
            key: tags[key] for key in ("tourism", "historic", "natural", "leisure", "amenity", "attraction", "building", "man_made", "religion", "shop")
            if tags.get(key) not in (None, "")
        },
    }



def _place_experience_profile(place: dict) -> dict:
    """Classify the visitor experience suggested by a mapped place's own evidence.

    This is a discovery label, not proof that an activity operates, is bookable,
    open on the travel dates, or reachable by a particular transport mode.
    """
    tags = place.get("tags") or {}
    value = lambda key: str(tags.get(key, "")).strip().casefold()
    tourism, natural, historic = value("tourism"), value("natural"), value("historic")
    amenity, leisure = value("amenity"), value("leisure")
    route, aerialway, railway = value("route"), value("aerialway"), value("railway")
    shop = value("shop")

    if route in {"hiking", "foot"} or value("via_ferrata_scale"):
        kind, theme, evidence = "outdoor_activity_candidate", "outdoors_adventure", "Mapped hiking/foot route or via-ferrata evidence"
    elif aerialway or railway in {"mountain_railway", "funicular", "cable_car"}:
        kind, theme, evidence = "scenic_transport_feature_candidate", "scenic_transport", "Aerialway or mountain-railway feature tags"
    elif tourism in {"zoo", "aquarium"}:
        kind, theme, evidence = "wildlife_or_aquatic_visitor_facility", "wildlife_family", "Mapped zoo/aquarium visitor-facility tag"
    elif amenity in {"cafe", "restaurant", "food_court"}:
        kind, theme, evidence = "food_and_local_cuisine_venue", "food_local_culture", "Mapped food-service venue tag"
    elif shop in {"mall", "department_store", "marketplace", "shopping_centre"}:
        kind, theme, evidence = "shopping_venue", "shopping_leisure", "Mapped shopping venue tag"
    elif natural in {"waterfall", "beach", "lake", "glacier", "cave", "hot_spring", "peak"}:
        kind, theme, evidence = "natural_place_candidate", "nature_scenic", "Mapped natural-feature tag"
    elif historic or amenity == "place_of_worship":
        kind, theme, evidence = "heritage_or_cultural_place_candidate", "culture_heritage", "Mapped historic/religious feature tag"
    elif leisure in {"park", "garden", "nature_reserve"}:
        kind, theme, evidence = "outdoor_recreation_place_candidate", "outdoors_nature", "Mapped leisure/recreation tag"
    elif tourism in {"museum", "gallery", "attraction", "theme_park"}:
        kind, theme, evidence = "visitor_attraction_candidate", "culture_or_attractions", "Mapped tourism visitor-attraction tag"
    else:
        kind, theme, evidence = "point_of_interest", "general", "No specific experience/activity evidence in available tags"

    return {
        "kind": kind,
        "theme": theme,
        "evidence": evidence,
        "is_activity_verified": False,
        "availability_status": "not_checked",
        "seasonality_status": "not_checked",
        "access_status": (place.get("accessibility") or {}).get("status", "unverified"),
        "interpretation_note": (
            "Candidate classification only. This does not verify an operating experience, "
            "seasonal availability, opening hours, ticketing, or visitor access."
        ),
    }


def _wikidata_selection_priority(place: dict) -> tuple:
    """Rank Wikidata fallback records by their direct instance type.

    Wikidata fallback records have no OSM tags, so OSM feature-profile ranking
    cannot distinguish a museum from a fountain. This ranking uses the direct
    Wikidata instance-of label returned by the SPARQL query. It is a relevance
    heuristic, not a popularity or opening-status claim.
    """
    label = str(place.get("source_type_label") or "").casefold().replace("_", " ")
    category = str(place.get("category") or "").casefold()
    name = str(place.get("name") or "").casefold()

    if any(term in label for term in ("museum", "art museum", "history museum", "science museum")):
        tier = 0
    elif any(term in label for term in ("art gallery", "castle", "palace", "zoo", "aquarium", "theme park")):
        tier = 1
    elif any(term in label for term in ("archaeological site", "monastery", "church", "cathedral", "fortification", "historic site", "national park", "botanical garden")):
        tier = 2
    elif any(term in label for term in ("park", "garden", "waterfall", "glacier", "cave", "lake", "mountain", "viewpoint")):
        tier = 3
    elif any(term in label for term in ("monument", "memorial", "landmark", "bridge")):
        tier = 4
    elif any(term in label for term in ("fountain", "statue", "sculpture", "column", "street light", "street furniture")):
        tier = 7
    elif category in {"museum / gallery", "family attraction"}:
        tier = 1
    elif category == "natural attraction":
        tier = 3
    else:
        tier = 6

    distance = place.get("source_distance_km", float("inf"))
    try:
        distance = float(distance)
    except (TypeError, ValueError):
        distance = float("inf")
    return (tier, distance, name, str(place.get("wikidata_id") or ""))


def _place_selection_priority(place: dict) -> tuple:
    """Rank by visitor-oriented OSM evidence, then proximity and access clues.

    A generic category such as 'Tourist attraction' is not sufficient evidence
    to make every record a top recommendation. Specific OSM tags drive the
    ranking; generic artwork/statues and incidental mapped features remain
    available as lower-priority candidates rather than being silently erased.
    """
    if str(place.get("data_source", "")).casefold() == "wikidata":
        return _wikidata_selection_priority(place)

    profile = _place_feature_profile(place)
    access = place.get("accessibility") or {}
    mode = str(access.get("visitor_access_mode", "unknown")).casefold()
    access_priority = 0 if mode in {
        "pedestrian_access_tagged", "hiking_or_trail_indicated",
        "pedestrian_access_tagged_vehicle_restricted"
    } else 1
    if profile["access_evidence"] == "explicitly_restricted":
        access_priority = 3
    elif profile["access_evidence"] == "pedestrian_access_tagged":
        access_priority = 0

    distance = place.get("straight_line_distance_km")
    if not isinstance(distance, (int, float)):
        distance = float("inf")
    # A tagged building/man-made object without a visitor-oriented tourism
    # feature is not discarded, but is moved behind genuine visitor facilities.
    incidental_penalty = 1 if profile["incidental_feature"] else 0
    return (
        profile["tier"], incidental_penalty, access_priority,
        distance, str(place.get("name", "")).casefold()
    )


def _place_selection_category(place: dict) -> str:
    """Return a broad visitor-interest group for shortlist diversity.

    This is deliberately separate from relevance ranking: it prevents a
    shortlist of eight from being filled by near-identical POIs while keeping
    every candidate eligible. Specific experience types receive distinct
    diversity buckets only when the source tags support that distinction.
    """
    experience_theme = _place_experience_profile(place).get("theme")
    experience_buckets = {
        "scenic_transport": "scenic_transport",
        "wildlife_family": "wildlife",
        "food_local_culture": "food",
        "shopping_leisure": "shopping",
        "outdoors_adventure": "adventure",
    }
    if experience_theme in experience_buckets:
        return experience_buckets[experience_theme]

    if str(place.get("data_source", "")).casefold() == "wikidata":
        label = str(place.get("source_type_label") or "").casefold()
        if any(x in label for x in ("museum", "gallery", "theatre", "arts")):
            return "culture"
        if any(x in label for x in ("church", "temple", "mosque", "monastery", "cathedral", "historic", "castle", "fort", "archaeological")):
            return "heritage"
        if any(x in label for x in ("beach", "waterfall", "glacier", "lake", "mountain", "cave", "national park", "natural")):
            return "nature"
        if any(x in label for x in ("zoo", "aquarium", "theme park", "amusement")):
            return "family"
        if any(x in label for x in ("garden", "park")):
            return "outdoors"
        if "viewpoint" in label or "observation" in label:
            return "viewpoint"
        return "other"

    profile = _place_feature_profile(place)
    label = str(profile.get("label", "")).casefold()
    tags = place.get("tags") or {}
    if label in {"museum", "gallery", "arts and culture"}:
        return "culture"
    if label in {"religious site", "historic castle", "historic site", "named bridge or landmark", "monument or public artwork"}:
        return "heritage"
    if label in {"beach", "natural attraction", "lake or water attraction"}:
        return "nature"
    if tags.get("natural") in {"peak", "glacier", "ridge", "cliff"} and tags.get("tourism") == "attraction":
        return "nature"
    # A named peak/glacier without visitor-facility evidence must not consume
    # the shortlist's one-per-nature slot merely because it is a natural feature.
    if label == "natural feature; visitor suitability unverified":
        return "other"
    if label in {"zoo", "aquarium", "theme park"} or tags.get("tourism") in {"zoo", "aquarium", "theme_park"}:
        return "family"
    if label == "park or garden":
        return "outdoors"
    if label in {"shopping destination", "retail shop"}:
        return "shopping"
    if label == "cafe or restaurant":
        return "food"
    if label == "mapped viewpoint":
        return "viewpoint"
    return "other"


def _select_diverse_places(places: list, max_places: int) -> list:
    """Select a relevance-ranked shortlist with one-per-category first pass.

    Candidates must already be sorted by _place_selection_priority. The
    first pass takes the best candidate from each available category; the
    second pass fills remaining slots in original relevance order.
    """
    if max_places <= 0 or not places:
        return []
    selected = []
    selected_ids = set()
    seen_categories = set()
    for place in places:
        category = _place_selection_category(place)
        if category in seen_categories:
            continue
        selected.append(place)
        selected_ids.add(id(place))
        seen_categories.add(category)
        if len(selected) >= max_places:
            return selected
    for place in places:
        if id(place) in selected_ids:
            continue
        selected.append(place)
        if len(selected) >= max_places:
            break
    # Keep the final order explainable and consistent with the relevance
    # score, not the order in which diversity buckets were encountered.
    selected.sort(key=_place_selection_priority)
    return selected


def research_nearby_places(
    destination_name: str,
    latitude: float,
    longitude: float,
    search_radius_metres: int = DEFAULT_SEARCH_RADIUS_METRES,
    max_places: int = MAX_POIS_TO_ROUTE
) -> dict:

    """Discover places and recommend practical transport modes."""

    if not destination_name.strip():
        raise ValueError("Destination name cannot be empty.")

    if not -90 <= latitude <= 90:
        raise ValueError("Invalid latitude.")

    if not -180 <= longitude <= 180:
        raise ValueError("Invalid longitude.")

    if not 1 <= search_radius_metres <= MAX_SEARCH_RADIUS_METRES:
        raise ValueError(
            f"Search radius must be between 1 and "
            f"{MAX_SEARCH_RADIUS_METRES} metres."
        )

    if not 1 <= max_places <= 20:
        raise ValueError("max_places must be between 1 and 20.")

    print("\n" + "=" * 65)
    print("TRAVELLER.AI - TRAVEL RESEARCH AGENT V2.9")
    print("=" * 65)

    print("Base destination:", destination_name)
    print("Search radius:", search_radius_metres / 1000, "km")
    print("Maximum places to compare:", max_places)

    places = discover_nearby_places(
        latitude,
        longitude,
        search_radius_metres
    )

    for place in places:

        place["straight_line_distance_km"] = (
            calculate_straight_line_distance(
                latitude,
                longitude,
                place["latitude"],
                place["longitude"]
            )
        )

    # Attach a consistent experience-vs-POI interpretation across providers.
    # This remains a candidate label; availability and access are not inferred.
    for place in places:
        place.setdefault("experience_profile", _place_experience_profile(place))

    # Select for visitor usefulness first, not distance alone. The previous
    # implementation defined _place_selection_priority but never called it;
    # consequently nearby peaks could crowd out museums and city attractions.
    # Distance and explicit access evidence remain tie-breakers inside the rank.
    places.sort(key=_place_selection_priority)
    selected_places = _select_diverse_places(places, max_places)

    researched_places = []

    print("\nComparing walking and driving routes...")

    for index, place in enumerate(selected_places, start=1):
        place["research_selection_rank"] = index

        print(
            f"\n[{index}/{len(selected_places)}] "
            f"{place['name']}"
        )

        comparison = compare_transport_modes(
            latitude,
            longitude,
            place["latitude"],
            place["longitude"]
        )

        recommendation = recommend_transport_mode(comparison)

        place["transport_options"] = comparison

        place["suggested_mode"] = recommendation["mode"]
        place["recommendation_reason"] = recommendation["reason"]

        # Group by the recommended mode's journey time.
        suggested_mode = recommendation["mode"]

        if suggested_mode:

            suggested_route = comparison[suggested_mode]

            place["recommended_distance_km"] = (
                suggested_route["distance_km"]
            )

            place["recommended_time_minutes"] = (
                suggested_route["duration_minutes"]
            )

            place["travel_time_band"] = get_travel_time_band(
                suggested_route["duration_minutes"]
            )

        else:

            place["recommended_distance_km"] = None
            place["recommended_time_minutes"] = None
            place["travel_time_band"] = "Route unavailable"

        researched_places.append(place)

    # Preserve the visitor-usefulness ranking established before routing.
    # Route time is retained as a field and used for grouping, not as the
    # final attraction-selection order.
    grouped_results = {}

    for place in researched_places:

        band = place["travel_time_band"]

        grouped_results.setdefault(band, []).append(place)

    result = {
        "agent": "Travel Research Agent",
        "version": "2.9",
        "destination": destination_name,
        "origin": {
            "latitude": latitude,
            "longitude": longitude
        },
        "search_radius_km": search_radius_metres / 1000,
        "routing_provider": "Valhalla",
        "place_discovery_provider": (
            ", ".join(sorted({str(place.get("data_source") or "Unknown") for place in researched_places}))
            if researched_places else "Unknown"
        ),
        "live_traffic_data": False,
        "places_discovered": len(places),
        "places_compared": len(researched_places),
        "accessibility_summary": {
            status: sum(
                1 for place in researched_places
                if place["accessibility"]["status"] == status
            )
            for status in sorted({
                place["accessibility"]["status"]
                for place in researched_places
            })
        },
        "results": researched_places,
        "grouped_results": grouped_results,
        "research_warnings": (
            [
                "A secondary Wikimedia source was used because OpenStreetMap returned no usable results. "
                "Coverage is incomplete and records are research candidates only; visitor access, opening status and local transport remain unverified."
            ] if researched_places and any(
                place.get("data_source") in {"Wikidata", "Wikimedia geosearch"} for place in researched_places
            ) else []
        ),
        "data_attribution": (
            ("© OpenStreetMap contributors, ODbL. " if any(
                place.get("data_source") == "OpenStreetMap" for place in researched_places
            ) else "")
            + ("Wikidata data, CC0. " if any(
                place.get("data_source") == "Wikidata" for place in researched_places
            ) else "")
            + ("Wikimedia geosearch results; attribute the corresponding Wikipedia articles under their applicable licenses. " if any(
                place.get("data_source") == "Wikimedia geosearch" for place in researched_places
            ) else "")
            + "Routing calculated using Valhalla."
        )
    }

    print("\n" + "=" * 65)
    print("TRAVEL RESEARCH COMPLETED")
    print("=" * 65)

    print("Places discovered:", len(places))
    print("Places compared:", len(researched_places))

    return result




# ---------------------------------------------------------
# ROUTE PLAUSIBILITY VALIDATION
# ---------------------------------------------------------

def route_plausibility_issue(distance_km, duration_minutes, mode: str) -> Optional[str]:
    """Return an explanation when a provider route is physically implausible.

    This is a defensive sanity check for corrupt provider responses. The
    thresholds are deliberately generous and are not travel-time promises.
    """
    if mode not in {"walking", "driving"}:
        return f"Unsupported route mode for plausibility validation: {mode!r}."

    if isinstance(distance_km, bool) or isinstance(duration_minutes, bool):
        return "Route distance and duration must be numeric values."

    try:
        distance = float(distance_km)
        duration = float(duration_minutes)
    except (TypeError, ValueError):
        return "Route distance and duration must be numeric values."

    if not math.isfinite(distance) or not math.isfinite(duration):
        return "Route distance and duration must be finite numbers."
    if distance < 0:
        return "Route distance cannot be negative."
    if duration <= 0:
        return "Route duration must be greater than zero minutes."

    average_speed = distance / (duration / 60.0)
    speed_limit = (
        WALKING_MAX_PLAUSIBLE_SPEED_KMH
        if mode == "walking"
        else DRIVING_MAX_PLAUSIBLE_SPEED_KMH
    )
    if average_speed > speed_limit:
        return (
            f"{mode.title()} route average speed {average_speed:.1f} km/h is "
            f"above the {speed_limit:.1f} km/h sanity limit."
        )
    return None


# ---------------------------------------------------------
# SEQUENTIAL ITINERARY ROUTING
# ---------------------------------------------------------

def calculate_sequential_itinerary_routes(
    plan_result: dict,
    research_result: dict
) -> dict:
    """Calculate each itinerary leg in the order selected by the Planner.

    First stop of each day: route from the corresponding city research
    centre (a proxy, not a hotel location).
    Later stops: route from the previous attraction to the next attraction.

    The transport mode is taken from the Research Agent's verified
    recommendation for the destination attraction. This function calculates
    the actual leg distance/time for that mode; it does not compare modes
    again for every leg.
    """

    if not isinstance(plan_result, dict):
        raise ValueError("plan_result must be a dictionary.")
    if not isinstance(research_result, dict):
        raise ValueError("research_result must be a dictionary.")

    itinerary = plan_result.get("itinerary")
    destination_results = research_result.get("destination_results")

    if not isinstance(itinerary, list) or not itinerary:
        raise ValueError("The plan does not contain an itinerary.")
    if not isinstance(destination_results, list) or not destination_results:
        raise ValueError("Research result has no destination_results.")

    destination_lookup = {}
    place_lookup = {}

    for item in destination_results:
        destination = item.get("destination", {})
        research = item.get("research", {})
        destination_name = destination.get("name")
        if not isinstance(destination_name, str) or not destination_name.strip():
            continue

        key = destination_name.strip().casefold()
        destination_lookup[key] = destination
        display_name = destination.get("display_name")
        if isinstance(display_name, str):
            destination_lookup[display_name.casefold()] = destination

        for place in research.get("results", []):
            place_name = place.get("name")
            if not isinstance(place_name, str):
                continue
            place_lookup[(key, place_name.casefold())] = place

    print("\n" + "=" * 65)
    print("TRAVELLER.AI - SEQUENTIAL ITINERARY ROUTING")
    print("=" * 65)

    routed_legs = 0
    unavailable_legs = 0
    intercity_transfers = set()
    last_itinerary_destination_key = None

    for day in itinerary:
        activities = day.get("activities", [])
        if not isinstance(activities, list) or not activities:
            continue

        previous_place = None
        previous_destination_key = None

        for activity_index, activity in enumerate(activities):
            destination_name = activity.get("destination") or day.get("destination")
            if not isinstance(destination_name, str) or not destination_name.strip():
                activity["sequential_route"] = {
                    "status": "unavailable",
                    "reason": "The activity has no verified research destination."
                }
                unavailable_legs += 1
                continue

            destination_key = destination_name.strip().casefold()
            destination = destination_lookup.get(destination_key)
            if destination is None:
                # Match canonical destination name where the planner used
                # a display label such as "Luzern, Switzerland".
                destination = next(
                    (value for key, value in destination_lookup.items()
                     if key in destination_key or destination_key in key),
                    None
                )
                if destination is not None:
                    destination_key = destination["name"].casefold()

            if destination is None:
                activity["sequential_route"] = {
                    "status": "unavailable",
                    "reason": f"No research centre was found for {destination_name}."
                }
                unavailable_legs += 1
                continue

            if (
                last_itinerary_destination_key is not None
                and last_itinerary_destination_key != destination_key
            ):
                intercity_transfers.add(
                    (last_itinerary_destination_key, destination.get("name"))
                )
            last_itinerary_destination_key = destination_key

            place_name = activity.get("place_name")
            place = place_lookup.get((destination_key, str(place_name).casefold()))
            if place is None:
                activity["sequential_route"] = {
                    "status": "unavailable",
                    "reason": "The attraction was not found in its destination research results."
                }
                unavailable_legs += 1
                continue

            if previous_place is not None and previous_destination_key == destination_key:
                origin_latitude = previous_place.get("latitude")
                origin_longitude = previous_place.get("longitude")
                origin_name = previous_place.get("name", "Previous attraction")
                origin_type = "previous_attraction"
            else:
                origin_latitude = destination.get("latitude")
                origin_longitude = destination.get("longitude")
                origin_name = f"{destination.get('name')} research centre"
                origin_type = "research_centre_proxy"
                if previous_destination_key and previous_destination_key != destination_key:
                    intercity_transfers.add((previous_destination_key, destination_key))

            destination_latitude = place.get("latitude")
            destination_longitude = place.get("longitude")
            mode = place.get("suggested_mode")

            if mode not in SUPPORTED_MODES:
                route = None
                reason = "No verified transport mode was supplied for this attraction."
            elif any(value is None for value in (
                origin_latitude, origin_longitude,
                destination_latitude, destination_longitude
            )):
                route = None
                reason = "Coordinates are missing for this route segment."
            else:
                reason = None
                try:
                    route = calculate_route(
                        float(origin_latitude),
                        float(origin_longitude),
                        float(destination_latitude),
                        float(destination_longitude),
                        SUPPORTED_MODES[mode]
                    )
                    time.sleep(SECONDS_BETWEEN_ROUTE_REQUESTS)
                    if route is not None:
                        plausibility_issue = route_plausibility_issue(
                            route.get("distance_km"),
                            route.get("duration_minutes"),
                            mode,
                        )
                        if plausibility_issue:
                            reason = f"Route rejected by plausibility validation: {plausibility_issue}"
                            route = None
                except Exception as error:
                    route = None
                    reason = f"Routing provider error: {type(error).__name__}: {error}"

            if route is not None:
                activity["sequential_route"] = {
                    "status": "calculated",
                    "provider": "Valhalla",
                    "origin_name": origin_name,
                    "origin_type": origin_type,
                    "destination_name": place.get("name"),
                    "mode": mode,
                    "distance_km": route["distance_km"],
                    "duration_minutes": route["duration_minutes"],
                    "live_traffic": False
                }
                activity["travel_time_from_previous_stop_minutes"] = route["duration_minutes"]
                activity["travel_distance_from_previous_stop_km"] = route["distance_km"]
                routed_legs += 1
                print(
                    f"Day {day.get('day')} | {origin_name} -> {place.get('name')}: "
                    f"{route['distance_km']} km, {route['duration_minutes']} min ({mode})"
                )
            else:
                activity["sequential_route"] = {
                    "status": "unavailable",
                    "origin_name": origin_name,
                    "origin_type": origin_type,
                    "destination_name": place.get("name"),
                    "mode": mode,
                    "reason": reason or "No route was returned.",
                    "live_traffic": False
                }
                activity["travel_time_from_previous_stop_minutes"] = None
                activity["travel_distance_from_previous_stop_km"] = None
                unavailable_legs += 1
                print(
                    f"Day {day.get('day')} | {origin_name} -> {place.get('name')}: "
                    "route unavailable"
                )

            previous_place = place
            previous_destination_key = destination_key

    plan_result["routing_summary"] = {
        "status": "completed_with_warnings" if unavailable_legs or intercity_transfers else "completed",
        "provider": "Valhalla",
        "legs_calculated": routed_legs,
        "legs_unavailable": unavailable_legs,
        "intercity_transfers_not_calculated": [
            {"from": start, "to": end}
            for start, end in sorted(intercity_transfers)
        ],
        "route_origin_note": (
            "The first leg of each destination/day starts from its GeoNames-verified "
            "city research centre, used only as a proxy because hotel coordinates "
            "are not available. Later legs start from the previous attraction."
        ),
        "traffic_note": "Valhalla route estimates do not include live traffic."
    }

    if unavailable_legs:
        plan_result.setdefault("planning_warnings", []).append(
            f"Sequential route calculation was unavailable for {unavailable_legs} leg(s)."
        )
    if intercity_transfers:
        transfers = ", ".join(
            f"{start} to {end}" for start, end in sorted(intercity_transfers)
        )
        plan_result.setdefault("planning_warnings", []).append(
            "Inter-city transfer route(s) have not yet been calculated: " + transfers + "."
        )
    plan_result.setdefault("planning_warnings", []).append(
        "The first daily route starts from the city research centre, not the hotel; "
        "hotel-to-attraction routing requires hotel coordinates."
    )

    print("\nSequential legs calculated:", routed_legs)
    print("Sequential legs unavailable:", unavailable_legs)
    print("Inter-city transfers not calculated:", len(intercity_transfers))

    return plan_result


# ---------------------------------------------------------
# MULTI-DESTINATION RESEARCH
# ---------------------------------------------------------

def research_multiple_destinations(
    destinations: list,
    search_radius_metres: int = DEFAULT_SEARCH_RADIUS_METRES,
    max_places_per_destination: int = MAX_POIS_TO_ROUTE
) -> dict:
    """
    Research multiple verified destinations independently.

    Expected input:
    [
        {
            "name": "Lucerne",
            "country_name": "Switzerland",
            "country_code": "CH",
            "latitude": 47.05048,
            "longitude": 8.30635
        },
        ...
    ]

    Coordinates must come from the Destination Intelligence Agent /
    verified geographic database. This function does not guess coordinates.

    Each destination is researched independently using the existing
    research_nearby_places() function. Results remain grouped by destination
    so the Planner cannot accidentally treat one city's attractions as
    belonging to another city.
    """

    if not isinstance(destinations, list) or not destinations:
        raise ValueError(
            "destinations must be a non-empty list of verified destinations."
        )

    if not 1 <= search_radius_metres <= MAX_SEARCH_RADIUS_METRES:
        raise ValueError(
            f"Search radius must be between 1 and "
            f"{MAX_SEARCH_RADIUS_METRES} metres."
        )

    if not 1 <= max_places_per_destination <= 20:
        raise ValueError(
            "max_places_per_destination must be between 1 and 20."
        )

    destination_results = []
    failed_destinations = []
    seen_destinations = set()
    iconic_candidates_by_country = {}
    iconic_discovery_warnings = []
    destination_timings = []

    print("\n" + "=" * 65)
    print("TRAVELLER.AI - MULTI-DESTINATION RESEARCH + COUNTRY-WIDE ICONIC DISCOVERY")
    print("=" * 65)
    print("Destinations requested:", len(destinations))

    for index, destination in enumerate(destinations, start=1):

        if not isinstance(destination, dict):
            raise ValueError(
                f"Destination #{index} must be a dictionary."
            )

        name = (
            destination.get("name")
            or destination.get("destination_name")
        )

        if not isinstance(name, str) or not name.strip():
            raise ValueError(
                f"Destination #{index} is missing a valid name."
            )

        latitude = destination.get("latitude")
        longitude = destination.get("longitude")

        if latitude is None or longitude is None:
            raise ValueError(
                f"{name} is missing verified latitude/longitude. "
                "The Research Agent will not guess coordinates."
            )

        try:
            latitude = float(latitude)
            longitude = float(longitude)
        except (TypeError, ValueError):
            raise ValueError(
                f"{name} has invalid latitude/longitude values."
            )

        if not -90 <= latitude <= 90:
            raise ValueError(f"{name} has an invalid latitude.")

        if not -180 <= longitude <= 180:
            raise ValueError(f"{name} has an invalid longitude.")

        identity = (
            str(destination.get("country_code") or "").upper(),
            name.strip().casefold(),
            round(latitude, 5),
            round(longitude, 5)
        )

        if identity in seen_destinations:
            print(f"Skipping duplicate destination: {name}")
            continue

        seen_destinations.add(identity)

        country_name = destination.get("country_name")
        display_name = (
            f"{name.strip()}, {country_name}"
            if country_name and country_name.casefold() not in name.casefold()
            else name.strip()
        )

        print(
            f"\n[{index}/{len(destinations)}] "
            f"Researching {display_name}"
        )

        # Preserve all existing discovery, routing and accessibility
        # behaviour. A failed city is recorded without discarding cities
        # that were researched successfully earlier in this run.
        destination_started = time.monotonic()
        try:
            result = research_nearby_places(
                destination_name=display_name,
                latitude=latitude,
                longitude=longitude,
                search_radius_metres=search_radius_metres,
                max_places=max_places_per_destination
            )
        except Exception as error:
            failure = {
                "name": name.strip(),
                "display_name": display_name,
                "country_code": destination.get("country_code"),
                "error_type": type(error).__name__,
                "error": str(error)
            }
            failed_destinations.append(failure)
            destination_timings.append({
                "destination": display_name,
                "duration_seconds": round(time.monotonic() - destination_started, 3),
                "status": "failed",
                "error_type": type(error).__name__,
            })
            print(
                f"Research failed for {display_name}: "
                f"{type(error).__name__}: {error}"
            )
            continue

        destination_timings.append({
            "destination": display_name,
            "duration_seconds": round(time.monotonic() - destination_started, 3),
            "status": "completed",
            "places_discovered": result.get("places_discovered", 0),
        })
        print(
            f"Research timing: {display_name} "
            f"{destination_timings[-1]['duration_seconds']:.3f}s "
            f"status=completed places={result.get('places_discovered', 0)}"
        )

        # Explicitly attach destination identity to each attraction.
        # This is the key safeguard for multi-city itinerary planning.
        for place in result.get("results", []):
            place["research_destination"] = display_name
            place["research_destination_name"] = name.strip()
            place["research_country_name"] = country_name
            place["research_country_code"] = destination.get("country_code")

        country_code = str(destination.get("country_code") or "").strip().upper()
        country_iconic_candidates = []
        if country_code:
            if country_code not in iconic_candidates_by_country:
                try:
                    iconic_candidates_by_country[country_code] = (
                        discover_countrywide_iconic_places_wikidata(country_code)
                    )
                except Exception as iconic_error:
                    iconic_candidates_by_country[country_code] = []
                    iconic_discovery_warnings.append(
                        f"Country-wide iconic discovery for {country_code} was unavailable: "
                        f"{type(iconic_error).__name__}: {iconic_error}"
                    )
            local_identities = {
                str(place.get("wikidata_id") or "").upper()
                for place in result.get("results", [])
                if place.get("wikidata_id")
            }
            local_names = {
                str(place.get("name") or "").strip().casefold()
                for place in result.get("results", [])
                if place.get("name")
            }
            for candidate in iconic_candidates_by_country[country_code]:
                if candidate.get("wikidata_id", "").upper() in local_identities:
                    continue
                if candidate.get("name", "").strip().casefold() in local_names:
                    continue
                enriched_candidate = dict(candidate)
                enriched_candidate["research_country_name"] = country_name
                enriched_candidate["research_country_code"] = country_code
                enriched_candidate["research_destination_scope"] = "countrywide"
                country_iconic_candidates.append(enriched_candidate)

        destination_results.append({
            "destination": {
                "name": name.strip(),
                "display_name": display_name,
                "country_name": country_name,
                "country_code": destination.get("country_code"),
                "latitude": latitude,
                "longitude": longitude
            },
            "research": result,
            "iconic_candidates": country_iconic_candidates
        })

    # An all-failed result is still a valid diagnostic result. Returning it
    # allows the integration runner to explain the failure cleanly without
    # calling the Planner with empty or misleading research.
    combined_places = []
    total_discovered = 0
    total_compared = 0

    for item in destination_results:
        research = item["research"]
        total_discovered += research.get("places_discovered", 0)
        total_compared += research.get("places_compared", 0)
        combined_places.extend(research.get("results", []))

    combined_iconic_candidates_by_id = {}
    for item in destination_results:
        for candidate in item.get("iconic_candidates", []):
            qid = candidate.get("wikidata_id")
            if qid:
                combined_iconic_candidates_by_id[qid] = candidate
    combined_iconic_candidates = list(combined_iconic_candidates_by_id.values())

    combined_accessibility_summary = {}
    for item in destination_results:
        for status, count in item["research"].get(
            "accessibility_summary", {}
        ).items():
            combined_accessibility_summary[status] = (
                combined_accessibility_summary.get(status, 0) + count
            )

    combined_data_sources = {
        place.get("data_source", "OpenStreetMap") for place in combined_places
    }
    if combined_data_sources == {"Wikidata"}:
        combined_provider_label = "Wikidata fallback"
    elif combined_data_sources == {"OpenStreetMap"}:
        combined_provider_label = "OpenStreetMap"
    elif combined_data_sources:
        combined_provider_label = "Mixed: OpenStreetMap + Wikidata"
    else:
        combined_provider_label = "No discovery data"

    final_result = {
        "agent": "Travel Research Agent",
        "version": "2.8-expanded-discovery",
        "research_mode": "independent_destination_research",
        "research_status": (
            "failed" if not destination_results
            else "partial" if failed_destinations
            else "completed"
        ),
        "destinations_requested": len(destinations),
        "destinations_researched": len(destination_results),
        "destinations_failed": len(failed_destinations),
        "failed_destinations": failed_destinations,
        "destination_timings": destination_timings,
        "destination_results": destination_results,
        "iconic_candidates": combined_iconic_candidates,
        "iconic_candidates_discovered_total": len(combined_iconic_candidates),
        "places_discovered_total": total_discovered,
        "places_compared_total": total_compared,
        "accessibility_summary": combined_accessibility_summary,
        "results": combined_places,
        "research_warnings": (
            [
                (
                    f"Research for {item['display_name']} failed: "
                    f"{item['error_type']}: {item['error']}"
                )
                for item in failed_destinations
            ]
            + [
                (
                    f"{item['destination'].get('name', 'A destination')} used Wikidata fallback. "
                    "Coverage may be incomplete; visitor access, opening status and local transport remain unverified."
                )
                for item in destination_results
                if item.get("research", {}).get("place_discovery_provider") == "Wikidata fallback"
            ] + iconic_discovery_warnings
        ),
        "place_discovery_provider": combined_provider_label,
        "routing_provider": "Valhalla",
        "live_traffic_data": False,
        "data_attribution": (
            ("© OpenStreetMap contributors, ODbL. " if any(
                place.get("data_source") == "OpenStreetMap" for place in combined_places
            ) else "")
            + ("Wikidata data, CC0. " if any(
                place.get("data_source") == "Wikidata" for place in combined_places
            ) else "")
            + "Routing calculated using Valhalla."
        )
    }

    print("\n" + "=" * 65)
    print("MULTI-DESTINATION RESEARCH COMPLETED")
    print("=" * 65)
    print("Destinations researched:", len(destination_results))
    print("Destinations failed:", len(failed_destinations))
    print("Places discovered:", total_discovered)
    print("Places compared:", total_compared)

    return final_result


# ---------------------------------------------------------
# TEST RUN - LUCERNE, SWITZERLAND
# ---------------------------------------------------------

if __name__ == "__main__":

    research_result = research_nearby_places(
        destination_name="Lucerne, Switzerland",
        latitude=47.05048,
        longitude=8.30635,
        search_radius_metres=25000,
        max_places=16
    )

    print("\nFINAL SMART TRANSPORT RECOMMENDATIONS")
    print("=" * 65)

    for place in research_result["results"]:

        print("\nPlace:", place["name"])
        print("Category:", place["category"])

        print(
            "Accessibility:",
            place["accessibility"]["classification"]
        )

        print(
            "Accessibility evidence:",
            "; ".join(place["accessibility"]["evidence"])
        )

        print(
            "Straight-line distance:",
            place["straight_line_distance_km"],
            "km"
        )

        driving = place["transport_options"]["driving"]
        walking = place["transport_options"]["walking"]

        if driving:

            print(
                "Driving:",
                driving["distance_km"],
                "km |",
                driving["duration_minutes"],
                "minutes"
            )

        else:

            print("Driving: Route unavailable")

        if walking:

            print(
                "Walking:",
                walking["distance_km"],
                "km |",
                walking["duration_minutes"],
                "minutes"
            )

        else:

            print("Walking: Route unavailable")

        print("Suggested mode:", place["suggested_mode"])

        print(
            "Recommendation reason:",
            place["recommendation_reason"]
        )

        print("Travel-time group:", place["travel_time_band"])

    print("\n" + "=" * 65)
    print("ACCESSIBILITY SUMMARY")
    print("=" * 65)

    for status, count in research_result["accessibility_summary"].items():
        print(f"{status}: {count}")

    print("\n" + "=" * 65)
    print("TRAVEL-TIME GROUPS")
    print("=" * 65)

    for band, places in research_result["grouped_results"].items():

        print(f"\n{band}:")

        for place in places:

            print(
                f"- {place['name']} | "
                f"{place['suggested_mode']} | "
                f"{place['recommended_distance_km']} km | "
                f"{place['recommended_time_minutes']} min"
            )


# ---------------------------------------------------------
# INTER-CITY TRANSFER COMPARISON: DRIVING VS PUBLIC TRANSPORT
# ---------------------------------------------------------

def _duration_to_minutes(duration_value: str) -> Optional[int]:
    """Convert Transport API duration strings such as 00d01:52:00 to minutes."""
    if not isinstance(duration_value, str):
        return None

    try:
        day_part, clock_part = duration_value.split("d", 1)
        hours, minutes, seconds = clock_part.split(":")
        total = (
            int(day_part) * 24 * 60
            + int(hours) * 60
            + int(minutes)
            + (1 if int(seconds) >= 30 else 0)
        )
        return total
    except (ValueError, TypeError):
        return None


def _summarise_public_transport_connection(connection: dict) -> dict:
    """Keep the useful comparison fields from one timetable connection."""
    sections = connection.get("sections", [])
    ride_sections = [
        section for section in sections
        if isinstance(section, dict) and isinstance(section.get("journey"), dict)
    ]

    products = []
    for section in ride_sections:
        journey = section.get("journey", {})
        product = journey.get("name") or journey.get("category")
        if product and product not in products:
            products.append(str(product))

    duration_minutes = _duration_to_minutes(connection.get("duration"))

    return {
        "duration": connection.get("duration"),
        "duration_minutes": duration_minutes,
        "departure": connection.get("from", {}).get("departure"),
        "arrival": connection.get("to", {}).get("arrival"),
        "departure_station": (
            connection.get("from", {}).get("station", {}).get("name")
        ),
        "arrival_station": (
            connection.get("to", {}).get("station", {}).get("name")
        ),
        "public_transport_legs": len(ride_sections),
        "transfers": max(0, len(ride_sections) - 1),
        "services": products,
    }



def _parse_iso_datetime(value):
    """Parse an ISO date/time string returned by the Swiss Transport API."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def _find_transfer_date(plan_result, from_name, to_name, trip_start_date):
    """Find the itinerary day changing from one destination to the next."""
    days = plan_result.get("itinerary", [])
    if not isinstance(days, list):
        return None, None, "The itinerary does not contain a valid days list."

    previous_destination = None
    target_day = None

    for day in days:
        if not isinstance(day, dict):
            continue

        destination = day.get("destination")
        if not isinstance(destination, str) or not destination.strip():
            activity_destinations = {
                activity.get("destination").strip()
                for activity in day.get("activities", [])
                if isinstance(activity, dict)
                and isinstance(activity.get("destination"), str)
                and activity.get("destination").strip()
            }
            if len(activity_destinations) == 1:
                destination = next(iter(activity_destinations))
            else:
                continue

        destination_key = destination.casefold()
        from_key = str(from_name).strip().casefold()
        to_key = str(to_name).strip().casefold()

        if previous_destination == from_key and destination_key == to_key:
            target_day = day.get("day")
            break

        previous_destination = destination_key

    if target_day is None:
        return None, None, (
            f"Could not identify the itinerary day for the transfer "
            f"from {from_name} to {to_name}."
        )

    try:
        day_number = int(target_day)
        start_date = datetime.strptime(trip_start_date, "%Y-%m-%d").date()
        if day_number < 1:
            raise ValueError
        transfer_date = start_date + timedelta(days=day_number - 1)
        return transfer_date.isoformat(), day_number, None
    except (TypeError, ValueError):
        return None, target_day, "The trip start date or transfer day number is invalid."


def _build_departure_window(departure_time, flexibility_minutes):
    """Build an inclusive local-time search window around the requested time."""
    try:
        requested = datetime.strptime(departure_time, "%H:%M")
    except (TypeError, ValueError):
        return None

    if isinstance(flexibility_minutes, bool) or not isinstance(flexibility_minutes, int):
        flexibility_minutes = 0
    flexibility_minutes = max(0, min(flexibility_minutes, 180))

    lower = requested - timedelta(minutes=flexibility_minutes)
    upper = requested + timedelta(minutes=flexibility_minutes)
    return {
        "requested_time": requested.strftime("%H:%M"),
        "flexibility_minutes": flexibility_minutes,
        "earliest_time": lower.strftime("%H:%M"),
        "latest_time": upper.strftime("%H:%M"),
    }


def _time_is_within_window(api_datetime, travel_date, earliest_time, latest_time):
    """Check the API departure date and local time against the requested window."""
    parsed = _parse_iso_datetime(api_datetime)
    if parsed is None:
        return False
    try:
        expected_date = datetime.strptime(travel_date, "%Y-%m-%d").date()
        earliest = datetime.strptime(earliest_time, "%H:%M").time()
        latest = datetime.strptime(latest_time, "%H:%M").time()
    except ValueError:
        return False

    return (
        parsed.date() == expected_date
        and earliest <= parsed.time().replace(tzinfo=None) <= latest
    )


def is_timetable_horizon_error(response_body: str) -> bool:
    """Identify provider errors caused by querying beyond its loaded timetable."""
    body = str(response_body or "").casefold()
    return any(phrase in body for phrase in (
        "outside of loaded timetable window",
        "outside the loaded timetable window",
        "outside timetable window",
    ))


def calculate_intercity_transfers(
    plan_result: dict,
    research_result: dict,
    travel_request_result: dict
) -> dict:
    """
    Compare driving and Swiss public transport for each inter-city transfer, using the itinerary-derived transfer date and requested departure window.

    Driving is calculated independently of travel date using Valhalla.
    Public transport is queried only when both an exact travel date and
    departure time are supplied. No current-day timetable is substituted
    for a future trip. Flexible departure requests use a bounded time window.
    """

    if not isinstance(plan_result, dict):
        raise ValueError("plan_result must be a dictionary.")
    if not isinstance(research_result, dict):
        raise ValueError("research_result must be a dictionary.")
    if not isinstance(travel_request_result, dict):
        raise ValueError("travel_request_result must be a dictionary.")

    routing_summary = plan_result.get("routing_summary", {})
    pending_transfers = routing_summary.get(
        "intercity_transfers_not_calculated", []
    )
    destination_results = research_result.get("destination_results", [])
    trip_details = travel_request_result.get("trip_details", {})

    trip_start_date = trip_details.get("start_date") or trip_details.get("travel_date")
    departure_time = (
        trip_details.get("departure_time")
        or trip_details.get("intercity_departure_time")
    )
    flexibility_minutes = trip_details.get("departure_time_flexibility_minutes")
    if flexibility_minutes is None:
        flexibility_minutes = (
            60 if trip_details.get("departure_time_flexibility") == "flexible"
            else 0
        )
    departure_window = (
        _build_departure_window(departure_time, flexibility_minutes)
        if departure_time else None
    )

    destination_lookup = {}
    for item in destination_results:
        destination = item.get("destination", {})
        name = destination.get("name")
        if isinstance(name, str) and name.strip():
            destination_lookup[name.strip().casefold()] = destination
            display_name = destination.get("display_name")
            if isinstance(display_name, str) and display_name.strip():
                destination_lookup[display_name.strip().casefold()] = destination

    print("\n" + "=" * 68)
    print("TRAVELLER.AI - INTER-CITY MODE COMPARISON")
    print("=" * 68)

    comparisons = []

    for transfer in pending_transfers:
        from_name = transfer.get("from")
        to_name = transfer.get("to")
        from_destination = destination_lookup.get(str(from_name).casefold())
        to_destination = destination_lookup.get(str(to_name).casefold())

        comparison = {
            "from": from_name,
            "to": to_name,
            "transfer_date": None,
            "transfer_day_number": None,
            "requested_departure_time": departure_time,
            "departure_window": departure_window,
            "driving": {"status": "unavailable"},
            "public_transport": {"status": "not_calculated"},
            "recommendation": None,
        }

        if trip_start_date:
            transfer_date, transfer_day, transfer_date_error = _find_transfer_date(
                plan_result, from_name, to_name, trip_start_date
            )
            comparison["transfer_date"] = transfer_date
            comparison["transfer_day_number"] = transfer_day
        else:
            transfer_date = None
            transfer_day = None
            transfer_date_error = (
                "An exact trip start date is required to calculate the transfer date."
            )

        if not from_destination or not to_destination:
            reason = "Verified destination coordinates were not found."
            comparison["driving"] = {"status": "unavailable", "reason": reason}
            comparison["public_transport"] = {
                "status": "unavailable",
                "reason": reason
            }
            comparisons.append(comparison)
            print(f"{from_name} -> {to_name}: coordinates unavailable.")
            continue

        origin_lat = from_destination.get("latitude")
        origin_lon = from_destination.get("longitude")
        destination_lat = to_destination.get("latitude")
        destination_lon = to_destination.get("longitude")

        if any(value is None for value in (
            origin_lat, origin_lon, destination_lat, destination_lon
        )):
            reason = "One or both city research-centre coordinates are missing."
            comparison["driving"] = {"status": "unavailable", "reason": reason}
            comparison["public_transport"] = {
                "status": "unavailable",
                "reason": reason
            }
            comparisons.append(comparison)
            print(f"{from_name} -> {to_name}: coordinates unavailable.")
            continue

        # Driving route: city research centre to city research centre.
        try:
            driving_route = calculate_route(
                float(origin_lat),
                float(origin_lon),
                float(destination_lat),
                float(destination_lon),
                "auto"
            )
            if driving_route:
                comparison["driving"] = {
                    "status": "calculated",
                    "provider": "Valhalla",
                    "origin_note": "City research-centre coordinates; not hotel locations.",
                    "distance_km": driving_route["distance_km"],
                    "duration_minutes": driving_route["duration_minutes"],
                    "live_traffic": False
                }
            else:
                comparison["driving"] = {
                    "status": "unavailable",
                    "reason": "Valhalla returned no route."
                }
        except Exception as error:
            comparison["driving"] = {
                "status": "unavailable",
                "reason": f"{type(error).__name__}: {error}"
            }

        # This timetable adapter is specifically for Switzerland. Do not
        # send unrelated countries to a country-specific transport provider.
        from_country = str(from_destination.get("country_code") or "").upper()
        to_country = str(to_destination.get("country_code") or "").upper()
        if from_country != "CH" or to_country != "CH":
            comparison["public_transport"] = {
                "status": "provider_not_supported_for_region",
                "reason": (
                    "The current public-transport adapter uses Swiss timetable "
                    "data only. A country-specific provider is needed for this route."
                )
            }
        # Public transport uses the itinerary-derived transfer date, not
        # the overall trip start date. Flexible departures use a time window.
        if from_country != "CH" or to_country != "CH":
            comparison["public_transport"] = {
                "status": "provider_not_supported_for_region",
                "reason": (
                    "The current public-transport adapter uses Swiss timetable "
                    "data only. A country-specific provider is needed for this route."
                )
            }
        elif not trip_start_date:
            comparison["public_transport"] = {
                "status": "date_required",
                "reason": (
                    "An exact trip start date is required to derive the inter-city "
                    "transfer date from the itinerary."
                )
            }
        elif not transfer_date:
            comparison["public_transport"] = {
                "status": "transfer_date_unresolved",
                "reason": transfer_date_error
            }
        elif not departure_window:
            comparison["public_transport"] = {
                "status": "departure_time_required",
                "reason": (
                    "A departure time is required for a meaningful timetable comparison."
                )
            }
        else:
            try:
                response = httpx.get(
                    SWISS_TRANSPORT_API_URL,
                    params={
                        "from": f"{float(origin_lat)},{float(origin_lon)}",
                        "to": f"{float(destination_lat)},{float(destination_lon)}",
                        "date": transfer_date,
                        "time": departure_window["earliest_time"],
                        "isArrivalTime": 0,
                        "limit": 10,
                    },
                    headers=HEADERS,
                    timeout=30
                )
                response.raise_for_status()
                payload = response.json()
                raw_connections = payload.get("connections", [])

                options = [
                    _summarise_public_transport_connection(item)
                    for item in raw_connections
                    if isinstance(item, dict)
                ]
                options = [
                    item for item in options
                    if item.get("duration_minutes") is not None
                    and _time_is_within_window(
                        item.get("departure"),
                        transfer_date,
                        departure_window["earliest_time"],
                        departure_window["latest_time"]
                    )
                ]

                unique_options = {}
                for option in options:
                    key = (
                        option.get("departure"),
                        option.get("arrival"),
                        option.get("departure_station"),
                        option.get("arrival_station"),
                    )
                    unique_options[key] = option
                options = sorted(
                    unique_options.values(),
                    key=lambda item: item["duration_minutes"]
                )

                if options:
                    comparison["public_transport"] = {
                        "status": "calculated",
                        "provider": "Transport API",
                        "data_source": "Timetable data: opentransportdata.swiss",
                        "travel_date": transfer_date,
                        "transfer_day_number": transfer_day,
                        "requested_departure_time": departure_time,
                        "departure_window": departure_window,
                        "options": options,
                        "recommended_option": options[0],
                    }
                else:
                    comparison["public_transport"] = {
                        "status": "no_connections_in_requested_window",
                        "reason": (
                            "No public-transport connections were returned within "
                            "the requested departure window on the transfer date."
                        ),
                        "travel_date": transfer_date,
                        "departure_window": departure_window,
                    }
            except httpx.HTTPStatusError as error:
                # Keep the provider's response body: it often explains whether
                # a date is outside the timetable publication horizon or an
                # input parameter was rejected. Never label this as no service.
                provider_response = error.response
                response_body = (provider_response.text or "").strip()
                horizon_error = is_timetable_horizon_error(response_body)
                comparison["public_transport"] = {
                    "status": (
                        "outside_timetable_window" if horizon_error
                        else "provider_http_error"
                    ),
                    "http_status": provider_response.status_code,
                    "reason": (
                        "The requested travel date is outside the transport provider's "
                        "currently loaded timetable window. This does not mean that "
                        "public transport is unavailable; retry when the date enters "
                        "the published timetable horizon."
                        if horizon_error else
                        f"Transport provider returned HTTP {provider_response.status_code}. "
                        f"Response: {response_body[:1000] or 'No response body supplied.'}"
                    ),
                    "provider_response_excerpt": response_body[:1000],
                    "travel_date": transfer_date,
                    "departure_window": departure_window,
                }
            except Exception as error:
                comparison["public_transport"] = {
                    "status": "unavailable",
                    "reason": f"{type(error).__name__}: {error}",
                    "travel_date": transfer_date,
                    "departure_window": departure_window,
                }

        driving_minutes = (
            comparison["driving"].get("duration_minutes")
            if comparison["driving"].get("status") == "calculated"
            else None
        )
        transit_minutes = (
            comparison["public_transport"].get("recommended_option", {}).get("duration_minutes")
            if comparison["public_transport"].get("status") == "calculated"
            else None
        )

        if driving_minutes is not None and transit_minutes is not None:
            if driving_minutes < transit_minutes:
                comparison["recommendation"] = {
                    "mode": "driving",
                    "reason": "The calculated driving estimate is shorter for this query."
                }
            elif transit_minutes < driving_minutes:
                comparison["recommendation"] = {
                    "mode": "public_transport",
                    "reason": "The best returned public-transport connection is faster for this query."
                }
            else:
                comparison["recommendation"] = {
                    "mode": "tie",
                    "reason": "Both options have the same estimated journey duration."
                }
        else:
            comparison["recommendation"] = {
                "mode": None,
                "reason": (
                    "A like-for-like recommendation is not available until both "
                    "driving and dated public-transport results are available."
                )
            }

        comparisons.append(comparison)

        print(f"\n{from_name} -> {to_name}")
        if comparison["driving"].get("status") == "calculated":
            print(
                "  Driving:",
                comparison["driving"]["distance_km"], "km,",
                comparison["driving"]["duration_minutes"], "minutes (Valhalla estimate)"
            )
        else:
            print("  Driving unavailable:", comparison["driving"].get("reason"))

        transit = comparison["public_transport"]
        if transit.get("status") == "calculated":
            best = transit["recommended_option"]
            print(
                "  Public transport:",
                best["duration_minutes"], "minutes;",
                best["transfers"], "transfer(s);",
                "departure", best.get("departure"),
                "arrival", best.get("arrival")
            )
        else:
            print(
                "  Public transport:",
                transit.get("status"),
                "-",
                transit.get("reason")
            )

        if comparison["recommendation"].get("mode"):
            print(
                "  Faster option:",
                comparison["recommendation"]["mode"]
            )

        time.sleep(1)

    plan_result["intercity_comparison"] = comparisons

    # Remove the stale warning added before the comparison was performed.
    warnings = plan_result.setdefault("planning_warnings", [])
    warnings[:] = [
        warning for warning in warnings
        if not (
            isinstance(warning, str)
            and warning.startswith(
                "Inter-city transfer route(s) have not yet been calculated:"
            )
        )
    ]

    routing_summary["intercity_transfers_not_calculated"] = []
    routing_summary["intercity_transfers_compared"] = len(comparisons)
    routing_summary["intercity_comparison_status"] = (
        "completed" if all(
            item["driving"].get("status") == "calculated"
            and item["public_transport"].get("status") == "calculated"
            for item in comparisons
        ) else "completed_with_missing_data"
    )
    plan_result["routing_summary"] = routing_summary

    for item in comparisons:
        transit_status = item.get("public_transport", {}).get("status")
        if transit_status == "date_required":
            warnings.append(
                f"{item.get('from')} to {item.get('to')}: an exact trip start date "
                "is needed to calculate the transfer date."
            )
        elif transit_status == "transfer_date_unresolved":
            warnings.append(
                f"{item.get('from')} to {item.get('to')}: "
                + item.get("public_transport", {}).get(
                    "reason", "Transfer date unresolved."
                )
            )
        elif transit_status == "departure_time_required":
            warnings.append(
                f"{item.get('from')} to {item.get('to')}: an explicit departure time "
                "is required for the timetable comparison."
            )
        elif transit_status == "no_connections_in_requested_window":
            warnings.append(
                f"{item.get('from')} to {item.get('to')}: no timetable connections "
                "were returned in the requested departure window."
            )

    print("\nInter-city transfers compared:", len(comparisons))
    return plan_result

