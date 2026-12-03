#!/usr/bin/env python3
"""Focused tests for post-boot checkpoint state reconciliation."""
import io
import json
import os
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import central_exec_coordinator as coord
import post_boot_checkpoint_resume as resume


class PostBootCheckpointReconcileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.tick_path = self.base / "tick-runtime.json"
        self.native_root = self.base / "native-runs"
        self.dispatch_root = self.base / "dispatch-runs"
        self.boot = datetime.now(timezone.utc) - timedelta(hours=2)
        self.preboot = (self.boot - timedelta(hours=1)).isoformat()
        self.fresh = datetime.now(timezone.utc).isoformat()
        self.env_patcher = mock.patch.dict(os.environ, {
            resume.TICK_RUNTIME_ENV: str(self.tick_path),
            resume.DEVIN_SUB_RUNS_ENV: str(self.native_root),
            resume.DISPATCH_RUNS_ENV: str(self.dispatch_root),
        })
        self.env_patcher.start()
        self.addCleanup(self.env_patcher.stop)
        self.pid_states = {}

        def fake_pid_state(pid):
            return self.pid_states.get(int(pid), ("exited", None))

        self.pid_patcher = mock.patch.object(coord, "pid_state", side_effect=fake_pid_state)
        self.pid_patcher.start()
        self.addCleanup(self.pid_patcher.stop)
        self.boot_patcher = mock.patch.object(coord, "windows_last_boot_time", return_value=self.boot)
        self.boot_patcher.start()
        self.addCleanup(self.boot_patcher.stop)
        self.write_central()
        self.write_json(self.tick_path, {"pid": None, "startedAt": self.fresh, "indexVersion": 1})

    def write_json(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
        return path

    def central_path(self):
        return self.base / "var" / "central-coord" / "state.json"

    def fleet_dir(self):
        return self.base / "data" / "agent-handoff" / "devin-fleet"

    def write_central(self, claims=None, verify_queue=None, port_auth=None):
        return self.write_json(self.central_path(), {
            "schemaVersion": "awx.central-exec-coordinator.v1",
            "claims": claims or [],
            "verifyQueue": verify_queue or [],
            "portAuth": port_auth,
        })

    def job(self, name, stage="READY", **extra):
        row = {
            "worker": "worker-" + name,
            "access": "edit",
            "allowed_paths": ["scripts/%s.py" % name],
            "stage": stage,
            "run_id": None,
            "started": False,
            "released": False,
            "pid": None,
        }
        row.update(extra)
        return row

    def write_fleet(self, name, jobs, finalization=None):
        if finalization is None:
            finalization = {"status": "INCOMPLETE", "ok": False}
        return self.write_json(self.fleet_dir() / (name + ".fleet-progress.json"), {
            "schema": "devin-fleet-progress/v1",
            "planSha256": "b" * 64,
            "jobs": jobs,
            "executionOwner": "codex",
            "finalization": finalization,
        })

    def write_native_run(self, run_id, *, state="RUNNING", pid=None, pid_start=None,
                         updated_at=None, result=None):
        directory = self.native_root / run_id
        doc = {
            "id": run_id,
            "state": state,
            "pid": pid,
            "pidStart": pid_start,
            "startedAt": updated_at or self.preboot,
            "updatedAt": updated_at or self.preboot,
            "access": "edit",
        }
        self.write_json(directory / "sub-run.json", doc)
        if result is not None:
            self.write_json(directory / "result.json", result)
        return directory

    def write_dispatch_only(self, run_id):
        directory = self.dispatch_root / ("20261203-090000_PASTE_DEVIN_codexsub-" + run_id + "_abcd1234")
        self.write_json(directory / "meta.json", {
            "brief": str(self.native_root / run_id / ("PASTE_DEVIN_codexsub-" + run_id + ".txt")),
            "runDir": str(directory),
            "startedAt": self.preboot,
        })
        return directory

    def claim(self, worker, paths, *, run_id=None, pid=None, pid_start=None):
        return {
            "id": "ce-" + worker,
            "worker": worker,
            "paths": paths,
            "generation": 1,
            "preimages": {},
            "pid": pid,
            "pidStart": pid_start,
            "hostHash": coord.machine_host_hash() if pid else None,
            "acquiredAt": self.preboot,
            "expiresAt": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
            "runId": run_id,
        }

    def collect(self):
        return resume.collect_resumable_checkpoints(self.base)

    def run_row(self, report, run_id):
        return {row["runId"]: row for row in report["runs"]}[run_id]

    def plan_item(self, report, item_id):
        return {row["id"]: row for row in report["resumePlan"]["items"]}[item_id]

    def test_interrupted_preboot_run_has_exact_safe_resume_plan(self):
        run_id = "run-interrupted-001"
        self.pid_states[4101] = ("exited", None)
        self.write_native_run(run_id, pid=4101, updated_at=self.preboot)
        self.write_fleet("fleet-safe", {"alpha": self.job(
            "alpha", "ACTIVE", run_id=run_id, started=True, pid=4101,
            registrationBinding={"scopePreimages": {"scripts/alpha.py": None}},
        )})
        report = self.collect()
        row = self.run_row(report, run_id)
        self.assertEqual("INTERRUPTED_BY_REBOOT", row["canonicalState"])
        self.assertTrue(row["resumable"])
        self.assertEqual(run_id, row["exactRunId"])
        self.assertRegex(row["duplicatePreventionHash"], r"^[0-9a-f]{64}$")
        self.assertTrue(any(path.endswith("sub-run.json") for path in row["evidencePaths"]))
        item = self.plan_item(report, run_id)
        self.assertTrue(item["resumeAllowed"])
        self.assertEqual("resume-existing-run-or-checkpoint", item["action"])
        self.assertEqual(run_id, item["exactRunId"])

    def test_live_pid_native_run_and_matching_coordinator_claim_are_active_protected(self):
        run_id = "run-active-001"
        worker = "worker-alpha"
        self.pid_states[4201] = ("alive", 12345)
        self.write_native_run(run_id, pid=4201, pid_start=12345, updated_at=self.fresh)
        self.write_central(claims=[self.claim(worker, ["scripts/alpha.py"], run_id=run_id, pid=4201, pid_start=12345)])
        self.write_fleet("fleet-live", {"alpha": self.job(
            "alpha", "ACTIVE", worker=worker, run_id=run_id, started=True,
            pid=4201, pidStart=12345,
            registrationBinding={"scopePreimages": {"scripts/alpha.py": None}},
        )})
        report = self.collect()
        row = self.run_row(report, run_id)
        self.assertEqual("ACTIVE_LIVE", row["canonicalState"])
        self.assertFalse(row["resumable"])
        self.assertEqual("protect-active-run-no-duplicate", row["resumeAction"])
        self.assertIn("active-pid-or-native-run", row["protections"])
        self.assertIn("active-coordinator-edit-claim", row["protections"])
        fleet = report["fleets"][0]
        self.assertEqual("ACTIVE_DUPLICATE_GUARD", fleet["jobs"][0]["checkpointState"])
        self.assertEqual("ACTIVE_LIVE", fleet["jobs"][0]["canonicalState"])

    def test_dispatch_directory_without_native_state_is_delivery_unknown_not_resumable(self):
        run_id = "run-delivery-unknown-001"
        self.write_dispatch_only(run_id)
        self.write_fleet("fleet-unknown", {"alpha": self.job(
            "alpha", "ACTIVE", run_id=run_id, started=True,
            registrationBinding={"scopePreimages": {"scripts/alpha.py": None}},
        )})
        report = self.collect()
        row = self.run_row(report, run_id)
        self.assertEqual("DELIVERY_UNKNOWN", row["canonicalState"])
        self.assertFalse(row["resumable"])
        self.assertEqual("reconcile-exact-run-before-any-retry", row["resumeAction"])
        self.assertIn("delivery-unknown-no-duplicate", row["protections"])
        item = self.plan_item(report, run_id)
        self.assertFalse(item["resumeAllowed"])
        self.assertEqual(run_id, item["exactRunId"])

    def test_existing_source_edit_and_unproven_file_ownership_block_automatic_resume(self):
        target = self.base / "scripts" / "alpha.py"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("existing edit\n", encoding="utf-8")
        self.write_fleet("fleet-edits", {"alpha": self.job(
            "alpha", "ACTIVE", started=True,
            registrationBinding={"scopePreimages": {"scripts/alpha.py": None}},
        )})
        report = self.collect()
        job = report["fleets"][0]["jobs"][0]
        self.assertEqual("HOLD_EXISTING_EDITS", job["checkpointState"])
        self.assertFalse(job["resumable"])
        self.assertTrue(job["fileOwnership"]["existingSourceEdits"])
        self.assertIn("existing-source-edits-protected", job["reasons"])
        item = self.plan_item(report, "fleet-edits:alpha")
        self.assertFalse(item["resumeAllowed"])
        self.assertIn("existing-source-edits", item["protections"])

    def test_no_retry_terminal_success_and_failure_canonical_states(self):
        self.write_fleet("fleet-hold", {"alpha": self.job(
            "alpha", "ACTIVE", reason="provider_http_429 rate limited")})
        self.write_fleet("fleet-done", {"beta": self.job(
            "beta", "PASS", started=True, released=True)}, finalization={"status": "FINALIZED", "ok": True})
        self.write_fleet("fleet-failed", {"gamma": self.job(
            "gamma", "FAIL", started=True, released=True)}, finalization={"status": "INCOMPLETE", "ok": False})
        report = self.collect()
        fleets = {row["id"]: row for row in report["fleets"]}
        self.assertEqual("HOLD_NO_RETRY", fleets["fleet-hold"]["canonicalState"])
        self.assertEqual("COMPLETED", fleets["fleet-done"]["canonicalState"])
        self.assertEqual("FAILED", fleets["fleet-failed"]["jobs"][0]["canonicalState"])
        for row in list(report["fleets"]) + list(report["runs"]) + list(report["workJournals"]):
            self.assertIn(row["canonicalState"], resume.CANONICAL_STATES)

    def test_active_journal_gets_canonical_interrupted_state(self):
        journal_dir = self.base / "data" / "agent-handoff" / "codex-autonomy" / "task-open-abc123"
        self.write_json(journal_dir / "journal.json", {
            "schemaVersion": "awx.work_journal.v1",
            "taskId": "task-open-abc123",
            "agent": "codex",
            "purpose": "resume checkpoint",
            "plannedScope": ["scripts/alpha.py"],
            "status": "in_progress",
            "result": None,
            "startedAtUtc": self.preboot,
            "updatedAtUtc": self.preboot,
            "endedAtUtc": None,
            "events": [],
        })
        report = self.collect()
        row = report["workJournals"][0]
        self.assertEqual("INTERRUPTED_BY_REBOOT", row["canonicalState"])
        self.assertIn(row["canonicalState"], report["summary"]["canonicalStates"])
        self.assertGreaterEqual(report["summary"]["canonicalByType"]["workJournal"]["INTERRUPTED_BY_REBOOT"], 1)

    def test_compact_plan_and_export_receipt_are_available_and_read_only(self):
        receipt = self.base / "receipt" / "checkpoint-receipt.json"
        stream = io.StringIO()
        with redirect_stdout(stream):
            code = resume.main([
                "--root", str(self.base), "--compact", "--plan-resume",
                "--export-receipt", str(receipt),
            ])
        self.assertEqual(0, code)
        output = stream.getvalue()
        self.assertIn("POST_BOOT_CHECKPOINT_RESUME", output)
        self.assertIn("RESUME_PLAN", output)
        self.assertIn("RECEIPT_EXPORT", output)
        doc = json.loads(receipt.read_text(encoding="utf-8"))
        self.assertEqual("awx.post-boot-checkpoint-resume-receipt/v1", doc["schema"])
        self.assertTrue(doc["resumePlan"]["readOnly"])
        self.assertTrue(doc["safety"]["readOnly"])
        self.assertFalse(doc["safety"]["spawnsPaidCalls"])
        self.assertFalse(doc["safety"]["duplicatesInFlightOrUnknownDelivery"])
        self.assertFalse(doc["safety"]["revokesActiveCoordinatorClaims"])


if __name__ == "__main__":
    unittest.main()
