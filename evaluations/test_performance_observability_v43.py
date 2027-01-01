import unittest

from observability.performance import (
    add_workflow_timing,
    performance_summary,
    record_node_timing,
)
from observability.performance import instrument_node


class PerformanceObservabilityV43Tests(unittest.TestCase):
    def test_node_timing_is_recorded_in_workflow_result(self):
        result = {}
        metrics = record_node_timing(result, "research_destinations", 1.23456789)
        self.assertEqual(metrics["nodes"][0]["node"], "research_destinations")
        self.assertEqual(metrics["nodes"][0]["duration_seconds"], 1.234568)

    def test_negative_duration_is_clamped_to_zero(self):
        result = {}
        record_node_timing(result, "initialise", -4)
        self.assertEqual(result["performance"]["nodes"][0]["duration_seconds"], 0.0)

    def test_workflow_timing_records_mode_and_total(self):
        result = {"status": "completed"}
        metrics = add_workflow_timing(result, "run", 12.34567)
        self.assertEqual(metrics["workflow_runs"][0]["mode"], "run")
        self.assertEqual(metrics["total_duration_seconds"], 12.34567)

    def test_node_and_workflow_timings_accumulate(self):
        result = {}
        record_node_timing(result, "initialise", 0.1)
        record_node_timing(result, "research_destinations", 2.0)
        add_workflow_timing(result, "complete", 2.2)
        summary = performance_summary(result)
        self.assertEqual(len(summary["nodes"]), 2)
        self.assertEqual(len(summary["workflow_runs"]), 1)

    def test_summary_handles_missing_or_invalid_performance(self):
        self.assertEqual(performance_summary(None)["nodes"], [])
        self.assertEqual(performance_summary({"performance": "bad"})["workflow_runs"], [])

    def test_instrumented_node_preserves_updates_and_records_duration(self):
        def sample_node(state):
            return {"result": {"status": "completed"}, "value": 42}

        wrapped = instrument_node("sample", sample_node)
        updates = wrapped({"result": {}})
        self.assertEqual(updates["value"], 42)
        self.assertEqual(updates["result"]["performance"]["nodes"][0]["node"], "sample")
        self.assertGreaterEqual(
            updates["result"]["performance"]["nodes"][0]["duration_seconds"], 0
        )

    def test_instrumented_node_adds_result_when_node_only_returns_other_state(self):
        def sample_node(state):
            return {"value": "kept"}

        updates = instrument_node("sample", sample_node)({"result": {"status": "running"}})
        self.assertEqual(updates["value"], "kept")
        self.assertEqual(updates["result"]["performance"]["nodes"][0]["node"], "sample")

    def test_non_dictionary_result_is_ignored_safely(self):
        self.assertEqual(record_node_timing(None, "sample", 1), {})
        self.assertEqual(add_workflow_timing(None, "run", 1), {})


if __name__ == "__main__":
    unittest.main()
