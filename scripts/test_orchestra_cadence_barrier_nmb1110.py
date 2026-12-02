"""nmb1110 fault-masking tests for scripts/orchestra_cadence_barrier.py.

B-class swallows: a swallowed failure must stay visible upstream as
`[NMB] <func>: <ExcType>: <msg<=80>` on stderr while the existing return
contract (return values / exit codes / JSON shape) is preserved.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import orchestra_cadence_barrier as barrier  # noqa: E402


def test_scan_journals_unreadable_journal_is_visible(tmp_path, capsys):
    base = tmp_path / "data" / "agent-handoff" / "codex-autonomy" / "t1"
    base.mkdir(parents=True)
    (base / "journal.json").write_text("{not-json", encoding="utf-8")
    out = barrier._scan_journals(tmp_path, 24.0)
    err = capsys.readouterr().err
    assert "[NMB]" in err and "_scan_journals" in err
    assert out["inProgress"] == 0


def test_devin_session_locks_stat_failure_is_visible(
        tmp_path, monkeypatch, capsys):
    lockdir = tmp_path / "cli" / "session_locks"
    lockdir.mkdir(parents=True)
    (lockdir / "a.lock").write_text("x", encoding="utf-8")
    real_stat = Path.stat
    calls = {}

    def flaky(self, *a, **k):
        key = str(self)
        calls[key] = calls.get(key, 0) + 1
        if self.suffix == ".lock" and calls[key] > 1:
            raise OSError("nmb-forced")
        return real_stat(self, *a, **k)

    monkeypatch.setattr(Path, "stat", flaky)
    out = barrier._devin_session_locks(tmp_path, 24.0)
    err = capsys.readouterr().err
    assert "[NMB]" in err and "_devin_session_locks" in err
    assert out["count"] == 1


def test_signal_check_read_failure_is_visible(tmp_path, monkeypatch, capsys):
    sig = tmp_path / "archive" / "sig-1.json"
    sig.parent.mkdir(parents=True)
    sig.write_text('{"ok": true}', encoding="utf-8")
    real_read = Path.read_text

    def bad_read(self, *a, **k):
        if self == sig:
            raise OSError("nmb-forced-read")
        return real_read(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", bad_read)
    out = barrier._signal_check(tmp_path, "sig-1")
    err = capsys.readouterr().err
    assert "[NMB]" in err and "_signal_check" in err
    assert out["found"] is False


def test_parse_ts_corrupt_value_is_visible(capsys):
    assert barrier._parse_ts("not-a-timestamp") is None
    err = capsys.readouterr().err
    assert "[NMB]" in err and "_parse_ts" in err


def test_parse_ts_empty_stays_quiet(capsys):
    assert barrier._parse_ts("") is None
    assert barrier._parse_ts(None) is None
    assert capsys.readouterr().err == ""
