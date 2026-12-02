#!/usr/bin/env python3
"""test_codex_offload_advisor.py — codex_offload_advisor 단위 테스트 (stdlib only).

합성 rollout fixture 만 사용한다. 실제 ~/.codex/sessions 에는 절대 닿지 않는다.
실행: python -B -m unittest discover -s scripts -p test_codex_offload_advisor.py
"""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_offload_advisor as advisor  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
ADVISOR = Path(__file__).resolve().parent / "codex_offload_advisor.py"


def _write_rollout(directory, name, records):
    path = Path(directory) / name
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return path


def _exec(turn, cmd, status="completed", exit_code=0, secs=1):
    return {"type": "event_msg",
            "payload": {"type": "item_completed", "turn_id": turn,
                        "item": {"type": "CommandExecution",
                                 "command": ["pwsh.exe", "-Command", cmd],
                                 "status": status, "exit_code": exit_code,
                                 "duration": {"secs": secs, "nanos": 0}}}}


def _exec_argv(turn, argv, status="completed", exit_code=0):
    return {"type": "event_msg",
            "payload": {"type": "item_completed", "turn_id": turn,
                        "item": {"type": "CommandExecution",
                                 "command": argv, "status": status,
                                 "exit_code": exit_code}}}


def _token_event(total=100000):
    return {"type": "event_msg",
            "payload": {"type": "token_count",
                        "info": {"total_token_usage": {"total_tokens": total},
                                 "model_context_window": 272000}}}


def make_fixture_dir(root):
    """오늘 날짜 rollout 1개 + 창 밖 30일 전 rollout 1개를 만든다."""
    today = date.today().strftime("%Y-%m-%d")
    d = Path(root)
    _write_rollout(d, "rollout-%sT09-00-00-a.jsonl" % today, [
        _token_event(100000),
        _exec("t1", "python -B scripts\\vibe_chat_refresh.py"),
        _exec("t1", "python -B scripts\\checkpoint_doctor.py verify"),
        _exec_argv("t1", ["git", "status", "--short"]),
        _exec("t2", ".\\gradlew.bat test --tests FooTest", secs=600),
        _exec("t2", "node tools\\lens_visual_check\\lens_visual_check.cjs"),
        _exec("t2", "rg -n 'needle' scripts", status="failed", exit_code=2),
        _exec("t3", "python -B scripts\\codex_session_friction.py --days 3"),
        _exec("t3", "powershell -File .\\devin_dispatch.ps1"),
        _exec("t3", "Get-Content AGENTS.md"),
        _exec("t4", "Select-String -Pattern needle -Path docs\\*.md"),
        _exec("t4", "python -B scripts\\some_new_helper.py"),
        _exec("t4", "echo done"),
        {"type": "response_item",
         "payload": {"type": "function_call", "name": "spawn_agent",
                     "arguments": '{"agent_type": "devin"}'}},
        {"type": "response_item",
         "payload": {"type": "function_call", "name": "wait",
                     "arguments": "{}"}},
        {"type": "event_msg",
         "payload": {"type": "item_completed",
                     "item": {"type": "McpToolCall",
                              "server": "devin_sub",
                              "tool": "devin_sub_status",
                              "status": "completed"}}},
    ])
    old = (date.today() - timedelta(days=30)).strftime("%Y-%m-%d")
    _write_rollout(d, "rollout-%sT09-00-00-old.jsonl" % old,
                   [_exec("t9", "rg -n outside .")])
    return d


class ClassifyCommandTest(unittest.TestCase):
    """brief 지명 후보 명령의 KEEP_SOL / OFFLOAD_DEVIN 분류."""

    def test_named_candidates(self):
        cases = {
            "python -B scripts\\vibe_chat_refresh.py": "KEEP_SOL",
            ".\\gradlew.bat test --tests FooTest": "OFFLOAD_DEVIN",
            "node tools\\x_test.cjs --serve": "OFFLOAD_DEVIN",
            "rg -n 'pattern' scripts": "OFFLOAD_DEVIN",
            "python -B scripts\\checkpoint_doctor.py verify": "KEEP_SOL",
            "node tools\\browser_quality_check.cjs": "OFFLOAD_DEVIN",
        }
        for cmd, expected in cases.items():
            with self.subTest(cmd=cmd):
                self.assertEqual(advisor.classify_command(cmd)["decision"],
                                 expected)

    def test_coord_judge_git_stay_sol(self):
        for cmd in ("powershell -File .\\devin_dispatch.ps1",
                    "git status --short",
                    "python -B scripts\\dot_tool_pick.py \"ask\"",
                    "python -B scripts\\memsync.py tick --agent dot",
                    "powershell -File __patch_drop__\\source_edit_session.ps1",
                    "python -B scripts\\lease_conflict_autoflow.py",
                    "python -B scripts\\test_model_policy.py --check"):
            with self.subTest(cmd=cmd):
                self.assertEqual(advisor.classify_command(cmd)["decision"],
                                 "KEEP_SOL")

    def test_fallback_unmatched_is_keep(self):
        cls = advisor.classify_command("echo done")
        self.assertEqual(cls["decision"], "KEEP_SOL")
        self.assertEqual(cls["category"], "interactive-shell")

    def test_command_text_unwraps_shell(self):
        self.assertEqual(advisor.command_text(
            ["pwsh.exe", "-Command", "rg -n x"]), "rg -n x")
        self.assertEqual(advisor.command_text(["git", "status"]),
                         "git status")


class AuditTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        sessions = make_fixture_dir(cls._tmp.name)
        cls.audit = advisor.build_audit(sessions, days=3, max_files=40)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_window_and_totals(self):
        w = self.audit["window"]
        self.assertEqual(w["filesMatched"], 1)
        self.assertEqual(w["filesSelected"], 1)
        t = self.audit["totals"]
        self.assertEqual(t["commands"], 12)
        self.assertEqual(t["keepSol"] + t["offloadDevin"], 12)
        self.assertEqual(t["keepSol"], 6)
        self.assertEqual(t["offloadDevin"], 6)
        self.assertEqual(t["failed"], 1)
        self.assertEqual(t["sessionTokens"], 100000)
        self.assertGreaterEqual(t["delegationCallsObserved"], 2)
        self.assertEqual(t["pollCallsObserved"], 1)
        self.assertGreater(t["estSolTokensSavedTotal"], 0)
        self.assertGreater(t["offloadShareOfLocalPct"], 0)

    def test_categories(self):
        cats = {c["category"]: c for c in self.audit["byCategory"]}
        self.assertEqual(cats["gradle-build"]["decision"], "OFFLOAD_DEVIN")
        self.assertEqual(cats["node-evidence-run"]["decision"],
                         "OFFLOAD_DEVIN")
        self.assertEqual(cats["bulk-search"]["calls"], 2)
        self.assertEqual(cats["bulk-search"]["failed"], 1)
        self.assertEqual(cats["orchestration-coord"]["decision"], "KEEP_SOL")
        self.assertEqual(cats["verify-judge"]["decision"], "KEEP_SOL")
        self.assertEqual(cats["vcs-guard"]["decision"], "KEEP_SOL")
        self.assertEqual(cats["delegation-call"]["decision"], "KEEP_SOL")
        self.assertEqual(cats["telemetry-scan"]["decision"], "OFFLOAD_DEVIN")
        self.assertEqual(cats["delegable-script"]["decision"],
                         "OFFLOAD_DEVIN")
        for c in self.audit["byCategory"]:
            with self.subTest(category=c["category"]):
                gate = c["moe"]
                self.assertEqual(set(gate),
                                 {"health", "usage", "friction", "offload"})
                self.assertAlmostEqual(sum(gate.values()), 1.0, places=5)

    def test_jbcb_pattern(self):
        self.assertRegex(self.audit["jbCb"]["pattern"],
                         r"^jb_(low|mid|high)_cb_(low|mid|high)$")
        self.assertEqual(self.audit["jbCb"]["planned"], 12)
        self.assertEqual(self.audit["jbCb"]["failed"], 1)

    def test_uaw_cross_ref(self):
        ref = self.audit["uawCrossRef"]
        for key in ("strategySelection", "cfvmJbCb", "moePlates", "bridge"):
            with self.subTest(key=key):
                self.assertIn(key, ref)

    def test_bycommand_rows(self):
        keys = {r["command"] for r in self.audit["byCommand"]}
        self.assertIn("scripts/checkpoint_doctor.py", keys)
        self.assertIn("gradlew.bat", keys)

    def test_missing_dir_fail_soft(self):
        audit = advisor.build_audit(Path(self._tmp.name) / "nope", 3, 10)
        self.assertIn("sessions-dir-missing", audit["errors"])
        self.assertEqual(audit["totals"]["commands"], 0)
        self.assertEqual(audit["byCategory"], [])

    def test_bench_shape(self):
        bench = advisor.build_bench(self.audit)
        self.assertEqual(bench["schemaVersion"],
                         "awx.codex-offload-bench.v1")
        self.assertEqual(bench["baseline"]["localCommands"], 12)
        self.assertEqual(bench["advised"]["offloadDevinCalls"], 6)
        self.assertTrue(bench["topOffloadCategories"])


class ChurnMcpBreakdownTest(unittest.TestCase):
    """W04: 기본 fixture 의 context-read churn / MCP breakdown / hints."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        sessions = make_fixture_dir(cls._tmp.name)
        cls.audit = advisor.build_audit(sessions, days=3, max_files=40)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _hint(self, hint_id):
        return next(h for h in self.audit["advisorHints"]
                    if h["id"] == hint_id)

    def test_context_read_churn_fields(self):
        churn = self.audit["contextReadChurn"]
        self.assertEqual(churn["calls"], 1)
        self.assertEqual(churn["sliceCalls"], 0)
        self.assertEqual(churn["targetsTracked"], 1)
        self.assertEqual(churn["repeatedTargets"], [])
        self.assertEqual(churn["repeatedBasenames"], [])
        self.assertEqual(churn["topTargets"],
                         [{"target": "agents.md", "calls": 1}])
        self.assertEqual(churn["topBasenames"],
                         [{"file": "agents.md", "calls": 1}])
        t = self.audit["totals"]
        self.assertEqual(t["contextReadCalls"], 1)
        self.assertEqual(t["contextReadSliceCalls"], 0)

    def test_mcp_tool_breakdown(self):
        mcp = self.audit["mcpToolBreakdown"]
        self.assertEqual(mcp["calls"], 1)
        self.assertEqual(mcp["pollLikeCalls"], 1)
        self.assertEqual(mcp["failures"], 0)
        self.assertEqual(mcp["byFamily"], {"delegation": 1})
        self.assertEqual(mcp["topTools"],
                         [{"tool": "devin_sub/devin_sub_status",
                           "calls": 1, "failed": 0}])
        self.assertEqual(self.audit["totals"]["mcpToolCalls"], 1)
        self.assertEqual(self.audit["totals"]["mcpPollLikeCalls"], 1)

    def test_hints_present_untriggered_on_calm_fixture(self):
        hints = {h["id"]: h for h in self.audit["advisorHints"]}
        self.assertEqual(set(hints), {"batch-context-reads",
                                      "batch-poll-waits",
                                      "trim-truncated-outputs"})
        self.assertEqual(hints["batch-context-reads"]["tool"],
                         "scripts/codex_batch_exec.py")
        self.assertEqual(hints["batch-poll-waits"]["tool"],
                         "devin_sub_wait_batch")
        for hint in hints.values():
            with self.subTest(hint=hint["id"]):
                self.assertFalse(hint["triggered"])
                self.assertIsInstance(hint["evidence"], dict)
        ev = hints["batch-poll-waits"]["evidence"]
        self.assertEqual(ev["pollCalls"], 1)
        self.assertEqual(ev["mcpPollLikeCalls"], 1)

    def test_no_truncation_on_fixture(self):
        trunc = self.audit["truncatedOutputs"]
        self.assertEqual(trunc["events"], 0)
        self.assertEqual(trunc["originalTokenSum"], 0)
        self.assertEqual(trunc["lengthTruncEvents"], 0)
        self.assertEqual(trunc["lengthTruncByteSum"], 0)


class ChurnTriggerTest(unittest.TestCase):
    """W04: 반복 읽기·slice·폴링·절단 fixture -> hints triggered."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        today = date.today().strftime("%Y-%m-%d")
        marker = "Warning: truncated output (original token count: 5000)"
        _write_rollout(Path(cls._tmp.name),
                       "rollout-%sT10-00-00-churn.jsonl" % today, [
            _exec("t1", "Get-Content .agents\\skills\\alpha\\SKILL.md"),
            _exec("t1", "Get-Content .agents\\skills\\beta\\SKILL.md"),
            _exec("t1", "Get-Content .agents\\skills\\gamma\\SKILL.md"),
            _exec("t2", "Get-Content scripts\\big.py -TotalCount 40"),
            _exec("t2", "Get-Content scripts\\big.py | Select-Object "
                        "-Skip 100 -First 20"),
            {"type": "response_item",
             "payload": {"type": "function_call", "name": "wait",
                         "arguments": "{}"}},
            {"type": "response_item",
             "payload": {"type": "function_call", "name": "wait_agent",
                         "arguments": "{}"}},
            {"type": "response_item",
             "payload": {"type": "function_call_output",
                         "call_id": "call-9", "output": marker}},
            {"type": "event_msg",
             "payload": {"type": "item_completed",
                         "item": {"type": "McpToolCall",
                                  "server": "devin_sub",
                                  "tool": "devin_sub_status",
                                  "status": "completed"}}},
            {"type": "event_msg",
             "payload": {"type": "item_completed",
                         "item": {"type": "CommandExecution",
                                  "id": "call-9",
                                  "command": ["pwsh.exe", "-Command",
                                              "Get-Content big.log -Tail 50"],
                                  "status": "completed",
                                  "aggregated_output": marker}}},
        ])
        cls.audit = advisor.build_audit(cls._tmp.name, days=3, max_files=40)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _hint(self, hint_id):
        return next(h for h in self.audit["advisorHints"]
                    if h["id"] == hint_id)

    def test_churn_counts_and_repeats(self):
        churn = self.audit["contextReadChurn"]
        self.assertEqual(churn["calls"], 6)
        self.assertEqual(churn["sliceCalls"], 3)
        self.assertEqual(churn["repeatedBasenames"], ["skill.md"])
        self.assertEqual(churn["repeatedTargets"], [])
        self.assertEqual(churn["topBasenames"][0],
                         {"file": "skill.md", "calls": 3})
        targets = {r["target"]: r["calls"] for r in churn["topTargets"]}
        self.assertEqual(targets.get("scripts/big.py"), 2)

    def test_batch_hints_triggered(self):
        churn = self._hint("batch-context-reads")
        self.assertTrue(churn["triggered"])
        self.assertEqual(churn["evidence"]["repeatedBasenames"], 1)
        self.assertEqual(churn["evidence"]["sliceCalls"], 3)
        waits = self._hint("batch-poll-waits")
        self.assertTrue(waits["triggered"])
        self.assertEqual(waits["evidence"]["pollCalls"], 2)
        self.assertEqual(waits["evidence"]["mcpPollLikeCalls"], 1)
        self.assertEqual(waits["evidence"]["pollTotal"], 3)

    def test_truncation_dedup_by_call_id(self):
        trunc = self.audit["truncatedOutputs"]
        self.assertEqual(trunc["events"], 1)
        self.assertEqual(trunc["originalTokenSum"], 5000)
        self.assertTrue(self._hint("trim-truncated-outputs")["triggered"])
        self.assertEqual(self.audit["totals"]["truncatedOutputEvents"], 1)

    def test_totals_stay_consistent(self):
        t = self.audit["totals"]
        self.assertEqual(t["commands"], 6)
        self.assertEqual(t["keepSol"], 6)
        self.assertEqual(t["offloadDevin"], 0)
        self.assertEqual(t["mcpToolCalls"], 1)
        self.assertEqual(t["pollCallsObserved"], 2)


class CliTest(unittest.TestCase):
    def _run(self, extra):
        return subprocess.run([sys.executable, "-B", str(ADVISOR)] + extra,
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              cwd=str(REPO))

    def test_classify_cli(self):
        proc = self._run(["--classify", ".\\gradlew.bat test"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["decision"],
                         "OFFLOAD_DEVIN")

    def test_audit_cli_writes_audit_and_bench(self):
        with tempfile.TemporaryDirectory() as tmp:
            sessions = make_fixture_dir(tmp)
            out = Path(tmp) / "w04" / "audit.json"
            proc = self._run(["--audit-sessions", "--sessions-dir",
                              str(sessions), "--days", "3",
                              "--max-files", "40", "--out", str(out)])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            audit = json.loads(out.read_text(encoding="utf-8"))
            bench = json.loads((out.parent / "bench.json")
                               .read_text(encoding="utf-8"))
            self.assertEqual(audit["totals"]["commands"], 12)
            self.assertTrue(bench)
            self.assertEqual(bench["advised"]["offloadDevinCalls"], 6)

    def test_invalid_args_exit2(self):
        self.assertEqual(self._run(["--audit-sessions", "--days", "0"])
                         .returncode, 2)
        self.assertEqual(self._run([]).returncode, 2)


if __name__ == "__main__":
    unittest.main()
