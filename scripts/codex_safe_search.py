#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""codex_safe_search.py - bounded ripgrep / file-slice CLI for agents.

Why: raw ``rg`` runs fail on ACL-denied build/scratch/cache dirs (os error 5)
and can dump unbounded stdout (token explosions). This wrapper provides:

  search  rg with automatic exclusion globs, --no-messages (ACL errors are
          silent), --max-filesize and strict --max-lines/--max-bytes caps.
          rg exit 1 (zero matches) maps to exit 0. --patterns batches
          several -e patterns in one pass; --summary prints counts.
  files   bounded ``rg --files`` listing with the same exclusion globs.
  slice   numbered lines N..M of a repo-relative file inside a byte budget;
          refuses paths outside the repo and secret-like files
          (.env*, auth.json, .secrets, *.pem, *.key, keystores, id_*).

Exit codes: 0 ok / zero-match / bounded truncation, 2 usage error / rg error /
blocked path, 3 rg binary missing. Stdlib only, UTF-8 stdio safe.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]

# Spec-mandated anchored exclusions (verbatim, do not rename).
SPEC_EXCLUDE_GLOBS = (
    "!build/**",
    "!.gradle/**",
    "!node_modules/**",
    "!var/**",
    "!__patch_drop__/**",
    "!data/agent-handoff/**/scratch/**",
    "!.pytest_cache/**",
)
# Nested equivalents so the same exclusions hold for non-root search dirs.
NESTED_EXCLUDE_GLOBS = (
    "!**/build/**",
    "!**/.gradle/**",
    "!**/node_modules/**",
    "!**/var/**",
    "!**/__patch_drop__/**",
    "!**/.pytest_cache/**",
    "!**/agent-handoff/**/scratch/**",
    "!.git/**",
    "!**/.git/**",
)
# Never let secret-like file contents leak through search/files output.
SECRET_EXCLUDE_GLOBS = (
    "!.env*", "!**/.env*",
    "!auth.json", "!**/auth.json",
    "!.secrets/**", "!**/.secrets/**",
    "!*.pem", "!**/*.pem",
    "!*.key", "!**/*.key",
)
# ACL-denied dirs from 2026-11-24..25 telemetry (os error 5); see w11 audit.
ACL_EXCLUDE_GLOBS = (
    "!**/readset-*-fixtures/**", "!**/gsw-test-*", "!**/pytest-work/**",
    "!**/pytest-temp/**", "!**/pytest-red-*", "!**/batrun-*",
    "!**/_offline-*", "!docs/agent/**", "!**/docs/agent/**",
    "!**/_patch_artifacts/**", "!**/codex-autonomy/**/var/**",
)

DEFAULT_MAX_LINES = 200
HARD_MAX_LINES = 2000
DEFAULT_MAX_BYTES = 32768
HARD_MAX_BYTES = 262144
MIN_BYTES = 64
DEFAULT_TIMEOUT = 15
DEFAULT_MAX_FILESIZE = "1M"
TRUNC_MARK = "# TRUNCATED"

_SECRET_EXACT = {"auth.json", ".secrets", "credentials", "credentials.json"}
_SECRET_PREFIXES = (".env", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
                    "auth.json.", "credentials.", ".mcp.json", "rollout-")
_SECRET_SUFFIXES = (".pem", ".key", ".jks", ".keystore", ".p12", ".pfx", ".kdbx", ".keytab")
_HISTORY_DIRS = ("recovery", "sessions", "archived_sessions", "backup", "backups")
_SECRET_EXACT.update(("rollout.jsonl", "cookies.json", "tokens.json", ".netrc"))


def _clamp(value: int, lo: int, hi: int) -> int:
    return max(lo, min(int(value), hi))


def is_secret_path(rel_path: str) -> bool:
    """True when any component of a repo-relative path looks secret-like."""
    for part in rel_path.replace("\\", "/").split("/"):
        low = part.lower()
        if low in _SECRET_EXACT or low.startswith(_SECRET_PREFIXES):
            return True
        if low.endswith(_SECRET_SUFFIXES):
            return True
    return False


def resolve_repo_file(rel: str) -> tuple[Path | None, str | None]:
    """Validate a repo-relative file path for ``slice``. Returns (path, error)."""
    p = Path(rel)
    if p.is_absolute():
        return None, "absolute path not allowed; pass a repo-relative path"
    norm = os.path.normpath(rel)
    if norm == ".." or norm.startswith(".." + os.sep):
        return None, "path escapes repo root"
    full = (ROOT / norm).resolve()
    try:
        full.relative_to(ROOT)
    except ValueError:
        return None, "path escapes repo root"
    resolved = full.relative_to(ROOT)
    if (is_secret_path(norm) or is_secret_path(str(resolved))
            or any(part.lower() in _HISTORY_DIRS for part in resolved.parts)
            or (full.is_file() and full.stat().st_nlink > 1)):
        return None, "blocked secret-like path"
    return full, None


def resolve_search_dir(raw: str) -> tuple[Path | None, str | None]:
    """Resolve a search root: relative paths anchor at repo root."""
    p = Path(raw)
    full = p.resolve() if p.is_absolute() else (ROOT / p).resolve()
    if is_secret_path(str(full)) or any(part.lower() in _HISTORY_DIRS for part in full.parts):
        return None, "blocked sensitive search root"
    if not full.is_dir():
        return None, f"not a directory: {raw}"
    return full, None


def exclusion_globs(root: Path) -> list[str]:
    """Spec globs plus nested and secret variants for the given search root."""
    globs = (list(SPEC_EXCLUDE_GLOBS) + list(NESTED_EXCLUDE_GLOBS)
             + list(SECRET_EXCLUDE_GLOBS) + list(ACL_EXCLUDE_GLOBS))
    try:
        root.resolve().relative_to(ROOT / "data" / "agent-handoff")
    except ValueError:
        pass
    else:
        # Searching inside agent-handoff: every scratch dir is excluded.
        globs.append("!**/scratch/**")
    return globs


def _add_globs(cmd: list[str], root: Path, requested: list[str]) -> None:
    # rg resolves competing -g rules in order. An include must never reopen a denied path.
    cmd.append("--no-config")
    for glob in requested:
        cmd.extend(["-g", glob])
    for glob in exclusion_globs(root):
        cmd.extend(["--iglob", glob])
    patterns = [*sorted(_SECRET_EXACT), *_HISTORY_DIRS,
                *(name + "*" for name in _SECRET_PREFIXES),
                *("*" + suffix for suffix in _SECRET_SUFFIXES)]
    for pattern in patterns:
        cmd.extend(["--iglob", "!**/" + pattern])


def _rg_bin() -> str | None:
    return shutil.which("rg") or shutil.which("rg.exe")


def _fail(msg: str, code: int, json_mode: bool) -> int:
    if json_mode:
        print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    else:
        print(f"ERROR: {msg}", file=sys.stderr)
    return code


def emit(lines: list[str], truncated: str | None, json_mode: bool,
         kind: str, extra: dict | None = None) -> int:
    """Print capped output; returns process exit code 0."""
    if json_mode:
        payload = {"ok": True, "kind": kind, "lines": lines,
                   "count": len(lines), "truncated": truncated}
        if extra:
            payload.update(extra)
        print(json.dumps(payload, ensure_ascii=False))
    else:
        for line in lines:
            print(line)
        if truncated:
            print(f"{TRUNC_MARK} reason={truncated}")
    return 0


def run_rg(cmd: list[str], timeout: int, max_lines: int, max_bytes: int) -> dict:
    """Stream rg stdout and stop at the line/byte caps, then kill rg.

    Returns dict(code, lines, truncated, stderr, timeout). A timeout watchdog
    guarantees no deadlock even if rg floods stderr (mitigated by --no-messages).
    """
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
    )
    timed_out = threading.Event()

    def _kill() -> None:
        timed_out.set()
        try:
            proc.kill()
        except Exception:
            pass

    timer = threading.Timer(timeout, _kill)
    timer.daemon = True
    timer.start()
    return _drain(proc, timer, timed_out, max_lines, max_bytes)


def _drain(proc, timer, timed_out, max_lines, max_bytes) -> dict:
    lines: list[str] = []
    used = 0
    truncated = None
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            cost = len(raw.encode("utf-8", errors="replace"))
            if len(lines) >= max_lines:
                truncated = "max-lines"
                break
            if used + cost > max_bytes:
                truncated = "max-bytes"
                break
            lines.append(raw.rstrip("\r\n"))
            used += cost
        if proc.poll() is None:
            proc.kill()
    finally:
        timer.cancel()
        with contextlib.suppress(Exception):
            proc.wait(timeout=5)
        if proc.stdout is not None:
            with contextlib.suppress(Exception):
                proc.stdout.close()
    err_tail = ""
    try:
        if proc.stderr is not None:
            err_text = proc.stderr.read()
            proc.stderr.close()
            err_tail = "\n".join(err_text.splitlines()[:10])
    except Exception:
        pass
    return {
        "code": proc.returncode if proc.returncode is not None else 1,
        "lines": lines,
        "truncated": truncated,
        "stderr": err_tail,
        "timeout": timed_out.is_set(),
    }


def _rg_exit(res: dict, args: argparse.Namespace) -> int | None:
    """Non-None means the command failed and this is the exit code."""
    if res["code"] not in (0, 1) and not res["truncated"] and not res["timeout"]:
        return _fail(f"rg exited {res['code']}: {res['stderr'] or 'no stderr'}", 2, args.json)
    return None


def cmd_search(args: argparse.Namespace) -> int:
    rg = _rg_bin()
    if not rg:
        return _fail("rg binary not found on PATH", 3, args.json)
    pos1 = getattr(args, "pattern_pos", None)
    pos2 = getattr(args, "path_pos", None)
    if args.pattern:
        if pos2 is not None:
            return _fail("cannot combine --pattern with two positional args", 2, args.json)
        primary_pat = args.pattern
        implicit_path = pos1
    else:
        primary_pat = pos1
        implicit_path = pos2
    search_path = args.path if args.path is not None else (implicit_path if implicit_path is not None else ".")
    root, err = resolve_search_dir(search_path)
    if err:
        return _fail(err, 2, args.json)
    pats = ([primary_pat] if primary_pat else []) + list(args.patterns or [])
    if not pats or len(pats) > 20:
        return _fail("need --pattern or --patterns (max 20)", 2, args.json)
    if args.reuse_summary_counts and not args.summary:
        return _fail("--reuse-summary-counts requires --summary", 2, args.json)
    if args.summary:
        return _run_summary(args, rg, root, pats)
    max_lines = _clamp(args.max_lines, 1, HARD_MAX_LINES)
    max_bytes = _clamp(args.max_bytes, MIN_BYTES, HARD_MAX_BYTES)
    cmd = [
        rg, "--no-heading", "--line-number", "--color", "never",
        "--no-messages", "--max-filesize", args.max_filesize,
    ]
    if args.ignore_case:
        cmd.append("-i")
    if args.fixed_strings:
        cmd.append("-F")
    if args.context is not None:
        cmd.extend(["-C", str(max(0, args.context))])
    _add_globs(cmd, root, args.globs)
    if args.max_depth is not None:
        cmd.extend(["--max-depth", str(max(0, args.max_depth))])
    for pat in pats:
        cmd.extend(["-e", pat])
    cmd.extend(["--", str(root)])
    res = run_rg(cmd, args.timeout, max_lines, max_bytes)
    fail = _rg_exit(res, args)
    if fail is not None:
        return fail
    truncated = res["truncated"] or ("timeout" if res["timeout"] else None)
    return emit(res["lines"], truncated, args.json, "search",
                {"rgExit": res["code"], "patterns": len(pats)})


def _run_summary(args: argparse.Namespace, rg: str, root: Path,
                 pats: list[str]) -> int:
    """Per-pattern match counts via ``rg --count``; one compact row each."""
    rows, truncated = [], None
    complete_rows: dict[str, dict] = {}
    for pat in pats:
        if args.reuse_summary_counts and pat in complete_rows:
            rows.append(complete_rows[pat])
            continue
        cmd = [rg, "--count", "--color", "never", "--no-messages",
               "--max-filesize", args.max_filesize]
        if args.ignore_case:
            cmd.append("-i")
        if args.fixed_strings:
            cmd.append("-F")
        _add_globs(cmd, root, args.globs)
        if args.max_depth is not None:
            cmd.extend(["--max-depth", str(max(0, args.max_depth))])
        cmd.extend(["--", pat, str(root)])
        res = run_rg(cmd, args.timeout, HARD_MAX_LINES, HARD_MAX_BYTES)
        n = sum(int(ln.rsplit(":", 1)[-1]) for ln in res["lines"]
                if ln.rsplit(":", 1)[-1].strip().isdigit())
        row = {"pattern": pat, "count": n, "rgExit": res["code"]}
        rows.append(row)
        if (args.reuse_summary_counts and res["code"] in (0, 1)
                and not res["truncated"] and not res["timeout"]):
            complete_rows[pat] = row
        truncated = truncated or res["truncated"]
        truncated = truncated or ("timeout" if res["timeout"] else None)
    total = sum(r["count"] for r in rows)
    if args.json:
        print(json.dumps({"ok": True, "kind": "search-summary",
                          "results": rows, "total": total,
                          "truncated": truncated}, ensure_ascii=False))
    else:
        for r in rows:
            print(f"{r['count']}\t{r['pattern']}")
        print(f"total\t{total}")
        if truncated:
            print(f"{TRUNC_MARK} reason={truncated}")
    return 0


def cmd_files(args: argparse.Namespace) -> int:
    rg = _rg_bin()
    if not rg:
        return _fail("rg binary not found on PATH", 3, args.json)
    root, err = resolve_search_dir(args.path)
    if err:
        return _fail(err, 2, args.json)
    max_lines = _clamp(args.max_lines, 1, HARD_MAX_LINES)
    max_bytes = _clamp(args.max_bytes, MIN_BYTES, HARD_MAX_BYTES)
    cmd = [rg, "--files", "--color", "never", "--no-messages"]
    extra_globs = list(args.globs)
    if getattr(args, "file_pattern", None):
        fp = args.file_pattern
        neg = fp.startswith("!")
        core = fp[1:] if neg else fp
        if "/" in core or core.startswith("**"):
            pat_glob = f"!{core}" if neg else core
        else:
            pat_glob = f"!**/{core}" if neg else f"**/{core}"
        extra_globs.append(pat_glob)
    _add_globs(cmd, root, extra_globs)
    if args.max_depth is not None:
        cmd.extend(["--max-depth", str(max(0, args.max_depth))])
    cmd.append(str(root))
    res = run_rg(cmd, args.timeout, max_lines, max_bytes)
    fail = _rg_exit(res, args)
    if fail is not None:
        return fail
    truncated = res["truncated"] or ("timeout" if res["timeout"] else None)
    return emit(res["lines"], truncated, args.json, "files",
                {"rgExit": res["code"]})


def cmd_slice(args: argparse.Namespace) -> int:
    target_file = args.file or getattr(args, "file_pos", None)
    if not target_file:
        return _fail("need --file or positional file path", 2, args.json)
    full, err = resolve_repo_file(target_file)
    if err:
        return _fail(err, 2, args.json)
    assert full is not None
    if not full.is_file():
        return _fail(f"not a file: {target_file}", 2, args.json)
    max_lines = _clamp(args.max_lines, 1, HARD_MAX_LINES)
    max_bytes = _clamp(args.max_bytes, MIN_BYTES, HARD_MAX_BYTES)
    start = args.start
    if start < 1:
        return _fail("--start must be >= 1", 2, args.json)
    end = args.end if args.end is not None else start + max_lines - 1
    if end < start:
        return _fail("--end must be >= --start", 2, args.json)
    text = full.read_bytes().decode("utf-8", errors="replace")
    all_lines = text.splitlines()
    total = len(all_lines)
    out: list[str] = []
    used = 0
    truncated = None
    if start > total:
        truncated = "start-beyond-eof"
    else:
        for n in range(start, min(end, total) + 1):
            numbered = f"{n:>6}| {all_lines[n - 1]}"
            cost = len(numbered.encode("utf-8", errors="replace")) + 1
            if len(out) >= max_lines:
                truncated = "max-lines"
                break
            if used + cost > max_bytes:
                truncated = "max-bytes"
                break
            out.append(numbered)
            used += cost
    return emit(out, truncated, args.json, "slice",
                {"file": target_file, "start": start,
                 "end": min(end, total), "totalLines": total})


def _add_bounds(p: argparse.ArgumentParser, timeout: bool = True) -> None:
    p.add_argument("--max-lines", type=int, default=DEFAULT_MAX_LINES,
                   help=f"output line cap, hard max {HARD_MAX_LINES}")
    p.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES,
                   help=f"output byte cap, hard max {HARD_MAX_BYTES}")
    p.add_argument("--json", action="store_true", help="emit one JSON object")
    if timeout:
        p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT,
                       help="seconds before rg is killed")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="codex_safe_search.py", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("search", help="bounded ripgrep search")
    s.add_argument("pattern_pos", nargs="?", default=None, help="optional positional rg pattern")
    s.add_argument("path_pos", nargs="?", default=None, help="optional positional search dir")
    s.add_argument("--pattern", help="rg pattern")
    s.add_argument("--patterns", nargs="+", metavar="PAT",
                   help="batch: extra -e patterns in one pass (max 20 total)")
    s.add_argument("--summary", action="store_true",
                   help="per-pattern match counts instead of match lines")
    s.add_argument("--reuse-summary-counts", action="store_true",
                   help="reuse completed repeated counts when source and ignore rules stay fixed")
    s.add_argument("--path", default=None, help="dir; relative anchors at repo root (default: .)")
    s.add_argument("--glob", dest="globs", action="append", default=[],
                   help="extra rg -g glob (repeatable)")
    s.add_argument("--max-depth", type=int, default=None)
    s.add_argument("--context", "-C", type=int, default=None)
    s.add_argument("--ignore-case", "-i", action="store_true")
    s.add_argument("--fixed-strings", "-F", action="store_true")
    s.add_argument("--max-filesize", default=DEFAULT_MAX_FILESIZE)
    _add_bounds(s)
    s.set_defaults(func=cmd_search)

    f = sub.add_parser("files", help="bounded file listing (rg --files)")
    f.add_argument("--path", default=".")
    f.add_argument("--pattern", dest="file_pattern", default=None, help="convenience filename glob (auto-prefixed with **/)")
    f.add_argument("--glob", dest="globs", action="append", default=[])
    f.add_argument("--max-depth", type=int, default=None)
    _add_bounds(f)
    f.set_defaults(func=cmd_files)

    sl = sub.add_parser("slice", help="numbered line slice of a repo file")
    sl.add_argument("file_pos", nargs="?", default=None, help="optional positional repo-relative path")
    sl.add_argument("--file", default=None, help="repo-relative path")
    sl.add_argument("--start", type=int, default=1)
    sl.add_argument("--end", type=int, default=None)
    _add_bounds(sl, timeout=False)
    sl.set_defaults(func=cmd_slice)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
