
"""
Traveller.AI - Three-Agent + Visitor Enrichment Integration Test V2.3

Workflow:
1. Travel Request Agent verifies destinations.
2. Travel Research Agent researches each verified city.
3. Failed destinations are retried once, independently.
4. Successful first-pass research is preserved in memory.
5. Budget & Itinerary Planner runs only after all destinations
   have been successfully researched.

This runner does not modify the existing agents.
"""

import argparse
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from agents.travel_request_agent_v1 import analyse_travel_request

from agents.travel_research_agent_v1 import (
    research_multiple_destinations,
    calculate_sequential_itinerary_routes,
    calculate_intercity_transfers,
)

from agents.visitor_access_enrichment_agent_v1 import enrich_research_result

from agents.budget_itinerary_agent_v1 import (
    create_travel_plan,
    display_travel_plan,
    validate_route_aware_itinerary,
    apply_pre_route_safety_adjustments,
)


# ---------------------------------------------------------
# 1. BUILD VERIFIED RESEARCH DESTINATIONS
# ---------------------------------------------------------

def build_research_destinations(travel_request_result):
    """
    Build research inputs only from uniquely verified city records.
    Coordinates must come from the geographical database.
    """

    verified_countries = travel_request_result.get(
        "verified_countries", []
    )

    verified_cities = travel_request_result.get(
        "verified_cities", []
    )

    country_names = {}

    for country in verified_countries:

        if country.get("status") != "identified":
            continue

        matches = country.get("matches", [])

        if len(matches) == 1:

            match = matches[0]
            code = match.get("country_code")

            if code:
                country_names[code] = (
                    match.get("country_name")
                    or match.get("name")
                )

    research_destinations = []
    skipped = []

    for city in verified_cities:

        requested_name = city.get("requested_name")

        if city.get("status") != "identified":

            skipped.append({
                "destination": requested_name,
                "reason": (
                    f"Geographical status is "
                    f"{city.get('status')!r}, not identified."
                )
            })

            continue

        matches = city.get("matches", [])

        if len(matches) != 1:

            skipped.append({
                "destination": requested_name,
                "reason": (
                    f"Expected one verified city match; "
                    f"found {len(matches)}."
                )
            })

            continue

        match = matches[0]

        latitude = match.get("latitude")
        longitude = match.get("longitude")
        country_code = match.get("country_code")

        if latitude is None or longitude is None:

            skipped.append({
                "destination": requested_name,
                "reason": (
                    "The verified database match did not "
                    "contain coordinates."
                )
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
            "No uniquely verified cities with coordinates "
            "were available for destination research. "
            "No coordinates have been guessed."
        )

    return research_destinations, skipped


# ---------------------------------------------------------
# 2. IDENTIFY FAILED DESTINATIONS FOR RETRY
# ---------------------------------------------------------

def find_failed_destination_inputs(
    failed_destinations,
    all_destinations
):
    """
    Match failed research records to their original verified
    destination inputs. Never guess coordinates.
    """

    retry_inputs = []

    for failure in failed_destinations:

        failed_name = (
            failure.get("name") or ""
        ).strip().casefold()

        failed_country = (
            failure.get("country_code") or ""
        ).strip().upper()

        for destination in all_destinations:

            destination_name = (
                destination.get("name") or ""
            ).strip().casefold()

            destination_country = (
                destination.get("country_code") or ""
            ).strip().upper()

            if (
                destination_name == failed_name
                and destination_country == failed_country
            ):

                retry_inputs.append(destination.copy())
                break

    return retry_inputs


# ---------------------------------------------------------
# 3. MERGE INITIAL AND RETRY RESEARCH
# ---------------------------------------------------------

def merge_research_results(
    initial_result,
    retry_result,
    requested_destination_count
):
    """
    Preserve successful first-pass research and add successful
    retry results without duplicating destinations.
    """

    merged_results = {}

    # Retain all successful first-pass results.
    for item in initial_result.get(
        "destination_results", []
    ):

        destination = item.get("destination", {})

        key = (
            str(destination.get("country_code") or "").upper(),
            str(destination.get("name") or "").casefold()
        )

        merged_results[key] = item

    # Add successful retry results.
    for item in retry_result.get(
        "destination_results", []
    ):

        destination = item.get("destination", {})

        key = (
            str(destination.get("country_code") or "").upper(),
            str(destination.get("name") or "").casefold()
        )

        merged_results[key] = item

    destination_results = list(merged_results.values())

    # Only failures remaining after the retry should be reported.
    failed_destinations = retry_result.get(
        "failed_destinations", []
    )

    # Recalculate aggregate statistics from merged results.
    total_discovered = 0
    total_compared = 0
    combined_places = []
    accessibility_summary = {}

    for item in destination_results:

        research = item.get("research", {})

        total_discovered += research.get(
            "places_discovered", 0
        )

        total_compared += research.get(
            "places_compared", 0
        )

        combined_places.extend(
            research.get("results", [])
        )

        for status, count in research.get(
            "accessibility_summary", {}
        ).items():

            accessibility_summary[status] = (
                accessibility_summary.get(status, 0)
                + count
            )

    successful_count = len(destination_results)
    failed_count = len(failed_destinations)

    if failed_count == 0 and successful_count == requested_destination_count:
        research_status = "completed"

    elif successful_count == 0:
        research_status = "failed"

    else:
        research_status = "partial"

    final_result = {
        "agent": "Travel Research Agent",
        "version": "1.9",
        "research_mode": "independent_destination_research_with_retry",
        "research_status": research_status,
        "destinations_requested": requested_destination_count,
        "destinations_researched": successful_count,
        "destinations_failed": failed_count,
        "failed_destinations": failed_destinations,
        "destination_results": destination_results,
        "places_discovered_total": total_discovered,
        "places_compared_total": total_compared,
        "accessibility_summary": accessibility_summary,
        "results": combined_places,
        "research_warnings": [
            (
                f"Research for {item.get('display_name', item.get('name'))} "
                f"failed after retry: {item.get('error_type')}: "
                f"{item.get('error')}"
            )
            for item in failed_destinations
        ],
        "place_discovery_provider": "OpenStreetMap",
        "routing_provider": "Valhalla",
        "live_traffic_data": False,
        "data_attribution": (
            "© OpenStreetMap contributors, ODbL. "
            "Routing calculated using Valhalla."
        )
    }

    return final_result


# ---------------------------------------------------------
# 4. RETRY ONLY FAILED DESTINATIONS
# ---------------------------------------------------------

def retry_failed_destinations(
    initial_result,
    all_destinations,
    search_radius_metres,
    max_places_per_destination
):
    """
    Retry only failed destinations once.

    Successful research from the first pass is retained.
    """

    failed_destinations = initial_result.get(
        "failed_destinations", []
    )

    if not failed_destinations:

        print("\nNo failed destinations. Retry not required.")

        return initial_result

    retry_inputs = find_failed_destination_inputs(
        failed_destinations,
        all_destinations
    )

    if not retry_inputs:

        print(
            "\nWARNING: Failed destinations could not be "
            "matched to the original verified coordinates."
        )

        return initial_result

    print("\n" + "=" * 72)
    print("RETRYING FAILED DESTINATIONS")
    print("=" * 72)

    print(
        "Initially successful destinations retained:",
        initial_result.get("destinations_researched", 0)
    )

    print(
        "Destinations selected for retry:",
        len(retry_inputs)
    )

    for destination in retry_inputs:
        print("-", destination["name"])

    print("\nWaiting 5 seconds before retry...")
    time.sleep(5)

    retry_result = research_multiple_destinations(
        destinations=retry_inputs,
        search_radius_metres=search_radius_metres,
        max_places_per_destination=max_places_per_destination
    )

    print("\nRetry execution completed.")

    merged_result = merge_research_results(
        initial_result=initial_result,
        retry_result=retry_result,
        requested_destination_count=len(all_destinations)
    )

    return merged_result


# ---------------------------------------------------------
# 5. MAIN INTEGRATION WORKFLOW
# ---------------------------------------------------------

def main():

    user_request = (
        "I want to visit Lucerne and Interlaken in Switzerland "
        "for eight calendar days (seven nights), from 10 September 2027 to 17 September 2027, "
        "with a total group budget of 2 lakh rupees for two adults, "
        "zero children and zero infants. We prefer vegetarian food. "
        "For the journey between Lucerne and Interlaken, we would prefer "
        "to depart around 8 AM, but can be flexible by one hour."
    )

    print("\n" + "=" * 72)
    print(
        "TRAVELLER.AI - THREE-AGENT + ENRICHMENT "
        "INTEGRATION TEST V2.3"
    )
    print("=" * 72)

    # -----------------------------------------------------
    # AGENT 1: TRAVEL REQUEST INTELLIGENCE
    # -----------------------------------------------------

    print("\n[1/3] Running Travel Request Agent...")

    # This runner is a controlled integration fixture. The trip details below
    # are explicit test inputs, so Sarvam should not be asked to reinterpret
    # dates, duration, budget, traveller counts or preferences on each run.
    # Destination extraction remains live and is still validated by GeoNames.
    trip_details_override = {
        "duration_days": 8,
        "travel_month": "September",
        "travel_year": 2027,
        "start_date": "2027-09-10",
        "end_date": "2027-09-17",
        "origin_city": None,
        "departure_time": "08:00",
        "departure_time_flexibility_minutes": 60,
        "budget": {
            "amount": 200000,
            "currency": "INR",
            "basis": "total"
        },
        "travellers": {
            "adults": 2,
            "children": 0,
            "infants": 0
        },
        "preferences": {
            "dietary": ["vegetarian"],
            "accommodation": None,
            "travel_style": None,
            "other": []
        }
    }

    travel_request_result = analyse_travel_request(
        user_request,
        trip_details_override=trip_details_override
    )

    print(
        "\nTravel Request Agent status:",
        travel_request_result.get("status")
    )

    print("\nExtracted destination candidates:")
    print(json.dumps(
        travel_request_result.get("extracted_destinations", []),
        indent=4,
        ensure_ascii=False
    ))

    print("\nVerified country details:")
    print(json.dumps(
        travel_request_result.get("verified_countries", []),
        indent=4,
        ensure_ascii=False
    ))

    print("\nVerified city details:")
    print(json.dumps(
        travel_request_result.get("verified_cities", []),
        indent=4,
        ensure_ascii=False
    ))

    print(
        "Verified countries:",
        len(travel_request_result.get("verified_countries", []))
    )

    print(
        "Verified cities:",
        len(travel_request_result.get("verified_cities", []))
    )

    print("\nTrip requirements:")

    print(
        json.dumps(
            travel_request_result.get("trip_details", {}),
            indent=4,
            ensure_ascii=False
        )
    )

    if (
        travel_request_result.get("request_completeness")
        == "needs_clarification"
    ):

        print("\nTRAVEL REQUEST NEEDS CLARIFICATION")

        for question in travel_request_result.get(
            "clarifications_required", []
        ):
            print("-", question)

        print(
            "Please clarify the request before continuing "
            "to research or planning."
        )

        return

    if travel_request_result.get("status") not in {
        "identified",
        "partially_identified"
    }:

        raise RuntimeError(
            "Travel Request Agent could not identify the "
            "destinations. Stopping the integration test."
        )

    research_destinations, skipped_destinations = (
        build_research_destinations(travel_request_result)
    )

    print("\nVerified city coordinates passed to Research Agent:")

    print(
        json.dumps(
            research_destinations,
            indent=4,
            ensure_ascii=False
        )
    )

    if skipped_destinations:

        print("\nDestinations skipped:")

        print(
            json.dumps(
                skipped_destinations,
                indent=4,
                ensure_ascii=False
            )
        )

    # -----------------------------------------------------
    # AGENT 2: INITIAL MULTI-DESTINATION RESEARCH
    # -----------------------------------------------------

    print("\n[2/3] Running Travel Research Agent...")

    initial_research_result = research_multiple_destinations(
        destinations=research_destinations,
        search_radius_metres=25000,
        max_places_per_destination=8
    )

    print("\nInitial research summary:")

    print(
        "Destinations researched:",
        initial_research_result.get("destinations_researched")
    )

    print(
        "Destinations failed:",
        initial_research_result.get("destinations_failed")
    )

    print(
        "Places discovered:",
        initial_research_result.get("places_discovered_total")
    )

    print(
        "Places compared:",
        initial_research_result.get("places_compared_total")
    )

    # -----------------------------------------------------
    # AUTOMATIC RETRY OF FAILED DESTINATIONS
    # -----------------------------------------------------

    research_result = retry_failed_destinations(
        initial_result=initial_research_result,
        all_destinations=research_destinations,
        search_radius_metres=25000,
        max_places_per_destination=8
    )

    print("\n" + "=" * 72)
    print("FINAL RESEARCH SUMMARY")
    print("=" * 72)

    print(
        "Destinations requested:",
        research_result.get("destinations_requested")
    )

    print(
        "Destinations researched:",
        research_result.get("destinations_researched")
    )

    print(
        "Destinations failed:",
        research_result.get("destinations_failed")
    )

    print(
        "Places discovered:",
        research_result.get("places_discovered_total")
    )

    print(
        "Places compared:",
        research_result.get("places_compared_total")
    )

    print(
        "Research status:",
        research_result.get("research_status")
    )

    for item in research_result.get(
        "destination_results", []
    ):

        destination = item.get("destination", {})
        city_name = destination.get("display_name", "Unknown")
        city_research = item.get("research", {})

        print(
            f"- {city_name}: "
            f"{city_research.get('places_discovered', 0)} discovered, "
            f"{city_research.get('places_compared', 0)} compared"
        )

    # -----------------------------------------------------
    # STOP SAFELY IF RESEARCH IS STILL INCOMPLETE
    # -----------------------------------------------------

    if research_result.get("research_status") != "completed":

        print("\n" + "=" * 72)
        print("INCOMPLETE DESTINATION RESEARCH - PLANNING STOPPED")
        print("=" * 72)

        print(
            "One or more destinations could not be researched "
            "even after the retry."
        )

        for failure in research_result.get(
            "failed_destinations", []
        ):

            print(
                "-",
                failure.get(
                    "display_name",
                    failure.get("name", "Unknown")
                ),
                ":",
                failure.get("error_type"),
                failure.get("error")
            )

        print(
            "\nSuccessful research results were preserved "
            "during this execution."
        )

        print(
            "The Planner was not called because complete "
            "destination research is required."
        )

        return

    # -----------------------------------------------------
    # ENRICHMENT LAYER: NEARBY VISITOR INFRASTRUCTURE
    # -----------------------------------------------------

    print("\n[ENRICHMENT] Checking nearby visitor infrastructure...")
    research_result = enrich_research_result(
        research_result=research_result,
        radius_metres=1500
    )

    enrichment_summary = research_result.get(
        "visitor_access_enrichment", {}
    )
    print("Enrichment status:", enrichment_summary.get("status"))
    print("Places enriched:", enrichment_summary.get("places_enriched", 0))
    print(
        "Places with nearby mapped infrastructure:",
        enrichment_summary.get("nearby_features_found", 0)
    )
    print(
        "Enrichment batches:",
        f"{enrichment_summary.get('batches_succeeded', 0)}/"
        f"{enrichment_summary.get('batches_attempted', 0)} succeeded"
    )
    error_samples = enrichment_summary.get("error_samples", []) or []
    if error_samples:
        print("Enrichment error details:")
        for error_detail in error_samples:
            print("  -", error_detail)
    print(
        "Important: nearby features are research leads, not proof of visitor access."
    )

    # -----------------------------------------------------
    # AGENT 3: BUDGET & ITINERARY PLANNER
    # -----------------------------------------------------

    print("\n[3/3] Running Budget & Itinerary Planner...")

    plan_result = create_travel_plan(
        travel_request_result=travel_request_result,
        research_result=research_result
    )

    # -----------------------------------------------------
    # PRE-ROUTE: APPLY ITINERARY SAFETY ADJUSTMENTS
    # -----------------------------------------------------

    print("\n[PRE-ROUTE] Applying itinerary safety adjustments...")

    plan_result = apply_pre_route_safety_adjustments(plan_result)

    adjustments = plan_result.get("safety_adjustments", [])
    if adjustments:
        for item in adjustments:
            print(
                f"Day {item.get('day')}: {item.get('place_name')} - "
                f"{item.get('action')}"
            )
    else:
        print("No pre-route adjustments were required.")

    # -----------------------------------------------------
    # POST-PLANNER: SEQUENTIAL ROUTING
    # -----------------------------------------------------

    print("\n[POST-PLANNER] Calculating sequential routes...")

    plan_result = calculate_sequential_itinerary_routes(
        plan_result=plan_result,
        research_result=research_result
    )

    # -----------------------------------------------------
    # INTERCITY TRANSFERS
    # -----------------------------------------------------

    plan_result = calculate_intercity_transfers(
        plan_result=plan_result,
        research_result=research_result,
        travel_request_result=travel_request_result
    )

    # -----------------------------------------------------
    # ROUTE-AWARE VALIDATION
    # -----------------------------------------------------

    plan_result = validate_route_aware_itinerary(
        plan_result,
        max_daily_travel_minutes=180,
        max_daily_driving_minutes=150,
        departure_time_known=bool(
            plan_result.get("trip_details", {}).get(
                "return_departure_time"
            )
        )
    )

    # -----------------------------------------------------
    # DISPLAY FINAL TRAVEL PLAN
    # -----------------------------------------------------

    print("\n" + "=" * 72)
    print("GENERATED TRAVEL PLAN")
    print("=" * 72)

    display_travel_plan(plan_result)

    print("\n" + "=" * 72)
    print(
        "THREE-AGENT MULTI-DESTINATION "
        "INTEGRATION TEST COMPLETED"
    )
    print("=" * 72)


# ---------------------------------------------------------
# EXECUTION ENTRY POINT
# ---------------------------------------------------------

if __name__ == "__main__":

    parser = argparse.ArgumentParser(
        description=(
            "Run the live Traveller.AI integration workflow. "
            "This calls the Sarvam-powered Request Agent and Planner."
        )
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help=(
            "Explicitly allow live Sarvam API calls and external research. "
            "Without this flag, no API calls are made."
        )
    )
    args = parser.parse_args()

    if not args.live:
        print("\nLIVE INTEGRATION NOT STARTED.")
        print("No Sarvam tokens or external research requests were used.")
        print("Run the offline checks instead:")
        print('  python -m unittest discover -s evaluations -p "test_*.py" -v')
        print("\nOnly when all offline checks pass, run the live test once:")
        print("  python evaluations/test_budget_itinerary_agent.py --live")
        raise SystemExit(0)

    try:
        main()

    except Exception as error:

        print("\nINTEGRATION TEST FAILED")
        print("Error type:", type(error).__name__)
        print("Error details:", error)

        raise
