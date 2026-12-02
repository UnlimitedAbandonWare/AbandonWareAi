#!/usr/bin/env python3
"""scripts/devin_split_exec.py -- split-exec guard + normalized port-ownership probe.

fleet8-w3 (port_probe_ownership_guard):
- A Codex session hit a false 'port owner mismatch': the healthcheck compared the
  raw java command line for a jar marker, but demo-1 services launch through an
  @argfile (e.g. ``java.exe @run/g2-runtime/.../java.args``), so the marker never
  appears literally in argv. Naive substring/regex matching then reports
  'mismatch' and invites a wrong kill/restart of the healthy 18180 owner.
- DEMO1-SPLIT-EXEC-20261018: process start and URL/healthcheck must be separate
  commands; one command mixing both trips the Windows policy false-positive
  guard (``blocked by policy``) even for harmless local runs.

Contract (read-only, kill-safe):
- This tool NEVER kills, stops, signals, or reaps any process. It only probes
  and reports. Any terminate decision stays with the existing owner tools.
- Verdicts: ``match`` | ``mismatch`` | ``unknown`` | ``free``.
  ``unknown`` is returned whenever evidence is incomplete -- unreadable or
  missing @argfile, AccessDenied, pid gone mid-probe, or any parse failure.
  Unknown NEVER collapses into mismatch.
- Process identity is the tuple (pid, createTime). A pid whose createTime
  differs from the recorded one is a different process (pid-reuse defense).
- Marker matching is literal containment after normalization. Marker strings
  are never interpreted as regular expressions, so metacharacters (``(``,
  ``.*``, ``[``) in markers or command lines cannot crash or skew the compare.

Usage:
  python -B scripts/devin_split_exec.py --check-only          # self-check (exit 0 = PASS)
  python -B scripts/devin_split_exec.py probe --port 18180 [--expect MARKER ...]
  python -B scripts/devin_split_exec.py match --pid 53992 [--expect MARKER ...]
  python -B scripts/devin_split_exec.py lint "<command line>" # split-exec lint

Exit codes: 0 PASS/match/ok, 1 usage or internal error, 2 mismatch/violation,
3 unknown/inconclusive.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
ARGFILE_MAX_BYTES = 256 * 1024  # argfiles are small launch manifests; cap reads
ARGFILE_MAX_DEPTH = 4           # @file may reference another @file; bound recursion
PROBE_PORTS_DEFAULT = (18180, 18190)
# A trailing separator distinguishes this checkout from similarly named siblings.
DEFAULT_EXPECT_MARKERS = (str(REPO_ROOT) + os.sep,)
JAVA_PROCESS_NAMES = {"java", "java.exe", "javaw", "javaw.exe"}

try:
    import psutil  # type: ignore
except Exception:  # pragma: no cover - fallback path
    psutil = None

_WS_RE = re.compile(r"\s+")
_ARGFILE_TOKEN_RE = re.compile(r"^@(?P<path>.+)$")
# Java argfile format: whitespace separated tokens, supports 'single'/"double"
# quoted segments and \-escaped chars.
_ARGFILE_SPLIT_RE = re.compile(r'''(?:[^\s"']+|"[^"]*"|'[^']*')+''')


class ProbeError(Exception):
    """Recoverable probe failure -> verdict 'unknown', never 'mismatch'."""


def normalize_cmd(text: str) -> str:
    """Normalize a command line for comparison.

    Lowercases, unifies path separators, strips surrounding quotes and
    collapses whitespace so quoting/spacing variants compare equal.
    """
    s = (text or "").strip().lower()
    s = s.replace("/", "\\")
    s = s.replace('"', " ").replace("'", " ")
    s = _WS_RE.sub(" ", s).strip()
    return s


def _normalize_token(token: str) -> str:
    return normalize_cmd(token).strip()


def _resolve_argfile(token: str, proc_cwd: Optional[str],
                     scope: Optional[Path]) -> Optional[Path]:
    """Resolve an @argfile token to a path, or None when unreadable/out of scope."""
    m = _ARGFILE_TOKEN_RE.match(token.strip())
    if not m:
        return None
    raw = m.group("path").strip().strip('"').strip("'")
    if not raw:
        return None
    cand = Path(raw)
    if cand.suffix.lower() != ".args":
        return None
    if not cand.is_absolute():
        if not proc_cwd or not Path(proc_cwd).is_absolute():
            return None
        cand = Path(proc_cwd) / cand
    try:
        resolved = cand.resolve(strict=True)
        if (scope is not None and not resolved.is_relative_to(scope)) or resolved.suffix.lower() != ".args":
            return None
        if resolved.is_file() and resolved.stat().st_size <= ARGFILE_MAX_BYTES:
            return resolved
    except (OSError, RuntimeError, ValueError):
        return None
    return None


def _split_argfile(text: str) -> List[str]:
    """Tokenize java argfile content (whitespace + simple quotes)."""
    out = []
    for tok in _ARGFILE_SPLIT_RE.findall(text):
        t = tok.strip()
        if len(t) >= 2 and t[0] == t[-1] and t[0] in ("'", '"'):
            t = t[1:-1]
        if t:
            out.append(t)
    return out


def expand_argfiles(
    tokens: Sequence[str],
    proc_cwd: Optional[str] = None,
    depth: int = 0,
    errors: Optional[List[str]] = None,
    files: Optional[List[str]] = None,
    scope: Optional[Path] = None,
) -> List[str]:
    """Expand @argfile tokens into their contained arguments.

    Unreadable/missing/oversized argfiles append an error entry (driving an
    'unknown' verdict) instead of silently producing a false mismatch.
    """
    if errors is None:
        errors = []
    if files is None:
        files = []
    expanded: List[str] = []
    for token in tokens:
        if token.strip().startswith("@"):
            if depth >= ARGFILE_MAX_DEPTH:
                errors.append("argfile-depth-limit")
                continue
            path = _resolve_argfile(token, proc_cwd, scope)
            if path is None:
                errors.append("argfile-unresolved")
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                errors.append(f"argfile-read-error:{type(exc).__name__}")
                continue
            files.append(str(path))
            expanded.extend(
                expand_argfiles(_split_argfile(text), proc_cwd, depth + 1, errors, files, scope)
            )
            continue
        expanded.append(token)
    return expanded


def jar_argument_matches(
    argv: Sequence[str],
    markers: Sequence[str],
    proc_cwd: Optional[str] = None,
    expand: bool = True,
    argfile_scope: Optional[Path] = None,
) -> Dict[str, Any]:
    """Normalized literal containment check of expected markers in argv.

    Returns dict(verdict, matched, missing, errors, argfiles). Any expansion
    error -> verdict 'unknown'. Markers are literal strings; nothing here is
    compiled to regex, so user/caller input cannot raise a parse exception or
    match unintentionally.
    """
    tokens = list(argv or [])
    errors: List[str] = []
    files: List[str] = []
    if expand:
        tokens = expand_argfiles(tokens, proc_cwd, errors=errors, files=files, scope=argfile_scope)
    hay = " ".join(_normalize_token(t) for t in tokens)
    hay = f" {hay} "  # boundary padding for containment checks
    matched, missing = [], []
    for marker in markers:
        needle = _normalize_token(str(marker))
        if not needle:
            errors.append("empty-expect-marker")
            continue
        # literal containment only -- no regex interpretation
        if needle in hay or any(needle == _normalize_token(t) for t in tokens):
            matched.append(marker)
        else:
            missing.append(marker)
    if errors:
        verdict = "unknown"
    elif not markers:
        verdict = "unknown"
    else:
        verdict = "match" if not missing else "mismatch"
    return {
        "verdict": verdict,
        "matched": matched,
        "missing": missing,
        "errors": errors,
        "argfiles": files,
    }


def _proc_identity(pid: int) -> Optional[Dict[str, Any]]:
    """Return {pid, create_time, name, argv, cwd} or None when the pid is gone."""
    if psutil is None:
        return None
    try:
        p = psutil.Process(int(pid))
        info = {
            "pid": int(pid),
            "create_time": p.create_time(),
            "name": p.name() or "",
        }
        try:
            info["argv"] = p.cmdline() or []
        except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess):
            info["argv"] = None
        try:
            info["cwd"] = p.cwd()
        except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess, OSError):
            info["cwd"] = None
        return info
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return None
    except psutil.AccessDenied:
        return {"pid": int(pid), "create_time": None, "name": "?",
                "argv": None, "cwd": None, "error": "access-denied"}
    except Exception as exc:  # noqa: BLE001 - probe must never raise
        return {"pid": int(pid), "create_time": None, "name": "?",
                "argv": None, "cwd": None, "error": type(exc).__name__}


def same_process(identity_a: Optional[Dict[str, Any]], identity_b: Optional[Dict[str, Any]]) -> bool:
    """(pid, createTime) identity compare; pid reuse => False."""
    if not identity_a or not identity_b:
        return False
    if identity_a.get("pid") != identity_b.get("pid"):
        return False
    ca, cb = identity_a.get("create_time"), identity_b.get("create_time")
    if ca is None or cb is None:
        return False  # cannot prove same process -> treat as different
    return ca == cb


def _listen_owners_psutil(port: int) -> List[int]:
    pids = []
    try:
        for c in psutil.net_connections("tcp"):
            if c.status == "LISTEN" and c.laddr and int(c.laddr.port) == int(port):
                if not c.pid:
                    raise ProbeError("listen-owner-pid-unavailable")
                pids.append(int(c.pid))
    except ProbeError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ProbeError(f"net-connections:{type(exc).__name__}")
    return sorted(set(pids))


def _listen_owners_netstat(port: int) -> List[int]:
    """psutil-free fallback via netstat -ano; names/cmdline stay unknown."""
    try:
        res = subprocess.run(
            ["netstat", "-ano"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=15)
    except Exception as exc:  # noqa: BLE001
        raise ProbeError(f"netstat:{type(exc).__name__}")
    if res.returncode != 0:
        raise ProbeError(f"netstat:exit-{res.returncode}")
    pids = []
    for line in (res.stdout or "").splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING":
            local = parts[1]
            if local.rsplit(":", 1)[-1] == str(int(port)):
                if len(parts) < 5 or not parts[4].isdigit() or int(parts[4]) == 0:
                    raise ProbeError("listen-owner-pid-unavailable")
                pids.append(int(parts[4]))
    return sorted(set(pids))


def probe_port(port: int, markers: Sequence[str] = DEFAULT_EXPECT_MARKERS) -> Dict[str, Any]:
    """Read-only LISTEN-owner probe for one port.

    Never raises on inspection failures; degrades to 'unknown' reasons.
    """
    out: Dict[str, Any] = {
        "port": int(port), "verdict": "unknown", "owners": [], "errors": [],
        "probed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "expect_markers": list(markers),
    }
    try:
        pids = (_listen_owners_psutil(port) if psutil is not None
                else _listen_owners_netstat(port))
    except ProbeError as exc:
        out["errors"].append(str(exc))
        return out
    if not pids:
        out["verdict"] = "free"
        return out
    for pid in pids:
        ident = _proc_identity(pid) if psutil is not None else None
        row: Dict[str, Any] = {"pid": pid}
        if ident is None:
            row.update({"verdict": "unknown", "reason": "identity-unavailable"})
            out["owners"].append(row)
            continue
        row["name"] = ident.get("name")
        row["create_time"] = ident.get("create_time")
        if ident.get("error"):
            row.update({"verdict": "unknown", "reason": ident["error"]})
        elif not ident.get("name"):
            row.update({"verdict": "unknown", "reason": "process-name-unavailable"})
        elif ident["name"].lower() not in JAVA_PROCESS_NAMES:
            row.update({"verdict": "mismatch", "reason": "non-java-owner"})
        elif ident.get("argv") is None:
            row.update({"verdict": "unknown", "reason": "argv-unavailable"})
        else:
            res = jar_argument_matches(ident["argv"], markers,
                                       proc_cwd=ident.get("cwd"), argfile_scope=REPO_ROOT)
            row.update({
                "verdict": res["verdict"],
                "matched": res["matched"],
                "missing": res["missing"],
                "argfiles": res["argfiles"],
                "argv_tokens": len(ident["argv"]),
            })
            if res["errors"]:
                row["reason"] = ";".join(res["errors"])
        out["owners"].append(row)
    verdicts = {o["verdict"] for o in out["owners"]}
    if len(pids) != 1:
        out["reason"] = "multiple-listen-owners"
    elif verdicts == {"match"}:
        out["verdict"] = "match"
    elif verdicts == {"mismatch"}:
        out["verdict"] = "mismatch"
    return out


# --- split-exec lint (DEMO1-SPLIT-EXEC-20261018) -----------------------------

LAUNCH_TOKENS = (
    "start-process", "cmd /c", "cmd.exe /c", "gradlew", "bootrun",
    "agent_port_lease.py", "agent_run", "start-rag", "verify-rag",
    "status-rag", "run.cmd", "invoke-item",
)
URL_TOKENS = (
    "http://", "https://", "invoke-webrequest", "invoke-restmethod",
    "curl.exe", "curl ",
)


def split_lint(command: str) -> Dict[str, Any]:
    """Flag one command mixing process-start tokens with URL/healthcheck tokens."""
    norm = f" {normalize_cmd(command)} "
    launched = [t for t in LAUNCH_TOKENS if t in norm]
    urls = [t for t in URL_TOKENS if t in norm]
    ok = not (launched and urls)
    return {
        "ok": ok,
        "violations": (
            [{"rule": "DEMO1-SPLIT-EXEC-20261018",
              "reason": "process-start and URL/healthcheck in one command",
              "launch_tokens": launched, "url_tokens": urls}]
            if not ok else []
        ),
    }


def match_pid(pid: int, markers: Sequence[str]) -> Dict[str, Any]:
    ident = _proc_identity(pid)
    if ident is None:
        return {"pid": pid, "verdict": "unknown", "reason": "pid-gone-or-unavailable"}
    if ident.get("argv") is None:
        return {"pid": pid, "verdict": "unknown",
                "reason": ident.get("error", "argv-unavailable")}
    res = jar_argument_matches(ident["argv"], markers, proc_cwd=ident.get("cwd"),
                               argfile_scope=REPO_ROOT)
    res.update({"pid": pid, "name": ident.get("name"),
                "create_time": ident.get("create_time")})
    return res


# --- --check-only self check ---------------------------------------------------

def _self_check() -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []

    def rec(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    # 1) normalization collapses quoting/separator/case variants
    a = normalize_cmd('C:\\JDK\\Bin\\java.exe  "-jar"   app.jar')
    b = normalize_cmd("c:/jdk/bin/java.exe -jar app.jar")
    rec("normalize-equivalence", a == b, f"{a!r}")

    # 2) match on plain argv
    r = jar_argument_matches(["java.exe", "-jar", "C:\\demo-1\\app.jar"],
                             ["demo-1"], expand=False)
    rec("match-plain-argv", r["verdict"] == "match", str(r["verdict"]))

    # 3) markers are literal: regex metachars must not widen the match
    r = jar_argument_matches(["java.exe", "-jar", "C:\\demo-1\\app.jar"],
                             ["demo-.*"], expand=False)
    rec("marker-literal-not-regex", r["verdict"] == "mismatch", str(r["verdict"]))
    blank = jar_argument_matches(["java.exe", "-jar", "foreign.jar"], [" "], expand=False)
    rec("blank-marker-inconclusive", blank["verdict"] == "unknown"
        and blank["errors"] == ["empty-expect-marker"])
    r = jar_argument_matches(["java.exe", "-jar", "C:\\demo-1\\app(1).jar"],
                             ["demo-1"], expand=False)
    rec("cmdline-metachars-safe", r["verdict"] == "match", str(r["verdict"]))

    # 4) @argfile expansion fixes the reported false-positive shape
    import tempfile
    argdir = Path(tempfile.mkdtemp(prefix="dsx-argfile-"))
    argfile = argdir / "java.args"
    argfile.write_text(
        '-cp "C:\\AbandonWare\\demo-1\\demo-1\\src\\build\\libs\\app.jar"\n'
        "com.example.lms.Main\n", encoding="utf-8")
    argv = ["C:\\jdk\\jdk-17.0.13\\bin\\java.exe", f"@{argfile.name}"]
    r = jar_argument_matches(argv, ["demo-1"], proc_cwd=str(argdir))
    rec("argfile-expansion-match", r["verdict"] == "match"
        and str(argfile.resolve()) in r["argfiles"], str(r["verdict"]))

    # 5) unresolved argfile -> unknown, never mismatch
    r = jar_argument_matches(["java.exe", "@does-not-exist-xyz.args"],
                             ["demo-1"], proc_cwd=str(argdir))
    rec("argfile-missing-unknown", r["verdict"] == "unknown", str(r["verdict"]))
    no_cwd = jar_argument_matches(argv, ["demo-1"])
    wrong_scope = jar_argument_matches(argv, ["demo-1"], proc_cwd=str(argdir),
                                       argfile_scope=argdir / "foreign")
    sibling = jar_argument_matches(["java.exe", "-jar", f"{REPO_ROOT}-copy/app.jar"],
                                   DEFAULT_EXPECT_MARKERS, expand=False)
    rec("argfile-no-foreign-fallback", no_cwd["verdict"] == wrong_scope["verdict"] == "unknown")
    rec("checkout-sibling-mismatch", sibling["verdict"] == "mismatch")

    # 6) pid identity: same pid + different create_time is a different process
    rec("pid-reuse-defense",
        not same_process({"pid": 100, "create_time": 1.0},
                         {"pid": 100, "create_time": 2.0})
        and same_process({"pid": 100, "create_time": 1.0},
                         {"pid": 100, "create_time": 1.0})
        and not same_process({"pid": 100, "create_time": None},
                             {"pid": 100, "create_time": 1.0}))

    from unittest.mock import patch
    from types import SimpleNamespace
    hidden = SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(port=18180), pid=None)
    known = SimpleNamespace(status="LISTEN", laddr=hidden.laddr, pid=100)
    with patch(__name__ + ".psutil", SimpleNamespace(net_connections=lambda _: [hidden])):
        hidden_only = probe_port(18180)
    with patch(__name__ + ".psutil", SimpleNamespace(net_connections=lambda _: [known, hidden])), \
            patch(__name__ + "._proc_identity", return_value={
                "name": "java.exe", "argv": ["java.exe", "-jar", "demo-1/app.jar"],
            }):
        hidden_mixed = probe_port(18180, ["demo-1"])
    rec("unidentified-listener-inconclusive",
        hidden_only["verdict"] == hidden_mixed["verdict"] == "unknown")
    ipv6 = "  TCP    [::1]:18180    [::]:0    LISTENING    100\n"
    def netstat_response(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, ipv6 if "-p" not in command else "")
    with patch(__name__ + ".psutil", None), \
            patch(__name__ + ".subprocess.run", side_effect=netstat_response):
        fallback = probe_port(18180)
    rec("ipv6-netstat-listener-inconclusive", fallback["verdict"] == "unknown"
        and [row["pid"] for row in fallback["owners"]] == [100])
    with patch(__name__ + ".psutil", object()), \
            patch(__name__ + "._listen_owners_psutil", return_value=[100, 101]), \
            patch(__name__ + "._proc_identity", side_effect=[
                {"name": "java.exe", "argv": ["java.exe", "-jar", "demo-1/app.jar"]},
                {"name": "java.exe", "argv": ["java.exe", "-jar", "other/app.jar"]},
            ]):
        multiple = probe_port(18180, ["demo-1"])
    rec("multiple-owners-inconclusive", multiple["verdict"] == "unknown"
        and multiple.get("reason") == "multiple-listen-owners")
    with patch(__name__ + ".psutil", object()), \
            patch(__name__ + "._listen_owners_psutil", return_value=[100]), \
            patch(__name__ + "._proc_identity", return_value={
                "name": "node.exe", "argv": ["node.exe", f"{REPO_ROOT}/tools/app.js"],
            }):
        foreign = probe_port(18180)
    rec("non-java-owner-mismatch", foreign["verdict"] == "mismatch")

    # 7) split-exec lint: mixed launch+URL flagged; separated ok
    bad = split_lint("cmd /c gradlew.bat bootRun ; Invoke-WebRequest http://127.0.0.1:18180/chat")
    good = split_lint("Invoke-WebRequest http://127.0.0.1:18180/chat -UseBasicParsing")
    good2 = split_lint("cmd /c gradlew.bat bootRun")
    rec("split-lint-mixed-flagged", not bad["ok"], str(bad["violations"] != []))
    rec("split-lint-url-only-ok", good["ok"] and good2["ok"])

    # 8) live read-only probe of the demo-1 core port(s); inconclusive owner is
    #    a finding, not a self-check failure -- the check fails only when the
    #    probe machinery itself cannot run.
    live = []
    probe_ok = True
    for port in PROBE_PORTS_DEFAULT:
        p = probe_port(port)
        live.append({"port": port, "verdict": p["verdict"],
                     "owners": len(p["owners"]), "errors": p["errors"]})
        if p["errors"]:
            probe_ok = False
    rec("live-probe-ran", probe_ok, json.dumps(live, ensure_ascii=False))

    for c in checks:
        c.setdefault("detail", "")
    passed = sum(1 for c in checks if c["ok"])
    return {
        "ok": all(c["ok"] for c in checks),
        "passed": passed, "total": len(checks),
        "checks": checks, "live": live,
        "psutil": psutil is not None,
    }


def _emit(obj: Dict[str, Any]) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="split-exec guard + normalized read-only port-ownership probe")
    ap.add_argument("--check-only", action="store_true",
                    help="run self-check (synthetic units + live read-only probe)")
    sub = ap.add_subparsers(dest="cmd")

    p_probe = sub.add_parser("probe", help="read-only port owner probe")
    p_probe.add_argument("--port", type=int, required=True)
    p_probe.add_argument("--expect", nargs="*", default=list(DEFAULT_EXPECT_MARKERS),
                         help="literal markers; ALL must appear in owner argv")

    p_match = sub.add_parser("match", help="normalized marker match for one pid")
    p_match.add_argument("--pid", type=int, required=True)
    p_match.add_argument("--expect", nargs="*", default=list(DEFAULT_EXPECT_MARKERS))

    p_lint = sub.add_parser("lint", help="split-exec lint for one command line")
    p_lint.add_argument("command", nargs="+", help="command line text")

    args = ap.parse_args(argv)

    if args.check_only:
        res = _self_check()
        _emit(res)
        print("PASS" if res["ok"] else "FAIL")
        return 0 if res["ok"] else 1
    if args.cmd == "probe":
        res = probe_port(args.port, args.expect)
        _emit(res)
        return {"match": 0, "free": 0, "mismatch": 2}.get(res["verdict"], 3)
    if args.cmd == "match":
        res = match_pid(args.pid, args.expect)
        _emit(res)
        return {"match": 0, "mismatch": 2}.get(res["verdict"], 3)
    if args.cmd == "lint":
        res = split_lint(" ".join(args.command))
        _emit(res)
        return 0 if res["ok"] else 2
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
