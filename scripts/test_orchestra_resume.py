"""Regression tests for versioned Orchestra continuation evidence."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import orchestra_resume as resume
import orchestra_signal as signal


class ResumeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        repo = Path(resume.__file__).resolve().parents[1]
        for name in (*resume.TOOLS, resume.SKILL):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((repo / name).read_bytes())
        guards = [patch.object(resume, "__file__", str(self.root / resume.TOOLS[0])),
                  patch.object(resume, "checkout_head", return_value="a" * 40)]
        for guard in guards:
            guard.start()
            self.addCleanup(guard.stop)
        self.store = self.root / "store"
        self.source = "source.py"
        self.write(self.source, "original")
        first = self.new("codex", "agy", "initial")
        second = self.new("codex", "agy", "second", first)
        self.identity = {"taskId": "hybrid-fixture", "parentId": first, "signalId": second,
                         "store": "store", "receiver": "agy"}
        self.receipt_path = "fixture-checkpoint.json"

    def write(self, path, body):
        (self.root / path).write_text(body, encoding="utf-8")

    def new(self, sender, receiver, name, parent=None):
        from types import SimpleNamespace

        args = SimpleNamespace(store=str(self.store), sender=sender, to=receiver, kind="verify-finding",
                               lane=None, priority="P2", evidence_tier="evidence_needed", summary=name,
                               notes="Scoped heartbeat verification pending", files=[self.source],
                               parent=parent, from_task="hybrid-fixture", from_chat=None, budget_live=0,
                               budget_restarts=0, continuation=True)
        child = signal.cmd_new(args)["id"]
        if parent is not None:
            signal.cmd_link(SimpleNamespace(store=str(self.store), parent=parent, child=child))
        return child

    def freeze(self, identity=None):
        packet = resume.observe(self.root, identity or self.identity)
        self.write(self.receipt_path, json.dumps(packet))
        return resume.digest((self.root / self.receipt_path).read_bytes())

    def assert_hold(self, expected, checkpoint_sha):
        with self.assertRaisesRegex(ValueError, expected):
            resume.check(self.root, self.receipt_path, checkpoint_sha)

    def test_pass_both_client_directions_under_same_task(self):
        checked = resume.check(self.root, self.receipt_path, self.freeze())
        self.assertEqual(checked["status"], "PASS")
        self.assertEqual(checked["executedValidatorSha256"],
                         resume.digest((self.root / resume.VALIDATOR).read_bytes()))
        previous = self.identity["signalId"]
        reply = self.new("agy", "codex", "returned", previous)
        identity = dict(self.identity, parentId=previous, signalId=reply, receiver="codex")
        checked_reply = resume.check(self.root, self.receipt_path, self.freeze(identity))
        self.assertEqual(checked_reply["identity"], identity)
        self.assertNotEqual(checked["checkpointSha256"], checked_reply["checkpointSha256"])

    def test_changed_record_with_same_id_is_not_resumed(self):
        checkpoint_sha = self.freeze()
        target = signal.find_signal(self.store, self.identity["signalId"])
        value = json.loads(target.read_text(encoding="utf-8"))
        value["status"] = "routed"
        target.write_text(json.dumps(value), encoding="utf-8")
        self.assertEqual(signal.signal_id(value), self.identity["signalId"])
        self.assert_hold("signal-revision-changed", checkpoint_sha)

    def test_changed_validator_is_refused_before_executing(self):
        checkpoint_sha = self.freeze()
        marker = self.root / "ran-stale-validator"
        with (self.root / resume.VALIDATOR).open("a", encoding="utf-8") as stream:
            stream.write(f"\nPath({str(marker)!r}).touch()\n")
        self.assert_hold("tool-revision-changed", checkpoint_sha)
        self.assertFalse(marker.exists())

    def test_wrong_recipient_and_duplicate_signal_are_refused(self):
        child = signal.find_signal(self.store, self.identity["signalId"])
        wrong = self.store / "inbox/grokbot" / child.name
        wrong.parent.mkdir()
        wrong.write_bytes(child.read_bytes())
        with self.assertRaisesRegex(ValueError, "missing-or-ambiguous-signal"):
            resume.observe(self.root, self.identity)
        child.unlink()
        with self.assertRaisesRegex(ValueError, "direction-mismatch"):
            resume.observe(self.root, self.identity)

    def test_checkpoint_digest_and_source_preimage_are_independent(self):
        checkpoint_sha = self.freeze()
        self.assert_hold("checkpoint-fingerprint-mismatch", "0" * 64)
        self.write(self.source, "changed")
        self.assert_hold("source-preimage-changed", checkpoint_sha)

    def test_protected_receipt_is_rejected_before_open(self):
        with patch.object(resume, "exact_file") as loader:
            with self.assertRaisesRegex(ValueError, "protected-or-invalid-path"):
                resume.check(self.root, "nested/auth.json", "0" * 64)
        loader.assert_not_called()


if __name__ == "__main__":
    unittest.main()
