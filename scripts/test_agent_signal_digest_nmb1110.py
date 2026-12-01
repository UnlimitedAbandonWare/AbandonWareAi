"""nmb1110 RED->GREEN: agent_signal_digest must surface swallowed failures.

Each test forces a collector fault with monkeypatch and asserts the failure is
visible upward (the errors[] field and/or a "[NMB]" stderr line) instead of
vanishing silently. Pre-fix these FAIL (silent swallow / bare crash);
post-fix they PASS.

Run: python -B -m pytest scripts/test_agent_signal_digest_nmb1110.py -q
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import agent_signal_digest as asd  # noqa: E402


def _run_main_json(root: Path, capsys):
    argv = sys.argv
    sys.argv = ["agent_signal_digest.py", "--json", "--root", str(root)]
    try:
        code = asd.main()
    finally:
        sys.argv = argv
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_collector_exception_surfaces(tmp_path, monkeypatch, capsys):
    """B: unexpected collector exception must reach errors[], not crash bare."""
    def boom(_root):
        raise RuntimeError("nmb-forced-fault")

    monkeypatch.setattr(asd, "collect_git", boom)
    code, out, err = _run_main_json(tmp_path, capsys)
    d = json.loads(out)
    assert code == 0
    assert any("git" in e and "RuntimeError" in e for e in d["errors"]), d["errors"]
    assert "[NMB]" in err


def test_handoffs_scandir_failure_surfaces(tmp_path, monkeypatch, capsys):
    """B: `except OSError: pass` on a handoff dir scan must not stay silent."""
    lane = tmp_path / "data" / "agent-handoff" / "lane1"
    lane.mkdir(parents=True)
    (lane / "f.txt").write_text("x", encoding="utf-8")
    real_scandir = asd.os.scandir

    def fake_scandir(path):
        if Path(path) == lane:
            raise OSError("nmb-forced-denied")
        return real_scandir(path)

    monkeypatch.setattr(asd.os, "scandir", fake_scandir)
    out = asd.collect_handoffs(tmp_path, 24)
    assert out["error"], "handoff dir scan failure was swallowed silently"
    assert "[NMB]" in capsys.readouterr().err


def test_events_stat_failure_surfaces(tmp_path, monkeypatch, capsys):
    """B: `except OSError: continue` on event file stat must not stay silent."""
    ev = tmp_path / "data" / "device-resources" / "events"
    ev.mkdir(parents=True)
    victim = ev / "e1.json"
    victim.write_text("{}", encoding="utf-8")
    real_stat = Path.stat

    def fake_stat(self, *a, **k):
        if self == victim:
            raise OSError("nmb-forced-stat")
        return real_stat(self, *a, **k)

    monkeypatch.setattr(Path, "stat", fake_stat)
    out = asd.collect_events(tmp_path, 24)
    assert out["error"], "event file stat failure was swallowed silently"
    assert "[NMB]" in capsys.readouterr().err


def test_git_head_log_failure_noted(tmp_path, monkeypatch, capsys):
    """B: rev-parse/log non-zero exit was ignored while ok=True was reported."""
    class R:
        def __init__(self, rc, stdout="", stderr=""):
            self.returncode, self.stdout, self.stderr = rc, stdout, stderr

    def fake_run(cmd, **_kw):
        if "status" in cmd:
            return R(0, " M x\n")
        return R(2, stderr="nmb-forced")

    monkeypatch.setenv("GIT_EXE", "git")
    monkeypatch.setattr(asd.subprocess, "run", fake_run)
    out = asd.collect_git(tmp_path)
    assert out["error"], "git rev-parse/log failure was hidden behind ok=True"
    assert "[NMB]" in capsys.readouterr().err
