"""Offline regression tests for Travel Research Agent V2.7 shortlist logic.

The discovery-pool size may increase in later agent versions. V2.8 raises it
from 100 to 200, so this test checks the original minimum requirement rather
than requiring the value to remain exactly 100.
"""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "agents" / "travel_research_agent_v1.py"
spec = importlib.util.spec_from_file_location("traveller_research_v27", AGENT)
module = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(module)


class ResearchQualityV27Tests(unittest.TestCase):
    def test_discovery_pool_is_not_tied_to_eight_place_shortlist(self):
        self.assertGreaterEqual(module.MAX_DISCOVERY_CANDIDATES, 100)
        self.assertGreater(module.MAX_DISCOVERY_CANDIDATES, 8)
        source = AGENT.read_text(encoding="utf-8")
        self.assertIn("out center {MAX_DISCOVERY_CANDIDATES};", source)

    def test_diverse_shortlist_includes_nature_and_culture(self):
        candidates = [
            {"name": "Museum A", "tags": {"tourism": "museum"}, "straight_line_distance_km": 1},
            {"name": "Museum B", "tags": {"tourism": "museum"}, "straight_line_distance_km": 2},
            {"name": "Beach", "tags": {"natural": "beach"}, "straight_line_distance_km": 8},
            {"name": "Park", "tags": {"leisure": "park"}, "straight_line_distance_km": 4},
        ]
        candidates.sort(key=module._place_selection_priority)
        selected = module._select_diverse_places(candidates, 3)
        names = {place["name"] for place in selected}
        self.assertEqual(names, {"Museum A", "Beach", "Park"})

    def test_shortlist_never_exceeds_requested_maximum(self):
        candidates = [
            {"name": f"Museum {i}", "tags": {"tourism": "museum"}, "straight_line_distance_km": i}
            for i in range(12)
        ]
        candidates.sort(key=module._place_selection_priority)
        self.assertEqual(len(module._select_diverse_places(candidates, 8)), 8)

    def test_same_category_fills_remaining_slots_by_relevance(self):
        candidates = [
            {"name": f"Museum {i}", "tags": {"tourism": "museum"}, "straight_line_distance_km": i}
            for i in range(5)
        ]
        candidates.sort(key=module._place_selection_priority)
        selected = module._select_diverse_places(candidates, 4)
        self.assertEqual(
            [place["name"] for place in selected],
            ["Museum 0", "Museum 1", "Museum 2", "Museum 3"],
        )

    def test_existing_beach_and_religious_profiles_are_preserved(self):
        beach = module._place_feature_profile({"tags": {"natural": "beach"}})
        temple = module._place_feature_profile(
            {"tags": {"amenity": "place_of_worship", "religion": "hindu"}}
        )
        self.assertEqual(beach["label"], "Beach")
        self.assertEqual(temple["label"], "Religious site")
        self.assertEqual(temple["tag_summary"].get("religion"), "hindu")


if __name__ == "__main__":
    unittest.main(verbosity=2)
