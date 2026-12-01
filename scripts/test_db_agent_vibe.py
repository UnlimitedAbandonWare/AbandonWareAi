"""AWX_DB_VIBE=1 opt-in: locked reads fall back to a snapshot copy of lmsdb.mv.db
(lane="snapshot"); apply widens the table allowlist but keeps the deny-DDL gate,
requires --i-mean-it, backs up mv.db first, and still refuses writes while locked.
No JVM/H2 subprocess and no HTTP are launched - every lane call is mocked."""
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

LOCKED = {"probe": "jdbc-open", "locked": True, "jdbcExit": 1,
          "detail": "file is locked"}
UNLOCKED = {"probe": "jdbc-open", "locked": False, "jdbcExit": 0}
CLEAN_ENV = {"AWX_DB_VIBE": "", "AWX_DB_VIA": "", "LMS_DB_URL": "",
             "LMS_DB_USER": "", "LMS_DB_PASSWORD": ""}


def make_args(**over):
    base = dict(pretty=False, vibe=False, via=None, db_path=None, base_url=None,
                timeout=15, table=None, username=None, sql=None, file=None,
                max_rows=100, allow_tables=None, dry_run=False, i_mean_it=False,
                with_counts=False, approved_migration_sha256=None,
                verify_only=False, role="ROLE_ADMIN", name=None)
    base.update(over)
    return SimpleNamespace(**base)


def capture(func, args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = func(args)
    return code, json.loads(out.getvalue().strip().splitlines()[-1])


class VibeReadSnapshotTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name) / "lmsdb"
        (Path(self._tmp.name) / "lmsdb.mv.db").write_bytes(b"fake-h2-store")
        self.db_base = str(base)

    def tearDown(self):
        snap_root = db.ROOT / "var" / "tmp" / "db-vibe-snapshot"
        if snap_root.is_dir():
            import shutil
            shutil.rmtree(snap_root, ignore_errors=True)
        db._VIBE_SNAPSHOT = None

    def _common_patches(self, probe):
        return (patch.object(db, "find_h2_jar", return_value="fake.jar"),
                patch.object(db, "jdbc_probe", return_value=probe))

    def test_vibe_locked_tables_answer_from_snapshot(self):
        captured = {}

        def fake_query(info, jar, sql):
            captured["info"] = info
            return {"columns": ["TABLE_SCHEMA", "TABLE_NAME", "TABLE_TYPE"],
                    "rows": [["PUBLIC", "ADMINISTRATORS", "BASE TABLE"]]}, None

        jar_p, probe_p = self._common_patches(LOCKED)
        env = dict(CLEAN_ENV, AWX_DB_VIBE="1")
        with patch.dict(os.environ, env), jar_p, probe_p, \
                patch.object(db, "query_via_csvwrite", side_effect=fake_query), \
                patch.object(db, "live_call") as live:
            code, res = capture(db.cmd_tables,
                                make_args(db_path=self.db_base))
        live.assert_not_called()
        self.assertEqual(0, code)
        self.assertEqual("snapshot", res.get("lane"))
        self.assertIn("snapshotAgeSec", res)
        self.assertNotIn("reason", res)
        self.assertEqual("ADMINISTRATORS", res["tables"][0]["name"])
        snap_info = captured["info"]
        self.assertIn("ACCESS_MODE_DATA=r", snap_info["url"])
        self.assertIn("db-vibe-snapshot", snap_info["url"].replace("\\", "/"))
        self.assertTrue(Path(snap_info["mvDb"]).is_file())

    def test_vibe_locked_query_answer_from_snapshot(self):
        jar_p, probe_p = self._common_patches(LOCKED)
        env = dict(CLEAN_ENV, AWX_DB_VIBE="1")
        with patch.dict(os.environ, env), jar_p, probe_p, \
                patch.object(db, "check_sql", return_value=None), \
                patch.object(db, "query_via_csvwrite",
                             return_value=({"columns": ["N"], "rows": [["1"]]},
                                           None)), \
                patch.object(db, "live_call") as live:
            code, res = capture(db.cmd_query,
                                make_args(db_path=self.db_base, sql="SELECT 1"))
        live.assert_not_called()
        self.assertEqual(0, code)
        self.assertEqual("snapshot", res.get("lane"))
        self.assertEqual([["1"]], res["rows"])

    def test_no_flag_locked_stays_exit3(self):
        jar_p, probe_p = self._common_patches(LOCKED)
        with patch.dict(os.environ, CLEAN_ENV), jar_p, probe_p, \
                patch.object(db, "live_call") as live:
            code, res = capture(db.cmd_tables,
                                make_args(db_path=self.db_base))
        live.assert_not_called()
        self.assertEqual(3, code)
        self.assertEqual("locked", res.get("reason"))

    def test_no_flag_locked_default_store_live_auth_blocked(self):
        jar_p, probe_p = self._common_patches(LOCKED)
        with patch.dict(os.environ, CLEAN_ENV), jar_p, probe_p, \
                patch.object(db, "DEFAULT_DB_BASE", Path(self.db_base)), \
                patch.object(db, "live_call", return_value=(401, {}, None)):
            code, res = capture(db.cmd_tables,
                                make_args(db_path=self.db_base))
        self.assertEqual(5, code)
        self.assertEqual("auth-blocked", res.get("reason"))


class VibeApplyTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tdir = Path(self._tmp.name)
        (tdir / "lmsdb.mv.db").write_bytes(b"fake-h2-store")
        self.db_base = str(tdir / "lmsdb")
        self.sql = tdir / "change.sql"
        backup_root = db.ROOT / "var" / "backup"
        self._pre_backups = (set(backup_root.iterdir())
                             if backup_root.is_dir() else set())
        self.addCleanup(self._cleanup_backups, backup_root)

    def _cleanup_backups(self, backup_root):
        import shutil
        for p in backup_root.glob("db-vibe-*"):
            if p not in self._pre_backups:
                shutil.rmtree(p, ignore_errors=True)

    def test_vibe_apply_allows_any_table_and_backs_up(self):
        self.sql.write_text("INSERT INTO vibe_scratch (a) VALUES (1);\n",
                            encoding="utf-8")
        with patch.dict(os.environ, CLEAN_ENV), \
                patch.object(db, "find_h2_jar", return_value="fake.jar"), \
                patch.object(db, "jdbc_probe", return_value=UNLOCKED), \
                patch.object(db, "run_runscript",
                             return_value=(0, "", "")) as runner:
            code, res = capture(db.cmd_apply, make_args(
                vibe=True, file=str(self.sql), i_mean_it=True,
                db_path=self.db_base))
        self.assertEqual(0, code)
        self.assertTrue(res.get("applied"))
        self.assertEqual("*", res.get("writeAllowlist"))
        backup = res.get("vibeBackup")
        self.assertTrue(backup, "vibeBackup path must be recorded")
        self.assertTrue((Path(backup) / "lmsdb.mv.db").is_file())
        args, _kwargs = runner.call_args
        self.assertNotIn("ACCESS_MODE_DATA", args[1])
        self.assertIn("lmsdb", args[1])

    def test_vibe_apply_still_denies_forbidden_ddl(self):
        self.sql.write_text("DROP TABLE administrators;\n", encoding="utf-8")
        with patch.dict(os.environ, dict(CLEAN_ENV, AWX_DB_VIBE="1")), \
                patch.object(db, "run_runscript") as runner:
            code, res = capture(db.cmd_apply, make_args(
                file=str(self.sql), i_mean_it=True, db_path=self.db_base))
        runner.assert_not_called()
        self.assertEqual(5, code)
        self.assertEqual("denied-statements-present", res.get("reason"))
        self.assertEqual("deny", res["statements"][0]["verdict"])

    def test_vibe_apply_locked_write_stays_exit3(self):
        self.sql.write_text("INSERT INTO vibe_scratch (a) VALUES (1);\n",
                            encoding="utf-8")
        backup_root = db.ROOT / "var" / "backup"
        with patch.dict(os.environ, dict(CLEAN_ENV, AWX_DB_VIBE="1")), \
                patch.object(db, "find_h2_jar", return_value="fake.jar"), \
                patch.object(db, "jdbc_probe", return_value=LOCKED), \
                patch.object(db, "run_runscript") as runner:
            code, res = capture(db.cmd_apply, make_args(
                file=str(self.sql), i_mean_it=True, db_path=self.db_base))
        runner.assert_not_called()
        self.assertEqual(3, code)
        self.assertEqual("locked", res.get("reason"))
        self.assertFalse(res.get("applied", False))
        self.assertNotIn("vibeBackup", res)


if __name__ == "__main__":
    unittest.main()
