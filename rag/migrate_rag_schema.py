"""
Traveller.AI - RAG schema migration

Adds source attribution/revision columns required by rag/ingest_wikivoyage.py.
Safe to run more than once: uses ADD COLUMN IF NOT EXISTS.
Does not delete or rewrite existing RAG records.
"""

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env", override=False)

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is not configured in the project .env file.")

MIGRATION_SQL = """
ALTER TABLE rag.documents
    ADD COLUMN IF NOT EXISTS source_license_url TEXT,
    ADD COLUMN IF NOT EXISTS source_history_url TEXT;

ALTER TABLE rag.chunks
    ADD COLUMN IF NOT EXISTS source_license_url TEXT,
    ADD COLUMN IF NOT EXISTS source_revision_id TEXT;
"""

REQUIRED_COLUMNS = {
    "rag.documents": {"source_license_url", "source_history_url"},
    "rag.chunks": {"source_license_url", "source_revision_id"},
}


def main():
    print("Connecting to Traveller.AI PostgreSQL database...")
    with psycopg.connect(DATABASE_URL, connect_timeout=20) as conn:
        with conn.cursor() as cur:
            cur.execute(MIGRATION_SQL)
            cur.execute("""
                SELECT table_schema || '.' || table_name, column_name
                FROM information_schema.columns
                WHERE table_schema = 'rag'
            """)
            actual = {}
            for table, column in cur.fetchall():
                actual.setdefault(table, set()).add(column)

            missing = []
            for table, columns in REQUIRED_COLUMNS.items():
                absent = columns - actual.get(table, set())
                if absent:
                    missing.append(f"{table}: {', '.join(sorted(absent))}")

            if missing:
                raise RuntimeError("Migration verification failed: " + "; ".join(missing))

        conn.commit()

    print("RAG schema migration successful.")
    print("Verified:")
    print("  rag.documents: source_license_url, source_history_url")
    print("  rag.chunks: source_license_url, source_revision_id")
    print("Existing RAG records were not deleted or rewritten.")


if __name__ == "__main__":
    main()
