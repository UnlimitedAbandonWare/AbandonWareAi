"""Isolated regressions for retired execution and surviving Orchestra handoffs."""
import json
import subprocess
import sys

import pytest

import agy_headless
import orchestra_paste
import orchestra_route


@pytest.fixture(autouse=True)
def forbid_child_processes(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("An offline routing or retirement check tried to launch a child")
    monkeypatch.setattr(subprocess, "Popen", fail)


def test_legacy_headless_worker_refuses_before_reading_inputs(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["agy_headless.py", "--packet", "missing", "--conversation", "old"])
    assert agy_headless.main() == 3
    assert json.loads(capsys.readouterr().out) == {"status": "antigravity_external_execution_disabled"}


@pytest.mark.parametrize("kind,lane", [("research-question", "DEVIN"), ("verify-finding", "CODEX_DIRECT")])
def test_quota_and_previous_lane_cannot_reenable_worker(tmp_path, monkeypatch, capsys, kind, lane):
    signal = {
        "schemaVersion": "awx.orchestra-signal.v1", "id": "synthetic-1",
        "from": "user", "kind": kind, "lane": "AGY_RESEARCH", "access": "read-only",
        "status": "new", "summary": "Scoped synthetic review", "files": ["main/example.java"],
    }
    signal_path = tmp_path / "signal.json"
    signal_path.write_text(json.dumps(signal), encoding="utf-8")
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({"agyAvailable": True, "activeWorkers": 0,
                                      "devinAvailable": False, "solAvailable": False,
                                      "quotaReceipt": "must-not-be-read"}), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["orchestra_route.py", "--signal", str(signal_path),
                                    "--agy-state", str(state_path), "--no-classifiers"])
    assert orchestra_route.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["lane"] == lane
    assert result["nextAgent"] in {"devin", "codex"}
    assert "worker" not in result["requiredInputs"]
    assert json.loads(signal_path.read_text(encoding="utf-8"))["lane"] == "AGY_RESEARCH"


def test_manual_handoff_renders_an_artifact_with_parent_signal():
    signal = {"id": "fixture-parent", "from": "user", "kind": "research-question",
              "summary": "Compare official documentation", "files": ["AGENTS.md"]}
    result = orchestra_paste.render("agy", signal)
    assert "fixture-parent" in result and "AGENTS.md" in result
    assert "web-evidence" in result and "--parent fixture-parent" in result
    assert "agy_deep" not in result
