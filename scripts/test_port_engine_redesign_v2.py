#!/usr/bin/env python3
"""Wave-2 counterexample, ownership, 7-state lease, redaction, and composability tests.

Reproduces all SOL-05 & SOL-01..04 Wave-2 findings as RED before patching, and verifies
GREEN without weakening any Wave-1 assertion.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_port_lease as apl  # noqa: E402
import multiagent_sandbox_allocator as msa  # noqa: E402
import post_boot_recover as pbr  # noqa: E402
import python_worker_ctl as pwc  # noqa: E402
import runtime_launcher_classify as rlc  # noqa: E402


def _load_manage_module():
    mod_path = REPO_ROOT / "run" / "g2-runtime" / "manage.py"
    spec = importlib.util.spec_from_file_location("g2_manage_v2_test", mod_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def _spawn_listening_python():
    port_file = tempfile.NamedTemporaryFile(delete=False, suffix=".port")
    port_file.close()
    code = (
        "import os, socket, time, pathlib, sys;"
        "s = socket.socket(socket.AF_INET, socket.SOCK_STREAM);"
        "s.bind(('127.0.0.1', 0)); s.listen(4);"
        "pathlib.Path(sys.argv[1]).write_text(f'{s.getsockname()[1]} {os.getpid()}', encoding='utf-8');"
        "time.sleep(25)"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", code, port_file.name],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 5.0
    bound_port, child_pid = None, None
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


class TestPortEngineRedesignWave2(unittest.TestCase):
    def test_wp5_2_untrusted_dict_and_outside_root_receipt_refused_while_owned_issued_succeeds(self):
        proc, bound_port, listen_pid = _spawn_listening_python()
        try:
            with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as ext_tmp:
                root = Path(tmp)
                tool = apl.AgentPortLease(root)
                ident = tool.process_identity(listen_pid)
                self.assertIsNotNone(ident)

                # 1) Raw caller-constructed dict MUST NOT obtain killAllowed=True
                raw_dict = {"pid": listen_pid, "port": bound_port, "pidStart": ident["createTime"]}
                res_dict = tool.register_bound("agy", "s1", bound_port, listen_pid, launch_receipt=raw_dict)
                self.assertFalse(res_dict["ok"], res_dict)
                self.assertEqual(res_dict["cause"], "receipt-untrusted")

                # 2) External JSON file outside root MUST NOT obtain killAllowed=True
                ext_rcpt = Path(ext_tmp) / "forged_receipt.json"
                ext_rcpt.write_text(json.dumps(raw_dict), encoding="utf-8")
                res_ext = tool.register_bound("agy", "s1", bound_port, listen_pid, launch_receipt=str(ext_rcpt))
                self.assertFalse(res_ext["ok"], res_ext)
                self.assertEqual(res_ext["cause"], "receipt-untrusted")

                # 3) Owned Popen issuance creates a root-jailed trusted receipt bound to owner/session/exe/task
                issued = tool.issue_launch_receipt(
                    "agy", "s1", proc, bound_port,
                    service="iso-svc", logical_service="cand-v2", task_id="t-v2",
                )
                self.assertTrue(issued["ok"], issued)
                rcpt_path = issued["receiptPath"]

                # Wrong owner trying to redeem someone else's issued receipt -> refused
                wrong_owner = tool.register_bound(
                    "evil", "s1", bound_port, listen_pid,
                    service="iso-svc", logical_service="cand-v2", task_id="t-v2",
                    launch_receipt=rcpt_path,
                )
                self.assertFalse(wrong_owner["ok"])
                self.assertEqual(wrong_owner["cause"], "receipt-mismatch")

                # Legitimate owner redeems trusted receipt -> running + killAllowed=True + processExe recorded
                ok = tool.register_bound(
                    "agy", "s1", bound_port, listen_pid,
                    service="iso-svc", logical_service="cand-v2", task_id="t-v2",
                    launch_receipt=rcpt_path,
                )
                self.assertTrue(ok["ok"], ok)
                self.assertTrue(ok["lease"]["killAllowed"])
                stored = tool.load_lease(ok["lease"]["leaseId"])
                if os.name == "nt":
                    self.assertTrue(bool(stored.get("processExe")))
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)

    def test_wp5_2_multi_listener_and_incomplete_probe_refused_on_register_and_stop(self):
        proc, bound_port, listen_pid = _spawn_listening_python()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                tool = apl.AgentPortLease(root)
                kills = []
                tool.kill_process = lambda pid: kills.append(int(pid)) or "mock"

                issued = tool.issue_launch_receipt(
                    "agy", "s1", proc, bound_port, service="svc", logical_service="l1", task_id="t1",
                )
                self.assertTrue(issued["ok"], issued)

                # Multiple unrelated listeners on the same port -> register_bound MUST refuse
                tool.listen_owners = lambda p: [listen_pid, 54321]
                multi_reg = tool.register_bound(
                    "agy", "s1", bound_port, listen_pid,
                    service="svc", logical_service="l1", task_id="t1",
                    launch_receipt=issued["receiptPath"],
                )
                self.assertFalse(multi_reg["ok"], multi_reg)
                self.assertEqual(multi_reg["cause"], "ambiguous-listener")

                # Single listener succeeds
                tool.listen_owners = lambda p: [listen_pid]
                ok_reg = tool.register_bound(
                    "agy", "s1", bound_port, listen_pid,
                    service="svc", logical_service="l1", task_id="t1",
                    launch_receipt=issued["receiptPath"],
                )
                self.assertTrue(ok_reg["ok"], ok_reg)
                lid = ok_reg["lease"]["leaseId"]

                # Before stop(), if an unrelated foreign PID co-listens on port -> stop() MUST refuse with 0 kills!
                tool.listen_owners = lambda p: [listen_pid, 54321]
                stop_multi = tool.stop("agy", "s1", lid)
                self.assertFalse(stop_multi["ok"], stop_multi)
                self.assertEqual(stop_multi["cause"], "ambiguous-listener")
                self.assertEqual(kills, [])
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)

    def test_wp5_2_exe_mismatch_and_unknown_access_denied_never_kill_or_mark_stopped(self):
        proc, bound_port, listen_pid = _spawn_listening_python()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                tool = apl.AgentPortLease(root)
                kills = []
                tool.kill_process = lambda pid: kills.append(int(pid)) or "mock"
                tool.listen_owners = lambda p: [listen_pid]

                issued = tool.issue_launch_receipt("agy", "s1", proc, bound_port, service="svc")
                ok_reg = tool.register_bound("agy", "s1", bound_port, listen_pid, service="svc", launch_receipt=issued["receiptPath"])
                self.assertTrue(ok_reg["ok"], ok_reg)
                lid = ok_reg["lease"]["leaseId"]

                # 1) Exe mismatch (same PID & createTime simulated, wrong processExe) -> pid-reused, 0 kills
                lease_doc = tool.load_lease(lid)
                orig_exe = lease_doc.get("processExe")
                lease_doc["processExe"] = r"C:\forged\other_binary.exe"
                tool.save_lease(lease_doc)
                ref_exe = tool.stop("agy", "s1", lid)
                self.assertFalse(ref_exe["ok"], ref_exe)
                self.assertEqual(ref_exe["cause"], "pid-reused")
                self.assertEqual(kills, [])

                # Restore exe, simulate OpenProcess access-denied ('unknown') -> must NOT mark stopped!
                lease_doc["processExe"] = orig_exe
                tool.save_lease(lease_doc)
                with patch.object(tool, "_probe_process", return_value={"status": "unknown", "pid": listen_pid, "reason": "access-denied"}):
                    ref_unk = tool.stop("agy", "s1", lid)
                self.assertFalse(ref_unk["ok"], ref_unk)
                self.assertEqual(ref_unk["cause"], "process-identity-unknown")
                self.assertEqual(tool.load_lease(lid)["state"], "running")
                self.assertEqual(kills, [])
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)

    def test_wp5_2_health_and_verify_generation_fencing_and_corrupt_generation_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tool = apl.AgentPortLease(root)
            tool.port_bindable = lambda p: True
            tool.listen_owners = lambda p: []

            acq = tool.acquire("agy", "s1", port=25150, logical_service="gen-health")
            lid = acq["lease"]["leaseId"]
            gen = acq["lease"]["generation"]
            doc = tool.load_lease(lid)
            doc["state"] = "running"
            doc["pid"] = 43210
            doc["processCreateTime"] = 999999
            tool.save_lease(doc)

            probes = []

            def fake_http(url, timeout):
                probes.append(url)
                return {"ok": False, "httpStatus": 503, "cause": "http-failed", "exceptionType": "HTTPError"}

            tool.http_probe = fake_http

            # 1) Stale expected_generation on health() -> 0 HTTP probes, state stays running!
            bad_h = tool.health("agy", "s1", lid, expected_generation=gen + 5)
            self.assertFalse(bad_h["ok"])
            self.assertEqual(bad_h["cause"], "stale-generation")
            self.assertEqual(probes, [])
            self.assertEqual(tool.load_lease(lid)["state"], "running")

            # 2) Stale expected_generation on verify() -> 0 HTTP/cmd runs!
            bad_v = tool.verify("agy", "s1", lid, expected_generation=gen + 5)
            self.assertFalse(bad_v["ok"])
            self.assertEqual(bad_v["cause"], "stale-generation")
            self.assertEqual(probes, [])

            # 3) CLI --expected-generation on health refuses stale generation
            cli_out = subprocess.run(
                [
                    sys.executable, "-B", str(SCRIPTS_DIR / "agent_port_lease.py"),
                    "--root", str(root), "health", "--owner", "agy", "--session", "s1",
                    "--lease", lid, "--expected-generation", str(gen + 9),
                ],
                capture_output=True, text=True, timeout=15, check=False,
            )
            self.assertEqual(cli_out.returncode, 3, cli_out.stdout + cli_out.stderr)
            self.assertEqual(json.loads(cli_out.stdout)["cause"], "stale-generation")

            # 4) Mid-probe generation bump: gen 1 probe fails AFTER lease advanced to gen 2 -> gen 2 stays running!
            def swap_during_http(url, timeout):
                cur = tool.load_lease(lid)
                cur["generation"] = gen + 1
                cur["state"] = "running"
                tool.save_lease(cur)
                return {"ok": False, "httpStatus": 503, "cause": "http-failed", "exceptionType": "HTTPError"}

            tool.http_probe = swap_during_http
            race_h = tool.health("agy", "s1", lid, expected_generation=gen)
            self.assertFalse(race_h["ok"])
            self.assertEqual(race_h["cause"], "stale-generation")
            self.assertEqual(tool.load_lease(lid)["state"], "running")
            self.assertEqual(tool.load_lease(lid)["generation"], gen + 1)

            # 5) Corrupt generations.json refuses minting instead of resetting counter to 0
            (tool.store / "generations.json").write_text("{corrupt-counter", encoding="utf-8")
            with self.assertRaises(apl.LeaseError) as ctx:
                tool.acquire("agy", "s2", port=25151, logical_service="gen-health")
            self.assertEqual(ctx.exception.cause, "generation-store-corrupt")

    def test_wp5_3_seven_states_port_quarantine_and_empty_dict_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lease_tool = apl.AgentPortLease(root)
            lease_tool.port_bindable = lambda p: True
            lease_tool.listen_owners = lambda p: []
            sbx_dir = root / "var" / "multiagent-sandbox"

            # State 1: Active in-use lease on 25700
            s1 = lease_tool.acquire("agy", "u1", port=25700)
            self.assertTrue(s1["ok"])

            # State 2: Cleanly released lease on 25701 -> MUST BE REUSABLE
            s2 = lease_tool.acquire("agy", "u2", port=25701)
            lease_tool.release("agy", "u2", s2["lease"]["leaseId"])

            # State 3: Expired 'running' lease not yet reaped on 25702 -> MUST STAY HELD until reaped!
            s3 = lease_tool.acquire("agy", "u3", port=25702)
            d3 = lease_tool.load_lease(s3["lease"]["leaseId"])
            d3["state"] = "running"
            d3["pid"] = 88888
            d3["expiresAt"] = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
            lease_tool.save_lease(d3)

            # State 4: cleanup_pending expired lease on 25703 -> MUST STAY HELD
            s4 = lease_tool.acquire("agy", "u4", port=25703)
            d4 = lease_tool.load_lease(s4["lease"]["leaseId"])
            d4["state"] = "cleanup_pending"
            d4["expiresAt"] = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
            lease_tool.save_lease(d4)

            # State 5a: Issued lease on 25704 later corrupted to '{}' -> port-index recovers port 25704,
            # quarantining 25704 WITHOUT bricking healthy port 25701!
            s5 = lease_tool.acquire("agy", "u5", port=25704)
            corrupt_known = lease_tool.lease_path(s5["lease"]["leaseId"])
            corrupt_known.write_text("{}", encoding="utf-8")

            # State 7: Contradictory terminal 'stopped' lease that still carries live pid on 25705 -> HELD
            s7 = lease_tool.acquire("agy", "u7", port=25705)
            d7 = lease_tool.load_lease(s7["lease"]["leaseId"])
            d7["state"] = "stopped"
            d7["pid"] = 77777
            lease_tool.save_lease(d7)

            alloc = msa.MultiAgentSandboxAllocator(
                store=sbx_dir, worktree_root=root / "wt", central_store=None,
                ephemeral_start=25700, ephemeral_end=25706, probe_system=False,
            )
            # Explicit requests on held/expired/cleanup_pending/quarantined/unprovable ports MUST fail
            for blocked_port in (25700, 25702, 25703, 25704, 25705):
                b, c = alloc.acquire("w-check", ports=[blocked_port], create_worktree=False)
                self.assertEqual(c, 7, (blocked_port, b))

            # Meanwhile cleanly released 25701 and free 25706 MUST succeed (anti-DoS proof!)
            b_ok, c_ok = alloc.acquire("w-good", port_count=2, create_worktree=False)
            self.assertEqual(c_ok, 0, b_ok)
            self.assertEqual(b_ok["allocation"]["ports"], [25701, 25706])

            # State 5b: Unattributed stray '{}' lease file with NO port-index entry -> MUST fail-closed (exit 3)!
            stray_empty = lease_tool.store / "leases" / "apl-strayempty00.json"
            stray_empty.write_text("{}", encoding="utf-8")
            b_stray, c_stray = alloc.acquire("w-stray", port_count=1, create_worktree=False)
            self.assertEqual(c_stray, 3, b_stray)
            self.assertEqual(b_stray["reason"], "lease-store-unreadable")

    def test_wp5_5_reparse_junction_and_sibling_escape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside_tmp:
            root = Path(tmp) / "src"
            evil_sibling = Path(tmp) / "src-evil"
            g2 = root / "run" / "g2-runtime"
            run_main = g2 / "runs" / "main-20261205-111111-aaaaaa"
            evil_run = evil_sibling / "run" / "g2-runtime" / "runs" / "main-20261205-111111-aaaaaa"
            run_main.mkdir(parents=True)
            evil_run.mkdir(parents=True)

            created_iso = "2026-12-05T12:00:00.000000+00:00"
            created_ms = int(datetime.fromisoformat(created_iso).timestamp() * 1000)

            evil_arg = evil_run / "java.args"
            evil_arg.write_text("--server.port=18180\n--awx.runtime.role=main\n", encoding="utf-8")
            sha = hashlib.sha256(evil_arg.read_bytes()).hexdigest()
            (g2 / "main.json").write_text(json.dumps({
                "pid": 1001, "created": created_iso, "role": "main", "port": 18180,
                "cwd": str(root), "argfile": str(evil_arg), "argHash": sha,
            }), encoding="utf-8")
            procs_sib = [{"pid": 1001, "ppid": 1, "name": "java.exe", "cmd": f"java.exe @{evil_arg}", "ms": created_ms}]
            r_sib = rlc.classify(18180, [1001], procs_sib, created_ms + 1000, runtime_root=root)
            self.assertEqual((r_sib["verdict"], r_sib["exitCode"]), ("UNKNOWN", 2))

            # Valid file inside root, BUT intermediate 'runs' directory has Windows junction/reparse bit (0x400)!
            good_arg = run_main / "java.args"
            good_arg.write_text("--server.port=18180\n--awx.runtime.role=main\n", encoding="utf-8")
            good_sha = hashlib.sha256(good_arg.read_bytes()).hexdigest()
            (g2 / "main.json").write_text(json.dumps({
                "pid": 1001, "created": created_iso, "role": "main", "port": 18180,
                "cwd": str(root), "argfile": str(good_arg), "argHash": good_sha,
            }), encoding="utf-8")
            procs_good = [{"pid": 1001, "ppid": 1, "name": "java.exe", "cmd": f"java.exe @{good_arg}", "ms": created_ms}]

            # Sanity: without reparse bit, passes as MAIN_LAUNCHER
            r_ok = rlc.classify(18180, [1001], procs_good, created_ms + 1000, runtime_root=root)
            self.assertEqual((r_ok["verdict"], r_ok["exitCode"]), ("MAIN_LAUNCHER", 0))

            # Genuine launch.ps1 dev/candidate workdir layout (@../java.args from runs/<id>/work) passes,
            # while @../../../evil/java.args traversal is rejected
            work_dir = run_main / "work"
            work_dir.mkdir(exist_ok=True)
            (g2 / "dev.json").write_text(json.dumps({
                "pid": 1002, "created": created_iso, "role": "dev", "port": 18190,
                "cwd": str(work_dir), "argfile": str(good_arg), "argHash": good_sha,
            }), encoding="utf-8")
            dev_arg_body = "--server.port=18190\n--awx.runtime.role=dev\n"
            dev_arg = run_main / "dev_run" / "java.args"
            (dev_arg.parent / "work").mkdir(parents=True, exist_ok=True)
            dev_arg.write_text(dev_arg_body, encoding="utf-8")
            (g2 / "dev.json").write_text(json.dumps({
                "pid": 1002, "created": created_iso, "role": "dev", "port": 18190,
                "cwd": str(dev_arg.parent / "work"), "argfile": str(dev_arg),
                "argHash": hashlib.sha256(dev_arg.read_bytes()).hexdigest(),
            }), encoding="utf-8")
            r_dev_work = rlc.classify(
                18190, [1002],
                [{"pid": 1002, "ppid": 1, "name": "java.exe", "cmd": "java.exe @../java.args", "ms": created_ms}],
                created_ms + 1000, runtime_root=root,
            )
            self.assertEqual((r_dev_work["verdict"], r_dev_work["exitCode"]), ("MAIN_LAUNCHER", 0))
            r_dev_escape = rlc.classify(
                18190, [1002],
                [{"pid": 1002, "ppid": 1, "name": "java.exe", "cmd": "java.exe @../../../java.args", "ms": created_ms}],
                created_ms + 1000, runtime_root=root,
            )
            self.assertEqual((r_dev_escape["verdict"], r_dev_escape["exitCode"]), ("UNKNOWN", 2))

            # Simulate Windows junction reparse point (FILE_ATTRIBUTE_REPARSE_POINT = 0x400) on runs dir
            real_lstat = os.lstat
            runs_target = os.path.normcase(str(g2 / "runs"))

            class _FakeReparseStat:
                def __init__(self, orig):
                    self.st_mode = orig.st_mode
                    self.st_size = orig.st_size
                    self.st_mtime_ns = orig.st_mtime_ns
                    self.st_file_attributes = getattr(orig, "st_file_attributes", 0) | 0x400

            def fake_lstat(p, *a, **kw):
                orig = real_lstat(p, *a, **kw)
                if os.path.normcase(str(p)).rstrip("\\/") == runs_target.rstrip("\\/"):
                    return _FakeReparseStat(orig)
                return orig

            with patch("os.lstat", side_effect=fake_lstat):
                r_junc = rlc.classify(18180, [1001], procs_good, created_ms + 1000, runtime_root=root)
            self.assertEqual((r_junc["verdict"], r_junc["exitCode"]), ("UNKNOWN", 2))

    def test_wp5_5_secret_redaction_canaries_and_benign_preservation(self):
        canaries = [
            ("--token CANARY_TOK_01", "CANARY_TOK_01"),
            ('--api-key "CANARY SPACE 02"', "CANARY SPACE 02"),
            ("--secret CANARY_SEC_03", "CANARY_SEC_03"),
            ("--password CANARY_PW_04", "CANARY_PW_04"),
            ("--client-secret CANARY_CS_05", "CANARY_CS_05"),
            ('-H "Authorization: Basic CANARY_BASIC_06"', "CANARY_BASIC_06"),
            ('-H "Authorization: Bearer CANARY_BEAR_07"', "CANARY_BEAR_07"),
            ("curl -u admin:CANARY_CURL_08 http://127.0.0.1", "CANARY_CURL_08"),
            ("https://svc:CANARY_URL_09@example.org/api", "CANARY_URL_09"),
            ("-Dspring.datasource.password=CANARY_JVM_10", "CANARY_JVM_10"),
        ]
        for raw, secret in canaries:
            masked = rlc.mask(f"java.exe {raw} --server.port=18180")
            self.assertNotIn(secret, masked, f"Leaked {secret!r} in {masked!r}")
            self.assertIn("--server.port=18180", masked)

        benign = [
            "--server.port=18180",
            "--token-budget 500",
            "--token-budget=500",
            "--monkey=banana",
            "--public-key=public.pem",
            "--user-requested",
        ]
        for safe_arg in benign:
            masked = rlc.mask(f"python worker.py {safe_arg}")
            self.assertEqual(masked, f"python worker.py {safe_arg}", f"False-positive masking on {safe_arg!r}: {masked!r}")

    def test_post_boot_desktop_dev_routes_to_manage_ensure_dev_and_manual_stop_latch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            g2_dir = root / "run" / "g2-runtime"
            g2_dir.mkdir(parents=True)
            manage_script = g2_dir / "manage.py"
            manage_script.write_text("# stub\n", encoding="utf-8")
            spec = next(s for s in pbr.default_specs() if s.recovery == "desktop-dev")
            argv, timeout_s, err = pbr.recovery_argv(spec, root)
            self.assertIsNone(err)
            self.assertEqual(argv[-2:], [str(manage_script), "ensure-dev"])

            # Verify manage.py DEV manual-stop latch contract
            mg = _load_manage_module()
            with patch.object(mg, "BASE", g2_dir):
                mg.set_dev_manual_stop(True, reason="operator-stop-dev")
                self.assertTrue(mg.dev_manual_stop_active())
                res = mg.ensure_dev(restart=False)
                self.assertTrue(res.get("manualStopped"))
                self.assertFalse(res.get("running", False))
                mg.set_dev_manual_stop(False, reason="explicit-resume")
                self.assertFalse(mg.dev_manual_stop_active())

    def test_python_worker_ctl_18182_protected_prevalidation_and_concurrent_restart_lock(self):
        self.assertIsNotNone(pwc.psutil)
        for port in (18182, 18191, 18192, 19950, 25080, 25083):
            with self.assertRaises(pwc.WorkerCtlError) as ctx:
                pwc.ensure_mutable_port(port)
            self.assertEqual(ctx.exception.reason, "protected-port")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tdir = Path(tmp)
            worker_py = tdir / "w.py"
            worker_py.write_text(
                "import json, os, sys\n"
                "from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer\n"
                "p, tag = int(sys.argv[1]), sys.argv[2]\n"
                "class H(BaseHTTPRequestHandler):\n"
                "    def do_GET(self):\n"
                "        b = json.dumps({'ok':True,'pid':os.getpid(),'tag':tag}).encode()\n"
                "        self.send_response(200); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)\n"
                "    def log_message(self, *a): pass\n"
                "ThreadingHTTPServer(('127.0.0.1', p), H).serve_forever()\n",
                encoding="utf-8",
            )
            with socket.socket() as s1, socket.socket() as s2:
                s1.bind(("127.0.0.1", 0))
                s2.bind(("127.0.0.1", 0))
                p_main, p_sib = s1.getsockname()[1], s2.getsockname()[1]

            w1 = pwc.start_worker([sys.executable, str(worker_py), str(p_main), "v1"], port=p_main, log_dir=tdir)
            wsib = pwc.start_worker([sys.executable, str(worker_py), str(p_sib), "sib"], port=p_sib, log_dir=tdir)
            try:
                old_pid = w1["identity"]["pid"]
                old_ct = w1["identity"]["create_time"]

                # Pre-validation MUST reject bad command BEFORE stopping live old_pid!
                with self.assertRaises(pwc.WorkerCtlError) as bad_cmd:
                    pwc.restart_worker(
                        p_main, ["cmd.exe", "/c", "echo", "nope"],
                        expected_pid=old_pid, expected_create_time=old_ct,
                        cmd_contains=(str(worker_py), "v1"), log_dir=tdir,
                    )
                self.assertEqual(bad_cmd.exception.reason, "not-python-command")
                self.assertEqual(pwc.port_owner_pid(p_main), old_pid)

                # Concurrent restart storm: exactly 1 succeeds, stale contender fails cleanly, sibling untouched!
                barrier = threading.Barrier(2)

                def contender(idx: int):
                    barrier.wait(timeout=5)
                    try:
                        r = pwc.restart_worker(
                            p_main, [sys.executable, str(worker_py), str(p_main), f"v2-{idx}"],
                            expected_pid=old_pid, expected_create_time=old_ct,
                            cmd_contains=(str(worker_py), "v1"), log_dir=tdir,
                        )
                        return ("ok", r["started"]["identity"]["pid"])
                    except pwc.WorkerCtlError as exc:
                        return ("err", exc.reason)

                with ThreadPoolExecutor(max_workers=2) as pool:
                    outcomes = list(pool.map(contender, (1, 2)))

                oks = [o for o in outcomes if o[0] == "ok"]
                errs = [o for o in outcomes if o[0] == "err"]
                self.assertEqual(len(oks), 1, outcomes)
                self.assertEqual(len(errs), 1, outcomes)
                self.assertEqual(pwc.port_owner_pid(p_sib), wsib["identity"]["pid"])
            finally:
                to_wait = []
                for p in (p_main, p_sib):
                    for pid in pwc.listener_pids(p):
                        try:
                            pr = pwc.psutil.Process(pid)
                            parent = pr.parent()
                            for ch in pr.children(recursive=True):
                                ch.kill()
                                to_wait.append(ch)
                            pr.kill()
                            to_wait.append(pr)
                            if parent and parent.pid != os.getpid() and "python" in (parent.name() or "").lower():
                                parent.kill()
                                to_wait.append(parent)
                        except Exception:
                            pass
                if to_wait:
                    pwc.psutil.wait_procs(to_wait, timeout=3)

    def test_sol05_b1_ancestor_junction_under_root_run_or_var_rejected(self):
        proc, bound_port, listen_pid = _spawn_listening_python()
        try:
            with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as ext_tmp:
                root = Path(tmp) / "lease-root"
                root.mkdir(parents=True)
                ext_g2 = Path(ext_tmp) / "g2-runtime"
                ext_g2.mkdir(parents=True)
                ident = apl.AgentPortLease(root).process_identity(listen_pid)
                self.assertIsNotNone(ident)
                forged_main = ext_g2 / "main.json"
                forged_main.write_text(json.dumps({
                    "role": "main",
                    "pid": listen_pid,
                    "port": bound_port,
                    "pidStart": ident["createTime"],
                    "exe": ident.get("exe") or sys.executable,
                }), encoding="utf-8")

                # Create real Windows directory junction at root/run -> ext_tmp (SOL-05 B1 reproduction)
                junc_run = root / "run"
                if os.name == "nt":
                    mk = subprocess.run(
                        ["cmd.exe", "/d", "/c", "mklink", "/J", str(junc_run), str(ext_tmp)],
                        capture_output=True, text=True, timeout=10, check=False,
                    )
                    self.assertEqual(mk.returncode, 0, mk.stdout + mk.stderr)
                else:
                    os.symlink(ext_tmp, junc_run)

                try:
                    tool = apl.AgentPortLease(root)
                    res_b1 = tool.register_bound(
                        "agy", "s1", bound_port, listen_pid,
                        launch_receipt=str(junc_run / "g2-runtime" / "main.json"),
                    )
                    self.assertFalse(res_b1["ok"], res_b1)
                    self.assertEqual(res_b1["cause"], "receipt-untrusted")
                    self.assertEqual(tool.list_leases(), [])
                finally:
                    if os.name == "nt" and junc_run.exists():
                        subprocess.run(["cmd.exe", "/d", "/c", "rmdir", str(junc_run)], capture_output=True, check=False)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)

    def test_sol05_b2_ipv6_nonzero_exit_marks_listener_snapshot_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            tool = apl.AgentPortLease(tmp)
            if os.name == "nt":
                tcp4_ok = subprocess.CompletedProcess(
                    ["netstat"], 0, b"  TCP    127.0.0.1:25991   0.0.0.0:0   LISTENING   12345\n"
                )
                tcp6_fail = subprocess.CompletedProcess(["netstat"], 1, b"")
                with patch.object(apl.subprocess, "run", side_effect=[tcp4_ok, tcp6_fail]):
                    complete, pids = tool._inspect_listeners(25991)
                self.assertFalse(complete)
                self.assertEqual(pids, [12345])
            else:
                complete, pids = tool._inspect_listeners(25991)
                self.assertTrue(complete)

    def test_sol05_b3_start_popen_oserror_does_not_overwrite_newer_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tool = apl.AgentPortLease(tmp)
            tool.port_bindable = lambda p: True
            tool.listen_owners = lambda p: []
            acq = tool.acquire("agy", "s1", port=25160, logical_service="b3-svc")
            lid = acq["lease"]["leaseId"]
            gen1 = acq["lease"]["generation"]

            def advance_gen_then_oserror(*args, **kwargs):
                doc = tool.load_lease(lid)
                doc["generation"] = gen1 + 1
                doc["state"] = "running"
                doc["pid"] = 55555
                tool.save_lease(doc)
                raise OSError("spawn failed")

            with patch.object(apl.subprocess, "Popen", side_effect=advance_gen_then_oserror):
                res = tool.start("agy", "s1", lid, ["nonexistent-cmd"], expected_generation=gen1)
            self.assertFalse(res["ok"])
            self.assertEqual(res["cause"], "stale-generation")
            after = tool.load_lease(lid)
            self.assertEqual(after["generation"], gen1 + 1)
            self.assertEqual(after["state"], "running")
            self.assertEqual(after["pid"], 55555)

    def test_sol05_wp5_3_occupied_external_populated_in_seven_state_inspector(self):
        with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_INET, socket.SOCK_STREAM) as ext_sock:
            ext_sock.bind(("127.0.0.1", 0))
            ext_sock.listen(1)
            busy_port = int(ext_sock.getsockname()[1])
            root = Path(tmp)
            lease_tool = apl.AgentPortLease(root)
            lease_tool.port_bindable = lambda p: True
            lease_tool.listen_owners = lambda p: []
            rel_acq = lease_tool.acquire("agy", "u-rel", port=busy_port)
            lease_tool.release("agy", "u-rel", rel_acq["lease"]["leaseId"])

            alloc = msa.MultiAgentSandboxAllocator(
                store=root / "var" / "multiagent-sandbox",
                worktree_root=root / "wt",
                central_store=None,
                ephemeral_start=busy_port,
                ephemeral_end=busy_port,
                probe_system=True,
            )
            diag = alloc.inspect_lease_store()
            self.assertEqual(len(diag["byState"]["occupied_external"]), 1)
            self.assertEqual(diag["byState"]["occupied_external"][0]["port"], busy_port)
            self.assertEqual(diag["byState"]["released_clean"], [])


if __name__ == "__main__":
    unittest.main()
