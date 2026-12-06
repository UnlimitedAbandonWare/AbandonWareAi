"""Deterministic restart scans backed by disposable runtime state."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import rag_restart_scanner as scanner
from rag_restart_scanner import scan_restartability


class RagRestartScannerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.var = self.root / "var"
        self.probes = {"pid_alive": lambda pid: pid == 123,
                       "process": lambda pid: {"pidAlive": True, "cmdLineMatched": True},
                       "port": Mock(return_value={"portBound": True, "pid": 123}),
                       "http": Mock(return_value=200), "build": lambda *_: [],
                       "in_flight": lambda port: 0}

    def put(self, path, value):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(value), encoding="utf-8-sig")
        return file

    def scan(self, **kwargs):
        return scan_restartability(repo_root=self.root, state_root=self.var,
                                   changed_paths=[], probes=self.probes, **kwargs)

    def claim(self, paths, *, pid=None, expired=False):
        expires = datetime.now(timezone.utc) + timedelta(minutes=-10 if expired else 10)
        return {"id": "ce-worker", "worker": "worker", "paths": paths,
                "pid": pid, "expiresAt": expires.isoformat()}

    def test_reports_all_dimensions_and_verifies_runtime_from_observations(self):
        self.put("run/g2-runtime/main.json", {"pid": 123, "port": 18180,
                 "release_id": "release-1", "buildId": "build-1"})
        report = self.scan()
        self.assertEqual(report["schema"], "awx.rag_restart_scan.v1")
        for dimension in ("serverProcess", "buildAndSource", "otherAgents", "activeBuilds",
                          "inFlightRequests", "restartReservations", "expiredLocks",
                          "recoveryReadiness"):
            self.assertIsInstance(report[dimension], dict, dimension)
        self.assertTrue(report["serverProcess"]["verifiedRagProcess"])
        self.assertEqual(report["buildAndSource"]["runningBuildId"], "build-1")
        self.assertEqual(report["buildAndSource"]["runningReleaseId"], "release-1")

    def test_skip_http_and_read_only_missing_and_existing_lock_files(self):
        self.scan(skip_http=True)
        self.assertEqual(list(self.root.iterdir()), [])
        self.probes["port"].assert_not_called()
        self.probes["http"].assert_not_called()
        locks = [self.root / "run/g2-runtime/operation.lock", self.var / "central-coord/state.lock"]
        for lock in locks:
            lock.parent.mkdir(parents=True)
            lock.write_bytes(b"0")
        before = [(path.read_bytes(), path.stat().st_mtime_ns) for path in locks]
        self.scan(skip_http=True)
        self.assertEqual([(path.read_bytes(), path.stat().st_mtime_ns) for path in locks], before)

    def test_unrelated_claims_do_not_block_even_without_pid(self):
        claim = self.claim(["docs/notes.md", "scripts/test_reports.py", "UAW.txt"])
        self.put("var/central-coord/state.json", {"claims": [claim]})
        result = self.scan(skip_http=True)
        self.assertTrue(result["canRestartNow"])
        self.assertEqual(result["recommendedState"], "RESTART_READY")
        self.assertFalse(result["otherAgents"]["nonBlockingAgents"][0]["blocksRestart"])

    def test_foreign_listener_blocks_even_when_recorded_java_is_alive(self):
        self.put("run/g2-runtime/main.json", {"pid": 123, "port": 18180})
        self.probes["port"].return_value = {"portBound": True, "listenerPids": [456]}
        result = self.scan()
        self.assertFalse(result["serverProcess"]["listenerOwnerMatched"])
        self.assertFalse(result["serverProcess"]["verifiedRagProcess"])
        self.assertEqual(result["recommendedState"], "TRANSIENT_CONFLICT")

    def test_active_byte_lock_blocks_and_idle_file_does_not(self):
        path = self.root / "run/g2-runtime/operation.lock"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"0")
        before = path.stat().st_mtime_ns
        with path.open("rb+") as handle:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX)
            result = self.scan(skip_http=True)
            self.assertTrue(result["activeBuilds"]["operationLockHeld"])
            self.assertEqual(result["recommendedState"], "RELATED_WORK_IN_PROGRESS")
        self.assertTrue(self.scan(skip_http=True)["canRestartNow"])
        self.assertEqual(path.read_bytes(), b"0")
        self.assertEqual(path.stat().st_mtime_ns, before)

    def test_lifecycle_byte_lock_is_live_and_idle_mutex_is_not_ambiguous(self):
        path = self.var / "rag-launcher/lifecycle.lock"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"0")
        with path.open("rb+") as handle:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX)
            result = self.scan(skip_http=True)
            lifecycle = [lock for lock in result["expiredLocks"]["liveLocks"]
                         if lock["kind"] == "lifecycle"]
            self.assertEqual(lifecycle[0]["reason"], "byte_lock_held")
            self.assertTrue(result["restartInProgress"])
            self.assertNotIn("lock_ownership_unproven", result["blockingReasons"])
        result = self.scan(skip_http=True)
        self.assertFalse([lock for lock in result["expiredLocks"]["ambiguousLocks"]
                          if lock["kind"] == "lifecycle"])
        self.assertNotIn("lock_ownership_unproven", result["blockingReasons"])

    def test_process_probe_resolves_relative_argfile_against_process_cwd(self):
        run = self.root / "run/g2-runtime/runs/dev-20261204-000000-fixture"
        cwd = run / "work"
        cwd.mkdir(parents=True)
        argfile = run / "java.args"
        argfile.write_text('"-jar"\n"app.jar"\n', encoding="utf-8")
        proc = Mock()
        proc.name.return_value = "java.exe"
        proc.cmdline.return_value = ["java.exe", "@../java.args"]
        proc.cwd.return_value = str(cwd)
        fake_psutil = SimpleNamespace(Process=lambda pid: proc, Error=Exception)
        record = {"argfile": str(argfile)}
        with patch.object(scanner, "psutil", fake_psutil), \
                patch.object(scanner, "pid_alive", return_value=True):
            result = scanner.process_probe(123, record, self.root, "dev", 18190)
        self.assertTrue(result["pidAlive"])
        self.assertTrue(result["cmdLineMatched"])

    def test_verify_queue_and_in_flight_probe_block(self):
        self.put("var/central-coord/state.json", {"verifyQueue": [{"state": "pending"}]})
        self.probes["in_flight"] = lambda port: 2
        result = self.scan()
        self.assertEqual(result["recommendedState"], "TRANSIENT_CONFLICT")
        self.assertEqual(result["inFlightRequests"]["verifyPending"], 1)
        self.assertEqual(result["inFlightRequests"]["activeCount"], 2)

    def test_verify_queue_exited_submitter_pid_is_ignored(self):
        self.put("var/central-coord/state.json", {
            "verifyQueue": [
                {"id": "vq-dead", "state": "pending", "pid": 999999},
                {"id": "vq-live", "state": "pending", "pid": 123},
            ]
        })
        result = self.scan()
        self.assertEqual(result["inFlightRequests"]["verifyPending"], 1)
        self.assertEqual(result["inFlightRequests"]["verifyPendingIgnoredDeadPid"], 1)
        self.put("var/central-coord/state.json", {
            "verifyQueue": [{"id": "vq-dead", "state": "pending", "pid": 999999}]
        })
        clean = self.scan()
        self.assertEqual(clean["inFlightRequests"]["verifyPending"], 0)
        self.assertFalse(clean["inFlightRequests"]["blocking"])
        self.assertEqual(clean["recommendedState"], "RESTART_READY")

    def test_live_build_makes_java_test_edits_related(self):
        self.put("var/central-coord/state.json", {"claims": [self.claim(["src/test/java/FooTest.java"])]})
        self.assertTrue(self.scan(skip_http=True)["canRestartNow"])
        self.probes["build"] = lambda *_: [{"pid": 123, "kind": "build_process"}]
        result = self.scan(skip_http=True)
        self.assertEqual(len(result["otherAgents"]["blockingAgents"]), 1)
        self.assertEqual(result["recommendedState"], "RELATED_WORK_IN_PROGRESS")

    def test_server_affecting_and_unknown_scopes_block_restart(self):
        for paths in (["main/java/Fixture.java"], ["data/train_rag.jsonl"],
                      ["scripts/post_boot_recover.py"], ["scripts/git_ship.py"], []):
            with self.subTest(paths=paths):
                self.put("var/central-coord/state.json", {"claims": [self.claim(paths)]})
                result = self.scan(skip_http=True)
                self.assertFalse(result["canRestartNow"])
                self.assertEqual(result["recommendedState"], "RELATED_WORK_IN_PROGRESS")
                self.assertTrue(result["otherAgents"]["blockingAgents"][0]["blocksRestart"])

    def test_stale_locks_are_reported_without_reclaiming(self):
        claims = [self.claim(["main/java/Fixture.java"], expired=True),
                  self.claim(["main/resources/app.txt"], pid=999999)]
        state = self.put("var/central-coord/state.json", {"claims": claims})
        lifecycle = self.put("var/rag-launcher/lifecycle.lock", {"pid": 999999})
        result = self.scan(skip_http=True)
        self.assertEqual(result["recommendedState"], "EXPIRED_LOCK_RECLAIMABLE")
        self.assertEqual([lock["reason"] for lock in result["reclaimableLocks"]],
                         ["ttl_expired", "dead_pid", "dead_pid"])
        self.assertEqual(len(json.loads(state.read_text(encoding="utf-8-sig"))["claims"]), 2)
        self.assertTrue(lifecycle.is_file())

    def test_manual_stop_from_launcher_or_boot_guard(self):
        marker = self.put("var/rag-launcher/manual-stop.json", {"active": True})
        self.assertEqual(self.scan()["recommendedState"], "MANUAL_STOP_ACTIVE")
        marker.unlink()
        self.put("var/post-boot-restart-guard/state.json", {"services": {
            "rag-backend-18180": {"status": "HOLD_MANUAL_STOP"}}})
        self.assertEqual(self.scan()["recommendedState"], "MANUAL_STOP_ACTIVE")

    def test_active_restart_and_reflections(self):
        self.put("var/rag-launcher/active-restart.json", {"pid": 123, "state": "RUNNING"})
        self.put("var/rag-launcher/reflection-queue.json", {"queue": [{"state": "PENDING"}]})
        result = self.scan()
        self.assertEqual(result["recommendedState"], "RESTART_IN_PROGRESS")
        self.assertTrue(result["restartInProgress"])
        self.assertEqual(result["restartReservations"]["queuedReflections"], 1)

    def test_coop_writer_with_reused_pid_born_after_heartbeat_is_reclaimable(self):
        import subprocess, sys
        node_like = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            earlier = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
            self.put("data/agent-handoff/coop-verify/state.json", {
                "writers": {
                    "stale-writer": {
                        "editBatchId": "stale-writer",
                        "agent": "sol4",
                        "state": "CHECKPOINT",
                        "ownerPid": node_like.pid,
                        "heartbeatAtUtc": earlier,
                        "changedPaths": ["main/java/Fixture.java"],
                    }
                }
            })
            # Real OS probe (drop pid_alive override so real pid_identity runs)
            real_probes = {
                "process": lambda pid: {"pidAlive": False, "cmdLineMatched": None},
                "port": Mock(return_value={"portBound": False}),
                "http": Mock(return_value=None),
                "build": lambda *_: [],
                "in_flight": lambda port: 0,
            }
            result = scan_restartability(repo_root=self.root, state_root=self.var,
                                         changed_paths=[], probes=real_probes, skip_http=True)
            self.assertEqual(result["otherAgents"]["blockingAgents"], [])
            reclaimed = [row for row in result["reclaimableLocks"] if row["kind"] == "coop_writer"]
            self.assertEqual(len(reclaimed), 1)
            self.assertEqual(reclaimed[0]["reason"], "owner_pid_reused")
            self.assertEqual(result["recommendedState"], "EXPIRED_LOCK_RECLAIMABLE")
        finally:
            if node_like.poll() is None:
                node_like.kill()
                node_like.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
