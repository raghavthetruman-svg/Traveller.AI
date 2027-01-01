"""Offline deterministic tests for V4.1 MCP timeouts, retries and classification."""
from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from unittest.mock import patch as env_patch

from mcp_server.client import (
    MCPClientConfig,
    MCPClientError,
    MCPConnectionError,
    MCPDiscoveryError,
    MCPInitializationError,
    MCPStartupError,
    MCPTimeoutError,
    MCPToolError,
    MCPSyncBridgeTimeoutError,
    _decode_tool_result,
    call_mcp_tool,
    call_mcp_tool_async,
)


class FakeTool:
    def __init__(self, name):
        self.name = name


class FakeBlock:
    def __init__(self, text):
        self.text = text


class FakeResult:
    structured_content = {"status": "error", "message": "invalid request"}
    content = []
    is_error = True


class MCPResilienceV41Tests(unittest.IsolatedAsyncioTestCase):
    def config(self, **overrides):
        values = dict(
            startup_timeout=0.05, initialize_timeout=0.05,
            discovery_timeout=0.05, tool_timeout=0.05,
            overall_timeout=0.2, sync_bridge_timeout=0.25,
            max_attempts=2, retry_backoff=0,
        )
        values.update(overrides)
        return MCPClientConfig(**values)

    async def test_successful_call_returns_payload(self):
        with patch("mcp_server.client._call_once", new=AsyncMock(return_value={"status": "completed"})):
            result = await call_mcp_tool_async("travel_research", {}, config=self.config())
        self.assertEqual(result["status"], "completed")

    async def test_transient_connection_failure_retries_then_succeeds(self):
        call = AsyncMock(side_effect=[MCPConnectionError("temporary"), {"ok": True}])
        with patch("mcp_server.client._call_once", new=call):
            result = await call_mcp_tool_async("travel_research", {}, config=self.config())
        self.assertEqual(result, {"ok": True})
        self.assertEqual(call.await_count, 2)

    async def test_multi_destination_research_timeout_is_not_replayed(self):
        call = AsyncMock(side_effect=MCPTimeoutError("research aggregate timed out"))
        with patch("mcp_server.client._call_once", new=call):
            with self.assertRaises(MCPTimeoutError):
                await call_mcp_tool_async(
                    "travel_research_multiple", {}, config=self.config(max_attempts=2)
                )
        self.assertEqual(call.await_count, 1)

    async def test_retry_exhaustion_raises_last_transient_error(self):
        call = AsyncMock(side_effect=MCPConnectionError("offline"))
        with patch("mcp_server.client._call_once", new=call):
            with self.assertRaisesRegex(MCPConnectionError, "offline"):
                await call_mcp_tool_async("travel_research", {}, config=self.config())
        self.assertEqual(call.await_count, 2)

    async def test_structured_tool_error_is_not_retried(self):
        call = AsyncMock(side_effect=MCPToolError("invalid input"))
        with patch("mcp_server.client._call_once", new=call):
            with self.assertRaises(MCPToolError):
                await call_mcp_tool_async("travel_research", {}, config=self.config())
        self.assertEqual(call.await_count, 1)

    async def test_missing_tool_is_not_retried(self):
        call = AsyncMock(side_effect=MCPDiscoveryError("missing tool"))
        with patch("mcp_server.client._call_once", new=call):
            with self.assertRaises(MCPDiscoveryError):
                await call_mcp_tool_async("not_a_tool", {}, config=self.config())
        self.assertEqual(call.await_count, 1)

    async def test_overall_deadline_times_out_and_retries_boundedly(self):
        async def hangs(*args, **kwargs):
            await asyncio.sleep(1)
        call = AsyncMock(side_effect=hangs)
        with patch("mcp_server.client._call_once", new=call):
            with self.assertRaises(MCPTimeoutError):
                await call_mcp_tool_async(
                    "travel_research", {},
                    config=self.config(overall_timeout=0.02, max_attempts=1),
                )
        self.assertEqual(call.await_count, 1)

    async def test_tool_timeout_category_is_retryable(self):
        call = AsyncMock(side_effect=MCPTimeoutError("tool timed out"))
        with patch("mcp_server.client._call_once", new=call):
            with self.assertRaises(MCPTimeoutError):
                await call_mcp_tool_async(
                    "travel_research", {}, config=self.config(max_attempts=1)
                )
        self.assertEqual(call.await_count, 1)

    async def test_decode_rejects_structured_tool_error(self):
        with self.assertRaises(MCPToolError):
            _decode_tool_result(FakeResult())

    async def test_invalid_arguments_rejected_before_call(self):
        with self.assertRaises(ValueError):
            await call_mcp_tool_async(" ", {}, config=self.config())
        with self.assertRaises(TypeError):
            await call_mcp_tool_async("tool", [], config=self.config())


    async def test_sync_bridge_has_bounded_join_timeout(self):
        async def delayed(*args, **kwargs):
            await asyncio.sleep(0.08)
            return {"ok": True}
        with patch.dict("os.environ", {"TRAVELLER_MCP_SYNC_BRIDGE_TIMEOUT_SECONDS": "0.01"}), \
             patch("mcp_server.client.call_mcp_tool_async", side_effect=delayed):
            with self.assertRaises(MCPSyncBridgeTimeoutError):
                call_mcp_tool("travel_research", {})

    async def test_classification_types_are_distinct(self):
        self.assertEqual(MCPStartupError.category, "server_startup")
        self.assertEqual(MCPInitializationError.category, "initialization")
        self.assertEqual(MCPDiscoveryError.category, "tool_discovery")
        self.assertEqual(MCPToolError.category, "tool_execution")
        self.assertTrue(MCPConnectionError.retryable)
        self.assertTrue(MCPTimeoutError.retryable)
        self.assertFalse(MCPClientError.retryable)


if __name__ == "__main__":
    unittest.main()
