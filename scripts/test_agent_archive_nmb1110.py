#!/usr/bin/env python3
"""nmb1110: swallowed failures in agent_archive must stay visible.

Each test forces a real failure at a classified-B swallow point and asserts
the failure is reported upward: a stderr '[NMB] <func>: ...' line and/or a
conservative (safe-direction) verdict instead of a fake success/empty result.
"""
import builtins
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_archive as aa

OLD = time.time() - 30 * 24 * 3600


def _tree(root):
    for d in ("docs/diagnostics", "data/agent-handoff/task-a", "var/debug",
              "build/reports", "scripts", "scripts/__pycache__"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    return root


def _w(root, rel, data=b"x", mtime=OLD):
    p = os.path.join(root, rel.replace("/", os.sep))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    os.utime(p, (mtime, mtime))
    return p


def _aux(tmp_path):
    # 'aux' is a reserved device name on Windows — use 'auxdir'
    ext = tmp_path / "auxdir"
    ext.mkdir(exist_ok=True)
    tracked = ext / "tracked.txt"
    tracked.write_text("", encoding="utf-8")
    skip = ext / "skip.json"
    skip.write_text('{"skipPrefixes": []}', encoding="utf-8")
    return str(tracked), str(skip)


def test_head_text_unreadable_reports_nmb(capsys):
    # B: unreadable file must not look like an empty file
    missing = os.path.join("C:\\", "__nmb_no_such_dir__", "x.md")
    assert aa.head_text(missing) == ""
    assert "[NMB] head_text" in capsys.readouterr().err


def test_collect_ref_map_unreadable_doc_reports_nmb(tmp_path, monkeypatch,
                                                  capsys):
    # B: a ref doc that cannot be opened must not vanish silently
    root = _tree(str(tmp_path))
    _w(root, "blocked.md", b"ref to scripts/tool_a.py")
    real_open = builtins.open

    def fake_open(path, *a, **kw):
        if str(path).endswith("blocked.md"):
            raise OSError("denied")
        return real_open(path, *a, **kw)

    monkeypatch.setattr(builtins, "open", fake_open)
    aa.collect_ref_map(root)
    assert "[NMB] collect_ref_map" in capsys.readouterr().err


def test_live_pids_tasklist_failure_reports_nmb(monkeypatch, capsys):
    # B: tasklist failure must not be indistinguishable from "no live pids"
    def boom(*a, **kw):
        raise OSError("tasklist exploded")

    monkeypatch.setattr(subprocess, "run", boom)
    pids = aa.live_pids(".")
    assert pids is None
    assert "[NMB] live_pids" in capsys.readouterr().err


def test_pid_file_survives_when_pid_list_unavailable(tmp_path, monkeypatch):
    # B: unknown pid-liveness must keep .pid files (same as unreadable-pid),
    # never silently mark live daemons as dead-process-pid -> DELETE
    root = _tree(str(tmp_path))
    tracked, skip = _aux(tmp_path)
    _w(root, "var/debug/zz-agent-99999.pid", b"99999")
    monkeypatch.setattr(aa, "live_pids", lambda _root: None)
    rows = aa.scan(root, tracked_file=tracked, skip_file=skip)
    row = {r["path"]: r for r in rows}["var/debug/zz-agent-99999.pid"]
    assert row["bin"] == "KEEP-LIVE"
    assert row["why"] == "pid-list-unavailable"


def test_ensure_sha_failure_reports_nmb(tmp_path, monkeypatch, capsys):
    # B: hash failure on a DELETE/COLD candidate must not be silent
    root = _tree(str(tmp_path))
    tracked, skip = _aux(tmp_path)
    _w(root, "scripts/__pycache__/x.pyc", b"pyc-bytes")

    def boom(_p):
        raise OSError("hash read failed")

    monkeypatch.setattr(aa, "sha256_file", boom)
    rows = aa.scan(root, tracked_file=tracked, skip_file=skip)
    assert "[NMB] ensure_sha" in capsys.readouterr().err
    row = {r["path"]: r for r in rows}["scripts/__pycache__/x.pyc"]
    assert row["sha256"] is None


def test_find_missing_catalog_reports_nmb(tmp_path, capsys):
    # B: unreadable catalog must not masquerade as "0 hits" success
    root = _tree(str(tmp_path))
    catalog = str(tmp_path / "no-such-catalog.jsonl")
    rc = aa.main(["find", "anything", "--root", root, "--catalog", catalog])
    assert rc == 0
    assert "[NMB] cmd_find" in capsys.readouterr().err


def test_prune_sha_failure_reports_nmb(tmp_path, monkeypatch, capsys):
    # B: sha refresh failure on a file about to be deleted must be visible
    root = _tree(str(tmp_path))
    _w(root, "var/debug/x.bin", b"j")
    catalog = tmp_path / "catalog.jsonl"
    row = {"path": "var/debug/x.bin", "kind": "file", "bin": "DELETE",
           "why": "cold", "size": 1, "mtime": OLD, "sha256": None,
           "original": None, "topic": "x", "tags": [], "score": 0,
           "parts": {}, "referenced_by": [], "tracked": False,
           "superseded_by": None, "is_representative": False,
           "run_hint": "", "summary": "", "archive_to": None, "sha12": None}
    catalog.write_text(json.dumps(row) + "\n", encoding="utf-8")

    def boom(_p):
        raise OSError("prune sha failed")

    monkeypatch.setattr(aa, "sha256_file", boom)
    rc = aa.main(["prune", "--root", root, "--catalog", str(catalog),
                  "--plan", str(tmp_path / "plan.json")])
    assert rc == 0
    assert "[NMB] cmd_prune" in capsys.readouterr().err
