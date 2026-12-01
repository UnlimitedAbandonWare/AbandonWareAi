#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""grok_fanout_bridge.py - Grok CLI bridge for the Antigravity multi-lane fan-out.

Purpose (w02-grok-fanout-bridge):
  Grok CLI runs fixed in C:\\Users\\nninn\\grokbot-tools\\grok-telegram\\work and never
  changes cwd. This wrapper exposes the agy fan-out (lanes A/B Devin swe-2-1-max Free promo, legacy swe-2-max preserved +
  lane S Codex SOL 6.2 ultra) through one machine-friendly command that:

    - anchors every internal path to this file's location, never to the caller cwd
      ("grok-telegram/work cwd guard"),
    - resolves --text-file / --files against an explicit allowed-root set
      (repo root + grok work dir + caller cwd) and rejects escapes and secrets,
    - forwards the launch to scripts\\agy_fanout.py and status to
      scripts\\agy_fanout.py / scripts\\agy_codex_sol.py as subprocesses so the
      dispatchers keep owning admission, dedupe and process verification,
    - emits UTF-8 JSON on request so Grok can parse results without scraping.

Subcommands:
  launch    --text "<request>" | --text-file <path> [--files a.py,b.js]
            [--only A,B,S] [--sol-sandbox read-only|workspace-write]
            [--verify-sec N] [--timeout N] [--dry-run] [--json]
  status    [job_id] [--json]          (no job_id -> SOL bridge environment status)
  self-test [--json]                   (offline checks only; spawns nothing)

Exit codes mirror agy_fanout: 0 ok, 1 error/none started, 2 partial, 4 deduped.
Stdlib only. UTF-8 safe.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
AGY_FANOUT = SCRIPTS_DIR / "agy_fanout.py"
AGY_CODEX_SOL = SCRIPTS_DIR / "agy_codex_sol.py"
GROK_WORK_DIR = Path(r"C:\Users\nninn\grokbot-tools\grok-telegram\work")
ALLOWED_INPUT_ROOTS = (GROK_WORK_DIR, REPO_ROOT)
LANES = ("A", "B", "S")
SOL_SANDBOXES = ("read-only", "workspace-write")
DEFAULT_VERIFY_SEC = 90
DEFAULT_TIMEOUT_SEC = 900
SOL_MODEL_PIN = 'DEFAULT_MODEL = "gpt-6.2-sol"'

# Same spirit as agy_fanout.DENY_RE: never accept secret material as input.
DENY_RE = re.compile(
    r"(^|[\\/])(\.env[^\\/]*|auth\.json|agents\.md|\.git)([\\/]|$)"
    r"|secret|token|credential|\.pem$|\.key$",
    re.I,
)


def decode_bytes(b: bytes) -> str:
    if b.startswith((b"\xff\xfe", b"\xfe\xff")):
        return b.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "cp949"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            pass
    return b.decode("utf-8", errors="replace")


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def input_roots(cwd: Optional[Path] = None) -> List[Path]:
    """Ordered roots a caller-supplied relative path may resolve against.

    Caller cwd first (Grok drops request files under grok-telegram/work),
    then the fixed allowed roots (grok work dir, repo root). The resolved
    target must stay inside one of these roots; anything else is a guard
    rejection.
    """
    roots: List[Path] = []
    for cand in (cwd or Path.cwd(),) + tuple(ALLOWED_INPUT_ROOTS):
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved not in roots:
            roots.append(resolved)
    return roots


def resolve_input_path(raw: str, cwd: Optional[Path] = None,
                       must_exist: bool = True) -> Tuple[Optional[Path], Optional[str]]:
    """Resolve a user-supplied file path under the cwd guard.

    Returns (resolved_path, None) or (None, reason). Rejects paths that escape
    the allowed roots and anything matching the deny pattern.
    """
    if not raw or not raw.strip():
        return None, "empty_path"
    cand = Path(raw.strip())
    resolved: Optional[Path] = None
    if cand.is_absolute():
        try:
            resolved = cand.resolve()
        except OSError:
            resolved = Path(os.path.abspath(str(cand)))
    else:
        for root in input_roots(cwd):
            probe = (root / cand)
            if _inside(probe, root):
                try:
                    pr = probe.resolve()
                except OSError:
                    pr = Path(os.path.abspath(str(probe)))
                if pr.is_file() or not must_exist:
                    resolved = pr
                    break
        if resolved is None:
            # Fall back to caller cwd even when missing so the reason is accurate.
            base = (cwd or Path.cwd())
            resolved = Path(os.path.abspath(str(base / cand)))
    if DENY_RE.search(str(resolved).replace("/", "\\")):
        return None, "path_denied"
    if not any(_inside(resolved, root) for root in input_roots(cwd)):
        return None, "path_outside_allowed_roots"
    if must_exist and not resolved.is_file():
        return None, "file_not_found"
    return resolved, None


def _exists_guard(p: Path) -> bool:
    try:
        return p.exists()
    except OSError:
        return False


def normalize_repo_files(files_csv: str,
                         cwd: Optional[Path] = None) -> Tuple[Optional[List[str]], Optional[str]]:
    """Validate a comma-separated --files list to repo-relative posix paths."""
    files: List[str] = []
    for item in (files_csv or "").split(","):
        item = item.strip().replace("\\", "/")
        if not item:
            continue
        cand = Path(item)
        if cand.is_absolute():
            target = cand.resolve()
            if not _inside(target, REPO_ROOT):
                return None, "file_outside_repo"
        else:
            target, err = resolve_input_path(item, cwd=cwd, must_exist=True)
            if err == "file_not_found":
                # Repo-relative name that does not exist yet is still a scope
                # violation for lane B; keep agy_fanout semantics (is_file required).
                return None, "file_not_found"
            if err:
                return None, err
            if not _inside(target, REPO_ROOT):
                return None, "file_outside_repo"
        rel = target.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
        if DENY_RE.search(rel):
            return None, "file_scope_invalid"
        files.append(rel)
    return sorted(set(files)), None


def cwd_guard_report(cwd: Optional[Path] = None) -> Dict[str, Any]:
    cur = (cwd or Path.cwd())
    try:
        cur = cur.resolve()
    except OSError:
        pass
    return {
        "cwd": str(cur),
        "cwdIsGrokWork": _inside(cur, GROK_WORK_DIR),
        "cwdIsRepo": _inside(cur, REPO_ROOT),
        "anchoredTo": "script",
        "repoRoot": str(REPO_ROOT),
        "grokWorkDir": str(GROK_WORK_DIR),
        "allowedRoots": [str(r) for r in input_roots(cwd)],
        "repoRootOk": REPO_ROOT.is_dir() and AGY_FANOUT.is_file() and AGY_CODEX_SOL.is_file(),
    }


def _run_tool(script: Path, argv: List[str], timeout_sec: int) -> Dict[str, Any]:
    """Invoke a wrapped script as a subprocess anchored to REPO_ROOT.

    Tests patch this function so no live process is ever spawned from the
    unit suite; self-test never calls it.
    """
    cmd = [sys.executable, "-B", str(script)] + list(argv)
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            capture_output=True,
            timeout=timeout_sec,
            stdin=subprocess.DEVNULL,
        )
        return {
            "returncode": proc.returncode,
            "stdout": decode_bytes(proc.stdout or b""),
            "stderr": decode_bytes(proc.stderr or b""),
            "timedOut": False,
            "cmd": cmd,
        }
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, bytes) else (exc.stdout or "").encode("utf-8", "replace")
        return {
            "returncode": None,
            "stdout": decode_bytes(out or b""),
            "stderr": "timeout_after_%ds" % timeout_sec,
            "timedOut": True,
            "cmd": cmd,
        }
    except OSError as exc:
        return {
            "returncode": None,
            "stdout": "",
            "stderr": "%s: %s" % (type(exc).__name__, exc),
            "timedOut": False,
            "cmd": cmd,
        }


# ------------------------------------------------------------------ parsing
_LANE_LINE = re.compile(
    r"^(STARTED|FAILED|DRYRUN|PENDING|DISPATCHING|UNCONFIRMED|BLOCKED|DELIVERY_UNKNOWN|CPU_WAIT)"
    r"\s+lane=(\S+)\s+kind=(\S+)\s*(.*)$"
)
_SUMMARY = re.compile(r"^SUMMARY\s+job=(\S+)\s+started=(\d+)/(\d+)")
_JOB_LINE = re.compile(r"^\[agy_fanout\]\s+job=(\S+)\s+lanes=(\S*)\s+fileCount=(\d+)\s+dryRun=(\S+)")
_DEDUPED = re.compile(r"^DEDUPED\b.*?job=(\S+)")


def parse_kv_pairs(text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for m in re.finditer(r"(\w+)=([^\s]+)", text or ""):
        out[m.group(1)] = m.group(2)
    return out


def parse_launch_output(text: str) -> Dict[str, Any]:
    lanes: List[Dict[str, Any]] = []
    job = None
    deduped = None
    summary = None
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        m = _JOB_LINE.match(line)
        if m:
            job = m.group(1)
            continue
        m = _DEDUPED.match(line)
        if m:
            deduped = m.group(1)
            job = job or deduped
            continue
        m = _LANE_LINE.match(line)
        if m:
            kv = parse_kv_pairs(m.group(4))
            lanes.append({
                "lane": m.group(2),
                "state": m.group(1),
                "kind": m.group(3),
                "reason": kv.get("reason"),
                "runDir": kv.get("runDir"),
                "pid": kv.get("pid"),
            })
            continue
        m = _SUMMARY.match(line)
        if m:
            job = m.group(1)
            summary = {"job": m.group(1), "started": int(m.group(2)), "total": int(m.group(3))}
    return {"job": job, "deduped": deduped, "lanes": lanes, "summary": summary}


def parse_status_output(text: str) -> List[Dict[str, Any]]:
    lanes: List[Dict[str, Any]] = []
    for line in (text or "").splitlines():
        line = line.strip()
        m = re.match(r"^lane=(\S+)\s+(devin|codex)\s+(.*)$", line)
        if m:
            entry = {"lane": m.group(1), "kind": m.group(2)}
            entry.update(parse_kv_pairs(m.group(3)))
            lanes.append(entry)
            continue
        m = re.match(r"^lane=(\S+)\s+(.*)$", line)
        if m:
            entry = {"lane": m.group(1)}
            entry.update(parse_kv_pairs(m.group(2)))
            lanes.append(entry)
    return lanes


# ------------------------------------------------------------------ emit
def emit(payload: Dict[str, Any], lines: List[str], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        for line in lines:
            print(line)


def fail(reason: str, as_json: bool, extra: Optional[Dict[str, Any]] = None) -> int:
    payload = {"ok": False, "reason": reason, "guard": cwd_guard_report()}
    if extra:
        payload.update(extra)
    emit(payload, ["FAILED reason=%s" % reason], as_json)
    return 1


# ------------------------------------------------------------------ commands
def cmd_launch(args: argparse.Namespace) -> int:
    argv: List[str] = ["launch"]
    if args.text is not None:
        if not args.text.strip():
            return fail("empty_request", args.json)
        argv += ["--text", args.text]
    else:
        path, err = resolve_input_path(args.text_file, must_exist=True)
        if err:
            return fail("text_file_%s" % err, args.json, {"input": args.text_file})
        argv += ["--text-file", str(path)]

    files, ferr = normalize_repo_files(args.files or "")
    if ferr:
        return fail("files_%s" % ferr, args.json, {"input": args.files})
    argv += ["--files", ",".join(files or [])]

    only = {p.strip().upper() for p in (args.only or "").split(",") if p.strip()}
    if not only or not only.issubset(set(LANES)):
        return fail("only_invalid", args.json, {"input": args.only})
    argv += ["--only", ",".join(sorted(only, key=LANES.index))]

    if args.sol_sandbox not in SOL_SANDBOXES:
        return fail("sol_sandbox_invalid", args.json, {"input": args.sol_sandbox})
    argv += ["--sol-sandbox", args.sol_sandbox]

    if args.verify_sec < 20:
        return fail("verify_sec_below_20", args.json)
    argv += ["--verify-sec", str(args.verify_sec)]
    if args.dry_run:
        argv.append("--dry-run")

    result = _run_tool(AGY_FANOUT, argv, args.timeout)
    out_lines = [l for l in result["stdout"].splitlines() if l.strip()]
    parsed = parse_launch_output(result["stdout"])
    rc = result["returncode"]
    summary = parsed.get("summary") or {}
    payload = {
        "ok": rc == 0,
        "command": "launch",
        "exitCode": rc,
        "timedOut": result["timedOut"],
        "dryRun": bool(args.dry_run),
        "job": parsed.get("job"),
        "deduped": parsed.get("deduped"),
        "started": summary.get("started"),
        "total": summary.get("total"),
        "lanes": parsed.get("lanes") or [],
        "files": files or [],
        "stderr": result["stderr"].strip() or None,
        "raw": out_lines,
        "guard": cwd_guard_report(),
    }
    if parsed.get("job") and rc == 0:
        payload["statusCommand"] = "python -B scripts/grok_fanout_bridge.py status %s" % parsed["job"]
    emit(payload, out_lines or [result["stderr"].strip() or "FAILED reason=no_output"], args.json)
    if result["timedOut"]:
        return 1
    return rc if isinstance(rc, int) else 1


def cmd_status(args: argparse.Namespace) -> int:
    if args.job:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", args.job):
            return fail("invalid_job_id", args.json, {"input": args.job})
        result = _run_tool(AGY_FANOUT, ["status", args.job], min(args.timeout, 300))
        kind = "fanout-job"
    else:
        result = _run_tool(AGY_CODEX_SOL, ["status"], min(args.timeout, 120))
        kind = "sol-environment"
    out_lines = [l for l in result["stdout"].splitlines() if l.strip()]
    rc = result["returncode"]
    payload = {
        "ok": rc == 0,
        "command": "status",
        "kind": kind,
        "exitCode": rc,
        "timedOut": result["timedOut"],
        "job": args.job,
        "lanes": parse_status_output(result["stdout"]) if kind == "fanout-job" else [],
        "raw": out_lines,
        "stderr": result["stderr"].strip() or None,
        "guard": cwd_guard_report(),
    }
    emit(payload, out_lines or [result["stderr"].strip() or "FAILED reason=no_output"], args.json)
    return rc if isinstance(rc, int) else 1


def _compile_check(path: Path) -> Tuple[bool, str]:
    try:
        compile(path.read_text(encoding="utf-8"), str(path), "exec")
        return True, "compiles"
    except (OSError, SyntaxError) as exc:
        return False, "%s: %s" % (type(exc).__name__, exc)


def self_test_report() -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    ok, detail = _compile_check(AGY_FANOUT)
    add("agy_fanout_compiles", ok and AGY_FANOUT.is_file(), "%s (%s)" % (detail, AGY_FANOUT))
    ok, detail = _compile_check(AGY_CODEX_SOL)
    add("agy_codex_sol_compiles", ok and AGY_CODEX_SOL.is_file(), "%s (%s)" % (detail, AGY_CODEX_SOL))
    try:
        src = AGY_CODEX_SOL.read_text(encoding="utf-8")
        add("sol_model_pin", SOL_MODEL_PIN in src, SOL_MODEL_PIN)
    except OSError as exc:
        add("sol_model_pin", False, str(exc))

    guard = cwd_guard_report()
    add("cwd_guard_repo_anchor", guard["repoRootOk"], json.dumps(guard, ensure_ascii=False))
    probe, perr = resolve_input_path("synthetic-selftest-req.txt",
                                   cwd=GROK_WORK_DIR, must_exist=False)
    add("cwd_guard_grok_work_resolve",
        probe is not None and _inside(probe, GROK_WORK_DIR),
        "resolved=%s err=%s" % (probe, perr))
    esc, eerr = resolve_input_path("..\\..\\escape.txt", cwd=GROK_WORK_DIR, must_exist=False)
    add("cwd_guard_escape_rejected", esc is None and eerr == "path_outside_allowed_roots",
        "err=%s" % eerr)
    add("deny_list_blocks_secrets",
        bool(DENY_RE.search("x\\.env")) and bool(DENY_RE.search("a/auth.json"))
        and bool(DENY_RE.search("k\\secret.pem")) and bool(DENY_RE.search("t\\token")),
        "DENY_RE")
    add("deny_list_allows_normal", not DENY_RE.search("scripts/grok_fanout_bridge.py"), "scripts/grok_fanout_bridge.py")

    try:
        parser = build_parser()
        names = set()
        for act in parser._actions:  # noqa: SLF001
            if isinstance(act, argparse._SubParsersAction):  # noqa: SLF001
                names = set(act.choices.keys())
        add("subcommands_present", {"launch", "status", "self-test"}.issubset(names),
            ",".join(sorted(names)))
    except Exception as exc:
        add("subcommands_present", False, "%s: %s" % (type(exc).__name__, exc))

    add("self_test_offline", True, "no subprocess or network calls in self-test")
    return {
        "ok": all(c["ok"] for c in checks),
        "command": "self-test",
        "checks": checks,
        "guard": guard,
        "wrapped": {"agy_fanout": str(AGY_FANOUT), "agy_codex_sol": str(AGY_CODEX_SOL)},
    }


def cmd_self_test(args: argparse.Namespace) -> int:
    report = self_test_report()
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print("grok_fanout_bridge self-test: %s" % ("OK" if report["ok"] else "FAIL"))
        for c in report["checks"]:
            print("  [%s] %s %s" % ("ok" if c["ok"] else "FAIL", c["name"], c["detail"]))
        print("  cwd=%s repo=%s" % (report["guard"]["cwd"], report["guard"]["repoRoot"]))
    return 0 if report["ok"] else 1


# ------------------------------------------------------------------ main
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Grok CLI bridge to the Antigravity Devin+SOL6.2 fan-out "
                    "(wraps scripts/agy_fanout.py and scripts/agy_codex_sol.py).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="subcommand", required=True)

    l = sub.add_parser("launch", help="Launch lanes A/B (Devin) + S (SOL 6.2) via agy_fanout")
    g = l.add_mutually_exclusive_group(required=True)
    g.add_argument("--text", help="Request text")
    g.add_argument("--text-file", help="Path to request file (cwd/repo/grok-work anchored)")
    l.add_argument("--files", default="", help="Comma-separated repo-relative files for lane B")
    l.add_argument("--only", default="A,B,S", help="Lane subset, e.g. A,S")
    l.add_argument("--sol-sandbox", default="read-only", choices=SOL_SANDBOXES)
    l.add_argument("--verify-sec", type=int, default=DEFAULT_VERIFY_SEC)
    l.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC,
                   help="Subprocess timeout in seconds")
    l.add_argument("--dry-run", action="store_true", help="Dispatcher preview; nothing persistent")
    l.add_argument("--json", action="store_true", help="Emit one JSON object")

    s = sub.add_parser("status", help="Fan-out job status, or SOL bridge status without a job id")
    s.add_argument("job", nargs="?", help="agy-fanout job id")
    s.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC)
    s.add_argument("--json", action="store_true")

    t = sub.add_parser("self-test", help="Offline self-checks (spawns nothing)")
    t.add_argument("--json", action="store_true")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.subcommand == "launch":
        return cmd_launch(args)
    if args.subcommand == "status":
        return cmd_status(args)
    if args.subcommand == "self-test":
        return cmd_self_test(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
