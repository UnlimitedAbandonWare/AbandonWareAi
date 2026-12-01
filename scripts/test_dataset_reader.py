"""Focused real SQLite contracts; Parquet/Delta capability failures are not read PASS."""
from contextlib import closing
import hashlib
import importlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "scripts" / "dataset_reader.py"
sys.path.insert(0, str(ROOT / "scripts"))


class DatasetReaderContracts(unittest.TestCase):
    def setUp(self):
        self.assertTrue(MODULE.is_file(), "missing schema/row-batch reader capability")
        self.reader = importlib.import_module("dataset_reader")
        self.tmp = tempfile.TemporaryDirectory(prefix="dataset-reader-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "export.sqlite"
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE events (id INTEGER NOT NULL, text TEXT, score REAL)")
            db.executemany("INSERT INTO events VALUES (?,?,?)",
                           [(i, "synthetic-private-" + str(i), i / 2) for i in range(5)])
            db.execute("CREATE TABLE empty_table (value TEXT)")

    def open(self, **kwargs):
        return self.reader.open_dataset(self.root, table="events", **kwargs)

    def assert_code(self, code, callback):
        with self.assertRaises(self.reader.DatasetReadError) as caught:
            callback()
        self.assertEqual(caught.exception.code, code)

    def test_schema_retains_declared_types_and_nullability(self):
        with self.open() as reader:
            self.assertEqual(reader.source_format, "sqlite-export")
            self.assertIsNone(reader.snapshot_version)
            self.assertEqual([(f.name, f.source_type, f.nullable) for f in reader.schema],
                             [("id", "INTEGER", False), ("text", "TEXT", True),
                              ("score", "REAL", True)])

    def test_batches_are_bounded_and_do_not_drop_or_repeat_rows(self):
        with self.open(batch_size=2) as reader:
            batches = list(reader.batches())
            self.assertEqual([len(b.rows) for b in batches], [2, 2, 1])
            self.assertTrue(all(b.schema == reader.schema for b in batches))
            self.assertEqual(sorted(r[0] for b in batches for r in b.rows), list(range(5)))

    def test_projection_preserves_requested_column_order(self):
        with self.open(columns=["text", "id"], batch_size=2) as reader:
            self.assertEqual([f.name for f in reader.schema], ["text", "id"])
            rows = [r for b in reader.batches() for r in b.rows]
            self.assertEqual(sorted(rows), [("synthetic-private-" + str(i), i) for i in range(5)])

    def test_empty_table_keeps_schema_and_has_no_batches(self):
        with self.reader.open_dataset(self.root, table="empty_table") as reader:
            self.assertEqual([f.name for f in reader.schema], ["value"])
            self.assertEqual(list(reader.batches()), [])

    def test_snapshot_does_not_mix_a_concurrent_sqlite_commit(self):
        with self.open(batch_size=2) as reader:
            with closing(sqlite3.connect(self.db)) as writer, writer:
                writer.execute("INSERT INTO events VALUES (99,'later-commit',1)")
            self.assertEqual(sorted(r[0] for b in reader.batches() for r in b.rows), list(range(5)))
        with self.open() as reader:
            self.assertEqual(len([r for b in reader.batches() for r in b.rows]), 6)

    def test_existing_read_only_helper_and_actual_connection_are_used(self):
        original = self.reader.open_sqlite
        with mock.patch.object(self.reader, "open_sqlite", wraps=original) as helper:
            with self.open() as reader:
                list(reader.batches())
            helper.assert_called_once_with(self.root.resolve())

    def test_read_does_not_change_source_bytes(self):
        before = hashlib.sha256(self.db.read_bytes()).hexdigest()
        with self.open(batch_size=1) as reader:
            list(reader.batches())
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).hexdigest(), before)

    def test_missing_table_and_identifier_injection_are_rejected(self):
        self.assert_code("table_missing", lambda: self.reader.open_dataset(
            self.root, table='events"; DROP TABLE events;--'))
        with closing(sqlite3.connect(self.db)) as db, db:
            self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone()[0], 5)

    def test_unknown_and_duplicate_projection_are_rejected(self):
        for columns in (["missing"], ["id", "id"], [], "id"):
            with self.subTest(columns=columns):
                self.assert_code("invalid_columns", lambda: self.open(columns=columns))

    def test_invalid_batch_sizes_are_rejected(self):
        for size in (0, -1, True, 65537, 1.5):
            with self.subTest(size=size):
                self.assert_code("invalid_batch_size", lambda: self.open(batch_size=size))

    def test_close_is_idempotent_and_later_reads_are_rejected(self):
        reader = self.open()
        reader.close()
        reader.close()
        self.assert_code("reader_closed", lambda: list(reader.batches()))

    def test_missing_path_does_not_create_a_database(self):
        path = self.root / "missing"
        self.assert_code("source_missing", lambda: self.reader.open_dataset(path, table="events"))
        self.assertFalse(path.exists())

    def test_delta_marker_never_falls_back_to_existing_sqlite(self):
        (self.root / "_delta_log").mkdir()
        with mock.patch.object(self.reader, "open_sqlite", side_effect=AssertionError("fallback")):
            self.assert_code("delta_reader_unavailable", lambda: self.open())

    def test_invalid_delta_marker_still_fails_closed(self):
        (self.root / "_delta_log").write_text("not-a-log-directory", encoding="utf-8")
        self.assert_code("delta_reader_unavailable", lambda: self.open())

    def test_parquet_member_of_delta_is_not_treated_as_plain_parquet(self):
        (self.root / "_delta_log").mkdir()
        partition = self.root / "part=1"
        partition.mkdir()
        path = partition / "part.parquet"
        path.write_bytes(b"capability-denial-fixture-not-a-parquet-read")
        self.assert_code("delta_reader_unavailable", lambda: self.reader.open_dataset(path))

    def test_log_probe_permission_denial_is_not_absence(self):
        original = Path.lstat
        def denied(path, *args, **kwargs):
            if path == self.root / "_delta_log":
                raise PermissionError("synthetic access denial")
            return original(path, *args, **kwargs)
        with mock.patch.object(Path, "lstat", denied):
            self.assert_code("access_denied", lambda: self.open())

    def test_plain_parquet_reports_unavailable_without_claiming_a_read(self):
        path = self.root / "plain.parquet"
        path.write_bytes(b"capability-denial-fixture-not-a-parquet-read")
        self.assert_code("parquet_reader_unavailable", lambda: self.reader.open_dataset(path))

    def test_remote_locations_are_not_opened(self):
        for path in ("https://example.invalid/data", r"\\server\share\data"):
            with self.subTest(path=path):
                self.assert_code("local_source_required", lambda: self.reader.open_dataset(path))

    def test_percent_encoded_path_is_not_reinterpreted_by_sqlite_uri(self):
        directory = self.root / "bundle%23name"
        directory.mkdir()
        (directory / "export.sqlite").write_bytes(self.db.read_bytes())
        self.assert_code("ambiguous_source_path", lambda: self.reader.open_dataset(directory, table="events"))

    def test_resolved_sensitive_target_is_rejected_before_open(self):
        target = self.root / ".secrets" / "export.sqlite"
        with mock.patch.object(Path, "resolve", return_value=target):
            self.assert_code("sensitive_source_refused", lambda: self.open())

    def test_cli_outputs_schema_and_counts_without_raw_rows(self):
        run = subprocess.run([sys.executable, "-B", str(MODULE), str(self.root), "events",
                              "--batch-size", "2"], capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(run.stdout)
        self.assertEqual((result["rowCount"], result["batchCount"]), (5, 3))
        self.assertEqual(result["sourceFormat"], "sqlite-export")
        self.assertNotIn("synthetic-private", run.stdout)
        self.assertNotIn("rows", result)

    def test_cli_unsupported_source_is_an_error_not_empty_success(self):
        path = self.root / "plain.parquet"
        path.write_bytes(b"capability-denial-fixture-not-a-parquet-read")
        run = subprocess.run([sys.executable, "-B", str(MODULE), str(path)],
                             capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 2, run.stderr)
        result = json.loads(run.stdout)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "parquet_reader_unavailable")
        self.assertNotIn("rowCount", result)


if __name__ == "__main__":
    unittest.main()