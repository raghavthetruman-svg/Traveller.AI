# Traveller.AI

## Intelligent, Agentic AI Travel Planning Platform

Traveller.AI is an Agentic AI-powered travel planning application designed to transform natural-language travel requests into researched, destination-aware and route-conscious travel itineraries.

The project combines multiple specialised AI agents, LangGraph orchestration, Model Context Protocol (MCP), Retrieval-Augmented Generation (RAG), PostgreSQL, geospatial research services and LangSmith observability.

The application is being developed as an iterative MVP, with the longer-term objective of becoming a scalable intelligent travel-planning platform.

---

# 1. Project Objectives

Traveller.AI aims to simplify travel planning by understanding a traveller's requirements and coordinating specialised agents to produce a practical travel plan.

The application should understand:

- Countries, regions and cities.
- Single-destination and multi-city trips.
- Travel dates and trip duration.
- Starting city and destination distinction.
- Total travel budget and traveller composition.
- Travel themes and interests.
- Dietary requirements and personal preferences.
- Geographical relationships between destinations.

The system should validate destination identity, research suitable places, consider visitor infrastructure, calculate routes and produce a day-wise itinerary.

A central design principle is that the system must distinguish verified information, estimates and unavailable information rather than inventing details.

# 2. Current MVP Capabilities

## 2.1 Destination Intelligence

- Identifies countries, administrative regions and cities.
- Distinguishes a starting city from a travel destination.
- Uses geographical database records to validate destinations.
- Supports destination aliases and alternate names.
- Detects ambiguous destination names.
- Handles explicit destination identity and mismatch validation.
- Supports country-level, region-level and multi-city requests.

## 2.2 Regional Planning

The current capstone MVP intentionally limits regional and country-level planning to a maximum of two verified research hubs or overnight bases.

Current behaviour:

- Country-only and region-only requests can expand into up to two verified hubs.
- GeoNames populated-place records are ordered by population.
- Population is a provisional proxy for established hubs, not a verified tourism-popularity score.
- Explicitly selected cities are preserved.
- More than two explicitly selected city bases trigger clarification rather than silently omitting requested cities.
- The application does not invent regional centroid coordinates.

Advanced theme-weighted base selection, duration-based three-to-six-plus base planning and full regional route optimisation are deferred to a later product iteration.

## 2.3 Travel Research

The Travel Research Agent discovers and evaluates attractions and places of interest using external geospatial and information providers.

Research integrations include:

- OpenStreetMap and Overpass.
- Wikidata enrichment.
- Valhalla routing.
- Public transport information where supported.
- Provider fallback, bounded retries and failure handling.

Provider availability is not guaranteed. The system should preserve successful research results when independent providers fail.

## 2.4 Visitor Access Enrichment

The Visitor Access Enrichment Agent gathers nearby infrastructure information.

It can identify mapped features such as:

- Transport infrastructure.
- Roads and paths.
- Nearby facilities.
- Other relevant mapped infrastructure.

Nearby mapped infrastructure is a research lead, not proof that an attraction is open, publicly accessible or connected by a usable visitor route.

## 2.5 Budget and Itinerary Planning

The Budget and Itinerary Planner creates a day-wise itinerary using researched destinations and available trip details.

It considers:

- Trip duration.
- Traveller composition.
- Budget and currency.
- Selected travel themes.
- Eligible attractions.
- Geographical and route considerations.
- Travel preferences and dietary requirements.

Budget calculations must distinguish planning allowances from verified market prices.

## 2.6 Model Context Protocol (MCP)

Traveller.AI exposes selected existing capabilities through an MCP server.

Current MCP tools include:

- `destination_search`
- `travel_research`
- `travel_research_multiple`
- `visitor_access_enrichment`

The MCP server delegates to existing Traveller.AI agents and resolver functionality. It does not introduce a separate implementation of the underlying business logic.

The LangGraph workflow can invoke these capabilities through the MCP client.

## 2.7 Retrieval-Augmented Generation (RAG)

Traveller.AI includes a travel knowledge retrieval pipeline using PostgreSQL and pgvector.

Current components:

- Wikivoyage source corpus.
- Heading-aware document ingestion.
- Text chunking.
- Sentence Transformer embeddings.
- 384-dimensional `all-MiniLM-L6-v2` embeddings.
- PostgreSQL/pgvector storage.
- Semantic similarity retrieval.
- Destination, country and category filters.
- Source attribution and revision information.

The application retrieves relevant travel knowledge and displays the retrieved passages for transparency.

**Current limitation:** RAG retrieval is integrated into the LangGraph workflow, but the Budget and Itinerary Planner does not yet consume the retrieved passages as direct planning context. The current implementation must not be described as fully RAG-grounded itinerary generation.

## 2.8 LangSmith Observability

LangSmith is integrated for tracing and monitoring application execution.

Configuration uses:

- `LANGSMITH_TRACING`
- `LANGSMITH_API_KEY`
- `LANGSMITH_PROJECT`
- `LANGSMITH_ENDPOINT`

The configured LangSmith project is `Traveller.AI`.

The application uses the APAC LangSmith endpoint.

Tracing has been verified for:

- LangGraph workflow execution.
- MCP tool calls.
- RAG semantic retrieval.
- Run inputs and outputs.
- Execution latency.
- Failed-run visibility.

LangSmith is currently used for observability and debugging. Automated evaluation datasets, quality scoring, dashboards and alerting are separate capabilities and are not yet part of the completed MVP.

---

# 3. Technology Stack

| Component | Technology |
|---|---|
| Frontend | Streamlit |
| Programming language | Python 3.12 |
| Agent framework | LangChain |
| Agent orchestration | LangGraph |
| LLM integration | Sarvam AI, Groq integrations |
| Tool interoperability | Model Context Protocol |
| Observability | LangSmith |
| Primary database | PostgreSQL |
| Vector search | pgvector |
| Embeddings | Sentence Transformers |
| Embedding model | all-MiniLM-L6-v2 |
| Geographical data | GeoNames |
| Place discovery | OpenStreetMap / Overpass |
| Routing | Valhalla |
| Source knowledge | Wikivoyage |
| Data processing | Pandas |

---

# 4. Project Structure

The principal project structure is:

```text
Traveller.AI/
│
├── agents/
│   ├── destination_agent.py
│   ├── destination_agent_v2.py
│   ├── travel_request_agent_v1.py
│   ├── travel_research_agent_v1.py
│   ├── visitor_access_enrichment_agent_v1.py
│   └── budget_itinerary_agent_v1.py
│
├── assets/
│   └── Logo.png
│
├── data/
│   ├── destinations.json
│   ├── geonames/
│   └── rag_sources/
│       └── wikivoyage/
│
├── evaluations/
│   ├── test_destination_agent.py
│   ├── test_mcp_langgraph_integration.py
│   ├── test_travel_knowledge_service.py
│   ├── test_traveller_workflow_langgraph_offline.py
│   └── ...
│
├── integration_runner/
│
├── mcp_server/
│   ├── client.py
│   └── server.py
│
├── memory/
│
├── orchestration/
│   ├── traveller_workflow.py
│   └── traveller_workflow_langgraph.py
│
├── rag/
│   ├── audit_corpus.py
│   ├── ingest_wikivoyage.py
│   ├── migrate_rag_schema.py
│   ├── retrieve_travel_knowledge.py
│   ├── setup_database.py
│   ├── travel_knowledge_service.py
│   └── wikivoyage_downloader.py
│
├── tools/
│   ├── destination_resolver.py
│   ├── import_admin1_regions.py
│   ├── import_countries.py
│   ├── research_destination_builder.py
│   └── retry_cooldown.py
│
├── app.py
├── requirements.txt
├── README.md
└── .gitignore
```

The above is an architectural overview. Refer to the actual repository for the complete and latest file inventory.

## Important files

| File | Responsibility |
|---|---|
| `app.py` | Streamlit interface and workflow invocation |
| `agents/destination_agent_v2.py` | Destination intelligence |
| `agents/travel_request_agent_v1.py` | Travel request interpretation |
| `agents/travel_research_agent_v1.py` | Place and attraction research |
| `agents/visitor_access_enrichment_agent_v1.py` | Visitor infrastructure enrichment |
| `agents/budget_itinerary_agent_v1.py` | Budget and itinerary generation |
| `orchestration/traveller_workflow_langgraph.py` | Main workflow orchestration |
| `orchestration/traveller_workflow.py` | Shared legacy compatibility functions |
| `mcp_server/server.py` | MCP server and exposed tools |
| `mcp_server/client.py` | LangGraph-to-MCP integration |
| `rag/travel_knowledge_service.py` | Reusable RAG retrieval service |
| `rag/ingest_wikivoyage.py` | Knowledge corpus ingestion |
| `tools/destination_resolver.py` | PostgreSQL destination lookup |
| `tools/research_destination_builder.py` | Regional and destination research preparation |

---

# 5. Development Environment Setup

## 5.1 Prerequisites

- Python 3.12 recommended.
- Git.
- PostgreSQL.
- A PostgreSQL installation with pgvector available.
- Sarvam API credentials.
- LangSmith API key for tracing.
- Internet connectivity for external research providers.

## 5.2 Clone the repository

```powershell
git clone <repository-url>
cd Traveller.AI
```

## 5.3 Create a virtual environment

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks activation, run Python directly using:

```powershell
.\.venv\Scripts\python.exe
```

## 5.4 Install dependencies

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## 5.5 Configure environment variables

Create a `.env` file in the project root.

Example:

```dotenv
# ==================================================
# LLM CONFIGURATION
# ==================================================

SARVAM_API_KEY=your_sarvam_api_key
SARVAM_MODEL=sarvam-105b

# Add GROQ_API_KEY if the selected Groq integration requires it.
GROQ_API_KEY=your_groq_api_key


# ==================================================
# DATABASE CONFIGURATION
# ==================================================

DATABASE_URL=postgresql://username:password@host:5432/database


# ==================================================
# LANGSMITH OBSERVABILITY
# ==================================================

LANGSMITH_TRACING=true
LANGSMITH_API_KEY=your_langsmith_api_key
LANGSMITH_PROJECT=Traveller.AI
LANGSMITH_ENDPOINT=https://apac.api.smith.langchain.com
```

Use the appropriate API keys and database connection details for your environment.

Never commit `.env` or share its contents.

If a provider is not configured, determine whether the relevant application functionality supports graceful failure or requires that provider before running the workflow.

---

# 6. Database Setup

Traveller.AI uses PostgreSQL for destination resolution and RAG storage.

## 6.1 Geographical database

The destination resolver expects geographical tables including:

- `geo.countries`
- `geo.places`
- `geo.place_aliases`
- `geo.admin1_regions`

GeoNames is used as an underlying geographical data source.

Large GeoNames downloads are intentionally excluded from normal Git version control.

The project expects the relevant source files under:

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

These scripts require the corresponding GeoNames source files to be present.

**Important:** The destination resolver also requires populated-place and alias data in PostgreSQL. Do not assume that running the two import scripts above alone creates the complete geographical database. Check the existing database schema and the project's full GeoNames import procedure before setting up a fresh environment.

Do not run database import or destructive migration operations against a production database without a backup.

## 6.2 RAG database

The RAG subsystem uses an isolated PostgreSQL schema named `rag`.

The setup script is:

```powershell
.\.venv\Scripts\python.exe rag\setup_database.py
```

It creates or verifies the RAG schema and associated tables, including document and chunk storage.

The pgvector extension must be installed and available in the PostgreSQL server.

## 6.3 Wikivoyage corpus

Source JSON files are stored under:

```text
data/rag_sources/wikivoyage/
```

The repository contains the source corpus used by the ingestion pipeline.

The main RAG ingestion components are:

- `rag/wikivoyage_downloader.py`
- `rag/audit_corpus.py`
- `rag/ingest_wikivoyage.py`
- `rag/travel_knowledge_service.py`

Before downloading or replacing source documents, inspect the downloader's options:

```powershell
.\.venv\Scripts\python.exe rag\wikivoyage_downloader.py --help
```

Before ingesting the corpus, inspect the ingestion options:

```powershell
.\.venv\Scripts\python.exe rag\ingest_wikivoyage.py --help
```

Use the commands supported by the installed script version.

The source corpus should retain appropriate attribution, licensing and revision information.

---

# 7. Application Execution

From the project root:

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Streamlit will provide a local URL, normally:

```text
http://localhost:8501
```

Open the URL in a browser.

The application accepts the travel request and coordinates the workflow.

The application currently supports MCP and RAG workflow execution through the configured workflow invocation.

---

# 8. LangGraph Workflow

The main workflow is implemented in:

```text
orchestration/traveller_workflow_langgraph.py
```

The current high-level execution sequence is:

```text
START
  |
  v
Initialise
  |
  v
Analyse Request
  |
  v
Prepare Destinations
  |
  v
Research Destinations
  |
  v
Visitor Access Enrichment
  |
  v
Retrieve Travel Knowledge (RAG)
  |
  v
Create Itinerary
  |
  v
Route and Validate
  |
  v
END
```

The graph handles conditional progression and early termination when required stages fail.

The original sequential workflow remains available because the LangGraph implementation reuses shared helper functions and compatibility logic.

Do not remove it without reviewing imports and regression tests.

---

# 9. MCP Architecture

The MCP server is implemented in:

```text
mcp_server/server.py
```

The synchronous client adapter is:

```text
mcp_server/client.py
```

The workflow uses MCP to invoke selected existing application capabilities.

The current MCP integration uses local stdio transport.

To troubleshoot MCP:

1. Check that the Python environment is activated.
2. Verify that the MCP SDK is installed.
3. Verify the MCP server tool definitions.
4. Run the MCP protocol and integration tests.
5. Inspect LangSmith traces for tool inputs, outputs and errors.

The MCP server should remain an adapter to the existing agent functionality rather than becoming a duplicate implementation of the agents.

---

# 10. LangSmith Observability

LangSmith provides visibility into application execution.

Open the configured LangSmith workspace and select the `Traveller.AI` project.

Inspect:

- Parent LangGraph workflow runs.
- Individual graph nodes.
- MCP tool-call child runs.
- RAG retrieval child runs.
- Input and output fields.
- Run status and execution duration.
- Failed executions and error messages.

A trace can contain multiple nested runs. The parent workflow represents the overall execution, while child runs represent individual operations.

When investigating a failure:

1. Locate the parent workflow trace.
2. Identify the failed node or child operation.
3. Inspect the input and output.
4. Review the exception and associated metadata.
5. Determine whether the problem originates in the agent, external provider, database, MCP integration or orchestration layer.

LangSmith tracing should not be confused with automated evaluation. Quality evaluations and evaluation datasets can be developed separately.

---

# 11. Testing and Regression

The project maintains offline regression tests and separate live integration tests.

## 11.1 Full offline regression suite

Run:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s evaluations -p "test_*.py" -v
```

The previously confirmed regression baseline was:

**270 tests passed, 0 failures.**

This is a historical checkpoint, not a guarantee that every future code revision will pass.

Always record the actual result after making changes.

## 11.2 MCP tests

```powershell
.\.venv\Scripts\python.exe -m unittest evaluations.test_mcp_langgraph_integration evaluations.test_mcp_protocol evaluations.test_mcp_server_tools -v
```

Previously confirmed:

**13 tests passed.**

## 11.3 RAG service tests

```powershell
.\.venv\Scripts\python.exe -m unittest evaluations.test_travel_knowledge_service -v
```

Previously confirmed:

**8 tests passed.**

## 11.4 Workflow tests

```powershell
.\.venv\Scripts\python.exe -m unittest evaluations.test_traveller_workflow_langgraph_offline evaluations.test_traveller_workflow_offline -v
```

## 11.5 Live integration tests

Live tests may require:

- PostgreSQL access.
- Valid API credentials.
- External provider availability.
- Network access.

Examples include:

```text
test_mcp_lucerne_live.py
test_research_agent_overpass_ch.py
tools/test_swiss_intercity_live.py
```

Do not run live tests as a substitute for offline regression testing.

Run offline tests first, then targeted live integration tests.

---

# 12. Development Guidelines and Continuation Handover

This section is intended for anyone continuing development of Traveller.AI.

## 12.1 Preserve the working baseline

The project has undergone multiple rounds of agent development and regression testing.

The existing agents should be treated as stabilised components unless a specific, reproducible defect requires changes.

Before modifying any agent:

1. Identify the actual defect.
2. Locate the relevant existing tests.
3. Establish a failing test or reproducible example.
4. Make the smallest necessary change.
5. Run targeted regression.
6. Run the full offline regression suite.
7. Record the change in Git.

Do not refactor stable agents simply to improve code style or introduce a different architecture.

## 12.2 Current development priorities

The following priorities represent the remaining MVP and subsequent development work.

### Priority 1 — Stabilise and complete the MVP

- Preserve existing agent behaviour.
- Maintain the passing regression baseline.
- Verify LangGraph orchestration and shared-state handoffs.
- Confirm MCP integration.
- Confirm RAG retrieval integration.
- Maintain LangSmith observability.
- Validate the Streamlit user journey.
- Prepare a repeatable demonstration environment.

### Priority 2 — Improve agent execution observability

Potential enhancements:

- Dedicated tracing for important agent operations.
- Consistent run names and metadata.
- Execution duration tracking.
- Structured error reporting.
- Retry visibility.
- LangSmith evaluation datasets.
- Automated quality evaluation.

### Priority 3 — RAG enhancement

The current retrieval stage returns travel knowledge to the workflow, but the planner does not yet consume the retrieved passages directly.

Future work:

- Pass relevant RAG passages into the planner.
- Ground destination-specific explanations in retrieved sources.
- Improve retrieval relevance.
- Add retrieval evaluation datasets.
- Add source freshness and coverage checks.
- Evaluate retrieval quality across different destinations.

### Priority 4 — User experience

Potential improvements:

- Progressive rendering of workflow results.
- Clearer user-facing error messages.
- Better visibility of workflow progress.
- Reduced perceived execution latency.
- Improved destination autocomplete.
- Better presentation of itinerary alternatives.

### Priority 5 — Reliability and scalability

- Improve provider failure handling.
- Review LLM fallback behaviour separately from external data-provider fallback.
- Profile agent execution times.
- Introduce safe caching and parallel execution where appropriate.
- Review database performance.
- Review API usage and operational costs.
- Improve deployment and monitoring.

### Priority 6 — Future regional planning

The two-base regional planning limit is an MVP constraint.

A later iteration should introduce an Intelligent Regional Base Planner capable of selecting a larger number of overnight bases based on:

- Trip duration.
- Travel themes.
- Attraction and activity coverage.
- Geography.
- Route efficiency.
- Transport connectivity.
- Accommodation availability and budget.

The longer-term product may support duration-dependent base counts, rather than applying the current two-base cap.

Do not implement this expanded model as part of the capstone MVP unless the scope is deliberately reopened.

## 12.3 Recommended development workflow

For every substantial change:

```text
Understand the requirement
        |
        v
Inspect existing implementation
        |
        v
Identify affected components
        |
        v
Review existing regression tests
        |
        v
Implement minimal change
        |
        v
Run focused tests
        |
        v
Run full offline regression
        |
        v
Validate live integrations if required
        |
        v
Review Git diff
        |
        v
Commit and push
```

Avoid changing multiple unrelated components in one debugging cycle.

## 12.4 Working with an AI coding assistant

When continuing development with an AI coding assistant, provide:

- This README.
- The latest project structure.
- Current Git status and latest commit.
- Relevant source files.
- Exact terminal errors and test results.
- The current MVP priorities.

The assistant should:

1. Understand the existing architecture before proposing changes.
2. Avoid assumptions about files, functions or database schemas.
3. Inspect existing implementation before changing it.
4. Preserve frozen agent behaviour.
5. Prefer complete replacement files when a file needs modification.
6. Explain the exact file path and execution commands.
7. Avoid requesting API keys, passwords or `.env` contents.
8. Run targeted and full regression tests before recommending a commit.
9. Avoid unnecessary architecture changes or duplicate implementations.
10. Keep deferred product improvements separate from MVP completion.

For continuity, use the latest committed code as the source of truth rather than relying only on old screenshots, trace exports or historical backup files.

---

# 13. Known Limitations

The following limitations should be understood when evaluating current application output:

- External geospatial providers may rate-limit or become unavailable.
- Nearby infrastructure does not establish public access.
- Route durations are estimates, not live traffic predictions.
- Public transport timetable coverage may be incomplete for future dates.
- Budget allowances are not verified live market prices.
- RAG retrieval is integrated but not yet directly consumed by the itinerary planner.
- The regional planning model currently supports at most two verified hubs.
- LangSmith observability is configured, but comprehensive automated evaluation is a future enhancement.

The application should report uncertainty rather than invent missing information.

---

# 14. Git and Repository Management

Check the current state:

```powershell
git status
```

Review changes:

```powershell
git diff
```

After tests pass:

```powershell
git add .
git commit -m "Describe the change"
git push origin master
```

Never stage `.env` or local credentials.

The repository should exclude:

- Virtual environments.
- Python cache files.
- Local backups.
- Large GeoNames downloads.
- Local database/build artifacts.
- Temporary logs.

The small destination data file and Wikivoyage source corpus should remain available to support application reconstruction and RAG ingestion.

---

# 15. Project Status

Traveller.AI has progressed beyond a basic single-agent prototype.

The current architecture includes:

- Multiple specialised agents.
- LangGraph orchestration.
- MCP tool integration.
- PostgreSQL-backed destination resolution.
- PostgreSQL/pgvector RAG retrieval.
- Streamlit application integration.
- LangSmith execution tracing.
- Offline regression and integration testing.

The immediate development objective is to complete and validate the capstone MVP while preserving the existing stable agent implementations.

Substantial itinerary-quality improvements, advanced regional planning, automated evaluation and production-scale deployment remain separate future workstreams.

---

# 16. Final Development Principle

**Build on what works. Validate before changing. Preserve regression coverage.**

Traveller.AI should evolve through controlled, testable iterations rather than repeated architectural rewrites.

The priority is a reliable, reproducible and demonstrable travel-planning MVP, followed by carefully scoped enhancements.