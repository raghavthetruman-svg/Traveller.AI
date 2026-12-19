# Traveller.AI

Traveller.AI is a Streamlit application that turns a natural-language travel request into a researched, route-aware itinerary. It validates destinations, discovers places through public geospatial services, enriches visitor-access information, and produces a budget-conscious day-by-day plan.

## Features

- Parses destinations, dates, duration, budget, travellers, and preferences
- Validates countries and cities against a PostgreSQL destination database
- Detects destination mismatches and asks for clarification before planning
- Researches attractions using OpenStreetMap/Overpass, Wikidata, routing, and transport data
- Adds visitor-access and infrastructure context
- Builds route-aware itineraries with budget allocation and alternatives
- Displays planning diagnostics and clearly separates verified facts from estimates

## Architecture

The Streamlit application invokes the LangGraph workflow:

```text
Streamlit UI
    |
    v
orchestration/traveller_workflow_langgraph.py
    |
    +-- Travel Request Agent / destination validation
    +-- Research destination preparation
    +-- Travel Research Agent
    +-- Visitor Access Enrichment Agent
    +-- Budget and Itinerary Planner
    +-- Route and itinerary validation
```

The original `orchestration/traveller_workflow.py` remains available as a
compatibility/reference module used by shared helper functions and tests.

### MVP regional planning scope

- A regional or country-only request expands to no more than two verified
  research hubs.
- GeoNames populated-place records are ordered by population. Population is
  only a provisional proxy for an established hub, not a verified tourism
  popularity ranking.
- Explicitly selected city destinations are preserved; more than two explicit
  city bases require the traveller to narrow the request rather than having
  requested cities silently omitted.
- No regional centroid or coordinates are invented.
- Advanced theme-weighted base scoring, full regional route optimisation and
  duration-based 3-to-6+ base planning are deferred to a later iteration.

Key directories:

- `app.py` - Streamlit user interface
- `agents/` - request, destination, research, enrichment, and itinerary agents
- `orchestration/` - end-to-end workflow coordination
- `tools/` - destination database access, imports, and shared helpers
- `evaluations/` - regression and integration tests
- `data/` - local destination-related data
- `assets/` - application images

## Requirements

- Python 3.10 or newer
- A PostgreSQL database containing the `geo.countries`, `geo.places`, and `geo.place_aliases` tables
- A Sarvam API key
- Internet access for Sarvam, OpenStreetMap/Overpass, Wikidata, routing, and transport services

## Setup

1. Clone the repository and enter the project directory:

   ```bash
   git clone <repository-url>
   cd Traveller.AI
   ```

2. Create and activate a virtual environment:

   ```bash
   python -m venv .venv
   ```

   Windows:

   ```powershell
   .venv\Scripts\Activate.ps1
   ```

   macOS/Linux:

   ```bash
   source .venv/bin/activate
   ```

3. Install dependencies:

   ```bash
   python -m pip install -r requirements.txt
   python -m pip install "psycopg[binary]"
   ```

4. Create a `.env` file in the project root:

   ```dotenv
   SARVAM_API_KEY=your_sarvam_api_key
   SARVAM_MODEL=sarvam-105b
   DATABASE_URL=postgresql://username:password@host:5432/database
   ```

   Never commit `.env` or real credentials. The repository's `.gitignore` excludes `.env`.

5. Prepare the PostgreSQL destination tables. The project includes import helpers for country and administrative-region data:

   ```bash
   python tools/import_countries.py
   python tools/import_admin1_regions.py
   ```

   The database must also contain populated-place and alias records used by `tools/destination_resolver.py`.

## Run the Application

```bash
streamlit run app.py
```

Open the local URL printed by Streamlit, enter a destination and trip details, and generate an itinerary.

## Run Tests

Run the offline and regression tests with:

```bash
python -m unittest discover -s evaluations -p "test_*.py"
```

Some tests require live Sarvam, database, or geospatial-service access. Offline tests mock those integrations where possible.

## Configuration

| Variable | Required | Description |
| --- | --- | --- |
| `SARVAM_API_KEY` | Yes | API key used by the request parsing and itinerary agents |
| `SARVAM_MODEL` | No | Sarvam model name; defaults to `sarvam-105b` |
| `DATABASE_URL` | Yes | PostgreSQL connection string for destination lookup |

## Data and Reliability Notes

- Route durations are estimates and are not live traffic predictions.
- Nearby infrastructure does not prove that an attraction is open or publicly accessible.
- Accessibility labels are based on available OpenStreetMap tags; missing tags mean unverified, not unavailable.
- Public geospatial providers may rate-limit or become unavailable. The research agent uses bounded retries, endpoint rotation, caching, and explicit failure reporting.
- A destination may be rejected when its extracted identity does not match the requested destination.

## Security

- Keep API keys and database credentials in `.env`.
- Use a private repository while the project is in development.
- Rotate any credential that has ever been committed or shared.
- Do not upload database dumps, cached responses, or personal travel data.

## License

Add a license before distributing the project publicly.
