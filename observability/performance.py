"""Low-overhead performance metrics for Traveller.AI workflow execution."""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("traveller_ai.performance")


def _performance(result: dict[str, Any]) -> dict[str, Any]:
    metrics = result.get("performance")
    if not isinstance(metrics, dict):
        metrics = {"nodes": [], "workflow_runs": []}
        result["performance"] = metrics
    if not isinstance(metrics.get("nodes"), list):
        metrics["nodes"] = []
    if not isinstance(metrics.get("workflow_runs"), list):
        metrics["workflow_runs"] = []
    return metrics


def record_node_timing(
    result: dict[str, Any],
    node_name: str,
    duration_seconds: float,
) -> dict[str, Any]:
    """Append a bounded, numeric timing record for one graph node."""
    if not isinstance(result, dict):
        return {}
    duration = max(0.0, float(duration_seconds))
    metrics = _performance(result)
    metrics["nodes"].append({
        "node": str(node_name),
        "duration_seconds": round(duration, 6),
    })
    return metrics


def add_workflow_timing(
    result: dict[str, Any],
    mode: str,
    duration_seconds: float,
) -> dict[str, Any]:
    """Record total time for one public workflow entry point."""
    if not isinstance(result, dict):
        return {}
    duration = max(0.0, float(duration_seconds))
    metrics = _performance(result)
    metrics["workflow_runs"].append({
        "mode": str(mode),
        "duration_seconds": round(duration, 6),
    })
    metrics["total_duration_seconds"] = round(duration, 6)
    logger.info(
        "Workflow completed mode=%s duration_seconds=%.3f status=%s",
        mode,
        duration,
        result.get("status", "unknown"),
    )
    return metrics


def performance_summary(result: Any) -> dict[str, Any]:
    """Return a safe display summary from a workflow result."""
    if not isinstance(result, dict):
        return {"nodes": [], "workflow_runs": [], "total_duration_seconds": None}
    metrics = result.get("performance")
    if not isinstance(metrics, dict):
        return {"nodes": [], "workflow_runs": [], "total_duration_seconds": None}
    nodes = metrics.get("nodes") if isinstance(metrics.get("nodes"), list) else []
    runs = metrics.get("workflow_runs") if isinstance(metrics.get("workflow_runs"), list) else []
    clean_nodes = [
        item for item in nodes
        if isinstance(item, dict)
        and isinstance(item.get("duration_seconds"), (int, float))
    ]
    clean_runs = [
        item for item in runs
        if isinstance(item, dict)
        and isinstance(item.get("duration_seconds"), (int, float))
    ]
    return {
        "nodes": clean_nodes,
        "workflow_runs": clean_runs,
        "total_duration_seconds": metrics.get("total_duration_seconds"),
    }


def instrument_node(node_name: str, function, clock=None):
    """Wrap a graph node with monotonic timing while preserving its return contract."""
    import time

    timer = clock or time.perf_counter

    def wrapped(state):
        started = timer()
        updates = function(state)
        duration_seconds = max(0.0, timer() - started)
        if not isinstance(updates, dict):
            return updates
        current_result = updates.get("result")
        if not isinstance(current_result, dict):
            current_result = dict(state.get("result") or {})
            updates = dict(updates)
            updates["result"] = current_result
        record_node_timing(current_result, node_name, duration_seconds)
        logger.info(
            "Workflow node completed node=%s duration_seconds=%.3f status=%s",
            node_name,
            duration_seconds,
            current_result.get("status", "running"),
        )
        return updates

    wrapped.__name__ = getattr(function, "__name__", node_name)
    return wrapped
