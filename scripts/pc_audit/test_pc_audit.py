# -*- coding: utf-8 -*-
"""pc_audit 단위 테스트 — unittest, stdlib만. 실행: python -B scripts/pc_audit/test_pc_audit.py"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from datetime import timedelta

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))

import audit  # noqa: E402
import janitor  # noqa: E402
import pca_common as pc  # noqa: E402


def _snap(**kw):
    base = {"probes": {}, "listeners": [], "processes": [], "editLeases": [],
            "ledgerScan": [], "recentWrites": [], "portLeases": {"ok": True, "leases": []},
            "disk": {"freeGB": 500}, "varDebug": {"bytes": 1000},
            "grokBot": {"total": 1, "mainPids": [1], "conns": 1},
            "mouseNudge": {"units": 1}, "liveTest": {"exists": False}}
    base.update(kw)
    return base


def _rules():
    return pc.read_json(os.path.join(ROOT, "configs", "pc_audit", "rules.json"))


class TestRules(unittest.TestCase):
    def test_shipped_rules_at_least_8(self):
        rules = _rules()
        self.assertGreaterEqual(len(rules["rules"]), 8)
        for r in rules["rules"]:
            self.assertIn(r["check"], audit.CHECKS, r["id"])

    def test_port_listen_no_lease(self):
        snap = _snap(listeners=[{"port": 18192, "pid": 9}],
                     portLeases={"ok": True, "leases": [{"port": 18192, "state": "released"}]})
        ev = audit.chk_port_listen_no_lease(snap, None, {"range": [18190, 18199]}, {})
        self.assertIsNotNone(ev)
        # lease active면 무시
        snap["portLeases"]["leases"] = [{"port": 18192, "state": "acquired"}]
        self.assertIsNone(audit.chk_port_listen_no_lease(snap, None, {"range": [18190, 18199]}, {}))

    def test_live_test_stale(self):
        past = (pc.now_kst() - timedelta(hours=1)).isoformat(timespec="seconds")
        snap = _snap(liveTest={"exists": True, "data": {"untilKst": past, "owner": "t1"}})
        self.assertIsNotNone(audit.chk_live_test_stale(snap, None, {}, {}))
        fut = (pc.now_kst() + timedelta(hours=1)).isoformat(timespec="seconds")
        snap2 = _snap(liveTest={"exists": True, "data": {"untilKst": fut}})
        self.assertIsNone(audit.chk_live_test_stale(snap2, None, {}, {}))

    def test_status_ledger_mismatch(self):
        snap = _snap(ledgerScan=[{"task": "t", "journalStatus": "in_progress", "statusVerdict": "closed"},
                                 {"task": "ok", "journalStatus": "in_progress", "statusVerdict": "open"}])
        ev = audit.chk_status_ledger_mismatch(snap, None, {}, {})
        self.assertEqual(len(ev["tasks"]), 1)
        self.assertEqual(ev["tasks"][0]["task"], "t")

    def test_dual_write_churn(self):
        prev = _snap(recentWrites=[{"path": "var\\debug\\a.log", "sha256": "aaa"}])
        cur = _snap(recentWrites=[{"path": "var\\debug\\a.log", "sha256": "bbb"},
                                  {"path": "var\\debug\\b.log", "sha256": "ccc"}])
        ev = audit.chk_dual_write(cur, prev, {}, {})
        self.assertEqual(ev["files"], ["var\\debug\\a.log"])
        same = _snap(recentWrites=[{"path": "var\\debug\\a.log", "sha256": "aaa"}])
        self.assertIsNone(audit.chk_dual_write(same, prev, {}, {}))

    def test_hold_3x(self):
        hist = {"main_down": {"count": 2}, "x": {"count": 1}}
        ctx = {"history": hist, "preIssues": [{"id": "main_down"}, {"id": "x"}]}
        ev = audit.chk_hold_3x(_snap(), None, {"count": 2}, ctx)
        self.assertEqual(ev["issueIds"], ["main_down"])

    def test_main_down_and_pid_change(self):
        snap = _snap(probes={"main18180": {"status": None, "err": "refused"}},
                     listeners=[{"port": 18180, "pid": 55}])
        ev = audit.chk_main_down(snap, _snap(probes={"main18180": {"status": 200}}), {}, {})
        self.assertIsNotNone(ev)
        prev = _snap(listeners=[{"port": 18180, "pid": 44}])
        self.assertIsNotNone(audit.chk_main_pid_changed(snap, prev, {}, {}))
        # 계속 down이면 severity 경감
        ev2 = audit.chk_main_down(snap, _snap(probes={"main18180": {"status": None}}),
                                  {"continuingSeverity": "warn"}, {})
        self.assertNotIn("_severity", ev2)  # OPT-20261101 confirmed -> rule severity

    def test_evaluate_rules_engine(self):
        rules = {"rules": [{"id": "r1", "check": "grok_absent", "severity": "info", "desc": "d"}]}
        issues = audit.evaluate_rules(_snap(grokBot={"total": 0}), None, rules, {})
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["id"], "r1")

    def test_autowatch_line_format(self):
        snap = _snap(probes={"main18180": {"status": 200}, "guestNovaLocal": {"status": 404},
                             "guestNovaPublic": {"status": 404}},
                     listeners=[{"port": 18180, "pid": 32036}])
        line = audit.build_autowatch_line(snap, [], "DEMO1PcAudit")
        self.assertIn("18180=200 pid=32036", line)
        self.assertIn("auto(sched:DEMO1PcAudit)", line)
        self.assertTrue(line.startswith("- "))


class TestNeverList(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pcj-never-")

    def test_never_hardcoded(self):
        cases = [
            (os.path.join(self.tmp, ".env"), True),
            (os.path.join(self.tmp, "db", "lms.mv.db"), True),
            (os.path.join(self.tmp, "var", "meta-display-db", "x.bin"), True),
            (os.path.join(self.tmp, "main", "java", "A.java"), True),
            (os.path.join(self.tmp, "scripts", "a.py"), True),
            (os.path.join(self.tmp, "var", "live-test", "active.json"), True),
            (os.path.join(self.tmp, "var", "debug", "old.log"), False),
            (r"C:\Users\nninn\Downloads\PASTE_DEVIN_x.txt", True),
            (r"C:\Users\nninn\Downloads\movie.mp4", False),
        ]
        for path, expected in cases:
            with self.subTest(path=path):
                self.assertEqual(janitor.is_never(path, self.tmp), expected)

    def test_never_not_config_overridable(self):
        """config neverExtra는 추가만 가능 — 해제 불가. 코드 NEVER 목록은 항상 적용."""
        extra = ["*.safe"]
        self.assertTrue(janitor.is_never(os.path.join(self.tmp, ".env.prod"), self.tmp, extra=extra))
        self.assertFalse(janitor.is_never(os.path.join(self.tmp, "var", "debug", "x.safe"), self.tmp, extra=[]))
        self.assertTrue(janitor.is_never(os.path.join(self.tmp, "var", "debug", "x.safe"), self.tmp, extra=extra))

    def test_never_open_lease_target(self):
        lt = {"var/debug/leased-dir"}
        self.assertTrue(janitor.is_never(os.path.join(self.tmp, "var", "debug", "leased-dir", "f.log"),
                                        self.tmp, lease_targets=lt))


class TestJanitor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pcj-run-")
        os.makedirs(os.path.join(self.tmp, "configs", "pc_audit"), exist_ok=True)
        os.makedirs(os.path.join(self.tmp, "var", "debug"), exist_ok=True)
        self.policy = {"archiveRoot": os.path.join(self.tmp, "archive"),
                       "classes": [{"id": "var-debug", "path": "var/debug",
                                    "retentionDays": 7, "mode": "files"}]}
        pc.write_json(os.path.join(self.tmp, "configs", "pc_audit", "janitor_policy.json"), self.policy)
        self.old = os.path.join(self.tmp, "var", "debug", "old.log")
        with open(self.old, "w") as f:
            f.write("old-bytes")
        old_t = time.time() - 10 * 86400
        os.utime(self.old, (old_t, old_t))
        self.new = os.path.join(self.tmp, "var", "debug", "new.log")
        with open(self.new, "w") as f:
            f.write("fresh")

    def test_dry_run_moves_nothing(self):
        res = janitor.run_janitor(self.tmp, force_dry=True)
        self.assertTrue(res["dry"])
        self.assertTrue(os.path.exists(self.old), "dry-run이 파일을 옮기면 안 됨")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "archive")))
        self.assertTrue(os.path.exists(res["report"]))
        self.assertGreater(res["candidateMB"], -1)

    def test_real_gate_requires_flag_and_age(self):
        ok, gate = janitor.gate_real_mode(self.tmp, os.path.join(self.tmp, "var", "pc-audit"))
        self.assertFalse(ok)
        self.assertFalse(gate["flagFile"])
        # 플래그만 있어도 install-meta 없으면 불가
        out_dir = os.path.join(self.tmp, "var", "pc-audit")
        pc.write_text(os.path.join(out_dir, janitor.REAL_FLAG), "ok")
        ok, gate = janitor.gate_real_mode(self.tmp, out_dir)
        self.assertFalse(ok)
        self.assertFalse(gate["ageOk"])
        # 4일 전 설치 + 플래그 → 실제 모드 허용
        meta = {"installedAt": (pc.now_kst() - timedelta(days=4)).isoformat(timespec="seconds")}
        pc.write_json(os.path.join(out_dir, "install-meta.json"), meta)
        ok, gate = janitor.gate_real_mode(self.tmp, out_dir)
        self.assertTrue(ok)

    def test_archive_restore_roundtrip_sha256(self):
        items = [{"path": self.old, "size": os.stat(self.old).st_size,
                  "mtime": os.stat(self.old).st_mtime}]
        zip_path, man_path, rst = janitor.archive_items(self.tmp, "var-debug", items,
                                                        os.path.join(self.tmp, "archive"), "t1")
        man = pc.read_json(man_path)
        orig_sha = pc.sha256_file(self.old)
        self.assertEqual(man["entries"][0]["sha256"], orig_sha)
        janitor._remove_items(items)
        self.assertFalse(os.path.exists(self.old))
        # restore.ps1 실제 실행 — sha256 왕복 검증
        r = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-File", rst, "-DestRoot", self.tmp],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        self.assertIn("RESTORE_OK", r.stdout)
        self.assertEqual(pc.sha256_file(self.old), orig_sha)
        with zipfile.ZipFile(zip_path) as z:
            self.assertIn(os.path.relpath(self.old, self.tmp).replace("\\", "/"), z.namelist())


class TestMutex(unittest.TestCase):
    def test_mutex_second_instance_skips(self):
        mtx = pc.Mutex(pc.MUTEX_AUDIT)
        self.assertTrue(mtx.acquire())
        try:
            r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "audit.py"),
                                "--root", self._tmp(), "--digest-only"],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, pc.MUTEX_EXIT)
            self.assertIn("MUTEX_SKIP", r.stdout)
        finally:
            mtx.release()

    def _tmp(self):
        d = os.path.join(tempfile.gettempdir(), "pcj-mutex-root")
        os.makedirs(d, exist_ok=True)
        return d

    def test_mutex_release_allows_next(self):
        m1 = pc.Mutex("Global\\DEMO1PcAuditTest")
        m1.acquire()
        m1.release()
        m2 = pc.Mutex("Global\\DEMO1PcAuditTest")
        self.assertTrue(m2.acquire())
        m2.release()


class TestSessionStale(unittest.TestCase):
    def test_predicate_unit(self):
        old = pc.now_kst() - timedelta(hours=5)
        self.assertTrue(pc.session_stale(has_status=False, last_event=old,
                                         has_live_lease=False, hours=3)["stale"])
        fresh = pc.now_kst() - timedelta(minutes=30)
        self.assertFalse(pc.session_stale(has_status=False, last_event=fresh,
                                          has_live_lease=False, hours=3)["stale"])
        self.assertFalse(pc.session_stale(has_status=True, last_event=old,
                                          has_live_lease=False, hours=3)["stale"])
        self.assertFalse(pc.session_stale(has_status=False, last_event=old,
                                          has_live_lease=True, hours=3)["stale"])

    def test_chk_session_stale_snap(self):
        old = (pc.now_kst() - timedelta(hours=6)).strftime("%Y-%m-%d %H:%M:%S")
        snap = _snap(ledgerScan=[{"task": "dead-x", "journalStatus": "in_progress",
                                  "journalMtime": old, "statusVerdict": None}],
                     editLeases=[{"topic": "other-live", "status": "active"}])
        ev = audit.chk_session_stale(snap, None, {"hours": 3}, {})
        self.assertIsNotNone(ev)
        self.assertEqual(ev["tasks"][0]["task"], "dead-x")
        # live lease on the task -> not stale
        snap["editLeases"] = [{"topic": "dead-x", "status": "active"}]
        self.assertIsNone(audit.chk_session_stale(snap, None, {"hours": 3}, {}))
        # STATUS verdict present -> not stale
        snap["editLeases"] = []
        snap["ledgerScan"][0]["statusVerdict"] = "closed"
        self.assertIsNone(audit.chk_session_stale(snap, None, {"hours": 3}, {}))


class TestCollectJsonE2E(unittest.TestCase):
    def test_collect_json_injection(self):
        tmp = tempfile.mkdtemp(prefix="pca-e2e-")
        os.makedirs(os.path.join(tmp, "configs", "pc_audit"), exist_ok=True)
        pc.write_json(os.path.join(tmp, "configs", "pc_audit", "rules.json"),
                      {"rules": [{"id": "grok_absent", "check": "grok_absent",
                                  "severity": "info", "desc": "grok 없음"}]})
        snap = os.path.join(tmp, "snap.json")
        pc.write_json(snap, _snap(grokBot={"total": 0}))
        r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "audit.py"),
                            "--root", tmp, "--collect-json", snap],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        latest = pc.read_json(os.path.join(tmp, "var", "pc-audit", "latest.json"))
        self.assertEqual(latest["issues"][0]["id"], "grok_absent")
        self.assertIn("auto(sched:", latest["autowatchLine"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
