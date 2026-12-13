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
