
import unittest
from unittest.mock import MagicMock, patch

from rag.travel_knowledge_service import TravelKnowledgeService


class TestTravelKnowledgeService(unittest.TestCase):

    def setUp(self):
        self.service = TravelKnowledgeService(
            database_url="postgresql://test:test@localhost/test",
            model=MagicMock(),
        )

    @patch("rag.travel_knowledge_service.retrieve")
    @patch("rag.travel_knowledge_service.embed_query")
    @patch("rag.travel_knowledge_service.psycopg.connect")
    def test_successful_retrieval(
        self, mock_connect, mock_embed, mock_retrieve
    ):
        mock_embed.return_value = "[0.1,0.2,0.3]"

        mock_connection = MagicMock()
        mock_connect.return_value.__enter__.return_value = mock_connection

        mock_retrieve.return_value = [
            (
                "Marina Beach is a popular attraction in Chennai.",
                "Chennai",
                "India",
                "Tamil Nadu",
                "Chennai",
                "attractions",
                "Chennai",
                "https://en.wikivoyage.org/wiki/Chennai",
                "Creative Commons Attribution-Share Alike 4.0",
                "https://creativecommons.org/licenses/by-sa/4.0/deed.en",
                "5450133",
                0.20,
            )
        ]

        result = self.service.search(
            query="What are the attractions in Chennai?",
            destination="Chennai",
            category="attractions",
            top_k=5,
        )

        self.assertTrue(result["success"])
        self.assertEqual(result["result_count"], 1)
        self.assertEqual(
            result["results"][0]["destination"], "Chennai"
        )
        self.assertEqual(
            result["results"][0]["similarity"], 0.8
        )
        self.assertEqual(
            result["results"][0]["source"]["revision_id"], "5450133"
        )

        mock_embed.assert_called_once()
        mock_retrieve.assert_called_once()

    def test_empty_query_returns_validation_error(self):
        result = self.service.search(query=" ")

        self.assertFalse(result["success"])
        self.assertEqual(
            result["error"]["code"], "INVALID_QUERY"
        )

    def test_invalid_top_k_returns_validation_error(self):
        result = self.service.search(
            query="Chennai attractions",
            top_k=25,
        )

        self.assertFalse(result["success"])
        self.assertEqual(
            result["error"]["code"], "INVALID_TOP_K"
        )

    def test_invalid_category_returns_validation_error(self):
        result = self.service.search(
            query="Chennai attractions",
            category="invalid_category",
        )

        self.assertFalse(result["success"])
        self.assertEqual(
            result["error"]["code"], "INVALID_CATEGORY"
        )

    def test_region_cities_requires_destination(self):
        result = self.service.search(
            query="Tamil Nadu attractions",
            include_region_cities=True,
        )

        self.assertFalse(result["success"])
        self.assertEqual(
            result["error"]["code"], "INVALID_DESTINATION_FILTER"
        )

    @patch("rag.travel_knowledge_service.embed_query")
    def test_embedding_failure_returns_structured_error(self, mock_embed):
        mock_embed.side_effect = RuntimeError("Test embedding failure")

        result = self.service.search(
            query="Chennai attractions"
        )

        self.assertFalse(result["success"])
        self.assertEqual(
            result["error"]["code"], "EMBEDDING_ERROR"
        )
        self.assertIn(
            "Test embedding failure",
            result["error"]["technical_detail"],
        )

    @patch("rag.travel_knowledge_service.retrieve")
    @patch("rag.travel_knowledge_service.embed_query")
    @patch("rag.travel_knowledge_service.psycopg.connect")
    def test_database_failure_returns_structured_error(
        self, mock_connect, mock_embed, mock_retrieve
    ):
        mock_embed.return_value = "[0.1,0.2,0.3]"
        mock_connect.side_effect = RuntimeError("Test database failure")

        result = self.service.search(
            query="Chennai attractions"
        )

        self.assertFalse(result["success"])
        self.assertEqual(
            result["error"]["code"], "DATABASE_RETRIEVAL_ERROR"
        )

    @patch("rag.travel_knowledge_service.retrieve")
    @patch("rag.travel_knowledge_service.embed_query")
    @patch("rag.travel_knowledge_service.psycopg.connect")
    def test_similarity_threshold_filters_results(
        self, mock_connect, mock_embed, mock_retrieve
    ):
        mock_embed.return_value = "[0.1,0.2,0.3]"

        mock_connection = MagicMock()
        mock_connect.return_value.__enter__.return_value = mock_connection

        mock_retrieve.return_value = [
            (
                "High relevance result",
                "Chennai", "India", "Tamil Nadu", "Chennai",
                "attractions", "Chennai",
                "https://en.wikivoyage.org/wiki/Chennai",
                "CC BY-SA 4.0",
                "https://creativecommons.org/licenses/by-sa/4.0/deed.en",
                "5450133", 0.20,
            ),
            (
                "Low relevance result",
                "Chennai", "India", "Tamil Nadu", "Chennai",
                "attractions", "Chennai",
                "https://en.wikivoyage.org/wiki/Chennai",
                "CC BY-SA 4.0",
                "https://creativecommons.org/licenses/by-sa/4.0/deed.en",
                "5450133", 0.70,
            ),
        ]

        result = self.service.search(
            query="Chennai attractions",
            destination="Chennai",
            category="attractions",
            min_similarity=0.60,
        )

        self.assertTrue(result["success"])
        self.assertEqual(result["result_count"], 1)
        self.assertEqual(
            result["results"][0]["content"], "High relevance result"
        )


if __name__ == "__main__":
    unittest.main()
