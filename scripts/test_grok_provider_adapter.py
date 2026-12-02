"""Offline unit tests for scripts/grok_provider_adapter.py."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cli_subagent_interface import ErrorClass, SubagentTaskSpec  # noqa: E402
import grok_provider_adapter as gpa  # noqa: E402


def _setup_repo(tmp_path: Path) -> Path:
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "agent-roles.yaml").write_text(
        "grok_subagent_enabled: true\ngrok_subagent_max_concurrent: 2\ngrok_subagent_allow_edit: true\n",
        encoding="utf-8",
    )
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "target.py").write_text("x = 1\n", encoding="utf-8")
    return tmp_path


def test_build_argv_windows_read_only_omits_sandbox_and_sets_tools(tmp_path):
    argv = gpa.build_grok_cli_argv(
        executable="C:/fake/grok.exe",
        brief_path=tmp_path / "BRIEF.txt",
        project=tmp_path,
        access="read-only",
        model="grok-4.7",
        max_turns=12,
        session_id="sid-1",
        resume=True,
    )
    assert "--no-auto-update" in argv
    assert "--permission-mode" in argv and argv[argv.index("--permission-mode") + 1] == "plan"
    assert "--tools" in argv and argv[argv.index("--tools") + 1] == "Read,Grep,Glob"
    assert argv[argv.index("--resume") + 1] == "sid-1"
    assert "--session-id" not in argv
    assert "--disallowed-tools" not in argv


def test_read_only_run_detects_unexpected_workspace_mutation(tmp_path):
    root = _setup_repo(tmp_path)

    class FakeProc:
        def __init__(self):
            self.returncode = 0

        def communicate(self, timeout=None):
            return json.dumps({"sessionId": "s1", "stopReason": "end_turn", "text": "done", "modelUsage": {"grok-4.7": {}}}), ""

        def poll(self):
            return 0

    snapshots = iter([{"scripts/target.py": "M :aaa"}, {"scripts/target.py": "M :bbb"}])
    with patch.object(gpa.policy, "probe_grok_cli", return_value={"ok": True, "installed": True, "enabled": True, "allowEdit": True, "allowXaiApiKey": False, "maxConcurrent": 2, "cli": "C:/fake/grok.exe", "models": ["grok-4.7"]}), \
         patch.object(gpa, "_git_status_snapshot", side_effect=lambda _: next(snapshots)), \
         patch.object(gpa.subprocess, "Popen", return_value=FakeProc()):
        res = gpa.run_task(task="Inspect scripts/target.py", project=root, access="read-only", store=root / "coord")
    assert res["ok"] is False
    assert res["reason"] == "read_only_mutation_detected"
    assert res["readOnlyVerified"] is False


def test_bounded_edit_acquires_releases_claim_and_verifies_hashes(tmp_path):
    root = _setup_repo(tmp_path)
    target = root / "scripts" / "target.py"

    class FakeProc:
        def __init__(self):
            self.returncode = 0

        def communicate(self, timeout=None):
            target.write_text("x = 2\n", encoding="utf-8")
            return json.dumps({"sessionId": "s2", "stopReason": "end_turn", "text": "edited", "modelUsage": {"grok-4.7": {}}}), ""

        def poll(self):
            return 0

    coord_calls = []

    def fake_coord(args, store):
        coord_calls.append(args[0])
        if args[0] == "claim-edit":
            return {"status": "claimed", "claim": {"generation": 7}}
        return {"status": "released"}

    with patch.object(gpa.policy, "probe_grok_cli", return_value={"ok": True, "installed": True, "enabled": True, "allowEdit": True, "allowXaiApiKey": False, "maxConcurrent": 2, "cli": "C:/fake/grok.exe", "models": ["grok-4.7"]}), \
         patch.object(gpa, "_run_coord", side_effect=fake_coord), \
         patch.object(gpa.subprocess, "Popen", return_value=FakeProc()):
        res = gpa.run_task(
            task="Update target.py", project=root, access="edit",
            allowed_paths=["scripts/target.py"], store=root / "coord",
        )
    assert res["ok"] is True
    assert coord_calls == ["claim-edit", "release-edit"]
    assert res["changedFiles"][0]["path"] == "scripts/target.py"
    assert res["preimages"]["scripts/target.py"] != res["postimages"]["scripts/target.py"]


def test_adapter_class_and_toggle(tmp_path):
    root = _setup_repo(tmp_path)
    out = gpa.toggle_roles_config(enable=False, root=root)
    assert out["ok"] is True and out["enabled"] is False
    res = gpa.run_task(task="Inspect", project=root, access="read-only", store=root / "coord")
    assert res["ok"] is False and res["reason"] == "grok_subagent_disabled"
    out2 = gpa.toggle_roles_config(enable=True, root=root)
    assert out2["enabled"] is True

    adapter = gpa.GrokCliAdapter()
    spec = SubagentTaskSpec(goal="Inspect", access="read-only")
    with patch.object(gpa.policy, "probe_grok_cli", return_value={"ok": True, "installed": True, "enabled": True, "allowEdit": True, "maxConcurrent": 2, "models": ["grok-4.7"]}):
        snap = adapter.probe_health(root)
    assert snap.healthy and snap.headroom == 2
    assert adapter.supports_task(spec)[0] is True
