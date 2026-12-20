"""Synchronous LangGraph adapter for the local Traveller.AI MCP stdio server."""
from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class MCPToolError(RuntimeError):
    """Raised when the MCP server returns a structured tool error."""


def _decode_tool_result(result: Any) -> dict[str, Any]:
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        payload = structured
    else:
        payload = None
        for block in getattr(result, "content", []) or []:
            text = getattr(block, "text", None)
            if isinstance(text, str):
                try:
                    decoded = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if isinstance(decoded, dict):
                    payload = decoded
                    break

    if payload is None:
        raise MCPToolError("MCP tool returned no JSON object.")

    if getattr(result, "is_error", False) or payload.get("status") == "error":
        raise MCPToolError(
            f"{payload.get('error_type', 'MCPToolError')}: "
            f"{payload.get('message', 'The MCP tool failed.')}"
        )
    return payload


async def call_mcp_tool_async(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Start the local server, initialize MCP, call one tool, and close cleanly."""
    if not isinstance(tool_name, str) or not tool_name.strip():
        raise ValueError("tool_name must be a non-empty string.")
    if not isinstance(arguments, dict):
        raise TypeError("arguments must be a dictionary.")

    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server.server"],
        env=None,
    )

    response: Any = None
    missing_tool_message: str | None = None

    # Do not raise MCPToolError while inside stdio_client/ClientSession. Their
    # AnyIO task groups can wrap exceptions raised during context cleanup in an
    # ExceptionGroup. Save the result, let both contexts close normally, then
    # decode/raise the tool error outside the contexts.
    async with stdio_client(server) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            available = await session.list_tools()
            names = {tool.name for tool in available.tools}
            if tool_name not in names:
                missing_tool_message = (
                    f"MCP server does not expose '{tool_name}'. Available tools: "
                    + ", ".join(sorted(names))
                )
            else:
                response = await session.call_tool(tool_name, arguments=arguments)

    if missing_tool_message is not None:
        raise MCPToolError(missing_tool_message)
    if response is None:
        raise MCPToolError("MCP server returned no response.")
    return _decode_tool_result(response)


def call_mcp_tool(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Synchronous entry point used by the synchronous LangGraph nodes."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(call_mcp_tool_async(tool_name, arguments))

    # Support callers that already own an event loop without nesting asyncio.run.
    import threading

    outcome: dict[str, Any] = {}
    failure: list[BaseException] = []

    def worker() -> None:
        try:
            outcome["value"] = asyncio.run(call_mcp_tool_async(tool_name, arguments))
        except BaseException as error:  # propagate the original failure
            failure.append(error)

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    thread.join()
    if failure:
        raise failure[0]
    return outcome["value"]
