import copy
import importlib.util
import unittest
from unittest.mock import patch

from agents.iconic_candidate_evidence import consolidate_iconic_candidate_evidence


class IconicCandidateEvidenceV35Tests(unittest.TestCase):
    def _research(self):
        return {
            "results": [{"name": "Ordinary attraction"}],
            "iconic_candidates": [{
                "name": "Eiffel Tower", "wikidata_id": "Q243", "country_code": "FR",
                "latitude": 48.8584, "longitude": 2.2945,
                "discovery_scope": "countrywide_iconic_candidate",
                "significance_evidence": {"sitelinks": 150},
                "evaluation_status": "requires_route_and_access_verification",
                "nearest_research_destination": "Paris",
                "straight_line_distance_to_nearest_research_destination_km": 3.2,
                "wikidata_visibility_signal": "stronger_wikidata_visibility_signal",
                "visitor_access_enrichment": {
                    "status": "nearby_features_found", "nearby_infrastructure": [{"category": "entrance"}],
                    "visitor_access_confirmed": False, "warning": "Proximity is a research lead only."
                },
            }],
            "iconic_candidate_route_assessment": {"status": "completed", "candidates": [{
                "wikidata_id": "Q243", "route_feasibility": {
                    "status": "route_evidence_available", "origin_type": "research_centre_proxy",
                    "origin_name": "Paris", "straight_line_distance_km": 3.2,
                    "routes": {"driving": {"status": "calculated", "distance_km": 4.1, "duration_minutes": 12}},
                    "reason": "Route from research-centre proxy."
                }
            }]}
        }

    def test_consolidates_discovery_access_and_route_evidence(self):
        result = consolidate_iconic_candidate_evidence(self._research())
        self.assertEqual(result["candidate_count"], 1)
        candidate = result["candidates"][0]
        self.assertEqual(candidate["candidate_id"], "wikidata:Q243")
        self.assertEqual(candidate["significance_evidence"]["sitelinks"], 150)
        self.assertEqual(candidate["visitor_access_evidence"]["status"], "nearby_features_found")
        self.assertEqual(candidate["route_evidence"]["status"], "route_evidence_available")

    def test_route_evidence_joins_by_wikidata_id_not_list_position(self):
        research = self._research()
        research["iconic_candidate_route_assessment"]["candidates"][0]["wikidata_id"] = "Q999"
        result = consolidate_iconic_candidate_evidence(research)
        self.assertEqual(result["candidates"][0]["route_evidence"]["status"], "unavailable")

    def test_missing_access_and_route_are_explicit_gaps(self):
        research = self._research()
        research["iconic_candidates"][0].pop("visitor_access_enrichment")
        research.pop("iconic_candidate_route_assessment")
        candidate = consolidate_iconic_candidate_evidence(research)["candidates"][0]
        self.assertIn("public_visitor_access_unverified", candidate["verification_gaps"])
        self.assertIn("plausible_walking_or_driving_route_not_established", candidate["verification_gaps"])
        self.assertIn("opening_hours_unverified", candidate["verification_gaps"])

    def test_nearby_infrastructure_never_confirms_public_access(self):
        result = consolidate_iconic_candidate_evidence(self._research())
        candidate = result["candidates"][0]
        self.assertFalse(candidate["visitor_access_evidence"]["visitor_access_confirmed"])
        self.assertFalse(candidate["itinerary_eligible"])

    def test_no_candidate_is_promoted_even_when_route_exists(self):
        result = consolidate_iconic_candidate_evidence(self._research())
        self.assertEqual(result["itinerary_eligible_total"], 0)
        self.assertFalse(result["candidates"][0]["itinerary_eligible"])

    def test_source_research_is_not_mutated(self):
        research = self._research()
        original = copy.deepcopy(research)
        consolidate_iconic_candidate_evidence(research)
        self.assertEqual(research, original)

    def test_empty_candidate_list_returns_no_candidates(self):
        result = consolidate_iconic_candidate_evidence({"results": [], "iconic_candidates": []})
        self.assertEqual(result["status"], "no_candidates")
        self.assertEqual(result["candidate_count"], 0)
        self.assertEqual(result["itinerary_eligible_total"], 0)

    def test_invalid_research_input_returns_structured_unavailable(self):
        result = consolidate_iconic_candidate_evidence(None)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["candidates"], [])


class IconicCandidateEvidenceLangGraphV35Tests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("langgraph"), "LangGraph dependency is not installed in this environment")
    def test_workflow_attaches_consolidation_without_changing_normal_results(self):
        from orchestration.traveller_workflow_langgraph import _enrich_access
        research = {
            "results": [{"name": "Normal POI"}],
            "iconic_candidates": [{"name": "Eiffel Tower", "wikidata_id": "Q243", "latitude": 48.8584, "longitude": 2.2945,
                                   "significance_evidence": {"sitelinks": 150},
                                   "visitor_access_enrichment": {"status": "nearby_features_found", "nearby_infrastructure": [], "visitor_access_confirmed": False}}],
        }
        route_output = {"status": "completed", "candidates": [{"wikidata_id": "Q243", "route_feasibility": {"status": "route_evidence_available", "routes": {"walking": {"status": "calculated"}}}}]}
        with patch("agents.visitor_access_enrichment_agent_v1.enrich_research_result", return_value=research), \
             patch("agents.iconic_candidate_route_assessor.assess_iconic_candidate_route_feasibility", return_value=route_output):
            output = _enrich_access({"research_result": research, "result": {"messages": []}, "use_mcp": False})
        consolidated = output["research_result"]["iconic_candidate_evidence_consolidation"]
        self.assertEqual(consolidated["candidate_count"], 1)
        self.assertEqual(output["research_result"]["results"], research["results"])
        self.assertEqual(output["research_result"]["iconic_candidates"], research["iconic_candidates"])
        self.assertEqual(consolidated["itinerary_eligible_total"], 0)

    @unittest.skipUnless(importlib.util.find_spec("langgraph"), "LangGraph dependency is not installed in this environment")
    def test_consolidation_failure_is_non_fatal(self):
        from orchestration.traveller_workflow_langgraph import _enrich_access
        research = {"results": [], "iconic_candidates": []}
        with patch("agents.visitor_access_enrichment_agent_v1.enrich_research_result", return_value=research), \
             patch("agents.iconic_candidate_route_assessor.assess_iconic_candidate_route_feasibility", return_value={"status": "no_candidates", "candidates": []}), \
             patch("agents.iconic_candidate_evidence.consolidate_iconic_candidate_evidence", side_effect=RuntimeError("mock failure")):
            output = _enrich_access({"research_result": research, "result": {"messages": []}, "use_mcp": False})
        self.assertEqual(output["research_result"]["iconic_candidate_evidence_consolidation"]["status"], "failed")
        self.assertEqual(output["next_step"], "planning")


if __name__ == "__main__":
    unittest.main()
