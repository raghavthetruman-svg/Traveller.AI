"""Test Traveller.AI's actual attraction query against authenticated overpass.ch.

Read-only. Uses the same attraction filters and 25 km radius as the current
Research Agent. Never prints the API key. Runs sequentially for three cities.
"""
from __future__ import annotations
import os
import sys
import time
import requests

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

API_KEY = os.getenv("OVERPASS_CH_API_KEY", "").strip()
CONTACT = os.getenv("TRAVELLER_AI_CONTACT", "").strip()
ENDPOINT = "https://api.overpass.ch/v1/interpreter"
RADIUS = 25_000
MAX_RESULTS = 40
LOCATIONS = [
    ("Luzern, Switzerland", 47.05048, 8.30635),
    ("Interlaken, Switzerland", 46.68387, 7.86638),
    ("Panaji, Goa, India", 15.4909, 73.8278),
]

print("=" * 72)
print("TRAVELLER.AI - REAL RESEARCH QUERY DIAGNOSTIC")
print("=" * 72)
print("API key configured:", "YES" if API_KEY else "NO")
print("Project contact configured:", "YES" if CONTACT else "NO")
print(f"Radius: {RADIUS / 1000:.0f} km | Maximum OSM elements: {MAX_RESULTS}")
print("Query: exact attraction filters currently used by the Research Agent")
print("Requests: sequential, read-only; API key will not be displayed")

if not API_KEY:
    print("\nRESULT: NOT RUN - OVERPASS_CH_API_KEY is missing from .env")
    sys.exit(2)

headers = {
    "X-API-Key": API_KEY,
    "User-Agent": f"TravellerAI-Capstone/2.4 (travel research prototype; contact: {CONTACT})" if CONTACT else "TravellerAI-Capstone/2.4 (travel research prototype)",
    "Accept": "application/json",
}

query_template = r"""[out:json][timeout:25];
(
  nwr(around:{radius},{lat},{lon})
  [~"^name(:en)?$"~"."]
  ["tourism"~"^(attraction|museum|viewpoint|gallery|artwork|zoo|aquarium|theme_park)$"];

  nwr(around:{radius},{lat},{lon})
  [~"^name(:en)?$"~"."]
  ["historic"~"^(castle|monument|memorial|archaeological_site)$"];

  nwr(around:{radius},{lat},{lon})
  [~"^name(:en)?$"~"."]
  ["natural"~"^(waterfall|peak|glacier|cave)$"];

  nwr(around:{radius},{lat},{lon})
  [~"^name(:en)?$"~"."]
  ["leisure"~"^(park|garden)$"];
);
out center {max_results};
"""

all_passed = True
for index, (name, lat, lon) in enumerate(LOCATIONS, start=1):
    query = query_template.format(radius=RADIUS, lat=lat, lon=lon, max_results=MAX_RESULTS)
    print(f"\n[{index}/{len(LOCATIONS)}] {name}")
    started = time.monotonic()
    try:
        response = requests.post(ENDPOINT, headers=headers, data={"data": query}, timeout=(10, 70))
        elapsed = time.monotonic() - started
        print(f"HTTP: {response.status_code} | {elapsed:.2f}s | {response.headers.get('Content-Type', '<missing>')}")
        if response.status_code == 429:
            print("RATE LIMIT: hit provider limit; respect Retry-After:", response.headers.get("Retry-After", "not supplied"))
            all_passed = False
            continue
        response.raise_for_status()
        payload = response.json()
        if payload.get("remark"):
            print("OVERPASS REMARK:", str(payload["remark"])[:400])
            all_passed = False
            continue
        elements = payload.get("elements", [])
        named = []
        counts = {"tourism": 0, "historic": 0, "natural": 0, "leisure": 0}
        for element in elements:
            tags = element.get("tags") or {}
            label = tags.get("name") or tags.get("name:en")
            if not label:
                continue
            named.append(label)
            for key in counts:
                if key in tags:
                    counts[key] += 1
        print(f"Valid JSON: YES | Elements: {len(elements)} | Named: {len(named)}")
        print("Feature-tag counts:", counts)
        print("Sample names:", "; ".join(named[:15]) if named else "<none>")
        if named:
            print("RESULT: PASS - actual attraction query returned named candidates")
        else:
            print("RESULT: EMPTY - query ran, but returned no named candidates; not proof there are no attractions")
            all_passed = False
    except requests.RequestException as exc:
        elapsed = time.monotonic() - started
        print(f"REQUEST FAILED after {elapsed:.2f}s: {type(exc).__name__}: {exc}")
        preview = getattr(getattr(exc, "response", None), "text", "")
        if preview:
            print("Response preview:", preview[:300].replace("\n", " "))
        all_passed = False
    except ValueError as exc:
        print("INVALID JSON:", exc)
        all_passed = False

print("\n" + "=" * 72)
print("SUMMARY:", "ALL THREE LOCATIONS RETURNED NAMED CANDIDATES" if all_passed else "ONE OR MORE LOCATIONS NEED INVESTIGATION")
print("No application files, database records, or agent settings were changed.")
