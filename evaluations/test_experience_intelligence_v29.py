"""Offline tests for evidence-based experience classification in V2.9."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "agents" / "travel_research_agent_v1.py"
spec = importlib.util.spec_from_file_location("traveller_research_v29", AGENT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ExperienceIntelligenceV29Tests(unittest.TestCase):
    def profile(self, tags, accessibility=None):
        return module._place_experience_profile({
            "tags": tags,
            "accessibility": accessibility or {"status": "access_unverified"},
        })

    def test_hiking_route_is_activity_candidate_not_verified_activity(self):
        profile = self.profile({"route": "hiking"})
        self.assertEqual(profile["kind"], "outdoor_activity_candidate")
        self.assertFalse(profile["is_activity_verified"])
        self.assertEqual(profile["availability_status"], "not_checked")

    def test_aerialway_is_scenic_transport_feature_candidate(self):
        profile = self.profile({"aerialway": "cable_car"})
        self.assertEqual(profile["theme"], "scenic_transport")
        self.assertEqual(profile["kind"], "scenic_transport_feature_candidate")

    def test_mountain_railway_is_distinguished_from_generic_poi(self):
        profile = self.profile({"railway": "mountain_railway"})
        self.assertEqual(profile["kind"], "scenic_transport_feature_candidate")

    def test_food_venue_is_local_cuisine_candidate(self):
        profile = self.profile({"amenity": "restaurant"})
        self.assertEqual(profile["theme"], "food_local_culture")

    def test_wildlife_facility_is_classified_separately(self):
        profile = self.profile({"tourism": "zoo"})
        self.assertEqual(profile["theme"], "wildlife_family")

    def test_unknown_tags_remain_generic_poi(self):
        profile = self.profile({"name": "Unclassified place"})
        self.assertEqual(profile["kind"], "point_of_interest")
        self.assertEqual(profile["theme"], "general")

    def test_access_status_is_carried_without_being_inferred(self):
        profile = self.profile(
            {"natural": "waterfall"},
            {"status": "mountain_access_unverified"},
        )
        self.assertEqual(profile["access_status"], "mountain_access_unverified")
        self.assertFalse(profile["is_activity_verified"])

    def test_profile_does_not_claim_seasonal_availability(self):
        profile = self.profile({"natural": "glacier"})
        self.assertEqual(profile["seasonality_status"], "not_checked")
        self.assertIn("does not verify", profile["interpretation_note"])

    def test_experience_categories_get_distinct_shortlist_buckets(self):
        cases = [
            ({"aerialway": "cable_car"}, "scenic_transport"),
            ({"tourism": "zoo"}, "wildlife"),
            ({"amenity": "restaurant"}, "food"),
            ({"shop": "mall"}, "shopping"),
            ({"route": "hiking"}, "adventure"),
        ]
        for tags, expected in cases:
            with self.subTest(tags=tags):
                self.assertEqual(
                    module._place_selection_category({"tags": tags}),
                    expected,
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
