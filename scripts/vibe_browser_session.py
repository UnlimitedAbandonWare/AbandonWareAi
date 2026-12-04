#!/usr/bin/env python3
"""Persistent browser profile, lock, URL policy, and auth-state reuse manager.

Zero plaintext credentials, tokens, or cookie values are stored or printed.
Reads ~/.gemini/antigravity/browserAllowlist.txt strictly read-only and never
modifies ~/.gemini or ~/.codex state.
"""
from __future__ import annotations

import argparse
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
PROFILE_ROOT = REPO_ROOT / "var" / "vibe-browser-profiles"
ALLOWLIST_PATH = Path.home() / ".gemini" / "antigravity" / "browserAllowlist.txt"
LOCK_NAME = ".vibe-profile.lock.json"
SCHEMA = "awx.vibe-browser-session.v1"
SURFACE_CONFIG_PATH = REPO_ROOT / "configs" / "browser-developer-surfaces.json"
SURFACE_CONTRACT_SCHEMA = "awx.browser-developer-surfaces.v1"
EXPLICIT_SESSION_MODES = {"persistent-profile", "storage-state", "cdp"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}

SURFACE_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,48}$")
DEVICE_NAME_RE = re.compile(r"^(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\.|$)", re.I)
FORBIDDEN_NAMES = {".env", ".secrets", "auth.json", "credentials.json", "secrets.json"}
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
APPROVED_PUBLIC_HOST = "abandonwareai.kro.kr"
LOGIN_PATH_RE = re.compile(r"^/(?:login|signin|sign-in|auth/login)(?:/|$)", re.I)
CONFIRM_ACTIONS = {
    "payment",
    "password-change",
    "password_change",
    "captcha",
    "delete",
    "external-sensitive-transfer",
    "external_sensitive_transfer",
}
SECRET_TEXT_RE = re.compile(
    r"(?i)((?:authorization\s*:\s*)?(?:bearer|basic)\s+[^\s\"',;<>]+|"
    r"(?:token|password|passwd|secret|cookie|api[-_]?key|sig|signature)\s*[:=]\s*[^\s&\"',;<>]+|"
    r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)"
)


class SessionError(ValueError):
    def __init__(self, status: str, reason: str = "") -> None:
        super().__init__(reason or status)
        self.status = status
        self.reason = reason or status.lower()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def redact_text(text: str, limit: int = 160) -> str:
    cleaned = SECRET_TEXT_RE.sub("<redacted>", str(text or ""))
    return cleaned[:limit]


def _is_reparse_or_link(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & 0x0400)  # FILE_ATTRIBUTE_REPARSE_POINT


def _assert_no_reparse_chain(base: Path, target: Path) -> None:
    base_abs = Path(os.path.abspath(base))
    target_abs = Path(os.path.abspath(target))
    try:
        rel = target_abs.relative_to(base_abs)
    except ValueError as exc:
        raise SessionError("UNSAFE_PATH", "path-outside-profile-root") from exc
    if _is_reparse_or_link(base_abs):
        raise SessionError("UNSAFE_PATH", "reparse-profile-root")
    current = base_abs
    for part in rel.parts:
        current = current / part
        if _is_reparse_or_link(current):
            raise SessionError("UNSAFE_PATH", "reparse-segment")


def validate_surface(name: str) -> str:
    if not isinstance(name, str):
        raise SessionError("INVALID_PROFILE", "surface-not-string")
    if (
        not SURFACE_RE.fullmatch(name)
        or name.endswith(".")
        or ".." in name
        or name.lower() in FORBIDDEN_NAMES
        or DEVICE_NAME_RE.match(name)
    ):
        raise SessionError("INVALID_PROFILE", "invalid-profile-name")
    return name


def profile_path(surface: str, *, create: bool = False) -> Path:
    clean = validate_surface(surface)
    base = Path(os.path.abspath(PROFILE_ROOT))
    target = base / clean
    _assert_no_reparse_chain(base, target)
    if create:
        base.mkdir(parents=True, exist_ok=True)
        _assert_no_reparse_chain(base, target)
        target.mkdir(parents=False, exist_ok=True)
        _assert_no_reparse_chain(base, target)
    return target


def _pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) == 0:
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def is_admin() -> bool:
    if os.name == "nt":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin() != 0)
        except Exception:
            return False
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _read_allowlist_hosts(path: Path | None = None) -> list[str]:
    p = path if path is not None else ALLOWLIST_PATH
    try:
        if not p.is_file():
            return []
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    hosts: list[str] = []
    for raw in text.splitlines():
        line = raw.strip().lower()
        if not line or line.startswith("#"):
            continue
        if "://" in line:
            parsed = urlsplit(line)
            h = (parsed.hostname or "").lower()
        else:
            h = line.split("/", 1)[0].split(":", 1)[0].strip("[]")
        if h:
            hosts.append(h)
    return hosts


def _host_in_allowlist(host: str, entries: list[str]) -> bool:
    h = (host or "").lower().strip("[]")
    if not h or not entries:
        return False
    for entry in entries:
        if h == entry or h.endswith("." + entry):
            return True
    return False


def _parse_and_validate_url(raw: str) -> tuple[str, str, int | None, str]:
    if not isinstance(raw, str) or not raw.strip():
        raise SessionError("URL_REJECTED", "empty-url")
    if any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in raw):
        raise SessionError("URL_REJECTED", "invalid-url-chars")
    try:
        parsed = urlsplit(raw)
    except ValueError as exc:
        raise SessionError("URL_REJECTED", "malformed-url") from exc
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise SessionError("URL_REJECTED", "unsupported-scheme")
    if "@" in parsed.netloc or parsed.username is not None or parsed.password is not None:
        raise SessionError("URL_REJECTED", "credential-bearing-url")
    try:
        port = parsed.port
    except ValueError as exc:
        raise SessionError("URL_REJECTED", "invalid-port") from exc
    host = (parsed.hostname or "").lower()
    if not host:
        raise SessionError("URL_REJECTED", "missing-host")
    path = parsed.path or "/"
    return parsed.scheme, host, port, path


def classify_url(url: str, *, allowlist_path: Path | None = None) -> dict[str, Any]:
    scheme, host, port, path = _parse_and_validate_url(url)
    # Reject malformed/trailing-dot hostnames (e.g., localhost.) as external.
    allowlist_hosts = _read_allowlist_hosts(allowlist_path)
    eligible = _host_in_allowlist(host, allowlist_hosts)
    missing = [] if eligible else [host]

    # Check raw netloc for explicit host:port & reject IPv4 shorthand or trailing dot.
    netloc = urlsplit(url).netloc
    raw_host = netloc.split("]", 1)[0][1:] if netloc.startswith("[") else netloc.split(":", 1)[0]
    raw_host_lower = raw_host.lower()

    if (
        scheme == "http"
        and raw_host_lower in LOOPBACK_HOSTS
        and port is not None
        and 1 <= port <= 65535
    ):
        classification = "LOOPBACK_DEV_AUTO"
    elif (
        scheme == "https"
        and raw_host_lower == APPROVED_PUBLIC_HOST
        and port in (None, 443)
    ):
        classification = "APPROVED_PUBLIC_SURFACE"
    else:
        classification = "EXTERNAL_APPROVAL_REQUIRED"

    host_fmt = f"[{host}]" if ":" in host else host
    default_port = 443 if scheme == "https" else 80
    origin = f"{scheme}://{host_fmt}" + (f":{port}" if port not in (None, default_port) else "")
    return {
        "status": "OK",
        "classification": classification,
        "origin": origin,
        "path": path,
        "host": host,
        "port": port,
        "antigravity_eligible": eligible,
        "missing_allowlist_hosts": missing,
    }


def load_surface_contract(config_path: Path | None = None) -> dict[str, Any]:
    path = config_path or SURFACE_CONFIG_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SessionError("INVALID_SURFACE_CONTRACT", "surface-contract-unreadable") from exc
    if not isinstance(data, dict) or data.get("schema") != SURFACE_CONTRACT_SCHEMA:
        raise SessionError("INVALID_SURFACE_CONTRACT", "surface-contract-schema")
    rows = data.get("surfaces")
    if not isinstance(rows, dict) or not rows:
        raise SessionError("INVALID_SURFACE_CONTRACT", "surface-contract-empty")
    validated: dict[str, Any] = {}
    for surface_id, row in rows.items():
        validate_surface(surface_id)
        if not isinstance(row, dict) or not isinstance(row.get("paths"), list) or not row["paths"]:
            raise SessionError("INVALID_SURFACE_CONTRACT", "surface-paths-missing")
        paths = []
        for item in row["paths"]:
            if not isinstance(item, str) or not item.startswith("/") or any(ch.isspace() for ch in item):
                raise SessionError("INVALID_SURFACE_CONTRACT", "surface-path-invalid")
            paths.append(item)
        selectors = row.get("requiredSelectors")
        if not isinstance(selectors, list) or not all(isinstance(sel, str) and sel.startswith("#") for sel in selectors):
            raise SessionError("INVALID_SURFACE_CONTRACT", "surface-selectors-invalid")
        copied = dict(row)
        copied["paths"] = paths
        copied["requiredSelectors"] = list(selectors)
        copied["id"] = surface_id
        validated[surface_id] = copied
    return {
        "schema": data["schema"],
        "contractVersion": data.get("contractVersion") if type(data.get("contractVersion")) is int else 1,
        "surfaces": validated,
        "path": path,
    }


def get_surface_contract(surface_id: str, *, config_path: Path | None = None) -> dict[str, Any]:
    validate_surface(surface_id)
    contract = load_surface_contract(config_path)
    row = contract["surfaces"].get(surface_id)
    if row is None:
        raise SessionError("UNKNOWN_SURFACE", "surface-not-in-contract")
    result = dict(row)
    result["contractVersion"] = contract["contractVersion"]
    return result


def infer_surface_for_path(path: str, *, config_path: Path | None = None) -> str | None:
    matches = []
    for surface_id, row in load_surface_contract(config_path)["surfaces"].items():
        if path in row["paths"]:
            matches.append(surface_id)
    return matches[0] if len(matches) == 1 else None


def resolve_surface_for_url(
    url_info: dict[str, Any],
    surface_id: str | None,
    *,
    config_path: Path | None = None,
) -> dict[str, Any] | None:
    if surface_id is None:
        return None
    row = get_surface_contract(surface_id, config_path=config_path)
    if url_info["path"] not in row["paths"]:
        raise SessionError("SURFACE_URL_MISMATCH", "surface-path-mismatch")
    scope = row.get("scope")
    classification = url_info["classification"]
    if scope in ("loopback", "loopback-only") and classification != "LOOPBACK_DEV_AUTO":
        raise SessionError("SURFACE_SCOPE_MISMATCH", "surface-requires-loopback")
    if scope == "loopback-or-approved-public" and classification not in ("LOOPBACK_DEV_AUTO", "APPROVED_PUBLIC_SURFACE"):
        raise SessionError("SURFACE_SCOPE_MISMATCH", "surface-scope-not-approved")
    return row


def validate_var_output_path(raw: str, *, suffixes: set[str], label: str) -> Path:
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        raise SessionError("UNSAFE_PATH", "invalid-" + label)
    parts = raw.replace("\\", "/").split("/")
    if parts[0] != "var" or len(parts) < 2 or ".." in parts or any(not part for part in parts):
        raise SessionError("UNSAFE_PATH", label + "-must-stay-under-var")
    target = (REPO_ROOT / raw).resolve()
    var_root = (REPO_ROOT / "var").resolve()
    try:
        target.relative_to(var_root)
    except ValueError as exc:
        raise SessionError("UNSAFE_PATH", label + "-must-stay-under-var") from exc
    if target.suffix.lower() not in suffixes:
        raise SessionError("UNSAFE_PATH", "invalid-" + label + "-suffix")
    _assert_no_reparse_chain(var_root, target)
    return target


def validate_cdp_loopback_url(cdp_url: str | None) -> str | None:
    if not cdp_url:
        return None
    try:
        scheme, host, port, path = _parse_and_validate_url(cdp_url)
    except SessionError as exc:
        raise SessionError("CDP_REJECTED", "cdp-url-invalid") from exc
    netloc = urlsplit(cdp_url).netloc
    raw_host = netloc.split("]", 1)[0][1:] if netloc.startswith("[") else netloc.split(":", 1)[0]
    if scheme != "http" or raw_host.lower() not in LOOPBACK_HOSTS or port is None or not (1 <= port <= 65535) or path not in ("", "/"):
        raise SessionError("CDP_REJECTED", "cdp-url-not-loopback-root")
    return "http://" + raw_host.lower() + ":" + str(port)


def surface_public_contract(surface: dict[str, Any] | None) -> dict[str, Any] | None:
    if surface is None:
        return None
    return {
        "id": surface["id"],
        "contractVersion": surface.get("contractVersion", 1),
        "paths": list(surface.get("paths") or []),
        "requiredSelectors": list(surface.get("requiredSelectors") or []),
        "ready": dict(surface.get("ready") or {}),
        "forbiddenFinalPath": surface.get("forbiddenFinalPath"),
        "receiptCheck": surface.get("receiptCheck"),
        "auth": dict(surface.get("auth") or {}),
    }


def storage_state_metadata(profile_dir: Path) -> dict[str, Any]:
    state_file = profile_dir / "storageState.json"
    try:
        if not state_file.is_file() or _is_reparse_or_link(state_file):
            return {"exists": False, "mtime_ns": None, "sha256": None}
        st = state_file.stat()
        digest = hashlib.sha256(state_file.read_bytes()).hexdigest()
        return {"exists": True, "mtime_ns": st.st_mtime_ns, "sha256": digest}
    except OSError:
        return {"exists": False, "mtime_ns": None, "sha256": None}


def _read_lock(lock_file: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(lock_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    required = {"pid", "host", "owner", "purpose", "acquiredUtc"}
    if not required.issubset(data):
        return None
    if type(data["pid"]) is not int or data["pid"] <= 0 or not isinstance(data["host"], str) or not data["host"]:
        return None
    return data


def _write_exclusive_lock(lock_file: Path, payload: dict[str, Any]) -> bool:
    raw = (json.dumps(payload, ensure_ascii=True, indent=2) + "\n").encode("utf-8")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    try:
        fd = os.open(str(lock_file), flags, 0o600)
    except FileExistsError:
        return False
    try:
        os.write(fd, raw)
        os.fsync(fd)
    finally:
        os.close(fd)
    return True


def acquire_profile(
    surface: str,
    *,
    owner: str = "vibe-session",
    purpose: str = "browser-session",
    pid: int | None = None,
) -> dict[str, Any]:
    pdir = profile_path(surface, create=True)
    lock_file = pdir / LOCK_NAME
    my_pid = os.getpid() if pid is None else int(pid)
    my_host = socket.gethostname()
    payload = {
        "pid": my_pid,
        "host": my_host,
        "owner": redact_text(owner, 64),
        "purpose": redact_text(purpose, 96),
        "acquiredUtc": _utc_now(),
    }
    if _write_exclusive_lock(lock_file, payload):
        return {"status": "ACQUIRED"}

    existing = _read_lock(lock_file)
    if existing is None:
        return {"status": "PROFILE_LOCKED"}
    if existing["host"] != my_host:
        return {"status": "PROFILE_LOCKED"}
    if _pid_alive(existing["pid"]):
        return {"status": "PROFILE_LOCKED"}

    # Same-host confirmed dead PID: atomically claim stale lock via rename so
    # two concurrent recoverers can never unlink a winner's newly created lock.
    stale_claim = lock_file.with_name(f"{LOCK_NAME}.stale.{my_pid}.{os.urandom(4).hex()}")
    try:
        os.rename(str(lock_file), str(stale_claim))
    except OSError:
        return {"status": "PROFILE_LOCKED"}
    try:
        stale_claim.unlink(missing_ok=True)
    except OSError:
        pass
    if _write_exclusive_lock(lock_file, payload):
        return {"status": "ACQUIRED", "recovered_stale": True}
    return {"status": "PROFILE_LOCKED"}


def release_profile(
    surface: str,
    *,
    owner: str | None = None,
    pid: int | None = None,
) -> dict[str, Any]:
    pdir = profile_path(surface, create=False)
    lock_file = pdir / LOCK_NAME
    if not lock_file.exists():
        return {"status": "RELEASED"}
    existing = _read_lock(lock_file)
    my_pid = os.getpid() if pid is None else int(pid)
    my_host = socket.gethostname()
    if existing is None or existing["host"] != my_host:
        return {"status": "PROFILE_LOCKED"}
    if existing["pid"] != my_pid and _pid_alive(existing["pid"]):
        return {"status": "PROFILE_LOCKED"}
    if owner is not None and existing.get("owner") != redact_text(owner, 64) and existing["pid"] != my_pid:
        return {"status": "PROFILE_LOCKED"}
    try:
        lock_file.unlink()
    except OSError:
        return {"status": "PROFILE_LOCKED"}
    return {"status": "RELEASED"}


def evaluate_auth_state(
    *,
    status_code: int | None = None,
    final_url: str = "",
    permission_required: bool = False,
    action: str = "",
    profile_locked: bool = False,
    session_mode: str = "anonymous",
    loopback: bool = False,
    auth_required: bool = False,
    session_evidence_present: bool = False,
) -> str:
    if profile_locked:
        return "PROFILE_LOCKED"
    if action and action.strip().lower() in CONFIRM_ACTIONS:
        return "USER_CONFIRM_REQUIRED"
    if permission_required:
        return "PERMISSION_REQUIRED"
    if status_code in (401, 403):
        return "REAUTH_REQUIRED"
    if status_code == 429:
        return "AUTH_HOLD"
    if final_url:
        path = urlsplit(final_url).path if "://" in final_url or final_url.startswith("/") else "/" + final_url
        if LOGIN_PATH_RE.match(path or "/"):
            return "REAUTH_REQUIRED"
    if status_code == 200:
        if session_mode in EXPLICIT_SESSION_MODES and session_evidence_present:
            return "REUSE_VALID"
        if loopback and not auth_required:
            return "ANONYMOUS_LOOPBACK"
    return "SESSION_UNVERIFIED"


def playwright_core() -> Path | None:
    cand = REPO_ROOT / "var" / "input-verify" / "node_modules" / "playwright-core"
    if cand.is_dir():
        return cand
    node_mod = REPO_ROOT / "node_modules" / "playwright"
    if node_mod.is_dir():
        return node_mod
    return None


def installed_browsers() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    candidates = {
        "chrome": [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            str(Path.home() / "AppData/Local/Google/Chrome/Application/chrome.exe"),
        ],
        "msedge": [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ],
    }
    for name, paths in candidates.items():
        present = [p for p in paths if Path(p).is_file()]
        if present:
            found[name] = present
    return found


def _check_cdp_loopback(cdp_url: str | None) -> str:
    if not cdp_url:
        return "NOT_CONFIGURED"
    try:
        scheme, host, port, path = _parse_and_validate_url(cdp_url)
    except SessionError:
        return "REJECTED"
    netloc = urlsplit(cdp_url).netloc
    raw_host = netloc.split("]", 1)[0][1:] if netloc.startswith("[") else netloc.split(":", 1)[0]
    if scheme != "http" or raw_host.lower() not in LOOPBACK_HOSTS or port is None or not (1 <= port <= 65535) or path not in ("", "/"):
        return "REJECTED"
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return "PORT_OPEN"
    except OSError:
        return "PORT_CLOSED"


def select_runtime(
    url: str | None = None,
    *,
    client: str = "auto",
    profile: str = "default",
    cdp_url: str | None = None,
) -> dict[str, Any]:
    url_info = classify_url(url) if url else None
    pdir = profile_path(profile, create=False)
    browsers = installed_browsers()
    pw = playwright_core()
    persistent_runtime = (
        "PLAYWRIGHT_CHROME" if (pw and "chrome" in browsers)
        else "PLAYWRIGHT_MSEDGE" if (pw and "msedge" in browsers)
        else "PLAYWRIGHT_UNAVAILABLE"
    )
    cdp_state = _check_cdp_loopback(cdp_url)
    c_norm = (client or "auto").strip().lower()
    if c_norm in ("antigravity", "antigravity-desktop", "agy"):
        runtime = "ANTIGRAVITY_MANUAL"
        fallback = [persistent_runtime, "CODEX_MANUAL_CONTINUATION"]
    elif cdp_state == "PORT_OPEN":
        runtime = "CDP_LOOPBACK"
        fallback = [persistent_runtime, "ANTIGRAVITY_MANUAL"]
    elif persistent_runtime != "PLAYWRIGHT_UNAVAILABLE":
        runtime = persistent_runtime
        fallback = ["CODEX_CHROME_EXTENSION", "ANTIGRAVITY_MANUAL"]
    else:
        runtime = "UNAVAILABLE"
        fallback = ["ANTIGRAVITY_MANUAL"]
    return {
        "schema": SCHEMA,
        "status": "OK",
        "runtime": runtime,
        "persistent_runtime": persistent_runtime,
        "fallback_order": fallback,
        "cdp": cdp_state,
        "non_admin": not is_admin(),
        "profile": profile,
        "storageState": storage_state_metadata(pdir),
        "urlPolicy": url_info,
        "antigravity_manual_only": True,
    }


_NODE_VERIFY_SCRIPT = r"""
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { createRequire } = require('node:module');

async function main() {
  const cfg = JSON.parse(process.argv[1]);
  let chromium;
  const req = createRequire(cfg.repoRoot + path.sep + 'package.json');
  for (const mod of ['playwright', 'playwright-core', path.join(cfg.repoRoot, 'var', 'input-verify', 'node_modules', 'playwright-core')]) {
    try { ({ chromium } = req(mod)); break; } catch {}
  }
  if (!chromium) {
    console.log(JSON.stringify({ status: 'PLAYWRIGHT_UNAVAILABLE' }));
    process.exit(2);
  }
  let ctx = null;
  let browser = null;
  let usedChannel = null;
  let lastErr = null;
  const headless = cfg.headful ? false : true;
  if (cfg.cdpUrl) {
    try {
      browser = await chromium.connectOverCDP(cfg.cdpUrl);
      const contexts = typeof browser.contexts === 'function' ? browser.contexts() : [];
      ctx = contexts[0] || await browser.newContext({ serviceWorkers: 'block' });
      usedChannel = 'chrome';
    } catch (e) { lastErr = e; }
  } else {
    const channels = cfg.channel ? [cfg.channel, cfg.channel === 'chrome' ? 'msedge' : 'chrome'] : ['chrome', 'msedge'];
    for (const ch of channels) {
      try {
        ctx = await chromium.launchPersistentContext(cfg.profileDir, {
          channel: ch, headless, args: ['--disable-gpu'], serviceWorkers: 'block', timeout: 20000
        });
        usedChannel = ch;
        break;
      } catch (e) { lastErr = e; }
    }
  }
  if (!ctx) {
    console.log(JSON.stringify({ status: 'BROWSER_LAUNCH_FAILED', reason: String(lastErr && lastErr.name || 'launch_failed') }));
    process.exit(1);
  }
  let consoleErrors = 0;
  let pageErrors = 0;
  try {
    const page = ctx.pages()[0] || await ctx.newPage();
    page.on('console', m => { if (m.type() === 'error') consoleErrors += 1; });
    page.on('pageerror', () => { pageErrors += 1; });
    const resp = await page.goto(cfg.url, { waitUntil: 'domcontentloaded', timeout: 25000 });
    const httpStatus = resp ? resp.status() : null;
    const finalParsed = new URL(page.url());
    const contract = cfg.contract || null;
    const selectorResults = {};
    if (contract && Array.isArray(contract.requiredSelectors)) {
      for (const selector of contract.requiredSelectors) {
        let attached = false;
        let visible = false;
        try {
          const found = await page.waitForSelector(selector, { state: 'attached', timeout: 5000 }).catch(() => null);
          attached = Boolean(found);
          if (attached) {
            visible = await page.evaluate(sel => {
              const el = document.querySelector(sel);
              return Boolean(el && (el.offsetParent || el.getClientRects().length));
            }, selector).catch(() => false);
          }
        } catch {}
        selectorResults[selector] = { attached, visible };
      }
    }
    let ready = null;
    if (contract && contract.ready && contract.ready.selector) {
      const spec = contract.ready;
      const timeout = Number.isFinite(spec.timeoutMs) ? Math.max(1000, Math.min(30000, spec.timeoutMs)) : 10000;
      let met = false;
      let actualText = null;
      try {
        if (typeof spec.text === 'string') {
          met = await page.waitForFunction(({ selector, text, exact }) => {
            const el = document.querySelector(selector);
            if (!el) return false;
            const value = (el.textContent || '').trim();
            return exact === false ? value.includes(text) : value === text;
          }, { selector: spec.selector, text: spec.text, exact: spec.exact !== false }, { timeout }).then(() => true, () => false);
        } else {
          const state = spec.state === 'attached' ? 'attached' : 'visible';
          met = await page.waitForSelector(spec.selector, { state, timeout }).then(() => true, () => false);
        }
        actualText = await page.evaluate(sel => {
          const el = document.querySelector(sel);
          return el ? (el.textContent || '').trim().slice(0, 80) : null;
        }, spec.selector).catch(() => null);
      } catch {}
      ready = { selector: spec.selector, expectedText: typeof spec.text === 'string' ? spec.text : null,
        actualText, met };
    }
    const bodyText = await page.evaluate(() => (document.body && document.body.innerText || '').trim());
    const domVisible = bodyText.length > 0;
    const expectedTextFound = cfg.expectText ? bodyText.includes(cfg.expectText) : null;
    let sessionCookieCount = null;
    let authCookieCount = null;
    let serverOperatorObserved = false;
    try {
      if (typeof ctx.cookies === 'function') {
        const cookieList = await ctx.cookies(cfg.url);
        sessionCookieCount = cookieList.length;
        authCookieCount = cookieList.filter(c => c && /^(?:JSESSIONID|SESSION|__Host-session|operator_session|admin_session|remember-me)$/i.test(String(c.name || ''))).length;
      }
    } catch {}
    try {
      let domAuth = false;
      if (typeof page.evaluate === 'function') {
        domAuth = await page.evaluate(() => Boolean(
          document.body?.dataset?.operatorAuthenticated === 'true'
          || document.querySelector('meta[name="operator-authenticated"]')?.getAttribute('content') === 'true'
        ));
      }
      if (domAuth) {
        serverOperatorObserved = true;
      } else if (ctx && ctx.request && typeof ctx.request.get === 'function') {
        const baseOrigin = new URL(cfg.url).origin;
        for (const p of ['/api/auth/session', '/api/diagnostics/display']) {
          try {
            const r = await ctx.request.get(baseOrigin + p, {
              headers: { 'cache-control': 'no-cache' }, maxRedirects: 0, failOnStatusCode: false, timeout: 5000
            });
            const st = r.status();
            if (st === 401 || st === 403 || st === 429 || (st >= 300 && st < 400)) break;
            if (st !== 200) continue;
            const txt = ((await r.body()) || Buffer.alloc(0)).toString('utf8').trim();
            const j = txt ? JSON.parse(txt) : null;
            if (j && (j.authenticated === true || j.operatorAuthenticated === true || j.admin === true
                || (typeof j.principal === 'string' && j.principal.trim())
                || (typeof j.username === 'string' && j.username.trim()))) {
              serverOperatorObserved = true;
            }
            break;
          } catch {}
        }
      }
    } catch {}
    let localStorageCount = null;
    let sessionStorageCount = null;
    try {
      localStorageCount = await page.evaluate(() => window.localStorage.length);
      sessionStorageCount = await page.evaluate(() => window.sessionStorage.length);
    } catch {}
    let screenshotSha256 = null;
    if (cfg.screenshotPath) {
      fs.mkdirSync(path.dirname(cfg.screenshotPath), { recursive: true });
      await page.screenshot({ path: cfg.screenshotPath });
      screenshotSha256 = crypto.createHash('sha256').update(fs.readFileSync(cfg.screenshotPath)).digest('hex');
    }
    console.log(JSON.stringify({
      status: 'OK',
      channel: usedChannel,
      sessionMode: cfg.cdpUrl ? 'cdp' : 'persistent-profile',
      httpStatus,
      finalOrigin: finalParsed.origin,
      finalPath: finalParsed.pathname,
      domVisible,
      expectedTextFound,
      consoleErrors,
      pageErrors,
      screenshotSha256,
      selectorResults,
      ready,
      forbiddenFinalPathMatched: contract && contract.forbiddenFinalPath ? finalParsed.pathname === contract.forbiddenFinalPath : false,
      sessionEvidence: { cookieCount: sessionCookieCount, authCookieCount, serverOperatorObserved, localStorageCount, sessionStorageCount },
    }));
  } finally {
    if (browser) await browser.close().catch(() => {});
    else if (ctx) await ctx.close().catch(() => {});
  }
}
main().catch(err => {
  console.log(JSON.stringify({ status: 'BROWSER_ERROR', errorClass: err && err.name || 'Error' }));
  process.exit(1);
});
"""


def run_browser(
    profile_dir: Path,
    url: str,
    channel: str = "chrome",
    repo_root: Path = REPO_ROOT,
    *,
    expect_text: str | None = None,
    screenshot_path: Path | None = None,
    timeout_sec: int = 45,
    cdp_url: str | None = None,
    surface: dict[str, Any] | None = None,
    headful: bool = False,
) -> dict[str, Any]:
    node = shutil.which("node")
    if not node:
        return {"status": "NODE_UNAVAILABLE"}
    payload = {
        "profileDir": str(profile_dir),
        "url": url,
        "channel": channel,
        "repoRoot": str(repo_root),
        "expectText": expect_text,
        "screenshotPath": str(screenshot_path) if screenshot_path else None,
        "cdpUrl": cdp_url,
        "contract": surface_public_contract(surface),
        "headful": bool(headful),
    }
    try:
        proc = subprocess.run(
            [node, "-e", _NODE_VERIFY_SCRIPT, json.dumps(payload)],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired:
        return {"status": "BROWSER_TIMEOUT"}
    except OSError:
        return {"status": "BROWSER_LAUNCH_FAILED"}
    raw_lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    if not raw_lines:
        return {"status": "BROWSER_ERROR"}
    try:
        return json.loads(raw_lines[-1])
    except ValueError:
        return {"status": "BROWSER_ERROR"}


def classify_observed_auth(
    *,
    status_code: int | None,
    final_url: str = "",
    origin_matched: bool = True,
    expected_path: str | None = None,
    session_mode: str = "anonymous",
    surface: dict[str, Any] | None = None,
    loopback: bool = False,
    proto_open_observe: bool = False,
    session_evidence_present: bool = False,
) -> str:
    if not origin_matched:
        return "PERMISSION_REQUIRED"
    final_path = urlsplit(final_url).path if "://" in final_url else (final_url or "/")
    if status_code in (401, 403) or LOGIN_PATH_RE.match(final_path or "/"):
        return "REAUTH_REQUIRED"
    if status_code == 429:
        return "AUTH_HOLD"
    if status_code != 200:
        return "SESSION_UNVERIFIED"
    if expected_path and final_path != expected_path:
        return "SESSION_UNVERIFIED"
    # VIBE_OPEN observation must stay preserved even when local storage or cookies exist.
    if proto_open_observe and loopback:
        return "PROTO_OPEN_OBSERVE"
    if session_mode in EXPLICIT_SESSION_MODES and session_evidence_present:
        return "REUSE_VALID"
    auth_required = bool((surface or {}).get("auth", {}).get("required"))
    if loopback and not auth_required:
        return "ANONYMOUS_LOOPBACK"
    return "SESSION_UNVERIFIED"


def session_evidence_present(browser_result: dict[str, Any]) -> bool:
    """Require both real auth/session cookies AND server-observed operator identity."""
    evidence = browser_result.get("sessionEvidence") or {}
    if evidence.get("serverOperatorObserved") is not True:
        return False
    auth_cookies = evidence.get("authCookieCount")
    if type(auth_cookies) is int:
        return auth_cookies > 0
    for key in ("sessionCookieCount", "cookieCount"):
        value = evidence.get(key)
        if type(value) is int and value > 0:
            return True
    return False


def evaluate_surface_contract(surface: dict[str, Any] | None, browser_result: dict[str, Any]) -> dict[str, Any]:
    if surface is None:
        return {"pass": True, "surface": None, "selectors": {}, "ready": None,
                "pathMatched": None, "forbiddenFinalPathMatched": False, "missingSelectors": []}
    raw_selectors = browser_result.get("selectorResults") or {}
    selectors: dict[str, bool] = {}
    missing: list[str] = []
    for selector in surface.get("requiredSelectors") or []:
        row = raw_selectors.get(selector)
        if isinstance(row, dict):
            ok = bool(row.get("visible", row.get("attached")))
        else:
            ok = bool(row)
        selectors[selector] = ok
        if not ok:
            missing.append(selector)
    ready_spec = surface.get("ready") or {}
    ready_observed = browser_result.get("ready") or {}
    ready_met = True if not ready_spec.get("selector") else bool(ready_observed.get("met"))
    path_matched = browser_result.get("finalPath") in (surface.get("paths") or [])
    forbidden_hit = bool(browser_result.get("forbiddenFinalPathMatched")) or (
        bool(surface.get("forbiddenFinalPath")) and browser_result.get("finalPath") == surface.get("forbiddenFinalPath")
    )
    passed = bool(path_matched and not missing and ready_met and not forbidden_hit)
    return {
        "pass": passed,
        "surface": surface.get("id"),
        "contractVersion": surface.get("contractVersion", 1),
        "selectors": selectors,
        "missingSelectors": missing,
        "ready": ready_observed,
        "pathMatched": path_matched,
        "forbiddenFinalPathMatched": forbidden_hit,
        "receiptCheck": surface.get("receiptCheck"),
    }


def _write_session_report(report: dict[str, Any], out_path: str) -> str:
    target = validate_var_output_path(out_path, suffixes={".json"}, label="out")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target.relative_to(REPO_ROOT).as_posix()


def _receipt_module():
    try:
        import browser_verify_receipt as module  # type: ignore
        return module
    except ImportError:
        from scripts import browser_verify_receipt as module  # type: ignore
        return module


def _validate_receipt_run_id(run_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", run_id or ""):
        raise SessionError("INVALID_ARGS", "invalid-receipt-run-id")
    return run_id


def _record_verification_receipt(
    *,
    root: Path,
    run_id: str,
    report: dict[str, Any],
    artifact_path: str,
    surface: dict[str, Any] | None,
    session_mode: str,
    verify_persistence: bool,
) -> dict[str, Any]:
    bvr = _receipt_module()
    channel = report.get("channel")
    args = SimpleNamespace(
        run_id=run_id,
        url=report["url"],
        client="playwright-cdp" if session_mode == "cdp" else "vibe-browser-session",
        auth_mode=report.get("authState") if report.get("authState") in bvr.AUTH_MODES else "SESSION_UNVERIFIED",
        check=[(surface or {}).get("receiptCheck") or "browser-session-observed"],
        http_status=report.get("httpStatus") if type(report.get("httpStatus")) is int else 0,
        console_errors=report.get("consoleErrors") if type(report.get("consoleErrors")) is int else -1,
        page_errors=report.get("pageErrors") if type(report.get("pageErrors")) is int else -1,
        screenshot=report.get("screenshot", {}).get("path") if isinstance(report.get("screenshot"), dict) else None,
        artifact=artifact_path,
        surface=(surface or {}).get("id"),
        contract_version=(surface or {}).get("contractVersion"),
        session_mode=session_mode,
        channel=channel,
        profile_reused=bool(report.get("profileReused")),
        final_path=report.get("finalPath"),
        origin_matched=bool(report.get("originMatched")),
        restart_persistence_verified=bool(report.get("restartPersistenceVerified")),
    )
    try:
        record_result = bvr.record(root, args)
    except ValueError as exc:
        return {"record": {"verdict": "FAIL", "reasons": [str(exc)]},
                "validation": {"verdict": "FAIL", "reasons": ["receipt-record-failed"]}}
    validation = bvr.validate(
        root,
        run_id,
        report["url"],
        expected_surface=(surface or {}).get("id"),
        max_age_sec=60,
        require_restart_persistence=verify_persistence,
        allow_channels=["msedge"] if channel == "msedge" else [],
    )
    return {"record": record_result, "validation": validation}


def verify_session(
    url: str,
    *,
    profile: str = "default",
    expect_text: str | None = None,
    channel: str = "chrome",
    owner: str = "verify-session",
    out_path: str | None = None,
    surface: str | None = None,
    cdp_url: str | None = None,
    screenshot: str | None = None,
    receipt_run_id: str | None = None,
    verify_persistence: bool = False,
    proto_open_observe: bool = False,
    headful: bool = False,
) -> dict[str, Any]:
    url_info = classify_url(url)
    if url_info["classification"] == "EXTERNAL_APPROVAL_REQUIRED":
        return {
            "schema": SCHEMA,
            "status": "PERMISSION_REQUIRED",
            "verdict": "FAIL",
            "authState": "PERMISSION_REQUIRED",
            "urlPolicy": url_info,
            "non_admin": not is_admin(),
        }
    surface_row = resolve_surface_for_url(url_info, surface)
    cdp_clean = validate_cdp_loopback_url(cdp_url)
    if receipt_run_id is not None:
        _validate_receipt_run_id(receipt_run_id)
    screenshot_path: Path | None = None
    screenshot_rel: str | None = None
    if screenshot:
        if screenshot in ("auto", "1", "true"):
            stem = surface or profile or "browser"
            screenshot = f"var/browser-verify/{stem}-screenshot.png"
        screenshot_path = validate_var_output_path(screenshot, suffixes=IMAGE_SUFFIXES, label="screenshot")
        screenshot_rel = screenshot_path.relative_to(REPO_ROOT).as_posix()

    session_mode = "cdp" if cdp_clean else "persistent-profile"
    acquired = False
    if not cdp_clean:
        acq = acquire_profile(profile, owner=owner, purpose="verify-session")
        if acq["status"] != "ACQUIRED":
            return {
                "schema": SCHEMA,
                "status": "PROFILE_LOCKED",
                "verdict": "FAIL",
                "authState": "PROFILE_LOCKED",
                "profile": profile,
                "non_admin": not is_admin(),
            }
        acquired = True
    pdir = profile_path(profile, create=False)
    runs: list[dict[str, Any]] = []
    try:
        first = run_browser(
            pdir,
            url,
            channel=channel,
            repo_root=REPO_ROOT,
            expect_text=expect_text,
            screenshot_path=screenshot_path,
            cdp_url=cdp_clean,
            surface=surface_row,
            headful=headful,
        )
        runs.append(first)
        first_terminal = (
            first.get("status") != "OK"
            or first.get("httpStatus") in (401, 403, 429)
            or bool(first.get("finalOrigin") and first.get("finalOrigin") != url_info["origin"])
            or bool(LOGIN_PATH_RE.match(urlsplit(first.get("finalPath") or "").path or "/"))
        )
        if verify_persistence and not cdp_clean and not first_terminal:
            second = run_browser(
                pdir,
                url,
                channel=channel,
                repo_root=REPO_ROOT,
                expect_text=expect_text,
                screenshot_path=screenshot_path,
                cdp_url=None,
                surface=surface_row,
                headful=headful,
            )
            runs.append(second)
    finally:
        if acquired:
            release_profile(profile, owner=owner)

    res = next(
        (
            r for r in runs
            if r.get("status") != "OK"
            or r.get("httpStatus") in (401, 403, 429)
            or bool(r.get("finalOrigin") and r.get("finalOrigin") != url_info["origin"])
            or bool(LOGIN_PATH_RE.match(urlsplit(r.get("finalPath") or "").path or "/"))
        ),
        runs[-1] if runs else {"status": "BROWSER_ERROR"},
    )
    final_origin = res.get("finalOrigin")
    cross_origin = bool(final_origin and final_origin != url_info["origin"])
    expected_path = (surface_row.get("paths") or [url_info["path"]])[0] if surface_row else url_info["path"]
    auth_state = classify_observed_auth(
        status_code=res.get("httpStatus"),
        final_url=res.get("finalPath") or "",
        origin_matched=not cross_origin,
        expected_path=expected_path,
        session_mode=session_mode if res.get("status") == "OK" else "anonymous",
        surface=surface_row,
        loopback=url_info["classification"] == "LOOPBACK_DEV_AUTO",
        proto_open_observe=proto_open_observe,
        session_evidence_present=session_evidence_present(res),
    ) if res.get("status") == "OK" else "SESSION_UNVERIFIED"
    contract = evaluate_surface_contract(surface_row, res)

    def run_auth_state(row: dict[str, Any]) -> str:
        row_cross = bool(row.get("finalOrigin") and row.get("finalOrigin") != url_info["origin"])
        return classify_observed_auth(
            status_code=row.get("httpStatus"),
            final_url=row.get("finalPath") or "",
            origin_matched=not row_cross,
            expected_path=expected_path,
            session_mode=session_mode if row.get("status") == "OK" else "anonymous",
            surface=surface_row,
            loopback=url_info["classification"] == "LOOPBACK_DEV_AUTO",
            proto_open_observe=proto_open_observe,
            session_evidence_present=session_evidence_present(row),
        ) if row.get("status") == "OK" else "SESSION_UNVERIFIED"

    persistence = {"requested": bool(verify_persistence), "verified": False}
    if verify_persistence:
        if cdp_clean:
            persistence["reason"] = "cdp-restart-not-independent"
        elif len(runs) >= 2:
            second = runs[-1]
            persistence.update({
                "verified": run_auth_state(second) == "REUSE_VALID" and second.get("httpStatus") == 200,
                "runs": len(runs),
                "secondRunAuthState": run_auth_state(second),
            })
        else:
            persistence["reason"] = "second-run-not-executed"

    auth_required = bool((surface_row or {}).get("auth", {}).get("required"))
    acceptable_auth = (
        auth_state == "REUSE_VALID"
        or auth_state == "PROTO_OPEN_OBSERVE"
        or (not auth_required and auth_state == "ANONYMOUS_LOOPBACK")
    )
    failure_reasons: list[str] = []
    if res.get("status") != "OK":
        failure_reasons.append("browser-not-ok")
    if res.get("httpStatus") != 200:
        failure_reasons.append("http-status-not-200")
    if cross_origin:
        failure_reasons.append("origin-mismatch")
    if not res.get("domVisible"):
        failure_reasons.append("dom-not-visible")
    if res.get("expectedTextFound") is False:
        failure_reasons.append("expected-text-missing")
    if res.get("consoleErrors") != 0 or res.get("pageErrors") != 0:
        failure_reasons.append("browser-errors-present")
    if not contract.get("pass"):
        failure_reasons.append("surface-contract-not-met")
    if not acceptable_auth:
        failure_reasons.append("auth-state-insufficient:" + auth_state)
    if verify_persistence and not persistence.get("verified"):
        failure_reasons.append("restart-persistence-unverified")

    screenshot_meta = None
    if screenshot_rel:
        screenshot_meta = {"path": screenshot_rel, "sha256": res.get("screenshotSha256")}
    report = {
        "schema": SCHEMA,
        "checkedUtc": _utc_now(),
        "status": res.get("status", "BROWSER_ERROR"),
        "verdict": "PASS" if not failure_reasons else "FAIL",
        "failureReasons": failure_reasons,
        "profile": profile,
        "url": url_info["origin"] + url_info["path"],
        "urlClassification": url_info["classification"],
        "surface": surface_row.get("id") if surface_row else None,
        "contractVersion": surface_row.get("contractVersion") if surface_row else None,
        "contractChecks": contract,
        "originMatched": not cross_origin if final_origin else None,
        "authState": auth_state,
        "httpStatus": res.get("httpStatus"),
        "finalPath": res.get("finalPath"),
        "domVisible": res.get("domVisible"),
        "expectedTextFound": res.get("expectedTextFound"),
        "consoleErrors": res.get("consoleErrors"),
        "pageErrors": res.get("pageErrors"),
        "channel": res.get("channel"),
        "sessionMode": session_mode,
        "profileReused": session_mode in EXPLICIT_SESSION_MODES and auth_state == "REUSE_VALID",
        "restartPersistenceVerified": bool(persistence.get("verified")),
        "persistence": persistence,
        "browserRuns": [
            {
                "status": row.get("status"),
                "httpStatus": row.get("httpStatus"),
                "finalPath": row.get("finalPath"),
                "authState": run_auth_state(row),
                "consoleErrors": row.get("consoleErrors"),
                "pageErrors": row.get("pageErrors"),
            }
            for row in runs
        ],
        "screenshot": screenshot_meta,
        "screenshotSha256": res.get("screenshotSha256"),
        "sessionEvidence": res.get("sessionEvidence"),
        "non_admin": not is_admin(),
        "storageState": storage_state_metadata(pdir),
    }

    artifact_rel = None
    if out_path or receipt_run_id:
        if out_path is None:
            out_path = f"var/browser-verify-receipts/artifacts/{receipt_run_id}.json"
        artifact_rel = _write_session_report(report, out_path)
        report["artifact"] = {"path": artifact_rel}
    if receipt_run_id:
        report["receipt"] = _record_verification_receipt(
            root=REPO_ROOT,
            run_id=receipt_run_id,
            report=report,
            artifact_path=artifact_rel,
            surface=surface_row,
            session_mode=session_mode,
            verify_persistence=verify_persistence,
        )
        rec_ok = (report["receipt"].get("record") or {}).get("verdict") in ("RECORDED", "PASS")
        val_ok = (report["receipt"].get("validation") or {}).get("verdict") == "PASS"
        if not (rec_ok and val_ok):
            if "receipt-validation-failed" not in report["failureReasons"]:
                report["failureReasons"].append("receipt-validation-failed")
            report["verdict"] = "FAIL"
    return report


_NODE_ENROLL_SCRIPT = r"""
const path = require('node:path');
const { createRequire } = require('node:module');
async function main() {
  const cfg = JSON.parse(process.argv[1]);
  const req = createRequire(cfg.repoRoot + path.sep + 'package.json');
  let chromium;
  for (const mod of ['playwright', 'playwright-core', path.join(cfg.repoRoot, 'var', 'input-verify', 'node_modules', 'playwright-core')]) {
    try { ({ chromium } = req(mod)); break; } catch {}
  }
  if (!chromium) { console.log(JSON.stringify({ status: 'PLAYWRIGHT_UNAVAILABLE' })); process.exit(2); }
  const ctx = await chromium.launchPersistentContext(cfg.profileDir, {
    channel: cfg.channel, headless: false, args: ['--disable-gpu'], timeout: 20000
  });
  const page = ctx.pages()[0] || await ctx.newPage();
  await page.goto(cfg.url, { waitUntil: 'domcontentloaded', timeout: 30000 }).catch(() => null);
  console.log(JSON.stringify({ status: 'ENROLLMENT_BROWSER_OPEN', note: 'complete the official sign-in in the opened browser; close it when done' }));
  await new Promise(resolve => {
    const timer = setTimeout(resolve, cfg.timeoutMs);
    ctx.on('close', () => { clearTimeout(timer); resolve(); });
  });
  await ctx.close().catch(() => {});
}
main().catch(err => { console.log(JSON.stringify({ status: 'BROWSER_ERROR', errorClass: err && err.name || 'Error' })); process.exit(1); });
"""


def enroll_profile(
    url: str,
    *,
    profile: str,
    channel: str = "chrome",
    owner: str = "enroll-profile",
    timeout_sec: int = 600,
) -> dict[str, Any]:
    url_info = classify_url(url)
    if url_info["classification"] == "EXTERNAL_APPROVAL_REQUIRED":
        raise SessionError("URL_REJECTED", "enrollment-url-not-approved")
    acq = acquire_profile(profile, owner=owner, purpose="manual-enrollment")
    if acq["status"] != "ACQUIRED":
        return {"status": "PROFILE_LOCKED", "profile": profile}
    node = shutil.which("node")
    if not node:
        release_profile(profile, owner=owner)
        return {"status": "NODE_UNAVAILABLE"}
    pdir = profile_path(profile, create=False)
    try:
        proc = subprocess.run(
            [node, "-e", _NODE_ENROLL_SCRIPT, json.dumps({
                "repoRoot": str(REPO_ROOT), "profileDir": str(pdir), "url": url,
                "channel": channel, "timeoutMs": min(max(timeout_sec, 30), 1800) * 1000,
            })],
            cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=min(max(timeout_sec, 30), 1800) + 10,
        )
        lines = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()]
        try:
            result = json.loads(lines[-1]) if lines else {"status": "BROWSER_ERROR"}
        except ValueError:
            result = {"status": "BROWSER_ERROR"}
        result["profile"] = profile
        result["urlClassification"] = url_info["classification"]
        result["storageState"] = storage_state_metadata(pdir)
        return result
    except subprocess.TimeoutExpired:
        return {"status": "BROWSER_TIMEOUT", "profile": profile}
    finally:
        release_profile(profile, owner=owner)


class _SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise SessionError("INVALID_ARGS", "invalid-arguments")


def build_parser() -> argparse.ArgumentParser:
    p = _SafeArgumentParser(description="Vibe browser persistent profile & auth session manager")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("status")
    s.add_argument("--url", default=None)
    s.add_argument("--profile", default="default")
    s.add_argument("--client", default="auto")
    s.add_argument("--cdp-url", default=None)
    s.add_argument("--json", action="store_true")

    c = sub.add_parser("check-url")
    c.add_argument("url_pos", nargs="?")
    c.add_argument("--url", dest="url_opt", default=None)
    c.add_argument("--json", action="store_true")

    prep = sub.add_parser("prepare-profile")
    prep.add_argument("--profile", required=True)
    prep.add_argument("--owner", default="vibe-session")
    prep.add_argument("--purpose", default="browser-session")
    prep.add_argument("--json", action="store_true")

    rel = sub.add_parser("release-profile")
    rel.add_argument("--profile", required=True)
    rel.add_argument("--owner", default=None)
    rel.add_argument("--json", action="store_true")

    ver = sub.add_parser("verify-session")
    ver.add_argument("--url", required=True)
    ver.add_argument("--profile", default="default")
    ver.add_argument("--expect-text", default=None)
    ver.add_argument("--channel", choices=("chrome", "msedge"), default="chrome")
    ver.add_argument("--out", default=None)
    ver.add_argument("--surface", default=None)
    ver.add_argument("--cdp-url", default=None)
    ver.add_argument("--screenshot", nargs="?", const="auto", default=None)
    ver.add_argument("--receipt-run-id", default=None)
    ver.add_argument("--verify-persistence", action="store_true")
    ver.add_argument("--proto-open-observe", action="store_true")
    ver.add_argument("--headful", action="store_true")
    ver.add_argument("--json", action="store_true")

    enr = sub.add_parser("enroll-profile")
    enr.add_argument("--url", required=True)
    enr.add_argument("--profile", required=True)
    enr.add_argument("--channel", choices=("chrome", "msedge"), default="chrome")
    enr.add_argument("--timeout-sec", type=int, default=600)
    enr.add_argument("--json", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        if args.command == "status":
            res = select_runtime(args.url, client=args.client, profile=args.profile, cdp_url=args.cdp_url)
            code = 0
        elif args.command == "check-url":
            raw_url = args.url_opt or args.url_pos or ""
            res = classify_url(raw_url)
            code = 0
        elif args.command == "prepare-profile":
            res = acquire_profile(args.profile, owner=args.owner, purpose=args.purpose)
            code = 0 if res["status"] == "ACQUIRED" else 1
        elif args.command == "release-profile":
            res = release_profile(args.profile, owner=args.owner)
            code = 0 if res["status"] == "RELEASED" else 1
        elif args.command == "verify-session":
            res = verify_session(
                args.url,
                profile=args.profile,
                expect_text=args.expect_text,
                channel=args.channel,
                out_path=args.out,
                surface=args.surface,
                cdp_url=args.cdp_url,
                screenshot=args.screenshot,
                receipt_run_id=args.receipt_run_id,
                verify_persistence=args.verify_persistence,
                proto_open_observe=args.proto_open_observe,
                headful=args.headful,
            )
            code = 0 if res.get("verdict") == "PASS" else 1
        elif args.command == "enroll-profile":
            res = enroll_profile(
                args.url,
                profile=args.profile,
                channel=args.channel,
                timeout_sec=args.timeout_sec,
            )
            code = 0 if res.get("status") in ("ENROLLMENT_BROWSER_OPEN", "BROWSER_ERROR") or res.get("storageState") else 1
        else:
            res = {"status": "INVALID_ARGS"}
            code = 2
    except SessionError as exc:
        res = {"status": exc.status, "reason": exc.reason}
        code = 2
    print(json.dumps(res, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
