
"""
Traveller.AI - Wikivoyage Downloader

Downloads selected English Wikivoyage destination articles.

Features:
- Uses the official MediaWiki REST API.
- Caches downloaded articles locally.
- Preserves article revision and licence metadata.
- Applies a 30-second delay between uncached requests.
- Saves readable text and original HTML.
"""

import argparse
import json
import os
import re
import sys
import time

from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from dotenv import load_dotenv


# ---------------------------------------------------------
# CONFIGURATION
# ---------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]

OUTPUT_DIR = (
    PROJECT_ROOT
    / "data"
    / "rag_sources"
    / "wikivoyage"
)

API_BASE_URL = "https://en.wikivoyage.org/w/rest.php/v1/page"

MINIMUM_REQUEST_INTERVAL_SECONDS = 30

DEFAULT_ARTICLES = [
    "Goa",
    "Switzerland",
    "Japan",
    "Georgia",
    "South India",
    "Mumbai",
    "Italy",
    "West Coast (United States)",
    "United Kingdom",
    "Australia",
    "New Zealand",
]

load_dotenv(
    dotenv_path=PROJECT_ROOT / ".env",
    override=False,
)

CONTACT = os.getenv("WIKIVOYAGE_CONTACT", "").strip()

USER_AGENT = (
    f"TravellerAI/0.1 (contact: {CONTACT or 'contact-not-configured'}) "
    "Python urllib"
)


# ---------------------------------------------------------
# HTML EXTRACTION
# ---------------------------------------------------------

class ArticleHTMLParser(HTMLParser):
    """Extract readable text from article HTML."""

    BLOCK_TAGS = {
        "p", "div", "section", "article",
        "h1", "h2", "h3", "h4", "h5", "h6",
        "li", "br", "tr", "blockquote",
    }

    SKIP_TAGS = {
        "script", "style", "noscript", "svg",
        "nav", "footer", "button",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):

        if tag in self.SKIP_TAGS:
            self.skip_depth += 1
            return

        if self.skip_depth:
            return

        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):

        if tag in self.SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1
            return

        if self.skip_depth:
            return

        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):

        if not self.skip_depth:
            cleaned = data.strip()

            if cleaned:
                self.parts.append(cleaned)

    def get_text(self):

        text = " ".join(self.parts)

        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r" *\n *", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)

        return text.strip()


def extract_article_text(html):
    parser = ArticleHTMLParser()
    parser.feed(html or "")
    return parser.get_text()


# ---------------------------------------------------------
# FILE HANDLING
# ---------------------------------------------------------

def safe_filename(title):
    value = title.lower().strip()
    value = re.sub(r"[^a-z0-9]+", "_", value)

    return value.strip("_") + ".json"


def load_cached_article(title):

    path = OUTPUT_DIR / safe_filename(title)

    if not path.exists():
        return None

    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)

        print(f"CACHE HIT: {title}")

        return data

    except (OSError, json.JSONDecodeError) as exc:

        print(
            f"WARNING: Invalid cache for {title}: {exc}"
        )

        return None


def save_article(article):

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    path = OUTPUT_DIR / safe_filename(
        article["requested_title"]
    )

    with path.open("w", encoding="utf-8") as file:

        json.dump(
            article,
            file,
            ensure_ascii=False,
            indent=2,
        )

    return path


# ---------------------------------------------------------
# WIKIVOYAGE API
# ---------------------------------------------------------

def download_article(title):

    encoded_title = quote(
        title.replace(" ", "_"),
        safe="",
    )

    api_url = (
        f"{API_BASE_URL}/{encoded_title}/with_html"
    )

    request = Request(
        api_url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
        method="GET",
    )

    print(f"Downloading: {title}")

    try:

        with urlopen(request, timeout=30) as response:

            payload = json.loads(
                response.read().decode("utf-8")
            )

    except HTTPError as exc:

        raise RuntimeError(
            f"HTTP {exc.code} returned for '{title}'."
        ) from exc

    except URLError as exc:

        raise RuntimeError(
            f"Network error for '{title}': {exc.reason}"
        ) from exc

    except (
        TimeoutError,
        json.JSONDecodeError,
    ) as exc:

        raise RuntimeError(
            f"Invalid or timed-out response for '{title}': {exc}"
        ) from exc

    actual_title = payload.get("title") or title

    revision = payload.get("latest") or {}

    license_data = payload.get("license") or {}

    html = payload.get("html")

    if not html:

        raise RuntimeError(
            f"No article HTML returned for '{title}'."
        )

    article_text = extract_article_text(html)

    if len(article_text) < 200:

        raise RuntimeError(
            f"Extracted content for '{title}' is too short."
        )

    revision_id = revision.get("id")

    revision_timestamp = revision.get("timestamp")

    license_title = license_data.get("title")

    license_url = license_data.get("url")

    if not license_title or not license_url:

        raise RuntimeError(
            f"Licence metadata missing for '{title}'."
        )

    if not revision_id:

        raise RuntimeError(
            f"Revision ID missing for '{title}'."
        )

    article_url = (
        "https://en.wikivoyage.org/wiki/"
        + quote(
            actual_title.replace(" ", "_"),
            safe="/",
        )
    )

    article = {

        "source_name": "Wikivoyage",

        "requested_title": title,

        "source_title": actual_title,

        "source_url": article_url,

        "source_history_url": (
            article_url + "?action=history"
        ),

        "source_revision_id": str(revision_id),

        "source_updated_at": revision_timestamp,

        "source_license": license_title,

        "source_license_url": license_url,

        "language": "en",

        "retrieved_at": datetime.now(
            timezone.utc
        ).isoformat(),

        "content": article_text,

        "raw_html": html,

        "api_url": api_url,
    }

    return article


# ---------------------------------------------------------
# DOWNLOAD ORCHESTRATION
# ---------------------------------------------------------

def download_articles(titles):

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    downloaded = []

    previous_request_time = None

    for title in titles:

        cached = load_cached_article(title)

        if cached:

            downloaded.append(cached)

            continue

        if previous_request_time is not None:

            elapsed = (
                time.monotonic()
                - previous_request_time
            )

            remaining = (
                MINIMUM_REQUEST_INTERVAL_SECONDS
                - elapsed
            )

            if remaining > 0:

                print(
                    f"Waiting {remaining:.0f} seconds "
                    "before the next request..."
                )

                time.sleep(remaining)

        previous_request_time = time.monotonic()

        article = download_article(title)

        saved_path = save_article(article)

        downloaded.append(article)

        print(f"Saved: {saved_path}")

        print(
            f"  Returned title: {article['source_title']}"
        )

        print(
            f"  Revision: {article['source_revision_id']}"
        )

        print(
            f"  Licence: {article['source_license']}"
        )

        print(
            f"  Characters: {len(article['content']):,}"
        )

    return downloaded


# ---------------------------------------------------------
# MAIN
# ---------------------------------------------------------

def main():

    parser = argparse.ArgumentParser(
        description=(
            "Download Wikivoyage destination articles."
        )
    )

    parser.add_argument(
        "articles",
        nargs="*",
        help="Article titles to download.",
    )

    args = parser.parse_args()

    titles = args.articles or DEFAULT_ARTICLES

    print("=" * 60)

    print(
        "TRAVELLER.AI - WIKIVOYAGE DOWNLOAD"
    )

    print("=" * 60)

    print("Articles:", ", ".join(titles))

    print("Output:", OUTPUT_DIR)

    print(
        "Minimum delay between uncached requests:",
        MINIMUM_REQUEST_INTERVAL_SECONDS,
        "seconds",
    )

    print()

    if not CONTACT:

        print(
            "WARNING: WIKIVOYAGE_CONTACT is not configured. "
            "Add your public project URL or contact email "
            "to the .env file."
        )

    articles = download_articles(titles)

    print("\n" + "=" * 60)

    print("DOWNLOAD SUMMARY")

    print("=" * 60)

    print(
        "Articles available:",
        len(articles),
    )

    for article in articles:

        print(
            f"- {article['requested_title']} -> "
            f"{article['source_title']} "
            f"({len(article['content']):,} characters)"
        )

    print("\nOriginal HTML and metadata preserved.")

    print("No database records have been created yet.")


if __name__ == "__main__":

    try:
        main()

    except Exception as exc:

        print(
            f"\nDOWNLOAD FAILED: {exc}",
            file=sys.stderr,
        )

        sys.exit(1)
