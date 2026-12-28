"""Deterministic tests for the MCP-enabled LangGraph workflow path.

These tests mock the MCP client boundary, so they do not start a subprocess or
call external travel providers. The MCP server's own stdio protocol is tested
separately by evaluations/test_mcp_protocol.py.
"""
from __future__ import annotations

import importlib
import json
import sys
import types
import unittest
from unittest.mock import patch

from evaluations.test_traveller_workflow_langgraph_offline import WorkflowHarness


WORKFLOW_MODULE = "orchestration.traveller_workflow_langgraph"


class MCPWorkflowIntegrationTests(unittest.TestCase):
    def run_mcp_workflow(self, harness, mcp_call, request="Plan a 3-day trip to Lucerne"):
        fake_modules = harness.modules()
        fake_client = types.ModuleType("mcp_server.client")
        fake_client.call_mcp_tool = mcp_call
        fake_package = types.ModuleType("mcp_server")
        fake_package.__path__ = []

        sys.modules.pop(WORKFLOW_MODULE, None)
        with patch.dict(
            sys.modules,
            {
                **fake_modules,
                "mcp_server": fake_package,
                "mcp_server.client": fake_client,
            },
        ), patch("time.sleep", harness.sleep):
            workflow = importlib.import_module(WORKFLOW_MODULE)
            return workflow.run_travel_workflow(request, use_mcp=True)

    def test_mcp_research_and_enrichment_are_used_in_successful_workflow(self):
        harness = WorkflowHarness()
        calls = []

        def mcp_call(tool_name, arguments):
            calls.append((tool_name, arguments))
            if tool_name == "travel_research_multiple":
                destinations = json.loads(arguments["destinations_json"])
                self.assertEqual(destinations, harness.destinations)
                self.assertEqual(arguments["search_radius_metres"], 25000)
                self.assertEqual(arguments["max_places_per_destination"], 16)
                return harness.completed_research()
            if tool_name == "visitor_access_enrichment":
                self.assertEqual(arguments["radius_metres"], 1500)
                research = json.loads(arguments["research_result_json"])
                return dict(
                    research,
                    visitor_access_enrichment={"status": "completed"},
                )
            self.fail(f"Unexpected MCP tool: {tool_name}")

        result = self.run_mcp_workflow(harness, mcp_call)

        self.assertEqual(result["status"], "completed")
        self.assertEqual(
            [name for name, _ in calls],
            ["travel_research_multiple", "visitor_access_enrichment"],
        )
        self.assertIn("planner", harness.events)
        self.assertIn("safety", harness.events)
        self.assertIn("validation", harness.events)
        self.assertEqual(
            result["research_result"]["visitor_access_enrichment"]["status"],
            "completed",
        )

    def test_mcp_enrichment_failure_preserves_research_and_continues(self):
        harness = WorkflowHarness()
        research = harness.completed_research()
        calls = []

        def mcp_call(tool_name, arguments):
            calls.append(tool_name)
            if tool_name == "travel_research_multiple":
                return research
            if tool_name == "visitor_access_enrichment":
                raise RuntimeError("simulated MCP enrichment outage")
            self.fail(f"Unexpected MCP tool: {tool_name}")

        result = self.run_mcp_workflow(harness, mcp_call)

        self.assertEqual(result["status"], "completed")
        self.assertIn("planner", harness.events)
        self.assertEqual(
            result["research_result"]["visitor_access_enrichment"]["status"],
            "failed",
        )
        self.assertIn(
            "simulated MCP enrichment outage",
            result["research_result"]["visitor_access_enrichment"]["error"],
        )

    def test_mcp_research_failure_stops_before_planning(self):
        harness = WorkflowHarness()

        def mcp_call(tool_name, arguments):
            self.assertEqual(tool_name, "travel_research_multiple")
            raise RuntimeError("simulated MCP research outage")

        result = self.run_mcp_workflow(harness, mcp_call)

        self.assertEqual(result["status"], "failed")
        self.assertNotIn("planner", harness.events)


if __name__ == "__main__":
    unittest.main()
