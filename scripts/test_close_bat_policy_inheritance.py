"""Run the close BAT bytes against an isolated argument-recording consumer.

Only the absolute PowerShell executable token is replaced in the private copy.
The real stop script, PowerShell policy and live processes are never touched.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
ENGINE = b'"%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"'


class ClosePolicyInheritance(unittest.TestCase):
    def test_real_bat_preserves_caller_policy_and_stop_contract(self):
        for name, wear in (("Close-RAG.bat", False), ("Close-Meta-Display.bat", True)):
            original = (ROOT / name).read_bytes()
            self.assertEqual(original.count(ENGINE), 1)
            for inherited in ("RemoteSigned", "Restricted", "Undefined"):
                with self.subTest(bat=name, inherited=inherited):
                    with tempfile.TemporaryDirectory(prefix="awx-close-policy-") as temp:
                        scratch = Path(temp)
                        # Retain every other byte, including CRLF and exit handling.
                        invocation = original.replace(ENGINE, b'call "%~dp0engine.cmd"', 1)
                        (scratch / name).write_bytes(invocation)
                        (scratch / "engine.cmd").write_bytes(
                            b'@echo off\r\necho %* > "%~dp0args.txt"\r\nexit /b 37\r\n'
                        )
                        env = os.environ.copy()
                        env["AWX_RAG_NO_PAUSE"] = "1"
                        env["PSExecutionPolicyPreference"] = inherited
                        result = subprocess.run(
                            ["cmd.exe", "/d", "/c", name, "-DryRun", "-GraceSeconds", "9"],
                            cwd=scratch, env=env, capture_output=True, timeout=15,
                        )
                        arguments = (scratch / "args.txt").read_text().lower()
                        self.assertEqual(result.returncode, 37, "stop failure must reach the caller")
                        self.assertIn("stop_rag_stack.ps1", arguments)
                        self.assertIn("-metadisplay", arguments)
                        self.assertEqual("-wear" in arguments, wear)
                        self.assertIn("-dryrun -graceseconds 9", arguments)
                        # User-approved 2026-10-22 (AGENTS.md): the powershell
                        # call must pin exactly one process-scope "-ExecutionPolicy
                        # Bypass"; permanent/machine-scope changes stay forbidden.
                        self.assertEqual(arguments.count("-executionpolicy"), 1,
                                         "close BAT pins exactly one process-scope flag")
                        self.assertIn("-executionpolicy bypass", arguments,
                                      "process-scope Bypass (user-approved 2026-10-22)")
                        self.assertNotIn("set-executionpolicy", arguments,
                                         "machine/user-scope policy change stays forbidden")


if __name__ == "__main__":
    unittest.main(verbosity=2)
