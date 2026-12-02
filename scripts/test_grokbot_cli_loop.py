import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

import checkpoint_doctor as doctor
import grokbot_cli_loop as loop


FAKE_GROK = """
import json
from pathlib import Path
import sys
import time

args = sys.argv[1:]
is_resume = '--resume' in args
flag = '--resume' if is_resume else '--session-id'
sid = args[args.index(flag) + 1]
prompt = Path(args[args.index('--prompt-file') + 1]).read_text(encoding='utf-8')
time.sleep(.08)
if 'auth_failure' in prompt:
    print('HTTP 429', file=sys.stderr)
    raise SystemExit(1)
if 'successful_429' in prompt:
    print('HTTP 429', file=sys.stderr)
if 'timeout_worker' in prompt:
    time.sleep(30)
if 'bad_session' in prompt:
    sid = '00000000-0000-4000-8000-000000000000'
if 'missing_receipt' in prompt:
    raise SystemExit(0)
state = 'DONE' if is_resume or 'one_turn' in prompt else 'CONTINUE'
checks = '1/1' if state == 'DONE' else '0/1'
print(json.dumps({'sessionId': sid, 'stopReason': 'end_turn', 'requestId': 'fixture',
                  'text': f'LOOP_CHECKS: {checks}\\nLOOP_STATE: {state}'}))
"""


class GrokCliLoopTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.brief = self.root / "brief.md"
        self.brief.write_text("Synthetic objective", encoding="utf-8")
        fake = self.root / "fake_grok.py"
        fake.write_text(FAKE_GROK, encoding="utf-8")
        self.argv = [sys.executable, str(fake)]
        self.verify = self.root / "verify.py"
        self.verify.write_text("raise SystemExit(0)\n", encoding="utf-8")
        self.run_dir = self.root / "var/grokbot-cli-runs/fixture"

    def run_loop(self, turns=3):
        return loop.run(self.root, "fixture", self.brief, self.verify,
                        self.argv, max_turns=turns, heartbeat_seconds=.02)

    def state(self):
        return json.loads((self.run_dir / "state.json").read_text(encoding="utf-8"))

    def test_continues_after_exit_with_exact_session_and_heartbeat(self):
        code, state = self.run_loop()
        self.assertEqual((code, state["state"], state["turn"]), (0, "DONE", 2))
        sid = state["sessionId"]
        UUID(sid)
        for turn in (1, 2):
            result = json.loads((self.run_dir / f"turn-{turn:03d}.json").read_text(encoding="utf-8"))
            self.assertEqual(result["sessionId"], sid)
        self.assertGreaterEqual(state["heartbeatCount"], 2)
        self.assertEqual(self.run_loop()[1]["turn"], 2)

    def test_first_turn_injects_a_bound_checkpoint_and_rejects_stale_before_launch(self):
        state_file = self.root / "data/agent-handoff/codex-autonomy/handoff/state.md"
        state_file.parent.mkdir(parents=True)
        doc = {"schemaVersion": doctor.CONTINUITY_SCHEMA, "taskId": "handoff",
               "instructionRef": "user:task", "revision": 1, "observedAt": "2026-01-01T00:00:00Z",
               "goal": "Continue the selected work", "nonGoals": [], "taskStatus": "active",
               "supersedes": None, "nextAction": "Check the existing receipt", "accessFailures": [],
               "preferenceEvents": [], "blockers": [], "remaining": [], "deliverables": []}
        state_file.write_text(doctor.CONTRACT_PREFIX + json.dumps(doc) + "\n", encoding="utf-8")
        digest = doctor.file_digest(state_file)
        self.brief.write_text(f"AWX_RESUME handoff user:task 1 {digest}\nContinue work", encoding="utf-8")
        _, first = self.run_loop(1)
        self.assertEqual(first["turn"], 1)
        first_prompt, = self.run_dir.glob("prompt-001-*.md")
        self.assertIn("Read the bound checkpoint data/agent-handoff/codex-autonomy/handoff/state.md",
                      first_prompt.read_text(encoding="utf-8"))
        state_file.write_text(doctor.CONTRACT_PREFIX + json.dumps(dict(doc, revision=2)) + "\n", encoding="utf-8")
        self.assertEqual(self.run_loop()[1]["sessionId"], first["sessionId"])
        with patch.object(loop, "run_turn", side_effect=AssertionError("stale handoff launched")):
            code, stale = loop.run(self.root, "new-run", self.brief, self.verify, self.argv)
        self.assertEqual((code, stale["reason"], stale["turn"]), (3, "resume-checkpoint-stale-or-inactive", 0))

    def test_turn_budget_can_resume_only_the_same_frozen_goal(self):
        self.assertEqual(self.run_loop(1)[1]["state"], "READY")
        sid = self.state()["sessionId"]
        self.brief.write_text("changed objective", encoding="utf-8")
        self.assertEqual(self.run_loop()[1]["reason"], "input_changed")
        self.brief.write_text("Synthetic objective", encoding="utf-8")
        self.assertEqual(self.run_loop()[1]["sessionId"], sid)
        self.assertEqual(self.state()["state"], "DONE")

    def test_uncertain_or_wrong_session_receipt_never_starts_a_successor(self):
        for text in ("missing_receipt", "bad_session", "auth_failure"):
            with self.subTest(text=text):
                self.brief.write_text(text, encoding="utf-8")
                code, state = loop.run(self.root, text, self.brief, self.verify, self.argv)
                self.assertNotEqual(code, 0)
                self.assertEqual(state["state"], "HOLD")
                self.assertEqual(state["turn"], 1)
                self.assertEqual(loop.run(self.root, text, self.brief, self.verify, self.argv)[1]["turn"], 1)

    def test_worker_done_requires_an_independent_verifier(self):
        self.brief.write_text("one_turn", encoding="utf-8")
        self.verify.write_text("raise SystemExit(1)\n", encoding="utf-8")
        self.assertEqual(self.run_loop()[1]["reason"], "acceptance_failed")

    def test_provider_denial_fences_even_when_grok_exits_zero(self):
        self.brief.write_text("successful_429", encoding="utf-8")
        code, state = self.run_loop()
        self.assertEqual((code, state["reason"], state["turn"]), (3, "provider_http_429", 1))
        self.assertEqual(self.run_loop()[1]["turn"], 1)

    def test_controller_binds_state_to_requested_run(self):
        self.run_loop(1)
        state = self.state()
        state["runId"] = "copied-run"
        (self.run_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
        with patch.object(loop, "run_turn", side_effect=AssertionError("foreign run resumed")):
            self.assertEqual(self.run_loop()[1]["reason"], "run_identity_mismatch")

    def test_worker_timeout_terminates_owned_child_with_receipt(self):
        self.brief.write_text("timeout_worker", encoding="utf-8")
        code, state = loop.run(self.root, "fixture", self.brief, self.verify, self.argv,
                               heartbeat_seconds=.02, turn_timeout=.25)
        self.assertEqual((code, state["reason"], state["turn"]), (3, "worker_timeout", 1))
        receipt = json.loads((self.run_dir / "turn-001.json").read_text(encoding="utf-8"))
        self.assertGreater(receipt["workerPid"], 0)
        self.assertIsInstance(receipt["exitCode"], int)

    def test_launch_gap_is_fenced_after_controller_loss(self):
        with patch.object(loop.subprocess, "Popen", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_loop()
        self.assertEqual(self.run_loop()[1]["reason"], "delivery_unconfirmed")
        self.assertEqual(self.state()["turn"], 1)

    def test_controller_loss_after_terminal_receipt_resumes_once(self):
        with patch.object(loop, "finish_turn", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_loop()
        self.assertEqual(self.state()["state"], "RUNNING")
        self.assertTrue((self.run_dir / "turn-001.json").is_file())
        sid = self.state()["sessionId"]
        code, state = self.run_loop()
        self.assertEqual((code, state["state"], state["turn"], state["sessionId"]), (0, "DONE", 2, sid))

    def test_live_controller_and_graceful_stop_prevent_successor(self):
        self.assertEqual(self.run_loop(1)[1]["state"], "READY")
        with loop.controller_lock(self.run_dir) as locked:
            self.assertTrue(locked)
            self.assertEqual(self.run_loop()[1]["state"], "BUSY")
            self.assertTrue(loop.request_stop(self.root, "fixture")[1]["stopRequested"])
        state = self.run_loop()[1]
        self.assertEqual((state["state"], state["turn"]), ("STOPPED", 1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
