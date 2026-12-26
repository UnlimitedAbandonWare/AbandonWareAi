"""Simulated campaign takeover tests through the existing fleet admission entry."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

_SCRIPTS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRIPTS_DIR.parent
for _p in (str(_REPO_ROOT), str(_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agy_continuous_engine as engine
import agy_fleet_mcp as mcp
import devin_fleet_orchestrate as fleet_module
import devin_fleet_progress as progress


class CampaignHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.campaign_root = self.root / "data/agent-handoff/agy-campaigns"
        self.store = engine.CampaignStore("cmd-test", campaigns_root=self.campaign_root)
        self.source = patch.object(engine, "current_head", return_value="a" * 40)
        self.source.start()
        self.addCleanup(self.source.stop)
        self.task = {"worker": "w1", "access": "read-only", "goal": "Read fixture",
                     "acceptance": ["Check output -> exit 0"]}
        engine.init_campaign(self.store, goal="Preserve original runner", acceptance=["Collect result"],
                             initial_tasks=[self.task], repo_root=self.root)
        self.plan = self.store.dir / "waves/wave-1.plan.json"
        self.manifest = self.plan.with_name("wave-1.fleet-progress.json")
        self.bridge = SimpleNamespace(REPO_ROOT=self.root, MAX_WORKERS=20, DEFAULT_STORE=self.root / "coord")
        self.foreign = "20261207-000000-test-123456"
        self.args = SimpleNamespace(plan=str(self.plan), slots=None, store=None, agy_intake=True,
                                    instruction_ref=None, sol_review=None)
        self.initiated = threading.Event()
        self.continue_submit = threading.Event()
        self.addCleanup(self.continue_submit.set)
        self.low = {"source": "official-usage", "observedAtUtc": "2026-12-07T02:00:00Z",
                    "validUntilUtc": "2026-12-07T07:00:00Z", "fiveHourRemainingPct": 29,
                    "weeklyRemainingPct": 46, "carbonAvailable": True}
        for mocked in (
            patch.object(progress, "normalize_plan", side_effect=self.normalized_plan),
            patch.object(progress, "recover_registrations", return_value=False),
            patch.object(progress, "collect", return_value={}),
            patch.object(progress, "materialize_findings"),
        ):
            mocked.start()
            self.addCleanup(mocked.stop)

    def normalized_plan(self, doc, fleet, namespace, **kwargs):
        row = {**doc["tasks"][0], "worker": namespace + "-w1", "allowed_paths": []}
        return [("w1", row)], {"w1": {}}, {}

    def tick(self, *, commander="agy", manifest=None):
        self.args.agy_intake = commander == "agy"
        return progress.tick(manifest or self.manifest, self.args, self.bridge)

    def request(self, observation=None, **kwargs):
        from agy_campaign_command import request_handoff
        from datetime import datetime, timezone
        return request_handoff(self.store, observation, repo_root=self.root, remote_commit="b" * 40,
                               now=datetime(2026, 12, 7, 3, tzinfo=timezone.utc), **kwargs)

    def ack(self, handoff, *, receiver="codex"):
        from agy_campaign_command import acknowledge_handoff
        from datetime import datetime, timezone
        return acknowledge_handoff(self.store, handoff, receiver=receiver, receiver_ref="receiving-turn-1",
                                   repo_root=self.root, now=datetime(2026, 12, 7, 3, tzinfo=timezone.utc))

    def launch_one(self, path, state, jobs, *args, **kwargs):
        jobs["w1"].update(run_id=self.foreign, stage="ACTIVE", state="RUNNING")
        return False

    def test_stopped_campaign_collects_existing_run_without_submitting(self):
        with patch.object(progress, "submit", side_effect=self.launch_one) as dispatch:
            self.tick()
            dispatch.assert_called_once()
        for stopped_fields in ({"status": "STOPPED"}, {"status": "RUNNING", "cycleStage": "USER_STOPPED"}):
            with self.subTest(stopped_fields=stopped_fields):
                doc = self.store.load()
                doc.update(stopped_fields)
                self.store.save(doc)
                with patch.object(progress, "submit", return_value=False) as dispatch, patch.object(
                    progress, "collect", return_value={}
                ) as collect:
                    state = self.tick()
                    dispatch.assert_not_called()
                    collect.assert_called_once()
                self.assertEqual(state["campaignCommand"], "campaign-user-stopped")
                self.assertEqual(state["jobs"]["w1"]["run_id"], self.foreign)

    def test_freeze_retry_ack_keeps_same_run_and_only_correct_receiver_submits(self):
        with patch.object(progress, "submit", side_effect=self.launch_one) as dispatch:
            first = self.tick()
            self.assertEqual(first["jobs"]["w1"]["run_id"], self.foreign)
            pending = self.request(self.low)["handoff"]
            self.assertEqual(pending, self.request(self.low)["handoff"])
            self.assertEqual(pending["snapshot"]["waves"][0]["jobs"]["w1"]["run_id"], self.foreign)
            snapshot = pending["snapshot"]
            self.assertEqual(snapshot["intentReference"]["sha256"], snapshot["source"]["intentSha256"])
            self.assertIn("constraints", snapshot["intentReference"]["fields"])
            self.assertTrue(snapshot["leaseInventoryComplete"])
            self.assertIn("protectedCodexPaths", snapshot)
            self.assertEqual(snapshot["taskState"]["w1"]["access"], "read-only")
            self.tick()
            self.tick(commander="codex")
            dispatch.assert_called_once()
            with self.assertRaisesRegex(ValueError, "handoff-ack-mismatch"):
                self.ack("f" * 64)
            with self.assertRaisesRegex(ValueError, "handoff-ack-mismatch"):
                self.ack(pending["id"], receiver="agy")
            accepted = self.ack(pending["id"])
            self.assertEqual(accepted, self.ack(pending["id"]))
            self.assertEqual(accepted["executionOwner"], "codex")
            self.tick()
            dispatch.assert_called_once()
            result = self.tick(commander="codex")
            self.assertEqual(result["jobs"]["w1"]["run_id"], self.foreign)
            self.assertEqual(result["executionOwner"], "codex")
            self.assertEqual(dispatch.call_count, 2)
            with self.assertRaisesRegex(ValueError, "wave-manifest-already-bound"):
                self.tick(commander="codex", manifest=self.manifest.with_name("alias.fleet-progress.json"))

    def test_frozen_cannot_add_wave_or_repeat_init(self):
        self.request(self.low)
        with self.assertRaisesRegex(ValueError, "campaign-handoff-awaiting-ack"):
            engine.append_followup_wave(self.store, "wave-2", [{**self.task, "worker": "w2"}],
                                        repo_root=self.root)
        with self.assertRaisesRegex(ValueError, "campaign-already-exists"):
            engine.init_campaign(self.store, goal="Replace campaign", acceptance=["erase IDs"], repo_root=self.root)

    def test_desktop_quota_without_percentage_collects_original_run_before_ack(self):
        import work_journal as journal
        from agy_dot_relay import desktop_cycle
        from agy_campaign_command import acknowledge_handoff, _desktop_stop

        task = self.store.campaign_id
        session = "7c17c258-d070-4132-afde-e89e920fc74d"
        journal.open_journal(self.root, task, "agy", "Finish recorded task", [])
        journal.add_note(self.root, task, "plan", "INTENT: finish recorded task", [], conversation_id=session)
        event = {"taskId": task, "conversationId": session, "workspacePaths": [str(self.root)]}
        with patch.object(progress, "submit", side_effect=self.launch_one) as dispatch:
            self.assertEqual(self.tick()["jobs"]["w1"]["run_id"], self.foreign)
            desktop_cycle(self.root, {**event, "reasonCode": "QUOTA_EXHAUSTED", "conversationId": "mismatch"})
            self.assertIsNone(_desktop_stop(self.store.load(), self.root))
            desktop_cycle(self.root, {**event, "reasonCode": "NETWORK_ERROR"})
            self.assertIsNone(_desktop_stop(self.store.load(), self.root))
            desktop_cycle(self.root, {**event, "statusCode": 429})
            stop = _desktop_stop(self.store.load(), self.root)
            self.assertEqual(stop["kind"], "RATE_LIMIT")
            frozen = self.tick()
            self.assertEqual(frozen["jobs"]["w1"]["run_id"], self.foreign)
            self.assertEqual(progress.collect.call_args.args[1]["w1"]["run_id"], self.foreign)
            dispatch.assert_called_once()
            with self.assertRaisesRegex(ValueError, "campaign-desktop-provider-stopped"):
                engine.append_followup_wave(self.store, "wave-2", [{**self.task, "worker": "w2"}], repo_root=self.root)
            with self.assertRaisesRegex(ValueError, "handoff-desktop-stop-evidence-mismatch"):
                self.request({**stop, "taskId": "other-task"})
            pending = self.request(stop)["handoff"]
            self.assertEqual(pending["snapshot"]["waves"][0]["jobs"]["w1"]["run_id"], self.foreign)
            self.assertEqual(self.ack(pending["id"])["executionOwner"], "codex")
            with self.assertRaisesRegex(ValueError, "handoff-ack-reference-mismatch"):
                acknowledge_handoff(self.store, pending["id"], receiver="codex", receiver_ref="other-turn",
                                    repo_root=self.root)
            self.tick()
            dispatch.assert_called_once()
            self.assertEqual(self.tick(commander="codex")["jobs"]["w1"]["run_id"], self.foreign)

    def test_manual_ack_and_legacy_ledger_do_not_attest_native_receipt(self):
        from agy_campaign_command import command_status

        pending = self.request(self.low)["handoff"]
        self.assertNotIn("nativeReceiptVerifiedByAck", command_status(self.store.load()))
        accepted = self.ack(pending["id"])
        self.assertEqual(accepted["executionOwner"], "codex")
        self.assertEqual(accepted["handoff"]["receiverRef"], "receiving-turn-1")
        self.assertEqual(accepted["handoff"]["receiverRefProvenance"], "caller-supplied")
        self.assertIs(accepted["handoff"]["nativeReceiptVerifiedByAck"], False)

        saved = self.store.load()
        self.assertNotIn("receiverRefProvenance", saved["commandHandoff"])
        self.assertNotIn("nativeReceiptVerifiedByAck", saved["commandHandoff"])
        status = command_status(saved)
        self.assertEqual(status["status"], "ACKNOWLEDGED")
        self.assertEqual(status["receiverRefProvenance"], "caller-supplied")
        self.assertIs(status["nativeReceiptVerifiedByAck"], False)
        self.assertEqual(self.ack(pending["id"]), accepted)

    def test_unknown_and_exact_threshold_do_not_force_transfer(self):
        self.assertIsNone(self.request()["handoff"])
        self.assertIsNone(self.request({**self.low, "fiveHourRemainingPct": 30})["handoff"])
        self.assertEqual(self.store.load()["executionOwner"], "agy")

    def test_ack_source_revision_mismatch_stays_frozen(self):
        pending = self.request(self.low)["handoff"]
        engine.ingest_user_directive(self.store, "A newer task update", repo_root=self.root)
        with self.assertRaisesRegex(ValueError, "handoff-snapshot-changed"):
            self.ack(pending["id"])
        self.assertEqual(self.store.load()["executionOwner"], "agy")
        self.assertNotEqual(self.request(self.low)["handoff"]["id"], pending["id"])

    def test_launch_entry_rejects_continuous_campaign_without_progress_manifest(self):
        args = SimpleNamespace(plan=self.plan, manifest="", dry_run=False)
        code, report = fleet_module.cmd_launch(args)
        self.assertEqual((code, report["reason"]), (1, "use-advance-for-progress-plan"))

    def test_freeze_and_admit_share_atomic_boundary(self):
        def submit_with_barrier(*args, **kwargs):
            self.initiated.set()
            if not self.continue_submit.wait(3):
                raise AssertionError("submit-barrier-timeout")
            return self.launch_one(*args, **kwargs)

        with patch.object(progress, "submit", side_effect=submit_with_barrier) as dispatch:
            with ThreadPoolExecutor(max_workers=2) as workers:
                first_tick = workers.submit(self.tick)
                self.assertTrue(self.initiated.wait(3))
                pending_request = workers.submit(self.request, self.low)
                self.assertFalse(pending_request.done())
                self.continue_submit.set()
                first_tick.result(timeout=3)
                pending = pending_request.result(timeout=3)["handoff"]
            self.assertEqual(pending["snapshot"]["waves"][0]["jobs"]["w1"]["run_id"], self.foreign)
            self.tick()
            dispatch.assert_called_once()


    def test_recovery_requires_fresh_receipt_carbon_available_and_safe_boundary(self):
        from agy_campaign_command import acknowledge_handoff
        from datetime import datetime, timezone

        first = self.request(self.low)["handoff"]
        self.ack(first["id"])
        recovered = {**self.low, "fiveHourRemainingPct": 30, "weeklyRemainingPct": 31}
        self.assertIsNone(self.request(recovered)["handoff"])
        self.assertIsNone(self.request({**recovered, "carbonAvailable": None}, safe_boundary=True)["handoff"])
        pending = self.request(recovered, safe_boundary=True)["handoff"]
        self.assertEqual(pending["to"], "agy")
        with self.assertRaisesRegex(ValueError, "handoff-recovery-observation-expired"):
            acknowledge_handoff(self.store, pending["id"], receiver="agy", receiver_ref="return-turn-1", repo_root=self.root,
                                now=datetime(2026, 12, 7, 7, tzinfo=timezone.utc))
        result = acknowledge_handoff(self.store, pending["id"], receiver="agy", receiver_ref="return-turn-1", repo_root=self.root,
                                     now=datetime(2026, 12, 7, 6, tzinfo=timezone.utc))
        self.assertEqual(result["executionOwner"], "agy")

    def test_legacy_active_manifest_is_found_before_request_preserves_native_ids(self):
        with self.store.lock_store.mutex():
            doc = self.store.load()
            doc["waves"][0].pop("commandManaged", None)
            self.store.save(doc)
        folder = self.root / "data/agent-handoff/devin-fleet/prior-campaign-run"
        folder.mkdir(parents=True)
        old_manifest = folder / "active.fleet-progress.json"
        old_job = {"run_id": self.foreign, "stage": "ACTIVE", "state": "RUNNING"}
        old_manifest.write_text(json.dumps({"schema": progress.SCHEMA,
            "plan": str(self.plan), "planSha256": self.store.load()["waves"][0]["planSha256"],
            "jobs": {"w1": old_job}}), encoding="utf-8")
        pending = self.request(self.low)["handoff"]
        self.assertEqual(pending["snapshot"]["waves"][0]["jobs"]["w1"]["run_id"], self.foreign)
        self.assertEqual(Path(self.store.load()["waves"][0]["progressManifest"]), old_manifest)

    def test_actual_mcp_route_does_not_start_another_supervisor_for_a_campaign(self):
        with patch.object(mcp, "ROOT", self.root), patch.object(mcp, "_refresh_modules"), \
                patch.object(mcp, "_run_script", return_value={"ok": True, "status": "CONTINUE",
                    "jobs": {}, "campaignCommand": "campaign-handoff-awaiting-ack"}) as run_script, \
                patch.object(progress, "start_handoff") as launcher:
            result = mcp.agy_fleet_launch(str(self.plan), manifest_path=str(self.manifest),
                                          execution_owner="agy", auto_sol_fallback=True)
        run_script.assert_called_once()
        launcher.assert_not_called()
        self.assertEqual(result["campaignCommand"], "campaign-handoff-awaiting-ack")

    def test_legacy_duplicate_progress_paths_are_held(self):
        with self.store.lock_store.mutex():
            doc = self.store.load()
            doc["waves"][0].pop("commandManaged", None)
            self.store.save(doc)
        folder = self.root / "data/agent-handoff/devin-fleet"
        folder.mkdir(parents=True)
        for name in ("first", "second"):
            (folder / f"{name}.fleet-progress.json").write_text(json.dumps({
                "schema": progress.SCHEMA, "plan": str(self.plan),
                "planSha256": self.store.load()["waves"][0]["planSha256"], "jobs": {},
            }), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "campaign-wave-manifest-ambiguous"):
            self.request(self.low)
        self.assertEqual(self.store.load()["executionOwner"], "agy")


    def test_newer_contrary_receipt_cancels_pending_without_changing_owner(self):
        pending = self.request(self.low)["handoff"]
        recovered = {**self.low, "observedAtUtc": "2026-12-07T02:30:00Z",
                     "fiveHourRemainingPct": 30, "weeklyRemainingPct": 31}
        self.assertEqual(self.request(recovered)["handoff"]["status"], "CANCELLED")
        self.assertEqual(self.store.load()["executionOwner"], "agy")
        with self.assertRaisesRegex(ValueError, "handoff-ack-mismatch"):
            self.ack(pending["id"])

    def test_stale_neon_handoff_requires_valid_nonrestricted_evidence_and_handles_observed_neon(self):
        from datetime import datetime, timezone
        from agy_campaign_command import request_handoff

        now_ts = datetime(2026, 12, 24, 13, 0, tzinfo=timezone.utc)
        # Seed a stale legacy neon_excluded_codex_takeover handoff
        with self.store.lock_store.mutex():
            doc = self.store.load()
            doc["commandHandoff"] = {
                "id": "stale-neon-ho-1",
                "from": "agy",
                "to": "codex",
                "campaignId": self.store.campaign_id,
                "status": "AWAITING_ACK",
                "reason": "neon_excluded_codex_takeover",
                "observation": {"source": "official-usage", "observedAtUtc": "2026-12-24T12:00:00Z"},
            }
            self.store.save(doc)
        # Empty newer receipt MUST NOT cancel
        empty_obs = {"source": "official-usage", "observedAtUtc": "2026-12-24T12:30:00Z", "validUntilUtc": "2026-12-24T13:30:00Z"}
        res_empty = request_handoff(self.store, empty_obs, repo_root=self.root, remote_commit="a" * 40, now=now_ts)
        self.assertEqual(res_empty["handoff"]["status"], "AWAITING_ACK")
        # SOL-3 regression: unknown/missing source MUST NOT cancel even with neonAvailable=True
        bad_src_obs = {
            "source": "untrusted-source",
            "observedAtUtc": "2026-12-24T12:50:00Z",
            "validUntilUtc": "2026-12-24T13:30:00Z",
            "observedModel": "gemini-4-neon-high",
            "neonAvailable": True,
        }
        res_bad_src = request_handoff(self.store, bad_src_obs, repo_root=self.root, remote_commit="a" * 40, now=now_ts)
        self.assertEqual(res_bad_src["handoff"]["status"], "AWAITING_ACK")
        # Expired receipt MUST NOT cancel even with valid fields
        expired_obs = {
            "source": "official-usage",
            "observedAtUtc": "2026-12-24T12:30:00Z",
            "validUntilUtc": "2026-12-24T12:45:00Z",
            "observedModel": "gemini-4-neon-high",
            "fiveHourRemainingPct": 60,
            "neonAvailable": True,
        }
        res_exp = request_handoff(self.store, expired_obs, repo_root=self.root, remote_commit="a" * 40, now=now_ts)
        self.assertEqual(res_exp["handoff"]["status"], "AWAITING_ACK")
        # Current valid observed-model-only Neon receipt MUST cancel with neon_exclusion_revoked
        valid_obs = {
            "source": "official-usage",
            "observedAtUtc": "2026-12-24T12:55:00Z",
            "validUntilUtc": "2026-12-24T13:30:00Z",
            "observedModel": "gemini-4-neon-high",
            "fiveHourRemainingPct": 60,
            "neonAvailable": True,
        }
        res_ok = request_handoff(self.store, valid_obs, repo_root=self.root, remote_commit="a" * 40, now=now_ts)
        self.assertEqual(res_ok["handoff"]["status"], "CANCELLED")
        self.assertEqual(res_ok["handoff"]["cancellationReason"], "neon_exclusion_revoked")
        # Real neonAvailable=False MUST freeze handoff to codex
        down_obs = {
            "source": "official-usage",
            "observedAtUtc": "2026-12-24T12:58:00Z",
            "validUntilUtc": "2026-12-24T13:30:00Z",
            "observedModel": "gemini-4-neon-high",
            "fiveHourRemainingPct": 60,
            "neonAvailable": False,
        }
        res_down = request_handoff(self.store, down_obs, repo_root=self.root, remote_commit="a" * 40, now=now_ts)
        self.assertEqual(res_down["handoff"]["status"], "AWAITING_ACK")
        self.assertEqual(res_down["handoff"]["reason"], "neon_unavailable")

    def test_exact_cancel_by_current_owner_preserves_original_runs(self):
        from agy_campaign_command import cancel_handoff

        with patch.object(progress, "submit", side_effect=self.launch_one) as dispatch:
            self.tick()
            pending = self.request(self.low)["handoff"]
            with self.assertRaisesRegex(ValueError, "handoff-cancel-mismatch"):
                cancel_handoff(self.store, pending["id"], commander="codex")
            cancelled = cancel_handoff(self.store, pending["id"], commander="agy")
            self.assertEqual(cancelled, cancel_handoff(self.store, pending["id"], commander="agy"))
            self.assertEqual(cancelled["handoff"]["snapshot"]["waves"][0]["jobs"]["w1"]["run_id"],
                             self.foreign)
            self.tick()
            self.assertEqual(dispatch.call_count, 2)

    def test_legacy_raw_manifest_keeps_original_id_and_fences_progress_start(self):
        with self.store.lock_store.mutex():
            doc = self.store.load()
            doc["waves"][0].pop("commandManaged", None)
            self.store.save(doc)
        folder = self.root / "data/agent-handoff/devin-fleet"
        folder.mkdir(parents=True)
        raw_manifest = folder / "preexisting-raw.json"
        raw_manifest.write_text(json.dumps({"schema": "devin-fleet-orchestrate/v1",
            "plan": self.plan.relative_to(self.root).as_posix(), "dryRun": False,
            "workers": [{"worker": "w1", "run_id": self.foreign, "terminal": False}],
        }), encoding="utf-8")
        unrelated = self.root / "data/agent-handoff/codex-autonomy/foreign/subtree"
        unrelated.mkdir(parents=True)
        (unrelated / "unrelated.fleet-progress.json").write_text("invalid", encoding="utf-8")
        pending = self.request(self.low)["handoff"]
        wave = pending["snapshot"]["waves"][0]
        self.assertEqual(wave["bindingStatus"], "LEGACY_RAW")
        self.assertEqual(wave["jobs"]["w1"]["run_id"], self.foreign)
        self.ack(pending["id"])
        with self.assertRaisesRegex(ValueError, "campaign-wave-legacy-run-requires-reconcile"):
            self.tick(commander="codex")

    def test_missing_legacy_manifest_fences_only_unresolved_wave(self):
        with self.store.lock_store.mutex():
            doc = self.store.load()
            doc["waves"][0].pop("commandManaged", None)
            self.store.save(doc)
        pending = self.request(self.low)["handoff"]
        self.assertEqual(pending["snapshot"]["waves"][0]["bindingStatus"], "UNRESOLVED")
        self.ack(pending["id"])
        with self.assertRaisesRegex(ValueError, "campaign-wave-legacy-run-requires-reconcile"):
            self.tick(commander="codex")


    def test_wrong_commander_cannot_bind_unstarted_wave_to_alias(self):
        alternate = self.root / "data/agent-handoff/devin-fleet/cmd-test-alias.fleet-progress.json"
        with self.assertRaisesRegex(ValueError, "campaign-commander-mismatch"):
            self.tick(commander="codex", manifest=alternate)
        self.assertFalse(alternate.exists())
        self.assertNotIn("progressManifest", self.store.load()["waves"][0])
        with patch.object(progress, "submit", side_effect=self.launch_one):
            state = self.tick()
        self.assertEqual(state["jobs"]["w1"]["run_id"], self.foreign)

    def test_one_shot_qualified_return_needs_fresh_receiving_observation(self):
        from agy_campaign_command import acknowledge_handoff, request_handoff
        from agy_native_policy import capture_current_observation
        from datetime import datetime, timedelta, timezone

        first = self.request(self.low)["handoff"]
        self.ack(first["id"])
        request_time = datetime(2026, 12, 7, 3, 2, tzinfo=timezone.utc)
        raw = {"source": "official-usage", "weeklyRemainingPct": 37, "carbonAvailable": True}
        captured = capture_current_observation(raw, now=request_time)
        pending = request_handoff(self.store, captured, repo_root=self.root, remote_commit="b" * 40,
                                  safe_boundary=True, now=request_time, observed_now=True)["handoff"]
        next_turn = request_time + timedelta(minutes=1)
        with self.assertRaisesRegex(ValueError, "handoff-recovery-observation-expired"):
            acknowledge_handoff(self.store, pending["id"], receiver="agy", receiver_ref="agy-turn-1",
                                repo_root=self.root, now=next_turn)
        receiving_receipt = capture_current_observation(raw, now=next_turn)
        accepted = acknowledge_handoff(self.store, pending["id"], receiver="agy", receiver_ref="agy-turn-1",
                                       repo_root=self.root, now=next_turn,
                                       observation=receiving_receipt, observed_now=True)
        self.assertEqual(accepted["handoff"]["receiverRef"], "agy-turn-1")
        self.assertEqual(accepted["executionOwner"], "agy")

    def test_expired_low_window_cannot_authorize_delayed_forward_ack(self):
        from agy_campaign_command import acknowledge_handoff
        from datetime import datetime, timezone

        pending = self.request(self.low)["handoff"]
        with self.assertRaisesRegex(ValueError, "handoff-low-observation-expired"):
            acknowledge_handoff(self.store, pending["id"], receiver="codex", receiver_ref="codex-turn-1",
                                repo_root=self.root, now=datetime(2026, 12, 7, 7, tzinfo=timezone.utc))
        self.assertEqual(self.store.load()["executionOwner"], "agy")

    def test_usage_receipt_accepts_small_json_and_rejects_protected_names_before_load(self):
        from agy_campaign_command import load_usage_receipt

        receipt = self.root / "usage-receipt.json"
        receipt.write_text(json.dumps(self.low), encoding="utf-8")
        self.assertEqual(load_usage_receipt(receipt), self.low)
        with self.assertRaisesRegex(ValueError, "usage-receipt-path-invalid"):
            load_usage_receipt(self.root / "auth.json")
        receipt.write_text(" " * 8193, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "usage-receipt-invalid"):
            load_usage_receipt(receipt)

    def test_hydrogen_selection_transfers_to_codex_preserving_runs_and_open_patch_blocks_oscillation(self):
        with patch.object(progress, "submit", side_effect=self.launch_one):
            self.tick()
        hydrogen_pick = {
            "source": "official-picker",
            "observedAtUtc": "2026-12-07T02:00:00Z",
            "validUntilUtc": "2026-12-07T07:00:00Z",
            "selectedModel": "Gemini 4 Hydrogen (High)",
            "fiveHourRemainingPct": 75,
            "weeklyRemainingPct": 80,
            "carbonAvailable": True,
            "hydrogenAvailable": True,
        }
        req = self.request(hydrogen_pick)
        pending = req["handoff"]
        self.assertIsNotNone(pending)
        self.assertEqual(pending["to"], "codex")
        self.assertEqual(pending["reason"], "hydrogen_selected_codex_commander")
        self.assertEqual(pending["snapshot"]["waves"][0]["jobs"]["w1"]["run_id"], self.foreign)
        accepted = self.ack(pending["id"], receiver="codex")
        self.assertEqual(accepted["executionOwner"], "codex")
        self.assertEqual(self.store.load()["subDealer"], "agy")

        # Open patch transaction blocks safe_boundary oscillation back to agy even if Carbon is reselected at 80%
        target = self.root / "scripts" / "fixture.py"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("X = 1\n", encoding="utf-8")
        engine.begin_patch_unit(self.store, "u-open", ["scripts/fixture.py"], repo_root=self.root, commander="codex")
        carbon_pick = {**hydrogen_pick, "selectedModel": "Gemini 4 Carbon (High)", "observedAtUtc": "2026-12-07T02:30:00Z"}
        blocked_return = self.request(carbon_pick, safe_boundary=True)
        self.assertIsNone(blocked_return["handoff"])
        self.assertEqual(blocked_return["decision"]["recommendedCommander"], "codex")


if __name__ == "__main__":
    unittest.main()
