# Traveller.AI replacement changes — 2 January 2027

## Final-day departure planning simplification

- A missing return departure time defaults to **16:00 local time** and is labelled as an assumption.
- The sightseeing cutoff is always three hours before the return departure time: **13:00** for the default, or departure time minus three hours for a supplied time.
- Missing airport/station and transfer-duration details no longer block a final-morning plan.
- The planner no longer calculates or displays a separate transfer start time or transfer duration.
- Final-day activities remain restricted to researched shopping and café/restaurant venues and must finish by the cutoff.
- The final-day notes disclose the departure-time assumption and the cutoff.
- Existing tests were updated to assert the simplified behaviour.

## Iconic candidate eligibility

The existing iconic-candidate eligibility replacement from the previous package is retained unchanged in this package, along with its focused regression test.

## Scope limitations

This patch does not implement country-specific popular departure-hub selection, progressive Streamlit rendering, or end-to-end runtime optimisation. The default departure hub remains the final researched hub unless the traveller explicitly supplies a departure city. An explicitly supplied city that does not match the final researched day still requires the itinerary's destination allocation/research to be aligned; it is not silently overridden.
