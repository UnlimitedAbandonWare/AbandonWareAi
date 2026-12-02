"""Concurrency, cross-commander file ownership, and conflict prevention tests."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_subagent_bridge as ab  # noqa: E402
from cli_subagent_interface import ErrorClass, SubagentTaskSpec  # noqa: E402
import codex_grok_subagent as cg  # noqa: E402
import commander_ownership_guard as guard  # noqa: E402
import grok_provider_adapter as gpa  # noqa: E402


def _setup(tmp_path: Path) -> Path:
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "agent-roles.yaml").write_text(
        "grok_subagent_enabled: true\ngrok_subagent_max_concurrent: 2\ngrok_subagent_allow_edit: true\n",
        encoding="utf-8",
    )
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "a.py").write_text("a = 1\n", encoding="utf-8")
    (tmp_path / "scripts" / "b.py").write_text("b = 1\n", encoding="utf-8")
    return tmp_path


def test_parallel_run_succeeds_for_disjoint_and_rejects_overlap(tmp_path):
    root = _setup(tmp_path)
    store = root / "coord"

    class FakeProc:
        def __init__(self):
            self.returncode = 0

        def communicate(self, timeout=None):
            return json.dumps({"sessionId": "sp", "stopReason": "end_turn", "text": "ok", "modelUsage": {"grok-4.7": {}}}), ""

        def poll(self):
            return 0

    with patch.object(gpa.policy, "probe_grok_cli", return_value={"ok": True, "installed": True, "enabled": True, "allowEdit": True, "allowXaiApiKey": False, "maxConcurrent": 2, "cli": "C:/fake/grok.exe", "models": ["grok-4.7"]}), \
         patch.object(gpa, "_run_coord", side_effect=lambda a, s: {"status": "claimed", "claim": {"generation": 1}} if a[0] == "claim-edit" else {"status": "released"}), \
         patch.object(gpa.subprocess, "Popen", return_value=FakeProc()):
        disjoint = gpa.run_parallel_tasks([
            {"worker": "w1", "task": "Edit a.py", "access": "edit", "allowed_paths": ["scripts/a.py"]},
            {"worker": "w2", "task": "Edit b.py", "access": "edit", "allowed_paths": ["scripts/b.py"]},
        ], concurrency=2, project=root, store=store)
        assert disjoint["ok"] is True and disjoint["succeeded"] == 2

        overlap = gpa.run_parallel_tasks([
            {"worker": "w1", "task": "Edit a.py", "access": "edit", "allowed_paths": ["scripts/a.py"]},
            {"worker": "w2", "task": "Also edit a.py", "access": "edit", "allowed_paths": ["scripts/a.py"]},
        ], concurrency=2, project=root, store=store)
        assert overlap["ok"] is False and overlap["reason"] == "scope_overlap"


def test_cross_commander_conflict_and_duplicate_run_blocked_with_zero_spawn(tmp_path):
    root = _setup(tmp_path)
    store = root / "coord"
    spec = SubagentTaskSpec(goal="Edit a.py", access="edit", allowed_paths=["scripts/a.py"], commander="antigravity")
    g1 = guard.begin_commander_run(
        work_identity=spec.work_identity(), run_id="agy-live-1", commander="antigravity",
        provider="grok", access="edit", allowed_paths=["scripts/a.py"], store_dir=store,
    )
    assert g1["ok"] is True

    with patch.object(cg.grok_adapter, "run_task") as mocked_run:
        res_codex = cg.codex_run_grok(
            goal="Edit a.py differently", access="edit", allowed_paths=["scripts/a.py"],
            root=root, store_dir=store,
        )
        assert res_codex["ok"] is False
        assert res_codex["errorClass"] == ErrorClass.SCOPE_CONFLICT.value
        assert res_codex["providerAttempts"] == 0
        mocked_run.assert_not_called()

    with patch.object(ab.grok_adapter, "run_task") as mocked_agy:
        res_dup = ab.agy_run_subagent(
            goal="Edit a.py", provider="grok", access="edit", allowed_paths=["scripts/a.py"],
            root=root, store_dir=store,
        )
        assert res_dup["ok"] is False
        assert res_dup["errorClass"] == ErrorClass.DUPLICATE_IN_FLIGHT.value
        assert res_dup["providerAttempts"] == 0
        mocked_agy.assert_not_called()
