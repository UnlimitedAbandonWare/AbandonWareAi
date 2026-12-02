#!/usr/bin/env python3
"""NMB1110 contract tests: agent_cost_meter must not swallow failures silently.

삼킴 지점(B)에 예외를 강제해 "실패가 위로 보인다"(stderr [NMB] 또는 결과
필드)를 단언한다. 수정 전에는 FAIL 이어야 한다(RED).
"""
from pathlib import Path
import contextlib
import io
import json
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_cost_meter as m  # noqa: E402


def _forced_loads(real):
    def flaky(text):
        if "corrupted" in str(text):
            raise ValueError("forced-corrupt-line")
        return real(text)
    return flaky


class SessionScanSilentFailure(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sdir = Path(self.tmp.name) / "sessions" / "2026" / "10" / "10"
        self.sdir.mkdir(parents=True)
        good = json.dumps({"timestamp": "2026-10-10T01:00:00Z",
                           "type": "event_msg",
                           "payload": {"type": "task_started"}})
        f = self.sdir / "rollout-2026-10-10T01-00-00-bbb.jsonl"
        f.write_text(good + "\n{corrupted-line\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_corrupt_session_line_is_visible(self):
        err = io.StringIO()
        with mock.patch.object(m.json, "loads",
                               side_effect=_forced_loads(json.loads)):
            with contextlib.redirect_stderr(err):
                s = m.scan_sessions(self.sdir.parents[1], None, None, 10)
        self.assertIn("[NMB] scan_sessions", err.getvalue())
        self.assertTrue(any("malformed" in e for e in s["errors"]),
                        "errors field must report malformed lines: %r"
                        % s["errors"])


class HookTraceSilentFailure(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.trace = Path(self.tmp.name) / "hook-trace.jsonl"
        good = json.dumps({"at": "2026-10-10T01:00:00Z", "phase": "exit",
                           "event": "PreToolUse", "toolName": "Bash",
                           "toolUseId": "id-9", "elapsedMs": 3})
        self.trace.write_text(good + "\n{corrupted-line\n",
                              encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_corrupt_trace_line_is_visible(self):
        err = io.StringIO()
        with mock.patch.object(m.json, "loads",
                               side_effect=_forced_loads(json.loads)):
            with contextlib.redirect_stderr(err):
                h = m.scan_hook_trace(self.trace, None, None)
        self.assertIn("[NMB] scan_hook_trace", err.getvalue())
        self.assertTrue(h.get("errors") or h.get("malformedJsonLines"),
                        "hookTrace result must report malformed lines: %r"
                        % h)


if __name__ == "__main__":
    unittest.main()
