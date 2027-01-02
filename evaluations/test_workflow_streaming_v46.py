"""Regression tests for incremental LangGraph state delivery."""
import unittest
from unittest.mock import patch

from orchestration import traveller_workflow_langgraph as workflow


class FakeStreamingGraph:
    def stream(self, state, stream_mode=None):
        if stream_mode != "updates":
            raise AssertionError("Workflow must request node updates.")
        yield {"research_destinations": {
            "research_result": {"research_status": "completed", "places_discovered_total": 12},
            "result": {"status": "running", "stage": "travel_research"},
        }}
        yield {"enrich_access": {
            "research_result": {"research_status": "completed", "visitor_access_enrichment": {"status": "completed"}},
            "result": {"status": "running", "stage": "visitor_access_enrichment"},
        }}
        yield {"create_itinerary": {
            "plan_result": {"trip_title": "Test trip", "itinerary": [{"day": 1}]},
            "result": {"status": "running", "stage": "create_itinerary"},
        }}


class WorkflowStreamingV46Tests(unittest.TestCase):
    def test_node_updates_are_delivered_incrementally_and_accumulated(self):
        events = []
        initial = {"user_request": "Test", "state_callback": events.append}
        with patch.object(workflow, "_TRAVELLER_GRAPH", FakeStreamingGraph()):
            final_state = workflow._invoke_graph(initial)

        self.assertEqual(
            [event["node"] for event in events],
            ["research_destinations", "enrich_access", "create_itinerary"],
        )
        self.assertEqual(events[0]["state"]["research_result"]["places_discovered_total"], 12)
        self.assertEqual(events[-1]["state"]["plan_result"]["trip_title"], "Test trip")
        self.assertEqual(final_state["plan_result"]["trip_title"], "Test trip")
        self.assertEqual(final_state["result"]["stage"], "create_itinerary")

    def test_state_callback_failure_does_not_stop_workflow(self):
        def broken_callback(_event):
            raise RuntimeError("UI update failed")

        with patch.object(workflow, "_TRAVELLER_GRAPH", FakeStreamingGraph()):
            final_state = workflow._invoke_graph({"state_callback": broken_callback})

        self.assertEqual(final_state["plan_result"]["trip_title"], "Test trip")


if __name__ == "__main__":
    unittest.main()
