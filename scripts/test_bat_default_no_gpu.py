"""Real CMD producer checks with the external PowerShell call replaced by a recorder.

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

    def test_explicit_switch_values_are_forwarded_without_reinterpretation(self):
        for value in ["-NoGpu:$true", "-NoGpu:$false"]:
            with self.subTest(value=value):
                calls, exits = recorded_invocation("Start-RAG.bat", [value])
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
