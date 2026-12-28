"""Regression tests for the 16-place detailed research shortlist (Iteration 2)."""
import ast
import importlib.util
import inspect
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "agents" / "travel_research_agent_v1.py"
WORKFLOW = ROOT / "orchestration" / "traveller_workflow_langgraph.py"
MCP_SERVER = ROOT / "mcp_server" / "server.py"

spec = importlib.util.spec_from_file_location("traveller_research_iteration2", AGENT)
agent = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(agent)


class ResearchShortlistIteration2Tests(unittest.TestCase):
    def test_agent_default_is_16_places_per_destination(self):
        self.assertEqual(agent.MAX_POIS_TO_ROUTE, 16)
        self.assertEqual(inspect.signature(agent.research_nearby_places).parameters["max_places"].default, 16)
        self.assertEqual(inspect.signature(agent.research_multiple_destinations).parameters["max_places_per_destination"].default, 16)

    def test_agent_still_caps_requested_shortlist_at_20(self):
        source = AGENT.read_text(encoding="utf-8")
        self.assertIn("if not 1 <= max_places <= 20:", source)
        self.assertIn("if not 1 <= max_places_per_destination <= 20:", source)

    def test_langgraph_direct_and_mcp_adapters_request_16(self):
        source = WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(source.count("max_places_per_destination=16"), 2)
        self.assertNotIn("max_places_per_destination=8", source)

    def test_mcp_tool_defaults_are_16(self):
        tree = ast.parse(MCP_SERVER.read_text(encoding="utf-8"))
        defaults = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for arg, default in zip(node.args.args[-len(node.args.defaults):], node.args.defaults):
                    if arg.arg in {"max_places", "max_places_per_destination"} and isinstance(default, ast.Constant):
                        defaults.setdefault(arg.arg, []).append(default.value)
        self.assertEqual(defaults.get("max_places"), [16, 16])
        self.assertEqual(defaults.get("max_places_per_destination"), [16, 16])


if __name__ == "__main__":
    unittest.main(verbosity=2)
