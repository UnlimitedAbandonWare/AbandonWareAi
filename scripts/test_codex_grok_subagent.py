"""Offline unit tests for scripts/codex_grok_subagent.py."""
from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cli_subagent_interface import ErrorClass  # noqa: E402
import codex_grok_subagent as cg  # noqa: E402


def test_codex_bridge_status_and_dryrun(tmp_path):
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "agent-roles.yaml").write_text("grok_subagent_enabled: true\n", encoding="utf-8")
    store_dir = tmp_path / "coord"
    with patch.object(cg.grok_adapter.policy, "probe_grok_cli", return_value={
        "ok": True, "installed": True, "enabled": True, "allowEdit": True, "allowXaiApiKey": False,
        "maxConcurrent": 2, "cli": "C:/fake/grok.exe", "models": ["grok-4.7"],
    }):
        st = cg.codex_status(root=tmp_path, store_dir=store_dir)
        assert st["ok"] is True and st["commander"] == "codex"
        assert st["codexIsolationFlags"]["GROK_CODEX_SESSIONS_ENABLED"] == "false"

        res = cg.codex_run_grok(
            goal="Inspect UAW.txt", access="read-only", dry_run=True,
            root=tmp_path, store_dir=store_dir,
        )
        assert res["ok"] is True and res["commander"] == "codex" and res["codexIsolated"] is True

    bad = cg.codex_run_grok(goal="Use GROQ_API_KEY", model="groq-llama", root=tmp_path, store_dir=store_dir)
    assert bad["ok"] is False and bad["errorClass"] == ErrorClass.GROQ_API_FORBIDDEN.value
