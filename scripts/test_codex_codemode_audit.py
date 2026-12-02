#!/usr/bin/env python3
"""test_codex_codemode_audit.py — codex_codemode_audit 단위 테스트 (stdlib only).

합성 rollout fixture 만 사용한다. 실제 ~/.codex/sessions 에는 절대 닿지 않는다.
실행: python -B -m unittest discover -s scripts -p test_codex_codemode_audit.py
"""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_codemode_audit as audit  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
AUDIT = Path(__file__).resolve().parent / "codex_codemode_audit.py"


def _meta(source="vscode", sid="sess-1"):
    return {"type": "session_meta", "payload": {"id": sid, "source": source}}


def _exec_js(js, call_id="c1"):
    return {"type": "response_item",
            "payload": {"type": "custom_tool_call", "name": "exec",
                        "input": js, "call_id": call_id}}


def _fn_call(name, arguments, call_id="f1"):
    return {"type": "response_item",
            "payload": {"type": "function_call", "name": name,
                        "arguments": arguments, "call_id": call_id}}


def _wait(yield_ms=1000, call_id="w1"):
    return _fn_call("wait", json.dumps({"yield_time_ms": yield_ms}), call_id)


def _tokrec(input_tokens=1000, output_tokens=10, turn_total=5000):
    return {"type": "token_usage_record",
            "payload": {"usage": {"input_tokens": input_tokens,
                                  "output_tokens": output_tokens,
                                  "total_tokens": input_tokens + output_tokens},
                        "turn_token_usage": {"total_tokens": turn_total}}}


def _write_rollout(directory, name, records):
    path = Path(directory) / name
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return path


JS_1 = ('const r=await Promise.allSettled([\n'
        'tools.exec_command({cmd:"rg -n needle-marker scripts",'
        'max_output_tokens:900}),\n'
        "tools.exec_command({cmd:'Get-Content AGENTS.md -TotalCount 5'}),\n"
        'tools.apply_patch({patch:"*** Begin Patch"}),\n'
        'tools.mcp__devin_sub__devin_sub_status({}),\n'
        'tools.mcp__devin_sub__devin_sub_wait({task:"t1"})\n'
        ']);for(const a of r)text(a);')
JS_2 = ('tools.exec_command({cmd:"gradlew.bat test --tests x"});'
        'tools.exec_command({cmd:"python -B scripts/vibe_chat_refresh.py"});'
        'tools.exec_command({cmd:"echo hunter2-secret-marker"});'
        'tools.exec_command({cmd:"Get-Date\\nGet-Content y.md"});'
        'tools.exec_command({cmd: someVar});')


def make_fixture_dir(root):
    """vscode 1개 + exec-source 1개 + 창 밖 30일 전 vscode 1개."""
    today = date.today().strftime("%Y-%m-%d")
    d = Path(root)
    _write_rollout(d, "rollout-%sT09-00-00-a.jsonl" % today, [
        _meta("vscode", "vs-1"),
        _exec_js(JS_1, "c1"),
        _exec_js(JS_2, "c2"),
        _fn_call("exec", '{"command":"Get-Content x"}', "c3"),
        _wait(1000, "w1"), _wait(2000, "w2"),
        _fn_call("wait_agent", '{"targets":["a"]}', "w3"),
        _fn_call("spawn_agent", '{"agent_type":"devin"}', "s1"),
        _tokrec(1000, 10, 5000), _tokrec(2000, 20, 9000),
    ])
    _write_rollout(d, "rollout-%sT10-00-00-b.jsonl" % today, [
        _meta("exec", "ex-1"),
        _exec_js('tools.exec_command({cmd:"rg foo"})', "c9"),
    ])
    old = (date.today() - timedelta(days=30)).strftime("%Y-%m-%d")
    _write_rollout(d, "rollout-%sT09-00-00-old.jsonl" % old, [
        _meta("vscode", "vs-old"), _wait(500, "w9")])
    return d


class SelectFilesTest(unittest.TestCase):
    def test_vscode_only_and_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_fixture_dir(tmp)
            files, stats = audit.select_files(tmp, 3, 40)
            self.assertEqual(len(files), 1)
            self.assertTrue(files[0].name.endswith("-a.jsonl"))
            self.assertEqual(stats["filesMatched"], 2)
            self.assertEqual(stats["skippedNonVscode"], 1)


class ScanSessionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        d = make_fixture_dir(cls._tmp.name)
        cls.sess = audit.scan_session(
            d / ("rollout-%sT09-00-00-a.jsonl"
                 % date.today().strftime("%Y-%m-%d")))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_exec_and_tool_refs(self):
        s = self.sess
        self.assertEqual(s["execCalls"], 3)
        self.assertEqual(s["codemodeExecCalls"], 2)
        self.assertEqual(s["directExecCalls"], 1)
        self.assertEqual(s["execCommandCalls"], 7)
        self.assertEqual(s["applyPatchCalls"], 1)
        self.assertEqual(s["mcpDevinSubCalls"], 2)
        self.assertEqual(s["mcpDevinSub"]["mcp__devin_sub__devin_sub_wait"], 1)
        self.assertEqual(s["otherCalls"]["spawn_agent"], 1)

    def test_wait_calls_and_yield(self):
        s = self.sess
        self.assertEqual(s["waitCalls"], 2)
        self.assertEqual(s["waitYieldMs"], 3000)
        self.assertEqual(s["waitAgentCalls"], 1)

    def test_command_families(self):
        fams = self.sess["commandFamilies"]
        self.assertEqual(fams["rg"], 1)
        self.assertEqual(fams["ps_read_inspect"], 3)
        self.assertEqual(fams["gradlew"], 1)
        self.assertEqual(fams["vibe_chat_refresh"], 1)

    def test_tokens_and_wait_est(self):
        s = self.sess
        self.assertEqual(s["responses"], 2)
        self.assertEqual(s["maxCtxTokens"], 2000)
        self.assertEqual(s["sessionTokens"], 9000)
        self.assertEqual(audit.wait_tokens_est(s), 3000)


class CommandFamilyTest(unittest.TestCase):
    def test_head_classification(self):
        cases = {"git status --short": "git",
                 "rg -n x .": "rg",
                 "node tools/x/test_y.cjs": "node_test",
                 "python -B scripts/z.py": "python",
                 "Get-Date": "ps_read_inspect",
                 "curl http://x": "curl"}
        for cmd, fam in cases.items():
            with self.subTest(cmd=cmd):
                self.assertEqual(audit.command_family(cmd), fam)
        self.assertEqual(audit.command_family(
            "python -B scripts/agent_scope_lease.py who"), "lease_coord")
        self.assertEqual(audit.command_family(""), "other")
        self.assertEqual(audit.command_family(
            "Get-Date\\nGet-Content y.md"), "ps_read_inspect")
        self.assertEqual(audit.command_family(
            "\\nnode tools/x/test_y.cjs"), "node_test")


class ReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        make_fixture_dir(cls._tmp.name)
        cls.report = audit.build_report(cls._tmp.name, 3, 40, 15)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_required_sections(self):
        for key in ("totals", "toolsRefs", "commandFamilies", "mcpDevinSub",
                    "perDay", "sessions", "window"):
            with self.subTest(key=key):
                self.assertIn(key, self.report)
        t = self.report["totals"]
        self.assertEqual(t["codemodeExecCalls"], 2)
        self.assertEqual(t["execCommandCalls"], 7)
        self.assertEqual(t["waitCalls"], 2)
        self.assertEqual(t["waitTokensEst"], 3000)
        self.assertEqual(t["sessionTokensSum"], 9000)

    def test_bounded_aggregate_no_raw_cmd(self):
        blob = json.dumps(self.report, ensure_ascii=False, default=str)
        self.assertNotIn("hunter2-secret-marker", blob)
        self.assertNotIn("needle-marker", blob)

    def test_bench_keys(self):
        bench = audit.build_bench(self.report)
        self.assertEqual(bench["waitTokensEst"], 3000)
        self.assertEqual(bench["codemodeExecCalls"], 2)
        self.assertEqual(bench["sessions"], 1)
        self.assertIn("waitShareOfSessionTokensPct", bench)


class CliTest(unittest.TestCase):
    def _run(self, extra, sessions_dir):
        return subprocess.run(
            [sys.executable, "-B", str(AUDIT),
             "--sessions-dir", str(sessions_dir)] + extra,
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", cwd=str(REPO))

    def test_json_out_exit0(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_fixture_dir(tmp)
            out = Path(tmp) / "audit.json"
            proc = self._run(["--days", "3", "--max-files", "40", "--json",
                              "--out", str(out)], tmp)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["totals"]["codemodeExecCalls"], 2)

    def test_bench_out_writes_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_fixture_dir(tmp)
            bench = Path(tmp) / "bench.json"
            proc = self._run(["--days", "3", "--bench-out", str(bench)], tmp)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(bench.read_text(encoding="utf-8"))
            self.assertIn("waitTokensEst", data)
            self.assertIn("codemodeExecCalls", data)

    def test_invalid_max_files_exit2(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run(["--max-files", "0"], tmp)
            self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
