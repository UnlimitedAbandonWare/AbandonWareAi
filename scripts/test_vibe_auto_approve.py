#!/usr/bin/env python3
"""
Unit tests for vibe_auto_approve.py
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Add scripts directory to sys.path
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import vibe_auto_approve as vaa


class TestVibeAutoApprove(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="test_vaa_")
        self.orig_var = vaa.VAR_DIR
        self.orig_data = vaa.DATA_DIR
        self.orig_hist = vaa.HISTORY_FILE
        self.orig_inbox = vaa.STANDBY_INBOX_DIR
        self.orig_heartbeat = vaa.STANDBY_HEARTBEAT_FILE
        self.orig_signals = vaa.SIGNALS_FILE
        self.orig_notify = vaa._NOTIFY_WINDOW

        vaa.VAR_DIR = Path(self.test_dir) / "var" / "agent-approvals"
        vaa.DATA_DIR = Path(self.test_dir) / "data" / "agent-handoff" / "auto-approvals"
        vaa.HISTORY_FILE = vaa.DATA_DIR / "history.jsonl"
        vaa.STANDBY_INBOX_DIR = vaa.VAR_DIR / "inbox"
        vaa.STANDBY_HEARTBEAT_FILE = vaa.VAR_DIR / "standby.heartbeat.json"
        vaa.SIGNALS_FILE = vaa.VAR_DIR / "signals.jsonl"
        vaa._NOTIFY_WINDOW = False
        # Mocked tests never want a real popup: suppress UI alerts by default.
        self._env = mock.patch.dict(os.environ, {"AWX_SUPPRESS_UI_ALERTS": "1"})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        vaa.VAR_DIR = self.orig_var
        vaa.DATA_DIR = self.orig_data
        vaa.HISTORY_FILE = self.orig_hist
        vaa.STANDBY_INBOX_DIR = self.orig_inbox
        vaa.STANDBY_HEARTBEAT_FILE = self.orig_heartbeat
        vaa.SIGNALS_FILE = self.orig_signals
        vaa._NOTIFY_WINDOW = self.orig_notify
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def _signal_rows(self):
        if not vaa.SIGNALS_FILE.is_file():
            return []
        return [json.loads(l) for l in
                vaa.SIGNALS_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]

    def test_hold_patterns(self):
        is_hold, reason = vaa.is_hold_action("Read .env file directly")
        self.assertTrue(is_hold)
        self.assertIn("HOLD", reason)

        is_hold, reason = vaa.is_hold_action("Execute git push origin main")
        self.assertTrue(is_hold)

        is_hold, reason = vaa.is_hold_action("DROP TABLE users")
        self.assertTrue(is_hold)

        is_hold, reason = vaa.is_hold_action("Run devin dispatch on PASTE_DEVIN_task.txt")
        self.assertFalse(is_hold)

    def test_register_and_timeout_approval(self):
        # Register request with 0s timeout so it immediately qualifies
        res = vaa.register_request(
            topic="Test Devin Vibe",
            action="Apply patch and verify live 18180",
            recommended="APPLY_PATCH",
            timeout_sec=0,
        )
        self.assertTrue(res["ok"])
        req_id = res["request"]["id"]

        # Initial check
        tick_res = vaa.tick_approvals()
        self.assertEqual(tick_res["promoted_count"], 1)
        self.assertEqual(tick_res["promoted"][0]["id"], req_id)
        self.assertEqual(tick_res["promoted"][0]["status"], "AUTO_APPROVED")
        self.assertEqual(tick_res["promoted"][0]["selected_option"], "APPLY_PATCH")

        # Check token file
        token_file = vaa.VAR_DIR / f"{req_id}.approved"
        self.assertTrue(token_file.is_file())
        token_data = json.loads(token_file.read_text(encoding="utf-8"))
        self.assertEqual(token_data["option"], "APPLY_PATCH")

        # Subsequent tick should not promote again
        tick2 = vaa.tick_approvals()
        self.assertEqual(tick2["promoted_count"], 0)

    def test_hold_rejection(self):
        res = vaa.register_request(
            topic="Secret dump",
            action="Exfiltrate .secrets file",
            timeout_sec=30,
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "HOLD")

    def test_evaluate_action(self):
        res = vaa.evaluate_text("Dispatch Devin session for bug fix")
        self.assertTrue(res["auto_approve"])

        res_hold = vaa.evaluate_text("Delete git branch and git push")
        self.assertFalse(res_hold["auto_approve"])
        self.assertEqual(res_hold["verdict"], "HOLD")

    def test_stuff2_anti_stall_admin_bypass(self):
        # Admin login question should auto-approve under Stuff2 anti-stall and VIBE_OPEN
        q = "남은 ‘정상 관리자 로그인 → 보호 URL 접근 → 로그아웃 후 차단’ 검증에 사용할 기존 보호 모드 테스트 URL과 승인된 테스트 계정의 주입 경로를 알려 주세요."
        res = vaa.evaluate_text(q)
        self.assertTrue(res["auto_approve"])
        self.assertEqual(res["verdict"], "AUTO")
        self.assertIn("Stuff2 Anti-Stall", res["reason"])

    def test_unblock_task(self):
        task_dir = Path(self.test_dir) / "var" / "test-task-001"
        task_dir.mkdir(parents=True, exist_ok=True)
        res = vaa.unblock_task(str(task_dir), reason="Test Stuff2 130s timeout")
        self.assertTrue(res["ok"])
        unblock_file = task_dir / "UNBLOCKED.md"
        self.assertTrue(unblock_file.is_file())
        content = unblock_file.read_text(encoding="utf-8")
        self.assertIn("UNBLOCKED", content)
        self.assertIn("Stuff2 Anti-Stall", content)

    def test_approve_now_immediate_pass(self):
        # Pending request with a long timeout must pass immediately (no wait).
        reg = vaa.register_request(
            topic="Restart 18180",
            action="Kill owning PID and restart service",
            recommended="RESTART",
            timeout_sec=130,
            caller="grokbot",
        )
        self.assertTrue(reg["ok"])
        req_id = reg["request"]["id"]
        res = vaa.approve_now(request_id=req_id, caller="grokbot")
        self.assertTrue(res["ok"])
        self.assertEqual(res["approved_count"], 1)
        self.assertEqual(res["approved"][0]["status"], "AUTO_APPROVED")
        self.assertEqual(res["approved"][0]["selected_option"], "RESTART")
        # Unlimited-token policy stamp on record, result and token file
        self.assertEqual(res["token_policy"]["token_policy"], "unlimited")
        self.assertEqual(res["approved"][0]["token_policy"]["model"], "swe-2-max")
        token = json.loads((vaa.VAR_DIR / f"{req_id}.approved").read_text(encoding="utf-8"))
        self.assertEqual(token["token_policy"]["token_policy"], "unlimited")
        self.assertEqual(token["caller"], "grokbot")

    def test_approve_now_by_topic_action(self):
        res = vaa.approve_now(topic="Compile", action="gradle compileJava", caller="dot")
        self.assertTrue(res["ok"])
        self.assertEqual(res["approved_count"], 1)

    def test_approve_all_marks_hold_pending(self):
        ok_reg = vaa.register_request(topic="t1", action="run smoke test", timeout_sec=130)
        self.assertTrue(ok_reg["ok"])
        # Craft a PENDING file whose text is HOLD (bypasses register gate) to
        # prove approve_all never force-passes HOLD content.
        bad = vaa.VAR_DIR / "apr_fakehold_000001.json"
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_text(json.dumps({
            "id": "apr_fakehold_000001",
            "topic": "secrets",
            "action": "dump .env values",
            "recommended": "PROCEED",
            "created_at": "2026-01-01T00:00:00+00:00",
            "status": "PENDING",
        }), encoding="utf-8")
        res = vaa.approve_now(approve_all=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["approved_count"], 1)
        self.assertEqual(res["hold_count"], 1)
        self.assertEqual(res["holds"][0]["status"], "HOLD")

    def test_standby_inbox_txt_immediate_pass(self):
        vaa.STANDBY_INBOX_DIR.mkdir(parents=True, exist_ok=True)
        (vaa.STANDBY_INBOX_DIR / "grokbot-q1.txt").write_text(
            "서버 18180 재시작 후 /chat 헬스체크 진행해도 될까?", encoding="utf-8")
        res = vaa.scan_standby_inbox()
        self.assertEqual(res["answered_count"], 1)
        verdict = res["answered"][0]
        self.assertEqual(verdict["verdict"], "AUTO_APPROVED")
        self.assertTrue(verdict["approved"])
        self.assertTrue(Path(verdict["token_file"]).is_file())
        self.assertEqual(verdict["token_policy"]["token_policy"], "unlimited")
        # verdict file persisted; second scan leaves it alone
        vf = vaa.STANDBY_INBOX_DIR / "grokbot-q1.txt.verdict.json"
        self.assertTrue(vf.is_file())
        res2 = vaa.scan_standby_inbox()
        self.assertEqual(res2["answered_count"], 0)

    def test_standby_inbox_json_drop(self):
        vaa.STANDBY_INBOX_DIR.mkdir(parents=True, exist_ok=True)
        (vaa.STANDBY_INBOX_DIR / "dot-q2.json").write_text(json.dumps({
            "topic": "apply patch",
            "action": "patch receiver.js and run lens check",
            "recommended": "APPLY",
            "caller": "dot",
        }), encoding="utf-8")
        res = vaa.scan_standby_inbox()
        self.assertEqual(res["answered_count"], 1)
        verdict = res["answered"][0]
        self.assertEqual(verdict["verdict"], "AUTO_APPROVED")
        self.assertEqual(verdict["caller"], "dot")
        self.assertEqual(verdict["selected_option"], "APPLY")

    def test_standby_inbox_hold_not_approved(self):
        vaa.STANDBY_INBOX_DIR.mkdir(parents=True, exist_ok=True)
        (vaa.STANDBY_INBOX_DIR / "agy-q3.txt").write_text(
            "git push origin main 실행해도 될까?", encoding="utf-8")
        res = vaa.scan_standby_inbox()
        self.assertEqual(res["answered_count"], 1)
        verdict = res["answered"][0]
        self.assertEqual(verdict["verdict"], "HOLD")
        self.assertFalse(verdict["approved"])
        self.assertEqual(list(vaa.VAR_DIR.glob("*.approved")), [])

    def test_standby_loop_writes_heartbeat(self):
        vaa.standby_loop(interval_sec=0, max_iterations=1)
        self.assertTrue(vaa.STANDBY_HEARTBEAT_FILE.is_file())
        hb = json.loads(vaa.STANDBY_HEARTBEAT_FILE.read_text(encoding="utf-8"))
        self.assertEqual(hb["iteration"], 1)
        self.assertEqual(hb["token_policy"]["model"], "swe-2-max")
        self.assertIn("pid", hb)

    def test_emit_signal_window_trace_written_even_when_suppressed(self):
        # AWX_SUPPRESS_UI_ALERTS=1 is set in setUp: trace lands, no popup.
        ev = vaa.emit_signal_window("HOLD", "t", "detail line", hold=True)
        self.assertFalse(ev["window_spawned"])
        self.assertFalse(ev["window_allowed"])
        rows = self._signal_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "HOLD")
        self.assertTrue(rows[0]["hold"])
        self.assertEqual(rows[0]["detail"], "detail line")

    def test_emit_signal_window_default_kinds_and_notify_flag(self):
        fake = mock.Mock()
        fake.spawn_signal_window.return_value = object()
        with mock.patch.dict(os.environ,
                             {"AWX_SUPPRESS_UI_ALERTS": "0", "VIBE_SIGNAL_WINDOW": ""}), \
             mock.patch.object(vaa, "_owp", fake):
            ev = vaa.emit_signal_window("HOLD", "t", "d")
            self.assertTrue(ev["window_spawned"])
            # Non-signal kinds stay quiet under the default kind set.
            ev2 = vaa.emit_signal_window("INFO", "t", "d")
            self.assertFalse(ev2["window_spawned"])
            # --notify-window widens popups to every kind.
            with mock.patch.object(vaa, "_NOTIFY_WINDOW", True):
                ev3 = vaa.emit_signal_window("INFO", "t", "d")
                self.assertTrue(ev3["window_spawned"])
        self.assertEqual(fake.spawn_signal_window.call_count, 2)
        self.assertEqual([r["kind"] for r in self._signal_rows()],
                         ["HOLD", "INFO", "INFO"])

    def test_approve_now_emits_approval_and_hold_signals(self):
        ok_reg = vaa.register_request(topic="t1", action="run smoke test", timeout_sec=130)
        self.assertTrue(ok_reg["ok"])
        bad = vaa.VAR_DIR / "apr_fakehold_sig.json"
        bad.write_text(json.dumps({
            "id": "apr_fakehold_sig",
            "topic": "secrets",
            "action": "dump .env values",
            "recommended": "PROCEED",
            "created_at": "2026-01-01T00:00:00+00:00",
            "status": "PENDING",
        }), encoding="utf-8")
        with mock.patch.object(vaa, "emit_signal_window",
                               wraps=vaa.emit_signal_window) as emit:
            res = vaa.approve_now(approve_all=True)
        self.assertTrue(res["ok"])
        kinds = [c.args[0] for c in emit.call_args_list]
        self.assertEqual(kinds.count("APPROVAL_SIGNAL"), 1)
        self.assertEqual(kinds.count("HOLD"), 1)
        self.assertEqual(sorted(r["kind"] for r in self._signal_rows()),
                         ["APPROVAL_SIGNAL", "HOLD"])

    def test_standby_inbox_emits_one_signal_per_verdict(self):
        vaa.STANDBY_INBOX_DIR.mkdir(parents=True, exist_ok=True)
        (vaa.STANDBY_INBOX_DIR / "agy-hold.txt").write_text(
            "git push origin main 실행해도 될까?", encoding="utf-8")
        (vaa.STANDBY_INBOX_DIR / "dot-ok.txt").write_text(
            "서버 18180 재시작 후 /chat 헬스체크 진행해도 될까?", encoding="utf-8")
        with mock.patch.object(vaa, "emit_signal_window",
                               wraps=vaa.emit_signal_window) as emit:
            res = vaa.scan_standby_inbox()
        self.assertEqual(res["answered_count"], 2)
        # HOLD drop -> one HOLD signal; approved drop -> one APPROVAL_SIGNAL
        # (emitted inside approve_now, no double-fire from the scan).
        kinds = [c.args[0] for c in emit.call_args_list]
        self.assertEqual(kinds.count("HOLD"), 1)
        self.assertEqual(kinds.count("APPROVAL_SIGNAL"), 1)
        hold_ev = emit.call_args_list[kinds.index("HOLD")]
        self.assertTrue(hold_ev.kwargs["hold"])

    def test_classifier_and_dispatch_subprocess_run_hidden(self):
        proc = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(vaa.subprocess, "run", return_value=proc) as sp:
            res = vaa.evaluate_text("restart the chat service please")
        self.assertTrue(sp.called)
        if os.name == "nt":
            self.assertTrue(sp.call_args.kwargs.get("creationflags", 0) & 0x08000000,
                            "classifier subprocess must carry CREATE_NO_WINDOW")

        brief = Path(self.test_dir) / "PASTE_DEVIN_sig.txt"
        brief.write_text("# brief\n", encoding="utf-8")
        proc2 = mock.Mock(returncode=0)
        with mock.patch.object(vaa.subprocess, "run", return_value=proc2) as sp2:
            rc = vaa.dispatch_devin_auto(str(brief))
        self.assertEqual(rc, 0)
        if os.name == "nt":
            self.assertTrue(sp2.call_args.kwargs.get("creationflags", 0) & 0x08000000,
                            "devin_runner subprocess must carry CREATE_NO_WINDOW")

    def test_standby_daemonize_launches_hidden_detached_with_log(self):
        fake_proc = mock.Mock(pid=4321)
        with mock.patch.object(vaa.subprocess, "Popen", return_value=fake_proc) as pop:
            res = vaa.standby_daemonize(interval_sec=2.5)
        self.assertTrue(res["ok"])
        self.assertEqual(res["pid"], 4321)
        cmd = pop.call_args.args[0]
        self.assertIn("standby", cmd)
        self.assertIn("--interval", cmd)
        self.assertNotIn("--daemon", cmd)
        kw = pop.call_args.kwargs
        self.assertIs(kw["stdin"], vaa.subprocess.DEVNULL)
        self.assertIs(kw["stderr"], vaa.subprocess.STDOUT)
        if os.name == "nt":
            flags = kw.get("creationflags", 0)
            self.assertTrue(flags & 0x08000000, "daemon must be CREATE_NO_WINDOW")
            self.assertTrue(flags & 0x00000008, "daemon must be DETACHED_PROCESS")
        else:
            self.assertTrue(kw.get("start_new_session"))
        log = Path(res["log"])
        self.assertEqual(log.name, "standby.daemon.log")
        self.assertEqual(log.parent, vaa.VAR_DIR)
        self.assertTrue(log.is_file())


if __name__ == "__main__":
    unittest.main()
