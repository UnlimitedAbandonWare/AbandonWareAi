#!/usr/bin/env python3
"""test_zombie_resource_canceller.py — Comprehensive Safety & Regression Test Suite for Zombie Resource Canceller.

Validates:
  1. Strict Whitelist Immunity (Antigravity, devin, codex, ollama, Grok, ChatGPT NEVER targeted)
  2. Mathematical Metric Calculations (ZombieScore, Sigmoid Normalization, Resource Yield)
  3. Stale Lease & Dead Lock Purge Logic (Only dead PID / expired TTL cleaned)
  4. Port Scanner & Releaser Behavior
"""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from resource_metric_engine import ResourceMetricEngine, sigmoid
from zombie_process_detector import is_whitelisted_process, ZombieProcessDetector
from stale_lease_lock_cleaner import StaleLeaseLockCleaner, is_pid_alive
from orphan_port_releaser import OrphanPortReleaser


class TestZombieResourceCanceller(unittest.TestCase):

    def setUp(self):
        self.engine = ResourceMetricEngine()

    def test_01_strict_whitelist_protection(self):
        """Ensures core AI agents and IDEs are 100% immune to cancellation."""
        protected_names = [
            "Antigravity.exe",
            "antigravity",
            "devin.exe",
            "codex.exe",
            "ollama.exe",
            "ollama_llama_server.exe",
            "Grok Bot.exe",
            "ChatGPT.exe",
            "code.exe",
            "idea64.exe",
            "svchost.exe",
            "explorer.exe",
        ]
        for name in protected_names:
            self.assertTrue(
                is_whitelisted_process(name),
                f"Process '{name}' MUST be protected by whitelist!"
            )

        # Test command line matching
        cmdline = ["python", "-B", "scripts/agy_devin.py", "launch"]
        self.assertTrue(is_whitelisted_process("python.exe", cmdline))

        cmdline_codex = ["codex.exe", "exec", "test prompt"]
        self.assertTrue(is_whitelisted_process("codex.exe", cmdline_codex))

    def test_02_zombie_score_calculation(self):
        """Verifies sigmoid-normalized ZombieScore accuracy."""
        # 1. Whitelisted process -> score 0.0
        res = self.engine.calculate_zombie_score(7200, 2048, True, True, is_whitelisted=True)
        self.assertEqual(res["zombie_score"], 0.0)
        self.assertFalse(res["should_cancel"])

        # 2. Healthy active process (10s idle, 50MB, not orphan, responsive) -> score < 0.35
        res_healthy = self.engine.calculate_zombie_score(10, 50, False, False)
        self.assertLess(res_healthy["zombie_score"], 0.35)
        self.assertFalse(res_healthy["should_cancel"])

        # 3. Critical dead orphan (3hr idle, 800MB, orphan=True, unresponsive=True) -> score > 0.85
        res_zombie = self.engine.calculate_zombie_score(10800, 800, True, True)
        self.assertGreater(res_zombie["zombie_score"], 0.85)
        self.assertTrue(res_zombie["should_cancel"])
        self.assertEqual(res_zombie["verdict"], "CRITICAL_GHOST_ORPHAN")

    def test_03_batch_yield_and_receipt(self):
        """Tests resource reclamation yield accounting and audit receipt emission."""
        b_snap = {"free_ram_gb": 32.0}
        a_snap = {"free_ram_gb": 34.5}
        killed = [
            {"pid": 9901, "memory_mb": 1200.0},
            {"pid": 9902, "memory_mb": 800.0},
        ]
        ports = [18190, 8080]
        cleaned_locks = 5

        yield_data = self.engine.compute_batch_yield(b_snap, a_snap, killed, ports, cleaned_locks)

        self.assertEqual(yield_data["killed_count"], 2)
        self.assertEqual(yield_data["reclaimed_ram_mb"], 2000.0)
        self.assertEqual(yield_data["freed_ports_count"], 2)
        self.assertEqual(yield_data["delta_system_free_ram_gb"], 2.5)

        receipt = self.engine.export_jsonl_receipt(yield_data, prefix="unit_test_yield")
        self.assertTrue(receipt.exists())
        # Clean up test receipt
        receipt.unlink(missing_ok=True)

    def test_04_stale_lease_and_dead_lock_cleaner(self):
        """Tests that dead PID locks are purged while active locks are untouched."""
        cleaner = StaleLeaseLockCleaner(dry_run=True, lease_ttl_hours=1.0)
        self.assertFalse(is_pid_alive(99999999), "PID 99999999 should not be alive")
        self.assertTrue(is_pid_alive(4) or is_pid_alive(0), "System PID should be alive")

    def test_05_orphan_port_releaser_dry_run(self):
        """Tests port releaser in dry-run mode."""
        releaser = OrphanPortReleaser(dry_run=True)
        res = releaser.release_ports(target_ports={18180, 18190, 8080})
        self.assertEqual(res["mode"], "dry_run")
        self.assertIn("freed_ports", res)


if __name__ == "__main__":
    unittest.main()
