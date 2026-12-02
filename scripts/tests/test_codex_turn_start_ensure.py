"""Focused contract tests for env_session_ensure in codex_turn_start_cli."""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys
from contextlib import redirect_stdout

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import codex_turn_start_cli as cli  # noqa: E402
import env_session_ensure  # noqa: E402


def env_payload(status="HEALTHY", *, down=(), held=(), spawned=False,
                lock_held=False, recovery_reason="probe"):
    down = list(down)
    held = list(held)
    total = 10
    healthy = total - len(down)
    return {
        "schema": env_session_ensure.SCHEMA,
        "status": status,
        "healthy": status == "HEALTHY",
        "counts": {
            "total": total,
            "healthy": healthy,
            "down": len(down),
            "unknown": 0,
            "held": len(held),
        },
        "downServices": down,
        "unknownServices": [],
        "heldServices": held,
        "lock": {"held": lock_held, "state": "held" if lock_held else "unheld"},
        "recovery": {
            "needed": bool(down),
            "spawned": spawned,
            "pid": 4321 if spawned else None,
            "detached": spawned,
            "reason": recovery_reason,
        },
        "elapsedMs": 3.5,
    }


@pytest.fixture
def fast_checks(monkeypatch):
    monkeypatch.setattr(cli, "check_preflight", lambda *a, **k: {
        "status": "ok", "verdict": "OK", "warnChecks": [], "toolPick": {},
    })
    monkeypatch.setattr(cli, "check_scope_lease", lambda *a, **k: {
        "status": "ok", "active": 0, "expired": 0, "corrupt": 0,
        "blocking": 0, "openClaims": 0, "activeJournals": 0,
    })
    monkeypatch.setattr(cli, "check_cockpit", lambda *a, **k: {
        "status": "ok", "reason": "",
        "chat": {"ok": True, "code": 200, "ms": 1},
        "queue": {"total": 0, "recent": 0, "states": {}},
        "dispatch": {"maxConcurrent": 1, "minFreeRamGB": 4},
        "devinModels": {"status": "skip", "reason": "fixture", "models": {}},
        "ctxPack": {"ok": True, "check": "FRESH", "stale": False},
        "tokenDietHints": [],
    })
    monkeypatch.setattr(cli, "check_memsync", lambda *a, **k: {
        "status": "skip", "reason": "fixture",
    })
    monkeypatch.setattr(cli, "check_checkpoint", lambda *a, **k: {
        "status": "skip", "reason": "fixture",
    })
    monkeypatch.setattr(cli, "check_git_experience", lambda *a, **k: None)
    monkeypatch.setattr(cli, "check_git_cycle", lambda *a, **k: None)
    monkeypatch.setattr(cli, "check_spring_cycle", lambda *a, **k: None)


def run_main(argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = cli.main(argv)
    return code, buf.getvalue()


def test_default_report_probe_is_read_only_and_compact_prints_env_ok(monkeypatch, fast_checks):
    calls = {}

    def fake_ensure(**kwargs):
        calls.update(kwargs)
        return env_payload("HEALTHY")

    monkeypatch.setattr(env_session_ensure, "ensure_environment", fake_ensure)
    args = cli.build_parser().parse_args(["--for", "agy"])
    report = cli.collect_report(args)

    assert calls["ensure"] is False
    assert calls["refresh_meta"] is False
    assert calls["timeout_sec"] == cli.ENV_PROBE_TIMEOUT_SEC
    row = report["checks"]["env"]
    assert row["state"] == "ok"
    assert row["status"] == "ok"
    assert "env=ok" in cli.render_compact(report)


def test_ensure_env_flag_passes_true_and_marks_spawned_recovery(monkeypatch, fast_checks):
    calls = {}

    def fake_ensure(**kwargs):
        calls.update(kwargs)
        return env_payload(
            "RECOVERY_SPAWNED", down=("rag-backend-18180",),
            spawned=True, recovery_reason="spawned",
        )

    monkeypatch.setattr(env_session_ensure, "ensure_environment", fake_ensure)
    args = cli.build_parser().parse_args(["--for", "agy", "--ensure-env"])
    report = cli.collect_report(args)

    assert calls["ensure"] is True
    row = report["checks"]["env"]
    assert row["state"] == "recovering"
    assert row["recovery"]["spawned"] is True
    assert row["recovery"]["detached"] is True
    assert row["recovery"]["pid"] == 4321
    assert "env=recovering" in cli.render_compact(report)


@pytest.mark.parametrize(
    ("status", "lock_held", "expected"),
    (
        ("HEALTHY", False, "ok"),
        ("DEGRADED", False, "degraded"),
        ("UNKNOWN", False, "degraded"),
        ("HELD", False, "degraded"),
        ("ERROR", False, "degraded"),
        ("RECOVERY_ERROR", False, "degraded"),
        ("RECOVERY_LOCKED", False, "recovering"),
        ("RECOVERY_SPAWNED", False, "recovering"),
        ("DEGRADED", True, "recovering"),
    ),
)
def test_env_compact_state_mapping(status, lock_held, expected):
    payload = env_payload(
        status,
        down=() if status == "HEALTHY" else ("rag-backend-18180",),
        spawned=status == "RECOVERY_SPAWNED",
        lock_held=lock_held,
    )
    assert cli.env_compact_state(payload) == expected


def test_env_probe_exception_is_failsoft_degraded(monkeypatch):
    def raising(**kwargs):
        raise RuntimeError("fixture")

    monkeypatch.setattr(env_session_ensure, "ensure_environment", raising)
    row = cli.check_env_session(ROOT, ensure=False)
    assert row["status"] == "warn"
    assert row["state"] == "degraded"
    assert row["reason"] == "RuntimeError"


def test_missing_env_module_is_failsoft_degraded(monkeypatch):
    real_import = cli._import_module

    def fake_import(name):
        if name == "env_session_ensure":
            return None
        return real_import(name)

    monkeypatch.setattr(cli, "_import_module", fake_import)
    row = cli.check_env_session(ROOT, ensure=False)
    assert row["status"] == "warn"
    assert row["state"] == "degraded"
    assert row["reason"] == "env-session-ensure-module-absent"


def test_json_output_preserves_schema_and_adds_env_check(monkeypatch, fast_checks):
    monkeypatch.setattr(
        env_session_ensure, "ensure_environment",
        lambda **kwargs: env_payload("DEGRADED", down=("memsync",)),
    )
    code, out = run_main(["--for", "agy", "--json", "--skip-memsync"])
    assert code == 0
    doc = json.loads(out)
    assert doc["schemaVersion"] == "demo1.turn-start.v1"
    for name in ("preflight", "scopeLease", "cockpit", "memsync", "checkpoint"):
        assert name in doc["checks"]
    assert doc["checks"]["env"]["state"] == "degraded"
    assert doc["checks"]["env"]["downServices"] == ["memsync"]


def test_codemode_includes_env_and_stays_within_byte_budget(monkeypatch, fast_checks):
    monkeypatch.setattr(
        env_session_ensure, "ensure_environment",
        lambda **kwargs: env_payload("HEALTHY"),
    )
    args = cli.build_parser().parse_args(["--for", "agy"])
    report = cli.collect_report(args)
    out = cli.render_for_codemode(report)
    assert "env=ok" in out
    assert len(out.encode("utf-8")) <= cli.CODEMODE_MAX_BYTES


def test_session_hook_env_fits_hook_stdout_budget():
    snap = {
        "policy": {},
        "pack": {"check": "FRESH", "staleTop": []},
        "scopeLease": {"blocking": 0, "expired": 0},
        "memsync": {"ageSec": 1, "grokFlag": False},
        "env": {"state": "recovering"},
    }
    raw = cli.render_hook_payload("session-start", snap)
    assert len(raw.encode("utf-8")) <= cli.HOOK_STDOUT_MAX_BYTES
    ctx = json.loads(raw)["hookSpecificOutput"]["additionalContext"]
    assert len(ctx.encode("utf-8")) <= cli.HOOK_CONTEXT_MAX_BYTES
    assert "env=recovering" in ctx


def test_user_prompt_hook_does_not_probe_env(monkeypatch):
    monkeypatch.setattr(cli, "check_scope_lease", lambda *a, **k: {"blocking": 0, "expired": 0})
    monkeypatch.setattr(cli, "check_memsync", lambda *a, **k: {"ageSec": 1, "grokFlag": False})
    monkeypatch.setattr(cli, "_devin_models", lambda *a, **k: {})
    monkeypatch.setattr(cli, "_mod", lambda name: None)

    def forbidden(*a, **k):
        raise AssertionError("user-prompt hook must not probe env")

    monkeypatch.setattr(cli, "check_env_session", forbidden)
    snap = cli.collect_hook_snapshot(ROOT, ROOT, [], "user-prompt", ask="chat verify")
    assert "env" not in snap


def test_renderers_remain_backward_compatible_without_env():
    report = {
        "generatedAt": "fixture", "root": "fixture", "elapsedMs": 1.0,
        "warnChecks": [],
        "checks": {
            "preflight": {"verdict": "OK", "status": "ok"},
            "scopeLease": {},
            "cockpit": {},
            "memsync": {},
            "checkpoint": {},
        },
    }
    assert "env=" not in cli.render_compact(report)
    assert "env=" not in cli.render_for_codemode(report)
