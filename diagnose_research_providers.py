"""Traveller.AI - standalone live provider connectivity diagnostic.

This script makes small, read-only requests to the configured public discovery
providers. It does NOT import or modify the Traveller.AI agents, database, cache,
or application workflow.

Run from the Traveller.AI project root:
    python diagnose_research_providers.py
"""

from __future__ import annotations

import os
import sys
import time
from typing import Any

try:
    import httpx
except ImportError:
    print("ERROR: httpx is not installed in this Python environment.")
    print("Activate the Traveller.AI virtual environment and install project requirements.")
    raise SystemExit(1)

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    # The environment variable can still be supplied by the shell.
    pass

CONTACT = os.getenv("TRAVELLER_AI_CONTACT", "").strip()
USER_AGENT = "TravellerAI-Capstone/2.4 (travel research prototype)"
if CONTACT:
    USER_AGENT += f"; contact: {CONTACT}"
HEADERS = {"User-Agent": USER_AGENT, "Accept": "application/json"}
TIMEOUT = httpx.Timeout(15.0, connect=10.0)

# Luzern coordinates from the user's previous live integration output.
LATITUDE = 47.05048
LONGITUDE = 8.30635
RADIUS_METRES = 1000

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]


def preview(response: httpx.Response, limit: int = 240) -> str:
    text = (response.text or "").strip().replace("\r", " ").replace("\n", " ")
    return text[:limit] if text else "<empty response body>"


def report_http_result(provider: str, response: httpx.Response, elapsed: float,
                       expect_json: bool = True) -> bool:
    content_type = response.headers.get("content-type", "not provided")
    print(f"  HTTP status : {response.status_code}")
    print(f"  Content-Type: {content_type}")
    print(f"  Duration    : {elapsed:.2f}s")
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError:
        print(f"  Result      : FAILED - {preview(response)}")
        return False
    if expect_json:
        try:
            payload: Any = response.json()
        except ValueError:
            print(f"  Result      : FAILED - expected JSON; got {preview(response)}")
            return False
        if provider == "Overpass":
            elements = payload.get("elements", []) if isinstance(payload, dict) else []
            print(f"  Result      : SUCCESS - valid JSON; {len(elements)} element(s) returned")
        elif provider == "Wikidata":
            bindings = payload.get("results", {}).get("bindings", []) if isinstance(payload, dict) else []
            print(f"  Result      : SUCCESS - valid SPARQL JSON; {len(bindings)} row(s) returned")
        else:
            print("  Result      : SUCCESS - valid JSON response")
    else:
        print("  Result      : SUCCESS - HTTP request accepted")
    return True


def test_overpass() -> list[tuple[str, bool]]:
    print("\n[1] OpenStreetMap / Overpass")
    query = f"""[out:json][timeout:10];
(
  nwr(around:{RADIUS_METRES},{LATITUDE},{LONGITUDE})[name];
);
out center 3;"""
    results = []
    for endpoint in OVERPASS_ENDPOINTS:
        print(f"\n  Endpoint: {endpoint}")
        started = time.monotonic()
        try:
            response = httpx.post(
                endpoint,
                data={"data": query},
                headers=HEADERS,
                timeout=TIMEOUT,
            )
            ok = report_http_result("Overpass", response, time.monotonic() - started)
        except httpx.RequestError as exc:
            ok = False
            print(f"  Result      : REQUEST ERROR - {type(exc).__name__}: {exc}")
        results.append((endpoint, ok))
        # Avoid hammering public community infrastructure.
        if endpoint != OVERPASS_ENDPOINTS[-1]:
            time.sleep(1.0)
    return results


def test_wikidata() -> bool:
    print("\n[2] Wikidata Query Service")
    query = f"""
PREFIX bd: <http://www.bigdata.com/rdf#>
PREFIX geo: <http://www.opengis.net/ont/geosparql#>
PREFIX wikibase: <http://wikiba.se/ontology#>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
SELECT ?item ?itemLabel WHERE {{
  SERVICE wikibase:around {{
    ?item wdt:P625 ?location .
    bd:serviceParam wikibase:center "Point({LONGITUDE} {LATITUDE})"^^geo:wktLiteral .
    bd:serviceParam wikibase:radius "1" .
  }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
}}
LIMIT 3
"""
    started = time.monotonic()
    try:
        response = httpx.get(
            "https://query.wikidata.org/sparql",
            params={"query": query, "format": "json"},
            headers={**HEADERS, "Accept": "application/sparql-results+json"},
            timeout=httpx.Timeout(35.0, connect=10.0),
        )
        return report_http_result("Wikidata", response, time.monotonic() - started)
    except httpx.RequestError as exc:
        print(f"  Result      : REQUEST ERROR - {type(exc).__name__}: {exc}")
        return False


def test_wikimedia() -> bool:
    print("\n[3] Wikimedia / Wikipedia geosearch")
    params = {
        "action": "query",
        "list": "geosearch",
        "gscoord": f"{LATITUDE}|{LONGITUDE}",
        "gsradius": RADIUS_METRES,
        "gsnamespace": 0,
        "gslimit": 3,
        "format": "json",
    }
    started = time.monotonic()
    try:
        response = httpx.get(
            "https://en.wikipedia.org/w/api.php",
            params=params,
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        return report_http_result("Wikimedia", response, time.monotonic() - started)
    except httpx.RequestError as exc:
        print(f"  Result      : REQUEST ERROR - {type(exc).__name__}: {exc}")
        return False


def main() -> int:
    print("=" * 68)
    print("TRAVELLER.AI - LIVE PROVIDER CONNECTIVITY DIAGNOSTIC")
    print("=" * 68)
    print(f"Contact configured: {'YES' if CONTACT else 'NO'}")
    print(f"Contact value     : {CONTACT if CONTACT else '<not found>'}")
    print(f"User-Agent        : {USER_AGENT}")
    print(f"Test location     : Luzern, Switzerland ({LATITUDE}, {LONGITUDE})")
    print("Scope             : small read-only requests; no itinerary generation")

    overpass_results = test_overpass()
    wikidata_ok = test_wikidata()
    wikimedia_ok = test_wikimedia()

    print("\n" + "=" * 68)
    print("SUMMARY")
    print("=" * 68)
    for endpoint, ok in overpass_results:
        print(f"Overpass {endpoint}: {'PASS' if ok else 'FAIL'}")
    print(f"Wikidata SPARQL     : {'PASS' if wikidata_ok else 'FAIL'}")
    print(f"Wikimedia geosearch : {'PASS' if wikimedia_ok else 'FAIL'}")

    passed = sum(ok for _, ok in overpass_results) + int(wikidata_ok) + int(wikimedia_ok)
    total = len(overpass_results) + 2
    print(f"\nConnectivity checks passed: {passed}/{total}")
    print("No application files, database records, or agent settings were changed.")
    print("Share the complete terminal output so we can choose the next fix from evidence.")
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
