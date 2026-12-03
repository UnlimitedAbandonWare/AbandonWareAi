#!/usr/bin/env python3
"""devin_computer_browser_escalator.py — Devin & Codex Computer Use to Virtual Browser & Elevated Relay Escalator.

Implements a robust 3-stage escalation ladder for autonomous operations:
  Stage 1 (Virtual Computer): Attempts task execution via Codex SOL 6.2 Ultra with Computer Use.
  Stage 2 (Virtual Browser): If Computer Use fails after N attempts (UI occlusion, coordinate miss, timeout),
                            can run an explicitly selected Playwright check.
  Stage 3 (Privilege Elevation): Existing recovery for Computer Use permission errors.

Usage:
  python -B scripts/devin_computer_browser_escalator.py run --goal "Check /chat composer" --retries 0 --browser-check chat-ui --url https://abandonwareai.kro.kr/chat
  python -B scripts/devin_computer_browser_escalator.py status
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parents[1]
HANDOFF_ROOT = REPO_ROOT / "data" / "agent-handoff" / "computer-browser-escalation"
VAR_DIR = REPO_ROOT / "var" / "computer-browser-escalation"

DEFAULT_RETRIES = 2
DEFAULT_TIMEOUT_SEC = 180
CHAT_UI_CHECK = "chat-ui"
LOCAL_URL_CHECK = "local-url"
DEFAULT_CHAT_URL = "http://127.0.0.1:18180/chat"
CHAT_UI_URLS = {DEFAULT_CHAT_URL, "https://abandonwareai.kro.kr/chat"}
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

# Error patterns triggering opt-in Stage 3 (OS Administrator Elevation ONLY).
# Routine local dev port conflicts are NOT OS-admin tasks and stay unelevated.
PERMISSION_ERROR_PATTERNS = [
    r"access\s*(?:is\s*)?denied",
    r"permission\s*denied",
    r"unauthorizedaccessexception",
    r"requires\s*elevation",
    r"administrator\s*privileges",
    r"runas",
    r"0x80070005",  # E_ACCESSDENIED
    r"eacces",
]


DEFAULT_ALLOWLIST_PATH = Path.home() / ".gemini" / "antigravity" / "browserAllowlist.txt"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DESKTOP_CUA_HINTS = ("desktop", "windows", "window", "explorer", "tray", "native app", "컴퓨터", "데스크톱")


def _extract_host(url: str) -> str:
    try:
        parsed = urlsplit(url or "")
        return (parsed.hostname or "").lower()
    except Exception:
        return ""


def is_allowed_local_dev_url(url: Optional[str]) -> bool:
    if not isinstance(url, str) or not url.strip():
        return False
    if any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in url):
        return False
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme != "http" or not parsed.netloc:
        return False
    if "@" in parsed.netloc or parsed.username is not None or parsed.password is not None:
        return False
    netloc = parsed.netloc
    raw_host = netloc.split("]", 1)[0][1:] if netloc.startswith("[") else netloc.split(":", 1)[0]
    if raw_host.lower() not in LOOPBACK_HOSTS:
        return False
    return port is not None and 1 <= port <= 65535


_SECRET_RE = re.compile(
    r"(?i)((?:authorization\s*[:=]\s*)?(?:bearer|basic)\s+[^\s\"',;<>]+"
    r"|(?:[?&]|(?:\b))(?:token|password|passwd|secret|cookie|api[-_]?key|sig|signature)\s*[:=]\s*[^\s&\"',;<>]+"
    r"|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)"
)


def _redact_text(text: str, limit: int = 2000) -> str:
    cleaned = _SECRET_RE.sub("<redacted>", str(text or ""))
    return cleaned[:limit]


def _redact_url(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        host_fmt = f"[{host}]" if ":" in host else host
        port = parsed.port
        default_port = 443 if parsed.scheme == "https" else 80
        port_part = f":{port}" if port not in (None, default_port) else ""
        return f"{parsed.scheme}://{host_fmt}{port_part}{parsed.path or '/'}"
    except Exception:
        return None


def _read_allowlist_entries(allowlist_path: Optional[Path] = None) -> List[str]:
    p = allowlist_path or DEFAULT_ALLOWLIST_PATH
    if not p or not Path(p).is_file():
        return []
    out = []
    for ln in Path(p).read_text(encoding="utf-8", errors="replace").splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        out.append(s.lower())
    return out


def _host_in_allowlist(host: str, entries: List[str]) -> bool:
    if not host or not entries:
        return False
    for entry in entries:
        entry_host = _extract_host(entry) if "://" in entry else entry.split("/")[0].split(":")[0]
        if not entry_host:
            continue
        if host == entry_host or host.endswith("." + entry_host):
            return True
    return False


class ComputerBrowserEscalator:
    def __init__(self, repo_root: Optional[Path] = None, handoff_dir: Optional[Path] = None,
                 allowlist_path: Optional[Path] = None):
        self.repo_root = repo_root or REPO_ROOT
        self.handoff_dir = handoff_dir or HANDOFF_ROOT
        self.allowlist_path = allowlist_path or DEFAULT_ALLOWLIST_PATH

    def select_browser_runtime(
        self,
        target_url: Optional[str],
        goal: str = "",
        allowlist_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Select authorized runtime for target_url and return explicit eligibility/blocked_reason."""
        is_chat = target_url in CHAT_UI_URLS
        is_local_dev = is_allowed_local_dev_url(target_url)
        safe_url = _redact_url(target_url) if (is_chat or is_local_dev) else None
        host = _extract_host(target_url or "")
        entries = _read_allowlist_entries(allowlist_path or self.allowlist_path)
        agy_eligible = bool(safe_url and _host_in_allowlist(host, entries))
        agy_reason = None if agy_eligible else (
            "unapproved_target_url" if not safe_url else "origin_not_in_allowlist"
        )
        missing_host = None if (not safe_url or agy_eligible) else host

        node_exe = shutil.which("node")
        browser_agent = (self.repo_root / "scripts" / "codex_browser_agent.js").is_file()
        public_verify = (self.repo_root / "scripts" / "chat_public_browser_verify.mjs").is_file()
        pw_core = (self.repo_root / "var" / "input-verify" / "node_modules" / "playwright-core").is_dir()
        playwright_ready = bool(node_exe and (browser_agent or public_verify))
        playwright_eligible = bool(safe_url and playwright_ready)
        pw_reason = None if playwright_eligible else (
            "unapproved_target_url" if not safe_url else "playwright_runner_unavailable"
        )

        wants_native_desktop = any(k in (goal or "").lower() for k in _DESKTOP_CUA_HINTS)
        if wants_native_desktop and not safe_url:
            selected = "computer_use"
            status = "available"
            blocked_reason = None
        elif playwright_eligible:
            selected = "playwright"
            status = "available"
            blocked_reason = None
        elif agy_eligible:
            selected = "antigravity_browser"
            status = "available"
            blocked_reason = None
        else:
            selected = "not_observed"
            status = "unavailable"
            blocked_reason = agy_reason or pw_reason or "no_eligible_browser_runtime"

        fallback_order = ["playwright", "codex_chrome", "antigravity_browser_or_orchestra_handoff"]
        return {
            "target_url": safe_url,
            "target_host": host if safe_url else "",
            "selected_runtime": selected,
            "fallback_order": fallback_order,
            "status": status,
            "blocked_reason": blocked_reason,
            "antigravity_browser": {
                "eligible": agy_eligible,
                "blocked_reason": agy_reason,
                "missing_allowlist_host": missing_host,
            },
            "playwright": {
                "eligible": playwright_eligible,
                "playwright_core_present": pw_core,
                "public_verify_present": public_verify,
                "blocked_reason": pw_reason,
            },
        }

    def check_tier_status(self) -> Dict[str, Any]:
        """Inspects availability and health of Tier 1 (Computer), Tier 2 (Browser), and Tier 3 (Admin)."""
        # Tier 1: Codex SOL 6.1 & Computer Use
        codex_exe = shutil.which("codex")
        local_app_data = os.environ.get("LOCALAPPDATA")
        bundled_codex = None
        if local_app_data:
            pattern = Path(local_app_data) / "OpenAI" / "Codex" / "bin"
            if pattern.is_dir():
                found = list(pattern.glob("*/codex.exe"))
                if found:
                    bundled_codex = str(found[-1])
        tier1_ready = bool(codex_exe or bundled_codex)

        # Tier 2: Virtual Browser / Node / Chrome
        node_exe = shutil.which("node")
        browser_script = (self.repo_root / "scripts" / "codex_browser_agent.js").is_file()
        tier2_ready = bool(node_exe and browser_script)

        # Tier 3: Admin Relay
        admin_script = (self.repo_root / "scripts" / "run_admin.py").is_file()
        is_admin = False
        try:
            import ctypes
            is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin() != 0)
        except Exception:
            pass
        tier3_ready = admin_script

        return {
            "non_admin_default": True,
            "admin_elevation_policy": "opt_in_os_admin_only",
            "tier1_computer_use": {
                "available": tier1_ready,
                "codex_exe": codex_exe or bundled_codex or "NOT_FOUND",
                "default_model": "gpt-6.2-sol",
                "reasoning_effort": "ultra",
            },
            "tier2_virtual_browser": {
                "available": tier2_ready,
                "node_exe": node_exe or "NOT_FOUND",
                "browser_agent_script": str(self.repo_root / "scripts" / "codex_browser_agent.js"),
            },
            "tier3_admin_relay": {
                "available": tier3_ready,
                "current_session_is_admin": is_admin,
                "relay_script": str(self.repo_root / "scripts" / "run_admin.py"),
            },
            "target_eligibility": {
                "loopback_http": self.select_browser_runtime("http://127.0.0.1:18180/chat"),
                "public_https": self.select_browser_runtime("https://abandonwareai.kro.kr/chat"),
            },
        }

    def execute_computer_use_attempt(
        self, goal: str, attempt: int, timeout_sec: int = DEFAULT_TIMEOUT_SEC
    ) -> Tuple[bool, str, str, int]:
        """Stage 1: Attempt execution using Codex SOL 6.2 Ultra with Computer Use."""
        sol_script = self.repo_root / "scripts" / "agy_codex_sol.py"
        prompt = (
            f"[Computer Use Action (Attempt {attempt})] Goal: {goal}\n"
            "Automate Windows UI / apps if needed using @oai/sky or terminal commands. "
            "If interactive UI is occluded or requires browser DOM inspection, report failure clearly. "
            "Only after verifying the requested action, end the response with the exact line RESULT: PASS."
        )

        if not sol_script.is_file():
            # Fallback mock/simulated run if script not present
            return False, "", "agy_codex_sol.py script not found", 127

        cmd = [sys.executable, "-B", str(sol_script), "exec", prompt, "--effort", "ultra", "--model", "gpt-6.2-sol"]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(self.repo_root),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
            )
            final_line = proc.stdout.rstrip().rpartition("\n")[2].strip()
            success = proc.returncode == 0 and final_line == "RESULT: PASS"
            return success, proc.stdout, proc.stderr, 0 if success else (proc.returncode or 1)
        except subprocess.TimeoutExpired:
            return False, "", f"Computer Use execution timed out after {timeout_sec}s", 124
        except Exception as e:
            return False, "", str(e), 1

    def execute_browser_fallback(
        self, goal: str, url: Optional[str] = None, timeout_sec: int = DEFAULT_TIMEOUT_SEC,
        *, browser_check: Optional[str] = None,
    ) -> Tuple[bool, str, str, int]:
        """Run the selected browser check and verify the observed receipt."""
        if browser_check not in (CHAT_UI_CHECK, LOCAL_URL_CHECK):
            return False, "", "browser_check_required: select chat-ui or local-url", 2
        target_url = url or DEFAULT_CHAT_URL
        if browser_check == CHAT_UI_CHECK:
            if target_url not in CHAT_UI_URLS:
                return False, "", "browser_target_not_allowed", 2
            flag = "--chat-ui-smoke"
        else:
            if not is_allowed_local_dev_url(target_url):
                return False, "", "browser_target_not_allowed", 2
            flag = "--url-smoke"
        browser_script = self.repo_root / "scripts" / "codex_browser_agent.js"
        node = shutil.which("node")
        if not browser_script.is_file() or not node:
            return False, "", "browser_runner_unavailable", 1
        try:
            proc = subprocess.run(
                [node, str(browser_script), flag, target_url],
                cwd=str(self.repo_root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except subprocess.TimeoutExpired:
            return False, "", "browser_probe_timeout", 124
        except OSError:
            return False, "", "browser_runner_launch_failed", 1

        if proc.returncode != 0:
            return False, "", "browser_probe_failed", proc.returncode
        try:
            proof = json.loads(proc.stdout)
        except (TypeError, ValueError):
            return False, "", "browser_receipt_invalid", 1
        if browser_check == CHAT_UI_CHECK:
            expected = {"verdict": "PASS", "check": CHAT_UI_CHECK, "url": target_url, "httpStatus": 200}
            if (not isinstance(proof, dict) or any(proof.get(key) != value for key, value in expected.items())
                    or proof.get("composerInteraction") is not True or proof.get("sendVisible") is not True):
                return False, "", "browser_receipt_mismatch", 1
            blocked_requests = proof.get("blockedRequests")
            if type(blocked_requests) is not int or blocked_requests < 0:
                return False, "", "browser_receipt_mismatch", 1
            observed = {**expected, "composerInteraction": True, "sendVisible": True,
                        "blockedRequests": blocked_requests}
            return True, json.dumps(observed), "", 0

        target_sha = hashlib.sha256(target_url.encode("utf-8")).hexdigest()
        if (
            not isinstance(proof, dict)
            or proof.get("verdict") != "PASS"
            or proof.get("check") != LOCAL_URL_CHECK
            or proof.get("targetSha256") != target_sha
            or proof.get("httpStatus") != 200
            or proof.get("domVisible") is not True
            or proof.get("consoleErrorCount") != 0
            or proof.get("pageErrorCount") != 0
            or proof.get("generations") != 0
            or proof.get("authState") not in ("REUSE_VALID", "ANONYMOUS_LOOPBACK", "PROTO_OPEN_OBSERVE")
        ):
            return False, "", "browser_receipt_mismatch", 1
        observed = {
            "verdict": "PASS",
            "check": LOCAL_URL_CHECK,
            "targetSha256": target_sha,
            "httpStatus": 200,
            "authState": proof["authState"],
            "domVisible": True,
            "expectedTextFound": proof.get("expectedTextFound"),
            "consoleErrorCount": 0,
            "pageErrorCount": 0,
            "generations": 0,
        }
        return True, json.dumps(observed), "", 0

    def execute_admin_elevation(
        self, command: str, timeout_sec: int = 60
    ) -> Tuple[bool, str, str, int]:
        """Stage 3: Elevates privileges via GrokBotAdminRelay (scripts/run_admin.py)."""
        admin_script = self.repo_root / "scripts" / "run_admin.py"
        if not admin_script.is_file():
            return False, "", "run_admin.py not found", 127

        cmd = [sys.executable, "-B", str(admin_script), "-c", command, "--json"]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(self.repo_root),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
            )
            success = proc.returncode == 0
            return success, proc.stdout, proc.stderr, proc.returncode
        except Exception as e:
            return False, "", str(e), 1

    def run_escalation_lifecycle(
        self,
        goal: str,
        url: Optional[str] = None,
        max_computer_retries: int = DEFAULT_RETRIES,
        elevate_on_permission_error: bool = False,
        *, browser_check: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Executes the full 3-stage escalation lifecycle."""
        start_time = time.time()
        run_id = f"{dt.datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:12]}"
        history: List[Dict[str, Any]] = []

        overall_status = "RUNNING"
        final_stage = "STAGE_1_COMPUTER_USE"
        final_output = ""
        final_exit_code = 0

        # --- STAGE 1: Virtual Computer (Computer Use) ---
        computer_success = False
        for attempt in range(1, max_computer_retries + 1):
            succ, out, err, code = self.execute_computer_use_attempt(goal, attempt=attempt)
            history.append({
                "stage": "STAGE_1_COMPUTER_USE",
                "attempt": attempt,
                "success": succ,
                "exit_code": code,
                "output_preview": _redact_text(out, 200) if out else "",
                "error_preview": _redact_text(err, 200) if err else "",
                "timestamp": dt.datetime.now().isoformat(),
            })

            # Check if permission error occurred during Stage 1
            combined_text = (out + " " + err).lower()
            needs_elevation = any(re.search(pat, combined_text) for pat in PERMISSION_ERROR_PATTERNS)
            if not succ and needs_elevation and elevate_on_permission_error:
                # Immediate elevation trigger!
                final_stage = "STAGE_3_ADMIN_ELEVATION"
                elev_succ, elev_out, elev_err, elev_code = self.execute_admin_elevation(
                    "Get-Process -Name java -ErrorAction SilentlyContinue | Select-Object -First 3"
                )
                history.append({
                    "stage": "STAGE_3_ADMIN_ELEVATION",
                    "reason": "Permission error detected during Computer Use",
                    "success": elev_succ,
                    "exit_code": elev_code,
                    "output": _redact_text(elev_out, 400),
                    "timestamp": dt.datetime.now().isoformat(),
                })

            if succ:
                computer_success = True
                final_stage = "STAGE_1_COMPUTER_USE"
                final_output = _redact_text(out, 2000)
                final_exit_code = code
                overall_status = "PASS"
                break

        # --- STAGE 2: Virtual Browser Fallback ---
        if not computer_success:
            final_stage = "STAGE_2_VIRTUAL_BROWSER"
            b_succ, b_out, b_err, b_code = self.execute_browser_fallback(
                goal, url=url, browser_check=browser_check,
            )
            history.append({
                "stage": "STAGE_2_VIRTUAL_BROWSER",
                "reason": f"Computer Use failed after {max_computer_retries} attempts -> Auto-Pivot to Browser",
                "browser_check": browser_check,
                "success": b_succ,
                "exit_code": b_code,
                "output_preview": _redact_text(b_out, 300) if b_out else "",
                "error_preview": _redact_text(b_err, 300) if b_err else "",
                "timestamp": dt.datetime.now().isoformat(),
            })

            if b_succ:
                overall_status = "PASS"
                final_output = _redact_text(b_out, 2000)
                final_exit_code = b_code
            else:
                overall_status = "FAIL"
                final_output = _redact_text(b_err or b_out, 2000)
                final_exit_code = b_code

        duration = time.time() - start_time

        target_url = url or DEFAULT_CHAT_URL
        eligibility = self.select_browser_runtime(target_url, goal=goal)
        safe_url_for_receipt = (
            target_url if target_url in CHAT_UI_URLS
            else (_redact_url(target_url) if is_allowed_local_dev_url(target_url) else None)
        )
        result_payload = {
            "run_id": run_id,
            "goal": goal,
            "url": safe_url_for_receipt,
            "overall_status": overall_status,
            "final_stage": final_stage,
            "eligibility": eligibility,
            "duration_sec": round(duration, 2),
            "final_exit_code": final_exit_code,
            "history": history,
            "final_output": final_output,
        }

        # Save receipt artifact
        run_dir = self.handoff_dir / f"{run_id}-escalation"
        run_dir.mkdir(parents=True)
        (run_dir / "receipt.json").write_text(json.dumps(result_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        (run_dir / "summary.md").write_text(
            f"# Computer-Browser Escalation Receipt\n\n"
            f"- Run ID: `{run_id}`\n"
            f"- Status: **{overall_status}**\n"
            f"- Final Stage: `{final_stage}`\n"
            f"- Duration: `{round(duration, 2)}s`\n\n"
            f"## Final Output\n```\n{final_output[:2000]}\n```\n",
            encoding="utf-8",
        )

        return result_payload


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Devin & Codex Computer Use to Virtual Browser Escalator with Admin Privilege Relay",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="action", required=True)

    # status
    subparsers.add_parser("status", help="Inspect status of Computer Use, Virtual Browser, and Admin Relay tiers")

    # run
    p_run = subparsers.add_parser("run", help="Run a task through the 3-stage escalation lifecycle")
    p_run.add_argument("--goal", required=True, help="Task goal or prompt")
    p_run.add_argument("--url", default=DEFAULT_CHAT_URL, help="Target URL for Virtual Browser fallback")
    p_run.add_argument("--retries", type=int, default=DEFAULT_RETRIES, help="Max retries for Computer Use before browser fallback")
    p_run.add_argument("--browser-check", choices=[CHAT_UI_CHECK, LOCAL_URL_CHECK], help="Verify /chat composer or local dev URL without LLM generation")
    p_run.add_argument("--elevate", action="store_true", default=False, help="Opt-in OS Administrator elevation only for confirmed OS-admin errors")
    p_run.add_argument("--json", action="store_true", help="Output results as JSON")

    args = parser.parse_args(argv)
    escalator = ComputerBrowserEscalator()

    if args.action == "status":
        status_info = escalator.check_tier_status()
        print(json.dumps(status_info, ensure_ascii=False, indent=2))
        return 0

    elif args.action == "run":
        res = escalator.run_escalation_lifecycle(
            goal=args.goal,
            url=args.url,
            max_computer_retries=args.retries,
            elevate_on_permission_error=args.elevate,
            browser_check=args.browser_check,
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"\n[ESCALATOR STATUS] {res['overall_status']}")
            print(f"[FINAL STAGE] {res['final_stage']}")
            print(f"[DURATION] {res['duration_sec']}s")
            print(f"[RECEIPT] data/agent-handoff/computer-browser-escalation/{res['run_id']}-escalation/\n")
            print("--- Output ---")
            print(res["final_output"])
        return 0 if res["overall_status"] == "PASS" else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
