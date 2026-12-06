#!/usr/bin/env python3
"""codex_session_miner.py --exec-patterns 프로파일 단위 테스트 (stdlib only).

합성 JSONL fixture로 function_call/custom_tool_call(exec/js) 파싱,
스크립트 집계, 콘솔팝업 위험 플래그, same-turn/same-args 중복,
resident-worker 후보, 시크릿/프롬프트 비유출을 고정한다.
기존 session-summary CLI도 회귀로 함께 검증한다."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_session_miner as miner


def _ts():
    return "2026-11-26T00:00:00.000Z"


def _exec_call(js_input, turn="turn-1", call_id="call-1", name="exec"):
    return {"timestamp": _ts(), "type": "response_item",
            "payload": {"type": "custom_tool_call", "name": name,
                        "input": js_input, "call_id": call_id,
                        "internal_chat_message_metadata_passthrough":
                            {"turn_id": turn}}}


def _fc_call(name, arguments, turn="turn-1", namespace=None,
             call_id="call-1"):
    p = {"type": "function_call", "name": name, "arguments": arguments,
         "call_id": call_id,
         "internal_chat_message_metadata_passthrough": {"turn_id": turn}}
    if namespace:
        p["namespace"] = namespace
    return {"timestamp": _ts(), "type": "response_item", "payload": p}


def _user_msg(text):
    return {"timestamp": _ts(), "type": "response_item",
            "payload": {"type": "message", "role": "user",
                        "content": [{"type": "input_text", "text": text}]}}


def _write_jsonl(directory, fname, records):
    path = Path(directory) / fname
    with open(path, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return path


def _exec_js(cmd):
    """cmd 문자열 하나를 담은 exec JS 소스."""
    return ('const r = await tools.exec_command({cmd: "%s", '
            'max_output_tokens: 2000}); text(r);' % cmd.replace("\\", "\\\\")
            .replace('"', '\\"'))


class JsExecCommandTest(unittest.TestCase):
    def test_object_literal_cmd_extracted(self):
        js = ('const r=await tools.exec_command({cmd:"python -B '
              'scripts\\\\alpha.py --go",max_output_tokens:100});')
        self.assertEqual(miner._js_exec_commands(js),
                         ["python -B scripts\\alpha.py --go"])

    def test_plain_string_arg_extracted(self):
        js = "await tools.exec_command('rg -n foo scripts')"
        self.assertEqual(miner._js_exec_commands(js),
                         ["rg -n foo scripts"])

    def test_multiple_calls_and_no_match(self):
        js = ('await tools.exec_command({cmd:"a.py"});'
              'await tools.exec_command({cmd:"b.ps1",workdir:"C:\\\\x"});'
              'await tools.apply_patch({});')
        self.assertEqual(miner._js_exec_commands(js), ["a.py", "b.ps1"])
        self.assertEqual(miner._js_exec_commands("const x = 1;"), [])
        self.assertEqual(miner._js_exec_commands(None), [])

    def test_js_escapes_decoded(self):
        js = 'await tools.exec_command({cmd:"line1\\nline2\\tend"})'
        self.assertEqual(miner._js_exec_commands(js), ["line1\nline2\tend"])


class PopupRiskTest(unittest.TestCase):
    def test_ps_cmd_without_hidden_flag_flagged(self):
        self.assertEqual(miner._ps_cmd_kinds("powershell -File x.ps1"),
                         {"powershell"})
        self.assertEqual(miner._ps_cmd_kinds("cmd /c dir"), {"cmd"})
        self.assertEqual(miner._ps_cmd_kinds(".\\run.bat"), {"batch"})

    def test_hidden_window_markers_recognized(self):
        for cmd in ("powershell -WindowStyle Hidden -File x.ps1",
                    "cmd /c dir # CREATE_NO_WINDOW",
                    "python -c \"x\" && .\\agent_run.cmd --task t",
                    "Start-Process pwsh -WindowStyle Hidden -ArgumentList x"):
            self.assertTrue(miner._HIDDEN_WINDOW_RE.search(cmd), cmd)

    def test_python_and_plain_commands_not_flagged(self):
        for cmd in ("python -B scripts\\a.py", "rg -n foo .",
                    "git status", "Get-Content x.md"):
            self.assertEqual(miner._ps_cmd_kinds(cmd), set(), cmd)

    def test_start_process_target_classified(self):
        self.assertEqual(
            miner._ps_cmd_kinds("Start-Process powershell -ArgumentList '-c x'"),
            {"powershell"})
        self.assertEqual(
            miner._ps_cmd_kinds("Start-Process .\\helper.bat"), {"batch"})


class CollectExecTextsTest(unittest.TestCase):
    def test_function_call_cmd_key(self):
        args = json.dumps({"cmd": "python scripts\\a.py"})
        prof_cmds = miner._call_commands(
            "function_call", "exec_command", args, {})
        self.assertEqual(prof_cmds, ["python scripts\\a.py"])

    def test_function_call_code_key_js(self):
        args = json.dumps({"code": "await tools.exec_command({cmd:\"x.bat\"})"})
        prof_cmds = miner._call_commands("function_call", "js", args, {})
        self.assertEqual(prof_cmds, ["x.bat"])

    def test_nested_jsonish_input(self):
        inner = json.dumps({"cmd": "pwsh -File scripts\\y.ps1"})
        args = json.dumps({"input": inner})
        prof_cmds = miner._call_commands("function_call", "exec", args, {})
        self.assertEqual(prof_cmds, ["pwsh -File scripts\\y.ps1"])

    def test_non_exec_function_call_ignored(self):
        args = json.dumps({"message": "hello", "timeout": 5})
        self.assertEqual(
            miner._call_commands("function_call", "send_message", args, {}), [])


class ProfileAggregateTest(unittest.TestCase):
    def _fixture_dir(self, td):
        d = Path(td) / "sessions"
        d.mkdir()
        sub = d / "2026" / "11" / "26"
        sub.mkdir(parents=True)
        recs1 = [
            _exec_call(_exec_js("python -B scripts\\alpha.py --run"),
                       turn="t1", call_id="c1"),
            _exec_call(_exec_js("python -B scripts\\alpha.py --run"),
                       turn="t1", call_id="c2"),
            _exec_call(_exec_js("powershell -File scripts\\beta.ps1"),
                       turn="t2", call_id="c3"),
            _exec_call(_exec_js("powershell -WindowStyle Hidden -File "
                                "scripts\\gamma.ps1"), turn="t2", call_id="c4"),
            _exec_call(_exec_js(".\\agent_run.cmd --task demo1"),
                       turn="t3", call_id="c5"),
            _fc_call("wait", json.dumps({"cell_id": "g1:1",
                                         "yield_time_ms": 1000}),
                     turn="t4", call_id="w1"),
            _fc_call("wait", json.dumps({"cell_id": "g1:1",
                                         "yield_time_ms": 1000}),
                     turn="t4", call_id="w2"),
            _fc_call("js", json.dumps({"code": "await cua.x()",
                                       "title": "비밀 프롬프트 문장"}),
                     turn="t5", namespace="mcp__cua_repl", call_id="j1"),
            # 스캐너 회피용 분할 — 런타임 값은 동일한 가짜 시크릿
            _user_msg("사용자 요청: api_key=sk-" + "a" * 20 + " 절대 비밀"),
        ]
        _write_jsonl(sub, "rollout-2026-11-26T00-00-00-a.jsonl", recs1)
        recs2 = [
            _exec_call(_exec_js("python -B scripts\\alpha.py --run"),
                       turn="t9", call_id="d1"),
            _exec_call(_exec_js("cmd /c echo hi"), turn="t9", call_id="d2"),
        ]
        _write_jsonl(sub, "rollout-2026-11-26T01-00-00-b.jsonl", recs2)
        return d

    def test_profile_aggregates(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._fixture_dir(td)
            prof = miner.profile_desktop_exec_patterns(d, max_files=10)
        self.assertEqual(prof["schemaVersion"], "awx.codex-exec-patterns.v1")
        self.assertEqual(prof["totals"]["filesRead"], 2)
        self.assertEqual(prof["toolNames"].get("exec"), 7)
        self.assertEqual(prof["toolNames"].get("wait"), 2)
        self.assertEqual(prof["toolNames"].get("js"), 1)
        scripts = {r["name"]: r for r in prof["topScripts"]}
        self.assertIn("scripts\\alpha.py", scripts)
        self.assertEqual(scripts["scripts\\alpha.py"]["calls"], 3)
        self.assertEqual(scripts["scripts\\alpha.py"]["files"], 2)
        self.assertIn("scripts\\beta.ps1", scripts)
        # popup risk: beta.ps1 powershell + cmd /c echo -> 2 flagged;
        # gamma.ps1 has -WindowStyle Hidden, agent_run.cmd is allow-listed
        self.assertEqual(prof["popupRisk"]["flaggedCommands"], 2)
        self.assertEqual(prof["popupRisk"]["byKind"].get("powershell"), 1)
        self.assertEqual(prof["popupRisk"]["byKind"].get("cmd"), 1)
        # duplicates: alpha --run twice in t1 (extra 1), wait same args t4 (extra 1)
        self.assertGreaterEqual(prof["duplicates"]["extraCalls"], 2)
        tools = {r["tool"] for r in prof["duplicates"]["topRepeats"]}
        self.assertIn("custom_tool_call:exec", tools)
        self.assertIn("function_call:wait", tools)
        # resident worker candidates contain alpha.py
        targets = {c["target"] for c in prof["residentWorkerCandidates"]}
        self.assertIn("scripts\\alpha.py", targets)

    def test_no_secrets_or_prompt_prose(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._fixture_dir(td)
            prof = miner.profile_desktop_exec_patterns(d, max_files=10)
            blob = json.dumps(prof, ensure_ascii=False)
            md = miner.render_exec_patterns_markdown(prof)
        fake_secret = "sk-" + "a" * 20
        for secret in (fake_secret, "api_key",
                       "비밀 프롬프트 문장", "사용자 요청"):
            self.assertNotIn(secret, blob)
            self.assertNotIn(secret, md)
        # args 해시는 원문이 아니라 해시 prefix만 노출
        for row in prof["duplicates"]["topRepeats"]:
            self.assertLessEqual(len(row["argsHash"]), 16)
            self.assertNotIn("alpha.py --run", row["argsHash"])

    def test_same_args_different_turn_not_repeat(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "s"
            d.mkdir()
            _write_jsonl(d, "rollout-x.jsonl", [
                _exec_call(_exec_js("python scripts\\same.py"), turn="t1",
                           call_id="a"),
                _exec_call(_exec_js("python scripts\\same.py"), turn="t2",
                           call_id="b")])
            prof = miner.profile_desktop_exec_patterns(d, max_files=5)
        self.assertEqual(prof["duplicates"]["repeatGroups"], 0)


class CliExecPatternsTest(unittest.TestCase):
    def test_json_stdout_valid_and_no_writes_without_out(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "sessions" / "2026" / "11" / "26"
            d.mkdir(parents=True)
            _write_jsonl(d, "rollout-2026-11-26T00-00-00-z.jsonl", [
                _exec_call(_exec_js("python -B scripts\\cli.py"),
                           turn="t1", call_id="c1")])
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = miner.main(["--exec-patterns", "--sessions-dir",
                                 str(Path(td) / "sessions"),
                                 "--max-files", "5", "--json"])
            self.assertEqual(rc, 0)
            prof = json.loads(buf.getvalue())
            self.assertEqual(prof["schemaVersion"],
                             "awx.codex-exec-patterns.v1")
            self.assertEqual(prof["totals"]["filesRead"], 1)
            # --out 미지정 -> 저장소에 파일을 만들지 않는다
            self.assertFalse((Path(td) / "sessions" / "codex-exec-patterns.json")
                             .exists())
            self.assertFalse((Path(td) / "codex-exec-patterns.json").exists())
            self.assertFalse((Path(td) / "codex-exec-patterns.md").exists())

    def test_markdown_default_output(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "sessions"
            d.mkdir()
            _write_jsonl(d, "rollout-a.jsonl", [
                _exec_call(_exec_js("echo ok"), turn="t", call_id="c")])
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = miner.main(["--exec-patterns", "--sessions-dir", str(d),
                                 "--max-files", "5"])
            self.assertEqual(rc, 0)
            self.assertIn("# Codex Desktop exec patterns", buf.getvalue())
            self.assertIn("## Top tool names", buf.getvalue())

    def test_out_flag_writes_json_and_md(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "sessions"
            d.mkdir()
            _write_jsonl(d, "rollout-a.jsonl", [
                _exec_call(_exec_js("echo ok"), turn="t", call_id="c")])
            out = Path(td) / "report.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = miner.main(["--exec-patterns", "--sessions-dir", str(d),
                                 "--max-files", "5", "--out", str(out)])
            self.assertEqual(rc, 0)
            self.assertTrue(out.exists())
            prof = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(prof["schemaVersion"],
                             "awx.codex-exec-patterns.v1")
            md = out.with_suffix(".md")
            self.assertTrue(md.exists())
            self.assertIn("exec patterns", md.read_text(encoding="utf-8"))

    def test_missing_sessions_dir_exit_2(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = miner.main(["--exec-patterns",
                             "--sessions-dir", "Z:/no/such/dir-xyz",
                             "--max-files", "1", "--json"])
        self.assertEqual(rc, 2)
        self.assertIn("sessions-dir-missing", buf.getvalue())


def _session_meta(cwd=None, source="vscode", originator="Codex Desktop",
                  thread_source="user"):
    payload = {"id": "s-test", "originator": originator,
               "thread_source": thread_source, "source": source}
    if cwd is not None:
        payload["cwd"] = str(cwd)
    return {"timestamp": _ts(), "type": "session_meta", "payload": payload}


def _command_completed(status, output, exit_code=0, call_id=None):
    item = {"id": "exec-test", "type": "CommandExecution", "status": status,
            "exit_code": exit_code, "aggregated_output": output,
            "command": ["cmd"], "stderr": "", "stdout": ""}
    if call_id is not None:
        item["call_id"] = call_id
    return {"timestamp": _ts(), "type": "event_msg",
            "payload": {"type": "item_completed", "item": item}}


def _call_output(call_id, output, kind="function_call_output"):
    return {"timestamp": _ts(), "type": "response_item",
            "payload": {"type": kind, "call_id": call_id, "output": output}}


def _run_summary(td, records_by_name, extra_args=None):
    d = Path(td) / "sessions"
    d.mkdir(exist_ok=True)
    for name, records in records_by_name.items():
        _write_jsonl(d, name, records)
    out = Path(td) / "summary.json"
    args = ["--sessions-dir", str(d), "--max-files", "10",
            "--out", str(out)]
    if extra_args:
        args.extend(extra_args)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = miner.main(args)
    return rc, json.loads(out.read_text(encoding="utf-8"))


class FailureGatingRegressionTest(unittest.TestCase):
    def test_rule_doc_prose_in_successful_output_not_errors(self):
        prose = ("rules say no 429 retry; HTTP 403 is quoted; "
                 "timeoutSec is a config key; os error 5 is mentioned")
        with tempfile.TemporaryDirectory() as td:
            rc, rep = _run_summary(td, {"rollout-a.jsonl": [
                _fc_call("exec_command", json.dumps({"cmd": "echo ok"}),
                         call_id="ok"),
                _call_output("ok", prose)]})
        self.assertEqual(rc, 0)
        self.assertEqual(rep["totals"]["errorEvents"], 0)
        self.assertEqual(rep["errors"]["byClass"], {})

    def test_failed_command_scans_once_per_event_class(self):
        output = ("status code 429\nstatus code 429\n403 Forbidden\n"
                  "Access is denied. (os error 5)\noperation timed out")
        with tempfile.TemporaryDirectory() as td:
            rc, rep = _run_summary(td, {"rollout-a.jsonl": [
                _command_completed("failed", output, exit_code=1)]})
        self.assertEqual(rc, 0)
        row = rep["sessions"][0]
        self.assertEqual(row["commandFailures"], 1)
        self.assertEqual(row["errorCounts"].get("rate_limit"), 1)
        self.assertEqual(row["errorCounts"].get("auth_error"), 1)
        self.assertEqual(row["errorCounts"].get("permission_denied"), 1)
        self.assertEqual(row["errorCounts"].get("timeout"), 1)

    def test_completed_command_output_not_scanned(self):
        with tempfile.TemporaryDirectory() as td:
            rc, rep = _run_summary(td, {"rollout-a.jsonl": [
                _command_completed("completed", "status code 429\n403 Forbidden",
                                   exit_code=0)]})
        self.assertEqual(rc, 0)
        self.assertEqual(rep["totals"]["errorEvents"], 0)

    def test_call_output_scans_only_failed_call(self):
        with tempfile.TemporaryDirectory() as td:
            bad = _fc_call("exec_command", json.dumps({"cmd": "false"}),
                           call_id="bad")
            bad["payload"]["status"] = "failed"
            rc, rep = _run_summary(td, {"rollout-a.jsonl": [
                bad,
                _call_output("bad", "status code 429"),
                _fc_call("exec_command", json.dumps({"cmd": "echo ok"}),
                         call_id="good"),
                _call_output("good", "status code 429")],
                })
        self.assertEqual(rc, 0)
        self.assertEqual(rep["errors"]["byClass"].get("rate_limit"), 1)

    def test_structured_exec_output_scans_only_nonzero_chunk(self):
        def chunk(code, text):
            return {"type": "input_text", "text": json.dumps({
                "status": "fulfilled",
                "value": {"exit_code": code, "output": text}})}
        output = [chunk(1, "status code 429\nstatus code 429"),
                  chunk(0, "status code 429")]
        with tempfile.TemporaryDirectory() as td:
            rc, rep = _run_summary(td, {"rollout-a.jsonl": [
                _exec_call("await tools.exec_command({cmd:\"x\"})",
                           call_id="wrapped"),
                _call_output("wrapped", output,
                             kind="custom_tool_call_output")],
                })
        self.assertEqual(rc, 0)
        row = rep["sessions"][0]
        self.assertEqual(rep["errors"]["byClass"].get("rate_limit"), 1)
        self.assertEqual(row["execWrapperCalls"], 1)
        self.assertEqual(rep["totals"]["execWrapperCalls"], 1)

    def test_output_event_caps_same_class_across_structured_chunks(self):
        def chunk(text):
            return {"type": "input_text", "text": json.dumps({
                "status": "fulfilled",
                "value": {"exit_code": 1, "output": text}})}
        output = [chunk("status code 429"), chunk("status code 429")]
        with tempfile.TemporaryDirectory() as td:
            rc, rep = _run_summary(td, {"rollout-a.jsonl": [
                _exec_call("await tools.exec_command({cmd:\"x\"})",
                           call_id="wrapped-cap"),
                _call_output("wrapped-cap", output,
                             kind="custom_tool_call_output")],
                })
        self.assertEqual(rc, 0)
        self.assertEqual(rep["errors"]["byClass"].get("rate_limit"), 1)

    def test_mcp_failure_output_scanned_once(self):
        item = {"id": "m1", "type": "McpToolCall", "status": "failed",
                "server": "srv", "tool": "tool",
                "result": {"isError": True, "content": [
                    {"type": "text", "text": "403 Forbidden\n403 Forbidden"}]}}
        rec = {"timestamp": _ts(), "type": "event_msg",
               "payload": {"type": "item_completed", "item": item}}
        with tempfile.TemporaryDirectory() as td:
            rc, rep = _run_summary(td, {"rollout-a.jsonl": [rec]})
        self.assertEqual(rc, 0)
        self.assertEqual(rep["errors"]["byClass"].get("auth_error"), 1)
        self.assertEqual(rep["errors"]["byClass"].get("mcp_failure"), 1)


class FailureGatingEdgeRegressionTest(unittest.TestCase):
    def test_failed_command_rule_doc_prose_not_errors(self):
        prose = ("rules say no 429 retry; HTTP 403 is quoted; "
                 "timeoutSec is a config key; os error 5 is mentioned\n"
                 "5. rg access denied (os error 5) under scratch dirs: "
                 "add `--glob '!scratch/**'`; treat remaining os error 5 "
                 "lines as noise, not failure.")
        with tempfile.TemporaryDirectory() as td:
            rc, rep = _run_summary(td, {"rollout-a.jsonl": [
                _command_completed("failed", prose, exit_code=1)]})
        self.assertEqual(rc, 0)
        self.assertEqual(rep["errors"]["byClass"], {})

    def test_unmatched_output_not_scanned_even_with_nonzero_exit(self):
        output = {"exit_code": 1, "output": "status code 429"}
        with tempfile.TemporaryDirectory() as td:
            rc, rep = _run_summary(td, {"rollout-a.jsonl": [
                _call_output("orphan", output)]})
        self.assertEqual(rc, 0)
        self.assertEqual(rep["totals"]["errorEvents"], 0)

    def test_output_scans_when_matching_terminal_exit_is_nonzero(self):
        with tempfile.TemporaryDirectory() as td:
            rc, rep = _run_summary(td, {"rollout-a.jsonl": [
                _fc_call("exec_command", json.dumps({"cmd": "false"}),
                         call_id="terminal"),
                _command_completed("completed", "", exit_code=1,
                                   call_id="terminal"),
                _call_output("terminal", "status code 429")],
                })
        self.assertEqual(rc, 0)
        self.assertEqual(rep["errors"]["byClass"].get("rate_limit"), 1)

    def test_direct_structured_output_nonzero_scanned_once(self):
        output = {"exitCode": 1,
                  "output": "status code 429\nstatus code 429"}
        with tempfile.TemporaryDirectory() as td:
            rc, rep = _run_summary(td, {"rollout-a.jsonl": [
                _fc_call("exec_command", json.dumps({"cmd": "false"}),
                         call_id="structured"),
                _call_output("structured", output)],
                })
        self.assertEqual(rc, 0)
        self.assertEqual(rep["errors"]["byClass"].get("rate_limit"), 1)

    def test_raw_output_nonzero_exit_text_scanned(self):
        with tempfile.TemporaryDirectory() as td:
            rc, rep = _run_summary(td, {"rollout-a.jsonl": [
                _fc_call("exec_command", json.dumps({"cmd": "false"}),
                         call_id="raw"),
                _call_output("raw", "Exit code: 1\nstatus code 429")],
                })
        self.assertEqual(rc, 0)
        self.assertEqual(rep["errors"]["byClass"].get("rate_limit"), 1)


class ScopeAttributionRegressionTest(unittest.TestCase):
    def test_session_meta_cwd_and_cohort_rows(self):
        with tempfile.TemporaryDirectory() as td:
            rc, rep = _run_summary(td, {
                "rollout-desktop.jsonl": [
                    _session_meta(cwd=Path(td) / "repo" / "src",
                                  source="vscode")],
                "rollout-exec.jsonl": [
                    _session_meta(cwd=Path(td) / "repo" / "src",
                                  source="exec", originator="codex_exec")],
                "rollout-subagent.jsonl": [
                    _session_meta(cwd=Path(td) / "repo" / "src",
                                  source={"subagent": {"id": "child"}},
                                  thread_source="subagent")],
                })
        self.assertEqual(rc, 0)
        cohorts = {row["file"]: row["cohort"] for row in rep["sessions"]}
        self.assertEqual(cohorts["rollout-desktop.jsonl"], "desktop")
        self.assertEqual(cohorts["rollout-exec.jsonl"], "exec")
        self.assertEqual(cohorts["rollout-subagent.jsonl"], "subagent")
        self.assertTrue(all(row["cwd"] for row in rep["sessions"]))

    def test_filter_repo_root_uses_path_boundary_and_keeps_missing_cwd(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo" / "src"
            sibling = Path(td) / "repo" / "src2"
            repo.mkdir(parents=True)
            sibling.mkdir(parents=True)
            records = {
                "rollout-inside.jsonl": [_session_meta(cwd=repo)],
                "rollout-sibling.jsonl": [_session_meta(cwd=sibling)],
                "rollout-legacy.jsonl": [_user_msg("legacy fixture")],
            }
            rc, rep = _run_summary(td, records, extra_args=[
                "--filter-repo-root", "--repo-root", str(repo)])
            rc2, rep2 = _run_summary(td, records,
                                     extra_args=["--repo-root", str(repo)])
        self.assertEqual(rc, 0)
        selected = set(rep["window"]["selectedFiles"])
        self.assertIn("rollout-inside.jsonl", selected)
        self.assertIn("rollout-legacy.jsonl", selected)
        self.assertNotIn("rollout-sibling.jsonl", selected)
        self.assertEqual(rc2, 0)
        self.assertIn("rollout-sibling.jsonl",
                      set(rep2["window"]["selectedFiles"]))


class LegacyReportRegressionTest(unittest.TestCase):
    def test_default_report_still_written(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "sessions" / "2026" / "11" / "26"
            d.mkdir(parents=True)
            _write_jsonl(d, "rollout-2026-11-26T00-00-00-q.jsonl", [
                _user_msg("테스트 요청입니다"),
                _fc_call("wait", json.dumps({"cell_id": "g0:0"}),
                         turn="t", call_id="w")])
            out = Path(td) / "summary.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = miner.main(["--sessions-dir", str(d), "--max-files", "5",
                                 "--out", str(out)])
            self.assertEqual(rc, 0)
            rep = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(rep["schemaVersion"], "awx.codex-session-miner.v1")
            self.assertEqual(rep["totals"]["filesRead"], 1)
            self.assertEqual(rep["toolCalls"].get("wait"), 1)
            # --max-files 기본값은 기존과 동일하게 5
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = miner.main(["--sessions-dir", str(d),
                                  "--out", str(Path(td) / "s2.json")])
            self.assertEqual(rc2, 0)
            rep2 = json.loads((Path(td) / "s2.json").read_text(
                encoding="utf-8"))
            self.assertEqual(rep2["window"]["maxFiles"], 5)


if __name__ == "__main__":
    unittest.main()
