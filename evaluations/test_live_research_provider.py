"""
Traveller.AI - focused live Overpass.ch research check

Run from the Traveller.AI project root:
    python evaluations/test_live_research_provider.py

This tests only the Travel Research Agent for two previously verified
Swiss destinations. It does NOT call the planner or modify project data.
The API key is read from .env and is never printed.
"""

from pathlib import Path
import os
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv

load_dotenv(PROJECT_ROOT / ".env", override=True)

# Import only after loading .env because the agent reads provider settings
# when its module is imported.
from agents import travel_research_agent_v1 as research_agent


def main():
    print("\n" + "=" * 68)
    print("TRAVELLER.AI - CONTROLLED LIVE RESEARCH PROVIDER CHECK")
    print("=" * 68)

    enabled = research_agent.OVERPASS_CH_ENABLED
    key_present = bool(research_agent.OVERPASS_CH_API_KEY)

    print(f"OVERPASS_CH_ENABLED: {enabled}")
    print(f"OVERPASS_CH_API_KEY configured: {key_present}")

    if not enabled:
        print("\nSTOP: Hosted provider is disabled.")
        print("Check OVERPASS_CH_ENABLED=true in .env, then rerun.")
        return 2

    if not key_present:
        print("\nSTOP: API key was not loaded.")
        print("Check the variable name in .env; do not paste the key here.")
        return 2

    destinations = [
        {
            "name": "Luzern",
            "country_name": "Switzerland",
            "country_code": "CH",
            "latitude": 47.05048,
            "longitude": 8.30635,
        },
        {
            "name": "Interlaken",
            "country_name": "Switzerland",
            "country_code": "CH",
            "latitude": 46.68387,
            "longitude": 7.86638,
        },
    ]

    try:
        result = research_agent.research_multiple_destinations(
            destinations=destinations,
            search_radius_metres=25000,
            max_places_per_destination=8,
        )
    except Exception as exc:
        print(f"\nTEST ERROR: {type(exc).__name__}: {exc}")
        return 1

    print("\n" + "-" * 68)
    print("LIVE RESEARCH SUMMARY")
    print("-" * 68)
    print("Research status:", result.get("research_status"))
    print("Provider:", result.get("place_discovery_provider"))
    print("Destinations researched:", result.get("destinations_researched"))
    print("Destinations failed:", result.get("destinations_failed"))
    print("Places discovered:", result.get("places_discovered_total"))
    print("Places compared:", result.get("places_compared_total"))

    for item in result.get("destination_results", []):
        destination = item.get("destination", {})
        research = item.get("research", {})
        print(f"\n{destination.get('display_name', destination.get('name'))}")
        print("  Provider:", research.get("place_discovery_provider"))
        print("  Discovered:", research.get("places_discovered"))
        print("  Compared:", research.get("places_compared"))
        print("  Selected candidates:")
        for place in research.get("results", []):
            tags = place.get("tags") or {}
            category = (
                place.get("category")
                or tags.get("tourism")
                or tags.get("historic")
                or tags.get("natural")
                or tags.get("leisure")
                or "unclassified"
            )
            access = place.get("accessibility") or {}
            print(
                "   - "
                f"{place.get('name', 'Unnamed')} | "
                f"category={category} | "
                f"source={place.get('data_source', 'unknown')} | "
                f"access={access.get('visitor_access_mode', 'unknown')}"
            )

    failures = result.get("failed_destinations", [])
    if failures:
        print("\nFailed destinations:")
        for failure in failures:
            print(
                f" - {failure.get('display_name', failure.get('name'))}: "
                f"{failure.get('error_type')}: {failure.get('error')}"
            )

    warnings = result.get("research_warnings", [])
    if warnings:
        print("\nWarnings:")
        for warning in warnings:
            print(" -", warning)

    success = (
        result.get("destinations_researched") == len(destinations)
        and result.get("destinations_failed") == 0
        and result.get("places_discovered_total", 0) > 0
    )

    print("\n" + "=" * 68)
    print("RESULT:", "LIVE PROVIDER CHECK PASSED" if success else "LIVE PROVIDER CHECK NEEDS REVIEW")
    print("=" * 68)
    print("Note: discovery success does not verify opening hours, visitor access,")
    print("ticket availability, attraction suitability, or transport schedules.")

    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
