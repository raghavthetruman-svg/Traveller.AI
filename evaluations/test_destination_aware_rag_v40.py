import unittest

from rag.destination_aware_retrieval import (
    build_destination_aware_queries,
    retrieve_destination_aware,
)


class FakeService:
    def __init__(self):
        self.calls = []

    def search(self, **kwargs):
        self.calls.append(kwargs)
        name = kwargs["destination"]
        return {"success": True, "results": [{
            "content": f"Knowledge for {name}",
            "destination": name,
            "similarity": 0.9 if name != "Switzerland" else 0.8,
            "source": {"url": f"https://example.test/{name.lower()}"},
        }]}


class DestinationAwareRagTests(unittest.TestCase):
    def test_country_request_retrieves_country_scope(self):
        filters = build_destination_aware_queries({
            "verified_countries": [{"status": "identified", "country_name": "Switzerland"}]
        }, [{"name": "Lucerne", "country_name": "Switzerland", "destination_scope": "country_hub"}])
        self.assertTrue(any(x["destination"] == "Switzerland" and x["scope"] == "country" for x in filters))

    def test_multi_city_request_keeps_both_city_filters_and_country(self):
        request = {"verified_cities": [
            {"status": "identified", "requested_name": "Lucerne", "country_name": "Switzerland"},
            {"status": "identified", "requested_name": "Interlaken", "country_name": "Switzerland"},
        ]}
        filters = build_destination_aware_queries(request, [])
        self.assertEqual({x["destination"] for x in filters}, {"Lucerne", "Interlaken", "Switzerland"})

    def test_region_filter_includes_city_chunks_and_country_context(self):
        request = {"verified_regions": [{"status": "identified", "requested_name": "Goa", "country_context": "India"}]}
        filters = build_destination_aware_queries(request, [])
        region = next(x for x in filters if x["scope"] == "region")
        self.assertTrue(region["include_region_cities"])
        self.assertEqual(region["country"], "India")
        self.assertTrue(any(x["scope"] == "country" and x["destination"] == "India" for x in filters))

    def test_duplicate_filters_are_removed_case_insensitively(self):
        request = {"verified_cities": [
            {"status": "identified", "requested_name": "Lucerne", "country_name": "Switzerland"}
        ]}
        filters = build_destination_aware_queries(request, [
            {"name": "lucerne", "country_name": "SWITZERLAND", "destination_scope": "city"}
        ])
        self.assertEqual(sum(x["scope"] == "city" for x in filters), 1)

    def test_retrieval_merges_results_and_limits_global_top_k(self):
        service = FakeService()
        request = {"verified_cities": [
            {"status": "identified", "requested_name": "Lucerne", "country_name": "Switzerland"},
            {"status": "identified", "requested_name": "Interlaken", "country_name": "Switzerland"},
        ]}
        result = retrieve_destination_aware(service, "Swiss trip", request, [], top_k=2)
        self.assertTrue(result["success"])
        self.assertLessEqual(result["result_count"], 2)
        self.assertGreaterEqual(len(service.calls), 3)

    def test_one_failed_scope_does_not_discard_other_scope_results(self):
        class PartiallyFailingService(FakeService):
            def search(self, **kwargs):
                if kwargs["destination"] == "Lucerne":
                    raise RuntimeError("temporary retrieval outage")
                return super().search(**kwargs)

        service = PartiallyFailingService()
        request = {"verified_cities": [
            {"status": "identified", "requested_name": "Lucerne", "country_name": "Switzerland"},
            {"status": "identified", "requested_name": "Interlaken", "country_name": "Switzerland"},
        ]}
        result = retrieve_destination_aware(service, "Swiss trip", request, [], top_k=5)
        self.assertTrue(result["success"])
        self.assertEqual(result["status"], "partial_failure")
        self.assertTrue(result["results"])
        self.assertEqual(len(result["failed_filters"]), 1)

    def test_no_verified_destination_does_not_fall_back_to_global_search(self):
        service = FakeService()
        result = retrieve_destination_aware(service, "travel ideas", {}, [], top_k=5)
        self.assertEqual(result["status"], "no_destination_filters")
        self.assertEqual(service.calls, [])


if __name__ == "__main__":
    unittest.main()
