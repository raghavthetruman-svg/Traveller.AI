
"""
Traveller.AI - GeoNames Country Importer

Version: 1.0

Purpose:
    Import country and territory information from the
    official GeoNames countryInfo.txt file into Supabase.

Destination table:
    geo.countries

Existing geographical tables are not modified.
"""

import csv
import os
from decimal import Decimal
from pathlib import Path

import psycopg
from dotenv import load_dotenv


# =========================================================
# 1. PROJECT CONFIGURATION
# =========================================================

PROJECT_ROOT = Path(__file__).resolve().parents[1]

COUNTRY_FILE = (
    PROJECT_ROOT
    / "data"
    / "geonames"
    / "raw"
    / "countryInfo.txt"
)

load_dotenv(PROJECT_ROOT / ".env")

DATABASE_URL = os.getenv("DATABASE_URL")


# =========================================================
# 2. DATABASE TABLE
# =========================================================

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS geo.countries (

    country_code CHAR(2) PRIMARY KEY,

    iso3 CHAR(3),
    iso_numeric CHAR(3),
    fips_code VARCHAR(10),

    country_name VARCHAR(150) NOT NULL,
    capital VARCHAR(150),

    area_sq_km NUMERIC(14, 2),
    population BIGINT,

    continent_code VARCHAR(5),

    top_level_domain VARCHAR(20),

    currency_code VARCHAR(10),
    currency_name VARCHAR(100),

    phone_code VARCHAR(50),

    postal_code_format TEXT,
    postal_code_regex TEXT,

    languages TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],

    geoname_id BIGINT,

    neighbour_codes TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],

    equivalent_fips_code VARCHAR(20),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT chk_country_population
        CHECK (population IS NULL OR population >= 0),

    CONSTRAINT chk_country_area
        CHECK (area_sq_km IS NULL OR area_sq_km >= 0)
);
"""


# =========================================================
# 3. READ AND PARSE GEONAMES COUNTRY FILE
# =========================================================

def load_country_records():

    if not COUNTRY_FILE.exists():
        raise FileNotFoundError(
            f"Country file not found: {COUNTRY_FILE}"
        )

    records = []

    with open(
        COUNTRY_FILE,
        "r",
        encoding="utf-8-sig",
        newline=""
    ) as file:

        reader = csv.reader(file, delimiter="\t")

        for line_number, row in enumerate(reader, start=1):

            if not row:
                continue

            # Skip GeoNames documentation and comments
            if row[0].startswith("#"):
                continue

            # GeoNames countryInfo has 19 columns
            if len(row) != 19:
                raise ValueError(
                    f"Invalid column count at line {line_number}. "
                    f"Expected 19, received {len(row)}."
                )

            row = [value.strip() for value in row]

            (
                iso,
                iso3,
                iso_numeric,
                fips,
                country,
                capital,
                area,
                population,
                continent,
                tld,
                currency_code,
                currency_name,
                phone,
                postal_format,
                postal_regex,
                languages,
                geoname_id,
                neighbours,
                equivalent_fips
            ) = row

            if not iso or not country:
                raise ValueError(
                    f"Missing country code or name at line {line_number}."
                )

            record = {
                "country_code": iso.upper(),
                "iso3": iso3 or None,
                "iso_numeric": iso_numeric or None,
                "fips_code": fips or None,
                "country_name": country,
                "capital": capital or None,
                "area_sq_km": (
                    Decimal(area) if area else None
                ),
                "population": (
                    int(population) if population else None
                ),
                "continent_code": continent or None,
                "top_level_domain": tld or None,
                "currency_code": currency_code or None,
                "currency_name": currency_name or None,
                "phone_code": phone or None,
                "postal_code_format": postal_format or None,
                "postal_code_regex": postal_regex or None,
                "languages": [
                    language.strip()
                    for language in languages.split(",")
                    if language.strip()
                ],
                "geoname_id": (
                    int(geoname_id) if geoname_id else None
                ),
                "neighbour_codes": [
                    neighbour.strip().upper()
                    for neighbour in neighbours.split(",")
                    if neighbour.strip()
                ],
                "equivalent_fips_code": equivalent_fips or None
            }

            records.append(record)

    country_codes = [
        record["country_code"]
        for record in records
    ]

    if len(country_codes) != len(set(country_codes)):
        raise ValueError(
            "Duplicate country codes found in source file."
        )

    return records


# =========================================================
# 4. IMPORT RECORDS INTO SUPABASE
# =========================================================

def import_countries(records):

    if not DATABASE_URL:
        raise RuntimeError(
            "DATABASE_URL is missing from the .env file."
        )

    insert_sql = """
        INSERT INTO geo.countries (
            country_code,
            iso3,
            iso_numeric,
            fips_code,
            country_name,
            capital,
            area_sq_km,
            population,
            continent_code,
            top_level_domain,
            currency_code,
            currency_name,
            phone_code,
            postal_code_format,
            postal_code_regex,
            languages,
            geoname_id,
            neighbour_codes,
            equivalent_fips_code
        )
        VALUES (
            %(country_code)s,
            %(iso3)s,
            %(iso_numeric)s,
            %(fips_code)s,
            %(country_name)s,
            %(capital)s,
            %(area_sq_km)s,
            %(population)s,
            %(continent_code)s,
            %(top_level_domain)s,
            %(currency_code)s,
            %(currency_name)s,
            %(phone_code)s,
            %(postal_code_format)s,
            %(postal_code_regex)s,
            %(languages)s,
            %(geoname_id)s,
            %(neighbour_codes)s,
            %(equivalent_fips_code)s
        )

        ON CONFLICT (country_code)
        DO UPDATE SET

            iso3 = EXCLUDED.iso3,
            iso_numeric = EXCLUDED.iso_numeric,
            fips_code = EXCLUDED.fips_code,
            country_name = EXCLUDED.country_name,
            capital = EXCLUDED.capital,
            area_sq_km = EXCLUDED.area_sq_km,
            population = EXCLUDED.population,
            continent_code = EXCLUDED.continent_code,
            top_level_domain = EXCLUDED.top_level_domain,
            currency_code = EXCLUDED.currency_code,
            currency_name = EXCLUDED.currency_name,
            phone_code = EXCLUDED.phone_code,
            postal_code_format = EXCLUDED.postal_code_format,
            postal_code_regex = EXCLUDED.postal_code_regex,
            languages = EXCLUDED.languages,
            geoname_id = EXCLUDED.geoname_id,
            neighbour_codes = EXCLUDED.neighbour_codes,
            equivalent_fips_code = EXCLUDED.equivalent_fips_code,
            updated_at = NOW()
    """

    with psycopg.connect(DATABASE_URL) as connection:

        with connection.cursor() as cursor:

            cursor.execute(CREATE_TABLE_SQL)

            cursor.execute(
                "COMMENT ON TABLE geo.countries IS "
                "'Country and territory reference data from GeoNames countryInfo.txt';"
            )

            cursor.executemany(insert_sql, records)

            cursor.execute(
                "SELECT COUNT(*) FROM geo.countries"
            )

            total_count = cursor.fetchone()[0]

    return total_count


# =========================================================
# 5. VERIFY IMPORT
# =========================================================

def verify_import():

    with psycopg.connect(DATABASE_URL) as connection:

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT
                    country_code,
                    country_name,
                    capital,
                    currency_code,
                    continent_code
                FROM geo.countries
                WHERE country_code IN ('IN', 'CH', 'JP', 'GB', 'US')
                ORDER BY country_name;
            """)

            sample_records = cursor.fetchall()

            cursor.execute("""
                SELECT COUNT(*)
                FROM geo.countries
                WHERE country_name IS NULL
                   OR country_code IS NULL;
            """)

            invalid_count = cursor.fetchone()[0]

    return sample_records, invalid_count


# =========================================================
# 6. MAIN EXECUTION
# =========================================================

if __name__ == "__main__":

    print("=" * 60)
    print("TRAVELLER.AI - COUNTRY DATA IMPORT")
    print("=" * 60)

    print("\nReading GeoNames country information...")

    countries = load_country_records()

    print(f"Source records loaded: {len(countries)}")

    print("\nConnecting to Supabase...")

    total = import_countries(countries)

    print("\nImport completed.")

    print(f"Total records in geo.countries: {total}")

    print("\nVerifying sample countries...")

    samples, invalid_count = verify_import()

    for record in samples:

        code, name, capital, currency, continent = record

        print(
            f"{code} | {name} | Capital: {capital} | "
            f"Currency: {currency} | Continent: {continent}"
        )

    print(f"\nRecords with missing country name/code: {invalid_count}")

    print("\nCountry import process completed.")
