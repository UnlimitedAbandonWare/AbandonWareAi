"""Synthetic launch-state prerequisites; no user sessions or provider calls."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import checkpoint_doctor as doctor


class LaunchBindingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "data/agent-handoff/codex-autonomy/fixture/state.md"
        self.state.parent.mkdir(parents=True)
        self.doc = {
            "schemaVersion": doctor.CONTINUITY_SCHEMA, "taskId": "fixture",
            "revision": 1, "instructionRef": "user:fixture", "observedAt": "2026-10-08T11:00:00Z",
            "goal": "Synthetic private text not for receipt", "nonGoals": ["No network"],
            "taskStatus": "active", "supersedes": None, "deliverables": [],
            "remaining": ["Check"], "blockers": [], "nextAction": "Check",
            "accessFailures": [], "preferenceEvents": [],
        }
        self.save()

    def save(self):
        self.state.write_text("continuity: " + json.dumps(self.doc) + "\n", encoding="utf-8")

    def check(self, **changes):
        args = dict(root=self.root, task_id="fixture", latest_ref="user:fixture", expected_revision=1)
        args.update(changes)
        return doctor.check_launch_state(**args)

    def test_active_binding_returns_exact_digest_without_goal_text(self):
        before = self.state.read_bytes()
        result = self.check()
        self.assertTrue(result["allowed"])
        self.assertEqual(result["scope"], "state-binding-only")
        self.assertEqual(result["stateSha256"], hashlib.sha256(before).hexdigest())
        self.assertNotIn(self.doc["goal"], json.dumps(result))
        self.assertNotIn("actionAuthorized", result)
        self.assertEqual(before, self.state.read_bytes())
        self.assertFalse(self.state.with_name("state.md.write-lock").exists())

    def test_paused_cancelled_completed_are_not_launchable(self):
        for status in ("paused", "cancelled", "completed"):
            with self.subTest(status=status):
                self.doc["taskStatus"] = status
                self.save()
                self.assertTrue(doctor.check_continuity(self.state)["allowed"])
                result = self.check()
                self.assertFalse(result["allowed"])
                self.assertIn("task-not-active", result["errors"])

    def test_stale_task_revision_and_instruction_are_rejected(self):
        for key, value, error in (("taskId", "other", "state-task-mismatch"),
                                  ("revision", 2, "state-revision-conflict"),
                                  ("instructionRef", "user:old", "latest-instruction-mismatch")):
            with self.subTest(key=key):
                original = self.doc[key]
                self.doc[key] = value
                self.save()
                self.assertIn(error, self.check()["errors"])
                self.doc[key] = original

    def test_invalid_caller_inputs_are_refused_before_any_file_read(self):
        cases = [{"task_id": "../fixture"}, {"task_id": ".env"}, {"task_id": ""},
                 {"latest_ref": "summary:fixture"}, {"latest_ref": "user:"},
                 {"latest_ref": "user:x\nprivate"}, {"expected_revision": True},
                 {"expected_revision": 0}, {"expected_revision": None},
                 {"expected_state_sha256": "bad"}]
        with patch.object(doctor, "file_digest", side_effect=AssertionError("unexpected read")):
            for values in cases:
                with self.subTest(values=values):
                    self.assertEqual(self.check(**values)["errors"], ["launch-binding-input-invalid"])

    def test_existing_cas_writer_is_not_bypassed_or_deleted(self):
        lock = self.state.with_name("state.md.write-lock")
        lock.write_bytes(b"other writer")
        before = self.state.read_bytes()
        self.assertFalse(self.check()["allowed"])
        self.assertEqual(lock.read_bytes(), b"other writer")
        self.assertEqual(self.state.read_bytes(), before)

    def test_state_read_happens_under_existing_cas_lock(self):
        original = doctor.check_continuity

        def inspect(*args, **kwargs):
            with self.assertRaisesRegex(ValueError, "state-writer-conflict"):
                with doctor.state_write_lock(self.state):
                    self.fail("competing writer acquired lock")
            return original(*args, **kwargs)

        with patch.object(doctor, "check_continuity", side_effect=inspect):
            self.assertTrue(self.check()["allowed"])

    def test_uncooperative_mutation_during_read_is_rejected(self):
        original = doctor.check_continuity

        def mutate(*args, **kwargs):
            result = original(*args, **kwargs)
            self.doc["revision"] = 2
            self.save()
            return result

        with patch.object(doctor, "check_continuity", side_effect=mutate):
            self.assertIn("state-preimage-conflict", self.check()["errors"])
        self.assertEqual(doctor.read_contract(self.state)["revision"], 2)
        self.assertFalse(self.state.with_name("state.md.write-lock").exists())

    def test_fingerprint_recheck_rejects_even_non_contract_byte_changes(self):
        receipt = self.check()
        with self.state.open("a", encoding="utf-8") as stream:
            stream.write("changed: synthetic\n")
        result = self.check(expected_state_sha256=receipt["stateSha256"])
        self.assertEqual(result["errors"], ["state-fingerprint-conflict"])

    def test_missing_malformed_and_extra_fields_are_refused(self):
        for content in ("not a contract", "continuity: {}", "continuity: NaN",
                        "continuity: " + json.dumps(dict(self.doc, extra=True))):
            with self.subTest(content=content[:30]):
                self.state.write_text(content, encoding="utf-8")
                self.assertFalse(self.check()["allowed"])
        self.state.unlink()
        self.assertFalse(self.check()["allowed"])

    def test_path_privacy_gate_precedes_state_read_and_lock(self):
        with patch.object(doctor, "file_digest", side_effect=ValueError("delivery-path-protected")), \
                patch.object(doctor, "read_contract", side_effect=AssertionError("unexpected read")), \
                patch.object(doctor, "state_write_lock", side_effect=AssertionError("unexpected lock")):
            self.assertFalse(self.check()["allowed"])

    def test_cli_returns_machine_receipt_and_refuses_stale_revision(self):
        command = [sys.executable, "-B", str(Path(doctor.__file__)), "--root", str(self.root),
                   "--check-launch", "--task-id", "fixture", "--latest-instruction-ref", "user:fixture"]
        for revision, code in ((1, 0), (2, 5)):
            result = subprocess.run(command + ["--expected-revision", str(revision)],
                                    capture_output=True, text=True, encoding="utf-8", timeout=10)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertEqual(json.loads(result.stdout)["allowed"], code == 0)


if __name__ == "__main__":
    unittest.main()
