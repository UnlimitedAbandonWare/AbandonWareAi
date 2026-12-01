#!/usr/bin/env python3
"""test_agent_db_inspect.py - unit + smoke checks for agent_db_inspect.py.

Run from Project Root:
    python -B scripts/test_agent_db_inspect.py        (exit 0 = all pass)

Pure-function tests need no DB/server. The CLI smoke block runs the real
script as a subprocess and asserts only structural invariants (exit 0,
parseable JSON / <=5 md lines, no raw secret-like values) so it passes
whether the store is locked, live, or missing.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_db_inspect as adi  # noqa: E402

SCRIPT = ROOT / "scripts" / "agent_db_inspect.py"


class MaskTest(unittest.TestCase):
    def test_secret_keys_masked_nested(self):
        payload = {
            "password": "supersecretvalue",
            "nested": {"api_key": "abcdef1234567890"},
            "list": [{"secret": "s3cr3tvalue"}],
            "token": "tok_1234567890",
        }
        out = adi.mask_sensitive(payload)
        self.assertEqual(out["password"], "superse...masked")
        self.assertEqual(out["nested"]["api_key"], "abcdef1...masked")
        self.assertEqual(out["list"][0]["secret"], "s3cr3tv...masked")
        self.assertEqual(out["token"], "tok_123...masked")
        raw = json.dumps(out)
        for s in ("supersecretvalue", "abcdef1234567890",
                  "s3cr3tvalue", "tok_1234567890"):
            self.assertNotIn(s, raw)

    def test_metadata_keys_not_masked(self):
        payload = {"tokenSource": "env:AWX_ADMIN_TOKEN",
                   "passwordEnvSet": True,
                   "hashPrefix": "$2a$10$",
                   "secretCount": 0,
                   "username": "admin"}
        out = adi.mask_sensitive(payload)
        self.assertEqual(out["tokenSource"], "env:AWX_ADMIN_TOKEN")
        self.assertIs(out["passwordEnvSet"], True)
        self.assertEqual(out["hashPrefix"], "$2a$10$")
        self.assertEqual(out["secretCount"], 0)
        self.assertEqual(out["username"], "admin")

    def test_empty_and_none(self):
        self.assertEqual(adi.mask_sensitive({"password": ""})["password"], "")
        self.assertIsNone(adi.mask_sensitive({"password": None})["password"])
        self.assertEqual(adi.mask_sensitive("plain"), "plain")


class PureFnTest(unittest.TestCase):
    def test_is_interest(self):
        self.assertTrue(adi.is_interest("administrators"))
        self.assertTrue(adi.is_interest("LENS_SETTINGS"))
        self.assertTrue(adi.is_interest("conversate_card"))
        self.assertTrue(adi.is_interest("focus_turn"))
        self.assertFalse(adi.is_interest("flyway_schema_history"))
        self.assertFalse(adi.is_interest("random_table"))

    def test_human_size(self):
        self.assertEqual(adi.human_size(0), "0B")
        self.assertEqual(adi.human_size(512), "512B")
        self.assertEqual(adi.human_size(2048), "2.0KB")
        self.assertEqual(adi.human_size(5 * 1024 * 1024), "5.0MB")

    def test_utc_iso(self):
        self.assertIsNone(adi.utc_iso(None))
        self.assertEqual(adi.utc_iso(0), "1970-01-01T00:00:00Z")

    def test_md_line_cap(self):
        p = {"cmd": "status", "dbFile": "x", "exists": True,
             "verdict": "ok", "readVia": "file-jdbc",
             "live": {"tcp": False, "dbLane": {}}, "jdbc": {"state": "probed",
                                                          "locked": False}}
        self.assertLessEqual(len(adi.md_status(p)), 5)
        s = {"cmd": "summary", "via": "file-jdbc", "verdict": "ok",
             "interest": {"administrators": 1}, "missing": []}
        self.assertLessEqual(len(adi.md_summary(s)), 5)


class ClassifyTest(unittest.TestCase):
    def _p(self, **kw):
        base = {"exists": True, "live": {"tcp": False, "dbLane": {}}}
        base.update(kw)
        return base

    def test_live_ok(self):
        v, via, _ = adi.classify(self._p(
            live={"tcp": True, "dbLane": {"ok": True, "httpStatus": 200}},
            jdbc={"locked": True}))
        self.assertEqual((v, via), ("ok", "live-http"))

    def test_file_free(self):
        v, via, _ = adi.classify(self._p(
            jdbc={"locked": False, "jdbcExit": 0}))
        self.assertEqual((v, via), ("ok", "file-jdbc"))

    def test_locked_auth_blocked(self):
        v, _, reason = adi.classify(self._p(
            live={"tcp": True, "dbLane": {"httpStatus": 401,
                                          "reason": "auth-blocked"}},
            jdbc={"locked": True}))
        self.assertEqual(v, "degraded")
        self.assertEqual(reason, "locked+auth-blocked")

    def test_missing_file(self):
        v, _, reason = adi.classify(self._p(exists=False))
        self.assertEqual((v, reason), ("down", "db-file-missing"))


class CliSmokeTest(unittest.TestCase):
    def _run(self, *argv):
        env = dict(os.environ)
        env.pop("AWX_DB_VIA", None)
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *argv],
            capture_output=True, text=True, cwd=str(ROOT),
            timeout=180, env=env)

    def test_status_json(self):
        r = self._run("status")
        self.assertEqual(r.returncode, 0, r.stderr[:500])
        p = json.loads(r.stdout.strip())
        self.assertEqual(p["cmd"], "status")
        for k in ("dbFile", "exists", "live", "verdict", "ok"):
            self.assertIn(k, p)
        self.assertIn(p["verdict"], ("ok", "degraded", "down"))

    def test_status_md(self):
        r = self._run("status", "--md")
        self.assertEqual(r.returncode, 0, r.stderr[:500])
        lines = [l for l in r.stdout.splitlines() if l.strip()]
        self.assertLessEqual(len(lines), 5)
        self.assertTrue(any("verdict" in l for l in lines))

    def test_status_no_probe(self):
        r = self._run("status", "--no-probe")
        self.assertEqual(r.returncode, 0, r.stderr[:500])
        p = json.loads(r.stdout.strip())
        if p.get("exists"):
            self.assertEqual((p.get("jdbc") or {}).get("state"), "skipped")

    def test_summary_json(self):
        r = self._run("summary")
        self.assertEqual(r.returncode, 0, r.stderr[:500])
        p = json.loads(r.stdout.strip())
        self.assertEqual(p["cmd"], "summary")
        for k in ("via", "verdict", "interest", "missing", "ok"):
            self.assertIn(k, p)
        if p["verdict"] == "ok":
            self.assertIsInstance(p["interest"], dict)

    def test_summary_md(self):
        r = self._run("summary", "--md")
        self.assertEqual(r.returncode, 0, r.stderr[:500])
        lines = [l for l in r.stdout.splitlines() if l.strip()]
        self.assertLessEqual(len(lines), 5)

    def test_emit_never_leaks_secret(self):
        # Emit path masks even if an upstream lane forgot to.
        args = SimpleNamespace(md=False)
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = adi.emit({"cmd": "status", "ok": True,
                             "password": "plaintextpw123",
                             "tokenSource": "var/dev-admin-token.txt"}, args)
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertNotIn("plaintextpw123", out)
        self.assertIn("...masked", out)
        self.assertIn("var/dev-admin-token.txt", out)

    def test_bad_command_exit_nonzero(self):
        r = self._run("bogus-cmd")
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=1)
