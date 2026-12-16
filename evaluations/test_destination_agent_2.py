
"""
Traveller.AI - Destination Intelligence Tests

Version: 0.1

Purpose:
Verify that the Destination Intelligence Engine
behaves as expected across different scenarios.

Testing framework:
Python unittest (built-in).
"""

import sys
import unittest
from pathlib import Path

# Add the project root to Python's import path.
PROJECT_ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(PROJECT_ROOT))

from agents.destination_agent import identify_destinations


class TestDestinationAgent(unittest.TestCase):

    # -----------------------------------------------------
    # TEST 1: Identify a single country
    # -----------------------------------------------------

    def test_identify_country(self):

        result = identify_destinations(
            "I want to visit Switzerland"
        )

        self.assertEqual(result["status"], "identified")
        self.assertEqual(result["destination_count"], 1)
        self.assertEqual(
            result["recognised_destinations"][0]["name"],
            "Switzerland"
        )
        self.assertEqual(
            result["recognised_destinations"][0]["type"],
            "country"
        )

    # -----------------------------------------------------
    # TEST 2: Identify a city and its country
    # -----------------------------------------------------

    def test_identify_city(self):

        result = identify_destinations(
            "I want to visit Lucerne"
        )

        self.assertEqual(result["status"], "identified")
        self.assertEqual(result["destination_count"], 1)
        self.assertEqual(
            result["recognised_destinations"][0]["name"],
            "Lucerne"
        )
        self.assertEqual(
            result["recognised_destinations"][0]["country"],
            "Switzerland"
        )

    # -----------------------------------------------------
    # TEST 3: Identify multiple cities
    # -----------------------------------------------------

    def test_identify_multiple_cities(self):

        result = identify_destinations(
            "I want to visit Lucerne and Interlaken"
        )

        self.assertEqual(result["status"], "identified")
        self.assertEqual(result["destination_count"], 2)

        names = [
            item["name"]
            for item in result["recognised_destinations"]
        ]

        self.assertEqual(
            names,
            ["Lucerne", "Interlaken"]
        )

        self.assertEqual(
            result["countries_identified"],
            ["Switzerland"]
        )

    # -----------------------------------------------------
    # TEST 4: Identify an alternative spelling
    # -----------------------------------------------------

    def test_identify_alias(self):

        result = identify_destinations(
            "I want to visit Luzern"
        )

        self.assertEqual(result["status"], "identified")
        self.assertEqual(result["destination_count"], 1)

        destination = result["recognised_destinations"][0]

        self.assertEqual(destination["name"], "Lucerne")
        self.assertEqual(destination["matched_as"], "Luzern")

    # -----------------------------------------------------
    # TEST 5: Identify destinations in multiple countries
    # -----------------------------------------------------

    def test_multiple_countries(self):

        result = identify_destinations(
            "I want to visit Paris and Switzerland"
        )

        self.assertEqual(result["status"], "identified")
        self.assertEqual(result["destination_count"], 2)

        self.assertEqual(
            result["countries_identified"],
            ["France", "Switzerland"]
        )

    # -----------------------------------------------------
    # TEST 6: Detect ambiguous destination names
    # -----------------------------------------------------

    def test_ambiguous_destination(self):

        result = identify_destinations(
            "I want to visit Springfield"
        )

        self.assertEqual(result["status"], "ambiguous")

        self.assertEqual(
            result["destination_count"],
            0
        )

        self.assertEqual(
            len(result["ambiguous_destinations"]),
            1
        )

        possible_regions = {
            item["region"]
            for item in result["ambiguous_destinations"][0][
                "possible_locations"
            ]
        }

        self.assertEqual(
            possible_regions,
            {"Illinois", "Missouri"}
        )

    # -----------------------------------------------------
    # TEST 7: Handle an unknown destination
    # -----------------------------------------------------

    def test_unknown_destination(self):

        result = identify_destinations(
            "I want to visit Atlantis"
        )

        self.assertEqual(
            result["status"],
            "not_recognised"
        )

        self.assertEqual(
            result["destination_count"],
            0
        )

    # -----------------------------------------------------
    # TEST 8: Handle an empty request
    # -----------------------------------------------------

    def test_empty_request(self):

        result = identify_destinations("")

        self.assertEqual(
            result["status"],
            "not_recognised"
        )

        self.assertEqual(
            result["destination_count"],
            0
        )

    # -----------------------------------------------------
    # TEST 9: Reject invalid input types
    # -----------------------------------------------------

    def test_invalid_input_type(self):

        with self.assertRaises(TypeError):
            identify_destinations(None)


# ---------------------------------------------------------
# RUN ALL TESTS
# ---------------------------------------------------------

if __name__ == "__main__":

    unittest.main(verbosity=2)
