"""BAT browser-intent regressions using private native CMD fixtures.

The shell-association case opens only the private BAT copy whose PowerShell
executor has already been replaced by the recorder. Boundary cases also bind
parameters with a synthetic child under Windows PowerShell 5.1.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("bat_recorder", ROOT / "scripts/test_bat_default_no_gpu.py")
recorder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recorder)


def invocation(*, command_line="native_c", env_overrides=None, extra=(), spaces=False,
               shell_association=False, exit_code=0):
    run_original = recorder.subprocess.run
    mkdir_original = recorder.tempfile.mkdtemp

    def make_fixture(*args, **kwargs):
        if spaces:
            kwargs["prefix"] = "awx-bat-nogpu- fixture with spaces-"
        return mkdir_original(*args, **kwargs)

    def controlled_input(*args, **kwargs):
        env = dict(kwargs["env"])
        if command_line == "native_c":
            env.pop("CMDCMDLINE", None)
        env.update(env_overrides or {})
        kwargs["env"] = env
        if not shell_association:
            return run_original(*args, **kwargs)
        work = Path(kwargs["cwd"]).resolve()
        temp_root = Path(tempfile.gettempdir()).resolve()
        assert work.is_relative_to(temp_root) and work.name.startswith("awx-bat-nogpu-")
        producer = work / "Start-RAG.bat"
        assert "powershell.exe" not in producer.read_text(encoding="utf-8").lower()
        quote = lambda value: "'" + str(value).replace("'", "''") + "'"
        # Windows file association (the double-click execution path), hidden.
        # The only opened file is the already-mocked private fixture above.
        command = ("$ErrorActionPreference='Stop'; $demoFixtureProcess = Start-Process "
                   "-FilePath " + quote(producer) + " -WorkingDirectory " + quote(work)
                   + " -WindowStyle Hidden -Wait -PassThru; exit $demoFixtureProcess.ExitCode")
        powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        return run_original([str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command], **kwargs)

    recorder.subprocess.run = controlled_input
    recorder.tempfile.mkdtemp = make_fixture
    try:
        calls, exits = recorder.recorded_invocation("Start-RAG.bat", extra, interactive=True, exit_code=exit_code)
    finally:
        recorder.subprocess.run = run_original
        recorder.tempfile.mkdtemp = mkdir_original
    assert len(calls) == 1 and exits == [exit_code]
    assert recorder.no_gpu_switches(calls[0]) == ["-NoGpu"]
    return calls[0]


def rejected_invocation(extra, *, env_overrides=None):
    """Observe explicit usage rejection; the product executor must never run."""
    original_run = recorder.subprocess.run
    observed = {}

    def observe(*args, **kwargs):
        env = dict(kwargs["env"])
        env.pop("CMDCMDLINE", None)
        env.update(env_overrides or {})
        kwargs["env"] = env
        result = original_run(*args, **kwargs)
        record = Path(env["AWX_BAT_MOCK_RECORD"])
        observed.update(exit=result.returncode, executorRecorded=record.exists(),
                        stdout=result.stdout.decode("utf-8", errors="replace"))
        return result

    recorder.subprocess.run = observe
    try:
        try:
            recorder.recorded_invocation("Start-RAG.bat", extra)
        except AssertionError as error:
            if not str(error).startswith("mock-recorder-not-reached"):
                raise
    finally:
        recorder.subprocess.run = original_run
    assert observed, "native CMD did not complete"
    return observed


def browser_switches(args):
    return [x for x in args if x.lower().split(":", 1)[0] == "-openbrowser"]


@unittest.skipUnless(os.name == "nt", "native CMD/file-association recorder requires Windows")
class BatOpenBrowserContract(unittest.TestCase):
    def test_native_c_human_opens_browser(self):
        self.assertEqual(browser_switches(invocation()), ["-OpenBrowser"])

    def test_existing_k_control_opens_browser(self):
        self.assertEqual(browser_switches(invocation(command_line="injected_k")), ["-OpenBrowser"])

    def test_explicit_browser_native_c_is_forwarded_once(self):
        self.assertEqual(browser_switches(invocation(extra=("-OpenBrowser",))), ["-OpenBrowser"])

    def test_explicit_browser_k_is_forwarded_once(self):
        for value in ("-OpenBrowser", "-oPeNbRoWsEr"):
            with self.subTest(value=value):
                self.assertEqual(browser_switches(invocation(command_line="injected_k", extra=(value,))), [value])

    def test_literal_browser_booleans_reject_before_executor_with_usage(self):
        for value in ("-OpenBrowser:$false", "-OpenBrowser:$true", "-oPeNbRoWsEr:$FaLsE"):
            with self.subTest(value=value):
                result = rejected_invocation((value,))
                self.assertEqual(result["exit"], 2)
                self.assertFalse(result["executorRecorded"])
                self.assertIn("reason=unsupported-browser-boolean", result["stdout"])
                self.assertIn("[USAGE]", result["stdout"])
                self.assertIn("Launcher exit code: 2", result["stdout"])

    def test_explicit_headless_ci_and_agent_markers_are_respected(self):
        for name in ("AWX_RAG_NO_PAUSE", "CI", "CONTINUOUS_INTEGRATION", "NONINTERACTIVE", "CODEX_THREAD_ID", "DEVIN"):
            with self.subTest(marker=name):
                self.assertEqual(browser_switches(invocation(env_overrides={name: "1"})), [])

    def test_explicit_false_in_ci_rejects_without_executor(self):
        result = rejected_invocation(("-OpenBrowser:$false",), env_overrides={"CI": "1"})
        self.assertEqual(result["exit"], 2)
        self.assertFalse(result["executorRecorded"])
        self.assertIn("reason=unsupported-browser-boolean", result["stdout"])
        self.assertIn("[USAGE]", result["stdout"])

    def test_space_path_and_quoted_arguments_are_preserved(self):
        extra = ("-TimeoutSeconds", "321", "-Models", "fixture argument with spaces -OpenBrowser:$false")
        args = invocation(spaces=True, extra=extra)
        self.assertEqual(args[-len(extra):], list(extra))
        self.assertEqual(browser_switches(args), ["-OpenBrowser"])

    def test_shell_association_mock_opens_browser_intent_with_space_path(self):
        self.assertEqual(browser_switches(invocation(shell_association=True, spaces=True)), ["-OpenBrowser"])

    def test_shell_association_mock_respects_explicit_headless(self):
        self.assertEqual(browser_switches(invocation(shell_association=True, env_overrides={"AWX_RAG_NO_PAUSE": "1"})), [])

    def test_existing_process_policy_arguments_are_preserved(self):
        args = invocation(env_overrides={"AWX_RAG_NO_PAUSE": "1"})
        self.assertEqual(args.count("-ExecutionPolicy"), 1)
        self.assertEqual(args[args.index("-ExecutionPolicy") + 1], "Bypass")
        self.assertIn("-NoProfile", args)

    def test_child_failure_exit_is_preserved(self):
        args = invocation(env_overrides={"AWX_RAG_NO_PAUSE": "1"}, exit_code=17)
        self.assertEqual(browser_switches(args), [])

    def test_browser_booleans_reject_before_sync_models_and_hooks(self):
        for value in ("true", "false"):
            with self.subTest(value=value):
                result, events, _ = recorder.native_start_rag((f"-OpenBrowser:${value}",))
                self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))
                self.assertIn(b"reason=unsupported-browser-boolean", result.stdout)
                self.assertIn(b"[USAGE]", result.stdout)
                self.assertEqual(events, [])

    def test_headless_environment_controls_bound_browser_switch(self):
        for value in ("0", "1"):
            with self.subTest(value=value):
                result, events, _ = recorder.native_start_rag(("-CheckOnly",), headless=value)
                self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
                child_events = [event for event in events if event.startswith("child:")]
                self.assertEqual(len(child_events), 1, events)
                child = json.loads(child_events[0].removeprefix("child:"))
                self.assertEqual(child["headlessEnv"], value)
                self.assertEqual(child["openBrowser"], value == "0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
