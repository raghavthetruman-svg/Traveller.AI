# Traveller.AI

## Agentic AI Travel Planning Platform

Traveller.AI is an iterative travel-planning MVP that turns natural-language travel requests into researched, destination-aware itineraries. It combines specialised Python components, LangGraph orchestration, MCP tool integration, PostgreSQL-backed destination resolution, travel-knowledge retrieval and LangSmith tracing.

The immediate objective is a reliable, reproducible capstone MVP. Advanced regional planning and production-scale capabilities remain future work.

## 1. Current MVP capabilities

### Destination intelligence
- Identifies countries, administrative regions and cities.
- Supports aliases, alternate names, multi-city requests and ambiguous-name detection.
- Distinguishes the traveller's starting city from requested destinations.
- Validates destination identity and geographic relationships using the geographical database.

### Regional research hubs
- Country-only and region-only requests can expand into up to **two verified research hubs**.
- Candidate hubs are currently selected using GeoNames populated-place data, with population used as a provisional proxy for established hubs—not as a tourism-popularity score.
- Explicitly requested cities are preserved. Requests containing more than two explicit city bases require clarification rather than silently dropping a city.
- The system does not invent regional-centroid coordinates.

The two-hub limit is an MVP processing constraint. Theme-aware selection, duration-based overnight-base planning and broader regional route optimisation are deferred.

### Travel research and visitor-access enrichment
The research components use external geospatial and information providers, including:
- OpenStreetMap / Overpass for place discovery and mapped features.
- Wikidata enrichment where available.
- Valhalla for route estimates.
- Public-transport information where supported.

Provider availability and geographic coverage vary. Nearby mapped infrastructure is not proof that an attraction is open, publicly accessible or connected by a usable visitor route. Route durations are estimates, not live traffic predictions.

### Budget and itinerary planning
The planner creates a day-wise itinerary from the interpreted travel request and researched places. It considers trip duration, traveller composition, budget and currency, themes, eligible attractions, routes and stated preferences.

Budget allocations are planning allowances unless explicitly identified as verified market prices. The current MVP does not provide comprehensive live flight, hotel, restaurant or ticket pricing.

### MCP integration
The MCP server exposes selected existing application capabilities:
- `destination_search`
- `travel_research`
- `travel_research_multiple`
- `visitor_access_enrichment`

The MCP server is an adapter to existing application functionality; it should not duplicate the underlying business logic. The LangGraph workflow can call these capabilities through the MCP client. The current integration uses local stdio transport.

### RAG / travel knowledge retrieval
The project includes a Wikivoyage-based travel-knowledge ingestion and retrieval pipeline:
- Heading-aware ingestion and text chunking.
- Sentence Transformer embeddings using `all-MiniLM-L6-v2` (384 dimensions).
- PostgreSQL with the pgvector extension for vector storage and similarity retrieval.
- Destination, country and category filters, with source attribution and revision information.

Retrieved passages are surfaced in the workflow for transparency. **The itinerary planner does not yet consume those passages as direct planning context**, so the current implementation should not be described as fully RAG-grounded itinerary generation.

### LangSmith observability
LangSmith is used for execution tracing and debugging. The project configuration uses:
- `LANGSMITH_TRACING`
- `LANGSMITH_API_KEY`
- `LANGSMITH_PROJECT`
- `LANGSMITH_ENDPOINT`

The configured project name is `Traveller.AI`; the APAC endpoint is used in the current environment. Tracing provides visibility into workflow and child operations, inputs/outputs, latency and failures. Automated evaluation datasets, quality scoring, dashboards and alerting are separate capabilities.

## 2. Technology stack

| Area | Technology |
|---|---|
| User interface | Streamlit |
| Language | Python 3.12 |
| Agent framework | LangChain |
| Workflow orchestration | LangGraph |
| LLM provider | Sarvam AI |
| Tool interoperability | Model Context Protocol (MCP) |
| Tracing and observability | LangSmith |
| Relational database | PostgreSQL |
| Vector search | pgvector |
| Embeddings | Sentence Transformers (`all-MiniLM-L6-v2`) |
| Geographic data | GeoNames |
| Place discovery | OpenStreetMap / Overpass and Wikidata enrichment |
| Routing | Valhalla |
| Travel-knowledge source | Wikivoyage |
| Data processing | Pandas |

## 3. Project structure

The following is a high-level guide to the principal components. The repository is the source of truth for the current complete file inventory.

```text
Traveller.AI/
├── agents/
│   ├── travel_request_agent_v1.py
│   ├── travel_research_agent_v1.py
│   ├── visitor_access_enrichment_agent_v1.py
│   └── budget_itinerary_agent_v1.py
├── assets/
├── data/
│   ├── geonames/
│   └── rag_sources/
│       └── wikivoyage/
├── evaluations/
├── integration_runner/
├── mcp_server/
│   ├── client.py
│   └── server.py
├── memory/
├── orchestration/
│   ├── traveller_workflow.py
│   └── traveller_workflow_langgraph.py
├── rag/
├── tools/
│   ├── destination_resolver.py
│   └── research_destination_builder.py
├── app.py
├── requirements.txt
└── README.md
```

### Important files

| File | Responsibility |
|---|---|
| `app.py` | Streamlit interface and workflow invocation |
| `agents/travel_request_agent_v1.py` | Travel-request interpretation |
| `agents/travel_research_agent_v1.py` | Attraction and place research |
| `agents/visitor_access_enrichment_agent_v1.py` | Visitor-infrastructure enrichment |
| `agents/budget_itinerary_agent_v1.py` | Budget and itinerary generation |
| `orchestration/traveller_workflow_langgraph.py` | Main LangGraph workflow |
| `mcp_server/server.py` | MCP server and exposed tools |
| `mcp_server/client.py` | Workflow-to-MCP client integration |
| `rag/` | Travel-knowledge ingestion and retrieval |
| `tools/destination_resolver.py` | PostgreSQL destination lookup |
| `tools/research_destination_builder.py` | Preparation of destination research hubs |

## 4. Development environment setup

### Prerequisites
- Python 3.12.
- Git.
- PostgreSQL with the pgvector extension available.
- Sarvam API credentials.
- LangSmith API key for tracing.
- Internet access for external research providers.

### Clone the repository

```powershell
git clone https://github.com/raghavthetruman-svg/Traveller.AI.git
cd Traveller.AI
```

### Create and activate a virtual environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks activation, invoke the environment's Python directly:

```powershell
.\.venv\Scripts\python.exe
```

### Install dependencies

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### Configure environment variables

Create a `.env` file in the project root:

```dotenv
# LLM
SARVAM_API_KEY=your_sarvam_api_key
SARVAM_MODEL=sarvam-105b

# PostgreSQL
DATABASE_URL=postgresql://username:password@host:5432/database

# LangSmith
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=your_langsmith_api_key
LANGSMITH_PROJECT=Traveller.AI
LANGSMITH_ENDPOINT=https://apac.api.smith.langchain.com
```

Use your actual database connection details. Never commit `.env`, API keys or passwords, and do not share the contents of the file.

## 5. Database and travel-knowledge setup

### Geographic database

The destination resolver expects geographical tables including:
- `geo.countries`
- `geo.places`
- `geo.place_aliases`
- `geo.admin1_regions`

GeoNames is the underlying geographical data source. Large GeoNames downloads are not intended to be committed to Git.

The expected local data layout includes:

```text
data/
└── geonames/
    ├── raw/
    ├── cities/
    └── processed/
```

The country and administrative-region import helpers are:

```powershell
.\.venv\Scripts\python.exe tools\import_countries.py
.\.venv\Scripts\python.exe tools\import_admin1_regions.py
```

These scripts require their corresponding GeoNames source files. Running only these two scripts does not necessarily populate every table required by the resolver; check the complete import procedure and current database schema before setting up a new environment.

Back up the database before running migrations or import operations against a production database.

### RAG database and corpus

The RAG subsystem uses a PostgreSQL schema named `rag`. Its setup script is:

```powershell
.\.venv\Scripts\python.exe rag\setup_database.py
```

The PostgreSQL server must have pgvector installed and enabled. Wikivoyage source files are stored under `data/rag_sources/wikivoyage/`.

Relevant components include `rag/wikivoyage_downloader.py`, `rag/audit_corpus.py`, `rag/ingest_wikivoyage.py` and `rag/travel_knowledge_service.py`.

Before downloading, replacing or ingesting source material, inspect the script options:

```powershell
.\.venv\Scripts\python.exe rag\wikivoyage_downloader.py --help
.\.venv\Scripts\python.exe rag\ingest_wikivoyage.py --help
```

Retain appropriate source attribution, licensing and revision information.

## 6. Run the application

From the project root:

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Streamlit normally makes the application available at `http://localhost:8501`.

Using `python -m streamlit` avoids relying on a potentially stale Windows `streamlit.exe` launcher.

## 7. Workflow overview

The main workflow is implemented in `orchestration/traveller_workflow_langgraph.py`.

```text
Start
  |
  v
Initialise and analyse request
  |
  v
Prepare and validate destinations
  |
  v
Research destinations
  |
  v
Enrich visitor-access information
  |
  v
Retrieve travel knowledge
  |
  v
Generate itinerary
  |
  v
Route and validate
  |
  v
End
```

The graph supports conditional progression and early termination when required stages fail. The earlier sequential workflow remains available for shared helper functions and compatibility; do not remove it without checking imports and regression coverage.

## 8. Testing

The project has offline regression tests and separate live integration tests.

### Full offline regression suite

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s evaluations -p "test_*.py" -v
```

Always record the actual test count and result from the current run. Historical test counts in old logs or handovers should not be treated as the current baseline.

### Focused MCP tests

```powershell
.\.venv\Scripts\python.exe -m unittest evaluations.test_mcp_langgraph_integration evaluations.test_mcp_protocol evaluations.test_mcp_server_tools -v
```

### RAG service tests

```powershell
.\.venv\Scripts\python.exe -m unittest evaluations.test_travel_knowledge_service -v
```

### Workflow tests

```powershell
.\.venv\Scripts\python.exe -m unittest evaluations.test_traveller_workflow_langgraph_offline evaluations.test_traveller_workflow_offline -v
```

Live integration tests may require database access, API credentials, external provider availability and internet connectivity. Run offline regression tests first; use live tests to validate specific external integrations rather than as a replacement for offline tests.

## 9. Current limitations

- External geospatial providers may rate-limit or become unavailable.
- Nearby mapped infrastructure does not establish public access to an attraction.
- Route durations are estimates, not live traffic predictions.
- Public-transport timetable coverage may be incomplete, particularly for future dates.
- Budget allocations are not verified live market prices.
- RAG retrieval is integrated, but retrieved passages are not yet direct planner context.
- Country- and region-level research is currently limited to two verified hubs.
- LangSmith tracing is in place; comprehensive automated evaluation and alerting remain future work.

The application should communicate uncertainty and missing evidence rather than inventing information.

## 10. Development priorities

### Complete and validate the MVP
- Preserve stable agent behaviour and the passing regression baseline.
- Verify LangGraph state handoffs, MCP integration and RAG retrieval.
- Validate the Streamlit user journey.
- Prepare a repeatable demonstration environment.

### Improve observability and reliability
- Improve trace naming and metadata.
- Measure end-to-end and per-agent execution time.
- Improve structured error reporting and retry visibility.
- Evaluate safe caching, parallel execution and provider fallback behaviour.
- Add automated quality evaluation when the MVP is stable.

### Improve RAG
- Evaluate retrieval relevance and coverage.
- Add retrieval evaluation and source-freshness checks.
- In a later iteration, pass relevant retrieved passages into the planner and ground destination-specific explanations in sources.

### Improve user experience
- Continue progressive rendering and clearer workflow-progress feedback.
- Replace technical exception dumps with useful user-facing error messages.
- Improve destination selection and presentation of itinerary alternatives.

### Future regional planning
The two-hub limit is an MVP constraint. A later Intelligent Regional Base Planner may select more overnight bases using trip duration, themes, attraction coverage, geography, route efficiency, transport connectivity and accommodation constraints. Do not expand this model as part of the capstone MVP unless the scope is deliberately reopened.

## 11. Development and handover guidelines

For a substantial change:

1. Understand the requirement and reproduce the issue.
2. Inspect the current implementation and related tests.
3. Make the smallest necessary change.
4. Run focused tests, then the full offline regression suite.
5. Validate live integrations when relevant.
6. Review the Git diff.
7. Commit and push only after validation.

Avoid refactoring stable agents for style alone or changing unrelated components in one debugging cycle.

When working with an AI coding assistant, provide the latest relevant source files, Git status, commit, exact errors and test output. The assistant should inspect the implementation before proposing changes, preserve regression coverage, prefer complete replacement files when a file needs modification, and never request API keys or `.env` contents.

## 12. Git hygiene

```powershell
git status
git diff
```

After reviewing changes and confirming tests:

```powershell
git add README.md requirements.txt
git commit -m "Clean project documentation and dependencies"
git push origin master
```

Never stage `.env` or local credentials. Keep virtual environments, Python caches, local backups, large downloads, database/build artifacts and temporary logs out of the repository.

## Final development principle

**Build on what works. Validate before changing. Preserve regression coverage.**

Traveller.AI should evolve through controlled, testable iterations toward a reliable and demonstrable travel-planning product.


## V4.3 — Execution Time & Performance Observability

- Added central timing instrumentation around every LangGraph node.
- Records end-to-end duration for `prepare`, `complete`, and `run` workflow entry points.
- Emits structured log records for node and workflow duration, status, and mode.
- Exposes a collapsed **Execution performance (diagnostics)** section in the successful Streamlit result, showing total duration and per-node timings.
- Existing MCP client timing logs continue to report individual tool-call duration, retries, and failures.
- Instrumentation uses a monotonic performance clock and does not change agent inputs, planning decisions, routing rules, or research safeguards.
- Added offline tests in `evaluations/test_performance_observability_v43.py`.
