import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import agent_port_lease as port_lease
import agent_proc_inspect as proc_inspect
import agent_scope_lease as scope_lease
import zombie_process_canceller as canceller
import zombie_process_detector as detector


class ZombieOwnerGuardTests(unittest.TestCase):
    PORT_PID = 12345
    SCOPE_PID = 12346
    FREE_PID = 12347
    PORT = 25493

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        tool = port_lease.AgentPortLease(self.root)
        self.port_store = tool.store
        now = port_lease.utc_now()
        tool.save_lease({
            "leaseId": "apl-zombie-test", "owner": "port-owner", "port": self.PORT,
            "pid": self.PORT_PID, "state": "running",
            "expiresAt": port_lease.iso(now + timedelta(minutes=5)),
        })
        tool.save_lease({
            "leaseId": "apl-expired", "owner": "expired-owner", "port": self.PORT + 1,
            "pid": self.FREE_PID, "state": "running",
            "expiresAt": port_lease.iso(now - timedelta(minutes=5)),
        })
        self.scope_store = self.root / "__patch_drop__" / "source-edit-locks"
        lock = self.scope_store / "synthetic.lock"
        lock.mkdir(parents=True)
        start = port_lease.iso(now - timedelta(minutes=1))
        (lock / "lease.json").write_text(json.dumps({
            "schemaVersion": "awx.source_edit_session.lease.v1", "leaseId": "a" * 32,
            "topic": "synthetic", "role": "desktop", "ownerProcessId": self.SCOPE_PID,
            "ownerHostHash": scope_lease._machine_owner_hash(), "ownerProcessStartedAtUtc": start,
            "expiresAtUtc": port_lease.iso(now + timedelta(minutes=5)),
        }), encoding="utf-8")
        self.enterContext(mock.patch.object(
            scope_lease, "_process_start_ticks", return_value=scope_lease._iso_to_ticks(start),
        ))
        self.stores = {"port_lease_dir": self.port_store, "scope_lease_dir": self.scope_store}

    def fake_process(self, pid):
        return SimpleNamespace(info={
            "pid": pid, "name": "python.exe", "ppid": 1, "create_time": 1.0,
            "memory_info": SimpleNamespace(rss=100 * 1024**2), "cmdline": [],
        })

    def test_detector_tags_port_and_scope_owners_but_ignores_expired_port(self):
        engine = mock.Mock()
        engine.calculate_zombie_score.return_value = {
            "should_cancel": True, "zombie_score": 0.9, "verdict": "candidate",
        }
        scanner = detector.ZombieProcessDetector(engine, **self.stores)
        with mock.patch.object(detector, "psutil") as psutil:
            psutil.pids.return_value = [1, self.PORT_PID, self.SCOPE_PID, self.FREE_PID]
            psutil.process_iter.return_value = [
                self.fake_process(pid) for pid in (self.PORT_PID, self.SCOPE_PID, self.FREE_PID)
            ]
            rows = {row["pid"]: row for row in scanner.scan_processes()}
        for pid, owner in ((self.PORT_PID, "port-owner"), (self.SCOPE_PID, "desktop")):
            self.assertIs(rows[pid]["protectedByLease"], True)
            self.assertEqual(rows[pid]["leaseOwner"], owner)
        self.assertNotIn("protectedByLease", rows[self.FREE_PID])
        self.assertFalse((self.root / "var" / "agent-leases").exists())

    def test_inspector_tags_port_owner_and_scope_owner_in_json(self):
        collect = SimpleNamespace(collect=lambda **kwargs: {})
        ports = SimpleNamespace(
            who_owns=lambda snap, port: {"owners": [{"pid": self.PORT_PID, "name": "test"}]},
            ports=lambda snap, **kwargs: [{"lport": self.PORT, "pid": self.PORT_PID}],
        )
        tree = SimpleNamespace(subtree=lambda snap, pid: {
            "roots": [{"pid": pid, "children": []}], "orphans": [],
        })
        lanes = {"collect": collect, "ports": ports, "tree": tree}
        with mock.patch.object(proc_inspect, "_load_pex_lane", side_effect=lanes.__getitem__):
            for command, args, key, owner in (
                (proc_inspect.cmd_who_owns, [self.PORT], "owners", "port-owner"),
                (proc_inspect.cmd_ports, [], "ports", "port-owner"),
                (proc_inspect.cmd_tree, [self.SCOPE_PID], "roots", "desktop"),
            ):
                with self.subTest(command=command.__name__):
                    with contextlib.redirect_stdout(io.StringIO()) as output:
                        self.assertEqual(command(*args, **self.stores), 0)
                    row = json.loads(output.getvalue())[key][0]
                    self.assertIs(row["protectedByLease"], True)
                    self.assertEqual(row["leaseOwner"], owner)

    def test_each_store_can_fail_without_losing_the_other_owners(self):
        with mock.patch.object(port_lease, "list_port_owners", side_effect=OSError):
            self.assertEqual(detector.load_process_lease_owners(**self.stores),
                             {self.SCOPE_PID: "desktop"})
        with mock.patch.object(scope_lease, "fast_lease_summary", side_effect=OSError):
            self.assertEqual(detector.load_process_lease_owners(**self.stores),
                             {self.PORT_PID: "port-owner"})

    def test_scan_ports_tags_active_lease_port_even_when_pid_differs(self):
        scanner = detector.ZombieProcessDetector(mock.Mock(), **self.stores)
        netstat_row = f"TCP 127.0.0.1:{self.PORT} 0.0.0.0:0 LISTENING {self.FREE_PID}"
        netstat_result = SimpleNamespace(stdout=netstat_row)
        with mock.patch("subprocess.run", return_value=netstat_result), \
                mock.patch.object(detector, "MONITORED_PORTS", {self.PORT}), \
                mock.patch.object(detector, "is_port_responsive", return_value=False), \
                mock.patch.object(detector, "psutil") as psutil:
            psutil.Process.return_value.name.return_value = "python.exe"
            rows = scanner.scan_ports()
        self.assertEqual(len(rows), 1)
        self.assertIs(rows[0]["protectedByLease"], True)
        self.assertEqual(rows[0]["leaseOwner"], "port-owner")

    def test_live_cancel_rechecks_lease_before_termination(self):
        tool = port_lease.AgentPortLease(self.root)
        tool.store = self.port_store
        now = port_lease.utc_now()
        tool.save_lease({
            "leaseId": "apl-late-guard", "owner": "late-owner", "port": self.PORT + 2,
            "pid": self.FREE_PID, "state": "running",
            "expiresAt": port_lease.iso(now + timedelta(minutes=5)),
        })
        manager = canceller.ZombieProcessCanceller(dry_run=False, **self.stores)
        candidates = [
            {"pid": self.FREE_PID, "name": "python.exe", "memory_mb": 5, "zombie_score": 0.99},
        ]
        with mock.patch.object(manager.detector, "scan_processes", return_value=candidates), \
                mock.patch.object(manager.engine, "export_jsonl_receipt", return_value="mock"), \
                mock.patch.object(canceller, "psutil") as psutil, \
                contextlib.redirect_stdout(io.StringIO()):
            psutil.virtual_memory.return_value.available = 8 * 1024**3
            process = psutil.Process.return_value
            process.name.return_value = "python.exe"
            process.cmdline.return_value = []
            result = manager.cancel_zombies()
        self.assertEqual(result["results"], [])
        self.assertEqual(result["skippedProtected"][0]["pid"], self.FREE_PID)
        self.assertEqual(result["skippedProtected"][0]["leaseOwner"], "late-owner")
        process.terminate.assert_not_called()
        process.kill.assert_not_called()

    def test_live_cancel_skips_protected_pids_and_still_terminates_unprotected_mock(self):
        manager = canceller.ZombieProcessCanceller(dry_run=False, **self.stores)
        candidates = [
            {"pid": self.PORT_PID, "name": "python.exe", "memory_mb": 5, "zombie_score": 0.99,
             "protectedByLease": True, "leaseOwner": "port-owner"},
            {"pid": self.FREE_PID, "name": "python.exe", "memory_mb": 5, "zombie_score": 0.99},
        ]
        with mock.patch.object(manager.detector, "scan_processes", return_value=candidates), \
                mock.patch.object(manager.engine, "export_jsonl_receipt", return_value="mock"), \
                mock.patch.object(canceller, "psutil") as psutil, \
                contextlib.redirect_stdout(io.StringIO()):
            psutil.virtual_memory.return_value.available = 8 * 1024**3
            process = psutil.Process.return_value
            process.name.return_value = "python.exe"
            process.cmdline.return_value = []
            result = manager.cancel_zombies()
        self.assertEqual(result["skippedProtected"], [candidates[0]])
        self.assertEqual(result["results"][0]["status"], "GRACEFUL_EXIT")
        psutil.Process.assert_called_once_with(self.FREE_PID)
        process.terminate.assert_called_once()
        process.kill.assert_not_called()


if __name__ == "__main__":
    unittest.main()
