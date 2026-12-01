"""Public existing handoff entry must consume the resume generator explicitly."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

# [WHY 2026-10-25] `python -B -m unittest <path>` from the repo root imports
# [WHY 2026-10-25] this file as a namespace-package member, so the test's own
# [WHY 2026-10-25] directory never lands on sys.path; insert it and the repo
# [WHY 2026-10-25] root from __file__ so the imports below work under every
# [WHY 2026-10-25] documented invocation (04a006d9 wave5 convention).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root
sys.path.insert(0, str(Path(__file__).resolve().parent))      # sibling modules

import work_journal as wj


SCRIPT = Path(os.environ.get("WORK_JOURNAL_SCRIPT", Path(__file__).with_name("work_journal.py"))).resolve()
DEADLINE = "2026-10-25 09:00 KST"


class HandoffResumeConsumerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.task = "selected-task"
        wj.open_journal(self.root, self.task, "fixture", "historical local source work", [])
        self.directory = self.root / wj.BASE / self.task
        self.state = self.directory / "state.md"
        self.doc = {
            "schemaVersion": "awx.task-continuity.v1", "taskId": self.task,
            "revision": 2, "instructionRef": "user:current-consumer-request",
            "observedAt": "2026-10-24T16:45:00Z",
            "goal": "CURRENT_GOAL deadline " + DEADLINE, "nonGoals": ["private memory"],
            "taskStatus": "active", "supersedes": "user:old-task",
            "remaining": ["REAL_BROWSER_NOT_RUN"], "blockers": [],
            "nextAction": "REVIEW_CURRENT_EVIDENCE", "accessFailures": [],
            "preferenceEvents": [], "deliverables": [],
        }

    def save_state(self):
        self.state.write_text("continuity: " + json.dumps(self.doc) + "\n", encoding="utf-8")

    def run_cli(self, *extra, action="handoff", resume=True):
        before = {p: p.read_bytes() for p in self.directory.rglob("*") if p.is_file()}
        command = [sys.executable, "-X", "utf8", "-B", str(SCRIPT), action,
                   "--root", str(self.root), "--task", self.task, "--out", "packet.json"]
        if resume:
            command += ["--resume-card", "RESUME.md"]
        command += list(extra)
        result = subprocess.run(command, capture_output=True, text=True,
                                encoding="utf-8", timeout=30)
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        card = self.root / "RESUME.md"
        return result, json.loads(result.stdout) if result.stdout.startswith("{") else {}, (
            card.read_text(encoding="utf-8") if card.exists() else "")

    def test_default_handoff_stays_legacy_json_without_implicit_card(self):
        result, packet, card = self.run_cli(resume=False)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("awx.handoff.v1", packet["schemaVersion"])
        self.assertNotIn("resumeCard", packet)
        self.assertEqual("", card)

    def test_entry_calls_existing_generator_and_binds_current_user_revision(self):
        self.save_state()
        result, packet, card = self.run_cli(
            "--latest-instruction-ref", "user:current-consumer-request", "--expected-revision", "2")
        self.assertEqual(0, result.returncode, result.stderr)
        receipt = packet["resumeCard"]
        self.assertEqual("tools/codex-context/resume_card.py", receipt["generator"])
        self.assertTrue(receipt["userStatusBound"])
        self.assertEqual(hashlib.sha256(card.encode("utf-8")).hexdigest(), receipt["sha256"])
        self.assertIn("CURRENT_GOAL deadline " + DEADLINE, card)
        self.assertIn("REVIEW_CURRENT_EVIDENCE", card)
        self.assertIn("REAL_BROWSER_NOT_RUN", card)

    def test_closed_claim_is_separate_from_current_user_status_and_deployment(self):
        wj.close_journal(self.root, self.task, "verified", "old source-only pass", touch_status=False)
        self.save_state()
        caller = "Latest caller deadline " + DEADLINE + "; deployment record APPLIED; physical NOT_RUN"
        result, packet, card = self.run_cli(
            "--text", caller, "--latest-instruction-ref", "user:current-consumer-request",
            "--expected-revision", "2")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(packet["resumeCard"]["userStatusBound"])
        self.assertIn('journal claim: status=closed result=verified', card)
        self.assertIn('source evidence: NOT_RUN', card)
        self.assertIn('deployment/runtime/device: NOT_CHECKED_BY_HANDOFF', card)
        self.assertIn(caller, card)

    def test_partial_hold_and_not_run_stay_visible_without_old_state_authority(self):
        wj.add_note(self.root, self.task, "hold", "file scheme policy denied; browser NOT_RUN", [])
        wj.close_journal(self.root, self.task, "partial", "source pass; real browser NOT_RUN", touch_status=False)
        self.doc.update(goal="OBSOLETE_GOAL", taskStatus="completed")
        self.save_state()
        result, packet, card = self.run_cli(
            "--text", "Deadline " + DEADLINE + "; real browser NOT_RUN; no policy retry",
            "--latest-instruction-ref", "user:new-request", "--expected-revision", "3")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertFalse(packet["resumeCard"]["userStatusBound"])
        self.assertIn("UNVERIFIED", card)
        self.assertNotIn("OBSOLETE_GOAL", card)
        self.assertIn('journal claim: status=closed result=partial', card)
        self.assertIn('browser NOT_RUN', card)
        self.assertIn(DEADLINE, card)

    def test_bound_denial_and_explicit_report_pointer_survive_entry(self):
        self.doc["accessFailures"] = [{"action": "read", "target": "fixture:private-memory",
            "environment": "fixture", "observedAt": "2026-10-24T16:45:00Z", "errorCode": "ACCESS_DENIED"}]
        self.save_state()
        result, _, card = self.run_cli(
            "--latest-instruction-ref", "user:current-consumer-request", "--expected-revision", "2",
            "--ref", "docs/permitted-report.md")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn('"target": "fixture:private-memory"', card)
        self.assertIn('evidence ref: docs/permitted-report.md', card)

    def test_mandatory_context_overflow_refuses_both_outputs(self):
        result, packet, card = self.run_cli("--text", "\uac00" * 1500)
        self.assertEqual(2, result.returncode, result.stdout + result.stderr)
        self.assertEqual("resume-card-budget-exceeded", packet.get("reason"))
        self.assertEqual("", card)
        self.assertFalse((self.root / "packet.json").exists())

    def test_card_option_requires_handoff_action(self):
        result, packet, card = self.run_cli(action="status")
        self.assertEqual(2, result.returncode)
        self.assertEqual("resume-card-requires-handoff", packet.get("reason"))
        self.assertEqual("", card)

    def test_card_cannot_overlap_packet_or_replace_state_contract(self):
        self.save_state()
        for path in ("packet.json", self.state.relative_to(self.root).as_posix()):
            with self.subTest(path=path):
                result, packet, card = self.run_cli("--resume-card", path)
                self.assertEqual(2, result.returncode)
                self.assertEqual("resume-card-markdown-name-required", packet.get("reason"))
                self.assertEqual("", card)


if __name__ == "__main__":
    unittest.main()
