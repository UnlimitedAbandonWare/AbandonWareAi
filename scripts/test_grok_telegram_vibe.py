#!/usr/bin/env python3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scripts.grok_telegram_vibe as gtv

class TestGrokTelegramVibe(unittest.TestCase):
    def test_check_status(self):
        st = gtv.check_status()
        self.assertIn("status", st)
        self.assertEqual(st["status"], "ok")

    def test_stop_leaves_unverified_process_to_managed_launcher(self):
        processes = [{"pid": 19420, "name": "python.exe"}]
        with patch.object(gtv, "_find_bridge_pids", return_value=processes), \
             patch.object(gtv, "_run_ps", return_value={"exit": 1}) as launcher, \
             patch.object(gtv.subprocess, "run") as direct, \
             patch.object(gtv.time, "sleep"):
            result = gtv.stop_bridge()

        launcher.assert_called_once_with(gtv.STOP_PS1, [])
        direct.assert_not_called()
        self.assertEqual(result["orphans_killed"], [])
        self.assertEqual(result["remaining"], [19420])

    def test_restart_does_not_launch_after_stop_refusal(self):
        stop = {"launcher_stop": {"exit": 1}, "remaining": [19420]}
        with patch.object(gtv, "stop_bridge", return_value=stop), \
             patch.object(gtv, "start_bridge", return_value={"exit": 0, "stdout": ""}) as launch, \
             patch.object(gtv, "_read_run_file", return_value={"pid": 19420}), \
             patch.object(gtv.subprocess, "run") as command:
            command.return_value.stdout = "alive"
            result = gtv.restart_bridge("mock")

        launch.assert_not_called()
        self.assertEqual(result["start_exit"], None)
        self.assertEqual(result["owned_instance"], None)

if __name__ == "__main__":
    unittest.main()
