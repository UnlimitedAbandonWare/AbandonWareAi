"""test_brief_send.py — stdlib unittest for scripts/friction_kit/brief_send.py.

Covers: GO -> clipboard skip + SENT.jsonl row + exit 0; unfinished
prerequisite -> exit 3; duplicate sha -> 'already sent' exit 3; --again
override -> exit 0 with resend flag.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.friction_kit import brief_send  # noqa: E402


BRIEF_ONE = """# DEVIN — one
## 공통 규칙
- 수정 허용(예산): scripts/one_tool.py
"""

BRIEF_TWO = """# DEVIN — two
## 공통 규칙
- 수정 허용(예산): scripts/one_tool.py (확장)
"""


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class BriefSendTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="send-test-"))
        self.briefs = self.tmp / "dl"
        self.briefs.mkdir()
        self.one = _write(self.briefs, "PASTE_DEVIN_one_20261013.txt", BRIEF_ONE)
        self.two = _write(self.briefs, "PASTE_DEVIN_two_20261013.txt", BRIEF_TWO)
        self.relay = self.tmp / "data" / "agent-relay"
        self.relay.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _send(self, brief, *extra):
        argv = [str(brief), "--root", str(self.tmp), "--brief-dirs", str(self.briefs),
                "--order", "one,two", "--no-clipboard"] + list(extra)
        return brief_send.main(argv)

    def test_go_records_sent(self):
        code = self._send(self.one)
        self.assertEqual(code, 0)
        rows = [json.loads(l) for l in (self.relay / "SENT.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(rows[0]["brief"], "one")
        self.assertEqual(rows[0]["verdict"], "GO")

    def test_queued_prereq_not_done_exit3(self):
        code = self._send(self.two)
        self.assertEqual(code, 3)
        self.assertFalse((self.relay / "SENT.jsonl").exists())

    def test_queued_prereq_done_via_queue(self):
        sha = hashlib.sha256(BRIEF_ONE.encode("utf-8")).hexdigest()
        _write(self.tmp, "data/agent-relay/queue.jsonl",
               json.dumps({"id": "relay-1", "state": "DONE", "claim": "one", "briefSha": sha}) + "\n")
        code = self._send(self.two)
        self.assertEqual(code, 0)

    def test_queued_prereq_done_via_status(self):
        _write(self.tmp, "data/agent-handoff/devin-one-abc123/STATUS.md", "상태: DONE\n")
        code = self._send(self.two)
        self.assertEqual(code, 0)

    def test_duplicate_rejected(self):
        self.assertEqual(self._send(self.one), 0)
        code = self._send(self.one)
        self.assertEqual(code, 3)

    def test_again_override(self):
        self.assertEqual(self._send(self.one), 0)
        code = self._send(self.one, "--again")
        self.assertEqual(code, 0)
        rows = [json.loads(l) for l in (self.relay / "SENT.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertTrue(rows[-1]["resend"])


if __name__ == "__main__":
    unittest.main()
