"""Offline regression tests for Travel Research Agent V2.8 discovery coverage."""
import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

# Tests run from evaluations/, while the production agent lives in agents/.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
AGENT = PROJECT_ROOT / "agents" / "travel_research_agent_v1.py"
if not AGENT.is_file():
    raise FileNotFoundError(
        f"Travel Research Agent not found at {AGENT}. "
        "Make sure this test is inside the project's evaluations folder "
        "and the agent is inside the project's agents folder."
    )
spec = importlib.util.spec_from_file_location("traveller_research_v28", AGENT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ResearchQualityV28Tests(unittest.TestCase):
    def test_discovery_pool_is_increased_to_200(self):
        self.assertEqual(module.MAX_DISCOVERY_CANDIDATES, 200)

    def test_overpass_query_includes_named_lakes(self):
        with patch.object(module, "request_overpass", return_value={"elements": [{"type": "node", "id": 1, "lat": 46.0, "lon": 8.0, "tags": {"name": "Test Museum", "tourism": "museum"}}]}) as request:
            module.discover_nearby_places(46.0, 8.0, 25000)
        query = request.call_args.args[0]
        self.assertIn('["water"="lake"]', query)
        self.assertIn('["natural"~"^(water|lake|', query)
        self.assertIn("out center 200;", query)

    def test_overpass_query_includes_historic_and_man_made_bridges(self):
        with patch.object(module, "request_overpass", return_value={"elements": [{"type": "node", "id": 1, "lat": 46.0, "lon": 8.0, "tags": {"name": "Test Museum", "tourism": "museum"}}]}) as request:
            module.discover_nearby_places(46.0, 8.0, 25000)
        query = request.call_args.args[0]
        self.assertIn("bridge", query)
        self.assertIn('["man_made"="bridge"]', query)

    def test_named_lake_gets_nature_profile(self):
        place = {"name": "Lake Example", "tags": {"natural": "water", "water": "lake"}}
        profile = module._place_feature_profile(place)
        self.assertEqual(profile["label"], "Lake or water attraction")
        self.assertEqual(module._place_selection_category(place), "nature")

    def test_natural_water_without_lake_evidence_is_not_promoted(self):
        place = {"name": "Water Feature", "tags": {"natural": "water"}}
        profile = module._place_feature_profile(place)
        self.assertNotEqual(profile["label"], "Lake or water attraction")

    def test_named_historic_bridge_is_a_heritage_candidate(self):
        place = {"name": "Historic Bridge", "tags": {"historic": "bridge"}}
        profile = module._place_feature_profile(place)
        self.assertEqual(profile["label"], "Named bridge or landmark")
        self.assertEqual(module._place_selection_category(place), "heritage")

    def test_man_made_bridge_is_recognised(self):
        place = {"name": "City Bridge", "tags": {"man_made": "bridge"}}
        self.assertEqual(module._place_feature_profile(place)["label"], "Named bridge or landmark")

    def test_unverified_peak_does_not_claim_nature_diversity_slot(self):
        peak = {"name": "Remote Peak", "tags": {"natural": "peak"}}
        self.assertEqual(
            module._place_feature_profile(peak)["label"],
            "Natural feature; visitor suitability unverified",
        )
        self.assertEqual(module._place_selection_category(peak), "other")

    def test_visitor_tagged_mountain_remains_a_candidate_for_nature(self):
        mountain = {"name": "Visitor Mountain", "tags": {"natural": "peak", "tourism": "attraction"}}
        self.assertEqual(module._place_feature_profile(mountain)["label"], "Mapped visitor attraction")
        self.assertEqual(module._place_selection_category(mountain), "nature")


if __name__ == "__main__":
    unittest.main(verbosity=2)
