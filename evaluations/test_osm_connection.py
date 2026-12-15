
"""
Traveller.AI - OpenStreetMap Connectivity Test

Tests whether the application can retrieve tourism-related
places around a verified geographical coordinate.

This is a connectivity test only. It does not modify Supabase.
"""

import httpx

OVERPASS_URL = "https://overpass-api.de/api/interpreter"

# Verified coordinates of Lucerne (Luzern), Switzerland.
LATITUDE = 47.05048
LONGITUDE = 8.30635

RADIUS_METRES = 5000


def test_osm_connection():

    query = f"""
    [out:json][timeout:25];

    nwr(around:{RADIUS_METRES},{LATITUDE},{LONGITUDE})
    ["tourism"~"^(attraction|museum|viewpoint|gallery|artwork|theme_park|zoo|aquarium)$"];

    out center 30;
    """

    print("Connecting to OpenStreetMap Overpass API...")
    print("Location: Lucerne, Switzerland")
    print(f"Search radius: {RADIUS_METRES} metres")

    try:
        response = httpx.post(
            OVERPASS_URL,
            data={"data": query},
            headers={
                "User-Agent": "TravellerAI-Capstone/1.0"
            },
            timeout=60
        )

        response.raise_for_status()
        data = response.json()

        if data.get("remark"):
            print("\nOverpass warning:", data["remark"])
            return False

        elements = data.get("elements", [])

        print("\n" + "=" * 55)
        print("OPENSTREETMAP CONNECTION SUCCESSFUL")
        print("=" * 55)

        print("Points of interest found:", len(elements))

        print("\nSample results:")

        for element in elements[:10]:

            tags = element.get("tags", {})

            name = tags.get("name", "Unnamed place")
            category = tags.get("tourism", "Unknown category")

            print(f"- {name} | {category}")

        print("=" * 55)

        return True

    except Exception as error:

        print("\nOPENSTREETMAP TEST FAILED")
        print("Error type:", type(error).__name__)
        print("Error details:", error)

        return False


if __name__ == "__main__":
    success = test_osm_connection()

    if success:
        print("\nTest completed.")
    else:
        print("\nPlease share the error output for troubleshooting.")
