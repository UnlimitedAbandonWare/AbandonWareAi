"""Offline unit tests for scripts/agy_subagent_bridge.py and scripts/agy_subagent_mcp.py."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_subagent_bridge as ab  # noqa: E402
import agy_subagent_mcp as amcp  # noqa: E402
from cli_subagent_interface import ErrorClass  # noqa: E402


def test_agy_mcp_exposes_subagent_tools():
    tools = asyncio.run(amcp.mcp.list_tools())
    names = {t.name for t in tools}
    assert {"agy_subagent_route", "agy_grok_subagent"} <= names


def test_agy_bridge_route_and_dryrun_with_guard(tmp_path):
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "agent-roles.yaml").write_text("grok_subagent_enabled: true\n", encoding="utf-8")
    store_dir = tmp_path / "coord"

    with patch.object(ab.grok_adapter.policy, "probe_grok_cli", return_value={
        "ok": True, "installed": True, "enabled": True, "allowEdit": True, "allowXaiApiKey": False,
        "maxConcurrent": 2, "cli": "C:/fake/grok.exe", "models": ["grok-4.7"],
    }):
        routed = ab.agy_route(
            goal="Inspect scripts/foo.py",
            devin_state={"saturated": True, "occupied": 20, "limit": 20},
            root=tmp_path,
        )
        assert routed["ok"] is True and routed["provider"] == "grok" and routed["commander"] == "antigravity"

        res = ab.agy_run_subagent(
            goal="Inspect scripts/foo.py",
            provider="grok",
            access="read-only",
            dry_run=True,
            root=tmp_path,
            store_dir=store_dir,
        )
        assert res["ok"] is True and res["commander"] == "antigravity"

    # Blocks Groq API
    groq_res = ab.agy_run_subagent(goal="Use api.groq.com", provider="grok", root=tmp_path, store_dir=store_dir)
    assert groq_res["ok"] is False and groq_res["errorClass"] == ErrorClass.GROQ_API_FORBIDDEN.value
