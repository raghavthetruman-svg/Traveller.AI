"""Evidence-based eligibility gate for country-wide iconic candidates (V3.6).

Only candidates with explicit, source-attributed verification can enter the
planner inventory. Wikidata visibility, OSM infrastructure and research-centre
proxy routes are not accepted as substitutes for access or visit availability.
"""
from __future__ import annotations

import math
import re
from datetime import date
from typing import Any


def _valid_coordinates(candidate: dict) -> bool:
    try:
        lat, lon = candidate.get("latitude"), candidate.get("longitude")
        if isinstance(lat, bool) or isinstance(lon, bool):
            return False
        lat, lon = float(lat), float(lon)
        return math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180
    except (TypeError, ValueError):
        return False


def _verified_source(record: Any) -> bool:
    if not isinstance(record, dict):
        return False
    status = str(record.get("status") or "").strip().casefold()
    source = str(record.get("source_name") or record.get("provider") or "").strip()
    url = str(record.get("source_url") or record.get("url") or "").strip()
    verified_at = str(record.get("verified_at") or "").strip()
    return status == "verified" and bool(source) and bool(url.startswith(("https://", "http://"))) and bool(verified_at)


def _parse_date(value: Any):
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _availability_covers_trip(record: Any, start_date: Any, end_date: Any) -> bool:
    if not _verified_source(record) or record.get("available") is not True:
        return False
    start, end = _parse_date(start_date), _parse_date(end_date)
    valid_from = _parse_date(record.get("valid_from"))
    valid_until = _parse_date(record.get("valid_until"))
    if not start or not end or not valid_from or not valid_until:
        return False
    return valid_from <= start <= end <= valid_until


def _candidate_key(candidate: dict) -> str:
    qid = candidate.get("wikidata_id") or candidate.get("wikidata_qid")
    if qid:
        return "wikidata:" + str(qid).strip().upper()
    osm_type, osm_id = candidate.get("osm_type"), candidate.get("osm_id")
    if osm_type is not None and osm_id is not None:
        return f"osm:{str(osm_type).casefold()}:{osm_id}"
    name = re.sub(r"\s+", " ", str(candidate.get("name") or "").strip()).casefold()
    try:
        return f"name-coordinate:{name}:{float(candidate['latitude']):.5f}:{float(candidate['longitude']):.5f}"
    except (KeyError, TypeError, ValueError):
        return f"name:{name}" if name else "unidentified"


def evaluate_iconic_candidate_eligibility(research_result: dict, trip_start_date: Any = None, trip_end_date: Any = None) -> dict:
    """Return per-candidate evidence decisions; never infer missing evidence."""
    if not isinstance(research_result, dict):
        return {"status": "unavailable", "candidate_count": 0, "itinerary_eligible_total": 0,
                "candidates": [], "warnings": ["Research result is not a dictionary."]}
    raw = research_result.get("iconic_candidates", [])
    if not isinstance(raw, list):
        raw = []
    decisions, seen = [], set()
    for candidate in raw:
        if not isinstance(candidate, dict):
            continue
        key = _candidate_key(candidate)
        if key == "unidentified" or key in seen:
            continue
        seen.add(key)
        gaps = []
        if not str(candidate.get("name") or "").strip():
            gaps.append("candidate_name_missing")
        if not _valid_coordinates(candidate):
            gaps.append("valid_coordinates_missing")
        significance = candidate.get("significance_verification")
        if not _verified_source(significance) or significance.get("significant") is not True:
            gaps.append("significance_not_independently_verified")
        access = candidate.get("visitor_access_verification")
        if not _verified_source(access) or access.get("public_access") is not True:
            gaps.append("public_visitor_access_not_verified")
        elif access.get("known_restriction") is True:
            gaps.append("known_access_restriction")
        opening = candidate.get("opening_hours_evidence")
        if not _availability_covers_trip(opening, trip_start_date, trip_end_date):
            gaps.append("opening_availability_not_verified_for_trip_dates")
        seasonal = candidate.get("seasonal_availability_evidence")
        if not _availability_covers_trip(seasonal, trip_start_date, trip_end_date):
            gaps.append("seasonal_availability_not_verified_for_trip_dates")
        status = "itinerary_eligible" if not gaps else "evidence_incomplete"
        decisions.append({
            "candidate_id": key, "name": candidate.get("name"), "wikidata_id": candidate.get("wikidata_id"),
            "country_code": candidate.get("country_code"), "latitude": candidate.get("latitude"),
            "longitude": candidate.get("longitude"), "eligibility_status": status,
            "itinerary_eligible": status == "itinerary_eligible", "verification_gaps": gaps,
            "evidence": {
                "significance_verification": dict(significance) if isinstance(significance, dict) else {},
                "visitor_access_verification": dict(access) if isinstance(access, dict) else {},
                "opening_hours_evidence": dict(opening) if isinstance(opening, dict) else {},
                "seasonal_availability_evidence": dict(seasonal) if isinstance(seasonal, dict) else {},
            },
            "route_requirement_note": "A research-centre proxy route is not an overnight-base route. Actual itinerary routing must be assessed after base selection.",
        })
    eligible = sum(item["itinerary_eligible"] for item in decisions)
    return {
        "status": "completed" if decisions else "no_candidates", "candidate_count": len(decisions),
        "itinerary_eligible_total": eligible, "evidence_incomplete_total": len(decisions) - eligible,
        "candidates": decisions,
        "method_note": "Eligibility requires independently source-attributed significance, explicit public-access verification, and opening plus seasonal availability evidence covering the requested trip dates. Wikidata visibility, nearby infrastructure and research-centre proxy routes cannot satisfy these requirements.",
        "warnings": (["Some iconic candidates remain outside the itinerary inventory because required evidence is incomplete."] if decisions and eligible < len(decisions) else []),
    }


def prepare_eligible_iconic_places(eligibility_result: dict, research_result: dict) -> list[dict]:
    """Convert only eligible candidates to planner records, preserving provenance."""
    if not isinstance(eligibility_result, dict) or not isinstance(research_result, dict):
        return []
    decisions = {item.get("candidate_id"): item for item in eligibility_result.get("candidates", [])
                 if isinstance(item, dict) and item.get("itinerary_eligible") is True}
    raw = research_result.get("iconic_candidates", [])
    if not isinstance(raw, list):
        return []
    prepared = []
    for candidate in raw:
        if not isinstance(candidate, dict):
            continue
        decision = decisions.get(_candidate_key(candidate))
        if not decision:
            continue
        prepared.append({
            "name": candidate.get("name"), "category": candidate.get("category") or "iconic attraction",
            "feature_profile": candidate.get("feature_profile"), "feature_type": "iconic_candidate",
            "research_destination": candidate.get("nearest_research_destination"),
            "research_country_name": candidate.get("research_country_name"),
            "research_country_code": candidate.get("country_code"), "tags": candidate.get("tags", {}) or {},
            "latitude": candidate.get("latitude"), "longitude": candidate.get("longitude"),
            "straight_line_distance_km": candidate.get("straight_line_distance_km"),
            "suggested_mode": None, "recommended_time_minutes": None, "travel_time_band": None,
            "accessibility": candidate.get("accessibility", {}) or {},
            "visitor_access_enrichment": candidate.get("visitor_access_enrichment", {}) or {},
            "planner_access_status": "evidence_available",
            "planner_access_warning": "Public access and date-specific availability have source-attributed verification. Actual route from the selected overnight base must still be assessed.",
            "is_iconic_candidate": True, "iconic_candidate_id": decision["candidate_id"],
            "iconic_eligibility_evidence": decision,
            "significance_verification": decision["evidence"]["significance_verification"],
            "visitor_access_verification": decision["evidence"]["visitor_access_verification"],
            "opening_hours_evidence": decision["evidence"]["opening_hours_evidence"],
            "seasonal_availability_evidence": decision["evidence"]["seasonal_availability_evidence"],
        })
    return prepared


def prepare_recommended_iconic_places(eligibility_result: dict, research_result: dict) -> list[dict]:
    """Keep geographically valid discovered icons visible as provisional candidates.

    Significance and visit feasibility are separate decisions. Candidates with
    usable identity/coordinates remain recommendation candidates even when
    public-access, opening-hours or seasonal evidence is incomplete. This does
    not certify access or make them automatically schedulable.
    """
    if not isinstance(eligibility_result, dict) or not isinstance(research_result, dict):
        return []
    decisions = {item.get("candidate_id"): item for item in eligibility_result.get("candidates", [])
                 if isinstance(item, dict)}
    prepared = []
    for candidate in research_result.get("iconic_candidates", []) or []:
        if not isinstance(candidate, dict) or not str(candidate.get("name") or "").strip() or not _valid_coordinates(candidate):
            continue
        decision = decisions.get(_candidate_key(candidate), {})
        evidence = decision.get("evidence", {})
        gaps = decision.get("verification_gaps", [])
        significance_verified = "significance_not_independently_verified" not in gaps
        # The countrywide discovery query is itself a candidate-discovery
        # signal, not proof of public access or date-specific availability.
        prepared.append({
            "name": candidate.get("name"),
            "category": candidate.get("category") or "iconic attraction",
            "feature_profile": candidate.get("feature_profile"),
            "feature_type": "iconic_candidate",
            "research_destination": candidate.get("nearest_research_destination"),
            "research_country_name": candidate.get("research_country_name"),
            "research_country_code": candidate.get("country_code"),
            "tags": candidate.get("tags", {}) or {},
            "latitude": candidate.get("latitude"),
            "longitude": candidate.get("longitude"),
            "straight_line_distance_km": candidate.get("straight_line_distance_km"),
            "accessibility": candidate.get("accessibility", {}) or {},
            "visitor_access_enrichment": candidate.get("visitor_access_enrichment", {}) or {},
            "planner_access_status": "evidence_available" if decision.get("itinerary_eligible") else "needs_confirmation",
            "planner_access_warning": None if decision.get("itinerary_eligible") else
                "Iconic recommendation candidate. Confirm public visitor access, seasonal operation, opening schedule and practical routing before scheduling or booking.",
            "is_iconic_candidate": True,
            "iconic_recommendation_status": "itinerary_eligible" if decision.get("itinerary_eligible") else "recommendation_only_pending_visit_feasibility",
            "iconic_significance_verified": significance_verified,
            "iconic_eligibility_evidence": decision,
            "significance_verification": evidence.get("significance_verification", {}),
            "visitor_access_verification": evidence.get("visitor_access_verification", {}),
            "opening_hours_evidence": evidence.get("opening_hours_evidence", {}),
            "seasonal_availability_evidence": evidence.get("seasonal_availability_evidence", {}),
        })
    return prepared
