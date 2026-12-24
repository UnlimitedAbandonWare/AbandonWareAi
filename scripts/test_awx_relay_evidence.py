"""Regression tests for file evidence shared by the composer and relay."""

import hashlib
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import awx_hyperconnect_relay as relay


class RelayEvidenceTests(unittest.TestCase):
    def test_foreign_proof_and_memory_do_not_cross_tasks_or_sessions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "shared.txt").write_bytes(b"same")
            binding = {"shared.txt": hashlib.sha256(b"same").hexdigest()}
            for key in ("taskId", "userId", "sessionId", "graphId"):
                with self.subTest(key):
                    foreign = {key: "other", "boundFiles": binding}
                    receipts = [{**foreign, "command": "other-work", "exitCode": 0}]
                    packet = relay.compose_golden_context(
                        root, task_id="here", goal="resume", approval_mode="local",
                        user_corrections=[], target_paths=[], receipts=receipts,
                        candidate_memories=[{**foreign, "text": "other-memory"}], counterexamples=[],
                    )
                    self.assertNotIn("other-work", str(packet))
                    self.assertNotIn("other-memory", str(packet))
                    self.assertEqual(packet["quarantinedCount"], 1)
                    envelope = relay.build_signal_envelope(
                        root, task_id="here", execution_id="run", revision=1,
                        actor_role="Carbon", actor_surface="antigravity_desktop",
                        purpose="scope", latest_requirements=[], modified_files=[],
                        completion_state="COMPLETED", receipts=receipts,
                        design_deltas=[], open_issues=[], next_action="review", fast_stop_mode=True,
                    )
                    self.assertIsNone(envelope["timestamps"]["verifiedAtUtc"])
                    self.assertNotIn("other-work", str(envelope))

    def test_missing_digest_cannot_verify_or_restore_memory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "current.txt").write_bytes(b"current")
            current = {"current.txt": hashlib.sha256(b"current").hexdigest()}
            mixed = {**current, "absent.txt": None}
            receipts = [
                {"command": "current", "exitCode": 0, "boundFiles": current},
                {"command": "missing", "exitCode": 0, "boundFiles": mixed},
            ]
            records, verified, _ = relay.evaluate_receipts(root, receipts)
            context = relay.compose_golden_context(
                root, task_id="task-proof", goal="resume", approval_mode="local",
                user_corrections=[], target_paths=["current.txt"], receipts=receipts,
                candidate_memories=[
                    {"id": "good", "text": "keep", "boundFiles": current},
                    {"id": "bad", "text": "omit", "verified": True, "boundFiles": mixed},
                ], counterexamples=[],
            )
            with self.subTest("receipt"):
                self.assertFalse(verified)
                self.assertEqual([r["verdict"] for r in records], ["VERIFIED_PASS", "STALE_PASS"])
                self.assertEqual(records[1]["driftedFiles"], ["absent.txt"])
                self.assertIn("STALE_PASS|exit=0|missing", context["sections"]["executionAndEvidence30"])
            with self.subTest("memory"):
                self.assertEqual(context["quarantinedMemories"], [{"id": "bad", "reason": "bound_file_drift"}])
                self.assertEqual(context["sections"]["validatedLongTermMemory20"], ["[good|historical] keep"])


class ManualBridgeTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.store, self.out = self.root / "store", self.root / "out"
        self.bridge = self.root / "Context-Bridge-20261222.md"
        self.section = "### 2026-12-23 19:34 KST — 인계\n비공개 사례\n"
        self.bridge.write_text("## 앞\n제외\n" + self.section + "## 뒤\n다른 기록\n", encoding="utf-8")
        self.args = ["--root", str(self.root), "--store-dir", str(self.store), "intake",
                     "--task-id", "work", "--directive-id", "brief", "--author-surface", "chatgpt_dot",
                     "--bridge-file", str(self.bridge), "--bridge-at", "2026-12-23 19:34 KST"]
        git = patch.object(relay, "run_git_ro", side_effect=self.git_result)
        git.start()
        self.addCleanup(git.stop)

    @staticmethod
    def git_result(root, args):
        if args == ["rev-parse", "--abbrev-ref", "HEAD"]:
            return 0, "work-branch"
        return (0, "a" * 40) if args == ["rev-parse", "HEAD"] else (1, "")

    def intake(self, *extra):
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(0, relay.main([*self.args, *extra]))
        return json.loads(output.getvalue())

    def signal(self, rev=1, **kwargs):
        spec = dict(task_id="work", execution_id="case", revision=rev, actor_role="test",
                    actor_surface="codex_desktop", purpose="review", latest_requirements=[],
                    modified_files=[], completion_state="PARTIAL", receipts=[], design_deltas=[],
                    open_issues=["untested"], next_action="check", fast_stop_mode=True)
        return relay.build_signal_envelope(self.root, **{**spec, **kwargs})

    def save(self, signal):
        return relay.postprocess_and_store(self.root, self.store, self.out, signal)

    def test_manual_section_preview_and_local_roundtrip(self):
        first = self.intake()
        self.assertFalse(self.store.exists())
        self.assertEqual(first["state"], "PREVIEW")
        self.assertEqual(first["targetExecutor"], "codex_desktop")
        self.assertEqual(first["approvalMode"], "read-only")
        ref = first["bridgeRef"]
        self.assertEqual((ref["startLine"], ref["endLine"]), (3, 4))
        self.assertEqual(ref["sectionSha256"], hashlib.sha256(self.section.encode()).hexdigest())
        self.assertNotIn("비공개", str(first))
        args = ["--delivered", "--expect-sha256", first["directiveSha256"]]
        record = self.intake(*args)
        self.assertEqual(record["state"], "DELIVERED_TO_EXECUTOR")
        self.assertEqual(record, self.intake(*args))
        self.assertFalse(record["liveCrossProductVerified"])
        self.assertNotIn("비공개", (self.store / "ledger.json").read_text(encoding="utf-8"))
        self.assertEqual(record["authorSurface"], "chatgpt_dot")
        signal = self.signal(directive_id="brief")
        self.save(signal)
        self.assertEqual(relay.load_ledger(self.store)["directives"]["brief"]["state"], "DELIVERED_TO_EXECUTOR")
        targets = ["chatgpt_dot", "gptpro_web"]
        cards = relay.relay_to_targets(self.root, self.store, self.out, signal["signalId"], targets)["relays"]
        card = Path(cards["chatgpt_dot"]["cardPath"]).read_text(encoding="utf-8")
        for term in ("brief", "work-branch", "openIssues=1", "NOT_RUN", ref["file"], ref["sectionSha256"]):
            self.assertIn(term, card)
        self.assertNotIn("ackCmd", card)
        self.assertFalse(cards["chatgpt_dot"]["acknowledged"])
        self.assertFalse(cards["gptpro_web"]["acknowledged"])
        self.assertNotIn("비공개", card)

    def test_section_change_and_ambiguous_selection_fail_closed(self):
        self.args[self.args.index("chatgpt_dot")] = "gptpro_web"
        preview = self.intake()
        self.assertEqual(preview["authorSurface"], "gptpro_web")
        with self.assertRaises(relay.HyperconnectError):
            self.intake("--delivered")
        for text in ("# none", self.section * 2, self.section + "추가"):
            self.bridge.write_text(text, encoding="utf-8")
            with self.assertRaises(relay.HyperconnectError):
                self.intake("--delivered", "--expect-sha256", preview["directiveSha256"])
        self.assertFalse(self.store.exists())

    def test_duplicate_id_cannot_cross_scopes_or_apply_as_other_executor(self):
        params = dict(directive_id="d", task_id="work", directive_text="same",
                      author_surface="chatgpt_dot", target_executor="codex_desktop", approval_mode="read-only")
        relay.intake_directive(self.store, **params)
        for change in (dict(task_id="foreign"), dict(parent_task_id="foreign"),
                       dict(author_surface="gptpro_web"), dict(target_executor="local_codex_dot"),
                       dict(approval_mode="bounded-local-edit")):
            with self.assertRaises(relay.HyperconnectError):
                relay.intake_directive(self.store, **{**params, **change}, delivered=True)
        self.assertIsNone(relay.load_ledger(self.store)["directives"]["d"]["deliveredAtUtc"])
        relay.intake_directive(self.store, **params, delivered=True)
        with self.assertRaises(relay.HyperconnectError):
            self.save(self.signal(directive_id="d", actor_surface="local_codex_dot"))
        self.assertFalse(relay.load_ledger(self.store)["signals"])

    def test_projection_retry_recovers_after_ledger_commit_without_reapplying(self):
        old, new = self.signal(), self.signal(2)
        self.save(old)
        write = relay.atomic_write_bytes

        def interrupt(path, data):
            if path.name == "SIGNAL.json":
                raise OSError("simulated interruption")
            write(path, data)

        with patch.object(relay, "atomic_write_bytes", side_effect=interrupt):
            with self.assertRaises(OSError):
                self.save(new)
        self.assertEqual(self.save(new)["status"], "DUPLICATE_SUPPRESSED")
        self.assertEqual(self.save(old)["status"], "DUPLICATE_SUPPRESSED")
        self.assertEqual(len(relay.load_ledger(self.store)["signals"]), 2)
        for folder in (self.out, self.out / "tasks/work"):
            self.assertEqual(json.loads((folder / "SIGNAL.json").read_bytes()), new)
            self.assertIn(new["signalId"], (folder / "LATEST_HANDOFF.md").read_text(encoding="utf-8"))

    def test_conflicting_issues_and_late_ack_do_not_hide_newer_signal(self):
        old, new = self.signal(), self.signal(2)
        self.save(old)
        self.assertEqual(self.save(self.signal(open_issues=["changed"]))["status"], "HOLD_CONFLICTING_DIGEST")
        relay.relay_to_targets(self.root, self.store, self.out, old["signalId"], ["chatgpt_dot"])
        self.save(new)
        ack = dict(signal_id=old["signalId"], receiver="chatgpt_dot", session_ref="local",
                   stage="READ", evidence_sha256=old["evidenceSha256"])
        relay.record_ack(self.store, self.out, **ack)
        self.assertTrue(relay.record_ack(self.store, self.out, **ack)["idempotentReplay"])
        self.assertEqual(json.loads((self.out / "tasks/work/SIGNAL.json").read_bytes()), new)
        stored = relay.load_ledger(self.store)["signals"][old["signalId"]]["envelope"]
        self.assertFalse(stored["ack"]["receivers"]["chatgpt_dot"]["liveCrossProductVerified"])

    def test_older_relay_cannot_replace_latest_card_even_with_legacy_ledger(self):
        old, new = self.signal(), self.signal(2)
        for item in (old, new):
            self.save(item)
            delivery = relay.relay_to_targets(self.root, self.store, self.out, item["signalId"], ["chatgpt_dot"])
        card = Path(delivery["relays"]["chatgpt_dot"]["cardPath"])
        with self.assertRaisesRegex(relay.HyperconnectError, "superseded"):
            self.save(self.signal(0))
        for legacy in (False, True):
            if legacy:
                ledger = relay.load_ledger(self.store)
                ledger.pop("latestByTask", None)
                relay.save_ledger(self.store, ledger)
            with self.assertRaisesRegex(relay.HyperconnectError, "superseded"):
                relay.relay_to_targets(self.root, self.store, self.out, old["signalId"], ["chatgpt_dot"])
            self.assertIn(new["signalId"], card.read_text(encoding="utf-8"))

    def test_git_draft_requires_both_recorded_postimage_and_commit_blob(self):
        source = self.root / "fixture.py"
        source.write_bytes(b"working")
        signal = self.signal()
        signal["payload"]["modifiedFiles"] = [
            dict(path=source.name, summary="fixture", postimageSha256=hashlib.sha256(b"working").hexdigest())]
        self.save(signal)
        for content, oid, expected in [(b"working", "b", 1), (b"working", "c", 0), (b"drifted", "b", 0)]:
            source.write_bytes(content)

            def read_git(root, args):
                if args[0] == "ls-tree":
                    return 0, "100644 blob " + "b" * 40 + "\tfixture.py"
                self.assertEqual(args[0], "hash-object")
                return 0, oid * 40

            with patch.object(relay, "run_git_ro", side_effect=read_git):
                result = relay.relay_to_targets(self.root, self.store, self.out, signal["signalId"], ["gptpro_web"])
            draft = result["relays"]["gptpro_web"]
            self.assertEqual(draft["committedBlobCount"], expected)
            if not expected:
                self.assertEqual(draft["status"], "LOCAL_UNCOMMITTED_FALLBACK_ONLY")

    def test_digest_binds_source_task_and_author_to_read_only_result(self):
        digest = self.intake()["directiveSha256"]
        for key, value in (("--task-id", "foreign"), ("--author-surface", "gptpro_web")):
            with patch.object(self, "args", [*self.args, key, value]):
                with self.assertRaises(relay.HyperconnectError):
                    self.intake("--delivered", "--expect-sha256", digest)
        self.assertFalse(self.store.exists())
        self.intake("--delivered", "--expect-sha256", digest)
        for field, other in (("branch", "main"), ("sourceSha", "c" * 40),
                             ("approvalScope", {"mode": "bounded-local-edit"})):
            with self.assertRaises(relay.HyperconnectError):
                self.save({**self.signal(directive_id="brief"), field: other})
        self.assertFalse(relay.load_ledger(self.store)["signals"])

    def test_source_without_resolved_head_or_changed_since_preview_is_held(self):
        digest = self.intake()["directiveSha256"]
        with patch.object(relay, "run_git_ro", return_value=(1, "")):
            with self.assertRaisesRegex(relay.HyperconnectError, "unresolved"):
                self.intake()
        with patch.object(relay, "run_git_ro", side_effect=[(0, "work-branch"), (0, "b" * 40)]):
            with self.assertRaisesRegex(relay.HyperconnectError, "digest-mismatch"):
                self.intake("--delivered", "--expect-sha256", digest)
        self.assertFalse(self.store.exists())

    def test_recheck_checks_section_bytes_even_at_same_lines(self):
        digest = self.intake()["directiveSha256"]
        original = self.bridge.read_text(encoding="utf-8")
        self.bridge.write_text(original.replace("다른 기록", "변경"), encoding="utf-8")
        self.assertEqual(self.intake("--expect-sha256", digest)["state"], "PREVIEW")
        self.bridge.write_text(original.replace("사례", "수정"), encoding="utf-8")
        with self.assertRaisesRegex(relay.HyperconnectError, "digest-mismatch"):
            self.intake("--expect-sha256", digest)
        self.assertFalse(self.store.exists())

    def test_ack_replay_restores_views_and_utf8_card_stays_bounded(self):
        env = self.signal(purpose="안녕" * 120, next_action="다음" * 110)
        self.save(env)
        staged = relay.relay_to_targets(self.root, self.store, self.out, env["signalId"], ["chatgpt_dot"])
        card = Path(staged["relays"]["chatgpt_dot"]["cardPath"]).read_bytes()
        self.assertLessEqual(len(card), 1599)
        self.assertIn("openIssues=1", card.decode("utf-8"))
        args = dict(signal_id=env["signalId"], receiver="chatgpt_dot", session_ref="local",
                    stage="READ", evidence_sha256=env["evidenceSha256"])
        relay.record_ack(self.store, self.out, **args)
        (self.out / "SIGNAL.json").unlink()
        self.assertTrue(relay.record_ack(self.store, self.out, **args)["idempotentReplay"])
        self.assertEqual(json.loads((self.out / "SIGNAL.json").read_bytes())["signalState"], "ACKNOWLEDGED")
