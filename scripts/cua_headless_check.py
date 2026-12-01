#!/usr/bin/env python3
"""cua_headless_check.py — fail-fast GUI/desktop-attach precheck for CUA tools.

Codex CUA tooling (cua_repl.js) stalls inside FrameArrived channel waits and
dies with "coordinate input geometry is unavailable" when it tries coordinate
capture in a session with no interactive desktop attached. Run this probe
FIRST; on SKIPPED_HEADLESS the caller must not start the CUA pipeline at all.

Usage:
    python -B scripts/cua_headless_check.py [--timeout SEC] [--require-gui]

Contract:
- Always prints exactly one JSON line to stdout.
- Headless: {"status":"SKIPPED_HEADLESS","reason":"No active GUI display/geometry available"}
- Attached: {"status":"OK", ...} with probe details.
- Exit code is 0 in both cases (the JSON status is the contract), except
  --require-gui which exits 3 when headless so shells can gate on the code.
- Every probe is wrapped in a daemon-thread watchdog bounded by --timeout;
  an overrun is reported as SKIPPED_HEADLESS ("probe timed out") — this
  script never blocks on a channel and never hangs.

Env overrides (same contract as tools/cua/cua_failfast_guard.js):
  CUA_HEADLESS / CUA_NO_GUI / CUA_DISABLE / CUA_DISABLED = truthy -> force SKIPPED
  CUA_ASSUME_GUI = truthy -> report OK without probing (operator escape hatch;
  force-skip flags win if both are set)
  SSH_CONNECTION / SSH_TTY set on POSIX without DISPLAY/WAYLAND -> SKIPPED
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading

SKIP_STATUS = "SKIPPED_HEADLESS"
SKIP_REASON = "No active GUI display/geometry available"
OK_REASON = "interactive display attached"

_FORCE_SKIP_VARS = ("CUA_HEADLESS", "CUA_NO_GUI", "CUA_DISABLE", "CUA_DISABLED")
_ASSUME_VAR = "CUA_ASSUME_GUI"


def _truthy(value: str | None) -> bool:
    return bool(value) and value.strip().lower() not in ("0", "false", "no", "off")


def _skip(cause: str, details: dict | None = None) -> dict:
    d = dict(details or {})
    d["cause"] = cause
    return {"ok": False, "status": SKIP_STATUS, "reason": SKIP_REASON, "details": d}


def _ok(details: dict | None = None) -> dict:
    return {"ok": True, "status": "OK", "reason": OK_REASON, "details": dict(details or {})}


def _env_forced() -> dict | None:
    for var in _FORCE_SKIP_VARS:
        if _truthy(os.environ.get(var)):
            return _skip(f"env:{var}=1")
    if _truthy(os.environ.get(_ASSUME_VAR)):
        return _ok({"cause": f"env:{_ASSUME_VAR}=1 (operator override, display not probed)"})
    return None


def _probe_windows() -> dict:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    details: dict = {"platform": "windows"}

    # Non-interactive sessions (services, tasks in session 0) have no desktop.
    session_id = wintypes.DWORD()
    if kernel32.ProcessIdToSessionId(kernel32.GetCurrentProcessId(), ctypes.byref(session_id)):
        details["sessionId"] = int(session_id.value)
        if session_id.value == 0:
            return _skip("session-0 process (no interactive desktop)", details)

    # Window station must be the interactive WinSta0.
    hwinsta = user32.GetProcessWindowStation()
    buf = ctypes.create_unicode_buffer(256)
    needed = wintypes.DWORD(0)
    if hwinsta and user32.GetUserObjectInformationW(hwinsta, 2, buf, ctypes.sizeof(buf), ctypes.byref(needed)):
        details["windowStation"] = buf.value
        if buf.value != "WinSta0":
            return _skip(f"non-interactive window station {buf.value!r}", details)

    # The decisive check: can we open the input desktop? Fails when the
    # process has no attached interactive desktop (headless, locked, service).
    hdesk = user32.OpenInputDesktop(0, False, 0x80000000)  # GENERIC_READ
    details["inputDesktopOpen"] = bool(hdesk)
    if not hdesk:
        return _skip("OpenInputDesktop failed (no interactive input desktop attached)", details)
    user32.CloseDesktop(hdesk)

    # Display geometry must be retrievable for coordinate capture.
    x = user32.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
    y = user32.GetSystemMetrics(77)   # SM_YVIRTUALSCREEN
    w = user32.GetSystemMetrics(78)   # SM_CXVIRTUALSCREEN
    h = user32.GetSystemMetrics(79)   # SM_CYVIRTUALSCREEN
    details["screen"] = {"x": x, "y": y, "width": w, "height": h}
    if w <= 0 or h <= 0:
        return _skip("virtual screen geometry unavailable", details)

    hwnd = user32.GetForegroundWindow()
    details["foregroundWindowPresent"] = bool(hwnd) and bool(user32.IsWindowVisible(hwnd))
    return _ok(details)


def _probe_posix() -> dict:
    details: dict = {"platform": sys.platform}
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        details["display"] = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
        return _ok(details)
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return _skip("ssh session without DISPLAY/WAYLAND_DISPLAY", details)
    return _skip("no DISPLAY or WAYLAND_DISPLAY in environment", details)


def _probe() -> dict:
    forced = _env_forced()
    if forced is not None:
        return forced
    try:
        if os.name == "nt":
            return _probe_windows()
        return _probe_posix()
    except Exception as exc:  # probe itself must never crash the caller
        return _skip(f"probe error: {type(exc).__name__}: {exc}")


def _probe_with_timeout(timeout: float) -> dict:
    box: dict = {}

    def runner() -> None:
        try:
            box["r"] = _probe()
        except Exception as exc:
            box["r"] = _skip(f"probe error: {type(exc).__name__}: {exc}")

    t = threading.Thread(target=runner, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        return _skip(f"probe timed out after {timeout}s")
    return box.get("r", _skip("probe produced no result"))


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description="Fail-fast GUI/desktop-attach precheck for CUA tools.")
    ap.add_argument("--timeout", type=float, default=8.0,
                    help="probe watchdog budget in seconds (default 8.0)")
    ap.add_argument("--require-gui", action="store_true",
                    help="exit 3 instead of 0 when the result is SKIPPED_HEADLESS")
    args = ap.parse_args(argv)

    res = _probe_with_timeout(max(0.0, args.timeout))
    out = {"status": res["status"], "reason": res["reason"], "details": res["details"]}
    print(json.dumps(out, separators=(",", ":")))
    if args.require_gui and res["status"] != "OK":
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
