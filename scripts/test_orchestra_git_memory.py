import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import orchestra_git_memory as memory
from orchestra_signal import SignalError, blank_signal, signal_id


class GitMemoryTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="orchestra-git-memory-")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.git("init", "-q", "-b", "topic")
        self.git("config", "user.name", "Synthetic")
        self.git("config", "user.email", "synthetic@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.git("remote", "add", "origin", "https://github.com/test/repo.git")
        (self.root / "README.md").write_text("fixture", encoding="utf-8")
        self.head = self.commit("README.md")
        self.scope = memory.Scope("test/repo", "topic", "fixture")
        self.draft = {
            "phase": "handoff", "sender": "gptpro", "recipient": "codex",
            "baseCommit": self.head, "sourceCommit": self.head,
            "files": {"README.md": self.git("rev-parse", "HEAD:README.md")},
            "requirements": ["Retain the original work item"],
            "checks": ["Fixture check passed"], "next": "Check README.md",
        }

    def git(self, *args):
        proc = subprocess.run(["git", "-C", str(self.root), *args],
                              capture_output=True, check=True, encoding="utf-8")
        return proc.stdout.strip()

    def commit(self, path):
        self.git("add", "--", path)
        self.git("commit", "-qm", "Synthetic fixture")
        return self.git("rev-parse", "HEAD")

    def prepare(self, draft=None):
        return memory.prepare(self.root, self.scope, draft or self.draft)

    def publish(self, draft=None):
        packet = self.prepare(draft)
        return packet, self.commit(packet["path"])

    def restore(self, packet, publication, sender="gptpro", receiver="codex", **kwargs):
        return memory.restore(self.root, self.scope, publication, sender,
                              packet["signalId"], receiver, **kwargs)

    def test_two_directional_restore_and_ack(self):
        first, first_commit = self.publish()
        restored = self.restore(first, first_commit)
        self.assertEqual("current-source-scope", restored["sourceStatus"])
        self.assertEqual("Check README.md", restored["memory"]["next"])
        self.assertEqual(self.head, restored["sourceCommit"])
        self.assertEqual(first_commit, restored["publicationCommit"])
        reverse = dict(self.draft, sender="codex", recipient="gptpro", phase="restored",
                       parent=restored["reference"], checks=["Executed fixture check"])
        reply, answer_commit = self.publish(reverse)
        answer = self.restore(reply, answer_commit, sender="codex", receiver="gptpro")
        self.assertEqual("receipt-matches-publication", answer["parentStatus"])
        self.assertEqual("reported", answer["restoreEvidence"])
        self.assertEqual(first["signalId"], answer["memory"]["parent"]["id"])
        repeat = self.prepare(reverse)
        self.assertFalse(repeat["created"])
        self.assertEqual(reply["signalId"], repeat["signalId"])
        next_draft = dict(self.draft, parent=answer["reference"],
                          next="Check linked follow-up")
        follow_up, follow_commit = self.publish(next_draft)
        self.assertEqual("Check linked follow-up",
                         self.restore(follow_up, follow_commit)["memory"]["next"])

    def test_legacy_self_ack_is_historical_and_never_current_receipt(self):
        def publish(event, parent):
            files = self.draft["files"]
            notes = dict(
                repository=self.scope.repository, branch=self.scope.branch, origin="gptpro",
                event=event, verification="static_only", source_commit=self.head,
                files=[{"path": path, "blob_sha": oid} for path, oid in files.items()],
            )
            if parent:
                notes["in_reply_to"] = parent
            sig = blank_signal(SimpleNamespace(
                from_task=self.scope.task, from_chat=None, parent=parent, sender="gptpro",
                kind="verify-finding", lane=None, priority="P2", evidence_tier="보고됨",
                summary=f"event={event}; commit={self.head};", notes=json.dumps(notes),
                files=list(files), budget_live=0, budget_restarts=0,
            ))
            relpath = memory.record_path("gptpro", sig["id"])
            path = self.root / relpath
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(sig), encoding="utf-8")
            return sig["id"], self.commit(relpath)

        first, _ = publish("source_verified", None)
        sid, commit = publish("ack", first)
        receipt = memory.restore(self.root, self.scope, commit, "gptpro", sid, "codex")
        self.assertEqual("historical-self-ack", receipt["restoreEvidence"])
        self.assertEqual("legacy-self-ack", receipt["parentStatus"])
        self.assertFalse(receipt["resumeAllowed"])

    def test_concurrent_prepare_and_missing_publication_recovery(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = list(pool.map(lambda _: self.prepare(), range(2)))
        self.assertEqual(first["signalId"], second["signalId"])
        self.assertEqual(first["blobSha256"], second["blobSha256"])
        self.assertEqual([False, True], sorted((first["created"], second["created"])))
        with self.assertRaisesRegex(SignalError, "publication-file-missing"):
            self.restore(first, self.head)
        publication = self.commit(first["path"])
        self.assertEqual(first["signalId"], self.restore(first, publication)["signalId"])

    @unittest.skipUnless(os.name == "nt", "Windows DOS path fallback")
    def test_prepare_allows_sender_directory_created_during_path_check(self):
        import ntpath

        native_lookup = ntpath._getfinalpathname
        sender_directory = self.root / memory.STORE / "outbox" / "gptpro"
        leaf_lookups = 0

        def lookup(value):
            nonlocal leaf_lookups
            path = Path(value)
            if path.parent == sender_directory and path.suffix == ".json":
                leaf_lookups += 1
                if leaf_lookups == 3:
                    # Native resolution has remembered the absent parent. A
                    # competing prepare now creates it before DOS verification.
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        pool.submit(sender_directory.mkdir, parents=True, exist_ok=True).result()
            return native_lookup(value)

        with patch.object(ntpath, "_getfinalpathname", side_effect=lookup):
            first = self.prepare()
        self.assertTrue(first["created"])
        self.assertEqual(first["blobSha256"], self.prepare()["blobSha256"])

    def test_current_worktree_drift_cannot_reuse_source_verification(self):
        packet, publication = self.publish()
        (self.root / "README.md").write_text("other version", encoding="utf-8")
        self.assertEqual("historical-source-scope",
                         self.restore(packet, publication)["sourceStatus"])
        with self.assertRaisesRegex(SignalError, "source-scope-not-current"):
            self.prepare(dict(self.draft, next="Should not advertise verified drift"))

    def test_wrong_scope_direction_and_unknown_draft_fields(self):
        packet, publication = self.publish()
        for scope in (memory.Scope("other/repo", "topic", "fixture"),
                      memory.Scope("test/repo", "other", "fixture"),
                      memory.Scope("test/repo", "topic", "other")):
            with self.subTest(scope=scope), self.assertRaises(SignalError):
                memory.restore(self.root, scope, publication, "gptpro", packet["signalId"], "codex")
        with self.assertRaisesRegex(SignalError, "direction-mismatch"):
            self.restore(packet, publication, receiver="gptpro")
        with self.assertRaises(SignalError):
            self.prepare(dict(self.draft, rawSession="unapproved field"))
        with self.assertRaisesRegex(SignalError, "unsafe-memory-text"):
            self.prepare(dict(self.draft, next="Send to someone@example.invalid"))

    def test_private_conversation_locations_stay_out_of_memory(self):
        for next_check in ("Read https://chatgpt.com/share/fixture-example",
                           "Read https://chatgpt.com/c/fixture-example",
                           "Read /home/example/private/journal.json",
                           "Use raw-session-id: synthetic-fixture"):
            with self.subTest(next_check=next_check):
                with self.assertRaisesRegex(SignalError, "unsafe-memory-text"):
                    self.prepare(dict(self.draft, next=next_check))

    def test_connector_snapshot_detects_changed_bytes_and_labels_proof(self):
        packet, publication = self.publish()
        raw = (self.root / packet["path"]).read_bytes()
        blob = self.git("rev-parse", publication + ":" + packet["path"])
        snapshot = (raw, blob)
        receipt = self.restore(packet, publication, snapshot=snapshot)
        self.assertEqual("git-object", receipt["publicationEvidence"])
        with self.assertRaisesRegex(SignalError, "snapshot-blob-mismatch"):
            self.restore(packet, publication, snapshot=(raw + b" ", blob))
        with self.assertRaisesRegex(SignalError, "publication-file-missing"):
            self.restore(packet, self.head, snapshot=snapshot)
        unbound = self.restore(packet, "a" * 40, snapshot=snapshot)
        self.assertEqual("snapshot-unbound", unbound["publicationEvidence"])
        self.assertIsNone(unbound["reference"])
        self.assertFalse(unbound["resumeAllowed"])
        forged_parent = dict(receipt["reference"], publicationCommit="a" * 40)
        reverse = dict(self.draft, sender="codex", recipient="gptpro",
                       phase="restored", parent=forged_parent)
        with self.assertRaisesRegex(SignalError, "parent-publication-unverified"):
            memory.prepare(self.root, self.scope, reverse, parent_snapshot=snapshot)

    def test_staged_scope_drift_is_refused_even_when_worktree_matches_head(self):
        packet, publication = self.publish()
        path = self.root / "README.md"
        path.write_text("different staging", encoding="utf-8")
        self.git("add", "--", "README.md")
        index = (self.root / ".git" / "index").read_bytes()
        path.write_text("fixture", encoding="utf-8")
        self.assertEqual("historical-source-scope",
                         self.restore(packet, publication)["sourceStatus"])
        self.assertEqual(index, (self.root / ".git" / "index").read_bytes())

    def test_unchanged_signal_id_and_commit_are_both_required_for_ack(self):
        first, first_commit = self.publish()
        receipt = self.restore(first, first_commit)
        for parent in (dict(receipt["reference"], sha256="0" * 64),
                       dict(receipt["reference"], publicationCommit=self.head)):
            with self.subTest(parent=parent), self.assertRaises(SignalError):
                self.prepare(dict(self.draft, sender="codex", recipient="gptpro",
                                  phase="restored", parent=parent))
        # A receipt referring to a later revision of the same immutable Git path
        # is different from a receipt pinning the original publication.
        self.assertEqual(hashlib.sha256((self.root / first["path"]).read_bytes()).hexdigest(),
                         receipt["reference"]["sha256"])

    def test_invalid_parent_source_binding_cannot_receive_ack(self):
        first = self.prepare()
        path = self.root / first["path"]
        signal = json.loads(path.read_bytes())
        notes = json.loads(signal["notes"])
        notes["baseCommit"] = "a" * 40
        signal["notes"] = json.dumps(notes)
        signal["id"] = signal_id(signal)
        invalid = path.with_name(signal["id"] + ".json")
        invalid.write_text(json.dumps(signal), encoding="utf-8")
        publication = self.commit(str(invalid.relative_to(self.root)))
        ref = {"id": signal["id"], "sender": "gptpro", "publicationCommit": publication,
               "sha256": hashlib.sha256(invalid.read_bytes()).hexdigest()}
        reverse = dict(self.draft, phase="restored", sender="codex", recipient="gptpro", parent=ref)
        with self.assertRaisesRegex(SignalError, "base-commit-unavailable"):
            self.prepare(reverse)

    def test_published_memory_cannot_be_routed_rendered_or_changed(self):
        packet = self.prepare()
        path = self.root / packet["path"]
        snapshot = path.read_bytes()
        scripts = Path(__file__).resolve().parent
        commands = (
            ("orchestra_route.py", "--root", str(self.root), "--signal", packet["signalId"],
             "--rules", str(scripts / "fixtures/orchestra/route-rules.json"), "--apply"),
            ("orchestra_paste.py", "--root", str(self.root), "--id", packet["signalId"],
             "--agent", "codex"),
            ("orchestra_signal.py", "--root", str(self.root), "move", "--id",
             packet["signalId"], "--to", "archive", "--status", "done"),
        )
        for command in commands:
            with self.subTest(command=command[0]):
                process = subprocess.run([sys.executable, "-B", str(scripts / command[0]), *command[1:]],
                                         cwd=self.root, capture_output=True, text=True, encoding="utf-8")
                self.assertIn("git-memory-requires-pinned-restore", process.stdout)
                self.assertEqual(snapshot, path.read_bytes())
        self.assertFalse((self.root / "var/orchestra/outbox").exists())


if __name__ == "__main__":
    unittest.main()
