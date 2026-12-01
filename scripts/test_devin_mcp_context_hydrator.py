#!/usr/bin/env python3
"""test_devin_mcp_context_hydrator.py — High Agent & MCP Context Hydrator 단위 테스트."""
import json
import tempfile
import unittest
from pathlib import Path

from scripts.devin_mcp_context_hydrator import (
    get_high_agent_memory,
    hydrate_context_packet,
    audit_session_omissions,
    handle_mcp_request,
)
from scripts.devin_memory_leak_analyzer import (
    analyze_brief_retention,
    scan_session_omissions,
)


class TestDevinMcpContextHydrator(unittest.TestCase):
    def test_get_high_agent_memory(self):
        mem = get_high_agent_memory(max_lines=15)
        self.assertEqual(mem["status"], "ready")
        self.assertIn("L0", mem["l0_l5_rules"])
        self.assertTrue(len(mem["forbidden_rules"]) >= 5)

    def test_hydrate_context_packet(self):
        pkt = hydrate_context_packet(
            topic="test-topic",
            targets=["scripts/test.py", "docs/test.md"],
            goal="Verify MCP memory reload functionality",
        )
        self.assertEqual(pkt["schema"], "high-agent-mcp-context-hydration.v1")
        self.assertEqual(pkt["topic"], "test-topic")
        self.assertIn("[HIGH-AGENT-CONTEXT-HYDRATION]", pkt["hydration_prompt"])
        self.assertIn("scripts/test.py", pkt["hydration_prompt"])

    def test_audit_session_omissions(self):
        with tempfile.NamedTemporaryFile("w+", suffix=".md", delete=False, encoding="utf-8") as f:
            f.write("# REPORT\nTargets: scripts/test.py modified\nLive 18180 verified exit=0 PASS\n")
            temp_path = Path(f.name)

        try:
            aud = audit_session_omissions(temp_path, expected_targets=["scripts/test.py"])
            self.assertTrue(aud["passed"])
            self.assertEqual(len(aud["omissions"]), 0)

            # Test failure case
            aud_fail = audit_session_omissions(temp_path, expected_targets=["scripts/missing_file.py"])
            self.assertFalse(aud_fail["passed"])
            self.assertTrue(any("missing_file" in om for om in aud_fail["omissions"]))
        finally:
            if temp_path.exists():
                temp_path.unlink()

    def test_mcp_rpc_dispatch(self):
        req_list = {"method": "tools/list", "params": {}}
        res_list = handle_mcp_request(req_list)
        self.assertIn("tools", res_list)
        self.assertEqual(len(res_list["tools"]), 2)

        req_call = {
            "method": "tools/call",
            "params": {
                "name": "high_agent_memory_reload",
                "arguments": {"max_lines": 5},
            },
        }
        res_call = handle_mcp_request(req_call)
        self.assertIn("content", res_call)

    def test_brief_retention_analyzer(self):
        sample_brief = (
            "@SKILL.md @demo1-vibe-max-agency\n"
            "[ANTI-STOP] Proceed\n"
            "Project Root: C:\\AbandonWare\\demo-1\\demo-1\\src\n"
            "## 수용 조건 (Acceptance)\n"
            "- A1: exit=0\n"
            "## 절대 금지\n"
            "- No git push\n"
        )
        ret = analyze_brief_retention(sample_brief)
        self.assertEqual(ret["retention_score"], 1.0)
        self.assertFalse(ret["needs_reload"])


if __name__ == "__main__":
    unittest.main()
