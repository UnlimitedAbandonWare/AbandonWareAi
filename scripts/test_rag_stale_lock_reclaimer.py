"""Fixture tests for rag_stale_lock_reclaimer.

Every mutation is confined to a temporary fabricated checkout.  PID evidence is
injected through the module seams; no real launcher, Java, Devin, or lease owner
process is touched.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import central_exec_coordinator as central  # noqa: E402
import lease_conflict_autoflow as lease_flow  # noqa: E402
import rag_stale_lock_reclaimer as recl  # noqa: E402


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=True, indent=1) + "\n", encoding="utf-8")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def probe_table(table):
    def probe(pid):
        row = dict(table.get(int(pid)) or {"state": "exited"})
        row.setdefault("pid", int(pid))
        return row
    return probe


def empty_listeners(_ports):
    return []


class TempRootTest(unittest.TestCase):
    def make_root(self):
        temp = tempfile.TemporaryDirectory(prefix="awx-stale-lock-test-")
        self.addCleanup(temp.cleanup)
        return Path(temp.name).resolve()


class CentralLayerTests(TempRootTest):
    def make_central_fixture(self, root: Path):
        now = datetime.now(timezone.utc)
        expired = (now - timedelta(hours=2)).isoformat()
        future = (now + timedelta(hours=2)).isoformat()
        host = central.machine_host_hash()
        claims = [
            {"id": "dead-claim", "worker": "dead-worker", "pid": 101, "pidStart": 111,
             "hostHash": host, "acquiredAt": expired, "expiresAt": future,
             "paths": ["scripts/dead.py"]},
            {"id": "live-claim", "worker": "live-worker", "pid": 202, "pidStart": 222,
             "hostHash": host, "acquiredAt": expired, "expiresAt": expired,
             "paths": ["scripts/live.py"]},
            {"id": "unknown-claim", "worker": "unknown-worker", "pid": 303, "pidStart": None,
             "hostHash": host, "acquiredAt": expired, "expiresAt": expired,
             "paths": ["scripts/unknown.py"]},
            {"id": "terminal-unbound-claim", "worker": "worker-terminal", "runId": "run-terminal",
             "pid": None, "pidStart": None, "hostHash": host,
             "acquiredAt": expired, "expiresAt": expired,
             "paths": ["scripts/terminal.py"]},
            {"id": "active-unbound-claim", "worker": "worker-active", "runId": "run-active",
             "pid": None, "pidStart": None, "hostHash": host,
             "acquiredAt": expired, "expiresAt": expired,
             "paths": ["scripts/active.py"]},
            {"id": "ttl-only-unbound-claim", "worker": "worker-ttl-only", "runId": "run-ttl-only",
             "pid": None, "pidStart": None, "hostHash": host,
             "acquiredAt": expired, "expiresAt": expired,
             "paths": ["scripts/ttl.py"]},
        ]
        state = {
            "schemaVersion": central.SCHEMA,
            "claims": claims,
            "verifyQueue": [],
            "portAuth": {"worker": "dead-coordinator", "pid": 101, "pidStart": 111,
                          "hostHash": host, "acquiredAt": expired, "expiresAt": future,
                          "role": "coordinator"},
        }
        write_json(root / "var" / "central-coord" / "state.json", state)
        (root / "var" / "central-coord" / "state.lock").write_bytes(b"\0")
        fleet = root / "data" / "agent-handoff" / "devin-fleet"
        write_json(fleet / "fixture.fleet-progress.json", {
            "schema": "devin-fleet-progress/v1",
            "jobs": {
                "terminal": {"worker": "worker-terminal", "run_id": "run-terminal", "state": "DONE"},
                "active": {"worker": "worker-active", "run_id": "run-active", "state": "running"},
            },
        })
        return fleet

    @staticmethod
    def fake_central_pid_state(pid):
        if int(pid) == 101:
            return "exited", None
        if int(pid) == 202:
            return "alive", 222
        if int(pid) == 303:
            return "unknown", None
        return "exited", None

    @staticmethod
    def central_rows(report):
        return {r.get("id"): r for r in report["entries"] if r.get("layer") == "central"}

    def test_scan_marks_only_proven_dead_or_terminal_unbound_reclaimable(self):
        root = self.make_root()
        fleet = self.make_central_fixture(root)
        with patch.object(recl.central, "pid_state", self.fake_central_pid_state):
            report = recl.scan_all(root, devin_roots=[fleet], probe=probe_table({}),
                                   boot_time=time.time(), listeners=empty_listeners)
        rows = self.central_rows(report)
        self.assertTrue(rows["dead-claim"]["reclaimable"])
        self.assertTrue(rows["terminal-unbound-claim"]["reclaimable"])
        self.assertTrue(rows["portAuth"]["reclaimable"])
        self.assertFalse(rows["live-claim"]["reclaimable"])
        self.assertEqual(rows["live-claim"]["status"], "live")
        self.assertFalse(rows["unknown-claim"]["reclaimable"])
        self.assertEqual(rows["unknown-claim"]["status"], "unproven")
        self.assertFalse(rows["active-unbound-claim"]["reclaimable"])
        self.assertEqual(rows["active-unbound-claim"]["status"], "unproven")
        self.assertFalse(rows["ttl-only-unbound-claim"]["reclaimable"])
        self.assertEqual(rows["ttl-only-unbound-claim"]["reason"], "unbound-terminal-evidence-missing")

    def test_dry_run_preserves_central_state_and_apply_reclaims_only_proven_rows(self):
        root = self.make_root()
        fleet = self.make_central_fixture(root)
        state_path = root / "var" / "central-coord" / "state.json"
        before = state_path.read_bytes()
        with patch.object(recl.central, "pid_state", self.fake_central_pid_state):
            dry = recl.reclaim_all(root, apply=False, devin_roots=[fleet], probe=probe_table({}),
                                   boot_time=time.time(), listeners=empty_listeners)
            self.assertEqual(dry["mode"], "dry-run")
            self.assertEqual(state_path.read_bytes(), before)
            post = recl.reclaim_all(root, apply=True, devin_roots=[fleet], probe=probe_table({}),
                                    boot_time=time.time(), listeners=empty_listeners)
        state = read_json(state_path)
        workers = {c.get("worker") for c in state.get("claims") or []}
        self.assertNotIn("dead-worker", workers)
        self.assertNotIn("worker-terminal", workers)
        self.assertIn("live-worker", workers)
        self.assertIn("unknown-worker", workers)
        self.assertIn("worker-active", workers)
        self.assertIn("worker-ttl-only", workers)
        self.assertIsNone(state.get("portAuth"))
        central_actions = [a for a in post["actions"] if a.get("layer") == "central"]
        self.assertEqual(sum(1 for a in central_actions if a.get("action") == "reclaimed"), 3)
        self.assertFalse(any(a.get("action") == "error" for a in central_actions))


class SourceLeaseLayerTests(TempRootTest):
    def write_lease(self, root: Path, topic: str, lease_id: str, expires: datetime) -> Path:
        lock = root / "__patch_drop__" / "source-edit-locks" / (topic + ".lock")
        lock.mkdir(parents=True)
        started = expires - timedelta(hours=1)
        write_json(lock / "lease.json", {
            "schemaVersion": lease_flow.LEASE_SCHEMA,
            "leaseId": lease_id,
            "ownerId": "fixture-owner",
            "taskIdHash": "0" * 64,
            "ownerHash": "1" * 64,
            "root": str(root),
            "role": "edit",
            "startedAtUtc": started.isoformat(),
            "expiresAtUtc": expires.isoformat(),
            "targetPaths": ["scripts/%s.py" % topic],
        })
        return lock

    def test_expired_unbound_lease_is_quarantined_and_active_lease_is_preserved(self):
        root = self.make_root()
        now = datetime.now(timezone.utc)
        expired_lock = self.write_lease(root, "expired-topic", "a" * 32, now - timedelta(hours=25))
        active_lock = self.write_lease(root, "active-topic", "b" * 32, now + timedelta(hours=2))
        report = recl.scan_all(root, devin_roots=[], probe=probe_table({}),
                               boot_time=time.time(), listeners=empty_listeners)
        rows = {r.get("id"): r for r in report["entries"] if r.get("layer") == "source-edit-leases"}
        self.assertTrue(rows["expired-topic.lock"]["reclaimable"], rows)
        self.assertEqual(rows["active-topic.lock"]["status"], "live")
        post = recl.reclaim_all(root, apply=True, devin_roots=[], probe=probe_table({}),
                                boot_time=time.time(), listeners=empty_listeners)
        lease_actions = [a for a in post["actions"] if a.get("layer") == "source-edit-leases"]
        self.assertIn(("expired-topic.lock", "reclaimed"),
                      [(a.get("id"), a.get("action")) for a in lease_actions])
        self.assertFalse(expired_lock.exists())
        self.assertTrue(active_lock.is_dir())
        quarantine = root / "__patch_drop__" / "source-edit-quarantine"
        self.assertTrue(list(quarantine.rglob("receipt.json")))


class LauncherLayerTests(TempRootTest):
    def test_dead_mutex_owner_is_quarantined_and_live_lifecycle_is_preserved(self):
        root = self.make_root()
        now = datetime.now(timezone.utc)
        started = (now - timedelta(hours=1)).isoformat()
        write_json(root / "var" / "rag-launcher" / "mutex-owner.json", {
            "launcherPid": 101, "parentPid": 1, "startedAtUtc": started,
            "runDirectory": str(root / "var" / "rag-launcher" / "run-dead"),
        })
        write_json(root / "var" / "rag-launcher" / "lifecycle-state.json", {
            "launcherPid": 202, "startedAtUtc": started, "state": "running",
        })
        create_time = (now - timedelta(hours=1)).timestamp()
        probe = probe_table({
            101: {"state": "exited"},
            202: {"state": "alive", "create_time": create_time,
                  "cmdline": "powershell.exe -File C:\\repo\\scripts\\start_rag_stack.ps1"},
        })
        report = recl.scan_all(root, devin_roots=[], probe=probe,
                               boot_time=time.time(), listeners=empty_listeners)
        rows = {r.get("id"): r for r in report["entries"] if r.get("layer") == "launcher"}
        self.assertTrue(rows["mutex-owner.json"]["reclaimable"])
        self.assertEqual(rows["lifecycle-state.json"]["status"], "live")
        post = recl.reclaim_all(root, apply=True, devin_roots=[], probe=probe,
                                boot_time=time.time(), listeners=empty_listeners)
        self.assertFalse((root / "var" / "rag-launcher" / "mutex-owner.json").exists())
        self.assertTrue((root / "var" / "rag-launcher" / "lifecycle-state.json").is_file())
        self.assertTrue(list((root / "var" / "rag-stale-lock-reclaimer" / "quarantine").rglob("*mutex-owner.json*.bak")))
        launcher_actions = [a for a in post["actions"] if a.get("layer") == "launcher"]
        self.assertEqual([a.get("action") for a in launcher_actions], ["reclaimed"])


class RuntimeLayerTests(TempRootTest):
    def make_runtime_root(self, phase="complete"):
        root = self.make_root()
        runtime = root / "run" / "g2-runtime"
        runtime.mkdir(parents=True)
        (runtime / "operation.lock").write_bytes(b"0")
        boot_time = time.time()
        prior = datetime.fromtimestamp(boot_time - 86400, timezone.utc).isoformat()
        write_json(runtime / "pending-main-launch.json", {
            "boot": prior, "run": "main-20200101-000000-a1b2c3",
            "started": prior, "launchHash": "0" * 64, "argHash": "1" * 64,
        })
        write_json(runtime / "transaction.json", {
            "phase": phase, "time": prior, "pid": 101,
            "release": str(runtime / "releases" / "boot-old"),
        })
        old = boot_time - 86400
        os.utime(runtime / "pending-main-launch.json", (old, old))
        os.utime(runtime / "transaction.json", (old, old))
        return root, boot_time, prior

    def test_prior_boot_pending_and_dead_terminal_transaction_are_quarantined(self):
        root, boot_time, _prior = self.make_runtime_root("complete")
        probe = probe_table({101: {"state": "exited"}})
        report = recl.scan_all(root, devin_roots=[], probe=probe,
                               boot_time=boot_time, listeners=empty_listeners)
        rows = {r.get("id"): r for r in report["entries"] if r.get("layer") == "runtime"}
        self.assertTrue(rows["pending-main-launch.json"]["reclaimable"], rows)
        self.assertTrue(rows["transaction.json"]["reclaimable"], rows)
        post = recl.reclaim_all(root, apply=True, devin_roots=[], probe=probe,
                                boot_time=boot_time, listeners=empty_listeners)
        runtime = root / "run" / "g2-runtime"
        self.assertFalse((runtime / "pending-main-launch.json").exists())
        self.assertFalse((runtime / "transaction.json").exists())
        self.assertTrue((runtime / "operation.lock").is_file())
        actions = [a for a in post["actions"] if a.get("layer") == "runtime"]
        self.assertEqual(sorted(a.get("action") for a in actions), ["reclaimed", "reclaimed"])

    def test_nonterminal_transaction_recovery_state_is_never_reclaimed(self):
        root, boot_time, _prior = self.make_runtime_root("shutdown-pending")
        probe = probe_table({101: {"state": "exited"}})
        report = recl.scan_all(root, devin_roots=[], probe=probe,
                               boot_time=boot_time, listeners=empty_listeners)
        row = next(r for r in report["entries"] if r.get("id") == "transaction.json")
        self.assertEqual(row["status"], "live")
        self.assertEqual(row["reason"], "nonterminal-transaction-recovery-state")
        post = recl.reclaim_all(root, apply=True, devin_roots=[], probe=probe,
                                boot_time=boot_time, listeners=empty_listeners)
        self.assertTrue((root / "run" / "g2-runtime" / "transaction.json").is_file())
        self.assertFalse([a for a in post["actions"] if a.get("id") == "transaction.json"])


class CliTests(TempRootTest):
    def test_scan_cli_outputs_json_and_exits_zero(self):
        root = self.make_root()
        script = Path(__file__).resolve().parent / "rag_stale_lock_reclaimer.py"
        proc = subprocess.run(
            [sys.executable, "-B", str(script), "scan", "--root", str(root), "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        body = json.loads(proc.stdout)
        self.assertEqual(body["schemaVersion"], recl.SCHEMA)
        self.assertEqual(body["action"], "scan")
        self.assertEqual(body["mode"], "read-only")


if __name__ == "__main__":
    unittest.main()
