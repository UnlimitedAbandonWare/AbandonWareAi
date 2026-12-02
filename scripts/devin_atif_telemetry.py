#!/usr/bin/env python3
"""devin_atif_telemetry.py — Devin CLI ATIF-v1.7 Trajectory & Telemetry Engine.

Extracts deep real-time runtime signals from Devin CLI's `--export conversation.export` (ATIF format),
filling the operational gap in multi-instance Devin fleet management on demo-1:
  - Step-by-step progress tracking (current step, phase, timestamp)
  - Tool call telemetry (skill, bash, read, write, search)
  - Token consumption & prompt caching efficiency ratio
  - Stall detection (no ATIF step updates for > N seconds)
  - Hot-loop detection (repeated identical tool invocations)
  - Quantitative pollution signals: tool-repeat streak, identical-error loop,
    scope drift, repeated post-edit reads, and legacy post-edit token totals
  - Multi-session fleet pulse overview

Usage:
  python -B scripts/devin_atif_telemetry.py pulse [--json]
  python -B scripts/devin_atif_telemetry.py inspect <run_dir_or_id>
  python -B scripts/devin_atif_telemetry.py summary <export_file_path>
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_RUNS_DIR = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch\runs")

_TERMINAL_RUN_STATUSES = frozenset({
    "passed", "failed", "completed", "complete", "done", "exited",
    "stopped", "cancelled", "canceled", "timeout", "error", "errored",
})
_TERMINAL_RESULT_STATUSES = frozenset({"done", "partial", "failed", "pass"})

# Quantitative context-pollution signals (consumed by devin_context_reset_plan)
_MUTATING_TOOL_NAMES = frozenset({"write", "edit", "notebook_edit", "apply_patch"})
_READ_TOOL_NAMES = frozenset({"read"})
_SCOPE_KEYS = ("allowed_paths", "allowedPaths", "allowed_edit_paths",
               "allowedEditPaths", "edit_paths", "write_scope", "scope_paths",
               "scope")
_TC_ERROR_KEYS = ("error", "result", "observation", "output", "tool_result",
                  "toolResult")
_STEP_OBS_KEYS = ("observation", "tool_result", "tool_results", "toolResult",
                  "result")
_ERROR_MARKERS = ("error", "failed", "exception", "traceback", "denied",
                  "not found", "timed out", "timeout", "refused")
IDENTICAL_ERROR_LOOP_MIN_STREAK = 3


def _norm_scope_path(path: str) -> str:
    p = str(path).strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/")


def _declared_scope_prefixes(data: Dict[str, Any]) -> List[str]:
    """Declared write-scope paths/prefixes embedded in the export, if any."""
    for key in _SCOPE_KEYS:
        value = data.get(key)
        items = value if isinstance(value, list) else [value]
        entries = []
        for item in items:
            if not isinstance(item, str) or not item.strip():
                continue
            p = _norm_scope_path(item)
            if p:
                entries.append(p)
        if entries:
            return entries
    return []


def _path_in_declared_scope(norm_path: str, scope_entries: List[str]) -> bool:
    for raw in scope_entries:
        entry = raw.rstrip("/")
        if not raw.endswith("/") and norm_path == entry:
            return True
        if norm_path.startswith(entry + "/"):
            return True
    return False


def _first_text(obj: Dict[str, Any], keys: Tuple[str, ...]) -> str:
    for key in keys:
        value = obj.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _error_fingerprint(text: str) -> Optional[str]:
    """Redacted hash fingerprint of an error-ish tool result (never stores raw tool text)."""
    s = re.sub(r"\s+", " ", str(text)).strip().lower()
    if not s:
        return None
    nonzero_exit = re.search(r"exit code [1-9]", s)
    matched = next((m for m in _ERROR_MARKERS if m in s), None)
    if not nonzero_exit and not matched:
        return None
    if "exit code" in s and not nonzero_exit:
        return None
    normalized = re.sub(r"\d+", "#", s)
    digest = hashlib.sha1(normalized.encode("utf-8", errors="replace")).hexdigest()[:12]
    tag = (matched or "nonzero_exit").replace(" ", "_")
    return f"{tag}:{digest}"


def _trailing_streak(seq: List[str]) -> int:
    n = 0
    for item in reversed(seq):
        if seq and item == seq[-1]:
            n += 1
        else:
            break
    return n


def _max_streak(seq: List[str]) -> int:
    best = cur = 0
    prev = None
    for item in seq:
        cur = cur + 1 if item == prev else 1
        best = max(best, cur)
        prev = item
    return best


def _max_error_streak(fps: List[Optional[str]]) -> Tuple[int, Optional[str]]:
    best = cur = 0
    prev = None
    best_fp = None
    for fp in fps:
        if fp is None:
            cur = 0
            prev = None
        else:
            cur = cur + 1 if fp == prev else 1
            prev = fp
            if cur > best:
                best, best_fp = cur, fp
    return best, best_fp


def _read_json_dict(path: Path) -> Optional[Dict[str, Any]]:
    try:
        obj = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


def _detect_terminal_state(export_path: Path) -> Tuple[bool, Optional[str]]:
    """Detects run completion from sibling result.json / run.json state files.

    A finished run's conversation.export keeps aging after the process exits, so
    file mtime alone reports a false stall hours later. The dispatch runner
    records terminal state in runner-output/run.json (endedAt /
    processExit.confirmed / status=passed|failed); devin-sub runs record it in a
    sibling result.json (status=DONE|PARTIAL|FAILED).
    """
    run_dir = export_path.parent
    candidates = (
        ("result.json", run_dir / "result.json"),
        ("run.json", run_dir / "run.json"),
        ("runner-output/run.json", run_dir / "runner-output" / "run.json"),
    )
    for label, cand in candidates:
        if not cand.is_file():
            continue
        info = _read_json_dict(cand)
        if info is None:
            continue
        status = str(info.get("status") or "").strip().lower()
        if status == "running" and not info.get("endedAt"):
            continue
        if info.get("endedAt") or (info.get("processExit") or {}).get("confirmed") is True:
            return True, f"{label}:process_exit"
        if status in _TERMINAL_RUN_STATUSES or status in _TERMINAL_RESULT_STATUSES:
            return True, f"{label}:status={status}"
    return False, None


def _valid_token_counts(metrics, prefix=""):
    if not isinstance(metrics, dict):
        return False
    counts = (metrics.get(prefix + name, 0)
              for name in ("prompt_tokens", "completion_tokens", "cached_tokens"))
    return all(type(value) is int and value >= 0 for value in counts)


def parse_atif_file(export_path: Path, stall_threshold_sec: float = 300.0) -> Dict[str, Any]:
    """Parses a Devin CLI conversation.export ATIF JSON file into structured telemetry."""
    if not export_path.is_file():
        return {"ok": False, "error": f"File not found: {export_path}"}

    try:
        content = export_path.read_text(encoding="utf-8", errors="replace")
        data = json.loads(content)
    except Exception as e:
        return {"ok": False, "error": f"Failed to parse JSON: {type(e).__name__}: {e}"}

    schema_version = data.get("schema_version", "unknown")
    session_id = data.get("session_id", "unknown")
    agent_info = data.get("agent", {})
    agent_model = agent_info.get("model_name", "unknown")
    agent_version = agent_info.get("version", "unknown")
    run_meta = _read_json_dict(export_path.parent / "meta.json") or {}
    requested_model = str(run_meta.get("requestedModel") or run_meta.get("model") or "").strip()
    reasoning_effort = str(run_meta.get("reasoningEffort") or "").strip()
    if not reasoning_effort:
        low_m = (requested_model or str(agent_model or "")).lower()
        for eff_tag in ("xhigh", "max", "high", "medium", "low"):
            if re.search(rf"(?:^|[-\s]){eff_tag}(?:$|[-\s(])", low_m):
                reasoning_effort = eff_tag
                break
    agent_id = str(run_meta.get("runId") or export_path.parent.name).strip()
    raw_bill = run_meta.get("billing") if isinstance(run_meta.get("billing"), dict) else {}
    billing_info = {
        "cost_tier": str(raw_bill.get("costTier") or run_meta.get("costTier") or ("Free" if run_meta.get("isFreeModel") else "Unknown")),
        "is_free": bool(raw_bill.get("isFree")) if raw_bill.get("isFree") is not None else run_meta.get("isFreeModel"),
        "billing_status": str(raw_bill.get("billingStatus") or run_meta.get("billingStatus") or "UNKNOWN"),
        "cloud_session": bool(raw_bill.get("cloudSession", False)),
        "paid_fallback_blocked": bool(raw_bill.get("paidFallbackBlocked", True)),
    }
    steps: List[Dict[str, Any]] = data.get("steps", [])

    total_steps = len(steps)
    agent_steps = [s for s in steps if s.get("source") == "agent"]
    system_steps = [s for s in steps if s.get("source") == "system"]
    user_steps = [s for s in steps if s.get("source") == "user"]

    # Metrics aggregation
    final_metrics = data.get("final_metrics") or {}
    if not _valid_token_counts(final_metrics, "total_") or not all(
        _valid_token_counts(step.get("metrics") or {}) for step in agent_steps
    ):
        return {"ok": False, "error": "invalid_token_metrics"}
    last_prompt = next((step for step in reversed(agent_steps)
                        if (step.get("metrics") or {}).get("prompt_tokens", 0) > 0), {})
    total_prompt_tokens = final_metrics.get("total_prompt_tokens", 0)
    total_completion_tokens = final_metrics.get("total_completion_tokens", 0)
    total_cached_tokens = final_metrics.get("total_cached_tokens", 0)

    def metric_known(name):
        if f"total_{name}" in final_metrics:
            return True
        return bool(agent_steps) and all(name in (step.get("metrics") or {}) for step in agent_steps)

    for name in ("prompt_tokens", "completion_tokens", "cached_tokens"):
        if f"total_{name}" not in final_metrics:
            total = sum((step.get("metrics") or {}).get(name, 0) for step in agent_steps)
            if name == "prompt_tokens":
                total_prompt_tokens = total
            elif name == "completion_tokens":
                total_completion_tokens = total
            else:
                total_cached_tokens = total

    cache_hit_pct = 0.0
    total_input = total_prompt_tokens + total_cached_tokens
    if total_input > 0:
        cache_hit_pct = round((total_cached_tokens / total_input) * 100.0, 1)
    cache_metrics_known = metric_known("prompt_tokens") and metric_known("cached_tokens")
    cached_prompt_pct = None
    if cache_metrics_known and total_cached_tokens <= total_prompt_tokens:
        cached_prompt_pct = round(100.0 * total_cached_tokens / total_prompt_tokens, 2) if total_prompt_tokens else 0.0

    # Tool call summary & recent activity + quantitative pollution tracking
    tool_counter: Dict[str, int] = {}
    recent_tools: List[str] = []
    canonical_calls: List[str] = []
    latest_step_info: Dict[str, Any] = {}
    error_fps: List[Optional[str]] = []
    step_token_totals: List[int] = []
    read_counts: Dict[str, int] = {}
    read_regions: set[tuple[str, str]] = set()
    duplicate_read_regions = 0
    repeated_read_cost: dict[int, int] = {}
    out_of_scope_paths: List[str] = []
    latest_scope_drift = False
    scope_prefixes = _declared_scope_prefixes(data)
    last_mutating_idx = -1

    for step_idx, s in enumerate(agent_steps):
        latest_scope_drift = False
        m = s.get("metrics") or {}
        step_token_totals.append(
            m.get("prompt_tokens", 0) + m.get("completion_tokens", 0)
        )
        tcalls = s.get("tool_calls") or []
        step_obs = _first_text(s, _STEP_OBS_KEYS) if len(tcalls) == 1 else ""
        for tc in tcalls:
            fname = tc.get("function_name") or tc.get("function", {}).get("name", "unknown")
            tool_counter[fname] = tool_counter.get(fname, 0) + 1
            args = tc.get("arguments") or {}
            arg_summary = ""
            if isinstance(args, dict):
                if "skill" in args:
                    arg_summary = f":{args['skill']}"
                elif "file_path" in args:
                    arg_summary = f":{Path(args['file_path']).name}"
                elif "command" in args:
                    arg_summary = f":{args['command'][:20]}"
            recent_tools.append(f"{fname}{arg_summary}")
            try:
                canon_args = json.dumps(args, sort_keys=True, ensure_ascii=False)
            except (TypeError, ValueError):
                canon_args = str(args)
            canonical_calls.append(f"{fname}:{canon_args}")

            fpath = args.get("file_path") if isinstance(args, dict) else None
            if fname in _MUTATING_TOOL_NAMES:
                last_mutating_idx = step_idx
                read_regions.clear()
                if scope_prefixes and isinstance(fpath, str):
                    norm = _norm_scope_path(fpath)
                    if not _path_in_declared_scope(norm, scope_prefixes):
                        latest_scope_drift = True
                        if norm not in out_of_scope_paths:
                            out_of_scope_paths.append(norm)
            elif fname in _READ_TOOL_NAMES and isinstance(fpath, str):
                read_counts[fpath] = read_counts.get(fpath, 0) + 1
                region = (_norm_scope_path(fpath), canon_args)
                if region in read_regions:
                    duplicate_read_regions += 1
                    # Attribute a full step only when its sole call repeats a read.
                    if len(tcalls) == 1 and {"prompt_tokens", "cached_tokens"} <= m.keys():
                        repeated_read_cost[step_idx] = max(0, m["prompt_tokens"] - m["cached_tokens"]) + m.get("completion_tokens", 0)
                read_regions.add(region)

            fp = _error_fingerprint(_first_text(tc, _TC_ERROR_KEYS) or step_obs)
            error_fps.append(fp)

    if steps:
        last = steps[-1]
        ts_str = last.get("timestamp") or ""
        source = last.get("source", "unknown")
        reasoning = last.get("reasoning_content") or ""
        if len(reasoning) > 120:
            reasoning = reasoning[:117] + "..."
        latest_step_info = {
            "step_id": last.get("step_id", total_steps),
            "source": source,
            "timestamp": ts_str,
            "reasoning": reasoning,
            "recent_tool": recent_tools[-1] if recent_tools else None,
        }

    # Hot-loop check: last 3 agent steps calling exact same tool + exact same arguments
    hot_loop = False
    if len(canonical_calls) >= 3:
        if canonical_calls[-1] == canonical_calls[-2] == canonical_calls[-3]:
            hot_loop = True

    # Quantitative pollution metrics (full canonical calls prevent basename/prefix aliasing)
    tool_repeat_streak = _trailing_streak(canonical_calls)
    max_tool_repeat_streak = _max_streak(canonical_calls)
    identical_error_streak, identical_error_fp = _max_error_streak(error_fps)
    identical_error_loop = identical_error_streak >= IDENTICAL_ERROR_LOOP_MIN_STREAK
    post_mutation_tokens_legacy = sum(step_token_totals[last_mutating_idx + 1:])
    unread_token_burn = sum(cost for idx, cost in repeated_read_cost.items()
                            if last_mutating_idx >= 0 and idx > last_mutating_idx)
    duplicate_reads = sum(c - 1 for c in read_counts.values() if c > 1)

    # Stall check based on file mtime or latest step timestamp. A terminal run's
    # export file keeps aging after exit, so idle alone is not a stall.
    mtime = dt.datetime.fromtimestamp(export_path.stat().st_mtime, tz=dt.timezone.utc)
    now_utc = dt.datetime.now(dt.timezone.utc)
    idle_sec = (now_utc - mtime).total_seconds()
    terminal, terminal_evidence = _detect_terminal_state(export_path)
    live_stalled = idle_sec > stall_threshold_sec and not terminal

    return {
        "ok": True,
        "schema_version": schema_version,
        "session_id": session_id,
        "agent_id": agent_id,
        "requested_model": requested_model or agent_model,
        "agent_model": agent_model,
        "reasoning_effort": reasoning_effort,
        "agent_version": agent_version,
        "total_steps": total_steps,
        "agent_steps_count": len(agent_steps),
        "last_prompt_tokens": (last_prompt.get("metrics") or {}).get("prompt_tokens"),
        "last_prompt_step": last_prompt.get("step_id"),
        "metrics": {
            "prompt_tokens": total_prompt_tokens,
            "completion_tokens": total_completion_tokens,
            "cached_tokens": total_cached_tokens,
            "total_tokens": total_prompt_tokens + total_completion_tokens,
            "cache_hit_pct": cache_hit_pct,
            "cached_prompt_pct": cached_prompt_pct,
        },
        "billing": billing_info,
        "tool_distribution": tool_counter,
        "recent_tools_tail": recent_tools[-5:] if recent_tools else [],
        "latest_step": latest_step_info,
        "hot_loop_detected": hot_loop,
        "tool_repeat_streak": tool_repeat_streak,
        "max_tool_repeat_streak": max_tool_repeat_streak,
        "identical_error_loop": identical_error_loop,
        "identical_error_streak": identical_error_streak,
        "trailing_error_streak": _trailing_streak(error_fps) if error_fps and error_fps[-1] else 0,
        "identical_error_fingerprint": identical_error_fp,
        "scope_drift_count": len(out_of_scope_paths),
        "latest_scope_drift": latest_scope_drift,
        "scope_drift_paths": out_of_scope_paths[:10],
        "unread_token_burn": unread_token_burn,
        "post_mutation_tokens_legacy": post_mutation_tokens_legacy,
        "duplicate_reads": duplicate_reads,
        "duplicate_read_regions": duplicate_read_regions,
        "idle_seconds": round(idle_sec, 1),
        "stalled": live_stalled,
        "live_stalled": live_stalled,
        "terminal": terminal,
        "terminal_evidence": terminal_evidence,
        "export_path": str(export_path),
    }


def scan_fleet_atif(runs_dir: Optional[Path] = None, hours: int = 24) -> List[Dict[str, Any]]:
    """Scans all runs within lookback window and extracts ATIF telemetry."""
    base_dir = runs_dir or DEFAULT_RUNS_DIR
    if not base_dir.is_dir():
        return []

    cutoff = dt.datetime.now() - dt.timedelta(hours=hours)
    results = []

    for entry in sorted(base_dir.iterdir(), reverse=True):
        if not entry.is_dir():
            continue
        try:
            mtime = dt.datetime.fromtimestamp(entry.stat().st_mtime)
            if mtime < cutoff:
                continue
        except OSError:
            continue

        export_f = entry / "conversation.export"
        if not export_f.is_file():
            continue

        # Check run status from verdict / exit / lock
        verdict = "IN_PROGRESS"
        verdict_f = entry / "verdict.txt"
        exit_f = entry / "exit.txt"
        if verdict_f.is_file():
            verdict = verdict_f.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[0]
        elif exit_f.is_file():
            code = exit_f.read_text(encoding="utf-8", errors="ignore").strip()
            verdict = f"EXIT_{code}"

        parsed = parse_atif_file(export_f)
        if parsed.get("ok"):
            parsed["run_name"] = entry.name
            parsed["verdict"] = verdict
            parsed["is_active"] = (verdict == "IN_PROGRESS") and not parsed.get("terminal")
            results.append(parsed)

    return results


def cmd_pulse(args: argparse.Namespace) -> int:
    runs_dir = Path(args.runs_dir) if args.runs_dir else DEFAULT_RUNS_DIR
    data = scan_fleet_atif(runs_dir, hours=args.hours)

    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0

    print(f"=== Devin Fleet ATIF Trajectory Pulse ({len(data)} runs in {args.hours}h) ===")
    print(f"Runs Dir: {runs_dir}\n")

    if not data:
        print("No conversation.export ATIF files found in the specified window.")
        return 0

    header = f"{'Run / Session':<36} | {'Status':<12} | {'Steps':<6} | {'Cache%':<7} | {'Tokens':<10} | {'Recent Tool / Activity':<28}"
    print(header)
    print("-" * len(header))

    active_count = 0
    stalled_count = 0

    for r in data:
        run_label = r.get("session_id") or r.get("run_name")[:34]
        verdict = r.get("verdict", "UNKNOWN")
        steps = f"{r.get('total_steps', 0)}"
        cache_pct = f"{r.get('metrics', {}).get('cache_hit_pct', 0.0)}%"
        tokens = f"{r.get('metrics', {}).get('completion_tokens', 0):,}"
        tail = r.get("recent_tools_tail", [])
        activity = tail[-1] if tail else "(no tools)"
        if r.get("hot_loop_detected"):
            activity = f"[HOT-LOOP!] {activity}"
        elif r.get("is_active") and r.get("stalled"):
            activity = f"[STALL {int(r.get('idle_seconds', 0))}s] {activity}"
            stalled_count += 1

        if r.get("is_active"):
            active_count += 1

        print(f"{run_label:<36} | {verdict:<12} | {steps:<6} | {cache_pct:<7} | {tokens:<10} | {activity:<28}")

    print("\nSummary: Total Runs: %d | Active: %d | Stalled: %d" % (len(data), active_count, stalled_count))
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    target = args.target
    path = Path(target)
    if not path.is_file():
        # 1. Direct path check
        candidate = DEFAULT_RUNS_DIR / target / "conversation.export"
        if candidate.is_file():
            path = candidate
        else:
            # 2. Glob match by folder name
            matched = list(DEFAULT_RUNS_DIR.glob(f"*{target}*/conversation.export"))
            if matched:
                path = matched[0]
            else:
                # 3. Match by session_id in recent exports
                for entry in sorted(DEFAULT_RUNS_DIR.iterdir(), reverse=True)[:100]:
                    exp = entry / "conversation.export"
                    if exp.is_file():
                        try:
                            # Quick read session_id from first 512 bytes
                            head = exp.open("r", encoding="utf-8", errors="ignore").read(512)
                            if f'"{target}"' in head:
                                path = exp
                                break
                        except OSError:
                            continue
                if not path.is_file():
                    print(f"[ERROR] Cannot locate conversation.export for: {target}")
                    return 1

    parsed = parse_atif_file(path)
    if not parsed.get("ok"):
        print(f"[ERROR] {parsed.get('error')}")
        return 1

    print(f"=== ATIF Trajectory Inspection: {parsed.get('session_id')} ===")
    print(f"File: {path}")
    print(f"Model: {parsed.get('agent_model')} (v{parsed.get('agent_version')}) | Schema: {parsed.get('schema_version')}")
    print(f"Total Steps: {parsed.get('total_steps')} (Agent Steps: {parsed.get('agent_steps_count')})")
    m = parsed.get("metrics", {})
    print(f"Tokens: Prompt {m.get('prompt_tokens', 0):,} | Cached {m.get('cached_tokens', 0):,} ({m.get('cache_hit_pct')}% hit) | Completion {m.get('completion_tokens', 0):,}")
    print(f"Idle: {parsed.get('idle_seconds')}s | Stalled: {parsed.get('stalled')} | Live-Stalled: {parsed.get('live_stalled')} | Terminal: {parsed.get('terminal')} | Hot-Loop: {parsed.get('hot_loop_detected')}")
    print(
        f"Repeat-Streak: {parsed.get('tool_repeat_streak', 0)} (max {parsed.get('max_tool_repeat_streak', 0)}) | "
        f"Err-Loop: {parsed.get('identical_error_loop')} (streak {parsed.get('identical_error_streak', 0)}) | "
        f"Scope-Drift: {parsed.get('scope_drift_count', 0)} | "
        f"Unread-Burn: {parsed.get('unread_token_burn', 0):,} tok | "
        f"Dup-Reads: {parsed.get('duplicate_reads', 0)}"
    )

    print("\nTool Usage Breakdown:")
    for tool, cnt in sorted(parsed.get("tool_distribution", {}).items(), key=lambda x: -x[1]):
        print(f"  - {tool:<24} : {cnt:>3} calls")

    print("\nRecent Steps Tail:")
    for t in parsed.get("recent_tools_tail", []):
        print(f"  > {t}")

    latest = parsed.get("latest_step", {})
    if latest:
        print(f"\nLatest Step [{latest.get('step_id')}] ({latest.get('source')}):")
        print(f"  Timestamp: {latest.get('timestamp')}")
        if latest.get("reasoning"):
            print(f"  Reasoning: {latest.get('reasoning')}")

    return 0


def cmd_summary(args: argparse.Namespace) -> int:
    path = Path(args.path)
    if path.is_dir():
        path = path / "conversation.export"
    res = parse_atif_file(path)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Devin CLI ATIF Trajectory & Telemetry Engine")
    subparsers = parser.add_subparsers(dest="action", required=True)

    # pulse
    p_pulse = subparsers.add_parser("pulse", help="Fleet ATIF pulse overview of runs")
    p_pulse.add_argument("--runs-dir", help="Path to runs directory")
    p_pulse.add_argument("--hours", type=int, default=24, help="Lookback window in hours (default: 24)")
    p_pulse.add_argument("--json", action="store_true", help="Output machine-readable JSON")

    # inspect
    p_inspect = subparsers.add_parser("inspect", help="Deep inspection of a specific run's ATIF trajectory")
    p_inspect.add_argument("target", help="Run directory name, keyword, or path to conversation.export")

    # summary
    p_sum = subparsers.add_parser("summary", help="Output JSON summary for a single conversation.export file")
    p_sum.add_argument("path", help="Path to conversation.export file or run directory")

    args = parser.parse_args(argv)
    if args.action == "pulse":
        return cmd_pulse(args)
    elif args.action == "inspect":
        return cmd_inspect(args)
    elif args.action == "summary":
        return cmd_summary(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
