"""Focused timeout/fsmonitor resilience tests for codex_git_inspect."""
import json
import subprocess
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import codex_git_inspect as cgi  # noqa: E402


def _proc(argv, rc=0, stdout=b"", stderr=b""):
    return subprocess.CompletedProcess(argv, rc, stdout, stderr)


def test_run_git_uses_fsmonitor_safe_readonly_flags(tmp_path, monkeypatch):
    captured = {}

    def fake_capture(argv, **kwargs):
        captured["argv"] = argv
        captured["kwargs"] = kwargs
        return _proc(argv)

    monkeypatch.setattr(cgi, "run_owned_capture", fake_capture)
    cgi.run_git(tmp_path, ["rev-parse", "HEAD"], "git", 3)

    argv = captured["argv"]
    assert argv[:5] == [
        "git", "-c", "core.fsmonitor=false", "--no-optional-locks", "-C"]
    assert argv[5:] == [str(tmp_path), "rev-parse", "HEAD"]
    env = captured["kwargs"]["env"]
    assert env["GIT_OPTIONAL_LOCKS"] == "0"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert captured["kwargs"]["timeout"] == 3


def test_resolve_repo_absolute_git_dir_timeout_is_not_retried_or_hidden(
        tmp_path, monkeypatch):
    calls = []

    def fake_run_git(repo, args, git_exe=None, timeout=10):
        calls.append(list(args))
        if args == ["version"]:
            return _proc(args, stdout=b"git version test\n")
        return _proc(args, 124, stderr=b"git-timeout")

    monkeypatch.setattr(cgi.gate, "CANONICAL", tmp_path)
    monkeypatch.setattr(cgi, "run_git", fake_run_git)

    with pytest.raises(cgi.Denied) as raised:
        cgi.resolve_repo(str(tmp_path), "git", 1)

    assert raised.value.reason == "git-timeout"
    assert raised.value.code == 3
    assert calls == [["version"], ["rev-parse", "--absolute-git-dir"]]


def test_head_rev_branch_probe_timeout_is_reported(tmp_path, monkeypatch):
    head = b"0" * 40 + b"\n"
    calls = []

    def fake_run_git(repo, args, git_exe=None, timeout=10):
        calls.append(list(args))
        if args == ["rev-parse", "HEAD"]:
            return _proc(args, stdout=head)
        return _proc(args, 124, stderr=b"git-timeout")

    monkeypatch.setattr(cgi, "run_git", fake_run_git)
    args = SimpleNamespace(timeout=1)

    with pytest.raises(cgi.Denied) as raised:
        cgi.cmd_head_rev(tmp_path, args, "git")

    assert raised.value.reason == "git-timeout"
    assert calls == [["rev-parse", "HEAD"], ["rev-parse", "--abbrev-ref", "HEAD"]]


def test_index_lock_worktree_probe_timeout_is_reported(tmp_path, monkeypatch):
    def fake_run_git(repo, args, git_exe=None, timeout=10):
        if args[:2] == ["worktree", "list"]:
            return _proc(args, stdout=("worktree %s\n" % tmp_path).encode())
        return _proc(args, 124, stderr=b"git-timeout")

    monkeypatch.setattr(cgi, "run_git", fake_run_git)
    args = SimpleNamespace(timeout=1)

    with pytest.raises(cgi.Denied) as raised:
        cgi.cmd_index_lock(tmp_path, args, "git")

    assert raised.value.reason == "git-timeout"
    assert raised.value.code == 3


def test_main_timeout_output_is_one_bounded_json_row(tmp_path, monkeypatch, capsys):
    def fake_run_git(repo, args, git_exe=None, timeout=10):
        if args == ["version"]:
            return _proc(args, stdout=b"git version test\n")
        return _proc(args, 124, stderr=b"git-timeout")

    monkeypatch.setattr(cgi.gate, "CANONICAL", tmp_path)
    monkeypatch.setattr(cgi, "run_git", fake_run_git)

    rc = cgi.main(["--root", str(tmp_path), "head-rev", "--json"])

    captured = capsys.readouterr()
    lines = captured.out.strip().splitlines()
    assert rc == 3
    assert len(lines) == 1
    assert len(captured.out) < 1024
    assert "Traceback" not in captured.out + captured.err
    payload = json.loads(lines[0])
    assert payload["ok"] is False
    assert payload["reason"] == "git-timeout"
    assert payload["exitCode"] == 3
    assert payload["schemaVersion"] == cgi.SCHEMA
    assert payload["command"] == "head-rev"
