#!/usr/bin/env python3
"""test_agy_codex_sol.py — Unit tests for Antigravity Codex SOL 6.2 Ultra CLI Bridge."""
from datetime import datetime
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.agy_codex_sol import (
    DEFAULT_EFFORT,
    DEFAULT_MODEL,
    PC_CODEX_CAP,
    build_codex_argv,
    execute_codex_sol,
    get_active_codex_count,
    main,
    resolve_codex_exe,
    sanitize_token,
    write_temp_prompt,
)
from scripts import fleet_exec_trace


def _fake_proc(stdout_bytes: bytes = b"", stderr_bytes: bytes = b"", wait_side_effect=None, returncode: int = 0):
    proc = MagicMock()
    proc.stdin = MagicMock()
    proc.stdout = io.BytesIO(stdout_bytes)
    proc.stderr = io.BytesIO(stderr_bytes)
    if wait_side_effect is not None:
        proc.wait.side_effect = wait_side_effect
    else:
        proc.wait.return_value = returncode
    proc.returncode = returncode
    return proc


class TestAgyCodexSol(unittest.TestCase):
    @patch("subprocess.Popen")
    @patch("subprocess.run")
    @patch("scripts.agy_codex_sol.resolve_codex_exe", return_value=Path("codex.exe"))
    def test_managed_sol_refuses_api_login_without_spawning(self, _exe, run, popen):
        run.return_value = subprocess.CompletedProcess([], 0, "Logged in using an API key", "")
        with patch.dict(os.environ, {"OPENAI_API_KEY": "fixture", "AI_GATEWAY_API_KEY": "fixture"}):
            result = execute_codex_sol("synthetic task", model=DEFAULT_MODEL, subscription_only=True)
        self.assertEqual(result["reason"], "sol_oauth_unconfirmed")
        self.assertEqual(result["providerAttempts"], 0)
        self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])
        self.assertNotIn("AI_GATEWAY_API_KEY", run.call_args.kwargs["env"])
        self.assertIn('forced_login_method="chatgpt"', run.call_args.args[0])
        popen.assert_not_called()

    def test_sanitize_token(self):
        self.assertEqual(sanitize_token("Foo/Bar.java"), "foo-bar-java")
        self.assertEqual(sanitize_token("hello___world!"), "hello-world")
        self.assertEqual(sanitize_token("   "), "target")

    def test_pc_codex_cap_is_999(self):
        self.assertEqual(PC_CODEX_CAP, 999)

    def test_build_codex_argv_defaults(self):
        fake_exe = Path(r"C:\bin\codex.exe")
        argv = build_codex_argv(fake_exe)
        self.assertEqual(argv[0], str(fake_exe))
        self.assertEqual(argv[1], "exec")
        self.assertIn("-m", argv)
        self.assertEqual(argv[argv.index("-m") + 1], DEFAULT_MODEL)
        self.assertIn("-c", argv)
        self.assertIn(f'model_reasoning_effort="{DEFAULT_EFFORT}"', argv)
        self.assertIn("-s", argv)
        self.assertEqual(argv[argv.index("-s") + 1], "workspace-write")
        self.assertEqual(argv[-1], "-")  # stdin indicator

    def test_build_codex_argv_custom(self):
        fake_exe = Path(r"C:\bin\codex.exe")
        out_file = Path(r"C:\tmp\out.md")
        argv = build_codex_argv(
            codex_exe=fake_exe,
            model="gpt-6.1-sol",
            effort="high",
            output_last_file=out_file,
            profile="sol",
            danger_mode=True,
            ephemeral=True,
        )
        self.assertIn("-m", argv)
        self.assertEqual(argv[argv.index("-m") + 1], "gpt-6.1-sol")
        self.assertIn('model_reasoning_effort="high"', argv)
        self.assertIn("-p", argv)
        self.assertEqual(argv[argv.index("-p") + 1], "sol")
        self.assertIn("-o", argv)
        self.assertEqual(argv[argv.index("-o") + 1], str(out_file))
        self.assertIn("--ephemeral", argv)
        self.assertIn("--dangerously-bypass-approvals-and-sandbox", argv)

    def test_build_codex_argv_sandbox_readonly(self):
        argv = build_codex_argv(Path(r"C:\bin\codex.exe"), sandbox="read-only")
        self.assertEqual(argv[argv.index("-s") + 1], "read-only")

    def test_worker_roles_select_independent_effort_on_exec_and_resume(self):
        catalog = ("low", "medium", "high", "ultra")
        with patch("scripts.agy_codex_sol._dyn_alloc.read_supported_efforts", return_value=catalog):
            cases = (
                ("sol-verifier", "Read one result and verify the summary", None, "medium"),
                ("sol-architect", "Analyze cross-module architecture and multiple failures", "resume-fixture", "high"),
            )
            for role, prompt, session, expected in cases:
                with self.subTest(role=role, session=session):
                    argv = build_codex_argv(Path("codex.exe"), role=role, sandbox="read-only",
                                            prompt_hint=prompt, session_id=session)
                    self.assertIn(f'model_reasoning_effort="{expected}"', argv)
            explicit = build_codex_argv(Path("codex.exe"), role="sol-verifier", effort="ultra")
            self.assertIn('model_reasoning_effort="ultra"', explicit)
            # Explicit gpt-6.1-sol gets role-aware effort and compact limit while DEFAULT_MODEL stays gpt-6.2-sol
            self.assertEqual(DEFAULT_MODEL, "gpt-6.2-sol")
            argv_61 = build_codex_argv(
                Path("codex.exe"), model="gpt-6.1-sol", role="sol-verifier", sandbox="read-only",
                prompt_hint="Read one result and verify the summary",
            )
            self.assertIn('model_reasoning_effort="medium"', argv_61)
            self.assertTrue(any("model_auto_compact_token_limit=" in tok for tok in argv_61))

    @patch("scripts.agy_codex_sol.resolve_codex_exe", return_value=None)
    @patch("scripts.agy_codex_sol._dyn_alloc.read_supported_efforts", return_value=("low", "medium", "high", "ultra"))
    def test_review_effort_depends_on_focus_and_is_invariant_to_file_contents(self, _catalog, _exe):
        with tempfile.TemporaryDirectory() as td, redirect_stdout(io.StringIO()), \
             patch("scripts.agy_codex_sol.execute_codex_sol", wraps=execute_codex_sol) as execute:
            target = Path(td) / "fixture.txt"
            for text in ("Naming note", "Architecture note for a cross-module migration"):
                target.write_text(text, encoding="utf-8")
                self.assertEqual(main(["review", "--file", str(target), "--focus", "Check a spelling typo"]), 1)
                call = execute.call_args.kwargs
                self.assertIn(text, call["prompt_text"])
                self.assertEqual(execute_codex_sol(**call)["effort"], "medium")
            main(["review", "--file", str(target), "--focus", "Review cross-module architecture"])
            self.assertEqual(execute_codex_sol(**execute.call_args.kwargs)["effort"], "high")

    @patch.dict(os.environ, {"CODEX_EXE": r"C:\custom\codex.exe"})
    @patch("pathlib.Path.is_file")
    def test_resolve_codex_exe_env(self, mock_is_file):
        mock_is_file.return_value = True
        resolved = resolve_codex_exe()
        self.assertIsNotNone(resolved)
        self.assertEqual(str(resolved), r"C:\custom\codex.exe")

    @patch("scripts.agy_codex_sol.resolve_codex_exe")
    def test_execute_codex_sol_missing_exe(self, mock_resolve):
        mock_resolve.return_value = None
        res = execute_codex_sol("test prompt")
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "codex_executable_not_found")

    @patch("scripts.agy_codex_sol.get_active_codex_count")
    @patch("scripts.agy_codex_sol.resolve_codex_exe")
    def test_execute_codex_sol_capacity_cap(self, mock_resolve, mock_count):
        mock_resolve.return_value = Path(r"C:\bin\codex.exe")
        mock_count.return_value = PC_CODEX_CAP + 1
        res = execute_codex_sol("test prompt")
        self.assertFalse(res["ok"])
        self.assertIn("pc_codex_cap_exceeded", res["reason"])

    @patch("subprocess.Popen")
    @patch("scripts.agy_codex_sol.get_active_codex_count")
    @patch("scripts.agy_codex_sol.resolve_codex_exe")
    def test_execute_codex_sol_success(self, mock_resolve, mock_count, mock_popen):
        mock_resolve.return_value = Path(r"C:\bin\codex.exe")
        mock_count.return_value = 0
        mock_popen.return_value = _fake_proc(stdout_bytes=b'{"type":"turn.completed"}\n')

        with tempfile.TemporaryDirectory() as tmp_dir:
            with patch("scripts.agy_codex_sol.HANDOFF_ROOT", Path(tmp_dir)):
                res = execute_codex_sol("Verify math logic", action="test")
                self.assertTrue(res["ok"])
                self.assertEqual(res["exitCode"], 0)
                self.assertTrue(Path(res["sessionDir"]).is_dir())
                session = Path(res["sessionDir"])
                self.assertTrue((session / "meta.json").is_file())
                events = (session / "events.jsonl").read_text(encoding="utf-8")
                self.assertIn("turn.completed", events)
                meta = json.loads((session / "meta.json").read_text(encoding="utf-8"))
                self.assertEqual(meta["role"], "general")

        _, kwargs = mock_popen.call_args
        self.assertIn("creationflags", kwargs)
        if os.name == "nt":
            self.assertTrue(kwargs["creationflags"] & getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))

    @patch("subprocess.Popen")
    @patch("scripts.agy_codex_sol.get_active_codex_count")
    @patch("scripts.agy_codex_sol.resolve_codex_exe")
    def test_execute_codex_sol_exit_zero_turn_failed_is_failure(self, mock_resolve, mock_count, mock_popen):
        mock_resolve.return_value = Path(r"C:\bin\codex.exe")
        mock_count.return_value = 0
        mock_popen.return_value = _fake_proc(
            stdout_bytes=b'{"type":"turn.failed","error":{"message":"provider  interrupted   stream"}}\n',
            returncode=0,
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            with patch("scripts.agy_codex_sol.HANDOFF_ROOT", Path(tmp_dir)):
                res = execute_codex_sol("failing turn", action="test")
                self.assertFalse(res["ok"])
                self.assertEqual(res["exitCode"], 0)
                self.assertEqual(res["reason"], "turn_failed: provider interrupted stream")
                meta = json.loads((Path(res["sessionDir"]) / "meta.json").read_text(encoding="utf-8"))
                self.assertFalse(meta["ok"])
                self.assertEqual(meta["reason"], res["reason"])

    @patch("subprocess.Popen")
    @patch("scripts.agy_codex_sol.get_active_codex_count")
    @patch("scripts.agy_codex_sol.resolve_codex_exe")
    def test_execute_codex_sol_keeps_rollout_configuration_separate(self, mock_resolve, mock_count, mock_popen):
        mock_resolve.return_value = Path(r"C:\bin\codex.exe")
        mock_count.return_value = 0
        thread_id = "01a24006-a3b0-7700-8aa8-98c37f90fe8f"
        mock_popen.return_value = _fake_proc(
            stdout_bytes=(
                json.dumps({"type": "thread.started", "thread_id": thread_id})
                + "\n"
                + json.dumps({"type": "turn.completed", "turn_id": "current"})
                + "\n"
            ).encode("utf-8"),
            returncode=0,
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            sessions = tmp / "sessions"
            rollout_dir = sessions / "2026" / "12" / "04"
            rollout_dir.mkdir(parents=True)
            rollout = rollout_dir / f"rollout-2026-12-04T16-48-26-{thread_id}.jsonl"
            rollout.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": thread_id}}),
                json.dumps({"type": "turn_context", "payload": {"turn_id": "current", "model": "gpt-6.2-sol"}}),
                json.dumps({"type": "turn_context", "payload": {"turn_id": "other", "model": "other-model"}}),
            ]) + "\n", encoding="utf-8")

            with patch("scripts.agy_codex_sol.HANDOFF_ROOT", tmp / "handoff"), patch.dict(
                os.environ, {"AGY_CODEX_SESSIONS_DIR": str(sessions)}
            ):
                res = execute_codex_sol("fallback model observation", action="test")
                self.assertTrue(res["ok"])
                self.assertEqual(res["turnContextModel"], "gpt-6.2-sol")
                self.assertEqual(res["observedModel"], "")
                self.assertEqual(res["observedModelSource"], "not_observed")
                self.assertIn("rollout-2026-12-04T16-48-26-", res["turnContextModelSource"])
                meta = json.loads((Path(res["sessionDir"]) / "meta.json").read_text(encoding="utf-8"))
                self.assertEqual(meta["turnContextModel"], "gpt-6.2-sol")
                self.assertEqual(meta["observedModel"], "")
                self.assertEqual(meta["observedModelSource"], "not_observed")
                mock_popen.return_value = _fake_proc(stdout_bytes=(
                    json.dumps({"type": "thread.started", "thread_id": thread_id}) + "\n"
                    + json.dumps({"type": "turn.completed", "turn_id": "current",
                                  "response": {"model": "served-model"}})
                ).encode("utf-8"))
                result = execute_codex_sol("compare receiving turn", model="requested-model", action="test")
                self.assertEqual(result["requestedModel"], "requested-model")
                self.assertEqual(result["turnId"], "current")
                self.assertEqual(result["turnContextModel"], "gpt-6.2-sol")
                self.assertEqual(result["observedModel"], "served-model")

    @patch("subprocess.Popen")
    @patch("scripts.agy_codex_sol.get_active_codex_count")
    @patch("scripts.agy_codex_sol.resolve_codex_exe")
    def test_execute_codex_sol_same_second_keeps_receipts_isolated(self, mock_resolve, mock_count, mock_popen):
        mock_resolve.return_value = Path(r"C:\bin\codex.exe")
        mock_count.return_value = 0
        mock_popen.side_effect = lambda *args, **kwargs: _fake_proc(stdout_bytes=b'{"type":"turn.completed"}\n')
        fixed_time = datetime(2026, 12, 2, 12)
        with tempfile.TemporaryDirectory() as tmp_dir:
            with patch("scripts.agy_codex_sol.HANDOFF_ROOT", Path(tmp_dir)), patch("scripts.agy_codex_sol.dt.datetime") as clock:
                clock.now.return_value = fixed_time
                first = execute_codex_sol("First check", action="sol62-fallback")
                second = execute_codex_sol("Second check", action="sol62-fallback")
                self.assertTrue(first["ok"] and second["ok"])
                self.assertNotEqual(first["sessionDir"], second["sessionDir"])
                self.assertTrue((Path(first["sessionDir"]) / "prompt.txt").read_text(encoding="utf-8").startswith("First check"))
                self.assertTrue((Path(second["sessionDir"]) / "prompt.txt").read_text(encoding="utf-8").startswith("Second check"))

    @patch("subprocess.Popen")
    @patch("scripts.agy_codex_sol.get_active_codex_count")
    @patch("scripts.agy_codex_sol.resolve_codex_exe")
    def test_execute_codex_sol_timeout_terminates_owned_pid(self, mock_resolve, mock_count, mock_popen):
        mock_resolve.return_value = Path(r"C:\bin\codex.exe")
        mock_count.return_value = 0
        proc = _fake_proc(
            stdout_bytes=b'{"type":"partial.event"}\n',
            wait_side_effect=[subprocess.TimeoutExpired(cmd="codex", timeout=1), -9],
            returncode=-9,
        )
        mock_popen.return_value = proc

        with tempfile.TemporaryDirectory() as tmp_dir:
            with patch("scripts.agy_codex_sol.HANDOFF_ROOT", Path(tmp_dir)):
                res = execute_codex_sol("hang", action="test", timeout_sec=1)
                self.assertFalse(res["ok"])
                self.assertIn("timeout_after_1s", res["reason"])
                events = (Path(res["sessionDir"]) / "events.jsonl").read_text(encoding="utf-8")
                self.assertIn("partial.event", events)  # partial line preserved

        proc.terminate.assert_called_once()
        proc.kill.assert_not_called()  # terminate() succeeded; no wider kill

    @patch("subprocess.Popen")
    @patch("scripts.agy_codex_sol.get_active_codex_count")
    @patch("scripts.agy_codex_sol.resolve_codex_exe")
    def test_execute_codex_sol_fleet_trace(self, mock_resolve, mock_count, mock_popen):
        mock_resolve.return_value = Path(r"C:\bin\codex.exe")
        mock_count.return_value = 0
        mock_popen.return_value = _fake_proc(stdout_bytes=b"{}\n")

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            with patch("scripts.agy_codex_sol.HANDOFF_ROOT", tmp / "handoff"), patch(
                "scripts.fleet_exec_trace.TRACE_ROOT", tmp / "traces"
            ):
                res = execute_codex_sol(
                    "review this",
                    action="test",
                    role="sol-verifier",
                    sandbox="read-only",
                    fleet_id="fleet-test-1",
                )
                self.assertTrue(res["ok"])
                trace_json = tmp / "traces" / "fleet-test-1" / "trace.json"
                self.assertTrue(trace_json.is_file())
                rec = json.loads(trace_json.read_text(encoding="utf-8").splitlines()[0])
                self.assertEqual(rec["role"], "sol-verifier")
                self.assertEqual(rec["requested_model"], DEFAULT_MODEL)
                self.assertEqual(rec["outcome"], "ok")
                self.assertEqual(rec["evidence_ref"], res["sessionDir"])
                argv = mock_popen.call_args[0][0]
                self.assertEqual(argv[argv.index("-s") + 1], "read-only")

    def test_write_temp_prompt(self):
        p = write_temp_prompt("Sample prompt text for codex", tag="unittest")
        try:
            self.assertTrue(p.is_file())
            self.assertEqual(p.read_text(encoding="utf-8"), "Sample prompt text for codex")
        finally:
            if p.is_file():
                p.unlink()

    def test_timeout_raised_and_exec_resume_argv_and_thread_extraction(self):
        import tempfile
        from scripts.agy_codex_sol import DEFAULT_TIMEOUT_SEC, _extract_event_ids, build_codex_argv
        self.assertGreaterEqual(DEFAULT_TIMEOUT_SEC, 600)
        argv = build_codex_argv(Path("codex.exe"), session_id="01a2228e-0000-0000-0000-000000000001", sandbox="read-only")
        self.assertEqual(argv[:3], ["codex.exe", "exec", "resume"])
        self.assertIn('sandbox_mode="read-only"', argv)
        self.assertEqual(argv[-2:], ["01a2228e-0000-0000-0000-000000000001", "-"])
        self.assertNotIn("-C", argv)
        with tempfile.TemporaryDirectory() as td:
            ev = Path(td) / "events.jsonl"
            ev.write_text('{"type":"thread.started","thread_id":"thr-123"}\n', encoding="utf-8")
            self.assertEqual(_extract_event_ids(ev), ("thr-123", ""))

        resumed = build_codex_argv(
            Path("codex.exe"), session_id="01a2228e-0000-0000-0000-000000000001",
            profile="sol", sandbox="read-only",
        )
        self.assertEqual(resumed[:5], ["codex.exe", "-p", "sol", "exec", "resume"])
        self.assertEqual(resumed.count("-p"), 1)


if __name__ == "__main__":
    unittest.main()
