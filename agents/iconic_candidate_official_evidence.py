"""Official-source discovery and structured evidence extraction for iconic candidates.

V3.7 deliberately discovers official sources and extracts explicit structured
facts without converting discovery into verified public access or availability.
Human/authoritative validation is still required before V3.6 eligibility.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx

WIKIDATA_ENTITY_API = "https://www.wikidata.org/wiki/Special:EntityData/{qid}.json"
REQUEST_TIMEOUT_SECONDS = 15
MAX_CANDIDATES = 20
HEADERS = {
    "User-Agent": "TravellerAI/3.7 (official attraction evidence discovery)",
    "Accept": "application/ld+json, application/json, text/html;q=0.9",
}


def _normalise_qid(candidate: dict) -> str | None:
    value = str(candidate.get("wikidata_id") or candidate.get("wikidata_qid") or "").strip().upper()
    return value if re.fullmatch(r"Q\d+", value) else None


def _official_website_from_entity(payload: dict, qid: str) -> str | None:
    entity = (payload or {}).get("entities", {}).get(qid, {})
    claims = entity.get("claims", {}).get("P856", [])
    for claim in claims:
        try:
            url = str(claim["mainsnak"]["datavalue"]["value"]).strip()
            parsed = urlparse(url)
            if parsed.scheme in {"http", "https"} and parsed.netloc:
                return url
        except (KeyError, TypeError):
            continue
    return None


def _jsonld_objects(payload: Any) -> list[dict]:
    found = []
    if isinstance(payload, dict):
        if isinstance(payload.get("@graph"), list):
            for item in payload["@graph"]:
                found.extend(_jsonld_objects(item))
        found.append(payload)
    elif isinstance(payload, list):
        for item in payload:
            found.extend(_jsonld_objects(item))
    return found


def _extract_jsonld(html: str) -> list[dict]:
    objects = []
    pattern = re.compile(
        r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script\s*>',
        re.IGNORECASE | re.DOTALL,
    )
    for match in pattern.finditer(html or ""):
        raw = match.group(1).strip()
        try:
            objects.extend(_jsonld_objects(json.loads(raw)))
        except (ValueError, TypeError):
            continue
    return objects


def _structured_facts(objects: list[dict]) -> dict:
    """Return only facts explicitly present in Schema.org JSON-LD."""
    facts = []
    for item in objects:
        selected = {}
        for key in (
            "@type", "name", "url", "isAccessibleForFree",
            "publicAccess", "openingHours", "openingHoursSpecification",
            "specialOpeningHoursSpecification", "validFrom", "validThrough",
            "eventStatus", "availability",
        ):
            if key in item:
                selected[key] = item[key]
        if selected:
            facts.append(selected)
    return {"jsonld_records": facts, "records_found": len(facts)}


def discover_official_source_evidence(
    research_result: dict,
    *,
    client: Any = None,
    max_candidates: int = MAX_CANDIDATES,
) -> dict:
    """Find Wikidata P856 official URLs and extract JSON-LD facts.

    This function does not assert that a page is authoritative merely because
    Wikidata links to it, and does not promote any evidence to V3.6 verified
    records. It records provenance and explicit structured claims for review.
    """
    if not isinstance(research_result, dict):
        return {
            "status": "unavailable", "candidate_count": 0, "sources_found_total": 0,
            "structured_data_found_total": 0, "candidates": [],
            "warnings": ["Research result is not a dictionary."],
        }
    raw = research_result.get("iconic_candidates", [])
    candidates = [c for c in raw if isinstance(c, dict)] if isinstance(raw, list) else []
    enabled = os.getenv("TRAVELLER_ENABLE_OFFICIAL_SOURCE_LOOKUP", "false").strip().casefold() in {
        "1", "true", "yes", "on"
    }
    if not enabled:
        return {
            "status": "disabled",
            "candidate_count": len(candidates),
            "sources_found_total": 0,
            "structured_data_found_total": 0,
            "verification_promotions_total": 0,
            "candidates": [],
            "method_note": (
                "Official-source lookup is disabled. Set TRAVELLER_ENABLE_OFFICIAL_SOURCE_LOOKUP=true "
                "to enable bounded Wikidata P856 and official-page JSON-LD retrieval. No eligibility "
                "or verification status is changed."
            ),
            "warnings": [],
        }
    if not isinstance(max_candidates, int) or max_candidates < 1:
        raise ValueError("max_candidates must be a positive integer.")
    http = client or httpx
    results = []
    warnings = []
    for candidate in candidates[:max_candidates]:
        qid = _normalise_qid(candidate)
        record = {
            "candidate_id": f"wikidata:{qid}" if qid else None,
            "name": candidate.get("name"),
            "wikidata_id": qid,
            "status": "unavailable",
            "official_website_url": None,
            "source_discovery": "Wikidata P856 official-website claim",
            "structured_data": {"jsonld_records": [], "records_found": 0},
            "verification_status": "not_verified",
            "verification_note": (
                "A URL discovered through Wikidata and structured data on that page are leads for review, "
                "not proof of public access, opening status or seasonal availability."
            ),
            "error": None,
        }
        if not qid:
            record["status"] = "skipped"
            record["error"] = "valid_wikidata_id_missing"
            results.append(record)
            continue
        try:
            entity_response = http.get(
                WIKIDATA_ENTITY_API.format(qid=qid),
                headers=HEADERS,
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            entity_response.raise_for_status()
            website = _official_website_from_entity(entity_response.json(), qid)
            if not website:
                record["status"] = "no_official_website_claim"
                results.append(record)
                continue
            record["official_website_url"] = website
            page_response = http.get(
                website, headers=HEADERS, timeout=REQUEST_TIMEOUT_SECONDS, follow_redirects=True
            )
            page_response.raise_for_status()
            content_type = str(page_response.headers.get("content-type", "")).casefold()
            if "html" not in content_type and "json" not in content_type:
                record["status"] = "unsupported_content_type"
                results.append(record)
                continue
            record["final_url"] = str(page_response.url)
            record["structured_data"] = _structured_facts(_extract_jsonld(page_response.text))
            record["status"] = "source_retrieved"
            record["retrieved_at"] = datetime.now(timezone.utc).isoformat()
            if not record["structured_data"]["records_found"]:
                record["status"] = "source_retrieved_no_structured_facts"
        except Exception as error:
            record["status"] = "failed"
            record["error"] = f"{type(error).__name__}: {error}"
            warnings.append(f"Official-source lookup failed for {record.get('name') or qid}.")
        results.append(record)

    return {
        "status": "completed" if results else "no_candidates",
        "candidate_count": len(results),
        "sources_found_total": sum(bool(item.get("official_website_url")) for item in results),
        "structured_data_found_total": sum(
            item.get("structured_data", {}).get("records_found", 0) > 0 for item in results
        ),
        "verification_promotions_total": 0,
        "candidates": results,
        "method_note": (
            "V3.7 discovers official-website claims and extracts explicit JSON-LD facts only. "
            "It does not mark public access, opening hours or seasonal availability as verified. "
            "V3.6 eligibility remains controlled by separately source-attributed verification records."
        ),
        "warnings": warnings,
    }
