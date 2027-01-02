"""Regression tests for destination-level research streaming."""
import unittest
import json

from orchestration.mcp_research_batch import research_destinations_individually


class DestinationStreamingV47Tests(unittest.TestCase):
    def setUp(self):
        self.destinations = [
            {"name": "Lucerne", "country_code": "CH", "country_name": "Switzerland", "latitude": 47.05, "longitude": 8.30},
            {"name": "Interlaken", "country_code": "CH", "country_name": "Switzerland", "latitude": 46.68, "longitude": 7.86},
        ]

    def payload(self, destination):
        name = destination["name"]
        return {
            "research_status": "completed",
            "destination_results": [{
                "destination": {"name": name, "country_code": "CH"},
                "research": {"results": [{"name": name + " attraction"}]},
                "iconic_candidates": [],
            }],
            "results": [{"name": name + " attraction"}],
            "iconic_candidates": [],
            "places_discovered_total": 1,
            "places_compared_total": 1,
            "accessibility_summary": {},
            "research_warnings": [],
        }

    def test_each_validated_destination_is_emitted_before_batch_returns(self):
        events = []
        def call_tool(_name, args):
            destination = json.loads(args["destinations_json"])[0]
            return self.payload(destination)

        result = research_destinations_individually(
            destinations=self.destinations,
            search_radius_metres=25000,
            max_places_per_destination=16,
            call_tool=call_tool,
            destination_callback=events.append,
        )
        self.assertEqual([event["destination"]["destination"]["name"] for event in events], ["Lucerne", "Interlaken"])
        self.assertEqual([event["completed_index"] for event in events], [1, 2])
        self.assertEqual(result["destinations_researched"], 2)

    def test_failed_destination_emits_failure_without_losing_later_success(self):
        events = []
        def call_tool(_name, args):
            destination = json.loads(args["destinations_json"])[0]
            if destination["name"] == "Lucerne":
                raise TimeoutError("provider timeout")
            return self.payload(destination)

        result = research_destinations_individually(
            destinations=self.destinations,
            search_radius_metres=25000,
            max_places_per_destination=16,
            call_tool=call_tool,
            destination_callback=events.append,
        )
        self.assertEqual([event["status"] for event in events], ["failed", "completed"])
        self.assertEqual(result["destinations_researched"], 1)
        self.assertEqual(result["destinations_failed"], 1)

    def test_destination_callback_failure_does_not_break_research(self):
        def call_tool(_name, args):
            return self.payload(json.loads(args["destinations_json"])[0])
        result = research_destinations_individually(
            destinations=self.destinations,
            search_radius_metres=25000,
            max_places_per_destination=16,
            call_tool=call_tool,
            destination_callback=lambda _event: (_ for _ in ()).throw(RuntimeError("render failed")),
        )
        self.assertEqual(result["research_status"], "completed")


if __name__ == "__main__":
    unittest.main()
