import importlib.util
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("runner", Path(__file__).with_name("run_verified_command.py"))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class VerifiedCommandTest(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "managed Devin launch uses a Windows Job")
    def test_managed_worker_does_not_inherit_provider_api_keys(self):
        fixture = {"EXA_API_KEY": "synthetic-value", "BRAVE_API_KEY_FREE": "synthetic-value",
                   "AWX_TEST_WORKER_FLAG": "kept"}
        code = ("import os; raise SystemExit(35 if 'EXA_API_KEY' in os.environ "
                "or 'BRAVE_API_KEY_FREE' in os.environ or os.getenv('AWX_TEST_WORKER_FLAG') != 'kept' else 0)")
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, fixture):
            root = Path(directory)
            result = runner.run([sys.executable, "-c", code], root, root / "evidence",
                                scope="devin-dispatch", timeout=10)
            self.assertEqual(0, result["exitCode"])
            self.assertEqual("synthetic-value", os.environ["EXA_API_KEY"])

    def execute(self, code, *, initial=None, timeout=10):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            if initial:
                (root / "TEST-example.Suite.xml").write_text(initial)
            child = root / "child.py"
            child.write_text(code)
            result = runner.run([sys.executable, str(child)], root, root / "evidence",
                suites=["example.Suite"], xml_dir=root, timeout=timeout)
            self.assertTrue((root / "evidence/run.json").is_file())
            return result

    def xml(self, failures=0):
        return '<testsuite name="example.Suite" tests="1" failures="'+str(failures)+'"><testcase name="one"/></testsuite>'

    def writer(self, xml):
        return 'from pathlib import Path\nPath("TEST-example.Suite.xml").write_text('+repr(xml)+')\n'

    def test_success_requires_actual_exit_and_fresh_scoped_xml(self):
        r = self.execute(self.writer(self.xml()))
        self.assertEqual((r["status"], r["exitCode"], r["totals"]["tests"]), ("passed", 0, 1))

    def test_failure_is_not_hidden_by_successful_log_write(self):
        r = self.execute(self.writer(self.xml())+'print("log copied")\nraise SystemExit(7)')
        self.assertEqual((r["status"], r["verificationExitCode"]), ("failed", 7))

    def test_missing_results_cannot_pass_even_with_zero_exit(self):
        self.assertEqual(self.execute('print("BUILD SUCCESSFUL")')["status"], "evidence_incomplete")

    def test_old_xml_is_not_reused(self):
        r = self.execute('print("UP-TO-DATE")', initial=self.xml())
        self.assertIn("stale_xml:example.Suite", r["failures"])
        self.assertEqual(r["totals"]["tests"], 0)

    def test_interruption_remains_interruption(self):
        # A rejected native stop must not leave an unbounded fixture behind.
        # The timeout and both original assertions remain unchanged.
        r = self.execute('import time\ntime.sleep(0.6)', timeout=0.3)
        self.assertEqual(r["status"], "interrupted")
        self.assertNotEqual(r["verificationExitCode"], 0)

    def test_junit_failure_with_zero_command_exit_cannot_pass(self):
        r = self.execute(self.writer(self.xml(1)))
        self.assertIn("junit_failure", r["failures"])
        self.assertNotEqual(r["verificationExitCode"], 0)

    def test_mismatched_suite_is_rejected(self):
        r = self.execute(self.writer(self.xml().replace('name="example.Suite"', 'name="other.Suite"')))
        self.assertIn("invalid_xml:example.Suite", r["failures"])

    def test_unbound_run_records_owner_run_and_served_chain(self):
        r = self.execute(self.writer(self.xml()))
        self.assertEqual(r["ownerRun"]["runId"], r["runId"])
        self.assertIsNone(r["ownerRun"]["commandId"])
        self.assertEqual(r["ownerRun"]["declared"]["sources"], [])
        self.assertEqual(r["servedReceipt"]["servedFromRunId"], r["runId"])
        self.assertEqual(set(r["servedReceipt"]["artifactSha256"]),
                         {"command.log", "TEST-example.Suite.xml"})



class AbsoluteDeadlineTest(unittest.TestCase):
    def test_expired_deadline_never_launches(self):
        with tempfile.TemporaryDirectory() as directory, patch('subprocess.Popen') as launch:
            result = runner.run([sys.executable, '-c', 'pass'], directory,
                Path(directory) / 'evidence', deadline_utc=time.time() - 1)
            launch.assert_not_called()
            self.assertEqual(result['launchObservation']['reason'], 'absolute_deadline_expired')
            self.assertTrue(result['launchObservation']['confirmed'])

    def test_initialization_crossing_deadline_never_launches(self):
        with tempfile.TemporaryDirectory() as directory, patch('subprocess.Popen') as launch:
            clock = {'now': 198}
            def initialize(_):
                clock['now'] = 200
                return []
            with patch.object(runner.time, 'time', side_effect=lambda: clock['now']), \
                    patch.object(runner, 'source_identity', side_effect=initialize):
                result = runner.run([sys.executable, '-c', 'pass'], directory,
                    Path(directory) / 'evidence', deadline_utc=199)
            launch.assert_not_called()
            self.assertEqual(result['status'], 'launch_failed')

    def test_absolute_deadline_limits_wait_after_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            result = runner.run([sys.executable, '-c', 'import time; time.sleep(2)'], directory,
                Path(directory) / 'evidence', timeout=30, deadline_utc=time.time() + .35)
            self.assertEqual(result['status'], 'interrupted')
            self.assertEqual(result['interruptionReason'], 'timeout')
            self.assertTrue(result['processExit']['confirmed'])


class CompilerOutcomeTest(unittest.TestCase):
    """Synthetic compiler logs; no Java, Gradle, model or GPU invocation."""
    CRASH = ('An exception has occurred in the compiler (17.0.13).\n'
             'java.nio.file.AccessDeniedException: fixture.jar\n'
             '\tat jdk.zipfs/jdk.nio.zipfs.ZipFileSystem.close(ZipFileSystem.java:1)')
    NATIVE = 'Could not initialize native services.\nFailed to load native library native-platform.dll'

    def execute(self, log='', *, exit_code=0, compile_phase=True, xml=None, suites=()):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code = 'print(%r)\n' % log
            if xml is not None:
                code += 'from pathlib import Path\nPath("TEST-example.Suite.xml").write_text(%r)\n' % xml
            code += 'raise SystemExit(%d)\n' % exit_code
            options = {'execution_phase': 'compile'} if compile_phase else {}
            report = runner.run([sys.executable, '-c', code], root, root / 'evidence',
                                suites=suites, xml_dir=root if suites else None, **options)
            self.assertEqual(json.loads((root / 'evidence/run.json').read_text()), report)
            self.assertEqual(report['servedReceipt']['artifactSha256']['command.log'],
                             hashlib.sha256((root / 'evidence/command.log').read_bytes()).hexdigest())
            return report

    def test_clean_explicit_compile_preserves_raw_zero(self):
        r = self.execute('> Task :compileJava\nBUILD SUCCESSFUL')
        self.assertEqual((r['compilerOutcome'], r['status'], r['exitCode'],
                          r['verificationExitCode']), ('clean', 'passed', 0, 0))

    def test_raw_zero_compiler_crash_is_not_clean_compile(self):
        r = self.execute(self.CRASH)
        self.assertEqual((r['compilerOutcome'], r['exitCode'], r['verificationExitCode']),
                         ('compiler_crash', 0, 3))
        self.assertEqual(r['status'], 'evidence_incomplete')
        self.assertIn('compiler_crash', r['failures'])

    def test_nonzero_compiler_crash_preserves_raw_exit(self):
        r = self.execute(self.CRASH, exit_code=7)
        self.assertEqual((r['compilerOutcome'], r['exitCode'], r['verificationExitCode']),
                         ('compiler_crash', 7, 7))

    def test_native_initialization_failure_is_environment_blocked(self):
        for code in (0, 1):
            with self.subTest(code=code):
                r = self.execute(self.NATIVE, exit_code=code)
                self.assertEqual(r['compilerOutcome'], 'environment_blocked')
                self.assertEqual(r['exitCode'], code)
                self.assertNotEqual(r['verificationExitCode'], 0)

    def test_requested_but_zero_tests_is_environment_blocked(self):
        r = self.execute('No tests found for given includes', suites=['example.Suite'])
        self.assertEqual((r['compilerOutcome'], r['totals']['tests'], r['exitCode']),
                         ('environment_blocked', 0, 0))
        self.assertIn('missing_xml:example.Suite', r['failures'])

    def test_all_skipped_is_not_executed_test_evidence(self):
        xml = ('<testsuite name="example.Suite" tests="1" skipped="1">'
               '<testcase name="one"><skipped/></testcase></testsuite>')
        r = self.execute(xml=xml, suites=['example.Suite'])
        self.assertEqual(r['compilerOutcome'], 'environment_blocked')
        self.assertNotEqual(r['verificationExitCode'], 0)

    def test_assertion_failures_survive_environment_diagnostics(self):
        xml = ('<testsuite name="example.Suite" tests="1" failures="1">'
               '<testcase name="one"><failure message="assertion"/></testcase></testsuite>')
        r = self.execute(self.NATIVE, exit_code=7, xml=xml, suites=['example.Suite'])
        self.assertEqual((r['exitCode'], r['verificationExitCode'], r['totals']['failures']), (7, 7, 1))
        self.assertEqual((r['compilerOutcome'], r['status']), ('failed', 'failed'))
        self.assertIn('junit_failure', r['failures'])

    def test_compile_with_assertion_failure_is_failed_even_with_zero_exit(self):
        xml = ('<testsuite name="example.Suite" tests="1" failures="1">'
               '<testcase name="one"><failure/></testcase></testsuite>')
        r = self.execute(xml=xml, suites=['example.Suite'])
        self.assertEqual(r['compilerOutcome'], 'failed')
        self.assertIn('junit_failure', r['failures'])
        self.assertNotEqual(r['verificationExitCode'], 0)

    def test_nonzero_compile_error_remains_failed(self):
        r = self.execute('Example.java:1: error: cannot find symbol', exit_code=2)
        self.assertEqual((r['compilerOutcome'], r['exitCode'], r['verificationExitCode']), ('failed', 2, 2))

    def test_normal_passing_test_expected_exceptions_are_not_compile_diagnostics(self):
        xml = '<testsuite name="example.Suite" tests="1"><testcase name="expectedException"/></testsuite>'
        for log in (self.CRASH, self.NATIVE):
            with self.subTest(log=log):
                r = self.execute(log, compile_phase=False, xml=xml, suites=['example.Suite'])
                self.assertNotIn('compilerOutcome', r)
                self.assertEqual((r['status'], r['exitCode'], r['verificationExitCode']), ('passed', 0, 0))

    def test_exception_name_alone_does_not_imply_compiler_crash(self):
        r = self.execute('Expected java.nio.file.AccessDeniedException in test fixture\nBUILD SUCCESSFUL')
        self.assertEqual((r['compilerOutcome'], r['verificationExitCode']), ('clean', 0))

    def test_no_source_compile_is_unconfirmed(self):
        for state in ('NO-SOURCE', 'UP-TO-DATE', 'FROM-CACHE'):
            with self.subTest(state=state):
                r = self.execute('> Task :compileJava %s\nBUILD SUCCESSFUL' % state)
                self.assertEqual(r['compilerOutcome'], 'unconfirmed')
                self.assertNotEqual(r['verificationExitCode'], 0)

    def test_cli_exposes_compile_outcome_without_replacing_raw_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'evidence'
            proc = subprocess.run([sys.executable, '-B', str(Path(runner.__file__)),
                                   '--output', str(output), '--execution-phase', 'compile', '--',
                                   sys.executable, '-c', 'print(%r)' % self.CRASH],
                                  capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(proc.returncode, 3, proc.stderr)
            summary = json.loads(proc.stdout)
            receipt = json.loads((output / 'run.json').read_text())
            self.assertEqual((summary['compilerOutcome'], summary['exitCode']), ('compiler_crash', 0))
            self.assertEqual(summary['compilerOutcome'], receipt['compilerOutcome'])



class CompilerTaskScopeTest(unittest.TestCase):
    """Task paths reproduce the E8 root compile plus empty app dependency."""
    ARGV = ['cmd.exe', '/d', '/c', 'gradlew.bat', '-PincludeLegacyModules=false',
            ':compileJava', ':compileTestJava', '--offline', '--no-daemon', '--console=plain']
    LOG = ('> Task :app:compileJava NO-SOURCE\n> Task :processResources\n'
           '> Task :compileJava\n> Task :classes\n> Task :compileTestJava\n'
           'BUILD SUCCESSFUL in 2m 10s\n3 actionable tasks: 3 executed\n')

    def classify(self, log, *, argv=None, exit_code=0, expected=(), tests=0, failures=0):
        report = {'commandArgv': self.ARGV if argv is None else argv,
                  'status': 'passed' if exit_code == 0 else 'failed', 'exitCode': exit_code,
                  'expectedSuites': list(expected),
                  'totals': {'tests': tests, 'failures': failures, 'errors': 0, 'skipped': 0}}
        outcome = runner.compiler_outcome(log, report)
        self.assertEqual(report['exitCode'], exit_code)
        self.assertEqual(report['totals']['failures'], failures)
        return outcome

    def test_e8_explicit_root_tasks_with_empty_app_dependency_are_clean(self):
        self.assertEqual(self.classify(self.LOG), 'clean')

    def test_unrelated_cached_dependency_does_not_hide_executed_targets(self):
        for state in ('NO-SOURCE', 'UP-TO-DATE', 'FROM-CACHE'):
            with self.subTest(state=state):
                self.assertEqual(self.classify(self.LOG.replace('NO-SOURCE', state)), 'clean')

    def test_requested_empty_app_task_itself_is_unconfirmed(self):
        self.assertEqual(self.classify(self.LOG, argv=['gradlew.bat', ':app:compileJava']), 'unconfirmed')

    def test_requested_target_no_source_or_cache_is_never_clean(self):
        for state in ('NO-SOURCE', 'UP-TO-DATE', 'FROM-CACHE', 'SKIPPED'):
            with self.subTest(state=state):
                log = self.LOG.replace('> Task :compileJava\n', '> Task :compileJava %s\n' % state)
                self.assertEqual(self.classify(log), 'unconfirmed')

    def test_every_requested_target_must_be_present(self):
        log = self.LOG.replace('> Task :compileTestJava\n', '').replace('> Task :app:compileJava NO-SOURCE\n', '')
        self.assertEqual(self.classify(log), 'unconfirmed')

    def test_task_suffix_is_not_a_match_for_root_target(self):
        log = '> Task :app:compileJava\n> Task :compileTestJava\nBUILD SUCCESSFUL\n'
        self.assertEqual(self.classify(log), 'unconfirmed')

    def test_duplicate_target_observations_are_unconfirmed(self):
        log = self.LOG.replace('> Task :app:compileJava NO-SOURCE\n', '') + '> Task :compileJava\n'
        self.assertEqual(self.classify(log), 'unconfirmed')

    def test_unqualified_selector_retains_conservative_global_check(self):
        self.assertEqual(self.classify(self.LOG, argv=['gradlew.bat', 'compileJava']), 'unconfirmed')

    def test_non_gradle_argv_cannot_claim_explicit_task_scope(self):
        self.assertEqual(self.classify(self.LOG, argv=['python', 'fixture.py', ':compileJava', ':compileTestJava']), 'unconfirmed')

    def test_crash_native_and_zero_requested_tests_remain_blocking(self):
        for log, expected in ((CompilerOutcomeTest.CRASH, 'compiler_crash'),
                              (CompilerOutcomeTest.NATIVE, 'environment_blocked')):
            with self.subTest(expected=expected):
                self.assertEqual(self.classify(self.LOG + log), expected)
        self.assertEqual(self.classify(self.LOG, expected=['example.Suite']), 'environment_blocked')

    def test_assertions_and_nonzero_exit_remain_failures(self):
        self.assertEqual(self.classify(self.LOG, exit_code=7), 'failed')
        self.assertEqual(self.classify(self.LOG, tests=1, failures=1), 'failed')


class ParentLifetimeCaptureTest(unittest.TestCase):
    """Real, bounded non-server children; no runtime or existing observer is touched."""
    def capture(self, kind, exit_code=7):
        with tempfile.TemporaryDirectory(prefix="verified parent fixture ") as directory:
            root = Path(directory)
            release, done = root / "release", root / "done"
            leaf = root / "leaf.py"
            leaf.write_text(
                "import time\nfrom pathlib import Path\n"
                "deadline = time.monotonic() + 10\n"
                "while not Path('release').exists() and time.monotonic() < deadline:\n"
                "    time.sleep(0.01)\n"
                "print('late descendant output', flush=True)\nPath('done').touch()\n")
            parent = root / "parent.py"
            parent.write_text(
                "import subprocess, sys\nfrom pathlib import Path\n"
                "leaf = subprocess.Popen([sys.executable, 'leaf.py'])\n"
                "Path('leaf.pid').write_text(str(leaf.pid))\n"
                "print('parent output', flush=True)\nraise SystemExit(" + str(exit_code) + ")\n")
            command = [sys.executable, str(parent)]
            if kind == "bat":
                bat = root / "fixture.bat"
                bat.write_text('@echo off\n"' + sys.executable + '" "' + str(parent) +
                               '"\nexit /b %errorlevel%\n')
                command = ["cmd.exe", "/d", "/c", str(bat)]
            elif kind == "powershell":
                quote = lambda s: "'" + str(s).replace("'", "''") + "'"
                command = ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive",
                           "-Command", "& " + quote(sys.executable) + " " + quote(parent) +
                           "; exit $LASTEXITCODE"]
            try:
                report = runner.run(command, root, root / "start", timeout=5)
                self.assertFalse(done.exists(), "capture waited for descendants")
                self.assertEqual(report["waitScope"], "launched_process")
                self.assertEqual((report["status"], report["exitCode"],
                                  report["verificationExitCode"]),
                                 ("failed" if exit_code else "passed", exit_code, exit_code))
                # A separate Verify must run while the first run's descendant is alive.
                verify = runner.run([sys.executable, "-c", "print('independent verify')"],
                                    root, root / "verify", timeout=5)
                self.assertEqual((verify["status"], verify["exitCode"]), ("passed", 0))
                self.assertFalse(done.exists())
            finally:
                # Only this private leaf is released; it exits naturally even on failure.
                release.touch()
                deadline = time.monotonic() + 12
                leaf_pid = int((root / "leaf.pid").read_text()) if (root / "leaf.pid").exists() else 0
                while (not done.exists() or runner.pid_alive(leaf_pid)) and time.monotonic() < deadline:
                    time.sleep(0.01)
            self.assertTrue(done.exists(), "fixture descendant failed to finish")
            log = (root / "start" / report["log"]).read_bytes()
            self.assertIn(b"parent output", log)
            self.assertEqual(hashlib.sha256(log).hexdigest(),
                             report["servedReceipt"]["artifactSha256"][report["log"]])
            self.assertNotIn(b"late descendant output", log)
            self.assertIn(b"late descendant output",
                          (root / "start" / report["liveLog"]).read_bytes())

    def test_finalized_log_is_stable_after_parent_exit(self):
        self.capture("python")

    def test_zero_parent_exit_does_not_claim_descendant_completion(self):
        self.capture("python", exit_code=0)

    def test_unknown_exit_stays_unknown_and_does_not_block_independent_verify(self):
        # Synthetic interrupted-recorder metadata, followed by a real Verify command.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pending = root / "pending"
            pending.mkdir()
            (pending / "run.json").write_text(json.dumps({
                "runId": "synthetic-uncollected", "status": "running",
                "pid": 0, "exitCode": None, "log": "command.live.log"}))
            status = runner.run_status(pending)
            self.assertEqual(status["observation"], "orphaned_unconfirmed")
            self.assertIsNone(status["exitCode"])
            verify = runner.run([sys.executable, "-c", "print('independent verify')"],
                                root, root / "verify")
            self.assertEqual((verify["status"], verify["exitCode"]), ("passed", 0))
            self.assertIsNone(runner.run_status(pending)["exitCode"])

    @unittest.skipUnless(os.name == "nt", "native Windows BAT fixture")
    def test_bat_parent_exit_and_independent_verify(self):
        self.capture("bat")

    @unittest.skipUnless(os.name == "nt", "native Windows PowerShell fixture")
    def test_powershell_parent_exit_and_independent_verify(self):
        self.capture("powershell")


@unittest.skipUnless(os.name == "nt", "Windows stop-command diagnostics")
class StopOutcomeTest(unittest.TestCase):
    """Injected command outcomes only: never retry native termination after denial."""
    def observe(self, *, returncode=1, error=None, alive=True):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            (output / "run.json").write_text(json.dumps({
                "runId": "synthetic-stop-outcome", "status": "running",
                "pid": 424242, "exitCode": None, "failures": []}))
            with patch.object(runner, "pid_alive", side_effect=[True, alive]), \
                    patch.object(runner.time, "sleep"), \
                    patch.object(runner.subprocess, "run", side_effect=error,
                                 return_value=subprocess.CompletedProcess([], returncode)) as command:
                result = runner.run_stop(output)
            saved = json.loads((output / "run.json").read_text())
            if alive:
                self.assertEqual((result["observation"], saved["status"]),
                                 ("stop_unconfirmed", "running"))
                self.assertTrue(result["aliveAfterStop"])
                self.assertNotIn("stoppedAt", saved)
                self.assertIsNone(saved["exitCode"])
                self.assertIn("stop_unconfirmed", saved["failures"])
                self.assertEqual(saved["stopAttempt"]["nextAction"],
                                 "inspect_stop_diagnostics_then_independent_verify")
                with patch.object(runner, "pid_alive", return_value=True):
                    status = runner.run_status(output)
                self.assertEqual(status["observation"], "still_running")
                self.assertEqual(status["stopAttempt"], saved["stopAttempt"])
            self.assertEqual(command.call_count, 1)
            self.assertEqual(command.call_args.kwargs["timeout"], 5)
            return result, saved

    def test_native_command_failure_cannot_finalize_a_live_run(self):
        result, saved = self.observe(returncode=1)
        self.assertEqual(saved["stopAttempt"]["commandExitCode"], 1)
        self.assertEqual(saved["stopAttempt"]["reason"], "stop_command_failed")

    def test_stop_timeout_is_bounded_and_persisted(self):
        result, saved = self.observe(error=subprocess.TimeoutExpired("synthetic-taskkill", 5))
        self.assertEqual(saved["stopAttempt"]["reason"], "stop_command_timeout")

    def test_permission_error_is_recorded_without_retry(self):
        result, saved = self.observe(error=PermissionError("synthetic denial"))
        self.assertEqual(saved["stopAttempt"]["reason"], "stop_command_error:PermissionError")

    def test_zero_command_exit_still_requires_observed_process_exit(self):
        result, saved = self.observe(returncode=0)
        self.assertEqual(saved["stopAttempt"]["reason"], "process_still_alive")

    def test_observed_process_exit_preserves_existing_stopped_result(self):
        result, saved = self.observe(returncode=0, alive=False)
        self.assertEqual((result["observation"], saved["status"]), ("stopped", "stopped"))
        self.assertIn("stoppedAt", saved)
        self.assertIsNone(saved["exitCode"])


@unittest.skipUnless(os.name == "nt", "Windows process query boundaries")
class StopRecorderBoundaryTest(unittest.TestCase):
    def seed(self, output):
        row = {"runId": "synthetic-recorder-boundary", "status": "running",
               "pid": 424242, "exitCode": None, "failures": []}
        (output / "run.json").write_text(json.dumps(row))
        return row

    def test_unavailable_query_cannot_confirm_process_exit(self):
        import ctypes
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            self.seed(output)
            with patch.object(ctypes.windll.kernel32, "OpenProcess", side_effect=[123, 0]), \
                    patch.object(ctypes.windll.kernel32, "WaitForSingleObject", return_value=0x102), \
                    patch.object(ctypes.windll.kernel32, "CloseHandle"), \
                    patch.object(ctypes.windll.kernel32, "GetLastError", return_value=5), \
                    patch.object(runner.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)), \
                    patch.object(runner.time, "sleep"):
                result = runner.run_stop(output)
            saved = runner.load_run(output)
            self.assertEqual((saved["status"], result["observation"]), ("running", "stop_unconfirmed"))
            self.assertIsNone(saved["exitCode"])
            self.assertIsNone(result["aliveAfterStop"])
            self.assertNotIn("stoppedAt", saved)
            with patch.object(runner, "pid_alive", return_value=None), \
                    patch.object(runner.subprocess, "run") as backend:
                self.assertEqual(runner.run_status(output)["observation"], "process_state_unknown")
                self.assertEqual(runner.run_stop(output)["observation"], "process_state_unknown")
                backend.assert_not_called()

    def test_failed_wait_is_unknown(self):
        import ctypes
        with patch.object(ctypes.windll.kernel32, "OpenProcess", return_value=123), \
                patch.object(ctypes.windll.kernel32, "WaitForSingleObject", return_value=0xFFFFFFFF), \
                patch.object(ctypes.windll.kernel32, "CloseHandle") as close:
            self.assertIsNone(runner.pid_alive(424242))
            close.assert_called_once_with(123)

    def test_unknown_query_cli_is_non_success_without_native_stop(self):
        import contextlib
        import ctypes
        import io
        import runpy
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            self.seed(output)
            original = (output / "run.json").read_bytes()
            tool = Path(__file__).with_name("run_verified_command.py")
            with patch.object(sys, "argv", [str(tool), "stop", "--output", str(output)]), \
                    patch.object(ctypes.windll.kernel32, "OpenProcess", return_value=0), \
                    patch.object(ctypes.windll.kernel32, "GetLastError", return_value=5), \
                    patch.object(subprocess, "run") as backend, \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as stopped:
                runpy.run_path(str(tool), run_name="__main__")
            self.assertEqual(stopped.exception.code, 2)
            backend.assert_not_called()
            self.assertEqual((output / "run.json").read_bytes(), original)

    def recorder_finalizes(self, status, exit_code):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            original = self.seed(output)
            finalized = {**original, "status": status, "exitCode": exit_code,
                         "endedAt": "2026-10-24T16:00:01+00:00",
                         "failures": [] if exit_code == 0 else ["original_failure"],
                         "servedReceipt": {"synthetic": "original-evidence"}}
            final_bytes = json.dumps(finalized).encode()
            with patch.object(runner, "pid_alive", side_effect=[True, False]), \
                    patch.object(runner.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)), \
                    patch.object(runner.time, "sleep", side_effect=lambda _: (output / "run.json").write_bytes(final_bytes)):
                result = runner.run_stop(output)
            self.assertEqual((output / "run.json").read_bytes(), final_bytes)
            self.assertEqual((result["observation"], result["status"], result["exitCode"]),
                             ("finalized", status, exit_code))

    def test_concurrent_success_preserves_original_zero_and_receipt(self):
        self.recorder_finalizes("passed", 0)

    def test_concurrent_failure_preserves_original_seven_and_receipt(self):
        self.recorder_finalizes("failed", 7)

    def actual_recorder(self, exit_code):
        import threading
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "run"
            release = root / "release"
            child = root / "child.py"
            child.write_text("from pathlib import Path\nimport time\n"
                "deadline=time.monotonic()+8\n"
                "while not Path('release').exists() and time.monotonic()<deadline: time.sleep(0.01)\n"
                "print('actual recorder result')\nraise SystemExit(" + str(exit_code) + ")\n")
            results = []
            thread = threading.Thread(target=lambda: results.append(
                runner.run([sys.executable, str(child)], root, output, timeout=15)))
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if (output / "run.json").exists() and runner.load_run(output).get("pid"):
                        break
                    time.sleep(0.01)
                def finish_recorder(*args, **kwargs):
                    release.touch()
                    thread.join(timeout=5)
                    self.assertFalse(thread.is_alive())
                    return subprocess.CompletedProcess([], 1)
                with patch.object(runner.subprocess, "run", side_effect=finish_recorder) as backend:
                    result = runner.run_stop(output)
                backend.assert_called_once()
                self.assertEqual(runner.load_run(output), results[0])
                self.assertEqual((result["observation"], result["exitCode"]), ("finalized", exit_code))
                self.assertEqual(results[0]["servedReceipt"]["statusAtServe"],
                                 "failed" if exit_code else "passed")
            finally:
                release.touch()
                thread.join(timeout=12)

    def test_actual_recorder_success_is_not_replaced_by_stop(self):
        self.actual_recorder(0)

    def test_actual_recorder_failure_is_not_replaced_by_stop(self):
        self.actual_recorder(7)


class RetryExitGateTest(unittest.TestCase):
    """Only linked retries are gated; synthetic PIDs never reach native termination."""
    def seed(self, root, *, status="interrupted", confirmed=False):
        previous = root / "previous"
        previous.mkdir()
        command = [sys.executable, "-c", "pass"]
        row = {"runId": "synthetic-retry-predecessor", "status": status, "pid": 424242,
               "ownerRun": {"recorderPid": 424243}, "cwd": str(root.resolve()),
               "commandSha256": hashlib.sha256(json.dumps(command).encode()).hexdigest(),
               "processExit": {"confirmed": confirmed, "scope": "launched_process"}}
        if status != "running":
            row["endedAt"] = runner.stamp()
        (previous / "run.json").write_text(json.dumps(row))
        return previous, command

    def test_live_unknown_and_missing_pid_never_launch_retry(self):
        for alive in (True, None):
            with self.subTest(alive=alive), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                previous, command = self.seed(root, confirmed=True)
                before = (previous / "run.json").read_bytes()
                with patch.object(runner, "pid_alive", return_value=alive), \
                        patch.object(runner.subprocess, "Popen") as launch:
                    with self.assertRaisesRegex(ValueError, "retry-process-exit-unconfirmed"):
                        runner.run(command, root, root / "retry", retry_of=previous)
                launch.assert_not_called()
                self.assertEqual((previous / "run.json").read_bytes(), before)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous, command = self.seed(root)
            row = runner.load_run(previous)
            row.pop("pid")
            (previous / "run.json").write_text(json.dumps(row))
            with patch.object(runner.subprocess, "Popen") as launch, \
                    self.assertRaisesRegex(ValueError, "retry-process-identity-missing"):
                runner.run(command, root, root / "retry", retry_of=previous)
            launch.assert_not_called()

    def test_dead_child_with_live_or_unknown_recorder_is_not_recovered(self):
        for recorder in (True, None):
            with self.subTest(recorder=recorder), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                previous, command = self.seed(root, status="running")
                with patch.object(runner, "pid_alive", side_effect=[False, recorder]), \
                        patch.object(runner.subprocess, "Popen") as launch, \
                        self.assertRaisesRegex(ValueError, "retry-recorder-exit-unconfirmed"):
                    runner.run(command, root, root / "retry", retry_of=previous)
                launch.assert_not_called()

    def test_stop_writer_cannot_open_retry_before_recorder_finishes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous, command = self.seed(root, status="stopped", confirmed=True)
            row = runner.load_run(previous)
            row.pop("endedAt")
            (previous / "run.json").write_text(json.dumps(row))
            with patch.object(runner, "pid_alive", side_effect=[False, True]), \
                    patch.object(runner.subprocess, "Popen") as launch, \
                    self.assertRaisesRegex(ValueError, "retry-recorder-exit-unconfirmed"):
                runner.run(command, root, root / "retry", retry_of=previous)
            launch.assert_not_called()

    def test_retry_identity_must_match_command_and_cwd(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous, command = self.seed(root)
            with patch.object(runner, "pid_alive", return_value=False), \
                    patch.object(runner.subprocess, "Popen") as launch, \
                    self.assertRaisesRegex(ValueError, "retry-command-identity-mismatch"):
                runner.run(command + ["changed"], root, root / "retry", retry_of=previous)
            launch.assert_not_called()

    def test_confirmed_dead_predecessor_gets_exactly_one_successor(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous, command = self.seed(root)
            with patch.object(runner, "pid_alive", return_value=False):
                first = runner.run(command, root, root / "retry", retry_of=previous)
                with patch.object(runner.subprocess, "Popen") as launch, \
                        self.assertRaisesRegex(ValueError, "retry-already-claimed"):
                    runner.run(command, root, root / "duplicate", retry_of=previous)
                launch.assert_not_called()
            self.assertEqual(first["status"], "passed")
            self.assertTrue(first["processExit"]["confirmed"])
            self.assertEqual(first["retryOf"]["runId"], "synthetic-retry-predecessor")
            self.assertEqual(runner.load_run(previous)["retryClaim"]["runId"], first["runId"])

    def test_dead_orphan_recovery_does_not_turn_predecessor_into_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous, command = self.seed(root, status="running")
            with patch.object(runner, "pid_alive", return_value=False):
                report = runner.run(command, root, root / "retry", retry_of=previous)
            self.assertEqual(report["status"], "passed")
            self.assertEqual(runner.load_run(previous)["status"], "running")
            self.assertEqual(report["retryOf"]["exitObservation"], "orphaned_process_exit_observed")


@unittest.skipUnless(os.name == "nt", "Windows owned-child stop diagnostics")
class OwnedInterruptionReceiptTest(unittest.TestCase):
    def test_foreign_port_rebind_retains_unconfirmed_cleanup(self):
        # Load by path like `runner` above: this file runs as __main__, so
        # `from scripts import ...` only resolves when the project root happens
        # to be on sys.path — a fragility, not a real assertion.
        spec = importlib.util.spec_from_file_location("owned_windows_process",
            Path(__file__).with_name("owned_windows_process.py"))
        owned_windows_process = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(owned_windows_process)

        with socket.socket() as foreign:
            foreign.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            foreign.bind(("127.0.0.1", 0))
            foreign.listen()
            endpoint = (socket.AF_INET, socket.SOCK_STREAM, foreign.getsockname())
            wildcard = (socket.AF_INET6, socket.SOCK_STREAM, ("::", foreign.getsockname()[1], 0, 0))
            job = owned_windows_process.Job()
            try:
                # Inject the earlier ownership snapshot. The live binder has
                # taken over the endpoint before this run's final probe.
                for previous in (endpoint, wildcard):
                    with self.subTest(previous=previous[0]), \
                         patch.object(owned_windows_process, "owned_endpoints", return_value={previous}):
                        proof = job.stop()
                        self.assertTrue(proof["descendantsConfirmed"])
                        self.assertFalse(proof["portsConfirmed"])
                        self.assertEqual(proof["reason"], "owned_endpoint_busy")
                with socket.create_connection(foreign.getsockname(), timeout=2):
                    pass
            finally:
                job.close()

    def test_managed_timeout_and_external_cancel_release_grandchild_ports(self):
        grandchild = (
            "import json, os, socket, time; from pathlib import Path; "
            "tcp = socket.socket(); udp = socket.socket(type=socket.SOCK_DGRAM); "
            "bound = socket.socket(socket.AF_INET6); bound.bind(('::1', 0)); "
            "tcp.bind(('127.0.0.1', 0)); tcp.listen(); udp.bind(('127.0.0.1', 0)); "
            "Path('ready.tmp').write_text(json.dumps([os.getpid(), tcp.getsockname()[1], "
            "udp.getsockname()[1], bound.getsockname()[1]])); "
            "Path('ready.tmp').replace('ready'); time.sleep(20)")
        for mode in ("timeout", "cancel"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                entry = Path(runner.__file__)
                child = [sys.executable, "-c", grandchild]
                parent = ("import subprocess, time; "
                          f"subprocess.Popen({child!r}); time.sleep(20)")
                output = root / "run"
                command = [sys.executable, str(entry), "--cwd", str(root), "--output", str(output),
                           "--scope", "devin-dispatch", "--timeout", "5", "--",
                           sys.executable, "-c", parent]
                with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as launch:
                    try:
                        deadline = time.monotonic() + 4
                        while not (root / "ready").is_file() and launch.poll() is None:
                            self.assertLess(time.monotonic(), deadline, "grandchild did not bind")
                            time.sleep(0.04)
                        pid, tcp_port, udp_port, bound_port = json.loads((root / "ready").read_text())
                        if mode == "cancel":
                            run_id = runner.load_run(output)["runId"]
                            self.assertEqual(runner.run_stop(output, "different-run")["observation"],
                                             "run_record_changed")
                            request = runner.run_stop(output, run_id)
                            self.assertEqual(request["observation"], "cancel_requested")
                            self.assertEqual(runner.run_stop(output, run_id)["cancelRequest"],
                                             request["cancelRequest"])
                        launch.communicate(timeout=12)
                        report = runner.load_run(output)
                        self.assertEqual(report["interruptionReason"], mode)
                        self.assertFalse(runner.pid_alive(pid))
                        self.assertTrue(report["processExit"]["confirmed"])
                        proof = report["ownedCleanup"]
                        self.assertEqual(proof["runId"], report["runId"])
                        self.assertEqual(proof["remainingProcesses"], 0)
                        self.assertEqual(proof["endpointCount"], 3)
                        self.assertTrue(proof["descendantsConfirmed"])
                        self.assertTrue(proof["portsConfirmed"])
                        for kind, port in ((socket.SOCK_STREAM, tcp_port), (socket.SOCK_DGRAM, udp_port)):
                            with socket.socket(type=kind) as probe:
                                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                                probe.bind(("127.0.0.1", port))
                        with socket.socket(socket.AF_INET6) as probe:
                            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                            probe.bind(("::1", bound_port))
                    finally:
                        if launch.poll() is None:
                            launch.kill()
                            launch.communicate(timeout=5)

    def test_stop_failure_timeout_and_denial_are_bounded_without_second_kill(self):
        from unittest.mock import Mock
        for outcome in (subprocess.CompletedProcess([], 1),
                        subprocess.TimeoutExpired("synthetic-taskkill", 5),
                        PermissionError("synthetic denial")):
            with self.subTest(outcome=type(outcome).__name__):
                process = Mock(pid=424242, returncode=None)
                process.poll.return_value = None
                process.wait.side_effect = subprocess.TimeoutExpired("synthetic-child", 15)
                options = ({"side_effect": outcome} if isinstance(outcome, Exception)
                           else {"return_value": outcome})
                with patch.object(runner.subprocess, "run", **options) as command:
                    receipt = runner.stop_owned(process)
                self.assertFalse(receipt["exitConfirmed"])
                self.assertTrue(receipt["aliveAfterStop"])
                self.assertGreaterEqual(receipt["elapsedMs"], 0)
                self.assertEqual(command.call_count, 1)
                self.assertEqual(command.call_args.kwargs["timeout"], 5)
                process.kill.assert_not_called()
                process.wait.assert_not_called()

    def test_timeout_and_cancel_persist_unconfirmed_exit_without_success(self):
        from unittest.mock import Mock
        for failure in (subprocess.TimeoutExpired("synthetic-child", .01), KeyboardInterrupt()):
            with self.subTest(failure=type(failure).__name__), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                process = Mock(pid=424242, returncode=None)
                process.wait.side_effect = failure
                stop = {"exitConfirmed": False, "aliveAfterStop": True, "reason": "stop_command_failed", "elapsedMs": 0}
                with patch.object(runner.subprocess, "Popen", return_value=process), \
                        patch.object(runner, "stop_owned", return_value=stop):
                    report = runner.run([sys.executable, "-c", "pass"], root, root / "run", timeout=.01)
                self.assertEqual(report["status"], "interrupted")
                self.assertIn("stop_unconfirmed", report["failures"])
                self.assertFalse(report["processExit"]["confirmed"])
                self.assertEqual(report["stopAttempt"]["reason"], "stop_command_failed")
                self.assertNotEqual(report["verificationExitCode"], 0)
                self.assertEqual(report, runner.load_run(root / "run"))


class RetryLaunchFailureTest(unittest.TestCase):
    """No-launch recovery keeps predecessor claims; unknown execution stays fenced."""
    def missing_successor(self, root):
        previous, command = RetryExitGateTest().seed(root)
        failed = root / "failed-launch"
        with patch.object(runner, "pid_alive", return_value=False), \
                patch.object(runner.subprocess, "Popen", side_effect=FileNotFoundError("synthetic missing executable")):
            report = runner.run(command, root, failed, retry_of=previous)
        return previous, failed, command, report

    def test_confirmed_missing_executable_recovers_from_failed_successor_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous, failed, command, first = self.missing_successor(root)
            self.assertEqual(first["launchObservation"]["state"], "not_started")
            self.assertTrue(first["launchObservation"]["confirmed"])
            self.assertNotIn("pid", first)
            with patch.object(runner, "pid_alive", return_value=False):
                recovered = runner.run(command, root, root / "recovered", retry_of=failed)
                with self.assertRaisesRegex(ValueError, "retry-already-claimed"):
                    runner.run(command, root, root / "old-parent-reuse", retry_of=previous)
                with self.assertRaisesRegex(ValueError, "retry-already-claimed"):
                    runner.run(command, root, root / "failed-parent-reuse", retry_of=failed)
            self.assertEqual(recovered["status"], "passed")
            self.assertEqual(recovered["retryOf"]["exitObservation"], "process_not_started_confirmed")
            self.assertEqual(runner.load_run(previous)["retryClaim"]["runId"], first["runId"])
            self.assertEqual(runner.load_run(failed)["retryClaim"]["runId"], recovered["runId"])

    def test_generic_or_denied_launch_error_cannot_license_relaunch(self):
        for error in (OSError("synthetic unknown launch result"), PermissionError("synthetic denial")):
            with self.subTest(error=type(error).__name__), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                previous, command = RetryExitGateTest().seed(root)
                failed = root / "failed-launch"
                with patch.object(runner, "pid_alive", return_value=False), \
                        patch.object(runner.subprocess, "Popen", side_effect=error):
                    first = runner.run(command, root, failed, retry_of=previous)
                self.assertFalse(first["launchObservation"]["confirmed"])
                self.assertEqual(first["launchObservation"]["state"], "unconfirmed")
                with patch.object(runner, "pid_alive", return_value=False), \
                        patch.object(runner.subprocess, "Popen") as launch, \
                        self.assertRaisesRegex(ValueError, "retry-process-identity-missing"):
                    runner.run(command, root, root / "unsafe", retry_of=failed)
                launch.assert_not_called()
                self.assertEqual(runner.load_run(previous)["retryClaim"]["runId"], first["runId"])

    def test_post_launch_error_is_not_replayed_even_after_observed_exit(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous, command = RetryExitGateTest().seed(root)
            failed = root / "after-start-error"
            process = Mock(pid=424244, returncode=None)
            process.wait.side_effect = OSError("synthetic post-launch wait error")
            with patch.object(runner, "pid_alive", return_value=False), \
                    patch.object(runner.subprocess, "Popen", return_value=process):
                first = runner.run(command, root, failed, retry_of=previous)
            self.assertEqual(first["status"], "execution_unconfirmed")
            self.assertEqual(first["launchObservation"]["state"], "started")
            self.assertEqual(first["pid"], 424244)
            with patch.object(runner, "pid_alive", return_value=False), \
                    patch.object(runner.subprocess, "Popen") as launch, \
                    self.assertRaisesRegex(ValueError, "retry-execution-outcome-unconfirmed"):
                runner.run(command, root, root / "unsafe", retry_of=failed)
            launch.assert_not_called()

    def test_inconsistent_or_unfinalized_no_launch_receipt_cannot_recover(self):
        for mutation in ("pid", "unfinished", "unconfirmed", "wrong-status"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                previous, failed, command, row = self.missing_successor(root)
                if mutation == "pid":
                    row["pid"] = 424244
                elif mutation == "unfinished":
                    row.pop("endedAt")
                elif mutation == "unconfirmed":
                    row["launchObservation"]["confirmed"] = False
                else:
                    row["status"] = "running"
                (failed / "run.json").write_text(json.dumps(row))
                with patch.object(runner, "pid_alive", return_value=False), \
                        patch.object(runner.subprocess, "Popen") as launch, \
                        self.assertRaises(ValueError):
                    runner.run(command, root, root / "unsafe", retry_of=failed)
                launch.assert_not_called()

    def test_confirmed_no_launch_recovery_has_one_concurrent_successor(self):
        from concurrent.futures import ThreadPoolExecutor
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous, failed, command, row = self.missing_successor(root)
            def attempt(index):
                try:
                    return runner.run(command, root, root / ("recovery-" + str(index)), retry_of=failed)["status"]
                except ValueError as failure:
                    return str(failure)
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(attempt, range(2)))
            self.assertCountEqual(results, ["passed", "retry-already-claimed"])

    def test_actual_missing_executable_is_confirmed_no_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = runner.run([str(root / "absent-owned-fixture.exe")], root, root / "missing")
            self.assertEqual(report["status"], "launch_failed")
            self.assertEqual(report["launchObservation"]["state"], "not_started")
            self.assertTrue(report["launchObservation"]["confirmed"])
            self.assertNotIn("pid", report)
            self.assertEqual(report, runner.load_run(root / "missing"))


class NodeResultCountsTest(unittest.TestCase):
    # Preserved S27/S32 focused-green command.log summary lines (7 and 9 tests).
    def test_preserved_spec_summaries_keep_their_own_source(self):
        for count in (7, 9):
            log = f'ℹ tests {count}\nℹ suites 0\nℹ pass {count}\nℹ fail 0\nℹ cancelled 0\nℹ skipped 0\nℹ todo 0\n'
            row = runner.node_test_counts(['node', '--test', 'fixture.cjs'], log)
            self.assertEqual(row['status'], 'observed')
            self.assertEqual(row['counts']['tests'], count)
            self.assertEqual(row['counts']['passed'], count)

    def test_tap_failure_and_invalid_or_missing_summary_are_distinct(self):
        row = runner.node_test_counts(['node.exe', '--test'], '# tests 2\n# pass 1\n# fail 1\n# cancelled 0\n# skipped 0\n# todo 0\n')
        self.assertEqual(row['counts']['failures'], 1)
        for log in ('', 'ℹ tests nine\n', 'ℹ tests 9\nℹ pass 8\nℹ fail 0\nℹ cancelled 0\nℹ skipped 0\nℹ todo 0\n'):
            row = runner.node_test_counts(['node', '--test'], log)
            self.assertIn(row['status'], ('missing', 'invalid'))
            self.assertIsNone(row['counts'])
        self.assertEqual(runner.node_test_counts(['python', 'child.py'], 'ℹ tests 9\n')['status'], 'not_requested')

    def test_receipt_does_not_mix_node_and_xml_or_hide_nonzero_exit(self):
        import shutil
        node = shutil.which('node')
        if node is None:
            self.skipTest('Node runtime unavailable')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = root / 'fixture.cjs'
            for fails in (False, True):
                fixture.write_text("require('node:test')('synthetic',()=>{" + ("throw Error('synthetic failure');" if fails else '') + '});')
                report = runner.run([node, '--test', str(fixture)], root, root / ('fail' if fails else 'pass'))
                self.assertEqual(report['totals']['tests'], 0)
                self.assertEqual(report['testCountsBySource']['node_test']['counts']['tests'], 1)
                self.assertEqual(report['exitCode'], 1 if fails else 0)
                self.assertEqual(report['status'], 'failed' if fails else 'passed')


class BoundReceiptTest(unittest.TestCase):
    """Network-free real child runs; the contract doctor is a separate test seam."""
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / "source.py").write_text("value = 1\n")
        self.child = self.root / "check.py"
        self.child.write_text("# synthetic focused test\n")
        self.command = [str(Path(sys.executable).resolve()), str(self.child)]
        self.contract = {"schemaVersion": "awx.request-contract.v1", "taskId": "synthetic",
            "revision": 1, "instructionRef": "synthetic-instruction", "stages": [{"id": "one",
            "sourceFiles": ["source.py"], "testFiles": ["check.py"],
            "successTests": [{"id": "focused", "commandId": "focused", "expectation": "synthetic pass",
                "knowledgeRef": "known", "argvSha256": hashlib.sha256(json.dumps(self.command).encode()).hexdigest(),
                "expectedSuites": ["example.Suite"]}]}]}
        self.contract_path = self.root / "request-contract.json"
        self.contract_path.write_text(json.dumps(self.contract))
        self.doctor = patch.object(runner, "check_request_contract", create=True,
            return_value={"status": "READY", "stages": [{"id": "one", "status": "READY"}], "errors": []})
        self.doctor.start()
        self.addCleanup(self.doctor.stop)

    def execute(self, *, phase="GREEN", exit_code=0, failures=0, skipped=0, code="", sources=None,
                suites=("example.Suite",), timeout=10):
        outcome = "<failure/>" if failures else "<skipped/>" if skipped else ""
        xml = '<testsuite name="example.Suite" tests="1" failures="%d" skipped="%d"><testcase name="one">%s</testcase></testsuite>' % (failures, skipped, outcome)
        self.child.write_text("from pathlib import Path\n" + code +
            "Path('TEST-example.Suite.xml').write_text(%r)\nraise SystemExit(%d)\n" % (xml, exit_code))
        output = self.root / ("receipt-" + str(len(list(self.root.glob("receipt-*")))))
        report = runner.run(self.command, self.root, output, suites=suites,
            xml_dir=self.root, timeout=timeout, sources=sources if sources is not None else ["source.py", "check.py"],
            contract="request-contract.json", stage="one", phase=phase, command_id="focused")
        return report, output

    def test_actual_green_binds_contract_files_and_integrity(self):
        report, output = self.execute()
        self.assertEqual(report["verificationPhaseOutcome"], "GREEN")
        self.assertEqual(report["sourceIdentity"], report["sourceIdentityEnd"])
        self.assertEqual(report["contractBinding"]["revision"], 1)
        self.assertEqual(report["logSha256"], hashlib.sha256((output / report["log"]).read_bytes()).hexdigest())
        self.assertTrue(runner.validate_bound_receipt(output, expected_phase="GREEN")["ok"])

    def test_red_requires_failed_fresh_tests_and_actual_nonzero_exit(self):
        report, output = self.execute(phase="RED", failures=1, exit_code=1)
        self.assertEqual((report["status"], report["verificationPhaseOutcome"]), ("failed", "RED"))
        self.assertTrue(runner.validate_bound_receipt(output, expected_phase="RED")["ok"])
        invalid, _ = self.execute(phase="RED", failures=1, exit_code=0)
        self.assertEqual(invalid["verificationPhaseOutcome"], "UNCONFIRMED")

    def test_missing_sources_aliases_and_no_junit_are_rejected_before_launch(self):
        for sources in (["source.py"], ["source.py", str(self.child)], ["source.py", "./check.py"]):
            with self.subTest(sources=sources), self.assertRaises(ValueError):
                self.execute(sources=sources)
        with self.assertRaises(ValueError):
            self.execute(suites=())

    def test_hold_stage_and_wrong_command_are_rejected_before_launch(self):
        runner.check_request_contract.return_value = {"status": "HOLD", "stages": [{"id": "one", "status": "HOLD"}]}
        with self.assertRaises(ValueError):
            self.execute()
        runner.check_request_contract.return_value = {"status": "READY", "stages": [{"id": "one", "status": "READY"}]}
        self.contract["stages"][0]["successTests"][0]["commandId"] = "unbound-command"
        self.contract_path.write_text(json.dumps(self.contract))
        with self.assertRaises(ValueError):
            self.execute()

    def test_source_drift_and_all_skipped_cannot_be_green(self):
        report, _ = self.execute(code="Path('source.py').write_text('value = 2')\n")
        self.assertNotEqual(report["status"], "passed")
        self.assertEqual(report["verificationPhaseOutcome"], "UNCONFIRMED")
        self.assertIn("source_identity_drift", report["failures"])
        skipped, _ = self.execute(skipped=1)
        self.assertEqual(skipped["verificationPhaseOutcome"], "UNCONFIRMED")

    def test_tampered_log_xml_and_current_test_reject_reuse(self):
        for artifact in ("log", "xml", "test", "contract"):
            with self.subTest(artifact=artifact):
                report, output = self.execute()
                target = {"log": output / report["log"], "xml": output / report["resultFiles"][0]["path"],
                    "test": self.child, "contract": self.contract_path}[artifact]
                original = target.read_bytes()
                if artifact == "contract":
                    changed = json.loads(original)
                    changed["revision"] += 1
                    target.write_text(json.dumps(changed))
                else:
                    target.write_bytes(original + b" ")
                self.assertFalse(runner.validate_bound_receipt(output, expected_phase="GREEN")["ok"])
                target.write_bytes(original)

    def test_historical_red_source_may_differ_but_test_must_match(self):
        report, output = self.execute(phase="RED", failures=1, exit_code=1)
        (self.root / "source.py").write_text("value = 2\n")
        self.assertTrue(runner.validate_bound_receipt(output, expected_phase="RED")["ok"])
        self.child.write_text("# changed test\n")
        self.assertFalse(runner.validate_bound_receipt(output, expected_phase="RED")["ok"])

    def test_launchfailure_timeout_missingxml_cannot_count_red(self):
        report, _ = self.execute(phase="RED", code="raise SystemExit(9)\n")
        self.assertEqual(report["verificationPhaseOutcome"], "UNCONFIRMED")
        interrupted, _ = self.execute(phase="RED", code="import time\ntime.sleep(2)\n", timeout=0.05)
        self.assertEqual(interrupted["verificationPhaseOutcome"], "UNCONFIRMED")
        missing = [str(self.root / "missing-executable")]
        self.contract["stages"][0]["successTests"][0]["argvSha256"] = hashlib.sha256(json.dumps(missing).encode()).hexdigest()
        self.contract_path.write_text(json.dumps(self.contract))
        failed = runner.run(missing, self.root, self.root / "launch-failed",
            suites=["example.Suite"], xml_dir=self.root, sources=["source.py", "check.py"],
            contract="request-contract.json", stage="one", phase="RED", command_id="focused")
        self.assertEqual((failed["status"], failed["verificationPhaseOutcome"]), ("launch_failed", "UNCONFIRMED"))

    def test_future_junit_and_header_without_failed_cases_are_rejected(self):
        future, _ = self.execute(code="import os, time\n"
            "# Set the timestamp after the synthetic writer via an atexit callback.\n"
            "import atexit\natexit.register(lambda: os.utime('TEST-example.Suite.xml', ns=(time.time_ns()+10**12, time.time_ns()+10**12)))\n")
        self.assertEqual(future["verificationPhaseOutcome"], "UNCONFIRMED")
        self.assertIn("future_xml:example.Suite", future["failures"])
        report, output = self.execute(phase="RED", failures=1, exit_code=1)
        xml_path = output / report["resultFiles"][0]["path"]
        xml_path.write_text(xml_path.read_text().replace("<failure/>", ""))
        report["resultFiles"][0]["sha256"] = hashlib.sha256(xml_path.read_bytes()).hexdigest()
        (output / "run.json").write_text(json.dumps(report))
        self.assertFalse(runner.validate_bound_receipt(output, expected_phase="RED")["ok"])

    def test_other_hold_stage_does_not_block_ready_stage_and_binding_mismatch_rejected(self):
        runner.check_request_contract.return_value = {"status": "HOLD", "stages": [
            {"id": "one", "status": "READY"}, {"id": "later", "status": "HOLD"}]}
        report, output = self.execute()
        self.assertEqual(report["verificationPhaseOutcome"], "GREEN")
        self.assertFalse(runner.validate_bound_receipt(output, binding={"revision": 2})["ok"])

    def test_directory_and_sensitive_contract_targets_are_never_hashed(self):
        self.contract["stages"][0]["sourceFiles"] = [".env-fixture"]
        (self.root / ".env-fixture").write_text("synthetic = true")
        self.contract_path.write_text(json.dumps(self.contract))
        with self.assertRaises(ValueError):
            self.execute(sources=[".env-fixture", "check.py"])

    def test_xml_written_after_command_exit_cannot_be_collected(self):
        original = runner.fingerprint
        def late_xml(path):
            if path.name == "TEST-example.Suite.xml":
                time.sleep(0.005)  # Ensure a distinct Windows file-time tick after the cutoff.
                changed = time.time_ns()
                os.utime(path, ns=(changed, changed))
            return original(path)
        with patch.object(runner, "fingerprint", side_effect=late_xml):
            report, _ = self.execute()
        self.assertEqual(report["verificationPhaseOutcome"], "UNCONFIRMED")
        self.assertIn("late_xml:example.Suite", report["failures"])

    def test_modify_and_restore_source_cannot_claim_observed_stability(self):
        report, _ = self.execute(code="original = Path('source.py').read_bytes()\n"
            "Path('source.py').write_text('value = 9')\n"
            "Path('source.py').write_bytes(original)\n"
            "import os, time\nos.utime('source.py', ns=(time.time_ns(), time.time_ns()))\n")
        self.assertEqual(report["sourceIdentity"], report["sourceIdentityEnd"])
        self.assertIn("source_stat_drift", report["failures"])
        self.assertEqual(report["verificationPhaseOutcome"], "UNCONFIRMED")

    def test_sensitive_root_cannot_bypass_relative_name_guard(self):
        root = self.root / ".secrets"
        root.mkdir()
        (root / "fixture.json").write_text("{}")
        with self.assertRaises(ValueError):
            runner.exact_file(root, "fixture.json")

    def test_real_doctor_accepts_explicit_synthetic_contract(self):
        self.doctor.stop()
        self.contract.update(goal="Verify a synthetic source", knowledge=[{"id": "known", "kind": "fact",
            "summary": "Synthetic contract only", "sourceRef": "fixture:synthetic"}])
        self.contract["stages"][0].update(dependsOn=[], requiredKnowledge=["known"],
            inputs=[{"name": "source", "type": "file", "knowledgeRef": "known"}],
            outputs=[{"name": "result", "type": "JUnit", "knowledgeRef": "known"}],
            api={"applicable": False, "reason": "Local synthetic test", "knowledgeRef": "known"},
            errors=[], steps=["Run a focused fixture", "Verify the recorded outcome"])
        self.contract_path.write_text(json.dumps(self.contract))
        # Keep the doctor's CLI stream wrappers away from pytest's capture buffers.
        with patch("sys.stdout", new_callable=io.StringIO), patch("sys.stderr", new_callable=io.StringIO):
            report, output = self.execute()
        self.assertEqual(report["verificationPhaseOutcome"], "GREEN")
        self.assertTrue(runner.validate_bound_receipt(output, expected_phase="GREEN")["ok"])

    def test_planned_command_and_suites_must_match_before_launch(self):
        self.contract["stages"][0]["successTests"][0]["argvSha256"] = "0" * 64
        self.contract["stages"][0]["successTests"][0]["expectedSuites"] = ["example.Suite"]
        self.contract_path.write_text(json.dumps(self.contract))
        with self.assertRaises(ValueError):
            self.execute()
        self.contract["stages"][0]["successTests"][0]["argvSha256"] = hashlib.sha256(json.dumps(self.command).encode()).hexdigest()
        self.contract["stages"][0]["successTests"][0]["expectedSuites"] = ["UnrelatedSuite"]
        self.contract_path.write_text(json.dumps(self.contract))
        with self.assertRaises(ValueError):
            self.execute()

    def test_foreign_cwd_is_rejected_before_contract_or_sources_are_read(self):
        report, output = self.execute()
        report["cwd"] = str(self.root / "foreign")
        (output / "run.json").write_text(json.dumps(report))
        with patch.object(runner, "bind_contract") as binding:
            checked = runner.validate_bound_receipt(output, expected_phase="GREEN", expected_root=self.root)
        self.assertFalse(checked["ok"])
        binding.assert_not_called()

    def test_exact_clock_conversion_accepts_truncation_but_rejects_outside_boundary(self):
        # Actual child outcome/artifact hashes; only time metadata is synthetic.
        report, output = self.execute()
        base = runner.datetime(2020, 1, 1, tzinfo=runner.timezone.utc)
        epoch_ns = 1577836800000000000
        for microsecond in range(1, 1000):
            end = base.replace(microsecond=microsecond)
            exact_end_ns = epoch_ns + microsecond * 1000
            if exact_end_ns > int(end.timestamp() * 1e9) + 1:
                break
        else:
            self.fail('Synthetic float precision counterexample unavailable')
        report['startedAt'], report['endedAt'] = base.isoformat(), end.isoformat()
        report['ownerRun']['startedAt'] = report['startedAt']
        report['commandStartedNs'], report['commandEndedNs'] = epoch_ns, exact_end_ns + 999
        for row in report['resultFiles']:
            row['sourceModifiedNs'] = epoch_ns + 1
        def checked():
            (output / 'run.json').write_text(json.dumps(report))
            return runner.validate_bound_receipt(output, expected_phase='GREEN')
        self.assertTrue(checked()['ok'])
        report['commandEndedNs'] = exact_end_ns + 1000
        self.assertIn('receipt-command-times-invalid', checked()['diagnostics'])
        report['commandEndedNs'], report['commandStartedNs'] = exact_end_ns + 999, epoch_ns - 1
        self.assertIn('receipt-command-times-invalid', checked()['diagnostics'])

    def test_empty_or_incomplete_stability_cannot_reuse_receipt(self):
        for shape in ([], None, [{"path": "source.py"}]):
            with self.subTest(shape=shape):
                report, output = self.execute()
                report["sourceStability"] = report["sourceStabilityEnd"] = shape
                (output / "run.json").write_text(json.dumps(report))
                self.assertFalse(runner.validate_bound_receipt(output, expected_phase="GREEN")["ok"])

    def test_owner_run_manifest_binds_process_session_and_declared_set(self):
        report, output = self.execute()
        manifest = report["ownerRun"]
        self.assertEqual((manifest["runId"], manifest["tool"]),
                         (report["runId"], "run_verified_command"))
        self.assertEqual(manifest["cwd"], str(self.root))
        self.assertEqual((manifest["commandId"], manifest["contractPath"]),
                         ("focused", "request-contract.json"))
        self.assertEqual((manifest["stageId"], manifest["phase"]), ("one", "GREEN"))
        self.assertEqual(manifest["startedAt"], report["startedAt"])
        self.assertTrue(type(manifest["recorderPid"]) is int and manifest["recorderPid"] > 0)
        self.assertTrue(type(manifest["parentPid"]) is int and manifest["parentPid"] > 0)
        declared = manifest["declared"]
        self.assertEqual(sorted(declared["sources"]), ["check.py", "source.py"])
        self.assertEqual(declared["suites"], ["example.Suite"])
        self.assertEqual(sorted(declared["expectedArtifacts"]),
                         ["TEST-example.Suite.xml", "command.log", "run.json"])
        self.assertTrue(runner.validate_bound_receipt(output, expected_phase="GREEN")["ok"])

    def test_served_receipt_binds_finalized_artifacts_to_same_run(self):
        report, output = self.execute()
        served = report["servedReceipt"]
        self.assertEqual(served["servedFromRunId"], report["runId"])
        self.assertEqual((served["statusAtServe"], served["phaseOutcomeAtServe"]),
                         ("passed", "GREEN"))
        self.assertEqual(set(served["artifactSha256"]),
                         {"command.log", report["resultFiles"][0]["path"]})
        self.assertEqual(served["artifactSha256"]["command.log"], report["logSha256"])
        envelope_keys = ("servedFromRunId", "servedAt", "statusAtServe",
                         "phaseOutcomeAtServe", "artifactSha256")
        self.assertEqual(served["servedSha256"],
                         runner.canonical_hash({k: served[k] for k in envelope_keys}))
        self.assertTrue(runner.validate_bound_receipt(output, expected_phase="GREEN")["ok"])

    def test_owner_run_and_served_tamper_or_absence_are_rejected(self):
        for field, value in (("commandId", "other-command"), ("phase", "RED"),
                             ("cwd", "Z:/foreign")):
            with self.subTest(field=field):
                report, output = self.execute()
                tampered = json.loads((output / "run.json").read_text(encoding="utf-8"))
                tampered["ownerRun"][field] = value
                (output / "run.json").write_text(json.dumps(tampered), encoding="utf-8")
                checked = runner.validate_bound_receipt(output, expected_phase="GREEN")
                self.assertIn("receipt-owner-run-mismatch", checked["diagnostics"])
        envelope_keys = ("servedFromRunId", "servedAt", "statusAtServe",
                         "phaseOutcomeAtServe", "artifactSha256")
        for mode, want in (("foreign-run", "receipt-served-binding-mismatch"),
                           ("artifact-rehash", "receipt-served-binding-mismatch"),
                           ("extra-key", "receipt-served-binding-mismatch"),
                           ("absent", "receipt-owner-run-mismatch")):
            with self.subTest(mode=mode):
                report, output = self.execute()
                tampered = json.loads((output / "run.json").read_text(encoding="utf-8"))
                if mode == "absent":
                    del tampered["ownerRun"], tampered["servedReceipt"]
                elif mode == "foreign-run":
                    tampered["servedReceipt"]["servedFromRunId"] = \
                        "00000000-0000-0000-0000-000000000000"
                elif mode == "artifact-rehash":
                    served = tampered["servedReceipt"]
                    served["artifactSha256"]["command.log"] = "0" * 64
                    served["servedSha256"] = runner.canonical_hash(
                        {k: served[k] for k in envelope_keys})
                else:
                    tampered["servedReceipt"]["unexpected"] = True
                (output / "run.json").write_text(json.dumps(tampered), encoding="utf-8")
                checked = runner.validate_bound_receipt(output, expected_phase="GREEN")
                self.assertIn(want, checked["diagnostics"])


class CliFailureDiagnosticsTest(unittest.TestCase):
    """__main__ 실패 경로: stderr 한 줄 JSON + 원인별 종료 코드."""

    TOOL = Path(__file__).with_name("run_verified_command.py")

    def cli(self, *args, cwd=None):
        return subprocess.run(
            [sys.executable, "-B", str(self.TOOL), *args],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=90, cwd=cwd)

    def stderr_row(self, proc):
        rows = [l for l in proc.stderr.splitlines() if l.strip().startswith("{")]
        return json.loads(rows[-1]) if rows else None

    def test_command_failure_emits_reason_and_preserves_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.cli("--output", str(Path(tmp) / "ev"), "--",
                            sys.executable, "-c", "import sys;sys.exit(7)")
            self.assertEqual(proc.returncode, 7)
            row = self.stderr_row(proc)
            self.assertIsNotNone(row, proc.stderr)
            self.assertEqual(row["tool"], "run_verified_command")
            self.assertEqual(row["reason"], "command-failed")
            self.assertTrue(row["hint"])
            self.assertTrue(json.loads(proc.stdout)["runId"])

    def test_timeout_emits_reason_and_preserves_interrupted_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ev"
            proc = self.cli("--output", str(out), "--timeout", "0.2", "--",
                            sys.executable, "-c", "import time; time.sleep(5)")
            summary = json.loads(proc.stdout)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(summary["status"], "interrupted")
            receipt = json.loads((out / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["interruptionReason"], "timeout")
            self.assertEqual(summary["verificationExitCode"], receipt["verificationExitCode"])
            self.assertEqual(self.stderr_row(proc)["reason"], "timeout")

    def test_evidence_incomplete_is_verification_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.cli("--output", str(Path(tmp) / "ev"),
                            "--suite", "s", "--xml-dir", tmp, "--",
                            sys.executable, "-c", "print('ok')")
            self.assertEqual(proc.returncode, 3)
            row = self.stderr_row(proc)
            self.assertIsNotNone(row, proc.stderr)
            self.assertEqual(row["reason"], "verification-failed")
            self.assertIn("missing_xml", row["detail"])

    def test_missing_contract_path_is_reason_coded(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.cli("--output", "ev",
                            "--contract", "missing.json",
                            "--stage", "s", "--phase", "RED",
                            "--suite", "s", "--xml-dir", ".", "--",
                            sys.executable, "-c", "print('x')", cwd=tmp)
            self.assertEqual(proc.returncode, 4)
            row = self.stderr_row(proc)
            self.assertIsNotNone(row, proc.stderr)
            self.assertEqual(row["reason"], "missing-path")
            # stdout 계약 유지: 기존 error 한 줄이 그대로 남는다
            self.assertEqual(json.loads(proc.stdout)["status"], "error")

    def node_count_cli_receipt(self, code, expected):
        import shutil
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node runtime unavailable")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = root / "count-fixture.cjs"
            fixture.write_text(code, encoding="utf-8")
            output = root / "evidence"
            proc = self.cli("--output", str(output), "--expect-node-tests", str(expected),
                            "--", node, "--test", "--test-reporter=tap", str(fixture))
            summary = json.loads(proc.stdout)
            receipt = json.loads((output / "run.json").read_text(encoding="utf-8"))
            self.assertIn("nodeTestExpectation", summary)
            self.assertIn("testCountsBySource", summary)
            self.assertEqual(summary["runId"], receipt["runId"])
            self.assertEqual(summary["nodeTestExpectation"], receipt["nodeTestExpectation"])
            self.assertEqual(summary["testCountsBySource"], receipt["testCountsBySource"])
            self.assertEqual(summary["exitCode"], receipt["exitCode"])
            self.assertEqual(proc.returncode, receipt["verificationExitCode"])
            return proc, summary

    def test_opt_in_cli_keeps_completed_skipped_and_todo_counts(self):
        code = ("const {test}=require('node:test');test('complete',()=>{});"
                "test.skip('skipped',()=>{});test.todo('planned only');")
        proc, summary = self.node_count_cli_receipt(code, 1)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(summary["nodeTestExpectation"]["expectedExecutedTests"], 1)
        self.assertEqual(summary["nodeTestExpectation"]["observedExecutedTests"], 1)
        counts = summary["testCountsBySource"]["node_test"]["counts"]
        self.assertEqual((counts["tests"], counts["passed"], counts["skipped"], counts["todo"]),
                         (3, 1, 1, 1))

    def test_opt_in_cli_todo_mismatch_keeps_non_success_receipt(self):
        proc, summary = self.node_count_cli_receipt(
            "require('node:test').test.todo('planned only');", 1)
        self.assertEqual(proc.returncode, 3)
        self.assertEqual((summary["status"], summary["exitCode"]), ("evidence_incomplete", 0))
        self.assertEqual(summary["nodeTestExpectation"]["observedExecutedTests"], 0)
        self.assertEqual(summary["testCountsBySource"]["node_test"]["counts"]["todo"], 1)
        self.assertEqual(self.stderr_row(proc)["reason"], "verification-failed")

    def test_opt_in_cli_child_failure_keeps_exit_and_counts(self):
        proc, summary = self.node_count_cli_receipt(
            "require('node:test')('failure',()=>{throw Error('synthetic fixture failure');});", 1)
        self.assertEqual((proc.returncode, summary["exitCode"], summary["status"]), (1, 1, "failed"))
        self.assertEqual(summary["testCountsBySource"]["node_test"]["counts"]["failures"], 1)
        self.assertEqual(self.stderr_row(proc)["reason"], "command-failed")

    def test_no_opt_in_keeps_existing_summary_shape_and_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            for code in (0, 7):
                with self.subTest(code=code):
                    proc = self.cli("--output", str(Path(directory) / str(code)), "--",
                                    sys.executable, "-c", "raise SystemExit(%d)" % code)
                    summary = json.loads(proc.stdout)
                    self.assertEqual(proc.returncode, code)
                    self.assertEqual(set(summary), {"runId", "status", "exitCode",
                                                   "verificationExitCode", "totals", "failures"})

    def test_classify_reason_map(self):
        cases = {
            "contract-stage-phase-required": "contract-error",
            "contract-planned-argv-mismatch": "contract-error",
            "noncanonical-evidence-path": "contract-error",
            "sensitive-evidence-path": "contract-error",
            "nonregular-evidence-file": "missing-path",
            "[Errno 2] No such file or directory": "missing-path",
            "[WinError 2] The system cannot find the file specified": "missing-path",
            "Command 'x' timed out after 1 seconds": "timeout",
            "PermissionError [WinError 5] Access is denied": "permission",
            "[WinError 32] The process cannot access the file because it is being used by another process": "permission",
            "status-doc-lock-busy": "permission",
            "[WinError 183] Cannot create a file when that file already exists": "output-exists",
            "some-unrelated-error": "tool-error",
        }
        for text, expected in cases.items():
            self.assertEqual(runner.classify_failure_reason(text), expected, text)
        self.assertEqual(runner.EXIT_REASON_CODES["missing-path"], 4)
        self.assertEqual(runner.EXIT_REASON_CODES["contract-error"], 5)
        self.assertEqual(runner.EXIT_REASON_CODES["permission"], 9)
        self.assertEqual(runner.EXIT_REASON_CODES["output-exists"], 10)
        # 분류 불가는 기존 2 유지
        self.assertNotIn("tool-error", runner.EXIT_REASON_CODES)


class StartupCostTest(unittest.TestCase):
    """pytk-D06: heavy imports load lazily; --json flag keeps JSON stdout."""

    def test_import_leaves_heavy_modules_unloaded(self):
        code = ("import importlib.util,sys,json\n"
                "spec=importlib.util.spec_from_file_location('rvc_probe',%r)\n"
                "m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)\n"
                "print(json.dumps(sorted(n for n in sys.modules if n in "
                "{'signal','tempfile','random','shutil','xml.etree.ElementTree','bz2','lzma'})))"
                ) % str(Path(runner.__file__))
        proc = subprocess.run([sys.executable, "-B", "-c", code],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        loaded = json.loads(proc.stdout)
        self.assertNotIn("tempfile", loaded)
        self.assertNotIn("xml.etree.ElementTree", loaded)
        self.assertNotIn("signal", loaded)

    def test_status_json_flag_stdout_is_json(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            (output / "run.json").write_text(json.dumps({
                "runId": "synthetic-json-flag", "status": "passed",
                "exitCode": 0, "log": "command.log"}))
            proc = subprocess.run([sys.executable, "-B", str(Path(runner.__file__)),
                                   "status", "--output", str(output), "--json"],
                                  capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            observed = json.loads(proc.stdout)
            self.assertEqual(observed["runId"], "synthetic-json-flag")
            self.assertEqual(observed["observation"], "finalized")


class FrictionHardeningTest(unittest.TestCase):
    """Permission/IO/encoding hardening driven by the session friction report."""

    def test_launched_child_never_inherits_interactive_stdin(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            process = Mock(pid=424244, returncode=0)
            process.wait.return_value = 0
            with patch.object(runner.subprocess, "Popen", return_value=process) as launch:
                report = runner.run([sys.executable, "-c", "pass"], root, root / "run")
            self.assertIs(launch.call_args.kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(report["status"], "passed")

    def test_bom_prefixed_and_corrupt_run_records(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            (output / "run.json").write_bytes(b"\xef\xbb\xbf" + b'{"runId": "bom-run"}')
            self.assertEqual(runner.load_run(output)["runId"], "bom-run")
            (output / "run.json").write_bytes(b"{not json")
            with self.assertRaisesRegex(ValueError, "invalid-run-record"):
                runner.load_run(output)

    def test_run_record_replace_retries_transient_denial(self):
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "run.json"
            real_replace, calls = Path.replace, []
            def flaky(path, target):
                calls.append(1)
                if len(calls) < 3:
                    raise PermissionError("synthetic sharing violation")
                return real_replace(path, target)
            with patch.object(Path, "replace", flaky):
                runner.write_run_record(record, {"runId": "x"})
            self.assertEqual(len(calls), 3)
            self.assertEqual(json.loads(record.read_text())["runId"], "x")

    def test_run_record_syncs_complete_payload_before_replacing(self):
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "run.json"
            real_sync, real_replace = runner.os.fsync, Path.replace
            steps = []

            def sync(fd):
                temporary = record.with_name("run.json.tmp")
                self.assertEqual(json.loads(temporary.read_text(encoding="utf-8")), {"runId": "new"})
                real_sync(fd)
                steps.append("sync")

            def replace(source, destination):
                self.assertEqual(steps, ["sync"])
                return real_replace(source, destination)

            with patch.object(runner.os, "fsync", side_effect=sync), patch.object(Path, "replace", replace):
                runner.write_run_record(record, {"runId": "new"})
            self.assertEqual(runner.load_run(record.parent)["runId"], "new")

    def test_run_record_sync_failure_keeps_last_published_record(self):
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "run.json"
            runner.write_run_record(record, {"runId": "previous"})
            with patch.object(runner.os, "fsync", side_effect=OSError("synthetic sync failure")):
                with self.assertRaisesRegex(OSError, "synthetic sync failure"):
                    runner.write_run_record(record, {"runId": "new"})
            self.assertEqual(runner.load_run(record.parent)["runId"], "previous")

    def test_run_record_replace_persistent_denial_still_surfaces(self):
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "run.json"
            with patch.object(Path, "replace", side_effect=PermissionError("synthetic denial")):
                with self.assertRaises(PermissionError):
                    runner.write_run_record(record, {"runId": "x"})


if __name__ == "__main__":
    unittest.main()
