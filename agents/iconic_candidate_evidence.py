"""Consolidate evidence for country-wide iconic candidates without promotion."""
from __future__ import annotations
import math
import re
from typing import Any


def _candidate_key(candidate: dict) -> str:
    qid = candidate.get("wikidata_id") or candidate.get("wikidata_qid") or candidate.get("qid")
    if qid:
        return f"wikidata:{str(qid).strip().upper()}"
    osm_type, osm_id = candidate.get("osm_type"), candidate.get("osm_id")
    if osm_type is not None and osm_id is not None:
        return f"osm:{str(osm_type).lower()}:{osm_id}"
    name = re.sub(r"\s+", " ", str(candidate.get("name") or candidate.get("display_name") or "").strip()).casefold()
    try:
        lat, lon = float(candidate.get("latitude")), float(candidate.get("longitude"))
        if math.isfinite(lat) and math.isfinite(lon):
            return f"name-coordinate:{name}:{lat:.5f}:{lon:.5f}"
    except (TypeError, ValueError):
        pass
    return f"name:{name}" if name else "unidentified"


def _index_candidates(value: Any) -> dict[str, dict]:
    indexed = {}
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                key = _candidate_key(item)
                if key != "unidentified":
                    indexed[key] = item
    return indexed


def consolidate_iconic_candidate_evidence(research_result: dict) -> dict:
    """Create a review summary from V3.0–V3.4 evidence without promoting candidates."""
    if not isinstance(research_result, dict):
        return {"status": "unavailable", "candidate_count": 0, "itinerary_eligible_total": 0,
                "candidates": [], "warnings": ["Research result was not a dictionary; evidence could not be consolidated."]}
    raw = research_result.get("iconic_candidates", [])
    candidates = raw if isinstance(raw, list) else []
    route_assessment = research_result.get("iconic_candidate_route_assessment")
    route_index = _index_candidates(route_assessment.get("candidates") if isinstance(route_assessment, dict) else [])
    consolidated = []
    for source in candidates:
        if not isinstance(source, dict):
            continue
        key = _candidate_key(source)
        route_candidate = route_index.get(key, {})
        route = route_candidate.get("route_feasibility") if isinstance(route_candidate, dict) else None
        route = route if isinstance(route, dict) else {"status": "unavailable", "routes": {}}
        access = source.get("visitor_access_enrichment")
        access = access if isinstance(access, dict) else {"status": "unavailable", "nearby_infrastructure": [], "visitor_access_confirmed": False}
        significance = source.get("significance_evidence")
        significance = dict(significance) if isinstance(significance, dict) else {}
        routes = route.get("routes") if isinstance(route.get("routes"), dict) else {}
        gaps = []
        if not significance:
            gaps.append("significance_evidence_unavailable")
        if access.get("visitor_access_confirmed") is not True:
            gaps.append("public_visitor_access_unverified")
        if not any(isinstance(v, dict) and v.get("status") == "calculated" for v in routes.values()):
            gaps.append("plausible_walking_or_driving_route_not_established")
        gaps.extend(["opening_hours_unverified", "seasonal_availability_unverified", "overnight_base_route_unverified"])
        nearby = access.get("nearby_infrastructure")
        consolidated.append({
            "candidate_id": key,
            "name": source.get("name") or source.get("display_name"),
            "wikidata_id": source.get("wikidata_id"),
            "country_code": source.get("country_code"),
            "latitude": source.get("latitude"), "longitude": source.get("longitude"),
            "discovery_scope": source.get("discovery_scope"),
            "significance_evidence": significance,
            "geographic_screening": {
                "evaluation_status": source.get("evaluation_status", "not_available"),
                "evaluation_reason": source.get("evaluation_reason"),
                "nearest_research_destination": source.get("nearest_research_destination"),
                "straight_line_distance_km": source.get("straight_line_distance_to_nearest_research_destination_km"),
                "wikidata_visibility_signal": source.get("wikidata_visibility_signal"),
            },
            "visitor_access_evidence": {
                "status": access.get("status", "unavailable"),
                "nearby_infrastructure": list(nearby) if isinstance(nearby, list) else [],
                "visitor_access_confirmed": access.get("visitor_access_confirmed") is True,
                "warning": access.get("warning"),
            },
            "route_evidence": {
                "status": route.get("status", "unavailable"),
                "origin_type": route.get("origin_type"), "origin_name": route.get("origin_name"),
                "straight_line_distance_km": route.get("straight_line_distance_km"),
                "routes": routes, "reason": route.get("reason"),
            },
            "verification_gaps": list(dict.fromkeys(gaps)),
            "evidence_status": "incomplete" if gaps else "requires_final_review",
            "itinerary_eligible": False,
        })
    warnings = []
    if consolidated:
        warnings.append("Consolidated evidence is a review summary only; no iconic candidate has been promoted to the itinerary.")
    if isinstance(route_assessment, dict) and route_assessment.get("status") == "failed":
        warnings.append("Route assessment failed; route evidence is marked unavailable where absent.")
    return {
        "status": "completed" if consolidated else "no_candidates",
        "candidate_count": len(consolidated),
        "route_evidence_available_total": sum(c["route_evidence"]["status"] == "route_evidence_available" for c in consolidated),
        "visitor_access_confirmed_total": sum(c["visitor_access_evidence"]["visitor_access_confirmed"] for c in consolidated),
        "evidence_incomplete_total": sum(c["evidence_status"] == "incomplete" for c in consolidated),
        "itinerary_eligible_total": 0, "candidates": consolidated,
        "method_note": "Evidence is joined by Wikidata ID, OSM identity, or conservative name/coordinate identity. Research-centre proxy routes are not hotel routes. Nearby infrastructure is not proof of public access. Opening hours and seasonal availability remain unverified; this summary never changes itinerary eligibility.",
        "warnings": warnings,
    }
