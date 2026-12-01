"""nmb1110 — silent-failure regression tests for agent_recovery_status.py.

Proves that a swallowed exception in _journal_summary can no longer turn an
unreadable journal timestamp into a fake "recent" verdict: the failure must
surface as an [NMB] stderr line and a non-"recent" suggestion.
"""
import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "agent_recovery_status", HERE / "agent_recovery_status.py")
ars = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ars)


def _fake_journal(tasks):
    def fake_run(cmd, timeout=60, allowed_exit_codes=(0,)):
        return {"tasks": tasks}, None
    return fake_run


def test_bad_timestamp_failure_is_visible_not_recent(monkeypatch, capsys):
    monkeypatch.setattr(ars, "_run", _fake_journal([
        {"taskId": "t-bad-ts", "agent": "x", "status": "in_progress",
         "updatedAtUtc": "not-a-date", "purpose": "p"}]))
    out = ars._journal_summary(ars.ROOT)
    assert out["status"] == "ok"
    row = out["journals"][0]
    assert row["ageHours"] is None
    assert row["suggestion"] != "recent"
    assert "[NMB]" in capsys.readouterr().err


def test_naive_timestamp_does_not_crash_summary(monkeypatch, capsys):
    # "2026-11-01T00:00:00" (no Z) parses naive; now - naive raises TypeError
    # which the narrow except ValueError misses -> whole status crashes.
    monkeypatch.setattr(ars, "_run", _fake_journal([
        {"taskId": "t-naive-ts", "agent": "x", "status": "in_progress",
         "updatedAtUtc": "2026-11-01T00:00:00", "purpose": "p"}]))
    out = ars._journal_summary(ars.ROOT)
    assert out["status"] == "ok"
    assert "[NMB]" in capsys.readouterr().err


def test_good_timestamp_keeps_recent_suggestion(monkeypatch, capsys):
    monkeypatch.setattr(ars, "_run", _fake_journal([
        {"taskId": "t-ok", "agent": "x", "status": "in_progress",
         "updatedAtUtc": "2999-01-01T00:00:00Z", "purpose": "p"}]))
    out = ars._journal_summary(ars.ROOT)
    assert out["journals"][0]["suggestion"] == "recent"
