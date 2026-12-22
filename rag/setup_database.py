
"""
Traveller.AI — RAG database setup

Creates an isolated 'rag' schema in the existing PostgreSQL database.
Does not modify the existing geo, auth, storage or other schemas.
"""

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(dotenv_path=PROJECT_ROOT / ".env", override=False)

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is not configured in the project .env file.")


CREATE_SCHEMA_SQL = """
CREATE SCHEMA IF NOT EXISTS rag;

CREATE TABLE IF NOT EXISTS rag.documents (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_name TEXT NOT NULL,
    source_title TEXT NOT NULL,
    source_url TEXT NOT NULL,
    source_revision_id TEXT,
    source_license TEXT NOT NULL,
    destination_name TEXT,
    country TEXT,
    region TEXT,
    city TEXT,
    language TEXT NOT NULL DEFAULT 'en',
    retrieved_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    source_updated_at TIMESTAMPTZ,
    content_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT uq_rag_document_source
        UNIQUE (source_name, source_url, content_hash)
);

CREATE TABLE IF NOT EXISTS rag.chunks (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id BIGINT NOT NULL
        REFERENCES rag.documents(id) ON DELETE CASCADE,

    chunk_index INTEGER NOT NULL,
    content TEXT NOT NULL,
    embedding VECTOR(384) NOT NULL,

    destination_name TEXT,
    country TEXT,
    region TEXT,
    city TEXT,
    knowledge_category TEXT NOT NULL DEFAULT 'general',

    source_name TEXT NOT NULL,
    source_title TEXT NOT NULL,
    source_url TEXT NOT NULL,
    source_license TEXT NOT NULL,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT uq_rag_document_chunk
        UNIQUE (document_id, chunk_index)
);

CREATE INDEX IF NOT EXISTS idx_rag_chunks_destination
    ON rag.chunks (destination_name);

CREATE INDEX IF NOT EXISTS idx_rag_chunks_country
    ON rag.chunks (country);

CREATE INDEX IF NOT EXISTS idx_rag_chunks_category
    ON rag.chunks (knowledge_category);

CREATE INDEX IF NOT EXISTS idx_rag_chunks_document
    ON rag.chunks (document_id);

CREATE INDEX IF NOT EXISTS idx_rag_chunks_embedding
    ON rag.chunks
    USING hnsw (embedding vector_cosine_ops);
"""


def setup_database():
    print("Connecting to Traveller.AI PostgreSQL database...")

    with psycopg.connect(DATABASE_URL, connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")
            cur.execute(CREATE_SCHEMA_SQL)

            cur.execute("""
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'rag'
                ORDER BY table_name
            """)

            tables = [row[0] for row in cur.fetchall()]

        conn.commit()

    print("\nRAG database setup successful.")
    print("Created or verified schema: rag")

    for table in tables:
        print(f"  - rag.{table}")

    print("\nExisting geographic tables were not modified.")


if __name__ == "__main__":
    setup_database()
