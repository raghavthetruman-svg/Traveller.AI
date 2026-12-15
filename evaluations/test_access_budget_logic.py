"""Offline regression tests for Traveller.AI access and budget-warning logic."""

import importlib.util
import sys
import types
from pathlib import Path

# The offline tests do not call Sarvam; provide a lightweight import stub so
# these pure-logic tests can run without API credentials or the SDK.
if "sarvamai" not in sys.modules:
    sarvam_stub = types.ModuleType("sarvamai")
    sarvam_stub.SarvamAI = object
    sys.modules["sarvamai"] = sarvam_stub

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


research = load_module(
    "research_agent_under_test",
    PROJECT_ROOT / "agents" / "travel_research_agent_v1.py"
)
planner = load_module(
    "planner_agent_under_test",
    PROJECT_ROOT / "agents" / "budget_itinerary_agent_v1.py"
)


def check(label, condition):
    if not condition:
        raise AssertionError(label)
    print(f"PASS: {label}")


def main():
    print("TRAVELLER.AI ACCESS & BUDGET OFFLINE TESTS")
    print("=" * 55)

    mountain = research.classify_accessibility({"natural": "peak"})
    check(
        "Mountain peak without access tags remains unverified",
        mountain["status"] == "mountain_access_unverified"
        and mountain["visitor_access_mode"] == "unknown"
    )

    hiking = research.classify_accessibility({
        "natural": "peak",
        "highway": "path",
        "sac_scale": "mountain_hiking",
        "foot": "yes",
        "motor_vehicle": "no",
    })
    check(
        "Hiking feature is not classified as car-accessible",
        hiking["hiking_or_trail_tags_present"]
        and hiking["motor_vehicle_access_tag"] == "no"
        and hiking["visitor_access_mode"] == "pedestrian_access_tagged_vehicle_restricted"
    )

    vehicle_restricted = research.classify_accessibility({
        "access": "yes",
        "motor_vehicle": "no",
        "foot": "yes",
    })
    check(
        "Vehicle restriction does not incorrectly block pedestrian access",
        vehicle_restricted["status"] == "motor_vehicle_restricted_pedestrian_access_tagged"
    )

    all_restricted = research.classify_accessibility({"access": "private"})
    check(
        "General private access is reported as restricted",
        all_restricted["status"] == "general_access_restricted"
    )

    transport_feature = research.classify_accessibility({"aerialway": "station"})
    check(
        "Aerialway tag is described as a feature, not a linked route",
        transport_feature["visitor_access_mode"] == "transport_feature_tagged_not_linked"
    )

    allocation = {
        "status": "allocation_calculated",
        "allocation": {"food": {"percentage": 25, "amount": 50000}},
    }
    warnings = [
        "Budget of 200000 INR is noted but not allocated to specific items.",
        "Origin city is missing.",
        "No opening hours are provided.",
    ]
    cleaned = planner.normalise_planning_warnings(warnings, allocation)
    check(
        "Contradictory budget warning is removed when allocation exists",
        len(cleaned) == 2 and all("budget" not in item.lower() for item in cleaned)
    )
    check(
        "Unrelated planning warnings are preserved",
        "Origin city is missing." in cleaned and "No opening hours are provided." in cleaned
    )

    print("\nAll offline regression tests passed.")


if __name__ == "__main__":
    main()
