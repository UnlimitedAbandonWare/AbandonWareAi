import ast
import codecs
import subprocess
import sys
import unittest
from pathlib import Path


CANARY = Path(__file__).with_name("grok_cadence_managed_canary.py")


class GrokCadenceCanaryTests(unittest.TestCase):
    def test_file_has_zero_bom_and_plain_utf8_ast_parse_succeeds(self):
        raw = CANARY.read_bytes()
        self.assertFalse(raw.startswith(codecs.BOM_UTF8))
        text = CANARY.read_text(encoding="utf-8")
        self.assertNotIn("\ufeff", text)
        ast.parse(text, filename=str(CANARY))

    def test_direct_execution_succeeds(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(CANARY)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("CADENCE_NATIVE_CANARY", proc.stdout)


if __name__ == "__main__":
    unittest.main()
