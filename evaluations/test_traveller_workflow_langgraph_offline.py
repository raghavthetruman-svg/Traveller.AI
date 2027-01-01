"""Offline orchestration tests. All agent and provider calls are mocked."""
from __future__ import annotations

import importlib
import sys
import types
import unittest
from unittest.mock import Mock, patch


WORKFLOW_MODULE = "orchestration.traveller_workflow_langgraph"


def module_with(name, **attributes):
    module = types.ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


class WorkflowHarness:
    def __init__(self, *, request_result=None, destinations=None, skipped=None,
                 research_results=None, plan_result=None, enrichment_error=False,
                 route_error=False, transfer_error=False, planner_error=None,
                 preparation_error=None, knowledge_result=None,
                 knowledge_error=None):
        self.events = []
        self.request_result = request_result or {
            "status": "identified",
            "request_completeness": "complete",
            "clarifications_required": [],
            "verified_cities": [],
            "verified_countries": [],
            "trip_details": {"budget": {"amount": 100000, "currency": "INR"}},
        }
        self.destinations = destinations if destinations is not None else [
            {"name": "Lucerne", "country_name": "Switzerland", "country_code": "CH",
             "destination_scope": "city", "latitude": 47.05, "longitude": 8.30}
        ]
        self.skipped = skipped or []
        self.preparation_error = preparation_error
        self.research_results = list(research_results or [self.completed_research()])
        self.plan_result = plan_result or {"itinerary": [], "planning_warnings": []}
        self.enrichment_error = enrichment_error
        self.route_error = route_error
        self.transfer_error = transfer_error
        self.planner_error = planner_error
        self.knowledge_result = knowledge_result if knowledge_result is not None else {
            "success": True,
            "status": "completed",
            "result_count": 1,
            "results": [{
                "source_title": "Swiss travel basics",
                "knowledge_category": "destination_guide",
                "content": "Swiss local transport is commonly integrated across rail and bus networks."
            }]
        }
        self.knowledge_error = knowledge_error
        self.planner_kwargs = None
        self.research_calls = 0
        self.sleep = Mock()

    @staticmethod
    def completed_research(name="Lucerne", code="CH"):
        destination = {"name": name, "display_name": f"{name}, Switzerland",
                       "country_code": code, "country_name": "Switzerland",
                       "latitude": 47.05, "longitude": 8.30}
        return {
            "research_status": "completed", "destinations_requested": 1,
            "destinations_researched": 1, "destinations_failed": 0,
            "failed_destinations": [],
            "destination_results": [{"destination": destination,
                                      "research": {"places_discovered": 1,
                                                   "places_compared": 1,
                                                   "results": [],
                                                   "accessibility_summary": {}}}],
            "places_discovered_total": 1, "places_compared_total": 1,
            "accessibility_summary": {}, "results": [],
        }

    def modules(self):
        # Use the real destination-aware retrieval planner with the mocked
        # knowledge service below. This keeps the offline workflow test aligned
        # with the production import path while avoiding database/provider calls.
        destination_aware_module = importlib.import_module(
            "rag.destination_aware_retrieval"
        )

        def analyse(text):
            self.events.append("request")
            return self.request_result

        def build(_request):
            self.events.append("destination_preparation")
            if self.preparation_error:
                raise self.preparation_error
            return self.destinations, self.skipped

        def next_research_result(destinations, event_name):
            self.events.append(event_name)
            self.research_calls += 1
            if self.research_calls > len(self.research_results):
                return self.research_results[-1]
            return self.research_results[self.research_calls - 1]

        def research(destinations, **kwargs):
            return next_research_result(destinations, "research")

        def call_mcp_tool(tool_name, arguments):
            if tool_name == "travel_research_multiple":
                import json
                destinations = json.loads(arguments["destinations_json"])
                return next_research_result(destinations, "mcp_research")
            if tool_name == "visitor_access_enrichment":
                import json
                research_result = json.loads(arguments["research_result_json"])
                self.events.append("mcp_enrichment")
                if self.enrichment_error:
                    raise RuntimeError("mock enrichment outage")
                return dict(research_result, visitor_access_enrichment={"status": "completed"})
            raise AssertionError(f"Unexpected MCP tool: {tool_name}")

        def enrich(research_result, **kwargs):
            self.events.append("enrichment")
            if self.enrichment_error:
                raise RuntimeError("mock enrichment outage")
            return dict(research_result, visitor_access_enrichment={"status": "completed"})

        def create(travel_request_result, research_result, **kwargs):
            self.events.append("planner")
            self.planner_kwargs = dict(kwargs)
            if self.planner_error:
                raise RuntimeError(self.planner_error)
            return dict(self.plan_result)

        def knowledge_service_factory():
            if self.knowledge_error:
                raise RuntimeError("mock RAG outage")

            class FakeTravelKnowledgeService:
                def search(inner_self, query, top_k=5, destination=None,
                           country=None, include_region_cities=False):
                    self.events.append(("rag_retrieval", destination, country,
                                        include_region_cities))
                    if isinstance(self.knowledge_result, Exception):
                        raise self.knowledge_result
                    return self.knowledge_result

            return FakeTravelKnowledgeService()

        def safety(plan):
            self.events.append("safety")
            return plan

        def sequential(plan_result, research_result):
            self.events.append("sequential_routes")
            if self.route_error:
                raise RuntimeError("mock route outage")
            return plan_result

        def transfers(plan_result, research_result, travel_request_result):
            self.events.append("intercity_transfers")
            if self.transfer_error:
                raise RuntimeError("mock transfer outage")
            return plan_result

        def validate(plan, **kwargs):
            self.events.append("validation")
            return plan

        return {
            "agents": module_with("agents"),
            "tools": module_with("tools"),
            "mcp_server": module_with("mcp_server"),
            "mcp_server.client": module_with(
                "mcp_server.client", call_mcp_tool=call_mcp_tool),
            "agents.travel_request_agent_v1": module_with(
                "agents.travel_request_agent_v1", analyse_travel_request=analyse),
            "tools.research_destination_builder": module_with(
                "tools.research_destination_builder", build_research_destinations=build),
            "tools.retry_cooldown": module_with(
                "tools.retry_cooldown", retry_cooldown_seconds=lambda *_a, **_k: 0),
            "agents.travel_research_agent_v1": module_with(
                "agents.travel_research_agent_v1",
                research_multiple_destinations=research,
                calculate_sequential_itinerary_routes=sequential,
                calculate_intercity_transfers=transfers),
            "agents.visitor_access_enrichment_agent_v1": module_with(
                "agents.visitor_access_enrichment_agent_v1",
                enrich_research_result=enrich),
            "agents.budget_itinerary_agent_v1": module_with(
                "agents.budget_itinerary_agent_v1",
                create_travel_plan=create,
                apply_pre_route_safety_adjustments=safety,
                validate_route_aware_itinerary=validate),
            "rag": module_with("rag"),
            "rag.travel_knowledge_service": module_with(
                "rag.travel_knowledge_service",
                TravelKnowledgeService=knowledge_service_factory),
            "rag.destination_aware_retrieval": destination_aware_module,
        }


class TravellerWorkflowOfflineTests(unittest.TestCase):
    def run_with_harness(self, harness, request="Plan a 3-day trip to Lucerne", *,
                         use_mcp=False, use_rag=False):
        fake_modules = harness.modules()
        # Force a fresh import so each test gets the intended fake modules.
        sys.modules.pop(WORKFLOW_MODULE, None)
        with patch.dict(sys.modules, fake_modules), patch(
            "time.sleep", harness.sleep
        ):
            workflow = importlib.import_module(WORKFLOW_MODULE)
            result = workflow.run_travel_workflow(
                request, use_mcp=use_mcp, use_rag=use_rag
            )
        return result

    def test_empty_request_stops_before_agents(self):
        harness = WorkflowHarness()
        result = self.run_with_harness(harness, "   ")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["stage"], "input_validation")
        self.assertEqual(harness.events, [])

    def test_request_clarification_stops_before_research(self):
        request = {"status": "identified", "request_completeness": "needs_clarification",
                   "clarifications_required": ["Please provide dates." ]}
        harness = WorkflowHarness(request_result=request)
        result = self.run_with_harness(harness)
        self.assertEqual(result["status"], "needs_clarification")
        self.assertNotIn("research", harness.events)
        self.assertNotIn("planner", harness.events)

    def test_destination_preparation_failure_returns_clarification(self):
        error_message = (
            "No uniquely verified cities with coordinates were available "
            "for destination research."
        )
        harness = WorkflowHarness(
            preparation_error=RuntimeError(error_message)
        )
        result = self.run_with_harness(
            harness, "Plan a week in Switzerland"
        )
        self.assertEqual(result["status"], "needs_clarification")
        self.assertTrue(result["clarifications_required"])
        self.assertIn(
            error_message,
            result["clarifications_required"][0]
        )
        self.assertNotIn("research", harness.events)
        self.assertNotIn("planner", harness.events)

    def test_skipped_destination_stops_instead_of_planning_partial_trip(self):
        harness = WorkflowHarness(skipped=[{"destination": "Interlaken",
                                            "reason": "coordinates missing"}])
        result = self.run_with_harness(harness)
        self.assertEqual(result["status"], "needs_clarification")
        self.assertEqual(result["stage"], "destination_preparation")
        self.assertEqual(harness.events, ["request", "destination_preparation"])

    def test_successful_workflow_runs_agents_in_order(self):
        harness = WorkflowHarness()
        result = self.run_with_harness(harness)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(harness.events, [
            "request", "destination_preparation", "research", "enrichment",
            "planner", "safety", "sequential_routes", "intercity_transfers",
            "validation",
        ])

    def test_enrichment_failure_does_not_discard_core_research(self):
        harness = WorkflowHarness(enrichment_error=True)
        result = self.run_with_harness(harness)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["research_result"]["visitor_access_enrichment"]["status"], "failed")
        self.assertIn("planner", harness.events)

    def test_route_and_transfer_failures_become_warnings(self):
        harness = WorkflowHarness(route_error=True, transfer_error=True)
        result = self.run_with_harness(harness)
        self.assertEqual(result["status"], "completed")
        warnings = result["plan_result"]["planning_warnings"]
        self.assertEqual(len(warnings), 2)
        self.assertTrue(any("Sequential routing" in item for item in warnings))
        self.assertTrue(any("Intercity transfer" in item for item in warnings))

    def test_planner_failure_stops_workflow(self):
        harness = WorkflowHarness(planner_error="mock planner failure")
        result = self.run_with_harness(harness)
        self.assertEqual(result["status"], "failed")
        self.assertIn("mock planner failure", result["error"])
        self.assertNotIn("validation", harness.events)

    def test_research_retry_preserves_first_pass_success_and_retries_failed_city(self):
        first = WorkflowHarness.completed_research()
        first["research_status"] = "partial"
        first["destinations_requested"] = 2
        first["destinations_failed"] = 1
        first["failed_destinations"] = [{"name": "Interlaken", "display_name": "Interlaken, Switzerland",
                                          "country_code": "CH", "error_type": "RuntimeError",
                                          "error": "temporary mock outage"}]
        first["destination_results"].append({
            "destination": {"name": "Lucerne", "display_name": "Lucerne, Switzerland",
                            "country_code": "CH", "country_name": "Switzerland",
                            "latitude": 47.05, "longitude": 8.30},
            "research": {"places_discovered": 1, "places_compared": 1,
                         "results": [], "accessibility_summary": {}}
        })
        # Correct first-pass result has one success; retry result has the other.
        first["destination_results"] = first["destination_results"][:1]
        retry = WorkflowHarness.completed_research("Interlaken", "CH")
        retry["destinations_requested"] = 1
        harness = WorkflowHarness(
            destinations=[
                {"name": "Lucerne", "country_name": "Switzerland", "country_code": "CH",
                 "latitude": 47.05, "longitude": 8.30},
                {"name": "Interlaken", "country_name": "Switzerland", "country_code": "CH",
                 "latitude": 46.68, "longitude": 7.86},
            ],
            research_results=[first, retry],
        )
        result = self.run_with_harness(harness)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(harness.research_calls, 2)
        self.assertEqual(result["research_result"]["destinations_researched"], 2)
        self.assertEqual(result["research_result"]["destinations_failed"], 0)

    def test_mcp_enabled_retry_uses_mcp_for_initial_and_failed_destination_calls(self):
        first = WorkflowHarness.completed_research()
        first["research_status"] = "partial"
        first["destinations_requested"] = 2
        first["destinations_failed"] = 1
        first["failed_destinations"] = [{
            "name": "Interlaken",
            "display_name": "Interlaken, Switzerland",
            "country_code": "CH",
            "error_type": "RuntimeError",
            "error": "temporary mock outage",
        }]
        retry = WorkflowHarness.completed_research("Interlaken", "CH")
        harness = WorkflowHarness(
            destinations=[
                {"name": "Lucerne", "country_name": "Switzerland", "country_code": "CH",
                 "latitude": 47.05, "longitude": 8.30},
                {"name": "Interlaken", "country_name": "Switzerland", "country_code": "CH",
                 "latitude": 46.68, "longitude": 7.86},
            ],
            research_results=[first, retry],
        )

        result = self.run_with_harness(harness, use_mcp=True)

        self.assertEqual(result["status"], "completed")
        self.assertEqual(harness.research_calls, 2)
        self.assertEqual(harness.events.count("mcp_research"), 2)
        self.assertNotIn("research", harness.events)
        self.assertEqual(result["research_result"]["destinations_researched"], 2)
        self.assertEqual(result["research_result"]["destinations_failed"], 0)

    def test_mcp_disabled_retry_uses_direct_agent(self):
        first = WorkflowHarness.completed_research()
        first["research_status"] = "partial"
        first["destinations_requested"] = 2
        first["destinations_failed"] = 1
        first["failed_destinations"] = [{
            "name": "Interlaken",
            "display_name": "Interlaken, Switzerland",
            "country_code": "CH",
            "error_type": "RuntimeError",
            "error": "temporary mock outage",
        }]
        retry = WorkflowHarness.completed_research("Interlaken", "CH")
        harness = WorkflowHarness(
            destinations=[
                {"name": "Lucerne", "country_name": "Switzerland", "country_code": "CH",
                 "latitude": 47.05, "longitude": 8.30},
                {"name": "Interlaken", "country_name": "Switzerland", "country_code": "CH",
                 "latitude": 46.68, "longitude": 7.86},
            ],
            research_results=[first, retry],
        )

        result = self.run_with_harness(harness, use_mcp=False)

        self.assertEqual(result["status"], "completed")
        self.assertEqual(harness.research_calls, 2)
        self.assertEqual(harness.events.count("research"), 2)
        self.assertNotIn("mcp_research", harness.events)
        self.assertEqual(result["research_result"]["destinations_researched"], 2)

    def test_successful_rag_passages_are_passed_to_planner(self):
        harness = WorkflowHarness()
        result = self.run_with_harness(harness, use_rag=True)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(sum(1 for event in harness.events if isinstance(event, tuple) and event[0] == "rag_retrieval"), 2)
        actual_context = harness.planner_kwargs["travel_knowledge_context"]
        original_results = harness.knowledge_result["results"]

        # V4.0 deliberately annotates each passage with the retrieval scope
        # (city, region, or country). Verify that the original passage content
        # is preserved while the new provenance field is added.
        self.assertEqual(len(actual_context), len(original_results))
        for actual, original in zip(actual_context, original_results):
            self.assertEqual(
                {key: value for key, value in actual.items()
                 if key != "retrieval_scope"},
                original,
            )
            self.assertIn(actual.get("retrieval_scope"), {"city", "region", "country"})

    def test_disabled_rag_does_not_pass_context_to_planner(self):
        harness = WorkflowHarness()
        result = self.run_with_harness(harness, use_rag=False)
        self.assertEqual(result["status"], "completed")
        self.assertNotIn("travel_knowledge_context", harness.planner_kwargs)
        self.assertFalse(any(isinstance(event, tuple) and event[0] == "rag_retrieval" for event in harness.events))

    def test_empty_rag_results_continue_without_context(self):
        harness = WorkflowHarness(knowledge_result={
            "success": True, "status": "completed", "result_count": 0, "results": []
        })
        result = self.run_with_harness(harness, use_rag=True)
        self.assertEqual(result["status"], "completed")
        self.assertNotIn("travel_knowledge_context", harness.planner_kwargs)

    def test_rag_failure_continues_without_context(self):
        harness = WorkflowHarness(knowledge_error=True)
        result = self.run_with_harness(harness, use_rag=True)
        self.assertEqual(result["status"], "completed")
        self.assertNotIn("travel_knowledge_context", harness.planner_kwargs)
        self.assertTrue(any(
            "retrieval was unavailable" in item
            for item in result.get("warnings", [])
        ))

    def test_unmatched_research_failure_does_not_reach_planner(self):
        first = WorkflowHarness.completed_research()
        first["research_status"] = "partial"
        first["destinations_requested"] = 2
        first["destinations_failed"] = 1
        first["failed_destinations"] = [{"name": "Unknown City", "country_code": "XX",
                                          "error_type": "RuntimeError", "error": "outage"}]
        harness = WorkflowHarness(research_results=[first])
        result = self.run_with_harness(harness)
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("planner", harness.events)


    def test_destination_integrity_rejects_origin_substitution(self):
        from orchestration.traveller_workflow import _check_destination_integrity
        result = {"extracted_destinations": [{"name": "Chennai", "entity_type": "city"}]}
        questions = _check_destination_integrity(result, "Goa", "Chennai")
        self.assertTrue(questions)
        self.assertIn("starting city", questions[0].lower())

    def test_destination_integrity_accepts_requested_region_name(self):
        from orchestration.traveller_workflow import _check_destination_integrity
        result = {"extracted_destinations": [{"name": "Goa", "entity_type": "region"}]}
        self.assertEqual(_check_destination_integrity(result, "Goa", "Chennai"), [])

    def test_destination_integrity_accepts_country_as_city_context(self):
        from orchestration.traveller_workflow import _check_destination_integrity
        result = {"extracted_destinations": [
            {"name": "Switzerland", "entity_type": "country"},
            {"name": "Lucerne", "entity_type": "city", "country_context": "Switzerland"},
            {"name": "Interlaken", "entity_type": "city", "country_context": "Switzerland"},
        ]}
        self.assertEqual(_check_destination_integrity(result, "Lucerne and Interlaken", "Chennai"), [])

    def test_destination_integrity_rejects_unrequested_extra_place(self):
        from orchestration.traveller_workflow import _check_destination_integrity
        result = {"extracted_destinations": [{"name": "Goa"}, {"name": "Chennai"}]}
        questions = _check_destination_integrity(result, "Goa", "Chennai")
        self.assertTrue(questions)

if __name__ == "__main__":
    unittest.main(verbosity=2)


class TravellerLangGraphStructureTests(unittest.TestCase):
    def test_graph_has_separate_orchestration_stages(self):
        from orchestration.traveller_workflow_langgraph import build_traveller_workflow_graph
        graph = build_traveller_workflow_graph()
        node_names = set(graph.get_graph().nodes)
        expected = {
            "initialise", "analyse_request", "prepare_destinations",
            "research_destinations", "enrich_access", "create_itinerary",
            "route_and_validate",
        }
        self.assertTrue(expected.issubset(node_names))


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TravellerWorkflowPreparationTests(unittest.TestCase):
    """Tests for the two-phase hub-review workflow API."""

    def run_preparation(self, harness):
        fake_modules = harness.modules()
        sys.modules.pop(WORKFLOW_MODULE, None)
        with patch.dict(sys.modules, fake_modules), patch("time.sleep", harness.sleep):
            workflow = importlib.import_module(WORKFLOW_MODULE)
            return workflow.prepare_travel_workflow(
                "Plan a 3-day trip to Switzerland", use_mcp=True, use_rag=True
            )

    def test_preparation_returns_verified_hubs_without_research(self):
        harness = WorkflowHarness()
        preparation = self.run_preparation(harness)
        self.assertEqual(preparation["status"], "ready_for_hub_review")
        self.assertEqual(preparation["destinations"], harness.destinations)
        self.assertEqual(harness.events, ["request", "destination_preparation"])
        self.assertNotIn("research", harness.events)
        self.assertNotIn("mcp_research", harness.events)

    def test_preparation_failure_does_not_return_resumable_state(self):
        harness = WorkflowHarness(preparation_error=RuntimeError("No verified hubs"))
        preparation = self.run_preparation(harness)
        self.assertEqual(preparation["status"], "needs_clarification")
        self.assertIsNone(preparation["prepared_state"])
        self.assertNotIn("research", harness.events)

    def test_completion_rejects_empty_selection(self):
        harness = WorkflowHarness()
        preparation = self.run_preparation(harness)
        fake_modules = harness.modules()
        sys.modules.pop(WORKFLOW_MODULE, None)
        with patch.dict(sys.modules, fake_modules):
            workflow = importlib.import_module(WORKFLOW_MODULE)
            with self.assertRaisesRegex(ValueError, "at least one"):
                workflow.complete_travel_workflow(preparation["prepared_state"], [])

    def test_completion_rejects_hub_not_in_preparation(self):
        harness = WorkflowHarness()
        preparation = self.run_preparation(harness)
        fake_modules = harness.modules()
        sys.modules.pop(WORKFLOW_MODULE, None)
        with patch.dict(sys.modules, fake_modules):
            workflow = importlib.import_module(WORKFLOW_MODULE)
            tampered = dict(harness.destinations[0], latitude=0.0)
            with self.assertRaisesRegex(ValueError, "not part of the verified"):
                workflow.complete_travel_workflow(
                    preparation["prepared_state"], [tampered]
                )

    def test_completion_accepts_verified_selection_and_runs_mcp(self):
        harness = WorkflowHarness()
        preparation = self.run_preparation(harness)
        fake_modules = harness.modules()
        sys.modules.pop(WORKFLOW_MODULE, None)
        with patch.dict(sys.modules, fake_modules), patch("time.sleep", harness.sleep):
            workflow = importlib.import_module(WORKFLOW_MODULE)
            result = workflow.complete_travel_workflow(
                preparation["prepared_state"], preparation["destinations"]
            )
        self.assertEqual(result["status"], "completed")
        self.assertIn("mcp_research", harness.events)
        self.assertIn("mcp_enrichment", harness.events)
        self.assertIn("planner", harness.events)
