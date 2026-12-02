"""Completion-controlled agent execution, using synthetic children only."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock

def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

runner = load('runtime_runner', 'run_verified_command.py')
launcher_fixture = load('launcher_fixture', 'test_memsync_launcher_context.py')

class RuntimePolicy(unittest.TestCase):
    def test_shared_silent_child_hits_idle_guard_without_total_deadline(self):
        fixture = launcher_fixture.LauncherContext('runTest')
        fixture.setUp()
        try:
            fixture.seed('task-a', 'seed', 'Synthetic idle guard')
            call = fixture.call
            def idle_call(args, expected=0):
                return call([*args, '--idle-timeout', '1'], expected)
            fixture.call = idle_call
            result = fixture.launch('silent', timeout=0, status='timeout', expected=1)
            self.assertEqual(result['reason'], 'provider_idle_timeout')
            self.assertEqual(result['providerAttempts'], 1)
            self.assertTrue(result['providerExitConfirmed'])
        finally:
            fixture.doCleanups()

    def test_real_managed_child_finishes_without_deadline(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = runner.run([sys.executable, '-c', 'print("synthetic completion")'],
                                root, root / 'evidence', timeout=None, scope='devin-dispatch')
            self.assertEqual((result['status'], result['exitCode']), ('passed', 0))

    def test_real_managed_child_without_deadline_remains_cancellable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / 'evidence'
            result = []
            worker = threading.Thread(target=lambda: result.append(runner.run(
                [sys.executable, '-c', 'import time; time.sleep(2)'], root, output,
                timeout=None, scope='devin-dispatch')))
            worker.start()
            try:
                deadline = time.monotonic() + 1.5
                while time.monotonic() < deadline:
                    if (output / 'run.json').exists():
                        current = runner.load_run(output)
                        if current.get('pid'):
                            break
                    time.sleep(0.02)
                else:
                    self.fail('synthetic child did not start')
                runner.run_stop(output, current['runId'])
            finally:
                worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(result[0]['interruptionReason'], 'cancel')
            self.assertNotEqual(result[0]['verificationExitCode'], 0)

    def test_managed_unbounded_wait_finishes_without_busy_poll(self):
        process = Mock(args=['synthetic'])
        process.wait.side_effect = [subprocess.TimeoutExpired(process.args, 0.25), 0]
        self.assertEqual(runner.wait_managed(process, None, lambda: False), 0)
        self.assertEqual([c.kwargs['timeout'] for c in process.wait.call_args_list], [0.25, 0.25])

    def test_managed_unbounded_wait_obeys_cancellation(self):
        process = Mock(args=['synthetic'])
        with self.assertRaises(KeyboardInterrupt):
            runner.wait_managed(process, None, lambda: True)
        process.wait.assert_not_called()

    def test_shared_agent_zero_deadline_completes_one_synthetic_attempt(self):
        fixture = launcher_fixture.LauncherContext('runTest')
        fixture.setUp()
        try:
            fixture.seed('task-a', 'seed', 'Synthetic runtime policy')
            result = fixture.launch('unbounded', timeout=0)
            self.assertEqual(result['providerExit'], 0)
            self.assertEqual(result['providerAttempts'], 1)
            self.assertTrue(result['providerExitConfirmed'])
        finally:
            fixture.doCleanups()

if __name__ == '__main__':
    unittest.main()
