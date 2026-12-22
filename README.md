# Traveller.AI

**Thoughtful journeys. Beautifully planned.**

Traveller.AI is an AI-assisted travel-planning and destination-discovery application. It is designed to turn a traveller's natural-language request into a destination-verified, researched and route-aware itinerary that considers dates, duration, budget, traveller details and preferences.

The project is being developed as an Agentic AI capstone MVP, with a longer-term vision of becoming a scalable travel-planning product.

> **Project status:** The Streamlit application, destination intelligence, research, visitor-access enrichment, itinerary planning, LangGraph orchestration and MCP tool integration have been developed. The RAG knowledge base is under development. RAG retrieval is not yet connected to the main travel workflow. See [Implementation status](#implementation-status).

## Product direction

Traveller.AI aims to help travellers answer three questions:

1. **Where should I go?** Recognise and resolve country, region, city, alias and multi-destination requests.
2. **What can I do there?** Research attractions, activities and less-obvious experiences, with useful visitor-access context.
3. **How can I plan the trip realistically?** Build a day-by-day plan that respects the available dates, duration, budget, route constraints and traveller preferences.

The product direction includes popular travel plans, Hidden Gems / Surprise Me discovery, multi-theme selection, local cuisine, vegetarian and vegan options, currency conversion, and eventually broader flight, accommodation and booking comparisons. These ambitions should not be confused with live integrations that are already available.

## Current MVP capabilities

- Natural-language travel request analysis and structured trip details.
- Destination identity checks against the project's PostgreSQL geographical database.
- Country, city and multi-city destination handling, including ambiguity and mismatch checks.
- Protection against accidentally treating the departure city as a destination.
- Research of named places and attractions using OpenStreetMap / Overpass and related public data services.
- Route calculations through Valhalla and selected transport-data integrations.
- Visitor-access enrichment based on available source tags, with unverified information distinguished from confirmed restrictions.
- Budget-aware, day-by-day itinerary generation and route/itinerary validation.
- LangGraph workflow orchestration with structured shared state, agent handoffs and failure handling.
- MCP server exposing selected Traveller.AI capabilities as tools.
- Offline regression and integration evaluations.

The system distinguishes researched facts from estimates. It does not guarantee that a place is open, that a route is accessible, or that an attraction is publicly accessible merely because nearby infrastructure exists.

## Architecture

### Main application workflow

The Streamlit application calls the LangGraph workflow in `orchestration/traveller_workflow_langgraph.py`.

```text
                         Streamlit UI
                              |
                              v
                 LangGraph workflow / shared state
                              |
          +-------------------+-------------------+
          |                   |                   |
          v                   v                   v
  Travel Request       Destination and       Travel Research
      Agent            request validation        Agent
                                                   |
                                                   v
                                      Visitor Access Enrichment
                                                   |
                                                   v
                                      Budget & Itinerary Planner
                                                   |
                                                   v
                                      Route / itinerary validation
                                                   |
                                                   v
                                           Travel plan result
```

The five specialised agent modules are:

| Agent | Main responsibility |
|---|---|
| Destination Intelligence Agent | Destination entity recognition and geographical resolution |
| Travel Request Agent | Interpret the request and extract trip requirements |
| Travel Research Agent | Discover and research places around verified destinations |
| Visitor Access Enrichment Agent | Add evidence-based access and infrastructure context |
| Budget & Itinerary Planner | Build a budget-aware, route-aware day-by-day plan |

The workflow coordinates these components. Agents do not need to call one another directly; structured results are passed through the shared workflow state.

The earlier `orchestration/traveller_workflow.py` module remains in the repository for compatibility and shared functionality. The LangGraph workflow is the main orchestration path.

### MCP integration

The project includes an MCP server and client. The server exposes selected existing capabilities rather than duplicating the agents' research logic.

The four currently exposed MCP tools are:

- `destination_search`
- `travel_research`
- `travel_research_multiple`
- `visitor_access_enrichment`

The MCP server uses stdio transport. Standard output is reserved for MCP protocol messages; diagnostic output is redirected to standard error. The LangGraph workflow can use the MCP client for supported research and enrichment operations.

### Geographical data and research

- PostgreSQL stores structured geographical data in the `geo` schema.
- The destination resolver uses country, populated-place and alias records.
- GeoNames is a source for geographical records.
- OpenStreetMap / Overpass supplies place and infrastructure data.
- Valhalla is used for route calculations.
- A Swiss public-transport data endpoint is used for supported timetable lookups.

Public services can rate-limit, return incomplete results or become unavailable. The research workflow uses bounded retries, fallback handling and explicit failure reporting where implemented.

## Regional planning scope

The capstone MVP intentionally limits regional or country-level planning to **no more than two verified research hubs / overnight bases**.

- Explicitly requested city destinations must be preserved.
- If a request contains more than two explicit city bases, the traveller should be asked to narrow the request rather than having destinations silently discarded.
- For a country or region request, candidate hubs are selected from verified geographical records. Population may be used as a provisional proxy; it is not a verified tourism-popularity ranking.
- The system must not invent regional-centroid coordinates.
- Advanced theme-weighted base scoring, full regional route optimisation and duration-based planning with three to six or more bases are deferred to a later product iteration.

## RAG travel knowledge base

A separate RAG pipeline is being developed to make curated destination-guide knowledge available for semantic retrieval.

### Current design

- **Initial source:** Wikivoyage text guides, with source attribution and licence metadata retained.
- **Chunking:** Section-aware text extraction and chunking.
- **Embedding model currently configured:** `sentence-transformers/all-MiniLM-L6-v2` (384 dimensions). This remains the baseline while alternative models are evaluated.
- **Vector storage:** PostgreSQL with the `pgvector` extension.
- **Schema:** `rag.documents` stores source-level information; `rag.chunks` stores text chunks, embeddings and destination metadata.
- **Retrieval:** A separate retrieval script is being developed to query relevant travel knowledge.

ChromaDB is not the selected vector database for the current Traveller.AI RAG design. It may remain in the Python environment until dependency cleanup is completed, but the current implementation uses PostgreSQL / pgvector.

**Important:** RAG ingestion and retrieval are not yet integrated into the main LangGraph travel-planning workflow. The knowledge base should not be described as an active source for itinerary generation until that integration has been implemented and tested.

Wikivoyage content requires appropriate attribution and compliance with its applicable licence terms. Preserve source URLs, revision information and licence metadata when ingesting content. Do not assume that every image or other media asset has the same licence as article text.

## Technology stack

| Area | Technology |
|---|---|
| Language | Python |
| User interface | Streamlit |
| Agent orchestration | LangGraph |
| LLM provider | Sarvam AI |
| Agent/tool interoperability | Model Context Protocol (MCP) |
| Structured database | PostgreSQL |
| Vector search | pgvector |
| Geographical data | GeoNames and project geographical tables |
| Place research | OpenStreetMap / Overpass |
| Routing | Valhalla |
| Embeddings | Sentence Transformers; MiniLM baseline |
| RAG source | Wikivoyage text guides |
| Data handling | Pandas |
| Environment configuration | python-dotenv |
| Version control | Git and GitHub |

The project also contains LangChain/Groq-related dependencies from earlier development. Their continued need should be confirmed against current imports before removing them.

## Repository layout

The following is a guide to the important project areas. Individual filenames may evolve as the project develops.

```text
Traveller.AI/
├── app.py
├── agents/
│   ├── destination_agent_v2.py
│   ├── travel_request_agent_v1.py
│   ├── travel_research_agent_v1.py
│   ├── visitor_access_enrichment_agent_v1.py
│   └── budget_itinerary_agent_v1.py
├── orchestration/
│   ├── traveller_workflow_langgraph.py
│   └── traveller_workflow.py
├── mcp_server/
│   ├── server.py
│   └── client.py
├── rag/
│   ├── setup_database.py
│   ├── wikivoyage_downloader.py
│   ├── audit_corpus.py
│   ├── ingest_wikivoyage.py
│   └── retrieve_travel_knowledge.py
├── tools/
├── evaluations/
├── integration_runner/
├── data/
├── assets/
├── requirements.txt
└── README.md
```

## Requirements

- Python 3.12 is the development version used for the current project.
- PostgreSQL with the project's geographical tables in the `geo` schema.
- The PostgreSQL `vector` extension for the RAG database.
- A Sarvam AI API key for LLM-powered request analysis and itinerary generation.
- Internet access for the external research, routing and transport services used by the application.
- A project `.env` file containing the required connection and API configuration.

## Setup

### 1. Clone the repository

```bash
git clone <repository-url>
cd Traveller.AI
```

### 2. Create and activate a virtual environment

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

macOS / Linux:

```bash
python -m venv .venv
source .venv/bin/activate
```

### 3. Install dependencies

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### 4. Configure environment variables

Create a `.env` file in the project root. Use your own valid credentials:

```dotenv
SARVAM_API_KEY=your_sarvam_api_key
SARVAM_MODEL=sarvam-105b
DATABASE_URL=postgresql://username:password@host:5432/database
```

Some optional integrations may use additional environment variables. Configure them only when you have the corresponding provider credentials and have enabled that integration.

Never commit `.env` or share its contents. Do not place API keys in source code.

### 5. Prepare the database

The database must already have the geographical tables required by the destination resolver, including the relevant country, place and alias tables.

The repository contains import helpers for geographical reference data. Run them only when setting up or refreshing the corresponding data:

```powershell
.\.venv\Scripts\python.exe tools/import_countries.py
.\.venv\Scripts\python.exe tools/import_admin1_regions.py
```

For RAG database setup, after confirming the RAG configuration:

```powershell
.\.venv\Scripts\python.exe rag/setup_database.py
```

This creates or verifies the isolated `rag` schema and its tables. It is separate from the existing `geo` schema.

## Run the application

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open the local URL displayed by Streamlit.

## MCP checks

The MCP protocol smoke test can be run with:

```powershell
.\.venv\Scripts\python.exe evaluations/test_mcp_protocol.py
```

This checks that the MCP server starts, exposes the expected tools and returns a structured validation response for an invalid tool input.

## Run regression tests

Run the offline and regression suite:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s evaluations -p "test_*.py" -v
```

Some separate live integration checks require network access, database access or provider credentials. Do not treat a live-provider test as an offline regression test.

A previously reported project baseline was **260 passing offline tests**. Re-run the suite on the current checkout before presenting that number as the current result.

## Implementation status

| Capability | Status |
|---|---|
| Streamlit application | Implemented |
| Destination intelligence and geographical lookup | Implemented |
| Travel request analysis | Implemented |
| Travel research | Implemented, subject to public-provider availability |
| Visitor-access enrichment | Implemented, based on available evidence |
| Budget and itinerary planning | Implemented |
| LangGraph orchestration | Implemented |
| MCP server and four tools | Implemented and protocol-tested |
| Offline regression evaluations | Implemented; rerun before reporting current pass count |
| Wikivoyage corpus download and audit | Implemented for the initial corpus |
| RAG database schema using pgvector | Created |
| RAG ingestion and retrieval scripts | Under development / validation |
| RAG connected to the main agent workflow | Not yet implemented |
| Live flight, hotel and booking-price comparison | Not implemented as a verified live integration |
| Persistent user accounts and long-term travel memory | Future product work |
| Advanced regional base optimisation | Deferred post-capstone |

## Reliability and product guardrails

- Do not invent destinations, coordinates, prices, availability or transport schedules.
- Do not silently replace a requested destination with another location.
- Do not treat the departure city as a destination.
- Distinguish live or source-backed information from estimates and planning allowances.
- A route duration is an estimate, not a live traffic prediction.
- Nearby roads, stations, parking or other infrastructure do not prove that an attraction is open or publicly accessible.
- Missing OpenStreetMap access tags mean access is unverified, not necessarily unavailable.
- Public data services may fail or return partial information; report these conditions rather than fabricate results.
- Keep API keys and database credentials outside source control.

## Roadmap

### Remaining MVP integration work

1. Complete RAG ingestion and validate retrieval quality.
2. Connect RAG retrieval to the appropriate workflow stage without destabilising the frozen agents.
3. Verify end-to-end LangGraph and MCP behaviour on the current checkout.
4. Complete Streamlit integration checks and a reliable capstone demonstration.
5. Preserve and rerun the offline regression baseline after changes.

### Post-capstone product direction

- Intelligent regional base planning with duration-, theme-, attraction- and geography-aware scoring.
- Broader travel themes and richer Travel Gems discovery.
- Better local cuisine and vegetarian / vegan travel knowledge.
- Currency conversion and more complete travel-cost information.
- Reliable flight, accommodation and booking-provider integrations.
- User accounts, saved trips and consent-based travel preferences.
- Broader multilingual support and a scalable production interface.

## Security and data handling

- Keep `.env` out of Git.
- Never commit API keys, database passwords or private credentials.
- Do not publish database dumps, private user travel information or provider secrets.
- Follow the licence and attribution requirements of every external knowledge source.
- Use a private repository while credentials and development data are being configured.

## Licence

No project licence has been specified yet. Add an appropriate licence before public distribution.
