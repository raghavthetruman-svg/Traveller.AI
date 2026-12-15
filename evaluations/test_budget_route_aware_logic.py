"""
Traveller.AI - Three-Agent Multi-Destination Integration Test

Workflow:
1. Travel Request Agent verifies destinations.
2. Travel Research Agent researches each verified city independently.
3. Budget & Itinerary Planner creates a destination-aware itinerary.

This runner does not modify the agents. It expects the multi-city
Travel Research Agent version to be installed in agents/.
"""

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from agents.travel_request_agent_v1 import analyse_travel_request
from agents.travel_research_agent_v1 import (
    research_multiple_destinations,
    calculate_sequential_itinerary_routes,
    calculate_intercity_transfers,
)
from agents.budget_itinerary_agent_v1 import (
    create_travel_plan,
    display_travel_plan,
    validate_route_aware_itinerary,
)


def build_research_destinations(travel_request_result):
    """
    Build research inputs only from uniquely verified city records.
    Coordinates come from the Supabase resolver output inside each
    verified city's matches. This function never guesses coordinates.
    """

    verified_countries = travel_request_result.get("verified_countries", [])
    verified_cities = travel_request_result.get("verified_cities", [])

    country_names = {}
    for country in verified_countries:
        if country.get("status") != "identified":
            continue
        matches = country.get("matches", [])
        if len(matches) == 1:
            match = matches[0]
            code = match.get("country_code")
            if code:
                country_names[code] = match.get("country_name") or match.get("name")

    research_destinations = []
    skipped = []

    for city in verified_cities:
        requested_name = city.get("requested_name")

        if city.get("status") != "identified":
            skipped.append({
                "destination": requested_name,
                "reason": f"Geographical status is {city.get('status')!r}, not identified."
            })
            continue

        matches = city.get("matches", [])
        if len(matches) != 1:
            skipped.append({
                "destination": requested_name,
                "reason": f"Expected one verified city match; found {len(matches)}."
            })
            continue

        match = matches[0]
        latitude = match.get("latitude")
        longitude = match.get("longitude")
        country_code = match.get("country_code")

        if latitude is None or longitude is None:
            skipped.append({
                "destination": requested_name,
                "reason": "The verified database match did not contain coordinates."
            })
            continue

        research_destinations.append({
            "name": match.get("name") or requested_name,
            "country_name": country_names.get(country_code),
            "country_code": country_code,
            "latitude": latitude,
            "longitude": longitude,
        })

    if not research_destinations:
        raise RuntimeError(
            "No uniquely verified cities with coordinates were available "
            "for destination research. No coordinates have been guessed."
        )

    return research_destinations, skipped


def main():
    user_request = (
        "I want to visit Lucerne and Interlaken in Switzerland "
        "for seven days, from 10 September 2027 to 17 September 2027, "
        "with a total group budget of 2 lakh rupees for two adults, zero children and zero infants. We prefer vegetarian food. "
        "For the journey between Lucerne and Interlaken, we would prefer to "
        "depart around 8 AM, but can be flexible by one hour."
    )

    print("\n" + "=" * 72)
    print("TRAVELLER.AI - THREE-AGENT MULTI-DESTINATION INTEGRATION TEST V1.5")
    print("=" * 72)

    # AGENT 1: TRAVEL REQUEST INTELLIGENCE
    print("\n[1/3] Running Travel Request Agent...")
    travel_request_result = analyse_travel_request(user_request)

    print("\nTravel Request Agent status:",
          travel_request_result.get("status"))
    print("Verified countries:",
          len(travel_request_result.get("verified_countries", [])))
    print("Verified cities:",
          len(travel_request_result.get("verified_cities", [])))
    print("\nTrip requirements:")
    print(json.dumps(
        travel_request_result.get("trip_details", {}),
        indent=4,
        ensure_ascii=False
    ))

    if travel_request_result.get("request_completeness") == "needs_clarification":
        print("\nTRAVEL REQUEST NEEDS CLARIFICATION")
        for question in travel_request_result.get("clarifications_required", []):
            print("-", question)
        print("Please clarify the request before continuing to research or planning.")
        return

    if travel_request_result.get("status") not in {
        "identified", "partially_identified"
    }:
        raise RuntimeError(
            "Travel Request Agent could not identify the destinations. "
            "Stopping the integration test."
        )

    research_destinations, skipped_destinations = build_research_destinations(
        travel_request_result
    )

    print("\nVerified city coordinates passed to Research Agent:")
    print(json.dumps(research_destinations, indent=4, ensure_ascii=False))

    if skipped_destinations:
        print("\nDestinations skipped:")
        print(json.dumps(skipped_destinations, indent=4, ensure_ascii=False))

    # AGENT 2: MULTI-DESTINATION TRAVEL RESEARCH
    print("\n[2/3] Running Travel Research Agent...")
    research_result = research_multiple_destinations(
        destinations=research_destinations,
        search_radius_metres=25000,
        max_places_per_destination=8
    )

    print("\nResearch summary:")
    print("Destinations researched:",
          research_result.get("destinations_researched"))
    print("Places discovered:",
          research_result.get("places_discovered_total"))
    print("Places compared:",
          research_result.get("places_compared_total"))

    print("Research status:", research_result.get("research_status"))
    print("Destinations failed:",
          research_result.get("destinations_failed"))

    for item in research_result.get("destination_results", []):
        destination = item.get("destination", {})
        city_name = destination.get("name", "Unknown destination")
        city_research = item.get("research", {})
        print(
            f"- {city_name}: "
            f"{city_research.get('places_discovered', 0)} discovered, "
            f"{city_research.get('places_compared', 0)} compared"
        )

    # Do not call Sarvam or generate a misleading partial itinerary.
    if research_result.get("research_status") != "completed":
        print("\n" + "=" * 72)
        print("INCOMPLETE DESTINATION RESEARCH - PLANNING STOPPED")
        print("=" * 72)
        print(
            "The requested trip includes destinations that were not "
            "successfully researched."
        )
        print("Successful destinations:",
              research_result.get("destinations_researched", 0))
        print("Failed destinations:",
              research_result.get("destinations_failed", 0))

        for failure in research_result.get("failed_destinations", []):
            print(
                "-",
                failure.get("display_name", failure.get("name", "Unknown")),
                ":",
                failure.get("error_type"),
                failure.get("error")
            )

        print(
            "\nSuccessful research results have been retained. "
            "Retry only the failed destination(s) before planning."
        )
        return

    # AGENT 3: BUDGET & ITINERARY PLANNER
    print("\n[3/3] Running Budget & Itinerary Planner...")
    plan_result = create_travel_plan(
        travel_request_result=travel_request_result,
        research_result=research_result
    )

    # Calculate actual legs in the order selected by the Planner.
    # First stop starts from the destination's research-centre coordinate;
    # later stops start from the previous attraction coordinate.
    print("\n[POST-PLANNER] Calculating sequential routes...")
    plan_result = calculate_sequential_itinerary_routes(
        plan_result=plan_result,
        research_result=research_result
    )

    plan_result = calculate_intercity_transfers(
        plan_result=plan_result,
        research_result=research_result,
        travel_request_result=travel_request_result
    )

    # Route-aware validation runs only after sequential routes are attached.
    plan_result = validate_route_aware_itinerary(
        plan_result,
        max_daily_travel_minutes=180,
        max_daily_driving_minutes=150
    )

    print("\n" + "=" * 72)
    print("GENERATED TRAVEL PLAN")
    print("=" * 72)
    display_travel_plan(plan_result)

    print("\n" + "=" * 72)
    print("THREE-AGENT MULTI-DESTINATION INTEGRATION TEST COMPLETED")
    print("=" * 72)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("\nINTEGRATION TEST FAILED")
        print("Error type:", type(error).__name__)
        print("Error details:", error)
        raise
