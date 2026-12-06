#!/usr/bin/env python3
"""Focused unittest for scripts/vibe_cockpit.py (temp-dir fixtures, no real state)."""
import contextlib
import http.server
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vibe_cockpit as vc  # noqa: E402

SENTINEL = "SUPERSECRET_SENTINEL_9f3a"


def make_fixture(base: Path, now: float) -> dict:
    hand = base / "data" / "agent-handoff"
    (hand / "shared-memory").mkdir(parents=True)
    (hand / "toolopt1101-context-pack").mkdir(parents=True)
    (hand / "LIVE_STATE.md").write_text(
        "# LIVE_STATE\n- Generated: **2026-11-25 11:04:44 KST** by x\n", encoding="utf-8")
    (hand / "shared-memory" / "heartbeat.json").write_text(json.dumps(
        {"ts": "2026-11-25 11:47 KST", "version": "1.1.1", "entries": 476,
         "tick_count": 22398}), encoding="utf-8")
    (hand / "shared-memory" / "journal.jsonl").write_text(
        '{"id":"a1","ts":"2026-11-23 08:57 KST","agent":"system","kind":"SIGNAL","text":"x"}\n'
        '{"id":"b2","ts":"2026-11-25 11:12 KST","agent":"dot","kind":"PLAN","text":"y"}\n',
        encoding="utf-8")
    (hand / "toolopt1101-context-pack" / "CONTEXT_PACK.md").write_text(
        "# Pack\n- 생성: 2026-11-25 11:12:03 +0900\n", encoding="utf-8")
    for name, status, fresh in (("task-a", "in_progress", True),
                                ("task-b", "closed", True),
                                ("task-c", "in_progress", False)):
        d = hand / "codex-autonomy" / name
        d.mkdir(parents=True)
        j = d / "journal.json"
        j.write_text(json.dumps({"taskId": name, "status": status}), encoding="utf-8")
        if not fresh:
            old = now - 90 * 3600
            os.utime(j, (old, old))
    from datetime import datetime, timezone, timedelta
    now_dt = datetime.fromtimestamp(now, tz=timezone.utc)
    for lname, exp in (("live-lease.lock", (now_dt + timedelta(hours=1)).isoformat()),
                       ("dead-lease.lock", (now_dt - timedelta(hours=1)).isoformat())):
        ld = base / "__patch_drop__" / "source-edit-locks" / lname
        ld.mkdir(parents=True)
        (ld / "lease.json").write_text(json.dumps({"expiresAtUtc": exp}), encoding="utf-8")
    home = base / "home"
    (home / ".codex" / "memories").mkdir(parents=True)
    (home / ".codex" / "config.toml").write_text(
        'model = "gpt-6.2-sol"\nmodel_reasoning_effort = "ultra"\n'
        '[features]\nmemories = true\nmulti_agent = true\n'
        '[memories]\ngenerate_memories = true\nuse_memories = true\n', encoding="utf-8")
    (home / ".codex" / "memories" / "MEMORY.md").write_text("# Task Group: x\n",
                                                           encoding="utf-8")
    # planted secrets - must never be opened or echoed
    (home / ".codex" / "auth.json").write_text('{"k":"' + SENTINEL + '"}', encoding="utf-8")
    (base / ".env").write_text("KEY=" + SENTINEL, encoding="utf-8")
    tools = base / "tools"
    for name, state, fresh in (("brief-1", "PENDING", True), ("brief-2", "DONE", True),
                               ("brief-3", "DONE", False), ("brief-4", "RUNNING", False)):
        d = tools / "devin-sub" / "runs" / name
        d.mkdir(parents=True)
        s = d / "sub-run.json"
        s.write_text(json.dumps({"id": name, "state": state}), encoding="utf-8")
        if not fresh:
            old = now - 20 * 3600
            os.utime(s, (old, old))
    (tools / "devin-dispatch" / "locks" / "run-lock-1").mkdir(parents=True)
    (tools / "devin-dispatch" / "locks" / "_stale_20261101").mkdir(parents=True)
    (tools / "devin-dispatch" / "dispatch.config.json").write_text(
        json.dumps({"maxConcurrent": 999, "minFreeRamGB": 4}), encoding="utf-8")
    paths = vc.paths_default(root=base, home=home, tools=tools)
    paths["chat_url"] = "http://127.0.0.1:9/closed"  # nothing listens -> DOWN
    return paths


class CollectFixtureTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.now = time.time()
        self.paths = make_fixture(self.base, self.now)

    def tearDown(self):
        self._tmp.cleanup()

    def test_collect_fixture(self):
        d = vc.collect(self.paths, now=self.now)
        self.assertEqual(d["live_state"]["generated"], "2026-11-25 11:04:44 KST")
        self.assertEqual(d["codex"]["model"], "gpt-6.2-sol")
        self.assertTrue(d["codex"]["feat_memories"])
        self.assertTrue(d["codex"]["mem_use"])
        self.assertEqual(d["memsync"]["entries"], 476)
        self.assertEqual(d["memsync"]["last"]["kind"], "PLAN")
        self.assertEqual(d["ctx_pack"]["generated"], "2026-11-25 11:12:03")
        self.assertEqual(d["leases"]["active"], 1)
        self.assertEqual(d["leases"]["expired"], 1)
        self.assertEqual(d["leases"]["dirs"], 3)
        self.assertEqual(d["leases"]["in_progress"], 1)  # task-c too old
        self.assertEqual(d["leases"]["other"], 1)
        self.assertEqual(d["queue"]["total"], 4)
        self.assertEqual(d["queue"]["states"], {"PENDING": 1, "DONE": 1, "RUNNING": 1})
        self.assertEqual(d["dispatch"]["maxConcurrent"], 999)
        self.assertEqual(d["dispatch"]["locks"], 1)
        self.assertFalse(d["chat"]["ok"])  # closed port -> DOWN

    def test_render_cap_and_ascii(self):
        d = vc.collect(self.paths, now=self.now)
        lines = vc.render(d, 42)
        self.assertLessEqual(len(lines), vc.DASH_CAP)
        for line in lines:
            line.encode("ascii")  # dashboard must stay console-safe

    def test_no_secret_leak(self):
        d = vc.collect(self.paths, now=self.now)
        blob = json.dumps(d) + "\n".join(vc.render(d, 1))
        self.assertNotIn(SENTINEL, blob)

    def test_empty_tree_degrades(self):
        with tempfile.TemporaryDirectory() as t2:
            p = vc.paths_default(root=t2, home=t2, tools=t2)
            d = vc.collect(p, now=self.now)
            self.assertFalse(d["live_state"]["ok"])
            self.assertFalse(d["queue"]["ok"])
            lines = vc.render(d, 1)
            self.assertLessEqual(len(lines), vc.DASH_CAP)

    def test_queue_index_warm_matches_cold_and_detects_change(self):
        d1 = vc.collect(self.paths, now=self.now)  # cold: builds index
        idx = self.paths["sub_runs"].parent / "vibe-queue-index.json"
        self.assertTrue(idx.is_file())
        self.assertEqual(d1["queue"]["index"]["miss"], 4)
        self.assertEqual(d1["queue"]["index"]["hits"], 0)
        d2 = vc.collect(self.paths, now=self.now)  # warm: no file opens
        self.assertEqual(d1["queue"]["states"], d2["queue"]["states"])
        self.assertEqual(d2["queue"]["index"]["hits"], 4)
        self.assertEqual(d2["queue"]["index"]["miss"], 0)
        # atomic-replace update (producer pattern) bumps dir mtime -> 1 miss
        target = self.paths["sub_runs"] / "brief-2" / "sub-run.json"
        fd, tmpname = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"id": "brief-2", "state": "RUNNING"}))
        os.replace(tmpname, target)
        d3 = vc.collect(self.paths, now=self.now)
        self.assertEqual(d3["queue"]["index"]["miss"], 1)
        self.assertEqual(d3["queue"]["states"].get("RUNNING"), 2)
        self.assertNotIn("DONE", d3["queue"]["states"])
        # index=False bypasses the cache entirely but tallies identically
        q = vc.sec_queue(self.paths, self.now, index=False)
        self.assertEqual(q["states"], d3["queue"]["states"])
        self.assertEqual(q["index"]["hits"], 0)


class MainAndHelpersTest(unittest.TestCase):
    def test_main_json_mode(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            paths = make_fixture(base, time.time())
            argv = ["--json", "--root", str(base), "--home", str(base / "home"),
                    "--tools", str(base / "tools"), "--url", paths["chat_url"]]
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = vc.main(argv)
            self.assertEqual(rc, 0)
            doc = json.loads(buf.getvalue())
            self.assertIn("queue", doc)
            self.assertIn("elapsed_ms", doc)

    def test_main_dash_mode(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            make_fixture(base, time.time())
            argv = ["--root", str(base), "--home", str(base / "home"),
                    "--tools", str(base / "tools")]
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = vc.main(argv)
            self.assertEqual(rc, 0)
            out = buf.getvalue().splitlines()
            self.assertLessEqual(len(out), vc.DASH_CAP)
            self.assertIn("vibe-cockpit", out[0])

    def test_http_up_503_and_down(self):
        class OkHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(503 if self.path == "/err" else 200)
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *a, **k):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), OkHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            up = vc.sec_http(f"http://127.0.0.1:{srv.server_port}/")
            self.assertTrue(up["ok"])
            self.assertEqual(up["code"], 200)
            err = vc.sec_http(f"http://127.0.0.1:{srv.server_port}/err")
            self.assertFalse(err["ok"])
            self.assertEqual(err["code"], 503)
        finally:
            srv.shutdown()
            srv.server_close()
        down = vc.sec_http("http://127.0.0.1:9/")
        self.assertFalse(down["ok"])

    def test_multiline_metadata_stays_within_line_cap(self):
        with tempfile.TemporaryDirectory() as t:
            d = vc.collect(make_fixture(Path(t), time.time()))
            d["codex"]["model"] = "bad\nline1\nline2\n" * 10
            lines = vc.render(d, 5)
            self.assertLessEqual(len(lines), vc.DASH_CAP)
            self.assertTrue(all("\n" not in ln for ln in lines))

    def test_parse_kst(self):
        self.assertIsNotNone(vc._parse_kst("2026-11-25 11:04:44"))
        self.assertIsNotNone(vc._parse_kst("2026-11-25 11:47 KST"))
        self.assertIsNone(vc._parse_kst("no date here"))


class SolVerify2CockpitRegressionTest(unittest.TestCase):
    def test_heartbeat_extended_lease_old_pending_list_hb_and_kst_tz(self):
        import hashlib
        from datetime import datetime, timedelta, timezone
        from scripts import vibe_cockpit as mod
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            handoff = root / "data" / "agent-handoff"
            sm = handoff / "shared-memory"
            locks = root / "__patch_drop__" / "source-edit-locks"
            hbs = root / "__patch_drop__" / "source-edit-heartbeats"
            runs = Path(tmp) / "tools" / "devin-sub" / "runs" / "old-pend"
            for d in (sm, locks / "t.lock", locks / "bad.lock", hbs, runs):
                d.mkdir(parents=True, exist_ok=True)
            (sm / "heartbeat.json").write_text("[]", encoding="utf-8")
            lid_ok, lid_bad = "1" * 32, "2" * 32
            lbytes = json.dumps({
                "leaseId": lid_ok,
                "expiresAtUtc": "2020-01-01T00:00:00Z",
            }).encode("utf-8")
            (locks / "t.lock" / "lease.json").write_bytes(lbytes)
            bad_bytes = json.dumps({
                "leaseId": lid_bad,
                "expiresAtUtc": "2020-01-01T00:00:00Z",
            }).encode("utf-8")
            (locks / "bad.lock" / "lease.json").write_bytes(bad_bytes)
            now_utc = datetime.now(timezone.utc)
            future = (now_utc + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            renewed = (now_utc - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            (hbs / f"{lid_ok}.json").write_text(json.dumps({
                "leaseId": lid_ok,
                "leaseFingerprint": hashlib.sha256(lbytes).hexdigest(),
                "renewedAtUtc": renewed,
                "expiresAtUtc": future,
            }), encoding="utf-8")
            (hbs / f"{lid_bad}.json").write_text(json.dumps({
                "leaseId": lid_bad,
                "leaseFingerprint": "0" * 64,
                "renewedAtUtc": renewed,
                "expiresAtUtc": future,
            }), encoding="utf-8")
            sr = runs / "sub-run.json"
            sr.write_text(json.dumps({"state": "PENDING"}), encoding="utf-8")
            old_ts = datetime.now().timestamp() - 86400
            os.utime(sr, (old_ts, old_ts))
            paths = mod.paths_default(root, Path(tmp) / "h", Path(tmp) / "tools")
            leases = mod.sec_leases(root, handoff, datetime.now().timestamp())
            self.assertEqual(leases["active"], 1)
            self.assertEqual(leases["expired"], 1)
            q = mod.sec_queue(paths, datetime.now().timestamp())
            self.assertEqual(q["states"].get("PENDING"), 1)
            m = mod.sec_memsync(handoff, datetime.now().timestamp())
            self.assertTrue(m["ok"])
            expected_ts = datetime(2026, 11, 25, 12, 0, tzinfo=timezone(timedelta(hours=9))).timestamp()
            self.assertEqual(mod._parse_kst("2026-11-25 12:00"), expected_ts)

    def test_nested_queue_state_ignored_and_sensitive_markers_redacted(self):
        from scripts import vibe_cockpit as mod
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            paths = make_fixture(root, time.time())
            nested = paths["sub_runs"] / "nested-pending"
            nested.mkdir(parents=True)
            (nested / "sub-run.json").write_text(
                json.dumps({"verifies": [{"state": "DONE"}], "state": "PENDING"}),
                encoding="utf-8",
            )
            cfg = paths["codex_home"] / "config.toml"
            cfg.write_text(
                'model = "Bearer secretModel99"\n[features]\nmemories = ["bad"]\n',
                encoding="utf-8",
            )
            hb = paths["handoff"] / "shared-memory" / "heartbeat.json"
            hb.write_text(json.dumps({
                "ts": "2026-11-25 12:00 KST sk-abcdef1234567890",
                "entries": True,
                "version": "SYNTHETIC_SECRET_v1",
            }), encoding="utf-8")
            (paths["dispatch"] / "dispatch.config.json").write_text("[]", encoding="utf-8")
            d = mod.collect(paths, now=time.time())
            self.assertEqual(d["queue"]["states"].get("PENDING"), 2)
            self.assertIsNone(d["codex"]["feat_memories"])
            self.assertIsNone(d["memsync"]["entries"])
            self.assertFalse(d["dispatch"]["ok"])
            blob = json.dumps(d) + "\n".join(mod.render(d, 10))
            for marker in ("secretModel99", "sk-abcdef1234567890", "SYNTHETIC_SECRET_v1"):
                self.assertNotIn(marker, blob)

    def test_collect_can_skip_chat_http_probe_and_render_safely(self):
        from scripts import vibe_cockpit as mod
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            paths = make_fixture(root, time.time())
            with contextlib.ExitStack():
                d = mod.collect(paths, now=time.time(), probe_chat=False)
            self.assertEqual({"status": "not-run"}, d["chat"])
            rendered = "\n".join(mod.render(d, 12))
            self.assertIn("chat:18180   not-run", rendered)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = mod.main(["--root", str(root), "--home", str(paths["codex_home"].parent),
                               "--tools", str(root / "tools"), "--no-chat"])
            self.assertEqual(0, rc)
            self.assertIn("chat:18180   not-run", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
