"""Secure official-source discovery and conservative JSON-LD extraction (V3.8).

Discovered website claims and structured page facts are research leads only.
They never populate V3.6 verification records or change itinerary eligibility.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
from types import SimpleNamespace
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

WIKIDATA_ENTITY_API = "https://www.wikidata.org/wiki/Special:EntityData/{qid}.json"
REQUEST_TIMEOUT_SECONDS = 15
MAX_CANDIDATES = 20
MAX_RESPONSE_BYTES = 1_500_000
MAX_REDIRECTS = 4
HEADERS = {
    "User-Agent": "TravellerAI/3.8 (official attraction evidence discovery)",
    "Accept": "application/ld+json, application/json, text/html;q=0.9",
}


def _normalise_qid(candidate: dict) -> str | None:
    value = str(candidate.get("wikidata_id") or candidate.get("wikidata_qid") or "").strip().upper()
    return value if re.fullmatch(r"Q\d+", value) else None


def _is_public_http_url(value: Any, *, resolve_dns: bool = True) -> bool:
    """Reject non-HTTP, local, private, reserved and non-public destinations."""
    if not isinstance(value, str) or len(value) > 2048:
        return False
    try:
        parsed = urlparse(value.strip())
        if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
            return False
        if parsed.username or parsed.password or parsed.port not in (None, 80, 443):
            return False
        host = parsed.hostname.rstrip(".").casefold()
        if host in {"localhost", "localhost.localdomain"} or host.endswith((".localhost", ".local", ".internal", ".test", ".example", ".invalid")):
            return False
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            if not re.fullmatch(r"[a-z0-9.-]+", host) or ".." in host:
                return False
            if not resolve_dns:
                return True
            addresses = [ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)]
        return bool(addresses) and all(address.is_global for address in addresses)
    except (ValueError, OSError, TypeError):
        return False


def _official_website_from_entity(payload: dict, qid: str) -> str | None:
    entity = (payload or {}).get("entities", {}).get(qid, {})
    claims = entity.get("claims", {}).get("P856", [])
    for claim in claims:
        try:
            url = str(claim["mainsnak"]["datavalue"]["value"]).strip()
            if _is_public_http_url(url, resolve_dns=False):
                return url
        except (KeyError, TypeError):
            continue
    return None


def _jsonld_objects(payload: Any) -> list[dict]:
    found: list[dict] = []
    if isinstance(payload, dict):
        found.append(payload)
        for key in ("@graph", "mainEntity", "mainEntityOfPage"):
            value = payload.get(key)
            if isinstance(value, (dict, list)):
                found.extend(_jsonld_objects(value))
    elif isinstance(payload, list):
        for item in payload:
            found.extend(_jsonld_objects(item))
    return found


def _extract_jsonld(html: str) -> list[dict]:
    objects: list[dict] = []
    pattern = re.compile(r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script\s*>', re.IGNORECASE | re.DOTALL)
    for match in pattern.finditer(html or ""):
        try:
            objects.extend(_jsonld_objects(json.loads(match.group(1).strip())))
        except (ValueError, TypeError):
            continue
    return objects


def _normal_name(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _identity_matches(candidate: dict, records: list[dict]) -> tuple[list[dict], int]:
    names = {_normal_name(candidate.get("name"))}
    aliases = candidate.get("aliases") or candidate.get("alternate_names") or []
    if isinstance(aliases, str):
        aliases = [aliases]
    if isinstance(aliases, list):
        names.update(_normal_name(alias) for alias in aliases if alias)
    names.discard("")
    matched = []
    for item in records:
        page_name = _normal_name(item.get("name"))
        if page_name and page_name in names:
            matched.append(item)
    return matched, len(records)


def _structured_facts(objects: list[dict]) -> dict:
    keys = ("@type", "name", "url", "isAccessibleForFree", "publicAccess", "openingHours",
            "openingHoursSpecification", "specialOpeningHoursSpecification", "validFrom", "validThrough",
            "eventStatus", "availability")
    facts = [{key: item[key] for key in keys if key in item} for item in objects if any(key in item for key in keys)]
    return {"jsonld_records": facts, "records_found": len(facts)}


def _get_bounded(client: Any, url: str) -> tuple[Any, str]:
    """Fetch with manual, revalidated redirects and conservative response bounds."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        if not _is_public_http_url(current, resolve_dns=True):
            raise ValueError("blocked_unsafe_url_or_redirect")
        if client is httpx:
            # Stream real network responses so the size cap is enforced while
            # downloading, rather than only after the complete body is in memory.
            with httpx.stream("GET", current, headers=HEADERS,
                              timeout=REQUEST_TIMEOUT_SECONDS, follow_redirects=False) as streamed:
                status = int(streamed.status_code)
                headers = dict(streamed.headers)
                if status in {301, 302, 303, 307, 308}:
                    response = SimpleNamespace(status_code=status, headers=headers,
                                               raise_for_status=streamed.raise_for_status)
                else:
                    streamed.raise_for_status()
                    chunks, total = [], 0
                    for chunk in streamed.iter_bytes():
                        total += len(chunk)
                        if total > MAX_RESPONSE_BYTES:
                            raise ValueError("response_exceeds_size_limit")
                        chunks.append(chunk)
                    body = b"".join(chunks)
                    response = SimpleNamespace(
                        status_code=status, headers=headers, content=body,
                        text=body.decode(streamed.encoding or "utf-8", errors="replace"),
                        json=lambda: json.loads(body), raise_for_status=streamed.raise_for_status,
                    )
        else:
            response = client.get(current, headers=HEADERS, timeout=REQUEST_TIMEOUT_SECONDS, follow_redirects=False)
        status = int(getattr(response, "status_code", 200))
        if status in {301, 302, 303, 307, 308}:
            location = response.headers.get("location")
            if not location:
                raise ValueError("redirect_missing_location")
            current = urljoin(current, str(location))
            continue
        response.raise_for_status()
        length = response.headers.get("content-length")
        if length:
            try:
                if int(length) > MAX_RESPONSE_BYTES:
                    raise ValueError("response_exceeds_size_limit")
            except ValueError as error:
                if str(error) == "response_exceeds_size_limit":
                    raise
        content = getattr(response, "content", None)
        if content is not None and len(content) > MAX_RESPONSE_BYTES:
            raise ValueError("response_exceeds_size_limit")
        text = getattr(response, "text", "") or ""
        if len(text.encode("utf-8", errors="ignore")) > MAX_RESPONSE_BYTES:
            raise ValueError("response_exceeds_size_limit")
        return response, current
    raise ValueError("too_many_redirects")


def discover_official_source_evidence(research_result: dict, *, client: Any = None,
                                      max_candidates: int = MAX_CANDIDATES) -> dict:
    """Discover claimed official sites and extract identity-matched JSON-LD leads."""
    if not isinstance(research_result, dict):
        return {"status": "unavailable", "candidate_count": 0, "sources_found_total": 0,
                "structured_data_found_total": 0, "verification_promotions_total": 0,
                "candidates": [], "warnings": ["Research result is not a dictionary."]}
    raw = research_result.get("iconic_candidates", [])
    candidates = [c for c in raw if isinstance(c, dict)] if isinstance(raw, list) else []
    enabled = os.getenv("TRAVELLER_ENABLE_OFFICIAL_SOURCE_LOOKUP", "false").strip().casefold() in {"1", "true", "yes", "on"}
    if not enabled:
        return {"status": "disabled", "candidate_count": len(candidates), "sources_found_total": 0,
                "structured_data_found_total": 0, "verification_promotions_total": 0, "candidates": [],
                "method_note": "Official-source lookup is disabled. Enable TRAVELLER_ENABLE_OFFICIAL_SOURCE_LOOKUP=true to run bounded, validated retrieval. No verification or eligibility status is changed.", "warnings": []}
    if isinstance(max_candidates, bool) or not isinstance(max_candidates, int) or max_candidates < 1:
        raise ValueError("max_candidates must be a positive integer.")
    limit = min(max_candidates, MAX_CANDIDATES)
    http = client or httpx
    results: list[dict] = []
    warnings: list[str] = []
    for candidate in candidates[:limit]:
        qid = _normalise_qid(candidate)
        record = {"candidate_id": f"wikidata:{qid}" if qid else None, "name": candidate.get("name"),
                  "wikidata_id": qid, "status": "unavailable", "official_website_url": None,
                  "source_discovery": "Wikidata P856 official-website claim", "structured_data": {"jsonld_records": [], "records_found": 0},
                  "identity_match_status": "not_assessed", "matched_records_total": 0,
                  "verification_status": "not_verified", "verification_promotions": 0,
                  "verification_note": "Website claims and JSON-LD are discovery leads, not proof of public access or date-specific availability.", "error": None}
        if not qid:
            record.update(status="skipped", error="valid_wikidata_id_missing")
            results.append(record)
            continue
        try:
            entity_response, _ = _get_bounded(http, WIKIDATA_ENTITY_API.format(qid=qid))
            website = _official_website_from_entity(entity_response.json(), qid)
            if not website:
                record.update(status="no_official_website_claim")
                results.append(record)
                continue
            record["official_website_url"] = website
            page_response, final_url = _get_bounded(http, website)
            content_type = str(page_response.headers.get("content-type", "")).casefold()
            if "html" not in content_type and "json" not in content_type:
                record.update(status="unsupported_content_type")
                results.append(record)
                continue
            raw_facts = _structured_facts(_extract_jsonld(page_response.text))
            matched, total = _identity_matches(candidate, raw_facts["jsonld_records"])
            record.update(final_url=final_url, retrieved_at=datetime.now(timezone.utc).isoformat(),
                          structured_data=_structured_facts(matched), raw_structured_records_found=total,
                          identity_match_status="matched" if matched else ("no_structured_records" if not total else "identity_mismatch"),
                          matched_records_total=len(matched), status="source_retrieved" if matched else "source_retrieved_identity_unmatched")
        except Exception as error:
            record.update(status="failed", error=f"{type(error).__name__}: {error}")
        if record["status"] in {"failed", "source_retrieved_identity_unmatched"}:
            warnings.append(f"Official-source lookup for {record.get('name') or qid}: {record['status']}.")
        results.append(record)
    failed = sum(item["status"] == "failed" for item in results)
    status = "no_candidates" if not results else ("partial" if failed or any(item["status"] == "source_retrieved_identity_unmatched" for item in results) else "completed")
    return {"status": status, "candidate_count": len(results),
            "sources_found_total": sum(bool(item.get("official_website_url")) for item in results),
            "structured_data_found_total": sum(item.get("matched_records_total", 0) > 0 for item in results),
            "verification_promotions_total": 0, "candidates": results,
            "method_note": "V3.8 applies URL/DNS/redirect and response bounds, matches JSON-LD names to candidate names or aliases, and reports partial failures. Extracted claims remain unverified; V3.6 eligibility is unchanged.",
            "warnings": warnings}
