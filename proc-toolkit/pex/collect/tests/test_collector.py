"""pex collect contract tests - fixture-only plus fake-psutil injection.

Never kills/suspends processes; never reads secrets; writes stay under tests/.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import time
import types
import unittest
from unittest import mock

LANE = Path(__file__).resolve().parents[1]
PEX = LANE.parent
FIXTURES = PEX / "_contract" / "fixtures"
SPEC = importlib.util.spec_from_file_location("pex_collector", LANE / "collector.py")
collector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collector)


def _sha12(argv):
    return hashlib.sha1("\x00".join(argv).encode("utf-8", "replace")).hexdigest()[:12]


def _proc(pid, ppid, name, cmdline, create=1762680000.0, exc=None, cpu=1.5,
          username="H\\u", status="running", rss=100 * 1024 * 1024):
    info = {"pid": pid, "ppid": ppid, "name": name, "exe": "C:\\bin\\" + name,
            "cmdline": cmdline, "create_time": create, "username": username,
            "status": status, "memory_info": types.SimpleNamespace(rss=rss),
            "num_threads": 8, "num_handles": 200}
    return _FakeProc(info, exc=exc, cpu=cpu)


class _FakeProc:
    def __init__(self, info, exc=None, cpu=0.0):
        self._info, self._exc, self._cpu = info, exc, cpu
        self.pid = info.get("pid")

    def _gate(self):
        if self._exc:
            raise self._exc

    @property
    def info(self):
        self._gate()
        return self._info

    def as_dict(self, attrs=None):
        self._gate()
        return self._info

    def name(self):
        self._gate()
        return self._info.get("name")

    def cpu_percent(self, interval=None):
        self._gate()
        return self._cpu


def _exc_pair():
    return (type("AccessDenied", (Exception,), {}),
            type("NoSuchProcess", (Exception,), {}))


def _fake_module(procs, conns=None, ad=None, nsp=None):
    ad = ad or type("AccessDenied", (Exception,), {})
    nsp = nsp or type("NoSuchProcess", (Exception,), {})
    fake = types.SimpleNamespace(AccessDenied=ad, NoSuchProcess=nsp)
    fake.process_iter = lambda attrs=None: iter(procs)
    fake.net_connections = lambda kind="inet": list(conns or [])
    return fake, ad, nsp


def _conn(pid, lport, state="LISTEN", proto=1, rport=None):
    sock_stream = __import__("socket").SOCK_STREAM
    laddr = types.SimpleNamespace(ip="127.0.0.1", port=lport)
    raddr = types.SimpleNamespace(ip="127.0.0.1", port=rport) if rport else ()
    return types.SimpleNamespace(pid=pid, type=sock_stream if proto == 1 else 2,
                                 laddr=laddr, raddr=raddr, status=state)


class FixtureValidateTests(unittest.TestCase):
    def test_snap_a_and_b_validate_clean(self):
        for name in ("snap_a.json", "snap_b.json"):
            snap = collector.load(FIXTURES / name)
            self.assertEqual(collector.validate(snap), [], name)

    def test_series_fixtures_validate_clean(self):
        for f in sorted((FIXTURES / "series").glob("s*.json")):
            self.assertEqual(collector.validate(collector.load(f)), [], f.name)

    def test_malformed_fixture_schema_errors_no_traceback(self):
        snap = collector.load(FIXTURES / "malformed.json")
        errs = collector.validate(snap)
        self.assertTrue(errs)
        self.assertTrue(all(isinstance(e, str) for e in errs))

    def test_malformed_dict_and_non_dict(self):
        self.assertTrue(collector.validate({"schema": "pex.snapshot/1",
                                            "procs": [{"pid": "x"}]}))
        self.assertTrue(collector.validate("not a snapshot"))
        self.assertTrue(collector.validate(None))

    def test_tampered_cmd_hash_flagged(self):
        snap = collector.load(FIXTURES / "snap_a.json")
        snap["procs"][0]["cmdline"] = ["echo", "hi"]
        self.assertTrue(any("cmd_hash" in e for e in collector.validate(snap)))


class FakePsutilCollectTests(unittest.TestCase):
    def test_collect_fake_produces_valid_snapshot(self):
        ad = None
        procs = [
            _proc(4, 0, "System", [], create=1762591800.0),
            _proc(200, 100, "pwsh.exe", ["pwsh", "-NoLogo"]),
            _proc(300, 200, "java.exe",
                  ["java", "-jar", "app.jar", "--api-key=sekrit-value"]),
            _proc(310, 200, "node.exe", ["node", "vite.js"]),
        ]
        fake, ad, nsp = _fake_module(procs, conns=[_conn(300, 18180)])
        with mock.patch.object(collector, "psutil", fake), \
                mock.patch.object(collector.time, "sleep", lambda s: None):
            snap = collector.collect(scope="all", timeout_ms=5000)
        self.assertEqual(collector.validate(snap), [])
        self.assertEqual(snap["meta"]["collector"], "psutil")
        by_pid = {p["pid"]: p for p in snap["procs"]}
        java = by_pid[300]
        self.assertEqual(java["uid"], "300@1762680000")
        self.assertEqual(java["cmd_hash"], _sha12(java["cmdline"]))
        self.assertEqual(java["key"], "java.exe|" + java["cmd_hash"])
        self.assertIn("--api-key=***", java["cmdline"])
        self.assertNotIn("sekrit-value", json.dumps(snap))
        self.assertEqual(java["cpu_pct"], 1.5)
        self.assertEqual(java["rss_mb"], 100.0)
        self.assertEqual(snap["meta"]["count"], 4)
        self.assertEqual(snap["conns"][0]["lport"], 18180)

    def test_dev_scope_keeps_descendants_drops_unrelated(self):
        procs = [
            _proc(4, 0, "System", []),
            _proc(100, 4, "explorer.exe", ["explorer.exe"]),
            _proc(200, 100, "pwsh.exe", ["pwsh"]),
            _proc(300, 200, "java.exe", ["java", "x"]),
            _proc(310, 300, "child.exe", ["child"]),      # grandchild of pwsh
            _proc(400, 4, "svchost.exe", ["svchost"]),    # unrelated
            _proc(500, 9000, "devin.exe", ["devin"]),     # dev root w/ absent parent
        ]
        fake, _a, _n = _fake_module(procs)
        with mock.patch.object(collector, "psutil", fake), \
                mock.patch.object(collector.time, "sleep", lambda s: None):
            snap = collector.collect(scope="dev", timeout_ms=5000, with_conns=False)
        self.assertEqual(collector.validate(snap), [])
        pids = {p["pid"] for p in snap["procs"]}
        self.assertNotIn(400, pids)          # unrelated dropped
        self.assertIn(310, pids)             # descendant of dev kept
        self.assertIn(200, pids)             # dev kept
        self.assertIn(100, pids)             # ancestor of dev kept
        self.assertIn(500, pids)
        self.assertEqual(snap["meta"]["scope"], "dev")
        self.assertEqual(snap["meta"]["count"], len(pids))

    def test_access_denied_one_permission_error_snapshot_valid(self):
        ad, _n = _exc_pair()
        fake, _a, _n = _fake_module([
            _proc(300, 200, "java.exe", ["java"]),
            _proc(400, 4, "locked.exe", [], exc=ad("denied")),
        ], ad=ad)
        with mock.patch.object(collector, "psutil", fake), \
                mock.patch.object(collector.time, "sleep", lambda s: None):
            snap = collector.collect(scope="all", timeout_ms=5000, with_conns=False)
        self.assertEqual(collector.validate(snap), [])
        perm = [e for e in snap["errors"] if e["error_class"] == "permission"]
        self.assertEqual(len(perm), 1)
        self.assertIn("1", perm[0]["detail"])
        self.assertIn(400, {p["pid"] for p in snap["procs"]})

    def test_no_such_process_skipped(self):
        _a, nsp = _exc_pair()
        fake, _a, _n = _fake_module([
            _proc(300, 200, "java.exe", ["java"]),
            _proc(400, 4, "gone.exe", [], exc=nsp("gone")),
        ], nsp=nsp)
        with mock.patch.object(collector, "psutil", fake), \
                mock.patch.object(collector.time, "sleep", lambda s: None):
            snap = collector.collect(scope="all", timeout_ms=5000, with_conns=False)
        self.assertEqual(collector.validate(snap), [])
        self.assertNotIn(400, {p["pid"] for p in snap["procs"]})

    def test_timeout_produces_partial_with_timeout_error(self):
        errs = []
        perm = {"pids": set(), "anon": 0}
        fake, _a, _n = _fake_module([_proc(300, 200, "java.exe", ["java"])])
        with mock.patch.object(collector, "psutil", fake):
            procs = collector._collect_psutil(errs, time.monotonic() - 1.0, perm)
        self.assertEqual(procs, [])
        self.assertTrue(any(e["error_class"] == "timeout" for e in errs))

    def test_scope_dev_filters_conns_to_kept_pids(self):
        procs = [
            _proc(200, 100, "pwsh.exe", ["pwsh"]),
            _proc(400, 4, "svchost.exe", ["svchost"]),
        ]
        fake, _a, _n = _fake_module(procs, conns=[_conn(200, 5173), _conn(400, 135)])
        with mock.patch.object(collector, "psutil", fake), \
                mock.patch.object(collector.time, "sleep", lambda s: None):
            snap = collector.collect(scope="dev", timeout_ms=5000)
        self.assertEqual(collector.validate(snap), [])
        self.assertEqual([c["pid"] for c in snap["conns"]], [200])


class HelperAndCliTests(unittest.TestCase):
    def test_addr_and_split_ep(self):
        self.assertEqual(collector._addr(("10.0.0.1", 80)), ("10.0.0.1", 80))
        self.assertEqual(collector._split_ep("0.0.0.0:135"), ("0.0.0.0", 135))
        self.assertEqual(collector._split_ep("*:*"), (None, None))
        self.assertEqual(collector._split_ep("[::]:8080"), ("[::]", 8080))

    def test_local_redactor_masks_secrets(self):
        out = collector._local_redact_cmdline(
            ["app", "--token", "abc123", "--api-key=k9", "-pSecret", "Bearer",
             "tok_live", "sk-abcdefghij", "https://u:p@h/x", "plain"])
        joined = " ".join(out)
        for secret in ("abc123", "k9", "Secret", "tok_live", "sk-abcdefghij", "u:p@"):
            self.assertNotIn(secret, joined)

    def test_cli_help_exit_0(self):
        run = subprocess.run([sys.executable, "-B", str(LANE / "collector.py"), "--help"],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("--scope", run.stdout)

    def test_cli_fixture_mode(self):
        run_ok = subprocess.run(
            [sys.executable, "-B", str(LANE / "collector.py"),
             "--fixture", str(FIXTURES / "snap_a.json")],
            capture_output=True, text=True, timeout=30, cwd=PEX)
        self.assertEqual(run_ok.returncode, 0, run_ok.stderr)
        snap = json.loads(run_ok.stdout)
        self.assertEqual(snap["schema"], "pex.snapshot/1")
        run_bad = subprocess.run(
            [sys.executable, "-B", str(LANE / "collector.py"),
             "--fixture", str(FIXTURES / "malformed.json")],
            capture_output=True, text=True, timeout=30, cwd=PEX)
        self.assertEqual(run_bad.returncode, 2)


if __name__ == "__main__":
    unittest.main()
