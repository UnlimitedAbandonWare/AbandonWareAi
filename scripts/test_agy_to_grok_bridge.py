#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for scripts/agy_to_grok_bridge.py.

All filesystem work happens in tempfile dirs; no live handoff/live-state/db/fleet
files are read and nothing outside %TEMP% is written by the suite.
"""
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scripts.agy_to_grok_bridge as a2g


def run_main(argv):
    """Run bridge main() capturing stdout; returns (exit_code, stdout_text)."""
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = a2g.main(argv)
    return code, buf.getvalue()


class BridgeCase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="agy2grok-test-")
        self.hdir = Path(self.d) / "handoff"
        self.hdir.mkdir(parents=True, exist_ok=True)
        self.fdir = Path(self.d) / "devin-fleet"
        self.fdir.mkdir(parents=True, exist_ok=True)
        self.live = Path(self.d) / "LIVE_STATE.md"
        self.live.write_text(
            "# LIVE_STATE (demo-1)\n"
            "- Generated: **2026-11-25 21:00 KST**\n"
            "## 0. TOOL_MECHANICS\n"
            "1. **Devin**: swe-2-max; cap 999.\n"
            "- api_key = \"sk-testsecret1234567890\"\n",
            encoding="utf-8",
        )
        self.pack = Path(self.d) / "DOT_MEMORY_PACK.md"
        self.pack.write_text(
            "# DOT_MEMORY_PACK\n## TIER 1 - standing core principles\n"
            "- 2-tool focus rule\n- restart free\n",
            encoding="utf-8",
        )
        self.proj = Path(self.d) / "PROJECT_STATUS.md"
        self.proj.write_text(
            "# PROJECT_STATUS\n- P0 chat route work active\n",
            encoding="utf-8",
        )
        self.cdb = Path(self.d) / "missing_conversation_summaries.db"
        (self.hdir / "NEWER.md").write_text(
            "# NEWER\n[2026-11-25 20:30 KST] agy -> grok | DONE | task-b | f | e\n",
            encoding="utf-8",
        )
        (self.hdir / "OLDER.md").write_text(
            "# OLDER\n[2026-11-20 10:00 KST] dot -> grok | PLAN | task-a | f | e\n",
            encoding="utf-8",
        )
        now = time.time()
        os.utime(self.hdir / "NEWER.md", (now, now))
        os.utime(self.hdir / "OLDER.md", (now - 3600, now - 3600))
        self.out_dir = Path(self.d) / "ctx"

    def export(self, *extra):
        argv = [
            "export-context",
            "--out-dir", str(self.out_dir),
            "--live-state", str(self.live),
            "--memory-pack", str(self.pack),
            "--project-status", str(self.proj),
            "--handoff-dir", str(self.hdir),
            "--fleet-dir", str(self.fdir),
            "--conversation-db", str(self.cdb),
            "--no-live-refresh",
            "--json",
        ] + list(extra)
        return run_main(argv)


class TestSelfTest(unittest.TestCase):
    def test_self_test_json_ok(self):
        code, out = run_main(["self-test", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "self-test")
        self.assertTrue(all(c["ok"] for c in payload["checks"]))
        self.assertEqual(payload["schema"], a2g.SCHEMA)

    def test_self_test_text_mode(self):
        code, out = run_main(["self-test"])
        self.assertEqual(code, 0)
        self.assertIn("self-test: OK", out)

    def test_self_test_subprocess_json_ok(self):
        """The real CLI entrypoint exits 0 and emits JSON ok=true."""
        script = Path(__file__).resolve().parent / "agy_to_grok_bridge.py"
        r = subprocess.run(
            [sys.executable, "-B", str(script), "self-test", "--json"],
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        payload = json.loads(r.stdout.decode("utf-8", "replace"))
        self.assertTrue(payload["ok"])


class TestExportContext(BridgeCase):
    def test_export_writes_pack_and_redacts(self):
        code, out = self.export()
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["schemaVersion"], a2g.SCHEMA)
        md_path = self.out_dir / "latest.md"
        js_path = self.out_dir / "latest.json"
        self.assertTrue(md_path.is_file())
        self.assertTrue(js_path.is_file())
        md = md_path.read_text(encoding="utf-8")
        self.assertIn("LIVE_STATE", md)
        self.assertIn("DOT_MEMORY_PACK", md)
        self.assertIn("NEWER.md", md)
        self.assertNotIn("sk-testsecret", md)
        self.assertIn("[REDACTED]", md)
        js = json.loads(js_path.read_text(encoding="utf-8"))
        self.assertEqual(js["counts"]["handoffFiles"], 2)
        self.assertGreaterEqual(js["counts"]["redactions"], 1)

    def test_export_bounds_max_lines(self):
        big = self.hdir / "BIG.md"
        big.write_text("# BIG\n" + "\n".join("line %04d" % i for i in range(500)),
                       encoding="utf-8")
        code, out = self.export("--max-lines", "10")
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        self.assertTrue(payload["counts"]["truncated"])
        md = (self.out_dir / "latest.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(md.splitlines()), 11)

    def test_export_missing_sources_still_ok(self):
        code, out = run_main([
            "export-context",
            "--out-dir", str(self.out_dir),
            "--live-state", str(Path(self.d) / "nope.md"),
            "--memory-pack", str(Path(self.d) / "nope2.md"),
            "--project-status", str(Path(self.d) / "nope3.md"),
            "--handoff-dir", str(Path(self.d) / "no-dir"),
            "--fleet-dir", str(Path(self.d) / "no-fleet"),
            "--conversation-db", str(Path(self.d) / "nope.db"),
            "--no-live-refresh",
            "--json",
        ])
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["sources"][0]["exists"])
        md = (self.out_dir / "latest.md").read_text(encoding="utf-8")
        self.assertIn("missing or empty", md)

    def test_export_denies_secret_path(self):
        env_path = Path(self.d) / ".env"
        env_path.write_text("X=1\n", encoding="utf-8")
        code, out = run_main([
            "export-context", "--out-dir", str(self.out_dir),
            "--live-state", str(env_path), "--json",
        ])
        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertIn("path_denied", payload["reason"])

    def test_handoff_order_newest_first(self):
        code, out = self.export()
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        names = [h["name"] for h in payload["handoffHeaders"]]
        self.assertEqual(names[0], "NEWER.md")


class TestStatus(BridgeCase):
    def test_status_missing_then_present(self):
        code, out = run_main(["status", "--out-dir", str(self.out_dir), "--json"])
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(out)["present"])
        code, _ = self.export()
        self.assertEqual(code, 0)
        code, out = run_main(["status", "--out-dir", str(self.out_dir), "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertTrue(data["present"])
        self.assertIsNotNone(data["ageMinutes"])
        self.assertEqual(data["counts"]["handoffFiles"], 2)


class TestIngestSummary(BridgeCase):
    def test_ingest_appends_redacts_dedupes(self):
        args = [
            "ingest-summary",
            "--text", "Grok used Bearer abcdef123456789 for sync",
            "--out-dir", str(self.out_dir),
            "--session", "grok-test",
            "--json",
        ]
        code, out = run_main(args)
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["deduped"])
        log = self.out_dir / "grok-summaries.jsonl"
        self.assertTrue(log.is_file())
        text = log.read_text(encoding="utf-8")
        self.assertNotIn("abcdef123456789", text)
        self.assertIn("[REDACTED]", text)
        code, out = run_main(args)
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["deduped"])
        lines = [l for l in text.splitlines() if l.strip()]
        self.assertEqual(len(lines), 1)

    def test_ingest_from_file(self):
        f = Path(self.d) / "summary.txt"
        f.write_text("file summary token=sekrit12345678\n", encoding="utf-8")
        code, out = run_main([
            "ingest-summary", "--file", str(f),
            "--out-dir", str(self.out_dir), "--json",
        ])
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        rec = payload["record"]
        self.assertEqual(rec["kind"], "SUMMARY")
        self.assertNotIn("sekrit12345678", rec["text"])

    def test_ingest_denies_secret_file(self):
        f = Path(self.d) / "auth.json"
        f.write_text("{}\n", encoding="utf-8")
        code, out = run_main([
            "ingest-summary", "--file", str(f),
            "--out-dir", str(self.out_dir), "--json",
        ])
        self.assertEqual(code, 1)
        self.assertIn("path_denied", json.loads(out)["reason"])

    def test_ingest_empty_rejected(self):
        code, out = run_main([
            "ingest-summary", "--text", "   ",
            "--out-dir", str(self.out_dir), "--json",
        ])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["reason"], "empty_summary")


class TestContinuityPack(BridgeCase):
    def _seed_sqlite_conversations(self):
        db = Path(self.d) / "conversation_summaries.db"
        conn = sqlite3.connect(str(db))
        try:
            conn.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT, title TEXT, last_modified_time TEXT, "
                "workspace_uris TEXT, raw_secret_prompt TEXT)"
            )
            conn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)",
                (
                    "conv-demo1-active",
                    "Port AGY token=abc12345678 to Grok",
                    "2026-11-29T03:00:00Z",
                    json.dumps(["file:///C:/AbandonWare/demo-1/demo-1/src"]),
                    "MUST_NOT_LEAK_PROMPT",
                ),
            )
            conn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)",
                (
                    "conv-other-repo",
                    "Unrelated repo work",
                    "2026-11-29T02:00:00Z",
                    json.dumps(["file:///C:/OtherRepo"]),
                    "MUST_NOT_LEAK_OTHER",
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return db

    def test_export_includes_incomplete_fleet_and_sqlite_metadata_only(self):
        (self.fdir / "agy-demo.fleet-progress.json").write_text(
            json.dumps(
                {
                    "schema": "devin-fleet-progress/v1",
                    "jobs": {
                        "done-job": {
                            "state": "DONE",
                            "stage": "PASS",
                            "released": True,
                            "run_id": "r-done",
                            "allowed_paths": ["scripts/done.py"],
                        },
                        "pending-job": {
                            "state": "PENDING",
                            "stage": "ACTIVE",
                            "released": False,
                            "run_id": "r-pend",
                            "allowed_paths": ["scripts/pend.py"],
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        (self.fdir / "manifest-orch.json").write_text(
            json.dumps(
                {
                    "schema": "devin-fleet-orchestrate/v1",
                    "fleetId": "orch-1",
                    "workers": [
                        {
                            "worker": "w-done",
                            "state": "DONE",
                            "terminal": True,
                            "accepted": True,
                            "acceptanceStatus": "PASS",
                            "allowed_paths": ["docs/a.md"],
                        },
                        {
                            "worker": "w-open",
                            "state": "PENDING",
                            "terminal": False,
                            "accepted": False,
                            "acceptanceStatus": "UNKNOWN",
                            "run_id": "r-open",
                            "allowed_paths": ["scripts/open.py"],
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        db = self._seed_sqlite_conversations()
        with mock.patch.object(a2g.subprocess, "run") as m_run:
            code, out = self.export("--conversation-db", str(db))
        m_run.assert_not_called()
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        self.assertEqual(
            payload["continuityPack"]["schemaVersion"], a2g.CONTINUITY_SCHEMA
        )
        self.assertEqual(payload["counts"]["fleetCount"], 2)
        self.assertEqual(payload["counts"]["totalIncompleteJobs"], 2)
        self.assertEqual(payload["counts"]["agyConversationRows"], 1)
        rows = payload["continuityPack"]["agyConversations"]["rows"]
        self.assertEqual(rows[0]["conversationId"], "conv-demo1-active")
        self.assertIn("[REDACTED]", rows[0]["title"])
        md = (self.out_dir / "latest.md").read_text(encoding="utf-8")
        self.assertNotIn("MUST_NOT_LEAK_PROMPT", md)
        self.assertNotIn("conv-other-repo", md)
        self.assertIn("pending-job", md)
        self.assertIn("w-open", md)
        st_code, st_out = run_main(["status", "--out-dir", str(self.out_dir), "--json"])
        self.assertEqual(st_code, 0, st_out)
        st = json.loads(st_out)
        self.assertEqual(st["exportId"], payload["exportId"])
        self.assertEqual(st["agyConversationRows"], 1)

    def test_fleet_glob_denies_secret_or_escape(self):
        code, out = self.export("--fleet-glob", "../.env")
        self.assertEqual(code, 1)
        self.assertIn("path_denied", json.loads(out)["reason"])

    def test_refresh_fixture_never_spawns_powershell(self):
        stale_ts = time.time() - 7200
        os.utime(self.live, (stale_ts, stale_ts))
        with mock.patch.object(a2g.subprocess, "run") as m_run:
            res = a2g.refresh_live_state_if_stale(self.live, "override", no_live_refresh=False)
        m_run.assert_not_called()
        self.assertFalse(res["refreshAttempted"])
        self.assertEqual(res["refreshResult"], "disabled-fixture")


class TestIngestReturn(BridgeCase):
    def test_ingest_return_valid_dedupes_redacts_and_renders_markdown(self):
        rec = a2g.make_valid_return()
        rec["summary"] = "Completed port token=secretvalue987654"
        rec["status"] = "DONE"
        rec["revision"] = 1
        code, out = run_main([
            "ingest-return",
            "--json-text", json.dumps(rec),
            "--out-dir", str(self.out_dir),
            "--json",
        ])
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["deduped"])
        self.assertGreaterEqual(payload["record"]["redactions"], 1)
        self.assertNotIn("secretvalue987654", payload["record"]["summary"])
        md_path = self.out_dir / a2g.RETURN_MD
        jsonl_path = self.out_dir / a2g.RETURN_JSONL
        self.assertTrue(md_path.is_file())
        self.assertTrue(jsonl_path.is_file())
        self.assertIn(rec["returnId"], md_path.read_text(encoding="utf-8"))

        # Deduplicate identical returnId
        code2, out2 = run_main([
            "ingest-return",
            "--json-text", json.dumps(rec),
            "--out-dir", str(self.out_dir),
            "--json",
        ])
        self.assertEqual(code2, 0, out2)
        self.assertTrue(json.loads(out2)["deduped"])

        # Reject non-monotonic revision on same taskRef
        rec2 = dict(rec, returnId="rh-20261129T000100Z-selftest02", revision=1)
        code3, out3 = run_main([
            "ingest-return",
            "--json-text", json.dumps(rec2),
            "--out-dir", str(self.out_dir),
            "--json",
        ])
        self.assertEqual(code3, 1)
        self.assertEqual(json.loads(out3)["reason"], "revision_not_monotonic")

        # Accept revision=2
        rec3 = dict(rec, returnId="rh-20261129T000200Z-selftest03", revision=2, supersedesReturnId=rec["returnId"])
        code4, out4 = run_main([
            "ingest-return",
            "--json-text", json.dumps(rec3),
            "--out-dir", str(self.out_dir),
            "--json",
        ])
        self.assertEqual(code4, 0, out4)
        self.assertEqual(json.loads(out4)["validReturnCount"], 2)

    def test_ingest_return_rejects_missing_evidence_and_codex_boundary_and_secret_file(self):
        no_ev = a2g.make_valid_return()
        no_ev["status"] = "DONE"
        no_ev["evidence"] = []
        no_ev["artifacts"] = []
        code, out = run_main([
            "ingest-return", "--json-text", json.dumps(no_ev),
            "--out-dir", str(self.out_dir), "--json",
        ])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["reason"], "done_requires_evidence_or_artifact")

        blocked = a2g.make_valid_return()
        blocked["status"] = "BLOCKED"
        blocked["blockers"] = []
        code_b, out_b = run_main([
            "ingest-return", "--json-text", json.dumps(blocked),
            "--out-dir", str(self.out_dir), "--json",
        ])
        self.assertEqual(code_b, 1)
        self.assertEqual(json.loads(out_b)["reason"], "blocked_requires_blocker_and_nextAction")

        codex_bad = a2g.make_valid_return()
        codex_bad["codexBoundary"] = {
            "dotOutboxMutated": True,
            "codexFilesMutated": False,
            "secretsRead": False,
        }
        code_c, out_c = run_main([
            "ingest-return", "--json-text", json.dumps(codex_bad),
            "--out-dir", str(self.out_dir), "--json",
        ])
        self.assertEqual(code_c, 1)
        self.assertEqual(json.loads(out_c)["reason"], "codexBoundary_violation")

        sec_file = Path(self.d) / ".env"
        sec_file.write_text("{}", encoding="utf-8")
        code_s, out_s = run_main([
            "ingest-return", "--file", str(sec_file),
            "--out-dir", str(self.out_dir), "--json",
        ])
        self.assertEqual(code_s, 1)
        self.assertIn("path_denied", json.loads(out_s)["reason"])


if __name__ == "__main__":
    unittest.main()
