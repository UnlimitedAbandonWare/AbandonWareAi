"""Regression tests for file evidence shared by the composer and relay."""

import hashlib
from pathlib import Path
import tempfile
import unittest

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
