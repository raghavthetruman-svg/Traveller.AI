
"""
Traveller.AI - Destination Intelligence Engine

Version: 0.2

Purpose:
Identify countries and cities from a travel request
using a structured geographical dataset.

Current capabilities:
1. Load destination data from JSON.
2. Normalise names and alternative spellings.
3. Identify multiple destinations.
4. Detect ambiguous location names.
5. Handle unknown and empty requests.
6. Return structured results.

Note:
This is deterministic Python logic.
It is not yet an LLM-powered agent.
"""

import json
import re
import unicodedata
from pathlib import Path


# =========================================================
# 1. LOCATE THE PROJECT AND LOAD DESTINATION DATA
# =========================================================

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DATA_FILE = PROJECT_ROOT / "data" / "destinations.json"


def load_destinations():
    """
    Load geographical records from destinations.json.

    Returns:
        list: Geographical location records.

    Raises:
        FileNotFoundError: If the dataset is missing.
        ValueError: If the dataset structure is invalid.
    """

    if not DATA_FILE.exists():
        raise FileNotFoundError(
            f"Destination dataset not found: {DATA_FILE}"
        )

    with open(DATA_FILE, "r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, dict):
        raise ValueError("Dataset must contain a JSON object.")

    if not isinstance(data.get("locations"), list):
        raise ValueError(
            "Dataset must contain a 'locations' list."
        )

    return data["locations"]


# =========================================================
# 2. NORMALISE TEXT
# =========================================================

def normalise_text(text):
    """
    Convert text into a consistent format.

    Handles:
    - Uppercase and lowercase differences.
    - Accented characters.
    - Extra spaces.

    Example:
        ZÜRICH -> zurich
        LUZERN -> luzern
    """

    text = unicodedata.normalize("NFKD", text)

    text = "".join(
        character
        for character in text
        if not unicodedata.combining(character)
    )

    return re.sub(
        r"\s+",
        " ",
        text
    ).strip().casefold()


# =========================================================
# 3. FIND DESTINATION MENTIONS
# =========================================================

def find_destination_mentions(user_request):
    """
    Find known geographical names and aliases
    in the user's request.

    Different locations with identical names are retained
    so that ambiguity can be detected later.
    """

    if not isinstance(user_request, str):
        raise TypeError(
            "Travel request must be a string."
        )

    if not user_request.strip():
        return []

    destinations = load_destinations()

    normalised_request = normalise_text(user_request)

    candidates = []

    for location in destinations:

        names = [
            location["name"],
            *location.get("aliases", [])
        ]

        for name in names:

            normalised_name = normalise_text(name)

            if not normalised_name:
                continue

            pattern = (
                r"(?<!\w)"
                + re.escape(normalised_name)
                + r"(?!\w)"
            )

            for match in re.finditer(
                pattern,
                normalised_request
            ):

                candidates.append({
                    "start": match.start(),
                    "end": match.end(),
                    "matched_text": name,
                    "location": location
                })

    # Prefer longer matches when destination names overlap.
    candidates.sort(
        key=lambda item: (
            item["start"],
            -(item["end"] - item["start"])
        )
    )

    selected = []

    for candidate in candidates:

        overlaps = False

        for existing in selected:

            same_position = (
                candidate["start"] == existing["start"]
                and candidate["end"] == existing["end"]
            )

            different_location = (
                candidate["location"] != existing["location"]
            )

            ranges_overlap = (
                candidate["start"] < existing["end"]
                and candidate["end"] > existing["start"]
            )

            # Keep different locations with identical names.
            if ranges_overlap and not (
                same_position and different_location
            ):
                overlaps = True
                break

        if not overlaps:
            selected.append(candidate)

    selected.sort(
        key=lambda item: item["start"]
    )

    return selected


# =========================================================
# 4. IDENTIFY DESTINATIONS AND DETECT AMBIGUITY
# =========================================================

def identify_destinations(user_request):
    """
    Identify destinations mentioned in a travel request.

    Possible statuses:

    identified:
        One or more destinations were recognised.

    ambiguous:
        At least one destination refers to multiple places.

    not_recognised:
        No destination was found.

    Returns:
        dict: Structured destination identification result.
    """

    if not isinstance(user_request, str):
        raise TypeError(
            "Travel request must be a string."
        )

    mentions = find_destination_mentions(user_request)

    recognised = []
    ambiguous = []

    # Group matching records by their canonical location name.
    locations_by_name = {}

    for mention in mentions:

        location = mention["location"]

        key = normalise_text(location["name"])

        locations_by_name.setdefault(key, [])

        if location not in locations_by_name[key]:
            locations_by_name[key].append(location)

    # Process each unique geographical name.
    for key, matching_locations in locations_by_name.items():

        first_location = matching_locations[0]

        # Multiple possible places with the same name.
        if len(matching_locations) > 1:

            possible_locations = []

            for location in matching_locations:

                possible_locations.append({
                    "country": location["country"],
                    "region": location.get("region")
                })

            ambiguous.append({
                "name": first_location["name"],
                "message": (
                    "This destination matches multiple "
                    "locations. Please clarify."
                ),
                "possible_locations": possible_locations
            })

            continue

        location = first_location

        result = {
            "name": location["name"],
            "type": location["type"],
            "country": location["country"],
            "country_code": location["country_code"],
            "matched_as": next(
                mention["matched_text"]
                for mention in mentions
                if normalise_text(
                    mention["location"]["name"]
                ) == key
            )
        }

        if "region" in location:
            result["region"] = location["region"]

        recognised.append(result)

    # Determine overall status.
    if ambiguous:
        status = "ambiguous"

    elif not recognised:
        status = "not_recognised"

    else:
        status = "identified"

    countries = sorted({
        item["country"]
        for item in recognised
    })

    return {
        "status": status,
        "original_request": user_request,
        "recognised_destinations": recognised,
        "ambiguous_destinations": ambiguous,
        "countries_identified": countries,
        "destination_count": len(recognised)
    }


# =========================================================
# 5. RUN A BASIC TEST WHEN EXECUTED DIRECTLY
# =========================================================

if __name__ == "__main__":

    test_request = (
        "I want to visit Lucerne and Interlaken"
    )

    result = identify_destinations(test_request)

    print(
        json.dumps(
            result,
            indent=4,
            ensure_ascii=False
        )
    )
