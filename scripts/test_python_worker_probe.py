#!/usr/bin/env python3
"""test_python_worker_probe.py — focused ephemeral worker probe tests."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import python_worker_probe as probe

SCRIPT = Path(__file__).resolve().with_name("python_worker_probe.py")


class PythonWorkerProbeValidationTests(unittest.TestCase):
    def test_non_loopback_probe_url_is_rejected(self):
        with self.assertRaises(probe.ProbeError) as raised:
            probe.validate_loopback_url("http://example.com/healthz")
        self.assertEqual("non-loopback-url", raised.exception.reason)

    def test_fetch_summary_omits_response_body_values(self):
        fetch = {
            "ok": True,
            "status": 200,
            "url": "http://127.0.0.1:49999/healthz",
            "elapsedMs": 3,
            "bodyBytes": 80,
            "bodySha256": "abc123",
            "bodyTruncated": False,
            "json": {"ok": True, "token": "token-value-123", "detail": "raw-body-value"},
            "jsonError": None,
            "error": None,
            "errorType": None,
        }
        summary = probe.summarize_fetch(fetch)
        serialized = json.dumps(summary, sort_keys=True)
        self.assertNotIn("token-value-123", serialized)
        self.assertNotIn("raw-body-value", serialized)
        self.assertEqual(True, summary["jsonOk"])
        self.assertIn("token", summary["jsonKeys"])


class PythonWorkerProbeLiveTests(unittest.TestCase):
    def test_run_probe_measures_ephemeral_health_stop_and_reload(self):
        result = probe.run_probe(timeout_s=10.0, stop_timeout_s=5.0)
        self.assertTrue(result["ok"], json.dumps(result, indent=2, sort_keys=True))
        worker = result["worker"]
        initial = worker["initial"]
        reloaded = worker["reload"]
        self.assertNotEqual(initial["pid"], reloaded["pid"])
        self.assertNotIn(initial["port"], probe.NEVER_BIND_PORTS)
        self.assertNotIn(reloaded["port"], probe.NEVER_BIND_PORTS)
        self.assertEqual(200, initial["health"]["status"])
        self.assertTrue(initial["health"]["workerVerified"])
        self.assertEqual(200, reloaded["health"]["status"])
        self.assertTrue(reloaded["health"]["workerVerified"])
        self.assertEqual(0, worker["stop"]["exitCode"])
        self.assertTrue(worker["stop"]["graceful"])
        self.assertEqual(0, reloaded["cleanupStop"]["exitCode"])
        self.assertTrue(reloaded["cleanupStop"]["graceful"])
        self.assertGreaterEqual(result["timingsMs"]["startup"], 0)
        self.assertGreaterEqual(result["timingsMs"]["gracefulStop"], 0)
        self.assertGreaterEqual(
            result["timingsMs"]["reloadTurnaround"],
            result["timingsMs"]["gracefulStop"],
        )
        self.assertFalse(result["hub"]["requested"])

    def test_probe_hub_once_read_only_for_200_and_auth_status(self):
        for status in (200, 401):
            with self.subTest(status=status):
                requests = []

                class Handler(BaseHTTPRequestHandler):
                    def do_GET(self):
                        requests.append(self.path)
                        body = json.dumps({"ok": status == 200}).encode("utf-8")
                        self.send_response(status)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)

                    def log_message(self, format, *args):
                        pass

                server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    url = f"http://127.0.0.1:{server.server_address[1]}/healthz"
                    result = probe.probe_hub(url, timeout=2.0)
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=2.0)
                self.assertEqual(1, len(requests))
                self.assertEqual(status, result["status"])
                self.assertEqual(status == 200, result["ok"])
                self.assertTrue(result["readOnly"])
                if status in probe.AUTH_STATUSES:
                    self.assertTrue(result["authStatus"])
                    self.assertTrue(result["authNoRetry"])

    def test_cli_emits_json_and_exits_zero(self):
        completed = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--timeout-s", "8"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual("python-worker-probe.v1", payload["schemaVersion"])
        self.assertTrue(payload["ok"])
        self.assertEqual("127.0.0.1:0", payload["constraints"]["bind"])
        self.assertIn("reloadTurnaround", payload["timingsMs"])


if __name__ == "__main__":
    unittest.main()
