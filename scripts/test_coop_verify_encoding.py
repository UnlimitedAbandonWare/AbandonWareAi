"""Exercise the real CLI before argparse, with Windows output encoding forced."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


class CoopEncodingTest(unittest.TestCase):
    def test_cp949_help_preserves_unicode_in_utf8(self):
        root = Path(__file__).resolve().parents[1]
        process = subprocess.run(
            [sys.executable, "-B", str(root / "scripts/coop_verify.py"), "--help"],
            cwd=root, capture_output=True,
            env={**os.environ, "PYTHONIOENCODING": "cp949"}, timeout=15)
        self.assertEqual(0, process.returncode)
        output = process.stdout.decode("utf-8", errors="strict")
        self.assertIn("cooperative deferred-verification", output)
        self.assertIn("—", output)
        self.assertNotIn(b"UnicodeEncodeError", process.stderr)


if __name__ == "__main__":
    unittest.main()
