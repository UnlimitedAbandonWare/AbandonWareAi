"""Environment check for AbandonWareAi virtual-user conversation testing."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .redaction import REPO_ROOT, redact_text

KST = timezone(timedelta(hours=9), "KST")
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _run_cmd(cmd: list[str], *, timeout: int = 12) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return -1, "", "timeout"
    except OSError as exc:
        return -1, "", f"os_error:{type(exc).__name__}"


def check_codex_cli() -> dict[str, Any]:
    """Verify bundled or PATH codex.exe and non-interactive exec capability."""
    try:
        import agy_codex_sol as sol  # type: ignore
        exe = sol.resolve_codex_exe()
        active = sol.get_active_codex_count()
    except Exception:
        exe = Path(shutil.which("codex")) if shutil.which("codex") else None
        active = None
    if not exe or not exe.is_file():
        return {"available": False, "reason": "codex_exe_missing"}
    rc, out, err = _run_cmd([str(exe), "--version"], timeout=6)
    login_rc, login_out, login_err = _run_cmd([str(exe), "login", "status"], timeout=6)
    login_text = (login_out or login_err).splitlines()[0] if (login_out or login_err) else ""
    return {
        "available": rc == 0,
        "executable": str(exe),
        "version": redact_text(out or err, max_len=120),
        "loginStatus": redact_text(login_text, max_len=120),
        "oauthAuthenticated": login_rc == 0 and "Logged in" in login_text,
        "activeExecProcesses": active,
        "defaultModel": "gpt-6.2-sol",
    }


def check_devin_cli() -> dict[str, Any]:
    """Verify devin CLI and swe21_policy Free window compliance (never lightning/cloud)."""
    devin_cmd = shutil.which("devin") or shutil.which("devin.cmd")
    if not devin_cmd:
        return {"available": False, "reason": "devin_cli_missing"}
    rc, out, err = _run_cmd([devin_cmd, "--version"], timeout=8)
    policy_script = Path.home() / "grokbot-tools" / "devin-dispatch" / "swe21_policy.py"
    policy_status: dict[str, Any] = {"checked": False}
    if policy_script.is_file():
        prc, pout, _ = _run_cmd([sys.executable, "-B", str(policy_script), "check", "--model", "swe-2-1-max"], timeout=10)
        try:
            policy_status = json.loads(pout.splitlines()[-1]) if pout else {"rc": prc}
        except ValueError:
            policy_status = {"rc": prc, "raw": redact_text(pout, max_len=160)}
    return {
        "available": rc == 0,
        "executable": devin_cmd,
        "version": redact_text(out or err, max_len=120),
        "recommendedModel": "swe-2-1-max",
        "blockedModels": ["*-lightning", "--cloud", "paid_fallback"],
        "swe21Policy": policy_status,
    }


def check_playwright_browser() -> dict[str, Any]:
    """Check Node.js and Playwright/Playwright-Core resolution without launching admin elevation."""
    node = shutil.which("node")
    if not node:
        return {"available": False, "reason": "node_missing"}
    pw_core = REPO_ROOT / "var" / "input-verify" / "node_modules" / "playwright-core"
    probe_js = (
        "const {createRequire}=require('node:module');"
        "const path=require('node:path');"
        "const r=createRequire(path.resolve('package.json'));"
        "let found=null;"
        "for(const c of ['playwright','playwright-core',"
        + json.dumps(str(pw_core))
        + "]){try{const m=r(c);if(m&&m.chromium){found=c;break;}}catch{}}"
        "console.log(JSON.stringify({found}));"
    )
    rc, out, err = _run_cmd([node, "-e", probe_js], timeout=8)
    found = None
    if rc == 0 and out:
        try:
            found = json.loads(out.splitlines()[-1]).get("found")
        except ValueError:
            found = None
    return {
        "available": bool(found),
        "node": node,
        "playwrightModule": found,
        "fallbackError": redact_text(err, max_len=120) if not found else None,
    }


def check_chat_target(url: str, *, timeout: float = 8.0) -> dict[str, Any]:
    """Read-only GET probe for a loopback or approved public /chat endpoint."""
    try:
        import main_chat_target_probe as probe  # type: ignore
    except Exception:
        probe = None
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "virtual-chat-env/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            body = resp.read(256 * 1024).decode("utf-8", errors="replace")
        verdict = probe.classify(status, body) if probe else {"status": status, "verdict": "MAIN_OK" if status == 200 else "UNKNOWN"}
        return {"reachable": status == 200, "url": url, **verdict}
    except urllib.error.HTTPError as exc:
        return {"reachable": False, "url": url, "status": exc.code, "verdict": "AUTH_OR_QUOTA" if exc.code in (401, 403, 429) else "HTTP_ERROR"}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"reachable": False, "url": url, "status": None, "verdict": "UNREACHABLE", "reason": type(exc).__name__}


def check_model_policy(base_url: str, *, purpose: str = "quality", catalog_file: str | None = None) -> dict[str, Any]:
    """Resolve model policy via scripts/test_model_policy.py without mutating product defaults."""
    cmd = [sys.executable, "-B", str(SCRIPTS_DIR / "test_model_policy.py"), "resolve", "--purpose", purpose]
    if catalog_file:
        cmd.extend(["--catalog", catalog_file])
    else:
        cmd.extend(["--base", base_url.rstrip("/")])
    rc, out, err = _run_cmd(cmd, timeout=12)
    try:
        payload = json.loads(out.splitlines()[-1]) if out else {}
    except ValueError:
        payload = {"verdict": "PARSE_ERROR", "raw": redact_text(out or err, max_len=160)}
    payload["exitCode"] = rc
    return payload


def check_git_and_leases() -> dict[str, Any]:
    """Read-only inspection of current HEAD, branch, and active scope leases."""
    rc_git, out_git, _ = _run_cmd([sys.executable, "-B", str(SCRIPTS_DIR / "codex_git_inspect.py"), "head-rev"], timeout=8)
    rc_lease, out_lease, _ = _run_cmd([sys.executable, "-B", str(SCRIPTS_DIR / "agent_scope_lease.py"), "who"], timeout=8)
    lease_summary: dict[str, Any] = {"exitCode": rc_lease}
    if out_lease:
        try:
            parsed = json.loads(out_lease.splitlines()[-1])
            lease_summary = {
                "counts": parsed.get("leaseCounts"),
                "claims": parsed.get("claimCounts"),
                "activeTopics": [row.get("topic") for row in (parsed.get("leases") or []) if isinstance(row, dict)],
            }
        except ValueError:
            lease_summary["raw"] = redact_text(out_lease, max_len=160)
    return {
        "gitHead": out_git.splitlines()[0].strip() if rc_git == 0 and out_git else "UNKNOWN",
        "leases": lease_summary,
    }


def run_env_check(
    *,
    base_url: str = "http://127.0.0.1:18180",
    public_url: str | None = "https://abandonwareai.kro.kr/chat",
    catalog_file: str | None = None,
    skip_network: bool = False,
) -> dict[str, Any]:
    """Run all non-destructive environment readiness checks."""
    local_chat_url = base_url.rstrip("/") + "/chat"
    codex = check_codex_cli()
    devin = check_devin_cli()
    browser = check_playwright_browser()
    git_leases = check_git_and_leases()
    local_probe = {"skipped": True} if skip_network else check_chat_target(local_chat_url)
    public_probe = {"skipped": True} if (skip_network or not public_url) else check_chat_target(public_url)
    model_policy = {"skipped": True} if (skip_network and not catalog_file) else check_model_policy(base_url, catalog_file=catalog_file)

    ok_core = bool(browser.get("available")) and (skip_network or bool(local_probe.get("reachable")))
    status = "READY" if ok_core else ("DEGRADED" if browser.get("available") else "BLOCKED_BROWSER")
    return {
        "schema": "awx.virtual-chat-env-check.v1",
        "checkedAtKst": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
        "status": status,
        "codexCli": codex,
        "devinCli": devin,
        "playwright": browser,
        "localChat": local_probe,
        "publicChat": public_probe,
        "modelPolicy": model_policy,
        "workspace": git_leases,
    }
