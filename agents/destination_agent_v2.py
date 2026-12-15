"""
Traveller.AI - Destination Intelligence Agent V2.1

Uses Sarvam AI to extract destination candidates and the deterministic
Supabase destination resolver to verify them.

Important safeguards:
- Never invent a country code or country name.
- A city with an explicitly supplied but unverified country context is
  not silently searched globally and misidentified as another city.
- Country names are carried from verified country records into city
  matches and city-level summary records.
- Existing top-level result keys are retained; additional fields are
  additive for downstream compatibility.
"""

from __future__ import annotations

import json
import os
import re
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sarvamai import SarvamAI


# ---------------------------------------------------------
# 1. PROJECT CONFIGURATION
# ---------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
load_dotenv(PROJECT_ROOT / ".env")

from tools.destination_resolver import search_destinations  # noqa: E402

SARVAM_API_KEY = os.getenv("SARVAM_API_KEY")
SARVAM_MODEL = os.getenv("SARVAM_MODEL", "sarvam-105b")


# ---------------------------------------------------------
# 2. JSON SERIALIZATION HELPER
# ---------------------------------------------------------

def make_json_safe(value: Any):
    """Convert common database values into JSON-compatible values."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {key: make_json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [make_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [make_json_safe(item) for item in value]
    return value


# ---------------------------------------------------------
# 3. INITIALISE SARVAM CLIENT
# ---------------------------------------------------------

def get_sarvam_client():
    if not SARVAM_API_KEY:
        raise ValueError(
            "SARVAM_API_KEY was not found in the project .env file."
        )
    return SarvamAI(api_subscription_key=SARVAM_API_KEY)


# ---------------------------------------------------------
# 4. EXTRACT DESTINATIONS USING SARVAM
# ---------------------------------------------------------

def extract_destination_candidates(user_request: str) -> dict:
    """Ask Sarvam to extract only destinations explicitly in the request."""
    client = get_sarvam_client()
    system_prompt = """
You are the Destination Extraction component of Traveller.AI.

Identify geographical destinations explicitly mentioned or clearly
referred to in the user's travel request.

Return ONLY a valid JSON object in this format:
{
  "destinations": [
    {"name": "Switzerland", "entity_type": "country", "country_context": null},
    {"name": "Lucerne", "entity_type": "city", "country_context": "Switzerland"}
  ]
}

Rules:
1. Identify countries and cities.
2. Identify multiple destinations when mentioned.
3. Connect a city to its country when the user provides that context.
4. Do not invent destinations or add nearby destinations.
5. Preserve the original destination spelling.
6. Allowed entity types: country, city, region, attraction, other.
7. If the country is not specified, use null. Never guess a city country.
8. Return JSON only, without explanations.
9. Do not treat dates, duration, budget, or traveller counts as destinations.
10. If no destination is found, return an empty list.
11. If one country is clearly the shared context for multiple cities, include
    that country as a country candidate as well as each city. City-level
    country_context should still be populated when explicitly stated.
"""

    response = client.chat.completions_v2(
        model=SARVAM_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_request},
        ],
        temperature=0.1,
        max_tokens=1200,
        reasoning_effort=None,
    )
    raw_response = response.choices[0].message.content
    if not raw_response:
        raise ValueError("Sarvam returned an empty extraction response.")
    return parse_llm_json(raw_response)


# ---------------------------------------------------------
# 5. PARSE LLM JSON
# ---------------------------------------------------------

def parse_llm_json(raw_response: str) -> dict:
    cleaned = raw_response.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        for index, character in enumerate(cleaned):
            if character == "{":
                try:
                    result, _ = decoder.raw_decode(cleaned[index:])
                    return result
                except json.JSONDecodeError:
                    continue
        raise ValueError(
            f"Unable to parse Sarvam JSON response: {raw_response}"
        )


# ---------------------------------------------------------
# 6. VALIDATE EXTRACTION
# ---------------------------------------------------------

def validate_extraction(extraction: dict) -> list[dict]:
    if not isinstance(extraction, dict):
        raise ValueError("LLM extraction must be a JSON object.")

    destinations = extraction.get("destinations")
    if not isinstance(destinations, list):
        raise ValueError("LLM response must contain a destinations list.")

    allowed_types = {"country", "city", "region", "attraction", "other"}
    validated = []
    seen = set()

    for item in destinations:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        entity_type = item.get("entity_type")
        country_context = item.get("country_context")

        if not isinstance(name, str) or not name.strip():
            continue
        if entity_type not in allowed_types:
            continue

        name = name.strip()
        if country_context is not None:
            if not isinstance(country_context, str):
                country_context = None
            else:
                country_context = country_context.strip() or None

        unique_key = (
            name.casefold(),
            entity_type,
            (country_context or "").casefold(),
        )
        if unique_key in seen:
            continue
        seen.add(unique_key)
        validated.append({
            "name": name,
            "entity_type": entity_type,
            "country_context": country_context,
        })

    return validated


# ---------------------------------------------------------
# 7. COUNTRY RESULT HELPERS
# ---------------------------------------------------------

def _single_verified_country(result: dict) -> dict | None:
    """Return the sole verified country match, otherwise None."""
    if not isinstance(result, dict) or result.get("status") != "identified":
        return None
    matches = [
        match for match in result.get("matches", [])
        if isinstance(match, dict) and match.get("entity_type") == "country"
    ]
    if len(matches) != 1:
        return None
    match = matches[0]
    code = match.get("country_code")
    name = match.get("country_name")
    if not isinstance(code, str) or len(code.strip()) != 2:
        return None
    return {
        "country_code": code.strip().upper(),
        "country_name": name.strip() if isinstance(name, str) and name.strip() else None,
    }


def resolve_country_candidates(candidates: list[dict]) -> list[dict]:
    """Resolve explicit country candidates against the geographic database."""
    resolved_countries = []
    for candidate in candidates:
        if candidate.get("entity_type") != "country":
            continue
        result = search_destinations(destination=candidate["name"])
        verified = _single_verified_country(result)
        resolved_countries.append({
            "requested_name": candidate["name"],
            "status": result.get("status"),
            "country_code": verified.get("country_code") if verified else None,
            "country_name": verified.get("country_name") if verified else None,
            "matches": [
                match for match in result.get("matches", [])
                if match.get("entity_type") == "country"
            ],
            "message": result.get("message"),
        })
    return resolved_countries


def resolve_country_context(
    candidate: dict,
    country_candidates: list[dict],
    resolved_countries: list[dict],
    lookup_cache: dict | None = None,
) -> dict:
    """
    Resolve a city's country context to verified code AND country name.

    An explicit but unverified context is marked unverified. The caller must
    not then run an unrestricted global city lookup, as that could identify
    a same-named city in the wrong country.
    """
    if lookup_cache is None:
        lookup_cache = {}

    context_name = candidate.get("country_context")
    if context_name:
        cache_key = context_name.casefold()
        if cache_key in lookup_cache:
            cached = dict(lookup_cache[cache_key])
            cached["source"] = "explicit_country_context"
            return cached

        # Reuse an explicitly extracted country result when available.
        for index, country in enumerate(country_candidates):
            if country.get("name", "").casefold() == cache_key:
                if index < len(resolved_countries):
                    resolved = resolved_countries[index]
                    if (
                        resolved.get("status") == "identified"
                        and resolved.get("country_code")
                    ):
                        details = {
                            "verified": True,
                            "country_code": resolved.get("country_code"),
                            "country_name": resolved.get("country_name"),
                            "source": "explicit_country_candidate",
                            "reason": None,
                        }
                        lookup_cache[cache_key] = dict(details)
                        return details
                details = {
                    "verified": False,
                    "country_code": None,
                    "country_name": None,
                    "source": "explicit_country_candidate",
                    "reason": "The supplied country context could not be uniquely verified.",
                }
                lookup_cache[cache_key] = dict(details)
                return details

        # The country may be present only as city context. Verify it once.
        result = search_destinations(destination=context_name)
        verified = _single_verified_country(result)
        if verified:
            details = {
                "verified": True,
                **verified,
                "source": "verified_explicit_country_context",
                "reason": None,
            }
        else:
            details = {
                "verified": False,
                "country_code": None,
                "country_name": None,
                "source": "explicit_country_context",
                "reason": result.get("message") or "Country context was not uniquely verified.",
            }
        lookup_cache[cache_key] = dict(details)
        return details

    # No city-specific country context: use a country only if exactly one
    # explicit country candidate was uniquely verified.
    identified = [
        country for country in resolved_countries
        if country.get("status") == "identified" and country.get("country_code")
    ]
    if len(identified) == 1:
        country = identified[0]
        return {
            "verified": True,
            "country_code": country.get("country_code"),
            "country_name": country.get("country_name"),
            "source": "single_verified_country_candidate",
            "reason": None,
        }

    return {
        "verified": False,
        "country_code": None,
        "country_name": None,
        "source": "not_provided_or_not_unique",
        "reason": None,
    }


def find_country_context(candidate, country_candidates, resolved_countries):
    """Backward-compatible helper returning only a verified ISO-2 code."""
    details = resolve_country_context(
        candidate, country_candidates, resolved_countries
    )
    return details.get("country_code") if details.get("verified") else None


# ---------------------------------------------------------
# 8. RESOLVE CITIES
# ---------------------------------------------------------

def resolve_city_candidates(
    candidates: list[dict],
    country_candidates: list[dict],
    resolved_countries: list[dict],
) -> list[dict]:
    resolved_cities = []
    country_context_cache = {}

    for candidate in candidates:
        if candidate.get("entity_type") != "city":
            continue

        country_details = resolve_country_context(
            candidate,
            country_candidates,
            resolved_countries,
            lookup_cache=country_context_cache,
        )

        # Do not globally search a city when the user supplied a country
        # context that could not be verified. That can produce false matches.
        if candidate.get("country_context") and not country_details.get("verified"):
            resolved_cities.append({
                "requested_name": candidate["name"],
                "country_context": candidate.get("country_context"),
                "country_filter": None,
                "country_code": None,
                "country_name": None,
                "country_context_verified": False,
                "status": "unresolved_country_context",
                "matches": [],
                "message": country_details.get("reason") or (
                    "The supplied country context could not be verified. "
                    "The city was not searched globally to avoid a false match."
                ),
            })
            continue

        country_code = (
            country_details.get("country_code")
            if country_details.get("verified") else None
        )
        result = search_destinations(
            destination=candidate["name"],
            country_code=country_code,
        )
        city_matches = [
            dict(match) for match in result.get("matches", [])
            if match.get("entity_type") != "country"
        ]

        # Database join is authoritative. If the country row is unavailable,
        # use a separately verified context only when the codes agree.
        for match in city_matches:
            match_code = str(match.get("country_code") or "").upper()
            if (
                not match.get("country_name")
                and country_details.get("verified")
                and match_code == str(country_details.get("country_code") or "").upper()
            ):
                match["country_name"] = country_details.get("country_name")

        # Expose a top-level country only when all returned matches agree on
        # one country code, or a verified country filter was applied.
        match_codes = {
            str(match.get("country_code") or "").upper()
            for match in city_matches if match.get("country_code")
        }
        if country_code:
            resolved_code = country_code
            resolved_name = country_details.get("country_name")
        elif len(match_codes) == 1:
            resolved_code = next(iter(match_codes))
            names = {
                match.get("country_name") for match in city_matches
                if str(match.get("country_code") or "").upper() == resolved_code
                and match.get("country_name")
            }
            resolved_name = next(iter(names)) if len(names) == 1 else None
        else:
            resolved_code = None
            resolved_name = None

        resolved_cities.append({
            "requested_name": candidate["name"],
            "country_context": candidate.get("country_context"),
            "country_filter": country_code,
            "country_code": resolved_code,
            "country_name": resolved_name,
            "country_context_verified": bool(resolved_code),
            "status": result.get("status"),
            "matches": city_matches,
            "message": result.get("message"),
        })

    return resolved_cities


# ---------------------------------------------------------
# 9. IDENTIFY UNSUPPORTED ENTITY TYPES
# ---------------------------------------------------------

def identify_unsupported_entities(candidates: list[dict]) -> list[dict]:
    unsupported = []
    for candidate in candidates:
        if candidate["entity_type"] in {"region", "attraction", "other"}:
            unsupported.append({
                "name": candidate["name"],
                "entity_type": candidate["entity_type"],
                "status": "not_yet_supported",
                "message": (
                    "This destination type is not yet supported "
                    "by the current geographical database."
                ),
            })
    return unsupported


# ---------------------------------------------------------
# 10. DETERMINE OVERALL STATUS
# ---------------------------------------------------------

def determine_overall_status(countries, cities, unsupported):
    all_results = countries + cities
    identified_count = sum(1 for item in all_results if item.get("status") == "identified")
    ambiguous_count = sum(1 for item in all_results if item.get("status") == "ambiguous")
    unresolved_statuses = {
        "not_recognised", "error", "unresolved_country_context", "invalid_input"
    }
    unresolved_count = sum(
        1 for item in all_results if item.get("status") in unresolved_statuses
    )

    if not all_results and not unsupported:
        return "no_destinations_found"
    if identified_count == 0:
        if ambiguous_count:
            return "ambiguous"
        if unsupported:
            return "unsupported_destination_type"
        return "not_recognised"
    if ambiguous_count or unresolved_count or unsupported:
        return "partially_identified"
    return "identified"


def _verified_country_context_summary(countries, cities):
    """Return distinct verified countries represented in the request."""
    by_code = {}
    for country in countries:
        if country.get("status") == "identified":
            for match in country.get("matches", []):
                code = str(match.get("country_code") or "").upper()
                if code:
                    by_code[code] = {
                        "country_code": code,
                        "country_name": match.get("country_name"),
                    }
    for city in cities:
        code = str(city.get("country_code") or "").upper()
        if code:
            existing = by_code.setdefault(code, {
                "country_code": code,
                "country_name": city.get("country_name"),
            })
            if not existing.get("country_name") and city.get("country_name"):
                existing["country_name"] = city.get("country_name")
    return sorted(by_code.values(), key=lambda item: item["country_code"])


# ---------------------------------------------------------
# 11. MAIN DESTINATION INTELLIGENCE AGENT
# ---------------------------------------------------------

def identify_destinations(user_request: str) -> dict:
    if not isinstance(user_request, str) or not user_request.strip():
        raise ValueError("Please provide a valid travel request.")

    user_request = user_request.strip()
    extraction = extract_destination_candidates(user_request)
    candidates = validate_extraction(extraction)

    country_candidates = [
        item for item in candidates if item["entity_type"] == "country"
    ]
    resolved_countries = resolve_country_candidates(country_candidates)

    city_candidates = [
        item for item in candidates if item["entity_type"] == "city"
    ]
    resolved_cities = resolve_city_candidates(
        city_candidates, country_candidates, resolved_countries
    )
    unsupported = identify_unsupported_entities(candidates)
    overall_status = determine_overall_status(
        resolved_countries, resolved_cities, unsupported
    )

    verified_country_contexts = _verified_country_context_summary(
        resolved_countries, resolved_cities
    )
    verified_city_count = sum(
        1 for city in resolved_cities if city.get("status") == "identified"
    )

    result = {
        "agent": "Destination Intelligence Agent V2.1",
        "status": overall_status,
        "original_request": user_request,
        "llm_extraction": candidates,
        "countries": resolved_countries,
        "cities": resolved_cities,
        "verified_country_contexts": verified_country_contexts,
        "unsupported_destinations": unsupported,
        "summary": {
            # `countries_found` now means distinct verified countries
            # represented by explicit country destinations OR verified city
            # contexts. Explicitly extracted country count remains available.
            "countries_found": len(verified_country_contexts),
            "country_destinations_found": len(resolved_countries),
            "cities_found": len(resolved_cities),
            "verified_cities": verified_city_count,
            "unsupported_entities": len(unsupported),
        },
    }
    return make_json_safe(result)


# ---------------------------------------------------------
# 12. MANUAL TEST
# ---------------------------------------------------------

if __name__ == "__main__":
    test_request = (
        "I want to visit Lucerne and Interlaken in Switzerland "
        "for seven days."
    )
    print("\n" + "=" * 65)
    print("TRAVELLER.AI - DESTINATION INTELLIGENCE AGENT V2.1")
    print("=" * 65)
    print("\nTraveller request:\n", test_request)
    try:
        result = identify_destinations(test_request)
        print("\nAgent result:")
        print(json.dumps(result, indent=4, ensure_ascii=False))
        print("\nAGENT EXECUTION SUCCESSFUL")
    except Exception as error:
        print("\nAGENT EXECUTION FAILED")
        print(f"Error type: {type(error).__name__}")
        print(f"Error details: {error}")
    print("\nTEST EXECUTION COMPLETED")
