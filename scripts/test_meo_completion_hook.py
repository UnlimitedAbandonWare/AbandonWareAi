#!/usr/bin/env python3
"""Focused tests for scripts/meo_completion_hook.py (no full suite, no live APIs).

(a) low-risk event -> SKIP with recorded reason, (b) high-risk/test-change
event -> VERIFY actually runs, (c) missing/insufficient input -> NOT_RUN /
INSUFFICIENT (never PASS), (d) hook result re-input or MEO_HOOK_DEPTH ->
recursion_blocked, (e) existing meo_orchestrator focused tests re-run in a
subprocess as the regression check.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "scripts" / "meo_completion_hook.py"

FIXTURE_PY = '''\
def keep_behavior(x):
    return x + 1

def new_name(y, z=0):
    return y + z
'''

FIXTURE_PY_BEFORE = '''\
def keep_behavior(x):
    return x + 1

def old_name(y, z=0):
    return y + z
'''

MOCK_JUDGE = {
    "schema": "awx.meo-judge.v1",
    "verdict": "PASS",
    "intent_score_pct": 85,
    "behavior_preservation_score_pct": 90,
    "rubric_id": "meo-refactor-v1",
    "rubric_version": "2026-11-11",
    "findings": [],
    "evidence_refs": ["ast", "tests"],
}


class HookCaseBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="meo-hook-"))
        (self.tmp / "mod.py").write_text(FIXTURE_PY, encoding="utf-8")
        before = self.tmp / "before"
        before.mkdir()
        (before / "mod.py").write_text(FIXTURE_PY_BEFORE, encoding="utf-8")
        self.state = self.tmp / "hook-state"
        self.cfg = self.tmp / "meo.yaml"
        self.cfg.write_text(
            "locks_dir: meo-locks\nmax_live_judge_calls: 1\ndefault_timeout_sec: 30\n",
            encoding="utf-8",
        )
        self.env = dict(os.environ)
        self.env.pop("MEO_HOOK_DEPTH", None)
        self.env.pop("MEO_COMPLETION_HOOK", None)

    def _run(self, extra, env_extra=None):
        argv = [sys.executable, "-B", str(HOOK), "--root", str(self.tmp),
                "--config", str(self.cfg), "--state-dir", str(self.state)] + extra
        env = dict(self.env)
        if env_extra:
            env.update(env_extra)
        return subprocess.run(argv, cwd=str(ROOT), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120, env=env)

    def _json(self, proc):
        self.assertTrue(proc.stdout.strip(), proc.stderr[-400:])
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def _write_report(self, name, payload):
        p = self.tmp / name
        p.write_text(json.dumps(payload) if isinstance(payload, dict) else payload, encoding="utf-8")
        return p


class LowRiskSkipTests(HookCaseBase):
    def test_low_risk_event_skips_with_reason(self):
        report = self._write_report("report.json", {
            "summary": "docs-only tweak", "changed_files": ["docs/readme.md"]})
        proc = self._run(["--report", str(report), "--agent", "devin", "--seed", "0"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        out = self._json(proc)
        self.assertEqual(out["action"], "SKIP")
        self.assertEqual(out["overall"], "SKIP")
        self.assertIsNone(out["verify"])
        kinds = [r["kind"] for r in out["decide"]["reasons"]]
        self.assertIn("low_risk_skip", kinds)
        # dedupe replay on second identical call
        second = self._json(self._run(["--report", str(report), "--agent", "devin", "--seed", "0"]))
        self.assertTrue(second["dedupe_replay"])


class HighRiskVerifyTests(HookCaseBase):
    def test_test_change_cannot_skip_and_verifies(self):
        passing = self.tmp / "test_ok.py"
        passing.write_text(
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_ok(self):\n"
            "        self.assertEqual(1, 1)\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n",
            encoding="utf-8",
        )
        spec = self._write_report("spec.json", {
            "rubric_id": "meo-refactor-v1",
            "rubric_version": "2026-11-11",
            "changed_files": ["mod.py"],
            "test_command": [sys.executable, str(passing)],
            "require_judge": True,
            "ast_expectations": [{
                "path": "mod.py",
                "must_have_function": ["keep_behavior", "new_name"],
                "must_not_have_function": ["old_name"],
                "renamed_functions": {"old_name": "new_name"},
            }],
            "mock_judge": MOCK_JUDGE,
        })
        report = self._write_report("report.json", {
            "summary": "rename + test tweak",
            "changed_files": ["mod.py", "scripts/test_foo.py"],
        })
        proc = self._run(["--report", str(report), "--spec", str(spec),
                          "--agent", "codex", "--mode", "mock", "--effort", "high"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        out = self._json(proc)
        self.assertEqual(out["action"], "VERIFY")
        self.assertTrue(out["decide"]["required"])
        self.assertIsNotNone(out["verify"])
        self.assertEqual(out["overall"], "PASS")
        self.assertEqual(out["verify"]["tests"], "PASS")
        self.assertEqual(out["verify"]["ast"], "PASS")
        self.assertEqual(out["verify"]["judge"], "PASS")
        self.assertFalse(out["recursion_blocked"])


class InsufficientInputTests(HookCaseBase):
    def test_no_input_is_not_run(self):
        proc = self._run([])
        self.assertEqual(proc.returncode, 0)
        out = self._json(proc)
        self.assertEqual(out["action"], "NOT_RUN")
        self.assertNotEqual(out["overall"], "PASS")

    def test_summary_only_event_is_insufficient(self):
        report = self._write_report("report.json", {"summary": "claims done, lists nothing"})
        out = self._json(self._run(["--report", str(report)]))
        self.assertEqual(out["action"], "INSUFFICIENT")
        self.assertNotEqual(out["overall"], "PASS")

    def test_missing_report_is_not_pass(self):
        out = self._json(self._run(["--report", str(self.tmp / "nope.json")]))
        self.assertIn(out["action"], {"NOT_RUN", "INSUFFICIENT"})
        self.assertNotEqual(out["overall"], "PASS")


class RecursionBlockTests(HookCaseBase):
    def test_hook_result_reinput_is_blocked(self):
        report = self._write_report("report.json", {
            "summary": "docs-only", "changed_files": ["docs/readme.md"]})
        first = self._json(self._run(["--report", str(report), "--seed", "0"]))
        receipt = self.state / first["event"]["id"] / "result.json"
        self.assertTrue(receipt.is_file())
        out = self._json(self._run(["--report", str(receipt)]))
        self.assertTrue(out["recursion_blocked"])
        self.assertNotEqual(out["overall"], "PASS")

    def test_hook_depth_env_blocks(self):
        out = self._json(self._run(["--report", str(self.tmp / "x.json")],
                                   env_extra={"MEO_HOOK_DEPTH": "1"}))
        self.assertTrue(out["recursion_blocked"])
        self.assertEqual(out["action"], "BLOCKED")

    def test_meo_state_path_input_is_blocked(self):
        fake = self.tmp / "var" / "meo-orchestrator" / "jobs" / "x" / "result.json"
        fake.parent.mkdir(parents=True)
        fake.write_text("{}", encoding="utf-8")
        out = self._json(self._run(["--report", str(fake)]))
        self.assertTrue(out["recursion_blocked"])


class OrchestratorRegressionTests(HookCaseBase):
    def test_existing_meo_orchestrator_tests_still_pass(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "test_meo_orchestrator.py")],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=600,
        )
        self.assertEqual(proc.returncode, 0, (proc.stdout + proc.stderr)[-2000:])
        m = None
        for ln in proc.stdout.splitlines():
            if ln.startswith("testCount="):
                m = ln
        self.assertIsNotNone(m, proc.stdout[-500:])
        self.assertIn("failed=0", m)  # summary line printed by test_meo_orchestrator.py


if __name__ == "__main__":
    loader = unittest.defaultTestLoader
    suite = loader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"testCount={result.testsRun} failures={len(result.failures) + len(result.errors)}")
    sys.exit(0 if result.wasSuccessful() else 1)
