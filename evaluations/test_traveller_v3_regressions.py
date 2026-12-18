"""Focused offline regression tests for Traveller.AI V3 replacement files.

No Sarvam, Overpass, Valhalla, Wikidata or other network calls are made.
"""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ROOT / "agents"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


research = load_module("traveller_v3_research", AGENTS / "travel_research_agent_v1.py")

# Planner's Sarvam SDK is only needed when a live plan is generated. Stub the
# import so deterministic helper functions can be tested without the SDK/key.
sarvam_stub = types.ModuleType("sarvamai")
sarvam_stub.SarvamAI = type("SarvamAI", (), {})
sys.modules.setdefault("sarvamai", sarvam_stub)
planner = load_module("traveller_v3_planner", AGENTS / "budget_itinerary_agent_v1.py")


class ResearchCoverageTests(unittest.TestCase):
    def test_overpass_query_includes_beaches(self):
        query = research.discover_nearby_places.__code__
        # Inspect the generated query without calling any provider.
        source = (AGENTS / "travel_research_agent_v1.py").read_text(encoding="utf-8")
        # V2.8 intentionally expands the existing natural-feature filter to
        # include named water and lake features. Beach coverage must remain.
        self.assertIn(
            '"natural"~"^(water|lake|waterfall|peak|glacier|cave|beach|hot_spring)$"',
            source,
        )

    def test_overpass_query_includes_places_of_worship(self):
        source = (AGENTS / "travel_research_agent_v1.py").read_text(encoding="utf-8")
        self.assertIn('["amenity"="place_of_worship"]', source)

    def test_beach_has_specific_feature_profile(self):
        profile = research._place_feature_profile({"tags": {"natural": "beach"}})
        self.assertEqual(profile["label"], "Beach")
        self.assertEqual(profile["tier"], 2)

    def test_temple_or_religious_site_has_specific_feature_profile(self):
        profile = research._place_feature_profile({"tags": {"amenity": "place_of_worship", "religion": "hindu"}})
        self.assertEqual(profile["label"], "Religious site")
        self.assertEqual(profile["tier"], 2)
        self.assertEqual(profile["tag_summary"].get("religion"), "hindu")

    def test_mountain_remains_lower_priority_than_beach(self):
        beach = {"name": "Beach", "tags": {"natural": "beach"}, "straight_line_distance_km": 15}
        peak = {"name": "Peak", "tags": {"natural": "peak"}, "straight_line_distance_km": 1}
        self.assertLess(research._place_selection_priority(beach), research._place_selection_priority(peak))


class PlannerEvidenceTests(unittest.TestCase):
    def test_prepared_inventory_preserves_feature_metadata_and_tags(self):
        result = planner.prepare_research_places({"results": [{
            "name": "Temple", "category": "Cultural / religious place",
            "research_destination": "City", "tags": {"amenity": "place_of_worship", "religion": "hindu"},
            "feature_profile": {"tier": 2, "label": "Religious site"},
            "feature_type": "Religious site", "latitude": 1.0, "longitude": 2.0,
            "accessibility": {"visitor_access_mode": "unknown"}
        }]})
        self.assertEqual(result[0]["feature_profile"]["label"], "Religious site")
        self.assertEqual(result[0]["feature_type"], "Religious site")
        self.assertEqual(result[0]["tags"]["religion"], "hindu")

    def test_beach_duration_is_a_separate_category_estimate(self):
        minutes = planner.suggest_visit_duration({"tags": {"natural": "beach"}})
        self.assertEqual(minutes, 90)

    def test_religious_site_duration_is_a_separate_category_estimate(self):
        minutes = planner.suggest_visit_duration({"tags": {"amenity": "place_of_worship"}})
        self.assertEqual(minutes, 45)

    def test_mountain_duration_is_not_invented(self):
        minutes = planner.suggest_visit_duration({"tags": {"natural": "peak"}, "category": "Natural attraction"})
        self.assertIsNone(minutes)

    def test_date_duration_mismatch_requires_confirmation(self):
        result = planner.assess_date_duration_consistency({
            "duration_days": 7, "start_date": "2027-09-10", "end_date": "2027-09-17"
        })
        self.assertEqual(result["status"], "needs_confirmation")
        self.assertEqual(result["inclusive_calendar_days"], 8)
        self.assertEqual(result["nights"], 7)

    def test_eight_calendar_days_seven_nights_is_consistent(self):
        result = planner.assess_date_duration_consistency({
            "duration_days": 8, "start_date": "2027-09-10", "end_date": "2027-09-17"
        })
        self.assertEqual(result["status"], "consistent")


if __name__ == "__main__":
    unittest.main(verbosity=2)
