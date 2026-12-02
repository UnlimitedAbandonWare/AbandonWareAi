"""Authorization stays explicit; only the two pinned local F01 base migrations."""
import contextlib
import hashlib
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


class F01BaseMigrationGateTest(unittest.TestCase):
    def args(self, **overrides):
        migration = db.ROOT / "main/resources/db/migration/V20260912_03__job_idempotency.sql"
        values = dict(file=str(migration), allow_tables=["awx_jobs,awx_job_results"],
                      approved_migration_sha256=hashlib.sha256(migration.read_bytes()).hexdigest(),
                      db_path=str(db.DEFAULT_DB_BASE), dry_run=True, i_mean_it=False, pretty=False)
        values.update(overrides)
        return SimpleNamespace(**values)

    def invoke(self, args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(db, "require_ready") as ready:
            code = db.cmd_apply(args)
            ready.assert_not_called()
        return code, json.loads(out.getvalue())

    def test_exact_approved_additive_migration_is_planned_without_db_access(self):
        code, result = self.invoke(self.args())
        self.assertEqual(0, code)
        self.assertTrue(result["wouldApply"])
        self.assertEqual(3, result["statementCount"])

    def test_default_apply_still_denies_alter(self):
        code, result = self.invoke(self.args(approved_migration_sha256=None))
        self.assertEqual(5, code)
        self.assertFalse(result["wouldApply"])

    def test_separately_approved_receipt_proposal_requires_its_table_allowlist(self):
        migration = db.ROOT / "docs/diagnostics/f01b-understanding-receipt-proposal.sql"
        args = self.args(file=str(migration),
                        approved_migration_sha256=hashlib.sha256(migration.read_bytes()).hexdigest())
        code, result = self.invoke(args)
        self.assertEqual("approved-migration-table-allowlist-required", result["reason"])
        self.assertNotEqual(0, code)
        args.allow_tables = ["awx_jobs,awx_job_results,awx_understanding_receipts"]
        code, result = self.invoke(args)
        self.assertEqual(0, code)
        self.assertTrue(result["wouldApply"])
        self.assertEqual(10, result["statementCount"])

    def test_wrong_hash_is_denied(self):
        code, result = self.invoke(self.args(approved_migration_sha256="0" * 64))
        self.assertEqual("approved-migration-identity-mismatch", result["reason"])
        self.assertNotEqual(0, code)

    def test_noncanonical_database_is_denied(self):
        code, result = self.invoke(self.args(db_path=str(db.ROOT / "var/shared/lmsdb")))
        self.assertEqual("approved-migration-local-store-required", result["reason"])
        self.assertNotEqual(0, code)

    def test_missing_explicit_local_database_is_denied(self):
        with patch.dict(os.environ, {"LMS_DB_URL": "jdbc:postgresql://example.invalid/shared"}):
            code, result = self.invoke(self.args(db_path=None))
        self.assertEqual("approved-migration-local-store-required", result["reason"])
        self.assertNotEqual(0, code)

    def test_copy_or_modified_sql_is_not_an_approved_migration(self):
        with tempfile.TemporaryDirectory() as directory:
            sql = Path(directory) / "V20260912_03__job_idempotency.sql"
            sql.write_text("ALTER TABLE awx_jobs DROP COLUMN payload;", encoding="utf-8")
            code, result = self.invoke(self.args(file=str(sql),
                approved_migration_sha256=hashlib.sha256(sql.read_bytes()).hexdigest()))
        self.assertEqual("approved-migration-identity-mismatch", result["reason"])
        self.assertNotEqual(0, code)


class FocusMemoryMigrationGateTest(unittest.TestCase):
    """A single Focus ALTER cannot become a general migration escape hatch."""
    SQL_PATH = "data/agent-handoff/codex-autonomy/focus-memory-tiered-migration-01a129ce/nullable-memory-tier.sql"
    SQL_SHA = "f7132bd139923458050e91722d7add9a9f866475b8925798b9ab5b2f02c2840c"

    def args(self, **overrides):
        values = dict(file=str(db.ROOT / self.SQL_PATH), allow_tables=["focus_memory_fact"],
                      approved_migration_sha256=self.SQL_SHA, db_path=str(db.DEFAULT_DB_BASE),
                      dry_run=True, i_mean_it=False, pretty=False)
        values.update(overrides)
        return SimpleNamespace(**values)

    invoke = F01BaseMigrationGateTest.invoke

    def test_exact_focus_migration_plans_one_correct_table_without_db_access(self):
        code, result = self.invoke(self.args())
        self.assertEqual(0, code)
        self.assertTrue(result["wouldApply"])
        self.assertEqual(1, result["statementCount"])
        self.assertEqual("focus_memory_fact", result["statements"][0]["targetTable"])
        self.assertEqual(["focus_memory_fact"], result["writeAllowlist"])

    def test_default_apply_still_denies_focus_alter(self):
        code, result = self.invoke(self.args(approved_migration_sha256=None))
        self.assertEqual(5, code)
        self.assertFalse(result["wouldApply"])

    def test_wrong_focus_approval_hash_is_denied(self):
        code, result = self.invoke(self.args(approved_migration_sha256="0" * 64))
        self.assertEqual(5, code)
        self.assertEqual("approved-migration-identity-mismatch", result["reason"])

    def test_exact_bytes_copied_to_another_path_are_denied(self):
        with tempfile.TemporaryDirectory() as directory:
            copied = Path(directory) / "nullable-memory-tier.sql"
            copied.write_bytes((db.ROOT / self.SQL_PATH).read_bytes())
            code, result = self.invoke(self.args(file=str(copied)))
        self.assertEqual(5, code)
        self.assertEqual("approved-migration-identity-mismatch", result["reason"])

    def test_modified_registered_sql_and_extra_statements_are_denied(self):
        for sql in [b'ALTER TABLE "PUBLIC"."focus_memory_fact" ADD COLUMN other VARCHAR(16) NULL;\n',
                    b'ALTER TABLE administrators ADD COLUMN memory_tier VARCHAR(16);\n',
                    (db.ROOT / self.SQL_PATH).read_bytes() + b'DELETE FROM administrators;\n']:
            for supplied_hash in [self.SQL_SHA, hashlib.sha256(sql).hexdigest()]:
                with self.subTest(sqlHash=hashlib.sha256(sql).hexdigest()[:12], supplied=supplied_hash[:12]):
                    with patch.object(Path, "read_bytes", return_value=sql):
                        code, result = self.invoke(self.args(approved_migration_sha256=supplied_hash))
                    self.assertEqual(5, code)
                    self.assertEqual("approved-migration-identity-mismatch", result["reason"])

    def test_only_explicit_canonical_store_is_accepted(self):
        for path in [None, str(db.ROOT / "var/shared/lmsdb"), str(db.DEFAULT_DB_BASE) + ";INIT=bad"]:
            with self.subTest(path=path), patch.dict(os.environ, {"LMS_DB_URL": "jdbc:h2:file:/other/INIT;INIT=bad"}):
                code, result = self.invoke(self.args(db_path=path))
            self.assertEqual(5, code)
            self.assertEqual("approved-migration-local-store-required", result["reason"])

    def test_focus_allowlist_must_be_explicit_and_exclusive(self):
        for tables in [None, [], ["awx_jobs,awx_job_results"],
                       ["focus_memory_fact,administrators"], ["focus_memory_fact,awx_jobs"]]:
            with self.subTest(tables=tables):
                code, result = self.invoke(self.args(allow_tables=tables))
            self.assertEqual(5, code)
            self.assertEqual("approved-migration-table-allowlist-required", result["reason"])

    def test_existing_csv_casefold_and_explicit_mv_db_path_are_supported(self):
        code, result = self.invoke(self.args(allow_tables=[" FOCUS_MEMORY_FACT "],
                                            db_path=str(db.DEFAULT_DB_BASE) + ".mv.db"))
        self.assertEqual(0, code)
        self.assertEqual(["focus_memory_fact"], result["writeAllowlist"])

    def test_resolved_sql_alias_to_another_file_is_denied(self):
        original = Path.resolve
        migration = db.ROOT / self.SQL_PATH
        def resolve(path, *args, **kwargs):
            return db.ROOT / "other.sql" if path == migration else original(path, *args, **kwargs)
        with patch.object(Path, "resolve", resolve):
            code, result = self.invoke(self.args())
        self.assertEqual(5, code)
        self.assertEqual("approved-migration-identity-mismatch", result["reason"])

    def test_resolved_database_parent_alias_is_denied(self):
        original = Path.resolve
        def resolve(path, *args, **kwargs):
            return db.ROOT / "other" if path == db.DEFAULT_DB_BASE.parent else original(path, *args, **kwargs)
        with patch.object(Path, "resolve", resolve):
            code, result = self.invoke(self.args())
        self.assertEqual(5, code)
        self.assertEqual("approved-migration-local-store-required", result["reason"])

    def test_without_i_mean_it_only_a_dry_plan_is_returned(self):
        code, result = self.invoke(self.args(dry_run=False))
        self.assertEqual(0, code)
        self.assertTrue(result["dryRun"])
        self.assertTrue(result["wouldApply"])
        self.assertNotIn("applied", result)

    def test_locked_readiness_returns_exit3_without_sql_runner(self):
        out = io.StringIO()
        locked = {"cmd": "apply", "reason": "locked", "_exit": 3}
        with contextlib.redirect_stdout(out), \
                patch.object(db, "require_ready", return_value=(None, None, locked)), \
                patch.object(db, "run_runscript") as runner:
            code = db.cmd_apply(self.args(dry_run=False, i_mean_it=True))
        result = json.loads(out.getvalue())
        self.assertEqual(3, code)
        self.assertEqual(3, result["exitCode"])
        self.assertEqual("locked", result["reason"])
        self.assertFalse(result["ok"])
        self.assertFalse(result.get("applied", False))
        self.assertEqual("focus_memory_fact", result["statements"][0]["targetTable"])
        runner.assert_not_called()

    def test_explicit_apply_routes_exact_sql_through_existing_runner_only(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                patch.object(db, "require_ready", return_value=({"url": "synthetic-only"}, "fake.jar", None)), \
                patch.object(db, "run_runscript", return_value=(0, "", "")) as runner:
            code = db.cmd_apply(self.args(dry_run=False, i_mean_it=True))
        result = json.loads(out.getvalue())
        self.assertEqual(0, code)
        self.assertTrue(result["applied"])
        self.assertEqual("focus_memory_fact", result["statements"][0]["targetTable"])
        runner.assert_called_once_with("fake.jar", "synthetic-only",
                                      'ALTER TABLE "PUBLIC"."focus_memory_fact" ADD COLUMN "memory_tier" VARCHAR(16) NULL;\n')


if __name__ == "__main__":
    unittest.main()
