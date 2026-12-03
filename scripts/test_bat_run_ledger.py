#!/usr/bin/env python3
"""Unit tests for scripts/bat_run_ledger.py (directive devin-bat-run-ledger-58a6f2c1 W8).
Run only this file:  python -B scripts/test_bat_run_ledger.py
"""
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "bat_run_ledger", os.path.join(HERE, "bat_run_ledger.py"))
brl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(brl)

KST = timezone(timedelta(hours=9))


def _load(mod_dir):
    rows = []
    for fn in sorted(os.listdir(mod_dir)):
        if fn.endswith(".jsonl"):
            with io.open(os.path.join(mod_dir, fn), encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        rows.append(json.loads(line))
    return rows


class BatRunLedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="batrun-test-")
        self.dir_p = mock.patch.object(brl, "LEDGER_DIR", self.tmp)
        self.dir_p.start()
        self.addCleanup(self.dir_p.stop)
        self.git_p = mock.patch.object(brl, "git_head", return_value="abc1234")
        self.git_p.start()
        self.addCleanup(self.git_p.stop)
        self.dirty_p = mock.patch.object(brl, "tree_dirty", return_value=False)
        self.dirty_p.start()
        self.addCleanup(self.dirty_p.stop)

    def test_append_and_masking(self):
        brl.main(["append", "--phase", "end", "--bat", "Verify-RAG.bat",
                  "--args", "--" + "token" + "=" + "abc123 -x", "--exit", "0"])
        rows = _load(self.tmp)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["schemaVersion"], "awx.bat_run.v1")
        self.assertEqual(r["bat"], "Verify-RAG.bat")
        self.assertEqual(r["exit"], 0)
        self.assertNotIn("abc123", r["args"])
        self.assertIn("[REDACTED]", r["args"])
        self.assertEqual(r["head"], "abc1234")

    def test_comma_semicolon_secret_redaction_args_error_summary_failure_reason(self):
        cases = {
            "password=abc,123;def ERR_01": "password=[REDACTED] ERR_01",
            "token=abc,123;def ERR_02": "token=[REDACTED] ERR_02",
        }
        for raw, expected in cases.items():
            self.assertEqual(brl._redact(raw, 300), expected)

        rc = brl.main([
            "append", "--phase", "end", "--bat", "Redact-Edge.bat",
            "--args", "password=pwA,comma42;semiB token=tokC,comma99;semiD ERR_01",
            "--exit", "9",
            "--error-summary", "password=pwA,comma42;semiB ERR_02",
            "--failure-reason", "token=tokC,comma99;semiD ERR_03"])
        self.assertEqual(rc, 0)
        row = _load(self.tmp)[0]
        self.assertEqual(row["args"],
                         "password=[REDACTED] token=[REDACTED] ERR_01")
        self.assertEqual(row["errorSummary"], "password=[REDACTED] ERR_02")
        self.assertEqual(row["failureReason"], "token=[REDACTED] ERR_03")
        combined = "\n".join([row["args"], row["errorSummary"], row["failureReason"]])
        for fragment in ("pwA", "comma42", "semiB", "tokC", "comma99", "semiD"):
            self.assertNotIn(fragment, combined)

    def test_preflight_cmd_has_zero_cmdcmdline_secret_sink(self):
        preflight = os.path.join(HERE, "bat_policy_preflight.cmd")
        with io.open(preflight, encoding="utf-8") as f:
            src = f.read().lower()
        self.assertEqual(src.count("cmdcmdline"), 0)

    def test_caller_rules(self):
        self.assertEqual(brl.detect_caller({"AWX_CALLER": "qa"}), "qa")
        self.assertEqual(brl.detect_caller({"DEVIN": "1"}), "devin")
        self.assertEqual(brl.detect_caller({"DEVIN_SESSION_ID": "s"}), "devin")
        # Credential-like vars are machine-global, not a live session marker:
        # a persistent DEVIN_API_KEY/DEVIN_TOKEN alone must not read "devin".
        self.assertEqual(brl.detect_caller({"DEVIN_API_KEY": "x"}), "user")
        self.assertEqual(brl.detect_caller({"DEVIN_TOKEN": "x"}), "user")
        self.assertEqual(brl.detect_caller({"CODEX": "1"}), "codex")
        self.assertEqual(brl.detect_caller({"CODEX_SESSION": "s"}), "codex")
        self.assertEqual(brl.detect_caller({"CODEX_API_KEY": "x"}), "user")
        self.assertEqual(brl.detect_caller({"ANTIGRAVITY": "1"}), "agy")
        self.assertEqual(brl.detect_caller({"AGY_SESSION": "s"}), "agy")
        self.assertEqual(brl.detect_caller({"AGENT_SESSION": "1"}), "agent")
        self.assertEqual(brl.detect_caller({}), "user")

    def test_open_begins_orphan_marks(self):
        brl.append_record({"phase": "begin", "bat": "Start-RAG.bat",
                           "runKey": "k1", "caller": "test"})
        brl.append_record({"phase": "end", "bat": "Start-RAG.bat",
                           "runKey": "k1", "exit": 0, "caller": "test"})
        brl.append_record({"phase": "begin", "bat": "Verify-RAG.bat",
                           "runKey": "k2", "caller": "test"})
        opens = brl.open_begins(brl.iter_records(3))
        self.assertEqual(len(opens), 1)
        self.assertEqual(opens[0][0].get("runKey"), "k2")
        self.assertEqual(opens[0][1], "RUNNING/ORPHAN")
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            self.assertEqual(brl.main(["tail", "--days", "3"]), 0)
        marked = [json.loads(line) for line in buf.getvalue().splitlines()
                  if line.strip()]
        orphan = [r for r in marked if r.get("runKey") == "k2"]
        self.assertEqual(orphan[0].get("state"), "RUNNING/ORPHAN")
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            self.assertEqual(brl.main(["summary", "--days", "3"]), 0)
        self.assertIn("[RUNNING/ORPHAN]", buf.getvalue())
        self.assertIn("open=1", buf.getvalue())

    def test_summary_counts(self):
        for i, ex in enumerate([0, 1, 0]):
            brl.append_record({"phase": "end", "bat": "Debug-RAG.bat",
                               "exit": ex, "caller": "test"})
        brl.append_record({"phase": "begin", "bat": "Debug-RAG.bat",
                           "caller": "test"})
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            self.assertEqual(brl.main(["summary", "--days", "3"]), 0)
        out = buf.getvalue()
        self.assertIn("Debug-RAG.bat", out)
        self.assertIn("runs=3", out)
        self.assertIn("total=3", out)  # begin phase excluded from run count

    def test_should_run_unconfirmed_begin_without_end(self):
        brl.append_record({"phase": "begin", "bat": "vErIfY-RAG.bat",
                           "runKey": "pending-one", "caller": "test"})
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = brl.main(["should-run", "Verify-RAG.bat"])
        self.assertEqual(rc, 4)
        self.assertIn("FIX_FIRST", buf.getvalue())
        self.assertIn("unconfirmed", buf.getvalue())

    def test_should_run_legacy_begin_without_end(self):
        brl.append_record({"phase": "begin", "bat": "Verify-RAG.bat",
                           "caller": "test"})
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = brl.main(["should-run", "Verify-RAG.bat"])
        self.assertEqual(rc, 4)
        self.assertIn("FIX_FIRST", buf.getvalue())

    def test_should_run_unconfirmed_begin_after_completed_run(self):
        brl.append_record({"phase": "end", "bat": "Verify-RAG.bat",
                           "runKey": "old-completed", "exit": 0,
                           "head": "abc1234", "caller": "test"})
        brl.append_record({"phase": "begin", "bat": "Verify-RAG.bat",
                           "runKey": "new-pending", "caller": "test"})
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = brl.main(["should-run", "Verify-RAG.bat"])
        self.assertEqual(rc, 4)
        self.assertIn("unconfirmed", buf.getvalue())

    def test_should_run_matching_end_preserves_recent_ok(self):
        brl.append_record({"phase": "begin", "bat": "Verify-RAG.bat",
                           "runKey": "completed-one", "caller": "test"})
        brl.append_record({"phase": "end", "bat": "Verify-RAG.bat",
                           "runKey": "completed-one", "exit": 0,
                           "head": "abc1234", "caller": "test"})
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = brl.main(["should-run", "Verify-RAG.bat"])
        self.assertEqual(rc, 3)
        self.assertIn("SKIP_RECENT_OK", buf.getvalue())

    def test_should_run_other_bat_begin_does_not_block(self):
        brl.append_record({"phase": "begin", "bat": "Other.bat",
                           "runKey": "other-pending", "caller": "test"})
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = brl.main(["should-run", "Verify-RAG.bat"])
        self.assertEqual(rc, 0)
        self.assertIn("RUN:", buf.getvalue())


    def test_should_run_no_history(self):
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = brl.main(["should-run", "Never-Seen.bat"])
        self.assertEqual(rc, 0)
        self.assertIn("RUN", buf.getvalue())

    def test_should_run_skip_recent_ok(self):
        brl.append_record({"phase": "end", "bat": "Verify-RAG.bat", "exit": 0,
                           "head": "abc1234", "caller": "test"})
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = brl.main(["should-run", "Verify-RAG.bat"])
        self.assertEqual(rc, 3)
        self.assertIn("SKIP_RECENT_OK", buf.getvalue())

    def test_should_run_fix_first(self):
        for _ in range(2):
            brl.append_record({"phase": "end", "bat": "start_rag_stack.ps1",
                               "exit": 1, "failurePoint": "port-conflict",
                               "status": "failed", "caller": "test",
                               "result_path": "var\\rag-launcher\\x"})
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = brl.main(["should-run", "start_rag_stack.ps1"])
        self.assertEqual(rc, 4)
        self.assertIn("FIX_FIRST", buf.getvalue())
        self.assertIn("port-conflict", buf.getvalue())

    def test_should_run_after_dirty_tree(self):
        brl.append_record({"phase": "end", "bat": "Verify-RAG.bat", "exit": 0,
                           "head": "abc1234", "caller": "test"})
        with mock.patch.object(brl, "tree_dirty", return_value=True):
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = brl.main(["should-run", "Verify-RAG.bat"])
        self.assertEqual(rc, 0)
        self.assertIn("tree dirty", buf.getvalue())

    def test_backfill(self):
        src = os.path.join(self.tmp, "rag-launcher")
        run = os.path.join(src, "20990101-120000-deadbeef")
        os.makedirs(run)
        with io.open(os.path.join(run, "result.json"), "w", encoding="utf-8") as f:
            json.dump({"ok": False, "status": "failed", "stage": "PREFLIGHT",
                       "failurePoint": "launcher"}, f)
        rc = brl.main(["backfill", "--from", src, "--days", "36500"])
        self.assertEqual(rc, 0)
        rows = _load(self.tmp)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["caller"], "unknown")
        self.assertEqual(rows[0]["runId"], "20990101-120000-deadbeef")
        self.assertEqual(rows[0]["failurePoint"], "launcher")
        # idempotent
        rc = brl.main(["backfill", "--from", src, "--days", "36500"])
        self.assertEqual(rc, 0)
        self.assertEqual(len(_load(self.tmp)), 1)

    def test_hook_preserves_exit_code(self):
        """bat_run_hook.cmd must not change the caller's exit code."""
        hook = os.path.join(HERE, "bat_run_hook.cmd")
        bat = os.path.join(self.tmp, "fake.bat")
        with io.open(bat, "w", newline="\r\n") as f:
            f.write("@echo off\r\n"
                    "call \"%s\" begin \"%%~nx0\" %%*\r\n" % hook +
                    "call \"%s\" end \"%%~nx0\" 7\r\n" % hook +
                    "exit /b 7\r\n")
        env = dict(os.environ, AWX_BATRUN_DIR=self.tmp, AWX_CALLER="test")
        cmdexe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                              "System32", "cmd.exe")
        p = subprocess.run([cmdexe, "/c", bat, "arg1", "arg2"],
                           capture_output=True, env=env)
        self.assertEqual(p.returncode, 7)
        rows = _load(self.tmp)
        phases = sorted(r["phase"] for r in rows)
        self.assertEqual(phases, ["begin", "end"])
        self.assertEqual(rows[-1]["exit"], 7)
        self.assertEqual(rows[-1]["caller"], "test")
        # args must not shift the bat name away (shift regression guard)
        self.assertEqual(rows[-1]["bat"], "fake.bat")
        begins = [r for r in rows if r["phase"] == "begin"]
        self.assertEqual(begins[0]["bat"], "fake.bat")
        self.assertIn("arg1", begins[0]["args"])

    def test_hook_redacts_unquoted_comma_semicolon_secret_args(self):
        hook = os.path.join(HERE, "bat_run_hook.cmd")
        bat = os.path.join(self.tmp, "secret-edge.bat")
        with io.open(bat, "w", newline="\r\n") as f:
            f.write("@echo off\r\n"
                    "call \"%s\" begin \"%%~nx0\" %%*\r\n" % hook +
                    "call \"%s\" end \"%%~nx0\" 0\r\n" % hook +
                    "exit /b 0\r\n")
        env = dict(os.environ, AWX_BATRUN_DIR=self.tmp, AWX_CALLER="test")
        cmdexe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                              "System32", "cmd.exe")
        p = subprocess.run([cmdexe, "/c", bat,
                            "password=pwA,comma42;semiB",
                            "token=tokC,comma99;semiD", "ERR_01"],
                           capture_output=True, env=env)
        self.assertEqual(p.returncode, 0)
        rows = _load(self.tmp)
        self.assertEqual(sorted(r["phase"] for r in rows), ["begin", "end"])
        begin = [r for r in rows if r["phase"] == "begin"][0]
        self.assertIn("arg1=[REDACTED]", begin["args"])
        for fragment in ("password", "token", "pwA", "comma42", "semiB",
                         "tokC", "comma99", "semiD"):
            self.assertNotIn(fragment.lower(), begin["args"].lower())

    def test_hook_noop_without_python_path(self):
        """Missing python -> hook still exits 0 (no interference)."""
        hook = os.path.join(HERE, "bat_run_hook.cmd")
        env = dict(os.environ, AWX_BATRUN_DIR=self.tmp, PATH="")
        cmdexe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                              "System32", "cmd.exe")
        p = subprocess.run([cmdexe, "/c", "call", hook, "end", "X.bat", "3"],
                           capture_output=True, env=env)
        self.assertEqual(p.returncode, 0)

    def test_begin_hook_single_call(self):
        """begin-hook mints runKey/t0 AND writes the begin record in one call."""
        buf = io.StringIO()
        clean = {"AWX_TRACE_ID": "", "AWX_EXECUTION_MODE": "",
                 "AWX_WORKER_REUSED": "", "AWX_ALERT_WINDOW_SPAWNED": ""}
        with mock.patch.dict(os.environ, clean):
            with mock.patch("sys.stdout", buf):
                rc = brl.main(["begin-hook", "--bat", "Fake.bat",
                               "--args", "--" + "token" + "=" + "abc123 -x"])
        self.assertEqual(rc, 0)
        key, t0 = buf.getvalue().split()
        self.assertRegex(key, r"^[a-f0-9]{12}$")
        self.assertRegex(t0, r"^[0-9]{1,16}$")
        rows = _load(self.tmp)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["phase"], "begin")
        self.assertEqual(r["bat"], "Fake.bat")
        self.assertEqual(r["runKey"], key)
        self.assertEqual(r["invocationStartedAtMs"], int(t0))
        self.assertEqual(r["traceId"], key)  # default: runKey correlation
        self.assertEqual(r["schemaVersion"], "awx.bat_run.v1")
        self.assertNotIn("abc123", r["args"])

    def test_begin_hook_rejects_blank_bat(self):
        buf = io.StringIO()
        with mock.patch("sys.stderr", buf):
            rc = brl.main(["begin-hook", "--bat", "   "])
        self.assertEqual(rc, 2)
        self.assertIn("invalid_hook_arguments", buf.getvalue())

    def test_begin_hook_trace_id_override(self):
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = brl.main(["begin-hook", "--bat", "Fake.bat",
                           "--trace-id", "caller-trace-9"])
        self.assertEqual(rc, 0)
        rows = _load(self.tmp)
        self.assertEqual(rows[0]["traceId"], "caller-trace-9")

    def test_optional_trace_error_fields(self):
        rc = brl.main(["append", "--phase", "end", "--bat", "W.bat",
                       "--exit", "5", "--trace-id", "trace-42",
                       "--execution-mode", "headless",
                       "--worker-reused", "1",
                       "--log-path", "var\\logs\\w.log",
                       "--stderr-path", "var\\logs\\w.err",
                       "--error-summary",
                       "boom " + "token" + "=" + "sekrit " + "x" * 400,
                       "--approval-verdict", "approved",
                       "--alert-window-spawned", "true"])
        self.assertEqual(rc, 0)
        r = _load(self.tmp)[0]
        self.assertEqual(r["traceId"], "trace-42")
        self.assertEqual(r["executionMode"], "headless")
        self.assertIs(r["workerReused"], True)
        self.assertEqual(r["logPath"], "var\\logs\\w.log")
        self.assertEqual(r["stderrPath"], "var\\logs\\w.err")
        self.assertNotIn("sekrit", r["errorSummary"])
        self.assertIn("[REDACTED]", r["errorSummary"])
        self.assertLessEqual(len(r["errorSummary"]), 300)
        self.assertEqual(r["failureSignature"], "exit:5")  # auto-derived
        self.assertEqual(r["approvalVerdict"], "approved")
        self.assertIs(r["alertWindowSpawned"], True)

    def test_optional_fields_absent_by_default(self):
        clean = {"AWX_TRACE_ID": "", "AWX_EXECUTION_MODE": "",
                 "AWX_WORKER_REUSED": "", "AWX_ALERT_WINDOW_SPAWNED": ""}
        with mock.patch.dict(os.environ, clean):
            rc = brl.main(["append", "--phase", "end", "--bat", "Plain.bat",
                           "--exit", "0"])
        self.assertEqual(rc, 0)
        r = _load(self.tmp)[0]
        for k in ("traceId", "executionMode", "workerReused", "logPath",
                  "stderrPath", "errorSummary", "failureSignature",
                  "approvalVerdict", "alertWindowSpawned"):
            self.assertNotIn(k, r)

    def test_legacy_newrun_append_begin_compat(self):
        """Old two-spawn path (newrun + append --hook --phase begin) still works."""
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            self.assertEqual(brl.main(["newrun"]), 0)
        key, t0 = buf.getvalue().split()
        rc = brl.main(["append", "--hook", "--phase", "begin", "--bat", "X.bat",
                       "--runkey", key, "--t0", t0, "--args", "a"])
        self.assertEqual(rc, 0)
        r = _load(self.tmp)[0]
        self.assertEqual(r["phase"], "begin")
        self.assertEqual(r["runKey"], key)
        self.assertEqual(r["invocationStartedAtMs"], int(t0))

    def test_hook_cmd_begin_single_python_spawn(self):
        """Structural: the begin path of bat_run_hook.cmd spawns python once."""
        hook = os.path.join(HERE, "bat_run_hook.cmd")
        with io.open(hook, encoding="utf-8") as f:
            src = f.read()
        begin_block = src.split(":hook_begin_go", 1)[1].split(":hook_end", 1)[0]
        self.assertEqual(begin_block.count("python -B"), 1)
        self.assertIn("begin-hook", begin_block)
        self.assertNotIn("newrun", begin_block)

    def test_hook_begin_end_share_trace(self):
        """End-to-end: one begin-hook spawn; begin/end share traceId + mode."""
        hook = os.path.join(HERE, "bat_run_hook.cmd")
        bat = os.path.join(self.tmp, "fake2.bat")
        with io.open(bat, "w", newline="\r\n") as f:
            f.write("@echo off\r\n"
                    "call \"%s\" begin \"%%~nx0\"\r\n" % hook +
                    "call \"%s\" end \"%%~nx0\" 0\r\n" % hook +
                    "exit /b 0\r\n")
        env = {k: v for k, v in os.environ.items()
               if k not in ("AWX_TRACE_ID", "AWX_EXECUTION_MODE",
                            "AWX_WORKER_REUSED", "AWX_ALERT_WINDOW_SPAWNED")}
        env.update(AWX_BATRUN_DIR=self.tmp, AWX_CALLER="test")
        cmdexe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                              "System32", "cmd.exe")
        p = subprocess.run([cmdexe, "/c", bat], capture_output=True, env=env)
        self.assertEqual(p.returncode, 0)
        rows = _load(self.tmp)
        self.assertEqual(sorted(r["phase"] for r in rows), ["begin", "end"])
        begin = [r for r in rows if r["phase"] == "begin"][0]
        end = [r for r in rows if r["phase"] == "end"][0]
        self.assertEqual(begin["runKey"], end["runKey"])
        self.assertEqual(begin["traceId"], end["traceId"])
        self.assertEqual(begin["executionMode"], "headless")
        self.assertEqual(end["executionMode"], "headless")


if __name__ == "__main__":
    unittest.main(verbosity=2)
