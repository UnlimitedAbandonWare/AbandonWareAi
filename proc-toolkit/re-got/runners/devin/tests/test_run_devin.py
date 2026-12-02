import contextlib
import hashlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock


HERE = Path(__file__).resolve().parents[1]
SCRIPT = HERE / "run_devin.py"
PROJECT_ROOT = HERE.parents[3]
RUN_ID = "brief-" + "a" * 24
MODULE_SPEC = importlib.util.spec_from_file_location("re_got_run_devin", SCRIPT)
runner = importlib.util.module_from_spec(MODULE_SPEC)
MODULE_SPEC.loader.exec_module(runner)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix=".test-", dir=HERE)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.out = self.root / "out"
        self.spec_path = self.root / "spec.json"
        self.spec = {
            "id": "synthetic-test",
            "runner": "devin",
            "brief": "Check the synthetic fixture; do not call a model.",
            "workdir": str(PROJECT_ROOT),
            "timeout_s": 1,
            "dry_run": True,
            "out_dir": str(self.out),
            "cap": 20,
        }

    def invoke(self, *extra, cli=False):
        self.spec_path.write_text(json.dumps(self.spec), encoding="utf-8")
        args = ["--spec", str(self.spec_path), *extra]
        if cli:
            child = subprocess.run(
                [sys.executable, "-B", str(SCRIPT), *args],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            self.assertEqual(child.stderr, b"")
            code = child.returncode
        else:
            with contextlib.redirect_stdout(io.StringIO()):
                code = runner.main(args)
        return code, json.loads((self.out / "result.json").read_text(encoding="utf-8"))

    def managed_child(self, command, workdir, *, state="DONE", reason="", verdict="DONE",
                      exit_code=0, error_code=None, stderr=b"", run_dir=None, wrong_digest=False):
        self.assertEqual(workdir, PROJECT_ROOT)
        self.assertEqual(Path(command[2]).name, "devin_sub.py")
        self.assertEqual(command[:2], [sys.executable, "-B"])
        child = mock.Mock(returncode=exit_code)
        if command[3] == "submit-brief":
            brief = Path(command[4])
            self.assertRegex(brief.name, r"^PASTE_DEVIN_.+\.txt$")
            self.assertEqual(brief.read_bytes(), (self.out / "final.txt").read_bytes())
            self.assertIn(b"[AWX][api-spend]", brief.read_bytes())
            self.brief_digest = hashlib.sha256(brief.read_bytes()).hexdigest()
            payload = {"ok": exit_code == 0, "subRunId": RUN_ID, "state": "PENDING",
                       "sourceBriefSha256": self.brief_digest}
        else:
            self.assertEqual(command[3:], ["status", "--run-id", RUN_ID])
            row = {"run_id": RUN_ID, "state": state, "reason": reason, "verdict": verdict,
                   "started": state != "PENDING", "returned": state == "DONE",
                   "sourceBriefSha256": "0" * 64 if wrong_digest else self.brief_digest,
                   "requestedModel": "swe-2-1-max", "modelSeen": "swe-2-1-max",
                   "reasoningEffort": "max", "devin_run_dir": str(run_dir) if run_dir else ""}
            if error_code is not None:
                row["exitCode"] = error_code
            payload = {"ok": exit_code == 0, "runs": [row]}
        child.communicate.return_value = (json.dumps(payload).encode("utf-8"), stderr)
        return child

    def test_cli_dry_run_contract_and_exact_dispatch_flags(self):
        self.spec["model"] = "swe-2-1-max"
        code, result = self.invoke(cli=True)
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "dry_run")
        self.assertEqual(result["exit_code"], code)
        self.assertEqual(set(result), {
            "id", "runner", "status", "exit_code", "model", "effort",
            "cmd", "elapsed_ms", "error_class", "last_message_path",
        })
        self.assertEqual(result["model"], "swe-2-1-max")
        self.assertIsInstance(result["effort"], str)
        self.assertIsInstance(result["elapsed_ms"], int)
        command = result["cmd"]
        self.assertEqual(command[:2], [sys.executable, "-B"])
        self.assertEqual(Path(command[2]).name, "devin_sub.py")
        self.assertEqual(command[3], "submit-brief")
        self.assertEqual(Path(command[4]).parent, self.out)
        self.assertRegex(Path(command[4]).name, r"^PASTE_DEVIN_.+\.txt$")
        self.assertEqual(command[5:], ["--mode", "smart", "--model", "swe-2-1-max"])
        final = (self.out / "final.txt").read_text(encoding="utf-8")
        self.assertIn("## re-got prehook", final)
        self.assertIn("[AWX][api-spend]", final)
        self.assertIn(self.spec["brief"], final)
        self.assertIsNone(result["last_message_path"])
        self.assertLessEqual(len((self.out / "result.md").read_text().splitlines()), 30)

    def test_dry_run_does_not_spawn_or_count_processes(self):
        with mock.patch.object(runner.subprocess, "Popen") as spawn:
            code, result = self.invoke()
        spawn.assert_not_called()
        self.assertEqual((code, result["status"]), (0, "dry_run"))

    def test_cli_cap_full_override_twenty(self):
        self.spec["dry_run"] = False
        code, result = self.invoke("--count-override", "20", cli=True)
        self.assertEqual((code, result["status"], result["exit_code"]), (2, "cap_full", 2))
        self.assertIsNone(result["error_class"])

    def test_cap_full_never_starts_child(self):
        self.spec["dry_run"] = False
        with mock.patch.object(runner, "start_child") as start:
            code, result = self.invoke("--count-override", "21")
        start.assert_not_called()
        self.assertEqual((code, result["status"]), (2, "cap_full"))

    def test_fake_child_timeout_returns_without_stopping_child(self):
        self.spec["dry_run"] = False
        children = []

        def fake_start(command, workdir):
            child = subprocess.Popen(
                [sys.executable, "-B", "-c", "import time; time.sleep(1.8)"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            children.append(child)
            return child

        started = time.monotonic()
        try:
            with mock.patch.object(runner, "start_child", side_effect=fake_start):
                code, result = self.invoke("--count-override", "0")
            self.assertEqual((code, result["status"], result["error_class"]), (3, "timeout", "timeout"))
            self.assertLess(time.monotonic() - started, 1.65)
            self.assertIsNone(children[0].poll(), "Timeout must leave the fake child alive")
        finally:
            for child in children:
                child.communicate(timeout=5)

    def test_child_success_exports_last_message(self):
        self.spec["dry_run"] = False
        run_dir = self.root / "runs" / "test-native"
        run_dir.mkdir(parents=True)
        export = run_dir / "conversation.export"
        export.write_text('{"message":"synthetic"}', encoding="utf-8")
        with mock.patch.object(runner, "DISPATCH_RUNS_DIR", run_dir.parent, create=True), mock.patch.object(
            runner, "start_child", side_effect=lambda cmd, cwd: self.managed_child(cmd, cwd, run_dir=run_dir)
        ) as start:
            code, result = self.invoke("--count-override", "0")
        self.assertEqual((code, result["status"]), (0, "ok"))
        self.assertEqual(result["last_message_path"], str(export))
        self.assertEqual([call.args[0][3] for call in start.call_args_list], ["submit-brief", "status"])

    def test_child_failure_and_permission_are_not_retried(self):
        self.spec["dry_run"] = False
        for child_code, error_class in [(7, "crash"), (401, "permission"), (403, "permission"), (429, "permission")]:
            with self.subTest(child_code=child_code):
                with mock.patch.object(runner, "start_child", side_effect=lambda cmd, cwd: self.managed_child(
                    cmd, cwd, state="FAILED", verdict="FAILED", error_code=child_code
                )) as start:
                    code, result = self.invoke("--count-override", "0")
                self.assertEqual((code, result["status"], result["error_class"]), (2, "fail", error_class))
                self.assertEqual([call.args[0][3] for call in start.call_args_list], ["submit-brief", "status"])

    def test_permission_output_is_classified_without_logging_it(self):
        self.spec["dry_run"] = False
        child = mock.Mock(returncode=1)
        child.communicate.return_value = (b"", b"HTTP 429 synthetic-private-response")
        with mock.patch.object(runner, "start_child", return_value=child):
            code, result = self.invoke("--count-override", "0")
        self.assertEqual((code, result["error_class"]), (2, "permission"))
        self.assertNotIn("synthetic-private-response", (self.out / "result.json").read_text())
        self.assertNotIn("synthetic-private-response", (self.out / "result.md").read_text())

    def test_missing_binary_is_handled(self):
        self.spec["dry_run"] = False
        with mock.patch.object(runner, "start_child", side_effect=FileNotFoundError):
            code, result = self.invoke("--count-override", "0")
        self.assertEqual((code, result["status"]), (2, "blocked"))

    def test_legacy_model_is_forwarded_and_paid_model_is_blocked(self):
        self.spec.update(dry_run=False, model="swe-2-max")
        with mock.patch.object(runner, "start_child", side_effect=self.managed_child) as start:
            code, result = self.invoke("--count-override", "0")
        self.assertEqual((code, result["cmd"][-1]), (0, "swe-2-max"))
        self.spec["model"] = "swe-2-1-lightning"
        with mock.patch.object(runner, "start_child") as start:
            code, result = self.invoke("--count-override", "0")
        start.assert_not_called()
        self.assertEqual((code, result["status"], result["error_class"]), (2, "blocked", "permission"))

    def test_managed_receipt_429_no_replay_without_child_exit_failure(self):
        self.spec["dry_run"] = False
        with mock.patch.object(runner, "start_child", side_effect=lambda cmd, cwd: self.managed_child(
            cmd, cwd, state="NEEDS_CONFIRM", reason="rate_limit_no_replay", verdict="RATE_LIMITED"
        )) as start:
            code, result = self.invoke("--count-override", "0")
        self.assertEqual((code, result["status"], result["error_class"]), (2, "fail", "permission"))
        self.assertEqual([call.args[0][3] for call in start.call_args_list], ["submit-brief", "status"])

    def test_native_completion_without_sub_format_report_requires_exact_clean_proof(self):
        self.spec["dry_run"] = False
        run = self.root / "runs" / "native-fixture"
        native_path = run / "runner-output" / "run.json"
        native_path.parent.mkdir(parents=True)
        native = {
            "scope": "devin-dispatch", "runId": "fixture", "exitCode": 0,
            "launchObservation": {"confirmed": True, "state": "started"},
            "processExit": {"confirmed": True},
        }
        native_path.write_text(json.dumps(native), encoding="utf-8")
        stop_path = run / "dispatch-stop.json"
        stop = {"runId": "fixture", "processExitConfirmed": True, "commandSucceeded": True}
        for fields, expected in [
            ({}, (0, "ok", None)),
            ({"runId": "other-fixture"}, (2, "fail", "crash")),
            ({"processExitConfirmed": False}, (2, "fail", "crash")),
            ({"providerFailure": "auth"}, (2, "fail", "permission")),
        ]:
            with self.subTest(fields=fields):
                stop_path.write_text(json.dumps({**stop, **fields}), encoding="utf-8")
                with mock.patch.object(runner, "DISPATCH_RUNS_DIR", run.parent), mock.patch.object(
                    runner, "start_child", side_effect=lambda cmd, cwd: self.managed_child(
                        cmd, cwd, state="NEEDS_CONFIRM", run_dir=run
                    ),
                ) as start:
                    code, result = self.invoke("--count-override", "0")
                self.assertEqual((code, result["status"], result["error_class"]), expected)
                self.assertEqual([call.args[0][3] for call in start.call_args_list], ["submit-brief", "status"])

    def test_pending_status_observes_same_run_without_resubmitting(self):
        self.spec["dry_run"] = False
        states = iter(["PENDING", "RUNNING", "DONE"])

        def fake_start(command, workdir):
            if command[3] == "submit-brief":
                self.assertEqual(command[-1], "swe-2-1-max")
                return self.managed_child(command, workdir)
            return self.managed_child(command, workdir, state=next(states))

        with mock.patch.object(runner, "start_child", side_effect=fake_start) as start, \
             mock.patch.object(runner.time, "sleep"):
            code, result = self.invoke("--count-override", "0")
        self.assertEqual((code, result["status"]), (0, "ok"))
        self.assertEqual([call.args[0][3] for call in start.call_args_list], ["submit-brief", "status", "status", "status"])

    def test_receipt_with_wrong_brief_digest_cannot_be_accepted(self):
        self.spec["dry_run"] = False
        with mock.patch.object(runner, "start_child", side_effect=lambda cmd, cwd: self.managed_child(
            cmd, cwd, wrong_digest=True
        )):
            code, result = self.invoke("--count-override", "0")
        self.assertEqual((code, result["status"], result["error_class"]), (2, "fail", "schema"))

    def test_foreign_workdir_blocks_managed_submit(self):
        self.spec.update(dry_run=False, workdir=str(self.root))
        with mock.patch.object(runner, "start_child") as start:
            code, result = self.invoke("--count-override", "0")
        start.assert_not_called()
        self.assertEqual((code, result["status"], result["error_class"]), (2, "blocked", "permission"))

    def test_count_failure_blocks_launch(self):
        self.spec["dry_run"] = False
        with mock.patch.object(runner, "count_devin_roots", side_effect=PermissionError), mock.patch.object(runner, "start_child") as start:
            code, result = self.invoke()
        start.assert_not_called()
        self.assertEqual((code, result["status"], result["error_class"]), (2, "blocked", "permission"))

    def test_count_uses_win32_process_query_and_validates_answer(self):
        child = mock.Mock(returncode=0)
        child.communicate.return_value = (b"12", None)
        with mock.patch.object(runner.os, "name", "nt"), mock.patch.object(runner.subprocess, "Popen", return_value=child) as spawn:
            self.assertEqual(runner.count_devin_roots(), 12)
        command = spawn.call_args.args[0]
        self.assertIn("Win32_Process", command[-1])
        self.assertIn("devin.exe", command[-1])
        self.assertIn("--prompt-file", command[-1])
        child.communicate.assert_called_once_with(timeout=5)
        child.communicate.return_value = (b"not-a-count", None)
        with mock.patch.object(runner.os, "name", "nt"), mock.patch.object(runner.subprocess, "Popen", return_value=child):
            with self.assertRaises(PermissionError):
                runner.count_devin_roots()

    def test_brief_path_is_spec_relative(self):
        del self.spec["brief"]
        self.spec["brief_path"] = "brief-source.txt"
        self.spec["workdir"] = "."
        (self.root / "brief-source.txt").write_text("synthetic-file-brief", encoding="utf-8")
        code, result = self.invoke()
        self.assertEqual(code, 0)
        self.assertIn("synthetic-file-brief", (self.out / "final.txt").read_text())

    def test_malformed_specs_are_schema_blocked_without_spawning(self):
        for field, value in [("runner", "codex"), ("timeout_s", True), ("timeout_s", 0), ("cap", -1), ("dry_run", "true"), ("id", None)]:
            original = self.spec[field]
            with self.subTest(field=field, value=value), mock.patch.object(runner.subprocess, "Popen") as spawn:
                self.spec[field] = value
                code, result = self.invoke()
                self.assertEqual((code, result["status"], result["error_class"]), (2, "blocked", "schema"))
                spawn.assert_not_called()
            self.spec[field] = original

    def test_secret_named_brief_is_rejected_without_reading(self):
        del self.spec["brief"]
        self.spec["brief_path"] = ".env.shared"
        code, result = self.invoke()
        self.assertEqual((code, result["error_class"]), (2, "permission"))

    def test_artifact_collision_does_not_overwrite_input(self):
        del self.spec["brief"]
        self.out.mkdir()
        source = self.out / "final.txt"
        source.write_text("preserve-synthetic-input", encoding="utf-8")
        self.spec["brief_path"] = str(source)
        code, result = self.invoke()
        self.assertEqual((code, result["error_class"]), (2, "schema"))
        self.assertEqual(source.read_text(), "preserve-synthetic-input")

    def test_shared_prehook_cli_interface_is_used_when_available(self):
        prehook = self.root / "prehook.py"
        prehook.write_text(
            "import argparse\nfrom pathlib import Path\np=argparse.ArgumentParser()\n"
            "p.add_argument('--in',dest='source');p.add_argument('--out');p.add_argument('--runner')\n"
            "a=p.parse_args()\nassert a.runner=='devin'\n"
            "Path(a.out).write_text('## re-got prehook\\n[AWX][api-spend] synthetic-shared\\n'+Path(a.source).read_text())\n",
            encoding="utf-8",
        )
        with mock.patch.object(runner, "SHARED_PREHOOK", prehook):
            code, result = self.invoke()
        self.assertEqual(code, 0)
        self.assertIn("synthetic-shared", (self.out / "final.txt").read_text())

    def test_broken_shared_prehook_blocks_child(self):
        prehook = self.root / "broken-prehook.py"
        prehook.write_text("raise SystemExit(2)\n", encoding="utf-8")
        with mock.patch.object(runner, "SHARED_PREHOOK", prehook), mock.patch.object(runner, "start_child") as start:
            code, result = self.invoke()
        self.assertEqual((code, result["status"]), (2, "blocked"))
        start.assert_not_called()

    def test_silent_prehook_cannot_reuse_a_stale_guarded_prompt(self):
        self.out.mkdir()
        (self.out / "final.txt").write_text("## re-got prehook\n[AWX][api-spend] stale-brief", encoding="utf-8")
        prehook = self.root / "silent-prehook.py"
        prehook.write_text("raise SystemExit(0)\n", encoding="utf-8")
        with mock.patch.object(runner, "SHARED_PREHOOK", prehook):
            code, result = self.invoke()
        self.assertEqual((code, result["status"], result["error_class"]), (2, "blocked", "schema"))

    def test_unchanged_old_export_is_not_reported_as_current_output(self):
        self.spec["dry_run"] = False
        self.out.mkdir()
        (self.out / "last_message.json").write_text('{"message":"stale"}', encoding="utf-8")
        with mock.patch.object(runner, "start_child", side_effect=self.managed_child):
            code, result = self.invoke("--count-override", "0")
        self.assertEqual((code, result["status"]), (0, "ok"))
        self.assertIsNone(result["last_message_path"])

    def test_fallback_prehook_is_idempotent_and_reuses_dispatch_preamble(self):
        fallback_spec = importlib.util.spec_from_file_location("local_prehook", HERE / "prehook_fallback.py")
        fallback = importlib.util.module_from_spec(fallback_spec)
        fallback_spec.loader.exec_module(fallback)
        preamble = self.root / "PREAMBLE.txt"
        preamble.write_text("synthetic-dispatch-guard", encoding="utf-8")
        first = fallback.apply_prehook("synthetic-brief", "devin", preamble)
        self.assertEqual(first, fallback.apply_prehook(first, "devin", preamble))
        self.assertIn("synthetic-dispatch-guard", first)
        self.assertIn("401/403/429", first)

    def test_grep_source_has_no_process_stopping_calls(self):
        forbidden = re.compile(
            r"\.(?:kill|terminate|send_signal|suspend|nice)\s*\(|"
            r"\b(?:taskkill|Stop-Process|TerminateProcess|os\.system)\b|"
            r"\bshell\s*=\s*True"
        )
        for source in [SCRIPT, HERE / "prehook_fallback.py"]:
            with self.subTest(source=source.name):
                self.assertIsNone(forbidden.search(source.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
