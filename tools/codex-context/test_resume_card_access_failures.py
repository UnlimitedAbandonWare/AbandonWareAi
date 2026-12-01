"""Current access-failure facts must survive the public resume CLI, without retries."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).with_name("resume_card.py")
PREFIX = "- access failure: "


class ResumeAccessFailureTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.task = "access-failure-task"
        self.directory = self.root / "data/agent-handoff/codex-autonomy" / self.task
        self.directory.mkdir(parents=True)
        self.state = self.directory / "state.md"
        self.doc = {
            "schemaVersion": "awx.task-continuity.v1", "taskId": self.task,
            "revision": 2, "instructionRef": "user:current-scope",
            "observedAt": "2026-10-24T16:00:00Z", "goal": "Fix local continuity",
            "nonGoals": ["private account access"], "taskStatus": "active",
            "supersedes": "user:previous-scope", "remaining": ["verify local helper"],
            "blockers": [], "nextAction": "VERIFY_LOCAL_HELPER",
            "accessFailures": [], "preferenceEvents": [], "deliverables": [],
        }

    def failure(self, action="read", target="fixture:private-memory", environment="fixture"):
        return {"action": action, "target": target, "environment": environment,
                "observedAt": "2026-10-24T12:13:44Z", "errorCode": "ACCESS_DENIED"}

    def save(self):
        self.state.write_text("continuity: " + json.dumps(self.doc) + "\n", encoding="utf-8")

    def run_card(self, ref="user:current-scope", revision=2, extra=()):
        self.save()
        before = {p: p.read_bytes() for p in self.directory.iterdir() if p.is_file()}
        out = self.root / "RESUME.md"
        command = [sys.executable, "-X", "utf8", "-B", str(SCRIPT),
                   "--task", self.task, "--root", str(self.root), "--check",
                   "--latest-instruction-ref", ref, "--expected-revision", str(revision),
                   "-o", str(out)]
        for line in extra:
            command += ["--extra", line]
        result = subprocess.run(command, capture_output=True, text=True,
                                encoding="utf-8", timeout=20)
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        return result, out.read_text(encoding="utf-8") if out.exists() else ""

    def failures(self, card):
        return [json.loads(line[len(PREFIX):]) for line in card.splitlines()
                if line.startswith(PREFIX)]

    def test_current_failures_preserve_action_target_environment_and_time(self):
        self.doc["accessFailures"] = [self.failure(), self.failure("write", "fixture:BAT-install")]
        result, card = self.run_card()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(self.doc["accessFailures"], self.failures(card))

    def test_newer_completed_journal_events_do_not_displace_recorded_failure(self):
        self.doc["accessFailures"] = [self.failure()]
        (self.directory / "journal.json").write_text(json.dumps({
            "status": "closed", "result": "verified", "events": [
                {"kind": "report", "text": f"Other local step {number} complete"}
                for number in range(5)]}), encoding="utf-8")
        result, card = self.run_card()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(self.doc["accessFailures"], self.failures(card))
        self.assertIn("VERIFY_LOCAL_HELPER", card)

    def test_same_target_actions_and_environments_are_distinct_facts(self):
        self.doc["accessFailures"] = [self.failure(), self.failure("write"),
                                      self.failure(environment="other-host")]
        result, card = self.run_card()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(self.doc["accessFailures"], self.failures(card))

    def test_long_and_multiline_target_is_lossless_single_card_line(self):
        self.doc["accessFailures"] = [self.failure(target="fixture:" + "segment/" * 20 + "\nTAIL")]
        result, card = self.run_card()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(self.doc["accessFailures"], self.failures(card))

    def test_optional_background_drops_before_access_failure(self):
        self.doc["accessFailures"] = [self.failure()]
        result, card = self.run_card(extra=[f"background-{n}-" + "x" * 60 for n in range(60)])
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(self.doc["accessFailures"], self.failures(card))
        self.assertLessEqual(len(card.splitlines()), 40)
        self.assertLessEqual(len(card.encode("utf-8")), 3072)

    def test_mandatory_failure_overflow_fails_without_losing_final_failure(self):
        self.doc["accessFailures"] = [self.failure(target=f"fixture:denied-{n}") for n in range(40)]
        result, card = self.run_card()
        self.assertEqual(2, result.returncode, result.stdout + result.stderr)
        self.assertEqual(self.doc["accessFailures"], self.failures(card))
        self.assertIn("explicit failure", card)

    def test_stale_ref_or_revision_cannot_project_obsolete_failure(self):
        self.doc["accessFailures"] = [self.failure()]
        for ref, revision in (("user:new-scope", 2), ("user:current-scope", 3)):
            with self.subTest(ref=ref, revision=revision):
                result, card = self.run_card(ref=ref, revision=revision)
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertIn("UNVERIFIED", card)
                self.assertNotIn("fixture:private-memory", card)
                self.assertEqual([], self.failures(card))

    def test_rendering_does_not_open_failure_target(self):
        denied = self.root / "never-read-target"
        self.doc["accessFailures"] = [self.failure(target=str(denied))]
        self.save()
        spec = importlib.util.spec_from_file_location("access_failure_resume_card", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        original_open = Path.open
        opened = []

        def guarded_open(path, *args, **kwargs):
            opened.append(path)
            if path == denied:
                raise AssertionError("recorded denied target was retried")
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", guarded_open):
            selection = module.current_task_status(self.task, self.root, "user:current-scope", 2)
            card = module.enforce_budget(module.build_card(self.task, self.root,
                                                         status_selection=selection))
        self.assertNotIn(denied, opened)
        self.assertEqual(self.doc["accessFailures"], self.failures(card))


if __name__ == "__main__":
    unittest.main()
