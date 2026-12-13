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
import stat
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit
from uuid import uuid4

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
for _p in (str(REPO_ROOT), str(SCRIPT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from scripts.owned_file_lock import OwnerLockBusy, owned_file_lock

HANDOFF_ROOT = REPO_ROOT / "data" / "agent-handoff" / "computer-browser-escalation"
VAR_DIR = REPO_ROOT / "var" / "computer-browser-escalation"
AGY_CODEX_HANDOFF_ROOT = REPO_ROOT / "data" / "agent-handoff" / "agy-codex"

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
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_SESSION_BANNER_RE = re.compile(r"Session:\s*(.+?)\s*$", re.MULTILINE)


def _is_link_or_reparse(path: Path) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return True
    return bool(stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400))


def _sanitize_id(value: Optional[str], default: Optional[str] = None) -> Optional[str]:
    raw = str(value or "").strip()
    if not raw:
        return default
    if re.match(r"(?i)^(?:sk-|gh[pousr]_|aiza|xox[baprs]-)", raw):
        return default
    return raw if _SAFE_ID_RE.fullmatch(raw) and not _SECRET_RE.search(raw) else default


def _resolve_head_sha(repo_root: Path) -> Optional[str]:
    head_file = repo_root / ".git" / "HEAD"
    try:
        if not head_file.is_file() or _is_link_or_reparse(head_file):
            return None
        raw = head_file.read_text(encoding="utf-8", errors="replace").strip()
        if raw.startswith("ref:"):
            ref_rel = raw.split(":", 1)[1].strip()
            ref_cand = repo_root / ".git" / ref_rel
            if _is_link_or_reparse(ref_cand):
                return None
            ref_path = ref_cand.resolve()
            if not ref_path.is_relative_to((repo_root / ".git").resolve()) or not ref_path.is_file():
                return None
            raw = ref_path.read_text(encoding="utf-8", errors="replace").strip()
        return raw.lower() if _HEX_SHA_RE.fullmatch(raw) else None
    except OSError:
        return None


def _normalize_hop_chain(hop_chain: Optional[Sequence[str]]) -> Tuple[List[str], bool]:
    env_raw = [p.strip() for p in os.environ.get("AWX_ESCALATOR_HOP_CHAIN", "").split(",") if p.strip()]
    arg_raw = [str(p).strip() for p in (hop_chain or ()) if str(p).strip()]
    merged_raw = env_raw + arg_raw
    cleaned: List[str] = []
    invalid = False
    for raw_hop in merged_raw:
        safe_hop = _sanitize_id(raw_hop)
        if safe_hop is None:
            invalid = True
        else:
            cleaned.append(safe_hop.lower())
    seen = set()
    for node in cleaned:
        if node in seen:
            return cleaned, True
        seen.add(node)
    return cleaned, invalid


def _inspect_cli_gui_receipt(stdout_text: str, allowed_sessions_root: Path) -> bool:
    """Verify whether a CLI SOL session recorded an actual completed Computer-Use MCP tool call."""
    match = _SESSION_BANNER_RE.search(str(stdout_text or ""))
    if not match or not allowed_sessions_root.exists() or _is_link_or_reparse(allowed_sessions_root):
        return False
    try:
        raw_session_str = match.group(1).strip()
        cand_dir = Path(raw_session_str)
        if ".." in cand_dir.parts:
            return False
        if not cand_dir.is_Absolute() if hasattr(cand_dir, "is_Absolute") else not cand_dir.is_absolute():
            cand_dir = allowed_sessions_root.parent.parent.parent / cand_dir
        abs_root = Path(os.path.abspath(str(allowed_sessions_root)))
        abs_cand = Path(os.path.abspath(str(cand_dir)))
        abs_events = abs_cand / "events.jsonl"
        rel_parts = abs_events.relative_to(abs_root).parts
        cur_unresolved = abs_root
        if _is_link_or_reparse(cur_unresolved):
            return False
        for part in rel_parts:
            cur_unresolved = cur_unresolved / part
            if not cur_unresolved.exists() or _is_link_or_reparse(cur_unresolved):
                return False
        if not abs_cand.is_dir() or not abs_events.is_file():
            return False
        root_resolved = allowed_sessions_root.resolve()
        events_resolved = abs_events.resolve()
        if not events_resolved.is_relative_to(root_resolved):
            return False
        if (root_resolved / Path(*rel_parts)) != events_resolved or cand_dir.resolve() != events_resolved.parent:
            return False
        for line in events_resolved.read_text(encoding="utf-8", errors="replace").splitlines()[:400]:
            if not line.strip().startswith("{"):
                continue
            ev = json.loads(line)
            if not isinstance(ev, dict) or ev.get("type") != "item.completed":
                continue
            item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
            if str(item.get("type") or "") != "mcp_tool_call":
                continue
            if str(item.get("status") or "").strip().lower() != "completed":
                continue
            server_id = str(item.get("server") or "").strip().lower()
            if server_id in {"node_repl", "computer-use", "computer_use"}:
                return True
    except (OSError, ValueError):
        return False
    return False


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
                 allowlist_path: Optional[Path] = None, lock_dir: Optional[Path] = None):
        self.repo_root = repo_root or REPO_ROOT
        self.handoff_dir = handoff_dir or HANDOFF_ROOT
        self.allowlist_path = allowlist_path or DEFAULT_ALLOWLIST_PATH
        self.lock_dir = lock_dir or (
            (VAR_DIR / "locks") if handoff_dir is None else (self.handoff_dir / ".locks")
        )
        self.sol_sessions_root = self.repo_root / "data" / "agent-handoff" / "agy-codex"

    def _browser_check_flag(self, browser_check: Optional[str], target_url: str) -> Optional[str]:
        if browser_check == CHAT_UI_CHECK and target_url in CHAT_UI_URLS:
            return "--chat-ui-smoke"
        if browser_check == LOCAL_URL_CHECK and is_allowed_local_dev_url(target_url):
            return "--url-smoke"
        return None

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
                "cli_binary_present": tier1_ready,
                "execution_surface": "codex_cli_exec",
                "desktop_computer_use_verified": False,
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
        child_env = {**os.environ, "AWX_ESCALATOR_ACTIVE": "1"}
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
                env=child_env,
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
        flag = self._browser_check_flag(browser_check, target_url)
        if flag is None:
            return False, "", "browser_target_not_allowed", 2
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

    def _write_receipt_artifacts(self, run_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        run_dir = self.handoff_dir / f"{run_id}-escalation"
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "receipt.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        (run_dir / "summary.md").write_text(
            f"# Computer-Browser Escalation Receipt\n\n"
            f"- Run ID: `{run_id}`\n"
            f"- Status: **{payload['overall_status']}**\n"
            f"- Final Stage: `{payload['final_stage']}`\n"
            f"- Desktop GUI Verified: `{payload['desktop_computer_use_verified']}`\n"
            f"- Proof Kind: `{payload['computer_use_proof_kind']}`\n"
            f"- Duration: `{payload['duration_sec']}s`\n\n"
            f"## Final Output\n```\n{str(payload.get('final_output') or '')[:2000]}\n```\n",
            encoding="utf-8",
        )
        return payload

    def _run_stage1_with_lock(
        self, goal: str, effective_retries: int, elevate_on_permission_error: bool,
        require_gui_proof: bool, history: List[Dict[str, Any]],
    ) -> Tuple[bool, str, str, int, bool, Optional[str]]:
        if effective_retries <= 0:
            return False, "STAGE_1_COMPUTER_USE", "", 0, False, None
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        fg_lock = self.lock_dir / "computer-use-foreground.lock"
        try:
            with owned_file_lock(fg_lock, timeout=0):
                for attempt in range(1, effective_retries + 1):
                    succ, out, err, code = self.execute_computer_use_attempt(goal, attempt=attempt)
                    gui_verified = bool(succ and _inspect_cli_gui_receipt(out, self.sol_sessions_root))
                    proof_kind = ("desktop_gui_receipt_verified" if gui_verified else "cli_unverified_claim") if succ else None
                    accepted = bool(succ and (gui_verified or not require_gui_proof))
                    rej_note = "gui_proof_missing_on_cli_pass" if (succ and not accepted) else ""
                    history.append({
                        "stage": "STAGE_1_COMPUTER_USE",
                        "attempt": attempt,
                        "execution_surface": "codex_cli_exec",
                        "desktop_computer_use_verified": gui_verified,
                        "computer_use_proof_kind": proof_kind,
                        "success": accepted,
                        "exit_code": code if accepted else (code or 3),
                        "output_preview": _redact_text(out, 200) if out else "",
                        "error_preview": _redact_text(rej_note or err, 200) if (rej_note or err) else "",
                        "timestamp": dt.datetime.now().isoformat(),
                    })
                    combined_text = ((out or "") + " " + (err or "")).lower()
                    needs_elevation = any(re.search(pat, combined_text) for pat in PERMISSION_ERROR_PATTERNS)
                    if not succ and needs_elevation and elevate_on_permission_error:
                        elev_succ, elev_out, _, elev_code = self.execute_admin_elevation(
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
                    if accepted:
                        return True, "STAGE_1_COMPUTER_USE", _redact_text(out, 2000), 0, gui_verified, proof_kind
        except OwnerLockBusy:
            history.append({
                "stage": "STAGE_1_COMPUTER_USE",
                "attempt": 1,
                "execution_surface": "codex_cli_exec",
                "desktop_computer_use_verified": False,
                "computer_use_proof_kind": None,
                "success": False,
                "exit_code": 75,
                "output_preview": "",
                "error_preview": "computer_use_session_busy",
                "timestamp": dt.datetime.now().isoformat(),
            })
            return False, "STAGE_1_COMPUTER_USE", "computer_use_session_busy", 75, False, None
        return False, "STAGE_1_COMPUTER_USE", "", 1, False, None

    def run_escalation_lifecycle(
        self,
        goal: str,
        url: Optional[str] = None,
        max_computer_retries: int = DEFAULT_RETRIES,
        elevate_on_permission_error: bool = False,
        *,
        browser_check: Optional[str] = None,
        browser_first: bool = False,
        require_gui_proof: bool = False,
        task_id: Optional[str] = None,
        owner: Optional[str] = None,
        commit_sha: Optional[str] = None,
        hop_chain: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Executes the guarded 3-stage escalation lifecycle."""
        start_time = time.time()
        run_id = f"{dt.datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:12]}"
        history: List[Dict[str, Any]] = []
        target_url = url or DEFAULT_CHAT_URL
        eligibility = self.select_browser_runtime(target_url, goal=goal)
        safe_url_for_receipt = (
            target_url if target_url in CHAT_UI_URLS
            else (_redact_url(target_url) if is_allowed_local_dev_url(target_url) else None)
        )
        clean_task_id = _sanitize_id(task_id)
        clean_owner = _sanitize_id(owner, default="agy")
        resolved_sha = (
            commit_sha.lower() if (isinstance(commit_sha, str) and _HEX_SHA_RE.fullmatch(commit_sha.strip()))
            else _resolve_head_sha(self.repo_root)
        )
        norm_hops, hop_cycle = _normalize_hop_chain(hop_chain)
        reentrant_active = os.environ.get("AWX_ESCALATOR_ACTIVE") == "1"

        def _build_payload(status: str, stage: str, code: int, out_txt: str,
                           gui_ok: bool = False, proof_kind: Optional[str] = None,
                           blocked_reason: Optional[str] = None) -> Dict[str, Any]:
            actual_receipt = self.handoff_dir / f"{run_id}-escalation" / "receipt.json"
            try:
                rel_receipt = actual_receipt.resolve().relative_to(self.repo_root.resolve()).as_posix()
            except (OSError, ValueError):
                rel_receipt = f"<external-handoff-dir>/{run_id}-escalation/receipt.json"
            return self._write_receipt_artifacts(run_id, {
                "run_id": run_id,
                "goal": goal,
                "url": safe_url_for_receipt,
                "overall_status": status,
                "final_stage": stage,
                "blocked_reason": blocked_reason,
                "desktop_computer_use_verified": gui_ok,
                "computer_use_proof_kind": proof_kind,
                "continuity": {
                    "task_id": clean_task_id,
                    "owner": clean_owner,
                    "commit_sha": resolved_sha,
                    "state": status,
                    "hop_chain": norm_hops,
                    "receipt_path": rel_receipt,
                },
                "eligibility": eligibility,
                "duration_sec": round(time.time() - start_time, 2),
                "final_exit_code": code,
                "history": history,
                "final_output": out_txt,
            })

        if hop_cycle or reentrant_active:
            return _build_payload("FAIL", "BLOCKED_GUARD", 2, "circular_delegation_blocked",
                                  blocked_reason="circular_delegation_blocked")

        from contextlib import nullcontext
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        task_lock_ctx = (
            owned_file_lock(
                self.lock_dir / f"task-{hashlib.sha256(clean_task_id.encode('utf-8')).hexdigest()[:16]}.lock",
                timeout=0,
            )
            if clean_task_id else nullcontext()
        )
        try:
            with task_lock_ctx:
                browser_ready = bool(
                    browser_first
                    and not require_gui_proof
                    and self._browser_check_flag(browser_check, target_url) is not None
                    and shutil.which("node")
                    and (self.repo_root / "scripts" / "codex_browser_agent.js").is_file()
                )
                effective_retries = 0 if browser_ready else max(0, int(max_computer_retries))
                c_ok, c_stage, c_out, c_code, gui_ok, proof_kind = self._run_stage1_with_lock(
                    goal, effective_retries, elevate_on_permission_error, require_gui_proof, history,
                )
                if c_ok:
                    return _build_payload("PASS", c_stage, c_code, c_out, gui_ok=gui_ok, proof_kind=proof_kind)
                if c_code == 75 and c_out == "computer_use_session_busy":
                    return _build_payload("FAIL", "BLOCKED_GUARD", 75, "computer_use_session_busy",
                                          blocked_reason="computer_use_session_busy")
                if require_gui_proof:
                    fail_msg = c_out or "desktop_gui_receipt_unverified"
                    return _build_payload("FAIL", "STAGE_1_COMPUTER_USE", c_code or 3, fail_msg,
                                          blocked_reason="desktop_gui_receipt_unverified")

                stage2_reason = (
                    "Browser-first fast path selected for eligible browser_check"
                    if browser_ready
                    else f"Computer Use failed after {effective_retries} attempts -> Auto-Pivot to Browser"
                )
                b_succ, b_out, b_err, b_code = self.execute_browser_fallback(
                    goal, url=url, browser_check=browser_check,
                )
                history.append({
                    "stage": "STAGE_2_VIRTUAL_BROWSER",
                    "reason": stage2_reason,
                    "browser_check": browser_check,
                    "success": b_succ,
                    "exit_code": b_code,
                    "output_preview": _redact_text(b_out, 300) if b_out else "",
                    "error_preview": _redact_text(b_err, 300) if b_err else "",
                    "timestamp": dt.datetime.now().isoformat(),
                })
                if b_succ:
                    return _build_payload("PASS", "STAGE_2_VIRTUAL_BROWSER", b_code,
                                          _redact_text(b_out, 2000), proof_kind="playwright_dom_receipt")
                return _build_payload("FAIL", "STAGE_2_VIRTUAL_BROWSER", b_code,
                                      _redact_text(b_err or b_out, 2000))
        except OwnerLockBusy:
            return _build_payload("FAIL", "BLOCKED_GUARD", 75, "duplicate_task_in_flight",
                                  blocked_reason="duplicate_task_in_flight")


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
    p_run.add_argument("--browser-first", action="store_true", default=False, help="Skip CLI Computer-Use retries when an approved Playwright browser check is eligible")
    p_run.add_argument("--require-gui-proof", action="store_true", default=False, help="Reject CLI text-only PASS claims without a verified Computer-Use MCP tool receipt")
    p_run.add_argument("--task-id", default=None, help="Canonical task ID for continuity and duplicate-run fencing")
    p_run.add_argument("--owner", default=None, help="Owning agent/session identifier")
    p_run.add_argument("--commit-sha", default=None, help="Source commit SHA anchor")
    p_run.add_argument("--hop-chain", default="", help="Comma-separated delegation hop chain for cycle prevention")
    p_run.add_argument("--elevate", action="store_true", default=False, help="Opt-in OS Administrator elevation only for confirmed OS-admin errors")
    p_run.add_argument("--json", action="store_true", help="Output results as JSON")

    args = parser.parse_args(argv)
    escalator = ComputerBrowserEscalator()

    if args.action == "status":
        status_info = escalator.check_tier_status()
        print(json.dumps(status_info, ensure_ascii=False, indent=2))
        return 0

    elif args.action == "run":
        hops = [h.strip() for h in str(args.hop_chain or "").split(",") if h.strip()]
        res = escalator.run_escalation_lifecycle(
            goal=args.goal,
            url=args.url,
            max_computer_retries=args.retries,
            elevate_on_permission_error=args.elevate,
            browser_check=args.browser_check,
            browser_first=args.browser_first,
            require_gui_proof=args.require_gui_proof,
            task_id=args.task_id,
            owner=args.owner,
            commit_sha=args.commit_sha,
            hop_chain=hops or None,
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
