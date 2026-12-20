"""
Traveller.AI MCP protocol smoke test.

Starts the MCP server as a child process over stdio, initializes a real MCP
client session, discovers tools, and calls one tool with deliberately invalid
input. The invalid input verifies the complete MCP request/response path
without requiring a database or external provider.
"""

from __future__ import annotations

import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


EXPECTED_TOOLS = {
    "destination_search",
    "travel_research",
    "travel_research_multiple",
    "visitor_access_enrichment",
}


async def main() -> int:
    server_parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server.server"],
    )

    print("Starting Traveller.AI MCP server through stdio...")

    async with stdio_client(server_parameters) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            initialization = await session.initialize()

            # MCP SDK 2.4.0 exposes generated model fields in snake_case.
            server_info = initialization.server_info
            print(f"Connected. Server: {server_info.name}")

            tool_response = await session.list_tools()
            discovered = {tool.name for tool in tool_response.tools}
            print("Discovered tools:", sorted(discovered))

            missing = EXPECTED_TOOLS - discovered
            unexpected = discovered - EXPECTED_TOOLS
            if missing or unexpected:
                print(
                    f"FAIL: missing={sorted(missing)}, "
                    f"unexpected={sorted(unexpected)}"
                )
                return 1

            print("PASS: all four expected tools discovered.")

            # Deliberately invalid latitude. This should be rejected by
            # tool validation without contacting a database or provider.
            print(
                "Calling travel_research with deliberately invalid latitude..."
            )
            result = await session.call_tool(
                "travel_research",
                arguments={
                    "destination_name": "Protocol smoke test",
                    "latitude": 91,
                    "longitude": 0,
                    "search_radius_metres": 25000,
                    "max_places": 8,
                },
            )

            structured = getattr(result, "structured_content", None)

            if structured is None:
                text_blocks = [
                    block.text
                    for block in result.content
                    if getattr(block, "type", None) == "text"
                ]
                for block_text in text_blocks:
                    try:
                        structured = json.loads(block_text)
                        break
                    except json.JSONDecodeError:
                        continue

            print("Tool response:", structured if structured is not None else result)

            if not isinstance(structured, dict):
                print("FAIL: tool response did not contain a structured object.")
                return 1

            if structured.get("status") != "error":
                print("FAIL: expected the deliberate latitude validation error.")
                return 1

            if structured.get("tool") != "travel_research":
                print("FAIL: response came from an unexpected tool.")
                return 1

            print("PASS: MCP tool call returned the expected validation response.")
            print("\nMCP PROTOCOL SMOKE TEST PASSED")
            return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
