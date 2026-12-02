"""Spring recommendations at the turn-start JSON and CodeMode boundaries."""

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import codex_turn_start_cli as cli


TRIAGE = "python -B scripts/codex_triage_cli.py spring "


class TurnStartSpringCycleTest(unittest.TestCase):
    def setUp(self):
        for check in ("check_cockpit", "check_scope_lease", "check_git_experience"):
            probe = patch.object(cli, check, return_value={"status": "skip"})
            probe.start()
            self.addCleanup(probe.stop)

    def test_json_recommends_a_specific_action_for_the_ask(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = cli.main(["--json", "--ask", "Spring 빌드 신선도와 포트 확인"])
        self.assertEqual(0, code)
        spring = json.loads(output.getvalue())["springCycle"]
        self.assertEqual({"recommendedCmd", "hint"}, set(spring))
        self.assertTrue(spring["recommendedCmd"].startswith(TRIAGE + "freshness "))
        self.assertIn("PYTHONPATH=scripts", spring["hint"])

    def test_runtime_targets_and_generic_keywords_get_a_plan(self):
        for flag, value in (
            ("--target", r"main\java\App.java"),
            ("--target", "docs/readme.md,main/resources/application.yml"),
            ("--target", "build.gradle.kts"),
            ("--ask", "Review the Gradle build"),
            ("--ask", "Check the JAR"),
            ("--ask", "Check the port"),
        ):
            with self.subTest(value=value):
                report = cli.collect_report(cli.build_parser().parse_args([flag, value]))
                self.assertTrue(report["springCycle"]["recommendedCmd"].startswith(TRIAGE + "plan "))

    def test_unrelated_request_and_optional_matcher_failure_omit_the_hint(self):
        parser = cli.build_parser()
        ordinary = cli.collect_report(parser.parse_args(["--ask", "check DB tables"]))
        self.assertNotIn("springCycle", ordinary)
        with patch("dot_tool_pick.spring_cycle_command", side_effect=RuntimeError):
            report = cli.collect_report(parser.parse_args(["--ask", "Spring build"]))
        self.assertNotIn("springCycle", report)

    def test_codemode_emits_a_whole_hint_only_when_it_fits(self):
        args = cli.build_parser().parse_args(["--ask", "Spring 서버 리로드"])
        report = cli.collect_report(args)
        lines = cli.render_for_codemode(report).splitlines()
        hints = [line for line in lines if line.startswith("spring=")]
        self.assertEqual(["spring=" + report["springCycle"]["recommendedCmd"]], hints)
        self.assertLess(len(hints[0].encode("utf-8")), 120)
        self.assertLessEqual(len(("\r\n".join(lines) + "\r\n").encode("utf-8")), 900)

        report["warnChecks"] = ["경고" * 150]
        dense = cli.render_for_codemode(report)
        self.assertNotIn("spring=", dense)
        self.assertLessEqual(len((dense.replace("\n", "\r\n") + "\r\n").encode("utf-8")), 900)

    def test_spring_hook_keeps_its_context_budget(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = cli.main(["--hook", "user-prompt", "--ask", "Spring 빌드 신선도"])
        self.assertEqual(0, code)
        context = json.loads(output.getvalue())["hookSpecificOutput"]["additionalContext"]
        self.assertLessEqual(len(context.encode("utf-8")), 1100)
        self.assertNotIn("Spring 빌드 신선도", context)
