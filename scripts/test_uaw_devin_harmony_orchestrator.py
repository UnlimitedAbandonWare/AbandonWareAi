#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/test_uaw_devin_harmony_orchestrator.py — Unit tests for UAW Devin Harmony & Signal Bus.

Tests:
  1. UAW 7-Component Anchor matching and role fit classification.
  2. USER IDEA + AGENT PLUS synthesis (DEMO1-USER-IDEA-PLUS).
  3. Anti-fragile brief composition and budget enforcement.
  4. Multi-Agent Signal Bus 3-plane broadcast (Channel, Memsync, Orchestra).
  5. Boltzmann Softmax annealing & THE ONE root-cause derivation.
  6. Devin -> Codex SOL 6.1 Triad handoff bridge (evidenceCheck & 3-Pack format).
"""
import io
import hashlib
import json
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import agent_signal_bus
import devin_brief_lint
import uaw_devin_harmony_orchestrator as orch
import run_verified_command as verified_command


class HarmonyRunBindingTests(unittest.TestCase):
    """Use local child processes and real receipt validation; never launch Devin."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.harmony = self.root / "harmony"
        self.dispatch = self.root / "dispatch"
        self.run_dir = self.dispatch / "runs" / "attempt-one"
        self.run_dir.mkdir(parents=True)
        self.run_id = "harmony-fixture-one"
        self.sub_id = "brief-" + "a" * 24
        self.brief = self.root / f"PASTE_DEVIN_{self.run_id}.txt"
        self.brief.write_text("Public synthetic Harmony fixture.\n", encoding="utf-8")
        (self.root / "source.py").write_text("value = 1\n", encoding="utf-8")
        (self.root / "check.py").write_text(
            "import unittest\nfrom pathlib import Path\nfrom source import value\n"
            "class Focused(unittest.TestCase):\n"
            " def test_value(self): self.assertEqual(value, 1)\n"
            "r = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(Focused))\n"
            "Path('TEST-example.Suite.xml').write_text('<testsuite name=\"example.Suite\" tests=\"1\" '"
            "'failures=\"%d\"><testcase name=\"test_value\"/></testsuite>' % len(r.failures))\n"
            "raise SystemExit(not r.wasSuccessful())\n", encoding="utf-8")
        self.command = [str(Path(sys.executable).resolve()), "-B", "check.py"]
        self.contract = {
            "schemaVersion": "awx.request-contract.v1", "taskId": "fixture-task", "revision": 1,
            "instructionRef": f"harmony:{self.run_id}:{self.sha(self.brief)}",
            "stages": [{"id": "one", "sourceFiles": ["source.py"],
                "testFiles": ["check.py"], "successTests": [{"commandId": "focused",
                    "argvSha256": hashlib.sha256(json.dumps(self.command).encode()).hexdigest(),
                    "expectedSuites": ["example.Suite"]}]}]}
        self.write_json(self.root / "request-contract.json", self.contract)
        self.generation = str(uuid.uuid4())
        self.state = {"runs": {self.sha(self.brief): {
            "brief": str(self.brief), "runDir": str(self.run_dir), "generation": self.generation,
            "startedAt": orch.dt.datetime.now(orch.dt.timezone.utc).isoformat()}}}
        self.write_json(self.dispatch / "state.json", self.state)
        self.sub_cli = self.root / "sub" / "devin_sub.py"
        self.sub_record = self.sub_cli.parent / "runs" / self.sub_id / "sub-run.json"
        patches = (
            mock.patch.object(orch, "REPO_ROOT", self.root),
            mock.patch.object(orch, "HARMONY_LOG_DIR", self.harmony),
            mock.patch.object(orch, "DISPATCH_DIR", self.dispatch, create=True),
            mock.patch.object(orch, "DOWNLOADS_DIR", self.root),
            mock.patch.object(orch, "CHANNEL_MD", self.root / "channel.md"),
            mock.patch.object(orch.devin_runner, "DEFAULT_SUB_CLI", self.sub_cli),
            mock.patch.object(orch.devin_runner, "DEFAULT_RUNS_DIR", self.dispatch / "runs"),
            mock.patch.object(verified_command, "check_request_contract", return_value={
                "status": "READY", "stages": [{"id": "one", "status": "READY"}], "errors": []}),
            mock.patch("sys.stdout", new_callable=io.StringIO),
        )
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    @staticmethod
    def write_json(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    @property
    def manifest_path(self):
        return self.harmony / self.run_id / "run.json"

    def set_sub_state(self, state, **overrides):
        self.write_json(self.sub_record, {
            "id": self.sub_id, "brief": str(self.brief), "sourceBriefSha256": self.sha(self.brief),
            "state": state, **overrides})

    def submit_result(self, **changes):
        row = {"ok": True, "queued": True, "started": False, "subRunId": self.sub_id,
               "sourceBriefSha256": self.sha(self.brief), **changes}
        return orch.subprocess.CompletedProcess([], 0, json.dumps(row), "")

    def admit(self):
        # The queue is synthetic; the independently verified processes below are real.
        self.set_sub_state("PENDING")
        with mock.patch.object(orch.subprocess, "run", return_value=self.submit_result()) as submit:
            self.assertTrue(orch.submit_harmony_run(self.run_id, "request-contract.json")["ok"])
            self.assertEqual(orch.admit_harmony_run(self.run_id)["status"], "QUEUED")
            self.assertFalse(self.manifest_path.exists())
            self.assertTrue(orch.submit_harmony_run(self.run_id, "request-contract.json")["ok"])
            submit.assert_called_once()
        self.set_sub_state("RUNNING", pid=123, runDir=str(self.run_dir))
        self.assertTrue(orch.admit_harmony_run(self.run_id)["ok"])
        return json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def finish(self, exit_code=0):
        report = verified_command.run(
            [sys.executable, "-B", "-c", f"raise SystemExit({exit_code})"], self.root,
            self.run_dir / "runner-output", scope="devin-dispatch")
        self.write_json(self.run_dir / "meta.json", self.state["runs"][self.sha(self.brief)])
        self.write_json(self.run_dir / "runner-summary.json", {
            **{key: report[key] for key in ("runId", "status", "exitCode", "verificationExitCode",
                                           "startedAt", "processExit", "launchObservation")},
            "launchedPid": report["pid"], "recorderPid": report["ownerRun"]["recorderPid"]})
        self.write_json(self.run_dir / "dispatch-stop.json", {
            "releaseRunLock": True, "processExitConfirmed": True, "commandSucceeded": exit_code == 0,
            "stopRequested": False, "outcomePending": False, "scope": "launched_process",
            "reason": "bound_normal_exit_confirmed"})
        (self.run_dir / "verdict.txt").write_text("EXITED_UNVERIFIED" if exit_code == 0 else "FAILED")
        return report

    def check(self):
        return verified_command.run(
            self.command, self.root, self.manifest_path.parent / "verification",
            suites=["example.Suite"], xml_dir=self.root, sources=["source.py", "check.py"],
            contract="request-contract.json", stage="one", phase="GREEN", command_id="focused")

    def ready(self):
        self.admit()
        self.finish()
        report = self.check()
        self.assertEqual(report["verificationPhaseOutcome"], "GREEN")
        return report

    def test_dispatch_pins_contract_and_exact_admission(self):
        manifest = self.admit()
        self.assertEqual(manifest["harmonyRunId"], self.run_id)
        self.assertEqual(manifest["brief"]["sha256"], self.sha(self.brief))
        self.assertEqual(manifest["admission"]["generation"], self.generation)
        self.assertEqual(manifest["contractBinding"]["phase"], "GREEN")
        self.assertEqual(manifest["contractBinding"]["expectedSuites"], ["example.Suite"])
        self.assertNotEqual(orch.verify_harmony_run(self.run_id)["uaw_verdict"], "CONFIRMED_DONE_PASS")

    def test_dispatch_requires_success_and_exact_sub_receipt(self):
        cases = (
            orch.subprocess.TimeoutExpired("fixture", 45),
            orch.subprocess.CompletedProcess([], 9, "", ""),
            orch.subprocess.CompletedProcess([], 0, "legacy progress text", ""),
            self.submit_result(sourceBriefSha256="0" * 64),
        )
        for outcome in cases:
            kwargs = ({"side_effect": outcome} if isinstance(outcome, Exception)
                      else {"return_value": outcome})
            with self.subTest(outcome=type(outcome).__name__), \
                 mock.patch.object(orch.subprocess, "run", **kwargs):
                self.assertFalse(orch.submit_harmony_run(self.run_id, "request-contract.json")["ok"])
                self.assertFalse(orch.admit_harmony_run(self.run_id)["ok"])
                self.assertFalse(self.manifest_path.exists())

    def test_wrong_sub_identity_cannot_bind_native_run(self):
        with mock.patch.object(orch.subprocess, "run", return_value=self.submit_result()):
            self.assertTrue(orch.submit_harmony_run(self.run_id, "request-contract.json")["ok"])
        self.set_sub_state("RUNNING", pid=123, runDir=str(self.run_dir), id="brief-" + "b" * 24)
        self.assertEqual(orch.admit_harmony_run(self.run_id)["reason"], "sub_binding_unconfirmed")
        self.assertFalse(self.manifest_path.exists())

    def test_duplicate_route_fields_cannot_choose_a_native_generation(self):
        self.admit()
        path = self.dispatch / "state.json"
        encoded_runs = json.dumps(self.state["runs"])
        path.write_text('{"runs": {}, "runs": ' + encoded_runs + '}', encoding="utf-8")
        self.assertEqual(orch.verify_harmony_run(self.run_id)["reason"], "harmony-json-duplicate-field")

    def test_missing_native_generation_explains_why_verification_cannot_finish(self):
        self.admit()
        self.write_json(self.dispatch / "state.json", {"runs": {}})
        self.assertEqual(orch.verify_harmony_run(self.run_id)["reason"], "harmony-admission-not-in-registry")

    def test_admission_accepts_a_registry_larger_than_an_individual_receipt(self):
        self.state["history"] = "x" * (1024 * 1024)
        self.write_json(self.dispatch / "state.json", self.state)
        self.assertEqual(self.admit()["harmonyRunId"], self.run_id)

    def test_independent_green_is_recorded_and_verify_is_read_only(self):
        report = self.ready()
        self.assertTrue(orch.record_harmony_verification(self.run_id)["ok"])
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["verification"]["runId"], report["runId"])
        self.assertEqual(manifest["verification"]["sha256"],
                         self.sha(self.manifest_path.parent / "verification" / "run.json"))
        before = self.manifest_path.read_bytes()
        with mock.patch.object(agent_signal_bus, "broadcast_signal") as broadcast:
            for target in (self.run_id, str(self.brief), self.brief.name):
                self.assertEqual(orch.verify_harmony_run(target)["uaw_verdict"], "CONFIRMED_DONE_PASS")
            broadcast.assert_not_called()
        self.assertEqual(before, self.manifest_path.read_bytes())

    def test_unrecorded_green_and_other_run_are_unconfirmed(self):
        self.ready()
        self.assertNotEqual(orch.verify_harmony_run(self.run_id)["uaw_verdict"], "CONFIRMED_DONE_PASS")
        self.assertTrue(orch.record_harmony_verification(self.run_id)["ok"])
        for target in ("fixture", "one", "harmony-fixture", "../" + self.run_id):
            with self.subTest(target=target):
                self.assertNotEqual(orch.verify_harmony_run(target)["uaw_verdict"], "CONFIRMED_DONE_PASS")

    def test_failed_or_unfinished_dispatch_cannot_bind_green(self):
        self.admit()
        self.check()
        self.assertFalse(orch.record_harmony_verification(self.run_id)["ok"])
        self.finish(exit_code=9)
        self.assertFalse(orch.record_harmony_verification(self.run_id)["ok"])

    def test_verification_before_dispatch_exit_is_rejected(self):
        self.admit()
        self.check()
        self.finish()
        self.assertFalse(orch.record_harmony_verification(self.run_id)["ok"])

    def test_drifted_evidence_cannot_be_accepted(self):
        self.ready()
        self.assertTrue(orch.record_harmony_verification(self.run_id)["ok"])
        paths = (self.brief, self.root / "source.py", self.root / "check.py",
                 self.root / "request-contract.json", self.manifest_path.parent / "verification" / "run.json",
                 self.manifest_path.parent / "verification" / "command.log",
                 self.run_dir / "runner-output" / "run.json")
        for path in paths:
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(original + b"\n# drift")
                try:
                    self.assertNotEqual(orch.verify_harmony_run(self.run_id)["uaw_verdict"],
                                        "CONFIRMED_DONE_PASS")
                finally:
                    path.write_bytes(original)

    def test_generation_change_and_unconfirmed_stop_are_rejected(self):
        self.ready()
        self.assertTrue(orch.record_harmony_verification(self.run_id)["ok"])
        entry = self.state["runs"][self.sha(self.brief)]
        entry["generation"] = str(uuid.uuid4())
        self.write_json(self.dispatch / "state.json", self.state)
        self.assertNotEqual(orch.verify_harmony_run(self.run_id)["uaw_verdict"], "CONFIRMED_DONE_PASS")
        entry["generation"] = self.generation
        self.write_json(self.dispatch / "state.json", self.state)
        self.write_json(self.run_dir / "dispatch-stop.json", {
            "releaseRunLock": False, "commandSucceeded": True, "descendantExitConfirmed": False})
        self.assertNotEqual(orch.verify_harmony_run(self.run_id)["uaw_verdict"], "CONFIRMED_DONE_PASS")

    def test_verify_cli_exit_tracks_confirmed_evidence(self):
        with mock.patch.object(sys, "argv", ["harmony", "verify", self.run_id]):
            self.assertEqual(orch.main(), 1)
        self.ready()
        with mock.patch.object(sys, "argv", ["harmony", "record-verification", self.run_id]):
            self.assertEqual(orch.main(), 0)
        with mock.patch.object(sys, "argv", ["harmony", "verify", self.run_id]):
            self.assertEqual(orch.main(), 0)

    def test_complete_cli_checks_exact_argv_and_runs_after_native_exit(self):
        self.admit()
        command = ["harmony", "complete", self.run_id, ".", "--", *self.command]
        with mock.patch.object(sys, "argv", command):
            self.assertEqual(orch.main(), 1)
        self.assertFalse((self.manifest_path.parent / "verification").exists())
        self.finish()
        with mock.patch.object(sys, "argv", command + ["changed"]):
            self.assertEqual(orch.main(), 1)
        with mock.patch.object(sys, "argv", command):
            self.assertEqual(orch.main(), 0)
            report = (self.manifest_path.parent / "verification" / "run.json").read_bytes()
            self.assertEqual(orch.main(), 0)
            self.assertEqual(report, (self.manifest_path.parent / "verification" / "run.json").read_bytes())
        self.assertEqual(orch.verify_harmony_run(self.run_id)["uaw_verdict"], "CONFIRMED_DONE_PASS")

    def test_complete_wait_uses_one_registered_sub_and_does_not_submit(self):
        self.set_sub_state("PENDING")
        with mock.patch.object(orch.subprocess, "run", return_value=self.submit_result()):
            self.assertTrue(orch.submit_harmony_run(self.run_id, "request-contract.json")["ok"])
        self.set_sub_state("DONE", pid=123, runDir=str(self.run_dir))
        self.finish()
        marker = self.run_dir / "verdict.txt"
        marker.write_bytes(b"")
        rows = [{"state": "RUNNING", "terminal": False},
                {"state": "NEEDS_CONFIRM", "terminal": True, "started": True}]
        command = ["harmony", "complete", "--wait", "60", self.run_id, ".", "--", *self.command]

        def on_poll(_):
            if read.call_count == 2:
                marker.write_text("EXITED_UNVERIFIED", encoding="utf-8")

        with mock.patch.object(orch.devin_runner, "read_sub_result", side_effect=rows) as read, \
             mock.patch.object(orch, "submit_harmony_run") as resubmit, \
             mock.patch.object(orch.time, "sleep", side_effect=on_poll), \
             mock.patch.object(sys, "argv", command):
            self.assertEqual(orch.main(), 0)
            self.assertEqual([call.args[0] for call in read.call_args_list], [self.sub_id] * 2)
            resubmit.assert_not_called()
        self.assertTrue(orch.verify_harmony_run(self.run_id)["ok"])


class UawDevinHarmonyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.mock_root = Path(self.temp_dir.name)

    def test_anchor_analysis_api_server_fit(self):
        idea = "18180 서버의 Caddy 리버스 프록시 OAuth 엔드포인트 헬스체크 개선"
        analysis = orch.analyze_vibe(idea)
        self.assertEqual(analysis.anchor_category, "api_server")
        self.assertEqual(analysis.role_fit, "DEVIN_PRIMARY")
        self.assertIn("18180", analysis.agent_plus)
        self.assertTrue(len(analysis.target_files) > 0)

    def test_channel_text_cannot_prove_completion_or_emit_done(self):
        channel = self.mock_root / "channel.md"
        cases = ("", "PLAN", "DONE | PASS", "NOT DONE | NOT PASS", "TIMEOUT",
                 "DONE | PASS | run=other", "DONE | PASS | tests=0")
        with mock.patch.object(orch, "CHANNEL_MD", channel), \
             mock.patch.object(orch, "DOWNLOADS_DIR", self.mock_root), \
             mock.patch.object(agent_signal_bus, "broadcast_signal") as broadcast, \
             mock.patch("sys.stdout", new_callable=io.StringIO):
            for signal in cases:
                with self.subTest(signal=signal):
                    channel.write_text(f"fixture-target | {signal}\n" if signal else "",
                                       encoding="utf-8")
                    verdict = orch.verify_harmony_run("fixture-target")
                    self.assertNotIn(verdict["uaw_verdict"], {"VERIFIED_PASS", "CONFIRMED_DONE_PASS"})
            broadcast.assert_not_called()

    def test_dry_run_writes_a_unique_watcher_inert_draft(self):
        with mock.patch.object(orch, "DOWNLOADS_DIR", self.mock_root), \
             mock.patch.object(orch, "submit_harmony_run") as submit, \
             mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
            for extra in ([], ["--dry-run"]):
                with mock.patch.object(sys, "argv", ["harmony", "vibe", "한글 브리프", *extra]):
                    self.assertEqual(orch.main(), 0)
                result = json.loads(stdout.getvalue().splitlines()[-1])
                digest = HarmonyRunBindingTests.sha(Path(result["brief"]))
                self.assertEqual(result["status"], "DRAFT")
                self.assertEqual(result["instructionRef"], f"harmony:{result['harmonyRunId']}:{digest}")
            submit.assert_not_called()
        self.assertFalse((self.mock_root / "channel.md").exists())
        drafts = list(self.mock_root.glob("PASTE_DEVIN_*.txt"))
        self.assertEqual(len(drafts), 2)
        for draft in drafts:
            self.assertTrue(draft.name.isascii())
            content = draft.read_text(encoding="utf-8")
            self.assertTrue(content.startswith("DISPATCH GATE: Devin Sub\n"))
            self.assertNotIn("QUEUED", content)
            self.assertEqual(devin_brief_lint.lint_path(draft)["fit"], "GOOD")

    def test_generated_brief_matches_native_read_and_write_scope_contracts(self):
        analysis = orch.analyze_vibe("review the fixture", explicit_files=["scripts/synthetic.py"])
        with mock.patch.object(orch, "DOWNLOADS_DIR", self.mock_root):
            read, _ = orch.compose_harmony_brief(analysis, read_only=True)
            write, _ = orch.compose_harmony_brief(analysis)
        read_text = read.read_text(encoding="utf-8")
        write_text = write.read_text(encoding="utf-8")
        self.assertIn("Access: read-only", read_text.splitlines())
        self.assertIn("- 읽기 대상: scripts/synthetic.py", read_text.splitlines())
        self.assertNotIn("- 수정 허용: scripts/synthetic.py", read_text.splitlines())
        self.assertIn("- 수정 허용: scripts/synthetic.py", write_text.splitlines())

    def test_anchor_analysis_rag_triad_fit(self):
        idea = "RAG 검색 재랭킹 PromptBuilder 컨텍스트 최적화"
        analysis = orch.analyze_vibe(idea)
        self.assertEqual(analysis.anchor_category, "rag")
        self.assertEqual(analysis.role_fit, "TRIAD_DEVIN_THEN_SOL")
        self.assertIn("Zero-Result", analysis.agent_plus)

    def test_gear_specification_file_caps(self):
        idea = "전체 아키텍처 크로스 융합 점검"
        analysis = orch.analyze_vibe(idea, explicit_files=["a.java", "b.java", "c.java", "d.java", "e.java", "f.java", "g.java"])
        self.assertEqual(analysis.selected_gear, "hypernova")
        self.assertLessEqual(len(analysis.target_files), 6)

    def test_boltzmann_softmax_convergence(self):
        penalties = {
            "minor_warning": 0.2,
            "timeout": 0.6,
            "silent_failure": 0.95,
        }
        weights, tau, primary = orch.compute_boltzmann_weights(penalties)
        self.assertEqual(primary, "silent_failure")
        self.assertGreater(weights["silent_failure"], weights["timeout"])
        self.assertGreater(weights["timeout"], weights["minor_warning"])
        self.assertGreaterEqual(tau, 0.15)

    def test_signal_bus_channel_line_formatting(self):
        with mock.patch("agent_signal_bus.emit_channel_line") as mock_chan, \
             mock.patch("agent_signal_bus.emit_memsync_note") as mock_mem, \
             mock.patch("agent_signal_bus.emit_orchestra_signal") as mock_orch:
            mock_chan.return_value = (True, "OK")
            mock_mem.return_value = (True, "OK")
            mock_orch.return_value = (True, "OK")

            res = agent_signal_bus.broadcast_signal(
                from_agent="agy",
                to_agent="devin",
                kind="PLAN",
                item="Test item",
                files="Test.java",
                evidence="Test-Verify",
            )
            self.assertTrue(res["planes"]["channel"]["ok"])
            self.assertTrue(res["planes"]["memsync"]["ok"])
            self.assertTrue(res["planes"]["orchestra"]["ok"])
            mock_chan.assert_called_once()
            mock_mem.assert_called_once()
            mock_orch.assert_called_once()

    def test_bridge_devin_finding_to_codex(self):
        # Create a temp finding json with existing and non-existing files
        real_file = REPO_ROOT / "scripts" / "devin_runner.py"
        finding_data = {
            "findings": [
                {
                    "file": "scripts/devin_runner.py",
                    "line": 50,
                    "issue": "Timeout threshold adjustment needed",
                },
                {
                    "file": "non_existent_file.java",
                    "line": 999,
                    "issue": "Hallucinated file",
                }
            ]
        }
        finding_path = self.mock_root / "devin_result.json"
        finding_path.write_text(json.dumps(finding_data), encoding="utf-8")

        with mock.patch("agent_signal_bus.broadcast_signal") as mock_broadcast:
            mock_broadcast.return_value = {"ok": True}
            res = agent_signal_bus.bridge_devin_finding_to_codex(finding_path, topic="runner-tune")
            self.assertIsNotNone(res)
            mock_broadcast.assert_called_once()
            call_kwargs = mock_broadcast.call_args[1]
            self.assertEqual(call_kwargs["from_agent"], "devin")
            self.assertEqual(call_kwargs["to_agent"], "codex")
            self.assertEqual(call_kwargs["kind"], "DONE")
            self.assertIn("scripts/devin_runner.py:50", call_kwargs["files"])
            self.assertNotIn("non_existent_file.java", call_kwargs["files"])


if __name__ == "__main__":
    unittest.main()
