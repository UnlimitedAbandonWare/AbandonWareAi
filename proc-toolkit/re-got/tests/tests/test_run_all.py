"""Behavior checks for discovery, strict verdict checks and failure aggregation."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock


LANE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("re_got_integration", LANE / "run_all.py")
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)
TABLE = "## Expected end-to-end verdicts (attempt 0, max_retry 1)\n" \
        "crash -> PROMOTE(3); zombie -> PROMOTE(3); timeout -> RETRY(2); " \
        "permission -> ABANDON(4); schema -> RETRY(2).\n"


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="self-test-", dir=LANE)
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)

    def file(self, relative, text=""):
        path = self.base / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_discovers_both_depths_once_and_excludes_others(self):
        self.file("one/tests/test_alpha.py")
        self.file("one/tests/test_beta.py")
        self.file("two/sub/tests/test_alpha.py")
        self.file("test_root.py")
        self.file("three/sub/deep/tests/test_alpha.py")
        self.file("empty/tests/helper.py")
        self.assertEqual([p.relative_to(self.base).as_posix()
                          for p in runner.discover_folders(self.base)],
                         ["one/tests", "two/sub/tests"])

    def test_table_is_loaded_from_contract(self):
        table = runner.expectations(self.file("CONTRACT.md", TABLE))
        self.assertEqual(table, {"crash": {"verdict": "PROMOTE", "exit": 3},
                                 "zombie": {"verdict": "PROMOTE", "exit": 3},
                                 "timeout": {"verdict": "RETRY", "exit": 2},
                                 "permission": {"verdict": "ABANDON", "exit": 4},
                                 "schema": {"verdict": "RETRY", "exit": 2}})

    def test_incomplete_or_duplicate_contract_is_an_error(self):
        for text in (TABLE.replace("schema -> RETRY(2)", ""), TABLE + "schema -> RETRY(2)", ""):
            with self.subTest(text=text), self.assertRaises(ValueError):
                runner.expectations(self.file("CONTRACT.md", text))

    def payload(self):
        return {"run_id": "check", "verdict": "PROMOTE", "exit": 3,
                "probes": {name: {} for name in runner.PROBES}, "rag_hits": 0,
                "breadcrumb": {"compacted": False}, "next_spec": None}

    def test_valid_case_requires_both_exit_channels_and_artifact(self):
        expected = {"verdict": "PROMOTE", "exit": 3}
        self.assertEqual(runner.validate_case(self.payload(), expected, 3, "check", True), [])
        changes = [(None, 3, True), ({**self.payload(), "verdict": "PASS"}, 3, True),
                   ({**self.payload(), "exit": 0}, 3, True), (self.payload(), 0, True),
                   (self.payload(), 3, False), ({**self.payload(), "extra": 1}, 3, True),
                   ({**self.payload(), "probes": {}}, 3, True),
                   ({**self.payload(), "run_id": "wrong"}, 3, True)]
        for payload, code, report in changes:
            with self.subTest(payload=payload, code=code, report=report):
                self.assertTrue(runner.validate_case(payload, expected, code, "check", report))

    def test_missing_keys_and_boolean_exit_do_not_pass(self):
        payload = self.payload()
        del payload["next_spec"]
        self.assertTrue(runner.validate_case(payload, {"verdict": "PROMOTE", "exit": 3}, 3, "check", True))
        payload = {**self.payload(), "verdict": "PASS", "exit": False}
        self.assertTrue(runner.validate_case(payload, {"verdict": "PASS", "exit": 0}, 0, "check", True))

    def synthetic_run(self, fail=False, skip=False):
        self.file("root/_contract/CONTRACT.md", TABLE)
        self.file("root/a/tests/test_same.py", "import unittest, subprocess, sys\nclass T(unittest.TestCase):\n def test_a(self): self.assertEqual(subprocess.run([sys.executable, '-B', '-c', 'raise SystemExit(0)']).returncode, 0)\n")
        body = ("\n  for n in (1,2):\n   with self.subTest(n=n): self.assertTrue(False)\n"
                if fail else " self.assertTrue(True)\n")
        self.file("root/b/nested/tests/test_same.py", "import unittest\nclass T(unittest.TestCase):\n def test_b(self):" + body)
        if skip:
            self.file("root/c/tests/test_skipped.py", "import unittest\nclass T(unittest.TestCase):\n @unittest.skip('optional synthetic helper absent')\n def test_optional(self): self.fail('must not execute')\n")
        self.file("root/loop/re_got.py", """import argparse, json
from pathlib import Path
p=argparse.ArgumentParser()
p.add_argument('--case');p.add_argument('--run');p.add_argument('--out');p.add_argument('--attempt')
a=p.parse_args()
table={'crash':('PROMOTE',3),'zombie':('PROMOTE',3),'timeout':('RETRY',2),'permission':('ABANDON',4),'schema':('RETRY',2)}
v,e=table[a.case]
o=Path(a.out);o.mkdir(parents=True)
r={'run_id':a.run,'verdict':v,'exit':e,'probes':dict.fromkeys(['portscan','deadpid','restartloop','reportstate','logfail','load'],{}),'rag_hits':0,'breadcrumb':{},'next_spec':None}
(o/'run.json').write_text(json.dumps(r));(o/'report.md').write_text('synthetic')
raise SystemExit(e)
""")
        return runner.run_all(self.base / "root", self.base / "reports", timeout_s=20)

    def test_duplicate_test_modules_are_isolated_and_all_cases_run(self):
        result = self.synthetic_run()
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["totals"]["passed"], 2)
        self.assertEqual(result["totals"]["cases_passed"], 5)
        for case in result["cases"]:
            self.assertNotIn("--execute", case["command"])
            self.assertEqual(case["command"][-2:], ["--attempt", "0"])
        self.assertEqual(json.loads((self.base / "reports/results.json").read_text())["status"], "PASS")

    def test_failed_suite_does_not_prevent_remaining_cases_or_reports(self):
        result = self.synthetic_run(fail=True)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["totals"]["failed"], 1)
        self.assertEqual(result["suites"][1]["failure_events"], 2)
        self.assertGreaterEqual(result["totals"]["passed"], 0)
        self.assertEqual(result["totals"]["cases_passed"], 5)
        self.assertTrue(result["fixes"])
        self.assertIn("Proposed patch:", (self.base / "reports/FIXES.md").read_text())

    def test_main_returns_nonzero_on_any_failure(self):
        result = {"status": "FAIL", "totals": {"passed": 3, "tests_run": 4,
                  "failed": 1, "cases_passed": 5}}
        with mock.patch.object(runner, "run_all", return_value=result), mock.patch("builtins.print"):
            self.assertEqual(runner.main([]), 1)

    def test_skips_follow_unittest_semantics_and_remain_visible(self):
        result = self.synthetic_run(skip=True)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["totals"]["passed"], 2)
        self.assertEqual(result["totals"]["skipped"], 1)
        self.assertIn("NOT_RUN:", (self.base / "reports/RESULTS.md").read_text())

    def test_destinations_cannot_escape_owned_folder(self):
        with self.assertRaises(ValueError):
            runner.run_all(self.base, LANE.parent)

    def test_guard_blocks_external_writes_without_creating_file(self):
        target = LANE.parent / "integration-must-not-create.txt"
        self.assertFalse(target.exists())
        code = ("from pathlib import Path\ntry:\n Path(" + repr(str(target)) +
                ").write_text('synthetic')\nexcept PermissionError:\n raise SystemExit(57)\n")
        outcome = runner.run_command([runner.sys.executable, "-B", "-c", code],
                                     LANE, self.base / "guard-write", 10)
        self.assertEqual(outcome["exit"], 57)
        self.assertFalse(target.exists())

    def test_guard_blocks_model_executables_and_process_signals(self):
        for name, code in (
            ("model", "import subprocess\nsubprocess.Popen(['codex.exe'])"),
            ("signal", "import os\nos.kill(99999999,0)"),
            ("network", "import socket\nsocket.create_connection(('127.0.0.1',9))"),
        ):
            protected = "try:\n " + code.replace("\n", "\n ") + "\nexcept PermissionError:\n raise SystemExit(57)\n"
            with self.subTest(operation=name):
                outcome = runner.run_command([runner.sys.executable, "-B", "-c", protected],
                                             LANE, self.base / name, 10)
                self.assertEqual(outcome["exit"], 57)

    def test_guard_allows_python_child_with_devnull(self):
        code = ("import subprocess, sys\n"
                "child=subprocess.run([sys.executable,'-B','-c','raise SystemExit(0)'],"
                "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
                "raise SystemExit(child.returncode)\n")
        outcome = runner.run_command([runner.sys.executable, "-B", "-c", code],
                                     LANE, self.base / "guard-null", 10)
        self.assertEqual(outcome["exit"], 0)

    def test_guard_preserves_missing_owned_executable_error(self):
        missing = self.base / "not-installed.exe"
        code = ("import subprocess\ntry:\n subprocess.Popen([" + repr(str(missing)) +
                "])\nexcept FileNotFoundError:\n raise SystemExit(58)\n")
        outcome = runner.run_command([runner.sys.executable, "-B", "-c", code],
                                     LANE, self.base / "guard-missing", 10)
        self.assertEqual(outcome["exit"], 58)


if __name__ == "__main__":
    unittest.main()
