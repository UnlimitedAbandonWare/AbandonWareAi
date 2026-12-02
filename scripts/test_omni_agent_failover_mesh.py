#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_omni_agent_failover_mesh.py — Tests for Omni-Agent Resilience & Failover Mesh."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from omni_agent_failover_mesh import OmniAgentMesh, FAILOVER_MATRIX, AGENTS


class TestOmniAgentFailoverMesh(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.ledger_path = Path(self.temp_dir.name) / "test_ledger.json"
        self.mesh = OmniAgentMesh(ledger_path=self.ledger_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_initial_ledger_structure(self):
        status = self.mesh.get_status()
        self.assertEqual(status["activeCount"], 0)
        self.assertEqual(status["completedCount"], 0)
        for agent in AGENTS:
            self.assertIn(agent, status["agents"])
            self.assertEqual(status["agents"][agent]["status"], "HEALTHY")

    def test_routing_matrix_resolution(self):
        # Codex with NEEDS_SHELL -> Devin
        target = self.mesh.resolve_target_agent("codex", "NEEDS_SHELL")
        self.assertEqual(target, "devin")

        # Codex with SEMANTIC_DEADLOCK -> Antigravity
        target = self.mesh.resolve_target_agent("codex", "SEMANTIC_DEADLOCK")
        self.assertEqual(target, "antigravity")

        # Devin with PROMPT_STALL -> Antigravity
        target = self.mesh.resolve_target_agent("devin", "PROMPT_STALL")
        self.assertEqual(target, "antigravity")

        # Devin with DIFF_LOOP -> Codex
        target = self.mesh.resolve_target_agent("devin", "DIFF_LOOP")
        self.assertEqual(target, "codex")

        # GrokBot with NEEDS_SHELL -> Devin
        target = self.mesh.resolve_target_agent("grokbot", "NEEDS_SHELL")
        self.assertEqual(target, "devin")

    def test_incident_recording_and_packet_creation(self):
        self.mesh.record_incident("codex", "RATE_LIMIT", "429 Too Many Requests")
        status = self.mesh.get_status()
        self.assertEqual(status["agents"]["codex"]["status"], "DEGRADED")
        self.assertEqual(status["agents"]["codex"]["incidents"], 1)

        packet = self.mesh.create_failover_packet(
            from_agent="codex",
            to_agent="devin",
            topic="test-recovery",
            goal="Fix failing unit test after Codex rate limit",
            signature="RATE_LIMIT",
            files=["src/main/foo.py"],
            error_snippet="HTTP 429",
        )
        self.assertEqual(packet["fromAgent"], "codex")
        self.assertEqual(packet["toAgent"], "devin")
        self.assertEqual(packet["status"], "QUEUED")

        # Verify ledger updated
        status = self.mesh.get_status()
        self.assertEqual(status["activeCount"], 1)
        self.assertEqual(status["activeFailovers"][0]["taskId"], packet["taskId"])

    def test_antigravity_dossier_synthesis(self):
        dossier = self.mesh.synthesize_antigravity_dossier(
            task_id="test-123",
            goal="Resolve subtle memory deadlock",
            error_text="Fatal error: deadlock detected at lock.acquire()",
            files=["scripts/agy_devin.py"],
            hypothesis="Deadlock caused by missing non-blocking timeout on flock",
        )
        self.assertTrue(dossier.is_file())
        text = dossier.read_text(encoding="utf-8")
        self.assertIn("Antigravity Deep Recovery Dossier", text)
        self.assertIn("deadlock detected", text)
        self.assertIn("scripts/agy_devin.py", text)
        # Clean up
        dossier.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
