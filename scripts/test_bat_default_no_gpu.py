"""Real CMD checks with private recorder and PowerShell parameter-binding fixtures.

Never runs a project PowerShell script, server, model, Gradle, or GPU operation.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PS_EXE = r'"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"'
AGENT_ENV = (
    "DEVIN", "AGENT_SESSION", "AWX_AGENT_WORKER", "CI",
    "CONTINUOUS_INTEGRATION", "CODEX", "CODEX_SESSION", "CODEX_THREAD_ID",
    "ANTIGRAVITY", "AGY_SESSION", "NONINTERACTIVE", "AWX_RAG_NO_PAUSE",
    "AWX_HEADLESS", "AWX_NONINTERACTIVE",
)


def recorded_invocation(name, args=(), *, interactive=False, exit_code=0, repeats=1):
    source_bytes = (ROOT / name).read_bytes()
    source = source_bytes.decode("utf-8")
    expected_calls = 2 if name == "Start-RAG.bat" else 1
    if source.count(PS_EXE) != expected_calls:
        raise AssertionError("unrecognized-producer-executable")
    temp_root = Path(tempfile.gettempdir()).resolve()
    work = Path(tempfile.mkdtemp(prefix="awx-bat-nogpu-")).resolve()
    safe_cleanup = work.is_relative_to(temp_root) and work.name.startswith("awx-bat-nogpu-")
    if not safe_cleanup:
        raise AssertionError("unexpected-fixture-path")
    try:
        recorder = work / "record.py"
        record = work / "arguments.jsonl"
        recorder.write_text(
            "import json,os,sys\n"
            "with open(os.environ['AWX_BAT_MOCK_RECORD'],'a',encoding='utf-8') as out:\n"
            " out.write(json.dumps(sys.argv[1:])+'\\n')\n",
            encoding="utf-8",
        )
        stub = work / "record-powershell.cmd"
        stub.write_text(
            '@echo off\nset "AWX_RAG_NO_PAUSE=1"\n'
            f'"{sys.executable}" "{recorder}" %*\n'
            f'exit /b {exit_code}\n',
            encoding="utf-8",
        )
        producer = work / name
        mocked = source.replace(PS_EXE, f'call "{stub}"')
        if "powershell.exe" in mocked.lower():
            raise AssertionError("unmocked-powershell-executable")
        mocked_bytes = mocked.encode("utf-8")
        if (mocked_bytes.count(b"\r\n"), mocked_bytes.count(b"\n")) != (
            source_bytes.count(b"\r\n"), source_bytes.count(b"\n"),
        ):
            raise AssertionError("producer-line-endings-were-normalized")
        producer.write_bytes(mocked_bytes)
        # The main launcher checks that its child exists before invoking the recorder.
        scripts = work / "scripts"
        scripts.mkdir()
        (scripts / "start_rag_stack.ps1").touch()
        env = os.environ.copy()
        for key in AGENT_ENV:
            env.pop(key, None)
        env["CMDCMDLINE"] = "cmd.exe /k" if interactive else "cmd.exe /c fixture"
        env["AWX_BAT_MOCK_RECORD"] = str(record)
        if not interactive:
            env["AWX_RAG_NO_PAUSE"] = "1"
        cmd_exe = os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe")
        command = f'"{cmd_exe}" /d /s /c ""{producer}"'
        if args:
            command += " " + subprocess.list2cmdline(list(args))
        command += '"'
        exits = []
        for _ in range(repeats):
            result = subprocess.run(
                command,
                cwd=work, env=env, capture_output=True, timeout=15,
            )
            exits.append(result.returncode)
        if not record.exists():
            raise AssertionError("mock-recorder-not-reached: exits=" + repr(exits)
                                 + " stderr=" + result.stderr.decode(errors="replace")[:400])
        calls = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]
        if len(calls) != repeats:
            raise AssertionError("unexpected-executor-call-count")
        return calls, exits
    finally:
        if safe_cleanup and work.is_relative_to(temp_root) and work.name.startswith("awx-bat-nogpu-"):
            shutil.rmtree(work)


def no_gpu_switches(args):
    return [arg for arg in args if arg.lower().split(":", 1)[0] == "-nogpu"]


def native_start_rag(args=(), *, headless="0", child_exit=0, missing_script=False,
                     fail_cd=False):
    """Run the live BAT in a private tree with synthetic scripts at its boundaries."""
    source = (ROOT / "Start-RAG.bat").read_bytes()
    with tempfile.TemporaryDirectory(prefix="awx-bat-boundary-") as directory:
        base = Path(directory)
        work = base / "RAG 테스트 (fixture)"
        scripts = work / "scripts"
        scripts.mkdir(parents=True)
        producer = work / "Start-RAG.bat"
        if fail_cd:
            # Keep cmd's real cd and error branch, but point the copied BAT at
            # a missing directory. Start the process outside the launcher tree.
            cd = b'cd /d "%~dp0" || ('
            if source.count(cd) != 1:
                raise AssertionError("launcher-directory-check-changed")
            source = source.replace(cd, b'cd /d "%~dp0missing-fixture-directory" || (')
        producer.write_bytes(source)

        events_file = base / "events.txt"
        (scripts / "chatgpt_oauth_flow.py").write_text(
            "import os\n"
            "from pathlib import Path\n"
            "import sys\n"
            "with Path(os.environ['AWX_BAT_FIXTURE_EVENTS']).open('a', encoding='ascii') as log:\n"
            "    log.write('sync:' + ' '.join(sys.argv[1:]) + '\\n')\n",
            encoding="ascii",
        )
        for hook, exit_code in (("bat_run_hook", 31), ("bat_policy_preflight", 47)):
            (scripts / f"{hook}.cmd").write_text(
                '@echo off\n'
                f'>>"%AWX_BAT_FIXTURE_EVENTS%" echo {hook}:%1:%3\n'
                f'exit /b {exit_code}\n',
                encoding="ascii",
            )
        if not missing_script:
            (scripts / "start_rag_stack.ps1").write_text(
                "#requires -Version 5.1\n"
                "[CmdletBinding()]\n"
                "param([switch]$ManagedMain, [switch]$MetaDisplay, [switch]$NoGpu,\n"
                "      [switch]$Headless, [switch]$OpenBrowser, [switch]$CheckOnly,\n"
                "      [string]$Caller)\n"
                "$bound = @{\n"
                "    version = $PSVersionTable.PSVersion.ToString(); cwd = (Get-Location).Path;\n"
                "    noGpu = [bool]$NoGpu; headless = [bool]$Headless;\n"
                "    openBrowser = [bool]$OpenBrowser; checkOnly = [bool]$CheckOnly;\n"
                "    headlessEnv = $env:AWX_HEADLESS; caller = $Caller\n"
                "} | ConvertTo-Json -Compress\n"
                "Add-Content -LiteralPath $env:AWX_BAT_FIXTURE_EVENTS -Encoding UTF8 -Value ('child:' + $bound)\n"
                f"exit {child_exit}\n",
                encoding="ascii",
            )

        env = os.environ.copy()
        for key in AGENT_ENV:
            env.pop(key, None)
        env["AWX_HEADLESS"] = headless
        env["AWX_BAT_FIXTURE_EVENTS"] = str(events_file)
        env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
        cmd_exe = Path(os.environ["SystemRoot"]) / "System32/cmd.exe"
        arguments = " " + subprocess.list2cmdline(list(args)) if args else ""
        result = subprocess.run(
            f'"{cmd_exe}" /d /s /c ""{producer}"{arguments}"',
            cwd=base, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
        )
        events = events_file.read_text(encoding="utf-8-sig").splitlines() if events_file.exists() else []
        return result, events, work


@unittest.skipUnless(os.name == "nt", "native CMD producer test requires Windows")
class DefaultBatNoGpu(unittest.TestCase):
    def assert_default(self, name, *, interactive=False):
        calls, exits = recorded_invocation(name, interactive=interactive)
        self.assertEqual(exits, [0])
        self.assertEqual(no_gpu_switches(calls[0]), ["-NoGpu"])
        self.assertIn("-MetaDisplay", calls[0])
        return calls[0]

    def test_main_headless_uses_managed_no_gpu_start(self):
        args = self.assert_default("Start-RAG.bat")
        self.assertIn("-ManagedMain", args)
        self.assertFalse({"-ForceRestart", "-DevWatch", "-Preload", "-OpenBrowser"} & set(args))

    def test_main_interactive_uses_managed_no_gpu_start(self):
        args = self.assert_default("Start-RAG.bat", interactive=True)
        self.assertIn("-ManagedMain", args)
        self.assertIn("-OpenBrowser", args)

    def test_wear_defaults_to_no_gpu(self):
        args = self.assert_default("Start-Meta-Display.bat")
        self.assertIn("-Wear", args)
        self.assertNotIn("-ManagedMain", args)

    def test_explicit_wear_and_check_only_route_correctly(self):
        for option, managed in (("-Wear", False), ("-CheckOnly", True)):
            with self.subTest(option=option):
                calls, exits = recorded_invocation("Start-RAG.bat", [option])
                self.assertEqual(exits, [0])
                self.assertIn(option, calls[0])
                self.assertEqual("-ManagedMain" in calls[0], managed)
                self.assertNotIn("-ForceRestart", calls[0])

    def test_repeated_default_invocations_keep_no_gpu(self):
        calls, exits = recorded_invocation("Start-RAG.bat", repeats=2)
        self.assertEqual(exits, [0, 0])
        self.assertEqual([no_gpu_switches(args) for args in calls], [["-NoGpu"], ["-NoGpu"]])

    def test_existing_explicit_no_gpu_not_duplicated_dev(self):
        calls, exits = recorded_invocation("Start-RAG.bat", ["-NoGpu"])
        self.assertEqual(exits, [0])
        self.assertEqual(no_gpu_switches(calls[0]), ["-NoGpu"])

    def test_existing_explicit_no_gpu_not_duplicated_wear(self):
        calls, exits = recorded_invocation("Start-Meta-Display.bat", ["-NoGpu"])
        self.assertEqual(exits, [0])
        self.assertEqual(no_gpu_switches(calls[0]), ["-NoGpu"])

    def test_explicit_switch_case_is_forwarded(self):
        calls, exits = recorded_invocation("Start-RAG.bat", ["-nOgPu"])
        self.assertEqual(exits, [0])
        self.assertEqual(no_gpu_switches(calls[0]), ["-nOgPu"])

    def test_wear_launcher_explicit_switch_values_are_forwarded_without_reinterpretation(self):
        # The main launcher now normalizes these values before PowerShell -File.
        for value in ["-NoGpu:$true", "-NoGpu:$false"]:
            with self.subTest(value=value):
                calls, exits = recorded_invocation("Start-Meta-Display.bat", [value])
                self.assertEqual(exits, [0])
                self.assertEqual(no_gpu_switches(calls[0]), [value])

    def test_quoted_extra_arguments_are_preserved(self):
        extra = ["-TimeoutSeconds", "321", "-Models", "fixture model with spaces"]
        calls, exits = recorded_invocation("Start-RAG.bat", extra)
        self.assertEqual(exits, [0])
        self.assertEqual(calls[0][-len(extra):], extra)

    def test_executor_failure_exit_is_preserved(self):
        for name in ["Start-RAG.bat", "Start-Meta-Display.bat"]:
            with self.subTest(name=name):
                calls, exits = recorded_invocation(name, exit_code=17)
                self.assertEqual(len(calls), 1)
                self.assertEqual(exits, [17])

    def test_existing_no_gpu_consumer_blocks_preload_and_new_watcher(self):
        source = (ROOT / "scripts/start_rag_stack.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("if ($Preload -and -not $CheckOnly -and -not $NoGpu)", source)
        self.assertIn("if ($DevWatch -and -not $CheckOnly -and -not $NoGpu)", source)
        self.assertIn("if ($NoGpu) {", source)
        self.assertIn("Write-RagStage 'OLLAMA' 'SKIP'", source)

    def test_existing_watcher_refusal_precedes_runtime_stop(self):
        source = (ROOT / "scripts/start_rag_stack.ps1").read_text(encoding="utf-8-sig")
        admission = source.split("function Invoke-RagServices {", 1)[1].split("function Get-RagDisplayRegistrationUrl", 1)[0]
        self.assertLess(admission.index("Get-StopWatchTargets -RequireEvidence"), admission.index("Stop-RagSpringForRestart"))
        self.assertIn("throw 'no-gpu-existing-devwatch'", admission)


@unittest.skipUnless(os.name == "nt", "native CMD and Windows PowerShell 5.1 required")
class NativeStartRagBoundary(unittest.TestCase):
    def assert_child(self, result, events, *, exit_code=0):
        self.assertEqual(result.returncode, exit_code, (result.stdout, result.stderr))
        child_events = [event for event in events if event.startswith("child:")]
        self.assertEqual(len(child_events), 1, events)
        child = json.loads(child_events[0].removeprefix("child:"))
        self.assertTrue(child["version"].startswith("5.1."), child["version"])
        return child

    def test_switch_booleans_bind_with_windows_powershell_51(self):
        for value in ("false", "true"):
            with self.subTest(value=value):
                result, events, _ = native_start_rag(
                    (f"-NoGpu:${value}", "-Headless:$false"), headless="1",
                )
                child = self.assert_child(result, events)
                self.assertEqual(child["noGpu"], value == "true")
                self.assertFalse(child["headless"])
                self.assertEqual(child["headlessEnv"], "0")
                self.assertTrue(child["openBrowser"])

    def test_check_only_skips_sync_models_with_missing_catalog(self):
        result, events, _ = native_start_rag(headless="1")
        self.assert_child(result, events)
        self.assertEqual(events[0], "sync:sync-models")

        result, events, _ = native_start_rag(("-CheckOnly",), headless="1")
        self.assertTrue(self.assert_child(result, events)["checkOnly"])
        self.assertFalse(any(event.startswith("sync:") for event in events), events)

    def test_launcher_cd_and_arguments_survive_spaces_korean_and_parentheses(self):
        caller = "한글 name (fixture)"
        result, events, work = native_start_rag(("-Caller", caller), headless="1")
        child = self.assert_child(result, events)
        self.assertEqual(Path(child["cwd"]), work)
        self.assertEqual(child["caller"], caller)

    def test_missing_script_and_cd_failure_stop_before_side_effects(self):
        for fixture, reason in (
            ({"missing_script": True}, b"launcher-script-missing"),
            ({"fail_cd": True}, b"launcher-directory-unavailable"),
        ):
            with self.subTest(reason=reason):
                result, events, _ = native_start_rag(headless="1", **fixture)
                self.assertEqual(result.returncode, 1, (result.stdout, result.stderr))
                self.assertIn(b"[FAILED] reason=" + reason, result.stdout)
                self.assertEqual(events, [])

    def test_child_exit_survives_both_post_hooks(self):
        for exit_code in (0, 17):
            with self.subTest(exit_code=exit_code):
                result, events, _ = native_start_rag(
                    ("-CheckOnly",), headless="1", child_exit=exit_code,
                )
                self.assert_child(result, events, exit_code=exit_code)
                self.assertEqual(events[:2], [
                    "bat_run_hook:begin:-CheckOnly", "bat_policy_preflight:pre:",
                ])
                self.assertTrue(events[2].startswith("child:"), events)
                self.assertEqual(events[3:], [
                    f"bat_run_hook:end:{exit_code}", f"bat_policy_preflight:post:{exit_code}",
                ])
                self.assertIn(f"Launcher exit code: {exit_code}".encode("ascii"), result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
