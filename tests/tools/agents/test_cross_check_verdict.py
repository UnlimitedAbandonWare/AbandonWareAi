"""Exercise the installed offline verdict consumer without any agent calls."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
CONSUMER = ROOT / "tools/agents/cross-check.mjs"
NODE = shutil.which("node")
PASS = {"verdict": "PASS", "claims": [], "risks": [], "next": []}


class VerdictConsumerTests(unittest.TestCase):
    def extract(self, raw):
        with tempfile.TemporaryDirectory(prefix="cross check offline ") as directory:
            base = Path(directory)
            (base / "judge").mkdir()
            (base / "judge/stdout.json").write_text(raw, encoding="utf-8")
            result = subprocess.run([NODE, str(CONSUMER), "--reextract", str(base)],
                                    cwd=ROOT, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(sorted(p.name for p in base.iterdir()), ["judge", "verdict.json"])
            return json.loads((base / "verdict.json").read_text())["verdict"]

    def test_failed_jsonl_cannot_salvage_a_later_pass_object(self):
        events = [{"type": "thread.started", "thread_id": "synthetic-thread"},
                  {"type": "turn.started"}, {"type": "turn.failed"}, PASS]
        verdict = self.extract("\n".join(json.dumps(x) for x in events))
        self.assertEqual(verdict["verdict"], "NOT_RUN")
        self.assertEqual(verdict["status"], "evidence_needed")

    def test_single_event_with_verdict_is_not_a_final_response(self):
        for event_type in ("turn.failed", "turn.completed", "error", "item.completed"):
            with self.subTest(event_type=event_type):
                verdict = self.extract(json.dumps(dict(PASS, type=event_type)))
                self.assertEqual(verdict["verdict"], "NOT_RUN")

    def test_completed_jsonl_still_requires_separate_final_provenance(self):
        events = [{"type": "thread.started", "thread_id": "synthetic-thread"},
                  {"type": "turn.started"},
                  {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(PASS)}},
                  {"type": "turn.completed"}, PASS]
        self.assertEqual(self.extract("\n".join(json.dumps(x) for x in events))["verdict"], "NOT_RUN")

    def test_existing_plain_and_wrapped_verdicts_keep_their_contract(self):
        wrappers = [json.dumps({key: value})
                    for key in ("response", "result", "message", "text", "output", "content")
                    for value in (PASS, json.dumps(PASS))]
        for raw in (json.dumps(PASS), *wrappers, "```json\n" + json.dumps(PASS) + "\n```"):
            with self.subTest(raw=raw):
                self.assertEqual(self.extract(raw), PASS)

    def test_pretty_or_fenced_typed_event_is_not_a_final_response(self):
        for indent in (None, 2):
            event = json.dumps(dict(PASS, type="turn.failed"), indent=indent)
            for raw in (event, "```json\n" + event + "\n```"):
                with self.subTest(indent=indent, fenced=raw != event):
                    self.assertEqual(self.extract(raw)["verdict"], "NOT_RUN")

    def test_supported_wrappers_cannot_promote_typed_events(self):
        event = dict(PASS, type="turn.failed")
        for key in ("response", "result", "message", "text", "output", "content"):
            for value in (event, json.dumps(event)):
                with self.subTest(key=key, encoded=isinstance(value, str)):
                    self.assertEqual(self.extract(json.dumps({key: value}))["verdict"], "NOT_RUN")


if __name__ == "__main__":
    unittest.main()
