"""Contract tests for pid_resource_sampler using the current Python process."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import unittest

import pid_resource_sampler as sampler

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "pid_resource_sampler.py"
EXPECTED_FIELDS = {
    "schema", "pid", "sampleCount", "durationMs", "intervalMs", "cpuTotalMs",
    "cpuAvgPct", "cpuPeakPct", "rssMinBytes", "rssAvgBytes", "rssP95Bytes", "rssPeakBytes",
}


class TestPidResourceSampler(unittest.TestCase):

    def test_console_probe_counts_distinct_visible_windows_without_window_handles(self):
        from unittest.mock import Mock
        stop = Mock()
        stop.wait.side_effect = [False, False, True]
        # The second window is visible in only one frame.
        frames = iter([{(922714, 20)}, {(922714, 20), (311472, 21)}, {(922714, 20)}])
        report = sampler.console_window_sample(stop, lambda: next(frames))
        self.assertEqual((report['initial'], report['new'], report['peak'], report['frames']), (1, 1, 2, 3))
        self.assertEqual(report['initialOwners'], [20])
        self.assertEqual(report['owners'], [20, 21])
        self.assertNotIn('922714', json.dumps(report))
        self.assertNotIn('311472', json.dumps(report))
        failed = sampler.console_window_sample(Mock(), Mock(side_effect=OSError()))
        self.assertEqual(failed['error'], 'OSError')
        self.assertNotIn('new', failed)

    def test_console_probe_requires_opt_in_and_different_session_or_boot(self):
        from unittest.mock import patch
        with TemporaryDirectory() as tmp, patch.object(sampler, 'start_console_sample', return_value='started') as start:
            root = Path(tmp)
            path = root/'comparison-before.json'
            before = dict(schema=sampler.COMPARE, bootId=1, logon='old')
            sampler.write_json_atomic(path, before)
            self.assertIsNone(sampler.login_console_probe(root, 2, lambda: 'new'))
            sampler.write_json_atomic(path, dict(before, observeConsoles=True))
            self.assertIsNone(sampler.login_console_probe(root, 1, lambda: 'old'))
            self.assertEqual(sampler.login_console_probe(root, 1, lambda: 'new'), 'started')
            self.assertEqual(sampler.login_console_probe(root, 2, lambda: 'old'), 'started')
            sampler.write_json_atomic(root/'comparison-first.json', dict(before, bootId=2, logon='new'))
            self.assertIsNone(sampler.login_console_probe(root, 2, lambda: 'other'))
            (root/'comparison-after.json').touch()
            self.assertIsNone(sampler.login_console_probe(root, 2, lambda: 'new'))
            self.assertEqual(start.call_count, 2)

    def test_next_login_sample_is_bounded_and_boot_is_independent(self):
        from unittest.mock import Mock
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            sample = Mock(return_value={'groups': {'codex.exe': {'count': 2, 'privateBytes': 10}},
                                        'selected': {'main': {'pid': 20, 'jarSha256': 'f'*64},
                                                     'dev': {'pid': 21, 'jarSha256': 'c'*64}}})
            receipt = dict(bootId=22, watchdogTick=True, dryRun=False, selectedServices=[], status='DONE',
                           visibleConsoles={'frames': 4, 'new': 1})
            sampler.write_json_atomic(root/'comparison-before.json', {
                'schema': sampler.COMPARE, 'bootId': 22, 'logon': 'old',
                'selected': {'main': {'pid': 10, 'jarSha256': 'f'*64},
                             'dev': {'pid': 11, 'jarSha256': 'd'*64}},
                'groups': {'codex.exe': {'count': 2, 'privateBytes': 15}}})
            for delta in [dict(dryRun=True), dict(watchdogTick=False), dict(selectedServices=['test']),
                          dict(bootId=None), {}]:
                sampler.record_next_login(root, dict(receipt, **delta), lambda: 'old', sample)
            sample.assert_not_called()
            for _ in range(4):
                sampler.record_next_login(root, receipt, lambda: 'new', sample)
            self.assertEqual(sample.call_count, 2)
            after = json.loads((root/'comparison-after.json').read_text())
            self.assertEqual(after['sameSelectedJar'], {'main': True, 'dev': False})
            self.assertEqual(after['visibleConsoles'], receipt['visibleConsoles'])
            self.assertFalse(after['bootChanged'])
            self.assertTrue(after['logonChanged'])
            self.assertEqual(after['delta']['codex.exe']['privateBytes'], -5)
            self.assertTrue((root/'comparison-first.json').is_file())

    def test_changed_boot_does_not_mix_logins_or_infer_zero(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            receipt = dict(bootId=23, watchdogTick=True, dryRun=False, selectedServices=[], status='DONE')
            sampler.write_json_atomic(root/'comparison-before.json', {
                'schema': sampler.COMPARE, 'bootId': 22, 'logon': 'old', 'groups': {}})
            sampler.record_next_login(root, receipt, lambda: 'new', lambda: {'groups': {}})
            first = json.loads((root/'comparison-first.json').read_text())
            self.assertTrue(first['bootChanged'])
            self.assertEqual(first['delta'], {})
            sampler.record_next_login(root, dict(receipt, bootId=24), lambda: 'another', self.fail)
            self.assertFalse((root/'comparison-after.json').exists())

    def test_measurement_failure_does_not_change_recovery_result(self):
        from unittest.mock import patch
        import post_boot_recover as recovery
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'comparison-before.json').touch()
            with patch.object(recovery, 'DEFAULT_STATE_DIR', root), \
                    patch.object(recovery, 'run_recovery', return_value={'status': 'DONE'}), \
                    patch.object(sampler, 'record_next_login', side_effect=OSError) as failed:
                self.assertEqual(recovery.main(['--watchdog-tick']), 0)
                failed.assert_called_once()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *map(str, args)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=10,
        )

    def assert_schema_and_ordering(self, payload, pid, interval_ms):
        self.assertEqual(set(payload), EXPECTED_FIELDS)
        self.assertEqual(payload["schema"], sampler.SCHEMA)
        self.assertEqual(payload["pid"], pid)
        self.assertEqual(payload["intervalMs"], interval_ms)
        self.assertGreaterEqual(payload["sampleCount"], 1)
        self.assertGreaterEqual(payload["durationMs"], 0)
        self.assertGreaterEqual(payload["cpuTotalMs"], 0)
        self.assertGreaterEqual(payload["cpuAvgPct"], 0)
        self.assertGreaterEqual(payload["cpuPeakPct"], 0)
        self.assertGreater(payload["rssMinBytes"], 0)
        self.assertLessEqual(payload["rssMinBytes"], payload["rssAvgBytes"])
        self.assertLessEqual(payload["rssAvgBytes"], payload["rssP95Bytes"])
        self.assertLessEqual(payload["rssP95Bytes"], payload["rssPeakBytes"])
        self.assertGreaterEqual(payload["rssPeakBytes"], payload["rssMinBytes"])

    def test_idle_wait_uses_the_process_handle_instead_of_polling(self):
        from unittest.mock import patch
        elapsed_ms = 0
        calls = []

        def wait(timeout_ms=0):
            nonlocal elapsed_ms
            calls.append(timeout_ms)
            elapsed_ms += timeout_ms
            return len(calls) < 7

        with patch.object(sampler, "WindowsProcessHandle") as handle, \
                patch.object(sampler.time, "monotonic", side_effect=lambda: elapsed_ms / 1000):
            handle.return_value.__enter__.return_value.alive.side_effect = wait
            samples, duration = sampler.collect_samples(os.getpid(), 250, 0.36)
        self.assertEqual(len(samples), 2)
        self.assertEqual(duration, 360)
        self.assertEqual(calls, [250, 0, 110])

    def test_live_current_process_cli_writes_schema_json(self):
        with TemporaryDirectory() as temporary:
            out = Path(temporary) / "current-process.json"
            result = self.run_cli(
                "--pid", os.getpid(), "--interval-ms", 30,
                "--max-seconds", 0.35, "--out", out,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assert_schema_and_ordering(payload, os.getpid(), 30)
            self.assertGreaterEqual(payload["sampleCount"], 2)
            self.assertGreaterEqual(payload["durationMs"], 250)
            self.assertLess(payload["durationMs"], 3000)
            self.assertEqual(list(Path(temporary).glob("*.tmp")), [])

    def test_stop_file_ends_sampling_before_max_seconds(self):
        with TemporaryDirectory() as temporary:
            out = Path(temporary) / "stop-file.json"
            stop_file = Path(temporary) / "stop.now"
            timer = threading.Timer(0.12, stop_file.touch)
            timer.start()
            try:
                result = self.run_cli(
                    "--pid", os.getpid(), "--interval-ms", 30,
                    "--max-seconds", 5, "--stop-file", stop_file, "--out", out,
                )
            finally:
                timer.cancel()
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assert_schema_and_ordering(payload, os.getpid(), 30)
            self.assertLess(payload["durationMs"], 2000)

    def test_target_process_exit_ends_sampling_before_max_seconds(self):
        child = subprocess.Popen(
            [sys.executable, "-B", "-c", "import time; time.sleep(0.45)"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            with TemporaryDirectory() as temporary:
                out = Path(temporary) / "exited-target.json"
                result = self.run_cli(
                    "--pid", child.pid, "--interval-ms", 30,
                    "--max-seconds", 5, "--out", out,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                payload = json.loads(out.read_text(encoding="utf-8"))
                self.assert_schema_and_ordering(payload, child.pid, 30)
                self.assertLess(payload["durationMs"], 2500)
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)

    def test_summary_calculates_cpu_and_nearest_rank_rss_percentile(self):
        samples = [
            sampler.ProcessSample(at=10.0, cpu_100ns=1_000_000, rss_bytes=100),
            sampler.ProcessSample(at=10.1, cpu_100ns=2_000_000, rss_bytes=200),
            sampler.ProcessSample(at=10.2, cpu_100ns=3_000_000, rss_bytes=300),
            sampler.ProcessSample(at=10.4, cpu_100ns=3_500_000, rss_bytes=400),
        ]
        summary = sampler.summarize(1234, 100, samples, 450)
        self.assertEqual(summary["sampleCount"], 4)
        self.assertEqual(summary["durationMs"], 450)
        self.assertEqual(summary["cpuTotalMs"], 250.0)
        self.assertEqual(summary["cpuAvgPct"], 62.5)
        self.assertEqual(summary["cpuPeakPct"], 100.0)
        self.assertEqual(summary["rssMinBytes"], 100)
        self.assertEqual(summary["rssAvgBytes"], 250.0)
        self.assertEqual(summary["rssP95Bytes"], 400)
        self.assertEqual(summary["rssPeakBytes"], 400)


if __name__ == "__main__":
    unittest.main()
