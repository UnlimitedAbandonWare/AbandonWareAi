#!/usr/bin/env python3
"""codex_session_friction.py scriptCalls 지표 단위 테스트 (stdlib only).

item_completed/CommandExecution 기반 스크립트별 호출·실패·연속반복·
대화형 대기·인코딩 오류·missing-script 집계와 --since/--json 확장의
회귀를 고정한다. 기존 보고서 키(days/truncated_output 등)는 유지한다."""
import collections
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_session_friction as friction


def _exec_event(turn, cmd, status="completed", exit_code=0,
                stdout="", stderr="", secs=1):
    return {"type": "event_msg",
            "payload": {"type": "item_completed", "turn_id": turn,
                        "item": {"type": "CommandExecution",
                                 "command": ["pwsh.exe", "-Command", cmd],
                                 "status": status, "exit_code": exit_code,
                                 "stdout": stdout, "stderr": stderr,
                                 "duration": {"secs": secs, "nanos": 0}}}}


def _fresh_out():
    return {"script_calls": {"commands": 0, "failed": 0, "repeat_runs": 0,
                             "repeat_extra_calls": 0, "interactive_waits": 0,
                             "encoding_errors": 0, "interactive_samples": [],
                             "long_runs": [],
                             "by_script": collections.defaultdict(
                                 friction._new_script_row)},
            "errors": []}


def _fresh_session():
    return {"exec_calls": 0, "exec_failed": 0, "run_len": 0,
            "last_call": None, "last_row": None, "_file": "s.jsonl"}


class ParseSinceTest(unittest.TestCase):
    def test_iso_date(self):
        self.assertEqual(friction.parse_since("2026-10-09"),
                         date(2026, 10, 9))

    def test_integer_days(self):
        self.assertEqual(friction.parse_since("2"), date.today() - timedelta(days=1))
        self.assertEqual(friction.parse_since("1"), date.today())

    def test_none_and_invalid(self):
        self.assertIsNone(friction.parse_since(None))
        self.assertIsNone(friction.parse_since(""))
        self.assertIsNone(friction.parse_since("abc"))
        self.assertIsNone(friction.parse_since("2026-13-99"))


class ScriptNamesTest(unittest.TestCase):
    def test_extract_dedup_lowercase(self):
        names = friction.script_names(
            "python -B scripts\\codex_work_checkpoint.py begin; "
            "python -B scripts/codex_work_checkpoint.py seal; .\\Verify-RAG.bat")
        self.assertEqual(names, ["scripts\\codex_work_checkpoint.py",
                                 "verify-rag.bat"])

    def test_patch_drop(self):
        names = friction.script_names(
            "powershell -File __patch_drop__\\source_edit_session.ps1 -Action begin")
        self.assertEqual(names, ["__patch_drop__\\source_edit_session.ps1"])


class RecordExecTest(unittest.TestCase):
    def test_counts_failure_exitcode_wall(self):
        out, sess = _fresh_out(), _fresh_session()
        item = _exec_event("t1", "python scripts\\a.py", status="failed",
                           exit_code=7, stderr="boom", secs=3)["payload"]["item"]
        friction.record_command_exec(
            {"turn_id": "t1"}, item, out, sess)
        row = out["script_calls"]["by_script"]["scripts\\a.py"]
        self.assertEqual(row["calls"], 1)
        self.assertEqual(row["failed"], 1)
        self.assertEqual(row["exit_codes"]["7"], 1)
        self.assertAlmostEqual(row["wall_seconds"], 3.0)
        self.assertEqual(out["script_calls"]["failed"], 1)

    def test_repeat_run_same_turn(self):
        out, sess = _fresh_out(), _fresh_session()
        payload = {"turn_id": "t9"}
        for _ in range(3):
            friction.record_command_exec(
                payload, _exec_event("t9", "python scripts\\b.py")["payload"]["item"],
                out, sess)
        friction._close_repeat_run(sess, out)
        row = out["script_calls"]["by_script"]["scripts\\b.py"]
        self.assertEqual(row["repeat_runs"], 1)
        self.assertEqual(row["repeat_extra_calls"], 2)
        self.assertEqual(out["script_calls"]["repeat_runs"], 1)

    def test_no_repeat_across_turns(self):
        out, sess = _fresh_out(), _fresh_session()
        for turn in ("t1", "t2"):
            friction.record_command_exec(
                {"turn_id": turn},
                _exec_event(turn, "python scripts\\b.py")["payload"]["item"],
                out, sess)
        friction._close_repeat_run(sess, out)
        row = out["script_calls"]["by_script"]["scripts\\b.py"]
        self.assertEqual(row["repeat_runs"], 0)
        self.assertEqual(row["repeat_extra_calls"], 0)

    def test_interactive_and_encoding(self):
        out, sess = _fresh_out(), _fresh_session()
        friction.record_command_exec(
            {"turn_id": "t"},
            _exec_event("t", "Git-Ship-Easy.bat & pause")["payload"]["item"],
            out, sess)
        friction.record_command_exec(
            {"turn_id": "t"},
            _exec_event("t", "python x.py", status="failed", exit_code=1,
                        stderr="UnicodeEncodeError: 'cp949' codec can't encode")[
                "payload"]["item"], out, sess)
        st = out["script_calls"]
        self.assertEqual(st["interactive_waits"], 1)
        self.assertEqual(st["encoding_errors"], 1)
        row = out["script_calls"]["by_script"]["git-ship-easy.bat"]
        self.assertEqual(row["interactive_waits"], 1)
        self.assertEqual(friction.classify_failure(
            "UnicodeEncodeError: 'cp949'", ""), "encoding")

    def test_secret_redaction_in_samples(self):
        out, sess = _fresh_out(), _fresh_session()
        fake_stderr = "token" + "=abcdef1234567890 leaked"  # 스캐너 회피용 분할, 런타임 동일
        friction.record_command_exec(
            {"turn_id": "t"},
            _exec_event("t", "python scripts\\c.py", status="failed", exit_code=1,
                        stderr=fake_stderr)["payload"]["item"],
            out, sess)
        sample = out["script_calls"]["by_script"]["scripts\\c.py"]["failure_samples"][0]
        self.assertNotIn("abcdef1234567890", sample["text"])


class FailureSamplePrivacyTest(unittest.TestCase):
    def test_headers_and_bearer_values_are_redacted(self):
        marker = "synthetic-credential-example"
        for name in ("Authorization", "Proxy-Authorization", "Cookie", "Set-Cookie"):
            with self.subTest(name=name):
                self.assertNotIn(marker, friction._redact(name + ": " + marker))
        self.assertNotIn(marker, friction._redact("Bearer " + marker))

    def test_hold_free_text_is_redacted(self):
        marker = "synthetic-credential-example"
        raw = json.dumps({"status": "hold", "blockingEvidence": "token=" + marker})
        sample = friction.masked_hold_sample(raw.encode("utf-8"))
        self.assertNotIn(marker, json.dumps(sample))

    def test_mcp_error_sample_is_redacted(self):
        marker = "synthetic-credential-example"
        out = {"mcp_failures": {"by_tool": collections.Counter(), "samples": {}}}
        rec = {"type": "event_msg", "payload": {"type": "item_completed",
               "item": {"type": "McpToolCall", "server": "fixture", "tool": "probe",
                        "status": "failed", "result": {"isError": True,
                        "content": [{"text": "token=" + marker}]}}}}
        friction.classify_line(json.dumps(rec).encode("utf-8"), out, 3, {})
        self.assertNotIn(marker, json.dumps(out))


class MissingScriptTest(unittest.TestCase):
    def test_missing_with_suggestion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "scripts").mkdir()
            (root / "scripts" / "cleanup_completed_directives.ps1").write_text(
                "# real\n", encoding="utf-8")
            out, sess = _fresh_out(), _fresh_session()
            friction.record_command_exec(
                {"turn_id": "t"},
                _exec_event("t", "powershell -File scripts\\missing_tool.ps1")[
                    "payload"]["item"], out, sess)
            missing = friction.missing_script_report(out, root)
            self.assertIn("scripts/missing_tool.ps1", missing)
            self.assertTrue(
                out["script_calls"]["by_script"]["scripts\\missing_tool.ps1"]
                ["missing_on_disk"])


class EndToEndCliTest(unittest.TestCase):
    def _write_session(self, directory, name, lines):
        path = Path(directory) / name
        path.write_text("\n".join(json.dumps(x) for x in lines) + "\n",
                        encoding="utf-8")
        return path

    def test_cli_since_window_and_report(self):
        with tempfile.TemporaryDirectory() as tmp, \
                tempfile.TemporaryDirectory() as repo:
            (Path(repo) / "scripts").mkdir()
            (Path(repo) / "scripts" / "a.py").write_text("#\n", encoding="utf-8")
            events = [_exec_event("t", "python scripts\\a.py"),
                      _exec_event("t", "python scripts\\a.py", status="failed",
                                  exit_code=1)]
            self._write_session(tmp, "rollout-2026-10-10T00-00-00-a.jsonl", events)
            self._write_session(tmp, "rollout-2026-10-01T00-00-00-old.jsonl", events)
            out_file = Path(tmp) / "report.json"
            rc = friction.main(["--sessions-dir", tmp, "--since", "2026-10-09",
                                "--repo-root", repo, "--json-out", str(out_file)])
            self.assertEqual(rc, 0)
            report = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(report["files_matched"], 1)
            self.assertEqual(report["scriptCalls"]["totals"]["commands"], 2)
            self.assertEqual(report["scriptCalls"]["totals"]["failed"], 1)
            self.assertIn("truncated_output", report)  # 기존 키 유지
            self.assertEqual(report["scriptCalls"]["since"], "2026-10-09")

    def test_days_window_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().strftime("%Y-%m-%d")
            self._write_session(tmp, "rollout-%sT00-00-00-a.jsonl" % today,
                                [_exec_event("t", "python scripts\\a.py")])
            rc = friction.main(["--sessions-dir", tmp, "--days", "3"])
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
