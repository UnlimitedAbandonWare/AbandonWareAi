#!/usr/bin/env python3
"""test_codex_efficiency_audit.py — codex_efficiency_audit 단위 테스트 (stdlib only).

합성 rollout fixture 만 사용한다. 실제 ~/.codex/sessions 에는 절대 닿지 않는다.
실행: python -B -m unittest discover -s scripts -p test_codex_efficiency_audit.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_efficiency_audit as audit  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
AUDIT = Path(__file__).resolve().parent / "codex_efficiency_audit.py"


def _write_rollout(directory, name, records):
    path = Path(directory) / name
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return path


def _exec(turn, cmd, status="completed", exit_code=0,
          stdout="", stderr="", secs=1):
    return {"type": "event_msg",
            "payload": {"type": "item_completed", "turn_id": turn,
                        "item": {"type": "CommandExecution",
                                 "command": ["pwsh.exe", "-Command", cmd],
                                 "status": status, "exit_code": exit_code,
                                 "stdout": stdout, "stderr": stderr,
                                 "duration": {"secs": secs, "nanos": 0}}}}


def _token_event(total=5000):
    return {"type": "event_msg",
            "payload": {"type": "token_count",
                        "info": {"total_token_usage": {"total_tokens": total},
                                 "model_context_window": 272000}}}


def _fn_call(name, input_text, call_id):
    return {"type": "response_item",
            "payload": {"type": "function_call", "name": name,
                        "input": input_text, "call_id": call_id}}


def _fn_output(text, call_id="o1"):
    return {"type": "response_item",
            "payload": {"type": "function_call_output",
                        "call_id": call_id, "output": text}}


def _wait_call(name, arguments, call_id):
    return {"type": "response_item",
            "payload": {"type": "function_call", "name": name,
                        "arguments": arguments, "call_id": call_id}}


def _mcp_item(server, tool, status="completed"):
    return {"type": "event_msg",
            "payload": {"type": "item_completed", "turn_id": "tw",
                        "item": {"type": "McpToolCall", "server": server,
                                 "tool": tool, "arguments": {},
                                 "status": status, "result": {}}}}


def test_tool_wait_tail_preserves_complete_boundary(tmp_path):
    rollout = tmp_path / "fixture.jsonl"
    row = json.dumps(_mcp_item("fixture", "tail"), ensure_ascii=False).encode() + b"\n"
    window = row + b" " * (1024 - len(row))
    prefix = json.dumps(_mcp_item("fixture", "prefix")).encode() + b"\n"
    rollout.write_bytes(prefix + window)
    assert sum(audit.tool_wait_report([rollout], tail_kib=1)["mcpToolNames"].values()) == 1
    assert sum(audit.tool_wait_report([rollout], tail_kib=0)["mcpToolNames"].values()) == 2

    rollout.write_bytes(prefix + b"{" + window)
    assert audit.tool_wait_report([rollout], tail_kib=1)["mcpToolNames"] == {}


def make_fixture_dir(root):
    """오늘 날짜 rollout 1개 + 창 밖 30일 전 rollout 1개를 만든다."""
    today = date.today().strftime("%Y-%m-%d")
    d = Path(root)
    _write_rollout(d, "rollout-%sT09-00-00-a.jsonl" % today, [
        _token_event(5000),
        _exec("t1", "python -B scripts\\codex_session_friction.py --days 3"),
        _exec("t1", "python -B scripts/codex_session_friction.py --json"),
        _exec("t1", "python -B scripts\\codex_session_friction.py"),
        _exec("t2", "rg -n 'needle' scripts", status="failed", exit_code=2,
              stderr="rg: no-dir: permission denied"),
        _exec("t2", "git status --short", status="failed", exit_code=128,
              stderr="fatal: not a git repository"),
        _exec("t3", "Get-Content AGENTS.md", stdout="rules text"),
        _exec("t3", "Get-Content AGENTS.md", stdout="rules text"),
        _exec("t4", "python -B scripts\\checkpoint_doctor.py verify",
              status="failed", exit_code=1,
              stderr="checkpoint verify timed out"),
        _exec("t5", 'python -B scripts\\dot_tool_pick.py '
              '"demo1-evidence-debugging review"'),
        _fn_call("exec", '{"command": "Get-Content AGENTS.md"}', "r1"),
        _fn_call("exec", '{"command": "Get-Content AGENTS.md"}', "r2"),
        _fn_output("doc bytes", "r1"),
        _fn_output("doc bytes", "r2"),
        _fn_output("head Warning: truncated output "
                   "(original token count: 4200) tail", "o9"),
        _fn_output('{"firstBlockingRule":"source-lease-drift",'
                   '"reason":"lease-conflict"}', "o10"),
        {"type": "response_item",
         "payload": {"type": "function_call", "name": "spawn_agent",
                     "arguments": '{"agent_type": "devin"}'}},
    ])
    old = (date.today() - timedelta(days=30)).strftime("%Y-%m-%d")
    _write_rollout(d, "rollout-%sT09-00-00-old.jsonl" % old,
                   [_exec("t9", "python -B scripts\\outside_window.py")])
    return d


def make_tool_wait_fixture_dir(root):
    """wait batch/serial + MCP tool 이름 fixture (오늘 날짜 rollout 1개)."""
    today = date.today().strftime("%Y-%m-%d")
    d = Path(root)
    _write_rollout(d, "rollout-%sT10-00-00-tw.jsonl" % today, [
        _wait_call("wait", '{"cell_id":"c1","yield_time_ms":1000}', "w1"),
        _wait_call("wait", '{"cell_id":"c1","yield_time_ms":1000}', "w2"),
        _wait_call("wait", '{"cell_id":"c2"}', "w3"),
        _wait_call("wait_agent", '{"timeout_ms":5000}', "w4"),
        _wait_call("sleep", '{"duration_ms":3000}', "w5"),
        _mcp_item("devin_sub", "devin_sub_status"),
        _mcp_item("devin_sub", "devin_sub_status"),
        _mcp_item("devin_sub", "devin_sub_delegate"),
        _mcp_item("devin_sub", "devin_sub_wait"),
        _mcp_item("devin_sub", "devin_sub_wait_batch"),
        _mcp_item("browser", "navigate"),
    ])
    return d


class SelectFilesTest(unittest.TestCase):
    def test_filename_date_window_and_max_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            sessions = make_fixture_dir(tmp)
            files, matched = audit.select_files(sessions, 3, 24)
            self.assertEqual(matched, 1)
            self.assertEqual(len(files), 1)
            files1, _ = audit.select_files(sessions, 3, 1)
            self.assertEqual(len(files1), 1)
            allf, matched_all = audit.select_files(sessions, 40, 24)
            self.assertEqual(matched_all, 2)
            self.assertEqual(len(allf), 2)


class ReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        sessions = make_fixture_dir(cls._tmp.name)
        cls.report = audit.build_report(sessions, days=3, max_files=24,
                                        top=10, repo_root=REPO)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_required_sections(self):
        for key in ("topRepeatedScripts", "failureClusters", "tokenWaste",
                    "uawFailurePattern", "offloadCandidates", "offloadRoi",
                    "totals", "window"):
            with self.subTest(key=key):
                self.assertIn(key, self.report)
        self.assertEqual(self.report["window"]["filesSelected"], 1)

    def test_top_repeated_script(self):
        rows = self.report["topRepeatedScripts"]
        self.assertTrue(rows)
        first = rows[0]
        self.assertEqual(first["script"], "scripts/codex_session_friction.py")
        self.assertEqual(first["calls"], 3)
        self.assertEqual(first["repeatExtraCalls"], 2)

    def test_failure_clusters(self):
        names = {c["cluster"] for c in self.report["failureClusters"]}
        self.assertIn("rg", names)
        self.assertIn("git", names)
        self.assertIn("scripts/checkpoint_doctor.py", names)
        for c in self.report["failureClusters"]:
            if c["cluster"] == "rg":
                self.assertEqual(c["failureClasses"].get("permission-denied"), 1)
            if c["cluster"] == "scripts/checkpoint_doctor.py":
                self.assertEqual(c["failureClasses"].get("timeout"), 1)

    def test_token_waste(self):
        w = self.report["tokenWaste"]
        self.assertGreaterEqual(w["agentsMdReads"], 2)
        self.assertEqual(w["truncatedOutputTokens"], 4200)
        self.assertGreater(w["docRereadBytes"], 0)
        self.assertGreater(w["estWastedTokens"], 0)

    def test_uaw_failure_pattern_jbcb(self):
        p = self.report["uawFailurePattern"]
        self.assertRegex(p["pattern"],
                         r"^jb_(low|mid|high)_cb_(low|mid|high)$")
        self.assertGreater(p["planned"], 0)
        self.assertEqual(p["failed"], 3)
        self.assertGreater(p["cb"], 0)
        self.assertIn("skillFriction", p)

    def test_offload_candidates_and_roi(self):
        targets = {c["target"] for c in self.report["offloadCandidates"]}
        self.assertIn("scripts/codex_session_friction.py", targets)
        roi = self.report["offloadRoi"]
        self.assertEqual(roi["repeatExtraCalls"], 2)
        self.assertGreaterEqual(roi["delegationCalls"], 1)
        self.assertGreater(roi["estRepeatTokensSaveable"], 0)

    def test_missing_dir_fail_soft(self):
        r = audit.build_report(Path(self._tmp.name) / "does-not-exist",
                               3, 24, 10, REPO)
        self.assertIn("sessions-dir-missing", r["errors"])
        self.assertEqual(r["topRepeatedScripts"], [])
        self.assertEqual(r["offloadCandidates"], [])


class ToolWaitReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        sessions = make_tool_wait_fixture_dir(cls._tmp.name)
        cls.report = audit.build_report(sessions, days=3, max_files=24,
                                        top=10, repo_root=REPO)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_mcp_tool_names_counter(self):
        names = self.report["mcpToolNames"]
        self.assertEqual(names["devin_sub.devin_sub_status"], 2)
        self.assertEqual(names["devin_sub.devin_sub_delegate"], 1)
        self.assertEqual(names["browser.navigate"], 1)

    def test_mcp_tool_families_counter(self):
        fams = self.report["mcpToolFamilies"]
        self.assertEqual(fams["delegation"], 5)
        self.assertEqual(fams["browser"], 1)

    def test_wait_batch_vs_serial(self):
        wb = self.report["waitBreakdown"]
        self.assertEqual(wb["totalCalls"], 7)
        self.assertEqual(wb["serial"]["calls"], 3)
        self.assertEqual(wb["batch"]["calls"], 4)
        self.assertEqual(wb["batch"]["byName"], {
            "devin_sub_wait": 1, "devin_sub_wait_batch": 1,
            "sleep": 1, "wait_agent": 1,
        })
        self.assertEqual(wb["serialWait"]["calls"], 5)
        self.assertEqual(wb["serialWait"]["byName"],
                         {"devin_sub_wait": 1, "wait": 3, "wait_agent": 1})
        self.assertEqual(wb["batchWait"]["calls"], 1)
        self.assertEqual(wb["batchWait"]["byName"], {"devin_sub_wait_batch": 1})
        self.assertEqual(wb["localBackoff"]["calls"], 1)
        self.assertEqual(wb["localBackoff"]["byName"], {"sleep": 1})
        self.assertEqual(wb["serial"]["distinctCells"], 2)
        self.assertEqual(wb["serial"]["repollCalls"], 1)
        self.assertEqual(wb["serialWait"]["distinctCells"], 2)
        self.assertEqual(wb["serialWait"]["repollCalls"], 1)


class SpringAndDelegationReportTest(unittest.TestCase):
    def test_report_contains_modern_spring_dev_cycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().strftime("%Y-%m-%d")
            _write_rollout(Path(tmp), "rollout-%sT10-30-00-spring.jsonl" % today, [
                _exec("t1", "python -B scripts/chat_patch_verify_cycle.py --target main"),
                _exec("t1", "python -B run/g2-runtime/manage.py promote"),
                _exec("t2", "python -B scripts/rag_reflect_orchestrator.py run"),
                _exec("t2", "python -B scripts/rag_reflection_queue.py enqueue"),
                _exec("t3", "python -B scripts/rag_reflection_verifier.py --json proof.json"),
                _exec("t3", "python -B scripts/browser_verify_receipt.py validate --receipt r.json"),
            ])
            report = audit.build_report(Path(tmp), days=3, max_files=24,
                                        top=10, repo_root=REPO)
        rows = report["springDevCycle"]
        self.assertEqual(rows["deployCycle"]["calls"], 1)
        self.assertEqual(rows["restartReload"]["calls"], 1)
        self.assertEqual(rows["reflectionOrchestrator"]["calls"], 1)
        self.assertEqual(rows["reflectionQueue"]["calls"], 1)
        self.assertEqual(rows["reflectionVerify"]["calls"], 1)
        self.assertEqual(rows["browserVerifyReceipt"]["calls"], 1)
        self.assertIn("byStage", report["springDevCycleKpis"])

    def test_delegation_actions_exclude_waits_and_coordination(self):
        def collab(tool):
            return {"type": "event_msg",
                    "payload": {"type": "item_completed",
                                "item": {"type": "CollabAgentToolCall",
                                         "tool": tool, "status": "completed"}}}

        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().strftime("%Y-%m-%d")
            _write_rollout(Path(tmp), "rollout-%sT10-40-00-delegation.jsonl" % today, [
                _exec("t1", "python -B scripts/repeat_me.py"),
                collab("wait"),
                _mcp_item("devin_sub", "devin_sub_status"),
                _mcp_item("devin_sub", "devin_sub_wait_batch"),
                _mcp_item("devin_sub", "delegate_to_devin"),
            ])
            report = audit.build_report(Path(tmp), days=3, max_files=24,
                                        top=10, repo_root=REPO)
        delegation = report["solAmplification"]["detail"]["delegation"]
        self.assertEqual(delegation["delegateCalls"], 1)
        self.assertEqual(delegation["mcpDelegationCalls"], 3)
        self.assertEqual(delegation["mcpDelegationActionCalls"], 1)
        self.assertEqual(delegation["mcpDelegationCoordinationCalls"], 2)
        self.assertEqual(delegation["collabWaitCalls"], 1)
        self.assertEqual(report["offloadRoi"]["delegationCalls"], 1)
        self.assertEqual(report["offloadRoi"]["delegationCoordinationCalls"], 3)


class CliTest(unittest.TestCase):
    def _run(self, extra, sessions_dir):
        return subprocess.run(
            [sys.executable, "-B", str(AUDIT),
             "--sessions-dir", str(sessions_dir)] + extra,
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", cwd=str(REPO))

    def test_json_cli_exit0_and_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            sessions = make_fixture_dir(tmp)
            proc = self._run(["--days", "3", "--max-files", "24", "--json"],
                             sessions)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            for key in ("topRepeatedScripts", "failureClusters",
                        "tokenWaste", "offloadCandidates"):
                self.assertIn(key, data)

    def test_json_cli_tool_wait_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            sessions = make_tool_wait_fixture_dir(tmp)
            proc = self._run(["--days", "3", "--max-files", "24", "--json"],
                             sessions)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(
                data["mcpToolNames"]["devin_sub.devin_sub_status"], 2)
            self.assertEqual(data["waitBreakdown"]["serial"]["calls"], 3)
            self.assertEqual(data["waitBreakdown"]["batch"]["calls"], 4)
            self.assertEqual(data["waitBreakdown"]["serialWait"]["calls"], 5)
            self.assertEqual(data["waitBreakdown"]["batchWait"]["calls"], 1)
            self.assertEqual(data["waitBreakdown"]["localBackoff"]["calls"], 1)

    def test_md_and_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            sessions = make_fixture_dir(tmp)
            out_file = Path(tmp) / "audit.md"
            proc = self._run(["--md", "--out", str(out_file)], sessions)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(out_file.is_file())
            self.assertIn("# Codex Efficiency Audit", proc.stdout)
            self.assertIn("topRepeatedScripts", proc.stdout)

    def test_invalid_max_files_exit2(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run(["--max-files", "0"], tmp)
            self.assertEqual(proc.returncode, 2)


class UawSkillFrictionDiscoveryTest(unittest.TestCase):
    """D03 회귀: skillFriction 이 경로 토큰을 스킬명으로 보고하지 않는다."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.sessions = tmp / "sessions"
        self.sessions.mkdir()
        self.skill_root = tmp / "skillroots"
        self._old = {k: os.environ.get(k) for k in
                     ("UAW_SKILL_ROOTS", "UAW_SKILL_CACHE")}
        # hermetic: 실제 홈/레포 스킬 디스커버리를 env 루트로 대체한다.
        os.environ["UAW_SKILL_ROOTS"] = str(self.skill_root)
        os.environ["UAW_SKILL_CACHE"] = str(tmp / "uaw_skill_cache.json")

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def _install_skill(self, name):
        d = self.skill_root / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text("# %s\n" % name, encoding="utf-8")

    def test_skill_friction_uses_discovered_names_only(self):
        self._install_skill("audit-real-skill")
        today = date.today().strftime("%Y-%m-%d")
        _write_rollout(self.sessions, "rollout-%sT11-00-00-d.jsonl" % today, [
            _exec("t1", "python -B scripts\\audit_real_skill.py "
                  "C:\\AbandonWare\\demo-1\\demo-1\\src\\data\\"
                  "agent-handoff\\x"),
            _fn_output("audit-real-skill data/agent-handoff/agents-rules "
                       "demo-1 agent noise", "o1"),
        ])
        report = audit.build_report(self.sessions, days=3, max_files=24,
                                    top=10, repo_root=REPO)
        sf = report["uawFailurePattern"]["skillFriction"]
        self.assertEqual(sf["namesSource"], "env:UAW_SKILL_ROOTS")
        names = {row["skill"] for row in sf["skills"]}
        self.assertEqual(names, {"audit-real-skill"})
        for bogus in ("demo-1", "agent", "agent-handoff", "agents-rules"):
            self.assertNotIn(bogus, names)

    def test_skill_friction_empty_roots_skips_cleanly(self):
        today = date.today().strftime("%Y-%m-%d")
        _write_rollout(self.sessions, "rollout-%sT11-30-00-e.jsonl" % today, [
            _exec("t1", "python -B scripts\\anything.py demo-1 "
                  "agent-handoff agents-rules"),
        ])
        report = audit.build_report(self.sessions, days=3, max_files=24,
                                    top=10, repo_root=REPO)
        sf = report["uawFailurePattern"]["skillFriction"]
        self.assertEqual(sf["namesSource"], "env:UAW_SKILL_ROOTS")
        self.assertEqual(sf["skills"], [])

    def test_offload_roi_est_per_call_none_without_token_snapshots(self):
        today = date.today().strftime("%Y-%m-%d")
        _write_rollout(self.sessions, "rollout-%sT12-00-00-n.jsonl" % today, [
            _exec("t1", "python -B scripts\\repeat_me.py"),
            _exec("t1", "python -B scripts\\repeat_me.py"),
            _exec("t2", "python -B scripts\\other_once.py"),
        ])
        report = audit.build_report(self.sessions, days=3, max_files=24,
                                    top=10, repo_root=REPO)
        roi = report["offloadRoi"]
        self.assertEqual(report["totals"]["sessionsWithTokens"], 0)
        self.assertEqual(roi["sessionsWithTokens"], 0)
        self.assertIsNone(roi["estTokensPerCall"])
        self.assertEqual(roi["estRepeatTokensSaveable"], 0)

    def test_uaw_cap_and_token_snapshot_share_single_open(self):
        self._install_skill("audit-linked-skill")
        path = self.sessions / f"rollout-{date.today()}T12-00-00-tail.jsonl"
        prefix = json.dumps(_fn_call("audit-linked-skill", "{}", "outside")).encode() + b"\r\n"
        tail = b"".join(json.dumps(record).encode() + b"\r\n" for record in [
            _fn_output("invalid hunk", "outside"),
            _fn_call("exec", '{"skill_name":"audit-linked-skill"}', "inside"),
            _fn_output("invalid hunk audit-linked-skill", "inside"),
            _token_event(100), _token_event(160),
            {"type": "message", "text": "lease-conflict lease conflict lease[- ]conflict"},
        ])
        path.write_bytes(prefix + tail + b" " * (audit.uaw.MAX_ROLLOUT_TAIL_BYTES - len(tail)))
        with mock.patch.object(audit, "open", wraps=open, create=True) as opener:
            report = audit.collect_single_pass(self.sessions, 3, 4, tail_kib=0)
        opener.assert_called_once_with(path, "rb")
        sf = report["uaw"]
        self.assertEqual(sf["coverage"]["truncatedSessions"], 1)
        self.assertEqual(sf["coverage"]["sessionsWithTokenSnapshot"], 1)
        self.assertEqual(sf["coverage"]["sessionTokenTotal"], 160)
        self.assertEqual(sf["skills"][0]["consecutiveFailures"], 1)
        self.assertEqual(sf["skills"][0]["frictionEwma"], 0.2)
        self.assertEqual(sf["skills"][0]["uses"], 2)
        self.assertEqual([sf["skills"][0][key] for key in
                          ("mentions", "linkedResults", "linkedFailures", "unpairedCalls")],
                         [2, 1, 1, 0])
        self.assertEqual(sf["rawSignatures"], {"applypatch_invalid_hunk": 2, "lease_conflict": 2})

    def test_open_error_is_not_counted_as_a_successful_open(self):
        path = _write_rollout(self.sessions, f"rollout-{date.today()}T12-00-00-error.jsonl", [])
        with mock.patch.object(audit, "open", side_effect=PermissionError, create=True) as opener:
            report = audit.collect_single_pass(self.sessions, 3, 4)
        opener.assert_called_once_with(path, "rb")
        self.assertEqual(report["bench"]["fileOpenAttempts"], 1)
        self.assertEqual(report["bench"]["fileOpenErrors"], 1)
        self.assertEqual(report["bench"]["filesOpened"], 0)
        self.assertEqual(report["bench"]["linesScanned"], 0)
        self.assertEqual(report["uaw"]["errors"], [path.name])

    def test_read_error_keeps_open_count_and_hides_source_path(self):
        _write_rollout(self.sessions, f"rollout-{date.today()}T12-00-00-error.jsonl", [])
        with mock.patch.object(audit, "_window_lines", side_effect=OSError(str(self.sessions))):
            report = audit.build_report(self.sessions, 3, 4, 10)
        self.assertEqual(report["scanProfile"]["filesOpened"], 1)
        self.assertEqual(report["scanProfile"]["fileReadErrors"], 1)
        self.assertEqual(report["coverage"]["observed_files"], 0)
        self.assertRegex(report["sessionsDir"], r"^sha256:[0-9a-f]{16}$")
        self.assertNotIn(str(self.sessions), json.dumps(report))


def _divergent_records():
    """네 소비자를 모두 건드리는 합성 레코드 묶음."""
    return [
        {"type": "event_msg",
         "payload": {"type": "token_count",
                     "info": {"total_token_usage": {"total_tokens": 5000,
                                                    "input_tokens": 3000,
                                                    "output_tokens": 2000},
                              "model_context_window": 272000}}},
        _exec("t1", "python -B scripts\\repeat_div.py", status="failed",
              exit_code=1, stderr="checkpoint verify timed out", secs=2),
        _fn_call("exec", '{"command": "Get-Content AGENTS.md"}', "c1"),
        _fn_call("exec", '{"command": "Get-Content SKILL.md"}', "c2"),
        _fn_output("doc bytes equiv-skill retry timed out", "c1"),
        {"type": "response_item",
         "payload": {"type": "custom_tool_call", "name": "shell",
                     "input": "Get-Content AGENTS.md", "call_id": "ct1"}},
        _fn_output("custom out bytes", "ct1"),
        _fn_output("orphan output", "c9"),
        _wait_call("wait", '{"cell_id":"k1"}', "w1"),
        _wait_call("wait", '{"cell_id":"k1"}', "w2"),
        _wait_call("wait_agent", "{}", "w3"),
        _mcp_item("devin_sub", "devin_sub_status"),
        _mcp_item("browser", "navigate"),
    ]


def make_divergent_fixture_dir(root):
    """선택 집합이 서로 갈리는 3-file fixture (모두 오늘 날짜 rollout).

    audit·uaw 는 mtime 최신 2개, read_stats 는 파일명 시각 최신 2개를 고른다:
      a = 파일명 12:00(최신) + mtime 최  -> rs 전용
      b = 파일명 10:00 + mtime 중간       -> 네 역할 모두
      c = 파일명 08:00(최) + mtime 최신 -> friction/tool_wait/uaw (rs 제외)
    """
    today = date.today().strftime("%Y-%m-%d")
    d = Path(root)
    d.mkdir(parents=True, exist_ok=True)
    base = time.time()
    specs = [("a", "12-00-00", base - 3000),
             ("b", "10-00-00", base - 2000),
             ("c", "08-00-00", base - 1000)]
    tail = ["{broken json", "[1,2,3]", ""]
    for suffix, hhmmss, mtime in specs:
        name = "rollout-%sT%s-%s.jsonl" % (today, hhmmss, suffix)
        path = d / name
        lines = [json.dumps(r, ensure_ascii=False)
                 for r in _divergent_records()] + tail
        path.write_text("\n".join(lines) + "\n",
                        encoding="utf-8", newline="\n")
        os.utime(path, (mtime, mtime))
    return d


def _jsonable(obj):
    """Counter/defaultdict/set 를 비교 가능한 정규형으로 내린다."""
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (set, frozenset)):
        return sorted(_jsonable(v) for v in obj)
    return obj


class SinglePassEquivalenceTest(unittest.TestCase):
    """collect_single_pass == collect_multi_pass 수치 동등성 + bench 메타."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        skill = tmp / "skillroots" / "equiv-skill"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("# equiv-skill\n",
                                      encoding="utf-8")
        old = {k: os.environ.get(k) for k in
               ("UAW_SKILL_ROOTS", "UAW_SKILL_CACHE")}
        os.environ["UAW_SKILL_ROOTS"] = str(tmp / "skillroots")
        os.environ["UAW_SKILL_CACHE"] = str(tmp / "uaw_skill_cache.json")
        try:
            cls.sessions = make_divergent_fixture_dir(tmp / "sessions")
            cls.single = audit.collect_single_pass(cls.sessions, 3, 2,
                                                 top=10)
            cls.multi = audit.collect_multi_pass(cls.sessions, 3, 2,
                                               top=10)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_friction_accumulator_equal(self):
        o1 = dict(self.single["out"])
        o2 = dict(self.multi["out"])
        o1.pop("generatedAtUtc", None)
        o2.pop("generatedAtUtc", None)
        self.assertEqual(_jsonable(o1), _jsonable(o2))

    def test_read_stats_equal(self):
        s1 = dict(self.single["stats"])
        s2 = dict(self.multi["stats"])
        w1 = dict(s1.pop("window"))
        w2 = dict(s2.pop("window"))
        w1.pop("since_utc", None)
        w2.pop("since_utc", None)
        self.assertEqual(w1, w2)
        self.assertEqual(_jsonable(s1), _jsonable(s2))

    def test_uaw_skill_friction_equal(self):
        self.assertEqual(_jsonable(self.single["uaw"]),
                         _jsonable(self.multi["uaw"]))
        self.assertEqual(self.single["uaw"]["namesSource"],
                         "env:UAW_SKILL_ROOTS")

    def test_tool_wait_equal(self):
        self.assertEqual(self.single["wait"], self.multi["wait"])
        # audit 선택 2개 파일(b,c) × 파일당 wait2+wait_agent1 = 6
        self.assertEqual(self.single["wait"]["waitBreakdown"]["totalCalls"],
                         6)

    def test_single_pass_opens_each_file_once(self):
        b1 = self.single["bench"]
        b2 = self.multi["bench"]
        self.assertEqual(b1["engine"], "single-pass")
        self.assertEqual(b2["engine"], "multi-pass")
        # union {a,b,c} = 3 회 오픈 vs multi 2*2(audit) + 2(rs) + 2(uaw) = 8
        self.assertEqual(b1["filesOpened"], 3)
        self.assertEqual(b2["filesOpened"], 8)
        self.assertEqual(b1["filesSelected"],
                         {"audit": 2, "readStats": 2, "uaw": 2})
        self.assertGreater(b1["linesScanned"], 0)
        for key in ("selectMs", "scanMs", "assembleMs", "totalMs"):
            self.assertIn(key, b1["elapsedMs"])
        self.assertLess(b1["filesOpened"], b2["filesOpened"])

    def test_build_report_has_scan_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            sessions = make_fixture_dir(tmp)
            rep = audit.build_report(sessions, 3, 24, 10, REPO)
        sp = rep["scanProfile"]
        self.assertEqual(sp["engine"], "single-pass")
        self.assertIn("filesOpened", sp)
        self.assertIn("elapsedMs", sp)
        self.assertIn("elapsedMs", rep)


class D09RegressionTest(unittest.TestCase):
    def test_skill_token_scan_matches_regex_boundaries(self):
        names = ["demo1-alpha", "alpha", "plus+skill"]
        lines = [
            b"demo1-alpha demo1-alpha",
            b"demo1-alpha-beta alpha",
            b"/demo1-alpha,plus+skill",
            "한alpha alpha_ xalpha".encode("utf-8"),
        ]
        for candidates in (names, names[:-1]):
            skill_re = audit.uaw._skill_name_re(candidates)
            regex, token_map = audit.uaw._rollout_scan_plan(candidates)
            for line in lines:
                with self.subTest(line=line, candidates=candidates):
                    expected = {}
                    for match in skill_re.finditer(line):
                        key = match.group(0).decode("utf-8", "replace")
                        expected[key] = expected.get(key, 0) + 1
                    evidence = audit.uaw._RolloutEvidence(candidates, regex, token_map)
                    evidence.feed(line, None)
                    self.assertEqual(evidence.finish()["mentions"], expected)

    def test_task_success_rate_uses_unique_paired_tasks(self):
        def task_event(kind, turn):
            return {"type": "event_msg",
                    "payload": {"type": kind, "turn_id": turn,
                                "root_turn_id": turn}}

        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().strftime("%Y-%m-%d")
            _write_rollout(Path(tmp), "rollout-%sT09-30-00-d09.jsonl" % today, [
                task_event("task_complete", "tail-only"),
                task_event("task_started", "done"),
                task_event("task_started", "done"),
                task_event("task_complete", "done"),
                task_event("task_complete", "done"),
                task_event("task_complete", "inverted"),
                task_event("task_started", "inverted"),
                task_event("task_started", "unfinished"),
            ])
            report = audit.build_report(Path(tmp), days=3, max_files=24,
                                        top=10, repo_root=REPO)
        amp = report["solAmplification"]
        success = amp["detail"]["success"]
        self.assertGreaterEqual(amp["task_success_rate"], 0.0)
        self.assertLessEqual(amp["task_success_rate"], 1.0)
        self.assertAlmostEqual(amp["task_success_rate"], 0.6667)
        self.assertEqual(success["tasksStarted"], 4)
        self.assertEqual(success["tasksCompleted"], 4)
        self.assertEqual(success["uniqueTasksStarted"], 3)
        self.assertEqual(success["uniqueTasksCompleted"], 2)
        self.assertEqual(success["duplicateTaskStarts"], 1)
        self.assertEqual(success["duplicateTaskCompletes"], 1)
        self.assertEqual(success["unpairedTaskCompletions"], 1)

    def test_report_exposes_desktop_projection_and_path_scopes(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().strftime("%Y-%m-%d")
            _write_rollout(Path(tmp), "rollout-%sT10-00-00-proj.jsonl" % today, [
                _exec("p1", "python -B scripts/nonexistent_demo_script.py --flag"),
                _mcp_item("devin_sub", "devin_sub_status", status="completed"),
            ])
            rep = audit.build_report(Path(tmp), days=3, max_files=24, top=10, repo_root=REPO)
        proj = rep["desktopProjection"]
        self.assertEqual(proj["files"], 1)
        self.assertEqual(proj["commandRecords"]["recorded"], 1)
        self.assertEqual(proj["commandRecords"]["completed"], 1)
        self.assertEqual(proj["mcpToolRecords"]["recorded"], 1)
        self.assertEqual(rep["pathScopes"]["repoMissing"], 1)
        self.assertIn("scripts/nonexistent_demo_script.py", rep["missingScripts"])

    def test_project_cwd_isolation_filters_all_three_collectors(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().strftime("%Y-%m-%d")
            d = Path(tmp)
            _write_rollout(d, f"rollout-{today}T10-00-00-demo1.jsonl", [
                {"type": "session_meta", "payload": {"cwd": str(REPO)}},
                _exec("p1", "python -B scripts/dot_tool_pick.py --table"),
                _exec("p2", "Get-Content AGENTS.md", stdout="ok"),
            ])
            _write_rollout(d, f"rollout-{today}T10-05-00-other.jsonl", [
                {"type": "session_meta", "payload": {"cwd": r"C:\other-project\unrelated"}},
                _exec("p1", "python -B scripts/other_unrelated_script.py"),
                _exec("p2", "Get-Content AGENTS.md", stdout="other"),
            ])
            rep = audit.build_report(d, days=3, max_files=24, top=10, repo_root=REPO,
                                     project_cwd=str(REPO))
            self.assertTrue(rep["scopeIsolation"]["enabled"])
            self.assertEqual(rep["scopeIsolation"]["mode"], "header_session_meta_cwd")
            self.assertEqual(rep["window"]["filesSelected"], 1)
            self.assertEqual(rep["coverage"]["selected_files"], 1)
            self.assertEqual(rep["scanProfile"]["filesSelected"],
                             {"audit": 1, "readStats": 1, "uaw": 1})
            scripts_seen = [r["script"] for r in rep["topRepeatedScripts"]]
            self.assertIn("scripts/dot_tool_pick.py", scripts_seen)
            self.assertNotIn("scripts/other_unrelated_script.py", scripts_seen)

    def test_project_sample_is_shared_when_name_and_mtime_disagree(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().isoformat()
            for hour, age, cwd in [(22, 0, REPO.parent), (21, 60, REPO), (10, 5, REPO)]:
                path = _write_rollout(tmp, f"rollout-{today}T{hour}-00-00-demo.jsonl", [
                    {"type": "session_meta", "payload": {"cwd": str(cwd)}},
                    _exec("p", f"python -B scripts/sample{hour}.py"),
                ])
                stamp = time.time() - age
                os.utime(path, (stamp, stamp))
            report = audit.build_report(Path(tmp), 3, 1, 10, project_cwd=str(REPO))
            self.assertEqual(report["coverage"]["observed_files"], 1)
            self.assertEqual(report["scanProfile"]["filesSelected"],
                             {"audit": 1, "readStats": 1, "uaw": 1})
            self.assertEqual([r["script"] for r in report["topRepeatedScripts"]],
                             ["scripts/sample10.py"])

    def test_explicit_sample_still_honors_scope_and_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = [_write_rollout(tmp, f"rollout-{date.today()}T10-00-0{i}-demo.jsonl", [
                {"type": "session_meta", "payload": {"cwd": str(cwd)}},
                _exec("p", f"python -B scripts/sample{i}.py"),
            ]) for i, cwd in enumerate([REPO.parent, REPO, REPO])]
            ctx = audit.collect_single_pass(tmp, 3, 1, files, project_cwd=str(REPO))
            self.assertEqual(ctx["coverage"]["observed_files"], 1)
            self.assertEqual(list(ctx["out"]["sessions"]), [files[1].name])

    def test_project_cwd_normalization_blocks_dotdot_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().strftime("%Y-%m-%d")
            d = Path(tmp)
            _write_rollout(d, f"rollout-{today}T10-10-00-escape.jsonl", [
                {"type": "session_meta", "payload": {"cwd": r"C:\demo\src\..\other"}},
                _exec("p1", "python -B scripts/escape.py"),
            ])
            target = d / f"rollout-{today}T10-10-00-escape.jsonl"
            self.assertFalse(audit._matches_project_cwd(target, audit._normalize_project_cwd(r"C:\demo\src")))
            self.assertTrue(audit._matches_project_cwd(target, audit._normalize_project_cwd(r"C:\demo\other")))


if __name__ == "__main__":
    unittest.main()
