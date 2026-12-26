"""Focused tests for scripts/vibe_preflight.py (fixture workspace, stdlib)."""
import http.server
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "vibe_preflight.py"
sys.path.insert(0, str(SCRIPT.parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vibe_preflight as vp


def run(*args):
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=30)
    return proc.returncode, proc.stdout


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _lease(tmp, name, expires):
    doc = {"schemaVersion": "awx.source_edit_session.lease.v1",
           "topic": name, "expiresAtUtc": expires}
    _write(tmp / "__patch_drop__/source-edit-locks" / (name + ".lock")
           / "lease.json", json.dumps(doc))


def _rollout(tmp_home):
    day = tmp_home / "sessions" / "2026" / "11" / "25"
    payload = {"type": "event_msg", "payload": {
        "type": "token_count",
        "info": {"total_token_usage": {"total_tokens": 99999},
                 "last_token_usage": {"total_tokens": 12345},
                 "model_context_window": 475000},
        "rate_limits": {"primary": {"used_percent": 31.0}}}}
    _write(day / "rollout-2026-11-25T10-00-00-deadbeef.jsonl",
           json.dumps({"type": "response_item"}) + "\n" +
           json.dumps(payload) + "\n")


def fixture(tmp):
    h = tmp / "data" / "agent-handoff"
    _write(h / "toolopt1101-context-pack" / "CONTEXT_PACK.md", "# pack\n")
    _write(h / "shared-memory" / "heartbeat.json",
           json.dumps({"ts": "2026-11-25 11:47 KST", "pid": 1,
                       "version": "1.1.1"}))
    _write(h / "shared-memory" / "state.json", json.dumps({"offsets": {}}))
    _write(h / "SHARED_MEMORY.md", "mem\n")
    _write(h / "MEMORY_FOR_DOT.md", "mem\n")
    _write(h / "DOT_OUTBOX.md", "out\n")
    _write(h / "LIVE_STATE.md", "live\n")
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    _lease(tmp, "alive-topic", future)
    _lease(tmp, "dead-topic", past)
    bad = tmp / "__patch_drop__/source-edit-locks/bad.lock"
    bad.mkdir(parents=True, exist_ok=True)
    _write(h / "codex-autonomy" / "t1" / "journal.json",
           json.dumps({"status": "in_progress", "agent": "dot"}))
    _write(h / "codex-autonomy" / "t2" / "journal.json",
           json.dumps({"status": "done", "agent": "devin",
                       "endedAtUtc": past}))


class JsonReportTests(unittest.TestCase):
    def test_all_checks_present_and_ok(self):
        with tempfile.TemporaryDirectory() as td:
            tmp, home = Path(td) / "root", Path(td) / "home"
            fixture(tmp)
            _rollout(home)
            code, out = run("--json", "--root", str(tmp),
                            "--codex-home", str(home))
            self.assertEqual(code, 0, out)
            doc = json.loads(out)
            self.assertEqual(doc["schemaVersion"], "awx.vibe-preflight.v1")
            self.assertEqual(doc["verdict"], "OK")
            checks = doc["checks"]
            for key in ("contextPack", "memsync", "leases", "journals",
                        "liveState", "codexSession", "live18180"):
                self.assertIn(key, checks)
            self.assertEqual(checks["contextPack"]["status"], "ok")
            self.assertEqual(checks["leases"]["active"], 1)
            self.assertEqual(checks["leases"]["expired"], 1)
            self.assertEqual(checks["leases"]["unreadable"], 1)
            self.assertEqual(checks["journals"]["inProgress"], 1)
            sess = checks["codexSession"]
            self.assertEqual(sess["status"], "ok")
            self.assertEqual(sess["lastTokens"], 12345)
            self.assertEqual(sess["totalTokens"], 99999)
            self.assertEqual(sess["contextWindow"], 475000)
            self.assertEqual(sess["rateUsedPercent"], 31.0)
            self.assertEqual(checks["live18180"]["status"], "skip")

    def test_empty_root_degrades_not_crashes(self):
        with tempfile.TemporaryDirectory() as td:
            tmp, home = Path(td) / "root", Path(td) / "home"
            tmp.mkdir()
            code, out = run("--json", "--root", str(tmp),
                            "--codex-home", str(home))
            self.assertEqual(code, 0, out)
            doc = json.loads(out)
            self.assertEqual(doc["verdict"], "WARN")
            self.assertEqual(doc["checks"]["contextPack"]["status"], "warn")
            self.assertEqual(doc["checks"]["leases"]["total"], 0)
            self.assertIn(doc["checks"]["codexSession"]["status"],
                          ("warn", "no-token-events"))


class TextReportTests(unittest.TestCase):
    def test_text_output_within_15_lines(self):
        with tempfile.TemporaryDirectory() as td:
            tmp, home = Path(td) / "root", Path(td) / "home"
            fixture(tmp)
            _rollout(home)
            code, out = run("--root", str(tmp), "--codex-home", str(home))
            self.assertEqual(code, 0, out)
            lines = [ln for ln in out.splitlines() if ln.strip()]
            self.assertLessEqual(len(lines), 15)
            self.assertIn("verdict=OK", lines[0])
            self.assertIn("leases", "\n".join(lines))


class DigestFlagTests(unittest.TestCase):
    def _make_packable_root(self, tmp, home):
        fixture(tmp)
        _rollout(home)
        _write(tmp / "AGENTS.md", "# rules\n- item\n")
        _write(tmp / "docs" / "PROJECT_STATUS.md", "# status\n")
        sk = home / "skills" / "demo"
        _write(sk / "SKILL.md",
               "---\nname: demo\ndescription: demo skill\n---\n")
        pack = (tmp / "data/agent-handoff/toolopt1101-context-pack"
                / "CONTEXT_PACK.md")
        from build_codex_context_pack import build_pack
        build_pack(tmp, home / "skills", pack, cache=False)
        return pack

    def test_tool_pick_and_active_pack_json_and_text(self):
        with tempfile.TemporaryDirectory() as td:
            tmp, home = Path(td) / "root", Path(td) / "home"
            self._make_packable_root(tmp, home)
            code, out = run("--json", "--root", str(tmp),
                            "--codex-home", str(home),
                            "--with-tool-pick", "lmsdb",
                            "--active-pack")
            self.assertEqual(code, 0, out)
            checks = json.loads(out)["checks"]
            self.assertEqual(checks["activePack"]["check"], "FRESH")
            self.assertEqual(checks["activePack"]["status"], "ok")
            pick = checks["toolPick"]
            self.assertEqual(pick["status"], "ok")
            self.assertEqual(pick["intent"], "db-check")
            self.assertEqual(pick["executionStatus"], "NOT_RUN")
            # default collect(..., tool_pick=...) stays cached-only unless uaw_cached_only=False
            import uaw_dynamic_skill_bridge as uaw
            with unittest.mock.patch.object(uaw, "observe_sessions",
                                            side_effect=AssertionError("default must stay cached-only")):
                rep_def = vp.collect(tmp, home, tool_pick="lmsdb")
                self.assertEqual(rep_def["checks"]["toolPick"]["status"], "ok")
                self.assertEqual(rep_def["checks"]["toolPick"]["intent"], "db-check")
            # text mode renders both optional digest lines
            code2, out2 = run("--root", str(tmp), "--codex-home", str(home),
                              "--with-tool-pick", "lmsdb",
                              "--active-pack")
            self.assertEqual(code2, 0, out2)
            self.assertIn("tool-pick    OK   intent=db-check", out2)
            self.assertIn("active-pack  OK   FRESH", out2)

    def test_tool_pick_does_not_recommend_a_rejected_command(self):
        import dot_tool_pick
        for command in ("scanner --read", None):
            doc = {"primaryCommand": "missing-router", "preflight": {"nextCommand": command}}
            with unittest.mock.patch.object(dot_tool_pick, "pick", return_value=doc):
                row = vp.check_tool_pick(ROOT, "scan")
            self.assertEqual(row["primaryCommand"], command or "")
            self.assertEqual(row["executionStatus"], "NOT_RUN")

    def test_tool_pick_router_fallback_surfaces_resolved_primary(self):
        import dot_tool_pick
        doc = {
            "intent": None,
            "triggerId": None,
            "skill": None,
            "primaryCommand": "python -B scripts/demo1_vibe_skill_router.py resolve \"asset preservation inventory\"",
            "routeMode": "read-only",
            "verifiedExisting": False,
            "executionStatus": "NOT_RUN",
            "routerFallback": {
                "status": "resolved",
                "intent": "goal-asset-preservation",
                "primary": "demo1-goal-asset-preservation",
            },
        }
        with unittest.mock.patch.object(dot_tool_pick, "pick", return_value=doc):
            row = vp.check_tool_pick(ROOT, "asset preservation inventory")
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["intent"], "goal-asset-preservation")
        self.assertEqual(row["skill"], "demo1-goal-asset-preservation")
        self.assertEqual(row["routeSource"], "router-fallback")
        self.assertEqual(row["primaryCommand"], doc["primaryCommand"])
        self.assertEqual(row["executionStatus"], "NOT_RUN")

        for match_status in ("static-and-atf-no-match", "static-no-match-atf-hit"):
            populated = dict(doc, intent="goal-asset-preservation", matchStatus=match_status,
                             skill={"name": "demo1-goal-asset-preservation", "exists": True})
            with unittest.mock.patch.object(dot_tool_pick, "pick", return_value=populated):
                pop_row = vp.check_tool_pick(ROOT, "asset preservation inventory")
            self.assertEqual(pop_row["skill"], "demo1-goal-asset-preservation")
            self.assertEqual(pop_row["routeSource"], "router-fallback")

    def test_tool_pick_route_source_static_and_none(self):
        import dot_tool_pick
        static_doc = {
            "intent": "db-check",
            "skill": {"name": "demo1-db-agent-cli"},
            "primaryCommand": "python -B scripts/db_agent.py preset counts",
        }
        with unittest.mock.patch.object(dot_tool_pick, "pick", return_value=static_doc):
            row = vp.check_tool_pick(ROOT, "lmsdb")
        self.assertEqual(row["skill"], "demo1-db-agent-cli")
        self.assertEqual(row["routeSource"], "static")

        unresolved_doc = {
            "intent": None,
            "skill": None,
            "primaryCommand": "python -B scripts/demo1_vibe_skill_router.py resolve \"x\"",
            "routerFallback": {"status": "not_run", "primary": "demo1-unused"},
        }
        with unittest.mock.patch.object(dot_tool_pick, "pick", return_value=unresolved_doc):
            row = vp.check_tool_pick(ROOT, "x")
        self.assertIsNone(row["skill"])
        self.assertEqual(row["routeSource"], "none")

    def test_active_pack_stale_and_skip_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            tmp, home = Path(td) / "root", Path(td) / "home"
            self._make_packable_root(tmp, home)
            _write(tmp / "AGENTS.md", "# changed\n")
            code, out = run("--json", "--root", str(tmp),
                            "--codex-home", str(home), "--active-pack")
            self.assertEqual(code, 0, out)
            doc = json.loads(out)
            ap = doc["checks"]["activePack"]
            self.assertEqual(ap["check"], "STALE")
            self.assertEqual(ap["status"], "warn")
            self.assertIn("AGENTS.md", ",".join(ap["staleTop"]))
            # without flags the optional rows stay 'skip' and never warn
            code2, out2 = run("--json", "--root", str(tmp),
                              "--codex-home", str(home))
            checks2 = json.loads(out2)["checks"]
            self.assertEqual(checks2["activePack"]["status"], "skip")
            self.assertEqual(checks2["toolPick"]["status"], "skip")


class LiveProbeTests(unittest.TestCase):
    def test_check_live_against_local_server(self):
        class Quiet(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Quiet)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = "http://127.0.0.1:%d/chat" % server.server_port
            with tempfile.TemporaryDirectory() as td:
                tmp, home = Path(td) / "root", Path(td) / "home"
                fixture(tmp)
                _rollout(home)
                code, out = run("--json", "--root", str(tmp),
                                "--codex-home", str(home),
                                "--check-live", "--live-url", url)
                self.assertEqual(code, 0, out)
                live = json.loads(out)["checks"]["live18180"]
                self.assertTrue(live["up"])
                self.assertEqual(live["code"], 200)
        finally:
            server.shutdown()
            server.server_close()

    def test_check_live_down_reports_warn(self):
        server = http.server.HTTPServer(("127.0.0.1", 0),
                                        http.server.BaseHTTPRequestHandler)
        dead_port = server.server_port
        server.server_close()
        url = "http://127.0.0.1:%d/chat" % dead_port
        with tempfile.TemporaryDirectory() as td:
            tmp, home = Path(td) / "root", Path(td) / "home"
            fixture(tmp)
            _rollout(home)
            code, out = run("--json", "--root", str(tmp),
                            "--codex-home", str(home),
                            "--check-live", "--live-url", url,
                            "--live-timeout", "1.0")
            self.assertEqual(code, 0, out)
            live = json.loads(out)["checks"]["live18180"]
            self.assertFalse(live["up"])
            self.assertEqual(live["status"], "warn")


class UnitTests(unittest.TestCase):
    def test_lease_state_classification(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            _lease(tmp, "fut", (now + timedelta(hours=1)).isoformat())
            _lease(tmp, "pst", (now - timedelta(hours=1)).isoformat())
            locks = tmp / "__patch_drop__/source-edit-locks"
            self.assertEqual(vp._lease_state(locks / "fut.lock", now),
                             "active")
            self.assertEqual(vp._lease_state(locks / "pst.lock", now),
                             "expired")
            (locks / "empty.lock").mkdir()
            self.assertEqual(vp._lease_state(locks / "empty.lock", now),
                             "unreadable")

    def test_tail_tokens_extracts_last_event(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            _rollout(home)
            f = next(home.rglob("rollout-*.jsonl"))
            row = vp._tail_tokens(f)
            self.assertEqual(row["status"], "ok")
            self.assertEqual(row["lastTokens"], 12345)
            self.assertAlmostEqual(row["contextUsedPercent"], 2.6, places=1)

    def test_array_memsync_and_nested_journal_and_locked_session(self):
        with tempfile.TemporaryDirectory() as td:
            tmp, home = Path(td) / "root", Path(td) / "home"
            fixture(tmp)
            _rollout(home)
            h = tmp / "data" / "agent-handoff"
            _write(h / "shared-memory" / "heartbeat.json", "[]")
            _write(h / "shared-memory" / "state.json", "[]")
            _write(h / "codex-autonomy" / "t1" / "journal.json",
                   json.dumps({"events": [{"status": "in_progress"}],
                               "meta": {"status": "in_progress"},
                               "status": "done", "agent": "dot"}))
            rep = vp.collect(tmp, home)
            self.assertEqual(rep["checks"]["memsync"]["status"], "warn")
            self.assertEqual(rep["checks"]["journals"]["inProgress"], 0)
            with unittest.mock.patch.object(
                    vp, "_tail_tokens",
                    return_value={"status": "locked", "error": "PermissionError"}):
                rep2 = vp.collect(tmp, home)
                self.assertEqual(rep2["checks"]["codexSession"]["status"], "locked")
                self.assertEqual(rep2["verdict"], "WARN")


class SolVerify2PreflightRegressionTest(unittest.TestCase):
    def test_nondict_token_payload_and_no_token_events_warn_and_local_only_url(self):
        import io
        import sys as _sys
        from unittest import mock
        from scripts import vibe_preflight as mod
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            codex = Path(tmp) / "codex"
            sdir = codex / "sessions" / "2026" / "11" / "25"
            sdir.mkdir(parents=True)
            (sdir / "rollout-1.jsonl").write_text(
                json.dumps(["token_count", "bad-row"]) + "\n"
                + json.dumps({"payload": "token_count"}) + "\n",
                encoding="utf-8",
            )
            rep = mod.collect(root, codex, live_url="https://example.com/probe")
            self.assertEqual(rep["checks"]["codexSession"]["status"], "no-token-events")
            self.assertEqual(rep["checks"]["live18180"]["error"], "non-local-url-blocked")
            self.assertEqual(rep["verdict"], "WARN")
            buf = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
            with mock.patch.object(_sys, "stdout", buf):
                rc = mod.main(["--root", str(root), "--codex-home", str(codex)])
            self.assertEqual(rc, 0)

    def test_check_live_blocks_non_local_redirect(self):
        from scripts import vibe_preflight as mod

        class Redir(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", "https://example.com/hook")
                self.end_headers()

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), Redir)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{srv.server_port}/probe"
            res = mod.check_live(url, 1.5)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertFalse(res["up"])
        self.assertEqual(res["status"], "warn")
        self.assertEqual(res["error"], "non-local-redirect-blocked")


if __name__ == "__main__":
    unittest.main()
