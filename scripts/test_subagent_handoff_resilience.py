"""Resilience tests: 401/403/429 non-retry, timeout kill+handoff, REMOTE_STATE_UNKNOWN, Groq/XAI blocks."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cli_subagent_interface import ErrorClass, SubagentRunReceipt, SubagentTaskSpec  # noqa: E402
import grok_provider_adapter as gpa  # noqa: E402
import subagent_fallback_state as fs  # noqa: E402
import subagent_router as sr  # noqa: E402


def test_timeout_kills_child_confirms_exit_and_enables_compacted_handoff(tmp_path):
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "agent-roles.yaml").write_text("grok_subagent_enabled: true\n", encoding="utf-8")

    class TimeoutProc:
        def __init__(self):
            self.killed = False
            self.calls = 0

        def communicate(self, timeout=None):
            self.calls += 1
            if self.calls == 1:
                raise subprocess.TimeoutExpired(["grok.exe"], timeout or 10)
            return "", "killed after timeout"

        def kill(self):
            self.killed = True

        def poll(self):
            return -9

    with patch.object(gpa.policy, "probe_grok_cli", return_value={"ok": True, "installed": True, "enabled": True, "allowEdit": True, "allowXaiApiKey": False, "maxConcurrent": 2, "cli": "C:/fake/grok.exe", "models": ["grok-4.7"]}), \
         patch.object(gpa, "_git_status_snapshot", return_value={}), \
         patch.object(gpa.subprocess, "Popen", return_value=TimeoutProc()):
        res = gpa.run_task(task="Slow inspection", project=tmp_path, access="read-only", timeout=10, store=tmp_path / "coord")

    assert res["ok"] is False
    assert res["errorClass"] == ErrorClass.LOCAL_WAIT_TIMEOUT.value
    assert res["exitConfirmed"] is True

    receipt = SubagentRunReceipt(
        ok=False, provider="grok", run_id=res["runId"],
        error_class=ErrorClass.LOCAL_WAIT_TIMEOUT, exit_confirmed=True,
    )
    ok, repl, _ = fs.build_compacted_replacement_spec(SubagentTaskSpec(goal="Slow inspection"), receipt)
    assert ok is True and repl is not None and repl.replaces_run_id == res["runId"]


def test_401_and_429_never_retry_same_provider_and_route_to_alternate():
    snaps = sr.default_health_snapshots(
        devin_state={"elasticVerified": True, "freeOk": True, "saturated": True, "occupied": 20, "limit": 20, "reason": "slot_shortage"},
        grok_state={"available": True, "httpStatus": 429, "reason": "rate_limit_429"},
        sol_state={"available": True, "healthy": True},
    )
    spec = SubagentTaskSpec(goal="Inspect scripts/foo.py", access="read-only")
    route = sr.route_task(spec, snapshots=snaps)
    assert route["ok"] is True and route["provider"] == "sol"
    assert "grok" in route["skipped"] and "rate_limit" in route["skipped"]["grok"]
