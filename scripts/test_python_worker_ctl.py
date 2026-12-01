#!/usr/bin/env python3
"""test_python_worker_ctl.py — isolated live-worker tests for python_worker_ctl.py."""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import python_worker_ctl as ctl

try:
    import psutil
except ImportError:  # pragma: no cover - controller skips in the same condition
    psutil = None

SCRIPT = Path(__file__).resolve().with_name("python_worker_ctl.py")

WORKER_SOURCE = r'''
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port = int(sys.argv[1])
token = sys.argv[2] if len(sys.argv) > 2 else ""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?", 1)[0] == "/healthz":
            body = json.dumps({"ok": True, "pid": os.getpid(), "token": token}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = b"not found"
        self.send_response(404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
print("ready", os.getpid(), flush=True)
server.serve_forever()
'''


def unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@unittest.skipIf(psutil is None, "psutil is required for live worker tests")
class PythonWorkerCtlLiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="python-workerctl-test-")
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.log_dir = self.tmp_path / "logs"
        self.worker_py = self.tmp_path / "temp_http_worker.py"
        self.worker_py.write_text(WORKER_SOURCE, encoding="utf-8")
        self.port = unused_port()
        self.token = "workerctl-test-" + uuid.uuid4().hex
        self.command = [sys.executable, str(self.worker_py), str(self.port), self.token]
        self.worker_identity = None
        self.addCleanup(self.cleanup_worker)

    def start_worker(self, label="case"):
        started = ctl.start_worker(
            self.command,
            port=self.port,
            log_dir=self.log_dir,
            label=label,
            health_timeout=8.0,
        )
        self.worker_identity = started["identity"]
        return started

    def stop_worker(self):
        identity = self.worker_identity
        if identity is None:
            return None
        stopped = ctl.stop_verified_worker(
            self.port,
            expected_pid=identity["pid"],
            expected_create_time=identity["create_time"],
            cmd_contains=(str(self.worker_py), self.token),
            timeout=6.0,
        )
        self.worker_identity = None
        return stopped

    def cleanup_worker(self):
        identity = self.worker_identity
        if identity is None:
            return
        try:
            self.stop_worker()
            return
        except Exception:
            pass
        try:
            current = ctl.process_identity(identity["pid"])
            matches = ctl.evaluate_identity(
                current,
                expected_pid=identity["pid"],
                expected_create_time=identity["create_time"],
                cmd_contains=(str(self.worker_py), self.token),
            )
            if matches["ok"]:
                proc = psutil.Process(identity["pid"])
                proc.terminate()
                proc.wait(timeout=2)
        except Exception:
            pass
        self.worker_identity = None

    def test_restart_isolated_temp_worker_and_cleanup(self):
        started = self.start_worker(label="restartcase")
        old_identity = dict(started["identity"])
        self.assertEqual(200, started["health"]["status"])
        self.assertTrue((self.log_dir / "restartcase.stdout.log").is_file())
        self.assertTrue((self.log_dir / "restartcase.stderr.log").is_file())
        self.assertIn("ready", (self.log_dir / "restartcase.stdout.log").read_text(encoding="utf-8", errors="replace"))

        restarted = ctl.restart_worker(
            self.port,
            self.command,
            expected_pid=old_identity["pid"],
            expected_create_time=old_identity["create_time"],
            cmd_contains=(str(self.worker_py), self.token),
            log_dir=self.log_dir,
            label="restartcase",
            stop_timeout=6.0,
            health_timeout=8.0,
        )
        new_identity = restarted["started"]["identity"]
        self.worker_identity = dict(new_identity)
        self.assertNotEqual(old_identity["pid"], new_identity["pid"])
        self.assertEqual(200, restarted["started"]["health"]["status"])
        self.assertIn(new_identity["pid"], ctl.listener_pids(self.port))
        try:
            old_current = ctl.process_identity(old_identity["pid"])
        except ctl.WorkerCtlError as exc:
            self.assertEqual("process-missing", exc.reason)
        else:
            self.assertNotEqual(old_identity["create_time"], old_current.create_time)

        stopped = self.stop_worker()
        self.assertIsNotNone(stopped)
        self.assertTrue(stopped["portDrained"])
        self.assertEqual([], ctl.listener_rows(self.port))

    def test_mismatched_creation_time_refuses_stop_and_preserves_worker(self):
        started = self.start_worker(label="guardcase")
        identity = started["identity"]
        with self.assertRaises(ctl.WorkerCtlError) as raised:
            ctl.stop_verified_worker(
                self.port,
                expected_pid=identity["pid"],
                expected_create_time=float(identity["create_time"]) + 600.0,
                cmd_contains=(str(self.worker_py), self.token),
                timeout=1.0,
            )
        self.assertEqual("identity-mismatch", raised.exception.reason)
        self.assertIn("creation-time-mismatch", raised.exception.details["mismatches"])
        self.assertTrue(ctl.probe_health(f"http://127.0.0.1:{self.port}/healthz")["ok"])
        self.assertIsNotNone(self.stop_worker())

    def test_status_report_and_cli_are_read_only(self):
        started = self.start_worker(label="statuscase")
        identity = started["identity"]
        report = ctl.status_report(self.port)
        self.assertTrue(report["ok"])
        self.assertEqual(200, report["health"]["status"])
        self.assertIn(identity["pid"], [owner["pid"] for owner in report["owners"]])
        self.assertFalse(report["protected"])
        self.assertFalse(report["readOnly"])

        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "status", "--port", str(self.port)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(0, proc.returncode, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(200, payload["health"]["status"])
        self.assertIn(identity["pid"], [owner["pid"] for owner in payload["owners"]])
        self.assertIsNotNone(self.stop_worker())


class PythonWorkerCtlPolicyTests(unittest.TestCase):
    def test_protected_and_read_only_ports_reject_mutation_before_inspection(self):
        cases = [
            (80, "protected-port"),
            (443, "protected-port"),
            (18180, "protected-port"),
            (18181, "protected-port"),
            (18190, "protected-port"),
            (18310, "read-only-port"),
        ]
        for port, reason in cases:
            with self.subTest(port=port):
                with self.assertRaises(ctl.WorkerCtlError) as raised:
                    ctl.ensure_mutable_port(port)
                self.assertEqual(reason, raised.exception.reason)

    def test_identity_requires_pid_creation_time_and_command_token(self):
        identity = ctl.ProcessIdentity(
            pid=1234,
            create_time=100.0,
            cmdline=("python.exe", "worker.py", "marker"),
            exe="python.exe",
            name="python.exe",
        )
        missing = ctl.evaluate_identity(
            identity,
            expected_pid=None,
            expected_create_time=None,
            cmd_contains=(),
        )
        self.assertFalse(missing["ok"])
        self.assertIn("identity-fields-required", missing["mismatches"])
        good = ctl.evaluate_identity(
            identity,
            expected_pid=1234,
            expected_create_time=100.0,
            cmd_contains=("worker.py", "marker"),
        )
        self.assertTrue(good["ok"])


if __name__ == "__main__":
    unittest.main()
