"""Safe setup/migration for Traveller.AI's isolated PostgreSQL RAG schema."""
import os
from pathlib import Path
import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=False)
DB = os.getenv("DATABASE_URL")
if not DB:
    raise RuntimeError("DATABASE_URL is not configured in .env.")

def main():
    with psycopg.connect(DB, connect_timeout=20) as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
            cur.execute("""
            CREATE SCHEMA IF NOT EXISTS rag;
            CREATE TABLE IF NOT EXISTS rag.documents (
              id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
              source_name TEXT NOT NULL, source_title TEXT NOT NULL,
              source_url TEXT NOT NULL, source_revision_id TEXT,
              source_license TEXT NOT NULL, source_license_url TEXT,
              source_history_url TEXT, destination_name TEXT, country TEXT,
              region TEXT, city TEXT, language TEXT NOT NULL DEFAULT 'en',
              retrieved_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
              source_updated_at TIMESTAMPTZ, content_hash TEXT NOT NULL,
              created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
              CONSTRAINT uq_rag_document_source UNIQUE(source_name,source_url,content_hash)
            );
            CREATE TABLE IF NOT EXISTS rag.chunks (
              id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
              document_id BIGINT NOT NULL REFERENCES rag.documents(id) ON DELETE CASCADE,
              chunk_index INTEGER NOT NULL, content TEXT NOT NULL,
              embedding VECTOR(384) NOT NULL, destination_name TEXT,
              country TEXT, region TEXT, city TEXT,
              knowledge_category TEXT NOT NULL DEFAULT 'general',
              source_name TEXT NOT NULL, source_title TEXT NOT NULL,
              source_url TEXT NOT NULL, source_license TEXT NOT NULL,
              source_license_url TEXT, source_revision_id TEXT,
              created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
              CONSTRAINT uq_rag_document_chunk UNIQUE(document_id,chunk_index)
            );
            """)
            # Migrate installations created by the earlier setup script.
            cur.execute("ALTER TABLE rag.documents ADD COLUMN IF NOT EXISTS source_license_url TEXT")
            cur.execute("ALTER TABLE rag.documents ADD COLUMN IF NOT EXISTS source_history_url TEXT")
            cur.execute("ALTER TABLE rag.chunks ADD COLUMN IF NOT EXISTS source_license_url TEXT")
            cur.execute("ALTER TABLE rag.chunks ADD COLUMN IF NOT EXISTS source_revision_id TEXT")
            for sql in [
                "CREATE INDEX IF NOT EXISTS idx_rag_chunks_destination ON rag.chunks(destination_name)",
                "CREATE INDEX IF NOT EXISTS idx_rag_chunks_country ON rag.chunks(country)",
                "CREATE INDEX IF NOT EXISTS idx_rag_chunks_region ON rag.chunks(region)",
                "CREATE INDEX IF NOT EXISTS idx_rag_chunks_city ON rag.chunks(city)",
                "CREATE INDEX IF NOT EXISTS idx_rag_chunks_category ON rag.chunks(knowledge_category)",
                "CREATE INDEX IF NOT EXISTS idx_rag_chunks_document ON rag.chunks(document_id)",
                "CREATE INDEX IF NOT EXISTS idx_rag_chunks_embedding ON rag.chunks USING hnsw(embedding vector_cosine_ops)",
            ]:
                cur.execute(sql)
        conn.commit()
    print("RAG schema and attribution columns are ready. Existing records were not deleted.")

if __name__ == "__main__":
    main()
