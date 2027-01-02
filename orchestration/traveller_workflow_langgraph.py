"""
Traveller.AI LangGraph orchestration (parallel implementation).

The original traveller_workflow.py remains unchanged as a fallback/reference.
This graph separates request analysis, destination preparation, research,
visitor-access enrichment, itinerary planning, and route validation into nodes.
"""

from __future__ import annotations

import copy
import inspect
import json
import logging
import time
from decimal import Decimal
from typing import Any, Callable, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from observability.performance import add_workflow_timing, instrument_node

logger = logging.getLogger('traveller_ai.workflow.performance')

from orchestration.traveller_workflow import (
    _check_destination_integrity,
    _notify,
    _retry_failed_destinations,
)


class TravellerWorkflowState(TypedDict, total=False):
    user_request: str
    workflow_mode: str
    progress_callback: Optional[Callable[[str], None]]
    state_callback: Optional[Callable[[dict], None]]
    expected_destination: Optional[str]
    origin_city: Optional[str]
    selected_themes: list[str]
    selected_destination: Optional[dict]
    trip_details_override: Optional[dict]
    use_mcp: bool
    use_rag: bool
    travel_knowledge_result: dict
    result: dict
    request_result: dict
    destinations: list[dict]
    skipped: list[dict]
    research_result: dict
    plan_result: dict
    next_step: str


def _json_safe_value(value: Any) -> Any:
    """Recursively convert database numeric values to JSON-safe Python values."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {key: _json_safe_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe_value(item) for item in value]
    if isinstance(value, tuple):
        return [_json_safe_value(item) for item in value]
    if isinstance(value, set):
        return [_json_safe_value(item) for item in value]
    return value


def _call_with_supported_kwargs(function, *args, **kwargs):
    try:
        signature = inspect.signature(function)
    except (TypeError, ValueError):
        return function(*args, **kwargs)
    parameters = signature.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        supported = kwargs
    else:
        supported = {
            key: value for key, value in kwargs.items()
            if key in parameters and parameters[key].kind in {
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY,
            }
        }
    return function(*args, **supported)


def _stage(state: TravellerWorkflowState, name: str, message: str) -> dict:
    result = copy.deepcopy(state.get("result") or {})
    result["stage"] = name
    result.setdefault("messages", []).append(message)
    _notify(state.get("progress_callback"), message)
    return {"result": result}


def _fail(state: TravellerWorkflowState, error: Exception) -> dict:
    result = copy.deepcopy(state.get("result") or {})
    result.update({
        "status": "failed",
        "error": f"{type(error).__name__}: {error}",
        "failed_stage": result.get("stage"),
    })
    # MCP client exceptions expose stable categories for logs and UI handling.
    # Keep the original error text and stop research rather than silently
    # switching to direct-agent execution with potentially different evidence.
    error_category = getattr(error, "category", None)
    if isinstance(error_category, str):
        result["error_category"] = error_category
        result["error_retryable"] = bool(getattr(error, "retryable", False))
    result.setdefault("errors", []).append(result["error"])
    _notify(state.get("progress_callback"), f"Workflow stopped: {result['error']}")
    return {"result": result, "next_step": "end"}


def _safe_node(function):
    def wrapped(state: TravellerWorkflowState):
        try:
            return function(state)
        except Exception as error:
            return _fail(state, error)
    wrapped.__name__ = function.__name__
    return wrapped


def _initialise(state: TravellerWorkflowState):
    """Set the graph entry route for full, prepare-only, or resume execution."""
    mode = state.get("workflow_mode", "run")
    if mode not in {"run", "prepare", "complete"}:
        return {"result": {"status": "failed", "stage": "input_validation",
                           "error": "Unknown workflow mode.", "messages": []},
                "next_step": "end"}

    if mode == "complete":
        request = state.get("user_request")
        if not isinstance(request, str) or not request.strip():
            return {"result": {"status": "failed", "stage": "input_validation",
                               "error": "The prepared travel request is invalid. Please submit it again.",
                               "messages": []}, "next_step": "end"}
        result = copy.deepcopy(state.get("result") or {})
        result["status"] = "running"
        return {"result": result, "next_step": "research"}

    request = state.get("user_request")
    if not isinstance(request, str) or not request.strip():
        return {
            "result": {
                "status": "failed", "stage": "input_validation",
                "error": "Please enter a travel request.", "messages": [],
            },
            "next_step": "end",
        }
    themes = [str(x).strip() for x in (state.get("selected_themes") or []) if str(x).strip()]
    return {
        "result": {
            "status": "running", "selected_themes": themes,
            "theme_mode": "balanced" if not themes else "personalised",
            "stage": "initialising", "messages": [], "errors": [],
            "travel_request_result": None, "research_result": None,
            "travel_knowledge_result": None, "plan_result": None,
            "research_destinations": [], "skipped_destinations": [],
        },
        "selected_themes": themes,
        "next_step": "request",
    }


@_safe_node
def _analyse_request(state: TravellerWorkflowState):
    updates = _stage(
        state, "travel_request",
        "Understanding your travel request and verifying destinations."
    )
    from agents.travel_request_agent_v1 import analyse_travel_request

    request_result = _call_with_supported_kwargs(
        analyse_travel_request,
        state["user_request"],
        trip_details_override=state.get("trip_details_override"),
        selected_destination=state.get("selected_destination"),
    )
    if not isinstance(request_result, dict):
        raise TypeError(
            "Travel Request Agent must return a dictionary; received "
            f"{type(request_result).__name__}."
        )

    override = state.get("trip_details_override")
    if isinstance(override, dict):
        details = request_result.get("trip_details")
        merged = dict(details) if isinstance(details, dict) else {}
        merged.update(copy.deepcopy(override))
        request_result["trip_details"] = merged

    selected_destination = state.get("selected_destination")
    if selected_destination:
        selected = dict(selected_destination)
        entity_type = selected.get("entity_type")
        selected_name = str(selected.get("name") or "").strip()
        country_code = selected.get("country_code")
        country_name = selected.get("country_name")
        if not selected_name or entity_type not in {"city", "region", "country"}:
            result = updates["result"]
            result.update({
                "status": "needs_clarification",
                "stage": "destination_selection",
                "clarifications_required": [
                    "Please select a verified country, city or administrative region from the destination suggestions."
                ],
            })
            return {"result": result, "next_step": "end"}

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

    # Geographic database records can contain Decimal coordinates. Convert
    # them before destination preparation and before storing them in workflow
    # state/result objects, which may later be JSON-serialised by MCP/Streamlit.
    request_result = _json_safe_value(request_result)

    result = updates["result"]
    result["travel_request_result"] = request_result
    expected = state.get("expected_destination")
    if expected:
        questions = _check_destination_integrity(
            request_result, expected_destination=expected,
            origin_city=state.get("origin_city")
        )
        if questions:
            result.update({
                "status": "needs_clarification",
                "stage": "destination_integrity",
                "clarifications_required": questions,
            })
            return {"result": result, "request_result": request_result, "next_step": "end"}

    origin = state.get("origin_city")
    if origin:
        request_result.setdefault("trip_details", {})["origin_city"] = origin.strip()
    if request_result.get("request_completeness") == "needs_clarification":
        result.update({
            "status": "needs_clarification",
            "stage": "travel_request",
            "clarifications_required": request_result.get("clarifications_required", []),
        })
        return {"result": result, "request_result": request_result, "next_step": "end"}
    if request_result.get("status") not in {"identified", "partially_identified"}:
        raise RuntimeError(
            "The destination could not be verified. Please check the destination name "
            "or provide its city and country."
        )
    return {"result": result, "request_result": request_result, "next_step": "destination"}


@_safe_node
def _prepare_destinations(state: TravellerWorkflowState):
    updates = _stage(
        state, "destination_preparation",
        "Preparing research locations from verified geographic records."
    )
    from tools import research_destination_builder
    build_research_destinations = research_destination_builder.build_research_destinations
    select_default_departure_hub = getattr(
        research_destination_builder, "select_default_departure_hub", None
    )
    try:
        destinations, skipped = build_research_destinations(state["request_result"])
        # Region/country hub lookups happen inside build_research_destinations()
        # and can return Decimal latitude/longitude values from PostgreSQL.
        # The request records were normalised earlier, but these newly-created
        # research destination records must also be normalised before they are
        # stored in workflow state or passed to MCP via json.dumps().
        destinations = _json_safe_value(destinations)
        skipped = _json_safe_value(skipped)
    except RuntimeError as error:
        result = updates["result"]
        result.update({
            "status": "needs_clarification",
            "stage": "destination_preparation",
            "clarifications_required": [
                str(error) or "The destination was recognised, but no suitable verified research base with database coordinates could be identified. Please check the destination data or select a more specific destination. No regional centre or coordinates have been invented."
            ],
            "preparation_error": str(error),
        })
        return {"result": result, "next_step": "end"}
    request_result = copy.deepcopy(state["request_result"])
    trip_details = request_result.setdefault("trip_details", {})
    if not trip_details.get("return_departure_city"):
        default_hub = (select_default_departure_hub(destinations) if callable(select_default_departure_hub) else (destinations[0].get("name") if destinations else None))
        if default_hub:
            trip_details["return_departure_city"] = default_hub
            trip_details["return_departure_city_source"] = "default_most_populous_verified_hub"
    result = updates["result"]
    result["research_destinations"] = destinations
    result["return_departure_city"] = trip_details.get("return_departure_city")
    result["skipped_destinations"] = skipped
    if skipped:
        names = [item.get("destination") or "Unknown destination" for item in skipped]
        result.update({
            "status": "needs_clarification",
            "stage": "destination_preparation",
            "clarifications_required": [
                "Some requested destinations could not be uniquely verified with coordinates: "
                + ", ".join(names)
                + ". Please clarify them before planning. The workflow will not silently omit requested destinations."
            ],
        })
        return {"result": result, "request_result": request_result, "destinations": destinations, "skipped": skipped, "next_step": "end"}
    if state.get("workflow_mode") == "prepare":
        result["status"] = "ready_for_hub_review"
        result["stage"] = "hub_review"
        return {"result": result, "request_result": request_result, "destinations": destinations,
                "skipped": skipped, "next_step": "end"}
    return {"result": result, "request_result": request_result, "destinations": destinations, "skipped": skipped, "next_step": "research"}


@_safe_node
def _research_destinations(state: TravellerWorkflowState):
    destinations = state.get("destinations") or []
    updates = _stage(
        state, "travel_research",
        f"Researching {len(destinations)} verified destination(s)."
    )
    if state.get("use_mcp", False):
        # Use one MCP adapter for both the initial attempt and failed-city
        # retries. This keeps MCP-enabled research on a single execution path.
        from mcp_server.client import call_mcp_tool

        from orchestration.mcp_research_batch import research_destinations_individually

        def research_function(*, destinations, search_radius_metres, max_places_per_destination):
            # Isolate MCP calls by destination and publish each validated result
            # immediately. UI callbacks are best-effort and never affect research.
            def publish_destination(event):
                callback = state.get("state_callback")
                if not callable(callback):
                    return
                partial = {
                    "research_status": "partial",
                    "destinations_requested": event.get("total_destinations", len(destinations)),
                    "destinations_researched": event.get("completed_index", 0) if event.get("status") != "failed" else max(0, event.get("completed_index", 0) - 1),
                    "destinations_failed": 1 if event.get("status") == "failed" else 0,
                    "destinations": [event.get("destination")] if isinstance(event.get("destination"), dict) else [],
                    "destination_results": [event.get("destination")] if isinstance(event.get("destination"), dict) else [],
                    "destination_event": event,
                }
                try:
                    callback({"node": "research_destination", "state": {"research_result": partial}})
                except Exception:
                    logger.exception("Destination research callback failed; continuing workflow.")

            return research_destinations_individually(
                destinations=destinations,
                search_radius_metres=search_radius_metres,
                max_places_per_destination=max_places_per_destination,
                call_tool=call_mcp_tool,
                progress_callback=state.get("progress_callback"),
                destination_callback=publish_destination,
            )

        initial = research_function(
            destinations=destinations,
            search_radius_metres=25000,
            max_places_per_destination=16,
        )
    else:
        # Direct adapter remains available for deterministic offline tests and
        # local troubleshooting. The legacy helper defaults to this agent too.
        from agents.travel_research_agent_v1 import research_multiple_destinations
        research_function = research_multiple_destinations
        initial = research_function(
            destinations=destinations,
            search_radius_metres=25000,
            max_places_per_destination=16,
        )
    if not isinstance(initial, dict):
        raise TypeError(f"Travel Research Agent must return a dictionary; received {type(initial).__name__}.")
    # Retry uses the same provider adapter and preserves successful first-pass results.
    retry_updates = _stage(
        {**state, "result": updates["result"]},
        "research_retry",
        "Checking research coverage and retrying failed destinations when possible."
    )
    research_result = _retry_failed_destinations(
        initial,
        destinations,
        callback=state.get("progress_callback"),
        research_function=research_function,
    )
    if not isinstance(research_result, dict):
        raise TypeError(f"Research retry returned {type(research_result).__name__}; expected a dictionary.")
    if state.get("use_mcp", False):
        # Country-wide iconic discovery is deliberately performed once here,
        # not inside every isolated MCP server process for each destination.
        # Keep the workflow resilient when an offline adapter/test harness does
        # not expose the optional discovery helper: local destination research
        # remains valid and must still reach enrichment/planning.
        try:
            from agents.travel_research_agent_v1 import discover_countrywide_iconic_places_wikidata
            from orchestration.mcp_research_batch import attach_countrywide_iconic_candidates
            research_result = attach_countrywide_iconic_candidates(
                research_result, destinations, discover_countrywide_iconic_places_wikidata
            )
        except (ImportError, AttributeError) as error:
            warning = (
                "Country-wide iconic discovery was unavailable; destination research was preserved: "
                f"{type(error).__name__}: {error}"
            )
            research_result.setdefault("research_warnings", []).append(warning)
    result = retry_updates["result"]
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
        return {"result": result, "research_result": research_result, "next_step": "end"}
    return {"result": result, "research_result": research_result, "next_step": "enrichment"}


@_safe_node
def _enrich_access(state: TravellerWorkflowState):
    updates = _stage(
        state, "visitor_access_enrichment",
        "Checking nearby visitor infrastructure and access evidence."
    )
    research_result = state["research_result"]
    try:
        if state.get("use_mcp", False):
            from mcp_server.client import call_mcp_tool
            research_result = call_mcp_tool(
                "visitor_access_enrichment",
                {
                    "research_result_json": json.dumps(research_result, ensure_ascii=False),
                    "radius_metres": 1500,
                },
            )
        else:
            from agents.visitor_access_enrichment_agent_v1 import enrich_research_result
            research_result = enrich_research_result(
                research_result=research_result, radius_metres=1500
            )
    except Exception as error:
        research_result = copy.deepcopy(research_result)
        research_result["visitor_access_enrichment"] = {
            "status": "failed",
            "warning": "Nearby infrastructure enrichment failed; visitor access remains unverified.",
            "error": f"{type(error).__name__}: {error}",
            "error_category": getattr(error, "category", "enrichment_error"),
            "retryable": bool(getattr(error, "retryable", False)),
        }
    if not isinstance(research_result, dict):
        raise TypeError(f"Visitor Access Enrichment must return a dictionary; received {type(research_result).__name__}.")

    # V3.4: assess country-wide iconic candidates after access enrichment.
    # This is deliberately a separate evidence layer: route evidence does not
    # promote candidates into the ordinary attraction inventory or itinerary.
    route_assessment = None
    try:
        from agents.iconic_candidate_route_assessor import (
            assess_iconic_candidate_route_feasibility,
        )
        route_assessment = assess_iconic_candidate_route_feasibility(
            research_result=research_result
        )
        if not isinstance(route_assessment, dict):
            raise TypeError(
                "Iconic candidate route assessor must return a dictionary; "
                f"received {type(route_assessment).__name__}."
            )
        research_result = copy.deepcopy(research_result)
        research_result["iconic_candidate_route_assessment"] = route_assessment
    except Exception as error:
        # Optional candidate assessment must never block ordinary itinerary
        # planning or discard the research/access evidence already collected.
        research_result = copy.deepcopy(research_result)
        route_assessment = {
            "status": "failed",
            "candidate_count": len(research_result.get("iconic_candidates", []))
            if isinstance(research_result.get("iconic_candidates"), list) else 0,
            "route_assessed_total": 0,
            "route_unavailable_total": 0,
            "deferred_total": 0,
            "itinerary_eligible_total": 0,
            "candidates": [],
            "warnings": [
                "Iconic candidate route assessment failed; ordinary itinerary planning continued.",
                f"{type(error).__name__}: {error}",
            ],
        }
        research_result["iconic_candidate_route_assessment"] = route_assessment

    # V3.5: consolidate discovery, geographic screening, access and route
    # evidence into a separate review view. This never changes candidate
    # inventory or itinerary eligibility.
    try:
        from agents.iconic_candidate_evidence import consolidate_iconic_candidate_evidence
        evidence_consolidation = consolidate_iconic_candidate_evidence(research_result)
        if not isinstance(evidence_consolidation, dict):
            raise TypeError(
                "Iconic candidate evidence consolidator must return a dictionary; "
                f"received {type(evidence_consolidation).__name__}."
            )
    except Exception as error:
        evidence_consolidation = {
            "status": "failed",
            "candidate_count": len(research_result.get("iconic_candidates", []))
            if isinstance(research_result.get("iconic_candidates"), list) else 0,
            "itinerary_eligible_total": 0,
            "candidates": [],
            "warnings": [
                "Iconic candidate evidence consolidation failed; ordinary itinerary planning continued.",
                f"{type(error).__name__}: {error}",
            ],
        }
    research_result = copy.deepcopy(research_result)
    research_result["iconic_candidate_evidence_consolidation"] = evidence_consolidation

    # V3.7: discover official website claims and extract explicit structured
    # facts. This is a research lead only; it never creates V3.6 verified
    # access/opening/seasonal records or promotes candidate eligibility.
    try:
        from agents.iconic_candidate_official_evidence import (
            discover_official_source_evidence,
        )
        official_source_evidence = discover_official_source_evidence(research_result)
        if not isinstance(official_source_evidence, dict):
            raise TypeError(
                "Official-source evidence provider must return a dictionary; "
                f"received {type(official_source_evidence).__name__}."
            )
    except Exception as error:
        official_source_evidence = {
            "status": "failed",
            "candidate_count": len(research_result.get("iconic_candidates", []))
            if isinstance(research_result.get("iconic_candidates"), list) else 0,
            "sources_found_total": 0,
            "structured_data_found_total": 0,
            "verification_promotions_total": 0,
            "candidates": [],
            "warnings": [
                "Official-source evidence discovery failed; ordinary itinerary planning continued.",
                f"{type(error).__name__}: {error}",
            ],
        }
    research_result["iconic_candidate_official_source_evidence"] = official_source_evidence

    result = updates["result"]
    result["research_result"] = research_result
    result["iconic_candidate_route_assessment"] = route_assessment
    result["iconic_candidate_evidence_consolidation"] = evidence_consolidation
    result["iconic_candidate_official_source_evidence"] = official_source_evidence
    if route_assessment.get("status") == "failed":
        result.setdefault("warnings", []).extend(route_assessment.get("warnings", []))
    if evidence_consolidation.get("status") == "failed":
        result.setdefault("warnings", []).extend(evidence_consolidation.get("warnings", []))
    if official_source_evidence.get("status") in {"failed", "partial"}:
        result.setdefault("warnings", []).extend(official_source_evidence.get("warnings", []))
    return {"result": result, "research_result": research_result, "next_step": "planning"}


@_safe_node
def _retrieve_travel_knowledge(state: TravellerWorkflowState):
    """
    Retrieve relevant reference knowledge without making it a dependency
    for itinerary generation. RAG failures are recorded as warnings and
    do not stop the existing planner.
    """
    updates = _stage(
        state,
        "travel_knowledge_retrieval",
        "Retrieving relevant travel knowledge from the Traveller.AI knowledge base."
        if state.get("use_rag", False)
        else "Travel knowledge retrieval is disabled for this workflow run."
    )

    if not state.get("use_rag", False):
        knowledge_result = {
            "success": False,
            "status": "disabled",
            "result_count": 0,
            "results": [],
            "error": None,
        }
    else:
        try:
            from rag.travel_knowledge_service import TravelKnowledgeService
            from rag.destination_aware_retrieval import retrieve_destination_aware

            service = TravelKnowledgeService()
            knowledge_result = retrieve_destination_aware(
                service=service,
                query=state.get("user_request", ""),
                request_result=state.get("request_result") or {},
                research_destinations=state.get("destinations") or [],
                top_k=5,
            )

            if not isinstance(knowledge_result, dict):
                knowledge_result = {
                    "success": False,
                    "status": "invalid_service_response",
                    "result_count": 0,
                    "results": [],
                    "error": {
                        "code": "INVALID_SERVICE_RESPONSE",
                        "message": "The travel knowledge service returned an unexpected response.",
                        "technical_detail": None,
                    },
                }
            else:
                knowledge_result = copy.deepcopy(knowledge_result)
                if not knowledge_result.get("status"):
                    knowledge_result["status"] = (
                        "completed" if knowledge_result.get("success") else "failed"
                    )

        except Exception as error:
            knowledge_result = {
                "success": False,
                "status": "failed",
                "result_count": 0,
                "results": [],
                "error": {
                    "code": "RAG_NODE_ERROR",
                    "message": "Travel knowledge retrieval was unavailable; itinerary planning will continue.",
                    "technical_detail": f"{type(error).__name__}: {error}",
                },
            }

    result = updates["result"]
    result["travel_knowledge_result"] = knowledge_result

    if knowledge_result.get("success"):
        result.setdefault("messages", []).append(
            f"Retrieved {knowledge_result.get('result_count', 0)} destination-relevant travel knowledge passage(s)."
        )
        if knowledge_result.get("warnings"):
            result.setdefault("warnings", []).extend(knowledge_result["warnings"])
    elif state.get("use_rag", False):
        result.setdefault("warnings", []).append(
            "Travel knowledge retrieval was unavailable; itinerary planning continued without RAG context."
        )

    return {
        "result": result,
        "travel_knowledge_result": knowledge_result,
        "next_step": "planning",
    }


@_safe_node
def _create_itinerary(state: TravellerWorkflowState):
    updates = _stage(
        state, "budget_itinerary_planner",
        "Creating a budget-aware, day-by-day itinerary."
    )
    from agents.budget_itinerary_agent_v1 import create_travel_plan
    kwargs = {}
    if state.get("selected_themes"):
        kwargs["selected_themes"] = state["selected_themes"]

    knowledge_result = state.get("travel_knowledge_result") or {}
    if (
        isinstance(knowledge_result, dict)
        and knowledge_result.get("success") is True
        and isinstance(knowledge_result.get("results"), list)
        and knowledge_result.get("results")
    ):
        kwargs["travel_knowledge_context"] = knowledge_result["results"]

    plan = _call_with_supported_kwargs(
        create_travel_plan,
        travel_request_result=state["request_result"],
        research_result=state["research_result"],
        **kwargs,
    )
    if not isinstance(plan, dict):
        raise TypeError(f"Budget & Itinerary Planner must return a dictionary; received {type(plan).__name__}.")
    result = updates["result"]
    return {"result": result, "plan_result": plan, "next_step": "routing"}


@_safe_node
def _route_and_validate(state: TravellerWorkflowState):
    result = copy.deepcopy(state.get("result") or {})
    plan = state["plan_result"]
    research = state["research_result"]
    request = state["request_result"]
    from agents.budget_itinerary_agent_v1 import (
        apply_pre_route_safety_adjustments,
        validate_route_aware_itinerary,
    )
    from agents.travel_research_agent_v1 import (
        calculate_sequential_itinerary_routes,
        calculate_intercity_transfers,
    )

    result["stage"] = "itinerary_safety"
    result.setdefault("messages", []).append("Applying itinerary safety and visitor-access checks.")
    _notify(state.get("progress_callback"), result["messages"][-1])
    plan = apply_pre_route_safety_adjustments(plan)
    if not isinstance(plan, dict):
        raise TypeError("Pre-route safety checks returned an invalid itinerary; expected a dictionary.")

    result["stage"] = "sequential_routing"
    result["messages"].append("Calculating routes between the selected itinerary stops.")
    _notify(state.get("progress_callback"), result["messages"][-1])
    try:
        routed = calculate_sequential_itinerary_routes(
            plan_result=plan, research_result=research
        )
        if not isinstance(routed, dict):
            raise TypeError("Sequential routing returned an invalid itinerary.")
        plan = routed
    except Exception as error:
        plan.setdefault("planning_warnings", []).append(
            "Sequential routing could not be completed: "
            f"{type(error).__name__}: {error}"
        )

    result["stage"] = "intercity_transfers"
    result["messages"].append("Checking transfers between destination cities.")
    _notify(state.get("progress_callback"), result["messages"][-1])
    try:
        transferred = calculate_intercity_transfers(
            plan_result=plan, research_result=research,
            travel_request_result=request,
        )
        if not isinstance(transferred, dict):
            raise TypeError("Intercity transfer calculation returned an invalid itinerary.")
        plan = transferred
    except Exception as error:
        plan.setdefault("planning_warnings", []).append(
            "Intercity transfer comparison could not be completed: "
            f"{type(error).__name__}: {error}"
        )

    result["stage"] = "route_validation"
    result["messages"].append("Reviewing route burden and itinerary consistency.")
    _notify(state.get("progress_callback"), result["messages"][-1])
    validated_plan = validate_route_aware_itinerary(
        plan,
        max_daily_travel_minutes=180,
        max_daily_driving_minutes=150,
        departure_time_known=bool(
            (plan.get("trip_details", {}) or {}).get("return_departure_time")
        ),
    )
    if not isinstance(validated_plan, dict):
        raise TypeError("Route validation returned an invalid itinerary; expected a dictionary.")
    plan = validated_plan
    result.update({
        "status": "completed",
        "stage": "completed",
        "plan_result": plan,
        "research_result": research,
        "travel_request_result": request,
    })
    result["messages"].append("Your Traveller.AI itinerary is ready.")
    _notify(state.get("progress_callback"), result["messages"][-1])
    return {"result": result, "plan_result": plan, "next_step": "end"}


def _route_after_node(state: TravellerWorkflowState):
    return state.get("next_step", "end")


_instrument_node = instrument_node


def build_traveller_workflow_graph():
    """Compile the single graph used by every Traveller.AI execution mode."""
    graph = StateGraph(TravellerWorkflowState)
    graph.add_node("initialise", _instrument_node("initialise", _initialise))
    graph.add_node("analyse_request", _instrument_node("analyse_request", _analyse_request))
    graph.add_node("prepare_destinations", _instrument_node("prepare_destinations", _prepare_destinations))
    graph.add_node("research_destinations", _instrument_node("research_destinations", _research_destinations))
    graph.add_node("enrich_access", _instrument_node("enrich_access", _enrich_access))
    graph.add_node("retrieve_travel_knowledge", _instrument_node("retrieve_travel_knowledge", _retrieve_travel_knowledge))
    graph.add_node("create_itinerary", _instrument_node("create_itinerary", _create_itinerary))
    graph.add_node("route_and_validate", _instrument_node("route_and_validate", _route_and_validate))

    graph.add_edge(START, "initialise")
    graph.add_conditional_edges("initialise", _route_after_node, {
        "request": "analyse_request", "research": "research_destinations", "end": END,
    })
    graph.add_conditional_edges("analyse_request", _route_after_node, {
        "destination": "prepare_destinations", "end": END,
    })
    graph.add_conditional_edges("prepare_destinations", _route_after_node, {
        "research": "research_destinations", "end": END,
    })
    graph.add_conditional_edges("research_destinations", _route_after_node, {
        "enrichment": "enrich_access", "end": END,
    })
    graph.add_edge("enrich_access", "retrieve_travel_knowledge")
    graph.add_edge("retrieve_travel_knowledge", "create_itinerary")
    graph.add_conditional_edges("create_itinerary", _route_after_node, {
        "routing": "route_and_validate", "end": END,
    })
    graph.add_edge("route_and_validate", END)
    return graph.compile()


def _invoke_graph(state: TravellerWorkflowState) -> dict:
    """Stream node updates while retaining the final accumulated graph state.

    The state callback runs synchronously on the caller's thread. Streamlit can
    therefore update placeholders safely without calling Streamlit from a
    worker thread. Callback failures are isolated from workflow execution.
    """
    global _TRAVELLER_GRAPH
    if _TRAVELLER_GRAPH is None:
        _TRAVELLER_GRAPH = build_traveller_workflow_graph()

    accumulated = dict(state)
    state_callback = state.get("state_callback")
    for update in _TRAVELLER_GRAPH.stream(state, stream_mode="updates"):
        if not isinstance(update, dict):
            continue
        for node_name, node_update in update.items():
            if isinstance(node_update, dict):
                accumulated.update(node_update)
                if callable(state_callback):
                    try:
                        state_callback({
                            "node": str(node_name),
                            "state": copy.deepcopy(accumulated),
                        })
                    except Exception:
                        logger.exception("Workflow state callback failed; continuing workflow.")
    return accumulated


def prepare_travel_workflow(
    user_request: str,
    progress_callback: Optional[Callable[[str], None]] = None,
    expected_destination: Optional[str] = None,
    origin_city: Optional[str] = None,
    selected_themes: Optional[list[str]] = None,
    selected_destination: Optional[dict] = None,
    trip_details_override: Optional[dict] = None,
    use_mcp: bool = False,
    use_rag: bool = False,
    state_callback: Optional[Callable[[dict], None]] = None,
) -> dict:
    """Run request verification and hub preparation through the shared graph."""
    initial_state: TravellerWorkflowState = {
        "workflow_mode": "prepare", "user_request": user_request,
        "progress_callback": progress_callback, "state_callback": state_callback,
        "expected_destination": expected_destination, "origin_city": origin_city,
        "selected_themes": selected_themes or [],
        "selected_destination": selected_destination,
        "trip_details_override": trip_details_override,
        "use_mcp": bool(use_mcp), "use_rag": bool(use_rag),
    }
    workflow_started = time.perf_counter()
    final_state = _invoke_graph(initial_state)
    result = final_state.get("result", {})
    add_workflow_timing(
        result, "prepare",
        max(0.0, time.perf_counter() - workflow_started),
    )
    if result.get("status") != "ready_for_hub_review":
        return {"status": result.get("status", "failed"), "result": result,
                "prepared_state": None}

    payload = {
        "user_request": user_request,
        "expected_destination": expected_destination,
        "origin_city": origin_city,
        "selected_themes": selected_themes or [],
        "use_mcp": bool(use_mcp), "use_rag": bool(use_rag),
        "request_result": copy.deepcopy(final_state["request_result"]),
        "destinations": copy.deepcopy(final_state["destinations"]),
        "skipped": copy.deepcopy(final_state.get("skipped", [])),
        "result": copy.deepcopy(result),
    }
    return {"status": "ready_for_hub_review", "result": result,
            "destinations": copy.deepcopy(final_state["destinations"]),
            "prepared_state": payload}


def complete_travel_workflow(
    prepared_state: dict,
    selected_destinations: list[dict],
    progress_callback: Optional[Callable[[str], None]] = None,
    state_callback: Optional[Callable[[dict], None]] = None,
) -> dict:
    """Resume the same graph after validating the traveller's hub selection."""
    if not isinstance(prepared_state, dict):
        raise ValueError("The prepared travel request is missing or invalid. Please submit it again.")
    original = prepared_state.get("destinations")
    if not isinstance(original, list) or not original:
        raise ValueError("No verified research hubs are available. Please submit the request again.")
    if not isinstance(selected_destinations, list) or not selected_destinations:
        raise ValueError("Select at least one proposed research hub to continue.")

    def identity(item):
        if not isinstance(item, dict):
            return None
        return json.dumps(_json_safe_value(item), sort_keys=True, ensure_ascii=False)

    allowed = {identity(item): item for item in original if identity(item) is not None}
    selected, seen = [], set()
    for item in selected_destinations:
        key = identity(item)
        if key not in allowed:
            raise ValueError("A selected research hub was not part of the verified preparation result. Please submit the request again.")
        if key not in seen:
            selected.append(copy.deepcopy(allowed[key]))
            seen.add(key)
    if len(selected) > 2:
        raise ValueError("A maximum of two research hubs can be selected for this MVP.")

    result = copy.deepcopy(prepared_state.get("result") or {})
    result["research_destinations"] = copy.deepcopy(selected)
    result["selected_research_destinations"] = copy.deepcopy(selected)
    initial_state: TravellerWorkflowState = {
        "workflow_mode": "complete",
        "user_request": prepared_state.get("user_request", ""),
        "progress_callback": progress_callback, "state_callback": state_callback,
        "expected_destination": prepared_state.get("expected_destination"),
        "origin_city": prepared_state.get("origin_city"),
        "selected_themes": prepared_state.get("selected_themes") or [],
        "use_mcp": bool(prepared_state.get("use_mcp")),
        "use_rag": bool(prepared_state.get("use_rag")),
        "request_result": copy.deepcopy(prepared_state.get("request_result")),
        "destinations": selected,
        "skipped": copy.deepcopy(prepared_state.get("skipped", [])),
        "result": result,
    }
    if not isinstance(initial_state["request_result"], dict):
        raise ValueError("The prepared request data is invalid. Please submit the request again.")
    workflow_started = time.perf_counter()
    final_state = _invoke_graph(initial_state)
    result = final_state.get("result", {
        "status": "failed", "stage": "workflow",
        "error": "The workflow completed without returning a result.", "messages": [],
    })
    add_workflow_timing(
        result, "complete",
        max(0.0, time.perf_counter() - workflow_started),
    )
    return result

_TRAVELLER_GRAPH = None


def run_travel_workflow(
    user_request: str,
    progress_callback: Optional[Callable[[str], None]] = None,
    expected_destination: Optional[str] = None,
    origin_city: Optional[str] = None,
    selected_themes: Optional[list[str]] = None,
    selected_destination: Optional[dict] = None,
    trip_details_override: Optional[dict] = None,
    use_mcp: bool = False,
    use_rag: bool = False,
    state_callback: Optional[Callable[[dict], None]] = None,
) -> dict:
    """Run the complete workflow through the shared compiled LangGraph."""
    workflow_started = time.perf_counter()
    final_state = _invoke_graph({
        "workflow_mode": "run", "user_request": user_request,
        "progress_callback": progress_callback, "state_callback": state_callback,
        "expected_destination": expected_destination, "origin_city": origin_city,
        "selected_themes": selected_themes or [],
        "selected_destination": selected_destination,
        "trip_details_override": trip_details_override,
        "use_mcp": bool(use_mcp), "use_rag": bool(use_rag),
    })
    result = final_state.get("result", {
        "status": "failed", "stage": "workflow",
        "error": "LangGraph completed without returning a workflow result.",
        "messages": [],
    })
    add_workflow_timing(
        result, "run",
        max(0.0, time.perf_counter() - workflow_started),
    )
    return result

