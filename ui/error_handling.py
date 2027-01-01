"""Stable, traveller-friendly error messages for the Streamlit interface."""
from __future__ import annotations
from typing import Any

def user_facing_error_message(*, stage: str | None = None, category: str | None = None, status: str | None = None) -> str:
    category_key=(category or "").strip().lower(); stage_key=(stage or "").strip().lower(); status_key=(status or "").strip().lower()
    category_messages={
      "timeout":"This step is taking longer than expected. Please try again. If the problem continues, try again a little later.",
      "sync_bridge_timeout":"The travel research service did not respond in time. Please try again shortly.",
      "server_startup":"The travel research service is temporarily unavailable. Please try again shortly.",
      "initialization":"Traveller.AI could not establish a connection to its research service. Please try again shortly.",
      "tool_discovery":"A required research capability is temporarily unavailable. Please try again later.",
      "connection":"Traveller.AI could not connect to a travel research service. Please check your connection and try again.",
      "tool_execution":"A travel research operation could not be completed. Please try again or adjust your destination.",
    }
    if category_key in category_messages: return category_messages[category_key]
    if status_key=="needs_clarification": return "A little more information is needed before Traveller.AI can continue."
    stage_messages={
      "input_validation":"Please review your travel details and submit the request again.",
      "travel_request":"Traveller.AI could not verify the travel request. Please check the destination and try again.",
      "destination_selection":"Please select a verified destination from the suggestions and try again.",
      "destination_preparation":"Traveller.AI could not prepare verified research locations for this destination. Please try another destination or try again later.",
      "destination_integrity":"The destination information could not be verified consistently. Research and itinerary generation were stopped for your protection.",
      "research":"Traveller.AI could not complete research for every required destination. No incomplete itinerary has been presented as complete.",
      "visitor_access_enrichment":"Some visitor-access information could not be retrieved. The available research has been retained, but unverified access will not be assumed.",
      "travel_knowledge":"Supplementary travel knowledge is temporarily unavailable. The itinerary can continue using the separately researched destination information.",
      "itinerary":"Traveller.AI could not create a reliable itinerary from the available research. Please try again later or adjust your request.",
      "routing":"The itinerary was created, but some route details could not be validated. Review the planning notes before relying on those transfers.",
      "workflow":"Traveller.AI could not complete this request. Please try again later.",
    }
    return stage_messages.get(stage_key,"Traveller.AI could not complete this step. Please try again. If the problem continues, try again later.")

def workflow_error_message(result: Any) -> str:
    if not isinstance(result,dict): return user_facing_error_message(stage="workflow")
    return user_facing_error_message(stage=result.get("failed_stage") or result.get("stage"),category=result.get("error_category"),status=result.get("status"))

def technical_error_summary(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"
