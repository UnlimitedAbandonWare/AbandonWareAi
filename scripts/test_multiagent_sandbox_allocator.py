#!/usr/bin/env python3
"""Unit tests for multiagent_sandbox_allocator (isolated temp stores)."""
from __future__ import annotations

import concurrent.futures
import json
import socket
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import multiagent_sandbox_allocator as msa  # noqa: E402

SCRIPT = SCRIPT_DIR / "multiagent_sandbox_allocator.py"
CENTRAL_SCRIPT = SCRIPT_DIR / "central_exec_coordinator.py"


class MultiAgentSandboxAllocatorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = self.root / "alloc"
        self.worktrees = self.root / "worktrees"
        self.central = self.root / "central"
        self.registry = self.root / "port_registry.json"
        self.registry.write_text(json.dumps({
            "schema": "awx.port-registry.v1",
            "services": [
                {"id": "meta-display-spring", "ports": {"server": 18180, "management": 18181},
                 "restartPolicy": "RESTART_ALLOWED"},
                {"id": "memhub", "ports": {"server": 18790},
                 "restartPolicy": "NEVER_KILL_FOREIGN"},
                {"id": "g2-preview-18790", "ports": {"server": 18790},
                 "restartPolicy": "CONFLICT"},
                {"id": "node-dist-main", "ports": {"server": 18290},
                 "restartPolicy": "UNKNOWN"},
            ],
        }), encoding="utf-8")

    def make_allocator(self, start=49152, end=49156, probe=False):
        return msa.MultiAgentSandboxAllocator(
            store=self.store,
            worktree_root=self.worktrees,
            central_store=self.central,
            registry_path=self.registry,
            ephemeral_start=start,
            ephemeral_end=end,
            probe_system=probe)

    def test_reserved_core_foreign_and_registry_ports_are_protected(self):
        allocator = self.make_allocator()
        reserved = allocator.reserved_ports()
        required = {18180, 18181, 18182, 18190, 18191, 18192, 19950,
                    18310, 18790, 11434, 11435, 80, 443, 3000}
        self.assertTrue(required.issubset(set(reserved)))
        self.assertIn(18290, reserved)  # loaded only from the fixture registry
        self.assertTrue(reserved[18790].get("registryConflict"))
        self.assertIn("meta-display-spring", reserved[18180]["serviceIds"])
        body, code = allocator.acquire("w1", ports=[18180], port_count=1)
        self.assertEqual(code, 7, body)
        self.assertEqual(body["reason"], "reserved-port")

    def test_two_workers_get_disjoint_ports_build_hosts_and_worktrees(self):
        allocator = self.make_allocator()
        one, one_code = allocator.acquire("w1", run_id="r1", port_count=2)
        two, two_code = allocator.acquire("w2", run_id="r2", port_count=2)
        self.assertEqual(one_code, 0, one)
        self.assertEqual(two_code, 0, two)
        a1, a2 = one["allocation"], two["allocation"]
        self.assertEqual(len(a1["ports"]), 2)
        self.assertEqual(len(a2["ports"]), 2)
        self.assertFalse(set(a1["ports"]) & set(a2["ports"]))
        self.assertNotEqual(a1["buildHostId"], a2["buildHostId"])
        self.assertNotEqual(a1["worktreeKey"], a2["worktreeKey"])
        self.assertTrue(Path(a1["worktree"]).is_dir())
        self.assertTrue(Path(a2["worktree"]).is_dir())
        self.assertEqual(a1["gradleBuildHostArg"], "-Pawx.buildHostId=" + a1["buildHostId"])
        self.assertTrue(allocator.audit()["ok"])

    def test_explicit_port_collision_with_active_worker_is_rejected(self):
        allocator = self.make_allocator()
        first, first_code = allocator.acquire("w1", ports=[49152], port_count=1)
        self.assertEqual(first_code, 0, first)
        second, second_code = allocator.acquire("w2", ports=[49152], port_count=1)
        self.assertEqual(second_code, 7, second)
        self.assertEqual(second["reason"], "port-allocated")
        self.assertEqual(second["conflicts"][0]["owner"], "w1")

    def test_duplicate_requested_port_is_rejected_before_mutation(self):
        allocator = self.make_allocator()
        body, code = allocator.acquire("w1", ports=[49152, 49152], port_count=2)
        self.assertEqual(code, 6, body)
        self.assertEqual(body["reason"], "duplicate-request-port")
        self.assertEqual(allocator.status(include_reserved=False)["counts"]["allocations"], 0)

    def test_auto_allocation_skips_active_ports_and_reports_exhaustion(self):
        allocator = self.make_allocator(start=49152, end=49153)
        one, one_code = allocator.acquire("w1", port_count=1)
        two, two_code = allocator.acquire("w2", port_count=1)
        self.assertEqual(one_code, 0, one)
        self.assertEqual(two_code, 0, two)
        self.assertNotEqual(one["allocation"]["ports"], two["allocation"]["ports"])
        third, third_code = allocator.acquire("w3", port_count=1)
        self.assertEqual(third_code, 7, third)
        self.assertEqual(third["reason"], "ephemeral-port-exhausted")

    def test_release_frees_port_and_reacquire_mints_new_build_host(self):
        allocator = self.make_allocator()
        first, first_code = allocator.acquire("w1", run_id="r1", ports=[49152], port_count=1)
        self.assertEqual(first_code, 0, first)
        first_alloc = first["allocation"]
        rel, rel_code = allocator.release("w1", run_id="r1", allocation_id=first_alloc["id"])
        self.assertEqual(rel_code, 0, rel)
        self.assertTrue(rel["wasHeld"])
        second, second_code = allocator.acquire("w1", run_id="r2", ports=[49152], port_count=1)
        self.assertEqual(second_code, 0, second)
        self.assertNotEqual(first_alloc["buildHostId"], second["allocation"]["buildHostId"])
        self.assertNotEqual(first_alloc["id"], second["allocation"]["id"])

    def test_case_variant_worker_ids_still_get_disjoint_windows_safe_worktrees(self):
        allocator = self.make_allocator()
        lower, lower_code = allocator.acquire("w-1", port_count=1)
        upper, upper_code = allocator.acquire("W-1", port_count=1)
        self.assertEqual(lower_code, 0, lower)
        self.assertEqual(upper_code, 0, upper)
        lower_wt = Path(lower["allocation"]["worktree"])
        upper_wt = Path(upper["allocation"]["worktree"])
        self.assertNotEqual(msa.path_key(lower_wt), msa.path_key(upper_wt))
        self.assertTrue(lower_wt.name.startswith("wt-"))
        self.assertTrue(upper_wt.name.startswith("wt-"))

    def test_same_worker_reacquire_is_idempotent_and_extension_adds_port(self):
        allocator = self.make_allocator()
        first, first_code = allocator.acquire("w1", run_id="r1", port_count=1)
        self.assertEqual(first_code, 0, first)
        again, again_code = allocator.acquire("w1", run_id="r1", port_count=1)
        self.assertEqual(again_code, 0, again)
        self.assertEqual(again["status"], "already-allocated")
        self.assertEqual(again["allocation"]["id"], first["allocation"]["id"])
        extended, extended_code = allocator.acquire("w1", run_id="r1", port_count=2)
        self.assertEqual(extended_code, 0, extended)
        self.assertEqual(extended["status"], "extended")
        self.assertEqual(len(extended["allocation"]["ports"]), 2)
        conflict, conflict_code = allocator.acquire("w1", run_id="r2", port_count=1)
        self.assertEqual(conflict_code, 7, conflict)
        self.assertEqual(conflict["reason"], "worker-active-conflict")

    def run_central(self, *argv):
        return subprocess.run(
            [sys.executable, "-B", str(CENTRAL_SCRIPT), *argv, "--store", str(self.central)],
            capture_output=True, text=True, timeout=30)

    def test_central_claim_overlap_is_rejected(self):
        claim = self.run_central("claim-edit", "--worker", "owner", "--path", "scripts/foo.py")
        self.assertEqual(claim.returncode, 0, claim.stdout + claim.stderr)
        allocator = self.make_allocator()
        body, code = allocator.acquire("w2", edit_paths=["scripts/foo.py"], port_count=1)
        self.assertEqual(code, 7, body)
        self.assertEqual(body["reason"], "central-edit-overlap")
        self.assertEqual(body["conflicts"][0]["owner"], "owner")

    def test_central_run_id_mismatch_is_rejected_and_expired_claim_is_ignored(self):
        self.central.mkdir(parents=True, exist_ok=True)
        future = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        expired = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        (self.central / "state.json").write_text(json.dumps({
            "schemaVersion": "awx.central-exec-coordinator.v1",
            "claims": [
                {"worker": "w1", "runId": "central-r1", "paths": ["scripts/a.py"],
                 "expiresAt": future},
                {"worker": "owner-no-expiry", "paths": ["scripts/c.py"]},
                {"worker": "old", "paths": ["scripts/b.py"], "expiresAt": expired},
            ],
            "verifyQueue": [],
            "portAuth": None,
        }), encoding="utf-8")
        allocator = self.make_allocator()
        mismatch, mismatch_code = allocator.acquire("w1", run_id="different", port_count=1)
        self.assertEqual(mismatch_code, 7, mismatch)
        self.assertEqual(mismatch["reason"], "central-worker-run-id-mismatch")
        no_expiry, no_expiry_code = allocator.acquire("w3", edit_paths=["scripts/c.py"], port_count=1)
        self.assertEqual(no_expiry_code, 7, no_expiry)
        self.assertEqual(no_expiry["reason"], "central-edit-overlap")
        ok, ok_code = allocator.acquire("w2", edit_paths=["scripts/b.py"], port_count=1)
        self.assertEqual(ok_code, 0, ok)

    def test_system_busy_explicit_port_is_rejected_when_probing(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
            allocator = self.make_allocator(start=port, end=port, probe=True)
            body, code = allocator.acquire("w1", ports=[port], port_count=1)
            self.assertEqual(code, 7, body)
            self.assertEqual(body["reason"], "port-system-busy")
        finally:
            sock.close()

    def test_registry_reserved_ephemeral_port_is_skipped_by_auto_allocation(self):
        doc = json.loads(self.registry.read_text(encoding="utf-8"))
        doc["services"].append({"id": "ephemeral-fixture", "ports": {"server": 49152},
                                "restartPolicy": "NEVER_KILL_FOREIGN"})
        self.registry.write_text(json.dumps(doc), encoding="utf-8")
        allocator = self.make_allocator(start=49152, end=49153)
        explicit, explicit_code = allocator.acquire("w1", ports=[49152], port_count=1)
        self.assertEqual(explicit_code, 7, explicit)
        self.assertEqual(explicit["reason"], "reserved-port")
        auto, auto_code = allocator.acquire("w1", port_count=1)
        self.assertEqual(auto_code, 0, auto)
        self.assertEqual(auto["allocation"]["ports"], [49153])

    def test_concurrent_workers_receive_collision_free_allocations(self):
        workers = ["cw%d" % i for i in range(5)]

        def acquire(worker):
            allocator = self.make_allocator(start=49152, end=49160)
            return allocator.acquire(worker, run_id="run-" + worker, port_count=1)

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(acquire, workers))
        self.assertTrue(all(code == 0 for _body, code in results), results)
        allocations = [body["allocation"] for body, _code in results]
        ports = [port for alloc in allocations for port in alloc["ports"]]
        hosts = [alloc["buildHostId"] for alloc in allocations]
        trees = [alloc["worktreeKey"] for alloc in allocations]
        self.assertEqual(len(ports), len(set(ports)))
        self.assertEqual(len(hosts), len(set(hosts)))
        self.assertEqual(len(trees), len(set(trees)))
        self.assertTrue(self.make_allocator().audit()["ok"])

    def test_invalid_worker_and_out_of_range_port_are_rejected(self):
        allocator = self.make_allocator()
        bad_worker, bad_worker_code = allocator.acquire("../w", port_count=1)
        self.assertEqual(bad_worker_code, 6)
        self.assertEqual(bad_worker["reason"], "worker-id-invalid")
        bad_port, bad_port_code = allocator.acquire("w1", ports=[1024], port_count=1)
        self.assertEqual(bad_port_code, 6)
        self.assertEqual(bad_port["reason"], "port-outside-ephemeral-range")

    def test_cli_acquire_status_audit_and_release(self):
        argv = [sys.executable, "-B", str(SCRIPT), "acquire",
                "--store", str(self.store), "--central-store", str(self.central),
                "--registry", str(self.registry), "--worker", "cli1",
                "--run-id", "run1", "--port-count", "1",
                "--worktree-root", str(self.worktrees),
                "--ephemeral-start", "49152", "--ephemeral-end", "49153",
                "--no-probe-system"]
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        acquired = json.loads(proc.stdout)
        self.assertEqual(acquired["status"], "acquired")
        status = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "status", "--store", str(self.store),
             "--central-store", str(self.central), "--registry", str(self.registry), "--compact"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(status.returncode, 0, status.stdout + status.stderr)
        self.assertEqual(json.loads(status.stdout)["counts"]["allocations"], 1)
        audit = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "audit", "--store", str(self.store),
             "--central-store", str(self.central), "--registry", str(self.registry)],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(audit.returncode, 0, audit.stdout + audit.stderr)
        rel = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "release", "--store", str(self.store),
             "--central-store", str(self.central), "--registry", str(self.registry),
             "--worker", "cli1", "--run-id", "run1"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(rel.returncode, 0, rel.stdout + rel.stderr)
        self.assertTrue(json.loads(rel.stdout)["wasHeld"])


if __name__ == "__main__":
    unittest.main()
