#!/usr/bin/env python3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scripts.grok_telegram_vibe as gtv

class TestGrokTelegramVibe(unittest.TestCase):
    def test_check_status(self):
        st = gtv.check_status()
        self.assertIn("status", st)
        self.assertEqual(st["status"], "ok")

if __name__ == "__main__":
    unittest.main()
