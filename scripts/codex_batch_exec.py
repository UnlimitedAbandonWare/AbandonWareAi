#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Batch multi-file slice/exists/hash inspection for Codex Desktop (1 call instead of N).

Replaces sequential Get-Content / Test-Path / Get-FileHash loops in Code-Mode
with one bounded, secret-safe JSON or compact output call. Also batches
allowlisted read-only repo tools via --run-tool (in-process with captured
stdout/stderr, CREATE_NO_WINDOW subprocess fallback) and optional --trace-out
NDJSON records.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone

if __package__:
    from .codex_git_inspect import run_owned_capture
else:
    from codex_git_inspect import run_owned_capture

ROOT = Path(__file__).resolve().parents[1]
HARD_MAX_BYTES = 32768
DEFAULT_MAX_BYTES = 14000
MAX_SLICES = 24
MAX_PATHS = 100
MAX_RUN_TOOLS = 8
TOOL_OUTPUT_MAX_BYTES = 4096
TOOL_STDERR_MAX_BYTES = 1024
TOOL_META_RESERVE_BYTES = 384
TOOL_CAPTURE_CHARS = 1 << 16
TOOL_FALLBACK_TIMEOUT_SEC = 120
SECRET_RE = re.compile(
    r"(?i)(?:^|/)(\.env(?:\.|$)|\.secrets(?:/|$)|secrets?(?:/|$)|"
    r"auth\.json$|credentials?\.json$|id_rsa(?:\.pub)?$|id_ed25519(?:\.pub)?$|"
    r"[^/]*\.(?:pem|key|p12|pfx|jks|keystore)$)"
)


def is_secret_path(rel_or_name: str) -> bool:
    norm = str(rel_or_name or "").replace("\\", "/").strip("/")
    return bool(SECRET_RE.search(norm))


def _resolve_under_root(raw: str, root: Path) -> tuple[Path | None, str | None, str | None]:
    text = str(raw or "").strip()
    if not text:
        return None, None, "empty-path"
    cand = Path(text)
    full = (cand if cand.is_absolute() else (root / cand)).resolve()
    base = root.resolve()
    try:
        rel = full.relative_to(base).as_posix()
    except ValueError:
        return None, None, "outside-root"
    if is_secret_path(rel):
        return None, rel, "blocked-secret-path"
    return full, rel, None


def _parse_slice_spec(raw: str) -> tuple[str, int, int | None]:
    # Support Windows drive prefixes if ever passed, splitting last two ':' numeric parts
    m = re.match(r"^(.*?):(\d+)(?::(\d+))?$", str(raw or "").strip())
    if not m:
        raise ValueError(f"invalid --slice format (want path:start[:end]): {raw}")
    path = m.group(1)
    start = int(m.group(2))
    end = int(m.group(3)) if m.group(3) is not None else None
    if start < 1 or (end is not None and end < start):
        raise ValueError(f"invalid slice line bounds: {raw}")
    return path, start, end


def _file_version(path: Path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _slice_lines(path: Path, snapshots):
    # Only share a stable file inside this invocation. Recheck every resolved path.
    if snapshots is None:
        return path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    version = _file_version(path)
    cached = snapshots.get(path)
    if cached and cached[0] == version:
        return cached[1]
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    if version[2] <= 8 * 1024 * 1024 and version == _file_version(path):
        if len(snapshots) >= 4:
            snapshots.pop(next(iter(snapshots)))
        snapshots[path] = (version, lines)
    return lines


def read_slice_entry(spec: str, root: Path, remaining_bytes: int, snapshots=None) -> dict:
    try:
        raw_path, start, end = _parse_slice_spec(spec)
    except ValueError as exc:
        return {"spec": spec, "ok": False, "error": str(exc), "lines": []}
    full, rel, err = _resolve_under_root(raw_path, root)
    if err or full is None:
        return {"path": rel or raw_path, "ok": False, "error": err or "invalid", "lines": []}
    if not full.is_file():
        return {"path": rel, "ok": False, "error": "not-a-file", "lines": []}
    try:
        all_lines = _slice_lines(full, snapshots)
    except OSError:
        return {"path": rel, "ok": False, "error": "read-failed", "lines": []}
    total = len(all_lines)
    stop = min(end if end is not None else start + 79, total)
    lines: list[str] = []
    used = 0
    truncated = "start-beyond-eof" if start > total else None
    if not truncated:
        for ln_no in range(start, stop + 1):
            row = f"{ln_no:>5}| {all_lines[ln_no - 1]}"
            cost = len(row.encode("utf-8", errors="replace")) + 1
            if used + cost > remaining_bytes:
                truncated = "max-bytes"
                break
            lines.append(row)
            used += cost
    return {
        "path": rel, "ok": True, "start": start, "end": stop,
        "totalLines": total, "truncated": truncated, "lines": lines, "bytes": used,
    }


def cmd_exists(paths: list[str], root: Path) -> list[dict]:
    rows = []
    for raw in paths[:MAX_PATHS]:
        full, rel, err = _resolve_under_root(raw, root)
        if err or full is None:
            rows.append({"path": rel or raw, "ok": False, "exists": False, "error": err})
            continue
        if not full.exists():
            rows.append({"path": rel, "ok": True, "exists": False, "kind": "missing"})
        elif full.is_dir():
            rows.append({"path": rel, "ok": True, "exists": True, "kind": "dir"})
        else:
            st = full.stat()
            rows.append({"path": rel, "ok": True, "exists": True, "kind": "file", "bytes": st.st_size})
    return rows


def cmd_hashes(paths: list[str], root: Path) -> list[dict]:
    rows = []
    for raw in paths[:MAX_PATHS]:
        full, rel, err = _resolve_under_root(raw, root)
        if err or full is None:
            rows.append({"path": rel or raw, "ok": False, "error": err})
            continue
        if not full.is_file():
            rows.append({"path": rel, "ok": False, "error": "not-a-file"})
            continue
        data = full.read_bytes()
        rows.append({
            "path": rel, "ok": True, "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    return rows


# Allowlisted read-only repo tools runnable via --run-tool. "argv" is the safe
# default used when the spec carries no args ({root} is templated); "deny"
# lists argv tokens that would make the tool mutate state. argv=None means the
# tool cannot run usefully without explicit args (e.g. vibe_test_sieve needs a
# command) - bare --run-tool <name> then reports tool-args-required.
RUN_TOOL_ALLOWLIST = {
    "vibe_cockpit": {
        "script": "vibe_cockpit.py",
        "argv": ["--json", "--root", "{root}"],
        "deny": (),
    },
    "codex_context_status": {
        "script": "codex_context_status.py",
        "argv": ["status", "--latest", "--concise"],
        "deny": (),
    },
    "checkpoint_doctor": {
        "script": "checkpoint_doctor.py",
        "argv": ["--latest", "--root", "{root}"],
        "deny": ("--write-contract",),
    },
    "doc_tier_check": {
        "script": "doc_tier_check.py",
        "argv": ["--root", "{root}", "--max", "20"],
        "deny": ("--json",),
    },
    "vibe_test_sieve": {
        "script": "vibe_test_sieve.py",
        "argv": None,
        "deny": (),
    },
    "agents_md_budget": {
        "script": "agents_md_budget.py",
        "argv": ["check", "--json"],
        "deny": ("split", "restore", "--apply"),
    },
}


class _TailStringIO(io.StringIO):
    """StringIO that keeps only the last `cap` chars once written size doubles it."""

    def __init__(self, cap: int = TOOL_CAPTURE_CHARS) -> None:
        super().__init__()
        self._cap = cap
        self._written = 0
        self.truncated = False

    def write(self, s: str) -> int:
        n = super().write(s)
        self._written += n
        if self._written > self._cap * 2:
            keep = self.getvalue()[-self._cap:]
            super().seek(0)
            super().truncate(0)
            super().write(keep)
            self._written = len(keep)
            self.truncated = True
        return n


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_run_tool_spec(spec: str) -> tuple[str, list[str]]:
    try:
        parts = shlex.split(str(spec or ""), posix=True)
    except ValueError:
        parts = str(spec or "").split()
    return (parts[0] if parts else "", parts[1:])


def _argv_denied(deny: tuple[str, ...], argv: list[str]) -> str | None:
    for tok in argv:
        for d in deny:
            if tok == d or tok.startswith(d + "="):
                return d
    return None


def _tail_bytes(text: str, cap: int) -> tuple[str, bool]:
    raw = (text or "").encode("utf-8", errors="replace")
    if cap <= 0:
        return "", bool(raw)
    if len(raw) <= cap:
        return raw.decode("utf-8", errors="replace"), False
    return raw[-cap:].decode("utf-8", errors="ignore"), True


def _exec_result(exit_code, duration_ms, error_message, mode, stdout, stderr,
                 stdout_truncated=False, stderr_truncated=False, infra_failed=False):
    return {
        "exitCode": exit_code, "durationMs": duration_ms,
        "errorMessage": error_message, "mode": mode,
        "stdout": stdout or "", "stderr": stderr or "",
        "stdoutTruncated": stdout_truncated, "stderrTruncated": stderr_truncated,
        "infraFailed": infra_failed,
    }


def _run_tool_in_process(script: Path, argv: list[str], root: Path) -> dict:
    """Run the tool script in-process (runpy as __main__) with captured stdio."""
    out_buf = _TailStringIO()
    err_buf = _TailStringIO()
    old_argv = sys.argv
    old_path = list(sys.path)
    old_cwd = os.getcwd()
    script_dir = str(script.parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    sys.argv = [str(script)] + [str(a) for a in argv]
    exit_code = 0
    error_message = None
    infra_failed = False
    started = time.monotonic()
    try:
        os.chdir(str(root))
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            runpy.run_path(str(script), run_name="__main__")
    except SystemExit as exc:
        code = exc.code
        if code is None:
            exit_code = 0
        elif isinstance(code, int):
            exit_code = code
        else:
            exit_code = 1
            error_message = str(code)[:200]
    except Exception as exc:
        exit_code = 1
        error_message = ("%s: %s" % (type(exc).__name__, exc))[:300]
        infra_failed = True
    finally:
        sys.argv = old_argv
        sys.path[:] = old_path
        try:
            os.chdir(old_cwd)
        except OSError:
            pass
    return _exec_result(
        exit_code, round((time.monotonic() - started) * 1000, 1),
        error_message, "in-process", out_buf.getvalue(), err_buf.getvalue(),
        out_buf.truncated, err_buf.truncated, infra_failed)


def _run_tool_subprocess(script: Path, argv: list[str], root: Path) -> dict:
    """CREATE_NO_WINDOW subprocess fallback for tools that fail in-process."""
    cmd = [sys.executable, "-B", str(script)] + [str(a) for a in argv]
    started = time.monotonic()
    try:
        proc = run_owned_capture(cmd, timeout=TOOL_FALLBACK_TIMEOUT_SEC, cwd=str(root))
        return _exec_result(proc.returncode,
                            round((time.monotonic() - started) * 1000, 1),
                            None, "subprocess", proc.stdout.decode("utf-8-sig", "replace"),
                            proc.stderr.decode("utf-8-sig", "replace"))
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        err = exc.stderr or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8-sig", "replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8-sig", "replace")
        return _exec_result(None,
                            round((time.monotonic() - started) * 1000, 1),
                            "timeout-%ss" % TOOL_FALLBACK_TIMEOUT_SEC,
                            "subprocess", out, err, infra_failed=True)
    except OSError as exc:
        return _exec_result(None,
                            round((time.monotonic() - started) * 1000, 1),
                            "spawn-failed: %s: %s" % (type(exc).__name__, exc),
                            "subprocess", "", "", infra_failed=True)


def _run_tool_record(spec: str, index: int, batch_id: str, root: Path,
                     budget_left: int) -> dict:
    """Validate + execute one --run-tool spec; returns the payload record."""
    name, user_argv = _parse_run_tool_spec(spec)
    rec = {
        "tool": name or str(spec or "")[:80], "ok": False, "exitCode": None,
        "durationMs": 0.0, "errorMessage": None,
        "traceId": "%s-t%02d" % (batch_id, index), "mode": None, "argv": [],
        "stdout": "", "stderr": "", "stdoutTruncated": False,
        "stderrTruncated": False,
    }
    entry = RUN_TOOL_ALLOWLIST.get(name)
    if entry is None:
        rec["errorMessage"] = "tool-not-allowlisted"
        return rec
    if user_argv:
        tool_argv = user_argv
    elif entry["argv"] is None:
        rec["errorMessage"] = "tool-args-required"
        return rec
    else:
        tool_argv = [str(a).replace("{root}", str(root)) for a in entry["argv"]]
    rec["argv"] = tool_argv
    denied = _argv_denied(tuple(entry["deny"]), tool_argv)
    if denied is not None:
        rec["errorMessage"] = "denied-argv:%s" % denied
        return rec
    script = (root / "scripts" / entry["script"]).resolve()
    if not script.is_file():
        rec["errorMessage"] = "tool-script-missing"
        return rec
    res = _run_tool_in_process(script, tool_argv, root)
    if res["infraFailed"]:
        inproc_error = res["errorMessage"]
        sub = _run_tool_subprocess(script, tool_argv, root)
        if sub["infraFailed"] and inproc_error:
            sub["errorMessage"] = "%s (in-process: %s)" % (
                sub["errorMessage"] or "spawn-failed", inproc_error)
        elif not sub["infraFailed"]:
            sub["inProcessError"] = inproc_error
        res = sub
    rec["mode"] = res["mode"]
    rec["exitCode"] = res["exitCode"]
    rec["durationMs"] = res["durationMs"]
    rec["errorMessage"] = res["errorMessage"]
    if res.get("inProcessError"):
        rec["inProcessError"] = res["inProcessError"]
    avail = max(0, budget_left - TOOL_META_RESERVE_BYTES)
    out_cap = min(TOOL_OUTPUT_MAX_BYTES, max(0, avail - TOOL_STDERR_MAX_BYTES))
    out_text, out_trunc = _tail_bytes(res["stdout"], out_cap)
    out_bytes = len(out_text.encode("utf-8", "replace"))
    err_cap = min(TOOL_STDERR_MAX_BYTES, max(0, avail - out_bytes))
    err_text, err_trunc = _tail_bytes(res["stderr"], err_cap)
    rec["stdout"] = out_text
    rec["stderr"] = err_text
    rec["stdoutTruncated"] = out_trunc or bool(res.get("stdoutTruncated"))
    rec["stderrTruncated"] = err_trunc or bool(res.get("stderrTruncated"))
    rec["ok"] = rec["exitCode"] == 0 and rec["errorMessage"] is None
    return rec


def _trace_record(rec: dict, root: Path) -> dict:
    return {
        "ts": _utc_now_iso(), "event": "tool", "traceId": rec.get("traceId"),
        "tool": rec.get("tool"), "argv": rec.get("argv") or [],
        "exitCode": rec.get("exitCode"), "durationMs": rec.get("durationMs"),
        "errorMessage": rec.get("errorMessage"), "ok": bool(rec.get("ok")),
        "mode": rec.get("mode"), "root": str(root),
        "stdoutBytes": len((rec.get("stdout") or "").encode("utf-8", "replace")),
        "stderrBytes": len((rec.get("stderr") or "").encode("utf-8", "replace")),
    }


def _write_trace_ndjson(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _finalize_trace(trace_path: Path | None, records: list[dict],
                    payload: dict, root: Path, batch_id: str | None,
                    ops: list[str]) -> None:
    if trace_path is None:
        return
    lines = list(records)
    if not lines:
        lines.append({
            "ts": _utc_now_iso(), "event": "batch", "traceId": batch_id,
            "root": str(root), "ok": bool(payload.get("ok")), "ops": ops,
        })
    try:
        _write_trace_ndjson(trace_path, lines)
        payload["trace"] = {"ok": True, "path": str(trace_path),
                            "records": len(lines)}
    except OSError as exc:
        payload["trace"] = {"ok": False, "path": str(trace_path),
                            "error": "%s: %s" % (type(exc).__name__, exc)}


def _load_slice_specs(args: argparse.Namespace) -> list[str]:
    specs = list(args.slice or [])
    if args.slices_json:
        raw = Path(args.slices_json).read_text(encoding="utf-8-sig")
        loaded = json.loads(raw)
        if isinstance(loaded, list):
            for item in loaded:
                if isinstance(item, str):
                    specs.append(item)
                elif isinstance(item, dict) and "path" in item:
                    st = int(item.get("start") or 1)
                    en = item.get("end")
                    specs.append(f"{item['path']}:{st}:{en}" if en else f"{item['path']}:{st}")
    return specs[:MAX_SLICES]


def _render_compact(payload: dict) -> str:
    out: list[str] = []
    for item in payload.get("slices") or []:
        if not item.get("ok"):
            out.append(f"ERR {item.get('path') or item.get('spec')}: {item.get('error')}")
            continue
        out.append(f"=== {item['path']}:{item['start']}-{item['end']} (total={item['totalLines']}) ===")
        out.extend(item["lines"])
        if item.get("truncated"):
            out.append(f"[TRUNCATED reason={item['truncated']}]")
    for item in payload.get("exists") or []:
        out.append(f"{'OK' if item.get('exists') else 'MISS'}\t{item.get('kind', item.get('error'))}\t{item.get('path')}")
    for item in payload.get("hashes") or []:
        val = item.get("sha256", "")[:16] if item.get("ok") else item.get("error")
        out.append(f"{'OK' if item.get('ok') else 'ERR'}\t{item.get('path')}\t{val}")
    for item in payload.get("tools") or []:
        status = "OK" if item.get("ok") else "ERR"
        err = item.get("errorMessage") or ""
        out.append("%s\ttool\t%s\texit=%s\t%sms\t%s\t%s" % (
            status, item.get("tool"), item.get("exitCode"),
            item.get("durationMs"), item.get("traceId") or "-",
            err or item.get("mode") or ""))
        if item.get("argv"):
            out.append("  argv: " + " ".join(str(a) for a in item["argv"]))
        if item.get("stdout"):
            out.append(item["stdout"].rstrip("\n"))
        if item.get("stderr"):
            for ln in item["stderr"].splitlines():
                out.append("  stderr| " + ln)
        for flag in ("stdoutTruncated", "stderrTruncated"):
            if item.get(flag):
                out.append("  [%s]" % flag)
    if payload.get("trace"):
        tr = payload["trace"]
        out.append("TRACE\t%s\trecords=%s" % (
            "OK" if tr.get("ok") else "ERR", tr.get("records", tr.get("error"))))
    return "\n".join(out)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="codex_batch_exec.py", description=__doc__.splitlines()[0])
    p.add_argument("--root", default=str(ROOT), help="repo root")
    p.add_argument("--slice", action="append", default=[], metavar="PATH:START[:END]")
    p.add_argument("--slices-json", help="JSON file of slice specs")
    p.add_argument("--exists", nargs="+", metavar="PATH", help="batch path existence/kind checks")
    p.add_argument("--hashes", nargs="+", metavar="PATH", help="batch SHA-256 + byte checks")
    p.add_argument("--run-tool", action="append", default=[], metavar="SPEC",
                   help="run an allowlisted read-only repo tool in-process "
                        "(repeatable, max %d); SPEC is a tool name plus optional "
                        "args, e.g. --run-tool \"doc_tier_check --max 20\"" % MAX_RUN_TOOLS)
    p.add_argument("--trace-out", metavar="PATH",
                   help="append NDJSON trace records for --run-tool runs")
    p.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    p.add_argument("--compact", action="store_true", help="dense plain text instead of JSON")
    return p


def _reconfigure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    _reconfigure_stdio()
    args = build_parser().parse_args(argv)
    root = Path(args.root).resolve()
    budget = max(512, min(HARD_MAX_BYTES, int(args.max_bytes)))

    tool_specs = list(args.run_tool or [])
    if len(tool_specs) > MAX_RUN_TOOLS:
        print(json.dumps({"ok": False, "error": "too-many-run-tools",
                          "max": MAX_RUN_TOOLS, "requested": len(tool_specs)},
                         ensure_ascii=False))
        return 2

    trace_path = None
    if args.trace_out:
        tp = Path(args.trace_out)
        if not tp.is_absolute():
            tp = root / tp
        tp = tp.resolve()
        if is_secret_path(str(tp)):
            print(json.dumps({"ok": False, "error": "blocked-secret-path",
                              "path": str(tp)}, ensure_ascii=False))
            return 2
        trace_path = tp

    batch_id = None
    if tool_specs or trace_path is not None:
        batch_id = "cbx-%s-%d" % (
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"), os.getpid())

    slices: list[dict] = []
    used = 0
    specs = _load_slice_specs(args)
    snapshots = {} if len(specs) > 1 else None
    for spec in specs:
        rem = max(0, budget - used)
        if rem < 64:
            slices.append({"spec": spec, "ok": False, "error": "batch-byte-budget-exhausted", "lines": []})
            break
        row = read_slice_entry(spec, root, rem, snapshots)
        used += row.get("bytes", 0)
        slices.append(row)
    payload: dict = {"ok": True, "root": str(root)}
    if batch_id is not None:
        payload["traceId"] = batch_id
    if slices:
        payload["slices"] = slices
    if args.exists:
        payload["exists"] = cmd_exists(args.exists, root)
    if args.hashes:
        payload["hashes"] = cmd_hashes(args.hashes, root)
    trace_records: list[dict] = []
    if tool_specs:
        tools: list[dict] = []
        for i, spec in enumerate(tool_specs):
            rem = max(0, budget - used)
            rec = _run_tool_record(spec, i, batch_id, root, rem)
            tools.append(rec)
            trace_records.append(_trace_record(rec, root))
            used += len(json.dumps(rec, ensure_ascii=False).encode("utf-8", "replace"))
        payload["tools"] = tools
    ops = [k for k in ("slices", "exists", "hashes", "tools") if k in payload]
    if not ops:
        payload = {"ok": False, "error": "no-operations-requested"}
        _finalize_trace(trace_path, trace_records, payload, root, batch_id, ops)
        print(json.dumps(payload, ensure_ascii=False))
        return 2
    _finalize_trace(trace_path, trace_records, payload, root, batch_id, ops)
    print(_render_compact(payload) if args.compact else json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
