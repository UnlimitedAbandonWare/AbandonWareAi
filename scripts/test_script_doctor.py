"""Startup-cost and CLI JSON tests for scripts/script_doctor.py (pytk D14).

Stdlib unittest only. Verifies lazy heavy imports (script_mask /
scripts_inventory stay out of sys.modules on bare import), that --help
still works, and that --json/--json-stdout output parses via json.loads.
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "script_doctor.py"
SCRIPTS_DIR = ROOT / "scripts"


def run_py(args, timeout=120):
    return subprocess.run(
        [sys.executable, "-B"] + args,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(ROOT), timeout=timeout, check=False,
    )


class StartupCostTests(unittest.TestCase):
    def test_import_does_not_load_heavy_siblings(self):
        code = (
            "import sys;sys.path.insert(0,r'%s');"
            "import script_doctor;"
            "print('script_mask' in sys.modules, 'scripts_inventory' in sys.modules)"
        ) % SCRIPTS_DIR
        out = run_py(["-c", code])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "False False", out.stdout)

    def test_help_still_works(self):
        out = run_py([str(SCRIPT), "--help"])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("--json", out.stdout)


class JsonOutputTests(unittest.TestCase):
    def test_fast_json_stdout_parses(self):
        out = run_py([str(SCRIPT), "--fast", "--json-stdout"])
        self.assertIn(out.returncode, (0, 1), out.stderr[:300])
        payload = json.loads(out.stdout)
        self.assertEqual(payload.get("schemaVersion"), "awx.script-doctor.v1")

    def test_fast_json_file_parses(self):
        target = ROOT / "var" / "diagnostics" / "d14_test_report.json"
        try:
            out = run_py([str(SCRIPT), "--fast", "--json", str(target)])
            self.assertIn(out.returncode, (0, 1), out.stderr[:300])
            payload = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(payload.get("schemaVersion"), "awx.script-doctor.v1")
        finally:
            target.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
