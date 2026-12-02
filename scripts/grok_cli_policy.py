#!/usr/bin/env python3
"""Grok CLI 1.0.92 auth, model allowlist, billing defense, and Groq-API prohibition policy.

Stdlib only; Windows cp949-safe. Never reads ~/.grok/auth.json or .env secrets.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import subprocess
from threading import Thread
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLES_PATH = REPO_ROOT / "configs" / "agent-roles.yaml"
DEFAULT_GROK_MODEL = "grok-4.7"
ALLOWED_GROK_MODELS = ("grok-4.7", "grok-4.7-build-fast", "grok-4.6", "grok-4.5")
GROK_CLI_AUTO_DISABLE_KST = "2026-12-13T00:00:00+09:00"
GROK_CLI_SUNSET_REASON = "grok_cli_auto_disabled_20261213"
DEFAULT_REPLACEMENT_ORDER = ("gemini_flash", "devin", "codex")
READ_ONLY_TOOLS = ("Read", "Grep", "Glob")
GROK_BLOCKED_FLAGS = (
    "--cli-chat-proxy-base-url",
    "--xai-api-base-url",
    "--sandbox",
)
GROQ_FORBIDDEN_ENV_KEYS = ("GROQ_API_KEY", "GROQ_BASE_URL", "GROQ_MODEL")
XAI_PAID_ENV_KEYS = ("XAI_API_KEY", "GROK_CODE_XAI_API_KEY")
_CREATION_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_SECRET_LINE_RE = re.compile(
    r"(?im)^\s*(?:authorization|set-cookie|cookie|proxy-authorization|x-api-key)\s*[:=]"
    r"|(?i:\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|password|client[_-]?secret)\s*[:=])"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|https?://[^\s/@]+:[^\s/@]+@"
    r"|\b(?:sk-[a-zA-Z0-9_-]{12,}|gsk_[a-zA-Z0-9_-]{12,}|xai-[a-zA-Z0-9_-]{12,}|"
    r"gh[pousr]_[a-zA-Z0-9_]{12,}|eyJ[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+)\b"
)
_GROQ_RE = re.compile(r"(?:\bgroq\b|api\.groq\.com|GROQ_API_KEY|groq/)", re.I)


def redact_grok_text(text: str | None, *, limit: int = 8000) -> str:
    """Remove credentials, bearer tokens, private keys, and raw secret lines."""
    if not isinstance(text, str):
        return ""
    out: list[str] = []
    in_key = False
    for line in text[:64000].splitlines():
        if "-----BEGIN " in line and "PRIVATE KEY-----" in line:
            in_key = True
            continue
        if in_key:
            if "-----END " in line and "PRIVATE KEY-----" in line:
                in_key = False
            continue
        if re.search(r"(?i)\bbearer\s+[\w.-]+", line) or _SECRET_LINE_RE.search(line):
            continue
        out.append(re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", line))
    return "\n".join(out).strip()[:limit]


def _parse_kst_cutoff(raw_ts: str | None) -> datetime:
    kst = timezone(timedelta(hours=9))
    text = str(raw_ts or "").strip().strip("'\"") or GROK_CLI_AUTO_DISABLE_KST
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        dt = datetime.fromisoformat(GROK_CLI_AUTO_DISABLE_KST)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=kst)
    return dt.astimezone(timezone.utc)


def evaluate_grok_cli_sunset(
    *,
    now: datetime | None = None,
    roles: dict[str, Any] | None = None,
    root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Evaluate 2026-12-13 00:00 KST Grok CLI auto-disable state without mutating config."""
    state = roles if isinstance(roles, dict) else grok_roles_state(root)
    cutoff_raw = str(state.get("sunsetCutoffKst") or GROK_CLI_AUTO_DISABLE_KST)
    cutoff_utc = _parse_kst_cutoff(cutoff_raw)
    override = bool(state.get("sunsetOverride", False))
    now_utc = (now or datetime.now(timezone.utc))
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        now_utc = now_utc.astimezone(timezone.utc)
    past_cutoff = now_utc >= cutoff_utc
    auto_disabled = past_cutoff and not override
    effective_enabled = bool(state.get("enabled", True)) and not auto_disabled
    disable_reason = ""
    if not state.get("enabled", True):
        disable_reason = "grok_subagent_disabled"
    elif auto_disabled:
        disable_reason = GROK_CLI_SUNSET_REASON
    return {
        "autoDisabled": auto_disabled,
        "pastCutoff": past_cutoff,
        "sunsetOverride": override,
        "sunsetCutoffKst": cutoff_raw,
        "effectiveEnabled": effective_enabled,
        "disableReason": disable_reason,
        "replacementOrder": list(state.get("replacementOrder") or DEFAULT_REPLACEMENT_ORDER),
    }


def grok_roles_state(root: Path = REPO_ROOT, *, now: datetime | None = None) -> dict[str, Any]:
    """Read grok_subagent_* switchboard values from configs/agent-roles.yaml."""
    roles_file = Path(root) / "configs" / "agent-roles.yaml"
    state: dict[str, Any] = {
        "exists": False,
        "enabled": True,
        "maxConcurrent": 2,
        "allowEdit": True,
        "allowXaiApiKey": False,
        "groqApiBlocked": True,
        "defaultModel": DEFAULT_GROK_MODEL,
        "fallbackOnDevinPressure": True,
        "sunsetCutoffKst": GROK_CLI_AUTO_DISABLE_KST,
        "sunsetOverride": False,
        "replacementOrder": list(DEFAULT_REPLACEMENT_ORDER),
    }
    try:
        raw = roles_file.read_text(encoding="utf-8-sig")
    except OSError:
        sunset = evaluate_grok_cli_sunset(now=now, roles=state, root=root)
        state.update({
            "effectiveEnabled": sunset["effectiveEnabled"],
            "autoDisabledBySchedule": sunset["autoDisabled"],
            "disableReason": sunset["disableReason"],
        })
        return state
    state["exists"] = True
    if m := re.search(r"(?m)^\s*grok_subagent_enabled\s*:\s*(true|false)\b", raw, re.I):
        state["enabled"] = m.group(1).lower() == "true"
    if m := re.search(r"(?m)^\s*grok_subagent_max_concurrent\s*:\s*(\d+)\b", raw):
        state["maxConcurrent"] = max(1, min(8, int(m.group(1))))
    if m := re.search(r"(?m)^\s*grok_subagent_allow_edit\s*:\s*(true|false)\b", raw, re.I):
        state["allowEdit"] = m.group(1).lower() == "true"
    if m := re.search(r"(?m)^\s*grok_subagent_allow_xai_api_key\s*:\s*(true|false)\b", raw, re.I):
        state["allowXaiApiKey"] = m.group(1).lower() == "true"
    if m := re.search(r"(?m)^\s*grok_subagent_fallback_on_devin_pressure\s*:\s*(true|false)\b", raw, re.I):
        state["fallbackOnDevinPressure"] = m.group(1).lower() == "true"
    if m := re.search(r"(?m)^\s*grok_subagent_sunset_override\s*:\s*(true|false)\b", raw, re.I):
        state["sunsetOverride"] = m.group(1).lower() == "true"
    if m := re.search(r"(?m)^\s*grok_subagent_auto_disable_after_kst\s*:\s*[\"']?([0-9T:+-]+)[\"']?", raw):
        state["sunsetCutoffKst"] = m.group(1).strip()
    if m := re.search(r"(?m)^\s*grok_subagent_replacement_order\s*:\s*\[([^\]]+)\]", raw):
        parsed = [p.strip().strip("'\"") for p in m.group(1).split(",") if p.strip().strip("'\"")]
        if parsed:
            state["replacementOrder"] = parsed
    if m := re.search(r"(?m)^\s*grok_subagent_default_model\s*:\s*[\"']?([A-Za-z0-9._-]+)", raw):
        cand = m.group(1).strip()
        if cand in ALLOWED_GROK_MODELS:
            state["defaultModel"] = cand
    sunset = evaluate_grok_cli_sunset(now=now, roles=state, root=root)
    state.update({
        "effectiveEnabled": sunset["effectiveEnabled"],
        "autoDisabledBySchedule": sunset["autoDisabled"],
        "disableReason": sunset["disableReason"],
    })
    return state


def resolve_grok_executable() -> str:
    """Locate grok.exe via GROK_EXE, ~/.grok/bin/grok.exe, or PATH."""
    env_exe = os.environ.get("GROK_EXE")
    if env_exe and Path(env_exe).is_file():
        return str(Path(env_exe).resolve())
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    for cand in (home / ".grok" / "bin" / "grok.exe", home / ".grok" / "bin" / "grok"):
        if cand.is_file():
            return str(cand.resolve())
    return shutil.which("grok.exe") or shutil.which("grok") or ""


def check_model_policy(model: str | None, *, roles: dict[str, Any] | None = None) -> tuple[bool, str, str]:
    """Validate requested Grok CLI model against allowlist and Groq-API prohibition."""
    default_model = str((roles or {}).get("defaultModel") or DEFAULT_GROK_MODEL)
    req = str(model or default_model).strip() or default_model
    if _GROQ_RE.search(req):
        return False, "groq_api_forbidden", req
    if req not in ALLOWED_GROK_MODELS:
        return False, f"unsupported_grok_model:{req}", req
    return True, "ok", req


def check_groq_prohibition(
    *,
    prompt: str = "",
    model: str = "",
    argv: list[str] | None = None,
    env: dict[str, str] | None = None,
) -> tuple[bool, str]:
    """Fail closed if any Groq API key, endpoint, flag, or model is requested."""
    if model and _GROQ_RE.search(model):
        return False, "groq_api_forbidden"
    if prompt and _GROQ_RE.search(prompt) and re.search(r"(?i)(?:GROQ_API_KEY|api\.groq\.com|use\s+groq)", prompt):
        return False, "groq_api_forbidden"
    for arg in argv or ():
        if _GROQ_RE.search(str(arg)):
            return False, "groq_api_forbidden"
    if env:
        for k, v in env.items():
            if k.upper().startswith("GROQ_") and str(v or "").strip():
                return False, "groq_api_forbidden"
    return True, ""


def build_isolated_grok_env(
    root: Path = REPO_ROOT,
    *,
    base_env: dict[str, str] | None = None,
    allow_xai_api_key: bool | None = None,
) -> dict[str, str]:
    """Build sanitized child environment isolating Codex/Cursor/Claude hooks and blocking Groq/unapproved XAI keys."""
    roles = grok_roles_state(root)
    xai_ok = roles["allowXaiApiKey"] if allow_xai_api_key is None else bool(allow_xai_api_key)
    src = dict(os.environ if base_env is None else base_env)
    cleaned: dict[str, str] = {}
    for k, v in src.items():
        ku = k.upper()
        if ku in GROQ_FORBIDDEN_ENV_KEYS or ku.startswith("GROQ_"):
            continue
        if not xai_ok and ku in XAI_PAID_ENV_KEYS:
            continue
        cleaned[k] = v
    cleaned["GROK_CODEX_SESSIONS_ENABLED"] = "false"
    cleaned["GROK_CURSOR_MCPS_ENABLED"] = "false"
    cleaned["GROK_CLAUDE_MCPS_ENABLED"] = "false"
    cleaned.setdefault("PYTHONIOENCODING", "utf-8")
    return cleaned


def grok_usage_unsupported(returncode: int, stdout: str, stderr: str) -> bool:
    """Detect Grok CLI 1.0.92 expected non-TUI `grok usage` refusal."""
    norm = " ".join(f"{stdout}\n{stderr}".casefold().split()).replace("\u2019", "'")
    return (
        returncode == 1
        and norm.removeprefix("error: ")
        == "`grok usage` can't show your plan's usage here yet. run /usage inside grok instead."
    )


def probe_acp_cached_auth(command: str, root: Path, *, env: dict[str, str] | None = None, timeout_sec: float = 7.0) -> dict[str, Any]:
    """Probe Grok CLI ACP `initialize` + `authenticate(cached_token)` without invoking a model."""
    deadline = time.monotonic() + timeout_sec
    proc = subprocess.Popen(
        [command, "--no-auto-update", "agent", "stdio"],
        cwd=str(root),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env or build_isolated_grok_env(root),
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_CREATION_FLAGS,
    )
    replies: Queue[str | None] = Queue()

    def _reader() -> None:
        try:
            assert proc.stdout is not None
            for _ in range(16):
                line = proc.stdout.readline(65537)
                if not line or len(line) > 65536:
                    break
                replies.put(line)
        except (OSError, ValueError):
            pass
        finally:
            replies.put(None)

    def _rpc(msg_id: int, method: str, params: dict[str, Any]) -> dict[str, Any] | None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params}) + "\n")
        proc.stdin.flush()
        while (rem := deadline - time.monotonic()) > 0:
            line = replies.get(timeout=rem)
            if line is None:
                break
            resp = json.loads(line)
            if not isinstance(resp, dict) or resp.get("jsonrpc") != "2.0":
                break
            if type(resp.get("id")) is int and resp["id"] == msg_id:
                res = resp.get("result")
                return res if "error" not in resp and isinstance(res, dict) else None
        return None

    t = Thread(target=_reader, daemon=True)
    try:
        t.start()
        init = _rpc(1, "initialize", {"protocolVersion": 1}) or {}
        methods = init.get("authMethods")
        if (
            type(init.get("protocolVersion")) is not int
            or init["protocolVersion"] != 1
            or not isinstance(methods, list)
            or not any(isinstance(m, dict) and m.get("id") == "cached_token" for m in methods)
        ):
            return {"ok": False, "authMethod": "none", "reason": "cached_token_unsupported"}
        auth = _rpc(2, "authenticate", {"methodId": "cached_token", "_meta": {"headless": True}})
        if auth is None:
            return {"ok": False, "authMethod": "cached_token", "reason": "cached_token_auth_failed"}
        return {"ok": True, "authMethod": "cached_token", "reason": "authenticated"}
    except (Empty, OSError, ValueError):
        return {"ok": False, "authMethod": "cached_token", "reason": "acp_probe_failed"}
    finally:
        try:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if proc.stdin is not None:
            proc.stdin.close()
        if t.ident is not None:
            t.join(timeout=1)
        if not t.is_alive() and proc.stdout is not None:
            proc.stdout.close()


def probe_grok_cli(
    root: Path = REPO_ROOT,
    *,
    now: datetime | None = None,
    allow_sunset_resume: bool = False,
) -> dict[str, Any]:
    """Check Grok CLI installation, roles switchboard, sunset schedule, version, models, and grok.com auth."""
    roles = grok_roles_state(root, now=now)
    exe = resolve_grok_executable()
    if not roles["enabled"]:
        return {
            "ok": False, "installed": bool(exe), "enabled": False,
            "effectiveEnabled": False, "autoDisabledBySchedule": roles["autoDisabledBySchedule"],
            "sunsetCutoffKst": roles["sunsetCutoffKst"], "sunsetOverride": roles["sunsetOverride"],
            "replacementOrder": roles["replacementOrder"],
            "cli": exe, "reason": "grok_subagent_disabled",
        }
    if roles["autoDisabledBySchedule"] and not allow_sunset_resume:
        return {
            "ok": False, "installed": bool(exe), "enabled": roles["enabled"],
            "effectiveEnabled": False, "autoDisabledBySchedule": True,
            "sunsetCutoffKst": roles["sunsetCutoffKst"], "sunsetOverride": roles["sunsetOverride"],
            "replacementOrder": roles["replacementOrder"],
            "cli": exe, "reason": GROK_CLI_SUNSET_REASON,
        }
    if not exe:
        return {
            "ok": False, "installed": False, "enabled": roles["enabled"],
            "effectiveEnabled": False, "autoDisabledBySchedule": False,
            "sunsetCutoffKst": roles["sunsetCutoffKst"], "sunsetOverride": roles["sunsetOverride"],
            "replacementOrder": roles["replacementOrder"],
            "reason": "grok_cli_missing",
        }
    env = build_isolated_grok_env(root)
    version = ""
    try:
        ver_proc = subprocess.run(
            [exe, "--no-auto-update", "--version"],
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=8,
            creationflags=_CREATION_FLAGS,
        )
        version = (ver_proc.stdout or ver_proc.stderr or "").strip().splitlines()[0] if ver_proc.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired, IndexError):
        version = ""
    if not version:
        return {"ok": False, "installed": True, "enabled": True, "cli": exe, "reason": "grok_version_probe_failed"}

    usage_state = "unknown"
    auth_ok = False
    auth_reason = "unverified"
    try:
        u_proc = subprocess.run(
            [exe, "--no-auto-update", "usage", "--json"],
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=8,
            creationflags=_CREATION_FLAGS,
        )
        if u_proc.returncode == 0:
            quota = json.loads(u_proc.stdout or "{}")
            exhausted = bool(quota.get("exhausted"))
            rem = quota.get("remaining", quota.get("remainingCredits"))
            if quota and not quota.get("error") and not exhausted and not (isinstance(rem, (int, float)) and rem <= 0):
                auth_ok, usage_state, auth_reason = True, "json_quota_ok", "authenticated"
            else:
                auth_ok, usage_state, auth_reason = False, "quota_exhausted", "rate_limited"
        elif grok_usage_unsupported(u_proc.returncode, u_proc.stdout or "", u_proc.stderr or ""):
            usage_state = "cli_usage_unsupported_use_acp"
            acp = probe_acp_cached_auth(exe, root, env=env)
            auth_ok = bool(acp.get("ok"))
            auth_reason = str(acp.get("reason") or "acp_probe_failed")
        else:
            auth_reason = "usage_probe_failed"
    except (OSError, subprocess.TimeoutExpired, ValueError):
        auth_reason = "usage_probe_exception"

    return {
        "ok": auth_ok,
        "installed": True,
        "enabled": roles["enabled"],
        "effectiveEnabled": roles["effectiveEnabled"],
        "autoDisabledBySchedule": roles["autoDisabledBySchedule"],
        "sunsetCutoffKst": roles["sunsetCutoffKst"],
        "sunsetOverride": roles["sunsetOverride"],
        "replacementOrder": roles["replacementOrder"],
        "allowEdit": roles["allowEdit"],
        "allowXaiApiKey": roles["allowXaiApiKey"],
        "groqApiBlocked": True,
        "maxConcurrent": roles["maxConcurrent"],
        "defaultModel": roles["defaultModel"],
        "models": list(ALLOWED_GROK_MODELS),
        "cli": exe,
        "version": version,
        "usageState": usage_state,
        "authOk": auth_ok,
        "reason": auth_reason if not auth_ok else "ready",
    }
