#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for scripts/grok_fanout_bridge.py.

Every subprocess interaction is mocked through gfb._run_tool (or gfb.subprocess.run)
so the suite never touches live processes, dispatchers or WMI.
"""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scripts.grok_fanout_bridge as gfb


def run_main(argv):
    """Run bridge main() capturing stdout; returns (exit_code, stdout_text)."""
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = gfb.main(argv)
    return code, buf.getvalue()


def fake_tool_result(rc=0, stdout="", stderr=""):
    return {"returncode": rc, "stdout": stdout, "stderr": stderr,
            "timedOut": False, "cmd": ["python", "-B", "tool"] + []}


DRYRUN_STDOUT = (
    "[agy_fanout] job=20261125-210000-abcdef-12345678 lanes=A,B,S fileCount=0 dryRun=True\n"
    "DRYRUN lane=A kind=devin reason=dispatcher_preview_accepted runDir=None\n"
    "DRYRUN lane=B kind=devin reason=dispatcher_preview_accepted runDir=None\n"
    "DRYRUN lane=S kind=codex reason=dispatcher_preview_accepted runDir=None\n"
    "SUMMARY job=20261125-210000-abcdef-12345678 started=0/3 dryRun=True persistentJob=False\n"
)

LIVE_STDOUT = (
    "[agy_fanout] job=20261125-210100-abcdef-87654321 lanes=A,B,S fileCount=1 dryRun=False\n"
    "STARTED lane=A kind=devin pid=111 runDir=C:\\runs\\a liveLog=1 stdout=0 stderr=0\n"
    "STARTED lane=B kind=devin pid=222 runDir=C:\\runs\\b liveLog=1 stdout=0 stderr=0\n"
    "STARTED lane=S kind=codex pid=333 runDir=C:\\runs\\s events.jsonl=10\n"
    "SUMMARY job=20261125-210100-abcdef-87654321 started=3/3 (status: python -B agy_fanout.py status 20261125-210100-abcdef-87654321)\n"
)

STATUS_STDOUT = (
    "lane=A devin pid=111 alive=True stdout=200 liveLog=300 exit=- verdict=-\n"
    "lane=S codex pid=333 alive=True events=500 last_message=120 exit=-\n"
)


class TestSelfTest(unittest.TestCase):
    def test_self_test_json_ok(self):
        code, out = run_main(["self-test", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "self-test")
        self.assertTrue(all(c["ok"] for c in payload["checks"]))
        self.assertIn("repoRoot", payload["guard"])

    def test_self_test_spawns_nothing(self):
        """self-test must never touch live processes."""
        def boom(*a, **k):
            raise AssertionError("subprocess spawned during self-test")
        with patch.object(gfb, "_run_tool", side_effect=boom), \
             patch.object(gfb.subprocess, "run", side_effect=boom), \
             patch.object(gfb.subprocess, "Popen", side_effect=boom):
            code, out = run_main(["self-test", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])

    def test_self_test_text_mode(self):
        code, out = run_main(["self-test"])
        self.assertEqual(code, 0)
        self.assertIn("self-test: OK", out)


class TestCwdGuard(unittest.TestCase):
    def test_resolves_under_grok_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            req = root / "req.txt"
            req.write_text("조사 요청", encoding="utf-8")
            with patch.object(gfb, "ALLOWED_INPUT_ROOTS", (root, gfb.REPO_ROOT)):
                with patch.object(gfb, "GROK_WORK_DIR", root):
                    resolved, err = gfb.resolve_input_path("req.txt", cwd=root)
            self.assertIsNone(err)
            self.assertEqual(resolved, req.resolve())

    def test_escape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            with patch.object(gfb, "ALLOWED_INPUT_ROOTS", (root,)):
                resolved, err = gfb.resolve_input_path("..\\..\\escape.txt", cwd=root,
                                                       must_exist=False)
            self.assertIsNone(resolved)
            self.assertEqual(err, "path_outside_allowed_roots")

    def test_absolute_outside_roots_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            outside = Path(tmp).resolve() / "note.txt"
            outside.write_text("x", encoding="utf-8")
            with patch.object(gfb, "ALLOWED_INPUT_ROOTS", (gfb.REPO_ROOT,)):
                with patch.object(gfb, "GROK_WORK_DIR", gfb.REPO_ROOT):
                    resolved, err = gfb.resolve_input_path(str(outside), cwd=gfb.REPO_ROOT)
            self.assertIsNone(resolved)
            self.assertEqual(err, "path_outside_allowed_roots")

    def test_deny_pattern(self):
        self.assertTrue(gfb.DENY_RE.search(".env"))
        self.assertTrue(gfb.DENY_RE.search("a\\auth.json"))
        self.assertTrue(gfb.DENY_RE.search("secret.pem"))
        self.assertFalse(gfb.DENY_RE.search("scripts/grok_fanout_bridge.py"))

    def test_guard_report(self):
        rep = gfb.cwd_guard_report()
        self.assertTrue(rep["repoRootOk"])
        self.assertEqual(rep["anchoredTo"], "script")
        self.assertIn(str(gfb.REPO_ROOT), rep["allowedRoots"])


class TestFilesValidation(unittest.TestCase):
    def test_repo_file_accepted(self):
        files, err = gfb.normalize_repo_files("scripts/agy_fanout.py")
        self.assertIsNone(err)
        self.assertEqual(files, ["scripts/agy_fanout.py"])

    def test_repo_file_backslash_normalized(self):
        files, err = gfb.normalize_repo_files("scripts\\agy_fanout.py")
        self.assertIsNone(err)
        self.assertEqual(files, ["scripts/agy_fanout.py"])

    def test_outside_repo_rejected(self):
        files, err = gfb.normalize_repo_files("../outside.py")
        self.assertIsNone(files)
        self.assertIsNotNone(err)

    def test_agents_md_denied(self):
        files, err = gfb.normalize_repo_files("AGENTS.md")
        self.assertIsNone(files)
        self.assertIn(err, ("file_scope_invalid", "path_denied"))

    def test_missing_file_rejected(self):
        files, err = gfb.normalize_repo_files("scripts/definitely_missing_9f3d.py")
        self.assertIsNone(files)
        self.assertEqual(err, "file_not_found")

    def test_dedup_sorted(self):
        files, err = gfb.normalize_repo_files(
            "scripts/agy_fanout.py,scripts/agy_fanout.py,scripts/agy_codex_sol.py")
        self.assertIsNone(err)
        self.assertEqual(files, ["scripts/agy_codex_sol.py", "scripts/agy_fanout.py"])


class TestLaunch(unittest.TestCase):
    def _captured(self, result):
        calls = []

        def fake(script, argv, timeout):
            calls.append({"script": script, "argv": argv, "timeout": timeout})
            return result
        return calls, fake

    def test_launch_dry_run_json(self):
        calls, fake = self._captured(fake_tool_result(rc=0, stdout=DRYRUN_STDOUT))
        with patch.object(gfb, "_run_tool", side_effect=fake):
            code, out = run_main(["launch", "--text", "inspect the chat path",
                                  "--dry-run", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["dryRun"])
        self.assertEqual(payload["job"], "20261125-210000-abcdef-12345678")
        self.assertEqual(len(payload["lanes"]), 3)
        self.assertIn("statusCommand", payload)
        self.assertEqual(len(calls), 1)
        call = calls[0]
        self.assertEqual(call["script"], gfb.AGY_FANOUT)
        argv = call["argv"]
        self.assertEqual(argv[0], "launch")
        self.assertIn("--dry-run", argv)
        self.assertIn("--text", argv)
        self.assertEqual(argv[argv.index("--sol-sandbox") + 1], "read-only")
        self.assertEqual(argv[argv.index("--only") + 1], "A,B,S")
        self.assertEqual(argv[argv.index("--verify-sec") + 1], str(gfb.DEFAULT_VERIFY_SEC))

    def test_launch_live_started(self):
        calls, fake = self._captured(fake_tool_result(rc=0, stdout=LIVE_STDOUT))
        with patch.object(gfb, "_run_tool", side_effect=fake):
            code, out = run_main(["launch", "--text", "구현 요청",
                                  "--files", "scripts/agy_fanout.py",
                                  "--only", "B,S", "--sol-sandbox", "workspace-write",
                                  "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["started"], 3)
        self.assertEqual(payload["total"], 3)
        argv = calls[0]["argv"]
        self.assertEqual(argv[argv.index("--files") + 1], "scripts/agy_fanout.py")
        self.assertEqual(argv[argv.index("--only") + 1], "B,S")
        self.assertEqual(argv[argv.index("--sol-sandbox") + 1], "workspace-write")

    def test_launch_deduped_exit4(self):
        calls, fake = self._captured(fake_tool_result(
            rc=4, stdout="DEDUPED reason=request_reserved job=old-job-1\n"))
        with patch.object(gfb, "_run_tool", side_effect=fake):
            code, out = run_main(["launch", "--text", "dup", "--json"])
        self.assertEqual(code, 4)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["deduped"], "old-job-1")

    def test_launch_partial_exit2(self):
        calls, fake = self._captured(fake_tool_result(
            rc=2, stdout="FAILED lane=A kind=devin reason=wmi_create_failed runDir=None\n"
                         "SUMMARY job=j2 started=0/3\n"))
        with patch.object(gfb, "_run_tool", side_effect=fake):
            code, out = run_main(["launch", "--text", "x", "--json"])
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(out)["ok"])

    def test_launch_timeout(self):
        res = fake_tool_result(rc=None, stdout="", stderr="timeout_after_900s")
        res["timedOut"] = True
        with patch.object(gfb, "_run_tool", return_value=res):
            code, out = run_main(["launch", "--text", "x", "--json"])
        self.assertEqual(code, 1)
        self.assertTrue(json.loads(out)["timedOut"])

    def test_launch_validation_blocks_spawn(self):
        def boom(*a, **k):
            raise AssertionError("spawned on invalid input")
        with patch.object(gfb, "_run_tool", side_effect=boom):
            code, out = run_main(["launch", "--text", "x", "--only", "Z", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["reason"], "only_invalid")

    def test_launch_empty_text_rejected(self):
        code, out = run_main(["launch", "--text", "   ", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["reason"], "empty_request")

    def test_launch_files_scope_rejected(self):
        code, out = run_main(["launch", "--text", "x",
                              "--files", "../escape.py", "--json"])
        self.assertEqual(code, 1)
        self.assertTrue(json.loads(out)["reason"].startswith("files_"))

    def test_launch_text_file_forwarded_absolute(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            req = root / "req.txt"
            req.write_text("request from file", encoding="utf-8")
            captured = []

            def fake(script, argv, timeout):
                captured.append(argv)
                return fake_tool_result(rc=0, stdout=DRYRUN_STDOUT)
            with patch.object(gfb, "ALLOWED_INPUT_ROOTS", (root, gfb.REPO_ROOT)), \
                 patch.object(gfb, "GROK_WORK_DIR", root), \
                 patch.object(gfb, "_run_tool", side_effect=fake):
                code, out = run_main(["launch", "--text-file", str(req), "--dry-run", "--json"])
        self.assertEqual(code, 0)
        argv = captured[0]
        self.assertEqual(argv[argv.index("--text-file") + 1], str(req.resolve()))

    def test_launch_mutually_exclusive(self):
        with self.assertRaises(SystemExit):
            with redirect_stdout(io.StringIO()):
                gfb.main(["launch", "--text", "a", "--text-file", "b.txt"])


class TestStatus(unittest.TestCase):
    def test_status_job_json(self):
        captured = []

        def fake(script, argv, timeout):
            captured.append({"script": script, "argv": argv})
            return fake_tool_result(rc=0, stdout=STATUS_STDOUT)
        with patch.object(gfb, "_run_tool", side_effect=fake):
            code, out = run_main(["status", "job-1_ABC", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["kind"], "fanout-job")
        self.assertEqual(payload["job"], "job-1_ABC")
        self.assertEqual(len(payload["lanes"]), 2)
        self.assertEqual(payload["lanes"][0]["lane"], "A")
        self.assertEqual(payload["lanes"][0]["alive"], "True")
        self.assertEqual(captured[0]["script"], gfb.AGY_FANOUT)
        self.assertEqual(captured[0]["argv"], ["status", "job-1_ABC"])

    def test_status_no_job_uses_sol_bridge(self):
        captured = []

        def fake(script, argv, timeout):
            captured.append({"script": script, "argv": argv})
            return fake_tool_result(rc=0, stdout="Codex Executable: C:\\codex.exe\n")
        with patch.object(gfb, "_run_tool", side_effect=fake):
            code, out = run_main(["status", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["kind"], "sol-environment")
        self.assertEqual(captured[0]["script"], gfb.AGY_CODEX_SOL)

    def test_status_invalid_job(self):
        def boom(*a, **k):
            raise AssertionError("spawned on invalid job id")
        with patch.object(gfb, "_run_tool", side_effect=boom):
            code, out = run_main(["status", "bad/job", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["reason"], "invalid_job_id")


class TestParsing(unittest.TestCase):
    def test_parse_launch_output(self):
        parsed = gfb.parse_launch_output(LIVE_STDOUT)
        self.assertEqual(parsed["job"], "20261125-210100-abcdef-87654321")
        self.assertEqual(parsed["summary"]["started"], 3)
        self.assertEqual(len(parsed["lanes"]), 3)
        self.assertEqual(parsed["lanes"][0]["state"], "STARTED")
        self.assertEqual(parsed["lanes"][0]["pid"], "111")

    def test_parse_launch_output_korean(self):
        text = LIVE_STDOUT + "FAILED lane=X kind=devin reason=한글사유 runDir=None\n"
        parsed = gfb.parse_launch_output(text)
        reasons = [l["reason"] for l in parsed["lanes"]]
        self.assertIn("한글사유", reasons)

    def test_decode_bytes_utf16(self):
        data = "SUMMARY job=j1 started=1/3".encode("utf-16")
        self.assertIn("SUMMARY", gfb.decode_bytes(data))


if __name__ == "__main__":
    unittest.main()
