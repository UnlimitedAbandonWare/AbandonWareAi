"""Exercise publish decisions with the real reviewer and synthetic Git bytes."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest


MODULE_PATH = Path(__file__).resolve().parents[1] / "publish_dry_run.py"
SPEC = importlib.util.spec_from_file_location("rat_publish_dry_run", MODULE_PATH)
dry = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(dry)
OID = "a" * 40
BASE = "b" * 40


@pytest.fixture
def world(monkeypatch, tmp_path):
    """Use actual reviewer checks without Git processes, credentials or network."""
    reviewer = dry._load_reviewer()
    state = {
        "allow_ref": "refs/heads/codex/owned-runtime-browser-restart",
        "allow_target": "github.com/unlimitedabandonware/abandonwareai",
        "url": "https://github.com/unlimitedabandonware/abandonwareai.git",
        "blob": b'{"why":"preserve rationale"}',
        "missing_candidate": False,
        "commands": [],
    }

    def git(root, *args, **kwargs):
        state["commands"].append(list(args))
        if args[:2] == ("config", "--get"):
            key = "allow_ref" if args[2] == "publish.allowRef" else "allow_target"
            return state[key].encode()
        if args[0] == "rev-parse":
            if state["missing_candidate"]:
                raise reviewer.ReviewError("git-exit-128:synthetic missing candidate")
            return OID.encode()
        if args[0] == "remote":
            return state["url"].encode()
        if args[0] == "ls-tree":
            return f"100644 blob {OID}\trecords/2026-11/example.json\0".encode()
        if args[0] in ("rev-list", "cat-file"):
            return b""
        raise AssertionError(f"Unexpected Git operation: {args[0]}")

    class Reader:
        def __init__(self, root):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, oid, max_keep=None):
            return len(state["blob"]), state["blob"]

    def run(command, **kwargs):
        state["commands"].append(command)
        if command[0] == "git":
            # The reviewer's base existence check is local and synthetic.
            assert command[2:4] in (["cat-file", "-e"], ["merge-base", "--is-ancestor"])
            return subprocess.CompletedProcess(command, 0, b"", b"")
        assert command[:2] == [sys.executable, "-B"]
        assert Path(command[2]).name == "git_publish_review.py"
        assert kwargs["env"]["GIT_NO_LAZY_FETCH"] == "1"
        assert kwargs["env"]["GIT_OPTIONAL_LOCKS"] == "0"
        assert kwargs["input"].split()[2] == dry.LEDGER_REF
        with monkeypatch.context() as scoped:
            scoped.setattr(sys, "argv", command[2:])
            scoped.setattr(sys, "stdin", io.StringIO(kwargs["input"]))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = reviewer.main()
        return subprocess.CompletedProcess(command, code, out.getvalue(), "")

    monkeypatch.delenv("AWX_PUBLISH_APPROVED", raising=False)
    monkeypatch.setattr(reviewer, "git", git)
    monkeypatch.setattr(reviewer, "git_optional", lambda *a: b"")
    monkeypatch.setattr(reviewer, "CatFileBatch", Reader)
    monkeypatch.setattr(reviewer, "load_allow", lambda root: [])
    monkeypatch.setattr(dry.subprocess, "run", run)
    monkeypatch.setattr(dry, "_load_reviewer", lambda: reviewer)
    return state, tmp_path


def test_gate_mismatch_and_missing_approval_are_blocking(world):
    _, root = world
    result = dry.dry_run(root)
    assert result["verdict"] == "BLOCKED"
    assert "unexpected-ref:refs/heads/rationale/ledger" in result["reasons"]
    assert "approval-env-absent" in result["reasons"]
    assert result["authorizedToPublish"] is False


def test_secret_record_uses_existing_tree_guard_without_value_output(world):
    state, root = world
    state["blob"] = b'{"why":"-----BEGIN PRIVATE KEY----- synthetic"}'
    result = dry.dry_run(root)
    assert result["verdict"] == "BLOCKED"
    assert "tree-secret-or-path-finding" in result["reasons"]
    assert result["checks"]["secretFindingCount"] == 1
    assert "PRIVATE KEY" not in json.dumps(result)
    assert "example.json" not in json.dumps(result)


def test_target_mismatch_is_preserved(world):
    state, root = world
    state["url"] = "https://github.com/other/repository.git"
    assert "push-target-mismatch" in dry.dry_run(root)["reasons"]


def test_wildcard_does_not_match_exact_ref_gate(world):
    state, root = world
    state["allow_ref"] = "refs/heads/rationale/*"
    assert "unexpected-ref:refs/heads/rationale/ledger" in dry.dry_run(root)["reasons"]


def test_missing_candidate_does_not_hide_gate_blockers(world):
    state, root = world
    state["missing_candidate"] = True
    result = dry.dry_run(root)
    assert "unexpected-ref:refs/heads/rationale/ledger" in result["reasons"]
    assert "approval-env-absent" in result["reasons"]
    assert "candidate-unavailable" in result["reasons"]
    assert "synthetic missing candidate" not in json.dumps(result)


def test_unknown_history_never_becomes_clean(world, monkeypatch):
    state, root = world
    state["allow_ref"] = dry.LEDGER_REF
    monkeypatch.setenv("AWX_PUBLISH_APPROVED", "fixture-only")
    result = dry.dry_run(root)
    assert result["verdict"] == "UNKNOWN"
    assert "history-not-verifiable" in result["reasons"]
    assert result["assumptions"]["remoteOid"] == "assumed-new-ref"
    assert result["authorizedToPublish"] is False


def test_clean_local_review_is_not_publication_authority(world, monkeypatch):
    state, root = world
    state["allow_ref"] = dry.LEDGER_REF
    monkeypatch.setenv("AWX_PUBLISH_APPROVED", "fixture-only")
    result = dry.dry_run(root, remote_oid=BASE)
    assert result["verdict"] == "CLEAN"
    assert result["authorizedToPublish"] is False
    assert result["externalCalls"] == 0
    assert result["gitWrites"] == 0
    assert all(not ({"push", "fetch", "update-ref", "commit", "config-set"} & set(c))
               for c in state["commands"])


def test_cli_json_and_blocked_exit(world, capsys):
    _, root = world
    assert dry.main(["--root", str(root)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["schemaVersion"] == "awx.rationale-publish-dry-run.v1"
    assert result["verdict"] == "BLOCKED"


def test_timeout_returns_redacted_unknown(world, monkeypatch):
    _, root = world

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("synthetic private input", 60)

    monkeypatch.setattr(dry.subprocess, "run", timeout)
    result = dry.dry_run(root)
    assert "review-unavailable" in result["reasons"]
    assert "synthetic private input" not in json.dumps(result)


def test_invalid_review_json_fails_closed(world, monkeypatch):
    _, root = world
    monkeypatch.setattr(dry.subprocess, "run", lambda *a, **k:
                        subprocess.CompletedProcess(a[0], 0, "private garbage", ""))
    result = dry.dry_run(root)
    assert "review-output-invalid" in result["reasons"]
    assert result["verdict"] != "CLEAN"
    assert "private garbage" not in json.dumps(result)


def test_missing_ref_configuration_is_not_an_open_gate(world):
    state, root = world
    state["allow_ref"] = ""
    assert "allow-ref-unconfigured" in dry.dry_run(root)["reasons"]


@pytest.mark.parametrize("scans", [{}, {
    "treeScan": {"ok": True}, "historyScan": {"ok": True},
    "remoteCheck": [], "refCheck": {"ok": True},
}])
def test_incomplete_clean_payload_fails_closed(world, monkeypatch, scans):
    state, root = world
    state["allow_ref"] = dry.LEDGER_REF
    monkeypatch.setenv("AWX_PUBLISH_APPROVED", "fixture-only")
    payload = {"schemaVersion": "awx.publish-review.v1", "verdict": "CLEAN", "reasons": []}
    payload.update(scans)
    monkeypatch.setattr(dry.subprocess, "run", lambda *a, **k:
                        subprocess.CompletedProcess(a[0], 0, json.dumps(payload), ""))
    assert "review-output-invalid" in dry.dry_run(root)["reasons"]


def test_invalid_remote_oid_is_usage_error(world, capsys):
    with pytest.raises(SystemExit) as error:
        dry.main(["--remote-oid", "not-an-oid"])
    assert error.value.code == 2
    assert "not-an-oid" not in capsys.readouterr().err
