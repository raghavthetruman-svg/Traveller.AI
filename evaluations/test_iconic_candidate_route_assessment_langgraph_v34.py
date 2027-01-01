"""V3.4 integration tests for iconic-candidate route assessment in LangGraph."""
from __future__ import annotations

import importlib
import json
import sys
import types
import unittest
from unittest.mock import patch


WORKFLOW_MODULE = "orchestration.traveller_workflow_langgraph"


def module_with(name: str, **attrs):
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    return module


class IconicCandidateLangGraphV34Tests(unittest.TestCase):
    def setUp(self):
        sys.modules.pop(WORKFLOW_MODULE, None)
        fake_graph = module_with("langgraph.graph", END="__end__", START="__start__", StateGraph=object)
        fake_langgraph = module_with("langgraph")
        fake_langgraph.__path__ = []
        with patch.dict(sys.modules, {"langgraph": fake_langgraph, "langgraph.graph": fake_graph}):
            self.workflow = importlib.import_module(WORKFLOW_MODULE)

    def run_enrichment_node(self, *, use_mcp=False, enrichment_error=None,
                            assessment_error=None, candidates=None):
        original = {
            "research_status": "completed",
            "destination_results": [{
                "destination": {"name": "Lucerne", "latitude": 47.05,
                                "longitude": 8.30},
                "research": {"results": []},
            }],
            "results": [{"name": "Chapel Bridge"}],
            "iconic_candidates": candidates if candidates is not None else [{
                "name": "Remote landmark", "latitude": 47.10,
                "longitude": 8.35, "itinerary_eligible": False,
            }],
        }
        calls = []

        def enrich(research_result, radius_metres=1500):
            calls.append(("direct_enrichment", radius_metres))
            if enrichment_error:
                raise enrichment_error
            return dict(research_result, visitor_access_enrichment={"status": "completed"})

        def mcp_call(tool_name, arguments):
            calls.append((tool_name, arguments))
            if tool_name != "visitor_access_enrichment":
                raise AssertionError(tool_name)
            if enrichment_error:
                raise enrichment_error
            payload = json.loads(arguments["research_result_json"])
            return dict(payload, visitor_access_enrichment={"status": "completed"})

        def assess(research_result):
            calls.append(("route_assessment", len(research_result.get("iconic_candidates", []))))
            if assessment_error:
                raise assessment_error
            return {
                "status": "completed", "candidate_count": len(research_result.get("iconic_candidates", [])),
                "route_assessed_total": 1, "route_unavailable_total": 0,
                "deferred_total": 0, "itinerary_eligible_total": 0,
                "candidates": [{"name": "Remote landmark", "itinerary_eligible": False}],
                "warnings": [],
            }

        fake_enrichment = module_with(
            "agents.visitor_access_enrichment_agent_v1",
            enrich_research_result=enrich,
        )
        fake_assessor = module_with(
            "agents.iconic_candidate_route_assessor",
            assess_iconic_candidate_route_feasibility=assess,
        )
        fake_client = module_with("mcp_server.client", call_mcp_tool=mcp_call)
        fake_mcp = module_with("mcp_server")
        fake_mcp.__path__ = []
        modules = {
            "agents.visitor_access_enrichment_agent_v1": fake_enrichment,
            "agents.iconic_candidate_route_assessor": fake_assessor,
            "mcp_server": fake_mcp,
            "mcp_server.client": fake_client,
        }
        state = {"result": {"status": "running", "messages": []},
                 "research_result": original, "use_mcp": use_mcp}
        with patch.dict(sys.modules, modules):
            update = self.workflow._enrich_access(state)
        return update, calls, original

    def test_direct_path_runs_assessment_after_access_enrichment(self):
        update, calls, _ = self.run_enrichment_node()
        self.assertEqual([x[0] for x in calls], ["direct_enrichment", "route_assessment"])
        self.assertEqual(update["research_result"]["iconic_candidate_route_assessment"]["status"], "completed")
        self.assertEqual(update["result"]["iconic_candidate_route_assessment"]["itinerary_eligible_total"], 0)

    def test_mcp_path_runs_same_assessment_after_mcp_enrichment(self):
        update, calls, _ = self.run_enrichment_node(use_mcp=True)
        self.assertEqual([x[0] for x in calls], ["visitor_access_enrichment", "route_assessment"])
        self.assertEqual(update["research_result"]["visitor_access_enrichment"]["status"], "completed")
        self.assertIn("iconic_candidate_route_assessment", update["research_result"])

    def test_assessment_failure_is_warning_and_planning_continues(self):
        update, _, original = self.run_enrichment_node(
            assessment_error=RuntimeError("routing provider unavailable"))
        assessment = update["research_result"]["iconic_candidate_route_assessment"]
        self.assertEqual(assessment["status"], "failed")
        self.assertEqual(assessment["itinerary_eligible_total"], 0)
        self.assertEqual(update["next_step"], "planning")
        self.assertEqual(update["research_result"]["results"], original["results"])
        self.assertIn("routing provider unavailable", " ".join(assessment["warnings"]))

    def test_access_enrichment_failure_does_not_prevent_route_assessment(self):
        update, calls, _ = self.run_enrichment_node(
            enrichment_error=RuntimeError("access provider unavailable"))
        self.assertEqual([x[0] for x in calls], ["direct_enrichment", "route_assessment"])
        self.assertEqual(update["research_result"]["visitor_access_enrichment"]["status"], "failed")
        self.assertEqual(update["research_result"]["iconic_candidate_route_assessment"]["status"], "completed")
        self.assertEqual(update["next_step"], "planning")

    def test_empty_candidate_list_is_assessed_without_changing_normal_results(self):
        update, calls, original = self.run_enrichment_node(candidates=[])
        self.assertEqual(calls[-1], ("route_assessment", 0))
        self.assertEqual(update["research_result"]["iconic_candidate_route_assessment"]["candidate_count"], 0)
        self.assertEqual(update["research_result"]["results"], original["results"])

    def test_assessment_does_not_replace_or_merge_iconic_candidates(self):
        candidates = [{"name": "Iconic site", "latitude": 47.1, "longitude": 8.4}]
        update, _, _ = self.run_enrichment_node(candidates=candidates)
        self.assertEqual(update["research_result"]["iconic_candidates"], candidates)
        self.assertEqual(update["research_result"]["results"], [{"name": "Chapel Bridge"}])


if __name__ == "__main__":
    unittest.main()
