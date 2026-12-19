TRAVELLER.AI MVP - TWO-BASE REGIONAL PLANNING OVERLAY

This overlay contains complete replacement files and one updated regression test.

Copy the folders/files into the ROOT of your existing project:

1. tools/research_destination_builder.py
2. orchestration/traveller_workflow_langgraph.py
3. evaluations/test_region_and_flexible_dates.py
4. README.md

Allow Windows to overwrite the three existing Python/README files when prompted.
Do not replace any agent files, app.py, .env, requirements.txt, or database data.

What changes:
- Country-only and region-only requests expand to at most two verified hubs.
- GeoNames returns hubs ordered by population; this is a provisional proxy for
  established hubs, not a tourism-popularity score.
- Explicit city selections remain unchanged.
- More than two explicitly selected city bases trigger clarification rather
  than silently dropping requested cities.
- The LangGraph clarification message no longer tells country/region users
  that they must manually specify a city when no hubs are found.

Before applying, keep your current Git checkpoint or make a backup.

Run focused regression:
.\.venv\Scripts\python.exe -m unittest evaluations.test_region_and_flexible_dates -v

Then run workflow regression:
.\.venv\Scripts\python.exe -m unittest evaluations.test_traveller_workflow_langgraph_offline evaluations.test_traveller_workflow_offline -v

Then run the full offline regression suite:
.\.venv\Scripts\python.exe -m unittest discover -s evaluations -p "test_*.py" -v

Do not run live provider tests until offline regression passes.
