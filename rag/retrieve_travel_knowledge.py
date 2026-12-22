"""
Traveller.AI - semantic retrieval from PostgreSQL/pgvector.

Examples:
  python rag/retrieve_travel_knowledge.py "What are the main attractions in Chennai?"
  python rag/retrieve_travel_knowledge.py "Tamil Nadu destinations" --destination "Tamil Nadu"
  python rag/retrieve_travel_knowledge.py "vegetarian food" --country India --top-k 8
  python rag/retrieve_travel_knowledge.py "things to do" --destination "Tamil Nadu" --include-region-cities
"""
import argparse
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from sentence_transformers import SentenceTransformer

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=False)
DATABASE_URL = os.getenv("DATABASE_URL")
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_DIMENSIONS = 384


def build_parser():
    parser = argparse.ArgumentParser(
        description="Search Traveller.AI travel knowledge using semantic retrieval."
    )
    parser.add_argument("query", help="Natural-language travel question.")
    parser.add_argument("--destination", help="Exact destination name, e.g. Chennai or Tamil Nadu.")
    parser.add_argument("--country", help="Country filter, e.g. India.")
    parser.add_argument(
        "--category",
        choices=["getting_around", "attractions", "food", "accommodation",
                 "practical", "culture", "climate", "general"],
    )
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument(
        "--include-region-cities",
        action="store_true",
        help="Also include city chunks whose region matches --destination.",
    )
    parser.add_argument(
        "--min-similarity", type=float, default=0.0,
        help="Hide results below this cosine similarity (0.0 to 1.0).",
    )
    return parser


def embed_query(model, query):
    embedding = model.encode(
        query, normalize_embeddings=True, convert_to_numpy=True
    )
    if len(embedding) != EMBEDDING_DIMENSIONS:
        raise RuntimeError(
            f"Expected {EMBEDDING_DIMENSIONS}-dimension embedding; got {len(embedding)}."
        )
    return "[" + ",".join(f"{float(value):.8f}" for value in embedding) + "]"


def retrieve(connection, vector, destination=None, country=None,
             category=None, top_k=5, include_region_cities=False):
    sql = """
        SELECT c.content, c.destination_name, c.country, c.region, c.city,
               c.knowledge_category, c.source_title, c.source_url,
               c.source_license, c.source_license_url, c.source_revision_id,
               (c.embedding <=> %s::vector) AS distance
        FROM rag.chunks AS c
        WHERE (
            %s::text IS NULL
            OR LOWER(COALESCE(c.destination_name, '')) = LOWER(%s::text)
            OR (
                %s::boolean = TRUE
                AND LOWER(COALESCE(c.region, '')) = LOWER(%s::text)
            )
        )
        AND (%s::text IS NULL OR LOWER(COALESCE(c.country, '')) = LOWER(%s::text))
        AND (%s::text IS NULL OR c.knowledge_category = %s::text)
        ORDER BY c.embedding <=> %s::vector
        LIMIT %s
    """
    params = (
        vector,
        destination, destination, include_region_cities, destination,
        country, country, category, category, vector, top_k,
    )
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall()


def main():
    args = build_parser().parse_args()
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing from the project .env file.")
    if not 1 <= args.top_k <= 20:
        raise ValueError("--top-k must be between 1 and 20.")
    if not 0.0 <= args.min_similarity <= 1.0:
        raise ValueError("--min-similarity must be between 0.0 and 1.0.")
    if args.include_region_cities and not args.destination:
        raise ValueError("--include-region-cities requires --destination.")

    print(f"Loading embedding model: {MODEL_NAME}")
    model = SentenceTransformer(MODEL_NAME)
    vector = embed_query(model, args.query)

    with psycopg.connect(DATABASE_URL, connect_timeout=20) as connection:
        rows = retrieve(
            connection, vector, args.destination, args.country,
            args.category, args.top_k, args.include_region_cities,
        )

    rows = [row for row in rows if 1.0 - float(row[11]) >= args.min_similarity]

    print("\n" + "=" * 78)
    print("TRAVELLER.AI - RAG RETRIEVAL RESULTS")
    print("=" * 78)
    print(f"Question: {args.query}")
    print(
        f"Filters: destination={args.destination or 'Any'}, "
        f"country={args.country or 'Any'}, category={args.category or 'Any'}, "
        f"include region cities={args.include_region_cities}"
    )
    print(f"Results returned: {len(rows)} (requested top-k={args.top_k})")
    if not rows:
        print("No matching knowledge found above the requested similarity threshold.")
        return

    for i, row in enumerate(rows, 1):
        (content, dest, country, region, city, cat, title, url,
         licence, licence_url, revision, distance) = row
        print("\n" + "-" * 78)
        print(f"RESULT {i} | cosine similarity={1.0-float(distance):.4f} | {cat}")
        print(f"Destination: {dest or 'Unmapped'} | Country: {country or 'Unmapped'}")
        print(f"Region: {region or 'Not specified'} | City: {city or 'Not specified'}")
        print(f"Source article: {title} | Revision: {revision or 'Unknown'}")
        print(f"URL: {url}")
        print(f"Licence: {licence} | Licence URL: {licence_url or 'Not supplied'}")
        print("\nRetrieved text:\n")
        print(content)

    print("\n" + "=" * 78)
    print("End of retrieval results.")
    print("=" * 78)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"RAG RETRIEVAL FAILED: {type(error).__name__}: {error}", file=sys.stderr)
        sys.exit(1)
