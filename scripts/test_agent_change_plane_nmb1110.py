"""Failure injection for change-plane admission, sealing and diagnostics."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_change_plane as plane


class ChangePlaneFailureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = plane.Store(self.root)
        self.intent = {
            "intentId": "ci-fixture", "agent": "sol", "taskId": "fixture",
            "state": "proposed", "targets": [{"path": "scripts/x.py", "sha256": None}],
            "surfaces": [], "ttlMinutes": 90,
        }
        self.state = {"schemaVersion": plane.SCHEMA, "intents": [self.intent]}
        self.store.save(self.state)
        self.ps = mock.patch.object(plane.scope, "run_ps").start()
        self.notes = mock.patch.object(plane.scope, "journal_note", return_value=True).start()
        self.addCleanup(mock.patch.stopall)

    def call(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = plane.main(["--root", str(self.root), *args])
        return code, json.loads(out.getvalue().splitlines()[-1]), err.getvalue()

    def result(self, code, row):
        return subprocess.CompletedProcess([], code, json.dumps(row), "")

    def test_nonzero_precheck_cannot_admit_or_run_begin(self):
        self.ps.side_effect = [
            self.result(5, {"targetConflict": {"allowed": True}, "reason": "precheck-failed"}),
            self.result(0, {"acquired": True}),
        ]
        code, row, _ = self.call("admit", "--intent", "ci-fixture")
        self.assertNotEqual(code, 0)
        self.assertFalse(row.get("admitted", False))
        self.assertEqual(self.ps.call_count, 1)
        self.assertIn("precheck-failed", row["reason"])

    def test_precheck_missing_conflict_evidence_cannot_admit(self):
        self.ps.side_effect = [self.result(0, {}), self.result(0, {"acquired": True})]
        code, row, _ = self.call("admit", "--intent", "ci-fixture")
        self.assertNotEqual(code, 0)
        self.assertFalse(row.get("admitted", False))
        self.assertEqual(self.ps.call_count, 1)

    def test_nonboolean_precheck_evidence_cannot_admit(self):
        self.ps.side_effect = [self.result(0, {"targetConflict": {"allowed": "false"}}),
                               self.result(0, {"acquired": True})]
        code, _, _ = self.call("admit", "--intent", "ci-fixture")
        self.assertNotEqual(code, 0)
        self.assertEqual(self.ps.call_count, 1)

    def test_begin_receipt_without_lease_identity_is_not_admitted(self):
        self.ps.side_effect = [self.result(0, {"targetConflict": {"allowed": True}}),
                               self.result(0, {"acquired": True})]
        code, row, _ = self.call("admit", "--intent", "ci-fixture")
        self.assertEqual(code, 6)
        self.assertFalse(row["admitted"])
        self.assertEqual(self.store.load()["intents"][0]["state"], "proposed")

    def test_nonzero_begin_with_acquired_payload_is_not_success(self):
        self.ps.side_effect = [self.result(0, {"targetConflict": {"allowed": True}}),
                               self.result(6, {"acquired": True})]
        code, row, _ = self.call("admit", "--intent", "ci-fixture")
        self.assertEqual(code, 6)
        self.assertFalse(row["admitted"])
        self.assertEqual(self.store.load()["intents"][0]["state"], "proposed")
        self.assertEqual(self.store.read_events()[-1]["type"], "intent.admit_failed")

    def test_summary_exception_is_nonzero_and_not_retried(self):
        with mock.patch.object(plane.scope, "lease_summary",
                               side_effect=plane.scope.ScopeError("fixture-summary-failed")) as summary:
            code, row, _ = self.call("status")
        self.assertEqual(code, 6)
        self.assertIn("fixture-summary-failed", row["reason"])
        self.assertEqual(summary.call_count, 1)

    def test_replacement_or_unreadable_lease_cannot_be_sealed(self):
        lease_file = self.root / plane.LOCKS_REL / "ci-fixture.lock" / "lease.json"
        lease_file.parent.mkdir(parents=True)
        lease_file.write_text('{"ownerId":"original"}', encoding="utf-8")
        fingerprint = plane.sha_file(lease_file)
        self.intent.update(state="admitted", fence="f-1", lease={
            "topic": "ci-fixture", "ownerId": "original", "leaseName": "ci-fixture.lock",
            "fingerprint": fingerprint,
        })
        self.store.save(self.state)
        rows = {"sourceLeases": [{"topic": "ci-fixture", "status": "active",
                                  "ownerHash": plane.sha_text("original")}]}
        for mode in ("replaced", "read-error"):
            with self.subTest(mode=mode):
                lease_file.write_text('{"ownerId":"replacement"}', encoding="utf-8")
                with mock.patch.object(plane.scope, "lease_summary", return_value=rows), \
                     mock.patch.object(plane, "sha_file", return_value=None) if mode == "read-error" else contextlib.nullcontext():
                    code, row, _ = self.call("seal", "--intent", "ci-fixture", "--fence", "f-1")
                self.assertEqual(code, 6)
                self.assertFalse(row["sealed"])
                self.assertIn("identity", row.get("reason", ""))
                self.assertEqual(self.store.load()["intents"][0]["state"], "admitted")

    def test_journal_exception_and_rejection_emit_redacted_cause(self):
        for effect in (OSError("private fixture text"), None):
            with self.subTest(effect=type(effect).__name__):
                self.notes.side_effect = effect
                self.notes.return_value = False
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    ok = plane.journal_note_best_effort(self.root, "fixture", "public note")
                self.assertFalse(ok)
                self.assertIn("journal-note", err.getvalue())
                self.assertNotIn("private fixture text", err.getvalue())


if __name__ == "__main__":
    unittest.main()
