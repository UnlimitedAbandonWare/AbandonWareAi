"""Focused tests for scripts/stack_experiment_bench.py."""
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "stack_experiment_bench.py"
SPEC = importlib.util.spec_from_file_location("stack_experiment_bench", SCRIPT)
BENCH = importlib.util.module_from_spec(SPEC)
sys.modules.setdefault("stack_experiment_bench", BENCH)
SPEC.loader.exec_module(BENCH)


def row(stack, workload, latency=100.0, accuracy=0.9, citation=0.9, complexity=1.0, **extra):
    data = {
        "experimentId": f"{stack}-{workload}",
        "workloadId": workload,
        "stack": stack,
        "latencyMs": latency,
        "accuracy": accuracy,
        "citationParity": citation,
        "operationalComplexity": complexity,
    }
    data.update(extra)
    return data


class VerdictTest(unittest.TestCase):
    def test_promote_adds_ipc_http_and_complexity_penalty_across_stacks(self):
        stacks = ["java-spring", "python", "nodejs"]
        baseline = [row(stack, f"workload-{index}") for index, stack in enumerate(stacks)]
        candidate = [
            row(
                stack,
                f"workload-{index}",
                latency=70.0,
                complexity=2.0,
                ipcLatencyMs=4.0,
                httpHopLatencyMs=6.0,
            )
            for index, stack in enumerate(stacks)
        ]

        report = BENCH.compare_experiments(baseline, candidate)

        self.assertEqual(BENCH.PROMOTE, report["verdict"])
        self.assertEqual(3, report["pairCount"])
        self.assertEqual(["java-spring", "python", "nodejs"], report["stacks"])
        self.assertEqual(300.0, report["totals"]["baseline"]["adjustedLatencyMs"])
        self.assertEqual(210.0, report["totals"]["candidate"]["executionLatencyMs"])
        self.assertEqual(12.0, report["totals"]["candidate"]["ipcLatencyMs"])
        self.assertEqual(18.0, report["totals"]["candidate"]["httpHopLatencyMs"])
        self.assertEqual(30.0, report["totals"]["candidate"]["operationalComplexityPenaltyMs"])
        self.assertEqual(270.0, report["totals"]["candidate"]["adjustedLatencyMs"])
        self.assertEqual(-30.0, report["deltas"]["latencyMs"])
        self.assertEqual(30.0, report["deltas"]["latencyImprovementMs"])
        self.assertEqual(10.0, report["deltas"]["latencyImprovementPct"])
        self.assertEqual(0.0, report["deltas"]["accuracy"])
        self.assertEqual(0.0, report["deltas"]["citationParity"])
        self.assertTrue(report["acceptanceCriteria"]["crossProcessIpcHttpHopLatencyIncludedInCandidateTotals"])
        self.assertTrue(report["acceptanceCriteria"]["operationalComplexityPenaltyAppliedToCandidateTotals"])
        self.assertTrue(report["acceptanceCriteria"]["accuracyZeroRegressionVerified"])
        self.assertTrue(report["acceptanceCriteria"]["citationParityZeroRegressionVerified"])
        first = report["pairs"][0]
        self.assertEqual(90.0, first["candidate"]["adjustedLatencyMs"])
        self.assertIn("latencyMs", first["improvements"])

    def test_ipc_http_hops_are_included_in_candidate_total(self):
        baseline = [row("python", "hop-check", latency=100.0)]
        candidate = [row("python", "hop-check", latency=80.0, ipcLatencyMs=15.0, httpHopLatencyMs=10.0)]

        report = BENCH.compare_experiments(baseline, candidate)

        self.assertEqual(BENCH.ROLLBACK, report["verdict"])
        self.assertEqual(["regression:latencyMs"], report["reasonCodes"])
        pair = report["pairs"][0]
        self.assertEqual(105.0, pair["candidate"]["adjustedLatencyMs"])
        self.assertEqual(5.0, pair["deltas"]["latencyMs"])

    def test_operational_complexity_penalty_can_force_rollback(self):
        baseline = [row("java-spring", "ops", latency=100.0, complexity=1.0)]
        candidate = [row("java-spring", "ops", latency=70.0, complexity=5.0)]

        report = BENCH.compare_experiments(baseline, candidate, complexity_unit_penalty_ms=10.0)

        self.assertEqual(BENCH.ROLLBACK, report["verdict"])
        pair = report["pairs"][0]
        self.assertEqual(40.0, pair["candidate"]["operationalComplexityPenaltyMs"])
        self.assertEqual(110.0, pair["candidate"]["adjustedLatencyMs"])
        self.assertIn("latencyMs", pair["regressions"])

    def test_explicit_complexity_penalty_overrides_unit_formula(self):
        baseline = [row("nodejs", "ops-explicit", latency=100.0, complexity=1.0)]
        candidate = [
            row(
                "nodejs",
                "ops-explicit",
                latency=70.0,
                complexity=5.0,
                operationalComplexityPenaltyMs=5.0,
            )
        ]

        report = BENCH.compare_experiments(baseline, candidate, complexity_unit_penalty_ms=10.0)

        self.assertEqual(BENCH.PROMOTE, report["verdict"])
        self.assertEqual(5.0, report["pairs"][0]["candidate"]["operationalComplexityPenaltyMs"])
        self.assertEqual(75.0, report["pairs"][0]["candidate"]["adjustedLatencyMs"])

    def test_accuracy_regression_rolls_back_even_when_faster(self):
        baseline = [row("python", "quality", latency=100.0, accuracy=0.9)]
        candidate = [row("python", "quality", latency=40.0, accuracy=0.899)]

        report = BENCH.compare_experiments(baseline, candidate)

        self.assertEqual(BENCH.ROLLBACK, report["verdict"])
        self.assertIn("regression:accuracy", report["reasonCodes"])
        self.assertEqual(["accuracy"], report["pairs"][0]["regressions"])

    def test_citation_parity_regression_rolls_back_even_when_faster(self):
        baseline = [row("nodejs", "citation", latency=100.0, citation=0.95)]
        candidate = [row("nodejs", "citation", latency=40.0, citation=0.949)]

        report = BENCH.compare_experiments(baseline, candidate)

        self.assertEqual(BENCH.ROLLBACK, report["verdict"])
        self.assertIn("regression:citationParity", report["reasonCodes"])
        self.assertEqual(["citationParity"], report["pairs"][0]["regressions"])

    def test_equal_candidate_holds_without_clear_improvement(self):
        baseline = [row("java-spring", "tie")]
        candidate = [row("java-spring", "tie")]

        report = BENCH.compare_experiments(baseline, candidate)

        self.assertEqual(BENCH.HOLD, report["verdict"])
        self.assertEqual(["no-clear-improvement"], report["reasonCodes"])

    def test_missing_required_quality_evidence_holds(self):
        baseline = [row("python", "missing")]
        incomplete = row("python", "missing", latency=40.0)
        del incomplete["citationParity"]

        report = BENCH.compare_experiments(baseline, [incomplete])

        self.assertEqual(BENCH.HOLD, report["verdict"])
        self.assertIn("incomplete-required-evidence", report["reasonCodes"])
        self.assertIn("candidate-citationParity", report["pairs"][0]["missing"])
        self.assertEqual(0, report["pairedOutcomes"]["improvementPairs"])
        self.assertEqual(1, report["pairedOutcomes"]["incompletePairs"])
        self.assertEqual(0, report["pairedOutcomes"]["tiePairs"])
        self.assertFalse(report["acceptanceCriteria"]["citationParityZeroRegressionVerified"])
        self.assertTrue(report["acceptanceCriteria"]["accuracyZeroRegressionVerified"])

    def test_unmatched_rows_hold_and_are_reported(self):
        report = BENCH.compare_experiments(
            [row("python", "baseline-only")],
            [row("python", "candidate-only")],
        )

        self.assertEqual(BENCH.HOLD, report["verdict"])
        self.assertEqual(0, report["pairCount"])
        self.assertIn("no-matched-pairs", report["reasonCodes"])
        self.assertTrue(any(item.startswith("unmatched-baseline:baseline-only") for item in report["matchIssues"]))
        self.assertTrue(any(item.startswith("unmatched-candidate:candidate-only") for item in report["matchIssues"]))

    def test_unique_cross_stack_rows_pair_explicitly(self):
        baseline = [row("java-spring", "cross", latency=100.0)]
        candidate = [row("python", "cross", latency=70.0)]

        report = BENCH.compare_experiments(baseline, candidate)

        self.assertEqual(BENCH.PROMOTE, report["verdict"])
        self.assertEqual("cross-stack", report["pairs"][0]["matchType"])
        self.assertFalse(report["pairs"][0]["stackMatch"])
        self.assertEqual(["java-spring", "python"], report["stacks"])

    def test_input_order_does_not_change_report(self):
        baseline = [
            row("nodejs", "z-last", latency=110.0),
            row("java-spring", "a-first", latency=100.0),
            row("python", "m-middle", latency=105.0),
        ]
        candidate = [
            row("python", "m-middle", latency=75.0),
            row("nodejs", "z-last", latency=80.0),
            row("java-spring", "a-first", latency=70.0),
        ]

        first = BENCH.compare_experiments(baseline, candidate)
        second = BENCH.compare_experiments(list(reversed(baseline)), list(reversed(candidate)))

        self.assertEqual(first, second)
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))

    def test_percent_quality_inputs_are_normalized(self):
        baseline = [row("python", "percent", accuracy=90.0, citation=95.0, latency=100.0)]
        candidate = [row("python", "percent", accuracy=91.0, citation=95.0, latency=100.0)]

        report = BENCH.compare_experiments(baseline, candidate)

        self.assertEqual(BENCH.PROMOTE, report["verdict"])
        self.assertEqual(0.9, report["totals"]["baseline"]["accuracyMean"])
        self.assertEqual(0.95, report["totals"]["baseline"]["citationParityMean"])
        self.assertEqual(1.0, report["deltas"]["accuracyPp"])


class InputAndCliTest(unittest.TestCase):
    def test_nested_metrics_and_stack_aliases(self):
        baseline = [{
            "id": "base",
            "caseId": "nested",
            "runtime": "Spring Boot",
            "metrics": {"latencyMs": 100.0, "accuracyPct": 90.0, "citationParityPct": 90.0},
        }]
        candidate = [{
            "id": "cand",
            "caseId": "nested",
            "runtime": "java",
            "metrics": {"latencyMs": 80.0, "accuracyPct": 90.0, "citationParityPct": 90.0},
        }]

        report = BENCH.compare_experiments(baseline, candidate)

        self.assertEqual(BENCH.PROMOTE, report["verdict"])
        self.assertEqual("java-spring", report["pairs"][0]["baselineStack"])
        self.assertEqual("java-spring", report["pairs"][0]["candidateStack"])

    def test_cli_combined_input_writes_deterministic_json(self):
        payload = {
            "baseline": [row("python", "cli", latency=100.0)],
            "candidate": [row("python", "cli", latency=80.0)],
        }
        with tempfile.TemporaryDirectory() as tmp:
            combined = Path(tmp) / "combined.json"
            out = Path(tmp) / "report.json"
            combined.write_text(json.dumps(payload), encoding="utf-8")
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                exit_code = BENCH.main(["--input", str(combined), "--out", str(out)])

            self.assertEqual(0, exit_code)
            written = json.loads(out.read_text(encoding="utf-8"))
            printed = json.loads(stdout.getvalue())
            self.assertEqual(written, printed)
            self.assertEqual(BENCH.PROMOTE, written["verdict"])
            self.assertEqual(20.0, written["deltas"]["latencyImprovementMs"])

    def test_cli_invalid_input_returns_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("not-json", encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                exit_code = BENCH.main([str(bad), str(bad)])

            self.assertEqual(2, exit_code)
            self.assertIn("invalid JSON", stderr.getvalue())

    def test_unsupported_stack_is_input_error(self):
        with self.assertRaises(BENCH.BenchInputError):
            BENCH.compare_experiments(
                [row("cobra", "x")],
                [row("cobra", "x")],
            )


if __name__ == "__main__":
    unittest.main()
