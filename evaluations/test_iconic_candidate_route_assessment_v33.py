import unittest

from agents.iconic_candidate_route_assessor import assess_iconic_candidate_route_feasibility


class IconicCandidateRouteAssessmentV33Tests(unittest.TestCase):
    def setUp(self):
        self.research = {
            "destination_results": [{"destination": {"name": "Paris", "latitude": 48.8566, "longitude": 2.3522}}],
            "iconic_candidates": [
                {"name": "Nearby Landmark", "latitude": 48.86, "longitude": 2.35, "itinerary_eligible": False},
                {"name": "Distant Landmark", "latitude": 43.0, "longitude": 1.0},
            ],
        }

    def test_calculates_both_supported_modes_from_research_centre_proxy(self):
        calls = []

        def route_fn(lat1, lon1, lat2, lon2, costing):
            calls.append((lat1, lon1, lat2, lon2, costing))
            return {"distance_km": 12.4, "duration_minutes": 28}

        result = assess_iconic_candidate_route_feasibility(self.research, route_fn, lambda *args: None)
        nearby = next(x for x in result["candidates"] if x["name"] == "Nearby Landmark")
        self.assertEqual(len(calls), 2)
        self.assertEqual({call[4] for call in calls}, {"auto", "pedestrian"})
        self.assertEqual(nearby["route_feasibility"]["status"], "route_evidence_available")
        self.assertEqual(nearby["route_feasibility"]["origin_type"], "research_centre_proxy")
        self.assertEqual(nearby["route_feasibility"]["routes"]["driving"]["distance_km"], 12.4)

    def test_route_evidence_never_promotes_candidate_to_itinerary(self):
        result = assess_iconic_candidate_route_feasibility(self.research, lambda *args: {"distance_km": 5, "duration_minutes": 15}, lambda *args: None)
        nearby = next(x for x in result["candidates"] if x["name"] == "Nearby Landmark")
        self.assertFalse(nearby["itinerary_eligible"])
        self.assertFalse(nearby["route_feasibility"]["itinerary_eligible"])
        self.assertFalse(nearby["route_feasibility"]["visitor_access_confirmed"])
        self.assertEqual(result["itinerary_eligible_total"], 0)

    def test_distant_candidate_is_deferred_without_route_calls(self):
        calls = []
        result = assess_iconic_candidate_route_feasibility(
            {"destination_results": self.research["destination_results"], "iconic_candidates": [self.research["iconic_candidates"][1]]},
            lambda *args: calls.append(args), lambda *args: None,
        )
        self.assertEqual(result["candidates"][0]["route_feasibility"]["status"], "deferred")
        self.assertEqual(calls, [])

    def test_missing_research_anchor_does_not_invent_route_origin(self):
        result = assess_iconic_candidate_route_feasibility({"destination_results": [], "iconic_candidates": [{"name": "Landmark", "latitude": 10, "longitude": 20}]}, lambda *args: self.fail("route must not be called"))
        candidate = result["candidates"][0]
        self.assertEqual(candidate["route_feasibility"]["status"], "deferred")
        self.assertIsNone(candidate["route_feasibility"]["origin_name"])

    def test_invalid_candidate_coordinates_are_deferred(self):
        result = assess_iconic_candidate_route_feasibility({"destination_results": self.research["destination_results"], "iconic_candidates": [{"name": "Unknown", "latitude": None, "longitude": 999}]}, lambda *args: self.fail("route must not be called"))
        self.assertEqual(result["candidates"][0]["route_feasibility"]["status"], "deferred")

    def test_provider_returning_no_route_is_reported_unavailable(self):
        result = assess_iconic_candidate_route_feasibility({"destination_results": self.research["destination_results"], "iconic_candidates": [self.research["iconic_candidates"][0]]}, lambda *args: None, lambda *args: None)
        candidate = result["candidates"][0]
        self.assertEqual(candidate["route_feasibility"]["status"], "route_unavailable")
        self.assertEqual(candidate["route_feasibility"]["routes"]["walking"]["status"], "unavailable")

    def test_implausible_route_is_rejected(self):
        result = assess_iconic_candidate_route_feasibility({"destination_results": self.research["destination_results"], "iconic_candidates": [self.research["iconic_candidates"][0]]}, lambda *args: {"distance_km": 1000, "duration_minutes": 1}, lambda *args: "implausible route")
        candidate = result["candidates"][0]
        self.assertEqual(candidate["route_feasibility"]["status"], "route_unavailable")
        self.assertEqual(candidate["route_feasibility"]["routes"]["driving"]["status"], "rejected_as_implausible")

    def test_provider_exception_does_not_drop_candidate(self):
        def broken_route(*args):
            raise RuntimeError("provider unavailable")
        result = assess_iconic_candidate_route_feasibility({"destination_results": self.research["destination_results"], "iconic_candidates": [self.research["iconic_candidates"][0]]}, broken_route, lambda *args: None)
        candidate = result["candidates"][0]
        self.assertEqual(len(result["candidates"]), 1)
        self.assertEqual(candidate["route_feasibility"]["status"], "route_unavailable")
        self.assertEqual(candidate["route_feasibility"]["routes"]["driving"]["status"], "provider_error")

    def test_original_research_is_not_mutated(self):
        before = [item.copy() for item in self.research["iconic_candidates"]]
        assess_iconic_candidate_route_feasibility(self.research, lambda *args: {"distance_km": 5, "duration_minutes": 15}, lambda *args: None)
        self.assertEqual(self.research["iconic_candidates"], before)

    def test_empty_candidates_preserve_empty_contract(self):
        result = assess_iconic_candidate_route_feasibility({"destination_results": self.research["destination_results"], "iconic_candidates": []})
        self.assertEqual(result["status"], "no_candidates")
        self.assertEqual(result["candidate_count"], 0)
        self.assertEqual(result["itinerary_eligible_total"], 0)

    def test_invalid_distance_limit_is_rejected(self):
        with self.assertRaises(ValueError):
            assess_iconic_candidate_route_feasibility(self.research, max_straight_line_distance_km=0)


if __name__ == "__main__":
    unittest.main()
