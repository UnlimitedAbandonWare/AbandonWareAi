"""Regression for exact-ID managed fleet status, with no worker launches."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devin_fleet_orchestrate as fleet


class FleetStatusAttemptTest(unittest.TestCase):
    def test_status_keeps_attempt_identity_and_distinguishes_native_and_fallback(self):
        start = "2026-11-25T08:31:30Z"
        end = "2026-11-25T08:32:30Z"
        receipt = {"ok": True, "runs": [
            {"run_id": "r1", "state": "RUNNING", "started": True,
             "terminal": False, "returned": False,
             "dispatchRunId": "dispatch-a", "startedAt": start},
            {"run_id": "r2", "state": "NEEDS_CONFIRM", "started": True,
             "terminal": True, "returned": False, "accepted": False,
             "dispatchRunId": "dispatch-b", "startedAt": start, "endedAt": end},
            {"run_id": "r3", "state": "PENDING", "started": False,
             "terminal": False, "returned": False, "dispatchRunId": "", "endedAt": ""},
            {"run_id": "r4", "state": "NEEDS_CONFIRM", "started": False,
             "terminal": True, "returned": False, "dispatchRunId": "",
             "startedAt": "", "endedAt": end, "fallbackProvider": "mcp_cli"},
            {"run_id": "r5", "state": "STOPPED", "started": False,
             "terminal": True, "returned": False, "dispatchRunId": "dispatch-fenced"},
        ]}
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(output), mock.patch.object(
            fleet, "run_devin_sub", return_value=receipt
        ):
            manifest = Path(temp) / "manifest.json"
            workers = [{"worker": f"D{idx:02}", "run_id": run["run_id"]}
                       for idx, run in enumerate(receipt["runs"], 1)]
            manifest.write_text(json.dumps({"workers": workers}), encoding="utf-8")
            code = fleet.main(["status", "--manifest", str(manifest)])

        self.assertEqual(code, 0)
        active, stopped, pending, fallback, fenced = json.loads(output.getvalue())["runs"]
        self.assertEqual((active["run_id"], active["dispatchRunId"], active["startedAt"]),
                         ("r1", "dispatch-a", start))
        self.assertNotIn("endedAt", active)
        self.assertEqual((stopped["run_id"], stopped["dispatchRunId"], stopped["endedAt"]),
                         ("r2", "dispatch-b", end))
        self.assertEqual((stopped["terminal"], stopped["returned"], stopped["accepted"]),
                         (True, False, False))
        self.assertFalse(pending["started"])
        self.assertNotIn("dispatchRunId", pending)
        self.assertNotIn("endedAt", pending)
        self.assertFalse(fallback["started"])
        self.assertNotIn("dispatchRunId", fallback)
        self.assertNotIn("startedAt", fallback)
        self.assertEqual((fallback["fallbackProvider"], fallback["endedAt"]), ("mcp_cli", end))
        self.assertEqual((fenced["dispatchRunId"], fenced["started"]), ("dispatch-fenced", False))
