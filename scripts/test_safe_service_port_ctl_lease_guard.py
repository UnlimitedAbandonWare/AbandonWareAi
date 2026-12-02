import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

import agent_port_lease as port_lease
import safe_service_port_ctl as ctl


class ServicePortProbeTests(unittest.TestCase):
    def test_powershell_denied_falls_back_to_netstat_listeners(self):
        tcp_rows = (
            "  TCP  0.0.0.0:8180     0.0.0.0:0        LISTENING    12345\n"
            "  TCP  127.0.0.1:8180   127.0.0.1:22222  ESTABLISHED  56789\n"
            "  TCP  127.0.0.1:22222  127.0.0.1:8180   ESTABLISHED  34567\n"
            "  TCP  0.0.0.0:18180   0.0.0.0:0        LISTENING    99999\n"
        )
        tcpv6_rows = (
            "  TCP  [::]:8180        [::]:0           LISTENING    12345\n"
            "  TCP  [::1]:8180       [::]:0           LISTENING    6789\n"
        )
        denied = subprocess.CompletedProcess(["powershell.exe"], 1, "", "Access denied")
        for ps_failure in (denied, PermissionError("Access denied")):
            with self.subTest(ps_failure=type(ps_failure).__name__):
                with mock.patch.object(ctl.subprocess, "run", side_effect=[
                    ps_failure,
                    subprocess.CompletedProcess(["netstat"], 0, tcp_rows),
                    subprocess.CompletedProcess(["netstat"], 0, tcpv6_rows),
                ]) as run:
                    self.assertEqual(ctl.list_listeners(8180), [6789, 12345])
                self.assertEqual(run.call_args_list[1].args[0], ["netstat", "-ano", "-p", "tcp"])
                self.assertEqual(run.call_args_list[2].args[0], ["netstat", "-ano", "-p", "tcpv6"])

    def test_successful_empty_powershell_result_is_free(self):
        empty = subprocess.CompletedProcess(["powershell.exe"], 0, "[]")
        with mock.patch.object(ctl.subprocess, "run", side_effect=[empty]):
            self.assertEqual(ctl.list_listeners(18180), [])

    def test_lookup_failure_exits_one_for_all_commands(self):
        for command in ("inspect", "stop-owned", "wait-free"):
            with self.subTest(command=command):
                denied = subprocess.CompletedProcess(["powershell.exe"], 1, "", "Access denied")
                failed = subprocess.CompletedProcess(["netstat"], 1, "")
                with mock.patch.object(ctl.subprocess, "run", side_effect=[denied, failed]), \
                     mock.patch.object(port_lease, "lookup_port_owner", return_value=None):
                    with contextlib.redirect_stdout(io.StringIO()) as output:
                        code = ctl.main([command, "--port", "18180", "--json"])
                report = json.loads(output.getvalue())
                self.assertEqual(code, 1)
                self.assertEqual(report["exit"], 1)
                self.assertEqual(report["verdict"], "error")
                self.assertIn("listener_lookup_unavailable", report["error"])

    def test_json_omits_command_line_for_inspect_and_nested_stop_report(self):
        raw_command = "java.exe -Dtest.fixture=synthetic-marker"
        process = {"pid": 12345, "name": "java.exe", "commandHash": "fixture-hash",
                   "commandLine": raw_command}
        for command, options in (("inspect", []), ("stop-owned", ["--dry-run"])):
            with self.subTest(command=command):
                with mock.patch.object(ctl, "list_listeners", return_value=[12345]), \
                     mock.patch.object(ctl, "get_process", return_value=process), \
                     mock.patch.object(port_lease, "lookup_port_owner", return_value=None), \
                     mock.patch.object(ctl, "evaluate_ownership", return_value={
                         "owned": True, "evidence": ["fixture"], "reason": "fixture-reason",
                     }), contextlib.redirect_stdout(io.StringIO()) as output:
                    code = ctl.main([command, "--port", "18180", "--json", *options])
                self.assertEqual(code, 0)
                self.assertNotIn(raw_command, output.getvalue())
                report = json.loads(output.getvalue())
                self.assertEqual(report.get("inspect", report)["processes"], [{
                    "pid": 12345, "name": "java.exe", "commandHash": "fixture-hash",
                    "owned": True, "evidence": ["fixture"], "reason": "fixture-reason",
                }])
                self.assertEqual(process["commandLine"], raw_command)


class ServicePortLeaseGuardTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tool = port_lease.AgentPortLease(root)
        self.port = 25492
        self.pid = 12345
        self.listener = True
        self.locked = False
        self.probes = []
        self.write_lease("lane-2")
        self.enterContext(mock.patch.object(ctl, "acquire_lock", self.lock))
        self.enterContext(mock.patch.object(ctl, "list_listeners", self.listeners))
        self.enterContext(mock.patch.object(ctl, "get_process", self.process))
        self.owns = self.enterContext(mock.patch.object(
            ctl, "evaluate_ownership", return_value={"owned": True, "evidence": ["fixture"]},
        ))
        self.signal = self.enterContext(mock.patch.object(ctl, "stop_pid", side_effect=self.stop))

    def write_lease(self, owner):
        self.tool.save_lease({
            "leaseId": "apl-guard", "owner": owner, "port": self.port, "pid": self.pid,
            "state": "running",
            "expiresAt": port_lease.iso(port_lease.utc_now() + timedelta(minutes=5)),
        })

    @contextlib.contextmanager
    def lock(self, wait_seconds):
        self.assertFalse(self.locked)
        self.locked = True
        try:
            yield "mock-port-authority.lock"
        finally:
            self.locked = False

    def listeners(self, port):
        self.assertEqual(self.port, port)
        self.probes.append(self.locked)
        return [self.pid] if self.listener else []

    def process(self, pid):
        self.assertEqual(self.pid, pid)
        if self.listener:
            return {"pid": pid, "created": "fixture", "commandHash": "hash", "name": "java.exe"}
        return None

    def stop(self, pid, force):
        self.assertTrue(self.locked)
        self.assertEqual(pid, self.pid)
        self.listener = False
        return 0, ""

    def run_cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = ctl.main([args[0], "--port", str(self.port), "--json",
                             "--lease-dir", str(self.tool.store), *args[1:]])
        return code, json.loads(output.getvalue())

    def test_managed_stop_refuses_foreign_or_omitted_owner_before_probe_or_signal(self):
        self.port = 18190
        self.write_lease("lane-2")
        for owner in ([], ["--owner", "foreign"]):
            with self.subTest(owner=owner):
                code, report = self.run_cli("stop-owned", *owner)
                self.assertEqual(code, ctl.EXIT_REFUSED)
                self.assertEqual(report["reason"], "foreign_port_lease_owner")
                self.assertEqual(report["leaseOwner"], "lane-2")
        self.assertEqual(self.probes, [])
        self.signal.assert_not_called()

    def test_dynamic_inspect_requires_matching_lease_and_verifies_under_lock(self):
        code, report = self.run_cli("inspect", "--allow-leased-port", "--owner", "lane-2")
        self.assertEqual(code, ctl.EXIT_OK)
        self.assertTrue(report["owned"])
        self.assertEqual(self.probes, [True])
        code, report = self.run_cli("inspect", "--allow-leased-port", "--owner", "foreign")
        self.assertEqual(code, ctl.EXIT_REFUSED)
        self.assertEqual(report["reason"], "foreign_port_lease_owner")
        self.assertEqual(self.probes, [True])

    def test_dynamic_inspect_and_stop_refuse_missing_lease(self):
        self.tool.lease_path("apl-guard").unlink()
        for command in ("inspect", "stop-owned"):
            with self.subTest(command=command):
                code, report = self.run_cli(command, "--allow-leased-port", "--owner", "lane-2")
                self.assertEqual(code, ctl.EXIT_REFUSED)
                self.assertEqual(report["reason"], "active_port_lease_required")
        self.assertEqual(self.probes, [])
        self.signal.assert_not_called()

    def test_matching_dynamic_owner_stops_only_verified_listener_under_lock(self):
        code, report = self.run_cli("stop-owned", "--allow-leased-port", "--owner", "lane-2")
        self.assertEqual(code, ctl.EXIT_OK)
        self.assertEqual(report["verdict"], "stopped")
        self.assertEqual(self.probes, [False, True, True])
        self.signal.assert_called_once_with(self.pid, False)

    def test_dynamic_stop_refuses_when_live_ownership_no_longer_verifies(self):
        self.owns.side_effect = [{"owned": True}, {"owned": False}]
        code, report = self.run_cli("stop-owned", "--allow-leased-port", "--owner", "lane-2")
        self.assertEqual(code, ctl.EXIT_REFUSED)
        self.assertEqual(report["verdict"], "refused-foreign")
        self.assertEqual(self.probes, [False, True])
        self.signal.assert_not_called()

    def test_lease_change_after_graceful_signal_blocks_force(self):
        def change_owner(pid, force):
            self.assertTrue(self.locked)
            self.assertFalse(force)
            self.write_lease("new-owner")
            return 0, ""

        self.signal.side_effect = change_owner
        code, report = self.run_cli(
            "stop-owned", "--allow-leased-port", "--owner", "lane-2", "--grace", "0",
        )
        self.assertEqual(code, ctl.EXIT_REFUSED)
        self.assertEqual(report["reason"], "foreign_port_lease_owner")
        self.assertEqual(report["leaseOwner"], "new-owner")
        self.signal.assert_called_once_with(self.pid, False)

    def test_lookup_failure_keeps_managed_guard_and_refuses_dynamic_port(self):
        with mock.patch.object(port_lease, "lookup_port_owner", side_effect=OSError):
            code, report = self.run_cli("stop-owned", "--allow-leased-port", "--owner", "lane-2")
            self.assertEqual(code, ctl.EXIT_REFUSED)
            self.assertEqual(report["reason"], "active_port_lease_required")
            self.signal.assert_not_called()
            self.port = 18190
            code, report = self.run_cli("stop-owned", "--dry-run")
        self.assertEqual(code, ctl.EXIT_OK)
        self.assertEqual(report["verdict"], "dry-run-verified-owned")
        self.signal.assert_not_called()
