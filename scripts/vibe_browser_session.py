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
from typing import Any
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
PROFILE_ROOT = REPO_ROOT / "var" / "vibe-browser-profiles"
ALLOWLIST_PATH = Path.home() / ".gemini" / "antigravity" / "browserAllowlist.txt"
LOCK_NAME = ".vibe-profile.lock.json"
SCHEMA = "awx.vibe-browser-session.v1"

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
) -> str:
    if profile_locked:
        return "PROFILE_LOCKED"
    if action and action.strip().lower() in CONFIRM_ACTIONS:
        return "USER_CONFIRM_REQUIRED"
    if permission_required:
        return "PERMISSION_REQUIRED"
    if status_code in (401, 403):
        return "REAUTH_REQUIRED"
    if final_url:
        path = urlsplit(final_url).path if "://" in final_url or final_url.startswith("/") else "/" + final_url
        if LOGIN_PATH_RE.match(path or "/"):
            return "REAUTH_REQUIRED"
    if status_code == 200:
        return "REUSE_VALID"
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
  let ctx;
  const channels = cfg.channel ? [cfg.channel, cfg.channel === 'chrome' ? 'msedge' : 'chrome'] : ['chrome', 'msedge'];
  let usedChannel = null;
  let lastErr = null;
  for (const ch of channels) {
    try {
      ctx = await chromium.launchPersistentContext(cfg.profileDir, {
        channel: ch, headless: true, args: ['--disable-gpu'], serviceWorkers: 'block', timeout: 20000
      });
      usedChannel = ch;
      break;
    } catch (e) { lastErr = e; }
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
    const bodyText = await page.evaluate(() => (document.body && document.body.innerText || '').trim());
    const domVisible = bodyText.length > 0;
    const expectedTextFound = cfg.expectText ? bodyText.includes(cfg.expectText) : null;
    let screenshotSha256 = null;
    if (cfg.screenshotPath) {
      fs.mkdirSync(path.dirname(cfg.screenshotPath), { recursive: true });
      await page.screenshot({ path: cfg.screenshotPath });
      screenshotSha256 = crypto.createHash('sha256').update(fs.readFileSync(cfg.screenshotPath)).digest('hex');
    }
    console.log(JSON.stringify({
      status: 'OK',
      channel: usedChannel,
      httpStatus,
      finalOrigin: finalParsed.origin,
      finalPath: finalParsed.pathname,
      domVisible,
      expectedTextFound,
      consoleErrors,
      pageErrors,
      screenshotSha256,
    }));
  } finally {
    await ctx.close();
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


def verify_session(
    url: str,
    *,
    profile: str = "default",
    expect_text: str | None = None,
    channel: str = "chrome",
    owner: str = "verify-session",
    out_path: str | None = None,
) -> dict[str, Any]:
    url_info = classify_url(url)
    if url_info["classification"] == "EXTERNAL_APPROVAL_REQUIRED":
        return {
            "schema": SCHEMA,
            "status": "PERMISSION_REQUIRED",
            "authState": "PERMISSION_REQUIRED",
            "urlPolicy": url_info,
            "non_admin": not is_admin(),
        }
    acq = acquire_profile(profile, owner=owner, purpose="verify-session")
    if acq["status"] != "ACQUIRED":
        return {
            "schema": SCHEMA,
            "status": "PROFILE_LOCKED",
            "authState": "PROFILE_LOCKED",
            "profile": profile,
            "non_admin": not is_admin(),
        }
    pdir = profile_path(profile, create=False)
    try:
        res = run_browser(pdir, url, channel=channel, repo_root=REPO_ROOT, expect_text=expect_text)
    finally:
        release_profile(profile, owner=owner)
    final_origin = res.get("finalOrigin")
    cross_origin = bool(final_origin and final_origin != url_info["origin"])
    auth_state = (
        "PERMISSION_REQUIRED" if cross_origin
        else evaluate_auth_state(
            status_code=res.get("httpStatus"),
            final_url=res.get("finalPath") or "",
        )
    ) if res.get("status") == "OK" else "SESSION_UNVERIFIED"
    report = {
        "schema": SCHEMA,
        "checkedUtc": _utc_now(),
        "status": res.get("status", "BROWSER_ERROR"),
        "profile": profile,
        "url": url_info["origin"] + url_info["path"],
        "urlClassification": url_info["classification"],
        "originMatched": not cross_origin if final_origin else None,
        "authState": auth_state,
        "httpStatus": res.get("httpStatus"),
        "finalPath": res.get("finalPath"),
        "domVisible": res.get("domVisible"),
        "expectedTextFound": res.get("expectedTextFound"),
        "consoleErrors": res.get("consoleErrors"),
        "pageErrors": res.get("pageErrors"),
        "channel": res.get("channel"),
        "non_admin": not is_admin(),
        "storageState": storage_state_metadata(pdir),
    }
    if out_path:
        target = (REPO_ROOT / out_path).resolve()
        var_root = (REPO_ROOT / "var").resolve()
        if not target.is_relative_to(var_root) or target.suffix.lower() != ".json":
            raise SessionError("UNSAFE_PATH", "out-must-be-under-var-json")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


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
    ver.add_argument("--json", action="store_true")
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
            )
            code = 0 if res.get("status") == "OK" and res.get("authState") == "REUSE_VALID" else 1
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
