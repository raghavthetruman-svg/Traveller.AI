"""Targeted live integration check for Traveller.AI's Swiss inter-city transfer.

Run from the Traveller.AI project root with the project's virtual environment active:
    python tools/test_swiss_intercity_live.py

This script does not modify application files. It makes live calls to Sarvam,
place discovery/routing providers, and the Swiss public-transport timetable API.
"""

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from agents.travel_request_agent_v1 import (  # noqa: E402
    analyse_travel_request,
    assess_request_completeness,
)
from agents.budget_itinerary_agent_v1 import (  # noqa: E402
    assess_date_duration_consistency,
    create_travel_plan,
    extract_verified_destinations,
)
from agents.travel_research_agent_v1 import (  # noqa: E402
    calculate_intercity_transfers,
    calculate_sequential_itinerary_routes,
    research_multiple_destinations,
)


def stop(message, code=1):
    print(f"\nSTOPPED: {message}")
    raise SystemExit(code)


def main():
    print("=" * 76)
    print("TRAVELLER.AI - SWISS INTER-CITY LIVE INTEGRATION CHECK")
    print("=" * 76)

    # Eight inclusive calendar days = seven nights (10 Sep check-in,
    # 17 Sep departure). The final itinerary day is reserved for departure.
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
            "basis": "total",
        },
        "travellers": {
            "adults": 2,
            "children": None,
            "infants": None,
        },
        "preferences": {
            "dietary": ["strict vegetarian", "no egg"],
            "accommodation": None,
            "travel_style": None,
            "other": [],
        },
    }

    user_request = (
        "We want to visit Lucerne and Interlaken in Switzerland. "
        "We will arrive on 10 September 2027 and depart Switzerland on "
        "17 September 2027 after seven nights. There are two adults and "
        "our total group budget is INR 200000. We prefer strict vegetarian "
        "food with no egg. For the inter-city journey between Lucerne and "
        "Interlaken, we prefer to depart around 8 AM and can be flexible "
        "by one hour."
    )

    print("\nSTEP 1 - Travel Request Agent")
    request_result = analyse_travel_request(
        user_request,
        trip_details_override=trip_details_override,
    )

    if request_result.get("status") not in {"identified", "partially_identified"}:
        stop(
            "Destination identification did not complete. "
            f"Agent status: {request_result.get('status')!r}. "
            "Review the destination-resolution details above."
        )

    details = request_result.get("trip_details", {})
    completeness = assess_request_completeness(details)
    date_check = assess_date_duration_consistency(details)

    print("Request completeness:", completeness.get("request_completeness"))
    print("Date consistency:", date_check)
    print("Trip dates:", details.get("start_date"), "to", details.get("end_date"))
    print("Calendar days:", details.get("duration_days"), "| Nights: 7")
    print(
        "Requested inter-city departure:",
        details.get("departure_time"),
        "| Flexibility:",
        details.get("departure_time_flexibility_minutes"),
        "minutes",
    )

    if completeness.get("request_completeness") != "complete":
        stop("Travel Request Agent still reports a clarification is required.")
    if date_check.get("status") != "consistent":
        stop("The Planner's date/duration preflight did not pass.")
    if details.get("departure_time") != "08:00":
        stop("The 08:00 departure preference did not reach the trip details.")
    if details.get("departure_time_flexibility_minutes") != 60:
        stop("The 60-minute departure flexibility did not reach the trip details.")

    print("\nSTEP 2 - Destination extraction and verified handoff")
    extracted = request_result.get("extracted_destinations", [])
    print("Extracted destination candidates:")
    print(json.dumps(extracted, indent=2, ensure_ascii=False))

    raw_verified_cities = request_result.get("verified_cities", [])
    print("\nGeographic resolver results:")
    for item in raw_verified_cities:
        match_names = [
            match.get("name")
            for match in (item.get("matches") or [])
            if isinstance(match, dict)
        ]
        print({
            "requested_name": item.get("requested_name"),
            "status": item.get("status"),
            "matched_names": match_names,
        })

    verified = extract_verified_destinations(request_result)
    destinations = verified.get("cities", [])
    print("\nVerified city records passed to Research Agent:")
    print(json.dumps(destinations, indent=2, ensure_ascii=False))

    # GeoNames may return the local-language canonical spelling "Luzern"
    # for the English alias "Lucerne". Accept either spelling, but require
    # both destinations to be independently verified before research begins.
    verified_names = {str(item.get("name", "")).casefold() for item in destinations}
    if "luzern" in verified_names:
        verified_names.add("lucerne")

    if not {"lucerne", "interlaken"}.issubset(verified_names):
        stop(
            "Both requested cities were not verified. Review the extracted "
            "candidates above to distinguish an LLM omission from a geographic "
            "database/resolution failure. No research calls were made."
        )

    print("\nSTEP 3 - Live multi-destination research")
    research_result = research_multiple_destinations(
        destinations,
        search_radius_metres=25000,
        max_places_per_destination=8,
    )
    print("Research status:", research_result.get("research_status"))
    print("Destinations researched:", research_result.get("destinations_researched"))
    print("Places discovered:", research_result.get("places_discovered_total"))

    if research_result.get("research_status") != "completed":
        stop(
            "Research did not complete for every destination. "
            "The Planner and timetable stages were not run."
        )

    print("\nSTEP 4 - Generate and validate the eight-calendar-day itinerary")
    plan_result = create_travel_plan(request_result, research_result)
    itinerary = plan_result.get("itinerary", [])
    print("Itinerary days generated:", len(itinerary))

    if len(itinerary) != 8:
        stop(f"Expected 8 calendar days but received {len(itinerary)}.")

    final_day = itinerary[-1]
    print("Final day number:", final_day.get("day"))
    print("Final day destination:", final_day.get("destination"))
    print("Final day activities:", final_day.get("activities", []))
    if final_day.get("activities"):
        stop("The final departure day contains sightseeing activities unexpectedly.")

    print("\nSTEP 5 - Calculate itinerary routes")
    plan_result = calculate_sequential_itinerary_routes(plan_result, research_result)
    print(
        "Pending inter-city transfers:",
        plan_result.get("routing_summary", {}).get("intercity_transfers_not_calculated", []),
    )

    print("\nSTEP 6 - Live inter-city driving vs Swiss timetable comparison")
    plan_result = calculate_intercity_transfers(
        plan_result,
        research_result,
        request_result,
    )

    comparisons = plan_result.get("intercity_comparison", [])
    print("\nFINAL TRANSFER COMPARISON SUMMARY")
    print(json.dumps(comparisons, indent=2, ensure_ascii=False))
    print("\nRouting summary:")
    print(json.dumps(plan_result.get("routing_summary", {}), indent=2, ensure_ascii=False))

    if not comparisons:
        stop("No inter-city transfer was identified in the generated itinerary.")

    expected_window = {
        "requested_time": "08:00",
        "flexibility_minutes": 60,
        "earliest_time": "07:00",
        "latest_time": "09:00",
    }
    for item in comparisons:
        if item.get("departure_window") != expected_window:
            stop(
                "The inter-city comparison did not retain the expected 07:00-09:00 "
                f"window. Actual: {item.get('departure_window')!r}"
            )

    print("\nINTEGRATION CHECK COMPLETED")
    print("Interpret provider statuses separately:")
    print("- calculated: timetable options were returned and filtered to 07:00-09:00.")
    print("- outside_timetable_window: provider has not published that future date yet.")
    print("- provider_http_error / unavailable: inspect the recorded provider reason.")
    print("- no_connections_in_requested_window: no options were returned in that window.")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        print(f"\nINTEGRATION CHECK FAILED: {type(exc).__name__}: {exc}")
        raise
