import unittest

from agents.iconic_candidate_evaluator import evaluate_countrywide_iconic_candidates


class IconicCandidateEvaluationV31Tests(unittest.TestCase):
    def setUp(self):
        self.research = {
            "destination_results": [{"destination": {
                "name": "Paris", "latitude": 48.8566, "longitude": 2.3522
            }}],
            "iconic_candidates": [{
                "name": "Nearby Landmark", "latitude": 48.86, "longitude": 2.35,
                "significance_evidence": {"sitelinks": 250},
                "route_status": "not_calculated",
                "visitor_access_status": "unverified",
            }, {
                "name": "Distant Landmark", "latitude": 43.0, "longitude": 1.0,
                "significance_evidence": {"sitelinks": 500},
            }],
        }

    def test_near_candidate_is_queued_but_not_itinerary_eligible(self):
        result = evaluate_countrywide_iconic_candidates(self.research, 5)
        nearby = next(x for x in result["candidates"] if x["name"] == "Nearby Landmark")
        self.assertEqual(nearby["evaluation_status"], "requires_route_and_access_verification")
        self.assertFalse(nearby["itinerary_eligible"])
        self.assertEqual(nearby["wikidata_visibility_signal"], "stronger_wikidata_visibility_signal")
        self.assertEqual(result["itinerary_eligible_total"], 0)

    def test_distant_candidate_is_deferred(self):
        result = evaluate_countrywide_iconic_candidates(self.research)
        distant = next(x for x in result["candidates"] if x["name"] == "Distant Landmark")
        self.assertEqual(distant["evaluation_status"], "deferred")
        self.assertIn("100 km", distant["evaluation_reason"])

    def test_missing_research_anchor_does_not_invent_distance(self):
        result = evaluate_countrywide_iconic_candidates({
            "destination_results": [],
            "iconic_candidates": [{"name": "Landmark", "latitude": 10, "longitude": 20}],
        })
        item = result["candidates"][0]
        self.assertIsNone(item["straight_line_distance_to_nearest_research_destination_km"])
        self.assertEqual(item["evaluation_status"], "deferred")

    def test_invalid_candidate_coordinates_are_deferred(self):
        result = evaluate_countrywide_iconic_candidates({
            "destination_results": self.research["destination_results"],
            "iconic_candidates": [{"name": "Unknown location", "latitude": None, "longitude": 999}],
        })
        self.assertEqual(result["candidates"][0]["evaluation_status"], "deferred")

    def test_does_not_mutate_research_candidates(self):
        original = self.research["iconic_candidates"][0].copy()
        evaluate_countrywide_iconic_candidates(self.research)
        self.assertEqual(self.research["iconic_candidates"][0], original)


if __name__ == "__main__":
    unittest.main()
