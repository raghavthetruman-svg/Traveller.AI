
import json
import streamlit as st

from streamlit_searchbox import st_searchbox
from tools.destination_resolver import search_destination_suggestions


st.set_page_config(
    page_title="Traveller.AI - Autocomplete Test",
    page_icon="🌍",
    layout="centered",
)

st.title("🌍 Traveller.AI")
st.subheader("Destination Autocomplete Test")

st.caption(
    "Testing the destination database and inline autocomplete "
    "independently of the main application."
)


def format_destination(record):
    """Create a readable suggestion label from a database record."""

    name = record.get("name", "Unknown destination")
    entity_type = record.get("entity_type", "place").title()
    country = record.get("country_name")

    if country and entity_type.lower() != "country":
        return f"{name} — {entity_type} · {country}"

    return f"{name} — {entity_type}"


def destination_search(search_term):
    """Return display labels paired with their original database records."""

    if not search_term or len(search_term.strip()) < 3:
        return []

    records = search_destination_suggestions(
        search_term.strip(),
        limit=10,
    )

    # The first tuple value is displayed in the browser.
    # The second value is returned to Python when selected.
    return [
        (format_destination(record), record)
        for record in records
    ]


st.markdown("### Where would you like to go?")

selected_destination = st_searchbox(
    search_function=destination_search,
    placeholder="Type a destination (e.g. Switzerland, Lucerne, Goa)",
    label="Search destination",
    default=None,
    default_use_searchterm=False,
    rerun_on_update=True,
    debounce=300,
    key="destination_autocomplete_test",
)

st.divider()

if isinstance(selected_destination, dict):
    st.success("Destination selected successfully!")

    st.markdown("**Selected destination**")

    st.write(
        format_destination(selected_destination)
    )

    # Convert Decimal and other non-JSON-native values safely.
    st.json(
        json.loads(
            json.dumps(selected_destination, default=str)
        )
    )

elif isinstance(selected_destination, str) and selected_destination:
    st.info(
        f"Search text: {selected_destination}. "
        "Choose a suggestion to select a destination."
    )

else:
    st.info(
        "Start typing at least three characters. "
        "Suggestions should appear beneath the search field."
    )

st.caption("Diagnostic page only — your main Traveller.AI app is untouched.")
