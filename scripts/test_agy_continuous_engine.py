#!/usr/bin/env python3
"""Focused unit, integration, and adversarial counterexample tests for
Antigravity Continuous Main Orchestrator Engine and multi-agent reorganization patches.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import agy_continuous_engine as ace  # noqa: E402
import agy_fleet_hook as hook  # noqa: E402
import agy_fleet_mcp as mcp  # noqa: E402
import central_exec_coordinator as coord  # noqa: E402
from scripts.orch.dyn import bridges as dyn_bridges  # noqa: E402


class ContinuousEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "src").mkdir(parents=True, exist_ok=True)
        (self.root / "src" / "alpha.py").write_text("VALUE = 1\n", encoding="utf-8")
        (self.root / "src" / "beta.py").write_text("BETA = 'old'\n", encoding="utf-8")
        self.campaigns_root = self.root / "data" / "agent-handoff" / "agy-campaigns"
        self.store = ace.CampaignStore("camp-reorg-test", campaigns_root=self.campaigns_root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_init_multiwave_append_preserves_prior_wave_sha_contracts_and_blocks_bad_models(self) -> None:
        doc = ace.init_campaign(
            self.store,
            goal="Transition Antigravity to continuous multi-wave main orchestrator",
            acceptance=["All waves verified", "SOL-5 independent PASS"],
            initial_tasks=[
                {
                    "worker": "w1-audit",
                    "priority": 1,
                    "access": "read-only",
                    "goal": "Audit architecture bottlenecks",
                    "acceptance": ["emit bottleneck report"],
                },
                {
                    "worker": "w1-edit-alpha",
                    "priority": 0,
                    "access": "edit",
                    "allowed_paths": ["src/alpha.py"],
                    "after": ["w1-audit"],
                    "executionContracts": ["no_git_write"],
                    "goal": "Patch alpha module",
                    "acceptance": ["alpha unit test passes"],
                },
            ],
            repo_root=self.root,
        )
        self.assertEqual(doc["executionOwner"], "agy")
        self.assertEqual(doc["subDealer"], "codex")
        wave1_sha = doc["waves"][0]["planSha256"]
        wave1_file = self.store.dir / "waves" / "wave-1.plan.json"
        self.assertEqual(ace._sha256_bytes(wave1_file.read_bytes()), wave1_sha)

        # Append wave-2 with cross-wave after + on_finding + executionContracts
        doc2 = ace.append_followup_wave(
            self.store,
            "wave-2",
            [
                {
                    "worker": "w2-edit-beta",
                    "priority": 1,
                    "access": "edit",
                    "allowed_paths": ["src/beta.py"],
                    "after": ["w1-edit-alpha"],
                    "on_finding": {"from": "w1-audit", "code": "BETA_NEEDED"},
                    "executionContracts": ["focused_test_only"],
                    "goal": "Follow-up patch on beta",
                    "acceptance": ["beta unit test passes"],
                }
            ],
            reason="followup_wave_expansion",
            repo_root=self.root,
        )
        self.assertEqual(len(doc2["waves"]), 2)
        self.assertEqual(doc2["waves"][0]["planSha256"], wave1_sha)
        wave2_file = self.store.dir / "waves" / "wave-2.plan.json"
        wave2_plan = json.loads(wave2_file.read_text(encoding="utf-8"))
        t_row = wave2_plan["tasks"][0]
        self.assertEqual(t_row["crossWaveAfter"], ["w1-edit-alpha"])
        self.assertEqual(t_row["campaignFindingGate"], {"from": "w1-audit", "code": "BETA_NEEDED"})
        self.assertEqual(t_row["executionContracts"], ["focused_test_only"])

        # Producer-to-consumer check: devin_fleet_progress holds w2-edit-beta while cross-wave predecessors are unfinished,
        # AND recovers to READY on the exact same pinned wave-2.plan.json once w1-audit (with BETA_NEEDED) & w1-edit-alpha pass!
        import devin_fleet_orchestrate as dfo
        import devin_fleet_progress as dfp
        wave2_sha_before = ace._sha256_bytes(wave2_file.read_bytes())
        _, specs, deps, _ = dfp.load_plan(wave2_file, dfo, "fc-test")
        jobs = {name: {"stage": "READY", "worker": spec["worker"], "access": spec["access"], "allowed_paths": spec["allowed_paths"]} for name, spec in specs}
        self.assertFalse(dfp.ready(jobs["w2-edit-beta"], deps["w2-edit-beta"], jobs))
        self.assertEqual(jobs["w2-edit-beta"]["stage"], "DEPENDENCY_HOLD")

        ace.record_verification_outcome(self.store, "w1-audit", passed=True, evidence="audit:ok", finding_codes=["BETA_NEEDED"], repo_root=self.root)
        ace.record_verification_outcome(self.store, "w1-edit-alpha", passed=True, evidence="alpha:ok", repo_root=self.root)
        self.assertEqual(ace._sha256_bytes(wave2_file.read_bytes()), wave2_sha_before)
        with mock.patch.object(dfp, "REPO_ROOT", self.root), mock.patch.object(
            ace, "DEFAULT_CAMPAIGNS_ROOT", self.campaigns_root
        ):
            self.assertTrue(dfp.ready(jobs["w2-edit-beta"], deps["w2-edit-beta"], jobs))
        self.assertEqual(jobs["w2-edit-beta"]["stage"], "READY")

        # Same-wave edit conditioned on a finding from an active same-wave parent MUST stay held until parent emits finding
        ace.append_followup_wave(
            self.store,
            "wave-3-samewave-finding",
            [
                {
                    "worker": "w3-audit",
                    "priority": 0,
                    "access": "read-only",
                    "goal": "Same-wave audit",
                    "acceptance": ["ok"],
                },
                {
                    "worker": "w3-gated-edit",
                    "priority": 1,
                    "access": "edit",
                    "allowed_paths": ["src/beta.py"],
                    "on_finding": {"from": "w3-audit", "code": "NEED_BETA_FIX"},
                    "goal": "Edit beta only on finding",
                    "acceptance": ["ok"],
                },
            ],
            repo_root=self.root,
        )
        w3_file = self.store.dir / "waves" / "wave-3-samewave-finding.plan.json"
        _, specs3, deps3, _ = dfp.load_plan(w3_file, dfo, "fc-test3")
        jobs3 = {name: {"stage": "READY", "worker": spec["worker"], "access": spec["access"], "allowed_paths": spec["allowed_paths"]} for name, spec in specs3}
        jobs3["w3-audit"]["stage"] = "ACTIVE"
        with mock.patch.object(dfp, "REPO_ROOT", self.root), mock.patch.object(
            ace, "DEFAULT_CAMPAIGNS_ROOT", self.campaigns_root
        ):
            self.assertFalse(dfp.ready(jobs3["w3-gated-edit"], deps3["w3-gated-edit"], jobs3))
            jobs3["w3-audit"]["stage"] = "PASS"
            jobs3["w3-audit"]["findingCodes"] = ["NEED_BETA_FIX"]
            self.assertTrue(dfp.ready(jobs3["w3-gated-edit"], deps3["w3-gated-edit"], jobs3))
        self.assertEqual(jobs3["w3-gated-edit"]["stage"], "READY")

        # Cross-wave `on_failure` repair generated while predecessor is active: held while active, READY when predecessor FAILs!
        ace.append_followup_wave(
            self.store,
            "wave-4-pred",
            [{"worker": "w4-pred", "priority": 0, "access": "read-only", "goal": "Predecessor task in wave 4", "acceptance": ["ok"]}],
            repo_root=self.root,
        )
        ace.append_followup_wave(
            self.store,
            "wave-5-repair",
            [{"worker": "w5-repair", "priority": 0, "access": "read-only", "on_failure": ["w4-pred"], "goal": "Repair predecessor failure in wave 5", "acceptance": ["ok"]}],
            repo_root=self.root,
        )
        w5_file = self.store.dir / "waves" / "wave-5-repair.plan.json"
        _, specs5, deps5, _ = dfp.load_plan(w5_file, dfo, "fc-test5")
        jobs5 = {name: {"stage": "READY", "worker": spec["worker"], "access": spec["access"], "allowed_paths": spec["allowed_paths"]} for name, spec in specs5}
        with mock.patch.object(dfp, "REPO_ROOT", self.root), mock.patch.object(
            ace, "DEFAULT_CAMPAIGNS_ROOT", self.campaigns_root
        ):
            self.assertFalse(dfp.ready(jobs5["w5-repair"], deps5["w5-repair"], jobs5))
            self.assertEqual(jobs5["w5-repair"]["stage"], "DEPENDENCY_HOLD")
            ace.record_verification_outcome(self.store, "w4-pred", passed=False, evidence="boom", spawn_repair_on_fail=False, repo_root=self.root)
            self.assertTrue(dfp.ready(jobs5["w5-repair"], deps5["w5-repair"], jobs5))
        self.assertEqual(jobs5["w5-repair"]["stage"], "READY")

        # Unrelated campaign with identical task names MUST be rejected by campaign identity binding!
        other_store = ace.CampaignStore("other-unrelated-camp", campaigns_root=self.campaigns_root)
        ace.init_campaign(
            other_store,
            goal="Unrelated campaign",
            acceptance=["ok"],
            initial_tasks=[{"worker": "w4-pred", "priority": 0, "access": "read-only", "goal": "Same worker name in unrelated campaign", "acceptance": ["ok"]}],
            repo_root=self.root,
        )
        ace.record_verification_outcome(other_store, "w4-pred", passed=False, evidence="other-boom", spawn_repair_on_fail=False, repo_root=self.root)
        tampered_doc = json.loads(w5_file.read_text(encoding="utf-8"))
        tampered_doc["campaignStatePath"] = str(other_store.state_path)
        _, bad_deps, _ = dfp.normalize_plan(tampered_doc, dfo, "fc-tamper")
        bad_jobs = {"w5-repair": {"stage": "READY", "worker": "fc-tamper-w5-repair", "access": "read-only", "allowed_paths": []}}
        with mock.patch.object(dfp, "REPO_ROOT", self.root), mock.patch.object(
            ace, "DEFAULT_CAMPAIGNS_ROOT", self.campaigns_root
        ):
            self.assertFalse(dfp.ready(bad_jobs["w5-repair"], bad_deps["w5-repair"], bad_jobs))
        self.assertEqual(bad_jobs["w5-repair"]["stage"], "DEPENDENCY_HOLD")

        # Unpinned normalize_plan (missing plan_sha256) MUST fail closed even on the matching campaign!
        valid_w5_doc = json.loads(w5_file.read_text(encoding="utf-8"))
        _, unpinned_deps, _ = dfp.normalize_plan(valid_w5_doc, dfo, "fc-unpinned")
        unpinned_jobs = {"w5-repair": {"stage": "READY", "worker": "fc-unpinned-w5-repair", "access": "read-only", "allowed_paths": []}}
        with mock.patch.object(dfp, "REPO_ROOT", self.root), mock.patch.object(
            ace, "DEFAULT_CAMPAIGNS_ROOT", self.campaigns_root
        ):
            self.assertFalse(dfp.ready(unpinned_jobs["w5-repair"], unpinned_deps["w5-repair"], unpinned_jobs))
        self.assertEqual(unpinned_jobs["w5-repair"]["stage"], "DEPENDENCY_HOLD")

        # Readiness metadata `crossWaveUnsatisfied` without a typed edge MUST NOT synthesize a `crosswave:after` predicate!
        meta_only_doc = {
            "schema": "devin-fleet-plan/v1",
            "tasks": [
                {
                    "worker": "m1-meta-only",
                    "priority": 1,
                    "access": "read-only",
                    "crossWaveUnsatisfied": ["ghost-untyped"],
                    "goal": "Metadata only without typed cross-wave edge",
                    "acceptance": ["ok"],
                }
            ],
        }
        _, meta_deps, _ = dfp.normalize_plan(meta_only_doc, dfo, "fc-meta")
        self.assertEqual(dict(meta_deps["m1-meta-only"]), {})

        # Paid / Ultrafast / Cloud models must be hard-blocked
        with self.assertRaisesRegex(ValueError, "blocked-paid-or-ultrafast-model"):
            ace.append_followup_wave(
                self.store,
                "wave-bad-billing",
                [
                    {
                        "worker": "bad-lightning",
                        "access": "read-only",
                        "model": "swe-2-1-max-lightning",
                        "goal": "Should fail billing guard",
                        "acceptance": ["never"],
                    }
                ],
                repo_root=self.root,
            )

        # Concurrent overlapping writers in same wave without ordering edge must be rejected
        with self.assertRaisesRegex(ValueError, "concurrent-wave-edit-overlap"):
            ace.append_followup_wave(
                self.store,
                "wave-overlap",
                [
                    {
                        "worker": "ov-a",
                        "access": "edit",
                        "allowed_paths": ["src/alpha.py"],
                        "goal": "Edit alpha A",
                        "acceptance": ["ok"],
                    },
                    {
                        "worker": "ov-b",
                        "access": "edit",
                        "allowed_paths": ["src/alpha.py"],
                        "goal": "Edit alpha B concurrently",
                        "acceptance": ["ok"],
                    },
                ],
                repo_root=self.root,
            )

    def test_dag_repair_unblocks_downstream_child_and_explicit_dealer_honors_admission_gate(self) -> None:
        doc = ace.init_campaign(
            self.store,
            goal="Verify repair unblock and explicit dealer admission gate",
            acceptance=["complete"],
            initial_tasks=[
                {
                    "worker": "t-parent",
                    "priority": 0,
                    "access": "edit",
                    "allowed_paths": ["src/alpha.py"],
                    "dealer": "devin",
                    "goal": "Implement alpha",
                    "acceptance": ["alpha ok"],
                },
                {
                    "worker": "t-downstream",
                    "priority": 1,
                    "access": "edit",
                    "allowed_paths": ["src/beta.py"],
                    "after": ["t-parent"],
                    "goal": "Downstream beta after alpha",
                    "acceptance": ["beta ok"],
                },
            ],
            repo_root=self.root,
        )
        # Explicit dealer="devin" MUST NOT bypass closed Devin admission (slots=0 or free_policy_ok=False)
        routed_closed = ace.route_agent_specialty(
            doc["tasks"]["t-parent"], devin_effective_slots=0, free_policy_ok=False
        )
        self.assertNotEqual(routed_closed["dealer"], "devin")
        self.assertEqual(routed_closed["dealer"], "sol-3")

        # Fail t-parent -> spawns fix-t-parent (`on_failure: ["t-parent"]`), t-downstream stays on DEPENDENCY_HOLD
        fail_res = ace.record_verification_outcome(
            self.store, "t-parent", passed=False, evidence="AssertionError: alpha failed", repo_root=self.root
        )
        self.assertEqual(fail_res["remediationSpawned"], "fix-t-parent")
        mid_doc = self.store.load()
        self.assertEqual(mid_doc["tasks"]["t-downstream"]["stage"], "DEPENDENCY_HOLD")

        # Pass fix-t-parent -> t-downstream MUST automatically unblock to READY!
        ace.record_verification_outcome(
            self.store, "fix-t-parent", passed=True, evidence="Repair verified", repo_root=self.root
        )
        after_repair = self.store.load()
        self.assertEqual(after_repair["tasks"]["t-downstream"]["stage"], "READY")

    def test_canonical_provider_stops_live_429_pid_hold_and_partial_reuse(self) -> None:
        doc = ace.init_campaign(
            self.store,
            goal="Canonical provider stops & partial reuse",
            acceptance=["done"],
            initial_tasks=[
                {
                    "worker": "t-work",
                    "priority": 0,
                    "access": "edit",
                    "allowed_paths": ["src/alpha.py"],
                    "goal": "Patch alpha",
                    "acceptance": ["check-1", "check-2"],
                }
            ],
            repo_root=self.root,
        )
        task = doc["tasks"]["t-work"]

        # 1. Canonical underscore provider_http_401 / 403 / 429 & statusCode=429 MUST NEVER allow retry or spawn repair
        for stop_obs in (
            {"reason": "provider_http_401"},
            {"reason": "provider_http_403"},
            {"reason": "provider_http_429"},
            {"statusCode": 429, "reason": "upstream_throttled"},
        ):
            res = ace.record_verification_outcome(
                self.store,
                "t-work",
                passed=False,
                evidence=str(stop_obs.get("reason") or "stop"),
                observation=stop_obs,
                spawn_repair_on_fail=True,
                repo_root=self.root,
            )
            self.assertNotIn("remediationSpawned", res)
            self.assertFalse(res["diagnosis"]["retryAllowed"])

        # 2. Critical 429 while original PID is ALIVE must keep stage=ACCESS_HOLD (not READY in reprioritize)
        reloaded = self.store.load()
        t_live429 = reloaded["tasks"]["t-work"]
        t_live429["basePriority"] = 0
        d_live429 = ace.classify_and_recover_failure(
            t_live429, {"reason": "provider_http_429", "pid": 43210}, pid_alive_fn=lambda _: True
        )
        self.assertEqual(d_live429["failureClass"], "PROVIDER_RATE_LIMIT")
        self.assertEqual(d_live429["leaseDisposition"], "PRESERVE_OWNER")
        self.assertEqual(t_live429["stage"], "ACCESS_HOLD")
        ready_after = ace.reprioritize_tasks(reloaded)
        self.assertEqual(ready_after, [])

        # 3. Partial check preservation & hash-change invalidation
        reuse1 = ace.preserve_and_reuse_partial(
            task,
            observed_checks=[{"check": "check-1", "result": "PASS", "evidence": "unit_test_1:ok"}],
            repo_root=self.root,
        )
        self.assertEqual(reuse1["reusedCount"], 1)
        (self.root / "src" / "alpha.py").write_text("VALUE = 2\n", encoding="utf-8")
        reuse2 = ace.preserve_and_reuse_partial(task, observed_checks=[], repo_root=self.root)
        self.assertEqual(reuse2["reusedCount"], 0)

    def test_codex_subdealer_pending_vs_verified_and_incomplete_lease_fail_closed(self) -> None:
        ace.init_campaign(
            self.store,
            goal="Mutual amplification with Codex Desktop Sub-Dealer",
            acceptance=["all green"],
            initial_tasks=[
                {
                    "worker": "t-alpha",
                    "priority": 1,
                    "access": "edit",
                    "allowed_paths": ["src/alpha.py"],
                    "goal": "Refactor alpha",
                    "acceptance": ["alpha passes"],
                },
                {
                    "worker": "t-beta",
                    "priority": 1,
                    "access": "edit",
                    "allowed_paths": ["src/beta.py"],
                    "goal": "Fix tricky beta edge case " + ("detail " * 80),
                    "acceptance": ["beta passes"],
                },
            ],
            repo_root=self.root,
        )
        ace.record_verification_outcome(
            self.store, "t-beta", passed=False, evidence="AssertionError in beta", spawn_repair_on_fail=False, repo_root=self.root
        )

        # 1. Pending Codex ticket + changed hash MUST NOT prematurely resolve failed task
        (self.root / "src" / "beta.py").write_text("BETA = 'pending_unverified_edit'\n", encoding="utf-8")
        pending_sha = hashlib.sha256((self.root / "src" / "beta.py").read_bytes()).hexdigest()
        ace.absorb_codex_deltas(
            self.store,
            repo_root=self.root,
            lease_inventory={
                "claims": [
                    {
                        "agent": "codex-desktop",
                        "taskId": "codex-live-user-edit",
                        "leaseLifecycle": "live",
                        "released": False,
                        "targets": ["src/alpha.py"],
                    }
                ]
            },
            coord_status={
                "verifyQueue": [
                    {
                        "id": "vq-pending-1",
                        "worker": "codex-subdealer",
                        "state": "pending",
                        "paths": ["src/beta.py"],
                        "postimages": {"src/beta.py": pending_sha},
                    }
                ]
            },
        )
        after_pending = self.store.load()
        self.assertEqual(after_pending["tasks"]["t-alpha"]["stage"], "DEFERRED_LIVE_CODEX")
        self.assertEqual(after_pending["tasks"]["t-beta"]["stage"], "FAIL")

        # 2. Simulated lease-inventory timeout / incomplete response MUST preserve existing fence AND hold unseen edit paths
        (self.root / "src" / "unseen.py").write_text("U = 1\n", encoding="utf-8")
        ace.append_followup_wave(
            self.store,
            "wave-unseen",
            [
                {
                    "worker": "t-unseen",
                    "priority": 1,
                    "access": "edit",
                    "allowed_paths": ["src/unseen.py"],
                    "goal": "Edit unseen path",
                    "acceptance": ["unseen ok"],
                }
            ],
            repo_root=self.root,
        )
        ace.absorb_codex_deltas(
            self.store,
            repo_root=self.root,
            lease_inventory={},  # missing 'claims' list -> incomplete
            coord_status={"activeClaims": [{"worker": "codex-central-worker", "paths": ["src/gamma.py"]}]},
        )
        after_timeout = self.store.load()
        self.assertFalse(after_timeout["leaseInventoryComplete"])
        self.assertIn("src/alpha.py", after_timeout["protectedCodexPaths"])
        self.assertIn("src/gamma.py", after_timeout["protectedCodexPaths"])
        self.assertEqual(after_timeout["tasks"]["t-unseen"]["stage"], "DEFERRED_INCOMPLETE_LEASE_INVENTORY")

        # 3. The matching workspace ticket verifies the bytes but cannot satisfy campaign acceptance.
        matching = {
            "id": "vq-pending-1",
            "worker": "codex-subdealer",
            "state": "verified",
            "paths": ["src/beta.py"],
            "postimages": {"src/beta.py": pending_sha},
            "resolvedAt": "2026-12-13T01:00:00+00:00",
        }
        ace.absorb_codex_deltas(
            self.store,
            repo_root=self.root,
            lease_inventory={"claims": []},
            coord_status={"verifyQueue": [matching]},
        )
        after_verified = self.store.load()
        self.assertEqual(after_verified["tasks"]["t-beta"]["stage"], "FAIL")
        self.assertEqual(after_verified["tasks"]["t-beta"]["remainingAcceptance"], ["beta passes"])
        self.assertEqual(after_verified["baselineHashes"]["src/beta.py"], pending_sha)
        delta = next(row for row in after_verified["absorbedCodexDeltas"] if row["path"] == "src/beta.py")
        self.assertEqual(delta["verifiedTicketId"], matching["id"])
        self.assertEqual(after_verified["tasks"]["t-unseen"]["stage"], "READY")
        result = ace.record_verification_outcome(
            self.store, "t-beta", passed=True, evidence="beta passes", repo_root=self.root
        )
        self.assertEqual(result["stage"], "PASS")

    def test_codex_postimage_selection_uses_latest_live_matching_ticket(self) -> None:
        ace.init_campaign(
            self.store, goal="Verify scoped postimage selection", acceptance=["alpha passes"], repo_root=self.root,
            initial_tasks=[{
                "worker": "t-alpha", "access": "edit", "allowed_paths": ["src/alpha.py"],
                "goal": "Verify alpha", "acceptance": ["alpha passes"],
            }],
        )
        original_bytes = (self.store.dir / "campaign.json").read_bytes()
        target = self.root / "src" / "alpha.py"
        target.write_text("ALPHA = 'changed'\n", encoding="utf-8")
        path = "src/alpha.py"
        sha = hashlib.sha256(target.read_bytes()).hexdigest()
        latest = {
            "id": "vq-live-new", "worker": "codex-subdealer", "state": "verified", "paths": [path],
            "postimages": {path: sha}, "resolvedAt": "2026-12-13T01:00:00+00:00",
        }
        older = {**latest, "id": "vq-live-old", "resolvedAt": "2026-12-13T00:00:00+00:00"}
        stale = {**latest, "id": "vq-stale", "postimages": {path: "0" * 64}}
        for queue in ([latest, older, stale], [stale, older, latest]):
            with self.subTest(queue=[item["id"] for item in queue]):
                self.store.save(json.loads(original_bytes))
                result = ace.absorb_codex_deltas(
                    self.store, repo_root=self.root, lease_inventory={"claims": []}, coord_status={"verifyQueue": queue}
                )
                self.assertEqual(result["absorbedDeltas"][0]["verifiedTicketId"], latest["id"])

    def test_rollback_cas_null_postimage_secret_block_and_abort_reporting(self) -> None:
        ace.init_campaign(self.store, goal="Atomic patch rollback", acceptance=["verified"], repo_root=self.root)
        target = self.root / "src" / "alpha.py"
        new_file = self.root / "src" / "created_temp.py"
        orig_bytes = target.read_bytes()

        # 0. Secret path must be rejected BEFORE any preimage snapshot copy
        (self.root / ".env.local").write_text("SECRET=1\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "forbidden-secret-or-protected-path"):
            ace.begin_patch_unit(self.store, "unit-secret", [".env.local"], repo_root=self.root)

        # Empty verify_commands must be rejected
        ace.begin_patch_unit(self.store, "unit-empty-cmd", ["src/alpha.py"], repo_root=self.root)
        with self.assertRaisesRegex(ValueError, "nonempty-verify-commands-required"):
            ace.verify_or_rollback_patch_unit(self.store, "unit-empty-cmd", [], repo_root=self.root)

        # Rollback without recorded apply-time postimages must abort safely
        rb_missing = ace.rollback_patch_unit(self.store, "unit-empty-cmd", repo_root=self.root)
        self.assertFalse(rb_missing["ok"])
        self.assertEqual(rb_missing["status"], "ROLLBACK_ABORTED_MISSING_POSTIMAGE")

        # 1. Expected None postimage (`created_temp.py` absent at apply), then foreign writer creates `created_temp.py`:
        # Rollback MUST abort and MUST NOT unlink the foreign writer's file!
        ace.begin_patch_unit(self.store, "unit-null-cas", ["src/created_temp.py"], repo_root=self.root)
        ace.record_patch_applied(self.store, "unit-null-cas", repo_root=self.root)  # records None for created_temp.py
        new_file.write_text("FOREIGN_WRITER_CONTENT = 1\n", encoding="utf-8")
        rb_null = ace.rollback_patch_unit(self.store, "unit-null-cas", repo_root=self.root)
        self.assertFalse(rb_null["ok"])
        self.assertEqual(rb_null["status"], "ROLLBACK_ABORTED_FOREIGN_EDIT")
        self.assertTrue(new_file.is_file())
        new_file.unlink()

        # Verify without recorded apply-time postimage holds BEFORE running checks or rollback
        hold_missing = ace.verify_or_rollback_patch_unit(
            self.store,
            "unit-empty-cmd",
            [[sys.executable, "-B", "-c", "import sys; sys.exit(1)"]],
            repo_root=self.root,
        )
        self.assertFalse(hold_missing["ok"])
        self.assertEqual(hold_missing["verdict"], "VERIFY_HOLD_MISSING_APPLIED_POSTIMAGE")

        # Incomplete explicit map MUST NOT poison `appliedRecorded` (subsequent `record_patch_applied` succeeds!)
        ace.begin_patch_unit(self.store, "unit-incomplete-exp", ["src/alpha.py", "src/beta.py"], repo_root=self.root)
        inc_res = ace.verify_or_rollback_patch_unit(
            self.store,
            "unit-incomplete-exp",
            [[sys.executable, "-B", "-c", "import sys; sys.exit(0)"]],
            expected_postimages={"src/alpha.py": hashlib.sha256(target.read_bytes()).hexdigest()},
            repo_root=self.root,
        )
        self.assertFalse(inc_res["ok"])
        self.assertEqual(inc_res["verdict"], "VERIFY_HOLD_MISSING_APPLIED_POSTIMAGE")
        rec_after_inc = ace.record_patch_applied(self.store, "unit-incomplete-exp", repo_root=self.root)
        self.assertEqual(set(rec_after_inc.keys()), {"src/alpha.py", "src/beta.py"})

        # Direct rollback with NO saved map and a caller-supplied matching hash on a foreign-created file MUST abort!
        ace.begin_patch_unit(self.store, "unit-no-saved-forged", ["src/created_temp.py"], repo_root=self.root)
        new_file.write_text("FOREIGN_CREATED_WITHOUT_SAVED_MAP = 1\n", encoding="utf-8")
        forged_matching_sha = hashlib.sha256(new_file.read_bytes()).hexdigest()
        rb_no_saved = ace.rollback_patch_unit(
            self.store,
            "unit-no-saved-forged",
            expected_postimages={"src/created_temp.py": forged_matching_sha},
            repo_root=self.root,
        )
        self.assertFalse(rb_no_saved["ok"])
        self.assertEqual(rb_no_saved["status"], "ROLLBACK_ABORTED_MISSING_POSTIMAGE")
        self.assertTrue(new_file.is_file())
        new_file.unlink()

        # Direct rollback with an explicit map that conflicts with saved map MUST abort before unlink!
        ace.begin_patch_unit(self.store, "unit-conflict-rb", ["src/created_temp.py"], repo_root=self.root)
        ace.record_patch_applied(self.store, "unit-conflict-rb", repo_root=self.root)  # saved None
        new_file.write_text("FOREIGN_FILE_PROTECTED = 1\n", encoding="utf-8")
        forged_sha = hashlib.sha256(new_file.read_bytes()).hexdigest()
        rb_conflict = ace.rollback_patch_unit(
            self.store,
            "unit-conflict-rb",
            expected_postimages={"src/created_temp.py": forged_sha},
            repo_root=self.root,
        )
        self.assertFalse(rb_conflict["ok"])
        self.assertEqual(rb_conflict["status"], "ROLLBACK_ABORTED_POSTIMAGE_MISMATCH")
        self.assertTrue(new_file.is_file())
        new_file.unlink()

        # Foreign write AFTER record_patch_applied and BEFORE verify_or_rollback_patch_unit MUST hold without unlinking foreign file
        ace.begin_patch_unit(self.store, "unit-preverify-drift", ["src/created_temp.py"], repo_root=self.root)
        ace.record_patch_applied(self.store, "unit-preverify-drift", repo_root=self.root)
        new_file.write_text("FOREIGN_BEFORE_VERIFY = 1\n", encoding="utf-8")
        pre_drift = ace.verify_or_rollback_patch_unit(
            self.store,
            "unit-preverify-drift",
            [[sys.executable, "-B", "-c", "import sys; sys.exit(1)"]],
            repo_root=self.root,
        )
        self.assertFalse(pre_drift["ok"])
        self.assertEqual(pre_drift["verdict"], "VERIFY_HOLD_PREVERIFY_FOREIGN_EDIT")
        self.assertTrue(new_file.is_file())
        new_file.unlink()

        # 2. Failing verification with clean recorded postimage rolls back modified file AND removes newly created file
        ace.begin_patch_unit(self.store, "unit-fail", ["src/alpha.py", "src/created_temp.py"], repo_root=self.root)
        target.write_text("VALUE = 'broken'\n", encoding="utf-8")
        new_file.write_text("TEMP = True\n", encoding="utf-8")
        ace.record_patch_applied(self.store, "unit-fail", repo_root=self.root)
        res_fail = ace.verify_or_rollback_patch_unit(
            self.store,
            "unit-fail",
            [[sys.executable, "-B", "-c", "import sys; sys.exit(1)"]],
            repo_root=self.root,
        )
        self.assertFalse(res_fail["ok"])
        self.assertEqual(res_fail["verdict"], "ROLLED_BACK_ON_VERIFY_FAIL")
        self.assertEqual(target.read_bytes(), orig_bytes)
        self.assertFalse(new_file.exists())

        # 3. Failing verification when a concurrent foreign edit happens mid-verify reports ROLLBACK_ABORTED_FOREIGN_EDIT
        ace.begin_patch_unit(self.store, "unit-fenced", ["src/alpha.py"], repo_root=self.root)
        target.write_text("VALUE = 'fenced_edit'\n", encoding="utf-8")
        ace.record_patch_applied(self.store, "unit-fenced", repo_root=self.root)
        res_abort = ace.verify_or_rollback_patch_unit(
            self.store,
            "unit-fenced",
            [[
                sys.executable,
                "-B",
                "-c",
                "import pathlib, sys; pathlib.Path('src/alpha.py').write_text('FOREIGN_MID_VERIFY\\n'); sys.exit(1)",
            ]],
            repo_root=self.root,
        )
        self.assertFalse(res_abort["ok"])
        self.assertEqual(res_abort["verdict"], "ROLLBACK_ABORTED_FOREIGN_EDIT")
        self.assertEqual(target.read_text(encoding="utf-8"), "FOREIGN_MID_VERIFY\n")
        target.write_bytes(orig_bytes)

    def test_card_wire_cap_skipped_guard_and_receipt_proven_termination(self) -> None:
        huge_acc = "Acceptance criterion " + ("X" * 900)
        ace.init_campaign(
            self.store,
            goal="End-to-end receipt-proven termination",
            acceptance=[huge_acc, huge_acc + "-2", huge_acc + "-3", huge_acc + "-4"],
            initial_tasks=[
                {
                    "worker": "w1-root",
                    "priority": 1,
                    "access": "read-only",
                    "goal": "Initial check",
                    "acceptance": ["ok"],
                },
                {
                    "worker": "w1-cond",
                    "priority": 1,
                    "access": "read-only",
                    "after": ["w1-root"],
                    "on_finding": {"from": "w1-root", "code": "NEVER"},
                    "goal": "Conditional skipped task",
                    "acceptance": ["ok"],
                },
            ],
            repo_root=self.root,
        )
        doc = self.store.load()
        card = ace.build_wave_compaction_card(doc, now_epoch=time.time() + 60)
        self.assertFalse(card["driftDetected"])
        self.assertLessEqual(len(json.dumps(card, ensure_ascii=False).encode("utf-8")), ace.MAX_WIRE_BRIEF_BYTES)

        # Synthetic all-SKIPPED campaign must NOT complete even with SOL-5 PASS
        doc_skip = self.store.load()
        for t in doc_skip["tasks"].values():
            t["stage"] = "SKIPPED"
        doc_skip["solRoles"]["sol-5"]["status"] = "PASS"
        self.assertEqual(ace.evaluate_termination_gate(doc_skip)["status"], "NO_VERIFIED_WORK")

        # Real verified task + bare SOL-5 PASS without bound receipt must block at AWAITING_SOL5_RECEIPT_PROVENANCE
        ace.record_verification_outcome(
            self.store, "w1-root", passed=True, evidence="verified:w1-root", finding_codes=["CLEAN"], repo_root=self.root
        )
        doc_bare = self.store.load()
        doc_bare["solRoles"]["sol-5"]["status"] = "PASS"
        self.store.save(doc_bare)
        self.assertEqual(
            ace.evaluate_termination_gate(self.store.load(), repo_root=self.root)["status"],
            "AWAITING_SOL5_RECEIPT_PROVENANCE",
        )

        # Missing overall verdict, styled FAIL, and conflicting verdicts MUST all be rejected by canonical validator
        art_rel = "src/sol5_verdict.md"
        for bad_md in (
            "Thread: 01a24625-6fa0-72e1-a591-e8cb8d1048ab\n1. PASS — subcheck passed without overall header\n",
            "Thread: 01a24625-6fa0-72e1-a591-e8cb8d1048ab\n1. PASS — check\n## 1. **Overall Verdict** — **FAIL**\n",
            "Thread: 01a24625-6fa0-72e1-a591-e8cb8d1048ab\n## 1. Overall Verdict: PASS\n| #1 | FAIL | broken |\n",
            "Thread: 01a24625-6fa0-72e1-a591-e8cb8d1048ab-longer\n## 1. Overall Verdict: PASS\n",
            "Thread: 99999999-aaaa-bbbb-cccc-ddddeeeeffff\nPrior mention 01a24625-6fa0-72e1-a591-e8cb8d1048ab\n## 1. Overall Verdict: PASS\n",
            "Thread: 01a24625-6fa0-72e1-a591-e8cb8d1048ab\n## 1. Overall Verdict — PASS\nVerdict - FAIL\n",
            "Thread: 01a24625-6fa0-72e1-a591-e8cb8_d1048ab\n## 1. Overall Verdict — PASS\n",
            "Thread: 01a24625-6fa0-72e1-a591-e8cb8d1048ab\nThread:\n## 1. Overall Verdict — PASS\n",
            "[CODEX SOL 6.2 RESUME SUCCESS] Thread: 01a24625-6fa0-72e1-a591-e8cb8d1048ab Session: run-1 Thread: other\n## 1. Overall Verdict — PASS\n",
            "[CODEX SOL 6.2 RESUME SUCCESS] Thread: 01a24625-6fa0-72e1-a591-e8cb8d1048ab Session: run-1 Thread:\n## 1. Overall Verdict — PASS\n",
            "Thread: 01a24625-6fa0-72e1-a591-e8cb8d1048ab\n## 1. Overall Verdict — PASS\nReviewer Thread ID -",
        ):
            (self.root / art_rel).write_text(bad_md, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "sol5-artifact-invalid"):
                ace.record_sol_role_receipt(
                    self.store,
                    "sol-5",
                    status="PASS",
                    thread_id="01a24625-6fa0-72e1-a591-e8cb8d1048ab",
                    artifact_path=art_rel,
                    repo_root=self.root,
                )

        # Exact matching reviewer ID containing an underscore MUST be accepted by validate_sol5_verdict_bytes
        ok_u, _, _ = ace.validate_sol5_verdict_bytes(
            b"Reviewer Thread: `fixture_thread_01`\n## 1. Overall Verdict: PASS\n",
            "fixture_thread_01",
        )
        self.assertTrue(ok_u)
        bad_u, _, _ = ace.validate_sol5_verdict_bytes(
            b"Reviewer Thread: fixt_ure-thread\n## 1. Overall Verdict: PASS\n",
            "fixture-thread",
        )
        self.assertFalse(bad_u)

        # Bind unambiguous canonical SOL-5 PASS artifact receipt -> COMPLETED_VERIFIED!
        (self.root / art_rel).write_text(
            "# SOL-5 Review (Thread: 01a24625-6fa0-72e1-a591-e8cb8d1048ab)\n## 1. Overall Verdict — `PASS`\n",
            encoding="utf-8",
        )
        ace.record_sol_role_receipt(
            self.store,
            "sol-5",
            status="PASS",
            thread_id="01a24625-6fa0-72e1-a591-e8cb8d1048ab",
            artifact_path=art_rel,
            repo_root=self.root,
        )
        final_gate = ace.evaluate_termination_gate(self.store.load(), repo_root=self.root)
        self.assertTrue(final_gate["terminate"])
        self.assertEqual(final_gate["status"], "COMPLETED_VERIFIED")

        # Verify MCP `agy_fleet_pulse("campaign:...")` accepts valid ID and rejects path traversal
        with mock.patch.object(ace, "DEFAULT_CAMPAIGNS_ROOT", self.campaigns_root), mock.patch.object(
            ace, "REPO_ROOT", self.root
        ):
            pulse = mcp.agy_fleet_pulse(manifest_path="campaign:camp-reorg-test")
            bad_pulse = mcp.agy_fleet_pulse(manifest_path=f"campaign:{self.store.state_path}")
        self.assertTrue(pulse["ok"])
        self.assertFalse(bad_pulse["ok"])
        self.assertEqual(bad_pulse["error"], "invalid_campaign_selector")

        # Deleting the SOL-5 artifact on disk must block completion (`AWAITING_SOL5_RECEIPT_PROVENANCE`)
        (self.root / art_rel).unlink()
        self.assertEqual(
            ace.evaluate_termination_gate(self.store.load(), repo_root=self.root)["status"],
            "AWAITING_SOL5_RECEIPT_PROVENANCE",
        )


class CoordinatorAndHookIntegrationTests(unittest.TestCase):
    def test_bind_delegated_edit_run_rejects_expired_claim_and_surfaces_reconcile_hold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp) / "coord"
            cstore = coord.Store(store_dir)
            claim_args = coord.build_parser().parse_args([
                "claim-edit",
                "--store", str(store_dir),
                "--worker", "fc-test-w1",
                "--path", "scripts/agy_fleet_mcp.py",
                "--ttl-sec", "600",
            ])
            body, code = coord.cmd_claim_edit(cstore, claim_args)
            self.assertEqual(code, 0)
            claim_obj = body["claim"]
            gen = claim_obj["generation"]

            # Exact match while live binds runId cleanly and preserves generation
            row_ok = {"delegated": True, "run_id": "20261205-native-devin-run-01", "claim": claim_obj}
            coord.apply_delegated_run_bind(row_ok, store_dir, "fc-test-w1", ["scripts/agy_fleet_mcp.py"], claim_obj)
            self.assertTrue(row_ok["delegated"])
            self.assertEqual(row_ok["claim"]["runId"], "20261205-native-devin-run-01")
            self.assertEqual(row_ok["claim"]["generation"], gen)

            # Expired unbound claim MUST be rejected and surface RECONCILE_HOLD
            claim2_args = coord.build_parser().parse_args([
                "claim-edit",
                "--store", str(store_dir),
                "--worker", "fc-test-expired",
                "--path", "scripts/orchestra_signal.py",
                "--ttl-sec", "60",
            ])
            body2, _ = coord.cmd_claim_edit(cstore, claim2_args)
            doc = cstore.load()
            for c in doc["claims"]:
                if c["worker"] == "fc-test-expired":
                    c["expiresAt"] = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
            cstore.save(doc)

            row_exp = {"delegated": True, "run_id": "20261205-native-devin-run-02", "claim": body2["claim"]}
            coord.apply_delegated_run_bind(
                row_exp, store_dir, "fc-test-expired", ["scripts/orchestra_signal.py"], body2["claim"]
            )
            self.assertFalse(row_exp["delegated"])
            self.assertTrue(row_exp["bindHold"])
            self.assertEqual(row_exp["state"], "RECONCILE_HOLD")

            # Missing coordinator state.json on a real claim contract MUST also surface RECONCILE_HOLD
            row_missing_store = {"delegated": True, "run_id": "20261205-native-devin-run-03", "claim": claim_obj}
            coord.apply_delegated_run_bind(
                row_missing_store, Path(tmp) / "missing-coord", "fc-test-w1", ["scripts/agy_fleet_mcp.py"], claim_obj
            )
            self.assertFalse(row_missing_store["delegated"])
            self.assertTrue(row_missing_store["bindHold"])
            self.assertEqual(row_missing_store["state"], "RECONCILE_HOLD")

    def test_agy_hook_concurrent_atomic_dedupe_and_mcp_owner_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            ev = {
                "conversationId": "04dd435b-2be2-4218-9bc1-3ad0db5bb2dc",
                "invocationNum": 7,
                "lastUserInput": "simultaneous hook race test",
                "workspacePaths": [str(tmp_root)],
            }
            barrier = threading.Barrier(4)

            def fire_once(_: int) -> bool:
                barrier.wait(timeout=5)
                return hook._cli_prehook_duplicate(tmp_root, ev, ttl_sec=3.0)

            with ThreadPoolExecutor(max_workers=4) as pool:
                outcomes = list(pool.map(fire_once, range(4)))
            # Exactly ONE concurrent hook wins O_CREAT|O_EXCL (False = not duplicate); 3 are suppressed (True)
            self.assertEqual(outcomes.count(False), 1)
            self.assertEqual(outcomes.count(True), 3)

        # Invalid execution_owner and legacy non-progress execution_owner must fail explicitly
        bad_owner = mcp.agy_fleet_launch(
            plan_path="data/agent-handoff/devin-fleet/agy-main-reorg-20261205.plan.json",
            manifest_path="data/agent-handoff/devin-fleet/agy-main-reorg-20261205.fleet-progress.json",
            execution_owner="unknown-owner",
        )
        self.assertFalse(bad_owner["ok"])
        self.assertEqual(bad_owner["reason"], "invalid-execution-owner")

        legacy_owner = mcp.agy_fleet_launch(
            plan_path="data/agent-handoff/devin-fleet/agy-main-reorg-20261205.plan.json",
            manifest_path="data/agent-handoff/devin-fleet/legacy-non-progress.json",
            execution_owner="agy",
        )
        self.assertFalse(legacy_owner["ok"])
        self.assertEqual(legacy_owner["reason"], "context-recovery-requires-progress-manifest")

    def test_dyn_bridges_jev_off_skips_jev_wire_import(self) -> None:
        sys.modules.pop("scripts.orch.dyn.jev_wire", None)
        out = dyn_bridges.enhance_fleet_validation(
            [{"worker": "w1", "access": "read-only", "goal": "Audit", "acceptance": ["ok"]}],
            jev_mode="off",
        )
        self.assertEqual(out["jev_mode"], "off")
        self.assertNotIn("scripts.orch.dyn.jev_wire", sys.modules)

    def test_v2_claims_omitted_released_only_and_fleet_accounting_disaggregation(self) -> None:
        # 1. `claimsOmitted` of released claims MUST NOT mark inventory incomplete when all open claims are present
        self.assertTrue(
            ace._is_lease_inventory_complete(
                {
                    "claims": [{"agent": "agy", "released": False}],
                    "claimsOmitted": 511,
                    "claimCounts": {"open": 1, "released": 511, "total": 512},
                }
            )
        )
        # Missing an open claim MUST fail closed (`False`)
        self.assertFalse(
            ace._is_lease_inventory_complete(
                {
                    "claims": [],
                    "claimsOmitted": 512,
                    "claimCounts": {"open": 1, "released": 511, "total": 512},
                }
            )
        )

        # 2. Disaggregated 4-axis worker accounting & harvestable rate-limited deliverable detection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "workers").mkdir(parents=True, exist_ok=True)
            (root / "docs" / "workers" / "d01.md").write_text("# Verified worker report\n" + ("x" * 120), encoding="utf-8")
            (root / "docs" / "workers" / "d03.md").write_text("# Deliverable written before 429\n" + ("y" * 120), encoding="utf-8")
            manifest = root / "fleet.json"
            manifest.write_text(
                json.dumps(
                    {
                        "slots": 20,
                        "jobs": {
                            "d01": {"stage": "PASS", "verdict": "PASS", "allowed_paths": ["docs/workers/d01.md"]},
                            "d02": {"stage": "ACTIVE", "allowed_paths": ["docs/workers/d02.md"]},
                            "d03": {
                                "stage": "ACCESS_HOLD",
                                "verdict": "RATE_LIMITED",
                                "failureClass": "RATE_LIMIT",
                                "allowed_paths": ["docs/workers/d03.md"],
                            },
                            "d07": {
                                "stage": "ACCESS_HOLD",
                                "verdict": "RATE_LIMITED",
                                "failureClass": "RATE_LIMIT",
                                "allowed_paths": ["docs/workers/d07.md"],
                            },
                            "d08": {
                                "stage": "ACCESS_HOLD",
                                "reason": "provider_http_401",
                                "allowed_paths": ["docs/workers/d08.md"],
                            },
                            "d09": {
                                "stage": "SOL_DELIVERY_HOLD",
                                "reason": "sol_delivery_unreconciled",
                                "allowed_paths": ["docs/workers/d09.md"],
                            },
                            "d10": {"stage": "READY", "allowed_paths": ["docs/workers/d10.md"]},
                        },
                    }
                ),
                encoding="utf-8",
            )
            acc = ace.summarize_fleet_accounting(manifest, repo_root=root)
            self.assertEqual(acc["standingSlotCap"], 20)
            self.assertEqual(acc["inFlightExecutingCount"], 1)
            self.assertEqual(acc["availableSlotCapacity"], 19)
            self.assertEqual(acc["verifiedAcceptedCount"], 1)
            self.assertEqual(acc["completedDeliverableCount"], 2)
            self.assertEqual(acc["unverifiedHarvestableWorkers"], ["d03"])
            self.assertEqual(acc["stateBreakdown"]["PROVIDER_RATE_LIMITED_429"], 1)
            self.assertEqual(acc["stateBreakdown"]["AUTH_ENTITLEMENT_STOP_401_403"], 1)
            self.assertEqual(acc["stateBreakdown"]["LOCAL_WAIT_DEADLINE_EXPIRED"], 1)

    def test_seven_factor_dynamic_policy_hydrogen_offload_neon_block_and_idempotent_patch_unit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir(parents=True, exist_ok=True)
            (root / "src" / "alpha.py").write_text("VALUE = 1\n", encoding="utf-8")
            (root / "src" / "beta.py").write_text("BETA = 'old'\n", encoding="utf-8")
            store = ace.CampaignStore("camp-7factor-test", campaigns_root=root / "data" / "agent-handoff" / "agy-campaigns")
            doc = ace.init_campaign(
                store,
                goal="Seven-factor dynamic orchestration & Hydrogen sub-dealer routing",
                acceptance=["All 7 factors evaluated"],
                initial_tasks=[
                    {
                        "worker": "t-done",
                        "priority": 1,
                        "access": "read-only",
                        "goal": "Completed audit",
                        "acceptance": ["ok"],
                    },
                    {
                        "worker": "t-core",
                        "priority": 0,
                        "access": "edit",
                        "allowed_paths": ["src/alpha.py"],
                        "goal": "Core integration",
                        "acceptance": ["ok"],
                    },
                    {
                        "worker": "t-glue",
                        "priority": 2,
                        "access": "edit",
                        "allowed_paths": ["src/beta.py"],
                        "after": ["t-done"],
                        "goal": "Small bounded glue helper",
                        "acceptance": ["ok"],
                    },
                    {
                        "worker": "t-accept",
                        "priority": 0,
                        "access": "read-only",
                        "goal": "Independent counterexample and final_acceptance",
                        "acceptance": ["ok"],
                    },
                ],
                repo_root=root,
            )
            ev_carbon = ace.evaluate_dynamic_orchestration_policy(
                doc, selected_model="Gemini 4 Carbon (High)", fixed_core_paths={"src/alpha.py"}, devin_effective_slots=0,
            )
            self.assertEqual(ev_carbon["recommendedCommander"], "agy")
            self.assertEqual(ev_carbon["resourceBudget"]["sol62Total"], 2)
            self.assertEqual(ev_carbon["taskDecisions"]["t-core"]["dealer"], "agy")
            self.assertEqual(ev_carbon["taskDecisions"]["t-glue"]["action"], "DEFER_DEPENDENCIES")
            self.assertEqual(ev_carbon["taskDecisions"]["t-accept"]["dealer"], "sol-5")

            ace.record_verification_outcome(store, "t-done", passed=True, evidence="pass", repo_root=root)
            doc = store.load()
            ev_hyd = ace.evaluate_dynamic_orchestration_policy(
                doc,
                selected_model="Gemini 4 Hydrogen (High)",
                fixed_core_paths={"src/alpha.py"},
                devin_effective_slots=0,
                sol_campaign_override=True,
            )
            self.assertEqual(ev_hyd["recommendedCommander"], "codex")
            self.assertTrue(ev_hyd["handoffNeeded"])
            self.assertEqual(ev_hyd["resourceBudget"]["sol62Total"], 5)
            self.assertEqual(ev_hyd["resourceBudget"]["agySoftBudgetRatio"], 0.25)
            self.assertEqual(ev_hyd["taskDecisions"]["t-done"]["action"], "KEEP_TERMINAL")
            self.assertEqual(ev_hyd["taskDecisions"]["t-core"]["dealer"], "codex")
            self.assertEqual(ev_hyd["taskDecisions"]["t-glue"]["dealer"], "agy")
            self.assertIn("hydrogen_selective_bounded", ev_hyd["taskDecisions"]["t-glue"]["reason"])

            # Neon is now allowed as a model (2026-12-24 revocation), while model names in dealer field are rejected
            ace.append_followup_wave(
                store, "wave-neon-m",
                [{"worker": "wn1", "access": "read-only", "model": "gemini-4-neon", "goal": "x", "acceptance": ["ok"]}],
                repo_root=root,
            )
            self.assertEqual(store.load()["tasks"]["wn1"]["model"], "gemini-4-neon")
            with self.assertRaisesRegex(ValueError, "model-name-not-allowed-in-dealer"):
                ace.append_followup_wave(
                    store, "wave-neon-d",
                    [{"worker": "wn2", "access": "read-only", "dealer": "Neon", "goal": "x", "acceptance": ["ok"]}],
                    repo_root=root,
                )
            for bad_model_dealer in ("agy-native", "codex-subdealer"):
                with self.assertRaisesRegex(ValueError, "model-name-not-allowed-in-dealer"):
                    ace.append_followup_wave(
                        store, f"wave-{bad_model_dealer}",
                        [{"worker": "wn3", "access": "read-only", "dealer": bad_model_dealer, "goal": "x", "acceptance": ["ok"]}],
                        repo_root=root,
                    )
            with self.assertRaisesRegex(ValueError, "invalid-dealer"):
                ace.append_followup_wave(
                    store, "wave-pg-d",
                    [{"worker": "wn4", "access": "read-only", "dealer": "neon-postgres", "goal": "x", "acceptance": ["ok"]}],
                    repo_root=root,
                )
            overridden = ace.route_agent_specialty({"assignedDealer": "Neon", "access": "read-only", "goal": "check"}, devin_effective_slots=5)
            self.assertNotEqual(overridden["dealer"], "neon")
            self.assertNotIn("neon_excluded_", overridden["reason"])

            tx1 = ace.begin_patch_unit(store, "u-idem", ["src/alpha.py"], repo_root=root)
            tx2 = ace.begin_patch_unit(store, "u-idem", ["src/alpha.py"], repo_root=root)
            self.assertEqual(tx1["openedAtUtc"], tx2["openedAtUtc"])
            with self.assertRaisesRegex(RuntimeError, "patch-unit-already-open"):
                ace.begin_patch_unit(store, "u-idem", ["src/beta.py"], repo_root=root)
            # Distinct unit_id overlapping an existing OPEN patch unit is rejected
            with self.assertRaisesRegex(RuntimeError, "patch-unit-path-overlap:u-idem"):
                ace.begin_patch_unit(store, "u-conflict", ["src/alpha.py"], repo_root=root)

            # READY task with existing run_id is fenced as KEEP_IN_FLIGHT (never re-dispatched)
            in_flight_ready = {
                "id": "t-seeded",
                "stage": "READY",
                "run_id": "20261207-160000-devin-abcdef",
                "assignedDealer": "devin",
                "access": "read-only",
                "goal": "Check seeded run",
            }
            fenced = ace.route_agent_specialty(in_flight_ready, devin_effective_slots=10)
            self.assertEqual(fenced["action"], "KEEP_IN_FLIGHT")
            self.assertEqual(fenced["dealer"], "devin")

            # Production wave builder stamps 7-factor routedDealer, preserves non-Devin SOL model, and seeds existing_run_id
            import devin_fleet_orchestrate as dfo
            import devin_fleet_progress as dfp
            seeded_rid = "20261207-160000-devin-abcdef"
            doc_w2 = ace.append_followup_wave(
                store,
                "wave-2",
                [
                    {
                        "worker": "t-hyd-offload",
                        "access": "read-only",
                        "goal": "Run independent regression verification",
                        "acceptance": ["ok"],
                    },
                    {
                        "worker": "t-sol-judge",
                        "access": "read-only",
                        "goal": "Independent counterexample and final_acceptance check",
                        "acceptance": ["ok"],
                    },
                    {
                        "worker": "t-existing-seed",
                        "access": "read-only",
                        "existing_run_id": seeded_rid,
                        "goal": "Continue existing run without duplicate launch",
                        "acceptance": ["ok"],
                    },
                ],
                repo_root=root,
                selected_model="Gemini 4 Hydrogen (High)",
                devin_effective_slots=12,
            )
            self.assertEqual(doc_w2["tasks"]["t-hyd-offload"]["routedDealer"], "devin")
            self.assertEqual(doc_w2["tasks"]["t-sol-judge"]["routedDealer"], "sol-5")
            self.assertEqual(doc_w2["tasks"]["t-sol-judge"]["model"], "gpt-6.2-sol")
            w2_file = store.dir / "waves" / "wave-2.plan.json"
            w2_plan = json.loads(w2_file.read_text(encoding="utf-8"))
            self.assertEqual(w2_plan["policySummary"]["operatingProfile"], "HYDROGEN_SUBDEALER")
            _, w2_specs, _, w2_seeds = dfp.load_plan(w2_file, dfo, "fc-w2")
            spec_by_name = dict(w2_specs)
            self.assertEqual(spec_by_name["t-sol-judge"]["model"], "gpt-6.2-sol")
            self.assertEqual(spec_by_name["t-sol-judge"]["routedDealer"], "sol-5")
            self.assertEqual(w2_seeds.get("t-existing-seed"), seeded_rid)


if __name__ == "__main__":
    unittest.main()
