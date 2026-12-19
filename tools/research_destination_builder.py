"""Build research inputs from uniquely verified geographic records.

MVP policy: use no more than two overnight research bases. Country and
region hubs are selected from GeoNames populated places ordered by population;
population is a provisional hub proxy, not a tourism-popularity measure.
No coordinates are fabricated.
"""

MAX_MVP_RESEARCH_BASES = 2

def _destination_key(item):
    geoname_id = item.get("geoname_id")
    if geoname_id is not None:
        return ("geoname", str(geoname_id))
    return (str(item.get("country_code") or "").upper(),
            str(item.get("name") or "").casefold())


def _append_unique(destinations, item):
    key = _destination_key(item)
    if not any(_destination_key(existing) == key for existing in destinations):
        destinations.append(item)


def build_research_destinations(travel_request_result):
    """Build verified city destinations or expand region/country-only requests.

    Explicitly requested cities take precedence. A country is expanded only
    when there are no verified city or region destinations, preventing a
    country context such as Switzerland from broadening a Lucerne-only trip.
    """
    verified_countries = travel_request_result.get("verified_countries", []) or []
    verified_cities = travel_request_result.get("verified_cities", []) or []
    verified_country_contexts = travel_request_result.get("verified_country_contexts", []) or []
    verified_regions = travel_request_result.get("verified_regions", []) or []

    country_records = {}
    for country in verified_countries:
        if country.get("status") == "identified" and len(country.get("matches", [])) == 1:
            match = country["matches"][0]
            code = str(match.get("country_code") or "").upper()
            if code:
                country_records[code] = {
                    "country_code": code,
                    "country_name": country.get("country_name") or match.get("country_name") or match.get("name"),
                }
    for context in verified_country_contexts:
        code = str(context.get("country_code") or "").upper()
        if code:
            country_records.setdefault(code, {"country_code": code, "country_name": context.get("country_name")})

    destinations, skipped = [], []

    for city in verified_cities:
        requested_name = city.get("requested_name")
        matches = city.get("matches", []) or []
        if city.get("status") != "identified" or len(matches) != 1:
            skipped.append({"destination": requested_name, "reason": f"City was not uniquely verified (status={city.get('status')!r}, matches={len(matches)})."})
            continue
        match = matches[0]
        lat, lon = match.get("latitude"), match.get("longitude")
        if lat is None or lon is None:
            skipped.append({"destination": requested_name, "reason": "Verified city record has no coordinates."})
            continue
        code = str(match.get("country_code") or city.get("country_code") or "").upper()
        country_name = city.get("country_name") or match.get("country_name") or country_records.get(code, {}).get("country_name")
        _append_unique(destinations, {
            "name": match.get("name") or requested_name, "country_name": country_name,
            "country_code": code, "latitude": lat, "longitude": lon,
            "geoname_id": match.get("geoname_id"), "destination_scope": "city",
        })

    if len(destinations) > MAX_MVP_RESEARCH_BASES:
        raise RuntimeError(
            "The MVP currently supports a maximum of two explicitly selected city bases. "
            "Please narrow the request to two cities or fewer."
        )

    if verified_regions and len(destinations) < MAX_MVP_RESEARCH_BASES:
        from tools.destination_resolver import search_region_hubs
        for region in verified_regions:
            if len(destinations) >= MAX_MVP_RESEARCH_BASES:
                break
            matches = region.get("matches", []) or []
            if region.get("status") != "identified" or len(matches) != 1:
                skipped.append({"destination": region.get("requested_name"), "reason": "Administrative region was not uniquely verified."})
                continue
            match = matches[0]
            code, admin1 = match.get("country_code"), match.get("admin1_code")
            hubs = search_region_hubs(
                admin1, code, limit=MAX_MVP_RESEARCH_BASES - len(destinations),
                min_population=10000
            )
            if not hubs:
                skipped.append({"destination": region.get("requested_name"), "reason": "Region verified, but no populated research hubs with verified coordinates were found."})
                continue
            for hub in hubs:
                if len(destinations) >= MAX_MVP_RESEARCH_BASES:
                    break
                if hub.get("latitude") is None or hub.get("longitude") is None:
                    continue
                _append_unique(destinations, {
                    "name": hub.get("name"), "country_name": hub.get("country_name") or match.get("country_name"),
                    "country_code": code, "latitude": hub.get("latitude"), "longitude": hub.get("longitude"),
                    "region_name": match.get("name"), "region_admin1_code": admin1,
                    "geoname_id": hub.get("geoname_id"), "destination_scope": "region_hub",
                })

    # Country-only expansion: do this only when no explicit city/region was supplied.
    if not destinations and not verified_cities and not verified_regions and country_records:
        from tools.destination_resolver import search_country_hubs
        for code, country in country_records.items():
            if len(destinations) >= MAX_MVP_RESEARCH_BASES:
                break
            hubs = search_country_hubs(
                code, limit=MAX_MVP_RESEARCH_BASES - len(destinations),
                min_population=50000
            )
            if not hubs:
                skipped.append({"destination": country.get("country_name") or code, "reason": "Country verified, but no populated research hubs with verified coordinates were found."})
                continue
            for hub in hubs:
                if len(destinations) >= MAX_MVP_RESEARCH_BASES:
                    break
                if hub.get("latitude") is None or hub.get("longitude") is None:
                    continue
                _append_unique(destinations, {
                    "name": hub.get("name"), "country_name": hub.get("country_name") or country.get("country_name"),
                    "country_code": code, "latitude": hub.get("latitude"), "longitude": hub.get("longitude"),
                    "geoname_id": hub.get("geoname_id"), "destination_scope": "country_hub",
                })

    if not destinations:
        raise RuntimeError("No uniquely verified cities were available. No uniquely verified research locations with database coordinates were available. No coordinates have been guessed.")
    return destinations, skipped
