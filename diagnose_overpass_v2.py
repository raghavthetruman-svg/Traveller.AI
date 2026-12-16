"""Traveller.AI - targeted Overpass endpoint diagnostic.

Makes one small read-only request to each listed endpoint. Does not import or
modify Traveller.AI application files, agents, database, or caches.

Run from the project root:
    python diagnose_overpass_v2.py
"""
from __future__ import annotations
import os
import re
import time
import httpx

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

contact = os.getenv("TRAVELLER_AI_CONTACT", "").strip()
ua = "TravellerAI-Capstone/2.4 (travel research prototype)"
if contact:
    ua += f"; contact: {contact}"
headers = {"User-Agent": ua, "Accept": "application/json"}
lat, lon, radius = 47.05048, 8.30635, 1000
query = f'''[out:json][timeout:10];
(
  nwr(around:{radius},{lat},{lon})[name];
);
out center 3;'''
endpoints = [
    ("FOSSGIS primary", "https://overpass-api.de/api/interpreter"),
    ("FOSSGIS LZ4 mirror", "https://lz4.overpass-api.de/api/interpreter"),
    ("Swiss regional instance", "https://overpass.osm.ch/api/interpreter"),
    ("Japan global test instance", "https://overpass.osm.jp/api/interpreter"),
]

print("=" * 68)
print("TRAVELLER.AI - TARGETED OVERPASS DIAGNOSTIC V2")
print("=" * 68)
print(f"Contact configured: {'YES' if contact else 'NO'}")
print(f"User-Agent: {ua}")
print(f"Test location: Luzern, Switzerland ({lat}, {lon})")
print("Request: one small POST query per endpoint; sequential, read-only")

results = []
with httpx.Client(headers=headers, timeout=httpx.Timeout(18.0, connect=10.0), follow_redirects=True) as client:
    for label, url in endpoints:
        print(f"\n[{label}] {url}")
        started = time.monotonic()
        try:
            response = client.post(url, data={"data": query})
            elapsed = time.monotonic() - started
            ctype = response.headers.get("content-type", "not provided")
            server = response.headers.get("server", "not provided")
            print(f"HTTP: {response.status_code} | {elapsed:.2f}s | Content-Type: {ctype}")
            print(f"Server header: {server}")
            try:
                payload = response.json()
            except ValueError:
                body = (response.text or "").strip().replace("\r", " ").replace("\n", " ")
                title_match = re.search(r"<title[^>]*>(.*?)</title>", body, re.I)
                title = title_match.group(1).strip() if title_match else "<no HTML title found>"
                print(f"HTML title: {title[:180]}")
                print(f"Body preview: {body[:500] or '<empty>'}")
                ok = False
            else:
                elements = payload.get("elements", []) if isinstance(payload, dict) else []
                print(f"JSON response: valid; {len(elements)} element(s)")
                ok = response.is_success and isinstance(payload, dict) and "elements" in payload
                if not ok:
                    print(f"Response keys: {list(payload)[:15] if isinstance(payload, dict) else type(payload).__name__}")
            results.append((label, ok))
        except httpx.RequestError as exc:
            elapsed = time.monotonic() - started
            print(f"REQUEST ERROR after {elapsed:.2f}s: {type(exc).__name__}: {exc}")
            results.append((label, False))
        time.sleep(1.0)

print("\n" + "=" * 68)
print("SUMMARY")
print("=" * 68)
for label, ok in results:
    print(f"{label}: {'PASS' if ok else 'FAIL'}")
print(f"Passed: {sum(ok for _, ok in results)}/{len(results)}")
print("No Traveller.AI application files or data were changed.")
