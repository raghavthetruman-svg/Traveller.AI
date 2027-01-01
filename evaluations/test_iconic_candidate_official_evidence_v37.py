import unittest
from unittest.mock import Mock, patch

from agents.iconic_candidate_official_evidence import (
    _extract_jsonld,
    _official_website_from_entity,
    discover_official_source_evidence,
)


class FakeResponse:
    def __init__(self, payload=None, text="", headers=None, url="https://official.example/visit"):
        self._payload = payload
        self.text = text
        self.headers = headers or {"content-type": "text/html"}
        self.url = url

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class OfficialEvidenceV37Tests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        public_dns = [(None, None, None, None, ("93.184.216.34", 443))]
        self.dns_patch = patch("agents.iconic_candidate_official_evidence.socket.getaddrinfo", return_value=public_dns)
        self.dns_patch.start()
        self.addCleanup(self.dns_patch.stop)

    def test_extracts_only_explicit_jsonld_facts(self):
        html = '<script type="application/ld+json">{"@context":"https://schema.org","@type":"TouristAttraction","name":"Example Museum","isAccessibleForFree":true,"openingHours":"Mo-Su 09:00-17:00"}</script>'
        records = _extract_jsonld(html)
        self.assertEqual(len(records), 1)
        self.assertTrue(records[0]["isAccessibleForFree"])
        self.assertEqual(records[0]["openingHours"], "Mo-Su 09:00-17:00")

    def test_ignores_malformed_jsonld(self):
        self.assertEqual(_extract_jsonld('<script type="application/ld+json">{bad}</script>'), [])

    def test_reads_wikidata_official_website_claim(self):
        payload = {"entities": {"Q123": {"claims": {"P856": [
            {"mainsnak": {"datavalue": {"value": "https://museum.org"}}}
        ]}}}}
        self.assertEqual(_official_website_from_entity(payload, "Q123"), "https://museum.org")

    def test_missing_qid_is_skipped_without_network_when_disabled(self):
        client = Mock()
        result = discover_official_source_evidence(
            {"iconic_candidates": [{"name": "No ID"}]}, client=client, max_candidates=2
        )
        self.assertEqual(result["status"], "disabled")
        client.get.assert_not_called()

    @patch.dict("os.environ", {"TRAVELLER_ENABLE_OFFICIAL_SOURCE_LOOKUP": "true"})
    def test_discovers_source_and_extracts_jsonld_without_verification_promotion(self):
        client = Mock()
        client.get.side_effect = [
            FakeResponse(payload={"entities": {"Q123": {"claims": {"P856": [
                {"mainsnak": {"datavalue": {"value": "https://museum.org"}}}
            ]}}}}),
            FakeResponse(
                text='<script type="application/ld+json">{"@type":"TouristAttraction","name":"Example Museum","isAccessibleForFree":true}</script>'
            ),
        ]
        result = discover_official_source_evidence(
            {"iconic_candidates": [{"name": "Example Museum", "wikidata_id": "Q123"}]},
            client=client,
        )
        self.assertEqual(result["sources_found_total"], 1)
        self.assertEqual(result["structured_data_found_total"], 1)
        self.assertEqual(result["verification_promotions_total"], 0)
        self.assertEqual(result["candidates"][0]["verification_status"], "not_verified")

    @patch.dict("os.environ", {"TRAVELLER_ENABLE_OFFICIAL_SOURCE_LOOKUP": "true"})
    def test_provider_failure_is_reported_without_raising(self):
        client = Mock()
        client.get.side_effect = RuntimeError("provider unavailable")
        result = discover_official_source_evidence(
            {"iconic_candidates": [{"name": "Example", "wikidata_id": "Q123"}]},
            client=client,
        )
        self.assertEqual(result["candidates"][0]["status"], "failed")
        self.assertEqual(result["verification_promotions_total"], 0)

    @patch.dict("os.environ", {"TRAVELLER_ENABLE_OFFICIAL_SOURCE_LOOKUP": "false"})
    def test_disabled_provider_does_not_call_network(self):
        client = Mock()
        result = discover_official_source_evidence(
            {"iconic_candidates": [{"name": "Example", "wikidata_id": "Q123"}]},
            client=client,
        )
        self.assertEqual(result["status"], "disabled")
        client.get.assert_not_called()

    def test_invalid_input_returns_structured_result(self):
        result = discover_official_source_evidence(None)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["candidates"], [])


if __name__ == "__main__":
    unittest.main()
