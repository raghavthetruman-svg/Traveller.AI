"""Offline regression tests for route realism and warning reconciliation."""
import importlib.util
import sys
import types
from pathlib import Path

if "sarvamai" not in sys.modules:
    sarvam_stub = types.ModuleType("sarvamai")
    sarvam_stub.SarvamAI = object
    sys.modules["sarvamai"] = sarvam_stub

ROOT = Path(__file__).resolve().parents[1]
CANDIDATES = [
    ROOT / "agents" / "budget_itinerary_agent_v1.py",
    Path(__file__).resolve().with_name("budget_itinerary_agent_v1_7_realism_replacement.py"),
]
PLANNER_PATH = next((p for p in CANDIDATES if p.exists()), None)
if PLANNER_PATH is None:
    raise FileNotFoundError("Could not locate Budget & Itinerary Planner V1.7.")
spec = importlib.util.spec_from_file_location("planner_under_test", PLANNER_PATH)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)


def sample_plan():
    return {
        "itinerary": [
            {"day": 1, "destination": "Luzern", "activities": [
                {"place_name": "Old Town", "sequential_route": {
                    "status": "calculated", "duration_minutes": 33, "mode": "walking"}}
            ]},
            {"day": 2, "destination": "Interlaken", "activities": [
                {"place_name": "Mountain", "sequential_route": {
                    "status": "calculated", "duration_minutes": 40, "mode": "driving"}}
            ]},
        ],
        "intercity_comparison": [{
            "from": "Luzern", "to": "Interlaken", "transfer_day_number": 2,
            "transfer_date": "2027-09-13",
            "driving": {"status": "calculated", "duration_minutes": 70},
            "public_transport": {"status": "provider_http_error"},
        }],
        "planning_warnings": [
            "Budget of 200,000 INR is not broken down here.",
            "Origin city is missing.",
        ],
    }


def test_transfer_added_to_transfer_day():
    result = planner.validate_route_aware_itinerary(sample_plan())
    day2 = result["route_quality_summary"]["days"][1]
    assert day2["calculated_route_minutes"] == 110
    assert day2["intercity_transfer_minutes"] == 70
    assert day2["intercity_transfers"][0]["status"] == "provisional_estimate"


def test_final_day_departure_protected():
    result = planner.validate_route_aware_itinerary(sample_plan())
    day2 = result["route_quality_summary"]["days"][1]
    assert any("final-day departure time is unknown" in issue for issue in day2["issues"])
    assert day2["status"] == "review_required"


def test_unknown_activity_duration_is_not_zero():
    result = planner.validate_route_aware_itinerary(sample_plan())
    for day in result["route_quality_summary"]["days"]:
        assert day["activity_duration_status"] == "unknown_or_incomplete"
        assert any("activity and hiking durations" in issue for issue in day["issues"])


def test_budget_warning_reconciled():
    budget = {
        "status": "allocation_calculated",
        "allocation": {"food": {"percentage": 25, "amount": 50000}},
    }
    warnings = planner.normalise_planning_warnings(
        ["Budget of 200,000 INR is not broken down here.", "Origin city is missing."],
        budget,
    )
    assert warnings == ["Origin city is missing."]


def test_public_transport_duration_takes_precedence():
    plan = sample_plan()
    plan["intercity_comparison"][0]["public_transport"] = {
        "status": "calculated",
        "options": [{"duration_minutes": 55}, {"duration_minutes": 62}],
    }
    result = planner.validate_route_aware_itinerary(plan)
    day2 = result["route_quality_summary"]["days"][1]
    assert day2["intercity_transfer_minutes"] == 55
    assert day2["intercity_transfers"][0]["estimate_mode"] == "public_transport"


if __name__ == "__main__":
    tests = [
        test_transfer_added_to_transfer_day,
        test_final_day_departure_protected,
        test_unknown_activity_duration_is_not_zero,
        test_budget_warning_reconciled,
        test_public_transport_duration_takes_precedence,
    ]
    for test in tests:
        test()
        print(f"PASS: {test.__name__}")
    print("All route realism regression tests passed.")
