#!/usr/bin/env python3
"""Contract tests for agent_work_guard: allow create/search/recovery, per-agent I/O."""
from pathlib import Path
import sys
import tempfile
import unittest
import json

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_work_guard as g  # noqa: E402


class PathVerdict(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "main" / "java").mkdir(parents=True)
        (self.root / "main" / "java" / "Foo.java").write_text("class Foo {}\n")
        (self.root / "src" / "test" / "java").mkdir(parents=True)
        (self.root / "src" / "test" / "java" / "FooTest.java").write_text("class T {}\n")
        (self.root / "AGENTS.md").write_text("# x\n")
        (self.root / "gradlew.bat").write_text("@echo off\n")
        (self.root / "settings.gradle.kts").write_text("//\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_existing_src_test_read_allowed(self):
        v = g.verdict_for_cmd(
            self.root, "Get-Content src/test/java/FooTest.java")
        self.assertEqual("allow", v["decision"], v)

    def test_create_missing_allowed(self):
        v = g.verdict_for_cmd(
            self.root, "New-Item -ItemType File main/java/NewFile.java")
        self.assertEqual("allow", v["decision"], v)
        self.assertEqual("create", v["intent"])

    def test_search_missing_allowed(self):
        v = g.verdict_for_cmd(self.root, "rg -n Foo main/java/Missing.java")
        self.assertEqual("allow", v["decision"])
        self.assertEqual("search", v["intent"])

    def test_rg_type_flag_and_pager_not_misclassified_as_read(self):
        for cmd in (
            "rg --type py Foo main/java/Missing.java",
            "powershell -NoProfile -Command \"rg --type java Bar main/java/Missing.java\"",
            "rg -n Foo main/java/Missing.java | more",
        ):
            v = g.verdict_for_cmd(self.root, cmd)
            self.assertEqual("allow", v["decision"], (cmd, v))
            self.assertEqual("search", v["intent"], (cmd, v))
        v_py = g.verdict_for_cmd(self.root, "python -B -c \"print(type('x'))\" main/java/Missing.java")
        self.assertEqual("allow", v_py["decision"], v_py)
        self.assertEqual("other", v_py["intent"], v_py)

    def test_real_type_command_still_blocked_when_missing(self):
        v = g.verdict_for_cmd(self.root, "type main/java/Missing.java")
        self.assertEqual("block", v["decision"], v)
        self.assertEqual("read", v["intent"], v)
        self.assertEqual("path-does-not-exist", v["reason"], v)

    def test_outside_read_allowed(self):
        sibling = self.root.parent / "quarantine.jsonl"
        sibling.write_text("{}\n")
        v = g.verdict_for_cmd(
            self.root, "Get-Content -LiteralPath '%s'" % sibling)
        # no project-relative file extracted from abs path outside prefixes
        self.assertEqual("allow", v["decision"])

    def test_missing_read_blocked(self):
        v = g.verdict_for_cmd(
            self.root, "Get-Content -Raw main/java/Missing.java")
        self.assertEqual("block", v["decision"])
        self.assertEqual("path-does-not-exist", v["reason"])
        self.assertIn("create", v["next"])

    def test_wrong_src_main_read_blocked(self):
        v = g.verdict_for_cmd(
            self.root, "Get-Content src/main/java/Foo.java")
        self.assertEqual("block", v["decision"])
        self.assertEqual("doubled-src-prefix", v["reason"])


class RetryRecovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "main" / "java").mkdir(parents=True)
        self.ledger = str(self.root / "ledger.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_same_missing_retry_blocks_then_create_unlocks(self):
        rel = "main\\java\\Created.java"
        cmd_read = "Get-Content main/java/Created.java"
        for i in range(3):
            g.record(self.root, rel, "fail", "missing", self.ledger,
                     agent="grok", actor="root", call_id="c%d" % i)
        v = g.verdict_for_cmd(self.root, cmd_read, self.ledger,
                              agent="grok", actor="root")
        self.assertEqual("block", v["decision"])
        (self.root / "main" / "java" / "Created.java").write_text("ok\n")
        v2 = g.verdict_for_cmd(self.root, cmd_read, self.ledger,
                               agent="grok", actor="root")
        self.assertEqual("allow", v2["decision"], v2)

    def test_agents_do_not_share_fail_counts(self):
        rel = "main\\java\\Foo.java"
        (self.root / "main" / "java" / "Foo.java").write_text("x\n")
        for i in range(3):
            g.record(self.root, rel, "fail", "parser", self.ledger,
                     agent="codex", actor="root", call_id="x%d" % i)
        v_codex = g.verdict_for_cmd(
            self.root, "Get-Content main/java/Foo.java", self.ledger,
            agent="codex", actor="root")
        v_grok = g.verdict_for_cmd(
            self.root, "Get-Content main/java/Foo.java", self.ledger,
            agent="grok", actor="root")
        self.assertEqual("block", v_codex["decision"])
        self.assertEqual("allow", v_grok["decision"])

    def test_duplicate_call_id_not_counted_twice(self):
        rel = "main\\java\\Foo.java"
        (self.root / "main" / "java" / "Foo.java").write_text("x\n")
        a = g.record(self.root, rel, "fail", "parser", self.ledger,
                     agent="devin", actor="root", call_id="same")
        b = g.record(self.root, rel, "fail", "parser", self.ledger,
                     agent="devin", actor="root", call_id="same")
        self.assertEqual(1, a["fails"])
        self.assertFalse(b["recorded"])
        self.assertEqual(1, b["fails"])


class Adapters(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "main" / "java").mkdir(parents=True)
        self.ledger = str(self.root / "ledger.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_grok_post_reports_through_ledger_without_an_allow_decision(self):
        for hook_event in ("PostToolUse", "PostToolUseFailure"):
            with self.subTest(hook_event=hook_event):
                payload, code = g.hook(self.root, {"hookEventName": hook_event,
                                                    "toolName": "run_terminal_command",
                                                    "toolInput": {"command": "python -V"}})
                self.assertEqual((payload, code), (None, 0))

    def test_grok_pre_emits_deny(self):
        event = {"hookEventName": "PreToolUse", "toolName": "run_terminal_command",
                 "toolInput": {"command": "Get-Content main/java/NoSuch.java"},
                 "sessionId": "g1"}
        payload, code = g.hook(self.root, event, self.ledger)
        self.assertEqual(2, code)
        self.assertEqual("deny", payload["decision"])

    def test_codex_pre_emits_permission_deny(self):
        event = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                 "tool_input": {"command": "Get-Content main/java/NoSuch.java"},
                 "tool_use_id": "tu1", "session_id": "s1"}
        payload, code = g.hook(self.root, event, self.ledger)
        self.assertEqual(2, code)
        self.assertEqual("block", payload["decision"])
        self.assertEqual(
            "deny",
            payload["hookSpecificOutput"]["permissionDecision"])

    def test_devin_pre_emits_block(self):
        event = {"hook_event_name": "PreToolUse", "tool_name": "exec",
                 "tool_input": {"command": "Get-Content main/java/NoSuch.java"},
                 "session_id": "d1", "prompt_id": "p1"}
        payload, code = g.hook(self.root, event, self.ledger)
        self.assertEqual(2, code)
        self.assertEqual("block", payload["decision"])

    def test_codex_pre_allow_emits_no_stdout(self):
        # Codex marks unsupported PreToolUse fields (e.g. decision:"allow") as
        # hook failures; success is exit 0 with empty stdout.
        event = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                 "tool_input": {"command": "Get-Content main/java/Foo.java"},
                 "tool_use_id": "tu0", "session_id": "s0"}
        (self.root / "main" / "java" / "Foo.java").write_text("x\n")
        payload, code = g.hook(self.root, event, self.ledger)
        self.assertEqual(0, code)
        self.assertIsNone(payload)

    def test_codex_post_uses_tool_response(self):
        (self.root / "main" / "java" / "Foo.java").write_text("x\n")
        event = {"hook_event_name": "PostToolUse", "tool_name": "Bash",
                 "tool_input": {"command": "Get-Content main/java/Foo.java"},
                 "tool_response": {"output": "ParserError: Variable reference"},
                 "tool_use_id": "tu2"}
        payload, code = g.hook(self.root, event, self.ledger)
        self.assertEqual(0, code)
        self.assertIsNone(payload)

    def test_devin_post_uses_success_false(self):
        event = {"hook_event_name": "PostToolUse", "tool_name": "exec",
                 "tool_input": {"command": "Get-Content main/java/NoSuch.java"},
                 "tool_response": {"success": False, "output": "",
                                   "error": "Cannot find path"}}
        payload, code = g.hook(self.root, event, self.ledger)
        self.assertEqual(0, code)
        self.assertEqual("fail", payload["result"])

    def test_guard_error_fails_open_not_exit_1(self):
        # A broken guard path (e.g. ledger object without read access) is
        # environmental: exit 0 + per-agent allow, never an exit-1 storm.
        event = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                 "tool_input": {"command": "Get-Content main/java/Foo.java"},
                 "tool_use_id": "tu9"}
        ledger_dir = str(self.root / "no-such-dir" / "ledger.json")
        payload, code = g.hook(self.root, event, ledger_dir)
        self.assertIn(code, (0, 2))
        if code == 0:
            self.assertIsNone(payload)  # codex allow = empty stdout


class CodexPostRecovery(unittest.TestCase):
    def hook(self, command, response, **overrides):
        event = {"hook_event_name": "PostToolUse", "tool_name": "Bash",
                 "tool_input": {"command": command}, "tool_use_id": "recovery-call",
                 "tool_response": response, **overrides}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            return g.hook(root, event, str(root / "ledger.json"))

    @staticmethod
    def receipt(code, output):
        return {"exit_code": code, "output": output}

    def test_known_failures_add_one_static_next_action(self):
        cases = (
            ("rg --bad PRIVATE_CANARY scripts",
             {"exit_code": 2, "stderr": "rg: unrecognized flag --bad-PRIVATE_CANARY"},
             "documented options"),
            ("rg --files scripts", self.receipt(127, "bash: line 1: rg: command not found"),
             "Get-ChildItem"),
            ("rg PRIVATE_CANARY scripts",
             {"exitCode": "1", "error": "rg : The term 'rg' is not recognized as a cmdlet"},
             "Select-String"),
            ("cat scripts/PRIVATE_CANARY.md", {"success": False, "stderr": "bash: cat: command not found"},
             "Get-Content -LiteralPath"),
            ("Get-Content scripts/PRIVATE_CANARY.md",
             {"exit_code": 1, "output": "Get-Content: Cannot find path 'PRIVATE_CANARY'"},
             "Test-Path -LiteralPath"),
            ("Get-Content 'scripts/PRIVATE_CANARY.md",
             self.receipt(1, "\x1b[31;1mParserError: The string is missing the terminator: '.\x1b[0m"),
             "one PowerShell command"),
            ("Get-Content -Bad scripts/PRIVATE_CANARY.md",
             self.receipt(1, "Get-Content: A parameter cannot be found that matches parameter name 'Bad'."),
             "documented options"),
            ("python --bad-PRIVATE_CANARY",
             self.receipt(2, "unknown option --bad-PRIVATE_CANARY\n"
                             "usage: python [option] ... [-c cmd | -m mod | file | -]"),
             "python -h"),
        )
        for command, response, expected in cases:
            with self.subTest(expected=expected):
                payload, code = self.hook(command, response)
                self.assertEqual(0, code)
                self.assertEqual({"hookSpecificOutput"}, payload.keys())
                context = payload["hookSpecificOutput"]
                self.assertEqual({"hookEventName", "additionalContext"}, context.keys())
                self.assertEqual("PostToolUse", context["hookEventName"])
                self.assertIn(expected, context["additionalContext"])
                self.assertLessEqual(len(context["additionalContext"]), 160)
                self.assertNotIn("PRIVATE_CANARY", json.dumps(payload))

    def test_ambiguous_and_success_receipts_offer_no_advice(self):
        command = "rg --bad sample scripts"
        error = "rg: unrecognized flag --bad"
        cases = (
            None, {}, {"output": error}, {"exit_code": 2},
            {"exit_code": 1, "output": ""}, self.receipt(1, ""),
            {"exit_code": 2, "session_id": 123, "output": error},
            {"exit_code": 2, "status": "pending", "output": error},
            {"success": True, "exit_code": 2, "output": error},
            {"exit_code": 0, "success": False, "output": error},
            {"exit_code": 2, "exitCode": 0, "output": error},
            {"exit_code": True, "output": error},
            {"exit_code": 2, "output": "The command ended before completion"},
            {"success": False, "stderr": error, "output": "Process still running with session ID 47"},
            {"exit_code": 2, "output": f"A source line says '{error}'"},
            {"exit_code": 0, "output": f"'{error}'"},
            ("Wall time: 0.02 seconds\nProcess running with session ID 47\n"
             f"Output:\n{error}"),
            ("Chunk ID: test\nWall time: 0.02 seconds\nProcess exited with code 2\n"
             f"Original token count: 10\nOutput:\n{error}"),
        )
        for index, response in enumerate(cases):
            with self.subTest(case=index):
                self.assertEqual((None, 0), self.hook(command, response))

    def test_unified_exec_text_offers_only_conditional_advice(self):
        cmd = "rg --files scripts"
        output = "bash: line 1: rg: command not found"
        payload, code = self.hook(cmd, output)
        self.assertEqual(0, code)
        self.assertEqual({"hookSpecificOutput"}, payload.keys())
        text = payload["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Only if the original tool receipt confirms failure", text)
        self.assertIn("Get-ChildItem", text)
        self.assertIn("same approved local paths", text)
        apparent_receipt = "Wall time: 0.01 seconds\nProcess exited with code 127\nOutput:\n" + output
        for raw in (apparent_receipt, "found line: " + output,
                    output + "\nHTTP 429", "", "Permission denied"):
            self.assertEqual((None, 0), self.hook(cmd, raw))

    def test_protected_commands_and_failures_offer_no_advice(self):
        known = "rg: unrecognized flag --bad"
        for command in ("rg --bad sample .env.shared", "rg --bad sample auth.json",
                        "rg --bad sample .secrets/key.txt", "rg --bad $API_KEY scripts",
                        "rg --bad OPENAI_API_KEY scripts",
                        "rg --bad sample scripts; python scripts/test_example.py",
                        "rg --bad sample scripts > output.txt", "rg --pre=python sample scripts",
                        "rg --hidden sample scripts", "rg --bad sample https://example.org",
                        r"rg --bad sample \\server\share", "echo rg --bad sample scripts"):
            with self.subTest(command=command):
                self.assertEqual((None, 0), self.hook(command, self.receipt(2, known)))
        for diagnostic in ("missing credentials", "HTTP 401 Unauthorized", "HTTP 403", "HTTP 429",
                           "source lease conflict", "Permission denied", "Access to the path is denied",
                           "blocked by policy", "UnauthorizedAccessException", "Perm\x1b[31mission denied",
                           "AssertionError: expected 3", "FAILED tests/test_guard.py",
                           "Traceback (most recent call last):", "[output truncated]"):
            with self.subTest(diagnostic=diagnostic):
                self.assertEqual((None, 0), self.hook("rg --bad sample scripts",
                                                      {"exit_code": 2, "stderr": known,
                                                       "output": diagnostic}))
        self.assertEqual((None, 0), self.hook("python -m unittest tests.test_guard",
                                             self.receipt(1, "AssertionError: expected 3\nParserError: fixture")))
        self.assertEqual((None, 0), self.hook("rg sample scripts",
                                             self.receipt(2, "rg: regex parse error: unclosed group")))

    def test_advice_is_only_for_codex_bash_post_tool_use(self):
        cmd = "rg --bad sample scripts"
        res = {"exit_code": 2, "stderr": "rg: unrecognized flag --bad"}
        self.assertEqual((None, 0), self.hook(cmd, res, hook_event_name="PreToolUse"))
        self.assertEqual((None, 0), self.hook(cmd, res, hook_event_name="PostToolUseFailure"))
        hosts = ({"tool_name": "exec"},
                 {"tool_name": "run_terminal_command", "toolName": "run_terminal_command"})
        for fields in hosts:
            with self.subTest(host=fields["tool_name"]):
                payload, code = self.hook(cmd, res, **fields)
                self.assertEqual(0, code)
                self.assertNotIn("hookSpecificOutput", payload or {})


class AdviseDoesNotPoison(unittest.TestCase):
    def test_advise_does_not_write_ledger(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "main" / "java").mkdir(parents=True)
            (root / "main" / "java" / "Foo.java").write_text("x\n")
            ledger = str(root / "ledger.json")
            findings = [{"pattern": "P12", "evidence": {
                "files": {"main\\java\\Foo.java": 3}}}]
            out = g.advise(root, findings, ledger)
            self.assertFalse(out["recordedToLedger"])
            self.assertFalse(Path(ledger).exists())


class SameFlowRetryRecovery(unittest.TestCase):
    """One flow: miss-read fail once, no double-count, create/search allowed, recover."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "main" / "java").mkdir(parents=True)
        self.ledger = str(self.root / "ledger.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_fail_once_create_search_then_read_recovers(self):
        rel = "main\\java\\Flow.java"
        read = "Get-Content main/java/Flow.java"
        post = {
            "hookEventName": "post_tool_use",
            "hook_event_name": "PostToolUse",
            "toolName": "run_terminal_command",
            "toolInput": {"command": read},
            "toolUseId": "call-1",
            "toolResult": {
                "type": "Bash",
                "exit_code": 1,
                "output_for_prompt": "Get-Content: Cannot find path 'main\\java\\Flow.java'",
            },
        }
        p1, c1 = g.hook(self.root, post, self.ledger)
        self.assertEqual(0, c1)
        self.assertIsNone(p1)
        before = g.load_ledger(Path(self.ledger))
        self.assertEqual([1], [row["fails"] for row in before["entries"].values()])
        # same toolUseId must not increment
        p1b, _ = g.hook(self.root, post, self.ledger)
        self.assertIsNone(p1b)
        self.assertEqual(before, g.load_ledger(Path(self.ledger)))
        create = {"hookEventName": "pre_tool_use", "toolName": "run_terminal_command",
                  "toolInput": {"command": "New-Item -ItemType File main/java/Flow.java"}}
        pc, cc = g.hook(self.root, create, self.ledger)
        self.assertEqual(0, cc)
        self.assertEqual("allow", pc["decision"])
        search = {"hookEventName": "pre_tool_use", "toolName": "run_terminal_command",
                  "toolInput": {"command": "rg -n class main/java/Flow.java"}}
        ps, cs = g.hook(self.root, search, self.ledger)
        self.assertEqual(0, cs)
        self.assertEqual("allow", ps["decision"])
        (self.root / "main" / "java" / "Flow.java").write_text("class Flow {}\n")
        pre = {"hookEventName": "pre_tool_use", "toolName": "run_terminal_command",
               "toolInput": {"command": read}, "toolUseId": "call-2"}
        pr, cr = g.hook(self.root, pre, self.ledger)
        self.assertEqual(0, cr)
        self.assertEqual("allow", pr["decision"])


class TraceEvidence(unittest.TestCase):
    def test_selected_shell_calls_are_labeled_without_argv_or_policy_changes(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for tool, command, expected in (
                ("Bash", "python -c PRIVATE_CANARY", "python"),
                ("exec", r'& "C:\Program Files\node.exe" PRIVATE_CANARY', "node"),
                ("Bash", "pwsh -File PRIVATE_CANARY", "powershell"),
                ("Bash", "echo python PRIVATE_CANARY", None),
                ("Bash", '"python"', None),
            ):
                for event in ("PreToolUse", "PostToolUse"):
                    self.assertEqual(0, g.hook(root, {"hook_event_name": event,
                        "tool_name": tool, "tool_use_id": "fixture",
                        "tool_input": {"command": command}})[1])
                    last = g.trace_path(root).read_text(encoding="utf-8").splitlines()[-1]
                    row = json.loads(last)
                    self.assertEqual(expected, row.get("declaredCommandFamily"))
                    self.assertEqual(("devin" if tool == "exec" else "codex") if expected else None,
                                     row.get("agent"))
                    self.assertNotIn("PRIVATE_CANARY", last)
                    self.assertNotIn("command", row)

    def test_trace_reason_and_hash_allowlist_without_command_or_secret(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            g.write_trace(root, {"phase": "exit", "event": "PreToolUse", "toolUseId": "c1",
                                "decision": "block", "exit": 2, "reasonCode": "path-does-not-exist",
                                "commandHash": "a" * 64, "command": "private command",
                                "error": "private credential"})
            row = json.loads(g.trace_path(root).read_text())
            self.assertEqual("path-does-not-exist", row["reasonCode"])
            self.assertEqual("a" * 64, row["commandHash"])
            self.assertEqual("python", row["stage"])
            self.assertNotIn("command", row)
            self.assertNotIn("error", row)

    def test_trace_rotation_preserves_previous_bytes_and_reports_failure(self):
        from unittest.mock import patch
        from contextlib import redirect_stderr
        import io
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); p=g.trace_path(root); p.parent.mkdir(parents=True)
            old=b'x'*262145; p.write_bytes(old)
            self.assertTrue(g.write_trace(root,{'phase':'exit','event':'PreToolUse'}))
            archived=list(p.parent.glob('hook-trace.rotated-*.jsonl'))
            self.assertEqual(1,len(archived)); self.assertEqual(old,archived[0].read_bytes())
            error=io.StringIO()
            with patch.object(Path,'open',side_effect=OSError('private failure detail')),redirect_stderr(error):
                self.assertFalse(g.write_trace(root,{}))
            self.assertEqual('guard-trace-write-failed\n',error.getvalue())

    def test_trace_pairs_and_stage_dedup_do_not_invent_classification(self):
        enter = {"stage": "python", "phase": "enter", "toolUseId": "c1", "event": "PreToolUse"}
        exit_row = {**enter, "phase": "exit", "exit": 2, "elapsedMs": 5, "reasonCode": "path-does-not-exist"}
        ps = {**exit_row, "stage": "ps1", "elapsedMs": 20}
        result = g.summarize_trace([enter, exit_row, exit_row, ps,
                                   {"stage": "python", "phase": "exit", "elapsedMs": 9}])
        self.assertEqual(1, result["blockedCalls"])
        self.assertEqual(1, result["unknown"])
        self.assertEqual(0, result["false_positive"])
        self.assertEqual(1, result["stages"]["python"]["N"])
        self.assertEqual(5, result["stages"]["python"]["p95Ms"])
        self.assertEqual(1, result["unpairedUnidentifiedRows"])
        self.assertEqual(1, result["stages"]["ps1"]["missingPair"])


class InaccessibleRetryTracking(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "main" / "java").mkdir(parents=True)
        self.ledger = str(self.root / "ledger.json")

    def tearDown(self):
        self.tmp.cleanup()

    def post_failure(self, cmd, call_id, output="HTTP 429 rate_limit"):
        event = {"hook_event_name": "PostToolUse", "tool_name": "exec",
                 "tool_input": {"command": cmd}, "tool_use_id": call_id,
                 "tool_response": {"success": False, "error": output}}
        return g.hook(self.root, event, self.ledger)

    def test_auth_status_classification_avoids_documented_false_positive(self):
        self.assertEqual(g.INACCESSIBLE_CAUSE, g.cause_from_output("HTTP 429"))
        self.assertEqual(g.INACCESSIBLE_CAUSE, g.cause_from_output("remote: HTTP 401 Unauthorized"))
        self.assertEqual(g.INACCESSIBLE_CAUSE, g.cause_from_output(
            "requests.exceptions.HTTPError: 403 Client Error: Forbidden for url"))
        self.assertEqual(g.INACCESSIBLE_CAUSE, g.cause_from_output("API Error: exceeded your rate limit"))
        self.assertEqual("", g.cause_from_output("fixture documentation mentions HTTP 429 handling"))
        self.assertEqual("", g.cause_from_output("AssertionError: expected PASS got FAIL"))
        self.assertEqual("", g.cause_from_output("Permission denied: cannot open local file"))

    def test_nonread_inaccessible_retry_blocks_stable_url_but_search_create_stay_free(self):
        cmd = "python scripts/api_probe.py --url https://api.example.test/v1/items?first=1"
        payload, code = self.post_failure(cmd, "rate-0")
        self.assertEqual(0, code)
        mutated = "python scripts/api_probe.py --url https://api.example.test/v1/items?second=2"
        verdict = g.verdict_for_cmd(self.root, mutated, self.ledger, agent="devin", actor="root")
        self.assertEqual("block", verdict["decision"], verdict)
        self.assertEqual("inaccessible-tool-retry", verdict["reason"], verdict)
        self.assertEqual("allow", g.verdict_for_cmd(self.root, "rg -n Foo main/java", self.ledger)["decision"])
        self.assertEqual("allow", g.verdict_for_cmd(self.root, "New-Item -ItemType File main/java/New.java", self.ledger)["decision"])

    def test_evidence_delta_hash_resets_inaccessible_streak(self):
        cmd = "python scripts/api_probe.py --url https://api.example.test/v1/items"
        target = g.inaccessible_target_for_cmd(self.root, cmd)
        row = g.record(self.root, target, "fail", g.INACCESSIBLE_CAUSE, self.ledger,
                       agent="devin", actor="root", call_id="old-0",
                       evidence_delta_hash="delta-old-1")
        self.assertEqual(1, row["fails"])
        self.assertTrue(row["blocked"])
        verdict = g.verdict_for_cmd(self.root, cmd, self.ledger, agent="devin", actor="root",
                                    evidence_delta_hash="delta-new-2")
        self.assertEqual("allow", verdict["decision"], verdict)
        row = g.record(self.root, target, "fail", g.INACCESSIBLE_CAUSE, self.ledger,
                       agent="devin", actor="root", call_id="new-0",
                       evidence_delta_hash="delta-new-2")
        self.assertEqual(1, row["fails"])
        self.assertTrue(row["blocked"])
        verdict_after = g.verdict_for_cmd(self.root, cmd, self.ledger, agent="devin", actor="root",
                                          evidence_delta_hash="delta-new-2")
        self.assertEqual("block", verdict_after["decision"], verdict_after)
        redirect_cmd = cmd + " > var/api_out.txt"
        verdict_redirect = g.verdict_for_cmd(self.root, redirect_cmd, self.ledger, agent="devin", actor="root",
                                             evidence_delta_hash="delta-new-2")
        self.assertEqual("block", verdict_redirect["decision"], verdict_redirect)
        self.assertEqual("inaccessible-tool-retry", verdict_redirect["reason"], verdict_redirect)

    def test_first_valid_delta_hash_can_reset_legacy_unhashed_streak_once(self):
        cmd = "python scripts/api_probe.py --url https://api.example.test/v1/legacy"
        target = g.inaccessible_target_for_cmd(self.root, cmd)
        for index in range(3):
            g.record(self.root, target, "fail", g.INACCESSIBLE_CAUSE, self.ledger,
                     agent="devin", actor="root", call_id="legacy-%d" % index)
        self.assertEqual("block", g.verdict_for_cmd(self.root, cmd, self.ledger,
                                                    agent="devin", actor="root")["decision"])
        verdict = g.verdict_for_cmd(self.root, cmd, self.ledger, agent="devin", actor="root",
                                    evidence_delta_hash="legacy-new-delta")
        self.assertEqual("allow", verdict["decision"], verdict)
        second = g.verdict_for_cmd(self.root, cmd, self.ledger, agent="devin", actor="root",
                                   evidence_delta_hash="legacy-new-delta")
        self.assertEqual("allow", second["decision"], second)

    def test_successful_plain_rg_stdout_with_429_text_does_not_record_inaccessible(self):
        cmd = "rg -n -- 'status: 429' scripts/agent_work_guard.py"
        ev = {
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": cmd},
            "tool_use_id": "rg-429-ok",
            "tool_response": {"exit_code": 0, "success": True, "output": "123: status: 429 example\n"},
        }
        payload, code = g.hook(self.root, ev, self.ledger)
        self.assertEqual(0, code)
        if payload is not None:
            self.assertEqual("allow", payload["decision"])
        verdict = g.verdict_for_cmd(self.root, cmd, self.ledger, agent="codex", actor="root")
        self.assertEqual("allow", verdict["decision"], verdict)


class FailureCatalogContract(unittest.TestCase):
    def test_tiered_modes_and_exemptions_exist(self):
        import yaml
        root = Path(__file__).resolve().parents[1]
        doc = yaml.safe_load((root / "configs" / "agent-failure-mode-catalog.yaml").read_text(encoding="utf-8"))
        stages = ["mild_review", "strategy_change", "reassign", "relax_verified_fix"]
        self.assertEqual(stages, doc["penaltyModel"]["penaltyStages"])
        self.assertIn("search", doc["penaltyModel"]["exemptions"]["freeExploration"])
        modes = {m["id"]: m for m in doc["modes"]}
        for mode_id in ("redundant_verified_recheck", "inaccessible_tool_retry", "unvalidated_edit_churn"):
            self.assertIn(mode_id, modes)
            self.assertEqual(stages, modes[mode_id]["penaltyStages"])
            self.assertIn("exemptions", modes[mode_id]["penalty"])


class Status(unittest.TestCase):
    def test_status_shape(self):
        row = g.hook_status(Path("."))
        self.assertEqual("awx.agent-work-guard.v2", row["schemaVersion"])
        self.assertEqual("Bash", row["officialShellToolName"]["codex"])
        self.assertEqual("exec", row["officialShellToolName"]["devin"])
        self.assertIn("grok", row["hooks"])


if __name__ == "__main__":
    unittest.main()
