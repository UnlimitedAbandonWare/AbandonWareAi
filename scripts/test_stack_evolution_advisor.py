"""Focused tests for scripts/stack_evolution_advisor.py."""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPT = HERE / "stack_evolution_advisor.py"
SPEC = importlib.util.spec_from_file_location("stack_evolution_advisor", SCRIPT)
ADVISOR = importlib.util.module_from_spec(SPEC)
sys.modules.setdefault("stack_evolution_advisor", ADVISOR)
SPEC.loader.exec_module(ADVISOR)


class MatrixContractTest(unittest.TestCase):
    def test_matrix_loads_and_covers_core_eval_worker_and_ui_stream_roles(self):
        matrix = ADVISOR.load_matrix(ROOT)

        self.assertEqual("awx.stack-role-matrix.v1", matrix["schemaVersion"])
        roles = {(row["stack"], row["role"]) for row in matrix["roleMatrix"]}
        self.assertIn(("java-spring", "core"), roles)
        self.assertIn(("python", "eval/data/worker"), roles)
        self.assertIn(("nodejs", "ui/stream"), roles)
        self.assertEqual("java-spring", matrix["incumbent"]["stack"])
        self.assertEqual("scripts/stack_experiment_bench.py", matrix["promotionGate"]["benchmarkComparator"])
        self.assertIn("ipcLatencyMs", matrix["promotionGate"]["latencyIncludes"])
        self.assertIn("operationalComplexityPenaltyMs", matrix["promotionGate"]["latencyIncludes"])
        self.assertIn("incumbent", matrix["promotionGate"]["rollbackPath"])
        self.assertTrue(matrix["crossStackChecks"]["moduleReuse"]["requiredBeforeNewRuntime"])

    def test_missing_matrix_fails_soft_as_hold(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = ADVISOR.advise("anything", root=Path(tmp))

        self.assertEqual("HOLD", out["verdict"])
        self.assertEqual("matrix-unreadable", out["reason"])
        self.assertEqual("NOT_RUN", out["benchmarkGate"]["status"])


class RoleSelectionTest(unittest.TestCase):
    def test_python_eval_data_worker_is_selected_without_runtime_adoption(self):
        out = ADVISOR.advise(
            "python evaluation data worker benchmark for retrieval quality",
            stack_fit={"verdict": "FIT", "findings": []},
            execution_lanes=[{"id": "python-tooling", "language": "python"}],
            root=ROOT,
        )

        self.assertEqual("KEEP_INCUMBENT", out["verdict"])
        self.assertEqual("python", out["selectedRoles"][0]["stack"])
        self.assertEqual("eval/data/worker", out["selectedRoles"][0]["role"])
        self.assertFalse(out["benchmarkGate"]["required"])
        self.assertEqual("NOT_REQUIRED", out["benchmarkGate"]["status"])
        self.assertEqual("PASS", out["crossStackChecks"]["moduleReuse"]["status"])
        reuse_paths = [row["path"] for row in out["crossStackChecks"]["moduleReuse"]["reusableModules"]]
        self.assertIn("scripts/stack_experiment_bench.py", reuse_paths)

    def test_nextjs_ui_stream_is_selected_without_runtime_adoption(self):
        out = ADVISOR.advise(
            "Next.js frontend UI streaming SSE browser polish",
            stack_fit={"verdict": "FIT", "findings": []},
            execution_lanes=[{"id": "next-dev", "language": "node"}],
            root=ROOT,
        )

        self.assertEqual("KEEP_INCUMBENT", out["verdict"])
        self.assertEqual("nodejs", out["selectedRoles"][0]["stack"])
        self.assertEqual("ui/stream", out["selectedRoles"][0]["role"])
        self.assertEqual("PASS", out["crossStackChecks"]["ipcHop"]["status"])
        self.assertFalse(out["benchmarkGate"]["required"])

    def test_plain_maintenance_defaults_to_incumbent_preference(self):
        out = ADVISOR.advise("README typo only", stack_fit={"verdict": "FIT", "findings": []}, root=ROOT)

        self.assertEqual("KEEP_INCUMBENT", out["verdict"])
        self.assertEqual("java-spring", out["selectedRoles"][0]["stack"])
        self.assertTrue(out["keepIncumbentPreference"]["applied"])
        self.assertIn("tie", out["keepIncumbentPreference"]["policy"])


class AdoptionGateTest(unittest.TestCase):
    def test_cross_stack_adoption_requires_benchmark_ipc_measurement_and_rollback_path(self):
        stack_fit = {
            "verdict": "ADAPT",
            "findings": [{
                "kind": "text-request",
                "tech": "nestjs",
                "overridden": False,
                "evidence": {"source": "text", "line": 1},
            }],
        }
        out = ADVISOR.advise(
            "migrate the Spring backend to NestJS",
            stack_fit=stack_fit,
            execution_lanes=[],
            root=ROOT,
        )

        self.assertEqual("BENCHMARK_REQUIRED", out["verdict"])
        self.assertEqual(["nodejs"], out["candidateStacks"])
        self.assertTrue(out["benchmarkGate"]["required"])
        self.assertEqual("NOT_RUN", out["benchmarkGate"]["status"])
        self.assertEqual("scripts/stack_experiment_bench.py", out["benchmarkGate"]["comparator"])
        self.assertEqual("MEASURE", out["crossStackChecks"]["ipcHop"]["status"])
        self.assertEqual(1, out["crossStackChecks"]["ipcHop"]["addedHopCount"])
        self.assertIn("operational complexity", out["benchmarkGate"]["promotionRule"])
        self.assertIn("incumbent", out["benchmarkGate"]["rollbackPath"])
        self.assertEqual("WARN", out["crossStackChecks"]["opsComplexity"]["status"])

    def test_overridden_accepted_candidate_still_requires_benchmark_before_promotion(self):
        stack_fit = {
            "verdict": "OVERRIDE",
            "findings": [{"kind": "new-marker", "tech": "fastapi", "overridden": True}],
        }
        out = ADVISOR.advise("adopt FastAPI for the eval worker", stack_fit=stack_fit, root=ROOT)

        self.assertEqual("BENCHMARK_REQUIRED", out["verdict"])
        self.assertEqual(["python"], out["candidateStacks"])
        self.assertTrue(out["benchmarkGate"]["required"])

    def test_no_candidate_stack_in_change_request_holds_for_owner_review(self):
        out = ADVISOR.advise(
            "migrate the service to a completely new runtime",
            stack_fit={"verdict": "FIT", "findings": []},
            root=ROOT,
        )

        self.assertEqual("HOLD", out["verdict"])
        self.assertEqual("candidate-stack-unknown", out["reason"])
        self.assertTrue(out["benchmarkGate"]["required"])

    def test_unknown_adoption_finding_is_not_silently_treated_as_incumbent_fit(self):
        stack_fit = {
            "verdict": "ADAPT",
            "findings": [{"kind": "text-request", "tech": "framework-rewrite", "overridden": False}],
        }
        out = ADVISOR.advise("rewrite the service in a new framework", stack_fit=stack_fit, root=ROOT)

        self.assertEqual("HOLD", out["verdict"])
        self.assertEqual("candidate-stack-unknown", out["reason"])
        self.assertTrue(out["benchmarkGate"]["required"])

    def test_direct_conflict_decline_keeps_incumbent_without_benchmark(self):
        stack_fit = {
            "verdict": "DECLINE",
            "findings": [{"kind": "pinned-version", "tech": "langchain4j-upgrade", "overridden": False}],
        }
        out = ADVISOR.advise("upgrade dev.langchain4j", stack_fit=stack_fit, root=ROOT)

        self.assertEqual("KEEP_INCUMBENT", out["verdict"])
        self.assertEqual("stack-fit-declined", out["reason"])
        self.assertFalse(out["benchmarkGate"]["required"])


if __name__ == "__main__":
    unittest.main()
