"""codex_sandbox_prepare_preflight.py -- structured Codex/DOT sandbox prepare gate.

Classifies whether the Windows Codex sandbox environment can prepare
(technical init) before a DOT/kit codex launch, and separates the four
states the directive requires never to be conflated:

  PREPARE_FAILED  - technical setup-refresh failure (helper_unknown_error,
                    os error 32 on runtime exec files; documented upstream
                    openai/codex#51613; proven repair = deny ACE on runtime
                    exec files via scripts/codex_sandbox_doctor.ps1 -Action Heal)
  POLICY_DENIED   - approval/policy denial; FINAL, never replay
  PENDING_APPROVAL- genuine waiting card; wait once, never auto-click
  RUNTIME_ERROR   - command ran and failed; different lane entirely

Read-only by design: it writes nothing, launches nothing, and never reads
secrets. Every signal that cannot be observed is reported under
notObserved with its reason -- a gate may not pretend certainty.

Exit: 0 PASS / 2 PREPARE_FAILED_REPAIRABLE (drift, documented Heal) /
      3 BLOCKED_INDETERMINATE (env missing or required signal unobserved) /
      1 internal error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import locale
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

SCHEMA = "awx.codex-sandbox-prepare-preflight.v1"
EXEC_EXT = {".exe", ".dll", ".node", ".com", ".bat", ".cmd", ".ps1"}
LOG_TAIL = 400
MAX_ICACLS_FILES = 600

PREPARE_MARKERS = (
    "setup refresh had errors", "helper_unknown_error",
    "runtime read/execute validation failed", "open ACL target",
    "setup refresh completed with errors",
)
POLICY_DENIED_MARKERS = (
    "askforapproval", "denied by policy", "user denied",
    "approval denied", "sandbox policy denied", "denied by user",
    "not approved by user",
)
PENDING_MARKERS = (
    "approval pending", "awaiting approval", "requires approval",
    "confirmation required", "pending approval",
)
BENIGN_MARKERS = ("hide users: failed",)
OS_ERROR_RE = re.compile(r"os error (\d+)", re.IGNORECASE)
LAST_TARGET_RE = re.compile(
    r"validation failed.*?open ACL target.*?[:\\].*", re.IGNORECASE)
DENY_RE = re.compile(r"\(DENY\)", re.IGNORECASE)
WRITE_MASK_RE = re.compile(r"\((?:[^)]*,)?(?:W|WD|AD|F|M|GA)", re.IGNORECASE)


def classify_error_line(line: str) -> str:
    """Classify one log/error line into the directive's disjoint classes."""
    low = (line or "").lower()
    if any(m in low for m in BENIGN_MARKERS):
        return "BENIGN"
    if any(m in low for m in POLICY_DENIED_MARKERS):
        return "POLICY_DENIED"
    if any(m in low for m in PENDING_MARKERS):
        return "PENDING_APPROVAL"
    if any(m in low for m in PREPARE_MARKERS):
        return "PREPARE_FAILED"
    m = OS_ERROR_RE.search(low)
    if m:
        return "PREPARE_FAILED" if m.group(1) == "32" else "RUNTIME_ERROR"
    if re.search(r"error|failed|exception|denied", low):
        return "RUNTIME_ERROR"
    return "NOISE"


def classify_refresh(tail):
    """Last setup-refresh result from a sandbox.*.log tail."""
    for line in reversed(list(tail)):
        if "setup binary completed" in line or "errors=[]" in line:
            return "completed"
        if ("setup refresh completed with errors" in line
                or "runtime read/execute validation failed" in line
                or "setup error: setup refresh had errors" in line):
            return "failed"
    return "unknown"


def summarize_log(lines):
    out = {"linesSeen": len(lines), "setupErrors": 0, "os32": 0,
           "otherOsKinds": {}, "helperUnknown": 0, "benignHideUsers": 0,
           "lastErrorTarget": ""}
    for line in lines:
        low = line.lower()
        if "hide users: failed" in low:
            out["benignHideUsers"] += 1
            continue
        m = OS_ERROR_RE.search(low)
        if m:
            code = m.group(1)
            if code == "32":
                out["os32"] += 1
            else:
                out["otherOsKinds"][code] = out["otherOsKinds"].get(code, 0) + 1
        if ("setup error" in low or "refresh had errors" in low):
            out["setupErrors"] += 1
        if "helper_unknown_error" in low:
            out["helperUnknown"] += 1
        t = LAST_TARGET_RE.search(line)
        if t:
            out["lastErrorTarget"] = t.group(0)[-160:]
    return out


def parse_icacls_denied(icacls_text: str, deny_user: str) -> bool:
    """True when icacls output shows a deny-write ACE for deny_user."""
    want = (deny_user or "").casefold().split("\\")[-1]
    for line in icacls_text.splitlines():
        low = line.casefold()
        if want and want not in low:
            continue
        if DENY_RE.search(line) and WRITE_MASK_RE.search(line):
            return True
    return False


def default_paths(env=None):
    env = env or os.environ
    home = env.get("CODEX_HOME") or str(Path(env.get("USERPROFILE",
            str(Path.home()))) / ".codex")
    runtimes = env.get("AWX_CODEX_RUNTIMES_ROOT") or str(
        Path(env.get("LOCALAPPDATA", str(Path.home()))) /
        "OpenAI" / "Codex" / "runtimes")
    return {"codexHome": home,
            "sandboxDir": str(Path(home) / ".sandbox"),
            "runtimesRoot": runtimes,
            "setupErrorJson": str(Path(home) / "setup_error.json")}


def _sha256(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _subp(args, timeout=20):
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return str(exc), -1
    try:
        stdout = p.stdout.decode("utf-8-sig")
    except UnicodeDecodeError:
        stdout = p.stdout.decode(locale.getpreferredencoding(False), errors="replace")
    return stdout, p.returncode


def desktop_service_status():
    """Query the Store package's sandbox service without changing its state."""
    out, rc = _subp(["powershell", "-NoProfile", "-Command",
                     "Get-CimInstance Win32_Service -Filter \"Name = "
                     "'CodexSandboxService.OpenAI.Codex'\" -Property State,StartMode "
                     "-ErrorAction Stop | ForEach-Object { $_.State + '|' + $_.StartMode }"])
    if rc != 0 or "|" not in out:
        return None
    state, mode = out.strip().split("|", 1)
    if state not in {"Running", "Stopped", "Start Pending", "Stop Pending",
                     "Continue Pending", "Pause Pending", "Paused"}:
        return None
    if mode not in {"Auto", "Manual", "Disabled"}:
        return None
    return {"state": state, "startMode": mode}


def exec_files(root: Path):
    out = []
    if not root.is_dir():
        return out
    for family in sorted(root.iterdir()):
        if not family.is_dir():
            continue
        for hashed in sorted(family.iterdir()):
            b = hashed / "bin"
            if b.is_dir():
                out.append(b)
    return out


def collect(opts):
    """Read-only environment probe; every unreadable signal -> notObserved."""
    env = dict(os.environ)
    paths = default_paths(env)
    if opts.codex_home:
        paths["codexHome"] = opts.codex_home
        paths["sandboxDir"] = str(Path(opts.codex_home) / ".sandbox")
        paths["setupErrorJson"] = str(Path(opts.codex_home) / "setup_error.json")
    if opts.sandbox_dir:
        paths["sandboxDir"] = opts.sandbox_dir
    if opts.runtimes_root:
        paths["runtimesRoot"] = opts.runtimes_root
    deny_user = opts.deny_user or "%s\\%s" % (
        env.get("USERDOMAIN", env.get("COMPUTERNAME", "")),
        env.get("USERNAME", ""))
    res = {"schemaVersion": SCHEMA, "paths": paths, "denyUser": deny_user,
           "provenance": {
               "codexHomeSource": "env:CODEX_HOME" if env.get("CODEX_HOME")
                                   else "default:~/.codex",
               "runtimesSource": "env:AWX_CODEX_RUNTIMES_ROOT" if env.get(
                   "AWX_CODEX_RUNTIMES_ROOT") else "default:LOCALAPPDATA"},
           "notObserved": [], "signals": {}}
    no = res["notObserved"].append

    # --- codex home / sandbox dir / runtimes presence ---
    codex_home = Path(paths["codexHome"])
    sandbox_dir = Path(paths["sandboxDir"])
    runtimes = Path(paths["runtimesRoot"])
    res["signals"]["codexHomeExists"] = codex_home.is_dir()
    res["signals"]["sandboxDirExists"] = sandbox_dir.is_dir()
    res["signals"]["runtimesRootExists"] = runtimes.is_dir()

    # --- codex.exe on PATH (never invoked) ---
    exe = shutil.which("codex.exe") or shutil.which("codex")
    res["signals"]["codexExeOnPath"] = exe

    # --- setup_error.json (tiny file; emit only the code) ---
    try:
        raw = json.loads(Path(paths["setupErrorJson"]).read_text(
            encoding="utf-8", errors="replace"))
        res["signals"]["setupErrorCode"] = raw.get("code")
    except FileNotFoundError:
        res["signals"]["setupErrorCode"] = None
    except (OSError, ValueError):
        res["signals"]["setupErrorCode"] = None
        no("setupErrorJson:unreadable")

    # --- latest sandbox.*.log tail ---
    latest = None
    try:
        logs = sorted(sandbox_dir.glob("sandbox.*.log"),
                      key=lambda p: p.stat().st_mtime, reverse=True)
        latest = logs[0] if logs else None
    except OSError:
        no("sandboxDir:list-failed")
    res["signals"]["sandboxLog"] = str(latest) if latest else None
    if latest is None:
        res["signals"]["lastRefresh"] = "no-log"
        no("sandboxLog:none-found")
    else:
        try:
            tail = latest.read_text(encoding="utf-8",
                                    errors="replace").splitlines()[-LOG_TAIL:]
            res["signals"]["lastRefresh"] = classify_refresh(tail)
            res["signals"]["logSummary"] = summarize_log(tail)
            res["signals"]["logSha256Tail"] = hashlib.sha256(
                "\n".join(tail).encode("utf-8")).hexdigest()
        except OSError:
            res["signals"]["lastRefresh"] = "unobserved"
            no("sandboxLog:read-failed")

    # --- runtime exec-file deny coverage ---
    bins = exec_files(runtimes)
    res["signals"]["runtimeBins"] = len(bins)
    files = []
    for b in bins:
        for p in sorted(b.rglob("*")):
            if p.is_file() and p.suffix.lower() in EXEC_EXT:
                files.append(p)
    res["signals"]["execFileCount"] = len(files)
    if not files:
        res["signals"]["denyCoverage"] = None
        if res["signals"]["runtimesRootExists"]:
            no("execFiles:none-found")
    elif opts.acl_probe is None:
        res["signals"]["denyCoverage"] = None
        no("denyCoverage:icacls-disabled")
    else:
        covered, missing, errs = 0, 0, 0
        for f in files[:MAX_ICACLS_FILES]:
            try:
                denied = opts.acl_probe(str(f), deny_user)
            except Exception:
                errs += 1
                continue
            if denied:
                covered += 1
            else:
                missing += 1
        res["signals"]["denyCoverage"] = {
            "checked": covered + missing, "covered": covered,
            "missing": missing, "probeErrors": errs,
            "truncated": max(0, len(files) - MAX_ICACLS_FILES)}

    # --- app version + doctor state (optional subprocess, no secrets) ---
    if opts.no_subprocess:
        res["signals"]["appVersion"] = None
        res["signals"]["doctorTask"] = None
        no("appVersion:subprocess-disabled")
        no("doctorTask:subprocess-disabled")
        no("desktopService:subprocess-disabled")
    else:
        out, rc = _subp(["powershell", "-NoProfile", "-Command",
                         "(Get-AppxPackage -Name OpenAI.Codex -ErrorAction "
                         "SilentlyContinue).Version"])
        res["signals"]["appVersion"] = out.strip() or None
        res["signals"]["desktopService"] = desktop_service_status()
        if not res["signals"]["desktopService"]:
            no("desktopService:unobserved")
        out, rc = _subp(["schtasks", "/query", "/tn",
                         "AWX-CodexSandboxDoctor"], timeout=15)
        res["signals"]["doctorTask"] = rc == 0
    doctor = Path(opts.root) / "scripts" / "codex_sandbox_doctor.ps1"
    res["signals"]["doctorScriptSha256"] = _sha256(doctor)
    res["signals"]["doctorStateDir"] = str(
        Path(opts.root) / "var" / "codex-sandbox-doctor")
    res["signals"]["doctorStatePresent"] = (
        Path(opts.root) / "var" / "codex-sandbox-doctor").is_dir()
    res["signals"]["windowsVersion"] = (
        "%s.%s.%s" % tuple(sys.getwindowsversion()[:3])
        if hasattr(sys, "getwindowsversion") else None)
    res["signals"]["powershellSubprocess"] = not opts.no_subprocess
    return res


def verdict(res):
    """(verdict, exit_code, reasons[], repair|None)."""
    s = res["signals"]
    reasons = []
    service = s.get("desktopService")
    if isinstance(service, Mapping):
        if service.get("startMode") == "Disabled":
            return ("BLOCKED_DESKTOP_SERVICE", 3,
                    ["desktop-sandbox-service:disabled"], None)
        if service.get("startMode") == "Auto" and service.get("state") != "Running":
            return ("BLOCKED_DESKTOP_SERVICE", 3,
                    ["desktop-sandbox-service:automatic-service-not-running"], None)
    elif s.get("appVersion"):
        return ("BLOCKED_INDETERMINATE", 3,
                ["desktop-sandbox-service:unobserved"], None)
    if not (s.get("codexHomeExists") or s.get("runtimesRootExists")
            or s.get("sandboxDirExists")):
        return ("ENV_MISSING", 3,
                ["codex-sandbox-env-absent:no .codex, runtimes, or "
                 ".sandbox dir - nothing to repair or gate"], None)
    repairable = []
    if s.get("setupErrorCode") == "helper_unknown_error":
        repairable.append("setup_error.json:helper_unknown_error")
    if s.get("lastRefresh") == "failed":
        repairable.append("sandbox-log:lastRefresh=failed")
    if (s.get("logSummary") or {}).get("os32"):
        repairable.append("sandbox-log:os-error-32-count=%s"
                          % s["logSummary"]["os32"])
    cov = s.get("denyCoverage")
    # Refresh success is historical evidence, not proof that this inventory
    # was fully observed. Only consistent integer counts establish a deny gap;
    # independent setup failures remain actionable even with invalid coverage.
    count = s.get("execFileCount")
    valid_counts = type(count) is int and count >= 0
    if not valid_counts:
        reasons.append("deny-coverage-incomplete:invalid-execFileCount")
    if not isinstance(cov, Mapping):
        valid_counts = False
        reasons.append("deny-coverage-incomplete:missing-or-invalid-mapping")
    else:
        for field in ("checked", "covered", "missing", "probeErrors", "truncated"):
            value = cov.get(field)
            if type(value) is not int or value < 0:
                valid_counts = False
                reasons.append("deny-coverage-incomplete:invalid-" + field)
    if valid_counts:
        if (cov["checked"] != cov["covered"] + cov["missing"]
                or count != cov["checked"] + cov["probeErrors"] + cov["truncated"]):
            valid_counts = False
            reasons.append("deny-coverage-incomplete:count-mismatch")
        elif count == 0 or cov["probeErrors"] or cov["truncated"]:
            reasons.append("deny-coverage-incomplete:counts-or-probe-errors")
    if valid_counts and cov["missing"] > 0:
        repairable.append("deny-coverage-missing:%d" % cov["missing"])
    if repairable:
        return ("PREPARE_FAILED_REPAIRABLE", 2, repairable + reasons, {
            "kind": "documented-os32-deny-ace",
            "check": "scripts\\codex_sandbox_doctor.ps1 -Action Check",
            "heal": "scripts\\codex_sandbox_doctor.ps1 -Action Heal",
            "note": "doctor owns the ACL mutation incl. icacls /save "
                    "backup; run once under normal visible review"})
    required = [s.get("lastRefresh"), s.get("denyCoverage")]
    if any(v in (None, "unobserved") for v in required):
        return ("BLOCKED_INDETERMINATE", 3,
                reasons + ["required-signals-unobserved: " + "; ".join(
                    res["notObserved"] or ["none-listed"])], None)
    if reasons:
        return ("BLOCKED_INDETERMINATE", 3, reasons, None)
    if s.get("lastRefresh") in ("no-log", "unknown"):
        return ("BLOCKED_INDETERMINATE", 3,
                ["lastRefresh=%s:no sandbox refresh evidence" %
                 s.get("lastRefresh")], None)
    return ("PASS", 0, ["sandbox-env-ok:lastRefresh=%s denyCoverage=%s"
                        % (s.get("lastRefresh"), cov)], None)


def icacls_acl_probe(path, deny_user):
    out, rc = _subp(["icacls", path], timeout=15)
    if rc != 0:
        raise OSError("icacls rc=%s" % rc)
    return parse_icacls_denied(out, deny_user)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument("--sandbox-dir", default=None)
    ap.add_argument("--runtimes-root", default=None)
    ap.add_argument("--codex-home", default=None)
    ap.add_argument("--deny-user", default=None)
    ap.add_argument("--no-subprocess", action="store_true",
                    help="filesystem-only probe (no icacls/schtasks/appx)")
    ap.add_argument("--fixture-errors", default=None,
                    help="classify a file of exported error lines and exit")
    args = ap.parse_args(argv)
    args.acl_probe = None if args.no_subprocess else icacls_acl_probe

    if args.fixture_errors:
        lines = Path(args.fixture_errors).read_text(
            encoding="utf-8", errors="replace").splitlines()
        classes = {}
        for ln in lines:
            c = classify_error_line(ln)
            classes[c] = classes.get(c, 0) + 1
        print(json.dumps({"schemaVersion": SCHEMA,
                          "errorClasses": classes},
                         ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    try:
        res = collect(args)
    except Exception as exc:  # gate must never crash a caller
        print(json.dumps({"schemaVersion": SCHEMA, "verdict": "INTERNAL_ERROR",
                          "error": str(exc)[:300]}, sort_keys=True))
        return 1
    v, code, reasons, repair = verdict(res)
    res["verdict"] = v
    res["reasons"] = reasons
    res["repair"] = repair
    print(json.dumps(res, ensure_ascii=False, indent=2, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
