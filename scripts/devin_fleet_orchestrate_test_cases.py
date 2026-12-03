"""Offline manifest status and finalization cases for the orchestrator suite."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import devin_fleet_orchestrate as fleet
import devin_fleet_parallel_ext as pext


RID_A = "20261125-173130-task-one-abcdef"
RID_B = "20261125-173131-task-two-123456"

def run_cli(argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = fleet.main(argv)
    text = buf.getvalue().strip()
    return code, (json.loads(text) if text else None)

class StatusTests(unittest.TestCase):
    def _manifest(self, td, run_ids=(RID_A, RID_B)):
        doc = {"schema": "devin-fleet-orchestrate/v1",
               "store": r"X:\store",
               "workers": [{"index": i, "worker": "f-w%d" % i,
                            "title": "t%d" % i, "access": "edit",
                            "allowed_paths": ["scripts/%d.py" % i],
                            "run_id": r, "terminal": False,
                            "accepted": None, "released": False}
                           for i, r in enumerate(run_ids)]}
        p = Path(td) / "m.json"
        p.write_text(json.dumps(doc), encoding="utf-8")
        return p
    def _batch(self, terminal_b=True):
        return {"ok": True,
                "runs": [{"run_id": RID_A, "state": "DONE", "terminal": True,
                          "accepted": True, "acceptanceStatus": "PASS"},
                         {"run_id": RID_B, "state": "DONE" if terminal_b
                          else "RUNNING", "terminal": terminal_b,
                          "accepted": terminal_b,
                          "acceptanceStatus": "PASS" if terminal_b
                          else "UNKNOWN"}]}
    def test_compact_rows_and_all_terminal(self):
        with mock.patch.object(fleet, "run_devin_sub",
                               lambda *a, **k: self._batch(False)), \
             tempfile.TemporaryDirectory() as td:
            code, out = run_cli(["status", "--manifest",
                                 str(self._manifest(td))])
            self.assertEqual(code, 0)
            self.assertFalse(out["allTerminal"])
            self.assertEqual(out["runs"][0]["accepted"], True)
        with tempfile.TemporaryDirectory() as td:
            m = Path(td) / "empty.json"
            m.write_text(json.dumps({"workers": [{"worker": "w",
                                                  "access": "read-only",
                                                  "run_id": None}]}),
                         encoding="utf-8")
            code, out = run_cli(["status", "--manifest", str(m)])
            self.assertEqual(code, 1)
            self.assertIn("no run_ids", out["reason"])
    def test_status_reads_duplicate_registration_once(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(
            fleet, "run_devin_sub", return_value=self._batch()
        ) as status:
            manifest = self._manifest(td, run_ids=(RID_A, RID_A))
            code, out = run_cli(["status", "--manifest", str(manifest)])
        self.assertEqual(code, 0)
        self.assertEqual(status.call_args.args[0], ["status", "--run-id", RID_A])
        self.assertEqual(len(out["runs"]), 2)

    def test_recovery_reports_the_account_gate_and_preserves_native_start_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bridge = root / "devin-sub" / "devin_sub.py"
            gate = root / "devin-dispatch" / "ratelimit-cooldown.json"
            gate.parent.mkdir()
            gate.write_text(json.dumps({"scopeVersion": 1, "account": {"active": False, "cooldownUntilUtc": "2999-01-01T00:00:00Z"}, "recovery": {"probePending": True}, "ramp": {"cap": 6}}), encoding="utf-8")
            native = {"ok": True, "runs": [{"run_id": RID_A, "state": "PENDING", "started": False,
                       "returned": False, "terminal": False, "reason": "cpu_wait"}]}
            with mock.patch.object(fleet, "run_devin_sub", return_value=native):
                code, out = run_cli(["status", "--manifest", str(self._manifest(td, run_ids=(RID_A,))),
                                     "--devin-sub", str(bridge), "--recovery"])
        self.assertEqual(code, 0)
        self.assertEqual((out["recovery"]["state"], out["recovery"]["ramp"]["cap"], out["recovery"]["recovery"]["probePending"]), ("account_cooldown_wait", 6, True))
        self.assertFalse(out["runs"][0]["started"])
        self.assertEqual(out["runs"][0]["reasonCode"], "cpu_wait")

    def test_cooldown_expiry_and_confirmed_recovery_are_distinct(self):
        from datetime import datetime, timezone
        import devin_fleet_parallel_ext as ext
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bridge = root / "devin-sub" / "devin_sub.py"
            gate = root / "devin-dispatch" / "ratelimit-cooldown.json"
            gate.parent.mkdir()
            deadline = "2026-01-01T00:00:00Z"
            now = datetime(2026, 1, 2, tzinfo=timezone.utc)
            for recovered, expected in [("2025-01-01T00:00:00Z", "account_recovery_unconfirmed"),
                                         (deadline, "account_recovery_confirmed")]:
                gate.write_text(json.dumps({"scopeVersion": 1,
                    "account": {"cooldownUntilUtc": deadline, "recoveredUntilUtc": recovered}, "models": {
                    "swe-2-1-max": {"cooldownUntilUtc": deadline}}}), encoding="utf-8")
                states = ext.account_admission_status(bridge, now, ("swe-2-1-max",))
                self.assertEqual((states["state"], states["models"]["swe-2-1-max"]["state"]),
                                 (expected, "model_recovery_unconfirmed"))

class FinalizeTests(unittest.TestCase):
    def _manifest(self, td):
        return StatusTests._manifest(self, td)

    def test_duplicate_receipt_cannot_accept_or_release_two_scopes(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(fleet, "run_process", return_value={"status": "released"}) as release, \
             mock.patch.object(fleet, "run_devin_sub", return_value=StatusTests._batch(self)) as status, \
             mock.patch("devin_fleet_parallel_ext.publish_runtime_completion_detail", return_value={"ok": True}) as publish:
            manifest = StatusTests._manifest(self, td, run_ids=(RID_A, RID_A))
            preimage = manifest.read_bytes()
            code, out = run_cli(["finalize", "--manifest", str(manifest)])
            self.assertEqual((code, out["ok"], out.get("reason")), (1, False, "duplicate_run_binding"))
            self.assertEqual(manifest.read_bytes(), preimage)
            status.assert_not_called()
            publish.assert_not_called()
            release.assert_not_called()

    def test_ambiguous_or_unpublished_status_cannot_release_claim(self):
        done = {"run_id": RID_A, "state": "DONE", "terminal": True,
                "accepted": True, "acceptanceStatus": "PASS"}
        waiting = {"run_id": RID_A, "state": "NEEDS_CONFIRM", "terminal": True,
                   "returned": False, "awaitingLatePublication": True}
        for label, rows in (
            ("ambiguous", [{"run_id": RID_A, "state": "DELIVERY_UNKNOWN"}, done]),
            ("late publication", [waiting]),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as td, \
                 mock.patch.object(fleet, "run_process") as release, \
                 mock.patch.object(fleet, "run_devin_sub", return_value={"ok": True, "runs": rows}), \
                 mock.patch("devin_fleet_parallel_ext.publish_runtime_completion_detail",
                            return_value={"ok": True}) as publish:
                manifest = StatusTests._manifest(self, td, run_ids=(RID_A,))
                code, out = run_cli(["finalize", "--manifest", str(manifest)])
                self.assertEqual(code, 1)
                self.assertFalse(out["allTerminal"])
                self.assertFalse(out["allAccepted"])
                self.assertEqual(out["stillOpen"], ["f-w0"])
                publish.assert_not_called()
                release.assert_not_called()

    def test_terminal_releases_claims_and_updates_manifest(self):
        seen = []
        def fake_proc(argv, timeout=180):
            seen.append(list(argv))
            return {"status": "released", "exit": 0}
        with mock.patch.object(fleet, "run_process", fake_proc), \
             mock.patch.object(fleet, "run_devin_sub",
                               lambda *a, **k: StatusTests._batch(self)), \
             tempfile.TemporaryDirectory() as td:
            m = self._manifest(td)
            code, out = run_cli(["finalize", "--manifest", str(m)])
            self.assertEqual(code, 0)
            self.assertTrue(out["allTerminal"])
            self.assertEqual(out["released"], ["f-w0", "f-w1"])
            self.assertEqual([a[3] for a in seen], ["release-edit"] * 2)
            self.assertEqual(out["verifyChat"]["status"], "skipped")
            doc = json.loads(m.read_text(encoding="utf-8"))
            self.assertTrue(all(w["released"] for w in doc["workers"]))
    def test_open_workers_block_verify_but_done_claims_release(self):
        def fake_proc(argv, timeout=180):
            return {"status": "released", "exit": 0}

        running = StatusTests._batch(self, terminal_b=False)
        partially_observed = {"ok": False, "runs": [running["runs"][0], {"run_id": RID_B, "state": "UNKNOWN"}]}
        for status in (running, partially_observed):
            with self.subTest(batch_ok=status["ok"]), mock.patch.object(fleet, "run_process", fake_proc), \
                 mock.patch.object(fleet, "run_devin_sub", return_value=status), tempfile.TemporaryDirectory() as td:
                code, out = run_cli(["finalize", "--manifest",
                                     str(self._manifest(td)), "--verify-chat"])
                self.assertEqual(code, 1)
                self.assertEqual(out["released"], ["f-w0"])
                self.assertEqual(out["stillOpen"], ["f-w1"])
                self.assertEqual(out["verifyChat"]["reason"], "edit_workers_open")
    def test_verify_chat_missing_and_ran(self):
        def fake_proc(argv, timeout=180):
            if "release-edit" in argv:
                return {"status": "released", "exit": 0}
            return {"status": "ok", "exit": 0}
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "absent.py"
            with mock.patch.object(fleet, "VERIFY_CYCLE", missing), \
                 mock.patch.object(fleet, "run_process", fake_proc), \
                 mock.patch.object(fleet, "run_devin_sub",
                                   lambda *a, **k: self._batch_true()):
                code, out = run_cli(["finalize", "--manifest",
                                     str(self._manifest(td)),
                                     "--verify-chat"])
                self.assertEqual(code, 1)
                self.assertEqual(out["verifyChat"]["status"],
                                 "missing_script")
            real = Path(td) / "chat_patch_verify_cycle.py"
            real.write_text("print('{}')\n", encoding="utf-8")
            seen = []
            def cap_proc(argv, **kw):
                seen.append(argv)
                return fake_proc(argv, **kw)
            with mock.patch.object(fleet, "VERIFY_CYCLE", real), \
                 mock.patch.object(fleet, "run_process", cap_proc), \
                 mock.patch.object(fleet, "run_devin_sub",
                                   lambda *a, **k: self._batch_true()):
                code, out = run_cli(["finalize", "--manifest",
                                     str(self._manifest(td)),
                                     "--verify-chat"])
                self.assertEqual(code, 0)
                self.assertEqual(out["verifyChat"]["status"], "ran")
                self.assertEqual(out["verifyChat"]["exit"], 0)
                vc = [a for a in seen if "chat_patch_verify_cycle.py" in str(a)]
                self.assertTrue(vc and "--target" in vc[0] and "main" in vc[0], vc)
    def _batch_true(self):
        return StatusTests._batch(self, terminal_b=True)
    def test_verify_chat_uses_manifest_store_and_honors_the_scheduled_owner(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            default_store = root / "var/central-coord"
            auto_state = root / "var/chat-vibe-refresh/automatic/state.json"
            auto_state.parent.mkdir(parents=True)
            auto_state.write_text('{"target":"main"}', encoding="utf-8")
            for store in (default_store, root / "custom-store"):
                with self.subTest(store=store), mock.patch.object(
                    fleet, "REPO_ROOT", root
                ), mock.patch.object(fleet, "DEFAULT_STORE", default_store), mock.patch.object(
                    fleet, "run_devin_sub", return_value=self._batch_true()
                ), mock.patch.object(pext, "observe_verified_tickets", return_value=[], create=True) as observed, \
                    mock.patch.object(fleet, "run_verify_cycle", return_value={
                        "status": "ran", "exit": 0, "verifiedTicketIds": ["ticket-f-w0", "ticket-f-w1"]
                    }) as verify:
                    m = self._manifest(td)
                    doc = json.loads(m.read_text(encoding="utf-8"))
                    doc["store"] = str(store)
                    for worker in doc["workers"]:
                        worker.update(released=True, verifyTicketId="ticket-" + worker["worker"])
                    m.write_text(json.dumps(doc), encoding="utf-8")
                    code, out = run_cli(["finalize", "--manifest", str(m), "--verify-chat"])
                    if store == default_store:
                        self.assertEqual(code, 1)
                        self.assertEqual(out["verifyChat"]["status"], "queued")
                        verify.assert_not_called()
                        observed.return_value = ["ticket-f-w0", "ticket-f-w1"]
                        code, out = run_cli(["finalize", "--manifest", str(m), "--verify-chat"])
                        self.assertEqual(code, 0)
                        self.assertEqual(out["verifyChat"]["status"], "observed")
                        verify.assert_not_called()
                    else:
                        self.assertEqual(code, 0)
                        verify.assert_called_once_with(
                            target="main", store=str(store), ticket_ids=["ticket-f-w0", "ticket-f-w1"]
                        )
                    self.assertEqual(len(out["verifyChat"]["ticketIds"]), 2)
    def test_dry_run_releases_without_mutating(self):
        with mock.patch.object(fleet, "run_process",
                               lambda *a, **k: self.fail("no proc")), \
             mock.patch.object(fleet, "run_devin_sub",
                               lambda *a, **k: self._batch_true()), \
             tempfile.TemporaryDirectory() as td:
            m = self._manifest(td)
            code, out = run_cli(["finalize", "--manifest", str(m),
                                 "--dry-run"])
            self.assertEqual(code, 0)
            self.assertEqual(out["released"], ["f-w0", "f-w1"])
            doc = json.loads(m.read_text(encoding="utf-8"))
            self.assertFalse(any(w["released"] for w in doc["workers"]))
