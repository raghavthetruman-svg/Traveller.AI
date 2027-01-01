import unittest
from unittest.mock import Mock, patch

from agents.iconic_candidate_official_evidence import (
    MAX_CANDIDATES, _extract_jsonld, _identity_matches, _is_public_http_url,
    _official_website_from_entity, discover_official_source_evidence,
)


class FakeResponse:
    def __init__(self, payload=None, text="", headers=None, status_code=200):
        self._payload = payload
        self.text = text
        self.headers = headers or {"content-type": "text/html"}
        self.status_code = status_code
        self.content = text.encode("utf-8")

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


PUBLIC_DNS = [(None, None, None, None, ("93.184.216.34", 443))]


class OfficialEvidenceV38Tests(unittest.TestCase):
    def setUp(self):
        self.dns = patch("agents.iconic_candidate_official_evidence.socket.getaddrinfo", return_value=PUBLIC_DNS)
        self.dns.start()
        self.addCleanup(self.dns.stop)

    def _client(self, page_html, website="https://museum.org"):
        client = Mock()
        entity = {"entities": {"Q123": {"claims": {"P856": [
            {"mainsnak": {"datavalue": {"value": website}}}
        ]}}}}
        client.get.side_effect = [FakeResponse(payload=entity, headers={"content-type": "application/json"}),
                                  FakeResponse(text=page_html)]
        return client

    @patch.dict("os.environ", {"TRAVELLER_ENABLE_OFFICIAL_SOURCE_LOOKUP": "true"})
    def test_extracts_identity_matched_facts_without_promotion(self):
        client = self._client('<script type="application/ld+json">{"@type":"TouristAttraction","name":"Example Museum","isAccessibleForFree":true}</script>')
        result = discover_official_source_evidence({"iconic_candidates": [{"name": "Example Museum", "wikidata_id": "Q123"}]}, client=client)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["structured_data_found_total"], 1)
        self.assertEqual(result["verification_promotions_total"], 0)
        self.assertEqual(result["candidates"][0]["identity_match_status"], "matched")

    @patch.dict("os.environ", {"TRAVELLER_ENABLE_OFFICIAL_SOURCE_LOOKUP": "true"})
    def test_rejects_identity_mismatch(self):
        client = self._client('<script type="application/ld+json">{"@type":"TouristAttraction","name":"Different Place"}</script>')
        result = discover_official_source_evidence({"iconic_candidates": [{"name": "Example Museum", "wikidata_id": "Q123"}]}, client=client)
        self.assertEqual(result["candidates"][0]["status"], "source_retrieved_identity_unmatched")
        self.assertEqual(result["structured_data_found_total"], 0)
        self.assertEqual(result["status"], "partial")

    @patch.dict("os.environ", {"TRAVELLER_ENABLE_OFFICIAL_SOURCE_LOOKUP": "true"})
    def test_alias_is_accepted_for_identity_matching(self):
        records = [{"name": "Musee Exemple"}]
        matched, _ = _identity_matches({"name": "Example Museum", "aliases": ["Musee Exemple"]}, records)
        self.assertEqual(len(matched), 1)

    def test_rejects_local_and_private_urls(self):
        self.assertFalse(_is_public_http_url("http://127.0.0.1/admin"))
        self.assertFalse(_is_public_http_url("http://localhost/"))
        self.assertFalse(_is_public_http_url("https://service.example/"))
        with patch("agents.iconic_candidate_official_evidence.socket.getaddrinfo", return_value=[(None, None, None, None, ("10.0.0.8", 443))]):
            self.assertFalse(_is_public_http_url("https://private.example.org/"))

    def test_official_claim_rejects_non_http_and_local_hosts(self):
        payload = {"entities": {"Q123": {"claims": {"P856": [
            {"mainsnak": {"datavalue": {"value": "file:///etc/passwd"}}},
            {"mainsnak": {"datavalue": {"value": "http://127.0.0.1/"}}},
        ]}}}}
        self.assertIsNone(_official_website_from_entity(payload, "Q123"))

    @patch.dict("os.environ", {"TRAVELLER_ENABLE_OFFICIAL_SOURCE_LOOKUP": "true"})
    def test_redirect_to_private_address_is_blocked(self):
        client = Mock()
        entity = {"entities": {"Q123": {"claims": {"P856": [
            {"mainsnak": {"datavalue": {"value": "https://museum.org"}}}
        ]}}}}
        client.get.side_effect = [FakeResponse(payload=entity, headers={"content-type": "application/json"}),
                                  FakeResponse(headers={"location": "http://127.0.0.1/secret"}, status_code=302)]
        result = discover_official_source_evidence({"iconic_candidates": [{"name": "Example Museum", "wikidata_id": "Q123"}]}, client=client)
        self.assertEqual(result["candidates"][0]["status"], "failed")
        self.assertIn("blocked_unsafe_url_or_redirect", result["candidates"][0]["error"])

    @patch.dict("os.environ", {"TRAVELLER_ENABLE_OFFICIAL_SOURCE_LOOKUP": "true"})
    def test_response_size_limit_is_enforced(self):
        client = Mock()
        entity = {"entities": {"Q123": {"claims": {"P856": [
            {"mainsnak": {"datavalue": {"value": "https://museum.org"}}}
        ]}}}}
        client.get.side_effect = [FakeResponse(payload=entity, headers={"content-type": "application/json"}),
                                  FakeResponse(text="x" * 1_500_001)]
        result = discover_official_source_evidence({"iconic_candidates": [{"name": "Example Museum", "wikidata_id": "Q123"}]}, client=client)
        self.assertEqual(result["candidates"][0]["status"], "failed")
        self.assertIn("response_exceeds_size_limit", result["candidates"][0]["error"])

    @patch.dict("os.environ", {"TRAVELLER_ENABLE_OFFICIAL_SOURCE_LOOKUP": "true"})
    def test_candidate_limit_has_absolute_cap(self):
        candidates = [{"name": f"Place {i}"} for i in range(MAX_CANDIDATES + 5)]
        result = discover_official_source_evidence({"iconic_candidates": candidates}, client=Mock(), max_candidates=999)
        self.assertEqual(result["candidate_count"], MAX_CANDIDATES)

    @patch.dict("os.environ", {"TRAVELLER_ENABLE_OFFICIAL_SOURCE_LOOKUP": "false"})
    def test_disabled_lookup_does_not_call_network(self):
        client = Mock()
        result = discover_official_source_evidence({"iconic_candidates": [{"name": "Example"}]}, client=client)
        self.assertEqual(result["status"], "disabled")
        client.get.assert_not_called()

    def test_malformed_jsonld_is_ignored(self):
        self.assertEqual(_extract_jsonld('<script type="application/ld+json">{bad}</script>'), [])

    def test_invalid_input_returns_structured_result(self):
        result = discover_official_source_evidence(None)
        self.assertEqual(result["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
