import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import dot_tool_pick as picker

ROOT = Path(__file__).resolve().parents[1]
TRIAGE = "python -B scripts/codex_triage_cli.py spring "


class SpringCycleRoutesTest(unittest.TestCase):
    def test_specific_spring_intents_win_over_generic_tools(self):
        cases = (
            ("Check Spring build freshness for a stale JAR after gradle build",
             "freshness", "build_freshness_probe.py", "--port <leased-port>", "--check-live-info", "--json"),
            ("Who owns the port lease? Check who owns port 19950",
             "port-owner", "agent_port_lease.py", "owner-of", "--port <port>", "--json"),
            ("Safely stop an owned leased port after checking the port lease",
             "port-owner", "safe_service_port_ctl.py", "stop-owned", "--owner <owner>",
             "--allow-leased-port", "--dry-run"),
            ("Spring build and isolated JAR smoke test for a stale JAR",
             "cycle-dry-run", "smoke_isolated_jar.py", "--jar <jar>", "--binding-file <binding-file>",
             "--output <output-dir>", "--health-static-only"),
            ("Diagnose a Spring Gradle build failure after compileJava",
             "diagnose", "build_error_mitigator.py", "--diagnose", "--log-file <log-file>", "--json"),
        )
        with patch.object(picker, "_uaw_reweight", side_effect=lambda _, scored, **kw: (scored, None)):
            for ask, action, script, *arguments in cases:
                with self.subTest(ask=ask):
                    result = picker.pick(ROOT, ask, for_agent="codex")
                    command = result["primaryCommand"]
                    self.assertTrue(command.startswith(TRIAGE + action + " "), command)
                    self.assertTrue(result["verifiedExisting"])
                    self.assertEqual(result["executionStatus"], "NOT_RUN")
                    self.assertNotIn("18180", command)
                    detail = next(cmd for cmd in result["fallbacks"] if f"scripts/{script}" in cmd)
                    for argument in arguments:
                        self.assertIn(argument, detail)

    def test_general_spring_queries_choose_an_action(self):
        for ask, action in (
            ("Plan a Spring Boot build", "plan"),
            ("Spring 빌드 신선도와 포트 확인", "freshness"),
            ("port owner for 19950", "port-owner"),
            ("Spring reload", "cycle-dry-run"),
            ("isolated verification", "cycle-dry-run"),
        ):
            with self.subTest(ask=ask):
                command = picker.pick(ROOT, ask)["primaryCommand"]
                self.assertTrue(command.startswith(TRIAGE + action + " "), command)

    def test_ask_text_includes_anti_friction_notes(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = picker.main(["--ask", "stale JAR", "--text"])
        self.assertEqual(0, code)
        for expected in (TRIAGE + "freshness", "raw rg/PowerShell", "cp949", "timeouts",
                         "PYTHONPATH=scripts", "--warn-only exit 0 != freshness PASS"):
            self.assertIn(expected, output.getvalue())

    def test_generic_socket_owner_and_gradle_build_still_route_as_before(self):
        self.assertIn("agent_proc_inspect.py", picker.pick(ROOT, "who owns port 18180")["primaryCommand"])
        self.assertIn("gradlew.bat", picker.pick(ROOT, "gradle build")["primaryCommand"])
