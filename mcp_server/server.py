"""
Traveller.AI MCP Server
-----------------------
Exposes selected existing Traveller.AI capabilities as MCP tools.

The underlying agents and destination resolver are imported lazily inside
tool handlers. This keeps the MCP layer separate from the frozen agents and
avoids loading external providers until a tool is actually called.
"""

from __future__ import annotations

import json
import inspect
import logging
import sys
from contextlib import redirect_stdout
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from dotenv import load_dotenv
from mcp.server import MCPServer


# Load the project-level .env before any Traveller.AI agent is imported.
# Existing process environment variables take precedence over .env values.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(dotenv_path=PROJECT_ROOT / ".env", override=False)


logger = logging.getLogger("traveller_ai.mcp")

mcp = MCPServer(
    "Traveller.AI",
    instructions=(
        "You provide verified destination lookup, nearby travel research, "
        "and visitor-access enrichment for Traveller.AI. Do not claim that "
        "nearby infrastructure proves public access or an open route."
    ),
)


def _json_safe(value: Any) -> Any:
    """Convert provider/database values into JSON-compatible values."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def search_verified_destinations(
    destination: str,
    country_code: str = "",
    limit: int = 10,
) -> dict[str, Any]:
    """
    Search Traveller.AI's geographic database for a country or populated place.

    Use an exact destination name where possible. Optionally provide a
    two-letter ISO country code to disambiguate a city. This is a deterministic
    database lookup; it does not extract destinations from a full travel
    paragraph or guess missing country context.
    """
    if not isinstance(destination, str) or not destination.strip():
        raise ValueError("destination must be a non-empty string.")
    if len(destination.strip()) > 120:
        raise ValueError("destination must be 120 characters or fewer.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
        raise ValueError("limit must be an integer between 1 and 20.")

    normalized_country = country_code.strip().upper() if country_code else None
    if normalized_country and (
        len(normalized_country) != 2 or not normalized_country.isalpha()
    ):
        raise ValueError("country_code must be a two-letter ISO country code.")

    from tools.destination_resolver import search_destinations

    # MCP stdio reserves stdout for protocol messages. Keep agent/provider
    # diagnostic prints on stderr so they cannot corrupt the JSON-RPC stream.
    with redirect_stdout(sys.stderr):
        result = search_destinations(
            destination=destination.strip(),
            country_code=normalized_country,
            limit=limit,
        )
    return _json_safe(result)


def research_nearby_attractions(
    destination_name: str,
    latitude: float,
    longitude: float,
    search_radius_metres: int = 25000,
    max_places: int = 16,
) -> dict[str, Any]:
    """
    Discover and compare nearby named places for a verified destination.

    Latitude and longitude must come from a verified Traveller.AI geographic
    record. The tool uses the existing Travel Research Agent and its configured
    discovery/routing providers. It does not invent coordinates.
    """
    if not isinstance(destination_name, str) or not destination_name.strip():
        raise ValueError("destination_name must be a non-empty string.")
    if len(destination_name.strip()) > 160:
        raise ValueError("destination_name must be 160 characters or fewer.")
    if not isinstance(latitude, (int, float)) or isinstance(latitude, bool):
        raise ValueError("latitude must be numeric.")
    if not isinstance(longitude, (int, float)) or isinstance(longitude, bool):
        raise ValueError("longitude must be numeric.")
    if not -90 <= float(latitude) <= 90:
        raise ValueError("latitude must be between -90 and 90.")
    if not -180 <= float(longitude) <= 180:
        raise ValueError("longitude must be between -180 and 180.")
    if isinstance(search_radius_metres, bool) or not isinstance(search_radius_metres, int):
        raise ValueError("search_radius_metres must be an integer.")
    if not 1000 <= search_radius_metres <= 50000:
        raise ValueError("search_radius_metres must be between 1,000 and 50,000.")
    if isinstance(max_places, bool) or not isinstance(max_places, int) or not 1 <= max_places <= 20:
        raise ValueError("max_places must be an integer between 1 and 20.")

    from agents.travel_research_agent_v1 import research_nearby_places

    with redirect_stdout(sys.stderr):
        result = research_nearby_places(
            destination_name=destination_name.strip(),
            latitude=float(latitude),
            longitude=float(longitude),
            search_radius_metres=search_radius_metres,
            max_places=max_places,
        )
    return _json_safe(result)


def enrich_visitor_access(
    research_result_json: str,
    radius_metres: int = 500,
) -> dict[str, Any]:
    """
    Enrich a Travel Research Agent result with nearby mapped infrastructure.

    Pass the complete research result as a JSON string. Nearby mapped
    infrastructure is only a research lead: proximity does not prove a
    connected route, public access, operating service, or entrance.
    """
    if not isinstance(research_result_json, str) or not research_result_json.strip():
        raise ValueError("research_result_json must contain a JSON object.")
    if len(research_result_json) > 2_000_000:
        raise ValueError("research_result_json exceeds the 2 MB input limit.")
    if isinstance(radius_metres, bool) or not isinstance(radius_metres, int):
        raise ValueError("radius_metres must be an integer.")
    if not 100 <= radius_metres <= 5000:
        raise ValueError("radius_metres must be between 100 and 5,000.")

    try:
        research_result = json.loads(research_result_json)
    except json.JSONDecodeError as error:
        raise ValueError(f"research_result_json is not valid JSON: {error.msg}") from error

    if not isinstance(research_result, dict):
        raise ValueError("research_result_json must decode to a JSON object.")
    if not isinstance(research_result.get("results"), list):
        raise ValueError("The research result must contain a 'results' list.")

    from agents.visitor_access_enrichment_agent_v1 import enrich_research_result

    with redirect_stdout(sys.stderr):
        result = enrich_research_result(
            research_result=research_result,
            radius_metres=radius_metres,
        )
    return _json_safe(result)


def research_multiple_destinations_tool(
    destinations_json: str,
    search_radius_metres: int = 25000,
    max_places_per_destination: int = 16,
) -> dict[str, Any]:
    """Run the established multi-destination research aggregator unchanged."""
    if not isinstance(destinations_json, str) or not destinations_json.strip():
        raise ValueError("destinations_json must contain a non-empty JSON list.")
    if len(destinations_json) > 500_000:
        raise ValueError("destinations_json exceeds the 500 KB input limit.")
    try:
        destinations = json.loads(destinations_json)
    except json.JSONDecodeError as error:
        raise ValueError(f"destinations_json is not valid JSON: {error.msg}") from error
    if not isinstance(destinations, list) or not destinations:
        raise ValueError("destinations_json must decode to a non-empty list.")
    if not all(isinstance(item, dict) for item in destinations):
        raise ValueError("Every destination must be a JSON object.")
    for index, destination in enumerate(destinations, start=1):
        name = destination.get("name") or destination.get("display_name")
        latitude = destination.get("latitude")
        longitude = destination.get("longitude")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"Destination {index} must have a non-empty name.")
        if isinstance(latitude, bool) or not isinstance(latitude, (int, float)) or not -90 <= float(latitude) <= 90:
            raise ValueError(f"Destination {index} must have a valid latitude.")
        if isinstance(longitude, bool) or not isinstance(longitude, (int, float)) or not -180 <= float(longitude) <= 180:
            raise ValueError(f"Destination {index} must have a valid longitude.")
    if isinstance(search_radius_metres, bool) or not isinstance(search_radius_metres, int):
        raise ValueError("search_radius_metres must be an integer.")
    if not 1000 <= search_radius_metres <= 50000:
        raise ValueError("search_radius_metres must be between 1,000 and 50,000.")
    if isinstance(max_places_per_destination, bool) or not isinstance(max_places_per_destination, int):
        raise ValueError("max_places_per_destination must be an integer.")
    if not 1 <= max_places_per_destination <= 20:
        raise ValueError("max_places_per_destination must be between 1 and 20.")

    from agents.travel_research_agent_v1 import research_multiple_destinations

    research_kwargs = {
        "destinations": destinations,
        "search_radius_metres": search_radius_metres,
        "max_places_per_destination": max_places_per_destination,
    }
    # Keep compatibility with existing adapters and test doubles that expose
    # the original three-argument contract. The production agent supports the
    # optional flag and can therefore defer country-wide discovery to workflow.
    try:
        parameters = inspect.signature(research_multiple_destinations).parameters
    except (TypeError, ValueError):
        parameters = {}
    if "include_countrywide_iconic" in parameters:
        research_kwargs["include_countrywide_iconic"] = False

    with redirect_stdout(sys.stderr):
        result = research_multiple_destinations(**research_kwargs)
    return _json_safe(result)


@mcp.tool()
def destination_search(
    destination: str,
    country_code: str = "",
    limit: int = 10,
) -> dict[str, Any]:
    """Find verified country/city matches in Traveller.AI's geographic database."""
    try:
        return search_verified_destinations(destination, country_code, limit)
    except Exception as error:
        logger.exception("MCP destination_search failed")
        return {
            "status": "error",
            "tool": "destination_search",
            "error_type": type(error).__name__,
            "message": str(error),
        }


@mcp.tool()
def travel_research(
    destination_name: str,
    latitude: float,
    longitude: float,
    search_radius_metres: int = 25000,
    max_places: int = 16,
) -> dict[str, Any]:
    """Discover nearby named attractions and compare practical routes."""
    try:
        return research_nearby_attractions(
            destination_name,
            latitude,
            longitude,
            search_radius_metres,
            max_places,
        )
    except Exception as error:
        logger.exception("MCP travel_research failed")
        return {
            "status": "error",
            "tool": "travel_research",
            "error_type": type(error).__name__,
            "message": str(error),
        }


@mcp.tool()
def travel_research_multiple(
    destinations_json: str,
    search_radius_metres: int = 25000,
    max_places_per_destination: int = 16,
) -> dict[str, Any]:
    """Research all verified destinations and preserve grouped aggregate output."""
    try:
        return research_multiple_destinations_tool(
            destinations_json, search_radius_metres, max_places_per_destination
        )
    except Exception as error:
        logger.exception("MCP travel_research_multiple failed")
        return {
            "status": "error",
            "tool": "travel_research_multiple",
            "error_type": type(error).__name__,
            "message": str(error),
        }


@mcp.tool()
def visitor_access_enrichment(
    research_result_json: str,
    radius_metres: int = 500,
) -> dict[str, Any]:
    """Add nearby mapped infrastructure to a travel research result."""
    try:
        return enrich_visitor_access(research_result_json, radius_metres)
    except Exception as error:
        logger.exception("MCP visitor_access_enrichment failed")
        return {
            "status": "error",
            "tool": "visitor_access_enrichment",
            "error_type": type(error).__name__,
            "message": str(error),
        }


def main() -> None:
    """Start the local MCP server using the standard stdio transport."""
    mcp.run()


if __name__ == "__main__":
    main()
