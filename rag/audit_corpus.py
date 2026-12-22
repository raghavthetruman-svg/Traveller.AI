
"""
Traveller.AI - Wikivoyage Corpus Audit

Checks downloaded article files before RAG ingestion.

Reports:
- Requested and actual article titles
- Content length
- Revision and licence metadata
- Article headings
- Duplicate canonical source URLs
- Articles that are too short for ingestion
"""

import json
import re

from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]

SOURCE_DIR = (
    PROJECT_ROOT
    / "data"
    / "rag_sources"
    / "wikivoyage"
)

MINIMUM_CONTENT_LENGTH = 2000


class HeadingParser(HTMLParser):
    """Extract article headings from saved HTML."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.headings = []
        self.current_heading = None

    def handle_starttag(self, tag, attrs):
        if tag in {"h1", "h2", "h3", "h4"}:
            self.current_heading = {
                "tag": tag,
                "text": "",
            }

    def handle_data(self, data):
        if self.current_heading is not None:
            self.current_heading["text"] += data

    def handle_endtag(self, tag):
        if (
            self.current_heading is not None
            and tag == self.current_heading["tag"]
        ):
            text = re.sub(
                r"\s+",
                " ",
                self.current_heading["text"],
            ).strip()

            if text:
                self.headings.append(text)

            self.current_heading = None


def inspect_article(path):

    with path.open("r", encoding="utf-8") as file:
        article = json.load(file)

    parser = HeadingParser()
    parser.feed(article.get("raw_html", ""))

    content = article.get("content", "")

    return {
        "filename": path.name,
        "requested_title": article.get("requested_title"),
        "source_title": article.get("source_title"),
        "source_url": article.get("source_url"),
        "revision": article.get("source_revision_id"),
        "licence": article.get("source_license"),
        "licence_url": article.get("source_license_url"),
        "characters": len(content),
        "headings": parser.headings,
        "preview": content[:250].replace("\n", " "),
    }


def main():

    if not SOURCE_DIR.exists():
        raise FileNotFoundError(
            f"Source folder not found: {SOURCE_DIR}"
        )

    files = sorted(SOURCE_DIR.glob("*.json"))

    if not files:
        print("No downloaded article files found.")
        return

    articles = []

    print("=" * 75)
    print("TRAVELLER.AI - WIKIVOYAGE CORPUS AUDIT")
    print("=" * 75)

    for path in files:

        try:
            article = inspect_article(path)
            articles.append(article)

        except Exception as exc:
            print(f"\nERROR reading {path.name}: {exc}")

    duplicates = defaultdict(list)

    for article in articles:
        if article["source_url"]:
            duplicates[article["source_url"]].append(
                article["filename"]
            )

    print(f"\nTOTAL FILES: {len(articles)}")

    print("\n" + "-" * 75)

    for article in articles:

        print(f"\nFILE: {article['filename']}")
        print(f"Requested title: {article['requested_title']}")
        print(f"Actual title: {article['source_title']}")
        print(f"Characters: {article['characters']:,}")
        print(f"Revision: {article['revision']}")
        print(f"Licence: {article['licence']}")
        print(f"Licence URL: {article['licence_url']}")

        if article["characters"] < MINIMUM_CONTENT_LENGTH:
            print("STATUS: REVIEW - very short article")
        else:
            print("STATUS: CONTENT LENGTH OK")

        print("\nHeadings:")

        if article["headings"]:
            for heading in article["headings"][:25]:
                print(f"  - {heading}")
        else:
            print("  No headings extracted.")

        print("\nContent preview:")
        print(article["preview"])

        print("-" * 75)

    print("\nDUPLICATE SOURCE URL CHECK")

    found_duplicates = False

    for url, filenames in duplicates.items():

        if len(filenames) > 1:

            found_duplicates = True

            print(f"\nDuplicate URL: {url}")

            for filename in filenames:
                print(f"  - {filename}")

    if not found_duplicates:
        print("No duplicate source URLs found.")

    print("\nAUDIT COMPLETE.")
    print("No files or database records were modified.")


if __name__ == "__main__":
    main()
