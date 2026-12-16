"""Offline tests for preserving multi-destination requests and UI selections."""

import unittest

from agents.travel_request_agent_v1 import merge_selected_destination


class TestSelectedDestinationMerge(unittest.TestCase):
    def test_selected_city_is_added_without_dropping_other_extracted_cities(self):
        extraction = {
            "destinations": [
                {
                    "name": "Interlaken",
                    "entity_type": "city",
                    "country_context": "Switzerland",
                }
            ],
            "trip_details": {},
        }

        result = merge_selected_destination(
            extraction,
            {
                "name": "Luzern",
                "entity_type": "city",
                "country_name": "Switzerland",
            },
        )

        self.assertEqual(
            [(item["name"], item["entity_type"]) for item in result["destinations"]],
            [("Luzern", "city"), ("Interlaken", "city")],
        )
        self.assertEqual(result["destinations"][0]["country_context"], "Switzerland")

    def test_exact_duplicate_is_replaced_by_authoritative_selected_record(self):
        extraction = {
            "destinations": [
                {
                    "name": "Lucerne",
                    "entity_type": "city",
                    "country_context": None,
                },
                {
                    "name": "Interlaken",
                    "entity_type": "city",
                    "country_context": "Switzerland",
                },
            ]
        }

        result = merge_selected_destination(
            extraction,
            {
                "name": "Lucerne",
                "entity_type": "city",
                "country_name": "Switzerland",
            },
        )

        self.assertEqual(len(result["destinations"]), 2)
        self.assertEqual(result["destinations"][0]["country_context"], "Switzerland")
        self.assertEqual(result["destinations"][1]["name"], "Interlaken")

    def test_selected_destination_is_added_when_model_returns_no_destination_list(self):
        result = merge_selected_destination(
            {"trip_details": {}},
            {
                "name": "Lucerne",
                "entity_type": "city",
                "country_name": "Switzerland",
            },
        )

        self.assertEqual(
            result["destinations"],
            [{
                "name": "Lucerne",
                "entity_type": "city",
                "country_context": "Switzerland",
            }],
        )

    def test_invalid_selected_destination_is_rejected(self):
        with self.assertRaises(ValueError):
            merge_selected_destination(
                {"destinations": []},
                {"name": "Lucerne", "entity_type": "attraction"},
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
