"""Local CLI fixtures: preparation reports and same-stage receipt references.

No server, model, credentials, checkpoint or permission-review invocation.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("run_verified_command.py")


class ReceiptFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.script = SCRIPT
        for name, text in {"source.py": "old = True\n", "backup.py": "old = True\n",
                           "candidate.py": "new = True\n", "input.json": "{}\n"}.items():
            (self.root / name).write_text(text, encoding="utf-8")
        (self.root / "test_local.py").write_text(
            "from pathlib import Path\nimport unittest\n"
            "class LocalTest(unittest.TestCase):\n"
            " def test_one(self):\n"
            "  with Path('executions.txt').open('a') as stream: stream.write('one\\n')\n"
            "  self.assertEqual(2 + 2, 4)\n", encoding="utf-8")
        self.command = [sys.executable, "-B", "-m", "unittest", "test_local"]
        self.context = {
            "revision": "r1", "stage": "candidate", "command": self.command,
            "environment": {"toolchain": "local-fixture-v1", "platform": sys.platform},
            "expectedTests": 1,
            "files": {"sources": ["candidate.py"], "tests": ["test_local.py"],
                      "inputs": ["input.json"], "backups": ["backup.py"]}}
        self.write("context.json", self.context)
        post = deepcopy(self.context)
        post["stage"] = "installed-source"
        post["files"]["sources"] = ["source.py"]
        self.write("installed-context.json", post)
        self.manifest = {
            "revision": "r1", "files": [{"path": "source.py",
                "preimageSha256": self.sha("source.py"), "backupPath": "backup.py",
                "candidatePath": "candidate.py", "candidateSha256": self.sha("candidate.py"),
                "expectedPostimageSha256": self.sha("candidate.py")}],
            "checks": [{"context": "context.json", "collectedTests": 1}],
            "postApplyChecks": [{"context": "installed-context.json"}]}
        self.write("preparation.json", self.manifest)

    def write(self, name, value):
        (self.root / name).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")

    def sha(self, name):
        return hashlib.sha256((self.root / name).read_bytes()).hexdigest()

    def invoke(self, action, *args):
        proc = subprocess.run([sys.executable, "-B", str(self.script), action,
                               "--cwd", str(self.root), *args],
                              capture_output=True, text=True, encoding="utf-8", timeout=20)
        return proc

    def json_result(self, proc, code):
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def prepare(self, code=0):
        return self.json_result(self.invoke("prepare", "--manifest", "preparation.json"), code)

    def record(self, code=0, command=None):
        cmd = command or self.command
        proc = self.invoke("run", "--output", str(self.root / "evidence"),
                           "--evidence-context", "context.json", "--", *cmd)
        summary = self.json_result(proc, code)
        self.receipt_sha = summary["receiptSha256"]
        self.assertEqual(self.receipt_sha, self.sha("evidence/run.json"))
        return json.loads((self.root / "evidence/run.json").read_text(encoding="utf-8"))

    def reference(self, code=0, pin=None):
        return self.json_result(self.invoke("reference", "--output", str(self.root / "evidence"),
                                            "--evidence-context", "context.json",
                                            "--receipt-sha256", pin or self.receipt_sha), code)


class PreparationReportTest(ReceiptFixture):
    def test_complete_bundle_is_prepared_without_source_write_or_test_launch(self):
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        result = self.prepare()
        self.assertEqual(result["status"], "PREPARED")
        self.assertTrue(result["readyForExistingApplyProcedure"])
        self.assertTrue(result["requiresCurrentOwnerAndPreimageCheck"])
        self.assertEqual((result["sourceWrites"], result["newExecutions"], result["newPasses"]), (0, 0, 0))
        self.assertEqual(result["postApplyChecks"][0]["stage"], "installed-source")
        self.assertEqual(result["postApplyChecks"][0]["status"], "NOT_RUN")
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.root.iterdir()})

    def test_drifted_preimage_backup_or_candidate_never_becomes_ready(self):
        for name, reason in (("source.py", "preimage-mismatch"),
                             ("backup.py", "backup-mismatch"),
                             ("candidate.py", "candidate-mismatch")):
            with self.subTest(name=name):
                old = (self.root / name).read_bytes()
                (self.root / name).write_bytes(old + b"# drift\n")
                result = self.prepare(2)
                self.assertFalse(result["readyForExistingApplyProcedure"])
                self.assertIn(reason, result["diagnostics"])
                self.assertEqual(result["sourceWrites"], 0)
                (self.root / name).write_bytes(old)

    def test_expected_32_collected_21_is_not_prepared_and_expectation_is_preserved(self):
        self.context["expectedTests"] = 32
        self.write("context.json", self.context)
        self.manifest["checks"][0]["collectedTests"] = 21
        self.write("preparation.json", self.manifest)
        result = self.prepare(2)
        self.assertIn("test-collection-mismatch", result["diagnostics"])
        self.assertEqual(json.loads((self.root / "context.json").read_text())["expectedTests"], 32)
        self.assertFalse((self.root / "executions.txt").exists())

    def test_missing_backup_or_installed_checks_is_not_prepared(self):
        (self.root / "backup.py").unlink()
        result = self.prepare(2)
        self.assertFalse(result["readyForExistingApplyProcedure"])
        (self.root / "backup.py").write_text("old = True\n", encoding="utf-8")
        self.manifest["postApplyChecks"] = []
        self.write("preparation.json", self.manifest)
        self.assertIn("installed-checks-required", self.prepare(2)["diagnostics"])

    def test_candidate_checks_cannot_stand_in_for_installed_checks(self):
        self.manifest["postApplyChecks"] = [{"context": "context.json"}]
        self.write("preparation.json", self.manifest)
        self.assertIn("installed-context-mismatch", self.prepare(2)["diagnostics"])

    def test_all_candidates_and_backups_must_be_covered_by_context(self):
        (self.root / "other.py").write_text("other = True\n", encoding="utf-8")
        self.context["files"]["sources"] = ["other.py"]
        self.write("context.json", self.context)
        self.assertIn("candidate-context-coverage-mismatch", self.prepare(2)["diagnostics"])

    def test_revision_unknown_environment_or_postimage_mismatch_is_not_ready(self):
        for field, value in (("revision", "r2"), ("environment", {"toolchain": "UNKNOWN"})):
            with self.subTest(field=field):
                original = deepcopy(self.context)
                self.context[field] = value
                self.write("context.json", self.context)
                self.assertFalse(self.prepare(2)["readyForExistingApplyProcedure"])
                self.context = original
                self.write("context.json", self.context)
        self.manifest["files"][0]["expectedPostimageSha256"] = "0" * 64
        self.write("preparation.json", self.manifest)
        self.assertIn("candidate-mismatch", self.prepare(2)["diagnostics"])


class SameStageReferenceTest(ReceiptFixture):
    def test_changed_recorder_tool_is_not_reused_with_the_same_declared_environment(self):
        tool = self.root / "tool"
        tool.mkdir()
        for name in ("run_verified_command.py", "status_doc.py"):
            shutil.copyfile(SCRIPT.with_name(name), tool / name)
        self.script = tool / SCRIPT.name
        self.record()
        self.script.write_bytes(self.script.read_bytes() + b"\n# modified recorder\n")
        self.assertIn("evidence-context-mismatch", self.reference(2)["diagnostics"])

    def test_receipt_metadata_drift_is_not_silently_referenced(self):
        self.record()
        receipt = json.loads((self.root / "evidence/run.json").read_text())
        receipt["scope"] = "changed-after-run"
        self.write("evidence/run.json", receipt)
        self.assertIn("receipt-record-mismatch", self.reference(2)["diagnostics"])

    def test_unknown_revision_is_not_recorded_as_a_known_context(self):
        self.context["revision"] = "UNKNOWN"
        self.write("context.json", self.context)
        proc = self.invoke("run", "--output", str(self.root / "evidence"),
                           "--evidence-context", "context.json", "--", *self.command)
        # Preserve the existing runner's ValueError classification (contract-error=5).
        result = self.json_result(proc, 5)
        self.assertEqual(result["status"], "error")
        self.assertFalse((self.root / "evidence").exists())

    def test_fresh_scoped_junit_receipt_is_referenced_and_xml_drift_is_rejected(self):
        xml = '<testsuite name="example.Local" tests="1"><testcase name="one"/></testsuite>'
        command = [sys.executable, "-B", "-c",
                   "from pathlib import Path; Path('TEST-example.Local.xml').write_text(" + repr(xml) + ")"]
        self.context["command"] = command
        self.write("context.json", self.context)
        proc = self.invoke("run", "--output", str(self.root / "evidence"),
                           "--xml-dir", str(self.root), "--suite", "example.Local",
                           "--evidence-context", "context.json", "--", *command)
        self.receipt_sha = self.json_result(proc, 0)["receiptSha256"]
        self.assertTrue(self.reference()["reusableReference"])
        (self.root / "evidence/TEST-example.Local.xml").write_text(xml + "\n", encoding="utf-8")
        self.assertIn("receipt-artifact-mismatch", self.reference(2)["diagnostics"])

    def test_real_test_failure_cannot_be_referenced(self):
        test = self.root / "test_local.py"
        test.write_text(test.read_text().replace("self.assertEqual(2 + 2, 4)",
                                                "self.assertEqual(2 + 2, 5)"), encoding="utf-8")
        receipt = self.record(1)
        self.assertEqual(receipt["status"], "failed")
        self.assertIn("receipt-not-finalized-pass", self.reference(2)["diagnostics"])

    def test_reporting_only_change_references_original_receipt_without_counting_or_execution(self):
        receipt = self.record()
        old = (self.root / "evidence/run.json").read_bytes()
        (self.root / "report.md").write_text("wording changed\n", encoding="utf-8")
        result = self.reference()
        self.assertEqual(result["status"], "REFERENCED")
        self.assertTrue(result["reusableReference"])
        self.assertEqual((result["newExecutions"], result["newPasses"], result["additionalTests"]), (0, 0, 0))
        self.assertEqual((result["runId"], result["verifiedAt"]), (receipt["runId"], receipt["endedAt"]))
        self.assertEqual((self.root / "evidence/run.json").read_bytes(), old)
        self.assertEqual((self.root / "executions.txt").read_text(), "one\n")
        self.assertEqual(result["otherStages"], "NOT_RUN")

    def test_changed_source_test_input_or_backup_is_not_reusable(self):
        self.record()
        for name in ("candidate.py", "test_local.py", "input.json", "backup.py"):
            with self.subTest(name=name):
                old = (self.root / name).read_bytes()
                (self.root / name).write_bytes(old + b"\n")
                result = self.reference(2)
                self.assertFalse(result["reusableReference"])
                self.assertIn("evidence-context-mismatch", result["diagnostics"])
                (self.root / name).write_bytes(old)
        self.assertEqual((self.root / "executions.txt").read_text(), "one\n")

    def test_changed_command_revision_environment_count_or_stage_is_not_reusable(self):
        self.record()
        for field, value in (("command", [sys.executable, "-B", "-c", "print('different')"]),
                             ("revision", "r2"), ("environment", {"toolchain": "v2"}),
                             ("expectedTests", 2), ("stage", "installed-source")):
            with self.subTest(field=field):
                current = deepcopy(self.context)
                current[field] = value
                self.write("context.json", current)
                self.assertFalse(self.reference(2)["reusableReference"])
        self.write("context.json", self.context)
        self.assertTrue(self.reference()["reusableReference"])

    def test_unknown_environment_is_not_reusable(self):
        self.record()
        self.context["environment"]["toolchain"] = "UNKNOWN"
        self.write("context.json", self.context)
        self.assertFalse(self.reference(2)["reusableReference"])

    def test_log_tamper_and_unfinalized_receipt_are_not_reusable(self):
        self.record()
        log = self.root / "evidence/command.log"
        old = log.read_bytes()
        log.write_bytes(old + b"tamper\n")
        self.assertIn("receipt-artifact-mismatch", self.reference(2)["diagnostics"])
        log.write_bytes(old)
        receipt = json.loads((self.root / "evidence/run.json").read_text())
        receipt["processExit"]["confirmed"] = False
        self.write("evidence/run.json", receipt)
        self.assertIn("receipt-not-finalized-pass", self.reference(2, pin=self.sha("evidence/run.json"))["diagnostics"])

    def test_legacy_receipt_cannot_be_assumed_to_match_missing_environment_or_stage(self):
        self.record()
        receipt = json.loads((self.root / "evidence/run.json").read_text())
        receipt.pop("evidenceContext")
        receipt.pop("evidenceContextEnd")
        self.write("evidence/run.json", receipt)
        self.assertFalse(self.reference(2, pin=self.sha("evidence/run.json"))["reusableReference"])

    def test_zero_or_incomplete_test_output_is_not_reusable(self):
        for text in ("Ran 0 tests in 0.01s\\n\\nOK", "Ran 1 test in 0.01s"):
            with self.subTest(text=text):
                cmd = [sys.executable, "-B", "-c", "print(" + repr(text.replace('\\n', '\n')) + ")"]
                self.context["command"] = cmd
                self.write("context.json", self.context)
                evidence = self.root / ("zero" if "0 tests" in text else "incomplete")
                proc = self.invoke("run", "--output", str(evidence), "--evidence-context",
                                   "context.json", "--", *cmd)
                self.json_result(proc, 3)
                receipt = json.loads((evidence / "run.json").read_text())
                self.assertIn("evidence-test-count-mismatch", receipt["failures"])

    def test_source_drift_during_test_is_not_confirmed(self):
        child = self.root / "test_local.py"
        child.write_text(child.read_text() + "\nPath('candidate.py').write_text('changed')\n", encoding="utf-8")
        receipt = self.record(3)
        self.assertIn("evidence-context-drift", receipt["failures"])
        self.assertFalse(self.reference(2)["reusableReference"])

    def test_source_modify_and_restore_during_test_is_not_confirmed(self):
        original = (self.root / "candidate.py").read_bytes()
        child = self.root / "test_local.py"
        child.write_text(child.read_text() + "\nold = Path('candidate.py').read_bytes()\n"
                         "Path('candidate.py').write_bytes(old + b'during test')\n"
                         "Path('candidate.py').write_bytes(old)\n", encoding="utf-8")
        receipt = self.record(3)
        self.assertIn("evidence-context-drift", receipt["failures"])
        self.assertEqual((self.root / "candidate.py").read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
