"""Synthetic failure reporting and waiter admission regressions; no live processes."""
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_auto_unblock as cau
import lease_conflict_autoflow as flow


def diagnostic(capsys, stage):
    """Require a machine-readable cause without raw exception content."""
    captured = capsys.readouterr()
    rows = [json.loads(line) for line in captured.err.splitlines()]
    assert captured.out == ""
    assert len(rows) == 1
    assert rows[0]["stage"] == stage
    assert rows[0]["schemaVersion"] == "awx.codex-diagnostic.v1"
    assert "private-detail" not in captured.err
    return rows[0]


def test_authoritative_failure_reports_cause_before_compatible_fallback(tmp_path, capsys):
    with patch.object(flow, "scan_report", side_effect=RuntimeError("private-detail")) as scan:
        result = cau.lease_wait(["scripts/example.py"], tmp_path / "locks",
                                root=tmp_path, dry_run=True)
    scan.assert_called_once()
    assert result["result"] == "free"
    assert result["ownsTargets"] is False
    assert diagnostic(capsys, "authoritative-scan")["errorType"] == "RuntimeError"


def test_authoritative_import_failure_reports_cause(tmp_path, capsys):
    with patch.dict(sys.modules, {"lease_conflict_autoflow": None}):
        assert cau._scan_authoritative(tmp_path, ["scripts/example.py"]) is None
    assert diagnostic(capsys, "authoritative-import")["errorType"] == "ModuleNotFoundError"


@pytest.mark.parametrize("error", [PermissionError("private-detail"),
                                   subprocess.TimeoutExpired("private-detail", 30)])
def test_heartbeat_exception_keeps_return_contract_and_cause(tmp_path, capsys, error):
    with patch.object(cau.subprocess, "run", side_effect=error) as run:
        assert cau._default_heartbeat("synthetic-task", tmp_path) is None
    run.assert_called_once()
    assert diagnostic(capsys, "heartbeat")["errorType"] == type(error).__name__


@pytest.mark.parametrize("code", [7, 401, 403, 429])
def test_heartbeat_child_failure_is_reported_without_retry(tmp_path, capsys, code):
    child = subprocess.CompletedProcess([], code, stdout="private-detail", stderr="private-detail")
    with patch.object(cau.subprocess, "run", return_value=child) as run:
        assert cau._default_heartbeat("synthetic-task", tmp_path) == code
    run.assert_called_once()
    assert diagnostic(capsys, "heartbeat")["exitCode"] == code


def test_successful_heartbeat_stays_quiet(tmp_path, capsys):
    with patch.object(cau.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)):
        assert cau._default_heartbeat("synthetic-task", tmp_path) == 0
    assert capsys.readouterr().err == ""


def test_waiter_inventory_denied_never_grants_turn(tmp_path, capsys):
    with patch.object(Path, "glob", side_effect=PermissionError("private-detail")):
        assert cau._waiter_turn_mine(tmp_path / "mine.json") is False
    assert diagnostic(capsys, "waiter-inventory")["errorType"] == "PermissionError"


def test_waiter_read_denied_never_grants_turn(tmp_path, capsys):
    ticket = tmp_path / "mine.json"
    ticket.write_text("{}", encoding="utf-8")
    with patch.object(Path, "read_text", side_effect=PermissionError("private-detail")):
        assert cau._waiter_turn_mine(ticket) is False
    assert diagnostic(capsys, "waiter-own-record")["errorType"] == "PermissionError"


def test_peer_waiter_read_denied_never_grants_turn(tmp_path, capsys):
    own = tmp_path / "mine.json"
    payload = '{"createdAtUtc":"2026-01-01T00:00:00Z","expiresAtUtc":"2099-01-01T00:00:00Z"}'
    own.write_text(payload, encoding="utf-8")
    (tmp_path / "peer.json").write_text("{}", encoding="utf-8")
    native = Path.read_text

    def read(path, *args, **kwargs):
        if path.name == "peer.json":
            raise PermissionError("private-detail")
        return native(path, *args, **kwargs)

    with patch.object(Path, "read_text", read):
        assert cau._waiter_turn_mine(own) is False
    assert diagnostic(capsys, "waiter-peer-record")["errorType"] == "PermissionError"


def test_pending_write_failure_is_visible(tmp_path, capsys):
    with patch.object(Path, "write_text", side_effect=PermissionError("private-detail")):
        assert cau.write_pending(tmp_path, "synthetic-wait", {"waitState": "WAITING"}) is None
    assert diagnostic(capsys, "pending-record")["errorType"] == "PermissionError"


def test_waiter_cleanup_failure_is_visible_without_changing_result(tmp_path, capsys):
    ticket = tmp_path / "ticket.json"
    with patch.object(cau, "_waiter_ticket", return_value=ticket), \
         patch.object(cau, "_waiter_turn_mine", return_value=True), \
         patch.object(Path, "unlink", side_effect=PermissionError("private-detail")):
        result = cau.lease_wait(["example.py"], tmp_path, enqueue=True,
                                scanner=lambda _: {"result": "free", "free": [], "live": [], "stale": []})
    assert result["result"] == "free"
    assert diagnostic(capsys, "waiter-cleanup")["errorType"] == "PermissionError"
