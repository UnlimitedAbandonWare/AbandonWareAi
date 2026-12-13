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
import orphan_port_releaser as releaser
import stale_lease_lock_cleaner as cleaner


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

    def test_orphan_listener_is_protected_before_scoring_for_cancellation(self):
        engine = mock.Mock()
        engine.calculate_zombie_score.return_value = {
            "should_cancel": True, "zombie_score": 1.0, "verdict": "candidate"}
        scanner = detector.ZombieProcessDetector(engine, **self.stores)
        with mock.patch.object(detector, "psutil") as api:
            api.process_iter.return_value = [self.fake_process(self.FREE_PID)]
            api.net_connections.return_value = [SimpleNamespace(pid=self.FREE_PID, status="LISTEN")]
            row, = scanner.scan_processes()
        self.assertEqual(row["guard"], "network-active")
        self.assertEqual(row["zombie_score"], 0)
        self.assertEqual(row["create_time"], 1.0)
        self.assertNotIn("cmdline", row)

    def test_late_network_identity_owner_and_timeout_guards(self):
        import psutil
        for case in ("network", "reused", "unknown", "foreign", "late", "denied"):
            with self.subTest(case=case), contextlib.redirect_stdout(io.StringIO()):
                proc = mock.Mock(pid=self.FREE_PID)
                proc.name.return_value = "python.exe"
                proc.cmdline.return_value = []
                proc.children.return_value = []
                proc.create_time.return_value = 2 if case == "reused" else 1
                proc.net_connections.return_value = [object()] if case == "network" else []
                if case == "late":
                    proc.net_connections.side_effect = [[], [object()]]
                    proc.wait.side_effect = psutil.TimeoutExpired(1)
                if case == "denied":
                    proc.net_connections.side_effect = psutil.AccessDenied(self.FREE_PID)
                stop = mock.Mock()
                stops = {} if case == "foreign" else {(self.FREE_PID, 1): stop}
                row = dict(pid=self.FREE_PID, name="python.exe", zombie_score=1, memory_mb=5,
                           create_time=None if case == "unknown" else 1)
                mgr = canceller.ZombieProcessCanceller(False, owned_stops=stops, **self.stores)
                with mock.patch.object(mgr.detector, "scan_processes", return_value=[row]), \
                        mock.patch.object(mgr.engine, "export_jsonl_receipt"), \
                        mock.patch.object(psutil, "Process", return_value=proc):
                    result = mgr.cancel_zombies()
                self.assertEqual(stop.call_count, int(case == "late"))
                self.assertEqual(result["results"], [])
                self.assertEqual(len(result["skippedProtected"]), 1)
                proc.kill.assert_not_called()

    def test_listener_or_lease_cannot_authorize_tree_kill(self):
        port = releaser.OrphanPortReleaser(False)
        rows = [dict(pid=self.FREE_PID, port=18190, process_name="java.exe", responsive=True),
                dict(pid=self.PORT_PID, port=self.PORT, process_name="python.exe", protectedByLease=True)]
        with mock.patch.object(port.detector, "scan_ports", return_value=rows), \
                mock.patch.object(releaser, "REPO_ROOT", self.root), \
                mock.patch.object(port.engine, "export_jsonl_receipt"), mock.patch("subprocess.run") as run, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(port.release_ports()["freed_ports_count"], 0)
        run.assert_not_called()

    def test_live_guard_requires_readable_stores(self):
        mgr = canceller.ZombieProcessCanceller(False, **self.stores)
        proc = mock.Mock(pid=12348)
        proc.name.return_value = "python.exe"
        proc.cmdline.return_value = proc.children.return_value = proc.net_connections.return_value = []
        proc.create_time.return_value = 1.0
        mgr.owned_stops[(proc.pid, 1.0)] = mock.Mock()
        for store, name in ((port_lease, "list_port_owners"), (scope_lease, "fast_lease_summary")):
            with mock.patch.object(store, name, side_effect=OSError):
                guard = mgr._guard(proc, dict(name="python.exe", create_time=1.0))
                self.assertEqual(guard.get("guard"), "ownership-unverified")

    def test_corrupt_lease_blocks_stop_but_diagnostics_retain_readable_owners(self):
        mgr = canceller.ZombieProcessCanceller(False, **self.stores)
        bad = self.port_store / "leases" / "apl-unreadable.json"
        for data in (b"{", b'{"state":"running"}', b"[]"):
            with self.subTest(data=data):
                bad.write_bytes(data)
                self.assertEqual(mgr._guard(mock.Mock(pid=12348), {}).get("guard"), "ownership-unverified")
                self.assertIn(self.PORT_PID, detector.load_process_lease_owners(**self.stores))

    def test_vacant_port_has_no_listener_row_but_stopped_lease_is_reconciled(self):
        manager = port_lease.AgentPortLease(self.root)
        old = port_lease.iso(port_lease.utc_now() - timedelta(days=1))
        for port in (18190, 18180):
            manager.save_lease(dict(leaseId=f"apl-done-{port}", owner="owner", session="fixture", port=port,
                                    state="stopped", generation=3, pid=None, endedAt=old, expiresAt=old))
        tool = releaser.OrphanPortReleaser(False)
        with mock.patch.object(tool.detector, "scan_ports", return_value=[]), \
                mock.patch.object(releaser, "REPO_ROOT", self.root), \
                mock.patch.object(tool.engine, "export_jsonl_receipt"), \
                mock.patch.object(port_lease.AgentPortLease, "port_bindable", return_value=True), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(tool.release_ports({18190})["freed_ports"], [18190])
        self.assertEqual(manager.load_lease("apl-done-18190")["state"], "released")
        self.assertEqual(manager.load_lease("apl-done-18180")["state"], "stopped")

    def test_only_stopped_vacant_lease_changes_and_old_store_survives(self):
        import os
        manager = port_lease.AgentPortLease(self.root)
        old = port_lease.iso(port_lease.utc_now() - timedelta(days=1))
        target = dict(leaseId="apl-done", owner="owner", session="fixture", port=self.PORT+3,
                      state="stopped", generation=3, pid=None, endedAt=old, expiresAt=old)
        manager.save_lease(target)
        manager.lease_path("apl-000").write_text('{"state":[]}', encoding="utf-8")
        peer = manager.store.parent / "peer.lock"
        peer.write_bytes(b"still-owned")
        os.utime(peer, (1, 1))
        with mock.patch.object(port_lease.AgentPortLease, "port_bindable", return_value=False):
            self.assertEqual(cleaner.release_stopped_leases(self.root, False, 30)[1], [])
        with mock.patch.object(port_lease.AgentPortLease, "port_bindable", return_value=True):
            _, released = cleaner.release_stopped_leases(self.root, False, 30)
        self.assertEqual([x["leaseId"] for x in released], ["apl-done"])
        self.assertEqual(manager.load_lease("apl-done")["state"], "released")
        self.assertEqual(peer.read_bytes(), b"still-owned")

    def test_unowned_batch_does_not_rescan_all_lease_stores_per_pid(self):
        mgr = canceller.ZombieProcessCanceller(False, **self.stores)
        rows = [dict(pid=i, create_time=1.0, name="python.exe", memory_mb=5, zombie_score=1)
                for i in range(10100, 10125)]
        with mock.patch.object(mgr.detector, "scan_processes", return_value=rows), \
                mock.patch.object(mgr.engine, "export_jsonl_receipt"), \
                mock.patch.object(mgr, "_fresh_lease_tag", return_value={}) as rescan, \
                mock.patch.object(canceller, "psutil") as api, contextlib.redirect_stdout(io.StringIO()):
            api.virtual_memory.return_value.available = 1024**3
            result = mgr.cancel_zombies()
        self.assertEqual(len(result["skippedProtected"]), 25)
        rescan.assert_not_called()
        api.Process.assert_not_called()

    def test_live_cancel_rechecks_lease_before_termination(self):
        tool = port_lease.AgentPortLease(self.root)
        tool.store = self.port_store
        now = port_lease.utc_now()
        tool.save_lease({
            "leaseId": "apl-late-guard", "owner": "late-owner", "port": self.PORT + 2,
            "pid": self.FREE_PID, "state": "running",
            "expiresAt": port_lease.iso(now + timedelta(minutes=5)),
        })
        stop = mock.Mock()
        manager = canceller.ZombieProcessCanceller(dry_run=False, owned_stops={(self.FREE_PID, 1): stop}, **self.stores)
        candidates = [
            {"pid": self.FREE_PID, "name": "python.exe", "memory_mb": 5, "zombie_score": 0.99, "create_time": 1},
        ]
        with mock.patch.object(manager.detector, "scan_processes", return_value=candidates), \
                mock.patch.object(manager.engine, "export_jsonl_receipt", return_value="mock"), \
                mock.patch.object(canceller, "psutil") as psutil, \
                contextlib.redirect_stdout(io.StringIO()):
            psutil.virtual_memory.return_value.available = 8 * 1024**3
            process = psutil.Process.return_value
            process.pid = self.FREE_PID
            process.name.return_value = "python.exe"
            process.cmdline.return_value = []
            result = manager.cancel_zombies()
        self.assertEqual(result["results"], [])
        self.assertEqual(result["skippedProtected"][0]["pid"], self.FREE_PID)
        self.assertEqual(result["skippedProtected"][0]["leaseOwner"], "late-owner")
        stop.assert_not_called()
        process.terminate.assert_not_called()
        process.kill.assert_not_called()

    def test_live_cancel_skips_protected_pids_and_still_terminates_unprotected_mock(self):
        manager = canceller.ZombieProcessCanceller(dry_run=False, **self.stores)
        candidates = [
            {"pid": self.PORT_PID, "name": "python.exe", "memory_mb": 5, "zombie_score": 0.99,
             "protectedByLease": True, "leaseOwner": "port-owner"},
            {"pid": self.FREE_PID, "name": "python.exe", "memory_mb": 5, "zombie_score": 0.99,
             "create_time": 1.0},
        ]
        with mock.patch.object(manager.detector, "scan_processes", return_value=candidates), \
                mock.patch.object(manager.engine, "export_jsonl_receipt", return_value="mock"), \
                mock.patch.object(canceller, "psutil") as psutil, \
                contextlib.redirect_stdout(io.StringIO()):
            psutil.virtual_memory.return_value.available = 8 * 1024**3
            process = psutil.Process.return_value
            process.pid = self.FREE_PID
            process.create_time.return_value = 1.0
            process.children.return_value = []
            process.net_connections.return_value = []
            manager.owned_stops[(self.FREE_PID, 1.0)] = process.terminate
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
