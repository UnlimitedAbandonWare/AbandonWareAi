#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Measure Before-vs-After Codex Desktop + Devin 20 efficiency metrics live.

Combines real live tool micro-benchmarks (rg ACL errors, checkpoint_doctor,
hook latency, batch_exec, turn_start_cli --for-codemode, devin_sub_mcp compact,
evidence packet size, dispatcher config) with empirical rollout telemetry.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = Path(r"C:\Users\nninn\grokbot-tools")
KST = timezone(timedelta(hours=9))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_batch_exec as batch_exec  # noqa: E402
import codex_dup_trunc_miner as miner  # noqa: E402

# Unified hidden-spawn helper (scripts/owned_windows_process.py); fail-soft so
# the bench still runs when the module is absent. See
# docs/agents-rules/DEMO1-CODEX-BG-EXEC-AND-REUSE.md ([uaw:codex-bg-exec-reuse]).
try:
    import owned_windows_process as _owp  # noqa: E402
except Exception:  # pragma: no cover - platform/module variance
    _owp = None


def _hidden_spawn_kwargs() -> dict:
    """Windows: spawned helper children must not pop a console window
    (CREATE_NO_WINDOW). Non-Windows platforms get no extra kwargs."""
    if _owp is not None:
        try:
            return _owp.headless_popen_kwargs()
        except Exception:
            pass
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


# Headless/reuse audit patterns. A Python spawn site counts as covered when the
# call expression itself carries CREATE_NO_WINDOW/creationflags or unpacks one
# of the hidden-spawn kwargs helpers. PS/BAT window-popping sites are
# `Start-Process` (ps1, incl. its `start` alias) and `start` (bat); a site is
# hidden when the same logical line (backtick/^ continuations joined) carries
# -WindowStyle Hidden|Minimized, /b, /min, CREATE_NO_WINDOW or wShowWindow=0.
PY_SPAWN_RE = re.compile(r"subprocess\.(?:run|Popen|call|check_output|check_call)\s*\(")
PY_HIDDEN_RE = re.compile(
    r"CREATE_NO_WINDOW|creationflags|startupinfo|headless_popen_kwargs|"
    r"hidden_spawn_kwargs|hidden_console_kwargs|hidden_run_kwargs|_owp\.|"
    r"DETACHED_PROCESS")
POP_SPAWN_RE = re.compile(r"\bStart-Process\b|(?:^|[\s&|@])start\s", re.I)
POP_HIDE_RE = re.compile(
    r"-WindowStyle\s+(?:Hidden|Minimized)|/b\b|/min\b|CREATE_NO_WINDOW|"
    r"wShowWindow\s*=\s*0", re.I)
CODEX_GUARD_RE = re.compile(r"CODEX_THREAD_ID")


def _call_window(text: str, open_paren: int, limit: int = 6000) -> str:
    """Slice `text` from `open_paren` to the matching close paren (bounded)."""
    depth = 0
    i = open_paren
    while i < len(text) and i - open_paren < limit:
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[open_paren:i + 1]
        i += 1
    return text[open_paren:i]


def _logical_lines(lines: list, cont: str) -> list:
    """Join continuation lines (ps1 backtick, bat caret) into logical lines."""
    out, buf = [], ""
    for ln in lines:
        merged = buf + ln if buf else ln
        stripped = merged.rstrip()
        if stripped.endswith(cont):
            buf = stripped[:-1]
            if buf and not buf.endswith(" "):
                buf += " "
            continue
        out.append(merged)
        buf = ""
    if buf:
        out.append(buf)
    return out


def _audit_win_spawn_coverage(root: Path) -> dict:
    """Scan scripts/*.py: subprocess spawn sites vs CREATE_NO_WINDOW coverage."""
    scripts_dir = root / "scripts"
    files_scanned = sites = covered = 0
    missing_by_file: dict = {}
    if scripts_dir.is_dir():
        for path in sorted(scripts_dir.glob("*.py")):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            files_scanned += 1
            for m in PY_SPAWN_RE.finditer(text):
                sites += 1
                if PY_HIDDEN_RE.search(_call_window(text, m.end() - 1)):
                    covered += 1
                else:
                    missing_by_file[path.name] = missing_by_file.get(path.name, 0) + 1
    missing = sites - covered
    return {
        "filesScanned": files_scanned,
        "spawnSites": sites,
        "coveredSites": covered,
        "missingSites": missing,
        "coveragePct": round(covered / max(sites, 1) * 100.0, 1),
        "baselineSites": 492,
        "baselineMissing": 430,
        "deltaMissing": missing - 430,
        "topMissingFiles": [
            {"file": n, "sites": c}
            for n, c in sorted(missing_by_file.items(),
                               key=lambda kv: (-kv[1], kv[0]))[:8]],
        "mode": "measured",
    }


def _audit_ps_hide_coverage(root: Path) -> dict:
    """Scan scripts/*.ps1 + root *.bat: window-popping spawn sites vs hidden
    flags, plus the CODEX_THREAD_ID no-pause guard coverage of root BATs."""
    scripts_dir = root / "scripts"
    ps1_files = sorted(scripts_dir.glob("*.ps1")) if scripts_dir.is_dir() else []
    bat_files = sorted(root.glob("*.bat"))
    sites = covered = spawn_files = guard_hits = 0
    missing_by_file: dict = {}
    for path in ps1_files + bat_files:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        is_ps1 = path.suffix.lower() == ".ps1"
        if not is_ps1 and any(CODEX_GUARD_RE.search(ln) for ln in lines):
            guard_hits += 1
        file_sites = 0
        for logical in _logical_lines(lines, "`" if is_ps1 else "^"):
            if not POP_SPAWN_RE.search(logical):
                continue
            file_sites += 1
            if POP_HIDE_RE.search(logical):
                covered += 1
            else:
                missing_by_file[path.name] = missing_by_file.get(path.name, 0) + 1
        sites += file_sites
        if file_sites:
            spawn_files += 1
    missing = sites - covered
    return {
        "ps1Files": len(ps1_files),
        "batFiles": len(bat_files),
        "spawnFiles": spawn_files,
        "spawnSites": sites,
        "hiddenSites": covered,
        "missingSites": missing,
        "coveragePct": round(covered / max(sites, 1) * 100.0, 1),
        "codexThreadGuard": {
            "batFiles": len(bat_files),
            "withGuard": guard_hits,
            "missingGuard": len(bat_files) - guard_hits,
            "coveragePct": round(guard_hits / max(len(bat_files), 1) * 100.0, 1),
            "baselineBatFiles": 42,
            "baselineMissing": 34,
        },
        "baselineSites": 557,
        "baselineMissing": 328,
        "deltaMissing": missing - 328,
        "topMissingFiles": [
            {"file": n, "sites": c}
            for n, c in sorted(missing_by_file.items(),
                               key=lambda kv: (-kv[1], kv[0]))[:8]],
        "mode": "measured",
    }


def _bench_inproc_vs_cold(root: Path, runs: int = 3) -> dict:
    """In-process reuse (codex_batch_exec slice read) vs a cold python spawn."""
    spec = "scripts/codex_batch_exec.py:1:5"
    inproc_ms = []
    for _ in range(runs):
        t0 = time.perf_counter()
        if (root / "scripts" / "codex_batch_exec.py").is_file():
            batch_exec.read_slice_entry(spec, root, 2000)
        inproc_ms.append((time.perf_counter() - t0) * 1000.0)
    cold_ms = []
    for _ in range(runs):
        t0 = time.perf_counter()
        subprocess.run([sys.executable, "-B", "-c", "pass"],
                       capture_output=True, **_hidden_spawn_kwargs())
        cold_ms.append((time.perf_counter() - t0) * 1000.0)
    i_ms = sum(inproc_ms) / max(len(inproc_ms), 1)
    c_ms = sum(cold_ms) / max(len(cold_ms), 1)
    return {
        "inprocAvgMs": round(i_ms, 3),
        "coldSpawnAvgMs": round(c_ms, 1),
        "speedupX": round(c_ms / max(i_ms, 0.01), 1),
        "runs": runs,
        "baselineHookPySpawnsPerBat": 3,
        "note": "inproc codex_batch_exec.read_slice_entry vs cold "
                "python -B -c spawn; bat_run_hook.cmd spawned python 3x/BAT",
        "mode": "measured",
    }


def _audit_trace_readiness(root: Path) -> dict:
    """var/bat-runs trace/log plumbing readiness: dirs creatable, probe write,
    and the recent-row window dot_bat_run reuses for --dedupe-sec."""
    var_dir = root / "var" / "bat-runs"
    logs_dir = var_dir / "logs"
    traces = var_dir / "traces.jsonl"
    writable, probe_err = False, None
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        probe = var_dir / (".probe-%d" % os.getpid())
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        writable = True
    except OSError as exc:
        probe_err = type(exc).__name__
    recent_rows, trace_size = None, None
    try:
        if traces.is_file():
            trace_size = traces.stat().st_size
            if trace_size <= 4_000_000:
                recent_rows = len(
                    traces.read_text(encoding="utf-8", errors="replace")
                    .splitlines()[-400:])
    except OSError:
        pass
    return {
        "batRunsDir": str(var_dir.relative_to(root) if var_dir.is_relative_to(root) else var_dir),
        "tracesJsonl": traces.is_file(),
        "tracesBytes": trace_size,
        "recentTraceRows": recent_rows,
        "logsDir": logs_dir.is_dir(),
        "writableProbe": writable,
        "probeError": probe_err,
        "mode": "measured",
    }


def _audit_headless_reuse(root: Path) -> dict:
    return {
        "winSpawnCoverage": _audit_win_spawn_coverage(root),
        "psHideCoverage": _audit_ps_hide_coverage(root),
        "inprocVsColdSpawnSpeedup": _bench_inproc_vs_cold(root),
        "traceLogReadiness": _audit_trace_readiness(root),
    }


def _bench_rg_acl(root: Path) -> dict:
    p = subprocess.run(
        ["rg", "--files", "data/agent-handoff"],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
        **_hidden_spawn_kwargs(),
    )
    err5 = sum(1 for ln in p.stderr.splitlines() if "os error 5" in ln or "액세스가 거부" in ln)
    return {
        "beforeDirectErr5": 566,
        "afterDirectErr5": err5,
        "deltaPct": round((err5 - 566) / 566 * 100.0, 2),
        "mode": "measured",
    }


def _bench_checkpoint_ms(root: Path) -> dict:
    t0 = time.perf_counter()
    p = subprocess.run(
        [sys.executable, "-B", "scripts/checkpoint_doctor.py", "--latest"],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
        **_hidden_spawn_kwargs(),
    )
    ms = round((time.perf_counter() - t0) * 1000.0, 1)
    before_ms = 29447.8
    return {
        "beforeMs": before_ms,
        "afterMs": ms,
        "speedupX": round(before_ms / max(ms, 1.0), 2),
        "rc": p.returncode,
        "mode": "measured",
    }


def _bench_hooks(root: Path, runs: int = 3) -> dict:
    ev = json.dumps({
        "hook_event_name": "PreToolUse", "tool_name": "Bash",
        "tool_input": {"command": "Get-Content AGENTS.md"},
        "tool_use_id": "bench-h1", "session_id": "bench",
    })
    t0 = time.perf_counter()
    for _ in range(runs):
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "scripts/agent_work_guard.ps1"],
            cwd=str(root), input=ev, capture_output=True, text=True, encoding="utf-8",
            **_hidden_spawn_kwargs(),
        )
    t1 = time.perf_counter()
    for _ in range(runs):
        subprocess.run(
            [sys.executable, "-B", "scripts/agent_work_guard.py", "hook", "--root", "."],
            cwd=str(root), input=ev, capture_output=True, text=True, encoding="utf-8",
            **_hidden_spawn_kwargs(),
        )
    t2 = time.perf_counter()
    ps_ms = round((t1 - t0) / runs * 1000.0, 1)
    py_ms = round((t2 - t1) / runs * 1000.0, 1)
    return {
        "beforePsWrapperMs": ps_ms,
        "afterDirectPyMs": py_ms,
        "speedupX": round(ps_ms / max(py_ms, 1.0), 2),
        "reductionPct": round((1.0 - py_ms / max(ps_ms, 1.0)) * 100.0, 1),
        "mode": "measured",
    }


def _bench_turn_start(root: Path) -> dict:
    sizes = {}
    for flag in ("--json", "--compact", "--for-codemode"):
        p = subprocess.run(
            [sys.executable, "-B", "scripts/codex_turn_start_cli.py",
             "--ask", "chat verify", "--skip-memsync", flag],
            cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
            **_hidden_spawn_kwargs(),
        )
        sizes[flag] = len(p.stdout.encode("utf-8"))
    return {
        "jsonBytes": sizes["--json"],
        "compactBytes": sizes["--compact"],
        "forCodemodeBytes": sizes["--for-codemode"],
        "vsJsonReductionPct": round((1.0 - sizes["--for-codemode"] / max(sizes["--json"], 1)) * 100.0, 1),
        "vsCompactReductionPct": round((1.0 - sizes["--for-codemode"] / max(sizes["--compact"], 1)) * 100.0, 1),
        "mode": "measured",
    }


def _bench_batch_exec(root: Path) -> dict:
    targets = [
        "scripts/codex_batch_exec.py", "scripts/codex_dup_trunc_miner.py",
        "scripts/codex_turn_start_cli.py", "scripts/codex_safe_search.py",
        "scripts/checkpoint_doctor.py", "scripts/agent_work_guard.py",
        "scripts/devin_fleet_orchestrate.py", "scripts/codex_efficiency_audit.py",
        "scripts/codex_codemode_audit.py", "scripts/codex_offload_advisor.py",
    ]
    t0 = time.perf_counter()
    slices = [batch_exec.read_slice_entry(f"{t}:1:15", root, 14000) for t in targets if (root / t).is_file()]
    ms = round((time.perf_counter() - t0) * 1000.0, 1)
    ok_n = sum(1 for s in slices if s.get("ok"))
    return {
        "serialCallsBefore": ok_n,
        "batchCallsAfter": 1,
        "callReductionPct": round((1.0 - 1.0 / max(ok_n, 1)) * 100.0, 1),
        "elapsedMs": ms,
        "mode": "measured",
    }


def _bench_dispatcher_and_packet(root: Path) -> dict:
    info: dict = {"mode": "measured"}
    cfg_p = TOOLS_DIR / "devin-sub" / "devin_sub.config.json"
    if cfg_p.is_file():
        cfg = json.loads(cfg_p.read_text(encoding="utf-8-sig"))
        info["tickPollMax"] = cfg.get("tickPollMax")
        info["learningCooldownTicks"] = cfg.get("learningCooldownTicks")
        info["dispatchParallel"] = cfg.get("dispatchParallel")
    disp_p = TOOLS_DIR / "devin-dispatch" / "devin_dispatch.ps1"
    if disp_p.is_file():
        m = re.search(r"Get-RlSetting\s+'briefSingletonWaitSec'\s+(\d+)", disp_p.read_text(encoding="utf-8", errors="replace"))
        info["briefSingletonWaitSecDefault"] = int(m.group(1)) if m else None
    w01_dir = root / "data" / "agent-handoff" / "devin20-sol-opt-20261125" / "w01"
    pkt_script = root / "scripts" / "devin_sol_evidence_packet.py"
    if w01_dir.is_dir() and pkt_script.is_file():
        with tempfile.TemporaryDirectory() as td:
            p = subprocess.run(
                [sys.executable, "-B", str(pkt_script), "--run-dir", str(w01_dir), "--out", td],
                cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
                **_hidden_spawn_kwargs(),
            )
            pkts = list(Path(td).glob("*.packet.md"))
            info["packetBytes"] = pkts[0].stat().st_size if pkts else None
            info["packetRc"] = p.returncode
    return info


def _load_worker_benches(root: Path) -> dict:
    pack = root / "data" / "agent-handoff" / "devin20-sol-opt-20261125"
    out = {}
    for w in ("w01", "w02", "w04", "w05", "w08"):
        bp = pack / w / "bench.json"
        if bp.is_file():
            out[w] = json.loads(bp.read_text(encoding="utf-8-sig"))
    return out


def run_benchmark(root: Path, sessions_dir: Path, days: int = 3, max_files: int = 40,
                  live: bool = True) -> dict:
    rep: dict = {
        "schemaVersion": "awx.codex-desktop-eff-bench.v1",
        "generatedAt": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
        "root": str(root),
        "rolloutMining": miner.scan_rollouts(sessions_dir, days=days, max_files=max_files, source_filter="vscode"),
        "workerBenchmarks": _load_worker_benches(root),
    }
    if live:
        rep["liveMeasurements"] = {
            "rgAcl": _bench_rg_acl(root),
            "checkpointLatest": _bench_checkpoint_ms(root),
            "hooksLatency": _bench_hooks(root),
            "turnStartDigest": _bench_turn_start(root),
            "batchExec": _bench_batch_exec(root),
            "dispatcherAndPacket": _bench_dispatcher_and_packet(root),
            "headlessReuse": _audit_headless_reuse(root),
        }
    return rep


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="codex_desktop_efficiency_bench.py", description=__doc__.splitlines()[0])
    p.add_argument("--root", default=str(ROOT))
    p.add_argument("--sessions-dir", default=str(Path.home() / ".codex" / "sessions"))
    p.add_argument("--days", type=int, default=3)
    p.add_argument("--max-files", type=int, default=40)
    p.add_argument("--no-live", action="store_true", help="skip live repo/tool micro-benchmarks")
    p.add_argument("--out", help="optional JSON output file")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    rep = run_benchmark(Path(args.root).resolve(), Path(args.sessions_dir),
                        args.days, args.max_files, live=not args.no_live)
    if args.out:
        op = Path(args.out)
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(rep, ensure_ascii=False))
    else:
        rm = rep["rolloutMining"]
        lm = rep.get("liveMeasurements") or {}
        print(f"rollouts files={rm['filesScanned']} calls={rm['totalToolCalls']} waits={rm['waitCalls']} err5={rm['osError5Hits']} truncTokens={rm['truncatedOriginalTokens']}")
        if lm:
            print(f"live rgErr5={lm['rgAcl']['beforeDirectErr5']}->{lm['rgAcl']['afterDirectErr5']} ckpt={lm['checkpointLatest']['beforeMs']}ms->{lm['checkpointLatest']['afterMs']}ms hook={lm['hooksLatency']['beforePsWrapperMs']}ms->{lm['hooksLatency']['afterDirectPyMs']}ms startBytes={lm['turnStartDigest']['compactBytes']}->{lm['turnStartDigest']['forCodemodeBytes']}")
            hr = lm.get("headlessReuse") or {}
            if hr:
                ws, ps = hr["winSpawnCoverage"], hr["psHideCoverage"]
                sp, tr = hr["inprocVsColdSpawnSpeedup"], hr["traceLogReadiness"]
                guard = ps["codexThreadGuard"]
                print(f"headless winCov={ws['coveredSites']}/{ws['spawnSites']}({ws['coveragePct']}%) "
                      f"psCov={ps['hiddenSites']}/{ps['spawnSites']}({ps['coveragePct']}%) "
                      f"guard={guard['withGuard']}/{guard['batFiles']} inproc={sp['speedupX']}x "
                      f"traceReady={tr['writableProbe']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
