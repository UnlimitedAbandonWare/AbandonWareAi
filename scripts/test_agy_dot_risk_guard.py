#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit, counterexample, and paired-efficiency tests for scripts/agy_dot_risk_guard.py (A01-A10)."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_dot_risk_guard as rg  # noqa: E402


class DotRiskGuardTests(unittest.TestCase):
    def test_a02_false_positive_and_unchanged_suppression(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "store"
            skey = rg.compute_scope_key("demo-1", "user-a")
            normals = [
                {"signalId": "n1", "eventKind": "TURN_COMPLETE", "summary": "Normal Codex session finished"},
                {"signalId": "n2", "eventKind": "IDLE_NO_ACTIVITY", "summary": "No new tasks for 2h"},
                {"signalId": "n3", "eventKind": "PROVIDER_COOLDOWN_WAIT", "summary": "429 cooldown wait active"},
                {"signalId": "n4", "evidenceGrade": "INACCESSIBLE", "summary": "External ChatGPT DOT tab closed"},
                {"signalId": "n5", "proposedTier": "P3", "evidenceGrade": "DIRECT_VERIFIED", "anchorId": "minor-1",
                 "target": "lint", "causeKey": "confirmed:minor-self-healed", "summary": "Minor self-healed warning"},
            ]
            res1 = rg.run_incremental_check(REPO_ROOT, store, scope_key=skey, injected_signals=normals)
            self.assertEqual(res1["summary"]["reportsEmitted"], 0)
            self.assertEqual(res1["summary"]["normalSuppressed"], 4)

            # First real P1 risk emits once; after USER_REACHED, re-observing with new timestamp/phrasing emits 0.
            p1_sig = {
                "signalId": "s-p1-1", "anchorId": "hyperconnect-signal-relay-20261207",
                "target": "orchestra_inbox_codex", "causeKey": "confirmed:parentless-revision-ambiguity",
                "taskId": "hyperconnect-signal-relay-20261207", "environment": "codex_desktop",
                "proposedTier": "P1", "evidenceGrade": "DIRECT_VERIFIED",
                "summary": "Orchestra check-current ambiguous on rev1/rev2",
                "evidenceRefs": ["scripts/awx_hyperconnect_relay.py:482"],
                "coreEvidenceKeys": ["ambiguous-parentless-rev"],
                "impactCandidates": ["Codex continuation blocked"],
                "nextCheck": "Link rev1 -> rev2 parentId",
            }
            res2 = rg.run_incremental_check(REPO_ROOT, store, scope_key=skey, injected_signals=[p1_sig])
            self.assertEqual(res2["summary"]["reportsEmitted"], 1)
            rid = res2["reports"][0]["riskId"]

            st = rg.load_state(store, skey)
            rg.record_delivery_outcome(st, risk_id=rid, outcome="VERIFIED_TEST_REACHED", receipt_ref="rcpt-1")
            rg.save_state(store, st)

            # Same root risk with different signalId, wording, and timestamp -> 0 duplicate report
            reworded = dict(p1_sig, signalId="s-p1-2", summary="Reworded duplicate observation 2h later")
            res3 = rg.run_incremental_check(REPO_ROOT, store, scope_key=skey, injected_signals=[reworded], now_iso="2026-12-07T08:10:00+00:00")
            self.assertEqual(res3["summary"]["reportsEmitted"], 0)

    def test_a03_p0_uncapped_detection_and_report_format(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "store"
            skey = rg.compute_scope_key("demo-1", "user-a")
            signals = [
                {
                    "signalId": f"p0-{i}", "anchorId": f"p0-task-{i}", "target": f"surface-{i}",
                    "causeKey": f"confirmed:p0-loss-{i}", "taskId": f"p0-task-{i}",
                    "environment": "antigravity_desktop", "proposedTier": "P0",
                    "evidenceGrade": "DIRECT_VERIFIED", "summary": f"Critical P0 contamination #{i}",
                    "evidenceRefs": [f"var/proof-{i}.json"], "impactCandidates": ["Cross-session corruption"],
                    "requiredUserAction": "즉시 쓰기 보류 확인", "userActionRequired": True,
                    "nextCheck": "Verify preimage SHA-256",
                }
                for i in range(4)
            ] + [
                {
                    "signalId": f"p1-{j}", "anchorId": f"p1-task-{j}", "target": f"mod-{j}",
                    "causeKey": f"confirmed:p1-err-{j}", "taskId": f"p1-task-{j}",
                    "environment": "codex_desktop", "proposedTier": "P1",
                    "evidenceGrade": "DIRECT_VERIFIED", "summary": f"Important P1 failure #{j}",
                    "evidenceRefs": [f"var/p1-{j}.json"], "impactCandidates": ["Rework required"],
                    "nextCheck": "Rerun focused test",
                }
                for j in range(5)
            ]
            res = rg.run_incremental_check(REPO_ROOT, store, scope_key=skey, injected_signals=signals, max_non_p0=3)
            # All 4 P0 risks MUST pass through uncapped + max 3 non-P0 = 7 reports, 2 non-P0 deferred
            self.assertEqual(res["summary"]["p0Emitted"], 4)
            self.assertEqual(res["summary"]["reportsEmitted"], 7)
            self.assertEqual(res["summary"]["deferredNonP0"], 2)
            for rep in res["reports"]:
                rg.validate_dot_user_report(rep["reportText"])

    def test_a04_delta_rereport_and_conditional_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "store"
            skey = rg.compute_scope_key("demo-1", "user-a")
            base = {
                "signalId": "sig-1", "anchorId": "task-esc-1", "target": "relay_ack",
                "causeKey": "confirmed:session-mismatch", "taskId": "task-esc-1",
                "environment": "antigravity_desktop", "proposedTier": "P1",
                "evidenceGrade": "DIRECT_VERIFIED", "summary": "Cross-session ACK mismatch",
                "evidenceRefs": ["scripts/awx_hyperconnect_relay.py:530"],
                "coreEvidenceKeys": ["ev-v1"], "requiredUserAction": "기존 세션 ACK 승인 여부 확인",
                "userActionRequired": True, "nextCheck": "Check sessionRefHash",
            }
            r1 = rg.run_incremental_check(REPO_ROOT, store, scope_key=skey, injected_signals=[base])
            rid = r1["reports"][0]["riskId"]
            st = rg.load_state(store, skey)
            rg.record_delivery_outcome(st, risk_id=rid, outcome="USER_REACHED", receipt_ref="dot-ui-1")
            rg.save_state(store, st)

            # Tier escalation P1 -> P0 triggers delta re-report
            esc = dict(base, signalId="sig-2", proposedTier="P0", summary="Escalated to active overwrite hazard")
            r2 = rg.run_incremental_check(REPO_ROOT, store, scope_key=skey, injected_signals=[esc])
            self.assertEqual(r2["summary"]["reportsEmitted"], 1)
            self.assertIn("[변경:TIER_ESCALATED:P1->P0]", r2["reports"][0]["reportText"])
            st = rg.load_state(store, skey)
            rg.record_delivery_outcome(st, risk_id=rid, outcome="USER_REACHED", receipt_ref="dot-ui-2")
            rg.save_state(store, st)

            # Resolution of a risk that requested user action emits 1 resolution notice, then stays silent
            resolved = dict(esc, signalId="sig-3", lifecycleState="RESOLVED", summary="Session binding patched and verified")
            r3 = rg.run_incremental_check(REPO_ROOT, store, scope_key=skey, injected_signals=[resolved], now_iso="2026-12-07T09:00:00+00:00")
            self.assertEqual(r3["summary"]["reportsEmitted"], 1)
            self.assertIn("해결 — 추가 사용자 조치가 더 이상 필요하지 않습니다", r3["reports"][0]["reportText"])
            st = rg.load_state(store, skey)
            rg.record_delivery_outcome(st, risk_id=rid, outcome="USER_REACHED", receipt_ref="dot-ui-3")
            rg.save_state(store, st)

            # Pre-resolution replay must be ignored
            old_replay = dict(base, signalId="sig-old", occurredAtUtc="2026-12-07T08:00:00+00:00")
            r4 = rg.run_incremental_check(REPO_ROOT, store, scope_key=skey, injected_signals=[old_replay], now_iso="2026-12-07T10:00:00+00:00")
            self.assertEqual(r4["summary"]["reportsEmitted"], 0)
            self.assertEqual(r4["ingested"][0]["disposition"], "RESOLVED_REPLAY_IGNORED")

    def test_a05_evidence_confidence_and_tombstone_firewall(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "store"
            skey = rg.compute_scope_key("demo-1", "user-a")
            batch = [
                # Peer unverified P1 without user intervention -> downgraded to UNCONFIRMED and NOT reported as fact
                {"signalId": "peer-1", "anchorId": "peer-task", "target": "search", "causeKey": "provisional:peer-claim",
                 "proposedTier": "P1", "evidenceGrade": "PEER_REPORTED_UNVERIFIED", "summary": "Peer claims outage without receipt"},
                # Inferred conditional P0 WITH required user check -> reported explicitly as 미확인(조건부 P0)
                {"signalId": "inf-p0", "anchorId": "worktree-del", "target": "git_worktree", "causeKey": "provisional:untracked-deletions",
                 "taskId": "DOT-C-01", "proposedTier": "P0", "evidenceGrade": "INDIRECT_INFERRED",
                 "summary": "2095 worktree deletions observed while index blobs remain intact",
                 "userActionRequired": True, "requiredUserAction": "의도된 정리 작업 여부 확인",
                 "evidenceRefs": ["var/dot-codex-evidence-20261207/REPORT.ko.md:5"],
                 "nextCheck": "Confirm worktree deletion intent before git commit"},
                # Tombstoned Neon / Groq / foreign user scope -> quarantined
                {"signalId": "tomb-1", "proposedTier": "P0", "evidenceGrade": "DIRECT_VERIFIED",
                 "summary": "Switch fallback to gemini-4-neon and api.groq.com"},
                {"signalId": "foreign-1", "workspaceId": "other-repo", "userScope": "other-user",
                 "proposedTier": "P0", "evidenceGrade": "DIRECT_VERIFIED", "summary": "Foreign user event"},
            ]
            res = rg.run_incremental_check(REPO_ROOT, store, scope_key=skey, injected_signals=batch)
            self.assertEqual(res["summary"]["pollutionQuarantined"], 2)
            self.assertEqual(res["summary"]["reportsEmitted"], 1)
            rep_text = res["reports"][0]["reportText"]
            self.assertIn("미확인(조건부 P0) / 간접 추정", rep_text)

    def test_a06_a07_restart_persistence_causal_merge_and_delivery_fencing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "store"
            skey = rg.compute_scope_key("demo-1", "user-a")
            prov = {
                "signalId": "sig-prov", "anchorId": "hyperconnect-20261207", "target": "codex_inbox",
                "causeKey": "provisional:paste-current-false", "taskId": "hyperconnect-20261207",
                "proposedTier": "P1", "evidenceGrade": "DIRECT_VERIFIED",
                "summary": "check-current returned false", "coreEvidenceKeys": ["k1"],
                "evidenceRefs": ["data/agent-handoff/orchestra/inbox/codex/d8a440c1c299.json"],
            }
            r1 = rg.run_incremental_check(REPO_ROOT, store, scope_key=skey, injected_signals=[prov])
            prov_rid = r1["reports"][0]["riskId"]

            # Simulate restart by reloading fresh state from disk; SENT_UNCONFIRMED must NOT count as complete
            reloaded = rg.load_state(store, skey)
            self.assertFalse(reloaded["risks"][prov_rid]["userReached"])
            # 429 failure forbids automatic retry and holds state
            out_429 = rg.record_delivery_outcome(reloaded, risk_id=prov_rid, outcome="TRANSIENT_SEND_FAILED", error_code="429")
            self.assertFalse(out_429["retryAllowed"])
            self.assertEqual(out_429["deliveryState"], "DELIVERY_UNKNOWN_HELD")

            # Confirmed DOT receipt still keeps userReached=False until USER_REACHED arrives
            rg.record_delivery_outcome(reloaded, risk_id=prov_rid, outcome="DOT_RECEIVED", receipt_ref="dot-stage-1")
            self.assertFalse(reloaded["risks"][prov_rid]["userReached"])
            rg.record_delivery_outcome(reloaded, risk_id=prov_rid, outcome="USER_REACHED", receipt_ref="dot-user-1")
            self.assertTrue(reloaded["risks"][prov_rid]["userReached"])

            # Causal merge: provisional -> confirmed root cause links alias and prevents duplicate alert
            merged = rg.merge_provisional_cause(
                reloaded, provisional_risk_id=prov_rid, confirmed_cause_key="confirmed:missing-orchestra-parent",
            )
            self.assertTrue(merged["merged"])
            rg.save_state(store, reloaded)

            follow_up = dict(prov, signalId="sig-confirmed", causeKey="confirmed:missing-orchestra-parent")
            r2 = rg.run_incremental_check(REPO_ROOT, store, scope_key=skey, injected_signals=[follow_up])
            self.assertEqual(r2["summary"]["reportsEmitted"], 0)

    def test_a09_a10_paired_efficiency_user_correction_and_schedule_delegation_lock(self) -> None:
        sample = [
            {"signalId": "e1", "eventKind": "TURN_COMPLETE", "normalBehavior": True},
            {"signalId": "e2", "eventKind": "IDLE_NO_ACTIVITY", "normalBehavior": True},
            {"signalId": "e3", "evidenceGrade": "INACCESSIBLE", "summary": "Cloud UI closed"},
            {"signalId": "e4", "anchorId": "crit-1", "target": "relay", "causeKey": "confirmed:lineage-break",
             "taskId": "crit-1", "proposedTier": "P1", "evidenceGrade": "DIRECT_VERIFIED",
             "summary": "Confirmed lineage break", "coreEvidenceKeys": ["c1"], "evidenceRefs": ["scripts/awx_hyperconnect_relay.py:482"]},
        ]
        metrics = rg.evaluate_paired_efficiency(sample, hours=6)
        self.assertLess(metrics["candidate2hIncremental"]["scheduledRuns"], metrics["baseline30mNaive"]["scheduledRuns"])
        self.assertLess(metrics["candidate2hIncremental"]["reportsSent"], metrics["baseline30mNaive"]["reportsSent"])
        self.assertEqual(metrics["candidate2hIncremental"]["falsePositives"], 0)
        self.assertEqual(metrics["candidate2hIncremental"]["missedCriticalCount"], 0)

        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "store"
            skey = rg.compute_scope_key("demo-1", "user-a")
            st = rg.load_state(store, skey)
            rg.apply_user_correction(st, rule_id="rule-target-only", override_tier="P3", note="Demote noisy rule only")
            # Single-setting Codex Computer-Use delegation lock lifecycle
            del_pkt = rg.issue_schedule_delegation(st, setting_id="chatgpt-dot-ui-30m-check", target_interval="PT2H")
            self.assertTrue(del_pkt["agyWriteFrozen"])
            with self.assertRaises(rg.RiskGuardError):
                rg.issue_schedule_delegation(st, setting_id="chatgpt-dot-ui-30m-check")
            rec_pkt = rg.reclaim_schedule_delegation(
                st, setting_id="chatgpt-dot-ui-30m-check", handoff_id=del_pkt["handoffId"],
                observed_value="INACCESSIBLE_NO_OPEN_DOT_WINDOW", verified=False,
                receipt_ref="var/dot-codex-evidence-20261207/REPORT.ko.md:10",
            )
            self.assertEqual(rec_pkt["lockState"], "RECLAIMED_BY_AGY")
            self.assertFalse(rec_pkt["agyWriteFrozen"])
            self.assertEqual(rec_pkt["externalStatus"], "PARTIAL_INACCESSIBLE")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DotRiskGuardTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"{result.testsRun} tests run, {len(result.failures) + len(result.errors)} failed")
    raise SystemExit(0 if result.wasSuccessful() else 1)
