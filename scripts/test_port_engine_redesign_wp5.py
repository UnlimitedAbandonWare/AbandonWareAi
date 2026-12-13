#!/usr/bin/env python3
"""WP5 verification tests satisfying SOL-05 preconditions across port-engine components."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
sys.path.insert(0, str(SCRIPTS_DIR))

import agent_port_lease as apl  # noqa: E402
import multiagent_sandbox_allocator as msa  # noqa: E402
import runtime_launcher_classify as rlc  # noqa: E402


def _load_pex_ports():
    mod_path = REPO_ROOT / "proc-toolkit" / "pex" / "ports" / "ports.py"
    spec = importlib.util.spec_from_file_location("pex_ports_wp5", mod_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


pex_ports = _load_pex_ports()


def _free_high_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _spawn_listening_python():
    port_file = tempfile.NamedTemporaryFile(delete=False, suffix=".port")
    port_file.close()
    code = (
        "import os, socket, time, pathlib, sys;"
        "s = socket.socket(socket.AF_INET, socket.SOCK_STREAM);"
        "s.bind(('127.0.0.1', 0)); s.listen(4);"
        "pathlib.Path(sys.argv[1]).write_text(f'{s.getsockname()[1]} {os.getpid()}', encoding='utf-8');"
        "time.sleep(20)"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", code, port_file.name],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 5.0
    bound_port = None
    child_pid = None
    while time.monotonic() < deadline:
        parts = Path(port_file.name).read_text(encoding="utf-8").strip().split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            bound_port, child_pid = int(parts[0]), int(parts[1])
            break
        time.sleep(0.05)
    Path(port_file.name).unlink(missing_ok=True)
    if bound_port is None or child_pid is None:
        proc.kill()
        raise RuntimeError("failed to start listening child")
    return proc, bound_port, child_pid


class TestPortEngineRedesignWP5(unittest.TestCase):
    def test_protected_ports_cover_preview_dev_candidate_system_without_test_overlap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lease_tool = apl.AgentPortLease(root)
            lease_tool.port_bindable = lambda p: True
            lease_tool.listen_owners = lambda p: []

            # Auto-allocation over preview range skips 25080..25083 cleanly
            res = lease_tool.acquire("agy", "s1", port_range=(25080, 25085))
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["port"], 25084)
            lease_tool.release("agy", "s1", res["lease"]["leaseId"])

            # Explicit preview/dev/candidate/caddy ports are refused
            for protected_port in (80, 443, 18180, 18190, 19950, 25080, 25081, 25082, 25083):
                denied = lease_tool.acquire("agy", "s2", port=protected_port)
                self.assertFalse(denied["ok"])
                self.assertEqual(denied["cause"], "protected-port")

            # Existing unit test ports remain free for isolated tests
            for safe_port in (18183, 25000, 25492):
                self.assertNotIn(safe_port, apl.PROTECTED_PORTS)

            # Sandbox allocator reserves preview 25080..25083 on custom ranges too
            alloc = msa.MultiAgentSandboxAllocator(
                store=root / "var" / "multiagent-sandbox",
                worktree_root=root / "wt",
                central_store=None,
                ephemeral_start=25080,
                ephemeral_end=25085,
                probe_system=False,
            )
            body, code = alloc.acquire("w1", ports=[25080], create_worktree=False)
            self.assertEqual(code, 7)
            self.assertEqual(body["reason"], "reserved-port")

            body2, code2 = alloc.acquire("w2", port_count=1, create_worktree=False)
            self.assertEqual(code2, 0)
            self.assertEqual(body2["allocation"]["ports"], [25084])

    def test_lookup_port_owner_v1_exact_keys_and_missing_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing_store = root / "does-not-exist"
            self.assertIsNone(apl.lookup_port_owner(25111, missing_store))
            self.assertFalse(missing_store.exists())

            tool = apl.AgentPortLease(root)
            tool.port_bindable = lambda p: True
            tool.listen_owners = lambda p: []
            acq = tool.acquire("agy", "s1", service="svc-v2", port_range=(25010, 25020), logical_service="logic-a")
            self.assertTrue(acq["ok"])
            self.assertEqual(acq["lease"]["generation"], 1)

            v1 = apl.lookup_port_owner(acq["port"], tool.store)
            self.assertEqual(
                set(v1.keys()),
                {"port", "owner", "session", "service", "pid", "state", "leaseId", "expiresAtUtc"},
            )
            v2 = apl.lookup_port_owner(acq["port"], tool.store, include_v2=True)
            self.assertEqual(v2["generation"], 1)
            self.assertEqual(v2["logicalService"], "logic-a")
            self.assertEqual(v2["bindMode"], "reserved")

    def test_register_bound_verifies_listener_receipt_and_duplicate_task(self):
        proc, bound_port, listen_pid = _spawn_listening_python()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                tool = apl.AgentPortLease(root)
                ident = tool.process_identity(listen_pid)
                self.assertIsNotNone(ident)

                # Missing launch_receipt refusal
                no_rcpt = tool.register_bound("agy", "s1", bound_port, listen_pid)
                self.assertFalse(no_rcpt["ok"])
                self.assertEqual(no_rcpt["cause"], "receipt-required")

                # Protected port refusal
                valid_shape = {"pid": listen_pid, "port": 25080, "pidStart": ident["createTime"]}
                bad_prot = tool.register_bound("agy", "s1", 25080, listen_pid, launch_receipt=valid_shape)
                self.assertFalse(bad_prot["ok"])
                self.assertEqual(bad_prot["cause"], "protected-port")

                # Raw untrusted caller dict refusal (WP5-2 Wave-2 hardening)
                untrusted = tool.register_bound(
                    "agy", "s1", bound_port, listen_pid,
                    launch_receipt={"pid": listen_pid, "port": bound_port, "pidStart": ident["createTime"]},
                )
                self.assertFalse(untrusted["ok"])
                self.assertEqual(untrusted["cause"], "receipt-untrusted")

                # Listener mismatch refusal on wrong port during receipt issuance
                wrong_port = _free_high_port()
                bad_lis = tool.issue_launch_receipt("agy", "s1", proc, wrong_port)
                self.assertFalse(bad_lis["ok"])
                self.assertEqual(bad_lis["cause"], "listener-pid-mismatch")

                # Issue trusted root-jailed launch receipt bound to owner/session/process/port
                issued = tool.issue_launch_receipt(
                    "agy", "s1", proc, bound_port,
                    service="isolated-worker", logical_service="cand-a",
                    task_id="task-xyz", build_hash="abc123",
                )
                self.assertTrue(issued["ok"], issued)
                rcpt_path = Path(issued["receiptPath"])

                # Receipt missing pidStart refusal
                missing_start_path = rcpt_path.parent / "rcpt-missingstart01.json"
                broken_doc = dict(issued["receipt"])
                broken_doc["receiptId"] = "rcpt-missingstart01"
                broken_doc.pop("pidStart", None)
                missing_start_path.write_text(json.dumps(broken_doc), encoding="utf-8")
                no_start = tool.register_bound(
                    "agy", "s1", bound_port, listen_pid,
                    task_id="task-xyz", launch_receipt=str(missing_start_path),
                )
                self.assertFalse(no_start["ok"])
                self.assertEqual(no_start["cause"], "receipt-mismatch")

                # Receipt PID mismatch refusal
                bad_rcpt = tool.register_bound(
                    "agy", "s1", bound_port, listen_pid + 99999,
                    task_id="task-xyz", launch_receipt=str(rcpt_path),
                )
                self.assertFalse(bad_rcpt["ok"])
                self.assertEqual(bad_rcpt["cause"], "receipt-mismatch")

                # Happy path with trusted issued launch receipt
                ok = tool.register_bound(
                    "agy", "s1", bound_port, listen_pid,
                    service="isolated-worker", logical_service="cand-a",
                    task_id="task-xyz", build_hash="abc123", launch_receipt=str(rcpt_path),
                )
                self.assertTrue(ok["ok"], ok)
                lease = ok["lease"]
                self.assertEqual(lease["state"], "running")
                self.assertEqual(lease["bindMode"], "ephemeral")
                self.assertEqual(lease["generation"], 1)
                self.assertTrue(lease["killAllowed"])

                # Duplicate taskId idempotent delivery preserves generation
                dup = tool.register_bound(
                    "agy", "s1", bound_port, listen_pid,
                    service="isolated-worker", logical_service="cand-a", task_id="task-xyz",
                    launch_receipt=str(rcpt_path),
                )
                self.assertTrue(dup["ok"])
                self.assertTrue(dup.get("duplicateDelivery"))
                self.assertEqual(dup["lease"]["generation"], 1)

                # Different port for same active taskId refuses
                conflict = tool.register_bound(
                    "agy", "s1", wrong_port, listen_pid,
                    service="isolated-worker", logical_service="cand-a", task_id="task-xyz",
                    launch_receipt=str(rcpt_path),
                )
                self.assertFalse(conflict["ok"])
                self.assertEqual(conflict["cause"], "duplicate-task-conflict")
        finally:
            if listen_pid != proc.pid:
                try:
                    subprocess.run(["taskkill", "/PID", str(listen_pid), "/F"], capture_output=True, check=False)
                except OSError:
                    pass
            proc.kill()
            proc.wait(timeout=5)

    def test_expected_generation_fencing_across_mutations(self):
        with tempfile.TemporaryDirectory() as tmp:
            tool = apl.AgentPortLease(tmp)
            tool.port_bindable = lambda p: True
            tool.listen_owners = lambda p: []

            acq = tool.acquire("agy", "s1", port_range=(25100, 25110), logical_service="fence-svc")
            lid = acq["lease"]["leaseId"]
            gen = acq["lease"]["generation"]

            # Mismatched expected_generation rejected across all mutation paths
            hb_bad = tool.heartbeat("agy", "s1", lid, expected_generation=gen + 9)
            self.assertFalse(hb_bad["ok"])
            self.assertEqual(hb_bad["cause"], "stale-generation")

            st_bad = tool.start("agy", "s1", lid, ["echo", "hi"], expected_generation=gen + 9)
            self.assertFalse(st_bad["ok"])
            self.assertEqual(st_bad["cause"], "stale-generation")

            stop_bad = tool.stop("agy", "s1", lid, expected_generation=gen + 9)
            self.assertFalse(stop_bad["ok"])
            self.assertEqual(stop_bad["cause"], "stale-generation")

            rel_bad = tool.release("agy", "s1", lid, expected_generation=gen + 9)
            self.assertFalse(rel_bad["ok"])
            self.assertEqual(rel_bad["cause"], "stale-generation")

            cls_bad = tool.close("agy", "s1", lid, expected_generation=gen + 9)
            self.assertFalse(cls_bad["ok"])
            self.assertEqual(cls_bad["cause"], "stale-generation")

            # Matching expected_generation succeeds
            self.assertTrue(tool.heartbeat("agy", "s1", lid, expected_generation=gen)["ok"])
            self.assertTrue(tool.close("agy", "s1", lid, expected_generation=gen)["ok"])

            # Monotonic counter does not reset after release
            acq2 = tool.acquire("agy", "s1", port_range=(25100, 25110), logical_service="fence-svc")
            self.assertEqual(acq2["lease"]["generation"], gen + 1)

            # reap with expected_generation skips mismatched and closes matching expired lease
            l_exp = tool.load_lease(acq2["lease"]["leaseId"])
            l_exp["expiresAt"] = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
            tool.save_lease(l_exp)
            r_skip = tool.reap("agy", "s1", expected_generation=9999)
            self.assertEqual(len(r_skip["skipped"]), 1)
            self.assertEqual(r_skip["skipped"][0]["cause"], "stale-generation")
            r_ok = tool.reap("agy", "s1", expected_generation=acq2["lease"]["generation"])
            self.assertEqual(len(r_ok["closed"]), 1)

    def test_reap_stale_preserves_cleanup_pending_and_quarantines(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tool = apl.AgentPortLease(root)
            tool.port_bindable = lambda p: True
            tool.listen_owners = lambda p: []
            cur_boot = tool._current_boot_ticks()

            # 1) Dead PID unexpired lease -> reaped
            acq_dead = tool.acquire("agy", "s-dead", port=25310)
            self.assertTrue(acq_dead["ok"])
            l_dead = tool.load_lease(acq_dead["lease"]["leaseId"])
            l_dead["state"] = "running"
            l_dead["pid"] = 999999
            l_dead["processCreateTime"] = 123456
            tool.save_lease(l_dead)

            # 2) Pre-boot lease -> reaped even if TTL unexpired
            acq_boot = tool.acquire("agy", "s-boot", port=25311)
            self.assertTrue(acq_boot["ok"])
            l_boot = tool.load_lease(acq_boot["lease"]["leaseId"])
            l_boot["bootTicks"] = cur_boot - 5000
            tool.save_lease(l_boot)

            # 3) cleanup_pending dead-PID expired pre-boot lease -> MUST BE PRESERVED
            acq_cp = tool.acquire("agy", "s-cp", port=25312)
            self.assertTrue(acq_cp["ok"])
            l_cp = tool.load_lease(acq_cp["lease"]["leaseId"])
            l_cp["state"] = "cleanup_pending"
            l_cp["pid"] = 999998
            l_cp["bootTicks"] = cur_boot - 5000
            l_cp["expiresAt"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
            tool.save_lease(l_cp)

            # 4) Corrupt lease file -> quarantined, never deleted
            corrupt_path = tool.store / "leases" / "apl-corrupt001.json"
            corrupt_path.write_text("{bad json", encoding="utf-8")

            # 5) Stale lease on port currently occupied by unknown live listener -> quarantined
            acq_for = tool.acquire("agy", "s-for", port=25313)
            self.assertTrue(acq_for["ok"])
            l_for = tool.load_lease(acq_for["lease"]["leaseId"])
            l_for["state"] = "running"
            l_for["pid"] = 999997
            l_for["processCreateTime"] = 789
            tool.save_lease(l_for)
            tool.listen_owners = lambda p: [4444] if int(p) == 25313 else []

            res = tool.reap_stale()
            self.assertTrue(res["ok"])
            reaped_ids = {r["leaseId"] for r in res["reaped"]}
            self.assertIn(acq_dead["lease"]["leaseId"], reaped_ids)
            self.assertIn(acq_boot["lease"]["leaseId"], reaped_ids)
            self.assertEqual(tool.load_lease(acq_dead["lease"]["leaseId"])["state"], "released")
            self.assertEqual(tool.load_lease(acq_cp["lease"]["leaseId"])["state"], "cleanup_pending")
            self.assertEqual([x["leaseId"] for x in res["preservedCleanupPending"]], [acq_cp["lease"]["leaseId"]])
            quarantined_causes = {q["cause"] for q in res["quarantined"]}
            self.assertIn("corrupt-lease", quarantined_causes)
            self.assertIn("occupied-foreign", quarantined_causes)
            self.assertTrue(corrupt_path.is_file())
            self.assertEqual(tool.load_lease(acq_for["lease"]["leaseId"])["state"], "running")

    def test_cross_tool_allocator_contention_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lease_dir = root / "var" / "agent-port-lease"
            sbx_dir = root / "var" / "multiagent-sandbox"

            # Corrupt lease store fails closed for sandbox allocator
            (lease_dir / "leases").mkdir(parents=True, exist_ok=True)
            bad_lease = lease_dir / "leases" / "apl-broken.json"
            bad_lease.write_text("{invalid", encoding="utf-8")
            alloc = msa.MultiAgentSandboxAllocator(
                store=sbx_dir, worktree_root=root / "wt", central_store=None,
                ephemeral_start=25600, ephemeral_end=25620, probe_system=False,
            )
            body, code = alloc.acquire("w1", create_worktree=False)
            self.assertEqual(code, 3)
            self.assertEqual(body["reason"], "lease-store-unreadable")
            bad_lease.unlink()

            # Concurrent writers across AgentPortLease and MultiAgentSandboxAllocator -> 0 duplicate grants
            port_pool = (25650, 25665)
            granted_lease_ports = []
            granted_sbx_ports = []

            def run_lease_worker(idx: int):
                t = apl.AgentPortLease(root)
                t.port_bindable = lambda p: True
                t.listen_owners = lambda p: []
                r = t.acquire("w", f"l-{idx}", port_range=port_pool)
                return ("lease", r.get("port"), r.get("ok"))

            def run_sbx_worker(idx: int):
                a = msa.MultiAgentSandboxAllocator(
                    store=sbx_dir, worktree_root=root / "wt", central_store=None,
                    ephemeral_start=port_pool[0], ephemeral_end=port_pool[1], probe_system=False,
                )
                b, c = a.acquire(f"sbx-{idx}", run_id=f"r-{idx}", port_count=1, create_worktree=False)
                pts = b.get("allocation", {}).get("ports", []) if c == 0 else []
                return ("sbx", pts[0] if pts else None, c == 0)

            with ThreadPoolExecutor(max_workers=8) as pool:
                futs = [pool.submit(run_lease_worker, i) for i in range(6)]
                futs += [pool.submit(run_sbx_worker, i) for i in range(6)]
                results = [f.result() for f in futs]

            all_ports = []
            for kind, port, ok in results:
                self.assertTrue(ok, (kind, port))
                all_ports.append(port)
                (granted_lease_ports if kind == "lease" else granted_sbx_ports).append(port)
            self.assertEqual(len(all_ports), len(set(all_ports)), results)

            # Corrupt sandbox state fails closed for AgentPortLease
            (sbx_dir / "allocations.json").write_text("{corrupt", encoding="utf-8")
            t_check = apl.AgentPortLease(root)
            t_check.port_bindable = lambda p: True
            with self.assertRaises(apl.LeaseError) as ctx:
                t_check.acquire("w", "check-corrupt", port_range=(25670, 25675))
            self.assertEqual(ctx.exception.cause, "sandbox-store-unreadable")

    def test_runtime_launcher_classify_receipt_and_counterexamples(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            g2 = root / "run" / "g2-runtime"
            run_main = g2 / "runs" / "main-20261205-000001-aaaaaa"
            run_dev = g2 / "runs" / "dev-20261205-000001-bbbbbb"
            run_cand = g2 / "runs" / "candidate-20261205-000001-cccccc"
            for d in (run_main, run_dev, run_cand):
                d.mkdir(parents=True, exist_ok=True)

            created_iso = "2026-12-05T10:00:00.000000+00:00"
            created_ms = int(datetime.fromisoformat(created_iso).timestamp() * 1000)

            def _write_lane(role: str, run_dir: Path, port: int, pid: int, secret_marker: str = ""):
                argfile = run_dir / "java.args"
                body = f"--server.port={port}\n--awx.runtime.role={role}\n{secret_marker}"
                argfile.write_text(body, encoding="utf-8")
                sha = hashlib.sha256(argfile.read_bytes()).hexdigest()
                receipt = {
                    "pid": pid,
                    "created": created_iso,
                    "role": role,
                    "port": port,
                    "cwd": str(root),
                    "argfile": str(argfile),
                    "argHash": sha,
                }
                (g2 / f"{role}.json").write_text(json.dumps(receipt), encoding="utf-8")
                return argfile

            main_arg = _write_lane("main", run_main, 18180, 1001, "-DsecretArg=SHOULD_NOT_LEAK\n")
            dev_arg = _write_lane("dev", run_dev, 18190, 1002)
            cand_arg = _write_lane("candidate", run_cand, 19950, 1003)

            base_procs = [
                {"pid": 1001, "ppid": 1, "name": "java.exe", "cmd": f"java.exe @run/g2-runtime/runs/{run_main.name}/java.args", "ms": created_ms},
                {"pid": 1002, "ppid": 1, "name": "java.exe", "cmd": f"java.exe @{dev_arg}", "ms": created_ms},
                {"pid": 1003, "ppid": 1, "name": "java.exe", "cmd": f"java.exe @{cand_arg}", "ms": created_ms},
            ]

            r_main = rlc.classify(18180, [1001], base_procs, created_ms + 5000, runtime_root=root)
            self.assertEqual((r_main["verdict"], r_main["exitCode"]), ("MAIN_LAUNCHER", 0))
            self.assertNotIn("SHOULD_NOT_LEAK", json.dumps(r_main))

            r_dev = rlc.classify(18190, [1002], base_procs, created_ms + 5000, runtime_root=root)
            self.assertEqual((r_dev["verdict"], r_dev["exitCode"]), ("MAIN_LAUNCHER", 0))

            r_cand = rlc.classify(19950, [1003], base_procs, created_ms + 5000, runtime_root=root)
            self.assertEqual((r_cand["verdict"], r_cand["exitCode"]), ("SECOND_INSTANCE", 3))

            # Multiple listeners -> ambiguous UNKNOWN (2)
            r_multi = rlc.classify(18180, [1001, 1002], base_procs, created_ms + 5000, runtime_root=root)
            self.assertEqual((r_multi["verdict"], r_multi["exitCode"]), ("UNKNOWN", 2))

            # Concurrent foreign launcher -> FOREIGN_RESTART (3)
            procs_foreign = base_procs + [
                {"pid": 2001, "ppid": 1, "name": "powershell.exe", "cmd": "powershell -File Start-RAG.ps1", "ms": created_ms}
            ]
            r_for = rlc.classify(18180, [1001], procs_foreign, created_ms + 5000, runtime_root=root)
            self.assertEqual((r_for["verdict"], r_for["exitCode"]), ("FOREIGN_RESTART", 3))

            # Mismatched creation timestamp (PID reuse) -> UNKNOWN (2)
            procs_reused = [{"pid": 1001, "ppid": 1, "name": "java.exe", "cmd": f"java.exe @{main_arg}", "ms": created_ms + 60000}]
            r_reuse = rlc.classify(18180, [1001], procs_reused, created_ms + 70000, runtime_root=root)
            self.assertEqual((r_reuse["verdict"], r_reuse["exitCode"]), ("UNKNOWN", 2))

            # Tampered argfile content -> SHA mismatch -> UNKNOWN (2)
            main_arg.write_text("--server.port=18180\n--awx.runtime.role=main\n#tampered\n", encoding="utf-8")
            r_tamper = rlc.classify(18180, [1001], base_procs, created_ms + 5000, runtime_root=root)
            self.assertEqual((r_tamper["verdict"], r_tamper["exitCode"]), ("UNKNOWN", 2))

            # Outside-runs forged argfile -> UNKNOWN (2)
            forged = root / "forged.args"
            forged.write_text("--server.port=18180\n--awx.runtime.role=main\n", encoding="utf-8")
            procs_forged = [{"pid": 1001, "ppid": 1, "name": "java.exe", "cmd": f"java.exe @{forged}", "ms": created_ms}]
            r_forged = rlc.classify(18180, [1001], procs_forged, created_ms + 5000, runtime_root=root)
            self.assertEqual((r_forged["verdict"], r_forged["exitCode"]), ("UNKNOWN", 2))

            # Missing or unparseable receipt created timestamp -> UNKNOWN (2), never MAIN_LAUNCHER
            dev_rcpt_path = g2 / "dev.json"
            dev_rcpt = json.loads(dev_rcpt_path.read_text(encoding="utf-8"))
            for bad_created in ("", "not-a-timestamp", None):
                mut = dict(dev_rcpt)
                if bad_created is None:
                    mut.pop("created", None)
                else:
                    mut["created"] = bad_created
                dev_rcpt_path.write_text(json.dumps(mut), encoding="utf-8")
                r_bad_ts = rlc.classify(18190, [1002], base_procs, created_ms + 5000, runtime_root=root)
                self.assertEqual((r_bad_ts["verdict"], r_bad_ts["exitCode"]), ("UNKNOWN", 2))

            # Quoted token & Bearer secrets are always masked in cmdline output
            masked_cmd = rlc.mask(
                'java.exe --api-key="quoted secret 123" --token=\'single quoted\' Authorization: Bearer tok999 @foo'
            )
            for secret_val in ("quoted secret 123", "single quoted", "tok999"):
                self.assertNotIn(secret_val, masked_cmd)

    def test_ports_who_owns_listen_only_preserves_default(self):
        snap = {
            "procs": [
                {"pid": 101, "ppid": 1, "uid": "u1", "name": "java.exe", "cmdline": ["java"]},
                {"pid": 202, "ppid": 1, "uid": "u1", "name": "curl.exe", "cmdline": ["curl"]},
            ],
            "conns": [
                {"pid": 101, "laddr": "127.0.0.1", "lport": 18190, "state": "LISTEN"},
                {"pid": 202, "laddr": "127.0.0.1", "lport": 18190, "state": "ESTABLISHED"},
                {"pid": 0, "laddr": "127.0.0.1", "lport": 18190, "state": "TIME_WAIT"},
            ],
        }
        default_res = pex_ports.who_owns(snap, 18190)
        self.assertEqual([o["pid"] for o in default_res["owners"]], [0, 101, 202])

        listen_res = pex_ports.who_owns(snap, 18190, listen_only=True)
        self.assertEqual(listen_res["state"], "LISTEN")
        self.assertEqual([o["pid"] for o in listen_res["owners"]], [101])

        snap_no_listen = {
            "procs": snap["procs"],
            "conns": [
                {"pid": 202, "laddr": "127.0.0.1", "lport": 18190, "state": "ESTABLISHED"},
                {"pid": 0, "laddr": "127.0.0.1", "lport": 18190, "state": "TIME_WAIT"},
            ],
        }
        empty_res = pex_ports.who_owns(snap_no_listen, 18190, listen_only=True)
        self.assertEqual(empty_res["owners"], [])
        self.assertIsNone(empty_res["state"])

        snap_a_path = REPO_ROOT / "proc-toolkit" / "pex" / "_contract" / "fixtures" / "snap_a.json"
        snap_a = json.loads(snap_a_path.read_text(encoding="utf-8"))
        snap_est_only = dict(snap_a)
        snap_est_only["conns"] = [
            c for c in snap_a["conns"]
            if not (c.get("lport") == 18180 and str(c.get("state") or "").upper() == "LISTEN")
        ]
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".json", encoding="utf-8") as tf:
            json.dump(snap_est_only, tf)
            tf_path = tf.name
        try:
            self.assertEqual(pex_ports.main(["--from", str(snap_a_path), "--who-owns", "18180", "--listen"]), 0)
            self.assertEqual(pex_ports.main(["--from", tf_path, "--who-owns", "18180", "--listen"]), 2)
        finally:
            Path(tf_path).unlink(missing_ok=True)

    def test_port_registry_catalog_and_non_enrollment(self):
        reg_path = REPO_ROOT / "scripts" / "port_reload" / "port_registry.json"
        doc = json.loads(reg_path.read_text(encoding="utf-8-sig"))
        self.assertIn(doc["generated"], ("2026-12-05", "2026-12-07"))
        self.assertNotIn("dependencyEdges", doc)
        by_id = {svc["id"]: svc for svc in doc["services"]}
        for expected in (
            "meta-display-spring", "ollama-llm", "ollama-embed", "caddy-https",
            "memhub", "g2-preview-18790", "g2-display-static", "rationale-hub", "node-dist-main",
            "spring-dev", "isolated-candidate", "private-preview",
        ):
            self.assertIn(expected, by_id)
        self.assertEqual(by_id["caddy-https"]["restartPolicy"], "NEVER_RESTART")
        self.assertEqual(by_id["g2-preview-18790"]["restartPolicy"], "CONFLICT")
        self.assertEqual(by_id["spring-dev"]["restartPolicy"], "RESTART_ALLOWED")
        self.assertIn("rag_bat_controller_bridge.py restart --target dev", by_id["spring-dev"]["restartCmd"])
        self.assertTrue(by_id["spring-dev"]["pathGlobs"])
        for added in ("isolated-candidate", "private-preview"):
            self.assertEqual(by_id[added]["pathGlobs"], [])
            self.assertEqual(by_id[added]["restartCmd"], "")


if __name__ == "__main__":
    unittest.main()
