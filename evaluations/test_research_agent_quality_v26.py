
"""Offline tests for Research Agent V2.6 ranking; no network requests."""

import importlib.util
import unittest
from pathlib import Path

# Project root / agents / research agent
PROJECT_ROOT = Path(__file__).resolve().parent.parent
AGENT = PROJECT_ROOT / "agents" / "travel_research_agent_v1.py"

if not AGENT.is_file():
    raise FileNotFoundError(
        f"Research agent not found at: {AGENT}"
    )

spec = importlib.util.spec_from_file_location(
    "traveller_research_v26", AGENT
)

if spec is None or spec.loader is None:
    raise ImportError(f"Could not load research agent: {AGENT}")

module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ResearchQualityV26Tests(unittest.TestCase):

    def test_museum_outranks_generic_tourist_attraction(self):
        museum = {
            "name": "City Museum",
            "tags": {"tourism": "museum"},
            "straight_line_distance_km": 8,
        }
        generic = {
            "name": "Mapped Attraction",
            "category": "Tourist attraction",
            "tags": {"tourism": "attraction"},
            "straight_line_distance_km": 1,
        }
        self.assertLess(
            module._place_selection_priority(museum),
            module._place_selection_priority(generic),
        )

    def test_established_historic_site_outranks_peak(self):
        castle = {
            "name": "Old Castle",
            "tags": {"historic": "castle"},
            "straight_line_distance_km": 10,
        }
        peak = {
            "name": "Remote Peak",
            "tags": {"natural": "peak"},
            "straight_line_distance_km": 1,
        }
        self.assertLess(
            module._place_selection_priority(castle),
            module._place_selection_priority(peak),
        )

    def test_mapped_viewpoint_is_not_promoted_to_museum_tier(self):
        viewpoint = {
            "name": "Viewpoint",
            "tags": {"tourism": "viewpoint"},
            "straight_line_distance_km": 1,
        }
        museum = {
            "name": "Museum",
            "tags": {"tourism": "museum"},
            "straight_line_distance_km": 15,
        }
        self.assertLess(
            module._place_selection_priority(museum),
            module._place_selection_priority(viewpoint),
        )

    def test_artwork_and_statue_remain_lower_priority_candidates(self):
        artwork = {
            "name": "Statue",
            "tags": {
                "tourism": "artwork",
                "artwork_type": "statue",
            },
            "straight_line_distance_km": 1,
        }
        museum = {
            "name": "Museum",
            "tags": {"tourism": "museum"},
            "straight_line_distance_km": 20,
        }
        self.assertLess(
            module._place_selection_priority(museum),
            module._place_selection_priority(artwork),
        )

    def test_explicitly_restricted_access_is_penalised(self):
        public = {
            "name": "Museum",
            "tags": {"tourism": "museum", "foot": "yes"},
            "accessibility": {"visitor_access_mode": "unknown"},
            "straight_line_distance_km": 2,
        }
        restricted = {
            "name": "Museum",
            "tags": {"tourism": "museum", "access": "private"},
            "accessibility": {"visitor_access_mode": "unknown"},
            "straight_line_distance_km": 2,
        }
        self.assertLess(
            module._place_selection_priority(public),
            module._place_selection_priority(restricted),
        )

    def test_feature_profile_does_not_claim_access_for_unknown_tags(self):
        profile = module._place_feature_profile(
            {"tags": {"tourism": "museum"}}
        )
        self.assertEqual(profile["access_evidence"], "unknown")
        self.assertEqual(profile["label"], "Museum")

    def test_generic_category_does_not_override_specific_osm_tags(self):
        peak = {
            "name": "Peak",
            "category": "Tourist attraction",
            "tags": {"natural": "peak"},
            "straight_line_distance_km": 1,
        }
        museum = {
            "name": "Museum",
            "category": "Tourist attraction",
            "tags": {"tourism": "museum"},
            "straight_line_distance_km": 30,
        }
        self.assertLess(
            module._place_selection_priority(museum),
            module._place_selection_priority(peak),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
