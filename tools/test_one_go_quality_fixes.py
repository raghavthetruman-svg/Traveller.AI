"""One-go offline regression tests for Traveller.AI quality fixes.
No Sarvam, Overpass, Valhalla, Swiss timetable or Supabase requests are made.
Run: python -m unittest discover -s evaluations -p "test_*.py" -v
"""
from __future__ import annotations
import importlib.util
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Stub optional external SDK at import time; tests never construct it.
try:
    import sarvamai  # noqa
except ImportError:
    stub = types.ModuleType("sarvamai")
    class _UnusedSarvamClient:
        def __init__(self, *args, **kwargs):
            raise AssertionError("Offline tests must not create Sarvam client")
    stub.SarvamAI = _UnusedSarvamClient
    sys.modules["sarvamai"] = stub

sys.path.insert(0, str(ROOT))
from agents.budget_itinerary_agent_v1 import (
    prepare_research_places, screen_research_places,
    reallocate_itinerary_days, assess_itinerary_quality,
    calculate_budget_allocation, assess_date_duration_consistency,
    validate_route_aware_itinerary,
)
from agents.travel_research_agent_v1 import _place_selection_priority, is_timetable_horizon_error
from tools.retry_cooldown import retry_cooldown_seconds

class OneGoFixTests(unittest.TestCase):
    def setUp(self):
        self.city_candidate = {
            "name": "Lucerne Museum", "research_destination": "Luzern",
            "category": "Museum", "tags": {"tourism": "museum"},
            "planner_access_status": "needs_confirmation",
            "accessibility": {"visitor_access_mode": "unknown", "classification": "Access unverified", "evidence": []},
            "visitor_access_enrichment": {"visitor_access_confirmed": False, "nearby_infrastructure": []},
            "suggested_mode": "walking", "recommended_time_minutes": 12,
            "estimated_activity_minutes": None,
        }

    def test_research_prioritises_museums_over_peaks(self):
        museum = {"name":"City Museum", "tags":{"tourism":"museum"}, "accessibility":{"visitor_access_mode":"unknown"}, "straight_line_distance_km":5}
        peak = {"name":"Remote Peak", "tags":{"natural":"peak"}, "accessibility":{"visitor_access_mode":"unknown"}, "straight_line_distance_km":1}
        self.assertLess(_place_selection_priority(museum), _place_selection_priority(peak))

    def test_provisional_tagged_city_poi_can_fill_empty_non_departure_day(self):
        plan = {"itinerary":[
            {"day":1,"destination":"Luzern","activities":[{"place_name":"Old Town Wall","destination":"Luzern"}]},
            {"day":2,"destination":"Luzern","activities":[]},
            {"day":3,"destination":"Luzern","activities":[]},
        ], "_planner_research_inventory":[self.city_candidate], "planning_warnings":[]}
        result = reallocate_itinerary_days(plan)
        activity = result["itinerary"][1]["activities"][0]
        self.assertEqual(activity["place_name"], "Lucerne Museum")
        self.assertEqual(activity["planner_access_status"], "needs_confirmation")
        self.assertEqual(activity["transport_mode_status"], "provisional_city_access_unverified")
        self.assertFalse(activity["visitor_access_enrichment"]["visitor_access_confirmed"])
        self.assertEqual(result["itinerary"][2]["activities"], [])

    def test_provisional_city_candidate_is_never_upgraded_to_confirmed_access(self):
        plan = {"itinerary":[{"day":1,"destination":"Luzern","activities":[]},{"day":2,"destination":"Luzern","activities":[]}], "_planner_research_inventory":[self.city_candidate], "planning_warnings":[]}
        activity = reallocate_itinerary_days(plan)["itinerary"][0]["activities"][0]
        self.assertNotEqual(activity["planner_access_status"], "evidence_available")
        self.assertIn("do not prove public access", activity["planner_access_warning"])

    def test_mountain_and_unclassified_viewpoint_are_not_auto_scheduled(self):
        mountain = dict(self.city_candidate, name="Remote Peak", category="Natural attraction", tags={"natural":"peak"})
        viewpoint = dict(self.city_candidate, name="Unverified Viewpoint", category="Scenic viewpoint", tags={})
        plan = {"itinerary":[{"day":1,"destination":"Luzern","activities":[]},{"day":2,"destination":"Luzern","activities":[]}], "_planner_research_inventory":[mountain,viewpoint], "planning_warnings":[]}
        result = reallocate_itinerary_days(plan)
        self.assertEqual(result["itinerary"][0]["activities"], [])
        self.assertEqual(result["reallocation_report"]["status"], "no_eligible_candidates")

    def test_departure_day_never_filled(self):
        plan = {"itinerary":[{"day":1,"destination":"Luzern","activities":[]},{"day":2,"destination":"Luzern","activities":[]}], "_planner_research_inventory":[self.city_candidate], "planning_warnings":[]}
        result = reallocate_itinerary_days(plan)
        self.assertEqual(result["itinerary"][1]["activities"], [])

    def test_budget_explicitly_excludes_unverified_market_prices(self):
        allocation = calculate_budget_allocation({"budget":{"amount":1000,"currency":"INR","basis":"total"}})
        self.assertEqual(allocation["status"], "allocation_calculated")
        self.assertEqual(sum(x["percentage"] for x in allocation["allocation"].values()),100)
        # New market-price caveats are added at plan assembly; allocation remains deterministic.
        self.assertIn("Flights", allocation["note"])

    def test_research_preparation_preserves_osm_tags_and_enrichment(self):
        result = prepare_research_places({"results":[{"name":"Museum","research_destination_name":"Luzern","tags":{"tourism":"museum"},"visitor_access_enrichment":{"visitor_access_confirmed":False}}]})
        self.assertEqual(result[0]["tags"]["tourism"],"museum")
        self.assertFalse(result[0]["visitor_access_enrichment"]["visitor_access_confirmed"])

    def test_route_validator_explains_future_timetable_horizon(self):
        plan = {
            "itinerary": [
                {"day": 1, "destination": "Luzern", "activities": [
                    {"place_name": "Old Town", "visitor_access_mode": "public",
                     "estimated_activity_minutes": 60,
                     "sequential_route": {"status": "calculated", "duration_minutes": 10, "mode": "walking"}}
                ]},
                {"day": 2, "destination": "Interlaken", "activities": []},
            ],
            "intercity_comparison": [{
                "from": "Luzern", "to": "Interlaken", "transfer_date": "2027-09-12",
                "transfer_day_number": 2,
                "driving": {"status": "calculated", "duration_minutes": 70},
                "public_transport": {"status": "outside_timetable_window",
                    "reason": "The requested travel date is beyond the transport provider's currently loaded timetable horizon."}
            }],
            "planning_warnings": []
        }
        result = validate_route_aware_itinerary(plan)
        day_two = next(item for item in result["route_quality_summary"]["days"] if item["day"] == 2)
        self.assertTrue(any("outside the provider's current date horizon" in issue for issue in day_two["issues"]))

    def test_date_range_mismatch_is_flagged_without_silently_changing_duration(self):
        result = assess_date_duration_consistency({
            "duration_days": 7, "start_date": "2027-09-10", "end_date": "2027-09-17"
        })
        self.assertEqual(result["status"], "needs_confirmation")
        self.assertEqual(result["inclusive_calendar_days"], 8)
        self.assertEqual(result["nights"], 7)
        self.assertIn("has not silently added or removed a day", result["note"])

    def test_matching_inclusive_date_range_passes(self):
        result = assess_date_duration_consistency({
            "duration_days": 8, "start_date": "2027-09-10", "end_date": "2027-09-17"
        })
        self.assertEqual(result["status"], "consistent")
        self.assertEqual(result["inclusive_calendar_days"], 8)

    def test_retry_runner_respects_reported_provider_cooldown(self):
        failures = [{"error": "All endpoints failed. Retry cooldown: 45s."}]
        self.assertEqual(retry_cooldown_seconds(failures), 47)
        cached = [{"error": "Skipping duplicate requests for another 12s."}]
        self.assertEqual(retry_cooldown_seconds(cached), 14)
        self.assertEqual(retry_cooldown_seconds([{"error": "network error"}]), 3)

    def test_future_timetable_horizon_is_classified_without_claiming_no_service(self):
        body = '{"error":"query time 2027-09-12 05:00 is outside of loaded timetable window [2026-12-03 00:00, 2027-05-03 00:00["}'
        self.assertTrue(is_timetable_horizon_error(body))
        self.assertFalse(is_timetable_horizon_error('{"error":"invalid station id"}'))

    def test_unknown_activity_durations_remain_unknown(self):
        report = assess_itinerary_quality({"itinerary":[{"day":1,"destination":"Luzern","activities":[{"place_name":"Museum","estimated_activity_minutes":None}]},{"day":2,"destination":"Luzern","activities":[]}]})
        self.assertEqual(report["days_with_unknown_activity_durations"],[1])

if __name__ == "__main__":
    unittest.main(verbosity=2)
