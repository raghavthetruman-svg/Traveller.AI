import unittest

from orchestration.mcp_research_batch import research_destinations_individually


class MCPResearchBatchV45Tests(unittest.TestCase):
    def setUp(self):
        self.destinations = [
            {"name": "Lucerne", "country_name": "Switzerland", "country_code": "CH", "latitude": 47.05, "longitude": 8.30},
            {"name": "Interlaken", "country_name": "Switzerland", "country_code": "CH", "latitude": 46.68, "longitude": 7.86},
        ]

    @staticmethod
    def payload(destination):
        name = destination["name"]
        return {
            "research_status": "completed",
            "destination_results": [{"destination": {"name": name}, "research": {"results": [{"name": name + " attraction"}]}, "iconic_candidates": []}],
            "results": [{"name": name + " attraction", "research_destination": name}],
            "iconic_candidates": [{"name": name + " landmark", "wikidata_id": "Q" + ("1" if name == "Lucerne" else "2")}],
            "places_discovered_total": 4,
            "places_compared_total": 2,
            "accessibility_summary": {"verified": 1},
            "research_warnings": [],
        }

    def test_calls_mcp_once_per_destination(self):
        calls = []
        def call_tool(name, args):
            calls.append((name, args))
            import json
            return self.payload(json.loads(args["destinations_json"])[0])
        result = research_destinations_individually(
            destinations=self.destinations, search_radius_metres=25000,
            max_places_per_destination=16, call_tool=call_tool,
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["research_status"], "completed")
        self.assertEqual(result["destinations_researched"], 2)
        self.assertEqual(len(result["results"]), 2)

    def test_one_failed_destination_does_not_discard_success(self):
        def call_tool(name, args):
            import json
            destination = json.loads(args["destinations_json"])[0]
            if destination["name"] == "Interlaken":
                raise TimeoutError("destination timed out")
            return self.payload(destination)
        result = research_destinations_individually(
            destinations=self.destinations, search_radius_metres=25000,
            max_places_per_destination=16, call_tool=call_tool,
        )
        self.assertEqual(result["research_status"], "partial")
        self.assertEqual(result["destinations_researched"], 1)
        self.assertEqual(result["destinations_failed"], 1)
        self.assertEqual(result["results"][0]["research_destination"], "Lucerne")
        self.assertEqual(result["failed_destinations"][0]["name"], "Interlaken")

    def test_all_failed_returns_diagnostic_result(self):
        result = research_destinations_individually(
            destinations=self.destinations, search_radius_metres=25000,
            max_places_per_destination=16,
            call_tool=lambda *_: (_ for _ in ()).throw(TimeoutError("timeout")),
        )
        self.assertEqual(result["research_status"], "failed")
        self.assertEqual(result["destinations_failed"], 2)
        self.assertEqual(result["results"], [])

    def test_progress_callback_errors_do_not_break_research(self):
        import json
        def call_tool(name, args):
            return self.payload(json.loads(args["destinations_json"])[0])
        result = research_destinations_individually(
            destinations=self.destinations, search_radius_metres=25000,
            max_places_per_destination=16, call_tool=call_tool,
            progress_callback=lambda _: (_ for _ in ()).throw(RuntimeError("UI callback error")),
        )
        self.assertEqual(result["research_status"], "completed")


if __name__ == "__main__":
    unittest.main()
