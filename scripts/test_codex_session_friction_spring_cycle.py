import contextlib
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

import codex_session_friction as friction


def command(turn, command_line, status="completed"):
    return {
        "type": "event_msg",
        "payload": {
            "type": "item_completed", "turn_id": turn,
            "item": {"type": "CommandExecution", "status": status, "command": command_line,
                     "aggregated_output": "private-fixture-prompt"},
        },
    }


class SpringCycleToolSummaryTest(unittest.TestCase):
    def report(self, *sessions):
        with tempfile.TemporaryDirectory() as folder:
            for index, rows in enumerate(sessions):
                path = Path(folder) / f"rollout-{date.today()}T00-00-00-{index}.jsonl"
                path.write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(friction.main(["--sessions-dir", folder, "--tool-summary"]), 0)
            text = output.getvalue()
            for private in (folder, "private-fixture-prompt", "private-fixture-path"):
                self.assertNotIn(private, text)
            return json.loads(text)

    def test_counts_failures_and_retries_from_executions_only(self):
        gradle = [".\\gradlew.bat", "bootJar"]
        lease = ["python", "-B", "scripts/agent_port_lease.py", "owner-of", "--port", "19999"]
        stale = ["python", "scripts/build_freshness_probe.py", "--json"]
        smoke = ["python", "scripts/smoke_isolated_jar.py", "--jar", "private-fixture-path"]
        result = self.report(
            [command("a", gradle, "failed"), command("a", stale),
             command("b", gradle, "failed"), command("b", lease), command("c", gradle),
             command("c", gradle), command("c", [".\\Start-RAG.bat"]),
             command("d", smoke, "failed"),
             command("d", ["rg", "scripts/agent_port_lease.py", "scripts/smoke_isolated_jar.py"])],
            [command("a", smoke)],
        )
        self.assertEqual(result["springDevCycle"], {
            "gradle": {"calls": 4, "failures": 2, "retries": 2},
            "portLease": {"calls": 1, "failures": 0, "retries": 0},
            "buildFreshnessProbe": {"calls": 1, "failures": 0, "retries": 0},
            "restartReload": {"calls": 1, "failures": 0, "retries": 0},
            "smokeIsolatedJar": {"calls": 2, "failures": 1, "retries": 0},
        })
        signals = result["roleTaskFitSignals"]
        self.assertEqual(signals["highFailure"]["spring:gradle"], {"calls": 4, "failed": 2, "succeeded": 2})
        self.assertEqual(signals["highFailure"]["spring:smokeIsolatedJar"]["failed"], 1)
        self.assertEqual(signals["highSuccess"]["shell:python"]["succeeded"], 3)
        self.assertEqual(signals["mixedOrSparse"]["spring:portLease"]["calls"], 1)

    def test_compound_failure_is_owned_by_the_trailing_operation(self):
        result = self.report([command("a", ["pwsh", "-Command",
            "& '.\\gradlew.bat' bootJar; python -B scripts/smoke_isolated_jar.py"], "failed")])
        self.assertEqual(result["springDevCycle"]["gradle"], {"calls": 1, "failures": 0, "retries": 0})
        self.assertEqual(result["springDevCycle"]["smokeIsolatedJar"], {"calls": 1, "failures": 1, "retries": 0})

    def test_different_build_tasks_are_not_retries(self):
        result = self.report([command("a", ["gradle", "compileJava"], "failed"),
                              command("a", ["gradle", "bootJar"])])
        self.assertEqual(result["springDevCycle"]["gradle"], {"calls": 2, "failures": 1, "retries": 0})
