"""Offline regression tests for Budget & Itinerary Planner V1.8."""
import importlib.util
import sys
import types
from pathlib import Path

if "sarvamai" not in sys.modules:
    stub = types.ModuleType("sarvamai")
    stub.SarvamAI = object
    sys.modules["sarvamai"] = stub

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
# In the Traveller.AI project, test the planner installed in agents/.
# This ensures the regression tests exercise the actual file used by the runner.
PLANNER_PATH = PROJECT_ROOT / "agents" / "budget_itinerary_agent_v1.py"
if not PLANNER_PATH.exists():
    # Fallback for running this test beside a standalone V1.8 replacement.
    PLANNER_PATH = HERE / "budget_itinerary_agent_v1_8_replacement.py"

if not PLANNER_PATH.exists():
    raise FileNotFoundError(
        "Could not find the Planner under test. Expected "
        f"{PROJECT_ROOT / 'agents' / 'budget_itinerary_agent_v1.py'}"
    )

print(f"Testing planner file: {PLANNER_PATH}")
spec = importlib.util.spec_from_file_location("planner_under_test", PLANNER_PATH)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)


def sample_plan():
    return {
        "itinerary": [
            {"day": 1, "destination": "Luzern", "activities": [
                {"place_name": "Old Town", "visitor_access_mode": "unknown",
                 "sequential_route": {"status": "calculated", "duration_minutes": 33, "mode": "walking"}}
            ]},
            {"day": 2, "destination": "Interlaken", "activities": [
                {"place_name": "Mountain", "visitor_access_mode": "restricted_or_permission_required",
                 "sequential_route": {"status": "calculated", "duration_minutes": 40, "mode": "driving"}}
            ]},
        ],
        "intercity_comparison": [{
            "from": "Luzern", "to": "Interlaken", "transfer_day_number": 2,
            "transfer_date": "2027-09-13",
            "driving": {"status": "calculated", "duration_minutes": 70},
            "public_transport": {"status": "provider_http_error"},
        }],
        "planning_warnings": ["Budget of 200,000 INR is not broken down here.", "Origin city is missing."],
    }


def test_transfer_added_to_transfer_day():
    result = planner.validate_route_aware_itinerary(sample_plan())
    day2 = result["route_quality_summary"]["days"][1]
    assert day2["calculated_route_only_minutes"] == 110
    assert day2["attraction_route_minutes"] == 40
    assert day2["intercity_transfer_minutes"] == 70
    assert day2["intercity_transfers"][0]["status"] == "provisional_estimate"


def test_final_day_departure_protected():
    day2 = planner.validate_route_aware_itinerary(sample_plan())["route_quality_summary"]["days"][1]
    assert any("final-day departure time is unknown" in issue for issue in day2["issues"])


def test_unknown_activity_duration_not_zero():
    result = planner.validate_route_aware_itinerary(sample_plan())
    for day in result["route_quality_summary"]["days"]:
        assert day["activity_duration_status"] == "unknown_or_incomplete"
        assert any("durations are not available" in issue for issue in day["issues"])


def test_unknown_and_restricted_access_flagged():
    result = planner.validate_route_aware_itinerary(sample_plan())
    days = result["route_quality_summary"]["days"]
    assert days[0]["visitor_access_review"][0]["access_mode"] == "unknown"
    assert days[1]["visitor_access_review"][0]["access_mode"] == "restricted_or_permission_required"
    assert any("visitor access needs confirmation" in issue for issue in days[0]["issues"])


def test_vehicle_restricted_pedestrian_tag_not_auto_flagged():
    plan = sample_plan()
    plan["itinerary"][0]["activities"][0]["visitor_access_mode"] = "pedestrian_access_tagged_vehicle_restricted"
    result = planner.validate_route_aware_itinerary(plan)
    assert result["route_quality_summary"]["days"][0]["visitor_access_review"] == []


def test_budget_warning_reconciled():
    budget = {"status": "allocation_calculated", "allocation": {"food": {"percentage": 25, "amount": 50000}}}
    warnings = planner.normalise_planning_warnings(
        ["Budget of 200,000 INR is not broken down here.", "Origin city is missing."], budget)
    assert warnings == ["Origin city is missing."]


def test_public_transport_duration_takes_precedence():
    plan = sample_plan()
    plan["intercity_comparison"][0]["public_transport"] = {
        "status": "calculated", "options": [{"duration_minutes": 55}, {"duration_minutes": 62}]}
    day2 = planner.validate_route_aware_itinerary(plan)["route_quality_summary"]["days"][1]
    assert day2["intercity_transfer_minutes"] == 55
    assert day2["intercity_transfers"][0]["estimate_mode"] == "public_transport"


if __name__ == "__main__":
    tests = [test_transfer_added_to_transfer_day, test_final_day_departure_protected,
             test_unknown_activity_duration_not_zero, test_unknown_and_restricted_access_flagged,
             test_vehicle_restricted_pedestrian_tag_not_auto_flagged, test_budget_warning_reconciled,
             test_public_transport_duration_takes_precedence]
    for test in tests:
        test()
        print(f"PASS: {test.__name__}")
    print("All V1.8 offline regression tests passed.")
