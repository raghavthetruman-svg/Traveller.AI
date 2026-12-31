
"""
Traveller.AI - Travel Request Intelligence Agent V1.1

Purpose:
1. Understand a complete travel request using Sarvam AI.
2. Extract geographical destinations.
3. Extract trip duration, dates, budget and traveller details.
4. Extract explicitly stated travel preferences.
5. Validate countries and cities using the existing Supabase resolver.

The original destination_agent.py and destination_agent_v2.py
remain untouched.
"""

import json
from datetime import date
import os
import re
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from sarvamai import SarvamAI


# ---------------------------------------------------------
# 1. PROJECT CONFIGURATION
# ---------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

load_dotenv(PROJECT_ROOT / ".env")

from agents.destination_agent_v2 import (
    validate_extraction,
    resolve_country_candidates,
    resolve_city_candidates,
    identify_unsupported_entities,
    determine_overall_status,
    parse_llm_json,
    make_json_safe,
)

SARVAM_API_KEY = os.getenv("SARVAM_API_KEY")
SARVAM_MODEL = os.getenv("SARVAM_MODEL", "sarvam-105b")


# ---------------------------------------------------------
# 2. INITIALISE SARVAM
# ---------------------------------------------------------

def get_sarvam_client():

    if not SARVAM_API_KEY:
        raise ValueError(
            "SARVAM_API_KEY was not found in the .env file."
        )

    return SarvamAI(
        api_subscription_key=SARVAM_API_KEY
    )


# ---------------------------------------------------------
# 3. EXTRACT THE COMPLETE TRAVEL REQUEST
# ---------------------------------------------------------

def extract_travel_request(user_request):
    """
    Use Sarvam to extract destinations and travel requirements
    in one API request.

    The model extracts information only.
    Supabase independently verifies geographical entities.
    """

    client = get_sarvam_client()

    system_prompt = """
You are the Travel Request Intelligence component of Traveller.AI.

Your task is to understand the user's travel request and
extract the information explicitly provided.

Return ONLY one valid JSON object using this structure:

{
    "destinations": [
        {
            "name": "Switzerland",
            "entity_type": "country",
            "country_context": null
        },
        {
            "name": "Lucerne",
            "entity_type": "city",
            "country_context": "Switzerland"
        },
        {
            "name": "Interlaken",
            "entity_type": "city",
            "country_context": "Switzerland"
        }
    ],
    "trip_details": {
        "duration_days": 7,
        "travel_month": "September",
        "travel_year": null,
        "start_date": null,
        "end_date": null,
        "origin_city": null,
        "departure_time": null,
        "departure_time_flexibility_minutes": null,
        "return_departure_city": null,
        "return_departure_time": null,
        "return_departure_point": null,
        "return_departure_point_type": null,
        "return_departure_transfer_minutes": null,
        "budget": {
            "amount": 200000,
            "currency": "INR",
            "basis": "total"
        },
        "travellers": {
            "adults": 2,
            "children": null,
            "infants": null
        },
        "preferences": {
            "dietary": ["vegetarian"],
            "accommodation": null,
            "travel_style": null,
            "other": []
        }
    }
}

IMPORTANT RULES:

DESTINATIONS
1. Extract only destinations mentioned or clearly
   referred to by the user.
2. Identify countries and cities separately.
3. Associate a city with a country only when the
   context supports that association.
4. Do not invent nearby destinations.
5. Allowed entity types:
   country, city, region, attraction, other.
6. Preserve the original destination spelling.

DURATION AND DATES
7. Extract trip duration as an integer number of days.
8. Extract the travel month if mentioned.
9. Extract the year only if explicitly stated or
   unambiguously included in a date.
10. Exact start and end dates must use YYYY-MM-DD.
11. Do not invent a year when the user only says
    a month, such as September.
12. Do not calculate missing dates.

BUDGET
13. Convert clearly stated amounts into numeric values.
14. Examples:
    "2 lakh" = 200000
    "1.5 lakh" = 150000
    "₹3 lakh" = 300000
15. Use ISO currency codes:
    INR, USD, EUR, GBP, CHF, etc.
16. The budget basis must be:
    total, per_person, or null.
17. Do not assume whether a budget includes flights,
    hotels or other expenses unless stated.
18. If no budget is mentioned, amount and currency
    must both be null.

TRAVELLERS
19. Extract adults, children and infants separately.
20. Use null for any category not specified.
21. Do not assume missing traveller categories are zero.

PREFERENCES
22. Extract dietary preferences only when stated.
23. Examples include vegetarian, vegan, halal,
    gluten-free and other explicitly stated diets.
24. Extract accommodation and travel style only
    when the user mentions them.
25. Do not infer preferences from the user's identity
    or previous conversations.
26. If a preference is not provided, use null.
27. The "other" field must be a list.

DEPARTURE PREFERENCE
28. Extract a requested inter-city departure time only when explicitly stated, using 24-hour HH:MM format.
29. Extract departure_time_flexibility_minutes as an integer from 0 to 180 when explicitly stated; otherwise use null.
30. Do not confuse an inter-city transfer time with the international arrival or departure flight time.
31. Extract return_departure_city, return_departure_time, return_departure_point and return_departure_point_type only when explicitly stated.
32. Extract return_departure_transfer_minutes only when the traveller explicitly provides an estimated transfer duration from their final accommodation/area to the departure point.
33. These return-trip fields are separate from the inter-city departure_time field.

GENERAL
31. Use null for missing individual values.
32. Do not invent any information.
33. Return valid JSON only.
34. Do not include Markdown code fences or explanations.
"""

    messages = [
        {
            "role": "system",
            "content": system_prompt
        },
        {
            "role": "user",
            "content": user_request
        }
    ]

    # Sarvam can occasionally return a successful HTTP/API response with an
    # empty message body. Treat that as a transient completion failure and
    # retry a small, bounded number of times. Never manufacture an extraction.
    max_attempts = 3
    retry_delays_seconds = (1, 2)
    last_response = None
    last_finish_reason = None
    last_response_id = None

    for attempt in range(1, max_attempts + 1):
        response = client.chat.completions_v2(
            model=SARVAM_MODEL,
            messages=messages,
            temperature=0.1,
            # Sarvam counts reasoning tokens against max_tokens. The previous
            # 1,800-token ceiling was exhausted before visible JSON was emitted.
            # 4,096 is the documented Starter-tier ceiling for sarvam-105b.
            max_tokens=4096,
            # For sarvam-105b, None disables its default reasoning pass so the
            # completion budget is available for the short extraction JSON.
            reasoning_effort=None,
            # Ask the API for valid JSON instead of relying on prompt wording.
            response_format={"type": "json_object"}
        )
        last_response = response

        choices = getattr(response, "choices", None) or []
        raw_response = None

        if choices:
            choice = choices[0]
            last_finish_reason = getattr(choice, "finish_reason", None)
            message = getattr(choice, "message", None)
            content = getattr(message, "content", None) if message is not None else None

            # Most Sarvam SDK responses expose content as a string. Accommodate
            # text-block responses as well, without accepting non-text payloads.
            if isinstance(content, str):
                raw_response = content.strip()
            elif isinstance(content, list):
                text_parts = []
                for part in content:
                    if isinstance(part, str):
                        text_parts.append(part)
                    elif isinstance(part, dict) and isinstance(part.get("text"), str):
                        text_parts.append(part["text"])
                    else:
                        part_text = getattr(part, "text", None)
                        if isinstance(part_text, str):
                            text_parts.append(part_text)
                raw_response = "".join(text_parts).strip()

        last_response_id = getattr(response, "id", None)

        if raw_response:
            return parse_llm_json(raw_response)

        # A length finish is not a transient empty response. Repeating the same
        # request cannot solve token-budget exhaustion and only wastes calls.
        if last_finish_reason == "length":
            usage = getattr(response, "usage", None)
            completion_tokens = getattr(usage, "completion_tokens", None) if usage else None
            reasoning_content = getattr(message, "reasoning_content", None) if message is not None else None
            reasoning_chars = len(reasoning_content) if isinstance(reasoning_content, str) else None
            raise ValueError(
                "Sarvam exhausted the completion token budget before returning "
                "visible travel-extraction JSON. This is a token-budget/model "
                "configuration issue, not a transient empty response. "
                f"model={SARVAM_MODEL!r}; max_tokens=4096; "
                f"completion_tokens={completion_tokens!r}; "
                f"reasoning_content_chars={reasoning_chars!r}; "
                f"response_id={last_response_id!r}."
            )

        if attempt < max_attempts:
            delay = retry_delays_seconds[attempt - 1]
            print(
                f"Sarvam returned an empty extraction response "
                f"(attempt {attempt}/{max_attempts}); retrying in {delay}s."
            )
            time.sleep(delay)

    raise ValueError(
        "Sarvam returned an empty travel extraction response after "
        f"{max_attempts} attempts. No trip details were inferred. "
        f"Last finish_reason={last_finish_reason!r}; "
        f"response_id={last_response_id!r}. "
        "Please retry the request later; if it repeats, inspect the Sarvam "
        "model/API response and account usage."
    )


def merge_selected_destination(extraction, selected_destination):
    """Merge an authoritative autocomplete selection without dropping other places.

    Kept as a backward-compatible public helper for existing UI code and
    regression tests. The selected record is placed first and replaces an
    extracted candidate with the same case-insensitive name and entity type.
    Other extracted destinations remain in their original order.
    """
    if not isinstance(selected_destination, dict):
        raise ValueError("Selected destination must be a dictionary.")

    selected_name = str(
        selected_destination.get("name")
        or selected_destination.get("country_name")
        or ""
    ).strip()
    selected_type = selected_destination.get("entity_type")

    if not selected_name or selected_type not in {"city", "region", "country"}:
        raise ValueError(
            "The selected destination record is incomplete or has an "
            "unsupported geographic type. Please select a destination again."
        )

    country_context = None
    if selected_type in {"city", "region"}:
        context = selected_destination.get("country_name")
        if isinstance(context, str) and context.strip():
            country_context = context.strip()

    selected = {
        "name": selected_name,
        "entity_type": selected_type,
        "country_context": country_context,
    }

    result = dict(extraction) if isinstance(extraction, dict) else {}
    existing = result.get("destinations", [])
    if not isinstance(existing, list):
        existing = []

    # The selected autocomplete record is authoritative for its exact entity.
    retained = []
    for candidate in existing:
        if not isinstance(candidate, dict):
            retained.append(candidate)
            continue
        candidate_name = candidate.get("name")
        candidate_type = candidate.get("entity_type")
        if (
            isinstance(candidate_name, str)
            and candidate_type == selected_type
            and candidate_name.strip().casefold() == selected_name.casefold()
        ):
            continue
        retained.append(candidate)

    result["destinations"] = [selected] + retained
    return result


def should_run_destination_completeness_pass(user_request, extraction):
    """
    Detect requests where a second, destination-only extraction is warranted.

    This is only a trigger, not a destination parser: no place names are
    inferred from punctuation or keywords. The focused LLM pass still returns
    candidate names, and the geographic resolver remains the authority.
    """
    text = str(user_request or "")
    destinations = extraction.get("destinations", []) if isinstance(extraction, dict) else []
    if not isinstance(destinations, list):
        destinations = []

    has_coordination = bool(
        re.search(r"\b(?:and|between)\b|&|,", text, flags=re.IGNORECASE)
    )
    return has_coordination


def merge_destination_candidates(primary, secondary):
    """Merge two model candidate lists without dropping or duplicating places."""
    merged = []
    positions = {}

    for candidate in list(primary or []) + list(secondary or []):
        if not isinstance(candidate, dict):
            continue
        name = candidate.get("name")
        entity_type = candidate.get("entity_type")
        if not isinstance(name, str) or not name.strip():
            continue
        if entity_type not in {"country", "city", "region", "attraction", "other"}:
            continue

        clean = {
            "name": name.strip(),
            "entity_type": entity_type,
            "country_context": (
                candidate.get("country_context").strip()
                if isinstance(candidate.get("country_context"), str)
                and candidate.get("country_context").strip()
                else None
            ),
        }
        key = (clean["name"].casefold(), entity_type)
        if key not in positions:
            positions[key] = len(merged)
            merged.append(clean)
        else:
            index = positions[key]
            # Preserve an existing context unless the second pass supplies one.
            if not merged[index].get("country_context") and clean.get("country_context"):
                merged[index]["country_context"] = clean["country_context"]

    return merged


def extract_destination_candidates_only(user_request):
    """
    Focused second pass to reduce omissions in multi-destination requests.
    It extracts candidates only; it does not validate or approve any place.
    """
    client = get_sarvam_client()
    messages = [
        {
            "role": "system",
            "content": (
                "Extract every geographical destination explicitly named in the user request. "
                "Pay particular attention to lists and coordinated phrases such as 'A and B', "
                "'between A and B', and comma-separated place names. Do not omit any named "
                "place. Do not invent nearby places. Preserve spelling. Return only JSON in "
                "this schema: {\"destinations\":[{\"name\":\"place\", "
                "\"entity_type\":\"city|country|region|attraction|other\", "
                "\"country_context\":\"country or null\"}]} ."
            ),
        },
        {"role": "user", "content": user_request},
    ]

    response = client.chat.completions_v2(
        model=SARVAM_MODEL,
        messages=messages,
        temperature=0.0,
        max_tokens=1200,
        reasoning_effort=None,
        response_format={"type": "json_object"},
    )

    choices = getattr(response, "choices", None) or []
    if not choices:
        raise ValueError("Destination completeness check returned no model choices.")
    message = getattr(choices[0], "message", None)
    content = getattr(message, "content", None) if message is not None else None
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
            elif isinstance(getattr(part, "text", None), str):
                parts.append(part.text)
        content = "".join(parts)
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Destination completeness check returned an empty response.")

    parsed = parse_llm_json(content.strip())
    destinations = parsed.get("destinations") if isinstance(parsed, dict) else None
    if not isinstance(destinations, list):
        raise ValueError("Destination completeness check did not return a destinations list.")
    return destinations


# ---------------------------------------------------------
# 4. VALIDATE AND NORMALISE TRIP DETAILS
# ---------------------------------------------------------

def normalise_trip_details(extraction, trip_details_override=None):
    """
    Validate trip details.

    Explicit application-supplied form values take precedence over model
    extraction. Missing values remain None; this function never invents them.
    """

    details = trip_details_override
    if not isinstance(details, dict):
        details = extraction.get("trip_details")

    if not isinstance(details, dict):
        raise ValueError(
            "Trip details were not supplied by the application and Sarvam "
            "did not return a valid trip_details object."
        )

    duration = details.get("duration_days")

    if (
        isinstance(duration, bool)
        or not isinstance(duration, int)
        or duration <= 0
    ):
        duration = None

    travel_month = details.get("travel_month")

    if not isinstance(travel_month, str):
        travel_month = None

    travel_year = details.get("travel_year")

    if (
        isinstance(travel_year, bool)
        or not isinstance(travel_year, int)
        or not 1900 <= travel_year <= 2200
    ):
        travel_year = None

    start_date = details.get("start_date")
    end_date = details.get("end_date")

    date_pattern = re.compile(r"^\d{4}-\d{2}-\d{2}$")

    date_validation_warnings = []
    if not isinstance(start_date, str) or not date_pattern.match(start_date):
        if start_date is not None:
            date_validation_warnings.append("The start date is not in YYYY-MM-DD format.")
        start_date = None
    else:
        try:
            date.fromisoformat(start_date)
        except ValueError:
            date_validation_warnings.append("The start date is not a valid calendar date.")
            start_date = None

    if not isinstance(end_date, str) or not date_pattern.match(end_date):
        if end_date is not None:
            date_validation_warnings.append("The end date is not in YYYY-MM-DD format.")
        end_date = None
    else:
        try:
            date.fromisoformat(end_date)
        except ValueError:
            date_validation_warnings.append("The end date is not a valid calendar date.")
            end_date = None

    origin_city = details.get("origin_city")

    if not isinstance(origin_city, str):
        origin_city = None

    # Preserve and validate the requested inter-city departure preference.
    # Explicit form values take precedence because `details` is the override
    # whenever the application supplies one.
    departure_time = details.get("departure_time")
    departure_time_flexibility_minutes = details.get(
        "departure_time_flexibility_minutes"
    )
    departure_validation_warnings = []

    if departure_time is not None:
        if not isinstance(departure_time, str) or not re.fullmatch(
            r"(?:[01]\d|2[0-3]):[0-5]\d", departure_time.strip()
        ):
            departure_validation_warnings.append(
                "The inter-city departure time must use 24-hour HH:MM format."
            )
            departure_time = None
        else:
            departure_time = departure_time.strip()

    if departure_time_flexibility_minutes is not None:
        if (
            isinstance(departure_time_flexibility_minutes, bool)
            or not isinstance(departure_time_flexibility_minutes, int)
            or not 0 <= departure_time_flexibility_minutes <= 180
        ):
            departure_validation_warnings.append(
                "Departure-time flexibility must be a whole number from 0 to 180 minutes."
            )
            departure_time_flexibility_minutes = None

    # A flexibility window without a requested departure time has no meaning.
    if departure_time is None:
        departure_time_flexibility_minutes = None

    # Optional final-day return details have their own warnings. Missing or
    # malformed optional details must not block the main trip-planning workflow.
    final_day_validation_warnings = []
    return_departure_city = details.get("return_departure_city")
    return_departure_city = return_departure_city.strip() if isinstance(return_departure_city, str) and return_departure_city.strip() else None

    return_departure_time = details.get("return_departure_time")
    if return_departure_time is not None:
        if not isinstance(return_departure_time, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", return_departure_time.strip()):
            final_day_validation_warnings.append("The final return departure time must use 24-hour HH:MM format.")
            return_departure_time = None
        else:
            return_departure_time = return_departure_time.strip()

    return_departure_point = details.get("return_departure_point")
    return_departure_point = return_departure_point.strip() if isinstance(return_departure_point, str) and return_departure_point.strip() else None

    return_departure_point_type = details.get("return_departure_point_type")
    if return_departure_point_type not in {"airport", "station"}:
        return_departure_point_type = None

    return_departure_transfer_minutes = details.get("return_departure_transfer_minutes")
    if return_departure_transfer_minutes is not None and (
        isinstance(return_departure_transfer_minutes, bool)
        or not isinstance(return_departure_transfer_minutes, int)
        or not 0 <= return_departure_transfer_minutes <= 360
    ):
        final_day_validation_warnings.append("The estimated final transfer duration must be a whole number from 0 to 360 minutes.")
        return_departure_transfer_minutes = None

    # Do not permit a partial set of details to be mistaken for a usable departure plan.
    if not return_departure_time:
        return_departure_city = None
        return_departure_point = None
        return_departure_point_type = None
        return_departure_transfer_minutes = None
    elif not (return_departure_city and return_departure_point and return_departure_point_type and return_departure_transfer_minutes is not None):
        final_day_validation_warnings.append("Final-day shopping will be skipped unless the return departure city, time, airport/station, point type and estimated transfer duration are all supplied.")

    # Budget validation
    budget = details.get("budget")

    if not isinstance(budget, dict):
        budget = {}

    amount = budget.get("amount")

    if (
        isinstance(amount, bool)
        or not isinstance(amount, (int, float))
        or amount <= 0
    ):
        amount = None

    currency = budget.get("currency")

    if not isinstance(currency, str):
        currency = None
    elif not re.fullmatch(r"[A-Za-z]{3}", currency):
        currency = None
    else:
        currency = currency.upper()

    basis = budget.get("basis")

    if basis not in {"total", "per_person"}:
        basis = None

    if amount is None:
        currency = None
        basis = None

    # Traveller validation
    travellers = details.get("travellers")

    if not isinstance(travellers, dict):
        travellers = {}

    def valid_count(value):
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or value < 0
        ):
            return None

        return value

    adults = valid_count(travellers.get("adults"))
    children = valid_count(travellers.get("children"))
    infants = valid_count(travellers.get("infants"))

    # Preference validation
    preferences = details.get("preferences")

    if not isinstance(preferences, dict):
        preferences = {}

    dietary = preferences.get("dietary")

    if dietary is not None:

        if not isinstance(dietary, list):
            dietary = None
        else:
            dietary = [
                item.strip()
                for item in dietary
                if isinstance(item, str) and item.strip()
            ]

    accommodation = preferences.get("accommodation")
    travel_style = preferences.get("travel_style")
    other = preferences.get("other")

    if not isinstance(accommodation, str):
        accommodation = None

    if not isinstance(travel_style, str):
        travel_style = None

    if not isinstance(other, list):
        other = []

    other = [
        item.strip()
        for item in other
        if isinstance(item, str) and item.strip()
    ]

    return {
        "duration_days": duration,
        "travel_month": travel_month,
        "travel_year": travel_year,
        "start_date": start_date,
        "end_date": end_date,
        "date_validation_warnings": date_validation_warnings,
        "origin_city": origin_city,
        "departure_time": departure_time,
        "departure_time_flexibility_minutes": departure_time_flexibility_minutes,
        "return_departure_city": return_departure_city,
        "return_departure_time": return_departure_time,
        "return_departure_point": return_departure_point,
        "return_departure_point_type": return_departure_point_type,
        "return_departure_transfer_minutes": return_departure_transfer_minutes,
        "final_day_validation_warnings": final_day_validation_warnings,
        "departure_validation_warnings": departure_validation_warnings,
        "budget": {
            "amount": amount,
            "currency": currency,
            "basis": basis
        },
        "travellers": {
            "adults": adults,
            "children": children,
            "infants": infants
        },
        "preferences": {
            "dietary": dietary,
            "accommodation": accommodation,
            "travel_style": travel_style,
            "other": other
        }
    }


# ---------------------------------------------------------
# 5. REQUEST COMPLETENESS / DATE CONSISTENCY
# ---------------------------------------------------------

def assess_request_completeness(trip_details):
    """Block planning when explicit dates contradict an explicit duration."""
    questions = list(trip_details.get("date_validation_warnings", []) or [])
    questions.extend(trip_details.get("departure_validation_warnings", []) or [])
    start_raw = trip_details.get("start_date")
    end_raw = trip_details.get("end_date")
    duration = trip_details.get("duration_days")

    if start_raw and end_raw:
        try:
            start = date.fromisoformat(str(start_raw))
            end = date.fromisoformat(str(end_raw))
            if end < start:
                questions.append("The end date is earlier than the start date. Please confirm the dates.")
            elif isinstance(duration, int) and not isinstance(duration, bool):
                calendar_days = (end - start).days + 1
                nights = (end - start).days
                if duration != calendar_days:
                    questions.append(
                        f"You specified {duration} days, but {start.isoformat()} through "
                        f"{end.isoformat()} covers {calendar_days} calendar dates ({nights} nights). "
                        "Should the trip be counted as 7 days including both dates, or 7 nights / 8 calendar dates?"
                    )
        except ValueError:
            questions.append("Please confirm the start and end dates; one or both are invalid.")

    return {
        "request_completeness": "needs_clarification" if questions else "complete",
        "clarifications_required": list(dict.fromkeys(questions)),
    }


# ---------------------------------------------------------
# 6. MAIN TRAVEL REQUEST AGENT
# ---------------------------------------------------------

def analyse_travel_request(
    user_request,
    trip_details_override=None,
    selected_destination=None,
):
    """
    Analyse a travel request while preserving authoritative application inputs.

    If the user selected a destination from the geographic autocomplete, use
    that database record directly and do not ask Sarvam to identify it again.
    For manually typed destinations, Sarvam may still extract the destination,
    but explicitly supplied form details take precedence over model output.
    """

    if not isinstance(user_request, str) or not user_request.strip():
        raise ValueError(
            "Please provide a valid travel request."
        )

    user_request = user_request.strip()

    # Step 1: Build destination extraction from the authoritative selection
    # when available. This avoids a needless Sarvam call for a verified choice.
    if isinstance(selected_destination, dict):
        selected_name = str(
            selected_destination.get("name")
            or selected_destination.get("country_name")
            or ""
        ).strip()
        selected_type = selected_destination.get("entity_type")

        if not selected_name or selected_type not in {"city", "region", "country"}:
            raise ValueError(
                "The selected destination record is incomplete or has an "
                "unsupported geographic type. Please select a destination again."
            )

        extraction = {
            "destinations": [{
                "name": selected_name,
                "entity_type": selected_type,
                "country_context": (
                    selected_destination.get("country_name")
                    if selected_type in {"city", "region"}
                    else None
                ),
            }],
            "trip_details": {},
        }
    else:
        # Sarvam extracts the complete request first. For coordinated or
        # comma-separated requests, run a small destination-only completeness
        # pass because the primary extraction has demonstrably omitted named
        # cities in real requests. Both passes are merged; neither is trusted
        # as geographical truth until the resolver verifies each candidate.
        extraction = extract_travel_request(user_request)
        if should_run_destination_completeness_pass(user_request, extraction):
            try:
                recovered_candidates = extract_destination_candidates_only(user_request)
            except Exception as error:
                raise ValueError(
                    "Traveller.AI could not complete its destination completeness check. "
                    "Planning has been stopped to avoid silently omitting a requested place. "
                    f"Details: {type(error).__name__}: {error}"
                ) from error
            extraction["destinations"] = merge_destination_candidates(
                extraction.get("destinations", []), recovered_candidates
            )
            extraction["destination_completeness_check"] = {
                "performed": True,
                "candidate_count_after_merge": len(extraction["destinations"]),
            }

    # Explicit form values are the source of truth. Do not make the LLM
    # re-extract dates, budget, traveller counts or preferences from prose.
    if isinstance(trip_details_override, dict):
        extraction["trip_details"] = trip_details_override

    # Step 2: Validate the destination extraction.
    candidates = validate_extraction(extraction)

    # Step 3: Validate trip details.
    trip_details = normalise_trip_details(
        extraction,
        trip_details_override=trip_details_override,
    )

    # Step 4: Resolve countries first.
    country_candidates = [
        item
        for item in candidates
        if item["entity_type"] == "country"
    ]

    resolved_countries = resolve_country_candidates(
        country_candidates
    )

    # Step 5: Resolve cities using verified country context.
    city_candidates = [
        item
        for item in candidates
        if item["entity_type"] == "city"
    ]

    resolved_cities = resolve_city_candidates(
        city_candidates,
        country_candidates,
        resolved_countries
    )

    # Step 6: Resolve administrative regions (states/provinces) against GeoNames admin1.
    from tools.destination_resolver import search_admin_regions
    region_candidates = [item for item in candidates if item["entity_type"] == "region"]
    resolved_regions = []
    for candidate in region_candidates:
        country_code = None
        context = candidate.get("country_context")
        if context:
            context_result = next((x for x in resolved_countries if x.get("requested_name", "").casefold()==context.casefold() and x.get("status")=="identified"), None)
            if context_result and len(context_result.get("matches", [])) == 1:
                country_code = context_result["matches"][0].get("country_code")
            else:
                from tools.destination_resolver import search_destinations
                country_lookup = search_destinations(context)
                cm = [m for m in country_lookup.get("matches",[]) if m.get("entity_type")=="country"]
                if country_lookup.get("status")=="identified" and len(cm)==1: country_code=cm[0].get("country_code")
        lookup = search_admin_regions(candidate["name"], country_code=country_code)
        resolved_regions.append({"requested_name":candidate["name"], "country_context":context, **lookup})

    # Keep unsupported for attractions/other only; regions are supported by the admin1 table.
    unsupported = [x for x in identify_unsupported_entities(candidates) if x.get("entity_type") != "region"]

    # Step 7: Determine geographical identification status.
    destination_status = determine_overall_status(
        resolved_countries,
        resolved_cities,
        unsupported
    )
    if resolved_regions:
        identified_regions = [r for r in resolved_regions if r.get("status") == "identified" and len(r.get("matches", [])) == 1]
        ambiguous_regions = [r for r in resolved_regions if r.get("status") == "ambiguous"]
        unresolved_regions = [r for r in resolved_regions if r.get("status") in {"not_recognised", "error"}]
        if identified_regions and not ambiguous_regions and not unresolved_regions and not unsupported:
            destination_status = "identified" if not (resolved_countries or resolved_cities) else destination_status
        elif ambiguous_regions or unresolved_regions:
            destination_status = "partially_identified" if (resolved_countries or resolved_cities or identified_regions) else ("ambiguous" if ambiguous_regions else "not_recognised")

    completeness = assess_request_completeness(trip_details)

    result = {
        "agent": "Traveller.AI Travel Request Intelligence Agent V1.1",
        "status": destination_status,
        "original_request": user_request,
        "extracted_destinations": candidates,
        "verified_countries": resolved_countries,
        "verified_cities": resolved_cities,
        "verified_regions": resolved_regions,
        "unsupported_destinations": unsupported,
        "trip_details": trip_details,
        **completeness,
        "summary": {
            "countries_found": len(resolved_countries),
            "cities_found": len(resolved_cities),
            "regions_found": len(resolved_regions),
            "unsupported_entities": len(unsupported),
            "duration_days": trip_details["duration_days"],
            "budget_provided": (
                trip_details["budget"]["amount"] is not None
            )
        }
    }

    return make_json_safe(result)


def recover_explicit_destination(request_result, expected_destination):
    """
    Recover an omitted LLM destination only from the exact destination entered
    in the UI and only when the geographic database returns one unique match.

    This is deliberately not a text/keyword guess. It checks countries, places,
    and administrative regions independently. Ambiguous results are not chosen.
    """
    expected = str(expected_destination or "").strip()
    if not expected:
        return request_result

    # Only recover a completely empty extraction. Never overwrite a non-empty
    # extraction, because that could conceal an unrelated or substituted place.
    if request_result.get("extracted_destinations"):
        return request_result

    from tools.destination_resolver import search_destinations, search_admin_regions

    place_result = search_destinations(destination=expected)
    place_matches = [
        item for item in (place_result.get("matches") or [])
        if isinstance(item, dict)
    ]

    country_matches = [
        item for item in place_matches
        if item.get("entity_type") == "country"
    ]
    city_matches = [
        item for item in place_matches
        if item.get("entity_type") not in {"country", "region"}
    ]

    region_result = search_admin_regions(expected)
    region_matches = [
        item for item in (region_result.get("matches") or [])
        if isinstance(item, dict)
    ]

    # Count distinct entity candidates across the three supported categories.
    choices = []
    if len(country_matches) == 1:
        choices.append(("country", country_matches[0]))
    elif len(country_matches) > 1:
        choices.append(("ambiguous_country", None))

    if len(city_matches) == 1:
        choices.append(("city", city_matches[0]))
    elif len(city_matches) > 1:
        choices.append(("ambiguous_city", None))

    if len(region_matches) == 1:
        choices.append(("region", region_matches[0]))
    elif len(region_matches) > 1:
        choices.append(("ambiguous_region", None))

    # A single, exact, database match is required. If more than one entity
    # interpretation exists, leave the request unresolved for user clarification.
    if len(choices) != 1 or choices[0][0].startswith("ambiguous_"):
        request_result["explicit_destination_recovery"] = {
            "status": "ambiguous" if choices else "not_recognised",
            "requested_name": expected,
            "message": (
                "The explicit destination could not be uniquely resolved in the "
                "geographic database. No destination was inferred."
            ),
        }
        return request_result

    entity_type, match = choices[0]
    candidate = {
        "name": expected,
        "entity_type": entity_type,
        "country_context": None,
    }

    request_result["extracted_destinations"] = [candidate]
    request_result["explicit_destination_recovery"] = {
        "status": "identified",
        "requested_name": expected,
        "entity_type": entity_type,
        "source": "exact_geographic_database_lookup",
    }

    request_result.setdefault("verified_countries", [])
    request_result.setdefault("verified_cities", [])
    request_result.setdefault("verified_regions", [])
    request_result.setdefault("unsupported_destinations", [])

    if entity_type == "country":
        resolved = resolve_country_candidates([candidate])
        request_result["verified_countries"].extend(resolved)
        request_result["status"] = (
            "identified" if len(resolved) == 1 and resolved[0].get("status") == "identified"
            else "not_recognised"
        )

    elif entity_type == "city":
        resolved = resolve_city_candidates([candidate], [], [])
        request_result["verified_cities"].extend(resolved)
        request_result["status"] = determine_overall_status([], resolved, [])

    elif entity_type == "region":
        request_result["verified_regions"].append({
            "requested_name": expected,
            "country_context": None,
            **region_result,
        })
        request_result["status"] = (
            "identified"
            if region_result.get("status") == "identified" and len(region_matches) == 1
            else "ambiguous" if region_result.get("status") == "ambiguous"
            else "not_recognised"
        )

    request_result.setdefault("summary", {})
    request_result["summary"].update({
        "countries_found": len(request_result.get("verified_countries", [])),
        "cities_found": len(request_result.get("verified_cities", [])),
        "regions_found": len(request_result.get("verified_regions", [])),
        "unsupported_entities": len(request_result.get("unsupported_destinations", [])),
    })
    return request_result



# ---------------------------------------------------------
# 6. TEST THE AGENT
# ---------------------------------------------------------

if __name__ == "__main__":

    test_request = (
        "I want to visit Lucerne and Interlaken in Switzerland "
        "for seven days in September, with a budget of "
        "2 lakh rupees for two adults. We prefer vegetarian food."
    )

    print("\n" + "=" * 70)
    print("TRAVELLER.AI - TRAVEL REQUEST INTELLIGENCE AGENT V1")
    print("=" * 70)

    print("\nTraveller request:")
    print(test_request)

    try:

        result = analyse_travel_request(test_request)

        print("\nAgent result:")

        print(
            json.dumps(
                result,
                indent=4,
                ensure_ascii=False
            )
        )

        print("\n" + "=" * 70)
        print("TRAVEL REQUEST ANALYSIS COMPLETED")
        print("=" * 70)

    except Exception as error:

        print("\nAGENT EXECUTION FAILED")
        print(f"Error type: {type(error).__name__}")
        print(f"Error details: {error}")

    print("\n" + "=" * 70)
    print("TEST EXECUTION COMPLETED")
    print("=" * 70)
