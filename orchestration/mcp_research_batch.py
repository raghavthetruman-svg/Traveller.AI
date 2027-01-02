"""Destination-isolated MCP research with strict, retry-safe aggregation.

Each verified destination is sent through the canonical MCP research tool in
its own call. Partial or malformed responses are never silently promoted to a
completed batch: failures are normalised so the workflow retry helper can
retry only the affected destinations.
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable


def _notify(callback: Callable[[str], Any] | None, message: str) -> None:
    if callable(callback):
        try:
            callback(message)
        except Exception:
            # Progress reporting must never break research.
            pass


def _emit_destination(callback: Callable[[dict], Any] | None, event: dict) -> None:
    """Deliver one completed destination without allowing UI code to break research."""
    if callable(callback):
        try:
            callback(event)
        except Exception:
            pass


def _normalise_name(value: Any) -> str:
    return " ".join(str(value or "").strip().casefold().split())


def _destination_identity(item: dict) -> tuple[str, str]:
    destination = item.get("destination", item)
    if not isinstance(destination, dict):
        return "", ""
    name = _normalise_name(
        destination.get("name") or destination.get("display_name")
        or destination.get("destination_name")
    )
    country_code = str(destination.get("country_code") or "").strip().upper()
    return name, country_code


def _matches_requested(result_item: dict, requested: dict) -> bool:
    actual_name, actual_country = _destination_identity(result_item)
    expected_name = _normalise_name(
        requested.get("name") or requested.get("display_name")
        or requested.get("destination_name")
    )
    expected_country = str(requested.get("country_code") or "").strip().upper()
    if not actual_name or not expected_name or actual_name != expected_name:
        return False
    # When the verified input has an ISO country code, require the result to
    # carry the same code. This prevents same-name cities being conflated.
    # Established MCP payloads may omit country_code in the nested result.
    # Accept that legacy shape, but reject an explicit conflicting code.
    return not expected_country or not actual_country or actual_country == expected_country


def _failure_for(destination: dict, display_name: str, error: Exception | str) -> dict:
    if isinstance(error, Exception):
        error_type, message = type(error).__name__, str(error)
    else:
        error_type, message = "ResearchResponseError", str(error)
    return {
        "name": str(destination.get("name") or destination.get("display_name") or display_name),
        "display_name": display_name,
        "country_code": destination.get("country_code"),
        "error_type": error_type,
        "error": message or "Research did not return a complete result.",
    }


def research_destinations_individually(
    *,
    destinations: list[dict],
    search_radius_metres: int,
    max_places_per_destination: int,
    call_tool: Callable[[str, dict], dict],
    progress_callback: Callable[[str], Any] | None = None,
    destination_callback: Callable[[dict], Any] | None = None,
) -> dict:
    """Call the existing multi-destination MCP tool once per destination.

    A response counts as successful only when it contains exactly one
    destination result matching the verified destination sent in that call,
    and it does not report a partial/failed status. Any embedded failure is
    surfaced to the workflow retry helper.
    """
    if not isinstance(destinations, list) or not destinations:
        raise ValueError("destinations must be a non-empty list.")

    successful_payloads: list[dict] = []
    failures: list[dict] = []
    timings: list[dict] = []
    accepted_results: list[dict] = []

    for index, destination in enumerate(destinations, start=1):
        if not isinstance(destination, dict):
            raise ValueError(f"Destination #{index} must be an object.")

        name = str(
            destination.get("name") or destination.get("display_name")
            or destination.get("destination_name") or f"Destination {index}"
        )
        country = destination.get("country_name")
        display_name = (
            f"{name}, {country}"
            if country and str(country).casefold() not in name.casefold()
            else name
        )
        _notify(progress_callback, f"Researching {display_name} ({index}/{len(destinations)}).")
        started = time.monotonic()

        try:
            payload = call_tool(
                "travel_research_multiple",
                {
                    "destinations_json": json.dumps([destination], ensure_ascii=False),
                    "search_radius_metres": search_radius_metres,
                    "max_places_per_destination": max_places_per_destination,
                },
            )
            if not isinstance(payload, dict):
                raise TypeError(f"MCP returned {type(payload).__name__}; expected an object.")
            if payload.get("status") == "error":
                raise RuntimeError(
                    payload.get("message") or payload.get("error")
                    or "MCP reported a tool error."
                )

            research_status = payload.get("research_status")
            if research_status not in {"completed", "partial", "failed"}:
                raise ValueError(
                    f"MCP returned an unrecognised research_status: {research_status!r}."
                )

            raw_destination_results = payload.get("destination_results")
            if not isinstance(raw_destination_results, list):
                raise ValueError("MCP response is missing a valid destination_results list.")

            matching_results = [
                item for item in raw_destination_results
                if isinstance(item, dict) and _matches_requested(item, destination)
            ]
            unexpected_results = [
                item for item in raw_destination_results
                if not isinstance(item, dict) or not _matches_requested(item, destination)
            ]
            if unexpected_results:
                raise ValueError(
                    "MCP returned destination result(s) that do not match the requested "
                    f"destination '{display_name}'."
                )
            if len(matching_results) != 1:
                raise ValueError(
                    f"MCP returned {len(matching_results)} matching destination results "
                    f"for '{display_name}'; expected exactly one."
                )

            embedded_failures = payload.get("failed_destinations") or []
            if not isinstance(embedded_failures, list):
                raise ValueError("MCP returned an invalid failed_destinations field.")

            # The adapter makes one MCP call per destination. Some existing
            # adapters still return aggregate-shaped payloads, where a partial
            # status can describe a different destination. Only an embedded
            # failure matching this call should trigger a retry. Identity-free
            # failures remain conservative.
            relevant_failures = []
            expected_name = _normalise_name(name)
            expected_country = str(destination.get("country_code") or "").strip().upper()
            for item in embedded_failures:
                if not isinstance(item, dict):
                    relevant_failures.append(item)
                    continue
                failure_name = _normalise_name(
                    item.get("name") or item.get("display_name")
                    or item.get("destination_name")
                )
                failure_country = str(item.get("country_code") or "").strip().upper()
                if not failure_name or (
                    failure_name == expected_name
                    and (not failure_country or not expected_country or failure_country == expected_country)
                ):
                    relevant_failures.append(item)

            if relevant_failures or research_status == "failed":
                detail = "; ".join(
                    str(item.get("error") or item.get("message") or item)
                    if isinstance(item, dict) else str(item)
                    for item in relevant_failures
                )
                if not detail:
                    detail = f"MCP reported research_status={research_status!r}."
                failure = _failure_for(destination, display_name, detail)
                failures.append(failure)
                accepted_results.extend(matching_results)
                successful_payloads.append(payload)
                timings.append({
                    "destination": display_name,
                    "duration_seconds": round(time.monotonic() - started, 3),
                    "status": "partial",
                    "error_type": failure["error_type"],
                })
                _notify(progress_callback, f"Research for {display_name} was incomplete; it will be retried.")
                _emit_destination(destination_callback, {
                    "destination": matching_results[0],
                    "status": "partial",
                    "timing": timings[-1],
                    "completed_index": index,
                    "total_destinations": len(destinations),
                })
                continue

            accepted_results.extend(matching_results)
            successful_payloads.append(payload)
            timings.append({
                "destination": display_name,
                "duration_seconds": round(time.monotonic() - started, 3),
                "status": "completed",
            })
            _notify(progress_callback, f"Finished research for {display_name}.")
            _emit_destination(destination_callback, {
                "destination": matching_results[0],
                "status": "completed",
                "timing": timings[-1],
                "completed_index": index,
                "total_destinations": len(destinations),
            })

        except Exception as error:
            failures.append(_failure_for(destination, display_name, error))
            timings.append({
                "destination": display_name,
                "duration_seconds": round(time.monotonic() - started, 3),
                "status": "failed",
                "error_type": type(error).__name__,
            })
            _notify(
                progress_callback,
                f"Research for {display_name} failed; continuing with the remaining destinations.",
            )
            _emit_destination(destination_callback, {
                "destination": None,
                "failure": failures[-1],
                "status": "failed",
                "timing": timings[-1],
                "completed_index": index,
                "total_destinations": len(destinations),
            })

    # De-duplicate by verified destination identity while preserving order.
    unique_results: dict[tuple[str, str], dict] = {}
    for item in accepted_results:
        key = _destination_identity(item)
        if key != ("", ""):
            unique_results[key] = item
    destination_results = list(unique_results.values())

    results = [
        place
        for payload in successful_payloads
        for place in (payload.get("results") or [])
        if isinstance(place, dict)
    ]
    iconic_by_id: dict[str, dict] = {}
    iconic_without_id: list[dict] = []
    accessibility: dict[str, int] = {}
    warnings: list[str] = []
    sources: set[str] = set()

    for payload in successful_payloads:
        for item in payload.get("iconic_candidates", []) or []:
            if not isinstance(item, dict):
                continue
            qid = item.get("wikidata_id")
            if qid:
                iconic_by_id[str(qid)] = item
            else:
                iconic_without_id.append(item)
        for status, count in (payload.get("accessibility_summary") or {}).items():
            accessibility[status] = accessibility.get(status, 0) + int(count or 0)
        warnings.extend(str(item) for item in (payload.get("research_warnings") or []))
        for place in payload.get("results", []) or []:
            if isinstance(place, dict):
                sources.add(str(place.get("data_source") or "Unknown"))

    warnings.extend(
        f"Research for {item['display_name']} failed: {item['error_type']}: {item['error']}"
        for item in failures
    )
    iconic = list(iconic_by_id.values()) + iconic_without_id
    provider = (
        "Wikidata fallback" if sources == {"Wikidata"}
        else "OpenStreetMap" if sources == {"OpenStreetMap"}
        else "Mixed: OpenStreetMap + Wikidata" if sources
        else "No discovery data"
    )

    failed_count = len(failures)
    researched_count = len(destination_results)
    complete = failed_count == 0 and researched_count == len(destinations)
    return {
        "agent": "Travel Research Agent",
        "version": "2.8-expanded-discovery",
        "research_mode": "independent_destination_research",
        "research_status": "completed" if complete else "partial" if researched_count else "failed",
        "destinations_requested": len(destinations),
        "destinations_researched": researched_count,
        "destinations_failed": failed_count,
        "failed_destinations": failures,
        "destination_timings": timings,
        "destination_results": destination_results,
        "iconic_candidates": iconic,
        "iconic_candidates_discovered_total": len(iconic),
        "places_discovered_total": sum(
            int(payload.get("places_discovered_total", 0) or 0)
            for payload in successful_payloads
        ),
        "places_compared_total": sum(
            int(payload.get("places_compared_total", 0) or 0)
            for payload in successful_payloads
        ),
        "accessibility_summary": accessibility,
        "results": results,
        "research_warnings": warnings,
        "place_discovery_provider": provider,
        "destination_isolation": {
            "enabled": True,
            "calls": len(destinations),
            "successful_calls": len(destinations) - failed_count,
            "partial_calls": sum(1 for item in timings if item["status"] == "partial"),
            "failed_calls": sum(1 for item in timings if item["status"] == "failed"),
            "strategy": "sequential_per_destination_mcp_calls",
        },
    }
