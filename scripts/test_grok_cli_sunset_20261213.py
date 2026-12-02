"""Offline unit tests for 2026-12-13 00:00 KST Grok CLI auto-disable across Python orchestrators."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import awx_grok_review_fallback as review_fb  # noqa: E402
import grok_cli_policy as gpol  # noqa: E402
import grok_provider_adapter as gpa  # noqa: E402
import orchestra_route as routing  # noqa: E402

KST = timezone(timedelta(hours=9))
PRE_CUTOFF = datetime(2026, 12, 12, 23, 59, 59, tzinfo=KST)
AT_CUTOFF = datetime(2026, 12, 13, 0, 0, 0, tzinfo=KST)


def _setup_repo(tmp_path: Path, *, enabled: bool = True, override: bool = False) -> Path:
    (tmp_path / "configs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "configs" / "agent-roles.yaml").write_text(
        "\n".join([
            f"grok_subagent_enabled: {'true' if enabled else 'false'}",
            "grok_subagent_max_concurrent: 2",
            "grok_subagent_allow_edit: true",
            "grok_subagent_auto_disable_after_kst: '2026-12-13T00:00:00+09:00'",
            f"grok_subagent_sunset_override: {'true' if override else 'false'}",
            "grok_subagent_replacement_order: [gemini_flash, devin, codex]",
        ]) + "\n",
        encoding="utf-8",
    )
    return tmp_path


def test_grok_cli_policy_three_states_and_override(tmp_path):
    root = _setup_repo(tmp_path, enabled=True, override=False)

    # 1. Pre-12/13 available
    roles_pre = gpol.grok_roles_state(root, now=PRE_CUTOFF)
    assert roles_pre["enabled"] is True
    assert roles_pre["effectiveEnabled"] is True
    assert roles_pre["autoDisabledBySchedule"] is False

    # 2. Pre-12/13 disabled/unavailable
    root_off = _setup_repo(tmp_path / "off", enabled=False, override=False)
    roles_off = gpol.grok_roles_state(root_off, now=PRE_CUTOFF)
    assert roles_off["effectiveEnabled"] is False
    assert roles_off["disableReason"] == "grok_subagent_disabled"

    # 3. Post-12/13 auto-disabled
    roles_post = gpol.grok_roles_state(root, now=AT_CUTOFF)
    assert roles_post["enabled"] is True
    assert roles_post["effectiveEnabled"] is False
    assert roles_post["autoDisabledBySchedule"] is True
    assert roles_post["disableReason"] == "grok_cli_auto_disabled_20261213"

    with patch.object(gpol, "resolve_grok_executable", return_value="C:/fake/grok.exe"):
        probe = gpol.probe_grok_cli(root, now=AT_CUTOFF)
    assert probe["ok"] is False
    assert probe["autoDisabledBySchedule"] is True
    assert probe["reason"] == "grok_cli_auto_disabled_20261213"
    assert probe["replacementOrder"] == ["gemini_flash", "devin", "codex"]

    # Real probe allows post-cutoff check only when allow_sunset_resume=True (in-flight settlement)
    ver_ok = type("Proc", (), {"returncode": 0, "stdout": "grok 1.0.0\n", "stderr": ""})()
    usage_ok = type("Proc", (), {"returncode": 0, "stdout": '{"remaining": 5}', "stderr": ""})()
    with patch.object(gpol, "resolve_grok_executable", return_value="C:/fake/grok.exe"), \
         patch.object(gpol.subprocess, "run", side_effect=[ver_ok, usage_ok]):
        resumed_probe = gpol.probe_grok_cli(root, now=AT_CUTOFF, allow_sunset_resume=True)
    assert resumed_probe["ok"] is True
    assert resumed_probe["reason"] == "ready"

    # 4. Config override re-enables without code deletion
    root_ov = _setup_repo(tmp_path / "ov", enabled=True, override=True)
    roles_ov = gpol.grok_roles_state(root_ov, now=AT_CUTOFF)
    assert roles_ov["effectiveEnabled"] is True
    assert roles_ov["autoDisabledBySchedule"] is False


def test_grok_adapter_blocks_new_run_after_cutoff_but_preserves_in_flight_resume(tmp_path):
    root = _setup_repo(tmp_path, enabled=True, override=False)
    post_sunset = {
        "autoDisabled": True,
        "pastCutoff": True,
        "sunsetOverride": False,
        "sunsetCutoffKst": "2026-12-13T00:00:00+09:00",
        "effectiveEnabled": False,
        "disableReason": "grok_cli_auto_disabled_20261213",
        "replacementOrder": ["gemini_flash", "devin", "codex"],
    }
    with patch.object(gpa.policy, "evaluate_grok_cli_sunset", return_value=post_sunset):
        res_new = gpa.run_task(task="Inspect new task", project=root, access="read-only", store=root / "coord")
    assert res_new["ok"] is False
    assert res_new["reason"] == "grok_cli_auto_disabled_20261213"
    assert res_new["replacementOrder"] == ["gemini_flash", "devin", "codex"]

    # Existing in-flight resume bypasses BOTH the initial sunset gate AND passes allow_sunset_resume=True to probe_grok_cli
    seen_kwargs: list[dict[str, object]] = []
    orig_probe = gpol.probe_grok_cli

    def _probe_resume(proj, **kwargs):
        seen_kwargs.append(kwargs)
        return orig_probe(proj, now=AT_CUTOFF, **kwargs)

    with patch.object(gpa.policy, "evaluate_grok_cli_sunset", return_value=post_sunset), \
         patch.object(gpa.policy, "probe_grok_cli", side_effect=_probe_resume), \
         patch.object(gpa.policy, "resolve_grok_executable", return_value=""):
        res_resume = gpa.run_task(
            task="Resume in-flight task", project=root, access="read-only",
            resume=True, session_id="inflight-1", store=root / "coord",
        )
    assert seen_kwargs == [{"allow_sunset_resume": True}]
    assert res_resume["reason"] == "grok_cli_missing"
    assert res_resume["reason"] != "grok_cli_auto_disabled_20261213"


def test_review_fallback_handles_sunset_reason_and_orchestra_reroutes(tmp_path, monkeypatch):
    monkeypatch.setenv("AWX_GROK_REVIEW_FALLBACK_ALLOW_TESTS", "1")
    assert "grok_cli_auto_disabled_20261213" in review_fb.ELIGIBLE
    blocked = {
        "ok": False, "status": "blocked", "reason": "grok_cli_auto_disabled_20261213",
        "blockers": [], "findings": [],
    }
    with patch.object(review_fb, "settings", return_value={
        "enabled": True, "order": ["codex"], "eligibleReasons": list(review_fb.ELIGIBLE),
    }):
        out = review_fb.apply(
            {"mode": "review", "requestId": "sunset-check"},
            blocked,
            codex_review=lambda p: {"ok": True, "reason": "codex_ok", "findings": [
                {"severity": "medium", "claim": "ok", "evidenceIds": ["E1"], "suggestedCheck": "verify"}
            ]},
        )
    assert any("fallback=codex ok" in b for b in out["blockers"])
    assert len(out["findings"]) == 1

    root = _setup_repo(tmp_path, enabled=True, override=False)
    rules = json.loads((Path(__file__).resolve().parent / "fixtures" / "orchestra" / "route-rules.json").read_text(encoding="utf-8"))
    store = tmp_path / "orch"
    store.mkdir()
    sig = {"id": "idea-1", "kind": "idea", "summary": "maybe", "files": []}

    pre_decision = routing.decide(root, store, sig, rules, grokbot_absent=False, now=PRE_CUTOFF)
    assert pre_decision["lane"] == "GROKBOT_AMPLIFY"

    post_decision = routing.decide(root, store, sig, rules, grokbot_absent=False, now=AT_CUTOFF)
    assert post_decision["lane"] == "DEVIN"
    assert post_decision["grokSunsetDisabled"] is True
    assert post_decision["devinReadOnly"] is True
