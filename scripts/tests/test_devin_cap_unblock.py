#!/usr/bin/env python3
"""test_devin_cap_unblock.py — Unit test for devin_cap_unblock module."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import scripts.devin_cap_unblock as dcu


class TestDevinCapUnblock(unittest.TestCase):
    def test_dry_run(self):
        with mock.patch("sys.argv", ["devin_cap_unblock.py", "--dry-run"]):
            self.assertEqual(dcu.main(), 0)

    def test_unblock_dispatch_config(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "dispatch.config.json"
            cfg.write_text(json.dumps({
                "maxConcurrent": 40,
                "perOwnerMax": 2,
                "startStaggerSec": 20,
                "maxStartsPerTick": 4
            }), encoding="utf-8")

            with mock.patch.object(dcu, "DISPATCH_CONFIG", cfg):
                res = dcu.unblock_dispatch_config(target_cap=60, per_owner_max=30)
                self.assertEqual(res["maxConcurrent"], 60)
                self.assertEqual(res["perOwnerMax"], 30)
                self.assertEqual(res["startStaggerSec"], 3)
                self.assertEqual(res["maxStartsPerTick"], 20)
                self.assertIn("agy", res["perOwnerMaxOverrides"])
                self.assertGreaterEqual(res["perOwnerMaxOverrides"]["agy"], 30)

    def test_unblock_dispatch_ps1(self):
        with tempfile.TemporaryDirectory() as td:
            ps1 = Path(td) / "devin_dispatch.ps1"
            sample_ps1 = """
$MaxConcurrent = [Math]::Max(1, [Math]::Min(40, $MaxConcurrent))  # clamp 40
            """
            ps1.write_text(sample_ps1, encoding="utf-8")

            with mock.patch.object(dcu, "DISPATCH_PS1", ps1):
                ok = dcu.unblock_dispatch_ps1(clamp_ceiling=100)
                self.assertTrue(ok)
                modified = ps1.read_text(encoding="utf-8")
                self.assertIn("[Math]::Min(100, $MaxConcurrent)", modified)


if __name__ == "__main__":
    unittest.main()
