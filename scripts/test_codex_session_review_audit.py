#!/usr/bin/env python3
"""codex_session_review_audit.py 단위 테스트 (stdlib only, synthetic records).

도구 호출 분포(exec JS 브리지 / function_call / McpToolCall), grok CLI와
grokbot-tools 경로 구분, 리뷰 MCP 등록·호출·미사용 원인 분류의 회귀를 고정한다.
실제 세션 파일이나 비밀 파일은 읽지 않는다."""
import collections
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_session_review_audit as audit


def _fresh_out():
    return {"counters": collections.Counter(), "errors": [], "bytes_scanned": 0,
            "totals": {"exec_calls": 0, "command_executions": 0, "command_failed": 0,
                       "file_changes": 0, "subagent_events": 0,
                       "tool_call_errors": 0, "review_calls": 0,
                       "grok_cli_invocations": 0, "auto_route_sessions": 0,
                       "function_calls": collections.Counter(),
                       "nested_tools": collections.Counter(),
                       "mcp_calls": collections.Counter(),
                       "mcp_failures": collections.Counter(),
                       "review_tools": collections.Counter(),
                       "grok_categories": collections.Counter(),
                       "failure_classes": collections.Counter(),
                       "reasons": collections.Counter()}}


def _rec(rtype, payload):
    return {"type": rtype, "payload": payload}


def _exec_item(cmd, status="completed", stdout="", stderr=""):
    return _rec("event_msg", {"type": "item_completed",
                              "item": {"type": "CommandExecution",
                                       "command": ["pwsh.exe", "-Command", cmd],
                                       "status": status, "exit_code": 0 if status == "completed" else 1,
                                       "stdout": stdout, "stderr": stderr}})


def _custom_call(name, inp, status="completed"):
    return _rec("response_item", {"type": "custom_tool_call", "name": name,
                                  "input": inp, "status": status})


def _function_call(name):
    return _rec("response_item", {"type": "function_call", "name": name})


def _mcp_item(server, tool, status="completed"):
    return _rec("event_msg", {"type": "item_completed",
                              "item": {"type": "McpToolCall", "server": server,
                                       "tool": tool, "status": status}})


def _additional_tools(*names):
    return _rec("additional_tools",
                {"tools": [{"type": "namespace", "name": "functions",
                            "tools": [{"type": "custom", "name": n} for n in names]}]})


def _write_session(root, name, records):
    path = Path(root) / "2026" / "11" / "17"
    path.mkdir(parents=True, exist_ok=True)
    f = path / name
    f.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records),
                 encoding="utf-8")
    return f


class GrokClassifyTest(unittest.TestCase):
    def test_grokbot_path_is_not_cli(self):
        cats = audit.classify_grok_text(
            "Get-Content 'C:/Users/nninn/grokbot-tools/auto-route/README.md'")
        self.assertIn("grokbot_tools_path", cats)
        self.assertNotIn("grok_cli_invocation", cats)

    def test_grok_cli_invocation(self):
        cats = audit.classify_grok_text("grok -p 'summarize this diff' --json")
        self.assertIn("grok_cli_invocation", cats)

    def test_grok_cmd_exe_invocation(self):
        for cmd in ("grok.exe run --file x.txt", "grok-cli chat hi",
                    "& 'C:\\tools\\grok.cmd' prompt"):
            self.assertIn("grok_cli_invocation", audit.classify_grok_text(cmd), cmd)

    def test_channel_docs_category(self):
        cats = audit.classify_grok_text("Add-Content GROK_DOT_CHANNEL.md 'line'")
        self.assertIn("grok_channel_docs", cats)
        self.assertNotIn("grok_cli_invocation", cats)

    def test_tooling_subcategory(self):
        cats = audit.classify_grok_text(
            "powershell -File C:/Users/nninn/grokbot-tools/devin-dispatch/devin_dispatch.ps1")
        self.assertIn("grokbot_tooling:devin_dispatch.ps1", cats)

    def test_review_bridge_in_cmd(self):
        cats = audit.classify_grok_text(
            "curl -X POST localhost:9999 -d '{\"tool\":\"grok_review_change\"}'")
        self.assertIn("review_bridge_in_cmd", cats)

    def test_grok_search_pattern_not_cli(self):
        cats = audit.classify_grok_text(
            "rg -n -i 'grok cli.*mcp|grokcli' C:\\Users\\nninn\\MEMORY.md")
        self.assertNotIn("grok_cli_invocation", cats)

    def test_bare_grok_with_subcommand(self):
        for cmd in ("grok mcp list --json", "grok chat --model grok-4",
                    "pwsh.exe -Command grok plugin list"):
            self.assertIn("grok_cli_invocation", audit.classify_grok_text(cmd), cmd)

    def test_no_grok(self):
        self.assertEqual(audit.classify_grok_text("rg -n foo main\\java"), set())


class NestedToolTest(unittest.TestCase):
    def test_nested_names_and_cmds(self):
        js = ('const r = await tools.exec_command({cmd:"rg -n x a.txt"});'
              'await tools.mcp__codex_apps__awx_control_tower__grok_review_change({});'
              'await tools.wait({ms:100});')
        names = audit.nested_tool_names(js)
        self.assertIn("exec_command", names)
        self.assertIn("mcp__codex_apps__awx_control_tower__grok_review_change", names)
        self.assertIn("wait", names)
        self.assertEqual(audit.nested_cmd_strings(js), ["rg -n x a.txt"])

    def test_nested_cmd_unescape(self):
        js = 'tools.exec_command({cmd:"python scripts\\\\a.py -t \\"x\\""})'
        self.assertEqual(audit.nested_cmd_strings(js),
                         ['python scripts\\a.py -t "x"'])


class ScanFileTest(unittest.TestCase):
    def test_counts_and_reason_registered_unused(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = _write_session(tmp, "rollout-2026-11-17T10-00-00-x.jsonl", [
                _additional_tools("exec", "wait",
                                  "mcp__codex_apps__awx_control_tower__grok_review_change"),
                _custom_call("exec", 'tools.exec_command({cmd:"dir"})'),
                _function_call("wait"),
                _exec_item("rg -n x ."),
            ])
            out = _fresh_out()
            sess = audit.scan_file(f, out)
            self.assertEqual(sess["exec_calls"], 1)
            self.assertEqual(sess["function_calls"]["wait"], 1)
            self.assertEqual(sess["command_executions"], 1)
            self.assertTrue(sess["review_registered"])
            self.assertEqual(sess["review_calls"], 0)
            self.assertEqual(sess["reason"], "deferred-never-loaded")

    def test_review_called_via_nested_mcp(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = _write_session(tmp, "rollout-2026-11-17T10-00-00-y.jsonl", [
                _additional_tools("exec"),
                _custom_call("exec",
                             'tools.mcp__codex_apps__awx_control_tower__codex_review_change({mode:"review"})'),
            ])
            out = _fresh_out()
            sess = audit.scan_file(f, out)
            self.assertEqual(sess["review_calls"], 1)
            self.assertEqual(sess["reason"], "review-reference-only")
            self.assertEqual(out["totals"]["review_calls"], 1)

    def test_review_called_via_mcp_item(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = _write_session(tmp, "rollout-2026-11-17T10-00-00-z.jsonl", [
                _mcp_item("awx-control-tower", "grok_review_change"),
            ])
            out = _fresh_out()
            sess = audit.scan_file(f, out)
            self.assertEqual(sess["review_calls"], 1)
            self.assertEqual(sess["review_completion_events"], 1)
            self.assertEqual(sess["reason"], "review-called")
            self.assertIn("awx-control-tower.grok_review_change",
                          sess["review_tools"])

    def test_not_listed_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = _write_session(tmp, "rollout-2026-11-17T10-00-00-w.jsonl", [
                _custom_call("exec", 'tools.exec_command({cmd:"dir"})')])
            out = _fresh_out()
            sess = audit.scan_file(f, out)
            self.assertFalse(sess["review_registered"])
            self.assertEqual(sess["reason"], "review-tool-not-listed")

    def test_bounded_tail_does_not_infer_absence_from_an_incomplete_log(self):
        with tempfile.TemporaryDirectory() as temp:
            path = _write_session(temp, "bounded.jsonl", [
                _mcp_item("awx", "codex_review_change"),
                _rec("response_item", {"type": "message", "content": "x" * 2048}),
                _exec_item("Get-Date"),
            ])
            sess = audit.scan_file(path, _fresh_out(), tail_bytes=1)
            self.assertEqual(sess["reason"], "review-not-observed-incomplete-log")
            self.assertEqual(sess["command_executions"], 1)
            self.assertEqual(sess["record_coverage"], "partial")
            self.assertEqual(sess["review_completion_events"], 0)

    def test_js_tool_reference_does_not_establish_execution(self):
        with tempfile.TemporaryDirectory() as temp:
            path = _write_session(temp, "references.jsonl", [
                _custom_call("exec", "if (false) await tools.mcp__awx__review_change({});"),
            ])
            sess = audit.scan_file(path, _fresh_out())
            self.assertEqual(sess["review_calls"], 1)
            self.assertEqual(sess["review_completion_events"], 0)
            self.assertEqual(sess["reason"], "review-reference-only")

    def test_guidance_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = _write_session(tmp, "rollout-2026-11-17T10-00-00-v.jsonl", [
                _additional_tools("exec", "mcp__awx__grok_review_change"),
                _rec("response_item", {"type": "message", "role": "user",
                                       "content": [{"text": "패치 전 grok_review_change 호출"}]}),
                _custom_call("exec", 'tools.exec_command({cmd:"dir"})')])
            out = _fresh_out()
            sess = audit.scan_file(f, out)
            self.assertTrue(sess["review_guidance"])
            self.assertEqual(sess["reason"],
                             "deferred-never-loaded-despite-guidance")

    def test_world_state_loaded_unused(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = _write_session(tmp, "rollout-2026-11-17T10-00-00-s.jsonl", [
                _rec("world_state", {"tools": {"mcp__awx_control_tower": {},
                                             "mcp__codex_app": "Manage"}}),
                _custom_call("exec", 'tools.exec_command({cmd:"dir"})')])
            out = _fresh_out()
            sess = audit.scan_file(f, out)
            self.assertIn("mcp__awx_control_tower", sess["loaded_namespaces"])
            self.assertEqual(sess["reason"], "loaded-unused-no-guidance")

    def test_deferred_listing_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = _write_session(tmp, "rollout-2026-11-17T10-00-00-r.jsonl", [
                _rec("response_item",
                     {"type": "message", "role": "developer",
                      "content": [{"type": "input_text",
                                   "text": "<tools>\nDeferred tool namespaces:\n"
                                           "- mcp__awx_control_tower\n"
                                           "- mcp__awx_shared\n</tools>"}]}),
                _custom_call("exec", 'tools.exec_command({cmd:"dir"})')])
            out = _fresh_out()
            sess = audit.scan_file(f, out)
            self.assertIn("mcp__awx_control_tower", sess["deferred_namespaces"])
            self.assertIn("mcp__awx_control_tower", sess["review_namespaces"])
            self.assertEqual(sess["reason"], "deferred-never-loaded")

    def test_namespace_removed_still_ever_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = _write_session(tmp, "rollout-2026-11-17T10-00-00-q.jsonl", [
                _rec("world_state", {"tools": {"mcp__awx_control_tower": {}}}),
                _rec("world_state", {"tools": {"mcp__awx_control_tower": None}}),
                _custom_call("exec", 'tools.exec_command({cmd:"dir"})')])
            out = _fresh_out()
            sess = audit.scan_file(f, out)
            self.assertIn("mcp__awx_control_tower", sess["loaded_namespaces"])
            self.assertEqual(sess["reason"], "loaded-unused-no-guidance")

    def test_command_failure_class(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = _write_session(tmp, "rollout-2026-11-17T10-00-00-u.jsonl", [
                _exec_item("missing.py", status="failed",
                           stderr="cannot find path")])
            out = _fresh_out()
            sess = audit.scan_file(f, out)
            self.assertEqual(sess["command_failed"], 1)
            self.assertEqual(out["totals"]["failure_classes"]["io-missing"], 1)

    def test_grok_cli_vs_path_in_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = _write_session(tmp, "rollout-2026-11-17T10-00-00-t.jsonl", [
                _exec_item("Get-Content C:/Users/nninn/grokbot-tools/chan.py"),
                _exec_item("grok -p hi"),
            ])
            out = _fresh_out()
            sess = audit.scan_file(f, out)
            self.assertEqual(sess["grok_cli"], 1)
            self.assertIn("grokbot_tools_path", sess["grok_categories"])
            self.assertEqual(out["totals"]["grok_cli_invocations"], 1)


class MainReportTest(unittest.TestCase):
    def test_report_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write_session(tmp, "rollout-2026-11-17T10-00-00-a.jsonl", [
                _additional_tools("exec"), _function_call("wait"),
                _exec_item("dir")])
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = audit.main(["--sessions-dir", tmp, "--days", "7"])
            self.assertEqual(rc, 0)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["schemaVersion"], "awx.codex-review-audit.v2")
            self.assertEqual(report["window"]["filesRead"], 1)
            self.assertEqual(report["toolMix"]["commandExecutions"], 1)
            self.assertIn("reviewBridge", report)
            self.assertIn("grok", report)
            self.assertEqual(len(report["sessions"]), 1)

    def test_cli_reports_references_and_completion_events_in_different_counts(self):
        with tempfile.TemporaryDirectory() as temp:
            stamp = date.today().isoformat()
            _write_session(temp, f"rollout-{stamp}T10-00-00-reference.jsonl", [
                _custom_call("exec", 'const example = "tools.mcp__grok__review_change({})";'),
            ])
            _write_session(temp, f"rollout-{stamp}T10-00-00-completed.jsonl", [
                _mcp_item("awx", "codex_review_change"),
            ])
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(audit.main(["--sessions-dir", temp]), 0)
            report = json.loads(output.getvalue())
            bridge = report["reviewBridge"]
            self.assertEqual((1, 1), (bridge["calls"], bridge["sessionsWithCall"]))
            self.assertEqual((1, 1), (bridge["references"], bridge["sessionsWithReference"]))
            self.assertEqual({"awx.codex_review_change": 1}, bridge["byTool"])

    def test_max_files_newest_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(3):
                _write_session(tmp, "rollout-2026-11-17T10-0%d-00-b.jsonl" % i,
                               [_exec_item("echo %d" % i)])
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = audit.main(["--sessions-dir", tmp, "--days", "7",
                                 "--max-files", "2"])
            self.assertEqual(rc, 0)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["window"]["eligibleFiles"], 3)
            self.assertEqual(report["window"]["selectedFiles"], 2)
            self.assertEqual(report["window"]["filesRead"], 2)

    def test_missing_dir(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = audit.main(["--sessions-dir", "Z:/no/such/dir-awx-9999"])
        self.assertEqual(rc, 2)

    def test_parse_since(self):
        self.assertEqual(audit.parse_since("2026-11-15"), date(2026, 11, 15))
        self.assertEqual(audit.parse_since("2"), date.today() - timedelta(days=1))
        self.assertIsNone(audit.parse_since("nope"))
        self.assertIsNone(audit.parse_since(None))


if __name__ == "__main__":
    unittest.main()
