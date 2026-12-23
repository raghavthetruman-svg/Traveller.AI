"""Heading-aware Wikivoyage ingestion into PostgreSQL/pgvector.

The processing fingerprint includes the source HTML, destination metadata,
chunking settings, category rules, and embedding model. Re-ingestion therefore
rebuilds records when either source content or ingestion logic changes.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / "data" / "rag_sources" / "wikivoyage"

load_dotenv(ROOT / ".env", override=False)

DB = os.getenv("DATABASE_URL")
MODEL = "sentence-transformers/all-MiniLM-L6-v2"
MIN_CHARS = 2000
WORDS = 120
OVERLAP = 20
DIM = 384

# Increment this when ingestion behaviour changes in a way that is not
# represented by the settings/rules included in the fingerprint below.
INGESTION_VERSION = "2.0"

# Explicit mappings only. Unknown titles remain searchable but are not assigned
# an inferred country/region/city.
META = {
    "goa.json": ("Goa", "India", "Goa", None),
    "switzerland.json": ("Switzerland", "Switzerland", None, None),
    "japan.json": ("Japan", "Japan", None, None),
    "georgia_country.json": ("Georgia", "Georgia", None, None),
    "south_india.json": ("Southern India", "India", "Southern India", None),
    "mumbai.json": ("Mumbai", "India", "Maharashtra", "Mumbai"),
    "italy.json": ("Italy", "Italy", None, None),
    "california.json": ("California", "United States", "California", None),
    "pacific_northwest.json": (
        "Pacific Northwest", "United States", "Pacific Northwest", None
    ),
    "united_kingdom.json": ("United Kingdom", "United Kingdom", None, None),
    "australia.json": ("Australia", "Australia", None, None),
    "new_zealand.json": ("New Zealand", "New Zealand", None, None),
    "lucerne.json": ("Lucerne", "Switzerland", "Lucerne", "Lucerne"),
    "interlaken.json": (
        "Interlaken", "Switzerland", "Bernese Oberland", "Interlaken"
    ),
    "zurich.json": ("Zurich", "Switzerland", "Zurich", "Zurich"),
    "geneva.json": ("Geneva", "Switzerland", "Geneva", "Geneva"),
    "tokyo.json": ("Tokyo", "Japan", "Tokyo", "Tokyo"),
    "kyoto.json": ("Kyoto", "Japan", "Kyoto", "Kyoto"),
    "osaka.json": ("Osaka", "Japan", "Osaka", "Osaka"),
    "tbilisi.json": ("Tbilisi", "Georgia", "Tbilisi", "Tbilisi"),
    "batumi.json": ("Batumi", "Georgia", "Adjara", "Batumi"),
    "rome.json": ("Rome", "Italy", "Lazio", "Rome"),
    "florence.json": ("Florence", "Italy", "Tuscany", "Florence"),
    "venice.json": ("Venice", "Italy", "Veneto", "Venice"),
    "panaji.json": ("Panaji", "India", "Goa", "Panaji"),
    "margao.json": ("Margao", "India", "Goa", "Margao"),
    "kochi.json": ("Kochi", "India", "Kerala", "Kochi"),
    "munnar.json": ("Munnar", "India", "Kerala", "Munnar"),
    "mysore.json": ("Mysore", "India", "Karnataka", "Mysore"),
    "tamil_nadu.json": ("Tamil Nadu", "India", "Tamil Nadu", None),
    "chennai.json": ("Chennai", "India", "Tamil Nadu", "Chennai"),
    "los_angeles.json": (
        "Los Angeles", "United States", "California", "Los Angeles"
    ),
    "san_francisco.json": (
        "San Francisco", "United States", "California", "San Francisco"
    ),
    "seattle.json": ("Seattle", "United States", "Washington", "Seattle"),
    "london.json": ("London", "United Kingdom", "England", "London"),
    "edinburgh.json": ("Edinburgh", "United Kingdom", "Scotland", "Edinburgh"),
    "sydney.json": (
        "Sydney", "Australia", "New South Wales", "Sydney"
    ),
    "melbourne.json": ("Melbourne", "Australia", "Victoria", "Melbourne"),
    "auckland.json": (
        "Auckland", "New Zealand", "Auckland Region", "Auckland"
    ),
    "queenstown_new_zealand.json": (
        "Queenstown", "New Zealand", "Otago", "Queenstown"
    ),
}

# Match complete heading phrases, not arbitrary substrings. In particular,
# "Drink" and "Bars" are deliberately NOT classified as food.
CATEGORY_RULES = {
    "getting_around": {
        "get in", "get around", "transport", "transportation",
        "by train", "by bus", "by car", "by plane", "by boat",
        "by taxi", "by bicycle", "by bike", "by metro", "by tram",
        "by ferry", "fares", "tickets", "public transport",
    },
    "attractions": {
        "see", "do", "sights", "museums", "attractions", "parks",
        "mountains", "beaches", "what to see", "what to do",
        "landmarks", "hiking", "walks", "outdoors", "activities",
    },
    "food": {
        "eat", "food", "restaurants", "restaurant", "cuisine",
        "where to eat",
    },
    "accommodation": {
        "sleep", "stay", "accommodation", "hotels", "hostels",
        "where to stay",
    },
    "practical": {
        "visitor information", "visa", "visas", "entry requirements",
        "passports visas and documentation", "safety", "stay safe",
        "tourist scams", "scams and cons", "crime", "health",
        "healthcare", "medical care", "medical costs and travel insurance",
        "hospitals", "emergencies", "emergency services", "money",
        "money changers", "currency", "banking", "bank accounts",
        "credit cards and debit cards", "tipping", "consulates", "embassies",
        "internet", "internet and manga cafes", "wifi access", "wi fi access",
        "mobile phones", "mobile", "telephone", "by phone", "by internet",
        "connect", "communications", "communication", "cope",
    },
    "culture": {
        "understand", "history", "culture", "people", "language",
        "religion", "respect",
    },
    "climate": {
        "climate", "weather", "when to go", "seasons",
    },
}

def clean(value):
    return re.sub(r"\s+", " ", value or "").strip()


def canonical(url):
    parsed = urlsplit(url.strip())
    return urlunsplit((
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        parsed.path.rstrip("/"),
        "",
        "",
    ))


def normalise_heading(heading):
    heading = clean(heading).casefold()
    heading = re.sub(r"\[[^\]]*\]", "", heading)
    heading = re.sub(r"[^a-z0-9 ]+", " ", heading)
    return clean(heading)


def category(heading):
    """Return a category using exact, normalised heading matches."""
    normalised = normalise_heading(heading)

    for category_name, headings in CATEGORY_RULES.items():
        if normalised in headings:
            return category_name

    # Wikivoyage headings sometimes contain a short descriptive suffix.
    # Match known phrases as complete word sequences, not substrings.
    for category_name, headings in CATEGORY_RULES.items():
        for known_heading in headings:
            if re.search(
                rf"(?<!\w){re.escape(known_heading)}(?!\w)",
                normalised,
            ):
                return category_name

    # Drink, bars and other unmatched sections remain general. This prevents
    # alcohol/nightlife content from contaminating food-only retrieval.
    return "general"


class Parser(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "button"}
    BLOCK = {"p", "li", "blockquote", "tr", "div"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.heading = "Introduction"
        self.heading_buffer = None
        self.heading_tag = None
        self.buffer = []
        self.blocks = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
            return
        if self.skip:
            return

        if re.fullmatch(r"h[1-6]", tag):
            self.flush()
            self.heading_buffer = []
            self.heading_tag = tag
        elif tag in self.BLOCK or tag == "br":
            self.flush()

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
            return
        if self.skip:
            return

        if self.heading_buffer is not None and tag == self.heading_tag:
            heading = clean(" ".join(self.heading_buffer))
            if heading:
                self.heading = heading
            self.heading_buffer = None
            self.heading_tag = None
        elif tag in self.BLOCK:
            self.flush()

    def handle_data(self, data):
        if self.skip:
            return
        value = clean(data)
        if value:
            target = (
                self.heading_buffer
                if self.heading_buffer is not None
                else self.buffer
            )
            target.append(value)

    def flush(self):
        text = clean(" ".join(self.buffer))
        if text:
            self.blocks.append((self.heading, text))
        self.buffer = []

    def result(self):
        self.flush()
        return self.blocks


def split_words(text):
    words = text.split()
    output = []
    start = 0

    while start < len(words):
        end = min(start + WORDS, len(words))
        output.append(" ".join(words[start:end]))

        if end == len(words):
            break

        start = max(start + 1, end - OVERLAP)

    return output


def make_chunks(html):
    parser = Parser()
    parser.feed(html or "")
    parser.close()

    # Combine adjacent paragraphs/list items under the same heading before
    # chunking, avoiding tiny embedding records.
    sections = []
    for heading, body in parser.result():
        if sections and sections[-1][0] == heading:
            sections[-1][1].append(body)
        else:
            sections.append((heading, [body]))

    chunks = []
    for heading, paragraphs in sections:
        section_text = " ".join(paragraphs)
        for piece in split_words(section_text):
            chunks.append((
                f"Section: {heading}\n{piece}",
                category(heading),
            ))

    return chunks


def timestamp(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def vector_text(vector):
    return "[" + ",".join(f"{float(value):.8f}" for value in vector) + "]"


def content_fingerprint(article, metadata):
    """Fingerprint source and all settings that affect stored chunks/vectors."""
    payload = {
        "ingestion_version": INGESTION_VERSION,
        "source_title": article["source_title"],
        "source_content": article.get("content") or "",
        "raw_html": article.get("raw_html") or "",
        "destination_metadata": metadata,
        "chunking": {
            "min_chars": MIN_CHARS,
            "words": WORDS,
            "overlap": OVERLAP,
        },
        "embedding_model": MODEL,
        "embedding_dimensions": DIM,
        "category_rules": {
            category_name: sorted(headings)
            for category_name, headings in CATEGORY_RULES.items()
        },
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def load_articles():
    if not SOURCE_DIR.exists():
        raise FileNotFoundError(SOURCE_DIR)

    files = sorted(SOURCE_DIR.glob("*.json"))
    seen_urls = {}
    ready = []
    skipped = []

    for path in files:
        try:
            article = json.loads(path.read_text(encoding="utf-8"))
            content = article.get("content") or ""
            html = article.get("raw_html") or ""

            if len(content) < MIN_CHARS:
                skipped.append((
                    path.name,
                    f"short/disambiguation ({len(content)} chars)",
                ))
                continue

            required = (
                "source_name",
                "source_title",
                "source_url",
                "source_license",
                "source_license_url",
            )
            missing = [key for key in required if not article.get(key)]
            if missing:
                skipped.append((path.name, "missing " + ", ".join(missing)))
                continue

            if not html.strip():
                skipped.append((path.name, "raw_html empty"))
                continue

            source_url = canonical(article["source_url"])
            if source_url in seen_urls:
                skipped.append((
                    path.name,
                    f"duplicate URL; represented by {seen_urls[source_url]}",
                ))
                continue
            seen_urls[source_url] = path.name

            chunks = make_chunks(html)
            if not chunks:
                skipped.append((path.name, "no readable HTML blocks"))
                continue

            metadata = META.get(
                path.name,
                (article["source_title"], None, None, None),
            )
            digest = content_fingerprint(article, metadata)
            ready.append((path, article, metadata, chunks, digest))

        except Exception as error:
            skipped.append((path.name, f"error: {error}"))

    return files, ready, skipped


def main():
    parser = argparse.ArgumentParser(
        description="Ingest Wikivoyage articles into PostgreSQL/pgvector."
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    files, ready, skipped = load_articles()

    if args.limit < 0:
        raise ValueError("--limit must be zero or a positive integer.")
    if args.limit:
        ready = ready[:args.limit]

    print(
        f"Files found: {len(files)} | "
        f"eligible unique articles: {len(ready)}"
    )
    for filename, reason in skipped:
        print(f"SKIP {filename}: {reason}")

    for path, article, metadata, chunks, digest in ready:
        print(
            f"READY {path.name}: {len(chunks)} chunks | "
            f"{metadata[0]} | {metadata[1] or 'country not mapped'}"
        )
    print(f"Prepared chunks: {sum(len(item[3]) for item in ready)}")

    if args.dry_run:
        print("DRY RUN: no model loaded and no database writes.")
        return

    if not DB:
        raise RuntimeError("DATABASE_URL missing in .env")

    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(MODEL)
    if model.get_sentence_embedding_dimension() != DIM:
        raise RuntimeError(
            f"Embedding model must return {DIM} dimensions."
        )

    inserted = 0
    unchanged = 0
    chunk_count = 0

    with psycopg.connect(DB, connect_timeout=20) as connection:
        for path, article, metadata, chunks, digest in ready:
            destination, country, region, city = metadata

            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        SELECT content_hash
                        FROM rag.documents
                        WHERE source_name = %s AND source_url = %s
                        """,
                        (article["source_name"], article["source_url"]),
                    )
                    old_records = cursor.fetchall()

                    if old_records and all(
                        record[0] == digest for record in old_records
                    ):
                        unchanged += 1
                        connection.rollback()
                        print(f"UNCHANGED {path.name}")
                        continue

                    # Only compute embeddings when the article needs inserting
                    # or replacing.
                    texts = [chunk_text for chunk_text, _ in chunks]
                    vectors = model.encode(
                        texts,
                        batch_size=32,
                        show_progress_bar=False,
                        normalize_embeddings=True,
                        convert_to_numpy=True,
                    )

                    if old_records:
                        cursor.execute(
                            """
                            DELETE FROM rag.documents
                            WHERE source_name = %s AND source_url = %s
                            """,
                            (article["source_name"], article["source_url"]),
                        )

                    cursor.execute(
                        """
                        INSERT INTO rag.documents(
                            source_name, source_title, source_url,
                            source_revision_id, source_license,
                            source_license_url, source_history_url,
                            destination_name, country, region, city,
                            language, retrieved_at, source_updated_at,
                            content_hash
                        )
                        VALUES(
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, COALESCE(%s, NOW()), %s, %s
                        )
                        RETURNING id
                        """,
                        (
                            article["source_name"],
                            article["source_title"],
                            article["source_url"],
                            article.get("source_revision_id"),
                            article["source_license"],
                            article["source_license_url"],
                            article.get("source_history_url"),
                            destination,
                            country,
                            region,
                            city,
                            article.get("language", "en"),
                            timestamp(article.get("retrieved_at")),
                            timestamp(article.get("source_updated_at")),
                            digest,
                        ),
                    )
                    document_id = cursor.fetchone()[0]

                    rows = []
                    for index, ((text, knowledge_category), vector) in enumerate(
                        zip(chunks, vectors)
                    ):
                        rows.append((
                            document_id,
                            index,
                            text,
                            vector_text(vector),
                            destination,
                            country,
                            region,
                            city,
                            knowledge_category,
                            article["source_name"],
                            article["source_title"],
                            article["source_url"],
                            article["source_license"],
                            article["source_license_url"],
                            article.get("source_revision_id"),
                        ))

                    cursor.executemany(
                        """
                        INSERT INTO rag.chunks(
                            document_id, chunk_index, content, embedding,
                            destination_name, country, region, city,
                            knowledge_category, source_name, source_title,
                            source_url, source_license, source_license_url,
                            source_revision_id
                        )
                        VALUES(
                            %s, %s, %s, %s::vector, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s
                        )
                        """,
                        rows,
                    )

                connection.commit()
                inserted += 1
                chunk_count += len(chunks)
                print(f"STORED {path.name}: {len(chunks)} chunks")

            except Exception:
                connection.rollback()
                raise

    print(
        "\nINGESTION COMPLETE | "
        f"inserted/replaced articles={inserted} | "
        f"unchanged={unchanged} | chunks={chunk_count}"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"INGESTION FAILED: {error}", file=sys.stderr)
        sys.exit(1)
