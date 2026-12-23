
import unittest

from rag.travel_knowledge_service import TravelKnowledgeService


class TestTravelKnowledgeServiceLive(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.service = TravelKnowledgeService()

    def test_live_chennai_attractions_retrieval(self):
        result = self.service.search(
            query="What are the main attractions and sightseeing places in Chennai?",
            destination="Chennai",
            country="India",
            category="attractions",
            top_k=5,
        )

        self.assertTrue(
            result["success"],
            msg=f"RAG service failed: {result.get('error')}"
        )

        self.assertGreater(
            result["result_count"],
            0,
            "No Chennai attraction knowledge was retrieved."
        )

        for item in result["results"]:
            self.assertTrue(item["content"])
            self.assertEqual(item["destination"], "Chennai")
            self.assertEqual(item["country"], "India")
            self.assertIsNotNone(item["source"]["url"])
            self.assertIsNotNone(item["source"]["license"])

        print("\nLIVE RAG SERVICE RESULT")
        print("=======================")
        print(f"Results retrieved: {result['result_count']}")

        for index, item in enumerate(result["results"], 1):
            print(f"\nResult {index}")
            print(f"Similarity: {item['similarity']}")
            print(f"Category: {item['category']}")
            print(f"Source: {item['source']['title']}")
            print(f"URL: {item['source']['url']}")
            print(f"Content: {item['content'][:250]}...")

    def test_live_empty_result_is_successful(self):
        result = self.service.search(
            query="Information about an imaginary destination with no matching records",
            destination="Imaginary Destination 12345",
            country="Imaginary Country 12345",
            category="attractions",
            top_k=5,
        )

        self.assertTrue(
            result["success"],
            msg=f"Retrieval failed: {result.get('error')}"
        )
        self.assertEqual(result["result_count"], 0)
        self.assertEqual(result["results"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
