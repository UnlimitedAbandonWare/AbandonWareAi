import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import codex_triage_cli as triage


def invoke(*argv, stdin=""):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        with patch("sys.stdin", io.StringIO(stdin)):
            code = triage.main(["spring", *argv, "--json"])
    return code, json.loads(out.getvalue())


def child_result(report, code=0):
    return subprocess.CompletedProcess([], code, json.dumps(report), "")


def probe_result(reuse=False, code=0, **fields):
    return child_result({
        "verdict": "JVM_DOWN", "exitCode": 9, "freshnessPassed": False,
        "jarVerdict": "FRESH", "classesVerdict": "NO_CLASSES",
        "artifactReuse": {"reuseAllowed": reuse}, **fields,
    }, code)


class PlanTests(unittest.TestCase):
    @patch.object(triage.subprocess, "run")
    def test_none_with_csv_and_repeated_paths(self, spawn):
        code, report = invoke("plan", "--paths", "docs/config.yml,src/test/Case.java",
                              "--paths", r"scripts\helper.ps1,scripts/tool.py,README.md,notes.txt")
        self.assertEqual((0, "NONE", "skip_build", False),
                         (code, report["tier"], report["action"], report["buildNeeded"]))
        self.assertIn("recommendedCommand", report)
        self.assertIn("recommendedScope", report)
        spawn.assert_not_called()

    @patch.object(triage.subprocess, "run")
    def test_static_paths_and_apply_suffix(self, spawn):
        code, report = invoke("plan", "--paths",
                              r"main\resources\static\app.JS.abcdef12.apply,static/icon.svg")
        self.assertEqual((0, "STATIC", "static_verify_only", False),
                         (code, report["tier"], report["action"], report["buildNeeded"]))
        spawn.assert_not_called()

    @patch.object(triage.subprocess, "run", return_value=probe_result())
    def test_spring_wins_over_static(self, spawn):
        for path in ("main/java/App.java", "main/resources/test.yml", "application.yaml",
                     "application.properties"):
            with self.subTest(path=path):
                code, report = invoke("plan", "--paths", f"static/app.css,{path}")
                self.assertEqual((0, "SPRING", "compile_and_isolated_verify", True),
                                 (code, report["tier"], report["action"], report["buildNeeded"]))
                self.assertIn("compileJava", report["recommendedCommand"])
                self.assertEqual("NO_CLASSES", report["classesVerdict"])
                self.assertIn("classes", spawn.call_args.args[0])

    @patch.object(triage.subprocess, "run", return_value=probe_result())
    def test_gradle_and_jar_paths_select_bootjar(self, spawn):
        for path in ("build.gradle.kts", "settings.gradle", "gradlew", "gradle/libs.versions.toml",
                     "build/libs/app.jar"):
            with self.subTest(path=path):
                code, report = invoke("plan", "--paths", path)
                self.assertEqual((0, "SPRING", "bootjar_and_isolated_verify", True),
                                 (code, report["tier"], report["action"], report["buildNeeded"]))
                self.assertIn("bootJar", report["recommendedCommand"])
                self.assertIn("jar", spawn.call_args.args[0])

    @patch.object(triage.subprocess, "run")
    def test_fingerprint_hit_and_miss(self, spawn):
        for reuse in (True, False, "true"):
            with self.subTest(reuse=reuse):
                spawn.return_value = probe_result(reuse)
                code, report = invoke("plan", "--paths", "build.gradle.kts",
                                      "--port", "25071", "--fingerprint-cache", "cache.json")
                self.assertEqual(0, code)
                self.assertEqual("reuse_verified_artifact" if reuse is True else
                                 "bootjar_and_isolated_verify", report["action"])
                self.assertIs(report["buildNeeded"], reuse is not True)
                command = spawn.call_args.args[0]
                self.assertIn("cache.json", command)
                self.assertIn("25071", command)
                self.assertNotIn("--record-verified-fingerprint", command)

    @patch.object(triage.subprocess, "run")
    def test_legacy_probe_falls_back_without_claiming_reuse(self, spawn):
        spawn.side_effect = [subprocess.CompletedProcess(
            [], 2, "", "error: unrecognized arguments: --artifact-kind jar --fingerprint-cache cache.json"
        ), child_result({"verdict": "STALE_JAR", "artifactVerdict": "STALE_JAR"})]
        code, report = invoke("plan", "--paths", "gradle.properties",
                              "--fingerprint-cache", "cache.json")
        self.assertEqual((0, True, False), (code, report["buildNeeded"], report["reuseAllowed"]))
        self.assertEqual(2, spawn.call_count)
        self.assertNotIn("--fingerprint-cache", spawn.call_args.args[0])


class FreshnessTests(unittest.TestCase):
    def test_real_probe_warn_only_and_strict_exit(self):
        with tempfile.TemporaryDirectory() as empty_root:
            for flags, expected in (([], 2), (["--warn-only"], 0)):
                with self.subTest(flags=flags):
                    code, report = invoke("freshness", "--root", empty_root, "--port", "25071", *flags)
                    self.assertEqual(expected, code)
                    self.assertEqual(2, report["exitCode"])
                    self.assertEqual("INDETERMINATE", report["verdict"])
                    self.assertIs(report["freshnessPassed"], False)

    @patch.object(triage.subprocess, "run")
    def test_probe_exit_code_and_output_projection(self, spawn):
        spawn.return_value = probe_result(code=6, exitCode=6, verdict="STALE_JAR",
                                          commandLine="--token=fixture-secret", reason="fixture-secret")
        code, report = invoke("freshness", "--port=25071")
        self.assertEqual((6, 6, False), (code, report["exitCode"], report["freshnessPassed"]))
        self.assertNotIn("fixture-secret", json.dumps(report))
        self.assertNotIn("commandLine", json.dumps(report))

    @patch.object(triage.subprocess, "run")
    def test_timeout_preserves_exit_and_drops_child_output(self, spawn):
        spawn.side_effect = subprocess.TimeoutExpired([], 1, output="fixture-secret")
        code, report = invoke("freshness", "--port=25071", "--warn-only")
        self.assertEqual(124, code)
        self.assertIs(report["freshnessPassed"], False)
        self.assertNotIn("fixture-secret", json.dumps(report))


class PortOwnerTests(unittest.TestCase):
    @patch("safe_service_port_ctl.inspect_port")
    @patch("agent_port_lease.lookup_port_owner")
    def test_foreign_lease_and_projection(self, lookup, inspect):
        lookup.return_value = {"owner": "other-agent", "token": "fixture-secret"}
        inspect.return_value = {"verdict": "owned", "owned": True, "listeners": [345],
                                "processes": [{"commandLine": "--token=fixture-secret"}]}
        report = triage._spring_port_snapshot(25071, "this-agent", Path("fixture-leases"))
        self.assertEqual({"port": 25071, "leased": True, "leaseOwner": "other-agent",
                          "foreignLease": True, "inspectVerdict": "owned", "owned": True,
                          "pids": [345], "safeToUse": False}, report)
        lookup.assert_called_once_with(25071, store_dir=Path("fixture-leases"))
        inspect.assert_called_once_with(25071)

    @patch("safe_service_port_ctl.inspect_port", return_value={"verdict": "free", "listeners": []})
    @patch("agent_port_lease.lookup_port_owner", return_value={"owner": "this-agent"})
    def test_matching_owner_on_free_port(self, lookup, inspect):
        report = triage._spring_port_snapshot(25071, "this-agent", None)
        self.assertIs(report["foreignLease"], False)
        self.assertIs(report["safeToUse"], True)

    @patch.object(triage.subprocess, "run")
    def test_port_owner_cli_passes_arguments_to_bounded_lookup(self, spawn):
        spawn.return_value = child_result({"port": 25071, "safeToUse": False})
        code, report = invoke("port-owner", "--port", "25071", "--owner", "this-agent",
                              "--lease-dir", "fixture-leases")
        self.assertEqual((0, 25071, False), (code, report["port"], report["safeToUse"]))
        self.assertEqual(["25071", "this-agent", str(Path("fixture-leases").absolute())],
                         spawn.call_args.args[0][-3:])
        self.assertGreater(spawn.call_args.kwargs["timeout"], 0)


class DiagnoseTests(unittest.TestCase):
    def test_stdin_redaction_and_status_precedence(self):
        code, report = invoke("diagnose", "--exit-code", "429",
                              stdin="compilation failed\nAuthorization: fixture-secret")
        self.assertEqual((0, "auth_rate_limit_no_retry", False),
                         (code, report["failureClass"], report["retryable"]))
        self.assertNotIn("fixture-secret", json.dumps(report))

    def test_log_file(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "build.log"
            log.write_text("Timeout waiting to lock Gradle cache", encoding="utf-8")
            code, report = invoke("diagnose", "--log-file", str(log))
        self.assertEqual((0, "gradle_lock_busy", 1),
                         (code, report["failureClass"], report["maxRetries"]))


class CycleTests(unittest.TestCase):
    @patch.object(triage.subprocess, "run")
    def test_dry_run_probes_once_and_reports_unready_freshness(self, spawn):
        spawn.side_effect = [probe_result(True), child_result({"safeToUse": True, "port": 25071})]
        code, report = invoke("cycle-dry-run", "--paths", "build.gradle.kts", "--port", "25071",
                              "--owner", "this-agent", "--fingerprint-cache", "cache.json")
        self.assertEqual(0, code)
        self.assertIs(report["dryRun"], True)
        self.assertEqual("reuse_verified_artifact", report["plan"]["action"])
        self.assertIs(report["freshness"]["freshnessPassed"], False)
        self.assertIs(report["portOwner"]["safeToUse"], True)
        freshness, ownership = [call.args[0] for call in spawn.call_args_list]
        self.assertIn("cache.json", freshness)
        self.assertNotIn("--record-verified-fingerprint", freshness)
        self.assertNotIn("--check-live-info", freshness)
        self.assertEqual(["25071", "this-agent", ""], ownership[-3:])

    @patch.object(triage.subprocess, "run")
    def test_cycle_rejects_protected_port_before_any_probe(self, spawn):
        code, report = invoke("cycle-dry-run", "--paths", "src/App.java", "--port", "18180")
        self.assertEqual((2, "protected_port"), (code, report["error"]))
        spawn.assert_not_called()

    @patch.object(triage.subprocess, "run")
    def test_port_owner_allows_protected_port_and_marks_unsafe(self, spawn):
        spawn.return_value = child_result({"port": 18180, "safeToUse": False, "protectedPort": True})
        code, report = invoke("port-owner", "--port", "18180", "--json")
        self.assertEqual(0, code)
        self.assertTrue(report["protectedPort"])
        self.assertFalse(report["safeToUse"])

    @patch("safe_service_port_ctl.inspect_port", return_value={"verdict": "free", "listeners": []})
    @patch("agent_port_lease.lookup_port_owner", return_value=None)
    def test_snapshot_marks_protected_port_unsafe(self, lookup, inspect):
        snap = triage._spring_port_snapshot(18180, "this-agent", None)
        self.assertTrue(snap["protectedPort"])
        self.assertFalse(snap["safeToUse"])

    @patch.object(triage.subprocess, "run")
    def test_cycle_dry_run_includes_browser_plan_for_dev_and_candidate(self, spawn):
        spawn.side_effect = [probe_result(True), child_result({"safeToUse": True, "port": 18190})]
        code, report = invoke("cycle-dry-run", "--paths", "build.gradle.kts", "--port", "18190")
        self.assertEqual(0, code)
        self.assertEqual("NOT_RUN", report["browser"]["status"])
        self.assertIn("verify-browser --role dev", report["browser"]["recommendedCommand"])

    @patch.object(triage.subprocess, "run")
    def test_freshness_rejects_reuse_on_legacy_fallback(self, spawn):
        spawn.side_effect = [
            subprocess.CompletedProcess([], 2, "", "unrecognized arguments: --artifact-kind"),
            subprocess.CompletedProcess([], 0, json.dumps({
                "verdict": "FRESH", "freshnessPassed": True, "exitCode": 0,
                "artifactReuse": {"reuseAllowed": True},
            }), ""),
        ]
        code, rep = triage._spring_freshness(["--port", "19950"], 10, artifact_kind="jar", cache="c.json")
        self.assertEqual(0, code)
        self.assertTrue(rep["legacyFallback"])
        self.assertFalse(rep["artifactReuse"]["reuseAllowed"])
