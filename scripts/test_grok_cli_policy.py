"""Offline unit tests for scripts/grok_cli_policy.py."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import grok_cli_policy as gpol  # noqa: E402


def test_model_allowlist_and_groq_prohibition():
    ok, reason, model = gpol.check_model_policy("")
    assert ok and reason == "ok" and model == "grok-4.7"

    for allowed in ("grok-4.7", "grok-4.7-build-fast", "grok-4.6", "grok-4.5"):
        ok, _, m = gpol.check_model_policy(allowed)
        assert ok and m == allowed

    for bad in ("groq-llama", "groq/mixtral", "gpt-4o", "claude-3"):
        ok, reason, _ = gpol.check_model_policy(bad)
        assert not ok

    ok_env, reason_env = gpol.check_groq_prohibition(env={"GROQ_API_KEY": "gsk_secret"})
    assert not ok_env and reason_env == "groq_api_forbidden"


def test_isolated_env_strips_groq_and_unapproved_xai_keys(tmp_path):
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "agent-roles.yaml").write_text(
        "grok_subagent_enabled: true\ngrok_subagent_allow_xai_api_key: false\n",
        encoding="utf-8",
    )
    cleaned = gpol.build_isolated_grok_env(
        tmp_path,
        base_env={
            "PATH": "C:\\Windows",
            "GROQ_API_KEY": "gsk_123",
            "XAI_API_KEY": "xai_paid",
            "GROK_CODE_XAI_API_KEY": "xai_paid2",
        },
    )
    assert "GROQ_API_KEY" not in cleaned
    assert "XAI_API_KEY" not in cleaned
    assert "GROK_CODE_XAI_API_KEY" not in cleaned
    assert cleaned["GROK_CODEX_SESSIONS_ENABLED"] == "false"
    assert cleaned["GROK_CURSOR_MCPS_ENABLED"] == "false"
    assert cleaned["GROK_CLAUDE_MCPS_ENABLED"] == "false"


def test_probe_grok_cli_handles_usage_unsupported_via_acp(tmp_path):
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "agent-roles.yaml").write_text("grok_subagent_enabled: true\n", encoding="utf-8")

    def fake_run(argv, **kwargs):
        if "--version" in argv:
            return SimpleNamespace(returncode=0, stdout="grok 1.0.92 [stable]", stderr="")
        return SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="Error: `grok usage` can't show your plan's usage here yet. Run /usage inside grok instead.",
        )

    with patch.object(gpol, "resolve_grok_executable", return_value="C:/fake/grok.exe"), \
         patch.object(gpol.subprocess, "run", side_effect=fake_run), \
         patch.object(gpol, "probe_acp_cached_auth", return_value={"ok": True, "authMethod": "cached_token", "reason": "authenticated"}):
        cutoff = datetime.fromisoformat("2026-12-13T00:00:00+09:00")
        res = gpol.probe_grok_cli(tmp_path, now=cutoff - timedelta(seconds=1))
    assert res["ok"] is True
    assert res["usageState"] == "cli_usage_unsupported_use_acp"
    assert res["groqApiBlocked"] is True


def test_probe_stops_before_cli_and_acp_from_sunset(tmp_path):
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "agent-roles.yaml").write_text("grok_subagent_enabled: true\n", encoding="utf-8")
    cutoff = datetime.fromisoformat("2026-12-13T00:00:00+09:00")
    with patch.object(gpol, "resolve_grok_executable", return_value="C:/fake/grok.exe"), \
         patch.object(gpol.subprocess, "run") as cli, patch.object(gpol, "probe_acp_cached_auth") as acp:
        for now in (cutoff, cutoff + timedelta(days=1)):
            res = gpol.probe_grok_cli(tmp_path, now=now)
            assert res["ok"] is False and res["effectiveEnabled"] is False
            assert res["autoDisabledBySchedule"] is True
            assert res["reason"] == gpol.GROK_CLI_SUNSET_REASON
        cli.assert_not_called()
        acp.assert_not_called()


def test_redact_grok_text_strips_keys_and_bearer():
    raw = "Normal line\nAuthorization: Bearer abc.def.ghi\nxai-secret123456789012\nKeep this"
    red = gpol.redact_grok_text(raw)
    assert "Normal line" in red
    assert "Keep this" in red
    assert "Bearer" not in red
    assert "xai-secret" not in red
