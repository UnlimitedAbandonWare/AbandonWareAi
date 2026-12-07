#!/usr/bin/env python3
"""test_agent_tool_find.py — Unit tests for agent_tool_find.py.

Verifies:
1. Natural-language queries route to the right catalog tool (5 named tools)
2. --for <agent> tailors the emitted command line
3. --text prints exactly one command line
4. --verify exits 0 when every catalog path + the index doc exist
5. No-match queries fall back to dot_tool_pick.py with toolId=None
6. --list covers every catalog entry
"""
from __future__ import annotations

import io
import json
import shlex
from contextlib import redirect_stdout
from unittest import mock
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "agent_tool_find.py"

sys.path.insert(0, str(ROOT / "scripts"))
import agent_tool_find as atf


def _run(*cli):
    # [WHY] 자식은 UTF-8을 쓰는데 Windows 기본 text=True는 cp949로 디코드해
    # 깨진다 — 명시 인코딩 + replace로 안전하게 받는다.
    return subprocess.run([sys.executable, "-B", str(SCRIPT), *cli],
                          capture_output=True, encoding="utf-8",
                          errors="replace", check=False)


class TestQueryRouting(unittest.TestCase):
    def test_port_query_routes_to_proc_inspect(self):
        r = atf.find(ROOT, "포트 18180 누가 점유하고 있어")
        self.assertEqual(r["toolId"], "proc-inspect")
        self.assertIn("agent_proc_inspect.py", r["command"])

    def test_db_rows_query_routes_to_db_inspect(self):
        r = atf.find(ROOT, "lmsdb rows 확인하고 db lock 상태 봐줘")
        self.assertEqual(r["toolId"], "db-inspect")

    def test_hourly_digest_routes_to_tick_digest(self):
        r = atf.find(ROOT, "grokbot hourly tick digest 돌려")
        self.assertEqual(r["toolId"], "tick-digest")

    def test_gpu_model_routes_to_hermes(self):
        r = atf.find(ROOT, "3090 OOM 나서 hermes 모델 교체하고 싶어")
        self.assertEqual(r["toolId"], "hermes-switch")

    def test_shared_memory_routes_to_memsync(self):
        r = atf.find(ROOT, "공유 메모리에 note 하나 남겨줘")
        self.assertEqual(r["toolId"], "memsync")

    def test_blocked_recovery_routes_to_recovery_status(self):
        r = atf.find(ROOT, "lease conflict로 막혔는데 다음 액션 알려줘")
        self.assertIn(r["toolId"], ("recovery-status", "worker-registry"))

    def test_vector_checkpoint_routing(self):
        r = atf.find(ROOT, "벡터 체크포인트 영수증 진단")
        self.assertEqual(r["toolId"], "vector-checkpoint")
        self.assertIn("check_vector_checkpoint_receipt.py", r["command"])

    def test_router_consistency_routing(self):
        r = atf.find(ROOT, "라우터 복잡도 일관성 프로브")
        self.assertEqual(r["toolId"], "router-consistency")
        self.assertIn("probe_front_router_consistency.py", r["command"])

    def test_common_verifier_routing(self):
        r = atf.find(ROOT, "공통 검증기로 pass 검증")
        self.assertEqual(r["toolId"], "common-verifier")
        self.assertIn("common_verifier.py", r["command"])

    def test_devin_runner_routing(self):
        r = atf.find(ROOT, "데빈 러너 상태랑 슬롯 확인")
        self.assertEqual(r["toolId"], "devin-runner")
        self.assertIn("devin_runner.py", r["command"])

    def test_unknown_query_falls_back(self):
        r = atf.find(ROOT, "quantum banana teleport")
        self.assertIsNone(r["toolId"])
        self.assertIn("dot_tool_pick.py", r["command"])
        self.assertEqual(r["executionStatus"], "NOT_RUN")


class TestAgentTailoring(unittest.TestCase):
    def test_for_grok_uses_md_variant(self):
        r = atf.find(ROOT, "who owns port 18180", agent="grok")
        self.assertEqual(r["toolId"], "proc-inspect")
        self.assertIn("--md", r["command"])

    def test_for_devin_returns_command(self):
        r = atf.find(ROOT, "db 상태 확인", agent="devin")
        self.assertEqual(r["toolId"], "db-inspect")
        self.assertTrue(r["command"].startswith("python -B scripts/"))

    def test_for_agy_prefers_readonly(self):
        r = atf.find(ROOT, "hermes 모델 바꾸기 전에 상태", agent="agy")
        self.assertEqual(r["toolId"], "hermes-switch")
        self.assertIn("status", r["command"])
        self.assertNotIn("switch", r["command"].split("hermes_model_switch.py")[1])

    def test_agy_primer_command_uses_current_policy_in_compact_markdown(self):
        from grokbot_memory_primer import main as build_primer

        result = atf.find(ROOT, "memory primer", agent="agy")
        self.assertEqual(result["toolId"], "memory-primer")
        command = shlex.split(result["command"])
        self.assertIn("--antigravity", command)
        self.assertNotIn("--quiet", command)
        for client in ("grok", "devin", "codex"):
            other = atf.find(ROOT, "memory primer", agent=client)
            self.assertNotIn("--antigravity", other["command"])

        old_guidance = "Retain Neon (including High or Extra / xhigh) for explicit selection"
        episodes = {
            "briefs": [],
            "sessions": [],
            "experience": [
                {"taskId": "old", "commit": "abc", "followUp": old_guidance},
                {"taskId": "current", "commit": "def", "followUp": "Verify exact run IDs"},
                {"taskId": "db", "commit": "ghi", "followUp": "Use Neon Postgres"},
            ],
        }
        self.assertIn("text", command)
        with mock.patch("grokbot_memory_primer.tier2_episodic", return_value=episodes), mock.patch(
            "grokbot_memory_primer.tier1_working",
            return_value={"leases": [], "journals": [], "gitDirty": 0},
        ):
            full = io.StringIO()
            with redirect_stdout(full):
                self.assertEqual(build_primer(command[3:] + ["--skip-git"]), 0)
            self.assertNotIn("Retain Neon", full.getvalue())
            self.assertIn("Use Neon Postgres", full.getvalue())
            compact = io.StringIO()
            with redirect_stdout(compact):
                self.assertEqual(
                    build_primer(command[3:] + ["--format", "markdown", "--max-chars", "640", "--skip-git"]), 0,
                )
            self.assertLessEqual(len(compact.getvalue().strip()), 640)
            self.assertNotIn("Retain Neon", compact.getvalue())
            self.assertIn('T3 Guards', compact.getvalue())
            self.assertIn("Verify exact run IDs", compact.getvalue())
            self.assertIn("carbon-primary-commander-correction", compact.getvalue())

    def test_agent_commands_map_complete(self):
        r = atf.find(ROOT, "tick digest", agent="codex")
        self.assertEqual(set(r["agentCommands"]), {"grok", "devin", "codex", "agy"})

    def test_invalid_agent_falls_back_to_default(self):
        r = atf.find(ROOT, "포트 확인", agent="nobody")
        self.assertIsNone(r["agent"])
        self.assertIn("agent_proc_inspect.py", r["command"])


class TestCli(unittest.TestCase):
    def test_cli_json_pick(self):
        proc = _run("포트 누가 잡음")
        self.assertEqual(proc.returncode, 0)
        data = json.loads(proc.stdout)
        self.assertEqual(data["toolId"], "proc-inspect")

    def test_cli_for_text_one_line(self):
        proc = _run("db rows", "--for", "devin", "--text")
        self.assertEqual(proc.returncode, 0)
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1)
        self.assertIn("agent_db_inspect.py", lines[0])

    def test_cli_verify_all_present(self):
        proc = _run("--verify")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("ALL_PRESENT", proc.stdout)

    def test_cli_list_covers_catalog(self):
        proc = _run("--list")
        self.assertEqual(proc.returncode, 0)
        for entry in atf.TOOLS:
            self.assertIn(entry["id"], proc.stdout)

    def test_cli_devin_guide(self):
        proc = _run("--devin-guide")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("DEVIN_ALGORITHM_TOOLS_GUIDE", proc.stdout)

    def test_cli_no_query_is_usage_error(self):
        proc = _run()
        self.assertEqual(proc.returncode, 2)


class TestCatalogIntegrity(unittest.TestCase):
    def test_all_catalog_paths_exist(self):
        for entry in atf.TOOLS:
            self.assertTrue((ROOT / entry["path"]).is_file(), entry["path"])

    def test_every_entry_has_all_agent_commands(self):
        for entry in atf.TOOLS:
            for agent in ("default", *atf.AGENTS):
                self.assertTrue(atf._agent_cmd(entry, agent),
                                "%s missing %s cmd" % (entry["id"], agent))

    def test_index_doc_exists(self):
        self.assertTrue(
            (ROOT / "docs/agent-tooling/MULTI_AGENT_TOOLS_INDEX.md").is_file())


if __name__ == "__main__":
    unittest.main()
