"""test_devin_brief_refill_nmb1110.py - fault-masking (NMB) tests.

B-class swallow points must surface a failure upward: a one-line
'[NMB] <func>: <ExcType>: <msg>' on stderr and an entry in the JSON
payload 'errors' field, while keeping the existing return contract.
A-class best-effort points (missing optional file) stay quiet.
Run: python -B -m pytest scripts/test_devin_brief_refill.py scripts/test_devin_brief_refill_nmb1110.py -q
"""
import builtins
import io
import json
import os
import sys
from contextlib import redirect_stderr, redirect_stdout

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devin_brief_refill as ref  # noqa: E402


def _err():
    buf = io.StringIO()
    return buf, redirect_stderr(buf)


# ---- B1: _read() swallows non-ENOENT OSError -> empty result ----------------

def test_read_permission_error_is_visible(tmp_path, monkeypatch):
    p = tmp_path / "state.json"
    p.write_text("{}", encoding="utf-8")
    real_open = builtins.open

    def boom(path, *a, **k):
        if os.path.abspath(str(path)) == os.path.abspath(str(p)):
            raise PermissionError(13, "Permission denied", str(path))
        return real_open(path, *a, **k)

    monkeypatch.setattr(builtins, "open", boom)
    buf, ctx = _err()
    with ctx:
        out = ref._read(str(p))
    assert out == ""  # contract kept
    assert "[NMB] _read:" in buf.getvalue()


def test_read_missing_file_stays_quiet(tmp_path):
    buf, ctx = _err()
    with ctx:
        out = ref._read(str(tmp_path / "absent.json"))
    assert out == ""
    assert "[NMB]" not in buf.getvalue()  # A-class: absent optional input


# ---- B2: state_ran() corrupt state.json -> {} (duplicates look fresh) -------

def test_state_ran_corrupt_json_is_visible(tmp_path):
    p = tmp_path / "state.json"
    p.write_text("{ not json", encoding="utf-8")
    buf, ctx = _err()
    with ctx:
        installed_at, names, hashes = ref.state_ran(str(p))
    assert (installed_at, names, hashes) == (None, set(), set())
    assert "[NMB] state_ran:" in buf.getvalue()


def test_state_ran_missing_file_stays_quiet(tmp_path):
    buf, ctx = _err()
    with ctx:
        ref.state_ran(str(tmp_path / "absent.json"))
    assert "[NMB]" not in buf.getvalue()  # fresh install = empty, not an error


# ---- B3: pinned_files() bad lock JSON -> lock's pins silently dropped -------

def test_pinned_files_bad_lock_json_is_visible(tmp_path):
    p = tmp_path / "lock0.json"
    p.write_text("{ broken", encoding="utf-8")
    buf, ctx = _err()
    with ctx:
        out = ref.pinned_files([str(p)])
    assert out == set()
    assert "[NMB] pinned_files:" in buf.getvalue()


# ---- B4: listdir failures -> empty scans ----------------------------------

def test_active_locks_listdir_error_is_visible(monkeypatch, tmp_path):
    def boom(_):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(ref.os, "listdir", boom)
    buf, ctx = _err()
    with ctx:
        out = ref.active_locks(str(tmp_path))
    assert out == []
    assert "[NMB] active_locks:" in buf.getvalue()


def test_run_names_listdir_error_is_visible(monkeypatch, tmp_path):
    def boom(_):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(ref.os, "listdir", boom)
    buf, ctx = _err()
    with ctx:
        out = ref.run_names(str(tmp_path))
    assert out == []
    assert "[NMB] run_names:" in buf.getvalue()


# ---- B5: max_concurrent() unreadable/invalid config -> 0 (fake NO_REFILL) --

def test_max_concurrent_bad_config_is_visible(tmp_path):
    p = tmp_path / "dispatch.config.json"
    p.write_text("not json", encoding="utf-8")
    buf, ctx = _err()
    with ctx:
        out = ref.max_concurrent(str(p))
    assert out == 0
    assert "[NMB] max_concurrent:" in buf.getvalue()


# ---- B6: bad --auto-since silently widens eligibility to epoch -------------

def test_main_auto_since_parse_error_is_visible(tmp_path):
    locks = tmp_path / "locks"
    dl = tmp_path / "dl"
    runs = tmp_path / "runs"
    out_dir = tmp_path / "out"
    for d in (locks, dl, runs, out_dir):
        d.mkdir()
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"maxConcurrent": 0}), encoding="utf-8")
    argv = [
        "--config", str(cfg), "--locks-dir", str(locks),
        "--runs-dir", str(runs), "--downloads-dir", str(dl),
        "--queue-file", str(tmp_path / "q.md"),
        "--evergreen-file", str(tmp_path / "e.md"),
        "--state-file", str(tmp_path / "s.json"),
        "--digest-index", str(tmp_path / "i.md"),
        "--channel-file", str(tmp_path / "c.md"),
        "--handoff-dir", str(tmp_path / "h"),
        "--out-dir", str(out_dir),
        "--auto-since", "not-a-date",
    ]
    buf, ctx = _err()
    with ctx:
        rc = ref.main(argv)
    assert rc == 0
    assert "[NMB]" in buf.getvalue()


# ---- JSON payload exposes collected warnings -------------------------------

def test_main_json_payload_has_errors_field(tmp_path):
    locks = tmp_path / "locks"
    dl = tmp_path / "dl"
    runs = tmp_path / "runs"
    out_dir = tmp_path / "out"
    for d in (locks, dl, runs, out_dir):
        d.mkdir()
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"maxConcurrent": 10}), encoding="utf-8")
    state = tmp_path / "s.json"
    state.write_text("{ bad json", encoding="utf-8")  # -> state_ran warns
    argv = [
        "--config", str(cfg), "--locks-dir", str(locks),
        "--runs-dir", str(runs), "--downloads-dir", str(dl),
        "--queue-file", str(tmp_path / "q.md"),
        "--evergreen-file", str(tmp_path / "e.md"),
        "--state-file", str(state),
        "--digest-index", str(tmp_path / "i.md"),
        "--channel-file", str(tmp_path / "c.md"),
        "--handoff-dir", str(tmp_path / "h"),
        "--out-dir", str(out_dir), "--json",
    ]
    sbuf = io.StringIO()
    ebuf, ectx = _err()
    with redirect_stdout(sbuf), ectx:
        rc = ref.main(argv)
    assert rc == 0
    payload = json.loads(sbuf.getvalue()[sbuf.getvalue().index("{"):])
    assert any("[NMB]" in e for e in payload.get("errors", []))
