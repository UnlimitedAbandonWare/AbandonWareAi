"""Bounded parallel-lane discovery must expose safe causes, without changing APIs."""
import json
from pathlib import Path
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_parallel_lib as lib


def diagnostics(capsys):
    """Decode stderr diagnostics and reject accidental private detail exposure."""
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "private-detail" not in captured.err
    rows = [json.loads(line) for line in captured.err.splitlines()]
    assert rows
    assert all(row["schemaVersion"] == "awx.codex-diagnostic.v1" for row in rows)
    return rows


def test_json_read_denied_reports_category_and_keeps_none(tmp_path, capsys):
    with patch.object(Path, "read_bytes", side_effect=PermissionError("private-detail")):
        assert lib._read_json(tmp_path / "record.json") is None
    assert diagnostics(capsys) == [{"schemaVersion": "awx.codex-diagnostic.v1",
                                  "component": "codex_parallel_lib", "stage": "json-read",
                                  "errorType": "PermissionError"}]


def test_optional_missing_json_stays_quiet(tmp_path, capsys):
    assert lib._read_json(tmp_path / "absent.json") is None
    assert capsys.readouterr().err == ""


def test_invalid_json_reports_category(tmp_path, capsys):
    record = tmp_path / "record.json"
    record.write_text("{private-detail", encoding="utf-8")
    assert lib._read_json(record) is None
    assert diagnostics(capsys)[0]["errorType"] == "JSONDecodeError"


def journal_file(root, task):
    """Create a bounded valid journal in the synthetic root."""
    path = root / lib.JOURNAL_BASE / task / "journal.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"schemaVersion": lib.JOURNAL_SCHEMA,
                               "taskId": task, "status": "in_progress",
                               "updatedAtUtc": "2026-01-01T00:00:00+00:00"}), encoding="utf-8")
    return path


def test_denied_journal_metadata_reports_once_and_never_reads_payload(tmp_path, capsys):
    for task in ("first", "second", "third"):
        journal_file(tmp_path, task)
    stats = {}
    with patch.object(lib, "journal_metadata", side_effect=PermissionError("private-detail")), \
         patch.object(Path, "open", side_effect=AssertionError("must not retry as payload")):
        assert list(lib.recent_journals(tmp_path, 3, diagnostics=stats)) == []
    assert stats["metadata_errors"] == 3
    assert stats["payload_reads"] == 0
    rows = diagnostics(capsys)
    assert len(rows) == 1
    assert rows[0]["stage"] == "journal-metadata"
    assert rows[0]["errorType"] == "PermissionError"


def test_denied_journal_payload_reports_category(tmp_path, capsys):
    journal_file(tmp_path, "first")
    metadata = {"schemaVersion": lib.JOURNAL_SCHEMA, "status": "in_progress",
                "updatedAtUtc": "2026-01-01T00:00:00+00:00"}
    with patch.object(lib, "journal_metadata", return_value=metadata), \
         patch.object(Path, "open", side_effect=PermissionError("private-detail")):
        assert list(lib.recent_journals(tmp_path, 1)) == []
    assert diagnostics(capsys)[0]["stage"] == "journal-payload"


def test_native_manifest_summary_failure_is_visible_and_fail_closed(tmp_path, capsys):
    with patch.object(lib, "lease_summary", side_effect=lib.ScopeError("private-detail")):
        assert lib._native_manifest_leases(tmp_path) == {}
    assert diagnostics(capsys)[0]["stage"] == "native-lease-summary"


def test_heartbeat_sidecar_failure_reports_category(tmp_path, capsys):
    lease = {"expiresAtUtc": "2020-01-01T00:00:00Z", "_leaseFile": str(tmp_path / "lease.json")}
    with patch.object(Path, "read_bytes", side_effect=PermissionError("private-detail")):
        assert lib.lease_lifecycle(lease) == "stale"
    assert diagnostics(capsys)[0]["stage"] == "lease-lifetime"
