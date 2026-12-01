"""Exercise Harmony evidence binding with real local children and JUnit receipts.

Run: python -B -m pytest scripts/test_harmony_completion_receipt.py -q
Launcher admission and contract readiness are synthetic; no agent is launched.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_verified_command as verified


class HarmonyCompletionReceiptTests(unittest.TestCase):
    """Use genuine command execution while keeping dispatch admission synthetic."""

    def setUp(self):
        self.receipts = importlib.import_module("harmony_completion_receipt")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.paths = self.receipts.HarmonyPaths(
            self.root, self.root / "harmony", self.root / "dispatch", self.root)
        self.run_id = "harmony-synthetic-one"
        self.run_dir = self.paths.dispatch_dir / "runs" / "attempt-one"
        self.run_dir.mkdir(parents=True)
        self.brief = self.root / f"PASTE_DEVIN_{self.run_id}.txt"
        self.brief.write_text("Public synthetic receipt fixture.\n", encoding="utf-8")
        (self.root / "source.py").write_text("value = 7\n", encoding="utf-8")
        (self.root / "check.py").write_text(
            "import unittest\nfrom pathlib import Path\nfrom source import value\n"
            "class Focused(unittest.TestCase):\n"
            " def test_value(self): self.assertEqual(value, 7)\n"
            "r=unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(Focused))\n"
            "xml='<testsuite name=\"example.Suite\" tests=\"1\" failures=\"%d\">' % len(r.failures)\n"
            "xml+='<testcase name=\"test_value\">'\n"
            "xml+=('<failure/>' if r.failures else '')+'</testcase></testsuite>'\n"
            "Path('TEST-example.Suite.xml').write_text(xml,encoding='utf-8')\n"
            "raise SystemExit(not r.wasSuccessful())\n", encoding="utf-8")
        self.command = [sys.executable, "-B", "check.py"]
        self.contract = {
            "schemaVersion": "awx.request-contract.v1", "taskId": "synthetic-task", "revision": 1,
            "instructionRef": f"harmony:{self.run_id}:{self.sha(self.brief)}",
            "stages": [{"id": "one", "sourceFiles": ["source.py"], "testFiles": ["check.py"],
                        "successTests": [{"commandId": "focused", "expectedSuites": ["example.Suite"],
                                          "argvSha256": hashlib.sha256(json.dumps(self.command).encode()).hexdigest()}]}]}
        self.write(self.root / "contract.json", self.contract)
        self.entry = {"brief": str(self.brief), "runDir": str(self.run_dir),
                      "generation": str(uuid.uuid4()), "startedAt": datetime.now(timezone.utc).isoformat()}
        self.save_state()
        patcher = mock.patch.object(verified, "check_request_contract", return_value={
            "status": "READY", "stages": [{"id": "one", "status": "READY"}], "errors": []})
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    @staticmethod
    def write(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")

    def save_state(self):
        self.write(self.paths.dispatch_dir / "state.json", {"runs": {self.sha(self.brief): self.entry}})

    def admit(self):
        plan = self.receipts.prepare_contract(self.paths, "contract.json")
        return self.receipts.admit_harmony_run(self.paths, self.brief, self.run_id, self.run_dir, plan=plan)

    @property
    def manifest_path(self):
        return self.paths.harmony_dir / self.run_id / "run.json"

    def finish(self, code=0):
        report = verified.run([sys.executable, "-B", "-c", f"raise SystemExit({code})"],
                              self.root, self.run_dir / "runner-output", scope="devin-dispatch")
        summary = {
            "runId": report["runId"], "status": report["status"], "exitCode": report["exitCode"],
            "verificationExitCode": report["verificationExitCode"], "startedAt": report["startedAt"],
            "launchedPid": report["pid"], "recorderPid": report["ownerRun"]["recorderPid"],
            "processExit": report["processExit"], "launchObservation": report["launchObservation"]}
        self.write(self.run_dir / "runner-summary.json", summary)
        self.write(self.run_dir / "meta.json", self.entry)
        self.write(self.run_dir / "dispatch-stop.json", {
            "releaseRunLock": True, "processExitConfirmed": True, "commandSucceeded": code == 0,
            "stopRequested": False, "outcomePending": False, "scope": "launched_process",
            "reason": "bound_normal_exit_confirmed"})
        (self.run_dir / "verdict.txt").write_text("EXITED_UNVERIFIED" if code == 0 else "FAILED")
        return report

    def check(self):
        return verified.run(self.command, self.root, self.manifest_path.parent / "verification",
                            suites=["example.Suite"], xml_dir=self.root, sources=["source.py", "check.py"],
                            contract="contract.json", stage="one", phase="GREEN", command_id="focused")

    def ready(self):
        self.admit()
        self.finish()
        report = self.check()
        self.assertEqual(report["verificationPhaseOutcome"], "GREEN")
        return report

    def test_admission_records_binding_but_does_not_claim_completion(self):
        manifest = self.admit()
        self.assertEqual(manifest["contractBinding"]["phase"], "GREEN")
        self.assertEqual(manifest["brief"]["sha256"], self.sha(self.brief))
        self.assertEqual(manifest["admission"]["generation"], self.entry["generation"])
        self.assertFalse(self.receipts.verify_harmony_receipt(self.paths, self.run_id)["ok"])

    def test_green_is_pinned_and_repeated_verification_is_read_only(self):
        report = self.ready()
        result = self.receipts.record_harmony_verification(self.paths, self.run_id)
        self.assertTrue(result["ok"], result)
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["verification"]["runId"], report["runId"])
        self.assertEqual(manifest["verification"]["sha256"],
                         self.sha(self.manifest_path.parent / "verification" / "run.json"))
        before = {p: p.read_bytes() for p in self.manifest_path.parent.rglob("*") if p.is_file()}
        for target in (self.run_id, str(self.brief), self.brief.name):
            self.assertTrue(self.receipts.verify_harmony_receipt(self.paths, target)["ok"])
        self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_provisional_stop_receipt_and_negative_native_verdict_are_rejected(self):
        self.ready()
        mark = self.run_dir / "verdict.txt"
        mark.unlink()
        self.assertEqual(self.receipts.record_harmony_verification(self.paths, self.run_id)["reason"],
                         "harmony-dispatch-finalization-pending")
        mark.touch()
        self.assertEqual(self.receipts.record_harmony_verification(self.paths, self.run_id)["reason"],
                         "harmony-dispatch-finalization-pending")
        mark.write_text("RATE_LIMITED", encoding="utf-8")
        self.assertEqual(self.receipts.record_harmony_verification(self.paths, self.run_id)["reason"],
                         "harmony-dispatch-negative-terminal-verdict")
        mark.write_text("EXITED_UNVERIFIED", encoding="utf-8")
        self.assertTrue(self.receipts.record_harmony_verification(self.paths, self.run_id)["ok"])

    def test_unrecorded_green_and_nonexact_targets_are_rejected(self):
        self.ready()
        for target in (self.run_id, "synthetic", "../" + self.run_id, self.run_id + "-other"):
            self.assertFalse(self.receipts.verify_harmony_receipt(self.paths, target)["ok"])

    def test_failed_manifest_publication_can_be_retried_without_partial_acceptance(self):
        self.ready()
        before = self.manifest_path.read_bytes()
        with mock.patch.object(Path, "replace", side_effect=OSError("synthetic publication failure")):
            failed = self.receipts.record_harmony_verification(self.paths, self.run_id)
        self.assertFalse(failed["ok"], failed)
        self.assertEqual(self.manifest_path.read_bytes(), before)
        self.assertFalse(self.receipts.verify_harmony_receipt(self.paths, self.run_id)["ok"])
        result = self.receipts.record_harmony_verification(self.paths, self.run_id)
        self.assertTrue(result["ok"], result)
        self.assertTrue(self.receipts.verify_harmony_receipt(self.paths, self.run_id)["ok"])
        self.assertEqual(list(self.manifest_path.parent.glob("run.json.*.tmp")), [])

    def test_existing_temporary_file_does_not_block_or_get_overwritten_by_recording(self):
        self.ready()
        old_temporary = self.manifest_path.with_suffix(".json.tmp")
        old_temporary.write_bytes(b"Unconfirmed interrupted publication\n")
        before = old_temporary.read_bytes()
        result = self.receipts.record_harmony_verification(self.paths, self.run_id)
        self.assertTrue(result["ok"], result)
        self.assertEqual(old_temporary.read_bytes(), before)
        self.assertTrue(self.receipts.verify_harmony_receipt(self.paths, self.run_id)["ok"])

    def test_dispatch_must_finish_successfully_before_tests(self):
        self.admit()
        self.check()
        self.assertFalse(self.receipts.record_harmony_verification(self.paths, self.run_id)["ok"])
        self.finish()
        self.assertFalse(self.receipts.record_harmony_verification(self.paths, self.run_id)["ok"])

    def test_failed_dispatch_cannot_be_saved_by_green_tests(self):
        self.admit()
        self.finish(code=9)
        self.check()
        self.assertFalse(self.receipts.record_harmony_verification(self.paths, self.run_id)["ok"])

    def test_source_test_contract_and_receipt_drift_revoke_acceptance(self):
        self.ready()
        self.assertTrue(self.receipts.record_harmony_verification(self.paths, self.run_id)["ok"])
        files = [self.brief, self.root / "source.py", self.root / "check.py", self.root / "contract.json",
                 self.manifest_path.parent / "verification" / "run.json",
                 self.manifest_path.parent / "verification" / "command.log",
                 self.run_dir / "runner-output" / "run.json", self.run_dir / "runner-summary.json"]
        for path in files:
            with self.subTest(path=str(path.relative_to(self.root))):
                old = path.read_bytes()
                path.write_bytes(old + b"\n# drift")
                try:
                    self.assertFalse(self.receipts.verify_harmony_receipt(self.paths, self.run_id)["ok"])
                finally:
                    path.write_bytes(old)

    def test_generation_change_and_unconfirmed_stop_revoke_acceptance(self):
        self.ready()
        self.assertTrue(self.receipts.record_harmony_verification(self.paths, self.run_id)["ok"])
        old = self.entry["generation"]
        self.entry["generation"] = str(uuid.uuid4())
        self.save_state()
        self.assertFalse(self.receipts.verify_harmony_receipt(self.paths, self.run_id)["ok"])
        self.entry["generation"] = old
        self.save_state()
        self.write(self.run_dir / "dispatch-stop.json", {"releaseRunLock": False})
        self.assertFalse(self.receipts.verify_harmony_receipt(self.paths, self.run_id)["ok"])

    def test_duplicate_admission_never_overwrites_the_pinned_manifest(self):
        self.admit()
        before = self.manifest_path.read_bytes()
        with self.assertRaises((ValueError, FileExistsError)):
            self.admit()
        self.assertEqual(before, self.manifest_path.read_bytes())

    def test_other_run_instruction_and_foreign_run_directory_are_rejected(self):
        self.contract["instructionRef"] = "harmony:other:wrong"
        self.write(self.root / "contract.json", self.contract)
        with self.assertRaisesRegex(ValueError, "instruction"):
            self.admit()
        self.contract["instructionRef"] = f"harmony:{self.run_id}:{self.sha(self.brief)}"
        self.write(self.root / "contract.json", self.contract)
        self.entry["runDir"] = str(self.root / "foreign")
        self.save_state()
        with self.assertRaises(ValueError):
            self.admit()

    def test_summary_from_another_command_is_rejected(self):
        self.ready()
        summary = json.loads((self.run_dir / "runner-summary.json").read_text(encoding="utf-8"))
        summary["runId"] = str(uuid.uuid4())
        self.write(self.run_dir / "runner-summary.json", summary)
        self.assertFalse(self.receipts.record_harmony_verification(self.paths, self.run_id)["ok"])

    def test_ambiguous_contract_requires_explicit_stage_selection(self):
        second = deepcopy(self.contract["stages"][0])
        second["id"] = "two"
        self.contract["stages"].append(second)
        self.write(self.root / "contract.json", self.contract)
        with self.assertRaisesRegex(ValueError, "stage"):
            self.receipts.prepare_contract(self.paths, "contract.json")

    def test_missing_runner_summary_or_stop_proof_never_records_green(self):
        self.ready()
        for name in ("runner-summary.json", "dispatch-stop.json"):
            path = self.run_dir / name
            original = path.read_bytes()
            path.unlink()
            try:
                self.assertFalse(self.receipts.record_harmony_verification(self.paths, self.run_id)["ok"])
            finally:
                path.write_bytes(original)

    def test_real_failing_test_cannot_record_green(self):
        self.admit()
        self.finish()
        (self.root / "source.py").write_text("value = 8\n", encoding="utf-8")
        report = self.check()
        self.assertNotEqual(report["verificationPhaseOutcome"], "GREEN")
        self.assertFalse(self.receipts.record_harmony_verification(self.paths, self.run_id)["ok"])

    def test_zero_executed_tests_cannot_record_green(self):
        self.admit()
        self.finish()
        (self.root / "check.py").write_text(
            "from pathlib import Path\n"
            "Path('TEST-example.Suite.xml').write_text('<testsuite name=\"example.Suite\" tests=\"0\"/>')\n",
            encoding="utf-8")
        self.assertNotEqual(self.check()["verificationPhaseOutcome"], "GREEN")
        self.assertFalse(self.receipts.record_harmony_verification(self.paths, self.run_id)["ok"])

    def test_receipt_cannot_select_another_contract_path(self):
        self.ready()
        path = self.manifest_path.parent / "verification" / "run.json"
        receipt = json.loads(path.read_text(encoding="utf-8"))
        receipt["contractPath"] = "other-contract.json"
        self.write(path, receipt)
        self.write(self.root / "other-contract.json", self.contract)
        result = self.receipts.record_harmony_verification(self.paths, self.run_id)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "harmony-receipt-contract-path-mismatch")

    def test_real_contract_doctor_accepts_pinned_green_in_a_fresh_process(self):
        # The production doctor reconfigures stdout on import; isolate its global
        # stream changes from pytest capture and from the synthetic readiness patch.
        self.contract.update(goal="Check a public synthetic fixture", knowledge=[{
            "id": "known", "kind": "fact", "summary": "Local fixture input exists", "sourceRef": "source.py:1"}])
        stage = self.contract["stages"][0]
        stage.update(dependsOn=[], requiredKnowledge=["known"],
                     inputs=[{"name": "source", "type": "Python", "knowledgeRef": "known"}],
                     outputs=[{"name": "result", "type": "JUnit", "knowledgeRef": "known"}],
                     api={"applicable": False, "reason": "Local fixture", "knowledgeRef": "known"},
                     errors=[], steps=["Run the focused unittest and inspect its JUnit result"])
        stage["successTests"][0].update(id="focused", expectation="One passing test", knowledgeRef="known")
        self.write(self.root / "contract.json", self.contract)
        self.ready()
        self.assertTrue(self.receipts.record_harmony_verification(self.paths, self.run_id)["ok"])
        code = (
            "import json,sys; from pathlib import Path; "
            "sys.path.insert(0,sys.argv[1]); import harmony_completion_receipt as h; "
            "r=Path(sys.argv[2]); p=h.HarmonyPaths(r,r/'harmony',r/'dispatch',r); "
            "v=h.verify_harmony_receipt(p,sys.argv[3]); print(json.dumps(v)); raise SystemExit(not v['ok'])")
        result = subprocess.run([sys.executable, "-B", "-c", code, str(Path(__file__).resolve().parent),
                                 str(self.root), self.run_id], capture_output=True, text=True,
                                encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(json.loads(result.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
