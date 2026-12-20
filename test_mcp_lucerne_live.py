
import json
import sys

from mcp_server.client import call_mcp_tool


def main():
    print("=" * 65)
    print("TRAVELLER.AI - LIVE MCP LUCERNE RESEARCH TEST")
    print("=" * 65)

    arguments = {
        "destination_name": "Lucerne, Switzerland",
        "latitude": 47.0502,
        "longitude": 8.3093,
        "search_radius_metres": 15000,
        "max_places": 8,
    }

    print("\nDestination:", arguments["destination_name"])
    print("Coordinates:", arguments["latitude"], arguments["longitude"])
    print("Search radius:", arguments["search_radius_metres"], "metres")
    print("Maximum places:", arguments["max_places"])
    print("\nStarting real MCP server through Traveller.AI client...")

    try:
        result = call_mcp_tool(
            tool_name="travel_research",
            arguments=arguments,
        )

        print("\nMCP TOOL CALL COMPLETED")
        print("-" * 65)

        if isinstance(result, dict):
            print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
        else:
            print(result)

        if isinstance(result, dict) and result.get("status") == "error":
            print("\nRESULT: MCP tool returned an error.")
            print("Error type:", result.get("error_type"))
            print("Message:", result.get("message"))
        else:
            print("\nRESULT: MCP research returned successfully.")

    except Exception as error:
        print("\nLIVE MCP TEST FAILED")
        print("Error type:", type(error).__name__)
        print("Error:", str(error))
        sys.exit(1)

    print("\n" + "=" * 65)
    print("LIVE MCP LUCERNE TEST FINISHED")
    print("=" * 65)


if __name__ == "__main__":
    main()
