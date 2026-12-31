import unittest

from agents.visitor_access_enrichment_agent_v1 import enrich_research_result


class IconicCandidateAccessEnrichmentV32Tests(unittest.TestCase):
    def setUp(self):
        self.research = {
            "results": [{
                "name": "Researched Museum",
                "latitude": 48.8566,
                "longitude": 2.3522,
            }],
            "iconic_candidates": [{
                "name": "Countrywide Landmark",
                "latitude": 48.8584,
                "longitude": 2.2945,
                "discovery_scope": "countrywide_iconic_candidate",
                "visitor_access_status": "unverified",
                "opening_status": "unverified",
                "seasonal_availability": "unverified",
                "route_status": "not_calculated",
            }],
        }

    @staticmethod
    def _infrastructure_response(query):
        return {"elements": [{
            "type": "node", "id": 123, "lat": 48.8585, "lon": 2.2946,
            "tags": {"highway": "bus_stop", "name": "Mapped Bus Stop"},
        }]}

    def test_iconic_candidates_receive_separate_nearby_infrastructure_evidence(self):
        result = enrich_research_result(
            self.research, radius_metres=1500,
            request_fn=self._infrastructure_response,
        )
        candidate = result["iconic_candidates"][0]
        self.assertEqual(candidate["name"], "Countrywide Landmark")
        self.assertEqual(
            candidate["visitor_access_enrichment"]["status"],
            "nearby_features_found",
        )
        self.assertEqual(
            candidate["visitor_access_enrichment"]["nearby_infrastructure"][0]["name"],
            "Mapped Bus Stop",
        )
        self.assertEqual(result["results"][0]["name"], "Researched Museum")
        self.assertEqual(result["iconic_candidate_access_enrichment"]["candidate_count"], 1)
        self.assertFalse(candidate["visitor_access_enrichment"]["visitor_access_confirmed"])

    def test_candidate_enrichment_does_not_promote_candidate_to_itinerary(self):
        result = enrich_research_result(
            self.research, request_fn=self._infrastructure_response
        )
        candidate = result["iconic_candidates"][0]
        self.assertEqual(candidate["visitor_access_status"], "unverified")
        self.assertEqual(candidate["route_status"], "not_calculated")
        self.assertEqual(
            result["iconic_candidate_access_enrichment"]["itinerary_eligibility_changed"],
            False,
        )

    def test_candidate_lookup_failure_preserves_candidate_and_reports_unverified(self):
        def fail(_query):
            raise RuntimeError("provider unavailable")

        result = enrich_research_result(self.research, request_fn=fail)
        candidate = result["iconic_candidates"][0]
        self.assertEqual(candidate["name"], "Countrywide Landmark")
        self.assertEqual(
            candidate["visitor_access_enrichment"]["status"], "lookup_failed"
        )
        self.assertFalse(candidate["visitor_access_enrichment"]["visitor_access_confirmed"])
        self.assertEqual(result["iconic_candidate_access_enrichment"]["status"], "failed")

    def test_original_input_is_not_mutated(self):
        original_candidate = dict(self.research["iconic_candidates"][0])
        enrich_research_result(self.research, request_fn=self._infrastructure_response)
        self.assertEqual(self.research["iconic_candidates"][0], original_candidate)
        self.assertNotIn("visitor_access_enrichment", self.research["iconic_candidates"][0])

    def test_no_iconic_candidates_keeps_existing_output_contract(self):
        research = {"results": self.research["results"], "iconic_candidates": []}
        result = enrich_research_result(research, request_fn=self._infrastructure_response)
        self.assertEqual(result["results"][0]["name"], "Researched Museum")
        self.assertNotIn("iconic_candidate_access_enrichment", result)


if __name__ == "__main__":
    unittest.main()
