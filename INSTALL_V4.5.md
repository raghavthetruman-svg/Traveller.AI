# Traveller.AI V4.5 — Destination-isolated MCP research

## Purpose

The LangGraph workflow previously submitted all verified destinations to one `travel_research_multiple` MCP call. A timeout could therefore discard the entire batch. V4.5 calls the existing MCP aggregator once per destination, sequentially, and safely combines the returned records. One destination's timeout no longer cancels completed research for another destination.

## Files to replace/add

Replace:
- `orchestration/traveller_workflow_langgraph.py`

Add:
- `orchestration/mcp_research_batch.py`
- `evaluations/test_mcp_research_batch_v45.py`

The replacement workflow is based on the uploaded 1 January 2027 16:41 version. It retains the existing retry stage and uses the same MCP tool and canonical research agent for each individual destination. No research-agent discovery, routing, access, iconic-candidate, or itinerary-eligibility rules are changed.

## Installation

1. Close the running Streamlit application.
2. Back up `orchestration/traveller_workflow_langgraph.py`.
3. Extract the ZIP into the project root, allowing the listed files to merge/replace.
4. Confirm the new files are at the exact paths above.
5. Activate the project's existing virtual environment.

## Validation

Run:

```powershell
python -m py_compile orchestration\traveller_workflow_langgraph.py orchestration\mcp_research_batch.py evaluations\test_mcp_research_batch_v45.py
python -m unittest evaluations.test_mcp_research_batch_v45 -v
python -m unittest discover -s evaluations -p "test_*.py" -v
```

Expected focused result: 4 tests pass. The latest verified full-suite run completed with 401 tests passing. Re-run the full suite after installation and confirm that all tests pass; the total may change as tests are added.

Then run:

```powershell
python -m streamlit run app.py
```

Test a request containing at least two research destinations. The progress messages should identify each destination separately. If one destination fails, the other destination's research should remain available, and the workflow should report the failed destination rather than losing the entire batch.

## Important behaviour

- Calls remain sequential intentionally; this avoids introducing concurrency against shared provider/cache state.
- Each destination still uses `travel_research_multiple` with a one-item destination list. This preserves the canonical research aggregator and country-wide iconic discovery.
- The existing workflow retry helper remains in place and retries only failed destinations using the same isolated adapter.
- A destination can still fail if its providers are unavailable or its individual MCP call times out. V4.5 prevents that failure from discarding other destinations; it does not guarantee provider availability.
- Timeout defaults are not increased.
