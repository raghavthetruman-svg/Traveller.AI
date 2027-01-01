"""
Traveller.AI workflow orchestration.

This module coordinates the existing agents. It deliberately does not
introduce a new agent framework: the current agents expose Python functions,
so this workflow provides a single, observable entry point for the Streamlit
application and future evaluation harnesses.
"""

from __future__ import annotations

import copy
import inspect
import time
from typing import Callable, Optional



def _normalise_place_text(value: str) -> str:
    """Normalise a place name for conservative destination-integrity checks."""
    import re
    return " ".join(re.findall(r"[a-z0-9]+", str(value or "").casefold()))


def _is_grounded_in_destination(candidate_name: str, expected_destination: str) -> bool:
    """Check whether an extracted place name is grounded in the explicit destination field."""
    candidate = _normalise_place_text(candidate_name)
    expected = _normalise_place_text(expected_destination)
    if not candidate or not expected:
        return False
    return candidate == expected or f" {candidate} " in f" {expected} " or f" {expected} " in f" {candidate} "


def _check_destination_integrity(request_result: dict, expected_destination: str, origin_city: str | None):
    """Reject origin substitution and unrequested places, allowing verified country context."""
    candidates = request_result.get("extracted_destinations", []) or []
    expected = str(expected_destination or "").strip()
    origin = _normalise_place_text(origin_city)
    if not expected:
        return ["Please enter the destination you want to visit."]
    if not candidates:
        return [f"I could not extract a destination from '{expected}'. Please check the destination wording and try again."]

    grounded, unexpected, origin_confusions = [], [], []
    for item in candidates:
        name = str(item.get("name") or "").strip()
        if _is_grounded_in_destination(name, expected):
            grounded.append(item)
        else:
            unexpected.append((name, item))
            if origin and _normalise_place_text(name) == origin:
                origin_confusions.append(name)

    if origin_confusions:
        return [f"Destination verification stopped: the starting city '{origin_city}' was extracted as a destination, but it is only your departure point. No research or itinerary planning was started."]

    # A country can be retained as context only when a grounded requested city
    # explicitly identifies it as its country_context.
    contextual_countries = {
        _normalise_place_text(item.get("country_context"))
        for item in grounded
        if item.get("entity_type") == "city" and item.get("country_context")
    }
    remaining_unexpected = [
        name for name, item in unexpected
        if not (item.get("entity_type") == "country" and
                _normalise_place_text(name) in contextual_countries)
    ]

    if not grounded:
        extracted = ", ".join(remaining_unexpected) if remaining_unexpected else "no recognisable place"
        return [f"Destination verification stopped: you requested '{expected}', but the Travel Request Agent extracted '{extracted}'. No research or itinerary planning was started."]
    if remaining_unexpected:
        return ["Destination verification stopped because the Travel Request Agent also extracted place(s) not present in your destination field: " + ", ".join(remaining_unexpected) + ". Please clarify the destination before planning."]
    return []


def _call_with_supported_kwargs(function, *args, **kwargs):
    """Call an agent with only the keyword arguments its signature accepts.

    This keeps the production agent's structured-input interface compatible
    with lightweight offline test doubles and older integrations. It does not
    catch TypeError raised inside the agent itself.
    """
    try:
        signature = inspect.signature(function)
    except (TypeError, ValueError):
        # Some extension/builtin callables do not expose a signature. In that
        # uncommon case, use the documented production call contract.
        return function(*args, **kwargs)

    parameters = signature.parameters
    accepts_arbitrary_keywords = any(
        parameter.kind == inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    )
    if accepts_arbitrary_keywords:
        supported_kwargs = kwargs
    else:
        supported_kwargs = {
            key: value for key, value in kwargs.items()
            if key in parameters and parameters[key].kind in {
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY,
            }
        }
    return function(*args, **supported_kwargs)


def _notify(callback: Optional[Callable[[str], None]], message: str) -> None:
    if callback:
        callback(message)


def _research_retry_wait(failed_destinations) -> int:
    """Use the existing cooldown helper when it is available."""
    try:
        from tools.retry_cooldown import retry_cooldown_seconds
        return retry_cooldown_seconds(failed_destinations, default_seconds=5)
    except (ImportError, AttributeError):
        # Compatibility fallback for projects where the helper has not yet
        # been copied into tools/. The Research Agent still has its own
        # provider retry/cooldown protection.
        return 5 if failed_destinations else 0


def _find_failed_destination_inputs(failed_destinations, all_destinations):
    retry_inputs = []
    for failure in failed_destinations or []:
        failed_name = str(failure.get("name") or "").strip().casefold()
        failed_country = str(failure.get("country_code") or "").strip().upper()
        for destination in all_destinations:
            name = str(destination.get("name") or "").strip().casefold()
            country = str(destination.get("country_code") or "").strip().upper()
            if name == failed_name and country == failed_country:
                retry_inputs.append(destination.copy())
                break
    return retry_inputs


def _merge_research_results(initial_result, retry_result, requested_count):
    """Preserve first-pass successes and add only successful retry results."""
    merged = {}

    for source in (initial_result or {}, retry_result or {}):
        for item in source.get("destination_results", []) or []:
            destination = item.get("destination", {}) or {}
            key = (
                str(destination.get("country_code") or "").upper(),
                str(destination.get("name") or "").casefold(),
            )
            if key != ("", ""):
                merged[key] = item

    destination_results = list(merged.values())
    failed_destinations = list((retry_result or {}).get("failed_destinations", []) or [])

    total_discovered = 0
    total_compared = 0
    combined_places = []
    accessibility_summary = {}

    for item in destination_results:
        research = item.get("research", {}) or {}
        total_discovered += research.get("places_discovered", 0) or 0
        total_compared += research.get("places_compared", 0) or 0
        combined_places.extend(research.get("results", []) or [])
        for status, count in (research.get("accessibility_summary", {}) or {}).items():
            accessibility_summary[status] = accessibility_summary.get(status, 0) + count

    successful_count = len(destination_results)
    failed_count = len(failed_destinations)

    if failed_count == 0 and successful_count == requested_count:
        status = "completed"
    elif successful_count == 0:
        status = "failed"
    else:
        status = "partial"

    output = copy.deepcopy(initial_result or {})
    output.update({
        "agent": "Travel Research Agent",
        "research_mode": "independent_destination_research_with_retry",
        "research_status": status,
        "destinations_requested": requested_count,
        "destinations_researched": successful_count,
        "destinations_failed": failed_count,
        "failed_destinations": failed_destinations,
        "destination_results": destination_results,
        "places_discovered_total": total_discovered,
        "places_compared_total": total_compared,
        "accessibility_summary": accessibility_summary,
        "results": combined_places,
        "research_warnings": [
            (
                f"Research for {item.get('display_name', item.get('name'))} "
                f"failed after retry: {item.get('error_type')}: {item.get('error')}"
            )
            for item in failed_destinations
        ],
    })
    return output


def _retry_failed_destinations(
    initial_result,
    all_destinations,
    callback=None,
    research_function=None,
):
    """
    Retry failed destinations through the supplied research adapter.

    When no adapter is supplied, retain the legacy direct-agent behaviour.
    LangGraph supplies an MCP-backed adapter when MCP is enabled, so retries
    follow the same execution path as the initial research call.
    """
    failures = initial_result.get("failed_destinations", []) or []
    if not failures:
        return initial_result

    retry_inputs = _find_failed_destination_inputs(failures, all_destinations)
    if not retry_inputs:
        return initial_result

    wait_seconds = _research_retry_wait(failures)
    if wait_seconds > 0:
        _notify(callback, f"Waiting {wait_seconds} seconds before retrying failed destination research.")
        time.sleep(wait_seconds)

    if research_function is None:
        from agents.travel_research_agent_v1 import research_multiple_destinations
        research_function = research_multiple_destinations

    _notify(callback, f"Retrying research for {len(retry_inputs)} destination(s).")
    retry_result = research_function(
        destinations=retry_inputs,
        search_radius_metres=25000,
        max_places_per_destination=8,
    )
    return _merge_research_results(
        initial_result,
        retry_result,
        requested_count=len(all_destinations),
    )


def run_travel_workflow(
    user_request: str,
    progress_callback: Optional[Callable[[str], None]] = None,
    expected_destination: Optional[str] = None,
    origin_city: Optional[str] = None,
    selected_themes: Optional[list[str]] = None,
    selected_destination: Optional[dict] = None,
    trip_details_override: Optional[dict] = None,
) -> dict:
    """
    Run the Traveller.AI pipeline for one natural-language travel request.

    Returns a structured result:
      status: completed | needs_clarification | failed
      stage: last/current stage
      travel_request_result, research_result, plan_result
      messages, errors
    """
    if not isinstance(user_request, str) or not user_request.strip():
        return {
            "status": "failed",
            "stage": "input_validation",
            "error": "Please enter a travel request.",
            "messages": [],
        }

    selected_themes = [str(theme).strip() for theme in (selected_themes or []) if str(theme).strip()]
    result = {
        "status": "running",
        "selected_themes": selected_themes,
        "theme_mode": "balanced" if not selected_themes else "personalised",
        "stage": "initialising",
        "messages": [],
        "errors": [],
        "travel_request_result": None,
        "research_result": None,
        "plan_result": None,
        "research_destinations": [],
        "skipped_destinations": [],
    }

    def stage(name: str, message: str):
        result["stage"] = name
        result["messages"].append(message)
        _notify(progress_callback, message)

    try:
        # Agent 1: parse and geographically verify the traveller's request.
        stage("travel_request", "Understanding your travel request and verifying destinations.")
        from agents.travel_request_agent_v1 import analyse_travel_request

        request_result = _call_with_supported_kwargs(
            analyse_travel_request,
            user_request,
            trip_details_override=trip_details_override,
            selected_destination=selected_destination,
        )
        if not isinstance(request_result, dict):
            raise TypeError(
                "Travel Request Agent must return a dictionary; received "
                f"{type(request_result).__name__}."
            )

        # Preserve authoritative values even when an older agent adapter does
        # not yet accept trip_details_override as an argument.
        if isinstance(trip_details_override, dict):
            existing_details = request_result.get("trip_details")
            merged_details = dict(existing_details) if isinstance(existing_details, dict) else {}
            merged_details.update(copy.deepcopy(trip_details_override))
            request_result["trip_details"] = merged_details

        # A user-selected GeoNames record is the authoritative destination.
        # Sarvam still extracts dates, budget, travellers and preferences, but
        # it cannot replace the selected city or administrative region.
        if selected_destination:
            selected = dict(selected_destination)
            entity_type = selected.get("entity_type")
            selected_name = str(selected.get("name") or "").strip()
            country_code = selected.get("country_code")
            country_name = selected.get("country_name")
            if not selected_name or entity_type not in {"city", "region", "country"}:
                result.update({
                    "status": "needs_clarification",
                    "stage": "destination_selection",
                    "clarifications_required": [
                        "Please select a verified country, city or administrative region from the destination suggestions."
                    ],
                })
                return result

            request_result["extracted_destinations"] = [{
                "name": selected_name,
                "entity_type": entity_type,
                "country_context": country_name if entity_type != "country" else None,
            }]
            request_result["verified_countries"] = []
            request_result["verified_cities"] = []
            request_result["verified_regions"] = []
            request_result["verified_country_contexts"] = ([{
                "country_code": country_code,
                "country_name": country_name or selected_name,
            }] if country_code else [])
            request_result["unsupported_destinations"] = []
            request_result["status"] = "identified"

            if entity_type == "country":
                # Keep the selected database country record authoritative.
                # The research builder expands it into verified populated-place
                # hubs; it must never infer a capital or fabricate coordinates.
                request_result["verified_countries"] = [{
                    "requested_name": selected_name,
                    "country_name": country_name or selected_name,
                    "status": "identified",
                    "matches": [selected],
                }]
            elif entity_type == "city":
                request_result["verified_cities"] = [{
                    "requested_name": selected_name,
                    "country_name": country_name,
                    "country_code": country_code,
                    "status": "identified",
                    "matches": [selected],
                }]
            else:
                request_result["verified_regions"] = [{
                    "requested_name": selected_name,
                    "country_context": country_name,
                    "status": "identified",
                    "count": 1,
                    "matches": [selected],
                }]

            request_result["summary"] = {
                **(request_result.get("summary") or {}),
                "countries_found": len(request_result["verified_countries"]),
                "cities_found": len(request_result["verified_cities"]),
                "regions_found": len(request_result["verified_regions"]),
                "unsupported_entities": 0,
            }
        result["travel_request_result"] = request_result

        # The form's destination and origin are separate authoritative fields.
        if expected_destination:
            integrity_questions = _check_destination_integrity(
                request_result, expected_destination=expected_destination, origin_city=origin_city
            )
            if integrity_questions:
                result.update({
                    "status": "needs_clarification",
                    "stage": "destination_integrity",
                    "clarifications_required": integrity_questions,
                })
                return result

        if origin_city:
            request_result.setdefault("trip_details", {})["origin_city"] = origin_city.strip()

        if request_result.get("request_completeness") == "needs_clarification":
            result.update({
                "status": "needs_clarification",
                "stage": "travel_request",
                "clarifications_required": request_result.get("clarifications_required", []),
            })
            return result

        if request_result.get("status") not in {"identified", "partially_identified"}:
            raise RuntimeError(
                "The destination could not be verified. Please check the destination name "
                "or provide its city and country."
            )

        # Build research inputs only from verified database matches.
        stage("destination_preparation", "Preparing research locations from verified geographic records.")
        from tools import research_destination_builder
        build_research_destinations = research_destination_builder.build_research_destinations
        select_default_departure_hub = getattr(
            research_destination_builder, "select_default_departure_hub", None
        )

        try:
            destinations, skipped = build_research_destinations(request_result)
        except RuntimeError as preparation_error:
            result.update({
                "status": "needs_clarification",
                "stage": "destination_preparation",
                "clarifications_required": [
                    "The destination was recognised, but the current research pipeline needs at least one specific city among the verified research locations, with database coordinates. For a country or region, please specify a specific, verified city or ensure the GeoNames administrative-region and populated-place datasets are imported. No regional centre or coordinates have been invented."
                ],
                "preparation_error": str(preparation_error),
            })
            return result
        trip_details = request_result.setdefault("trip_details", {})
        if not trip_details.get("return_departure_city"):
            default_hub = (select_default_departure_hub(destinations) if callable(select_default_departure_hub) else (destinations[0].get("name") if destinations else None))
            if default_hub:
                trip_details["return_departure_city"] = default_hub
                trip_details["return_departure_city_source"] = "default_most_populous_verified_hub"
        result["research_destinations"] = destinations
        result["return_departure_city"] = trip_details.get("return_departure_city")
        result["skipped_destinations"] = skipped
        if skipped:
            skipped_names = [item.get("destination") or "Unknown destination" for item in skipped]
            result.update({
                "status": "needs_clarification",
                "stage": "destination_preparation",
                "clarifications_required": [
                    "Some requested destinations could not be uniquely verified with coordinates: "
                    + ", ".join(skipped_names)
                    + ". Please clarify them before planning. The workflow will not silently omit requested destinations."
                ],
            })
            return result

        # Agent 2: research each verified city independently.
        stage("travel_research", f"Researching {len(destinations)} verified destination(s).")
        from agents.travel_research_agent_v1 import research_multiple_destinations

        # The Research Agent discovers and evaluates places; it does not accept
        # selected_themes. Keep themes in workflow state for the itinerary planner.
        initial_research = research_multiple_destinations(
            destinations=destinations,
            search_radius_metres=25000,
            max_places_per_destination=8,
        )

        stage("research_retry", "Checking research coverage and retrying failed destinations when possible.")
        research_result = _retry_failed_destinations(
            initial_research,
            destinations,
            callback=progress_callback,
        )
        result["research_result"] = research_result

        if research_result.get("research_status") != "completed":
            failures = research_result.get("failed_destinations", []) or []
            names = [
                item.get("display_name") or item.get("name") or "Unknown destination"
                for item in failures
            ]
            result.update({
                "status": "failed",
                "stage": "travel_research",
                "error": (
                    "Research could not be completed for every requested city. "
                    "The itinerary was not generated."
                ),
                "research_failures": names,
            })
            return result

        # Enrichment: nearby mapped visitor infrastructure. This is evidence,
        # not confirmation that an attraction is open or publicly accessible.
        stage("visitor_access_enrichment", "Checking nearby visitor infrastructure and access evidence.")
        from agents.visitor_access_enrichment_agent_v1 import enrich_research_result

        try:
            research_result = enrich_research_result(
                research_result=research_result,
                radius_metres=1500,
            )
        except Exception as enrichment_error:
            # Enrichment is supplementary. Preserve valid core research.
            research_result = copy.deepcopy(research_result)
            research_result["visitor_access_enrichment"] = {
                "status": "failed",
                "warning": "Nearby infrastructure enrichment failed; visitor access remains unverified.",
                "error": f"{type(enrichment_error).__name__}: {enrichment_error}",
            }
        result["research_result"] = research_result

        # Agent 3: generate and validate the day-wise itinerary.
        stage("budget_itinerary_planner", "Creating a budget-aware, day-by-day itinerary.")
        from agents.budget_itinerary_agent_v1 import (
            create_travel_plan,
            apply_pre_route_safety_adjustments,
            validate_route_aware_itinerary,
        )
        from agents.travel_research_agent_v1 import (
            calculate_sequential_itinerary_routes,
            calculate_intercity_transfers,
        )

        planner_kwargs = {}
        if selected_themes:
            planner_kwargs["selected_themes"] = selected_themes
        plan_result = create_travel_plan(
            travel_request_result=request_result,
            research_result=research_result,
            **planner_kwargs,
        )

        stage("itinerary_safety", "Applying itinerary safety and visitor-access checks.")
        plan_result = apply_pre_route_safety_adjustments(plan_result)

        stage("sequential_routing", "Calculating routes between the selected itinerary stops.")
        try:
            plan_result = calculate_sequential_itinerary_routes(
                plan_result=plan_result,
                research_result=research_result,
            )
        except Exception as route_error:
            plan_result.setdefault("planning_warnings", []).append(
                "Sequential routing could not be completed: "
                f"{type(route_error).__name__}: {route_error}"
            )

        stage("intercity_transfers", "Checking transfers between destination cities.")
        try:
            plan_result = calculate_intercity_transfers(
                plan_result=plan_result,
                research_result=research_result,
                travel_request_result=request_result,
            )
        except Exception as transfer_error:
            plan_result.setdefault("planning_warnings", []).append(
                "Intercity transfer comparison could not be completed: "
                f"{type(transfer_error).__name__}: {transfer_error}"
            )

        stage("route_validation", "Reviewing route burden and itinerary consistency.")
        plan_result = validate_route_aware_itinerary(
            plan_result,
            max_daily_travel_minutes=180,
            max_daily_driving_minutes=150,
            departure_time_known=bool(
                (plan_result.get("trip_details", {}) or {}).get("return_departure_time")
            ),
        )

        result.update({
            "status": "completed",
            "stage": "completed",
            "plan_result": plan_result,
            "research_result": research_result,
            "travel_request_result": request_result,
        })
        stage("completed", "Your Traveller.AI itinerary is ready.")
        return result

    except Exception as error:
        result.update({
            "status": "failed",
            "error": f"{type(error).__name__}: {error}",
            "failed_stage": result.get("stage"),
        })
        result["errors"].append(result["error"])
        _notify(progress_callback, f"Workflow stopped: {result['error']}")
        return result
