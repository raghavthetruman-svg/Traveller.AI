"""
Traveller.AI - Budget & Itinerary Planner Agent V2.8

Purpose:
1. Accept structured output from the Travel Request Agent.
2. Accept attraction and route information from the Travel Research Agent.
3. Use Sarvam AI to create a day-wise itinerary.
4. Ensure the itinerary uses only attractions supplied by the Research Agent.
5. Calculate a transparent suggested budget allocation.
6. Identify missing information and budget limitations.

Important:
- This version does not retrieve live hotel, flight, restaurant or ticket prices.
- Budget allocations are planning allowances, not verified market prices.
- Route times supplied by the Research Agent are estimates.
- Sequential route legs are calculated after the Planner selects the stop order.
"""

import json
import os
import re
import sys
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from sarvamai import SarvamAI


# ---------------------------------------------------------
# 1. PROJECT CONFIGURATION
# ---------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

load_dotenv(PROJECT_ROOT / ".env")

SARVAM_API_KEY = os.getenv("SARVAM_API_KEY")
SARVAM_MODEL = os.getenv("SARVAM_MODEL", "sarvam-105b")


# ---------------------------------------------------------
# 2. BUDGET ALLOCATION SETTINGS
# ---------------------------------------------------------

# These are initial planning proportions, not market price data.
DEFAULT_BUDGET_ALLOCATION = {
    "accommodation": 35,
    "food": 25,
    "local_transport": 20,
    "activities": 20
}


# ---------------------------------------------------------
# 3. SARVAM CLIENT
# ---------------------------------------------------------

def get_sarvam_client():

    if not SARVAM_API_KEY:
        raise ValueError(
            "SARVAM_API_KEY was not found in the project .env file."
        )

    return SarvamAI(
        api_subscription_key=SARVAM_API_KEY
    )


# ---------------------------------------------------------
# 4. EXTRACT VERIFIED DESTINATION INFORMATION
# ---------------------------------------------------------

def extract_verified_destinations(travel_request_result):

    """
    Extract only geographical entities verified by the
    Travel Request Intelligence Agent.
    """

    if not isinstance(travel_request_result, dict):
        raise ValueError("Travel request result must be a dictionary.")

    countries = []
    cities = []

    for country in travel_request_result.get("verified_countries", []):

        if (
            country.get("status") == "identified"
            and len(country.get("matches", [])) == 1
        ):
            match = country["matches"][0]

            countries.append({
                "name": match.get("name"),
                "country_code": match.get("country_code")
            })

    for city in travel_request_result.get("verified_cities", []):

        if city.get("status") == "identified":

            for match in city.get("matches", []):

                cities.append({
                    "name": match.get("name"),
                    "country_name": match.get("country_name"),
                    "country_code": match.get("country_code"),
                    "latitude": match.get("latitude"),
                    "longitude": match.get("longitude")
                })

    return {
        "countries": countries,
        "cities": cities
    }


# ---------------------------------------------------------
# 5. EXTRACT TRIP REQUIREMENTS
# ---------------------------------------------------------

def extract_trip_requirements(travel_request_result):

    details = travel_request_result.get("trip_details")

    if not isinstance(details, dict):
        raise ValueError(
            "Travel Request Agent result is missing trip_details."
        )

    duration = details.get("duration_days")

    if (
        isinstance(duration, bool)
        or not isinstance(duration, int)
        or duration <= 0
    ):
        raise ValueError(
            "A valid trip duration is required before planning."
        )

    return details


def assess_date_duration_consistency(trip_details):
    """Check whether explicit trip dates span the requested calendar days.

    Dates are treated as inclusive travel dates for an itinerary. A range from
    10 Sep through 17 Sep therefore covers eight calendar dates (seven nights).
    The function never silently changes the traveller's stated duration.
    """
    duration = trip_details.get("duration_days")
    start_raw = trip_details.get("start_date")
    end_raw = trip_details.get("end_date")
    if not start_raw or not end_raw:
        return {"status": "not_assessable", "inclusive_calendar_days": None,
                "nights": None, "note": "Exact start and end dates were not both supplied."}
    try:
        start = date.fromisoformat(str(start_raw))
        end = date.fromisoformat(str(end_raw))
    except ValueError:
        return {"status": "invalid_dates", "inclusive_calendar_days": None,
                "nights": None, "note": "The supplied travel dates are invalid; confirm them before finalising the itinerary."}
    if end < start:
        return {"status": "invalid_dates", "inclusive_calendar_days": None,
                "nights": None, "note": "The end date is earlier than the start date; confirm the travel dates."}
    nights = (end - start).days
    calendar_days = nights + 1
    if isinstance(duration, int) and not isinstance(duration, bool) and duration != calendar_days:
        note = (
            f"Date/duration mismatch: the requested duration is {duration} itinerary day(s), "
            f"but {start.isoformat()} through {end.isoformat()} covers {calendar_days} calendar "
            f"dates ({nights} night(s)). The Planner has retained the explicitly requested "
            "duration and has not silently added or removed a day. Confirm whether the trip "
            "should be counted as calendar days or nights."
        )
        return {"status": "needs_confirmation", "inclusive_calendar_days": calendar_days,
                "nights": nights, "note": note}
    return {"status": "consistent", "inclusive_calendar_days": calendar_days,
            "nights": nights, "note": "The requested duration matches the inclusive travel-date range."}


# ---------------------------------------------------------
# 5A. SCREEN RESEARCHED ATTRACTIONS FOR VISITOR ACCESS
# ---------------------------------------------------------

def screen_research_places(research_places):
    """Exclude clearly unsuitable places and flag uncertain access.

    Unknown access is not treated as permission to visit. Such places may
    remain as provisional candidates, but are visibly flagged for confirmation.
    """

    eligible = []
    excluded = []

    for original in research_places:

        place = dict(original)
        access = place.get("accessibility") or {}

        mode = str(
            access.get("visitor_access_mode", "unknown")
        ).strip().casefold()

        classification = str(
            access.get("classification", "")
        ).strip().casefold()

        combined = mode + " " + classification

        blocked = any(term in combined for term in (
            "restricted_or_permission_required",
            "closed",
            "private",
            "not_accessible",
            "inaccessible",
            "no_public_access"
        ))

        if blocked:
            excluded.append({
                "name": place.get("name"),
                "destination": place.get("research_destination"),
                "reason": (
                    access.get("confidence_note")
                    or mode
                    or classification
                )
            })
            continue

        # Access restricted to motor vehicles does not imply pedestrian
        # access is prohibited. Preserve it, but require an appropriate
        # mode check.
        if mode in {
            "unknown",
            "",
            "none",
            "mountain_access_unverified"
        }:
            place["planner_access_status"] = "needs_confirmation"
            place["planner_access_warning"] = (
                "Visitor access is not verified. Confirm the public entrance, "
                "trail/transport connection and seasonal availability before booking."
            )
        else:
            place["planner_access_status"] = "evidence_available"
            place["planner_access_warning"] = None

        eligible.append(place)

    # Preserve the Research Agent's visitor-usefulness ranking and its
    # destination grouping. Alphabetical sorting here previously discarded
    # the ranking before the LLM ever saw the candidates.
    return eligible, excluded


# ---------------------------------------------------------
# 6. PREPARE ATTRACTION INFORMATION
# ---------------------------------------------------------

def suggest_visit_duration(place):
    """Return a clearly-labelled category-based planning estimate, never a fact.

    Verified/official visit durations remain in estimated_activity_minutes.
    This separate field is only a rough scheduling aid and is omitted for
    mountain/hiking features whose duration depends on route and conditions.
    """
    tags = place.get("tags", {}) or {}
    tourism = str(tags.get("tourism", "")).casefold()
    historic = str(tags.get("historic", "")).casefold()
    leisure = str(tags.get("leisure", "")).casefold()
    natural = str(tags.get("natural", "")).casefold()
    amenity = str(tags.get("amenity", "")).casefold()
    building = str(tags.get("building", "")).casefold()
    historic = str(tags.get("historic", "")).casefold()
    category = str(place.get("category", "")).casefold()

    if natural in {"peak", "glacier", "ridge", "cliff"} or any(
        word in category for word in ("mountain", "hiking", "peak", "summit")
    ):
        return None
    if natural == "beach":
        return 90
    if amenity == "place_of_worship" or building in {
        "temple", "church", "cathedral", "mosque", "synagogue", "shrine"
    } or historic == "wayside_shrine":
        return 45
    if tourism in {"museum"} or "museum" in category:
        return 90
    if tourism in {"gallery"} or "gallery" in category:
        return 75
    if tourism in {"zoo", "aquarium", "theme_park"}:
        return 120
    if historic in {"castle", "archaeological_site", "ruins", "fort"}:
        return 75
    if historic in {"monument", "memorial", "city_gate"}:
        return 45
    if leisure in {"park", "garden"}:
        return 60
    if tourism == "viewpoint" or "viewpoint" in category:
        return 30
    if tourism in {"attraction", "artwork"}:
        return 45
    return None


def prepare_research_places(research_result):

    """
    Convert the Research Agent output into a compact list
    for the itinerary planner.
    """

    if not isinstance(research_result, dict):
        raise ValueError("Research result must be a dictionary.")

    places = research_result.get("results", [])

    if not isinstance(places, list) or not places:
        raise ValueError(
            "The Research Agent did not provide any attractions."
        )

    prepared_places = []

    for place in places:

        prepared_places.append({
            "name": place.get("name"),
            "category": place.get("category"),
            "feature_profile": place.get("feature_profile"),
            "feature_type": place.get("feature_type"),
            "research_destination": place.get(
                "research_destination_name",
                place.get("research_destination")
            ),
            "research_country_name": place.get("research_country_name"),
            "research_country_code": place.get("research_country_code"),
            "tags": place.get("tags", {}) or {},
            "latitude": place.get("latitude"),
            "longitude": place.get("longitude"),
            "straight_line_distance_km": (
                place.get("straight_line_distance_km")
            ),
            "suggested_mode": place.get("suggested_mode"),
            "recommended_time_minutes": (
                place.get("recommended_time_minutes")
            ),
            "travel_time_band": place.get("travel_time_band"),
            "accessibility": place.get("accessibility", {}),
            # Preserve the separate enrichment payload. V2.4 previously
            # discarded this field, so the Planner never actually received
            # the infrastructure evidence gathered by the enrichment agent.
            "visitor_access_enrichment": place.get(
                "visitor_access_enrichment", {}
            ),
            "planner_access_status": place.get(
                "planner_access_status",
                "needs_confirmation"
            ),
            "planner_access_warning": place.get(
                "planner_access_warning"
            )
        })

    return prepared_places


# ---------------------------------------------------------
# 7. CALCULATE BUDGET ALLOCATION
# ---------------------------------------------------------

def calculate_budget_allocation(trip_details):

    """
    Calculate a suggested allocation of the user's budget.

    This is a planning envelope, not an estimate of actual
    destination prices.
    """

    budget = trip_details.get("budget", {})

    amount = budget.get("amount")
    currency = budget.get("currency")
    basis = budget.get("basis")

    if amount is None or currency is None:

        return {
            "status": "budget_not_provided",
            "currency": None,
            "total_budget": None,
            "allocation_basis": None,
            "allocation": {},
            "note": (
                "The traveller has not provided a usable budget. "
                "No monetary allocation has been calculated."
            )
        }

    total_budget = float(amount)

    if basis == "per_person":

        travellers = trip_details.get("travellers", {})

        counts = [
            travellers.get("adults"),
            travellers.get("children"),
            travellers.get("infants")
        ]

        if any(
            count is None
            or isinstance(count, bool)
            or not isinstance(count, int)
            for count in counts
        ):

            return {
                "status": "total_budget_cannot_be_calculated",
                "currency": currency,
                "total_budget": None,
                "allocation_basis": "per_person",
                "allocation": {},
                "note": (
                    "The budget is per person, but the complete "
                    "traveller count is not known. Please confirm "
                    "all traveller categories before calculating "
                    "a group budget."
                )
            }

        total_travellers = sum(counts)

        if total_travellers <= 0:
            raise ValueError("At least one traveller is required.")

        total_budget *= total_travellers

    elif basis != "total":

        return {
            "status": "budget_basis_unclear",
            "currency": currency,
            "total_budget": None,
            "allocation_basis": basis,
            "allocation": {},
            "note": (
                "The budget basis is unclear. A total group "
                "budget cannot safely be calculated."
            )
        }

    allocation = {}

    for category, percentage in DEFAULT_BUDGET_ALLOCATION.items():

        allocated_amount = round(
            total_budget * percentage / 100,
            2
        )

        allocation[category] = {
            "percentage": percentage,
            "amount": allocated_amount
        }

    return {
        "status": "allocation_calculated",
        "currency": currency,
        "total_budget": round(total_budget, 2),
        "allocation_basis": "total_group_budget",
        "allocation": allocation,
        "note": (
            "These are suggested planning allowances only. "
            "They are not verified hotel, food, transport or "
            "activity prices. Flights, visas, insurance and "
            "other expenses are not separately included."
        )
    }


# ---------------------------------------------------------
# 8. BUILD THE SARVAM ITINERARY PROMPT
# ---------------------------------------------------------

def prepare_travel_knowledge_context(passages, max_passages=5,
                                     max_chars_per_passage=1200,
                                     max_total_chars=5000):
    """Return a bounded, JSON-safe list of supplementary RAG passages.

    RAG content is reference material only. It is not used to expand the
    verified attraction inventory or to establish prices, access or routes.
    """
    if not isinstance(passages, list):
        return []

    prepared = []
    total_chars = 0

    for item in passages[:max_passages]:
        if not isinstance(item, dict):
            continue

        content = item.get("content") or item.get("text")
        if not isinstance(content, str) or not content.strip():
            continue

        remaining = max_total_chars - total_chars
        if remaining <= 0:
            break

        content = content.strip()[:min(max_chars_per_passage, remaining)]
        if not content:
            continue

        title = item.get("source_title") or item.get("destination_name") or ""
        category = item.get("knowledge_category") or item.get("category") or ""
        source_url = item.get("source_url") or item.get("url") or ""

        prepared.append({
            "title": str(title)[:200] if title else None,
            "category": str(category)[:100] if category else None,
            "source_url": str(source_url)[:500] if source_url else None,
            "content": content
        })
        total_chars += len(content)

    return prepared



def build_itinerary_prompt(
    user_request,
    destinations,
    trip_details,
    research_places,
    selected_themes=None,
    travel_knowledge_context=None
):

    """
    Prepare verified inputs for Sarvam.

    The LLM plans the sequence. It must not invent attractions,
    prices or route durations.
    """

    planning_context = {
        "original_request": user_request,
        "verified_destinations": destinations,
        "trip_details": trip_details,
        "final_day_departure_plan": {
            "return_departure_city": trip_details.get("return_departure_city"),
            "return_departure_time": trip_details.get("return_departure_time") or "16:00",
            "return_departure_time_source": trip_details.get("return_departure_time_source", "default_assumption" if not trip_details.get("return_departure_time") else "traveller_supplied"),
            "return_departure_point": trip_details.get("return_departure_point"),
            "return_departure_point_type": trip_details.get("return_departure_point_type"),
            "return_departure_transfer_minutes": trip_details.get("return_departure_transfer_minutes"),
        },
        "selected_themes": list(selected_themes or []),
        "theme_selection_mode": "balanced" if not selected_themes else "personalised",
        "available_attractions": research_places
    }

    rag_context = prepare_travel_knowledge_context(travel_knowledge_context)
    if rag_context:
        planning_context["supplementary_travel_knowledge"] = rag_context

    system_prompt = """
You are the Budget and Itinerary Planner Agent of Traveller.AI.

Your task is to create a realistic, day-wise travel itinerary
using only the supplied verified destinations and attractions.

Return ONLY one valid JSON object.

Use this exact structure:

{
    "trip_title": "A suitable trip title",
    "planning_summary": "A short summary of the plan",
    "days": [
        {
            "day": 1,
            "theme": "Arrival and city exploration",
            "activities": [
                {
                    "place_name": "Exact attraction name from input",
                    "destination": "Lucerne",
                    "time_of_day": "Morning",
                    "start_time": "09:00",
                    "end_time": "10:30",
                    "activity_description": "What the traveller can do",
                    "transport_mode": "walking",
                    "travel_time_from_base_minutes": 10,
                    "accessibility_note": "Access unverified",
                    "planned_duration_minutes": 60
                }
            ],
            "daily_notes": "Useful planning information"
        }
    ],
    "planning_warnings": [
        "Any missing information or planning limitation"
    ]
}

THEME GUIDANCE:
- If selected_themes is non-empty, give those themes meaningful priority when choosing and arranging attractions, while using only the supplied available_attractions.
- A place should only be treated as a theme match when its supplied category/tags or name provide reasonable evidence.
- If selected_themes is empty, create a balanced itinerary with variety across the available inventory; do not invent a preference.
- Themes guide selection and sequencing; they do not override destination identity, access evidence, budget, date, safety or route constraints.

SUPPLEMENTARY RAG KNOWLEDGE:
- supplementary_travel_knowledge, when present, is background/reference material only.
- It may help with general cultural context, practical planning considerations or explanatory wording.
- It may be outdated, incomplete or only loosely relevant. Use it cautiously and do not present it as current verified information.
- It must NEVER add an attraction, restaurant, hotel, activity, opening hour, ticket price, reservation, route, travel time, visitor-access claim or transport connection.
- The only attractions that may be scheduled are those in available_attractions. The supplied research and visitor-access evidence remain authoritative for attraction identity, destination, access and route details.
- Never let RAG content override the traveller's dates, duration, budget, dietary preferences or other explicit requirements.
- If supplementary knowledge conflicts with verified research or the trip request, ignore the RAG content.
- If a passage is irrelevant or uncertain, do not use it.

STRICT RULES:

1. Create exactly the requested number of itinerary days.
2. Use only attraction names present in available_attractions.
3. Preserve attraction names exactly as supplied.
4. Every attraction has a research_destination. Use it to keep
   attractions in the correct city/area.
5. Never place a Lucerne-researched attraction in an Interlaken day,
   or vice versa. Do not infer that nearby cities are interchangeable.
6. Include a "destination" field for each day, using the exact
   researched destination name.
7. Include the matching "destination" field for every activity.
8. Do not invent additional attractions, restaurants or hotels.
9. Do not invent opening hours, ticket prices or reservations.
10. Do not invent travel times between two attractions.
11. Supplied route times are measured from that attraction's
    research base, not from a hotel or the previous stop.
12. Use the supplied suggested transport mode.
13. Use the supplied OSM visitor-access classification and evidence.
14. If access is unverified, explicitly say so.
15. A driving route to an attraction coordinate does NOT prove that a car can reach the visitor entrance, summit or parking area.
16. If hiking/trail indicators are present, do not describe the attraction as directly car-accessible.
17. A cable-car/railway tag on the attraction itself does not prove a connection from the city or another attraction.
18. Do not claim that driving reaches a mountain summit.
19. Plan a balanced day with usually TWO or THREE substantial attractions when the researched inventory and practical travel burden support them. Do not impose a two-attraction cap. A fourth item is acceptable only when it is genuinely light, nearby and does not make the day rushed. A strenuous excursion, long transfer, uncertain access or substantial travel day should remain lighter. Prefer a useful, varied day over leaving it sparse merely to obey an arbitrary count.
20. Prefer attractions with stronger visitor-access evidence. Treat unknown access as provisional and clearly flag it for confirmation; do not build a day around several unverified mountain or remote sites.
20A. Each attraction may include visitor_access_enrichment.nearby_infrastructure. Use this only as nearby mapped evidence. A nearby station, bus stop, path, parking area, cableway or entrance does NOT prove that it serves the attraction or provides a continuous public visitor route. Never change visitor access to verified based only on proximity.
20B. When nearby infrastructure evidence is present, mention the closest relevant feature and its approximate distance only as a lead to verify. If no evidence is present or lookup failed, say access remains unverified; do not infer that access is impossible.
21. Do not combine strenuous hikes or remote mountain sites with multiple other substantial attractions on the same day.
22. Keep each day within one researched destination. If a transfer between cities is needed, leave that day primarily for the transfer and nearby light activities.
23. If activity duration is unknown, do not invent a duration; keep the day lighter and flag the missing information.
23A. The destination field on each day is authoritative. Every activity on that day must belong to that exact researched destination.
23B. Do not change a day's destination merely to accommodate an attraction from another city. Omit the mismatched attraction instead.
23C. The final day is a checkout/departure day by default. Never schedule remote mountains, hikes or long-distance excursions on the final day.
23D. Keep route-only travel modest. Do not combine attractions whose supplied research-base travel estimates indicate long or remote journeys.
23E. The final day should be a light shopping and city-lookaround day in the final researched hub, ONLY when final_day_departure_plan contains a valid return departure city, HH:MM departure time (use 16:00 local time when the traveller omitted it), named airport/station, point type and traveller-supplied transfer duration. The 16:00 default is an assumption and must be disclosed; it does not fill in any other missing departure detail. The departure city must exactly match the final day's researched destination (case-insensitive). Otherwise leave the final day clear and explain which departure details are missing.
23E(a). Prioritise the best-known/prominent shopping venue or shopping area represented in available_attractions for the final hub, then nearby researched cafés/restaurants and genuinely light city lookarounds. Use only named researched places; do not invent a shopping district or claim a venue is famous unless the supplied research supports that description. Keep the route compact and avoid remote or strenuous attractions.
23E(i). Sightseeing and shopping must END no later than three hours before the return departure time, regardless of whether the departure point is an airport or station. Therefore, when no departure time was supplied, the assumed 16:00 departure creates a firm 13:00 sightseeing cutoff. When an explicit departure time was supplied, calculate the cutoff as departure time minus 3 hours. After that cutoff, the traveller should begin the return transfer. The traveller-supplied transfer duration is displayed as an estimate and is not subtracted a second time from the sightseeing cutoff. Keep the morning experience to a maximum of 4 hours, starting no earlier than 08:00; if less than 60 minutes is available, leave the final day clear.
23E(ii). Use only researched available_attractions whose OSM tags identify a shopping venue (shop=mall/department_store/marketplace/shopping_centre/clothes/books/gift/general/supermarket) or a café/restaurant (amenity=cafe/restaurant/food_court). Do not invent a shopping district, café or restaurant.
23E(iii). Do not infer the hotel-to-shopping or shopping-to-departure-point journey. The transfer duration is a traveller-supplied estimate, not a live route calculation. In daily_notes, state the exact sightseeing cutoff and tell the traveller to stop sightseeing and begin the return transfer at that time. Clearly identify whether 16:00 is an assumed departure or the departure time was traveller-supplied.
23J. Provide a chronological daily schedule. For each attraction, include start_time and end_time in 24-hour HH:MM format and a planned_duration_minutes value. These are itinerary planning estimates unless an explicit trusted source is supplied; never describe them as verified opening hours or official visit durations. Include realistic meal/rest gaps in daily_notes or schedule_blocks, without inventing named restaurants. Avoid overlapping activity times. On the final day, every activity must end at or before the calculated three-hour-before-departure cutoff.
23F. Group each researched city into one continuous block of days. Do not alternate between cities after a transfer has taken place.
23G. When changing cities, make the transfer day primarily a transfer day. Only include a nearby, light activity when it is clearly practical and does not depend on an unverified mountain access route.
23H. Do not fill several days with similar mountain/peak/natural-feature attractions. Prefer a varied itinerary with city, heritage, cultural, nature and flexible/rest time where the researched inventory supports them.
23I. When the researched inventory contains them, prioritise museums, historic landmarks, galleries, parks/gardens and other visitor-oriented city attractions before remote peaks. Do not treat a route to a mountain coordinate as a visitor route.
24. Distribute attractions sensibly across trip days. Group days by destination rather than mixing unrelated research areas. Use the strongest visitor-oriented cultural/city candidates first; do not fill days simply because an attraction is nearby.
25. Do not overload a single day.
26. Leave some time for meals, rest and flexible exploration.
27. If the trip is short, prioritise the most practical attractions.
28. Use the traveller's stated dietary and other preferences.
29. Do not assume flights, hotels or transport are included in the budget unless explicitly stated.
30. If origin city or dates are missing, do not invent them.
31. Do not invent costs or currency conversions.
32. Do not state that the budget has or has not been allocated; the Planner calculates the suggested allocation separately.
33. Do not invent actual accommodation, food, transport or activity prices.
34. Return JSON only, without Markdown fences or explanations.
"""

    user_prompt = (
        "Create the itinerary using this information:\n\n"
        + json.dumps(
            planning_context,
            indent=2,
            ensure_ascii=False
        )
    )

    return system_prompt, user_prompt


# ---------------------------------------------------------
# 9. PARSE SARVAM JSON
# ---------------------------------------------------------

def parse_llm_json(raw_response):

    cleaned = raw_response.strip()

    cleaned = re.sub(
        r"^```(?:json)?\s*",
        "",
        cleaned,
        flags=re.IGNORECASE
    )

    cleaned = re.sub(
        r"\s*```$",
        "",
        cleaned
    )

    try:
        return json.loads(cleaned)

    except json.JSONDecodeError:

        decoder = json.JSONDecoder()

        for index, character in enumerate(cleaned):

            if character == "{":

                try:
                    result, _ = decoder.raw_decode(
                        cleaned[index:]
                    )
                    return result

                except json.JSONDecodeError:
                    continue

        raise ValueError(
            "Unable to parse the itinerary JSON returned by Sarvam."
        )


# ---------------------------------------------------------
# 10. VALIDATE THE GENERATED ITINERARY
# ---------------------------------------------------------

def _final_day_shopping_window(trip_details, day_destination):
    """Return the final-day shopping window and firm transfer-start cutoff.

    The sightseeing cutoff is always three hours before departure. If the
    traveller omitted the departure time, the 16:00 default gives a 13:00
    cutoff. Transfer duration is displayed as a traveller estimate after the
    cutoff; it is not deducted again from the three-hour rule.
    """
    details = trip_details if isinstance(trip_details, dict) else {}
    city = details.get("return_departure_city")
    supplied_time = details.get("return_departure_time")
    time_text = supplied_time or "16:00"
    point = details.get("return_departure_point")
    point_type = details.get("return_departure_point_type")
    transfer = details.get("return_departure_transfer_minutes")

    if not all(isinstance(value, str) and value.strip() for value in (city, time_text, point)):
        return None
    if point_type not in {"airport", "station"}:
        return None
    if not isinstance(transfer, int) or isinstance(transfer, bool) or not 0 <= transfer <= 360:
        return None
    if not isinstance(day_destination, str) or city.strip().casefold() != day_destination.strip().casefold():
        return None
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", time_text.strip()):
        return None

    departure_minutes = int(time_text[:2]) * 60 + int(time_text[3:])
    cutoff_minutes = departure_minutes - 180
    if cutoff_minutes < 9 * 60:
        return None
    available = min(240, cutoff_minutes - 8 * 60)
    if available < 60:
        return None
    cutoff_text = f"{cutoff_minutes // 60:02d}:{cutoff_minutes % 60:02d}"
    return {
        "available_minutes": available,
        "transfer_minutes": transfer,
        "checkin_buffer_minutes": 180,
        "departure_time": time_text.strip(),
        "departure_time_source": details.get("return_departure_time_source", "default_assumption" if not supplied_time else "traveller_supplied"),
        "departure_point": point.strip(),
        "departure_point_type": point_type,
        "sightseeing_cutoff_time": cutoff_text,
        "transfer_start_time": cutoff_text,
    }


def _is_final_day_shopping_or_cafe(place):
    tags = place.get("tags") or {}
    shop = str(tags.get("shop") or "").casefold()
    amenity = str(tags.get("amenity") or "").casefold()
    return shop in {"mall", "department_store", "marketplace", "shopping_centre", "clothes", "books", "gift", "general", "supermarket"} or amenity in {"cafe", "restaurant", "food_court"}


def validate_itinerary(
    itinerary,
    duration_days,
    research_places,
    trip_details=None
):
    """Validate LLM output against the researched attraction inventory."""

    if not isinstance(itinerary, dict):
        raise ValueError("The itinerary must be a JSON object.")

    days = itinerary.get("days")

    if not isinstance(days, list):
        raise ValueError("The itinerary is missing its days list.")

    if len(days) != duration_days:
        raise ValueError(
            f"Expected {duration_days} days, but Sarvam generated {len(days)}."
        )

    allowed_places = {
        place["name"].casefold(): place
        for place in research_places
        if isinstance(place.get("name"), str)
    }

    validated_days = []
    used_places = set()
    duplicate_places = []

    warnings = itinerary.get("planning_warnings", [])

    if not isinstance(warnings, list):
        warnings = []

    warnings = [
        item for item in warnings
        if isinstance(item, str)
    ]

    for expected_day, day in enumerate(days, start=1):

        if not isinstance(day, dict):
            raise ValueError("An itinerary day has an invalid format.")

        raw_activities = day.get("activities", [])

        if not isinstance(raw_activities, list):
            raw_activities = []

        # The LLM's declared day destination is the anchor when it matches
        # a destination represented in the research inventory. Do not infer
        # the day destination solely from its attractions: that allowed a
        # one-attraction day to silently change cities (the Day 7 bug).
        known_destinations = {
            str(place.get("research_destination")).casefold():
            place.get("research_destination")
            for place in research_places
            if place.get("research_destination")
        }

        declared_destination = day.get("destination")
        day_destination = None

        if isinstance(declared_destination, str) and declared_destination.strip():
            declared_key = declared_destination.strip().casefold()
            day_destination = known_destinations.get(declared_key)

        # Older/model responses may omit the day destination. Only in that
        # case infer it from the majority of valid researched activities.
        if day_destination is None:
            destination_counts = {}

            for activity in raw_activities:
                if not isinstance(activity, dict):
                    continue

                name = activity.get("place_name")
                match = (
                    allowed_places.get(name.casefold())
                    if isinstance(name, str)
                    else None
                )
                if match and match.get("research_destination"):
                    destination = match["research_destination"]
                    destination_counts[destination] = (
                        destination_counts.get(destination, 0) + 1
                    )

            if destination_counts:
                day_destination = max(
                    destination_counts,
                    key=destination_counts.get
                )

        if (
            isinstance(declared_destination, str)
            and declared_destination.strip()
            and day_destination is None
        ):
            warnings.append(
                f"Day {expected_day}: declared destination "
                f"{declared_destination!r} does not match any researched destination."
            )

        validated_activities = []

        final_day_window = (
            _final_day_shopping_window(trip_details, day_destination)
            if expected_day == duration_days else None
        )
        if expected_day == duration_days and raw_activities and final_day_window is None:
            omitted_names = [item.get("place_name") for item in raw_activities if isinstance(item, dict) and item.get("place_name")]
            if omitted_names:
                warnings.append(
                    "Final day reserved for checkout/departure. Shopping/café activities were removed because the required departure details, city match or safe time window were not confirmed: "
                    + ", ".join(str(name) for name in omitted_names)
                )
            raw_activities = []
        elif expected_day == duration_days and raw_activities:
            # Final-day activities are limited to researched retail/food venues and the computed window.
            safe_final = []
            used_minutes = 0
            for item in raw_activities:
                name = item.get("place_name") if isinstance(item, dict) else None
                match = allowed_places.get(name.casefold()) if isinstance(name, str) else None
                if not match or not _is_final_day_shopping_or_cafe(match):
                    warnings.append(f"Final day: {name or 'An activity'} was removed because it is not a researched shopping/café venue.")
                    continue
                planned = item.get("planned_duration_minutes")
                if isinstance(planned, bool) or not isinstance(planned, int) or planned <= 0:
                    warnings.append(f"Final day: {name} was removed because no valid planned duration was supplied.")
                    continue
                start_text = item.get("start_time")
                end_text = item.get("end_time")
                time_pattern = r"(?:[01]\d|2[0-3]):[0-5]\d"
                if not (isinstance(start_text, str) and re.fullmatch(time_pattern, start_text)
                        and isinstance(end_text, str) and re.fullmatch(time_pattern, end_text)):
                    warnings.append(f"Final day: {name} was removed because its start/end schedule is missing or invalid.")
                    continue
                start_minutes = int(start_text[:2]) * 60 + int(start_text[3:])
                end_minutes = int(end_text[:2]) * 60 + int(end_text[3:])
                cutoff_minutes = int(final_day_window["sightseeing_cutoff_time"][:2]) * 60 + int(final_day_window["sightseeing_cutoff_time"][3:])
                if end_minutes <= start_minutes or end_minutes > cutoff_minutes:
                    warnings.append(f"Final day: {name} was removed because it ends after the {final_day_window['sightseeing_cutoff_time']} sightseeing cutoff or has an invalid time range.")
                    continue
                if used_minutes + planned > final_day_window["available_minutes"]:
                    warnings.append(f"Final day: {name} was removed because it would exceed the safe shopping window.")
                    continue
                safe_final.append(item)
                used_minutes += planned
            raw_activities = safe_final
            if raw_activities:
                warnings.append(
                    f"Final-day sightseeing ends by {final_day_window['sightseeing_cutoff_time']}. Begin the return transfer then. The {final_day_window['transfer_minutes']}-minute transfer is traveller-estimated, not live-routed. Departure is {final_day_window['departure_time']} ({'assumed' if final_day_window['departure_time_source'] == 'default_assumption' else 'traveller-supplied'})."
                )

        for activity in raw_activities:

            if not isinstance(activity, dict):
                continue

            place_name = activity.get("place_name")

            if not isinstance(place_name, str):
                continue

            matching_place = allowed_places.get(place_name.casefold())

            if matching_place is None:
                continue

            exact_name = matching_place["name"]
            exact_destination = matching_place.get("research_destination")

            if (
                day_destination
                and exact_destination
                and exact_destination != day_destination
            ):
                warnings.append(
                    f"Day {expected_day}: {exact_name} was removed because it belongs to "
                    f"{exact_destination}, while this day is assigned to {day_destination}."
                )
                continue

            access_data = matching_place.get("accessibility", {}) or {}

            access_mode = str(
                access_data.get("visitor_access_mode", "unknown")
            ).casefold()

            classification = str(
                access_data.get("classification", "")
            ).casefold()

            blocked_terms = (
                "restricted_or_permission_required",
                "closed",
                "private",
                "not_accessible",
                "inaccessible",
                "no_public_access"
            )

            if any(
                term in access_mode or term in classification
                for term in blocked_terms
            ):
                warnings.append(
                    f"{exact_name} was removed because visitor access is restricted or unsuitable."
                )
                continue

            place_identity = (
                str(exact_destination or "").casefold(),
                exact_name.casefold()
            )

            if place_identity in used_places:
                duplicate_places.append({
                    "place_name": exact_name,
                    "destination": exact_destination,
                    "day": expected_day
                })
                continue

            # Keep a firm upper bound to prevent overload, but allow the
            # prompt to plan the normal 2-3 substantial stops it recommends.
            if len(validated_activities) >= 3:
                warnings.append(
                    f"Day {expected_day}: {exact_name} was omitted because the maximum "
                    "of three substantial attractions was reached."
                )
                continue

            used_places.add(place_identity)

            planner_access_status = matching_place.get(
                "planner_access_status",
                "needs_confirmation"
            )

            access_warning = matching_place.get(
                "planner_access_warning"
            )

            if planner_access_status != "evidence_available":
                warnings.append(
                    f"Visitor access for {exact_name} is unverified; confirm public access, "
                    f"the actual visitor route and seasonal availability before including it."
                )

            enrichment = matching_place.get("visitor_access_enrichment", {}) or {}
            nearby_features = enrichment.get("nearby_infrastructure", []) or []
            nearest_features = [
                {
                    "name": feature.get("name"),
                    "category": feature.get("category"),
                    "distance_metres": feature.get("distance_metres")
                }
                for feature in nearby_features[:5]
                if isinstance(feature, dict)
            ]

            validated_activities.append({
                "place_name": exact_name,
                "destination": exact_destination,
                "category": matching_place.get("category"),
                "time_of_day": activity.get("time_of_day"),
                "start_time": activity.get("start_time") if isinstance(activity.get("start_time"), str) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", activity.get("start_time")) else None,
                "end_time": activity.get("end_time") if isinstance(activity.get("end_time"), str) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", activity.get("end_time")) else None,
                "activity_description": activity.get(
                    "activity_description",
                    ""
                ),
                "transport_mode": matching_place.get("suggested_mode"),
                "travel_time_from_base_minutes": matching_place.get(
                    "recommended_time_minutes"
                ),
                "accessibility_note": access_data.get(
                    "classification",
                    "Access unverified"
                ),
                "visitor_access_mode": access_data.get(
                    "visitor_access_mode",
                    "unknown"
                ),
                "accessibility_evidence": access_data.get(
                    "evidence",
                    []
                ),
                "accessibility_confidence_note": access_data.get(
                    "confidence_note",
                    "OSM access evidence is incomplete; verify the visitor route locally."
                ),
                "visitor_access_enrichment": enrichment,
                "nearby_infrastructure_evidence": nearest_features,
                "planner_access_status": planner_access_status,
                "planner_access_warning": access_warning,
                # Research Agent's recommended_time_minutes is a travel
                # estimate from the research base, not on-site duration.
                # Keep activity duration unknown unless a separate verified
                # duration field is supplied by a trusted source.
                "estimated_activity_minutes": matching_place.get(
                    "estimated_activity_minutes"
                ),
                "planned_duration_minutes": (
                    activity.get("planned_duration_minutes")
                    if isinstance(activity.get("planned_duration_minutes"), int)
                    and not isinstance(activity.get("planned_duration_minutes"), bool)
                    and 1 <= activity.get("planned_duration_minutes") <= 600
                    else None
                ),
                "suggested_visit_duration_minutes": matching_place.get(
                    "suggested_visit_duration_minutes"
                ),
                "visit_duration_status": (
                    "verified_or_source_supplied" if matching_place.get("estimated_activity_minutes") is not None
                    else "category_based_planning_estimate" if matching_place.get("suggested_visit_duration_minutes") is not None
                    else "unknown"
                ),
                "visit_duration_note": (
                    "Planning estimate based on attraction category; not an official or verified visit duration."
                    if matching_place.get("estimated_activity_minutes") is None
                    and matching_place.get("suggested_visit_duration_minutes") is not None
                    else None
                )
            })

        # Preserve the anchored day destination even when all mismatched
        # activities were removed. Never relabel the day based on the
        # first remaining attraction.
        verified_day_destination = day_destination

        daily_notes = day.get("daily_notes", "") or ""
        final_day_plan = None
        if expected_day == duration_days:
            final_day_plan = _final_day_shopping_window(trip_details, verified_day_destination)
            if final_day_plan:
                cutoff = final_day_plan["sightseeing_cutoff_time"]
                assumption_text = " (16:00 is the default planning assumption)" if final_day_plan["departure_time_source"] == "default_assumption" else ""
                transfer_note = (
                    f"Stop sightseeing by {cutoff} and begin the return transfer to "
                    f"{final_day_plan['departure_point']} ({final_day_plan['departure_point_type']}). "
                    f"Departure is {final_day_plan['departure_time']}{assumption_text}. "
                    f"The {final_day_plan['transfer_minutes']}-minute transfer is traveller-estimated, not live-routed."
                )
                if transfer_note not in daily_notes:
                    daily_notes = (daily_notes + " " + transfer_note).strip()
            elif not validated_activities:
                missing = []
                details = trip_details if isinstance(trip_details, dict) else {}
                if not details.get("return_departure_city"):
                    missing.append("final departure city")
                if not details.get("return_departure_point"):
                    missing.append("airport/station name")
                if details.get("return_departure_point_type") not in {"airport", "station"}:
                    missing.append("airport/station type")
                if details.get("return_departure_transfer_minutes") is None:
                    missing.append("estimated transfer duration")
                if missing:
                    warnings.append("Final-day shopping was not scheduled because these details are missing: " + ", ".join(missing) + ". The day remains reserved for checkout and departure.")

        validated_days.append({
            "day": expected_day,
            "destination": verified_day_destination,
            "theme": day.get("theme", f"Day {expected_day}"),
            "activities": validated_activities,
            "daily_notes": daily_notes,
            "final_day_departure_plan": final_day_plan if expected_day == duration_days else None,
        })

    unused_places = []

    for place in research_places:

        identity = (
            str(place.get("research_destination") or "").casefold(),
            str(place.get("name") or "").casefold()
        )

        if identity not in used_places:
            unused_places.append(place.get("name"))

    if unused_places:
        warnings.append(
            "Some discovered attractions were not included: "
            + ", ".join(str(x) for x in unused_places if x)
        )

    if duplicate_places:

        descriptions = [
            (
                f"{item['place_name']} ({item['destination']}) on Day {item['day']}"
                if item.get("destination")
                else f"{item['place_name']} on Day {item['day']}"
            )
            for item in duplicate_places
        ]

        warnings.append(
            "Repeated attraction selections were removed: "
            + "; ".join(descriptions)
        )

    warnings = list(dict.fromkeys(warnings))

    return {
        "trip_title": itinerary.get(
            "trip_title",
            "Traveller.AI Trip Plan"
        ),
        "planning_summary": itinerary.get("planning_summary", ""),
        "days": validated_days,
        "planning_warnings": warnings,
        "duplicate_activities_removed": len(duplicate_places)
    }


# ---------------------------------------------------------
# 10A. NORMALISE PLANNING WARNINGS
# ---------------------------------------------------------

def normalise_planning_warnings(warnings, budget_allocation):
    """Remove LLM budget statements that contradict the calculated allocation."""

    if not isinstance(warnings, list):
        warnings = []

    cleaned = []

    allocation_calculated = (
        isinstance(budget_allocation, dict)
        and budget_allocation.get("status") == "allocation_calculated"
        and bool(budget_allocation.get("allocation"))
    )

    contradictory_budget_patterns = (
        r"budget.*not allocated",
        r"not allocated.*budget",
        r"budget.*not been allocated",
        r"allocation.*not calculated",
        r"no budget allocation",
        r"budget.*not allocated to specific items",
        r"budget.*not broken down",
        r"budget.*not broken down",
        r"allocation.*not available",
        r"no monetary allocation",
        r"no specific allocations? (?:are|were|have been) made",
        r"no specific budget allocations?",
        r"budget.{0,80}not allocated",
        r"budget.{0,80}no allocation",
        r"no costs? (?:have been|were|are) allocated or priced",
        r"no costs? (?:have been|were) allocated",
        r"costs? (?:have been|were) not allocated or priced",
        r"budget.{0,100}no costs? (?:have been|were) allocated",
    )

    for warning in warnings:

        if not isinstance(warning, str):
            continue

        text = warning.strip()

        if not text:
            continue

        if allocation_calculated and any(
            re.search(pattern, text, flags=re.IGNORECASE)
            for pattern in contradictory_budget_patterns
        ):
            continue

        if text not in cleaned:
            cleaned.append(text)

    return cleaned


# ---------------------------------------------------------
# 11. MAIN BUDGET & ITINERARY PLANNER
# ---------------------------------------------------------

def create_travel_plan(
    travel_request_result,
    research_result,
    selected_themes=None,
    travel_knowledge_context=None
):

    """
    Main public function.

    Inputs:
    - Output dictionary from analyse_travel_request()
    - Output dictionary from research_nearby_places()

    Output:
    - Validated day-wise itinerary
    - Suggested budget allocation
    - Planning warnings
    """

    print("\n" + "=" * 70)
    print("TRAVELLER.AI - BUDGET & ITINERARY PLANNER V2.8")
    print("=" * 70)

    # Step 0: Require complete research coverage before planning.
    # A partial multi-city result must not be presented as a complete trip.
    research_status = research_result.get("research_status")

    if research_status in {"partial", "failed"}:

        failed = research_result.get("failed_destinations", [])

        failed_names = [
            item.get("display_name") or item.get("name") or "Unknown"
            for item in failed
            if isinstance(item, dict)
        ]

        raise ValueError(
            "Itinerary generation stopped because destination research "
            f"is {research_status}. Successfully researched: "
            f"{research_result.get('destinations_researched', 0)}; "
            f"failed: {research_result.get('destinations_failed', 0)}. "
            f"Failed destinations: {', '.join(failed_names) or 'not specified'}. "
            "Retry the failed destination research before generating a "
            "complete itinerary."
        )

    if research_status == "completed":

        requested = research_result.get("destinations_requested")
        researched = research_result.get("destinations_researched")
        failed_count = research_result.get("destinations_failed", 0)

        if (
            isinstance(requested, int)
            and isinstance(researched, int)
            and (requested != researched or failed_count != 0)
        ):
            raise ValueError(
                "Research coverage counts are inconsistent. "
                "The Planner will not generate an itinerary."
            )

    # Step 1: Verify input data.
    if travel_request_result.get("status") not in {
        "identified",
        "partially_identified"
    }:
        raise ValueError(
            "The travel request does not have sufficiently "
            "identified geographical destinations."
        )

    # Step 2: Extract verified destinations and requirements.
    destinations = extract_verified_destinations(
        travel_request_result
    )

    trip_details = extract_trip_requirements(
        travel_request_result
    )

    date_preflight = assess_date_duration_consistency(trip_details)
    if date_preflight.get("status") in {"needs_confirmation", "invalid_dates"}:
        raise ValueError(
            "Travel dates and duration need clarification before itinerary generation: "
            + date_preflight.get("note", "Please confirm the dates and duration.")
        )

    # A supplied budget must explicitly state its basis. Never infer it.
    budget_input = trip_details.get("budget", {})

    if (
        budget_input.get("amount") is not None
        and budget_input.get("basis") not in {"total", "per_person"}
    ):
        raise ValueError(
            "Budget clarification required: ask the traveller whether "
            "the entered amount is the total group budget or the budget "
            "per person. Do not generate a budget allocation until confirmed."
        )

    if (
        budget_input.get("amount") is not None
        and budget_input.get("basis") == "per_person"
    ):

        traveller_input = trip_details.get("travellers", {})

        missing_categories = [
            label
            for key, label in (
                ("adults", "adults"),
                ("children", "children"),
                ("infants", "infants")
            )
            if traveller_input.get(key) is None
        ]

        if missing_categories:
            raise ValueError(
                "Traveller-count clarification required for a per-person budget. "
                "Please confirm adults, children and infants; enter zero for "
                "categories with none. Missing: "
                + ", ".join(missing_categories)
            )

    # Step 2A (V3.6): assess source-attributed evidence and prepare only
    # fully verified iconic candidates for the same planner inventory as POIs.
    # The current discovery/enrichment providers do not create the required
    # independent verification records, so candidates remain excluded unless
    # a trusted upstream source explicitly supplies them.
    from agents.iconic_candidate_eligibility import (
        evaluate_iconic_candidate_eligibility,
        prepare_eligible_iconic_places,
    )
    iconic_candidate_eligibility = evaluate_iconic_candidate_eligibility(
        research_result,
        trip_start_date=trip_details.get("start_date"),
        trip_end_date=trip_details.get("end_date"),
    )
    eligible_iconic_places = prepare_eligible_iconic_places(
        iconic_candidate_eligibility, research_result
    )

    # Step 3: Prepare ordinary researched attractions, then append only
    # evidence-eligible iconic candidates. Keep ordinary POI behaviour intact.
    ordinary_results = research_result.get("results", [])
    if isinstance(ordinary_results, list) and ordinary_results:
        research_places = prepare_research_places(research_result)
    else:
        research_places = []
    existing_keys = set()
    for place in research_places:
        qid = place.get("wikidata_id") or place.get("wikidata_qid")
        if qid:
            existing_keys.add("wikidata:" + str(qid).strip().upper())
        else:
            name = re.sub(r"\s+", " ", str(place.get("name") or "").strip()).casefold()
            existing_keys.add("name:" + name)
    for place in eligible_iconic_places:
        qid = place.get("iconic_candidate_id")
        name_key = "name:" + re.sub(r"\s+", " ", str(place.get("name") or "").strip()).casefold()
        if qid in existing_keys or name_key in existing_keys:
            continue
        research_places.append(place)
        existing_keys.add(qid)
        existing_keys.add(name_key)

    research_places, excluded_attractions = screen_research_places(
        research_places
    )

    if not research_places:
        raise ValueError(
            "No attractions remain after screening for clearly restricted, "
            "closed or private visitor access. Review the Research Agent output "
            "before generating an itinerary."
        )

    selected_themes = [str(theme).strip() for theme in (selected_themes or []) if str(theme).strip()]
    print("Selected themes:", ", ".join(selected_themes) if selected_themes else "Balanced itinerary")
    print("Trip duration:", trip_details["duration_days"], "days")
    print("Eligible attractions:", len(research_places))
    print("Excluded attractions:", len(excluded_attractions))

    # Step 4: Calculate a suggested budget allocation.
    budget_allocation = calculate_budget_allocation(
        trip_details
    )

    # Step 5: Prepare the LLM prompt.
    system_prompt, user_prompt = build_itinerary_prompt(
        travel_request_result.get("original_request", ""),
        destinations,
        trip_details,
        research_places,
        selected_themes=selected_themes,
        travel_knowledge_context=travel_knowledge_context
    )

    # Step 6: Generate itinerary using Sarvam.
    print("\nGenerating the day-wise itinerary using Sarvam AI...")

    client = get_sarvam_client()

    response = client.chat.completions_v2(
        model=SARVAM_MODEL,
        messages=[
            {
                "role": "system",
                "content": system_prompt
            },
            {
                "role": "user",
                "content": user_prompt
            }
        ],
        temperature=0.2,
        max_tokens=4000,
        reasoning_effort="none"
    )

    # Read the visible response and retain diagnostic metadata if the
    # model still fails to return an itinerary.
    raw_response = response.choices[0].message.content

    if not raw_response:

        finish_reason = response.choices[0].finish_reason
        usage = getattr(response, "usage", None)

        completion_tokens = (
            getattr(usage, "completion_tokens", None)
            if usage is not None
            else None
        )

        reasoning_content = getattr(
            response.choices[0].message,
            "reasoning_content",
            None
        )

        raise ValueError(
            "Sarvam did not return visible itinerary content. "
            f"finish_reason={finish_reason!r}, "
            f"completion_tokens={completion_tokens!r}, "
            f"reasoning_content_present={bool(reasoning_content)}. "
            "Check the model response metadata before retrying."
        )

    # Step 7: Parse and validate itinerary.
    raw_itinerary = parse_llm_json(raw_response)

    itinerary = validate_itinerary(
        raw_itinerary,
        trip_details["duration_days"],
        research_places,
        trip_details=trip_details
    )

    # Step 8: Add warnings about incomplete information.
    additional_warnings = []
    date_consistency = assess_date_duration_consistency(trip_details)
    if date_consistency.get("status") in {"needs_confirmation", "invalid_dates"}:
        additional_warnings.append(date_consistency["note"])

    final_day_warnings = trip_details.get("final_day_validation_warnings", []) or []
    if final_day_warnings:
        additional_warnings.extend(str(item) for item in final_day_warnings if item)
    elif trip_details.get("return_departure_time_source") == "default_assumption":
        additional_warnings.append(
            "No return departure time was supplied; Traveller.AI used the 16:00 local-time default. This is a planning assumption, not a confirmed ticket time. Other departure details are still required before a final-day shopping/café visit can be scheduled."
        )

    if not trip_details.get("origin_city"):
        additional_warnings.append(
            "Origin city is missing. Flights and intercity "
            "travel costs cannot be estimated."
        )

    if (
        not trip_details.get("start_date")
        and not trip_details.get("travel_month")
    ):
        additional_warnings.append(
            "Travel dates are missing. Seasonal conditions "
            "and opening schedules have not been checked."
        )

    if budget_allocation["status"] != "allocation_calculated":
        additional_warnings.append(
            budget_allocation["note"]
        )

    if research_result.get("live_traffic_data") is False:
        additional_warnings.append(
            "Travel times do not include live traffic."
        )

    if excluded_attractions:

        excluded_names = [
            item.get("name") or "Unnamed place"
            for item in excluded_attractions
        ]

        additional_warnings.append(
            "Attractions excluded by the Planner access screen: "
            + ", ".join(excluded_names)
        )

    # The current MVP has no verified market-price or restaurant-menu provider.
    # Keep this explicit so a planning allocation is never mistaken for a quote.
    budget_allocation["allocation_type"] = "planning_allowance"
    budget_allocation["presentation_status"] = (
        "planning_allowance_calculated"
        if budget_allocation.get("status") == "allocation_calculated"
        else budget_allocation.get("status")
    )
    budget_allocation["market_prices_verified"] = False
    budget_allocation["unpriced_components"] = [
        "international_or_domestic_flights (origin/provider not connected)",
        "hotel availability and nightly rates",
        "restaurant menus and meal prices",
        "attraction tickets and opening hours",
        "visa and travel insurance where applicable"
    ]
    budget_allocation["feasibility_status"] = "not_assessable_without_live_prices"
    additional_warnings.append(
        "Budget feasibility is not verified: the current MVP has no live flight, hotel, restaurant, ticket, visa or insurance price integration. The percentage allocation is a planning envelope only."
    )

    preferences = trip_details.get("preferences", {}) or {}
    dietary_preferences = preferences.get("dietary") or []
    if dietary_preferences:
        dietary_planning = {
            "status": "preference_captured_menu_not_verified",
            "preferences": dietary_preferences,
            "note": (
                "Dietary preferences were captured, but restaurant discovery and menu-level "
                "ingredient verification are not connected in this MVP. Do not treat a venue "
                "as suitable until its current menu and preparation practices are confirmed."
            )
        }
        additional_warnings.append(dietary_planning["note"])
    else:
        dietary_planning = {
            "status": "not_requested",
            "preferences": [],
            "note": "No dietary preference was supplied in the travel request."
        }

    additional_warnings.extend(iconic_candidate_eligibility.get("warnings", []))
    final_warnings = normalise_planning_warnings(
        itinerary["planning_warnings"] + additional_warnings,
        budget_allocation
    )

    result = {
        "agent": "Budget & Itinerary Planner Agent",
        "version": "2.8",
        "status": "plan_generated",
        "trip_title": itinerary["trip_title"],
        "planning_summary": itinerary["planning_summary"],
        "trip_details": trip_details,
        "date_consistency": date_consistency,
        "verified_destinations": destinations,
        "itinerary": itinerary["days"],
        "budget": budget_allocation,
        "dietary_planning": dietary_planning,
        "planning_warnings": final_warnings,
        "excluded_attractions": excluded_attractions,
        "iconic_candidate_eligibility": iconic_candidate_eligibility,
        # Backward-compatible result key retained for existing app consumers.
        "iconic_candidate_evaluation": iconic_candidate_eligibility,
        "iconic_candidates_added_to_inventory": len(eligible_iconic_places),
        # Internal screened inventory used by deterministic post-safety reallocation.
        # This is not a new source of facts; it preserves the Research Agent evidence.
        "_planner_research_inventory": research_places,
        "duplicate_activities_removed": itinerary.get(
            "duplicate_activities_removed",
            0
        ),
        "data_sources": {
            "itinerary_generation": f"Sarvam {SARVAM_MODEL}",
            "attraction_information": "OpenStreetMap",
            "visitor_access_enrichment": "OpenStreetMap nearby infrastructure (proximity evidence only)",
            "route_estimates": "Valhalla",
            "market_price_verification": False,
            "restaurant_menu_verification": False,
            "flight_price_verification": False,
            "hotel_price_verification": False,
            "ticket_price_verification": False
        }
    }

    print("\n" + "=" * 70)
    print("ITINERARY GENERATION COMPLETED")
    print("=" * 70)

    print("Trip title:", result["trip_title"])
    print("Number of days:", len(result["itinerary"]))
    print("Budget status:", budget_allocation.get("presentation_status", budget_allocation["status"]))
    print("Budget meaning: planning allowance only; actual market prices are not verified.")

    return result


# ---------------------------------------------------------
# 12. PRE-ROUTE ITINERARY SAFETY ADJUSTMENTS
# ---------------------------------------------------------


def _is_reallocation_candidate(place):
    """Return True for verified-access places or tagged urban/cultural POIs.

    Explicitly restricted/private/closed places are never selected. Mountain,
    peak, glacier, ridge, cliff and hiking-led features remain excluded from
    automatic fill. A curated OSM tourism/historic/leisure tag may qualify an
    urban/cultural POI as a *provisional suggestion* even when access tags are
    missing; it is never upgraded to confirmed public access.
    """
    if not isinstance(place, dict):
        return False

    access = place.get("accessibility", {}) or {}
    mode = str(access.get("visitor_access_mode") or "unknown").casefold()
    classification = str(access.get("classification") or "").casefold()
    blocked_terms = (
        "restricted_or_permission_required", "closed", "private",
        "not_accessible", "inaccessible", "no_public_access"
    )
    if any(term in mode or term in classification for term in blocked_terms):
        return False

    tags = place.get("tags", {}) or {}
    if not isinstance(tags, dict):
        tags = {}
    category = str(place.get("category") or "").casefold()
    evidence = access.get("evidence", []) or []
    if not isinstance(evidence, list):
        evidence = [str(evidence)]
    evidence_text = " ".join(str(item) for item in evidence).casefold()
    combined = f"{category} {classification} {evidence_text} " + " ".join(
        str(tags.get(key, "")) for key in ("natural", "sac_scale", "via_ferrata_scale", "route")
    ).casefold()

    if any(term in combined for term in (
        "mountain", "peak", "summit", "alpine", "hiking", "natural feature",
        "glacier", "ridge", "cliff", "via_ferrata"
    )):
        return False

    if place.get("planner_access_status") == "evidence_available":
        return bool(place.get("name") and place.get("research_destination"))

    # These tags describe a mapped visitor-oriented urban/cultural POI.
    # They justify a provisional recommendation only, not an access claim.
    tourism = str(tags.get("tourism", "")).casefold()
    historic = str(tags.get("historic", "")).casefold()
    leisure = str(tags.get("leisure", "")).casefold()
    amenity = str(tags.get("amenity", "")).casefold()
    visitor_tags = (
        tourism in {"attraction", "museum", "gallery", "artwork", "zoo", "aquarium", "theme_park"}
        or historic in {"castle", "monument", "memorial", "archaeological_site", "ruins", "city_gate", "fort"}
        or leisure in {"park", "garden"}
        or amenity in {"arts_centre", "theatre"}
    )
    return bool(visitor_tags and place.get("name") and place.get("research_destination"))


def reallocate_itinerary_days(plan_result, research_inventory=None):
    """Fill suitable empty non-departure days using unused researched attractions.

    This deterministic pass:
    - only uses the screened Research Agent inventory already attached to the plan;
    - only fills a day whose destination is already assigned;
    - never changes destination order or moves a day between cities;
    - schedules at most one new attraction per flexible day;
    - prefers candidates with explicit visitor-access evidence;
    - does not invent activity durations, opening hours, prices or route times;
    - never fills the final departure day.

    Existing scheduled activities are not moved in this first reallocation pass.
    Moving a scheduled activity requires route legs and day-level burden to be
    recalculated; that is a separate route-aware balancing operation.
    """
    if not isinstance(plan_result, dict):
        raise ValueError("plan_result must be a dictionary.")

    itinerary = plan_result.get("itinerary", [])
    if not isinstance(itinerary, list):
        raise ValueError("plan_result itinerary must be a list.")

    if research_inventory is None:
        research_inventory = plan_result.get("_planner_research_inventory", [])

    if not isinstance(research_inventory, list):
        research_inventory = []

    report = {
        "status": "no_reallocation_needed",
        "days_filled": [],
        "candidates_rejected": [],
        "flexible_days_remaining": [],
        "note": (
            "Only unused Research Agent places are considered. Explicitly restricted "
            "places and mountain/natural features are excluded. Tagged urban/cultural "
            "POIs may be added as provisional suggestions when access tags are missing; "
            "they remain visibly unverified. Activity durations are never invented."
        )
    }

    if not itinerary:
        plan_result["reallocation_report"] = report
        return plan_result

    def identity(destination, name):
        return (
            str(destination or "").strip().casefold(),
            str(name or "").strip().casefold()
        )

    used = set()
    for day in itinerary:
        for activity in day.get("activities", []) or []:
            if isinstance(activity, dict):
                used.add(identity(
                    activity.get("destination") or day.get("destination"),
                    activity.get("place_name")
                ))

    candidates_by_destination = {}
    for place in research_inventory:
        if not isinstance(place, dict):
            continue
        dest = place.get("research_destination")
        name = place.get("name")
        key = identity(dest, name)
        if not name or not dest or key in used:
            continue
        if not _is_reallocation_candidate(place):
            report["candidates_rejected"].append({
                "place_name": name,
                "destination": dest,
                "reason": "Not eligible for automatic scheduling: visitor access evidence is insufficient or the attraction is a mountain/natural feature."
            })
            continue

        candidates_by_destination.setdefault(key[0], []).append(place)

    for destination_candidates in candidates_by_destination.values():
        destination_candidates.sort(key=lambda place: (
            0 if place.get("planner_access_status") == "evidence_available" else 1,
            0 if (place.get("tags", {}) or {}).get("tourism") in {"museum", "attraction", "gallery"} else 1,
            0 if place.get("estimated_activity_minutes") is not None else 1,
            place.get("recommended_time_minutes")
                if isinstance(place.get("recommended_time_minutes"), (int, float))
                and not isinstance(place.get("recommended_time_minutes"), bool)
                else float("inf"),
            str(place.get("name") or "").casefold()
        ))

    total_days = len(itinerary)
    for index, day in enumerate(itinerary):
        day_number = day.get("day", index + 1)
        if index == total_days - 1 or day_number == total_days:
            continue

        activities = day.get("activities", [])
        if not isinstance(activities, list):
            activities = []
            day["activities"] = activities
        if activities:
            continue

        destination = day.get("destination")
        if not destination:
            report["flexible_days_remaining"].append(day_number)
            continue

        destination_key = str(destination).strip().casefold()
        available = candidates_by_destination.get(destination_key, [])
        selected = None

        while available:
            candidate = available.pop(0)
            candidate_id = identity(
                candidate.get("research_destination"),
                candidate.get("name")
            )
            if candidate_id not in used:
                selected = candidate
                break

        if selected is None:
            report["flexible_days_remaining"].append(day_number)
            continue

        access = selected.get("accessibility", {}) or {}
        enrichment = selected.get("visitor_access_enrichment", {}) or {}
        nearby_features = enrichment.get("nearby_infrastructure", []) or []
        nearest_features = [
            {
                "name": feature.get("name"),
                "category": feature.get("category"),
                "distance_metres": feature.get("distance_metres")
            }
            for feature in nearby_features[:5]
            if isinstance(feature, dict)
        ]

        activity = {
            "place_name": selected.get("name"),
            "destination": selected.get("research_destination"),
            "category": selected.get("category"),
            "time_of_day": "Flexible",
            "activity_description": (
                "Research-backed city/cultural attraction suggested for a flexible day. "
                "Visitor access and current opening arrangements are not verified; "
                "confirm them before treating this as a scheduled visit."
                if selected.get("planner_access_status") != "evidence_available"
                else "Research-backed attraction added to a flexible day. Confirm current opening arrangements and practical timing before finalising the visit."
            ),
            "transport_mode": selected.get("suggested_mode"),
            "travel_time_from_base_minutes": selected.get("recommended_time_minutes"),
            "accessibility_note": access.get("classification", "Access evidence available"),
            "visitor_access_mode": access.get("visitor_access_mode", "unknown"),
            "accessibility_evidence": access.get("evidence", []) or [],
            "accessibility_confidence_note": access.get(
                "confidence_note",
                "Map evidence is not a substitute for checking current visitor arrangements."
            ),
            "visitor_access_enrichment": enrichment,
            "nearby_infrastructure_evidence": nearest_features,
            "planner_access_status": selected.get("planner_access_status", "needs_confirmation"),
            "planner_access_warning": (
                None if selected.get("planner_access_status") == "evidence_available"
                else "Provisional city/cultural suggestion only. OSM visitor-oriented tags do not prove public access; confirm the official entrance and current opening arrangements."
            ),
            "transport_mode_status": (
                None if selected.get("planner_access_status") == "evidence_available"
                else "provisional_city_access_unverified"
            ),
            "estimated_activity_minutes": selected.get("estimated_activity_minutes"),
            "suggested_visit_duration_minutes": selected.get(
                "suggested_visit_duration_minutes", suggest_visit_duration(selected)
            ),
            "visit_duration_status": (
                "verified_or_source_supplied" if selected.get("estimated_activity_minutes") is not None
                else "category_based_planning_estimate" if selected.get("suggested_visit_duration_minutes", suggest_visit_duration(selected)) is not None
                else "unknown"
            ),
            "visit_duration_note": (
                "Planning estimate based on attraction category; not an official or verified visit duration."
                if selected.get("estimated_activity_minutes") is None
                and selected.get("suggested_visit_duration_minutes", suggest_visit_duration(selected)) is not None
                else None
            )
        }

        activities.append(activity)
        used.add(identity(
            selected.get("research_destination"),
            selected.get("name")
        ))
        day["theme"] = day.get("theme") or "Local exploration"
        day["daily_notes"] = (
            "A researched attraction was allocated to this previously flexible day. "
            "On-site duration and current opening arrangements must be confirmed; "
            "no duration or route time has been invented."
        )
        report["days_filled"].append({
            "day": day_number,
            "destination": destination,
            "place_name": selected.get("name"),
            "activity_duration_minutes": selected.get("estimated_activity_minutes"),
            "activity_duration_status": (
                "provided" if selected.get("estimated_activity_minutes") is not None
                else "unknown"
            )
        })

    report["flexible_days_remaining"] = list(dict.fromkeys(
        report["flexible_days_remaining"]
    ))
    report["status"] = (
        "reallocation_applied" if report["days_filled"]
        else "no_eligible_candidates"
    )
    plan_result["reallocation_report"] = report

    if report["days_filled"]:
        warnings = plan_result.setdefault("planning_warnings", [])
        warnings.append(
            "Deterministic reallocation added researched attractions to "
            f"{len(report['days_filled'])} flexible day(s). Verify opening "
            "arrangements and unknown on-site durations before travel."
        )
        plan_result["planning_warnings"] = list(dict.fromkeys(warnings))

    return plan_result


def apply_pre_route_safety_adjustments(plan_result):
    """Apply conservative access rules and refresh text after removals.

    A route to an OSM feature coordinate is not proof of visitor access.
    At most one unverified mountain/natural feature is retained per day.
    Removed attractions are also removed from stale notes and warnings.
    """
    if not isinstance(plan_result, dict):
        raise ValueError("plan_result must be a dictionary.")

    itinerary = plan_result.get("itinerary", [])
    if not isinstance(itinerary, list):
        raise ValueError("plan_result itinerary must be a list.")

    warnings = plan_result.setdefault("planning_warnings", [])
    if not isinstance(warnings, list):
        warnings = []
        plan_result["planning_warnings"] = warnings

    adjustments = []
    removed_names = set()

    for day in itinerary:
        activities = day.get("activities", [])
        if not isinstance(activities, list):
            day["activities"] = []
            continue

        kept = []
        unverified_mountain_kept = False
        removed_today = []

        for activity in activities:
            evidence = activity.get("accessibility_evidence", []) or []
            if not isinstance(evidence, list):
                evidence = [str(evidence)]

            evidence_text = " ".join(str(item) for item in evidence).casefold()
            category_text = str(activity.get("category") or "").casefold()
            note_text = str(activity.get("accessibility_note") or "").casefold()
            access_mode = str(activity.get("visitor_access_mode") or "unknown").casefold()

            is_mountain_feature = (
                "mountain/natural feature" in evidence_text
                or "mountain" in category_text
                or "peak" in category_text
                or "mountain" in note_text
            )
            access_unverified = (
                access_mode in {"unknown", "", "none", "mountain_access_unverified"}
                or activity.get("planner_access_status") != "evidence_available"
            )

            if is_mountain_feature and access_unverified:
                place_name = str(activity.get("place_name") or "Unnamed attraction")

                if unverified_mountain_kept:
                    removed_names.add(place_name.casefold())
                    removed_today.append(place_name)
                    adjustments.append({
                        "day": day.get("day"),
                        "place_name": place_name,
                        "action": "removed",
                        "reason": (
                            "A second unverified mountain/natural feature was removed "
                            "to avoid stacking access-uncertain sites on one day."
                        )
                    })
                    continue

                unverified_mountain_kept = True
                activity["activity_description"] = (
                    "Provisional visit only. Confirm the official public visitor "
                    "entrance and operating access method (such as a lift, railway "
                    "or marked public trail) before scheduling. Do not assume a car "
                    "can reach the summit or visitor entrance."
                )
                activity["transport_mode_status"] = "visitor_access_unverified"
                activity["route_estimate_scope"] = (
                    "Any route estimate is to the mapped feature coordinate only. "
                    "It does not verify a visitor entrance, road, parking, lift, "
                    "railway or trail connection."
                )
                activity["planner_access_warning"] = (
                    "Mountain/natural-feature visitor access is unverified. "
                    "Confirm the official visitor route and seasonal operation "
                    "before booking or travelling."
                )
                warnings.append(
                    f"{place_name}: mountain visitor access is unverified; "
                    "any route estimate is to a map coordinate, not a confirmed visitor entrance."
                )
                adjustments.append({
                    "day": day.get("day"),
                    "place_name": place_name,
                    "action": "retained_as_provisional",
                    "reason": (
                        "Only one unverified mountain/natural feature is retained "
                        "on this day; visitor access and transport method must be confirmed."
                    )
                })

            kept.append(activity)

        day["activities"] = kept

        if removed_today:
            names = ", ".join(removed_today)
            day["daily_notes"] = (
                f"Planning adjustment: {names} was/were removed because visitor "
                "access is unverified and the day already contains a provisional "
                "mountain/natural feature. Recheck the remaining activities and "
                "confirm visitor access before finalising this day."
            )

    # Trip-level diversity screen: do not let the LLM fill a week with
    # repeated, access-unverified mountain days. Retain up to two such
    # attractions in a 7-day trip (scaled for shorter/longer trips), favouring
    # the lowest research-base route estimates as a weak planning proxy only.
    total_days = max(1, len(itinerary))
    max_provisional_mountain_days = min(2, max(1, (total_days + 3) // 4))
    provisional_candidates = []

    for day in itinerary:
        for activity in day.get("activities", []) or []:
            if activity.get("transport_mode_status") != "visitor_access_unverified":
                continue
            route_minutes = activity.get("travel_time_from_base_minutes")
            if not isinstance(route_minutes, (int, float)) or isinstance(route_minutes, bool):
                route_minutes = float("inf")
            provisional_candidates.append((
                route_minutes,
                int(day.get("day") or 0),
                str(activity.get("place_name") or "Unnamed attraction"),
                day,
                activity
            ))

    provisional_candidates.sort(key=lambda item: (item[0], item[1], item[2].casefold()))
    retained_ids = {id(item[4]) for item in provisional_candidates[:max_provisional_mountain_days]}
    trip_level_removed = []

    for day in itinerary:
        kept_activities = []
        alternatives = list(day.get("optional_alternatives", []) or [])
        for activity in day.get("activities", []) or []:
            if activity.get("transport_mode_status") == "visitor_access_unverified" and id(activity) not in retained_ids:
                name = str(activity.get("place_name") or "Unnamed attraction")
                alternative = {
                    "place_name": name,
                    "destination": activity.get("destination") or day.get("destination"),
                    "reason": (
                        "Not scheduled as a primary stop because the trip already "
                        "contains the planned limit of provisional mountain visits. "
                        "Consider only as an alternative after confirming the official "
                        "visitor route, operating access and seasonal availability."
                    )
                }
                if not any(x.get("place_name") == name for x in alternatives if isinstance(x, dict)):
                    alternatives.append(alternative)
                removed_names.add(name.casefold())
                trip_level_removed.append({"day": day.get("day"), "place_name": name})
                adjustments.append({
                    "day": day.get("day"),
                    "place_name": name,
                    "action": "moved_to_optional_alternative",
                    "reason": alternative["reason"]
                })
                continue
            kept_activities.append(activity)
        day["activities"] = kept_activities
        if alternatives:
            day["optional_alternatives"] = alternatives

    if trip_level_removed:
        warnings.append(
            f"Trip-level variety screen: {len(trip_level_removed)} additional "
            "provisional mountain attraction(s) were moved to optional alternatives "
            "so the itinerary does not rely on repeated access-unverified mountain days."
        )

    # Remove warnings that refer to attractions no longer in the itinerary.
    if removed_names:
        warnings = [
            warning for warning in warnings
            if not (
                isinstance(warning, str)
                and any(name in warning.casefold() for name in removed_names)
            )
        ]

    plan_result["planning_warnings"] = list(dict.fromkeys(
        warning for warning in warnings if isinstance(warning, str)
    ))
    plan_result["safety_adjustments"] = adjustments

    # Fill suitable flexible days using unused, screened research inventory.
    reallocate_itinerary_days(plan_result)

    # Rebuild notes from the final activity list. Do not retain LLM notes that
    # may still refer to an attraction removed by the safety screen.
    for day in itinerary:
        activities = day.get("activities", []) or []
        names = [
            str(activity.get("place_name"))
            for activity in activities
            if activity.get("place_name")
        ]
        note_parts = []
        if names:
            note_parts.append("Final planned stops: " + ", ".join(names) + ".")
        else:
            if day.get("optional_alternatives"):
                note_parts.append(
                    "Flexible day: no primary attraction is scheduled. Use this "
                    "time for rest or local exploration; optional alternatives "
                    "below are not confirmed recommendations."
                )
            elif day.get("day") == len(itinerary):
                note_parts.append(
                    "Departure/checkout day. No sightseeing is scheduled; keep "
                    "time available for the journey and airport/station formalities."
                )
            else:
                note_parts.append(
                    "Flexible day: no researched attraction remains scheduled. "
                    "Add a suitable activity only after checking access, timing "
                    "and location; otherwise retain this as rest/free time."
                )
        provisional = [
            activity for activity in activities
            if activity.get("transport_mode_status") == "visitor_access_unverified"
            or activity.get("planner_access_status") != "evidence_available"
        ]
        if provisional:
            note_parts.append(
                "Provisional visitor access must be confirmed for: "
                + ", ".join(str(a.get("place_name")) for a in provisional)
                + ". Route estimates to map coordinates do not confirm visitor access."
            )
        alternatives = day.get("optional_alternatives", []) or []
        if alternatives:
            note_parts.append(
                "Optional, not scheduled: "
                + ", ".join(str(a.get("place_name")) for a in alternatives)
                + ". Confirm official access and seasonal operation before considering any of them."
            )
        if len(provisional) and len(activities) > 1:
            note_parts.append(
                "This day includes a provisional visitor-access item alongside another activity; "
                "confirm access and allow flexibility."
            )
        day["daily_notes"] = " ".join(note_parts)

    # Rebuild the short summary from the actual, post-adjustment itinerary.
    day_destinations = []
    for day in itinerary:
        destination = day.get("destination")
        if destination and destination not in day_destinations:
            day_destinations.append(destination)

    day_count = len(itinerary)
    destination_text = ", ".join(day_destinations) if day_destinations else "the researched destinations"
    provisional_count = sum(
        1 for day in itinerary
        for activity in day.get("activities", [])
        if (
            activity.get("transport_mode_status") == "visitor_access_unverified"
            or activity.get("planner_access_status") != "evidence_available"
        )
    )
    reallocated_count = len((plan_result.get("reallocation_report") or {}).get("days_filled", []))
    optional_count = sum(
        len(day.get("optional_alternatives", []) or [])
        for day in itinerary
    )
    flexible_days = sum(
        not day.get("activities") and day.get("day") != day_count
        for day in itinerary
    )
    plan_result["planning_summary"] = (
        f"{day_count}-day itinerary covering {destination_text}. "
        f"The primary plan contains {provisional_count} visit(s) with provisional or unverified visitor access "
        f"that must be confirmed before travel. "
        f"{optional_count} additional attraction(s) are listed only as optional alternatives, "
        f"and {flexible_days} non-departure day(s) remain flexible. "
        f"{reallocated_count} flexible day(s) were filled through deterministic research-based reallocation. "
        "Any route calculations are map-coordinate estimates, not confirmed "
        "transport arrangements or proof of visitor access."
    )

    return plan_result


# ---------------------------------------------------------
# 13. ROUTE-AWARE ITINERARY VALIDATION
# ---------------------------------------------------------

def validate_route_aware_itinerary(
    plan_result,
    max_daily_travel_minutes=180,
    max_daily_driving_minutes=150,
    departure_time_known=False
):
    """Validate route-only burden, transfer burden and itinerary review flags.

    Route minutes are not a full-day schedule duration. Activity durations,
    visitor access and final-day departure details are separately assessed.
    """

    if not isinstance(plan_result, dict):
        raise ValueError("plan_result must be a dictionary.")

    itinerary = plan_result.get("itinerary", [])

    if not isinstance(itinerary, list):
        raise ValueError("plan_result itinerary must be a list.")

    warnings = plan_result.setdefault("planning_warnings", [])

    if not isinstance(warnings, list):
        warnings = []
        plan_result["planning_warnings"] = warnings

    # Re-running validation should replace, not duplicate, its own review warnings.
    warnings[:] = [
        warning for warning in warnings
        if not (
            isinstance(warning, str)
            and re.match(r"^Day \d+ requires review:", warning)
        )
    ]

    transfers_by_day = {}

    for transfer in plan_result.get("intercity_comparison", []) or []:

        day_number = transfer.get("transfer_day_number")

        if not isinstance(day_number, int):
            continue

        driving = transfer.get("driving", {}) or {}
        public_transport = transfer.get("public_transport", {}) or {}

        transit_reason = str(public_transport.get("reason", ""))
        if (
            public_transport.get("status") == "outside_timetable_window"
            or "outside of loaded timetable window" in transit_reason.casefold()
            or "beyond the transport provider's currently loaded timetable horizon" in transit_reason.casefold()
        ):
            transfer_note = (
                "The requested date is outside the transport provider's published "
                "timetable horizon. This does not mean public transport is unavailable; "
                "check the timetable again when the date enters the provider's horizon."
            )
        elif public_transport.get("status") not in {None, "calculated"}:
            transfer_note = (
                "The transport provider did not return a usable dated timetable result. "
                "Public-transport availability is therefore unconfirmed, not unavailable."
            )
        else:
            transfer_note = "Inter-city transfer mode is not confirmed."

        record = {
            "from": transfer.get("from"),
            "to": transfer.get("to"),
            "date": transfer.get("transfer_date"),
            "status": "pending",
            "estimated_minutes": None,
            "estimate_mode": None,
            "note": transfer_note,
            "public_transport_status": public_transport.get("status"),
            "public_transport_note": transit_reason
        }

        if driving.get("status") == "calculated":

            minutes = driving.get("duration_minutes")

            if (
                isinstance(minutes, (int, float))
                and not isinstance(minutes, bool)
            ):
                record.update({
                    "status": "provisional_estimate",
                    "estimated_minutes": int(minutes),
                    "estimate_mode": "driving",
                    "note": (
                        "Provisional driving estimate only; "
                        "public-transport timetable is not verified."
                    )
                })

        if public_transport.get("status") == "calculated":

            options = public_transport.get("options", []) or []

            valid = [
                option.get("duration_minutes")
                for option in options
                if isinstance(
                    option.get("duration_minutes"),
                    (int, float)
                )
                and not isinstance(option.get("duration_minutes"), bool)
            ]

            if valid:
                record.update({
                    "status": "timetable_result_available",
                    "estimated_minutes": int(min(valid)),
                    "estimate_mode": "public_transport",
                    "note": (
                        "Based on a returned dated public-transport option."
                    )
                })

        transfers_by_day.setdefault(
            day_number,
            []
        ).append(record)

    daily = []
    total_days = len(itinerary)

    for day in itinerary:

        route_minutes = 0
        driving_minutes = 0
        calculated_legs = 0
        unavailable_legs = 0
        activity_duration_known = True
        activity_duration_estimated = False
        activity_minutes = 0
        source_supplied_activity_minutes = 0
        category_estimated_activity_minutes = 0
        access_review_items = []

        for activity in day.get("activities", []):

            route = activity.get("sequential_route", {}) or {}

            if route.get("status") == "calculated":

                minutes = route.get("duration_minutes")

                if (
                    isinstance(minutes, (int, float))
                    and not isinstance(minutes, bool)
                ):
                    route_minutes += int(minutes)
                    calculated_legs += 1

                    if str(route.get("mode", "")).casefold() == "driving":
                        driving_minutes += int(minutes)

            elif route:
                unavailable_legs += 1

            duration = activity.get("estimated_activity_minutes")
            if not (
                isinstance(duration, (int, float))
                and not isinstance(duration, bool)
                and duration >= 0
            ):
                duration = activity.get("suggested_visit_duration_minutes")
                if isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration >= 0:
                    activity_minutes += int(duration)
                    category_estimated_activity_minutes += int(duration)
                    activity_duration_estimated = True
                else:
                    activity_duration_known = False
            else:
                activity_minutes += int(duration)
                source_supplied_activity_minutes += int(duration)

            access_mode = str(
                activity.get("visitor_access_mode", "unknown")
            ).casefold()

            place = activity.get("place_name", "Unnamed activity")

            if access_mode in {
                "unknown",
                "",
                "none",
                "mountain_access_unverified"
            }:
                access_review_items.append({
                    "place": place,
                    "access_mode": access_mode or "unknown",
                    "reason": (
                        "Visitor access is not verified by the "
                        "available map evidence."
                    )
                })

            elif access_mode == "restricted_or_permission_required":
                access_review_items.append({
                    "place": place,
                    "access_mode": access_mode,
                    "reason": (
                        "Access may be restricted or require permission; "
                        "confirm before including."
                    )
                })

        day_number = day.get("day")
        day_transfers = transfers_by_day.get(day_number, [])

        transfer_minutes = sum(
            item["estimated_minutes"]
            for item in day_transfers
            if isinstance(item.get("estimated_minutes"), int)
        )

        transfer_pending = any(
            item.get("status") == "pending"
            or item.get("public_transport_status") == "outside_timetable_window"
            for item in day_transfers
        )

        total_route_minutes = route_minutes + transfer_minutes

        issues = []

        if not day.get("activities") and day_number != total_days:
            issues.append(
                "no primary attraction is scheduled; treat this as flexible/rest time "
                "or add a researched activity after access and timing checks"
            )

        # A provisional mountain/natural feature plus another substantial
        # activity can create an unrealistic day even when route minutes look low.
        mountain_items = [
            activity for activity in day.get("activities", [])
            if (
                activity.get("transport_mode_status") == "visitor_access_unverified"
                or activity.get("planner_access_status") != "evidence_available"
            )
            and any(token in (
                str(activity.get("category") or "") + " "
                + str(activity.get("accessibility_note") or "") + " "
                + " ".join(str(x) for x in (activity.get("accessibility_evidence") or []))
            ).casefold() for token in ("mountain", "peak", "natural feature"))
        ]
        if mountain_items and len(day.get("activities", [])) > 1:
            mountain_names = ", ".join(
                str(item.get("place_name") or "mountain attraction")
                for item in mountain_items
            )
            issues.append(
                "provisional mountain/natural-feature visit is combined with "
                "another activity; confirm visitor access, operating transport, "
                "on-site duration and feasibility before treating this as a full day "
                f"({mountain_names})"
            )

        if total_route_minutes > max_daily_travel_minutes:
            issues.append(
                "daily route-only time including inter-city transfer "
                "exceeds the configured threshold"
            )

        if driving_minutes > max_daily_driving_minutes:
            issues.append(
                "daily driving time exceeds the configured driving threshold"
            )

        if unavailable_legs:
            issues.append(
                f"{unavailable_legs} route leg(s) could not be calculated"
            )

        if transfer_pending:
            pending_notes = [
                str(item.get("public_transport_note") or item.get("note", ""))
                for item in day_transfers
                if (
                    item.get("status") == "pending"
                    or item.get("public_transport_status") == "outside_timetable_window"
                )
            ]
            if (
                any(item.get("public_transport_status") == "outside_timetable_window" for item in day_transfers)
                or any(
                    "outside the transport provider's published timetable horizon" in note
                    or "outside the transport provider's loaded timetable window" in note
                    or "beyond the transport provider's currently loaded timetable horizon" in note
                    for note in pending_notes
                )
            ):
                issues.append(
                    "public-transport timetable is outside the provider's current date horizon; "
                    "recheck closer to travel (service availability is not disproven)"
                )
            else:
                issues.append(
                    "inter-city transfer has no usable dated transport estimate"
                )

        if day.get("activities") and not activity_duration_known:
            issues.append(
                "on-site activity and hiking durations are not available; "
                "full-day schedule burden cannot be confirmed"
            )

        if access_review_items:
            issues.append(
                f"visitor access needs confirmation for "
                f"{len(access_review_items)} activity/activities"
            )

        if (
            day_number == total_days
            and day.get("activities")
            and not departure_time_known
        ):
            issues.append(
                "final-day departure time is unknown; "
                "final-day activities require traveller confirmation"
            )

        daily_record = {
            "day": day_number,
            "destination": day.get("destination"),
            "calculated_route_only_minutes": total_route_minutes,
            "calculated_route_minutes": total_route_minutes,
            "attraction_route_minutes": route_minutes,
            "calculated_driving_minutes": driving_minutes,
            "intercity_transfer_minutes": transfer_minutes,
            "intercity_transfers": day_transfers,
            "estimated_activity_minutes": (
                activity_minutes if activity_duration_known else None
            ),
            "source_supplied_activity_minutes": source_supplied_activity_minutes,
            "category_based_planning_minutes": category_estimated_activity_minutes,
            "planning_duration_total_minutes": (
                activity_minutes if activity_duration_known else None
            ),
            "activity_duration_status": (
                "source_supplied" if activity_duration_known and not activity_duration_estimated
                else "category_based_planning_estimate" if activity_duration_known and activity_duration_estimated
                else "unknown_or_incomplete"
            ),
            "visitor_access_review": access_review_items,
            "calculated_legs": calculated_legs,
            "unavailable_legs": unavailable_legs,
            "status": (
                "review_required" if issues
                else "within_configured_thresholds"
            ),
            "issues": issues
        }

        day["route_quality"] = daily_record
        daily.append(daily_record)

        if issues:
            warnings.append(
                f"Day {day_number} requires review: "
                + "; ".join(issues)
                + f" (route-only estimate {total_route_minutes} min, "
                + f"including {transfer_minutes} min inter-city transfer; "
                + f"driving {driving_minutes} min)."
            )

    obsolete_phrases = (
        "travel times are measured from each attraction's research base, not from hotels or previous stops",
        "travel times are measured from each attraction's research base",
        "budget of 200,000 inr is not broken down",
        "budget is not broken down",
        "budget not broken down",
    )

    cleaned = []

    for warning in warnings:

        if not isinstance(warning, str):
            continue

        if any(
            phrase in warning.casefold()
            for phrase in obsolete_phrases
        ):
            continue

        if warning not in cleaned:
            cleaned.append(warning)

    plan_result["planning_warnings"] = cleaned

    review_count = sum(
        item["status"] == "review_required"
        for item in daily
    )

    plan_result["route_quality_summary"] = {
        "status": (
            "review_required" if review_count
            else "within_configured_thresholds"
        ),
        "max_daily_travel_minutes": max_daily_travel_minutes,
        "max_daily_driving_minutes": max_daily_driving_minutes,
        "days_review_required": review_count,
        "days": daily,
        "note": (
            "Route-only minutes include sequential attraction travel and any "
            "assigned inter-city transfer; they do not represent the complete "
            "daily time commitment. Activity/hiking durations are included only "
            "when explicitly supplied; category-based planning estimates are shown separately and are not official durations. Visitor access is assessed separately "
            "from route calculation. Estimates exclude live traffic, opening "
            "hours, parking searches and on-site verification. All map-routing "
            "results are estimates between mapped coordinates, not confirmed "
            "transport bookings, visitor entrances, parking or operating services. "
            "A driving estimate is provisional when public transport is unavailable. "
            "This validator flags issues; it does not automatically move attractions."
        )
    }

    plan_result["itinerary_quality"] = assess_itinerary_quality(plan_result)

    return plan_result


# ---------------------------------------------------------
# 13A. ITINERARY QUALITY REVIEW
# ---------------------------------------------------------

def assess_itinerary_quality(plan_result):
    """Summarise structural quality without inventing activities.

    Category-based visit durations are labelled planning estimates and remain
    distinct from source-supplied durations. Empty non-departure days are
    reported as flexible days, not automatically treated as mistakes.
    """

    if not isinstance(plan_result, dict):
        raise ValueError("plan_result must be a dictionary.")

    itinerary = plan_result.get("itinerary", [])
    if not isinstance(itinerary, list):
        raise ValueError("plan_result itinerary must be a list.")

    total_days = len(itinerary)
    day_reports = []
    flexible_days = []
    days_with_unknown_durations = []
    destination_sequence_breaks = []

    seen_destinations = []
    closed_destinations = set()
    previous_destination = None

    for index, day in enumerate(itinerary):
        if not isinstance(day, dict):
            continue

        day_number = day.get("day", index + 1)
        destination = day.get("destination")
        activities = day.get("activities", [])
        if not isinstance(activities, list):
            activities = []

        issues = []

        if not activities and day_number != total_days:
            flexible_days.append(day_number)
            issues.append("No primary attraction scheduled; this is a flexible/rest day.")

        unknown_names = []
        for activity in activities:
            if not isinstance(activity, dict):
                continue
            duration = activity.get("estimated_activity_minutes")
            if not (
                isinstance(duration, (int, float))
                and not isinstance(duration, bool)
                and duration >= 0
            ):
                duration = activity.get("suggested_visit_duration_minutes")
            if (
                isinstance(duration, bool)
                or not isinstance(duration, (int, float))
                or duration < 0
            ):
                unknown_names.append(activity.get("place_name") or "Unnamed activity")

        if unknown_names:
            days_with_unknown_durations.append(day_number)
            issues.append(
                "On-site duration is unknown for: "
                + ", ".join(str(name) for name in unknown_names)
                + "."
            )

        if destination:
            destination_key = str(destination).strip().casefold()
            if destination_key != previous_destination:
                if destination_key in closed_destinations:
                    destination_sequence_breaks.append({
                        "day": day_number,
                        "destination": destination,
                        "issue": (
                            "Destination block resumes after the itinerary "
                            "has already moved to another destination."
                        )
                    })
                    issues.append(
                        "Destination sequence is interrupted: this destination "
                        "reappears after another destination."
                    )

                if previous_destination:
                    closed_destinations.add(previous_destination)

                if destination_key not in seen_destinations:
                    seen_destinations.append(destination_key)

                previous_destination = destination_key

        day_reports.append({
            "day": day_number,
            "destination": destination,
            "activities_count": len(activities),
            "flexible_day": not activities and day_number != total_days,
            "unknown_activity_durations": unknown_names,
            "issues": issues,
        })

    issue_count = (
        len(flexible_days)
        + len(days_with_unknown_durations)
        + len(destination_sequence_breaks)
    )

    return {
        "status": "review_recommended" if issue_count else "no_structural_issues_detected",
        "days_assessed": total_days,
        "flexible_non_departure_days": flexible_days,
        "days_with_unknown_activity_durations": days_with_unknown_durations,
        "destination_sequence_breaks": destination_sequence_breaks,
        "destination_blocks_are_continuous": not destination_sequence_breaks,
        "day_reviews": day_reports,
        "note": (
            "This is a structural quality check, not proof that the itinerary "
            "is feasible. Flexible days may be intentional. Source-supplied visit "
            "durations are distinguished from category-based planning estimates; "
            "neither substitutes for checking current opening hours or activity "
            "conditions. Destination continuity is checked using the destination "
            "assigned to each itinerary day."
        ),
    }



# ---------------------------------------------------------
# 13. DISPLAY THE GENERATED PLAN
# ---------------------------------------------------------

def display_travel_plan(result):

    print("\n" + "=" * 70)
    print("TRAVELLER.AI - GENERATED TRAVEL PLAN")
    print("=" * 70)

    print("\nTrip:", result["trip_title"])

    print("\nSummary:")
    print(result["planning_summary"])

    print("\nDAY-WISE ITINERARY")
    print("=" * 70)

    for day in result["itinerary"]:

        day_destination = day.get("destination")
        destination_label = (
            f" | {day_destination}" if day_destination else ""
        )

        print(
            f"\nDAY {day['day']}{destination_label}: "
            f"{day['theme']}"
        )

        for activity in day["activities"]:

            print(
                f"\n  {activity['time_of_day']}: "
                f"{activity['place_name']} "
                f"({activity.get('destination') or 'Destination not assigned'})"
            )

            print(
                "  Activity:",
                activity["activity_description"]
            )
            if activity.get("estimated_activity_minutes") is not None:
                print("  Visit duration:", activity.get("estimated_activity_minutes"), "minutes (source-supplied)")
            elif activity.get("suggested_visit_duration_minutes") is not None:
                print("  Suggested visit duration:", activity.get("suggested_visit_duration_minutes"), "minutes (category-based planning estimate; not official)")
            else:
                print("  Visit duration: Unknown; not estimated")

            if activity.get("transport_mode_status") == "visitor_access_unverified":
                print("  Transport/access: NOT VERIFIED - confirm the official visitor route and operating access method.")
                print("  Route estimate scope:", activity.get("route_estimate_scope"))
            else:
                print(
                    "  Suggested transport:",
                    activity.get("transport_mode") or "Not specified"
                )

            sequential_route = activity.get("sequential_route", {})

            if sequential_route.get("status") == "calculated":
                print(
                    "  Route from:",
                    sequential_route.get("origin_name"),
                    "->",
                    activity["place_name"]
                )
                if activity.get("transport_mode_status") == "visitor_access_unverified":
                    print(
                        "  Map-coordinate route estimate (NOT verified visitor access):",
                        sequential_route.get("distance_km"), "km,",
                        sequential_route.get("duration_minutes"), "minutes",
                        f"({sequential_route.get('mode')})"
                    )
                else:
                    print(
                        "  Provisional map-route estimate (not a confirmed transport arrangement):",
                        sequential_route.get("distance_km"), "km,",
                        sequential_route.get("duration_minutes"), "minutes",
                        f"({sequential_route.get('mode')})"
                    )

            elif sequential_route:
                print(
                    "  Sequential route: Unavailable -",
                    sequential_route.get("reason")
                )
                print(
                    "  Original research-base estimate:",
                    activity.get("travel_time_from_base_minutes"),
                    "minutes"
                )

            else:
                print(
                    "  Travel time from research base:",
                    activity.get("travel_time_from_base_minutes"),
                    "minutes (not a sequential leg)"
                )

            print(
                "  Visitor access indicator:",
                activity["accessibility_note"]
            )

            if activity.get("visitor_access_mode"):
                print(
                    "  Visitor access evidence category:",
                    activity["visitor_access_mode"]
                )

            for evidence_item in activity.get("accessibility_evidence", []):
                print("  Access evidence:", evidence_item)

            nearby_evidence = activity.get("nearby_infrastructure_evidence", [])
            if nearby_evidence:
                print("  Nearby mapped infrastructure (leads only):")
                for feature in nearby_evidence:
                    print(
                        "   -",
                        feature.get("name") or feature.get("category"),
                        "|",
                        feature.get("category"),
                        "|",
                        feature.get("distance_metres"),
                        "m"
                    )
                print("  Important: proximity does not confirm a connected visitor route.")

            if activity.get("accessibility_confidence_note"):
                print(
                    "  Access caveat:",
                    activity["accessibility_confidence_note"]
                )

            if activity.get("planner_access_warning"):
                print(
                    "  Planner access warning:",
                    activity["planner_access_warning"]
                )

        if day.get("optional_alternatives"):
            print("\n  OPTIONAL ALTERNATIVES (NOT SCHEDULED)")
            for alternative in day["optional_alternatives"]:
                print(
                    "  -",
                    alternative.get("place_name"),
                    "|",
                    alternative.get("reason")
                )

        print("\n  Notes:", day["daily_notes"])

    print("\n" + "=" * 70)
    print("SUGGESTED BUDGET ALLOCATION")
    print("=" * 70)

    budget = result["budget"]

    if budget["total_budget"] is not None:

        print(
            "Total budget:",
            budget["total_budget"],
            budget["currency"]
        )

        for category, details in budget["allocation"].items():

            print(
                f"{category.title()}: "
                f"{details['percentage']}% | "
                f"{details['amount']:,.2f} {budget['currency']}"
            )

    else:
        print(budget["note"])

    print("\nBudget note:")
    print(budget["note"])
    if budget.get("unpriced_components"):
        print("Unpriced components:")
        for component in budget["unpriced_components"]:
            print("-", component)

    dietary = result.get("dietary_planning", {})
    if dietary:
        print("\nDIETARY PLANNING")
        print("Status:", dietary.get("status"))
        print("Preferences:", ", ".join(dietary.get("preferences", [])) or "None")
        print("Note:", dietary.get("note"))

    if budget.get("status") == "allocation_calculated":
        print(
            "Budget allocation status: Suggested planning allocation "
            "calculated; actual market prices are not verified."
        )

    routing_summary = result.get("routing_summary")

    if routing_summary:
        print("\nSEQUENTIAL ROUTING SUMMARY")
        print("Legs calculated:", routing_summary.get("legs_calculated"))
        print("Legs unavailable:", routing_summary.get("legs_unavailable"))
        print("Route origin note:", routing_summary.get("route_origin_note"))

        if routing_summary.get("intercity_transfers_not_calculated"):
            print("Inter-city transfers still to calculate:")

            for transfer in routing_summary["intercity_transfers_not_calculated"]:
                print(
                    "-",
                    transfer.get("from"),
                    "to",
                    transfer.get("to")
                )

        intercity_comparisons = result.get("intercity_comparison", [])

        if intercity_comparisons:
            print("\nINTER-CITY TRANSPORT COMPARISON")

            for comparison in intercity_comparisons:

                print(
                    comparison.get("from"),
                    "->",
                    comparison.get("to")
                )

                print(
                    "  Transfer date:",
                    comparison.get("transfer_date") or "unresolved",
                    "| itinerary day:",
                    comparison.get("transfer_day_number") or "unresolved"
                )

                print(
                    "  Requested departure:",
                    comparison.get("requested_departure_time") or "not specified",
                    "| window:",
                    comparison.get("departure_window") or "not available"
                )

                driving = comparison.get("driving", {})

                if driving.get("status") == "calculated":
                    print(
                        "  Driving:",
                        driving.get("distance_km"), "km,",
                        driving.get("duration_minutes"), "minutes"
                    )
                else:
                    print(
                        "  Driving:",
                        driving.get("status"),
                        driving.get("reason", "")
                    )

                transit = comparison.get("public_transport", {})

                if transit.get("status") == "calculated":

                    for option_number, option in enumerate(
                        transit.get("options", []),
                        start=1
                    ):
                        print(
                            f"  Public transport option {option_number}:",
                            option.get("duration_minutes"), "minutes;",
                            option.get("transfers"), "transfer(s);",
                            "departure:", option.get("departure"),
                            "arrival:", option.get("arrival")
                        )

                else:
                    print(
                        "  Public transport:",
                        transit.get("status"),
                        transit.get("reason", "")
                    )

                recommendation = comparison.get("recommendation") or {}

                if recommendation.get("mode"):
                    print(
                        "  Faster option:",
                        recommendation.get("mode"),
                        "-",
                        recommendation.get("reason")
                    )
                else:
                    print(
                        "  Recommendation:",
                        recommendation.get("reason", "Not available.")
                    )

    route_quality = result.get("route_quality_summary")

    if route_quality:
        print("\nROUTE-AWARE DAILY VALIDATION")
        print(
            "Days requiring review:",
            route_quality.get("days_review_required")
        )

        for day_result in route_quality.get("days", []):

            print(
                f"Day {day_result.get('day')}: "
                f"{day_result.get('calculated_route_minutes')} min total route time, "
                f"{day_result.get('calculated_driving_minutes')} min driving, "
                f"{day_result.get('intercity_transfer_minutes')} min inter-city transfer - "
                f"{day_result.get('status')}"
            )

            if day_result.get("issues"):
                for issue in day_result["issues"]:
                    print("  Review:", issue)

        print("Note:", route_quality.get("note"))

    reallocation = result.get("reallocation_report")
    if reallocation:
        print("\nDETERMINISTIC ITINERARY REALLOCATION")
        print("Status:", reallocation.get("status"))
        for item in reallocation.get("days_filled", []):
            print(
                f"  Day {item.get('day')} | {item.get('destination')} | "
                f"{item.get('place_name')} | duration: "
                f"{item.get('activity_duration_status')}"
            )
        if reallocation.get("flexible_days_remaining"):
            print("Flexible days retained:", reallocation.get("flexible_days_remaining"))
        print("Note:", reallocation.get("note"))

    itinerary_quality = result.get("itinerary_quality")
    if itinerary_quality:
        print("\nITINERARY STRUCTURAL QUALITY REVIEW")
        print("Status:", itinerary_quality.get("status"))
        print(
            "Flexible non-departure days:",
            itinerary_quality.get("flexible_non_departure_days")
        )
        print(
            "Days with unknown activity durations:",
            itinerary_quality.get("days_with_unknown_activity_durations")
        )
        if itinerary_quality.get("destination_sequence_breaks"):
            print("Destination sequence breaks:")
            for issue in itinerary_quality["destination_sequence_breaks"]:
                print(
                    f"  Day {issue.get('day')}: {issue.get('destination')} - "
                    f"{issue.get('issue')}"
                )
        print("Note:", itinerary_quality.get("note"))

    if result.get("excluded_attractions"):
        print("\nATTRACTIONS EXCLUDED BY ACCESS SCREEN")

        for item in result["excluded_attractions"]:
            print(
                "-",
                item.get("name"),
                "|",
                item.get("destination"),
                "|",
                item.get("reason")
            )

    if result.get("safety_adjustments"):
        print("\nPRE-ROUTE SAFETY ADJUSTMENTS")
        for item in result["safety_adjustments"]:
            print(
                f"- Day {item.get('day')}: {item.get('place_name')} - "
                f"{item.get('action')}: {item.get('reason')}"
            )

    print("\nPLANNING WARNINGS")

    if result["planning_warnings"]:

        for warning in result["planning_warnings"]:
            print("-", warning)

    else:
        print("No additional warnings.")

    print("\n" + "=" * 70)
    print("PLAN DISPLAY COMPLETED")
    print("=" * 70)


# ---------------------------------------------------------
# 14. MODULE TEST
# ---------------------------------------------------------

if __name__ == "__main__":

    print(
        "\nThis agent is designed to receive the output "
        "dictionaries from the existing Travel Request "
        "and Travel Research Agents."
    )

    print(
        "\nImport create_travel_plan() into the integration "
        "workflow to run it with real agent outputs."
    )

    print(
        "\nNo API request has been made by this standalone "
        "module check."
    )
