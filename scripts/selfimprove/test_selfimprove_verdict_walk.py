"""Long-path walk regression: evidence deeper than legacy MAX_PATH stays readable."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from selfimprove.common import walk_files
from selfimprove.verdict import verdict


def _unc(path):
    return "\\\\?\\" + str(Path(path).absolute()) if os.name == "nt" else str(path)


def _deep_dir(base, leaf):
    current = Path(base)
    for index in range(4):
        current = current / ("d" * 55 + str(index))
    target = current / leaf
    if len(str(target.absolute())) <= 260 and os.name == "nt":
        raise unittest.SkipTest("fixture did not exceed legacy MAX_PATH")
    os.makedirs(_unc(target), exist_ok=True)
    return target


class TestVerdictWalkLongPath(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = Path(self.tmp).resolve()
        self.output = self.root / "var/selfimprove"
        self.output.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(_unc(self.tmp), ignore_errors=True)

    def test_walk_files_reaches_deep_evidence(self):
        deep = _deep_dir(self.root / "data/agent-handoff/deep-session", "leaf")
        Path(_unc(deep / "STATUS.md")).write_text("A1: PASS\n", encoding="utf-8")
        diagnostics = {"unreadable": 0, "partial": False}
        found = list(walk_files(self.root / "data/agent-handoff", {"STATUS.md"}, diagnostics))
        self.assertEqual(0, diagnostics["unreadable"])
        self.assertNotIn("walk:FileNotFoundError", diagnostics.get("error_classes", {}))
        self.assertIn("STATUS.md", {path.name for path in found})
        self.assertTrue(any("deep-session" in str(path) for path in found), found)

    def test_verdict_reads_deep_receipt(self):
        deep = _deep_dir(self.root / "data/agent-handoff/deep-receipt", "leaf")
        receipt = {"exitCode": 0, "status": "passed", "verificationExitCode": 0}
        Path(_unc(deep / "run.json")).write_text(json.dumps(receipt), encoding="utf-8")
        result = verdict(self.root, self.output, days=30)
        self.assertNotIn("walk:FileNotFoundError", result.get("error_classes", {}))
        sessions = {session["session"] for session in result["sessions"]}
        self.assertTrue(any("deep-receipt" in name for name in sessions), sessions)


if __name__ == "__main__":
    unittest.main()
