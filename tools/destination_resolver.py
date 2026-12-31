"""
Traveller.AI - Destination Resolver
Version: 0.7

Purpose:
    Resolve country and city destinations using Supabase/PostgreSQL.

Data sources:
    geo.countries
    geo.places
    geo.place_aliases

Capabilities:
    1. Country name and ISO-2/ISO-3 code lookup.
    2. Country-first resolution.
    3. City and populated-place lookup.
    4. Alternate-name and alias lookup.
    5. Optional country filtering.
    6. Ambiguity detection.
    7. Country name enrichment for city records.
    8. Structured, JSON-friendly result dictionaries.

This is deterministic database logic, not an LLM agent.

Compatibility:
    Existing public functions and result keys are retained. City matches
    now additionally contain `country_name`, populated by a LEFT JOIN to
    geo.countries. LEFT JOIN is intentional: a place remains discoverable
    even if its country reference is missing from geo.countries.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


# =========================================================
# 1. PROJECT CONFIGURATION
# =========================================================

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")
DATABASE_URL = os.getenv("DATABASE_URL")


# =========================================================
# 2. DATABASE CONNECTION
# =========================================================

def get_connection():
    """Open a connection to the Traveller.AI Supabase database."""
    if not DATABASE_URL:
        raise RuntimeError(
            "DATABASE_URL not found. Check the project .env file."
        )
    try:
        import psycopg
    except ImportError as error:
        raise RuntimeError("psycopg is required for live destination database access. Install the project requirements.") from error
    return psycopg.connect(DATABASE_URL)


# =========================================================
# 3. INPUT VALIDATION
# =========================================================

def validate_search_input(destination: Any, country_code: Any, limit: Any):
    """Return a validation message, or None when inputs are valid."""
    if not isinstance(destination, str) or not destination.strip():
        return "Please provide a valid destination name."

    if country_code is not None:
        if not isinstance(country_code, str):
            return "Country code must be a two-letter string."
        normalized_code = country_code.strip()
        if len(normalized_code) != 2 or not normalized_code.isalpha():
            return "Country code must contain two letters."

    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        return "Limit must be a positive integer."

    return None


# =========================================================
# 4. COUNTRY LOOKUP
# =========================================================

def search_countries(destination: str, country_code: str | None = None, limit: int = 20):
    """Search exact country names, ISO-2 codes, and ISO-3 codes."""
    query = """
        SELECT
            country_code,
            iso3,
            country_name,
            capital,
            continent_code,
            currency_code,
            currency_name,
            languages,
            neighbour_codes,
            geoname_id
        FROM geo.countries
        WHERE
        (
            LOWER(country_name) = LOWER(%s)
            OR UPPER(country_code) = UPPER(%s)
            OR UPPER(iso3) = UPPER(%s)
        )
    """
    params = [destination, destination, destination]

    if country_code:
        query += " AND UPPER(country_code) = UPPER(%s) "
        params.append(country_code)

    query += " ORDER BY country_name LIMIT %s "
    params.append(limit)

    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(query, params)
            columns = [column.name for column in cursor.description]
            rows = cursor.fetchall()

    return [
        {"entity_type": "country", **dict(zip(columns, row))}
        for row in rows
    ]


# =========================================================
# 5. CITY AND POPULATED-PLACE LOOKUP
# =========================================================

def search_places(destination: str, country_code: str | None = None, limit: int = 20):
    """
    Search GeoNames populated places and aliases.

    Country name is retrieved from geo.countries using country_code.
    The LEFT JOIN preserves place matches even if a country row is absent.
    """
    query = """
        SELECT
            p.geoname_id,
            p.name,
            p.ascii_name,
            p.country_code,
            c.country_name AS country_name,
            p.feature_class,
            p.feature_code,
            p.admin1_code,
            p.population,
            p.latitude,
            p.longitude,
            CASE
                WHEN LOWER(p.name) = LOWER(%s) THEN 'canonical_name'
                WHEN LOWER(p.ascii_name) = LOWER(%s) THEN 'ascii_name'
                ELSE 'alternate_name'
            END AS match_type,
            alias_match.language_code AS alias_language,
            alias_match.is_preferred AS is_preferred_name,
            alias_match.is_historic AS is_historic
        FROM geo.places p
        LEFT JOIN geo.countries c
            ON UPPER(c.country_code) = UPPER(p.country_code)
        LEFT JOIN LATERAL (
            SELECT
                a.language_code,
                a.is_preferred,
                a.is_historic
            FROM geo.place_aliases a
            WHERE
                a.geoname_id = p.geoname_id
                AND LOWER(a.alternate_name) = LOWER(%s)
            ORDER BY
                a.is_preferred DESC,
                a.is_historic ASC
            LIMIT 1
        ) alias_match ON TRUE
        WHERE
        (
            LOWER(p.name) = LOWER(%s)
            OR LOWER(p.ascii_name) = LOWER(%s)
            OR EXISTS (
                SELECT 1
                FROM geo.place_aliases a
                WHERE
                    a.geoname_id = p.geoname_id
                    AND LOWER(a.alternate_name) = LOWER(%s)
            )
        )
    """
    params = [
        destination,  # canonical-name CASE
        destination,  # ASCII-name CASE
        destination,  # alias lateral lookup
        destination,  # canonical-name WHERE
        destination,  # ASCII-name WHERE
        destination,  # alias EXISTS
    ]

    if country_code:
        query += " AND UPPER(p.country_code) = UPPER(%s) "
        params.append(country_code)

    query += """
        ORDER BY
            CASE
                WHEN LOWER(p.name) = LOWER(%s) THEN 1
                WHEN LOWER(p.ascii_name) = LOWER(%s) THEN 2
                ELSE 3
            END,
            p.population DESC NULLS LAST,
            p.geoname_id
        LIMIT %s
    """
    params.extend([destination, destination, limit])

    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(query, params)
            columns = [column.name for column in cursor.description]
            rows = cursor.fetchall()

    return [
        {"entity_type": "city", **dict(zip(columns, row))}
        for row in rows
    ]


# =========================================================
# 6. COMBINED DESTINATION LOOKUP
# =========================================================

def search_destinations(destination: str, country_code: str | None = None, limit: int = 20):
    """
    Resolve a destination using country-first precedence.

    Resolution order:
        1. Exact country name or ISO code.
        2. City or populated-place name, including aliases.
        3. Ambiguity detection.

    Possible statuses:
        identified, ambiguous, not_recognised, invalid_input, error
    """
    validation_error = validate_search_input(destination, country_code, limit)
    if validation_error:
        return {
            "status": "invalid_input",
            "query": destination,
            "country_filter": country_code,
            "count": 0,
            "matches": [],
            "message": validation_error,
        }

    destination = destination.strip()
    if country_code:
        country_code = country_code.strip().upper()
    limit = min(limit, 100)

    try:
        countries = search_countries(
            destination, country_code=country_code, limit=limit
        )
        if countries:
            if len(countries) == 1:
                status = "identified"
                message = f"Country identified: {countries[0]['country_name']}."
            else:
                status = "ambiguous"
                message = "Multiple country records matched the request."

            return {
                "status": status,
                "query": destination,
                "country_filter": country_code,
                "count": len(countries),
                "matches": countries,
                "message": message,
            }

        places = search_places(
            destination, country_code=country_code, limit=limit
        )
        if len(places) == 0:
            status = "not_recognised"
            message = f"No country or populated place found for '{destination}'."
        elif len(places) == 1:
            status = "identified"
            message = f"One matching place found for '{destination}'."
        else:
            status = "ambiguous"
            message = (
                f"Multiple matching places found for '{destination}'. "
                "Additional context is required."
            )

        return {
            "status": status,
            "query": destination,
            "country_filter": country_code,
            "count": len(places),
            "matches": places,
            "message": message,
        }

    except Exception as error:
        return {
            "status": "error",
            "query": destination,
            "country_filter": country_code,
            "count": 0,
            "matches": [],
            "message": str(error),
        }


# =========================================================
# 7. MANUAL SMOKE TEST
# =========================================================

if __name__ == "__main__":
    test_cases = [
        ("Switzerland", None),
        ("CH", None),
        ("India", None),
        ("IN", None),
        ("Japan", None),
        ("Lucerne", None),
        ("Lucerne", "CH"),
        ("Munich", None),
        ("München", "DE"),
        ("Florence", "IT"),
        ("Bombay", "IN"),
        ("UnknownPlace123", None),
    ]

    for destination, country in test_cases:
        print("\n" + "=" * 65)
        print(f"Destination: {destination} | Country filter: {country}")
        result = search_destinations(destination, country_code=country)
        print("Status:", result["status"])
        print("Message:", result["message"])
        print("Number of matches:", result["count"])

        for match in result["matches"]:
            if match["entity_type"] == "country":
                print(
                    f"  COUNTRY: {match.get('country_name')} "
                    f"({match.get('country_code')}) | "
                    f"Capital: {match.get('capital')} | "
                    f"Currency: {match.get('currency_code')}"
                )
            else:
                print(
                    f"  PLACE: {match.get('name')} "
                    f"({match.get('country_code')}) | "
                    f"Country: {match.get('country_name')} | "
                    f"Population: {match.get('population')} | "
                    f"Match: {match.get('match_type')}"
                )

    print("\n" + "=" * 65)
    print("Destination resolver testing completed.")


# =========================================================
# 7. ADMINISTRATIVE REGION LOOKUP AND RESEARCH HUBS
# =========================================================

def search_admin_regions(destination: str, country_code: str | None = None, limit: int = 10):
    """Resolve a state/province using the imported GeoNames admin1 table."""
    if not isinstance(destination, str) or not destination.strip():
        return {"status": "invalid_input", "query": destination, "matches": [], "count": 0}
    query = """
        SELECT r.admin1_code, r.country_code, r.name, r.ascii_name,
               r.geoname_id, c.country_name
        FROM geo.admin1_regions r
        LEFT JOIN geo.countries c ON UPPER(c.country_code)=UPPER(r.country_code)
        WHERE (LOWER(r.name)=LOWER(%s) OR LOWER(r.ascii_name)=LOWER(%s))
    """
    params = [destination.strip(), destination.strip()]
    if country_code:
        query += " AND UPPER(r.country_code)=UPPER(%s)"
        params.append(country_code.strip().upper())
    query += " ORDER BY r.country_code, r.admin1_code LIMIT %s"
    params.append(min(max(int(limit), 1), 100))
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(query, params)
            columns = [c.name for c in cursor.description]
            rows = cursor.fetchall()
    matches = [{"entity_type": "region", **dict(zip(columns, row))} for row in rows]
    status = "not_recognised" if not matches else "identified" if len(matches)==1 else "ambiguous"
    return {"status": status, "query": destination, "count": len(matches), "matches": matches,
            "message": "No administrative region matched." if not matches else ("Administrative region identified." if len(matches)==1 else "Multiple regions matched; add country context.")}


def search_region_hubs(admin1_code: str, country_code: str, limit: int = 12, min_population: int = 10000):
    """Return distinct populated places within a verified GeoNames admin1 region.

    These are research hubs, not a claim that every attraction in the region is covered.
    Only coordinates from geo.places are returned; no region centroid is fabricated.
    """
    if not admin1_code or not country_code:
        return []
    query = """
        SELECT p.geoname_id, p.name, p.ascii_name, p.country_code,
               p.feature_class, p.feature_code, p.admin1_code, p.population,
               p.latitude, p.longitude, c.country_name
        FROM geo.places p
        LEFT JOIN geo.countries c ON UPPER(c.country_code)=UPPER(p.country_code)
        WHERE UPPER(p.country_code)=UPPER(%s)
          AND p.admin1_code=%s
          AND p.feature_class='P'
          AND p.latitude IS NOT NULL AND p.longitude IS NOT NULL
          AND COALESCE(p.population,0) >= %s
        ORDER BY p.population DESC NULLS LAST, p.geoname_id
        LIMIT %s
    """
    # GeoNames admin1CodesASCII keys use country.admin1; geo.places stores admin1 only.
    code = admin1_code.split('.', 1)[-1]
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(query, [country_code.upper(), code, min_population, min(max(int(limit),1),50)])
            columns = [c.name for c in cursor.description]
            rows = cursor.fetchall()
    return [{"entity_type":"city", **dict(zip(columns,row))} for row in rows]


def search_country_hubs(country_code: str, limit: int = 8, min_population: int = 50000):
    """Return populated places with real GeoNames coordinates in a country.

    This uses verified place records and never a guessed country centroid.
    """
    if not isinstance(country_code, str) or len(country_code.strip()) != 2:
        return []
    query = """
        SELECT p.geoname_id, p.name, p.ascii_name, p.country_code,
               p.feature_class, p.feature_code, p.admin1_code, p.population,
               p.latitude, p.longitude, c.country_name
        FROM geo.places p
        LEFT JOIN geo.countries c ON UPPER(c.country_code)=UPPER(p.country_code)
        WHERE UPPER(p.country_code)=UPPER(%s)
          AND p.feature_class='P'
          AND p.latitude IS NOT NULL AND p.longitude IS NOT NULL
          AND COALESCE(p.population,0) >= %s
        ORDER BY p.population DESC NULLS LAST, p.geoname_id
        LIMIT %s
    """
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(query, [country_code.strip().upper(), max(0, int(min_population)), min(max(int(limit), 1), 50)])
            columns = [column.name for column in cursor.description]
            rows = cursor.fetchall()
    return [{"entity_type": "city", **dict(zip(columns, row))} for row in rows]


def _search_geographic_hub_candidates(
    country_code: str,
    admin1_code: str | None = None,
    limit: int = 12,
    min_population: int = 10000,
):
    """Return populated-place representatives from distinct geographic grid cells.

    GeoNames coordinates are used as supplied. A one-degree latitude/longitude
    grid is only a candidate-diversification mechanism; it is not a claim about
    attraction coverage or travel-time accessibility. The most populous eligible
    settlement in each occupied cell represents that cell.
    """
    if not isinstance(country_code, str) or len(country_code.strip()) != 2:
        return []

    safe_limit = min(max(int(limit), 1), 50)
    params: list[object] = [country_code.strip().upper(), max(0, int(min_population))]
    region_filter = ""
    if admin1_code:
        region_filter = " AND p.admin1_code=%s"
        params.append(admin1_code.split('.', 1)[-1])

    query = f"""
        WITH eligible_places AS (
            SELECT p.geoname_id, p.name, p.ascii_name, p.country_code,
                   p.feature_class, p.feature_code, p.admin1_code, p.population,
                   p.latitude, p.longitude, c.country_name,
                   FLOOR(p.latitude)::integer AS latitude_cell,
                   FLOOR(p.longitude)::integer AS longitude_cell
            FROM geo.places p
            LEFT JOIN geo.countries c ON UPPER(c.country_code)=UPPER(p.country_code)
            WHERE UPPER(p.country_code)=UPPER(%s)
              AND p.feature_class='P'
              AND p.latitude IS NOT NULL AND p.longitude IS NOT NULL
              AND COALESCE(p.population,0) >= %s
              {region_filter}
        ), representatives AS (
            SELECT DISTINCT ON (latitude_cell, longitude_cell) *
            FROM eligible_places
            ORDER BY latitude_cell, longitude_cell, population DESC NULLS LAST, geoname_id
        )
        SELECT geoname_id, name, ascii_name, country_code, feature_class,
               feature_code, admin1_code, population, latitude, longitude, country_name
        FROM representatives
        ORDER BY population DESC NULLS LAST, geoname_id
        LIMIT %s
    """
    params.append(safe_limit)
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(query, params)
            columns = [column.name for column in cursor.description]
            rows = cursor.fetchall()
    return [{"entity_type": "city", **dict(zip(columns, row))} for row in rows]


def search_region_geographic_hubs(
    admin1_code: str, country_code: str, limit: int = 12, min_population: int = 10000
):
    """Return geographically distributed populated-place candidates in a region."""
    if not admin1_code:
        return []
    return _search_geographic_hub_candidates(
        country_code, admin1_code=admin1_code, limit=limit, min_population=min_population
    )


def search_country_geographic_hubs(
    country_code: str, limit: int = 12, min_population: int = 50000
):
    """Return geographically distributed populated-place candidates in a country."""
    return _search_geographic_hub_candidates(
        country_code, limit=limit, min_population=min_population
    )


# =========================================================
# 8. DESTINATION AUTOCOMPLETE (COUNTRIES, REGIONS, PLACES)
# =========================================================

def search_destination_suggestions(query: str, limit: int = 15):
    """Return prefix matches from GeoNames-backed tables for the UI.

    The function is read-only and uses parameterised SQL. It deliberately
    requires two characters to avoid broad, expensive searches.
    """
    if not isinstance(query, str) or len(query.strip()) < 2:
        return []

    term = query.strip()
    pattern = term.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
    safe_limit = min(max(int(limit), 1), 30)
    suggestions = []

    with get_connection() as connection:
        with connection.cursor() as cursor:
            # Countries
            cursor.execute("""
                SELECT country_code, iso3, country_name, capital, currency_code
                FROM geo.countries
                WHERE country_name ILIKE %s ESCAPE '\\'
                ORDER BY CASE WHEN LOWER(country_name)=LOWER(%s) THEN 0 ELSE 1 END,
                         country_name
                LIMIT %s
            """, [pattern, term, safe_limit])
            for row in cursor.fetchall():
                suggestions.append({
                    'entity_type':'country', 'country_code':row[0], 'iso3':row[1],
                    'country_name':row[2], 'name':row[2], 'capital':row[3],
                    'currency_code':row[4], 'geoname_id':None, 'admin1_code':None,
                    'latitude':None, 'longitude':None,
                })

            # Administrative regions
            cursor.execute("""
                SELECT r.admin1_code, r.country_code, r.name, r.ascii_name,
                       r.geoname_id, c.country_name
                FROM geo.admin1_regions r
                LEFT JOIN geo.countries c ON UPPER(c.country_code)=UPPER(r.country_code)
                WHERE r.name ILIKE %s ESCAPE '\\' OR r.ascii_name ILIKE %s ESCAPE '\\'
                ORDER BY CASE WHEN LOWER(r.name)=LOWER(%s) THEN 0 ELSE 1 END,
                         COALESCE(c.country_name,''), r.name
                LIMIT %s
            """, [pattern, pattern, term, safe_limit])
            for row in cursor.fetchall():
                suggestions.append({
                    'entity_type':'region', 'admin1_code':row[0], 'country_code':row[1],
                    'name':row[2], 'ascii_name':row[3], 'geoname_id':row[4],
                    'country_name':row[5], 'latitude':None, 'longitude':None,
                })

            # Populated places, including alternate names.
            cursor.execute("""
                SELECT p.geoname_id, p.name, p.ascii_name, p.country_code,
                       p.feature_class, p.feature_code, p.admin1_code, p.population,
                       p.latitude, p.longitude, c.country_name,
                       CASE WHEN p.name ILIKE %s ESCAPE '\\' THEN 'canonical_name'
                            WHEN p.ascii_name ILIKE %s ESCAPE '\\' THEN 'ascii_name'
                            ELSE 'alternate_name' END AS match_type
                FROM geo.places p
                LEFT JOIN geo.countries c ON UPPER(c.country_code)=UPPER(p.country_code)
                WHERE p.feature_class='P'
                  AND (p.name ILIKE %s ESCAPE '\\'
                       OR p.ascii_name ILIKE %s ESCAPE '\\'
                       OR EXISTS (SELECT 1 FROM geo.place_aliases a
                                  WHERE a.geoname_id=p.geoname_id
                                    AND a.alternate_name ILIKE %s ESCAPE '\\'))
                ORDER BY CASE WHEN LOWER(p.name)=LOWER(%s) THEN 0
                              WHEN LOWER(p.ascii_name)=LOWER(%s) THEN 1 ELSE 2 END,
                         p.population DESC NULLS LAST, p.geoname_id
                LIMIT %s
            """, [pattern, pattern, pattern, pattern, pattern, term, term, safe_limit])
            for row in cursor.fetchall():
                suggestions.append({
                    'entity_type':'city', 'geoname_id':row[0], 'name':row[1],
                    'ascii_name':row[2], 'country_code':row[3],
                    'feature_class':row[4], 'feature_code':row[5],
                    'admin1_code':row[6], 'population':row[7],
                    'latitude':row[8], 'longitude':row[9],
                    'country_name':row[10], 'match_type':row[11],
                })

    # Deduplicate and rank exact/prefix country-region-place matches.
    unique = {}
    for item in suggestions:
        key = (item.get('entity_type'), item.get('geoname_id') or item.get('country_code'),
               item.get('admin1_code'), item.get('name','').casefold())
        unique[key] = item
    rank = {'country':0, 'region':1, 'city':2}
    values = list(unique.values())
    values.sort(key=lambda x: (
        0 if x.get('name','').casefold()==term.casefold() else 1,
        rank.get(x.get('entity_type'),9),
        -(x.get('population') or 0),
        (x.get('country_name') or '').casefold(),
        (x.get('name') or '').casefold(),
    ))
    return values[:safe_limit]
