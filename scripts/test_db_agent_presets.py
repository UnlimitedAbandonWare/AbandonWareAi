"""db_agent.py preset + run-record contract (RED->GREEN for the
db-visibility-tool brief 20261019).

Covers, with every HTTP/JDBC lane mocked (no real server, no real DB):
  (a) `preset nova-focus` parses settings_json per row into
      {channel, owner12, settingsVersion, enabled,
       answerSelection{mode,modelId,executionTarget,fallbackAllowed},
       catalog{checked,selectable}}; a pinned modelId absent from the
      catalog -> selectable=false + warning="pinned_model_not_in_catalog".
  (b) one broken settings_json row is flagged parseError while the rest
      of the rows still parse and the command exits 0.
  (c) `--out` writes UTF-8 JSON that round-trips Korean text; `--ascii`
      escapes non-ASCII on stdout (cp949 console safety).
  (d) read commands default-save to var/db-agent/runs/<ts>-<cmd>.json and
      print "savedTo" (--no-save disables).
  (e) `status` locked-but-live-ok reports readable/readVia yet keeps the
      exit-3 contract.
  (f) preset SQL passes the read-only check_sql gate (SELECT only).
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

# [WHY 2026-10-25] `python -m unittest <path>.py` imports this file as a
# [WHY 2026-10-25] namespace-package member, so scripts/ never lands on
# [WHY 2026-10-25] sys.path; insert the script dir from __file__ to keep the
# [WHY 2026-10-25] db_agent import working under every documented invocation.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import db_agent as db

CLEAN_ENV = {"AWX_DB_VIBE": "", "AWX_DB_VIA": "", "LMS_DB_URL": "",
             "LMS_DB_USER": "", "LMS_DB_PASSWORD": "",
             "AWX_DB_LOCK_RETRIES": "",
             "META_DISPLAY_BASE_URL": "", "DOMAIN_ALLOWLIST_ADMIN_TOKEN": "",
             "AWX_ADMIN_TOKEN": "", "LLM_OWNER_TOKEN": ""}

NOVA_SETTINGS = json.dumps({
    "enabled": True,
    "answerSelection": {
        "mode": "FIXED",
        "modelId": "chatgpt-oauth:gpt-5.6-luna",
        "routing": {"executionTarget": "API_ONLY", "fallbackAllowed": False},
    },
}, ensure_ascii=False)


def make_args(**over):
    base = dict(pretty=False, vibe=False, via="live", db_path=None,
                base_url=None, timeout=15, table=None, username=None,
                sql=None, file=None, max_rows=100, allow_tables=None,
                dry_run=False, i_mean_it=False, with_counts=False,
                approved_migration_sha256=None, verify_only=False,
                role="ROLE_ADMIN", name=None,
                preset_name=None, include_test=False,
                out=None, ascii=False, no_save=False)
    base.update(over)
    return SimpleNamespace(**base)


def capture_raw(func, args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = func(args)
    return code, out.getvalue()


def capture(func, args):
    code, text = capture_raw(func, args)
    return code, json.loads(text.strip().splitlines()[-1])


def nova_query_payload(extra_rows=None):
    rows = [
        {"channel": "live", "owner_key": "owner-abcdef1234567890",
         "settings_version": 19, "settings_json": NOVA_SETTINGS},
    ]
    rows.extend(extra_rows or [])
    return 200, {"ok": True,
                 "columns": ["channel", "owner_key", "settings_version",
                             "settings_json"],
                 "rows": rows}, "var/dev-admin-token.txt"


def fake_live_catalog_missing(*_a, **_k):
    return 200, [{"id": "gemma4:12b", "selectable": True},
                 {"id": "other-model", "selectable": True}], None


def route_live(query_payload, catalog_payload):
    def fake(args, method, path, body=None):
        if path.endswith("/query"):
            return query_payload
        if path == "/api/chat/models":
            return catalog_payload
        return 404, {"ok": False, "reason": "unrouted"}, None
    return fake


class PresetNovaFocusTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.runs = Path(self._tmp.name) / "runs"
        patcher = patch.object(db, "RUNS_DIR", self.runs)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_nova_focus_row_shape_and_catalog_miss(self):
        fake = route_live(nova_query_payload(), fake_live_catalog_missing())
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call", side_effect=fake):
            code, res = capture(db.cmd_preset, make_args(
                preset_name="nova-focus", no_save=True))
        self.assertEqual(0, code)
        self.assertEqual("preset", res.get("cmd"))
        self.assertEqual("nova-focus", res.get("preset"))
        self.assertTrue(res.get("catalogChecked"))
        rows = res["profiles"]
        self.assertEqual(1, len(rows))
        r0 = rows[0]
        self.assertEqual("live", r0["channel"])
        self.assertEqual("owner-abcdef", r0["owner12"])
        self.assertEqual(19, r0["settingsVersion"])
        self.assertTrue(r0["enabled"])
        sel = r0["answerSelection"]
        self.assertEqual("FIXED", sel["mode"])
        self.assertEqual("chatgpt-oauth:gpt-5.6-luna", sel["modelId"])
        self.assertEqual("API_ONLY", sel["executionTarget"])
        self.assertEqual(False, sel["fallbackAllowed"])
        self.assertEqual({"checked": True, "selectable": False},
                         r0["catalog"])
        self.assertEqual("pinned_model_not_in_catalog", r0.get("warning"))

    def test_a2_nova_focus_catalog_hit_selectable(self):
        cat = (200, [{"id": "chatgpt-oauth:gpt-5.6-luna",
                      "selectable": True}], None)
        fake = route_live(nova_query_payload(), cat)
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call", side_effect=fake):
            code, res = capture(db.cmd_preset, make_args(
                preset_name="nova-focus", no_save=True))
        self.assertEqual(0, code)
        r0 = res["profiles"][0]
        self.assertEqual({"checked": True, "selectable": True},
                         r0["catalog"])
        self.assertNotIn("warning", r0)

    def test_a3_catalog_unreachable_checked_false(self):
        fake = route_live(nova_query_payload(),
                          (None, {"error": "unreachable"}, None))
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call", side_effect=fake):
            code, res = capture(db.cmd_preset, make_args(
                preset_name="nova-focus", no_save=True))
        self.assertEqual(0, code)
        self.assertFalse(res.get("catalogChecked"))
        self.assertEqual({"checked": False, "selectable": None},
                         res["profiles"][0]["catalog"])

    def test_b_broken_settings_json_row_does_not_kill_others(self):
        bad = {"channel": "bad-row", "owner_key": "o2",
               "settings_version": 3, "settings_json": "{not-json"}
        fake = route_live(nova_query_payload(extra_rows=[bad]),
                          fake_live_catalog_missing())
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call", side_effect=fake):
            code, res = capture(db.cmd_preset, make_args(
                preset_name="nova-focus", no_save=True))
        self.assertEqual(0, code)
        rows = {r["channel"]: r for r in res["profiles"]}
        self.assertIn("answerSelection", rows["live"])
        self.assertEqual("settings_json-not-json",
                         rows["bad-row"].get("parseError"))

    def test_f_preset_sql_is_read_only_select(self):
        seen = []

        def spy(args, method, path, body=None):
            if path.endswith("/query"):
                seen.append((body or {}).get("sql", ""))
                return nova_query_payload()
            if path == "/api/chat/models":
                return fake_live_catalog_missing()
            return 404, {}, None

        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call", side_effect=spy):
            code, _res = capture(db.cmd_preset, make_args(
                preset_name="nova-focus", no_save=True))
        self.assertEqual(0, code)
        self.assertTrue(seen, "preset must run a SELECT through the gate")
        for sql in seen:
            self.assertIsNone(db.check_sql(sql), f"gate rejected: {sql}")
            self.assertTrue(sql.strip().upper().startswith("SELECT"))

    def test_include_test_filters_test_channels(self):
        seen = []

        def spy(args, method, path, body=None):
            if path.endswith("/query"):
                seen.append((body or {}).get("sql", ""))
                return nova_query_payload()
            if path == "/api/chat/models":
                return fake_live_catalog_missing()
            return 404, {}, None

        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call", side_effect=spy):
            capture(db.cmd_preset, make_args(
                preset_name="nova-focus", include_test=False, no_save=True))
            capture(db.cmd_preset, make_args(
                preset_name="nova-focus", include_test=True, no_save=True))
        self.assertIn("test-%", seen[0])
        self.assertNotIn("test-%", seen[1])


class RunRecordSaveTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.runs = Path(self._tmp.name) / "runs"
        patcher = patch.object(db, "RUNS_DIR", self.runs)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _tables_payload(self):
        return 200, {"ok": True, "tableCount": 2,
                     "tables": [{"schema": "PUBLIC", "name": "A"},
                                {"schema": "PUBLIC", "name": "B"}]}, \
            "var/dev-admin-token.txt"

    def test_d_read_command_saves_run_json_and_reports_savedTo(self):
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call",
                             return_value=self._tables_payload()):
            code, res = capture(db.cmd_tables, make_args())
        self.assertEqual(0, code)
        saved = res.get("savedTo")
        self.assertTrue(saved, "stdout JSON must carry savedTo")
        dest = db.ROOT / saved
        if not dest.is_file():
            dest = Path(saved)
        self.assertTrue(dest.is_file(), f"run file missing: {saved}")
        data = json.loads(dest.read_text(encoding="utf-8"))
        self.assertEqual("tables", data.get("cmd"))
        self.assertEqual("runs", dest.parent.name)

    def test_d2_no_save_skips_file(self):
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call",
                             return_value=self._tables_payload()):
            code, res = capture(db.cmd_tables, make_args(no_save=True))
        self.assertEqual(0, code)
        self.assertNotIn("savedTo", res)
        self.assertFalse(list(self.runs.glob("*.json")))

    def test_c_out_writes_utf8_korean_roundtrip(self):
        kr = "노바-설정"
        payload = (200, {"ok": True, "columns": ["v"],
                         "rows": [[kr]]}, "tsrc")

        def fake(args, method, path, body=None):
            return payload

        dest = Path(self._tmp.name) / "out.json"
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call", side_effect=fake):
            code, _res = capture(db.cmd_query, make_args(
                sql="SELECT 1", out=str(dest)))
        self.assertEqual(0, code)
        text = dest.read_text(encoding="utf-8")
        self.assertIn(kr, text)
        self.assertEqual("utf-8", "utf-8")  # decode above already proved utf-8
        self.assertEqual(kr, json.loads(text)["rows"][0][0])

    def test_c2_ascii_escapes_non_ascii_on_stdout(self):
        payload = (200, {"ok": True, "columns": ["v"],
                         "rows": [["노바"]]}, "tsrc")
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call", return_value=payload):
            code, text = capture_raw(db.cmd_query, make_args(
                sql="SELECT 1", ascii=True, no_save=True))
        self.assertEqual(0, code)
        self.assertNotIn("노바", text)
        self.assertIn("\\ub178\\ubc14", text)


class StatusReadableTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name) / "lmsdb"
        (Path(self._tmp.name) / "lmsdb.mv.db").write_bytes(b"fake-h2")
        self.db_base = str(base)

    def test_e_status_locked_live_ok_reports_readable_exit3(self):
        locked = {"probe": "jdbc-open", "locked": True, "jdbcExit": 1,
                  "detail": "file is locked"}
        live = (200, {"ok": True, "tableCount": 35}, "var/dev-admin-token.txt")
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "find_h2_jar", return_value="fake.jar"), \
                patch.object(db.shutil, "which", return_value="java"), \
                patch.object(db, "jdbc_probe", return_value=locked), \
                patch.object(db, "DEFAULT_DB_BASE", Path(self.db_base)), \
                patch.object(db, "live_call", return_value=live):
            code, res = capture(db.cmd_status, make_args(
                db_path=self.db_base, no_save=True))
        self.assertEqual(3, code, "exit-3 contract must survive")
        self.assertEqual("locked", res.get("reason"))
        self.assertTrue(res.get("readable"))
        self.assertEqual("live-http", res.get("readVia"))


class LensSettingsCountsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = patch.object(db, "RUNS_DIR",
                               Path(self._tmp.name) / "runs")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_lens_settings_parses_lens_row(self):
        lens = {"displayTtlMs": 20000, "pageIntervalSec": 5,
                "label": "안경 표시"}
        rows = [{"channel": "LENS_SETTINGS", "owner_key": "lens",
                 "settings_version": 7,
                 "settings_json": json.dumps(lens, ensure_ascii=False)}]
        qp = (200, {"ok": True,
                    "columns": ["channel", "owner_key", "settings_version",
                                "settings_json"],
                    "rows": rows}, "tsrc")
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call",
                             return_value=qp):
            code, res = capture(db.cmd_preset, make_args(
                preset_name="lens-settings", no_save=True))
        self.assertEqual(0, code)
        self.assertEqual("lens-settings", res.get("preset"))
        row = res["profiles"][0]
        self.assertEqual("LENS_SETTINGS", row["channel"])
        self.assertEqual(20000, row["lensSettings"]["displayTtlMs"])
        self.assertEqual("안경 표시", row["lensSettings"]["label"])

    def test_counts_summarizes_tables(self):
        def fake(args, method, path, body=None):
            sql = (body or {}).get("sql", "")
            if "UNION ALL" in sql:
                return 200, {"ok": True, "columns": ["T", "C"],
                             "rows": [["A", 4], ["B", 9]]}, "tsrc"
            return 200, {"ok": True,
                         "columns": ["TABLE_SCHEMA", "TABLE_NAME",
                                     "TABLE_TYPE"],
                         "rows": [["PUBLIC", "A", "BASE TABLE"],
                                  ["PUBLIC", "B", "BASE TABLE"],
                                  ["PUBLIC", "V1", "VIEW"]]}, "tsrc"

        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call", side_effect=fake):
            code, res = capture(db.cmd_preset, make_args(
                preset_name="counts", no_save=True))
        self.assertEqual(0, code)
        self.assertEqual(3, res.get("tableCount"))
        counts = {t["name"]: t.get("rowCount") for t in res["tables"]}
        self.assertEqual(4, counts["A"])
        self.assertEqual(9, counts["B"])
        self.assertIsNone(counts.get("V1"))

    def test_unknown_preset_exit2(self):
        code, res = capture(db.cmd_preset, make_args(
            preset_name="nope", no_save=True))
        self.assertEqual(2, code)
        self.assertEqual("unknown-preset", res.get("reason"))


class QuickHealthSummaryTest(unittest.TestCase):
    """[WHY 2026-10-25] dot one-line DB health contract: --quick-health and
    --summary share cmd_quick_health, --json switches to the compact JSON
    payload, and `preset quick-summary` is the same probe in preset clothing.
    """

    LIVE_OK = (200, {"ok": True, "tableCount": 35},
               "var/dev-admin-token.txt")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name) / "lmsdb"
        (Path(self._tmp.name) / "lmsdb.mv.db").write_bytes(b"fake-h2")
        self.db_base = str(base)
        self.missing_base = str(Path(self._tmp.name) / "nope")
        patcher = patch.object(db, "RUNS_DIR",
                               Path(self._tmp.name) / "runs")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_g1_quick_health_text_line_live(self):
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call", return_value=self.LIVE_OK):
            code, text = capture_raw(db.cmd_quick_health, make_args(
                db_path=self.db_base, via="auto", no_save=True))
        self.assertEqual(0, code)
        line = text.strip()
        self.assertNotIn("\n", line, "compact contract = exactly one line")
        self.assertIn("reachable=1", line)
        self.assertIn("mode=live-http", line)
        self.assertIn("tables=35", line)
        self.assertIn(f"presets={len(db.PRESET_NAMES)}", line)

    def test_g2_quick_health_json_payload(self):
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call", return_value=self.LIVE_OK):
            code, res = capture(db.cmd_quick_health, make_args(
                db_path=self.db_base, via="auto", json=True, no_save=True))
        self.assertEqual(0, code)
        self.assertEqual("quick-health", res.get("cmd"))
        self.assertTrue(res.get("reachable"))
        self.assertEqual("live-http", res.get("mode"))
        self.assertEqual(35, res.get("tableCount"))
        self.assertEqual(len(db.PRESET_NAMES), res.get("presetCount"))
        self.assertIn("quick-summary", res.get("presets"))

    def test_g3_preset_quick_summary_json(self):
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call", return_value=self.LIVE_OK):
            code, res = capture(db.cmd_preset, make_args(
                preset_name="quick-summary", via="auto", no_save=True))
        self.assertEqual(0, code)
        self.assertEqual("preset", res.get("cmd"))
        self.assertEqual("quick-summary", res.get("preset"))
        self.assertTrue(res.get("reachable"))
        self.assertEqual("live-http", res.get("mode"))
        self.assertEqual(len(db.PRESET_NAMES), res.get("presetCount"))

    def test_g4_locked_and_live_down_exit3(self):
        locked = {"probe": "jdbc-open", "locked": True, "jdbcExit": 1,
                  "detail": "file is locked"}
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call",
                             return_value=(None, {"error": "x"}, None)), \
                patch.object(db, "find_h2_jar", return_value="fake.jar"), \
                patch.object(db.shutil, "which", return_value="java"), \
                patch.object(db, "jdbc_probe", return_value=locked):
            code, text = capture_raw(db.cmd_quick_health, make_args(
                db_path=self.db_base, via="auto", no_save=True))
        self.assertEqual(3, code)
        self.assertIn("reachable=0", text)
        self.assertIn("mode=locked", text)

    def test_g5_missing_db_file_exit2(self):
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call",
                             return_value=(None, {"error": "x"}, None)):
            code, text = capture_raw(db.cmd_quick_health, make_args(
                db_path=self.missing_base, via="auto", no_save=True))
        self.assertEqual(2, code)
        self.assertIn("mode=missing", text)

    def test_g6_main_quick_health_flag_no_subcommand(self):
        buf = io.StringIO()
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(sys, "argv", ["db_agent.py", "--quick-health"]), \
                patch.object(db, "live_call", return_value=self.LIVE_OK), \
                patch.object(db, "DEFAULT_DB_BASE", Path(self.db_base)):
            with contextlib.redirect_stdout(buf):
                code = db.main()
        self.assertEqual(0, code)
        self.assertIn("reachable=1", buf.getvalue())

    def test_g7_main_summary_alias_json(self):
        buf = io.StringIO()
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(sys, "argv",
                             ["db_agent.py", "--summary", "--json"]), \
                patch.object(db, "live_call", return_value=self.LIVE_OK), \
                patch.object(db, "DEFAULT_DB_BASE", Path(self.db_base)):
            with contextlib.redirect_stdout(buf):
                code = db.main()
        self.assertEqual(0, code)
        res = json.loads(buf.getvalue().strip().splitlines()[-1])
        self.assertEqual("quick-health", res.get("cmd"))
        self.assertTrue(res.get("reachable"))


# [WHY 2026-11-10] setUp 이 db._lock_retry_delays 를 패치하므로, env 파싱
# 테스트는 임포트 시점에 잡아둔 진짜 함수를 쓴다.
_REAL_LOCK_DELAYS = db._lock_retry_delays


class LockBackoffTest(unittest.TestCase):
    """db-agent-resilience-opt 계약: locked 판정에만 경량 지수 백오프
    (AWX_DB_LOCK_RETRIES, 기본 1·최대 4회), 프로브 전용 PROBE_TIMEOUT,
    lock_gate 분류 사유, quick-health 프로브는 retries=0."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name) / "lmsdb"
        (Path(self._tmp.name) / "lmsdb.mv.db").write_bytes(b"fake-h2")
        self.db_base = str(base)
        patcher = patch.object(db, "RUNS_DIR",
                               Path(self._tmp.name) / "runs")
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(db, "_lock_retry_delays",
                               return_value=(0.0,))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_h1_probe_retries_until_unlocked(self):
        seq = [(1, "", "The file is locked: lmsdb.mv.db"), (0, "ok", "")]
        with patch.object(db, "run_runscript", side_effect=seq) as run:
            probe = db.jdbc_probe({"url": "jdbc:h2:file:x"}, "jar")
        self.assertFalse(probe["locked"])
        self.assertEqual(2, probe.get("attempts"))
        self.assertEqual(2, run.call_count)
        self.assertEqual(db.PROBE_TIMEOUT,
                         run.call_args.kwargs.get("timeout"))

    def test_h2_persistent_lock_bounded_attempts(self):
        with patch.object(db, "_lock_retry_delays",
                          return_value=(0.0, 0.0)), \
                patch.object(db, "run_runscript",
                             return_value=(1, "", "already in use")) as run:
            probe = db.jdbc_probe({"url": "u"}, "jar")
        self.assertTrue(probe["locked"])
        self.assertEqual(3, probe.get("attempts"))
        self.assertEqual(3, run.call_count)

    def test_h3_non_lock_failure_never_retries(self):
        with patch.object(db, "run_runscript",
                          return_value=(-2, "", "runscript-timeout>45s")) as run:
            probe = db.jdbc_probe({"url": "u"}, "jar")
        self.assertFalse(probe["locked"])
        self.assertEqual(-2, probe["jdbcExit"])
        self.assertEqual(1, run.call_count)
        self.assertNotIn("attempts", probe)
        self.assertEqual(db.PROBE_TIMEOUT,
                         run.call_args.kwargs.get("timeout"))

    def test_h4_retry_env_default_cap_invalid(self):
        with patch.dict(os.environ, CLEAN_ENV):
            os.environ.pop("AWX_DB_LOCK_RETRIES", None)
            self.assertEqual((db.LOCK_RETRY_BASE_S,), _REAL_LOCK_DELAYS())
            os.environ["AWX_DB_LOCK_RETRIES"] = "3"
            self.assertEqual(3, len(_REAL_LOCK_DELAYS()))
            self.assertAlmostEqual(1.6, _REAL_LOCK_DELAYS()[2])
            os.environ["AWX_DB_LOCK_RETRIES"] = "9"
            self.assertEqual(4, len(_REAL_LOCK_DELAYS()))
            os.environ["AWX_DB_LOCK_RETRIES"] = "bogus"
            self.assertEqual((db.LOCK_RETRY_BASE_S,), _REAL_LOCK_DELAYS())
            os.environ["AWX_DB_LOCK_RETRIES"] = "0"
            self.assertEqual((), _REAL_LOCK_DELAYS())

    def test_h5_gate_classifies_probe_timeout(self):
        probe = {"probe": "jdbc-open", "locked": False,
                 "jdbcExit": -2, "detail": "runscript-timeout>45s"}
        with patch.object(db, "jdbc_probe", return_value=probe):
            err = db.lock_gate({"mvDb": "x.mv.db"}, "jar", "tables")
        self.assertEqual("probe-timeout", err.get("reason"))
        self.assertEqual(5, err.get("_exit"))

    def test_h6_gate_blocks_failed_open_probe(self):
        probe = {"probe": "jdbc-open", "locked": False,
                 "jdbcExit": 1, "detail": "IO error reading file"}
        with patch.object(db, "jdbc_probe", return_value=probe):
            err = db.lock_gate({"mvDb": "x"}, "jar", "query")
        self.assertEqual("db-open-failed", err.get("reason"))
        self.assertEqual(5, err.get("_exit"))

    def test_h7_quick_health_probe_runs_without_retries(self):
        locked = {"probe": "jdbc-open", "locked": True, "jdbcExit": 1,
                  "detail": "file is locked"}
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "live_call",
                             return_value=(None, {"error": "x"}, None)), \
                patch.object(db, "find_h2_jar", return_value="j"), \
                patch.object(db.shutil, "which", return_value="java"), \
                patch.object(db, "jdbc_probe", return_value=locked) as probe:
            code, text = capture_raw(db.cmd_quick_health, make_args(
                db_path=self.db_base, via="auto", no_save=True))
        self.assertEqual(3, code)
        self.assertIn("mode=locked", text)
        self.assertEqual(0, probe.call_args.kwargs.get("retries"))

    def test_h8_csvwrite_retries_transient_lock_once(self):
        seq = [(None, {"reason": "locked", "locked": True, "jdbcExit": 1,
                       "detail": "x"}),
               ({"columns": ["c"], "rows": []}, None)]
        with patch.object(db, "_csvwrite_once", side_effect=seq) as run:
            res, err = db.query_via_csvwrite({"url": "u"}, "jar", "SELECT 1")
        self.assertIsNone(err)
        self.assertEqual(["c"], res["columns"])
        self.assertEqual(2, run.call_count)


if __name__ == "__main__":
    unittest.main()
