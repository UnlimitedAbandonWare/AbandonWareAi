"""Small read-only schema/row-batch contract over the existing SQLite export reader.

Only SQLite exports are implemented here. Parquet and Delta are explicitly
unavailable, not empty datasets. Never glob a Delta table's physical files.
Existing H2/live readers and their authentication paths are not changed.

API: with open_dataset(export_dir, table="events", batch_size=1024) as reader:
         for batch in reader.batches(): ...
SQLite source_type/nullability are declared schema metadata, not inferred types.
The transaction pins the SQLite read view; snapshot_version is not a Delta ID.
The CLI emits schema/counts only. API batches contain source values and must
stay within the caller's existing authorization and data-sharing boundaries.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import sqlite3
import stat
from typing import Iterator, Protocol

if __package__:
    from .meta_display_db_export import open_sqlite, quote_ident
else:
    from meta_display_db_export import open_sqlite, quote_ident

MAX_BATCH_ROWS = 65536


class DatasetReadError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ColumnSchema:
    name: str
    source_type: str
    nullable: bool


@dataclass(frozen=True)
class RowBatch:
    schema: tuple[ColumnSchema, ...]
    rows: tuple[tuple, ...]


class DatasetReader(Protocol):
    schema: tuple[ColumnSchema, ...]
    source_format: str
    snapshot_version: int | None

    def batches(self) -> Iterator[RowBatch]: ...
    def close(self) -> None: ...
    def __enter__(self) -> DatasetReader: ...
    def __exit__(self, exc_type, exc, traceback) -> None: ...


def _reject_delta(path: Path) -> None:
    # Any marker is a Delta boundary, including an invalid file or dangling link.
    # Only FileNotFoundError means absent; denied/unavailable probes fail closed.
    for parent in (path, *path.parents):
        try:
            (parent / "_delta_log").lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        raise DatasetReadError("delta_reader_unavailable")


def _local_source(source) -> Path:
    raw = str(source)
    scheme = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*):", raw)
    if raw.startswith(("\\\\", "//")) or (scheme and len(scheme.group(1)) != 1):
        raise DatasetReadError("local_source_required")
    # The existing SQLite helper uses a file URI. Do not reinterpret URI syntax.
    if any(char in raw for char in ("?", "#", "%")):
        raise DatasetReadError("ambiguous_source_path")
    path = Path(source).absolute()
    if any(p.casefold().startswith(".env") or p.casefold() in (".secrets", "auth.json")
           for p in path.parts):
        raise DatasetReadError("sensitive_source_refused")
    _reject_delta(path)
    resolved = path.resolve(strict=True)
    if any(p.casefold().startswith(".env") or p.casefold() in (".secrets", "auth.json")
           for p in resolved.parts):
        raise DatasetReadError("sensitive_source_refused")
    _reject_delta(resolved)
    return resolved


class SQLiteExportReader:
    source_format = "sqlite-export"
    snapshot_version = None

    def __init__(self, connection, cursor, schema, batch_size):
        self._connection = connection
        self._cursor = cursor
        self.schema = schema
        self._batch_size = batch_size
        self._closed = False

    def batches(self) -> Iterator[RowBatch]:
        while True:
            if self._closed:
                raise DatasetReadError("reader_closed")
            try:
                rows = self._cursor.fetchmany(self._batch_size)
            except sqlite3.Error:
                self.close()
                raise DatasetReadError("sqlite_read_failed") from None
            if not rows:
                return
            yield RowBatch(self.schema, tuple(tuple(row) for row in rows))

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                self._cursor.close()
            finally:
                self._connection.close()

    def __enter__(self):
        if self._closed:
            raise DatasetReadError("reader_closed")
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()


def _sqlite_reader(directory: Path, table, columns, batch_size) -> SQLiteExportReader:
    if not isinstance(table, str) or not table:
        raise DatasetReadError("table_required")
    # Resolve and probe the actual file too, so a link cannot hide a Delta parent.
    _local_source(directory / "export.sqlite")
    connection, error = open_sqlite(directory)
    if error or connection is None:
        raise DatasetReadError("sqlite_export_unavailable")
    try:
        connection.execute("BEGIN")
        info = connection.execute("PRAGMA table_info(" + quote_ident(table) + ")").fetchall()
        if not info:
            raise DatasetReadError("table_missing")
        schema = tuple(ColumnSchema(row[1], row[2], not bool(row[3])) for row in info)
        fields = {field.name: field for field in schema}
        if columns is not None:
            if (not isinstance(columns, (list, tuple)) or not columns
                    or any(not isinstance(c, str) or c not in fields for c in columns)
                    or len(set(columns)) != len(columns)):
                raise DatasetReadError("invalid_columns")
            schema = tuple(fields[c] for c in columns)
        sql = "SELECT " + ",".join(quote_ident(f.name) for f in schema)
        cursor = connection.execute(sql + " FROM " + quote_ident(table))
        return SQLiteExportReader(connection, cursor, schema, batch_size)
    except BaseException:
        connection.close()
        raise


def open_dataset(source, *, table=None, columns=None, batch_size=1024) -> DatasetReader:
    """Open a local SQLite export; unsupported/uncertain formats always raise.

    A caller cannot opt out of the Delta check. Parquet is not read by SQLite,
    and missing Delta capability never falls back to a directory scan.
    """
    if type(batch_size) is not int or not 1 <= batch_size <= MAX_BATCH_ROWS:
        raise DatasetReadError("invalid_batch_size")
    try:
        path = _local_source(source)
        mode = path.stat().st_mode
        if stat.S_ISREG(mode):
            if path.suffix.casefold() == ".parquet":
                raise DatasetReadError("parquet_reader_unavailable")
            if path.name != "export.sqlite":
                raise DatasetReadError("unsupported_format")
            directory = path.parent
        elif stat.S_ISDIR(mode):
            directory = path
            try:
                export_mode = (path / "export.sqlite").stat().st_mode
            except FileNotFoundError:
                if any(p.suffix.casefold() == ".parquet" for p in path.iterdir()):
                    raise DatasetReadError("parquet_reader_unavailable") from None
                raise DatasetReadError("unsupported_format") from None
            if not stat.S_ISREG(export_mode):
                raise DatasetReadError("unsupported_format")
        else:
            raise DatasetReadError("unsupported_format")
        return _sqlite_reader(directory, table, columns, batch_size)
    except PermissionError:
        raise DatasetReadError("access_denied") from None
    except FileNotFoundError:
        raise DatasetReadError("source_missing") from None
    except (OSError, sqlite3.Error):
        raise DatasetReadError("source_unavailable") from None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("table", nargs="?")
    parser.add_argument("--columns", nargs="+")
    parser.add_argument("--batch-size", type=int, default=1024)
    args = parser.parse_args(argv)
    try:
        with open_dataset(args.source, table=args.table, columns=args.columns,
                          batch_size=args.batch_size) as reader:
            row_count = batch_count = 0
            for batch in reader.batches():
                row_count += len(batch.rows)
                batch_count += 1
            print(json.dumps({"ok": True, "sourceFormat": reader.source_format,
                              "snapshotVersion": reader.snapshot_version,
                              "schema": [asdict(field) for field in reader.schema],
                              "rowCount": row_count, "batchCount": batch_count}))
            return 0
    except DatasetReadError as error:
        print(json.dumps({"ok": False, "error": error.code}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())