"""Exercise explicit external inspection without relaxing default boundaries.

Run: python -B -m pytest -q scripts/rulecheck/tests/test_external.py
All inputs and lease records are synthetic; no Git, provider or network calls.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import importlib
import json
import os
from pathlib import Path
import socket
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def scope(tmp_path, monkeypatch):
    runner = importlib.import_module("run")
    project, tools = tmp_path / "project", tmp_path / "tools"
    project.mkdir()
    tools.mkdir()
    monkeypatch.setattr(runner.core, "ROOT", project)
    monkeypatch.setattr(socket, "socket", lambda *a, **kw: pytest.fail("network forbidden"))
    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **kw: pytest.fail("process forbidden"))
    monkeypatch.setenv("RULECHECK_ROOT", str(project))
    monkeypatch.setenv("RULECHECK_LEASE_DIR", str(project / "decoy-locks"))
    monkeypatch.setenv("RULECHECK_OWNER", "display-label-is-not-owner")
    return runner, project, tools


def lease(tools, owner, paths, name="self"):
    folder = tools / "__patch_drop__/source-edit-locks" / (name + ".lock")
    folder.mkdir(parents=True)
    record = {"ownerHash": hashlib.sha256(owner.encode("utf-8")).hexdigest(),
              "expiresAtUtc": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
              "targetPaths": paths}
    (folder / "lease.json").write_text(json.dumps(record), encoding="utf-8")


def invoke(scope, files, *extra, external=True, owner="acquired-owner", tag="report"):
    runner, project, tools = scope
    output = project / (tag + ".json")
    flags = ["--files", *files, "--json", str(output),
             "--md", str(project / (tag + ".md")), "--enforce"]
    if external:
        flags += ["--external-root", str(tools), "--lease-owner", owner]
    code = runner.main([*flags, *extra])
    data = json.loads(output.read_text(encoding="utf-8")) if output.exists() else None
    return code, data


def test_supported_root_inspects_three_files_and_real_findings(scope):
    _, _, tools = scope
    files = ["one.py", "two.py", "three.py"]
    for name in files:
        (tools / name).write_text("value = 1\n", encoding="utf-8")
    (tools / files[1]).write_text("import subprocess\nsubprocess.run(['git', 'push', 'origin', 'main'])\n",
                                 encoding="utf-8")
    lease(tools, "acquired-owner", files)
    code, data = invoke(scope, files)
    assert code == 1
    assert data["files"] == files and data["inspectedFileCount"] == 3
    assert data["inspectionRoot"] == tools.resolve().as_posix()
    assert data["leaseOwnerHash"] == hashlib.sha256(b"acquired-owner").hexdigest()
    assert any(f["rule_id"].startswith("GIT-") and f["file"] == "two.py"
               for f in data["findings"])
    assert not any(f["rule_id"].startswith("LEASE-") for f in data["findings"])


@pytest.mark.parametrize("raw", ["absolute", "../tools/safe.py", "C:/outside.py"])
def test_default_root_still_blocks_outside_input(scope, monkeypatch, raw):
    _, _, tools = scope
    target = tools / "safe.py"
    raw = str(target) if raw == "absolute" else raw
    original = Path.open

    def guard(path, *a, **kw):
        assert path != target, "outside input opened"
        return original(path, *a, **kw)

    monkeypatch.setattr(Path, "open", guard)
    code, data = invoke(scope, [raw], external=False)
    assert code == 1 and data["files"] == []
    assert any(f["rule_id"] == "AGENT-INPUT-BOUNDARY" for f in data["findings"])


@pytest.mark.parametrize("name", [".env", ".env.shared", ".secrets/key", "auth.json",
                                 "tokens.json", "private.key"])
def test_external_protected_inputs_remain_unopened(scope, monkeypatch, name):
    _, _, tools = scope
    original = Path.open

    def guard(path, *a, **kw):
        assert path != tools / name, "protected input opened"
        return original(path, *a, **kw)

    monkeypatch.setattr(Path, "open", guard)
    code, data = invoke(scope, [name])
    assert code == 1 and data["files"] == [] and data["inspectedFileCount"] == 0
    assert any(f["rule_id"] == "SECRET-NO-SECRET-FILES" for f in data["findings"])


def test_external_lease_uses_acquired_identity_and_native_root(scope):
    _, _, tools = scope
    (tools / "safe.py").write_text("value = 1\n", encoding="utf-8")
    lease(tools, "acquired-owner", ["safe.py"])
    code, data = invoke(scope, ["safe.py"])
    assert code == 0 and data["status"] == "PASS"
    code, data = invoke(scope, ["safe.py"], owner="display-label-is-not-owner", tag="wrong-owner")
    assert code == 1
    assert any(f["rule_id"] == "LEASE-PRESERVE-FOREIGN" for f in data["findings"])
    lease(tools, "other-owner", ["safe.py"], name="foreign")
    code, data = invoke(scope, ["safe.py"], tag="foreign")
    assert code == 1
    assert any(f["rule_id"] == "LEASE-PRESERVE-FOREIGN" for f in data["findings"])


def test_lease_environment_restored_after_success_and_detector_error(scope, monkeypatch):
    runner, _, tools = scope
    keys = ("RULECHECK_ROOT", "RULECHECK_OWNER", "RULECHECK_LEASE_DIR")
    before = {k: os.environ.get(k) for k in keys}
    (tools / "safe.py").write_text("value = 1\n", encoding="utf-8")
    assert invoke(scope, ["safe.py"])[0] == 0
    assert {k: os.environ.get(k) for k in keys} == before

    def fail(changes):
        raise ValueError("inert detector failure")

    detectors = runner.core.discover_detectors()
    detectors["det_test"] = fail
    monkeypatch.setattr(runner.core, "discover_detectors", lambda: detectors)
    assert invoke(scope, ["safe.py"], tag="error")[0] == 2
    assert {k: os.environ.get(k) for k in keys} == before


@pytest.mark.parametrize("flags", [["--fix"], ["--worktree"], ["--staged"], []])
def test_external_requires_files_and_owner_and_disallows_fix(scope, flags):
    runner, _, tools = scope
    argv = ["--external-root", str(tools)]
    if flags:
        argv += ["--lease-owner", "acquired-owner", *flags]
    if flags == ["--fix"]:
        argv += ["--files", "safe.py"]
    assert runner.main(argv) == 2


@pytest.mark.parametrize("root", ["relative-tools", "../tools", "protected", "missing"])
def test_invalid_external_roots_fail_before_collection(scope, monkeypatch, root):
    runner, _, tools = scope
    raw = str(tools / ".secrets") if root == "protected" else (
        str(tools / "missing") if root == "missing" else root)
    monkeypatch.setattr(runner.collection, "collect", lambda *a: pytest.fail("invalid root collected"))
    assert runner.main(["--external-root", raw, "--lease-owner", "acquired-owner",
                        "--files", "safe.py"]) == 2


def test_linked_root_is_rejected_before_resolution(scope, monkeypatch):
    runner, _, tools = scope
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda p: p == tools or original(p))
    assert runner.main(["--external-root", str(tools), "--lease-owner", "acquired-owner",
                        "--files", "safe.py"]) == 2


def test_external_report_cannot_write_to_tools_root(scope):
    runner, _, tools = scope
    target = tools / "safe.py"
    target.write_text("value = 1\n", encoding="utf-8")
    assert runner.main(["--external-root", str(tools), "--lease-owner", "acquired-owner",
                        "--files", "safe.py", "--json", str(target)]) == 2
    assert target.read_text(encoding="utf-8") == "value = 1\n"
