"""One-destination live check of Traveller.AI's actual Research Agent."""
from __future__ import annotations

import os
import sys

try:
    from dotenv import load_dotenv
except ImportError:
    print("ERROR: python-dotenv is not installed in this environment.")
    print("Activate the Traveller.AI virtual environment and install project requirements.")
    sys.exit(2)

# Load project-root .env before importing the agent, because the agent reads
# provider settings from environment variables at import time.
load_dotenv(override=False)

from agents import travel_research_agent_v1 as agent  # noqa: E402


def main() -> int:
    print("=" * 72)
    print("TRAVELLER.AI - RESEARCH AGENT LIVE PROVIDER CHECK")
    print("=" * 72)
    print("Destination: Luzern, Switzerland")
    print("Radius: 25 km")
    print("Provider enabled:", "YES" if agent.OVERPASS_CH_ENABLED else "NO")
    print("API key configured:", "YES" if bool(agent.OVERPASS_CH_API_KEY) else "NO")
    print("Contact configured:", "YES" if bool(agent.TRAVELLER_AI_CONTACT) else "NO")
    print("API key value: never displayed")

    if not agent.OVERPASS_CH_ENABLED:
        print("\nSTOP: OVERPASS_CH_ENABLED is not true in the environment read by Python.")
        print("Check the .env file in the project root and save it before rerunning.")
        return 2
    if not agent.OVERPASS_CH_API_KEY:
        print("\nSTOP: OVERPASS_CH_API_KEY was not loaded. Check the project-root .env file.")
        return 2

    try:
        places = agent.discover_nearby_places(
            latitude=47.05048,
            longitude=8.30635,
            radius_metres=25_000,
        )
    except Exception as exc:
        print("\nRESULT: FAIL - Research Agent discovery raised an exception.")
        print(f"Error type: {type(exc).__name__}")
        print(f"Error: {exc}")
        return 1

    if not isinstance(places, list):
        print("\nRESULT: FAIL - Research Agent returned an unexpected result type:", type(places).__name__)
        return 1

    osm_count = sum(1 for place in places if place.get("data_source") == "OpenStreetMap")
    wikidata_count = sum(1 for place in places if place.get("data_source") == "Wikidata")
    other_count = len(places) - osm_count - wikidata_count

    print("\nRESULT SUMMARY")
    print("Total places returned:", len(places))
    print("OpenStreetMap places:", osm_count)
    print("Wikidata places:", wikidata_count)
    print("Other-source places:", other_count)

    if places:
        print("\nFirst 15 returned places:")
        for index, place in enumerate(places[:15], start=1):
            name = place.get("name", "(unnamed)")
            category = place.get("category", "unknown")
            source = place.get("data_source", "unknown")
            print(f"{index:2}. {name} | category={category} | source={source}")

    if osm_count:
        print("\nRESULT: PASS - the Research Agent returned OpenStreetMap places.")
        return 0
    if wikidata_count:
        print("\nRESULT: PARTIAL - Overpass did not supply places; Wikidata fallback did.")
        return 1

    print("\nRESULT: FAIL - no OpenStreetMap places were returned by the Research Agent.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
