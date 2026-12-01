"""Stack-fit wiring tests for scripts/agent_work_pipeline.py."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPT = HERE / "agent_work_pipeline.py"
SPEC = importlib.util.spec_from_file_location("agent_work_pipeline_under_test", SCRIPT)
PIPELINE = importlib.util.module_from_spec(SPEC)
sys.modules.setdefault("agent_work_pipeline_under_test", PIPELINE)
SPEC.loader.exec_module(PIPELINE)


def run_cli(*args):
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        cwd=str(ROOT),
    )
    out = proc.stdout.strip()
    return proc.returncode, json.loads(out) if out else {"stderr": proc.stderr}


class BuildPlanStackWiringTest(unittest.TestCase):
    def test_build_plan_preserves_orchestrator_stack_fields_and_adds_advisory(self):
        out = PIPELINE.build_plan("README typo only")

        for key in ("stackFit", "executionScopeStatus", "executionLanes", "adoptionChecks", "stackAdvisory"):
            self.assertIn(key, out)
        self.assertIsInstance(out["executionLanes"], list)
        self.assertIn("rollback", out["adoptionChecks"])
        self.assertEqual("awx.stack-evolution-advisory.v1", out["stackAdvisory"]["schemaVersion"])
        self.assertIn(out["stackAdvisory"]["verdict"], {"KEEP_INCUMBENT", "BENCHMARK_REQUIRED", "HOLD"})
        self.assertIn("benchmarkGate", out["stackAdvisory"])
        self.assertIn("crossStackChecks", out["stackAdvisory"])
        self.assertIn("phases", out)
        self.assertIn("humanSummary", out)
        self.assertIn("doneGuard", out)

    def test_fake_orchestrator_lanes_stack_fit_and_adoption_checks_are_not_dropped(self):
        fake_doc = {
            "matchedPlaybooks": [],
            "forbidden": [],
            "phases": [{"id": "preflight", "skill": None, "tools": [], "write": [], "skip": []}],
            "stackFit": {"verdict": "FIT", "findings": []},
            "executionScopeStatus": "declared",
            "executionLanes": [{
                "id": "python-tooling",
                "language": "python",
                "reload": "none",
                "owner": "scripts/",
                "verify": "focused unittest",
            }],
            "adoptionChecks": {
                "reuse": "reuse-first",
                "comparison": "compare-with-ipc",
                "rollback": "keep-incumbent",
            },
        }
        with mock.patch.object(PIPELINE.orch, "plan", return_value=fake_doc):
            out = PIPELINE.build_plan("python evaluation worker")

        self.assertEqual(fake_doc["stackFit"], out["stackFit"])
        self.assertEqual(fake_doc["executionLanes"], out["executionLanes"])
        self.assertEqual(fake_doc["adoptionChecks"], out["adoptionChecks"])
        self.assertEqual("declared", out["executionScopeStatus"])
        lane_fit = out["stackAdvisory"]["executionLaneFit"]
        self.assertEqual("python-tooling", lane_fit[0]["laneId"])
        self.assertEqual("python", lane_fit[0]["stack"])


class UpdateStackWiringTest(unittest.TestCase):
    def test_update_preserves_stack_fields_from_saved_plan(self):
        with tempfile.TemporaryDirectory() as td:
            plan_path = Path(td) / "plan.json"
            code, plan = run_cli("plan", "--brief", "README typo only", "--out", str(plan_path))
            self.assertEqual(0, code, plan)

            code, out = run_cli("update", "--plan", str(plan_path))

        self.assertEqual(0, code, out)
        for key in ("stackFit", "executionScopeStatus", "executionLanes", "adoptionChecks", "stackAdvisory"):
            self.assertIn(key, out)
            self.assertEqual(plan[key], out[key])
        self.assertIn("remaining", out)
        self.assertIn("completionStages", out)

    def test_update_without_stack_fields_keeps_legacy_minimal_plan_contract(self):
        with tempfile.TemporaryDirectory() as td:
            plan_path = Path(td) / "plan.json"
            plan_path.write_text(json.dumps({"phases": [{"id": "A", "budgetTurns": 2}]}), encoding="utf-8")

            code, out = run_cli("update", "--plan", str(plan_path), "--done", "A")

        self.assertEqual(0, code, out)
        self.assertTrue(out["complete"])
        self.assertNotIn("stackAdvisory", out)


if __name__ == "__main__":
    unittest.main()
