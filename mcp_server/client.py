"""Resilient synchronous adapter for the local Traveller.AI MCP stdio server."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from langsmith import traceable

logger = logging.getLogger("traveller_ai.mcp.client")


def _env_float(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
        return value if value > 0 else default
    except (TypeError, ValueError):
        logger.warning("Invalid %s; using default %s", name, default)
        return default


def _env_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
        return value if value >= 1 else default
    except (TypeError, ValueError):
        logger.warning("Invalid %s; using default %s", name, default)
        return default


@dataclass(frozen=True)
class MCPClientConfig:
    startup_timeout: float = 15.0
    initialize_timeout: float = 15.0
    discovery_timeout: float = 10.0
    tool_timeout: float = 120.0
    overall_timeout: float = 180.0
    sync_bridge_timeout: float = 190.0
    max_attempts: int = 2
    retry_backoff: float = 0.5

    @classmethod
    def from_environment(cls) -> "MCPClientConfig":
        return cls(
            startup_timeout=_env_float("TRAVELLER_MCP_STARTUP_TIMEOUT_SECONDS", 15),
            initialize_timeout=_env_float("TRAVELLER_MCP_INITIALIZE_TIMEOUT_SECONDS", 15),
            discovery_timeout=_env_float("TRAVELLER_MCP_DISCOVERY_TIMEOUT_SECONDS", 10),
            tool_timeout=_env_float("TRAVELLER_MCP_TOOL_TIMEOUT_SECONDS", 120),
            overall_timeout=_env_float("TRAVELLER_MCP_OVERALL_TIMEOUT_SECONDS", 180),
            sync_bridge_timeout=_env_float("TRAVELLER_MCP_SYNC_BRIDGE_TIMEOUT_SECONDS", 190),
            max_attempts=_env_int("TRAVELLER_MCP_MAX_ATTEMPTS", 2),
            retry_backoff=max(0.0, _env_float("TRAVELLER_MCP_RETRY_BACKOFF_SECONDS", 0.5)),
        )


class MCPClientError(RuntimeError):
    category = "mcp_error"
    retryable = False


class MCPStartupError(MCPClientError):
    category = "server_startup"


class MCPInitializationError(MCPClientError):
    category = "initialization"


class MCPDiscoveryError(MCPClientError):
    category = "tool_discovery"


class MCPToolError(MCPClientError):
    category = "tool_execution"


class MCPConnectionError(MCPClientError):
    category = "connection"
    retryable = True


class MCPTimeoutError(MCPClientError, TimeoutError):
    category = "timeout"
    retryable = True


class MCPSyncBridgeTimeoutError(MCPTimeoutError):
    category = "sync_bridge_timeout"


def _decode_tool_result(result: Any) -> dict[str, Any]:
    payload = getattr(result, "structured_content", None)
    if not isinstance(payload, dict):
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


async def _call_once(tool_name: str, arguments: dict[str, Any], config: MCPClientConfig) -> dict[str, Any]:
    server = StdioServerParameters(command=sys.executable, args=["-m", "mcp_server.server"], env=None)
    manager = stdio_client(server)
    try:
        try:
            read_stream, write_stream = await asyncio.wait_for(
                manager.__aenter__(), timeout=config.startup_timeout
            )
        except asyncio.TimeoutError as exc:
            raise MCPStartupError(f"MCP server startup exceeded {config.startup_timeout:.1f}s.") from exc
        except Exception as exc:
            raise MCPStartupError(f"MCP server failed to start: {type(exc).__name__}: {exc}") from exc

        session = ClientSession(read_stream, write_stream)
        try:
            try:
                await asyncio.wait_for(session.__aenter__(), timeout=config.initialize_timeout)
                await asyncio.wait_for(session.initialize(), timeout=config.initialize_timeout)
            except asyncio.TimeoutError as exc:
                raise MCPInitializationError(
                    f"MCP initialization exceeded {config.initialize_timeout:.1f}s."
                ) from exc
            except Exception as exc:
                raise MCPInitializationError(
                    f"MCP initialization failed: {type(exc).__name__}: {exc}"
                ) from exc
            try:
                available = await asyncio.wait_for(session.list_tools(), timeout=config.discovery_timeout)
            except asyncio.TimeoutError as exc:
                raise MCPDiscoveryError(
                    f"MCP tool discovery exceeded {config.discovery_timeout:.1f}s."
                ) from exc
            except Exception as exc:
                raise MCPDiscoveryError(
                    f"MCP tool discovery failed: {type(exc).__name__}: {exc}"
                ) from exc
            names = {tool.name for tool in available.tools}
            if tool_name not in names:
                raise MCPDiscoveryError(
                    f"MCP server does not expose '{tool_name}'. Available tools: "
                    + ", ".join(sorted(names))
                )
            try:
                response = await asyncio.wait_for(
                    session.call_tool(tool_name, arguments=arguments), timeout=config.tool_timeout
                )
            except asyncio.TimeoutError as exc:
                raise MCPTimeoutError(
                    f"MCP tool '{tool_name}' exceeded {config.tool_timeout:.1f}s."
                ) from exc
            return _decode_tool_result(response)
        finally:
            await session.__aexit__(None, None, None)
    finally:
        await manager.__aexit__(None, None, None)


async def call_mcp_tool_async(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    config: MCPClientConfig | None = None,
    sleep: Callable[[float], Any] = asyncio.sleep,
) -> dict[str, Any]:
    """Call one MCP tool with stage deadlines and bounded transient retries."""
    if not isinstance(tool_name, str) or not tool_name.strip():
        raise ValueError("tool_name must be a non-empty string.")
    if not isinstance(arguments, dict):
        raise TypeError("arguments must be a dictionary.")
    config = config or MCPClientConfig.from_environment()
    started = time.monotonic()
    last_error: MCPClientError | None = None
    # Multi-destination research is an expensive, read-only aggregate operation.
    # Replaying the entire request after a long timeout repeats all prior work.
    # Keep one bounded attempt; callers can explicitly retry from the UI.
    attempt_limit = 1 if tool_name == "travel_research_multiple" else config.max_attempts

    for attempt in range(1, attempt_limit + 1):
        remaining = config.overall_timeout - (time.monotonic() - started)
        if remaining <= 0:
            raise MCPTimeoutError(f"Overall MCP deadline of {config.overall_timeout:.1f}s was exceeded.")
        try:
            result = await asyncio.wait_for(
                _call_once(tool_name, arguments, config), timeout=remaining
            )
            logger.info("MCP completed tool=%s attempt=%d elapsed_seconds=%.3f",
                        tool_name, attempt, time.monotonic() - started)
            return result
        except asyncio.TimeoutError as exc:
            last_error = MCPTimeoutError(
                f"Overall MCP deadline of {config.overall_timeout:.1f}s was exceeded."
            )
            last_error.__cause__ = exc
        except MCPClientError as exc:
            last_error = exc
            if not exc.retryable:
                logger.warning("MCP failed tool=%s category=%s retryable=false", tool_name, exc.category)
                raise
        logger.warning("MCP attempt failed tool=%s category=%s attempt=%d/%d",
                       tool_name, last_error.category, attempt, attempt_limit)
        if attempt < attempt_limit:
            delay = config.retry_backoff * (2 ** (attempt - 1))
            if config.overall_timeout - (time.monotonic() - started) <= delay:
                break
            await sleep(delay)

    assert last_error is not None
    logger.error("MCP exhausted tool=%s category=%s attempts=%d elapsed_seconds=%.3f",
                 tool_name, last_error.category, attempt_limit, time.monotonic() - started)
    raise last_error


@traceable(name="MCP tool call", run_type="tool")
def call_mcp_tool(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Synchronous workflow adapter; event-loop bridge has a hard join bound."""
    config = MCPClientConfig.from_environment()
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(call_mcp_tool_async(tool_name, arguments, config=config))

    outcome: dict[str, Any] = {}
    failure: list[BaseException] = []

    def worker() -> None:
        try:
            outcome["value"] = asyncio.run(call_mcp_tool_async(tool_name, arguments, config=config))
        except BaseException as exc:
            failure.append(exc)

    thread = threading.Thread(target=worker, name="traveller-mcp-sync-bridge", daemon=True)
    thread.start()
    thread.join(timeout=config.sync_bridge_timeout)
    if thread.is_alive():
        # Python cannot safely terminate a running thread. The daemon worker is
        # bounded by the async overall deadline and cannot block process exit.
        raise MCPSyncBridgeTimeoutError(
            f"MCP synchronous bridge exceeded {config.sync_bridge_timeout:.1f}s."
        )
    if failure:
        raise failure[0]
    if "value" not in outcome:
        raise MCPClientError("MCP synchronous bridge returned no result.")
    return outcome["value"]
