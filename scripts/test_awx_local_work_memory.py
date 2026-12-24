"""실제 종료·입력 경로를 임시 저널과 합성 세션에 한정해 대조한다."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import awx_local_work_memory as memory
import work_journal as journal


class LocalWorkMemoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.session = "synthetic-local-thread"
        env = patch.dict(os.environ, CODEX_THREAD_ID=self.session, GIT_CEILING_DIRECTORIES=str(self.root.parent))
        env.start()
        self.addCleanup(env.stop)
        self.home = memory._scope(self.root, self.session)
        self.home.mkdir(parents=True)
        (self.home / "enabled").write_bytes(memory.FLAG)
        self.task = "synthetic-work-2301"
        journal.open_journal(self.root, self.task, "codex", "PRIVATE_FIXTURE", [])
        journal.add_note(self.root, self.task, "hold", "PRIVATE_FIXTURE", [])
        self.card = self.home / "views" / "tasks" / self.task / "DOT_RELAY_chatgpt_dot.md"

    def close(self):
        return journal.close_journal(self.root, self.task, "partial", "PRIVATE_FIXTURE", touch_status=False)

    def prompt(self):
        event = dict(hook_event_name="UserPromptSubmit", session_id=self.session,
                     cwd=str(self.root), prompt="synthetic")
        script = Path(__file__).resolve().with_name("task_completion_gate.py")
        child = subprocess.run([sys.executable, "-B", str(script), "--root", str(self.root), "codex-resume-prompt"],
                               cwd=self.root, input=json.dumps(event), text=True, capture_output=True,
                               encoding="utf-8", check=True, timeout=6)
        return json.loads(child.stdout)

    def test_close_and_readback(self):
        row = self.close()["localMemory"]
        self.assertEqual(row["status"], "REGISTERED")
        context = self.prompt()["hookSpecificOutput"]["additionalContext"]
        for value in (self.task, "reported=partial", "hold=1", row["sha256"]):
            self.assertIn(value, context)
            self.assertIn(value, self.card.read_text(encoding="utf-8"))
        self.assertNotIn(b"PRIVATE_FIXTURE", (self.home / "store/ledger.json").read_bytes())
        self.assertFalse((self.root / "var/awx-hyperconnect").exists())

    def test_scoped_project_recall(self):
        memory.set_project(self.root, True)
        path = "scripts/sample.py"
        journal.open_journal(self.root, "one", "codex", "PRIVATE_FIXTURE", [path])
        row = journal.close_journal(self.root, "one", "blocked", "PRIVATE_FIXTURE",
                                    touch_status=False)["localMemory"]
        with patch.dict(os.environ, CODEX_THREAD_ID="other-work-thread"):
            self.assertFalse(memory.lookup(self.root, ["scripts/other.py"]))
            self.assertFalse(memory.lookup(self.root, []))
            opened = journal.open_journal(self.root, "next", "codex", "PRIVATE_FIXTURE", [path])
            prior = opened["localMemoryContext"]
            self.assertIn(row["sha256"], prior)
            self.assertIn("reported=blocked", prior)
            self.assertNotIn("PRIVATE_FIXTURE", prior)
            self.assertNotIn("localMemoryContext", journal.load(self.root, "next")[1])
            journal.close_journal(self.root, "next", "verified", "ok", touch_status=False)
            self.assertIn("reported=verified", memory.lookup(self.root, [path]))
            self.assertNotIn("reported=blocked", memory.lookup(self.root, [path]))
        memory.set_project(self.root, False)
        with patch.dict(os.environ, CODEX_THREAD_ID="other-work-thread"):
            self.assertIsNone(memory.lookup(self.root, [path]))

    def test_reported_issue_and_prompt_dedup(self):
        row = self.close()["localMemory"]
        ledger = memory.relay.load_ledger(self.home / "store")
        payload = ledger["signals"][row["signal"]]["envelope"]["payload"]
        self.assertEqual(payload["openIssues"], ["reported:partial", "hold=1"])
        self.assertIn("openIssues=2", self.card.read_text(encoding="utf-8"))
        self.assertIn("hookSpecificOutput", self.prompt())
        self.assertEqual(self.prompt(), {})

    def test_guard_and_stop_observations(self):
        import agent_work_guard as guard
        import task_completion_gate as gate
        base = dict(cwd=str(self.root), session_id=self.session, turn_id="turn1")
        hook = dict(base, hook_event_name="PostToolUse", tool_name="Bash", tool_use_id="tool1",
                    tool_input={"command": "python sample.py"})
        def post(code):
            response = {"exit_code": code, "stderr": "ParserError PRIVATE_FIXTURE"}
            return guard.hook(self.root, dict(hook, tool_response=response), self.root / "guard.json")
        store = self.home / "observations/store"
        post(0)
        self.assertFalse(memory.relay.load_ledger(store)["signals"])
        post(1)
        post(1)
        records = memory.relay.load_ledger(store)["signals"]
        self.assertEqual(len(records), 1)
        env = next(iter(records.values()))["envelope"]
        self.assertEqual(env["payload"]["openIssues"], ["tool:parser"])
        self.assertNotIn("journalSha256", env["payload"])
        self.assertNotIn(b"PRIVATE_FIXTURE", (store / "ledger.json").read_bytes())
        event = dict(base, hook_event_name="Stop", last_assistant_message="PRIVATE_FIXTURE HTTP 401")
        gate.record_local_stop(self.root, event, {"decision": "block"})
        self.assertFalse((self.home / "last-stop.json").exists())
        gate.record_local_stop(self.root, event, {})
        self.assertTrue((self.home / "last-stop.json").exists())
        self.assertEqual(len(memory.relay.load_ledger(store)["signals"]), 1)
        self.assertIn("tool:parser", self.prompt()["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.prompt(), {})
        gate.record_local_stop(self.root, dict(event, turn_id="turn2", error={"status": 429}), {})
        self.assertIn("stop:429", self.prompt()["hookSpecificOutput"]["additionalContext"])
        self.assertNotIn(b"PRIVATE_FIXTURE", (self.home / "last-stop.json").read_bytes())

    def test_duplicate(self):
        first = self.close()["localMemory"]
        again = memory.register(self.root, self.task)
        self.assertEqual((again["status"], again["signal"]), ("DUPLICATE", first["signal"]))
        ledger = memory.relay.load_ledger(self.home / "store")
        self.assertEqual(len(ledger["signals"]), 1)
        self.assertFalse(ledger["signals"][first["signal"]]["relays"][memory.TARGET]["acknowledged"])

    def test_recover_interrupted_delivery(self):
        with patch.object(memory.relay, "relay_to_targets", side_effect=OSError("fixture")):
            row = self.close()
        self.assertEqual((row["status"], row["localMemory"]["status"]), ("closed", "HOLD"))
        self.assertTrue((self.home / "pending.json").exists())
        self.assertFalse(self.card.exists())
        self.assertIn(self.task, self.prompt()["hookSpecificOutput"]["additionalContext"])
        self.assertTrue(self.card.is_file())
        self.assertFalse((self.home / "pending.json").exists())
        self.assertEqual(len(memory.relay.load_ledger(self.home / "store")["signals"]), 1)


if __name__ == "__main__":
    unittest.main()
