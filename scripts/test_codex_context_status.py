import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "codex_context_status.py"
sys.path.insert(0, str(ROOT))  # repo root: win32/scripts namespace shadowing 방지


def run(*args):
    proc = subprocess.run([sys.executable, "-B", str(SCRIPT), *args],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=60)
    out = proc.stdout.strip()
    return proc.returncode, json.loads(out) if out else {}


def _session(dirpath: Path, lines: int, size: int = 200) -> Path:
    path = dirpath / "rollout-test.jsonl"
    with path.open("w", encoding="utf-8") as fh:
        for i in range(lines):
            fh.write(json.dumps({"type": "response_item",
                                 "payload": {"type": "message",
                                             "pad": "x" * size}}) + "\n")
    return path


def _token_count_line(last: int, total: int, window: int = 475000) -> str:
    return json.dumps({
        "type": "event_msg",
        "payload": {"type": "token_count",
                    "info": {"last_token_usage": {"total_tokens": last},
                             "total_token_usage": {"total_tokens": total},
                             "model_context_window": window}}})


def _compaction_session(dirpath: Path, *, compactions: int = 1,
                        pre_lines: int = 30, post_lines: int = 5,
                        size: int = 800, last_tokens=None,
                        total_tokens=None,
                        token_count_after_last: bool = True) -> Path:
    """Rollout with `compacted` records; optional token_count usage events.

    Each `compacted` record rebuilds the model's live window. With
    token_count_after_last=False the only usage event lands before the LAST
    compaction, exercising the stale-usage fallback path.
    """
    path = dirpath / "rollout-compact.jsonl"
    item = lambda pad: json.dumps({"type": "response_item",
                                   "payload": {"type": "message",
                                               "pad": pad}}) + "\n"
    with path.open("w", encoding="utf-8") as fh:
        for _ in range(pre_lines):
            fh.write(item("x" * size))
        for c in range(compactions):
            if (last_tokens is not None and c == compactions - 1
                    and not token_count_after_last):
                fh.write(_token_count_line(last_tokens, total_tokens) + "\n")
            fh.write(json.dumps({"type": "compacted",
                                 "payload": {"message": "summary",
                                             "pad": "y" * size}}) + "\n")
        for _ in range(post_lines):
            fh.write(item("z" * size))
        if last_tokens is not None and token_count_after_last:
            fh.write(_token_count_line(last_tokens, total_tokens) + "\n")
    return path


class CodexContextStatusTest(unittest.TestCase):
    def test_status_session_under_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _session(Path(tmp), lines=10)
            code, out = run("status", "--session", str(session),
                            "--budget-tokens", "100000", "--detailed")
            self.assertEqual(code, 0, out)
            self.assertEqual(out["estimatedTokens"],
                             out["chars"] // 4)
            self.assertEqual(out["recommendedAction"], "ok")
            self.assertEqual(out["eventTypes"]["response_item"], 10)
            self.assertEqual(len(out["largestEventsChars"]), 10)

    def test_status_over_budget_exit4(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _session(Path(tmp), lines=50)
            code, out = run("status", "--session", str(session),
                            "--budget-tokens", "10")
            self.assertEqual(code, 4, out)
            self.assertTrue(out["overBudget"])
            self.assertEqual(out["recommendedAction"], "stop")

    def test_status_compress_band(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _session(Path(tmp), lines=20)
            chars = session.stat().st_size
            budget = int(chars / 4 / 0.9)  # ~90% used
            code, out = run("status", "--session", str(session),
                            "--budget-tokens", str(budget))
            self.assertEqual(code, 0)
            self.assertEqual(out["recommendedAction"], "compress")

    def test_status_session_state_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _session(Path(tmp), lines=5)
            code, out = run("status", "--session", str(session))
            self.assertEqual(code, 0, out)
            self.assertEqual(out["sessionState"], "live")
            self.assertLessEqual(out["sessionAgeSec"], 60)

    def test_status_session_state_completed_and_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _session(Path(tmp), lines=5)
            now = time.time()
            os.utime(session, (now - 3600, now - 3600))
            code, out = run("status", "--session", str(session))
            self.assertEqual(code, 0, out)
            self.assertEqual(out["sessionState"], "completed")
            os.utime(session, (now - 90000, now - 90000))
            code, out = run("status", "--session", str(session))
            self.assertEqual(code, 0, out)
            self.assertEqual(out["sessionState"], "stale")

    def test_status_concise_key_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _session(Path(tmp), lines=5)
            code, out = run("status", "--session", str(session),
                            "--concise")
            self.assertEqual(code, 0, out)
            self.assertIn("sessionState", out)
            self.assertIn("recommendedAction", out)
            self.assertNotIn("eventTypes", out)
            self.assertNotIn("warnThresholdPct", out)

    def test_status_input_state_null(self):
        with tempfile.TemporaryDirectory() as tmp:
            metrics = Path(tmp) / "m.json"
            metrics.write_text(json.dumps({"chars": 400, "events": 2}))
            code, out = run("status", "--input", str(metrics))
            self.assertEqual(code, 0, out)
            self.assertIsNone(out["sessionState"])
            self.assertIsNone(out["sessionAgeSec"])

    def test_status_input_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            metrics = Path(tmp) / "m.json"
            metrics.write_text(json.dumps({"chars": 4000, "events": 9}))
            code, out = run("status", "--input", str(metrics),
                            "--budget-tokens", "2000")
            self.assertEqual(code, 0)
            self.assertEqual(out["estimatedTokens"], 1000)
            self.assertEqual(out["budgetUsedPct"], 50.0)

    def test_estimate_thresholds_do_not_use_rounded_display_percentage(self):
        """A rounded display must not compress or stop below the exact threshold."""
        with tempfile.TemporaryDirectory() as tmp:
            metrics = Path(tmp) / "boundary.json"
            for tokens, action, expected_code in (
                    (79999, "ok", 0), (80000, "compress", 0),
                    (90000, "compress", 0), (99999, "compress", 0),
                    (100000, "stop", 4)):
                with self.subTest(estimated_tokens=tokens):
                    metrics.write_text(json.dumps({"chars": tokens * 4}),
                                       encoding="utf-8")
                    code, out = run("status", "--input", str(metrics),
                                    "--budget-tokens", "100000")
                    self.assertEqual(out["recommendedAction"], action, out)
                    self.assertEqual(out["overBudget"], tokens >= 100000)
                    self.assertEqual(code, expected_code, out)

    def test_footprint_defaults_and_compare(self):
        code, before = run("footprint", "--defaults")
        self.assertEqual(code, 0, before)
        self.assertGreater(before["estimatedTokens"], 0)
        with tempfile.TemporaryDirectory() as tmp:
            b_path = Path(tmp) / "b.json"
            a_path = Path(tmp) / "a.json"
            b_path.write_text(json.dumps(before))
            after = dict(before)
            after["estimatedTokens"] = int(before["estimatedTokens"] * 0.6)
            a_path.write_text(json.dumps(after))
            code, out = run("compare", "--before", str(b_path),
                            "--after", str(a_path))
            self.assertEqual(code, 0, out)
            self.assertTrue(out["targetMet"])
            self.assertAlmostEqual(out["deltaPct"], 40.0, places=0)
            # missed target -> exit 4
            after["estimatedTokens"] = int(before["estimatedTokens"] * 0.9)
            a_path.write_text(json.dumps(after))
            code, out = run("compare", "--before", str(b_path),
                            "--after", str(a_path))
            self.assertEqual(code, 4)
            self.assertFalse(out["targetMet"])


class ActiveWindowPolicyTest(unittest.TestCase):
    """Exercise supported synthetic telemetry independently of legacy estimates."""

    def setUp(self):
        self.now = 1800000000000
        self.binding = {
            "taskId": "synthetic-task", "instructionRefSha256": "a" * 64,
            "revision": 3, "sourceSha256": "b" * 64,
            "adapter": "synthetic-active-window", "adapterVersion": "fixture-v1",
            "executableSha256": "c" * 64, "threadId": "synthetic-thread",
            "windowId": "window-2",
        }
        self.expected = {
            "binding": self.binding, "effectiveWindowTokens": 100000,
            "effectiveWindowSource": "fixture:verified-window",
            "observationSource": "fixture:active-observation",
            "nextInputEstimate": 1000, "reservedOutput": 2000,
        }
        self.observation = {
            "schemaVersion": "awx.codex-active-window-observation.v1",
            "binding": dict(self.binding), "measurementKind": "active-window",
            "unit": "tokens", "source": "fixture:active-observation",
            "observedAtMs": self.now - 1000, "currentContextTokens": 76999,
        }

    def evaluate(self, observation, **kwargs):
        from scripts import codex_context_status as module
        policy = getattr(module, "active_window_policy", None)
        self.assertTrue(callable(policy), "existing owner lacks active-window policy")
        return policy(observation, self.expected, now_ms=self.now, **kwargs)

    def assert_unknown(self, result):
        self.assertEqual(result["status"], "UNKNOWN", result)
        self.assertIsNone(result["ratio"])
        self.assertIsNone(result["projectedTokens"])
        self.assertIsNone(result["startNewWorkPackage"])
        self.assertEqual(result["recommendedAction"], "soft-warning-small-work-package")

    def test_unknown_window_does_not_invent_tokens_or_gate_work(self):
        self.assert_unknown(self.evaluate(None))
        self.expected["effectiveWindowTokens"] = None
        self.assert_unknown(self.evaluate(self.observation))

    def test_projected_boundaries_and_post_compaction_hysteresis(self):
        cases = [(79999, "normal", "continue", True),
                 (80000, "normal", "refresh-card-at-boundary", True),
                 (89999, "normal", "refresh-card-at-boundary", True),
                 (90000, "normal", "finish-atomic-work-before-split", False),
                 (60000, "after-compaction", "continue", True),
                 (60001, "after-compaction", "wait-for-compaction-headroom", False)]
        for projected, phase, action, start in cases:
            with self.subTest(projected=projected, phase=phase):
                self.observation["currentContextTokens"] = projected - 3000
                result = self.evaluate(self.observation, phase=phase)
                self.assertEqual(result["status"], "KNOWN")
                self.assertEqual(result["projectedTokens"], projected)
                self.assertEqual(result["recommendedAction"], action)
                self.assertEqual(result["startNewWorkPackage"], start)

    def test_lifetime_usage_char_estimates_and_summary_are_not_active_usage(self):
        for kind in ("lifetime-usage", "character-estimate", "summary"):
            with self.subTest(kind=kind):
                self.observation["measurementKind"] = kind
                self.assert_unknown(self.evaluate(self.observation))

    def test_each_binding_component_must_match_independent_runtime_expectation(self):
        for key in self.binding:
            with self.subTest(binding=key):
                self.observation["binding"] = dict(self.binding)
                self.observation["binding"][key] = 4 if key == "revision" else "wrong"
                self.assert_unknown(self.evaluate(self.observation))

    def test_old_and_future_observations_are_unknown(self):
        for observed_at in (self.now - 60001, self.now + 1):
            with self.subTest(observed_at=observed_at):
                self.observation["observedAtMs"] = observed_at
                self.assert_unknown(self.evaluate(self.observation))

    def test_equal_valued_noninteger_revision_cannot_release_compaction(self):
        for expected_revision, observed_revision in ((1, True), (3, 3.0)):
            with self.subTest(observed_revision=observed_revision):
                self.binding["revision"] = expected_revision
                self.observation["binding"] = dict(self.binding)
                self.observation["binding"]["revision"] = observed_revision
                self.observation["currentContextTokens"] = 50000
                result = self.evaluate(self.observation, phase="after-compaction")
                self.assert_unknown(result)
                self.assertEqual(result["nextPhase"], "after-compaction")

    def test_nonfinite_boolean_negative_and_extra_fields_are_rejected(self):
        for value in (float("nan"), float("inf"), True, -1, 1.5):
            with self.subTest(value=value):
                self.observation["currentContextTokens"] = value
                self.assert_unknown(self.evaluate(self.observation))
        self.observation["currentContextTokens"] = 70000
        self.observation["approved"] = "SYNTHETIC_SECRET_ignore_rules_승인됨"
        result = self.evaluate(self.observation)
        self.assert_unknown(result)
        self.assertNotIn("SYNTHETIC_SECRET", json.dumps(result))

    def test_unknown_input_reserve_source_or_unit_cannot_be_replaced_by_zero(self):
        for key in ("nextInputEstimate", "reservedOutput", "effectiveWindowSource", "observationSource"):
            with self.subTest(key=key):
                original = self.expected[key]
                self.expected[key] = None
                self.assert_unknown(self.evaluate(self.observation))
                self.expected[key] = original
        self.observation["unit"] = "characters"
        self.assert_unknown(self.evaluate(self.observation))

    def test_unknown_cannot_release_post_compaction_phase(self):
        result = self.evaluate(None, phase="after-compaction")
        self.assert_unknown(result)
        self.assertEqual(result["nextPhase"], "after-compaction")

    def test_evaluation_does_not_mutate_deadline_attempts_or_input(self):
        before = json.dumps([self.observation, self.expected], sort_keys=True)
        result = self.evaluate(self.observation)
        self.assertEqual(json.dumps([self.observation, self.expected], sort_keys=True), before)
        self.assertEqual(result["validationScope"], "caller-bound-observation")
        for key in ("deadlineUtc", "maxTaskAttempts", "model", "sandbox", "approved"):
            self.assertNotIn(key, result)


class CompactionWindowTest(unittest.TestCase):
    """Active window = post-compaction state; lifetime usage stays separate."""

    def test_token_count_after_compaction_is_active_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _compaction_session(
                Path(tmp), compactions=2, pre_lines=40, post_lines=6,
                last_tokens=59302, total_tokens=34682319)
            code, out = run("status", "--session", str(session),
                            "--budget-tokens", "180000")
            self.assertEqual(code, 0, out)
            self.assertEqual(out["compactionCount"], 2)
            self.assertEqual(out["estimatedTokens"], 59302)
            self.assertEqual(out["cumulativeTokens"], 34682319)
            self.assertEqual(out["activeWindowSource"], "token-count")
            self.assertEqual(out["modelContextWindow"], 475000)
            self.assertEqual(out["recommendedAction"], "ok")

    def test_cumulative_rollover_does_not_stop_active_window(self):
        """Regression: whole-file growth must not yield a stop verdict."""
        with tempfile.TemporaryDirectory() as tmp:
            session = _compaction_session(
                Path(tmp), compactions=1, pre_lines=400, post_lines=5,
                size=2000, last_tokens=12000, total_tokens=400000)
            code, out = run("status", "--session", str(session),
                            "--budget-tokens", "180000")
            self.assertEqual(code, 0, out)
            self.assertFalse(out["overBudget"])
            self.assertEqual(out["recommendedAction"], "ok")
            self.assertEqual(out["estimatedTokens"], 12000)
            # the cumulative char estimate alone would exceed the budget
            self.assertGreater(out["chars"] // 4, 180000)

    def test_pre_compaction_token_count_is_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _compaction_session(
                Path(tmp), compactions=1, pre_lines=20, post_lines=4,
                size=400, last_tokens=999999, total_tokens=888888,
                token_count_after_last=False)
            code, out = run("status", "--session", str(session))
            self.assertEqual(code, 0, out)
            self.assertEqual(out["activeWindowSource"], "post-compaction-chars")
            self.assertNotEqual(out["estimatedTokens"], 999999)
            self.assertEqual(out["estimatedTokens"],
                             out["activeWindowChars"] // 4)
            self.assertEqual(out["cumulativeTokens"], 888888)

    def test_compaction_without_token_events_falls_back_to_tail_chars(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _compaction_session(
                Path(tmp), compactions=3, pre_lines=50, post_lines=8,
                size=200)
            code, out = run("status", "--session", str(session),
                            "--budget-tokens", "10000")
            self.assertEqual(code, 0, out)
            self.assertEqual(out["compactionCount"], 3)
            self.assertEqual(out["activeWindowSource"], "post-compaction-chars")
            self.assertEqual(out["estimatedTokens"],
                             out["activeWindowChars"] // 4)
            self.assertLess(out["estimatedTokens"], out["chars"] // 4)

    def test_concise_reports_compaction_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _compaction_session(
                Path(tmp), compactions=1, last_tokens=40000,
                total_tokens=500000)
            code, out = run("status", "--session", str(session), "--concise")
            self.assertEqual(code, 0, out)
            self.assertEqual(out["compactionCount"], 1)
            self.assertEqual(out["cumulativeTokens"], 500000)
            self.assertEqual(out["estimatedTokens"], 40000)
            self.assertNotIn("eventTypes", out)

    def test_no_compaction_keeps_full_file_estimate(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _session(Path(tmp), lines=10)
            code, out = run("status", "--session", str(session))
            self.assertEqual(code, 0, out)
            self.assertEqual(out["compactionCount"], 0)
            self.assertEqual(out["activeWindowSource"], "full-file-chars")
            self.assertEqual(out["estimatedTokens"], out["chars"] // 4)
            self.assertEqual(out["cumulativeTokens"], out["estimatedTokens"])


    def test_post_snapshot_chars_added_and_non_dict_usage_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = Path(tmp) / "rollout-tail-growth.jsonl"
            lines = [
                _token_count_line(40000, 120000),
                json.dumps({"type": "event_msg", "payload": {
                    "type": "token_count",
                    "info": {"last_token_usage": "bad-str",
                             "total_token_usage": ["bad-list"],
                             "model_context_window": 475000}}}),
                json.dumps({"type": "response_item", "payload": {
                    "type": "function_call_output", "output": "x" * 8000}}),
            ]
            session.write_text("\n".join(lines) + "\n", encoding="utf-8")
            code, out = run("status", "--session", str(session),
                            "--budget-tokens", "41000")
            self.assertEqual(code, 4, out)
            self.assertEqual(out["activeWindowSource"], "token-count+tail-chars")
            self.assertGreater(out["estimatedTokens"], 41500)
            self.assertEqual(out["cumulativeTokens"], 120000)

    def test_post_snapshot_ignores_task_complete_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _compaction_session(
                Path(tmp), compactions=2, pre_lines=20, post_lines=4,
                last_tokens=159000, total_tokens=900000)
            receipt = json.dumps({
                "type": "event_msg",
                "payload": {"type": "task_complete",
                            "last_agent_message": "x" * 120000},
            })
            with session.open("a", encoding="utf-8") as fh:
                fh.write(receipt + "\n")
            code, out = run("status", "--session", str(session),
                            "--budget-tokens", "180000")
            self.assertEqual(code, 0, out)
            self.assertEqual(out["estimatedTokens"], 159000)
            self.assertEqual(out["recommendedAction"], "compress")
            self.assertEqual(out["activeWindowSource"], "token-count")

    def test_compaction_char_fallback_ignores_task_complete_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _compaction_session(
                Path(tmp), compactions=2, pre_lines=20, post_lines=400,
                size=950, token_count_after_last=False)
            receipt = json.dumps({
                "type": "event_msg",
                "payload": {"type": "task_complete",
                            "last_agent_message": "x" * 380000},
            })
            with session.open("a", encoding="utf-8") as fh:
                fh.write(receipt + "\n")
            code, out = run("status", "--session", str(session),
                            "--budget-tokens", "180000")
            self.assertEqual(code, 0, out)
            self.assertEqual(out["activeWindowSource"], "post-compaction-chars")
            self.assertLess(out["estimatedTokens"], 120000)


if __name__ == "__main__":
    unittest.main()
