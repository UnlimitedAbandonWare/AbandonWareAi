#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/test_agy_uaw_self_healer.py — Unit tests for UAW Self-Healer Engine."""
from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import scripts.agy_uaw_self_healer as uaw_healer
from scripts.agy_uaw_self_healer import (
    AnomalyEvent,
    DevinSelfHealingDispatcher,
    STANDARD_SKILL_PRESET,
    TRIGGER_CONDITIONS,
    UawAnomalyScanner,
    UawBoltzmannRanker,
    UawSelfHealingEngine,
    check_port_open,
    evaluate_trigger,
)


class TestUawBoltzmannRanker(unittest.TestCase):

    def setUp(self):
        self.ranker = UawBoltzmannRanker(ewma_alpha=0.3, dynamic_threshold=1.5)

    def test_empty_events_returns_clean_report(self):
        report = self.ranker.rank([], previous_ewma=0.0)
        self.assertEqual(report.total_events, 0)
        self.assertIsNone(report.top_anomaly)
        self.assertFalse(report.threshold_exceeded)
        self.assertFalse(report.dispatch_recommended)

    def test_temperature_annealing_and_softmax(self):
        ev1 = AnomalyEvent(
            anchor_id="missing_future",
            title="Async Future Missing",
            severity=3.0,
            count=2,
            target_files=["TestFile.java"],
            remediation_goal="Fix future",
        )
        ev2 = AnomalyEvent(
            anchor_id="stale_devin_locks",
            title="Stale Locks",
            severity=1.0,
            count=1,
            target_files=["lock.json"],
            remediation_goal="Clean locks",
        )

        report = self.ranker.rank([ev1, ev2], previous_ewma=0.0)
        self.assertEqual(report.total_events, 2)
        self.assertIsNotNone(report.top_anomaly)
        self.assertEqual(report.top_anomaly.anchor_id, "missing_future")

        # Check temperature formula: max(0.15, 1.0 / ln(2.0 + 3))
        expected_tau = max(0.15, 1.0 / math.log(5.0))
        self.assertAlmostEqual(report.temperature, round(expected_tau, 4), places=3)

        # Check weights sum to 1.0
        total_weight = sum(e.boltzmann_weight for e in report.all_anomalies)
        self.assertAlmostEqual(total_weight, 1.0, places=2)

        # The higher severity should have significantly higher probability
        self.assertGreater(report.top_anomaly.boltzmann_weight, 0.7)

    def test_ewma_threshold_trigger(self):
        ev_critical = AnomalyEvent(
            anchor_id="port_unreachable_spring",
            title="Spring Down",
            severity=3.0,
            count=1,
        )
        # EWMA with alpha 0.3 on penalty 3.2 from 0.0 => 0.96 (below 1.5)
        report1 = self.ranker.rank([ev_critical], previous_ewma=0.0)
        self.assertFalse(report1.threshold_exceeded)

        # But with previous EWMA 2.0 => 0.3 * 3.2 + 0.7 * 2.0 = 0.96 + 1.40 = 2.36 (above 1.5)
        report2 = self.ranker.rank([ev_critical], previous_ewma=2.0)
        self.assertTrue(report2.threshold_exceeded)
        self.assertTrue(report2.dispatch_recommended)


class TestDevinSelfHealingDispatcher(unittest.TestCase):

    def setUp(self):
        self.dispatcher = DevinSelfHealingDispatcher(PROJECT_ROOT)

    def test_dry_run_generates_compliant_brief(self):
        ev = AnomalyEvent(
            anchor_id="missing_future",
            title="비동기 누락",
            severity=3.0,
            count=1,
            evidence="Null future detected",
            target_files=["main/java/com/example/lms/service/ChatWorkflowService.java"],
            remediation_goal="CompletableFuture null 방어",
            boltzmann_weight=0.88,
            score_delta=3.2,
        )

        res = self.dispatcher.formulate_and_dispatch(ev, dry_run=True)
        self.assertTrue(res["dry_run"])
        self.assertIn("PASTE_DEVIN_UAW_HEAL_missing-future", res["brief_path"])
        self.assertEqual(res["dispatch_status"], "SKIPPED_DRY_RUN")


class TestConditionalTrigger(unittest.TestCase):
    """--trigger-condition / --ewma-spike-threshold dispatch gate tests."""

    def setUp(self):
        self.ranker = UawBoltzmannRanker(ewma_alpha=0.3, dynamic_threshold=1.5)

    def _critical_event(self):
        return AnomalyEvent(
            anchor_id="port_unreachable_spring",
            title="Spring Down",
            severity=3.0,
            count=1,
        )

    def test_ewma_spike_fires_below_dynamic_threshold(self):
        # instant Δ 3.2, prev_ewma 0 -> ewma 0.96 (< 1.5) but spike 3.2 >= 1.0
        report = self.ranker.rank([self._critical_event()], previous_ewma=0.0)
        fire, _ = evaluate_trigger(report, condition="ewma-spike", spike_threshold=1.0)
        self.assertTrue(fire)
        fire_ewma, _ = evaluate_trigger(report, condition="ewma", spike_threshold=1.0)
        self.assertFalse(fire_ewma)

    def test_ewma_spike_respects_spike_threshold(self):
        report = self.ranker.rank([self._critical_event()], previous_ewma=0.0)
        fire, _ = evaluate_trigger(report, condition="ewma-spike", spike_threshold=4.0)
        self.assertFalse(fire)

    def test_spike_measured_against_previous_ewma(self):
        report = self.ranker.rank([self._critical_event()], previous_ewma=3.0)
        # spike = 3.2 - 3.0 = 0.2 < 1.0 -> no fire even though ewma is exceeded
        fire, _ = evaluate_trigger(report, condition="ewma-spike", spike_threshold=1.0)
        self.assertFalse(fire)
        fire_ewma, _ = evaluate_trigger(report, condition="ewma", spike_threshold=1.0)
        self.assertTrue(fire_ewma)

    def test_always_condition_fires_on_any_anomaly(self):
        ev = AnomalyEvent(anchor_id="minor", title="m", severity=0.5, count=1)
        report = self.ranker.rank([ev], previous_ewma=0.0)
        fire, _ = evaluate_trigger(report, condition="always", spike_threshold=999.0)
        self.assertTrue(fire)

    def test_no_anomaly_blocks_every_condition(self):
        report = self.ranker.rank([], previous_ewma=9.0)
        for cond in TRIGGER_CONDITIONS:
            fire, _ = evaluate_trigger(report, condition=cond, spike_threshold=0.0)
            self.assertFalse(fire, cond)

    def test_force_still_overrides(self):
        report = self.ranker.rank([self._critical_event()], previous_ewma=0.0)
        fire, _ = evaluate_trigger(report, condition="ewma", spike_threshold=999.0, force=True)
        self.assertTrue(fire)

    def test_run_cycle_honors_trigger_condition(self):
        engine = UawSelfHealingEngine(PROJECT_ROOT)
        ev = self._critical_event()
        dispatched = []
        engine.scanner.scan_all = lambda: [ev]
        engine.load_previous_ewma = lambda: 0.0
        engine.save_history = lambda *a, **k: None
        engine.dispatcher.formulate_and_dispatch = (
            lambda anomaly, dry_run=False, **kw: dispatched.append(anomaly.anchor_id) or {"dry_run": True}
        )
        empty_lane = {"live": [], "terminal": []}
        with mock.patch.object(uaw_healer, "scan_uaw_heal_sub_runs", return_value=empty_lane):
            engine.run_cycle(auto_heal=True, trigger_condition="ewma-spike",
                             ewma_spike_threshold=1.0, dry_run=True)
            self.assertEqual(dispatched, ["port_unreachable_spring"])

            dispatched.clear()
            engine.run_cycle(auto_heal=True, trigger_condition="ewma",
                             ewma_spike_threshold=1.0, dry_run=True)
            self.assertEqual(dispatched, [])


class TestUawAnomalyScanner(unittest.TestCase):

    def test_scanner_executes_without_exceptions(self):
        scanner = UawAnomalyScanner(PROJECT_ROOT)
        events = scanner.scan_all()
        self.assertIsInstance(events, list)
        for ev in events:
            self.assertTrue(len(ev.anchor_id) > 0)
            self.assertTrue(ev.severity > 0)


class TestUawHealQueueGuards(unittest.TestCase):
    """401/403/429 no-retry, live PENDING/free_capacity_wait dedup, replaces= lineage."""

    BRIEF_NAME = "PASTE_DEVIN_UAW_HEAL_missing-future_20261126-1200.txt"

    def setUp(self):
        self.engine = UawSelfHealingEngine(PROJECT_ROOT)
        self.dispatcher = DevinSelfHealingDispatcher(PROJECT_ROOT)
        self.ev = AnomalyEvent(
            anchor_id="missing_future",
            title="Async Future Missing",
            severity=3.0,
            count=1,
            target_files=["main/java/com/example/lms/service/ChatWorkflowService.java"],
            remediation_goal="Fix future",
        )
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def _write_sub_run(self, run_id, state, reason="", brief_name=None,
                       updated="2026-11-26 12:00:00 KST"):
        brief_name = brief_name or self.BRIEF_NAME
        d = self.tmp / "runs" / run_id
        d.mkdir(parents=True, exist_ok=True)
        rec = {
            "id": run_id,
            "state": state,
            "reason": reason,
            "brief": str(self.tmp / "briefs" / brief_name),
            "title": brief_name,
            "runDir": str(self.tmp / "dispatch-runs" / f"20261126-120000_{brief_name[:-4]}_abcd1234"),
            "createdAt": "2026-11-26 11:00:00 KST",
            "updatedAt": updated,
        }
        (d / "sub-run.json").write_text(json.dumps(rec), encoding="utf-8")
        return rec

    # --- pure classifiers ---

    def test_no_retry_reason_signals(self):
        for text in ("HTTP 429 rate_limit", "401 unauthorized", "HTTP 403 forbidden",
                     "rate_limit_no_replay", "usage_limit exceeded",
                     "auth_no_retry: ratelimit_cooldown",
                     "ratelimit_exhausted_after_fallback"):
            self.assertTrue(uaw_healer.is_no_retry_reason(text), text)
        for text in ("", "free_capacity_wait", "free_recovery_wait", "model_cooldown_wait",
                     "ram_wait", "cpu_wait", "completed successfully"):
            self.assertFalse(uaw_healer.is_no_retry_reason(text), text)

    def test_classify_dispatch_output(self):
        self.assertEqual(uaw_healer.classify_dispatch_output(0, "ok", ""), "")
        self.assertEqual(uaw_healer.classify_dispatch_output(1, "plain failure", ""), "")
        tag = uaw_healer.classify_dispatch_output(1, "", "HTTP 429 rate_limit exceeded")
        self.assertTrue(tag.startswith("dispatch_output:"))
        self.assertEqual(uaw_healer.classify_dispatch_output(429, "", ""), "exit_code:429")
        self.assertEqual(uaw_healer.classify_dispatch_output(403, "", ""), "exit_code:403")
        self.assertEqual(uaw_healer.classify_dispatch_output(401, "", ""), "exit_code:401")

    def test_extract_sub_run_id(self):
        self.assertEqual(
            uaw_healer.extract_sub_run_id('{"ok": true, "subRunId": "brief-abc123"}'),
            "brief-abc123")
        self.assertEqual(
            uaw_healer.extract_sub_run_id("[AUTO QUEUED] Sub request registered: brief-xyz789"),
            "brief-xyz789")
        self.assertEqual(
            uaw_healer.extract_sub_run_id(
                "[AUTO DISPATCH SUCCESS] Assigned RunDir: 20261126-120000_PASTE_x_ab12cd"),
            "20261126-120000_PASTE_x_ab12cd")
        self.assertEqual(uaw_healer.extract_sub_run_id("nothing here"), "")

    # --- sub-run lane scan ---

    def test_scan_uaw_heal_sub_runs_splits_live_and_terminal(self):
        self._write_sub_run("brief-aaa111", "PENDING", "free_capacity_wait",
                            updated="2026-11-26 15:00:00 KST")
        self._write_sub_run("brief-bbb222", "RUNNING", "",
                            updated="2026-11-26 15:01:00 KST")
        self._write_sub_run("brief-ccc333", "DONE", "",
                            updated="2026-11-26 14:00:00 KST")
        self._write_sub_run(
            "brief-ddd444", "DONE", "",
            brief_name="PASTE_DEVIN_UAW_HEAL_other-anchor_20261126-1400.txt",
            updated="2026-11-26 15:02:00 KST")
        self._write_sub_run("brief-eee555", "DRY_OK", "",
                            updated="2026-11-26 15:03:00 KST")
        self._write_sub_run(
            "20261126-150000_manual-uaw-heal-missing-future-aa11bb",
            "PENDING", "free_recovery_wait", updated="2026-11-26 15:04:00 KST")

        lane = uaw_healer.scan_uaw_heal_sub_runs("missing-future",
                                                 runs_dir=self.tmp / "runs")
        self.assertEqual({r["run_id"] for r in lane["live"]},
                         {"brief-aaa111", "brief-bbb222",
                          "20261126-150000_manual-uaw-heal-missing-future-aa11bb"})
        self.assertEqual([r["run_id"] for r in lane["terminal"]], ["brief-ccc333"])
        self.assertEqual(lane["live"][0]["state"], "PENDING")

    def test_scan_uaw_heal_sub_runs_missing_dir_is_empty(self):
        lane = uaw_healer.scan_uaw_heal_sub_runs(
            "missing-future", runs_dir=self.tmp / "no-such-dir")
        self.assertEqual(lane, {"live": [], "terminal": []})

    # --- engine guard pipeline ---

    def test_dispatch_with_guards_skips_every_live_state(self):
        for state in ("PENDING", "QUEUED", "DISPATCHING", "RUNNING"):
            with self.subTest(state=state):
                lane = {"live": [{"run_id": "brief-live1", "state": state,
                                  "reason": "free_capacity_wait"}],
                        "terminal": []}
                called = []
                self.engine.dispatcher.formulate_and_dispatch = (
                    lambda *a, **k: called.append(1) or {})
                with mock.patch.object(uaw_healer, "scan_uaw_heal_sub_runs",
                                       return_value=lane):
                    res = self.engine._dispatch_with_guards(self.ev)
                self.assertEqual(res["dispatch_status"], "SKIPPED_IN_FLIGHT")
                self.assertEqual(res["in_flight_run_id"], "brief-live1")
                self.assertEqual(res["in_flight_state"], state)
                self.assertEqual(called, [])

    def test_terminal_no_retry_blocks_and_hold_persists(self):
        lane = {"live": [], "terminal": [
            {"run_id": "brief-old9", "state": "BLOCKED",
             "reason": "auth_no_retry: ratelimit_cooldown",
             "updated_at": "2026-11-26 15:00:00 KST"}]}
        hist = self.tmp / "healing_history.json"
        called = []
        self.engine.dispatcher.formulate_and_dispatch = (
            lambda *a, **k: called.append(1) or {})
        with mock.patch.object(uaw_healer, "HISTORY_FILE", hist), \
             mock.patch.object(uaw_healer, "scan_uaw_heal_sub_runs", return_value=lane):
            res = self.engine._dispatch_with_guards(self.ev)
            self.assertEqual(res["dispatch_status"], "STOP_NO_RETRY")
            self.assertEqual(res["blocked_by_run_id"], "brief-old9")
            self.assertEqual(called, [])
            data = json.loads(hist.read_text(encoding="utf-8"))
            self.assertIn("missing_future", data["no_retry_holds"])
            self.assertEqual(data["no_retry_holds"]["missing_future"]["run_id"],
                             "brief-old9")
            # next cycle: hold short-circuits before any queue scan
            res2 = self.engine._dispatch_with_guards(self.ev)
            self.assertEqual(res2["dispatch_status"], "SKIPPED_NO_RETRY_HOLD")
            self.assertTrue(res2["no_retry"])
            self.assertEqual(called, [])

    def test_dispatch_no_retry_result_records_hold(self):
        hist = self.tmp / "healing_history.json"

        def fake_dispatch(anomaly, dry_run=False, replaces_run_id=""):
            return {"dry_run": False, "success": False,
                    "dispatch_status": "STOP_NO_RETRY", "no_retry": True,
                    "no_retry_reason": "dispatch_output:429", "run_id": "brief-f9"}

        empty_lane = {"live": [], "terminal": []}
        with mock.patch.object(uaw_healer, "HISTORY_FILE", hist), \
             mock.patch.object(uaw_healer, "scan_uaw_heal_sub_runs",
                               return_value=empty_lane):
            self.engine.dispatcher.formulate_and_dispatch = fake_dispatch
            res = self.engine._dispatch_with_guards(self.ev)
            self.assertTrue(res["no_retry"])
            hold = self.engine.active_no_retry_hold("missing_future")
            self.assertIsNotNone(hold)
            self.assertEqual(hold["run_id"], "brief-f9")
            res2 = self.engine._dispatch_with_guards(self.ev)
            self.assertEqual(res2["dispatch_status"], "SKIPPED_NO_RETRY_HOLD")

    def test_terminal_prior_run_records_replaces_lineage(self):
        lane = {"live": [], "terminal": [
            {"run_id": "brief-old9", "state": "DONE", "reason": "",
             "updated_at": "2026-11-26 15:00:00 KST"}]}
        captured = {}

        def fake_dispatch(anomaly, dry_run=False, replaces_run_id=""):
            captured["replaces_run_id"] = replaces_run_id
            return {"dry_run": dry_run, "dispatch_status": "DISPATCHED",
                    "success": True, "replaces": replaces_run_id or None}

        hist = self.tmp / "healing_history.json"
        with mock.patch.object(uaw_healer, "HISTORY_FILE", hist), \
             mock.patch.object(uaw_healer, "scan_uaw_heal_sub_runs", return_value=lane):
            self.engine.dispatcher.formulate_and_dispatch = fake_dispatch
            res = self.engine._dispatch_with_guards(self.ev)
        self.assertEqual(captured["replaces_run_id"], "brief-old9")
        self.assertEqual(res["replaces"], "brief-old9")

    def test_record_and_load_no_retry_hold_roundtrip(self):
        hist = self.tmp / "healing_history.json"
        with mock.patch.object(uaw_healer, "HISTORY_FILE", hist):
            self.assertIsNone(self.engine.active_no_retry_hold("missing_future"))
            self.engine.record_no_retry_hold(
                "missing_future", "HTTP 401 unauthorized", "brief-old9")
            hold = self.engine.active_no_retry_hold("missing_future")
            self.assertIsNotNone(hold)
            self.assertEqual(hold["run_id"], "brief-old9")
            self.assertIn("401", hold["reason"])

    def test_save_history_preserves_no_retry_holds(self):
        hist = self.tmp / "healing_history.json"
        hist.write_text(json.dumps({
            "latest_ewma": 1.5,
            "no_retry_holds": {"missing_future": {
                "reason": "HTTP 429 rate_limit", "run_id": "brief-x",
                "at": "2026-11-26T00:00:00"}},
        }), encoding="utf-8")
        receipt_dir = self.tmp / "receipts"
        receipt_dir.mkdir()
        report = UawBoltzmannRanker().rank(
            [AnomalyEvent(anchor_id="missing_future", title="t", severity=3.0,
                          count=1)],
            previous_ewma=0.0)
        with mock.patch.object(uaw_healer, "HISTORY_FILE", hist), \
             mock.patch.object(uaw_healer, "RECEIPT_DIR", receipt_dir):
            self.engine.save_history(
                report, {"dispatch_status": "SKIPPED_IN_FLIGHT",
                         "in_flight_run_id": "brief-live1",
                         "success": False})
        data = json.loads(hist.read_text(encoding="utf-8"))
        self.assertIn("missing_future", data["no_retry_holds"])
        self.assertEqual(data["latest_ewma"], report.ewma_penalty)
        receipts = list(receipt_dir.glob("receipt-*.md"))
        self.assertTrue(receipts)
        self.assertIn("SKIPPED_IN_FLIGHT", receipts[0].read_text(encoding="utf-8"))

    # --- dispatcher brief lineage + output classification ---

    def test_dispatcher_writes_replaces_line_and_extracts_run_id(self):
        downloads = self.tmp / "downloads"
        downloads.mkdir()
        channel = self.tmp / "channel.md"
        proc_ok = subprocess.CompletedProcess(
            args=[], returncode=0,
            stdout='[AUTO QUEUED] Sub request registered: brief-abc123\n'
                   '{"ok": true, "queued": true, "subRunId": "brief-abc123"}',
            stderr="")
        with mock.patch.object(uaw_healer, "DOWNLOADS_DIR", downloads), \
             mock.patch.object(uaw_healer, "CHANNEL_MD", channel), \
             mock.patch("subprocess.run", return_value=proc_ok):
            res = self.dispatcher.formulate_and_dispatch(
                self.ev, replaces_run_id="brief-old9")
        self.assertTrue(res["success"])
        self.assertEqual(res["dispatch_status"], "DISPATCHED")
        self.assertEqual(res["replaces"], "brief-old9")
        self.assertEqual(res["run_id"], "brief-abc123")
        briefs = list(downloads.glob("PASTE_DEVIN_UAW_HEAL_missing-future_*.txt"))
        self.assertEqual(len(briefs), 1)
        text = briefs[0].read_text(encoding="utf-8")
        self.assertIn("replaces=brief-old9", text)
        self.assertIn("AGY-UAW-HEAL", channel.read_text(encoding="utf-8"))

    def test_dispatcher_rejects_malformed_replaces_id(self):
        downloads = self.tmp / "downloads2"
        downloads.mkdir()
        channel = self.tmp / "channel2.md"
        proc_ok = subprocess.CompletedProcess(args=[], returncode=0, stdout="ok", stderr="")
        with mock.patch.object(uaw_healer, "DOWNLOADS_DIR", downloads), \
             mock.patch.object(uaw_healer, "CHANNEL_MD", channel), \
             mock.patch("subprocess.run", return_value=proc_ok):
            res = self.dispatcher.formulate_and_dispatch(
                self.ev, replaces_run_id="bad id!<script>")
        self.assertIsNone(res["replaces"])
        briefs = list(downloads.glob("PASTE_DEVIN_UAW_HEAL_missing-future_*.txt"))
        self.assertNotIn("replaces=", briefs[0].read_text(encoding="utf-8"))

    def test_dispatcher_flags_429_output_as_stop_no_retry(self):
        downloads = self.tmp / "downloads3"
        downloads.mkdir()
        channel = self.tmp / "channel3.md"
        proc_fail = subprocess.CompletedProcess(
            args=[], returncode=1, stdout="",
            stderr="[AUTO DISPATCH FAILED] reason=HTTP 429 rate_limit")
        with mock.patch.object(uaw_healer, "DOWNLOADS_DIR", downloads), \
             mock.patch.object(uaw_healer, "CHANNEL_MD", channel), \
             mock.patch("subprocess.run", return_value=proc_fail):
            res = self.dispatcher.formulate_and_dispatch(self.ev)
        self.assertFalse(res["success"])
        self.assertEqual(res["dispatch_status"], "STOP_NO_RETRY")
        self.assertTrue(res["no_retry"])
        self.assertIn("429", res["no_retry_reason"])
        self.assertIn("STOP_NO_RETRY", channel.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
