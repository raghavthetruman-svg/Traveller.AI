
"""
Traveller.AI - Reusable Travel Knowledge RAG Service.

Provides semantic retrieval from PostgreSQL/pgvector.
Designed for reuse by LangGraph, Streamlit and other Traveller.AI components.
"""

import os
from functools import lru_cache
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from sentence_transformers import SentenceTransformer
from langsmith import traceable

from rag.retrieve_travel_knowledge import embed_query, retrieve


# ---------------------------------------------------------
# Configuration
# ---------------------------------------------------------

ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / ".env", override=False)

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"

VALID_CATEGORIES = {
    "getting_around",
    "attractions",
    "food",
    "accommodation",
    "practical",
    "culture",
    "climate",
    "general",
}


# ---------------------------------------------------------
# Load the embedding model only once
# ---------------------------------------------------------

@lru_cache(maxsize=1)
def load_embedding_model():
    """
    Loads and caches the embedding model.

    Subsequent service calls reuse the same model instead
    of downloading/loading it repeatedly.
    """
    return SentenceTransformer(MODEL_NAME)


# ---------------------------------------------------------
# Main RAG service
# ---------------------------------------------------------

class TravelKnowledgeService:

    def __init__(self, database_url=None, model=None):
        """
        Initialise the RAG service.

        database_url: Optional PostgreSQL connection string.
        model: Optional preloaded or test embedding model.
        """

        self.database_url = (
            database_url or os.getenv("DATABASE_URL")
        )

        self.model = model

    def _get_model(self):
        """Return the supplied model or cached embedding model."""

        if self.model is not None:
            return self.model

        return load_embedding_model()

    @traceable(
        name="Travel knowledge semantic retrieval",
        run_type="retriever",
    )
    def search(
        self,
        query,
        destination=None,
        country=None,
        category=None,
        top_k=5,
        include_region_cities=False,
        min_similarity=0.0,
    ):
        """
        Retrieve relevant travel knowledge.

        Returns a structured dictionary:

        {
            "success": True,
            "results": [...],
            "error": None
        }
        """

        # ---------------------------------------------
        # 1. Validate inputs
        # ---------------------------------------------

        if not isinstance(query, str) or not query.strip():
            return self._failure(
                "INVALID_QUERY",
                "A non-empty travel question is required."
            )

        if not isinstance(top_k, int) or not 1 <= top_k <= 20:
            return self._failure(
                "INVALID_TOP_K",
                "top_k must be an integer between 1 and 20."
            )

        if not isinstance(min_similarity, (int, float)):
            return self._failure(
                "INVALID_SIMILARITY",
                "min_similarity must be a number between 0 and 1."
            )

        if not 0.0 <= min_similarity <= 1.0:
            return self._failure(
                "INVALID_SIMILARITY",
                "min_similarity must be between 0 and 1."
            )

        if category is not None and category not in VALID_CATEGORIES:
            return self._failure(
                "INVALID_CATEGORY",
                f"Unsupported knowledge category: {category}"
            )

        if include_region_cities and not destination:
            return self._failure(
                "INVALID_DESTINATION_FILTER",
                "A destination is required when include_region_cities is enabled."
            )

        if not self.database_url:
            return self._failure(
                "DATABASE_CONFIGURATION_ERROR",
                "The PostgreSQL database connection is not configured."
            )

        # ---------------------------------------------
        # 2. Generate query embedding
        # ---------------------------------------------

        try:
            model = self._get_model()
            vector = embed_query(model, query.strip())

        except Exception as error:
            return self._failure(
                "EMBEDDING_ERROR",
                "Could not generate the travel query embedding.",
                error
            )

        # ---------------------------------------------
        # 3. Retrieve matching knowledge
        # ---------------------------------------------

        try:
            with psycopg.connect(
                self.database_url,
                connect_timeout=20
            ) as connection:

                rows = retrieve(
                    connection=connection,
                    vector=vector,
                    destination=destination,
                    country=country,
                    category=category,
                    top_k=top_k,
                    include_region_cities=include_region_cities,
                )

        except Exception as error:
            return self._failure(
                "DATABASE_RETRIEVAL_ERROR",
                "Could not retrieve travel knowledge from the database.",
                error
            )

        # ---------------------------------------------
        # 4. Convert database rows into structured data
        # ---------------------------------------------

        results = []

        for row in rows:

            (
                content,
                destination_name,
                result_country,
                region,
                city,
                knowledge_category,
                source_title,
                source_url,
                source_license,
                source_license_url,
                source_revision_id,
                distance,
            ) = row

            similarity = 1.0 - float(distance)

            if similarity < min_similarity:
                continue

            results.append({
                "content": content,

                "similarity": round(similarity, 4),

                "destination": destination_name,
                "country": result_country,
                "region": region,
                "city": city,

                "category": knowledge_category,

                "source": {
                    "title": source_title,
                    "url": source_url,
                    "license": source_license,
                    "license_url": source_license_url,
                    "revision_id": source_revision_id,
                },
            })

        # ---------------------------------------------
        # 5. Return successful response
        # ---------------------------------------------

        return {
            "success": True,
            "query": query,
            "filters": {
                "destination": destination,
                "country": country,
                "category": category,
                "include_region_cities": include_region_cities,
                "min_similarity": min_similarity,
                "top_k": top_k,
            },
            "result_count": len(results),
            "results": results,
            "error": None,
        }

    # -------------------------------------------------
    # Standardised failure response
    # -------------------------------------------------

    @staticmethod
    def _failure(code, message, exception=None):

        return {
            "success": False,
            "result_count": 0,
            "results": [],
            "error": {
                "code": code,
                "message": message,
                "technical_detail": (
                    f"{type(exception).__name__}: {exception}"
                    if exception else None
                ),
            },
        }
