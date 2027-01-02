
import streamlit as st
from datetime import date
from pathlib import Path
import html
import textwrap
import logging

from ui.error_handling import workflow_error_message, technical_error_summary
from ui.trip_dates import calculate_trip_duration
from observability.performance import performance_summary

from streamlit_searchbox import st_searchbox
from tools.destination_resolver import search_destination_suggestions
from agents.theme_selection import resolve_theme_selection

# ==========================================================
# TRAVELLER.AI
# Main Application
# Author: Raghavendran GR
# ==========================================================

logger = logging.getLogger("traveller_ai.streamlit")

st.set_page_config(
    page_title="Traveller.AI | Thoughtful Journeys",
    page_icon="✈️",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# ==========================================================
# ASSET CONFIGURATION
# ==========================================================

BASE_DIR = Path(__file__).parent
ASSET_DIR = BASE_DIR / "assets"

logo_path = None

for extension in [".png", ".jpg", ".jpeg", ".webp"]:
    candidate = ASSET_DIR / f"Logo{extension}"

    if candidate.exists():
        logo_path = candidate
        break


# ==========================================================
# HTML RENDERING HELPER
# ==========================================================

def render_html(content):
    """
    Render HTML directly using Streamlit's HTML renderer.
    """
    st.html(textwrap.dedent(content).strip())




def render_live_workflow_update(placeholder, event):
    """Render real workflow outputs as graph nodes finish, not just status text."""
    if not placeholder or not isinstance(event, dict):
        return
    node = event.get("node", "")
    state = event.get("state") or {}
    result = state.get("result") or {}
    research = state.get("research_result") or result.get("research_result") or {}
    plan = state.get("plan_result") or result.get("plan_result") or {}

    with placeholder.container():
        if node == "research_destination" and isinstance(research, dict):
            event = research.get("destination_event") or {}
            destination = event.get("destination") or {}
            destination_info = destination.get("destination") if isinstance(destination, dict) else {}
            destination_info = destination_info if isinstance(destination_info, dict) else {}
            display_name = destination_info.get("display_name") or destination_info.get("name") or "Destination"
            places = destination.get("research", {}).get("results", []) if isinstance(destination, dict) else []
            if event.get("status") == "failed":
                failure = event.get("failure") or {}
                st.warning(f"Research for {failure.get('display_name') or 'a destination'} could not be completed: {failure.get('error') or 'Provider error'}")
            else:
                st.markdown(f"### Research ready: {display_name}")
                st.write(f"Destination {event.get('completed_index', '?')} of {event.get('total_destinations', '?')} completed · {len(places)} places returned. Other destinations are still being researched.")
                if places:
                    st.write(" · ".join(str(place.get("name") or place.get("title") or "Place") for place in places[:8] if isinstance(place, dict)))
        elif node == "research_destinations" and isinstance(research, dict):
            st.markdown("### Research results are ready")
            st.write(
                f"{research.get('destinations_researched', 0)} destination(s) researched; "
                f"{research.get('places_discovered_total', 0)} places discovered. "
                "Visitor-access checks and itinerary planning are continuing."
            )
            destinations = research.get("destinations", []) or research.get("destination_results", []) or []
            for item in destinations[:2]:
                if not isinstance(item, dict):
                    continue
                name = item.get("display_name") or item.get("name") or "Researched destination"
                places = item.get("places", []) or item.get("attractions", []) or []
                st.markdown(f"**{name}**")
                if places:
                    st.write(" · ".join(
                        str(place.get("name") or place.get("title") or "Place")
                        for place in places[:6] if isinstance(place, dict)
                    ))
        elif node == "enrich_access":
            st.info("Initial destination research is displayed above. Visitor-access evidence has now been collected; travel knowledge and itinerary planning are continuing.")
        elif node == "retrieve_travel_knowledge":
            knowledge = state.get("travel_knowledge_result") or result.get("travel_knowledge_result") or {}
            count = knowledge.get("result_count", 0) if isinstance(knowledge, dict) else 0
            st.info(f"Travel knowledge retrieval completed ({count} passage(s)). Itinerary planning is continuing.")
        elif node == "create_itinerary" and isinstance(plan, dict):
            st.markdown("### Draft itinerary is ready")
            if plan.get("trip_title"):
                st.write(plan["trip_title"])
            days = plan.get("itinerary", []) or []
            st.write(f"The planner has prepared {len(days)} itinerary day(s). Final route validation is continuing.")
            for day in days[:2]:
                if isinstance(day, dict):
                    st.markdown(f"**{day.get('day_label') or day.get('day') or 'Day'}**")
                    activities = day.get("activities", []) or []
                    for activity in activities[:4]:
                        if isinstance(activity, dict):
                            label = activity.get("activity") or activity.get("name") or activity.get("title")
                            if label:
                                st.write(f"• {label}")



# ==========================================================
# DESTINATION AUTOCOMPLETE
# ==========================================================

def search_destination_options(search_term: str):
    """Return destination suggestions without exposing database exceptions."""
    term = (search_term or "").strip()
    if len(term) < 2:
        return []
    try:
        records = search_destination_suggestions(term, limit=10)
    except Exception:
        logger.exception("Destination autocomplete lookup failed.")
        st.session_state["destination_autocomplete_error"] = True
        return []
    st.session_state.pop("destination_autocomplete_error", None)
    options = []
    for record in records:
        name = record.get("name") or record.get("country_name") or "Unknown destination"
        entity_type = (record.get("entity_type") or "place").title()
        country = record.get("country_name")
        label = f"{name} — {entity_type} · {country}" if country and entity_type.lower() != "country" else f"{name} — {entity_type}"
        options.append((label, record))
    return options


def get_destination_selection(value):
    """Normalise the searchbox return value into (display text, record)."""
    if isinstance(value, dict):
        record = value
        entity_type = record.get("entity_type")
        name = record.get("name") or record.get("country_name") or ""
        country = record.get("country_name")

        if entity_type == "country":
            display = name
        elif country:
            display = f"{name}, {country}"
        else:
            display = name
        return display.strip(), record

    if isinstance(value, str):
        return value.strip(), None

    return "", None


# ==========================================================
# WORKFLOW RESULT RENDERING
# ==========================================================

def render_travel_workflow_result(workflow_result):
    """Render the structured result returned by Traveller.AI orchestration."""

    status = workflow_result.get("status")

    if status == "needs_clarification":
        st.warning("A little more information is needed before we can plan this journey.")
        if workflow_result.get("stage") == "destination_integrity":
            st.error("Destination mismatch detected. Research and itinerary generation were safely stopped.")
        for question in workflow_result.get("clarifications_required", []):
            st.write(f"• {question}")
        return

    if status != "completed":
        st.error(workflow_error_message(workflow_result))
        if workflow_result.get("research_failures"):
            st.write("Destinations that could not be researched:")
            for name in workflow_result["research_failures"]:
                st.write(f"• {name}")
        st.info("No itinerary has been presented as complete. You can try again later or refine the destination.")
        with st.expander("Technical diagnostics (for troubleshooting)"):
            st.caption("These details can help diagnose a problem. The message above is the traveller-facing explanation.")
            st.json({
                "failed_stage": workflow_result.get("failed_stage", workflow_result.get("stage")),
                "error_category": workflow_result.get("error_category"),
                "error_retryable": workflow_result.get("error_retryable"),
                "errors": workflow_result.get("errors", []),
                "messages": workflow_result.get("messages", []),
            })
        return

    request_result = workflow_result.get("travel_request_result", {}) or {}
    research_result = workflow_result.get("research_result", {}) or {}
    plan = workflow_result.get("plan_result", {}) or {}
    trip_details = request_result.get("trip_details", {}) or {}
    travel_knowledge = workflow_result.get("travel_knowledge_result", {}) or {}

    st.success("Your journey plan is ready.")
    performance = performance_summary(workflow_result)
    if performance.get("nodes") or performance.get("workflow_runs"):
        with st.expander("Execution performance (diagnostics)", expanded=False):
            total_seconds = performance.get("total_duration_seconds")
            if isinstance(total_seconds, (int, float)):
                st.metric("Workflow execution time", f"{total_seconds:.2f} seconds")
            node_rows = performance.get("nodes", [])
            if node_rows:
                st.markdown("**LangGraph stage timings**")
                st.dataframe(
                    [
                        {
                            "Stage": item.get("node", "Unknown"),
                            "Duration (seconds)": round(item.get("duration_seconds", 0), 3),
                        }
                        for item in node_rows
                    ],
                    hide_index=True,
                    use_container_width=True,
                )
            run_rows = performance.get("workflow_runs", [])
            if run_rows:
                st.caption(
                    "Workflow entry-point timings: "
                    + ", ".join(
                        f"{item.get('mode', 'run')} {item.get('duration_seconds', 0):.2f}s"
                        for item in run_rows
                    )
                )
            st.caption(
                "Stage timings measure the complete LangGraph node, including its internal "
                "agent and provider calls. MCP client logs separately record tool-call "
                "duration, retries and failures."
            )
    st.markdown("### Your journey at a glance")
    st.write(plan.get("trip_title", "Your Traveller.AI journey"))
    if plan.get("planning_summary"):
        st.write(plan["planning_summary"])

    # RAG passages are supplied to the itinerary planner as supplementary
    # travel knowledge. They do not override researched attractions, verified
    # access evidence, route details, prices, or the traveller's trip constraints.
    with st.expander("Travel knowledge retrieval", expanded=False):
        rag_status = travel_knowledge.get("status", "not_reported")
        rag_count = travel_knowledge.get("result_count", 0) or 0

        if rag_status == "completed":
            st.success(f"Retrieved {rag_count} relevant travel knowledge passage(s).")
        elif rag_status == "failed":
            st.warning("Travel knowledge retrieval was unavailable for this request.")
            rag_error = travel_knowledge.get("error")
            if rag_error:
                st.caption(str(rag_error.get("message", rag_error)) if isinstance(rag_error, dict) else str(rag_error))
        elif rag_status == "disabled":
            st.info("Travel knowledge retrieval was disabled for this request.")
        else:
            st.info("No travel knowledge retrieval status was returned.")

        rag_results = travel_knowledge.get("results", []) or []
        if rag_results:
            for index, item in enumerate(rag_results, start=1):
                if not isinstance(item, dict):
                    continue
                title = (
                    item.get("source_title")
                    or item.get("destination_name")
                    or f"Retrieved passage {index}"
                )
                category = item.get("knowledge_category") or item.get("category") or "general"
                similarity = item.get("similarity")
                if similarity is None:
                    similarity = item.get("similarity_score")
                heading = f"{index}. {title} · {category}"
                if isinstance(similarity, (int, float)):
                    heading += f" · similarity {similarity:.3f}"
                with st.container(border=True):
                    st.markdown(f"**{heading}**")
                    content = item.get("content") or item.get("text") or ""
                    if content:
                        st.write(content)
                    source_url = item.get("source_url") or item.get("url")
                    if source_url:
                        st.markdown(f"[Source reference]({source_url})")
        elif rag_status == "completed":
            st.caption("The retrieval service completed but returned no matching passages.")

        st.caption(
            "Integration note: retrieved passages are also supplied to the itinerary planner "
            "as supplementary travel knowledge. They may help provide general context, but "
            "they cannot introduce or replace researched attractions, verified access evidence, "
            "route details, prices, or the dates, budget and preferences supplied for this trip."
        )

    col_a, col_b, col_c = st.columns(3)
    with col_a:
        st.metric("Destinations researched", research_result.get("destinations_researched", 0))
    with col_b:
        st.metric("Places discovered", research_result.get("places_discovered_total", 0))
    with col_c:
        budget = (trip_details.get("budget") or {})
        amount = budget.get("amount")
        currency = budget.get("currency", "")
        st.metric("Trip budget", f"{currency} {amount:,.0f}" if isinstance(amount, (int, float)) else "Not specified")

    itinerary = plan.get("itinerary", [])
    st.markdown("### Your day-by-day itinerary")

    if not itinerary:
        st.warning("The planner returned no day-wise itinerary.")
    else:
        for day in itinerary:
            day_number = day.get("day", "?")
            destination_name = day.get("destination", "Destination")
            theme = day.get("theme", "")
            heading = f"Day {day_number} · {destination_name}"
            if theme:
                heading += f" — {theme}"
            with st.expander(heading, expanded=(day_number == 1)):
                activities = day.get("activities", []) or []
                final_plan = day.get("final_day_departure_plan") or {}
                if final_plan:
                    departure_source = final_plan.get("departure_time_source")
                    source_label = "assumed 16:00 departure" if departure_source == "default_assumption" else "departure time supplied by traveller"
                    st.info(
                        f"Final-day sightseeing cutoff: **{final_plan.get('sightseeing_cutoff_time')}**. "
                        f"After this time, begin the return transfer to **{final_plan.get('departure_point')}**. "
                        f"Departure: {final_plan.get('departure_time')} ({source_label}). "
                        f"Estimated transfer: {final_plan.get('transfer_minutes')} minutes (traveller-provided estimate; not live-routed)."
                    )
                if not activities:
                    st.write("This day has been left flexible or reserved for departure.")
                for activity in activities:
                    st.markdown(f"**{activity.get('place_name', 'Planned activity')}**")
                    if activity.get("start_time") and activity.get("end_time"):
                        st.caption(f"{activity['start_time']}–{activity['end_time']}")
                    elif activity.get("time_of_day"):
                        st.caption(activity["time_of_day"])
                    if activity.get("activity_description"):
                        st.write(activity["activity_description"])
                    duration = activity.get("estimated_activity_minutes") or activity.get("planned_duration_minutes")
                    if duration:
                        st.caption(f"Estimated/planned activity time: {duration} minutes")
                    route = activity.get("sequential_route", {}) or {}
                    if route.get("status") == "calculated":
                        st.caption(
                            f"Route from {route.get('origin_name', 'previous stop')}: "
                            f"{route.get('distance_km')} km · "
                            f"{route.get('duration_minutes')} min · "
                            f"{route.get('mode', 'route mode')}"
                        )
                    st.divider()

                if day.get("daily_notes"):
                    st.caption(day["daily_notes"])

                alternatives = day.get("optional_alternatives", []) or []
                if alternatives:
                    st.markdown("**Optional alternatives**")
                    for item in alternatives:
                        if isinstance(item, dict):
                            st.write(f"• {item.get('place_name', item.get('name', 'Alternative'))}")
                        else:
                            st.write(f"• {item}")

    warnings = plan.get("planning_warnings", []) or []
    if warnings:
        st.markdown("### Important planning notes")
        for warning in warnings:
            st.warning(warning)

    with st.expander("See planning and research details"):
        st.write("**Research status:**", research_result.get("research_status"))
        st.write("**Budget allocation and planner diagnostics**")
        if plan.get("budget_allocation"):
            st.json(plan["budget_allocation"])
        st.write("**Route and itinerary quality**")
        for key in ("routing_summary", "intercity_comparison", "route_validation", "itinerary_quality", "reallocation_report"):
            if plan.get(key) is not None:
                st.write(key.replace("_", " ").title())
                st.json(plan[key])



# ==========================================================
# DESIGN SYSTEM
# ==========================================================

st.markdown("""
<style>

@import url(
'https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@400;500;600;700;800&family=Playfair+Display:wght@500;600;700&display=swap'
);

:root {
    --teal: #079C91;
    --teal-dark: #087F76;
    --teal-light: #DDF4EF;
    --orange: #FF7417;
    --yellow: #FFB51B;
    --cream: #FFFFFF;
    --soft-bg: #F8FAF8;
    --dark: #244641;
    --muted: #77847F;
    --border: #E9EFEB;
}

/* GENERAL PAGE */

.stApp {
    background: var(--cream);
    color: var(--dark);
    font-family: 'Manrope', sans-serif;
}

header[data-testid="stHeader"] {
    background: transparent;
}

#MainMenu,
footer,
[data-testid="stDeployButton"],
[data-testid="stToolbar"] {
    display: none !important;
}

.block-container {
    max-width: 1320px;
    padding-top: 1rem;
    padding-bottom: 3rem;
}

h1, h2, h3, p, label {
    font-family: 'Manrope', sans-serif;
}

h1, h2, h3 {
    color: var(--dark);
}

/* NAVIGATION */

.nav-label {
    text-align: center;
    padding-top: 15px;
    color: #48635D;
    font-size: 14px;
    font-weight: 600;
}

.nav-label:hover {
    color: var(--teal);
}

/* HERO SECTION */

.hero {
    position: relative;
    min-height: 400px;
    border-radius: 24px;
    overflow: hidden;
    margin-top: 12px;
    margin-bottom: 35px;

    background-image:
        linear-gradient(
            90deg,
            rgba(13, 52, 47, 0.78),
            rgba(13, 52, 47, 0.28),
            rgba(13, 52, 47, 0.02)
        ),
        url("https://images.unsplash.com/photo-1470770841072-f978cf4d019e?auto=format&fit=crop&w=2000&q=90");

    background-position: center;
    background-size: cover;

    display: flex;
    flex-direction: column;
    justify-content: center;

    padding: 55px;
}

.hero-eyebrow {
    color: #E6F5EF;
    font-size: 12px;
    font-weight: 800;
    letter-spacing: 2px;
    text-transform: uppercase;
    margin-bottom: 15px;
}

.hero h1 {
    font-family: 'Playfair Display', serif;
    font-size: 58px;
    font-weight: 600;
    line-height: 1.12;
    color: white;
    max-width: 650px;
    margin: 0 0 17px 0;
}

.hero p {
    color: white;
    font-size: 17px;
    line-height: 1.8;
    max-width: 520px;
}

/* SECTION HEADINGS */

.section-heading {
    font-family: 'Playfair Display', serif;
    font-size: 32px;
    font-weight: 600;
    color: var(--dark);
    margin-top: 32px;
    margin-bottom: 6px;
}

.section-subtitle {
    font-size: 14px;
    color: var(--muted);
    margin-bottom: 20px;
    line-height: 1.7;
}

.eyebrow-small {
    color: var(--teal-dark);
    text-transform: uppercase;
    font-size: 11px;
    letter-spacing: 1.7px;
    font-weight: 800;
    margin-bottom: 6px;
}

/* SEARCH PANEL */

div[data-testid="stVerticalBlockBorderWrapper"] {
    border: 1px solid var(--border);
    border-radius: 18px;
    background: #FFFFFF;
}

.stTextInput label,
.stDateInput label,
.stNumberInput label {
    font-family: 'Manrope', sans-serif;
    color: var(--dark);
    font-weight: 700;
    font-size: 13px;
}

.stTextInput input,
.stDateInput input,
.stNumberInput input {
    background: #FFFFFF;
    border: 1px solid #E2EAE5;
    border-radius: 10px;
    min-height: 45px;
    font-family: 'Manrope', sans-serif;
}

.stTextInput input:focus,
.stDateInput input:focus,
.stNumberInput input:focus {
    border-color: var(--teal);
    box-shadow: 0 0 0 1px var(--teal);
}

/* BUTTONS */

.stButton > button,
.stFormSubmitButton > button {
    background: var(--teal);
    color: #FFFFFF;
    border: none;
    border-radius: 11px;
    min-height: 47px;
    font-weight: 700;
    font-family: 'Manrope', sans-serif;
    transition: all 0.25s ease;
}

.stButton > button:hover,
.stFormSubmitButton > button:hover {
    background: var(--teal-dark);
    color: white;
    transform: translateY(-2px);
}

/* DESTINATION CARDS */

.destination-card {
    position: relative;
    overflow: hidden;
    border-radius: 17px;
    background: white;
    border: 1px solid var(--border);
    margin-bottom: 12px;
    transition: transform 0.25s ease, box-shadow 0.25s ease;
}

.destination-card:hover {
    transform: translateY(-5px);
    box-shadow: 0 12px 30px rgba(25, 80, 65, 0.12);
}

.destination-image {
    width: 100%;
    height: 210px;
    object-fit: cover;
    display: block;
    transition: transform 0.35s ease;
}

.destination-card:hover .destination-image {
    transform: scale(1.04);
}

.destination-info {
    padding: 15px 16px 17px;
}

.destination-title {
    font-family: 'Manrope', sans-serif;
    font-size: 16px;
    font-weight: 800;
    color: var(--dark);
}

.destination-caption {
    font-size: 12px;
    color: var(--muted);
    margin-top: 5px;
}

/* BENEFITS SECTION */

.feature-card {
    background: #F8FBF9;
    border: 1px solid var(--border);
    border-radius: 15px;
    padding: 22px 15px;
    min-height: 135px;
    text-align: center;
}

.feature-icon {
    font-size: 25px;
    color: var(--teal);
    margin-bottom: 9px;
}

.feature-title {
    font-size: 14px;
    font-weight: 800;
    color: var(--dark);
}

.feature-description {
    font-size: 11px;
    color: var(--muted);
    margin-top: 5px;
}

/* FOOTER */

.footer {
    border-top: 1px solid var(--border);
    margin-top: 45px;
    padding: 28px 0 10px;
    text-align: center;
    color: var(--muted);
    font-size: 12px;
}

.footer-brand {
    font-family: 'Manrope', sans-serif;
    font-size: 18px;
    font-weight: 800;
    color: var(--teal);
}

/* RESPONSIVE DESIGN */

@media (max-width: 768px) {

    .hero {
        min-height: 300px;
        padding: 28px;
    }

    .hero h1 {
        font-size: 38px;
    }

    .section-heading {
        font-size: 27px;
    }

    .destination-image {
        height: 160px;
    }
}

</style>
""", unsafe_allow_html=True)


# ==========================================================
# NAVIGATION
# ==========================================================

nav1, nav2, nav3, nav4 = st.columns([4, 1, 1, 1])

with nav1:

    if logo_path:
        st.image(str(logo_path), width=235)

    else:
        render_html("""
        <div style="font-size:27px;font-weight:800;color:#079C91;">
            Traveller.<span style="color:#FF7417">AI</span>
        </div>
        """)

with nav2:
    render_html("""
    <div class="nav-label">Explore</div>
    """)

with nav3:
    render_html("""
    <div class="nav-label">My Trips</div>
    """)

with nav4:
    render_html("""
    <div class="nav-label">Sign in</div>
    """)


# ==========================================================
# HERO SECTION
# ==========================================================

render_html("""
<div class="hero">

    <div class="hero-eyebrow">
        A world of possibilities awaits
    </div>

    <h1>
        Your next journey<br>
        starts here.
    </h1>

    <p>
        Discover places, compare possibilities and
        create journeys that feel like yours.
    </p>

</div>
""")


# ==========================================================
# TRAVEL SEARCH
# ==========================================================

render_html("""
<div class="eyebrow-small">
    LET THE JOURNEY BEGIN
</div>

<div class="section-heading">
    Where would you like to go?
</div>
""")

render_html("""
<div class="section-subtitle">
    A country, city or simply a travel idea.
    We will help you explore the possibilities.
</div>
""")

with st.container(border=True):

    # Live location and date widgets are intentionally outside the form.
    # Streamlit forms defer updates until submit and therefore cannot refresh
    # autocomplete suggestions or the derived duration while the user types.
    destination_selection = st_searchbox(
        search_function=search_destination_options,
        placeholder="Type a destination (e.g. Switzerland, Lucerne, Goa)",
        label="Destination", default=None, default_use_searchterm=False,
        rerun_on_update=True, debounce=300, key="traveller_destination_search",
    )
    destination, selected_destination_record = get_destination_selection(destination_selection)
    if st.session_state.get("destination_autocomplete_error"):
        st.caption("Destination suggestions are temporarily unavailable; manual entry is still supported.")

    st.markdown("**When would you like to travel?**")
    date_col1, date_col2, date_col3 = st.columns([1, 1, 1])
    with date_col1:
        travel_start_date = st.date_input(
            "Start date (optional)", value=None, min_value=date.today(),
            help="Leave blank if your dates are flexible."
        )
    with date_col2:
        travel_end_date = st.date_input(
            "End date (optional)", value=None, min_value=date.today(),
            help="When both dates are selected, trip duration is calculated automatically."
        )
    with date_col3:
        calculated_duration = calculate_trip_duration(travel_start_date, travel_end_date)
        if calculated_duration is not None:
            duration = calculated_duration
            st.metric("Trip duration", f"{duration} days", help="Calculated automatically from the selected dates, inclusive.")
        elif travel_start_date and travel_end_date:
            duration = 7
            st.error("End date must be on or after the start date.")
        else:
            duration = st.number_input("Duration (days)", min_value=1, max_value=60, value=7,
                                       help="Used only when both travel dates are not provided.")

    # These searchable location controls are outside the form for live suggestions.
    location_col1, location_col2 = st.columns(2)
    with location_col1:
        origin_selection = st_searchbox(
            search_function=search_destination_options,
            placeholder="e.g. Bengaluru", label="Starting city (optional)",
            default=None, default_use_searchterm=False, rerun_on_update=True,
            debounce=300, key="traveller_origin_search",
        )
        origin_city, _origin_record = get_destination_selection(origin_selection)
    with location_col2:
        return_city_selection = st_searchbox(
            search_function=search_destination_options,
            placeholder="e.g. Zurich", label="Final departure city (optional)",
            default=None, default_use_searchterm=False, rerun_on_update=True,
            debounce=300, key="traveller_return_city_search",
        )
        return_departure_city, _return_city_record = get_destination_selection(return_city_selection)

    with st.form("travel_search_form"):
        st.markdown("**Budget and travellers**")
        col1, col2 = st.columns(2)
        with col1:
            budget = st.number_input("Total budget (₹)", min_value=5000, value=200000, step=5000)
        with col2:
            travellers = st.number_input("Travellers", min_value=1, max_value=20, value=2)

        theme_options = [
            "Nature & Landscapes", "Adventure & Outdoors", "Culture & Heritage",
            "Food & Culinary", "Beaches & Islands", "Wildlife & Nature",
            "Art & Architecture", "Relaxation & Wellness", "Shopping & City Life",
            "Family & Kids",
        ]
        mix_all_themes = st.checkbox(
            "Mix of all themes", value=False,
            help="Consider every theme, prioritising only relevant researched experiences."
        )
        individual_theme_selection = st.multiselect(
            "Travel interests", options=theme_options, disabled=mix_all_themes,
            help="Select multiple interests, or choose Mix of all themes."
        )
        selected_themes, theme_selection_mode = resolve_theme_selection(
            theme_options, individual_theme_selection, mix_all=mix_all_themes,
        )

        st.markdown("**Food preference**")
        dietary_preference = st.selectbox(
            "Food preference",
            ["No preference", "Vegetarian (no egg)", "Vegetarian (eggs acceptable)", "Vegan"],
            index=0,
        )

        st.markdown("**Return journey (optional)**")
        return_col1, return_col2 = st.columns(2)
        with return_col1:
            return_departure_time = st.text_input(
                "Return departure time (24-hour HH:MM)", placeholder="e.g. 18:30",
                help="Your flight/train home, not an inter-city transfer."
            )
            return_departure_point = st.text_input(
                "Airport or station name", placeholder="e.g. Zurich Airport"
            )
        with return_col2:
            return_departure_point_type = st.selectbox(
                "Departure point type", options=["Not specified", "airport", "station"], index=0,
            )
            return_departure_transfer_minutes = st.number_input(
                "Estimated transfer to departure point (minutes)", min_value=0, max_value=360,
                value=None, step=5,
                help="Optional estimate from your final accommodation/area to the airport or station."
            )
        submitted = st.form_submit_button("Plan my journey →", use_container_width=True)

    if submitted:

        if not destination.strip():
            st.warning("Please enter a destination before continuing.")
        else:
            # Convert the existing form fields into a natural-language request.
            if travel_start_date and travel_end_date:
                if travel_end_date < travel_start_date:
                    st.error("End date cannot be earlier than start date.")
                    st.stop()
                calculated_duration = (travel_end_date - travel_start_date).days + 1
                duration = calculated_duration
                date_text = (f"from {travel_start_date.strftime('%d %B %Y')} "
                             f"to {travel_end_date.strftime('%d %B %Y')}")
            elif travel_start_date:
                date_text = f"starting on {travel_start_date.strftime('%d %B %Y')} with flexible return date"
            else:
                date_text = "with flexible travel dates"
            origin_text = (
                f"The trip starts from {origin_city.strip()}. "
                if origin_city.strip() else ""
            )
            dietary_text = (
                f"Food preference: {dietary_preference}. "
                if dietary_preference != "No preference" else ""
            )
            if theme_selection_mode == "mix_all":
                theme_text = (
                    "Travel theme preference: MIX OF ALL THEMES. Consider the full "
                    "theme range, but include and prioritise only themes supported "
                    "by relevant researched experiences at this destination. "
                    "Do not invent experiences to fill a theme. "
                )
            elif selected_themes:
                theme_text = (
                    "Preferred travel themes: " + ", ".join(selected_themes) + ". "
                )
            else:
                theme_text = (
                    "No specific travel themes selected; create a balanced itinerary. "
                )
            user_request = (
                f"DESTINATION TO VISIT: {destination.strip()}. "
                f"STARTING CITY / ORIGIN ONLY (not a destination): {origin_city.strip() if origin_city.strip() else 'Not provided'}. "
                f"I want to visit only the destination named above for {int(duration)} days, "
                f"{date_text}, with a total group budget of INR {int(budget)}, "
                f"for {int(travellers)} traveller(s). "
                f"{dietary_text}{theme_text}"
                + (f"Final return departure: {return_departure_city.strip()} at {return_departure_time.strip() if return_departure_time.strip() else '16:00 (Traveller.AI default assumption)'} from {return_departure_point.strip()} ({return_departure_point_type}); estimated transfer {int(return_departure_transfer_minutes)} minutes. " if return_departure_city.strip() and return_departure_point.strip() and return_departure_point_type != "Not specified" and return_departure_transfer_minutes is not None else "")
                + "IMPORTANT: Do not extract the starting city as a destination. Do not add any destination that is not in the destination field. "
                "Please identify and verify the requested destination, research suitable places, and create a realistic day-by-day itinerary. "
                "Do not invent destination coordinates or claim unverified prices."
            )

            st.session_state["travel_request"] = {
                "destination": destination.strip(),
                "selected_destination_record": selected_destination_record,
                "start_date": travel_start_date,
                "end_date": travel_end_date,
                "duration": int(duration),
                "budget": int(budget),
                "travellers": int(travellers),
                "origin_city": origin_city.strip() or None,
                "dietary_preference": dietary_preference,
                "selected_themes": selected_themes,
                "theme_selection_mode": theme_selection_mode,
                "return_departure_city": return_departure_city.strip() or None,
                "return_departure_time": return_departure_time.strip() or None,
                "return_departure_point": return_departure_point.strip() or None,
                "return_departure_point_type": None if return_departure_point_type == "Not specified" else return_departure_point_type,
                "return_departure_transfer_minutes": int(return_departure_transfer_minutes) if return_departure_city.strip() and return_departure_point.strip() and return_departure_point_type != "Not specified" and return_departure_transfer_minutes is not None else None,
                "user_request_text": user_request,
            }

            try:
                from orchestration.traveller_workflow_langgraph import prepare_travel_workflow

                # Pass form values as structured data so the request agent does not
                # need to re-extract values already supplied by the traveller.
                dietary_values = None
                if dietary_preference == "Vegetarian (no egg)":
                    dietary_values = ["vegetarian", "no egg"]
                elif dietary_preference == "Vegetarian (eggs acceptable)":
                    dietary_values = ["vegetarian", "eggs acceptable"]
                elif dietary_preference == "Vegan":
                    dietary_values = ["vegan"]

                trip_details_override = {
                    "duration_days": int(duration),
                    "travel_month": travel_start_date.strftime("%B") if travel_start_date else None,
                    "travel_year": int(travel_start_date.year) if travel_start_date else None,
                    "start_date": travel_start_date.isoformat() if travel_start_date else None,
                    "end_date": travel_end_date.isoformat() if travel_end_date else None,
                    "origin_city": origin_city.strip() or None,
                    "return_departure_city": return_departure_city.strip() or None,
                    "return_departure_time": return_departure_time.strip() or None,
                    "return_departure_point": return_departure_point.strip() or None,
                    "return_departure_point_type": None if return_departure_point_type == "Not specified" else return_departure_point_type,
                    "return_departure_transfer_minutes": int(return_departure_transfer_minutes) if return_departure_city.strip() and return_departure_point.strip() and return_departure_point_type != "Not specified" and return_departure_transfer_minutes is not None else None,
                    "budget": {"amount": int(budget), "currency": "INR", "basis": "total"},
                    "travellers": {"adults": int(travellers), "children": None, "infants": None},
                    "preferences": {"dietary": dietary_values, "accommodation": None,
                                    "travel_style": None, "other": []},
                }
                with st.status("Checking your destination and preparing research hubs...", expanded=True) as status_box:
                    live_updates = st.empty()
                    preparation = prepare_travel_workflow(
                        user_request=user_request,
                        progress_callback=status_box.write,
                        state_callback=lambda event: render_live_workflow_update(live_updates, event),
                        expected_destination=destination.strip(),
                        origin_city=origin_city.strip() or None,
                        selected_themes=selected_themes,
                        selected_destination=(
                            selected_destination_record
                            if selected_destination_record
                            and selected_destination_record.get("entity_type") in {"city", "region", "country"}
                            else None
                        ),
                        trip_details_override=trip_details_override,
                        use_mcp=True,
                        use_rag=True,
                    )
                    status_box.update(label="Destination preparation complete.", state="complete", expanded=False)

                if preparation.get("status") == "ready_for_hub_review":
                    st.session_state["travel_pending_preparation"] = preparation["prepared_state"]
                    st.session_state["travel_pending_hubs"] = preparation["destinations"]
                    st.session_state["travel_pending_request"] = st.session_state["travel_request"]
                    # Each new request starts with all newly proposed hubs selected.
                    for hub_index in range(len(preparation["destinations"])):
                        st.session_state[f"traveller_hub_{hub_index}"] = True
                    st.session_state.pop("travel_workflow_result", None)
                    st.rerun()
                else:
                    st.session_state["travel_workflow_result"] = preparation.get("result", {
                        "status": "failed", "error": "Destination preparation did not return a result."
                    })
                    render_travel_workflow_result(st.session_state["travel_workflow_result"])

            except Exception as error:
                logger.exception("Unexpected exception while preparing the Traveller.AI workflow.")
                st.error(
                    "Traveller.AI could not prepare your destination research. Please check "
                    "your destination and try again. If the problem continues, try again later."
                )
                with st.expander("Technical diagnostics (for troubleshooting)"):
                    st.code(technical_error_summary(error))


# Hub review is deliberately separated from the submitted form. The verified
# preparation payload stays in server-side Streamlit session state.
pending_preparation = st.session_state.get("travel_pending_preparation")
if pending_preparation:
    pending_hubs = st.session_state.get("travel_pending_hubs", []) or []
    st.markdown("### Review your research locations")
    st.write("Traveller.AI has identified these verified research hubs. Choose at least one to continue.")
    selected_hubs = []
    for index, hub in enumerate(pending_hubs):
        hub_name = hub.get("display_name") or hub.get("name") or "Verified research hub"
        country = hub.get("country_name")
        description = f"{hub_name}"
        if country and country not in hub_name:
            description += f" · {country}"
        key = f"traveller_hub_{index}"
        if key not in st.session_state:
            st.session_state[key] = True
        if st.checkbox(description, key=key):
            selected_hubs.append(hub)
    if st.button("Continue with selected locations →", type="primary", use_container_width=True):
        if not selected_hubs:
            st.warning("Please select at least one research hub.")
        else:
            try:
                from orchestration.traveller_workflow_langgraph import complete_travel_workflow
                with st.status("Researching your selected locations and building the itinerary...", expanded=True) as status_box:
                    live_updates = st.empty()
                    workflow_result = complete_travel_workflow(
                        prepared_state=pending_preparation,
                        selected_destinations=selected_hubs,
                        progress_callback=status_box.write,
                        state_callback=lambda event: render_live_workflow_update(live_updates, event),
                    )
                    if workflow_result.get("status") == "completed":
                        status_box.update(label="Your journey plan is ready.", state="complete", expanded=False)
                    elif workflow_result.get("status") == "needs_clarification":
                        status_box.update(label="A little more information is needed.", state="complete", expanded=True)
                    else:
                        status_box.update(label="The planning workflow stopped.", state="error", expanded=True)
                st.session_state["travel_workflow_result"] = workflow_result
                st.session_state.pop("travel_pending_preparation", None)
                st.session_state.pop("travel_pending_hubs", None)
                render_travel_workflow_result(workflow_result)
            except Exception as error:
                logger.exception("Unexpected exception while completing the Traveller.AI workflow.")
                st.error(
                    "Traveller.AI could not finish researching your selected locations and "
                    "building the itinerary. Your request has not been presented as a "
                    "completed plan. Please try again."
                )
                with st.expander("Technical diagnostics (for troubleshooting)"):
                    st.code(technical_error_summary(error))




# Re-display the latest completed workflow result after Streamlit reruns.
if st.session_state.get("travel_workflow_result") and not submitted:
    render_travel_workflow_result(st.session_state["travel_workflow_result"])


# ==========================================================
# DESTINATION DISCOVERY
# ==========================================================

render_html("""
<div class="eyebrow-small">
    A LITTLE INSPIRATION
</div>

<div class="section-heading">
    Find your kind of escape
</div>
""")

render_html("""
<div class="section-subtitle">
    From iconic landscapes to places waiting to be discovered.
</div>
""")

destinations = [

    {
        "title": "Mountain escapes",
        "places": "Switzerland · Austria",
        "image": (
            "https://images.unsplash.com/photo-1519681393784-d120267933ba"
            "?auto=format&fit=crop&w=1000&q=85"
        )
    },

    {
        "title": "Tropical retreats",
        "places": "Bali · Thailand",
        "image": (
            "https://images.unsplash.com/photo-1537996194471-e657df975ab4"
            "?auto=format&fit=crop&w=1000&q=85"
        )
    },

    {
        "title": "Culture & heritage",
        "places": "Japan · Europe",
        "image": (
            "https://images.unsplash.com/photo-1493976040374-85c8e12f0c0e"
            "?auto=format&fit=crop&w=1000&q=85"
        )
    },

    {
        "title": "Offbeat adventures",
        "places": "Iceland · Georgia",
        "image": (
            "https://images.unsplash.com/photo-1500534623283-312aade485b7"
            "?auto=format&fit=crop&w=1000&q=85"
        )
    }

]

destination_columns = st.columns(4)

for col, item in zip(destination_columns, destinations):

    with col:

        render_html(f"""
        <div class="destination-card">

            <img
                class="destination-image"
                src="{item['image']}"
                alt="{html.escape(item['title'])}"
            >

            <div class="destination-info">

                <div class="destination-title">
                    {html.escape(item['title'])}
                </div>

                <div class="destination-caption">
                    {html.escape(item['places'])}
                </div>

            </div>

        </div>
        """)


# ==========================================================
# WHY TRAVELLER.AI
# ==========================================================

render_html("""
<div class="eyebrow-small">
    THE TRAVELLER.AI DIFFERENCE
</div>

<div class="section-heading">
    Every journey, thoughtfully considered.
</div>
""")

render_html("""
<div class="section-subtitle">
    A little more discovery. A little less planning stress.
</div>
""")

features = [

    (
        "⌖",
        "Discover destinations",
        "Popular places and hidden gems"
    ),

    (
        "✧",
        "Personalised journeys",
        "Built around your preferences"
    ),

    (
        "₹",
        "Budget made simple",
        "Plan, compare and save"
    ),

    (
        "♡",
        "Travel with confidence",
        "Useful local travel insights"
    )

]

feature_columns = st.columns(4)

for col, feature in zip(feature_columns, features):

    with col:

        render_html(f"""
        <div class="feature-card">

            <div class="feature-icon">
                {feature[0]}
            </div>

            <div class="feature-title">
                {feature[1]}
            </div>

            <div class="feature-description">
                {feature[2]}
            </div>

        </div>
        """)


# ==========================================================
# FOOTER
# ==========================================================

render_html("""
<div class="footer">

    <div class="footer-brand">
        Traveller.AI
    </div>

    Thoughtful journeys. Beautifully planned.

    <br><br>

    Made for the love of travelling.

</div>
""")
