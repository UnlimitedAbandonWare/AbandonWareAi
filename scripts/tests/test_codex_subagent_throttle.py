import datetime as dt
import json
import unittest
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from scripts import codex_subagent_throttle as throttle
from scripts import devin_3h_max_loop as loop
from scripts.codex_subagent_throttle import acquire_slot, release_slot, count_active_slots

class TestCodexSubagentThrottle(unittest.TestCase):
    def setUp(self):
        base = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(throttle, "THROTTLE_BASE_DIR", base))
        self.enterContext(patch.dict(os.environ, {throttle.TOTAL_CAP_ENV: "3"}))
        self.enterContext(patch.object(throttle.psutil, "pid_exists", return_value=True))

    def test_acquire_and_release(self):
        real_pid = os.getpid()
        ok, slot = acquire_slot("test_role", pid=real_pid, timeout_sec=2)
        self.assertTrue(ok)
        self.assertTrue(os.path.exists(slot))

        rel = release_slot(slot)
        self.assertTrue(rel)
        self.assertFalse(os.path.exists(slot))

    def test_verifier_cap_with_live_processes(self):
        self.assertEqual(throttle.MAX_VERIFIERS, 2)
        self.assertTrue(acquire_slot("verifier_test", pid=1, timeout_sec=1)[0])
        self.assertTrue(acquire_slot("independent_check", pid=2, timeout_sec=1)[0])
        self.assertFalse(acquire_slot("other_verifier", pid=3, timeout_sec=0.02)[0])
        self.assertTrue(acquire_slot("general", pid=3, timeout_sec=1)[0])

    def test_raised_headroom_and_pressure_fallback(self):
        with patch.dict(os.environ, {throttle.TOTAL_CAP_ENV: "5"}), \
             patch.object(throttle.psutil, "virtual_memory", return_value=SimpleNamespace(available=9 * 1024**3)), \
             patch.object(throttle.psutil, "cpu_percent", return_value=25) as cpu:
            for pid in range(1, 6):
                self.assertTrue(acquire_slot("worker", pid=pid, timeout_sec=1)[0])
            self.assertEqual(count_active_slots(), 5)
            self.assertFalse(acquire_slot("worker", pid=6, timeout_sec=0.02)[0])
            cpu.return_value = 75
            self.assertEqual(throttle.effective_total_cap(), 3)


class TestDevinSprintAdmission(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(loop, "DISPATCH_DIR", self.root))
        self.now = dt.datetime(2026, 11, 29, 12, tzinfo=dt.timezone.utc)
        self.config = {
            "maxConcurrent": 20,
            "freeMaxConcurrent": 20,
            "hardCapAbsolute": 20,
            "freeInitialConcurrent": 2,
            "managedLocalModel": {
                "model": "swe-2-1-max",
                "freeUntilExclusive": "2026-12-09T08:00:00Z",
                "paidFallback": False,
            },
        }
        self.save("dispatch.config.json", self.config)

    def save(self, filename, data):
        (self.root / filename).write_text(json.dumps(data), encoding="utf-8")

    def test_respects_stage_pressure_and_configured_ceiling(self):
        self.assertEqual(loop.LOOP_MAX_CONCURRENT_CAP, 20)
        self.assertEqual(loop.dispatcher_sprint_cap(now=self.now), (2, "ok"))
        self.save("recovery-drain.json", {"ramp": {"stage": 20, "cap": 20}})
        self.assertEqual(loop.dispatcher_sprint_cap(now=self.now), (20, "ok"))
        self.assertEqual(loop.dispatcher_sprint_cap(now=self.now, host_healthy=False), (10, "ok"))
        self.config["maxConcurrent"] = 10
        self.save("dispatch.config.json", self.config)
        self.assertEqual(loop.dispatcher_sprint_cap(now=self.now), (10, "ok"))
        self.save("recovery-drain.json", {"ramp": {"stage": 8, "cap": 4}})
        self.assertEqual(loop.dispatcher_sprint_cap(now=self.now), (4, "ok"))

    def test_cooldown_deadline_and_confirmed_probe(self):
        account = {"cooldownUntilUtc": "2026-11-29T12:00:00.0000000Z"}
        state = {"scopeVersion": 1, "account": account, "rateEpoch": "a"}
        self.save("ratelimit-cooldown.json", state)
        self.assertEqual(loop.dispatcher_sprint_cap(now=self.now - dt.timedelta(seconds=1)),
                         (0, "dispatcher-cooldown"))
        self.assertEqual(loop.dispatcher_sprint_cap(now=self.now), (0, "dispatcher-recovery"))
        account["recoveredUntilUtc"] = "2026-11-29T12:00:00+00:00"
        self.save("ratelimit-cooldown.json", state)
        ramp = {"epoch": "a", "stage": 2, "cap": 2}
        self.save("recovery-drain.json", {"probe": {"generation": "g"}, "ramp": ramp})
        self.assertEqual(loop.dispatcher_sprint_cap(now=self.now), (0, "dispatcher-recovery"))
        self.save("recovery-drain.json", {"ramp": ramp})
        self.assertEqual(loop.dispatcher_sprint_cap(now=self.now), (2, "ok"))

    def test_live_occupancy_refuses_next_start_at_cap(self):
        fleet = {"freeSlots": 1, "freeRamGB": 12, "activeRuns": 19}
        with patch.object(loop, "cpu_load_pct", return_value=40), \
             patch.object(loop, "dispatcher_sprint_cap", return_value=(20, "ok")):
            self.assertEqual(loop.resource_guard(fleet), (True, "ok"))
            fleet["activeRuns"] = 20
            self.assertEqual(loop.resource_guard(fleet), (False, "dispatcher-capacity"))

    def test_unreadable_state_holds_feeder(self):
        (self.root / "recovery-drain.json").write_text("{", encoding="utf-8")
        self.assertEqual(loop.dispatcher_sprint_cap(now=self.now), (0, "dispatcher-state-unavailable"))

if __name__ == "__main__":
    unittest.main()
