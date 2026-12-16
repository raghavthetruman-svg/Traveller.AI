"""Small authenticated connectivity test for overpass.ch.

Reads OVERPASS_CH_API_KEY from the project .env / environment.
Never prints the API key. Makes one read-only Overpass request covering
Luzern, Switzerland and Panaji, Goa to check global coverage.
"""
from __future__ import annotations

import os
import sys
import time

try:
    import requests
except ImportError:
    print("ERROR: requests is not installed in this environment.")
    print("Activate the Traveller.AI virtual environment and run: pip install requests")
    sys.exit(1)

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    # Environment variables set by the shell still work without python-dotenv.
    pass

API_KEY = os.getenv("OVERPASS_CH_API_KEY", "").strip()
ENDPOINT = "https://api.overpass.ch/v1/interpreter"

print("=" * 68)
print("TRAVELLER.AI - AUTHENTICATED OVERPASS.CH CONNECTIVITY TEST")
print("=" * 68)
print(f"API key configured: {'YES' if API_KEY else 'NO'}")
print("Authentication: X-API-Key header (key will not be displayed)")
print("Test locations: Luzern, Switzerland + Panaji, Goa, India")
print("Scope: one small, read-only global data query")

if not API_KEY:
    print("\nRESULT: NOT RUN")
    print("Add OVERPASS_CH_API_KEY=your_key to the project-root .env file.")
    sys.exit(2)

query = """[out:json][timeout:25];
(
  nwr(47.045,8.300,47.060,8.320)[name];
  nwr(15.480,73.800,15.520,73.840)[name];
);
out center tags 20;
"""
headers = {
    "X-API-Key": API_KEY,
    "User-Agent": "TravellerAI-Capstone/2.4 (travel research prototype; contact: traveller.ai.project@gmail.com)",
    "Accept": "application/json",
}

started = time.monotonic()
try:
    response = requests.post(
        ENDPOINT,
        headers=headers,
        data={"data": query},
        timeout=(10, 45),
    )
    elapsed = time.monotonic() - started
    print(f"\nHTTP status: {response.status_code}")
    print(f"Content-Type: {response.headers.get('Content-Type', '<missing>')}")
    print(f"Duration: {elapsed:.2f}s")

    if response.status_code in (401, 403):
        print("RESULT: AUTHENTICATION REJECTED")
        print("Check that the API key is active, copied correctly, and not restricted by referer rules.")
        print("Response preview:", response.text[:500].replace("\n", " "))
        sys.exit(3)
    if response.status_code == 429:
        print("RESULT: RATE / PLAN LIMIT REACHED")
        print("Check the account usage and plan limits in the overpass.ch dashboard.")
        print("Response preview:", response.text[:500].replace("\n", " "))
        sys.exit(4)
    if not response.ok:
        print("RESULT: HTTP FAILURE")
        print("Response preview:", response.text[:500].replace("\n", " "))
        sys.exit(5)

    content_type = response.headers.get("Content-Type", "").lower()
    try:
        payload = response.json()
    except ValueError:
        print("RESULT: INVALID JSON RESPONSE")
        print("Body preview:", response.text[:500].replace("\n", " "))
        sys.exit(6)

    elements = payload.get("elements") if isinstance(payload, dict) else None
    if not isinstance(elements, list):
        print("RESULT: JSON RECEIVED, BUT RESPONSE HAS NO 'elements' ARRAY")
        print("Response keys:", list(payload.keys()) if isinstance(payload, dict) else type(payload).__name__)
        sys.exit(7)

    luzern_count = 0
    goa_count = 0
    named_count = 0
    for element in elements:
        tags = element.get("tags") or {}
        if tags.get("name"):
            named_count += 1
        lat = element.get("lat")
        lon = element.get("lon")
        center = element.get("center") or {}
        lat = lat if lat is not None else center.get("lat")
        lon = lon if lon is not None else center.get("lon")
        if lat is None or lon is None:
            continue
        if 47.045 <= float(lat) <= 47.060 and 8.300 <= float(lon) <= 8.320:
            luzern_count += 1
        if 15.480 <= float(lat) <= 15.520 and 73.800 <= float(lon) <= 73.840:
            goa_count += 1

    print("JSON response: VALID")
    print(f"Total OSM elements returned: {len(elements)}")
    print(f"Named elements: {named_count}")
    print(f"Luzern-area elements: {luzern_count}")
    print(f"Goa-area elements: {goa_count}")
    osm_timestamp = (payload.get("osm3s") or {}).get("timestamp_osm_base")
    if osm_timestamp:
        print(f"OSM data timestamp: {osm_timestamp}")

    if len(elements) > 0 and luzern_count > 0 and goa_count > 0:
        print("\nRESULT: PASS - authenticated global query returned data for both regions.")
        sys.exit(0)
    if len(elements) > 0:
        print("\nRESULT: PARTIAL - endpoint and authentication work, but one or both test areas returned no located elements.")
        print("This needs query/data-coverage investigation; it does not prove the location has no attractions.")
        sys.exit(8)
    print("\nRESULT: PARTIAL - valid response, but no elements returned. Check query/data coverage before integration.")
    sys.exit(9)

except requests.Timeout as exc:
    elapsed = time.monotonic() - started
    print(f"\nRESULT: TIMEOUT after {elapsed:.2f}s: {type(exc).__name__}")
    sys.exit(10)
except requests.RequestException as exc:
    elapsed = time.monotonic() - started
    print(f"\nRESULT: REQUEST ERROR after {elapsed:.2f}s: {type(exc).__name__}: {exc}")
    sys.exit(11)
