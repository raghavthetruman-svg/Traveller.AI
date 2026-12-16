"""Offline regression tests for Traveller.AI. These tests never call Sarvam or Overpass."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

# Allow the pure planner functions to be tested on machines where the
# Sarvam SDK is not installed. No client is constructed by these tests.
try:
    import sarvamai  # noqa: F401
except ImportError:
    stub = types.ModuleType("sarvamai")
    class _UnusedSarvamClient:
        def __init__(self, *args, **kwargs):
            raise AssertionError("Offline tests must never create a Sarvam client.")
    stub.SarvamAI = _UnusedSarvamClient
    sys.modules["sarvamai"] = stub

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from agents.visitor_access_enrichment_agent_v1 import enrich_research_result
from agents.budget_itinerary_agent_v1 import (
    prepare_research_places,
    build_itinerary_prompt,
    validate_itinerary,
    calculate_budget_allocation,
    apply_pre_route_safety_adjustments,
    assess_itinerary_quality,
    reallocate_itinerary_days,
)


def sample_research():
    return {
        "research_status": "completed",
        "destinations_requested": 1,
        "destinations_researched": 1,
        "destinations_failed": 0,
        "results": [
            {
                "name": "Old Town Wall",
                "category": "historic",
                "research_destination_name": "Luzern",
                "research_country_code": "CH",
                "latitude": 47.05,
                "longitude": 8.30,
                "suggested_mode": "walking",
                "recommended_time_minutes": 12,
                "accessibility": {
                    "visitor_access_mode": "unknown",
                    "classification": "unknown",
                    "evidence": [],
                },
            }
        ],
    }


class OfflinePipelineTests(unittest.TestCase):

    def test_enrichment_attaches_nearby_feature_without_claiming_access(self):
        def fake_request(_query):
            return {
                "elements": [{
                    "type": "node",
                    "id": 123,
                    "lat": 47.0505,
                    "lon": 8.3005,
                    "tags": {"highway": "bus_stop", "name": "Town Bus Stop"},
                }]
            }

        enriched = enrich_research_result(
            sample_research(), radius_metres=1500, request_fn=fake_request
        )
        place = enriched["results"][0]
        self.assertEqual(enriched["visitor_access_enrichment"]["status"], "completed")
        self.assertEqual(place["visitor_access_enrichment"]["status"], "nearby_features_found")
        self.assertFalse(place["visitor_access_enrichment"]["visitor_access_confirmed"])
        self.assertEqual(place["visitor_access_enrichment"]["nearby_infrastructure"][0]["name"], "Town Bus Stop")

    def test_failed_enrichment_preserves_original_research(self):
        def failing_request(_query):
            raise RuntimeError("simulated endpoint failure")

        original = sample_research()
        enriched = enrich_research_result(original, request_fn=failing_request)
        self.assertEqual(enriched["results"][0]["name"], "Old Town Wall")
        self.assertEqual(enriched["visitor_access_enrichment"]["status"], "failed")
        self.assertEqual(
            enriched["results"][0]["visitor_access_enrichment"]["status"],
            "lookup_failed",
        )

    def test_planner_input_preserves_enrichment_and_coordinates(self):
        enriched = enrich_research_result(
            sample_research(),
            request_fn=lambda _query: {"elements": [{
                "type": "node", "id": 123, "lat": 47.0505, "lon": 8.3005,
                "tags": {"highway": "bus_stop", "name": "Town Bus Stop"},
            }]},
        )
        prepared = prepare_research_places(enriched)
        self.assertEqual(prepared[0]["latitude"], 47.05)
        self.assertIn("visitor_access_enrichment", prepared[0])
        self.assertEqual(
            prepared[0]["visitor_access_enrichment"]["status"],
            "nearby_features_found",
        )

    def test_prompt_contains_proximity_safety_rule(self):
        enriched = enrich_research_result(
            sample_research(),
            request_fn=lambda _query: {"elements": []},
        )
        prepared = prepare_research_places(enriched)
        system_prompt, user_prompt = build_itinerary_prompt(
            "Visit Luzern", {"cities": [{"name": "Luzern"}]},
            {"duration_days": 2}, prepared
        )
        self.assertIn("does NOT prove", system_prompt)
        self.assertIn("visitor_access_enrichment", user_prompt)

    def test_validated_activity_carries_nearby_evidence_but_remains_unverified(self):
        enriched = enrich_research_result(
            sample_research(),
            request_fn=lambda _query: {"elements": [{
                "type": "node", "id": 123, "lat": 47.0505, "lon": 8.3005,
                "tags": {"highway": "bus_stop", "name": "Town Bus Stop"},
            }]},
        )
        prepared = prepare_research_places(enriched)
        itinerary = {
            "trip_title": "Test",
            "planning_summary": "Test plan",
            "days": [
                {
                    "day": 1,
                    "destination": "Luzern",
                    "theme": "City",
                    "activities": [{
                        "place_name": "Old Town Wall",
                        "time_of_day": "Morning",
                        "activity_description": "Explore the old town",
                    }],
                },
                {
                    "day": 2,
                    "destination": "Luzern",
                    "theme": "Departure",
                    "activities": [],
                },
            ],
            "planning_warnings": [],
        }
        validated = validate_itinerary(itinerary, 2, prepared)
        activity = validated["days"][0]["activities"][0]
        self.assertEqual(activity["planner_access_status"], "needs_confirmation")
        self.assertEqual(activity["nearby_infrastructure_evidence"][0]["name"], "Town Bus Stop")
        self.assertFalse(activity["visitor_access_enrichment"]["visitor_access_confirmed"])

    def test_budget_allocation_is_deterministic_and_does_not_call_api(self):
        allocation = calculate_budget_allocation({
            "budget": {"amount": 1000, "currency": "INR", "basis": "total"}
        })
        self.assertEqual(allocation["status"], "allocation_calculated")
        self.assertEqual(sum(x["percentage"] for x in allocation["allocation"].values()), 100)
        self.assertEqual(allocation["total_budget"], 1000.0)

    def test_safety_adjustment_keeps_departure_day_free(self):
        plan = {
            "itinerary": [
                {"day": 1, "destination": "Luzern", "activities": [
                    {"place_name": "Old Town Wall", "category": "historic",
                     "visitor_access_mode": "unknown",
                     "planner_access_status": "needs_confirmation",
                     "accessibility_evidence": []}
                ]},
                {"day": 2, "destination": "Luzern", "activities": [
                    {"place_name": "Another Place", "category": "historic",
                     "visitor_access_mode": "unknown",
                     "planner_access_status": "needs_confirmation",
                     "accessibility_evidence": []}
                ]},
            ],
            "planning_warnings": [],
        }
        adjusted = apply_pre_route_safety_adjustments(plan)
        self.assertEqual(len(adjusted["itinerary"][1]["activities"]), 1)
        # This function's existing safety layer does not remove ordinary city stops.
        self.assertEqual(adjusted["itinerary"][0]["activities"][0]["place_name"], "Old Town Wall")


    def test_quality_review_detects_destination_reentry(self):
        plan = {
            "itinerary": [
                {"day": 1, "destination": "Luzern", "activities": [
                    {"place_name": "Old Town", "estimated_activity_minutes": 60}
                ]},
                {"day": 2, "destination": "Interlaken", "activities": [
                    {"place_name": "Lake Thun", "estimated_activity_minutes": 90}
                ]},
                {"day": 3, "destination": "Luzern", "activities": [
                    {"place_name": "Museum", "estimated_activity_minutes": 45}
                ]},
                {"day": 4, "destination": "Luzern", "activities": []},
            ]
        }
        report = assess_itinerary_quality(plan)
        self.assertEqual(report["status"], "review_recommended")
        self.assertEqual(len(report["destination_sequence_breaks"]), 1)
        self.assertEqual(report["destination_sequence_breaks"][0]["day"], 3)
        self.assertFalse(report["destination_blocks_are_continuous"])

    def test_quality_review_reports_flexible_days_and_unknown_durations(self):
        plan = {
            "itinerary": [
                {"day": 1, "destination": "Luzern", "activities": [
                    {"place_name": "Old Town", "estimated_activity_minutes": None}
                ]},
                {"day": 2, "destination": "Luzern", "activities": []},
                {"day": 3, "destination": "Luzern", "activities": []},
            ]
        }
        report = assess_itinerary_quality(plan)
        self.assertEqual(report["flexible_non_departure_days"], [2])
        self.assertEqual(report["days_with_unknown_activity_durations"], [1])
        self.assertEqual(report["status"], "review_recommended")

    def test_quality_review_accepts_contiguous_destination_blocks(self):
        plan = {
            "itinerary": [
                {"day": 1, "destination": "Luzern", "activities": [
                    {"place_name": "Old Town", "estimated_activity_minutes": 60}
                ]},
                {"day": 2, "destination": "Luzern", "activities": [
                    {"place_name": "Museum", "estimated_activity_minutes": 45}
                ]},
                {"day": 3, "destination": "Interlaken", "activities": [
                    {"place_name": "Town Walk", "estimated_activity_minutes": 30}
                ]},
                {"day": 4, "destination": "Interlaken", "activities": []},
            ]
        }
        report = assess_itinerary_quality(plan)
        self.assertTrue(report["destination_blocks_are_continuous"])
        self.assertEqual(report["destination_sequence_breaks"], [])


    def _reallocation_inventory(self):
        return [
            {
                "name": "Luzern Museum",
                "research_destination": "Luzern",
                "category": "museum",
                "suggested_mode": "walking",
                "recommended_time_minutes": 15,
                "estimated_activity_minutes": 75,
                "planner_access_status": "evidence_available",
                "accessibility": {
                    "visitor_access_mode": "public",
                    "classification": "public_access",
                    "evidence": ["public museum entrance"]
                },
                "visitor_access_enrichment": {
                    "status": "completed",
                    "nearby_infrastructure": []
                }
            },
            {
                "name": "Interlaken Museum",
                "research_destination": "Interlaken",
                "category": "museum",
                "suggested_mode": "walking",
                "recommended_time_minutes": 10,
                "estimated_activity_minutes": 60,
                "planner_access_status": "evidence_available",
                "accessibility": {
                    "visitor_access_mode": "public",
                    "classification": "public_access",
                    "evidence": ["public entrance"]
                }
            },
            {
                "name": "Unverified Viewpoint",
                "research_destination": "Luzern",
                "category": "viewpoint",
                "planner_access_status": "needs_confirmation",
                "accessibility": {
                    "visitor_access_mode": "unknown",
                    "classification": "unknown",
                    "evidence": []
                }
            },
            {
                "name": "Remote Peak",
                "research_destination": "Luzern",
                "category": "mountain peak",
                "planner_access_status": "evidence_available",
                "accessibility": {
                    "visitor_access_mode": "public",
                    "classification": "public_access",
                    "evidence": ["mountain/natural feature"]
                }
            }
        ]

    def test_reallocation_fills_empty_day_with_unused_same_destination_attraction(self):
        plan = {
            "itinerary": [
                {"day": 1, "destination": "Luzern", "activities": [
                    {"place_name": "Old Town Wall", "destination": "Luzern"}
                ]},
                {"day": 2, "destination": "Luzern", "activities": []},
                {"day": 3, "destination": "Interlaken", "activities": []},
                {"day": 4, "destination": "Interlaken", "activities": []}
            ],
            "_planner_research_inventory": self._reallocation_inventory(),
            "planning_warnings": []
        }
        result = reallocate_itinerary_days(plan)
        self.assertEqual(
            result["itinerary"][1]["activities"][0]["place_name"],
            "Luzern Museum"
        )
        self.assertEqual(
            result["itinerary"][2]["activities"][0]["place_name"],
            "Interlaken Museum"
        )
        self.assertEqual(result["itinerary"][3]["activities"], [])
        self.assertEqual(result["reallocation_report"]["status"], "reallocation_applied")

    def test_reallocation_never_fills_departure_day(self):
        plan = {
            "itinerary": [
                {"day": 1, "destination": "Luzern", "activities": []},
                {"day": 2, "destination": "Luzern", "activities": []}
            ],
            "_planner_research_inventory": self._reallocation_inventory(),
            "planning_warnings": []
        }
        result = reallocate_itinerary_days(plan)
        self.assertEqual(result["itinerary"][1]["activities"], [])
        self.assertEqual(result["reallocation_report"]["days_filled"][0]["day"], 1)

    def test_reallocation_rejects_unverified_and_mountain_candidates(self):
        plan = {
            "itinerary": [
                {"day": 1, "destination": "Luzern", "activities": []},
                {"day": 2, "destination": "Luzern", "activities": []}
            ],
            "_planner_research_inventory": [
                self._reallocation_inventory()[2],
                self._reallocation_inventory()[3]
            ],
            "planning_warnings": []
        }
        result = reallocate_itinerary_days(plan)
        self.assertEqual(result["itinerary"][0]["activities"], [])
        self.assertEqual(result["reallocation_report"]["status"], "no_eligible_candidates")
        self.assertEqual(len(result["reallocation_report"]["candidates_rejected"]), 2)

    def test_reallocation_does_not_duplicate_used_attraction(self):
        inventory = self._reallocation_inventory()
        plan = {
            "itinerary": [
                {"day": 1, "destination": "Luzern", "activities": [
                    {"place_name": "Luzern Museum", "destination": "Luzern"}
                ]},
                {"day": 2, "destination": "Luzern", "activities": []}
            ],
            "_planner_research_inventory": inventory,
            "planning_warnings": []
        }
        result = reallocate_itinerary_days(plan)
        self.assertEqual(result["itinerary"][1]["activities"], [])
        self.assertEqual(result["reallocation_report"]["status"], "no_eligible_candidates")

    def test_safety_adjustment_runs_reallocation_after_safety_screen(self):
        plan = {
            "itinerary": [
                {"day": 1, "destination": "Luzern", "activities": [
                    {"place_name": "Old Town Wall", "destination": "Luzern",
                     "category": "historic", "visitor_access_mode": "public",
                     "planner_access_status": "evidence_available",
                     "accessibility_evidence": []}
                ]},
                {"day": 2, "destination": "Luzern", "activities": []},
                {"day": 3, "destination": "Luzern", "activities": []}
            ],
            "_planner_research_inventory": self._reallocation_inventory(),
            "planning_warnings": []
        }
        result = apply_pre_route_safety_adjustments(plan)
        self.assertEqual(
            result["itinerary"][1]["activities"][0]["place_name"],
            "Luzern Museum"
        )
        self.assertEqual(result["itinerary"][2]["activities"], [])
        self.assertEqual(
            result["reallocation_report"]["status"],
            "reallocation_applied"
        )

    def test_reallocation_does_not_invent_activity_duration(self):
        candidate = self._reallocation_inventory()[0].copy()
        candidate["estimated_activity_minutes"] = None
        plan = {
            "itinerary": [
                {"day": 1, "destination": "Luzern", "activities": []},
                {"day": 2, "destination": "Luzern", "activities": []}
            ],
            "_planner_research_inventory": [candidate],
            "planning_warnings": []
        }
        result = reallocate_itinerary_days(plan)
        activity = result["itinerary"][0]["activities"][0]
        self.assertIsNone(activity["estimated_activity_minutes"])
        self.assertEqual(
            result["reallocation_report"]["days_filled"][0]["activity_duration_status"],
            "unknown"
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
