"""
Traveller.AI - Standalone Sarvam Planner Diagnostic

This test calls ONLY Sarvam's planner prompt.
It does NOT call the Travel Request Agent, Research Agent, Overpass,
Valhalla, Supabase, or any routing service.

Run from the project root:
    python tools/test_planner_api_diagnostics.py
"""

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from agents.budget_itinerary_agent_v1 import (
    SARVAM_MODEL,
    build_itinerary_prompt,
    calculate_budget_allocation,
    extract_trip_requirements,
    extract_verified_destinations,
    get_sarvam_client,
    prepare_research_places,
)


# Clearly labelled sample input based on the previous Lucerne test.
# It is synthetic test data; it does not trigger live place discovery/routing.
TRAVEL_REQUEST_RESULT = {
    "status": "identified",
    "original_request": (
        "Visit Lucerne and Interlaken in Switzerland for seven days "
        "in September, budget INR 200000 total for two adults, "
        "vegetarian food."
    ),
    "verified_countries": [
        {
            "status": "identified",
            "matches": [
                {"name": "Switzerland", "country_code": "CH"}
            ],
        }
    ],
    "verified_cities": [
        {
            "status": "identified",
            "matches": [
                {
                    "name": "Luzern",
                    "country_code": "CH",
                    "latitude": 47.05048,
                    "longitude": 8.30635,
                }
            ],
        },
        {
            "status": "identified",
            "matches": [
                {
                    "name": "Interlaken",
                    "country_code": "CH",
                    "latitude": None,
                    "longitude": None,
                }
            ],
        },
    ],
    "trip_details": {
        "duration_days": 7,
        "travel_month": "September",
        "travel_year": None,
        "start_date": None,
        "end_date": None,
        "origin_city": None,
        "budget": {
            "amount": 200000,
            "currency": "INR",
            "basis": "total",
        },
        "travellers": {
            "adults": 2,
            "children": None,
            "infants": None,
        },
        "preferences": {
            "dietary": ["vegetarian"],
            "accommodation": None,
            "travel_style": None,
            "other": [],
        },
    },
}

SAMPLE_RESEARCH_RESULT = {
    "live_traffic_data": False,
    "results": [
        {
            "name": "Reusswehr",
            "category": "attraction",
            "straight_line_distance_km": 0.3,
            "suggested_mode": "walking",
            "recommended_time_minutes": 6,
            "travel_time_band": "nearby",
            "accessibility": {"classification": "access_unverified"},
        },
        {
            "name": "Museggmauer",
            "category": "historic_site",
            "straight_line_distance_km": 0.6,
            "suggested_mode": "walking",
            "recommended_time_minutes": 10,
            "travel_time_band": "nearby",
            "accessibility": {"classification": "access_unverified"},
        },
        {
            "name": "Oberhaupt",
            "category": "natural_feature",
            "straight_line_distance_km": 12.0,
            "suggested_mode": "driving",
            "recommended_time_minutes": 53,
            "travel_time_band": "longer_journey",
            "accessibility": {
                "classification": "natural_access_unverified"
            },
        },
        {
            "name": "Esel",
            "category": "natural_feature",
            "straight_line_distance_km": 12.1,
            "suggested_mode": "driving",
            "recommended_time_minutes": 53,
            "travel_time_band": "longer_journey",
            "accessibility": {
                "classification": "natural_access_unverified"
            },
        },
        {
            "name": "Bürgenstock",
            "category": "natural_feature",
            "straight_line_distance_km": 15.0,
            "suggested_mode": "driving",
            "recommended_time_minutes": 34,
            "travel_time_band": "longer_journey",
            "accessibility": {
                "classification": "natural_access_unverified"
            },
        },
        {
            "name": "Tomlishorn",
            "category": "natural_feature",
            "straight_line_distance_km": 20.0,
            "suggested_mode": "driving",
            "recommended_time_minutes": 76,
            "travel_time_band": "longer_journey",
            "accessibility": {
                "classification": "natural_access_unverified"
            },
        },
        {
            "name": "Widderfeld",
            "category": "natural_feature",
            "straight_line_distance_km": 20.0,
            "suggested_mode": "driving",
            "recommended_time_minutes": 75,
            "travel_time_band": "longer_journey",
            "accessibility": {
                "classification": "natural_access_unverified"
            },
        },
        {
            "name": "Seilpark Rigi",
            "category": "outdoor_activity",
            "straight_line_distance_km": 14.0,
            "suggested_mode": "driving",
            "recommended_time_minutes": 32,
            "travel_time_band": "longer_journey",
            "accessibility": {"classification": "access_unverified"},
        },
    ],
}


def read_field(obj, field, default=None):
    """Read an SDK response field whether it is an object or dictionary."""
    if isinstance(obj, dict):
        return obj.get(field, default)
    return getattr(obj, field, default)


def main():
    print("=" * 72)
    print("TRAVELLER.AI - SARVAM PLANNER DIAGNOSTIC")
    print("=" * 72)
    print("Test type: planner prompt only (synthetic input)")
    print("Live Research Agent / routing calls: NONE")
    print("Model:", SARVAM_MODEL)

    destinations = extract_verified_destinations(TRAVEL_REQUEST_RESULT)
    trip_details = extract_trip_requirements(TRAVEL_REQUEST_RESULT)
    research_places = prepare_research_places(SAMPLE_RESEARCH_RESULT)
    budget_allocation = calculate_budget_allocation(trip_details)

    system_prompt, user_prompt = build_itinerary_prompt(
        TRAVEL_REQUEST_RESULT["original_request"],
        destinations,
        trip_details,
        research_places,
    )

    print("Trip duration:", trip_details["duration_days"], "days")
    print("Sample attractions:", len(research_places))
    print("Prompt characters:", len(system_prompt) + len(user_prompt))
    print("Budget allocation status:", budget_allocation.get("status"))
    print("\nSending one diagnostic request to Sarvam...")

    client = get_sarvam_client()

    response = client.chat.completions_v2(
        model=SARVAM_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.2,
        max_tokens=4000,
        reasoning_effort="none",
    )

    choices = read_field(response, "choices", []) or []
    usage = read_field(response, "usage", None)

    print("\n--- RESPONSE DIAGNOSTICS ---")
    print("Choices returned:", len(choices))

    if not choices:
        print("No choices were returned by the API.")
        print("Response object type:", type(response).__name__)
        print("Response keys:", list(response.keys()) if isinstance(response, dict) else "not a dict")
        return

    choice = choices[0]
    message = read_field(choice, "message", None)
    content = read_field(message, "content", None)
    reasoning_content = read_field(message, "reasoning_content", None)
    finish_reason = read_field(choice, "finish_reason", None)

    print("Finish reason:", finish_reason)
    print("Content is None:", content is None)
    print("Content type:", type(content).__name__)
    print("Content characters:", len(content) if isinstance(content, str) else 0)
    print("Reasoning content present:", bool(reasoning_content))
    print(
        "Reasoning content characters:",
        len(reasoning_content) if isinstance(reasoning_content, str) else 0,
    )

    if usage is not None:
        print("\nToken usage:")
        for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
            value = read_field(usage, field, None)
            if value is not None:
                print(f"  {field}: {value}")
    else:
        print("\nToken usage: not supplied")

    if isinstance(content, str) and content.strip():
        print("\n--- VISIBLE RESPONSE PREVIEW ---")
        print(content[:2500])
        print("\nDiagnostic result: Sarvam returned visible content.")
    else:
        print("\nDiagnostic result: Sarvam returned no visible content.")
        print("This metadata will help identify whether the response was")
        print("stopped by a token limit or another API/model condition.")

    print("\nNo API key or secret is displayed by this script.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("\nDIAGNOSTIC TEST FAILED")
        print("Error type:", type(exc).__name__)
        print("Error details:", str(exc))
        raise
