import copy
import unittest

from agents.iconic_candidate_eligibility import (
    evaluate_iconic_candidate_eligibility,
    prepare_eligible_iconic_places,
    prepare_recommended_iconic_places,
)


class IconicCandidateEligibilityV36Tests(unittest.TestCase):
    START = "2027-09-10"
    END = "2027-09-17"

    def _verified(self):
        source = {"status": "verified", "source_name": "Official visitor authority",
                  "source_url": "https://example.org/visit", "verified_at": "2027-01-01"}
        return {
            "name": "Example Iconic Attraction", "wikidata_id": "Q12345", "country_code": "FR",
            "latitude": 48.85, "longitude": 2.29,
            "significance_verification": {**source, "significant": True, "basis": "Official heritage designation"},
            "visitor_access_verification": {**source, "public_access": True, "known_restriction": False},
            "opening_hours_evidence": {**source, "available": True, "valid_from": "2027-01-01", "valid_until": "2027-12-31"},
            "seasonal_availability_evidence": {**source, "available": True, "valid_from": "2027-01-01", "valid_until": "2027-12-31"},
        }

    def test_complete_verified_candidate_is_eligible(self):
        result = evaluate_iconic_candidate_eligibility({"iconic_candidates": [self._verified()]}, self.START, self.END)
        self.assertEqual(result["itinerary_eligible_total"], 1)
        self.assertTrue(result["candidates"][0]["itinerary_eligible"])

    def test_wikidata_sitelinks_alone_are_not_significance_verification(self):
        candidate = self._verified()
        candidate["significance_verification"] = {"source": "Wikidata", "sitelinks": 200}
        result = evaluate_iconic_candidate_eligibility({"iconic_candidates": [candidate]}, self.START, self.END)
        self.assertFalse(result["candidates"][0]["itinerary_eligible"])
        self.assertIn("significance_not_independently_verified", result["candidates"][0]["verification_gaps"])

    def test_nearby_infrastructure_is_not_public_access_verification(self):
        candidate = self._verified()
        candidate.pop("visitor_access_verification")
        candidate["visitor_access_enrichment"] = {"nearby_infrastructure": [{"category": "entrance"}], "visitor_access_confirmed": False}
        result = evaluate_iconic_candidate_eligibility({"iconic_candidates": [candidate]}, self.START, self.END)
        self.assertIn("public_visitor_access_not_verified", result["candidates"][0]["verification_gaps"])

    def test_source_url_and_verification_timestamp_are_required(self):
        candidate = self._verified()
        candidate["visitor_access_verification"].pop("source_url")
        result = evaluate_iconic_candidate_eligibility({"iconic_candidates": [candidate]}, self.START, self.END)
        self.assertFalse(result["candidates"][0]["itinerary_eligible"])

    def test_known_access_restriction_blocks_eligibility(self):
        candidate = self._verified()
        candidate["visitor_access_verification"]["known_restriction"] = True
        result = evaluate_iconic_candidate_eligibility({"iconic_candidates": [candidate]}, self.START, self.END)
        self.assertIn("known_access_restriction", result["candidates"][0]["verification_gaps"])

    def test_opening_evidence_must_cover_requested_dates(self):
        candidate = self._verified()
        candidate["opening_hours_evidence"]["valid_until"] = "2027-09-12"
        result = evaluate_iconic_candidate_eligibility({"iconic_candidates": [candidate]}, self.START, self.END)
        self.assertIn("opening_availability_not_verified_for_trip_dates", result["candidates"][0]["verification_gaps"])

    def test_seasonal_evidence_is_independently_required(self):
        candidate = self._verified()
        candidate.pop("seasonal_availability_evidence")
        result = evaluate_iconic_candidate_eligibility({"iconic_candidates": [candidate]}, self.START, self.END)
        self.assertIn("seasonal_availability_not_verified_for_trip_dates", result["candidates"][0]["verification_gaps"])

    def test_missing_trip_dates_prevent_date_specific_eligibility(self):
        result = evaluate_iconic_candidate_eligibility({"iconic_candidates": [self._verified()]})
        self.assertFalse(result["candidates"][0]["itinerary_eligible"])

    def test_invalid_coordinates_block_eligibility(self):
        candidate = self._verified()
        candidate["latitude"] = 120
        result = evaluate_iconic_candidate_eligibility({"iconic_candidates": [candidate]}, self.START, self.END)
        self.assertIn("valid_coordinates_missing", result["candidates"][0]["verification_gaps"])

    def test_duplicate_candidates_are_deduplicated_by_identity(self):
        candidate = self._verified()
        result = evaluate_iconic_candidate_eligibility({"iconic_candidates": [candidate, copy.deepcopy(candidate)]}, self.START, self.END)
        self.assertEqual(result["candidate_count"], 1)

    def test_only_eligible_candidates_enter_planner_inventory(self):
        eligible = self._verified()
        incomplete = copy.deepcopy(eligible)
        incomplete["wikidata_id"] = "Q99999"
        incomplete.pop("visitor_access_verification")
        research = {"iconic_candidates": [eligible, incomplete]}
        assessment = evaluate_iconic_candidate_eligibility(research, self.START, self.END)
        places = prepare_eligible_iconic_places(assessment, research)
        self.assertEqual(len(places), 1)
        self.assertEqual(places[0]["name"], eligible["name"])
        self.assertTrue(places[0]["is_iconic_candidate"])
        self.assertIsNotNone(places[0]["iconic_eligibility_evidence"])


    def test_iconic_candidate_without_date_access_evidence_remains_recommendable(self):
        candidate = self._verified()
        candidate.pop("opening_hours_evidence")
        candidate.pop("seasonal_availability_evidence")
        research = {"iconic_candidates": [candidate]}
        assessment = evaluate_iconic_candidate_eligibility(research)
        places = prepare_recommended_iconic_places(assessment, research)
        self.assertEqual(len(places), 1)
        self.assertEqual(places[0]["iconic_recommendation_status"], "recommendation_only_pending_visit_feasibility")
        self.assertEqual(places[0]["planner_access_status"], "needs_confirmation")

    def test_iconic_candidate_with_invalid_coordinates_is_not_recommended(self):
        candidate = self._verified()
        candidate["latitude"] = 120
        research = {"iconic_candidates": [candidate]}
        assessment = evaluate_iconic_candidate_eligibility(research)
        self.assertEqual(prepare_recommended_iconic_places(assessment, research), [])

    def test_research_input_is_not_mutated(self):
        research = {"iconic_candidates": [self._verified()]}
        original = copy.deepcopy(research)
        evaluate_iconic_candidate_eligibility(research, self.START, self.END)
        self.assertEqual(research, original)

    def test_proxy_route_is_not_required_or_misrepresented_as_base_route(self):
        candidate = self._verified()
        candidate["route_feasibility"] = {"origin_type": "research_centre_proxy", "status": "route_evidence_available"}
        result = evaluate_iconic_candidate_eligibility({"iconic_candidates": [candidate]}, self.START, self.END)
        self.assertTrue(result["candidates"][0]["itinerary_eligible"])
        self.assertIn("research-centre proxy route is not an overnight-base route", result["candidates"][0]["route_requirement_note"])

    def test_non_dictionary_input_returns_structured_unavailable(self):
        result = evaluate_iconic_candidate_eligibility(None)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["candidates"], [])


if __name__ == "__main__":
    unittest.main()
