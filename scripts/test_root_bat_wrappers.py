import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TARGETS = {
    "Doctor-Scripts.bat": "script_doctor.py",
    "Watch-Agents.bat": "agent_session_watch.py",
}
HERMES_VENV = Path("hermes/hermes-agent/venv")
NO_PAUSE_MARKERS = (
    "AWX_RAG_NO_PAUSE", "AWX_NO_PAUSE", "AWX_HEADLESS", "AWX_AGENT",
    "AWX_NONINTERACTIVE", "NONINTERACTIVE", "CI", "CONTINUOUS_INTEGRATION",
    "CODEX", "CODEX_SESSION", "CODEX_THREAD_ID", "ANTIGRAVITY", "AGY_SESSION",
    "DEVIN", "AGENT_SESSION", "AWX_AGENT_WORKER",
)


class RootBatchStructureTests(unittest.TestCase):
    def test_batch_files_use_crlf(self):
        for wrapper in TARGETS:
            with self.subTest(wrapper=wrapper):
                data = (ROOT / wrapper).read_bytes()
                self.assertEqual(data.count(b"\n"), data.count(b"\r\n"))

    def test_aw_dev_ps1_documents_script_doctor_fallback(self):
        text = (ROOT / "aw-dev.ps1").read_text(encoding="utf-8")
        self.assertIn("missing required target tools\\local_dev\\aw_dev.py", text)
        self.assertIn("scripts\\script_doctor.py --fast --summary", text)

    def test_interpreter_selection_and_forwarding(self):
        for wrapper, target in TARGETS.items():
            with self.subTest(wrapper=wrapper):
                source = (ROOT / wrapper).read_text(encoding="utf-8").lower()
                self.assertIn(r"%localappdata%\hermes\hermes-agent\venv\scripts\python.exe", source)
                self.assertIn(f"scripts\\{target}", source)
                self.assertIn("disabledelayedexpansion", source)
                self.assertIn("%*", source)
                self.assertRegex(source, r"endlocal & exit /b %\w+%")


@unittest.skipUnless(os.name == "nt", "requires Windows cmd.exe")
class RootBatchExecutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sandbox = tempfile.TemporaryDirectory(prefix="root bat wrappers ")
        cls.addClassCleanup(sandbox.cleanup)
        cls.root = Path(sandbox.name)
        cls.project = cls.root / "wrapper project"
        cls.scripts = cls.project / "scripts"
        cls.scripts.mkdir(parents=True)
        cls.local_app_data = cls.root / "local app data"
        preferred_venv = cls.local_app_data / HERMES_VENV
        venv.EnvBuilder().create(preferred_venv)
        cls.preferred_python = preferred_venv / "Scripts/python.exe"
        cls.path_python = Path(sys.executable)

        for wrapper, target in TARGETS.items():
            shutil.copyfile(ROOT / wrapper, cls.project / wrapper)
            (cls.scripts / target).write_text(
                "import json, sys\n"
                "print(json.dumps([sys.executable, sys.argv[1:], sys.dont_write_bytecode]))\n"
                "raise SystemExit(37 if '--fail' in sys.argv else 0)\n",
                encoding="utf-8",
            )

        cls.system32 = Path(os.environ["SystemRoot"]) / "System32"
        cls.env = {key: os.environ[key] for key in ("SystemRoot", "TEMP", "TMP") if key in os.environ}
        cls.env.update(LOCALAPPDATA=str(cls.local_app_data), PATHEXT=".COM;.EXE;.BAT;.CMD")
        cls.env["PATH"] = os.pathsep.join((str(cls.path_python.parent), str(cls.system32)))
        cls.pause_prompt = cls.run_cmd("pause", cls.env).stdout.strip()
        if not cls.pause_prompt:
            raise AssertionError("cmd.exe did not emit a pause prompt")

    @classmethod
    def run_cmd(cls, command, env):
        cmd = cls.system32 / "cmd.exe"
        # Pass cmd syntax as written, without subprocess's C-runtime quote escaping.
        return subprocess.run(
            f'"{cmd}" /d /v:off /c {command}',
            executable=str(cmd),
            cwd=cls.project,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=8,
            check=False,
        )

    @classmethod
    def run_interactive_cmd(cls, command, env):
        cmd = cls.system32 / "cmd.exe"
        result = subprocess.run(
            [str(cmd)],
            executable=str(cmd),
            cwd=cls.project,
            env=env,
            input=f"{command}\nx\necho BATCH_RC=%ERRORLEVEL%\n",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=8,
            check=False,
        )
        match = re.search(r"^BATCH_RC=(\d+)$", result.stdout, re.MULTILINE)
        if not match:
            raise AssertionError(f"missing batch exit marker in cmd output: {result.stdout}")
        result.returncode = int(match.group(1))
        return result

    def assert_invocation(self, result, python, args, exit_code=0):
        self.assertEqual(result.returncode, exit_code, result.stdout)
        self.assertNotIn("was unexpected at this time", result.stdout)
        self.assertNotIn("is not recognized as an internal or external command", result.stdout)
        invocation = next((line for line in result.stdout.splitlines() if line.startswith("[\"")), "")
        self.assertTrue(invocation, result.stdout)
        executable, argv, no_bytecode = json.loads(invocation)
        self.assertEqual(Path(executable), python)
        self.assertEqual(argv, args)
        self.assertTrue(no_bytecode)

    def test_hermes_precedes_path_and_headless_preserves_argument_values(self):
        args = ["--name=example", "a & b! -Headless.txt", "", "--file=-Headless", "--fail"]
        for wrapper in TARGETS:
            with self.subTest(wrapper=wrapper):
                result = self.run_cmd(
                    f'{wrapper} --name=example "a & b! -Headless.txt" "" -hEaDlEsS --file=-Headless --fail',
                    dict(self.env, ERRORLEVEL="99"),
                )
                self.assert_invocation(result, self.preferred_python, args, exit_code=37)
                self.assertNotIn(self.pause_prompt, result.stdout)

    def test_missing_hermes_uses_path(self):
        env = dict(self.env, LOCALAPPDATA=str(self.root / "absent"), CI="1")
        for wrapper in TARGETS:
            with self.subTest(wrapper=wrapper):
                result = self.run_cmd(f"{wrapper} --help", env)
                self.assert_invocation(result, self.path_python, ["--help"])
                self.assertNotIn(self.pause_prompt, result.stdout)

    def test_missing_python_preserves_wrapper_exit_codes(self):
        env = dict(self.env, LOCALAPPDATA=str(self.root / "absent"), PATH=str(self.root / "absent"))
        for wrapper, exit_code in (("Doctor-Scripts.bat", 10), ("Watch-Agents.bat", 1)):
            with self.subTest(wrapper=wrapper):
                result = self.run_cmd(f"{wrapper} -Headless", env)
                self.assertEqual(result.returncode, exit_code, result.stdout)
                self.assertIn("python not found on PATH", result.stdout)
                self.assertNotIn(self.pause_prompt, result.stdout)

    def test_watch_skips_pause_for_cmd_c_launch(self):
        result = self.run_cmd("Watch-Agents.bat --fail", self.env)
        self.assert_invocation(result, self.preferred_python, ["--fail"], exit_code=37)
        self.assertNotIn(self.pause_prompt, result.stdout)

    def test_watch_cmd_c_detection_tolerates_quoted_special_chars(self):
        args = ["--name=example", "a & b! -Headless.txt", "", "--file=-Headless", "--fail"]
        result = self.run_cmd(
            'Watch-Agents.bat --name=example "a & b! -Headless.txt" "" --file=-Headless --fail',
            self.env,
        )
        self.assert_invocation(result, self.preferred_python, args, exit_code=37)
        self.assertNotIn(self.pause_prompt, result.stdout)

    def test_watch_skips_pause_for_each_environment_marker(self):
        for marker in NO_PAUSE_MARKERS:
            with self.subTest(marker=marker):
                result = self.run_cmd("Watch-Agents.bat --fail", dict(self.env, **{marker: "1"}))
                self.assert_invocation(result, self.preferred_python, ["--fail"], exit_code=37)
                self.assertNotIn(self.pause_prompt, result.stdout)

    def test_watch_retains_interactive_pause_and_exit_code(self):
        result = self.run_interactive_cmd("Watch-Agents.bat --file=-Headless --fail", dict(self.env, AWX_HEADLESS="0"))
        self.assert_invocation(result, self.preferred_python, ["--file=-Headless", "--fail"], exit_code=37)
        self.assertIn(self.pause_prompt, result.stdout)
        self.assertLess(result.stdout.index("exit code: 37"), result.stdout.index(self.pause_prompt))

    def test_doctor_default_report_for_plain_and_headless_launches(self):
        report = self.project / "var/diagnostics/script_doctor_report.json"
        for flags in ("", " -Headless"):
            with self.subTest(flags=flags):
                result = self.run_cmd(f"Doctor-Scripts.bat{flags}", self.env)
                self.assert_invocation(result, self.preferred_python, ["--summary", "--json", str(report)])
                self.assertNotIn(self.pause_prompt, result.stdout)


if __name__ == "__main__":
    unittest.main()
