"""Offline failure-reporting regressions for the Devin runner CLI."""
import argparse
import itertools
import json
import subprocess
from pathlib import Path
from unittest import mock

import pytest

from scripts import devin_runner as runner


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Keep every dispatcher, lock, channel and queue access synthetic."""
    monkeypatch.setenv("DEVIN_SUB_DISABLE", "1")
    monkeypatch.setenv("DEVIN_SUB_DEPTH", "1")
    monkeypatch.setattr(runner, "_owp", None)
    monkeypatch.setattr(runner, "DEFAULT_SUB_CLI", tmp_path / "unused-sub.py")
    for name, leaf in {
        "DEFAULT_LOCKS_DIR": "locks", "DEFAULT_RUNS_DIR": "runs",
        "DEFAULT_CHANNEL": "channel.md", "DEFAULT_QUEUE_FILE": "queue.md",
        "DEFAULT_DOWNLOADS": "downloads", "DEFAULT_CONFIG": "config.json",
        "DEFAULT_DISPATCH_PS1": "dispatcher.ps1",
    }.items():
        monkeypatch.setattr(runner, name, tmp_path / leaf)
    runner.DEFAULT_DISPATCH_PS1.write_text("# synthetic", encoding="utf-8")
    brief = tmp_path / "PASTE_DEVIN_synthetic.txt"
    brief.write_text("allowed files: scripts/synthetic.py\n", encoding="utf-8")
    return brief


def _auto(sandbox, monkeypatch, result=None):
    """Isolate auto orchestration from all live dispatch and reaping."""
    run_dir = sandbox.parent / "runs" / "20990101-000000_PASTE_DEVIN_synthetic_12345678"
    run_dir.mkdir(parents=True)
    monkeypatch.setattr(runner, "resolve_brief", lambda _: sandbox)
    monkeypatch.setattr(runner, "cmd_reap", lambda _: 0)
    monkeypatch.setattr(runner, "wait_for_capacity", lambda _: (True, {}))
    monkeypatch.setattr(runner, "check_channel_dedup", lambda *a: None)
    monkeypatch.setattr(runner, "cmd_preflight", lambda _: 0)
    monkeypatch.setattr(runner, "wait_for_singleton", lambda _: (True, {}))
    result = result or subprocess.CompletedProcess([], 0, json.dumps({"ok": True, "runDir": str(run_dir)}), "")
    launch = mock.Mock(return_value=result)
    monkeypatch.setattr(runner.subprocess, "run", launch)
    return argparse.Namespace(brief=str(sandbox), no_wait=True), run_dir, launch


@pytest.mark.parametrize("stdout,code,reason", [
    ("", 0, "dispatcher-result-missing"),
    ("{}", 0, "dispatcher-result-invalid"),
    ('{"ok": "false"}', 0, "dispatcher-result-invalid"),
    ('{"ok": true}', 7, "dispatcher-process-failed"),
    ('{"ok": true}', 0, "dispatcher-run-dir-missing"),
])
def test_dispatch_rejects_unproven_success(sandbox, monkeypatch, capsys, stdout, code, reason):
    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], code, stdout, ""))
    rc = runner.cmd_dispatch(argparse.Namespace(brief=str(sandbox), force=True))
    output = capsys.readouterr().out
    assert rc != 0
    assert reason in output
    assert "[DISPATCH SUCCESS]" not in output


def test_dispatch_spawn_exception_has_safe_cause(sandbox, monkeypatch, capsys):
    monkeypatch.setattr(runner.subprocess, "run", mock.Mock(side_effect=OSError("private exception text")))
    assert runner.cmd_dispatch(argparse.Namespace(brief=str(sandbox), force=True)) == 1
    output = capsys.readouterr().out
    assert "dispatcher-spawn-failed" in output and "OSError" in output
    assert "private exception text" not in output


@pytest.mark.parametrize("dry_run", [False, True])
def test_dispatch_valid_receipt_still_succeeds(sandbox, monkeypatch, dry_run):
    receipt = {"ok": True, "dryRun": dry_run, "runDir": str(sandbox.parent / "runs" / "valid")}
    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 0, json.dumps(receipt), ""))
    assert runner.cmd_dispatch(argparse.Namespace(brief=str(sandbox), force=True, dry_run=dry_run)) == 0


def _wait(run_dir, brief):
    clock = itertools.count(step=0.25)
    with mock.patch.object(runner.time, "sleep"), mock.patch.object(runner.time, "time", side_effect=lambda: next(clock)):
        return runner._wait_for_run(run_dir, brief.name, timeout_sec=5, poll_sec=0)


@pytest.mark.parametrize("kind", ["FAILED", "BLOCKED"])
def test_wait_preserves_channel_failure(sandbox, kind):
    run_dir = sandbox.parent / "runs" / "20990101-000000_PASTE_DEVIN_synthetic_12345678"
    run_dir.mkdir(parents=True)
    runner.DEFAULT_CHANNEL.write_text(f"sol -> grok | {kind} | synthetic | reason: synthetic-failure", encoding="utf-8")
    result = _wait(run_dir, sandbox)
    assert result["status"] == kind
    assert "synthetic-failure" in result["channel"]


@pytest.mark.parametrize("verdict,expected", [("FAIL", "FAILED"), ("BLOCKED", "BLOCKED"), ("PASS", "REPORTED_DONE"), ("", "REPORTED_DONE")])
def test_verdict_file_is_report_not_verification(sandbox, verdict, expected):
    run_dir = sandbox.parent / "runs" / "synthetic"
    run_dir.mkdir(parents=True)
    (run_dir / "verdict.txt").write_text(verdict, encoding="utf-8")
    result = _wait(run_dir, sandbox)
    assert result["status"] == expected
    assert result.get("reason")


def test_channel_done_is_unverified(sandbox):
    run_dir = sandbox.parent / "runs" / "synthetic"
    run_dir.mkdir(parents=True)
    runner.DEFAULT_CHANNEL.write_text("sol -> grok | DONE | synthetic", encoding="utf-8")
    result = _wait(run_dir, sandbox)
    assert result["status"] == "REPORTED_DONE"
    assert result["reason"] == "completion-evidence-unverified"


def test_wait_read_exception_is_visible(sandbox, monkeypatch, capsys):
    run_dir = sandbox.parent / "runs" / "synthetic"
    (run_dir / "runner-output").mkdir(parents=True)
    (run_dir / "runner-output" / "run.json").write_text('{"status":"exited","exitCode":0}', encoding="utf-8")
    runner.DEFAULT_CHANNEL.write_text("synthetic", encoding="utf-8")
    def deny_channel(path, lines):
        assert path == runner.DEFAULT_CHANNEL and lines == 40
        raise PermissionError("private exception text")

    monkeypatch.setattr(runner, "_tail_lines", deny_channel)
    assert _wait(run_dir, sandbox)["status"] == "EXITED"
    output = capsys.readouterr().err
    assert "channel-read-failed" in output and "PermissionError" in output
    assert "private exception text" not in output


@pytest.mark.parametrize("failure", [RuntimeError("synthetic"), 1])
def test_auto_reap_failure_retains_cause(sandbox, monkeypatch, capsys, failure):
    args, _, launch = _auto(sandbox, monkeypatch)
    monkeypatch.setattr(runner, "cmd_reap", mock.Mock(side_effect=failure) if isinstance(failure, Exception) else lambda _: failure)
    assert runner.cmd_auto(args) == 0  # advisory cleanup keeps its existing continuation contract
    output = capsys.readouterr().out + capsys.readouterr().err
    assert "auto-reap-failed" in output
    launch.assert_called_once()


@pytest.mark.parametrize("receipt,code", [({"ok": True, "runDir": "synthetic"}, 9), ({"ok": "true", "runDir": "synthetic"}, 0), ({"ok": True}, 0)])
def test_auto_rejects_invalid_dispatch(sandbox, monkeypatch, capsys, receipt, code):
    result = subprocess.CompletedProcess([], code, json.dumps(receipt), "")
    args, _, _ = _auto(sandbox, monkeypatch, result)
    assert runner.cmd_auto(args) != 0
    assert "[AUTO DISPATCH SUCCESS]" not in capsys.readouterr().out


def test_auto_spawn_exception_is_reported(sandbox, monkeypatch, capsys):
    args, _, launch = _auto(sandbox, monkeypatch)
    launch.side_effect = OSError("private exception text")
    assert runner.cmd_auto(args) == 1
    output = capsys.readouterr().out
    assert "dispatcher-spawn-failed" in output and "OSError" in output
    assert "private exception text" not in output


def test_auto_does_not_accept_bare_completion(sandbox, monkeypatch):
    args, _, _ = _auto(sandbox, monkeypatch)
    args.no_wait = False
    monkeypatch.setattr(runner, "_wait_for_run", lambda *a, **k: {"status": "REPORTED_DONE", "reason": "completion-evidence-unverified"})
    assert runner.cmd_auto(args) == 1


def test_preflight_lint_exception_blocks(sandbox, monkeypatch, capsys):
    from scripts import devin_brief_lint
    monkeypatch.setattr(devin_brief_lint, "lint_path", mock.Mock(side_effect=RuntimeError("synthetic")))
    assert runner.cmd_preflight(argparse.Namespace(brief=str(sandbox), again=False)) == 3
    assert "lint-failed" in capsys.readouterr().out


def test_reap_archive_exception_is_failure(sandbox, monkeypatch, capsys):
    lock = sandbox.parent / "old.json"
    lock.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(runner, "get_active_locks", lambda: [{"pid": None, "startedAt": "2000-01-01T00:00:00+00:00", "_lock_file": str(lock)}])
    monkeypatch.setattr(Path, "rename", mock.Mock(side_effect=PermissionError("synthetic")))
    assert runner.cmd_reap(argparse.Namespace(force=True)) != 0
    assert "lock-archive-failed" in capsys.readouterr().out


def test_singleton_invalid_json_is_not_reaped(sandbox):
    runner.DEFAULT_LOCKS_DIR.mkdir()
    lock = runner.DEFAULT_LOCKS_DIR / "_dispatch.singleton.lock"
    lock.write_text("{invalid", encoding="utf-8")
    ok, info = runner.singleton_gate(alive_check=lambda _: False)
    assert not ok and info.get("state") == "invalid_lock"
    assert lock.exists()


def test_monitor_corrupt_receipt_reports_failure(sandbox, capsys):
    run_dir = sandbox.parent / "runs" / "synthetic"
    (run_dir / "runner-output").mkdir(parents=True)
    (run_dir / "runner-output" / "run.json").write_text("{invalid", encoding="utf-8")
    assert runner.cmd_monitor(argparse.Namespace(target=str(run_dir))) != 0
    output = capsys.readouterr().err
    assert "run-receipt-read-failed" in output
