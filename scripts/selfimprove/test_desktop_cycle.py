from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import desktop_cycle as cycle
from common import output_lock, write_json


NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)


class CycleTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.directory = self.root / "state"
        self.directory.mkdir()
        self.state = cycle.new_state()

    def check(self, status, reason="fixture"):
        return lambda *_: cycle.observation(status, reason)

    def test_healthy_and_missed_intervals(self):
        run = lambda when: cycle.tick(self.root, self.directory, self.state, lambda: when, self.check("PASS"))
        self.assertCountEqual(run(NOW), cycle.CADENCE)
        self.assertEqual(run(NOW), [])
        self.state = cycle.state_at(self.directory)
        self.assertCountEqual(run(NOW + timedelta(days=14)), cycle.CADENCE)
        self.assertEqual(self.state["observations"], 2 * (len(cycle.CADENCE) - 1))
        self.assertIsNone(cycle.claim(self.directory, self.state, NOW + timedelta(days=14)))

    def test_one_claim_survives_restart(self):
        self.assertIsNone(cycle.claim(self.directory, self.state, NOW))
        result = cycle.observation("FAIL", "fixture")
        cycle.remember(self.state, "regression", result, NOW)
        self.assertIsNone(cycle.claim(self.directory, self.state, NOW))
        now = NOW + timedelta(hours=6)
        cycle.remember(self.state, "regression", result, now)
        picked = cycle.claim(self.directory, self.state, now)
        self.assertEqual(picked["lane"], "regression")
        reloaded = cycle.state_at(self.directory)
        cycle.remember(reloaded, "regression", result, now + timedelta(hours=6))
        self.assertEqual(next(iter(reloaded["cases"].values()))["taskId"], picked["taskId"])
        self.assertIsNone(cycle.claim(self.directory, reloaded, now + timedelta(hours=6)))

    def test_one_active_claim_and_distinct_cases(self):
        for name in ("first", "second"):
            result = cycle.observation("FAIL", name)
            cycle.remember(self.state, "homepage", result, NOW)
            cycle.remember(self.state, "homepage", result, NOW + timedelta(hours=1))
        self.assertEqual(len({row["taskId"] for row in self.state["cases"].values()}), 2)
        self.assertEqual(self.state["cases"]["homepage:first"]["state"], "CLEARED")

    def test_hold_and_pause_prevent_replay(self):
        def probe(_root, lane, _now):
            seen.append(lane)
            return cycle.observation("HOLD", "rate-limit", hardStop=True)

        seen = []
        cycle.tick(self.root, self.directory, self.state, lambda: NOW, probe)
        self.state = cycle.state_at(self.directory)
        self.assertTrue(self.state["lanes"]["homepage"]["hardStop"])
        write_json(self.directory / "pause.json", {"paused": True})
        now = NOW + timedelta(days=10)
        self.assertEqual(cycle.tick(self.root, self.directory, self.state, lambda: now, probe), [])
        write_json(self.directory / "pause.json", {"paused": False})
        self.assertEqual(cycle.tick(self.root, self.directory, self.state, lambda: now, probe), ["outcomes"])
        self.assertEqual(seen.count("homepage"), 1)
        cycle.clear_hard_stop(self.directory, self.state, "homepage")
        self.assertEqual(cycle.tick(self.root, self.directory, self.state, lambda: now, probe), ["homepage"])

    def test_live_owner_excludes_second_process(self):
        args = [sys.executable, "-B", "-c", "from common import output_lock; from pathlib import Path; "
                "lock = output_lock(Path(__import__('sys').argv[1])); lock.__enter__()", str(self.directory)]
        with output_lock(self.directory):
            run = subprocess.run(args, cwd=Path(cycle.__file__).parent, capture_output=True, check=False, timeout=10)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn(b"BlockingIOError", run.stderr)
        self.assertEqual(subprocess.run(args, cwd=Path(cycle.__file__).parent, capture_output=True,
                                        check=False, timeout=10).returncode, 0)

    def test_fresh_partial_watchdog_is_hold(self):
        path = self.root / "var/post-boot-recovery/latest.json"
        path.parent.mkdir(parents=True)
        write_json(path, {"dryRun": False, "finishedAtUtc": NOW.isoformat(), "status": "PARTIAL"})
        self.assertEqual(cycle.boot_observation(self.root, NOW)["status"], "HOLD")
        self.assertEqual(cycle.boot_observation(self.root, NOW + timedelta(hours=1))["status"], "NOT_RUN")

    def test_cadence_does_not_drift_after_slow_probes(self):
        cycle.remember(self.state, "runtime", cycle.observation("PASS", "fixture"), NOW + timedelta(seconds=5))
        self.assertTrue(cycle.due(self.state, "runtime", NOW + timedelta(minutes=30)))

    def test_bookkeeping_does_not_count_as_an_observation(self):
        cycle.tick(self.root, self.directory, self.state, lambda: NOW, self.check("NOT_RUN"))
        self.assertEqual(self.state["usableObservations"], 0)
        self.assertEqual(self.state["lanes"]["outcomes"]["status"], "RECORDED")


if __name__ == "__main__":
    unittest.main()
