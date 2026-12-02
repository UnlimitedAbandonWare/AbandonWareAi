#!/usr/bin/env python3
"""Bounded redacted telemetry extractor for Codex rollout and Antigravity transcript JSONL."""
from __future__ import annotations
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.orch.contracts import TelemetryObservation, infer_task_class, now_utc_iso  # noqa: E402

SCHEMA_VERSION = "awx.orch.session-telemetry-extract.v1"
CONTROL_TOOLS = ("exec", "wait", "sleep", "spawn_agent")
DIRECT_TOOLS = ("read_file", "run_command", "invoke_subagent", "schedule")
KST = timezone(timedelta(hours=9))
SECRET_RE = re.compile(
    r"(?i)(?:sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|AIza[0-9A-Za-z_-]{12,}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}|vck_[A-Za-z0-9_-]{8,}|AKIA[0-9A-Z]{12,}"
    r"|Bearer\s+[A-Za-z0-9._-]+|-----BEGIN[^-]*-----"
    r"|(?:api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?[^\s'\"]+)")
FRAC_RE = re.compile(r"\.(\d{6})\d+")
MUTATING_TOOLS = frozenset({
    "write", "edit", "write_file", "edit_file", "apply_patch", "replace_file_content",
    "multi_replace_file_content", "notebook_edit"})
MODEL_ALIASES = {"swe-2.1 max": "swe-2-1-max", "swe-2 max": "swe-2-max", "swe-2 flash max": "swe-2-flash-max"}


def redact_text(raw: Any, default: str = "", max_len: int = 96) -> str:
    text = str(raw or "").strip()
    return SECRET_RE.sub("[REDACTED]", text)[:max_len] if text else default

def normalize_model(raw: Any, default: str = "unknown") -> str:
    text = re.sub(r"\s*\(conversation\.export\)\s*$", "", redact_text(raw).lower()).strip()
    return default if not text else MODEL_ALIASES.get(text, text.replace(" ", "-"))

def normalize_tool_name(raw: Any) -> str:
    return re.sub(r"[\s\-]+", "_", redact_text(raw, max_len=80).lower()).strip("_")

def parse_timestamp_utc(raw: Any) -> datetime | None:
    if raw is None or isinstance(raw, bool): return None
    if isinstance(raw, (int, float)):
        sec = float(raw) / 1000.0 if abs(float(raw)) > 1e12 else float(raw)
        try:
            return datetime.fromtimestamp(sec, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    text = str(raw).strip()
    if not text: return None
    if text.upper().endswith(" KST"):
        body = FRAC_RE.sub(r".\1", text[:-4].strip())
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(body, fmt).replace(tzinfo=KST).astimezone(timezone.utc)
            except ValueError:
                pass
    norm = FRAC_RE.sub(r".\1", text)
    if norm.upper().endswith(" UTC"):
        norm = norm[:-4].strip() + "+00:00"
    elif norm.endswith(("Z", "z")):
        norm = norm[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(norm)
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)

def duration_sec(start_raw: Any, end_raw: Any) -> float | None:
    start, end = parse_timestamp_utc(start_raw), parse_timestamp_utc(end_raw)
    diff = (end - start).total_seconds() if start and end else -1.0
    return round(diff, 3) if 0.0 <= diff <= 604800.0 else None

def iso_time(raw: Any, fallback_path: Path | None = None) -> str:
    parsed = parse_timestamp_utc(raw)
    if parsed is not None: return parsed.isoformat()
    try:
        if fallback_path is not None and fallback_path.exists():
            return datetime.fromtimestamp(fallback_path.stat().st_mtime, tz=timezone.utc).isoformat()
    except OSError:
        pass
    return now_utc_iso()

def iter_jsonl_bounded(path: Path, max_lines: int) -> tuple[list[dict[str, Any]], int, bool, int, str | None]:
    rows: list[dict[str, Any]] = []
    lines_read = malformed = 0
    capped = False
    read_error = None
    try:
        with path.open("r", encoding="utf-8-sig", errors="replace") as handle:
            for line_no, line in enumerate(handle, 1):
                if line_no > max_lines:
                    capped = True
                    break
                lines_read += 1
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except (TypeError, ValueError):
                    malformed += 1
                    continue
                if isinstance(obj, dict):
                    rows.append(obj)
                else:
                    malformed += 1
    except OSError as exc:
        read_error = type(exc).__name__
    return rows, lines_read, capped, malformed, read_error

def update_time_bounds(state: dict[str, Any], raw_ts: Any) -> None:
    if raw_ts:
        state["first_ts"] = state["first_ts"] or raw_ts
        state["last_ts"] = raw_ts or state["last_ts"]

def count_tool(state: dict[str, Any], raw_name: Any) -> str:
    name = normalize_tool_name(raw_name) or "unknown"
    state["tool_counts"][name] += 1
    if name in MUTATING_TOOLS: state["access"] = "edit"
    return name

def tool_ratios(counts: Counter | dict[str, int]) -> dict[str, Any]:
    control = sum(int(counts.get(name, 0)) for name in CONTROL_TOOLS)
    direct = sum(int(counts.get(name, 0)) for name in DIRECT_TOOLS)
    tracked = control + direct
    all_calls = sum(int(v) for v in counts.values())
    share = lambda part, whole: round(part / whole, 4) if whole else None
    return {
        "controlTools": list(CONTROL_TOOLS), "directTools": list(DIRECT_TOOLS),
        "execWaitSleepSpawnAgent": control, "readFileRunCommandInvokeSubagentSchedule": direct,
        "controlCount": control, "directCount": direct, "trackedCount": tracked,
        "controlToDirect": round(control / direct, 4) if direct else None,
        "controlShareOfTracked": share(control, tracked), "directShareOfTracked": share(direct, tracked),
        "controlShareOfAllCalls": share(control, all_calls), "directShareOfAllCalls": share(direct, all_calls)}

def path_hash(path: Path) -> str:
    return hashlib.sha256(str(path).encode("utf-8", "replace")).hexdigest()[:16]

def file_row(path: Path, source_kind: str, lines_read: int, capped: bool, malformed: int, read_error: str | None) -> dict[str, Any]:
    return {
        "file": f"{source_kind}/{path.name}", "pathHash": path_hash(path), "sourceKind": source_kind,
        "model": "unknown", "state": "EMPTY", "linesRead": lines_read, "lineCapped": capped,
        "malformedLines": malformed, "readError": read_error, "compactions": 0, "checkpoints": 0,
        "compactionEvents": 0, "steps": 0, "toolCounts": {}, "toolRatios": tool_ratios(Counter())}

def update_token_usage(state: dict[str, Any], usage: dict[str, Any]) -> None:
    if not isinstance(usage, dict):
        return
    keymap = {"tok_in": ("input_tokens",), "tok_cached": ("cached_input_tokens", "cached_tokens"),
              "tok_out": ("output_tokens", "completion_tokens"), "tok_total": ("total_tokens",)}
    for target, keys in keymap.items():
        value = next((usage[k] for k in keys if isinstance(usage.get(k), int)), None)
        if value is not None:
            state[target] = int(value)

def mentions_rate_limit(*values: Any) -> bool:
    text = " ".join(str(v) for v in values if v is not None).lower()
    return "429" in text or "rate_limit" in text or "rate limit" in text or "quota" in text

def handle_codex_record(obj: dict[str, Any], state: dict[str, Any]) -> None:
    update_time_bounds(state, obj.get("timestamp"))
    record_type = obj.get("type")
    payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
    if record_type == "session_meta":
        state["model"] = normalize_model(payload.get("model"), state["model"])
        if isinstance(payload.get("source"), dict) and "subagent" in payload["source"]:
            state["source_kind"] = "codex_subagent"
    elif record_type == "turn_context":
        state["model"] = normalize_model(payload.get("model"), state["model"])
        sandbox = payload.get("sandbox_policy") if isinstance(payload.get("sandbox_policy"), dict) else {}
        if sandbox.get("type") in ("danger-full-access", "workspace-write"):
            state["access"] = "edit"
    elif record_type == "compacted" or payload.get("type") == "compacted":
        state["compactions"] += 1
    elif record_type == "token_usage_record":
        update_token_usage(state, payload.get("usage") if isinstance(payload.get("usage"), dict) else payload)
    elif record_type == "response_item" and payload.get("type") in ("function_call", "custom_tool_call"):
        state["steps"] += 1
        count_tool(state, payload.get("name"))
    elif record_type == "event_msg":
        event_type = payload.get("type")
        if event_type == "task_started":
            state["starts"] += 1
        elif event_type == "task_complete":
            state["completes"] += 1
            if isinstance(payload.get("duration_ms"), (int, float)):
                state["duration_ms"] = (state["duration_ms"] or 0.0) + float(payload["duration_ms"])
        elif event_type == "token_count" and isinstance(payload.get("info"), dict):
            update_token_usage(state, payload["info"].get("total_token_usage") or payload["info"].get("last_token_usage") or {})
        elif event_type in ("error", "turn_aborted") and mentions_rate_limit(payload.get("reason"), payload.get("code"), payload.get("message")):
            state["saw_rate_limit"] = True

def new_codex_state() -> dict[str, Any]:
    return {"model": "unknown", "access": "read-only", "source_kind": "codex", "first_ts": None, "last_ts": None,
            "duration_ms": None, "tok_in": 0, "tok_cached": 0, "tok_out": 0, "tok_total": None,
            "starts": 0, "completes": 0, "steps": 0, "compactions": 0, "saw_rate_limit": False, "tool_counts": Counter()}

def parse_codex_file(path: Path, max_lines: int) -> tuple[TelemetryObservation | None, dict[str, Any]]:
    rows, lines_read, capped, malformed, read_error = iter_jsonl_bounded(path, max_lines)
    state = new_codex_state()
    for obj in rows:
        handle_codex_record(obj, state)
    row = file_row(path, "codex", lines_read, capped, malformed, read_error)
    row.update({"compactions": state["compactions"], "compactionEvents": state["compactions"], "steps": state["steps"],
                "toolCounts": dict(sorted(state["tool_counts"].items())), "toolRatios": tool_ratios(state["tool_counts"])})
    if not state["first_ts"] and not state["steps"] and not state["completes"] and not state["compactions"]:
        return None, row
    censor = "rate_limit" if state["saw_rate_limit"] else ("none" if state["completes"] > 0 or state["starts"] == 0 else "infra_hold")
    accepted = None if censor != "none" else state["completes"] >= max(1, state["starts"])
    total = state["tok_total"]
    if total is None and (state["tok_in"] or state["tok_out"] or state["tok_cached"]):
        total = state["tok_in"] + state["tok_out"]
    cache_pct = round(100.0 * state["tok_cached"] / state["tok_in"], 1) if state["tok_in"] > 0 else None
    obs = TelemetryObservation(
        source_kind=state["source_kind"], agent_id=redact_text(f"codex:{state['model']}"),
        model=redact_text(state["model"], "unknown"), task_class=infer_task_class(state["access"], ()),
        access=state["access"], state=("RATE_LIMITED" if state["saw_rate_limit"] else ("DONE" if accepted else "INCOMPLETE")),
        accepted=accepted, censor_kind=censor,
        exec_sec=round(state["duration_ms"] / 1000.0, 3) if state["duration_ms"] is not None else duration_sec(state["first_ts"], state["last_ts"]),
        steps=state["steps"] or None, total_tokens=total, cache_hit_pct=cache_pct,
        observed_at_utc=iso_time(state["last_ts"] or state["first_ts"], path))
    row["model"] = obs.model
    row["state"] = obs.state
    return obs, row

def handle_agy_record(obj: dict[str, Any], state: dict[str, Any]) -> None:
    update_time_bounds(state, obj.get("created_at"))
    record_type = str(obj.get("type") or "").upper()
    status = str(obj.get("status") or "").upper()
    if "COMPACT" in record_type or record_type == "CHECKPOINT":
        state["compactions"] += 1
    if record_type == "CHECKPOINT":
        state["checkpoints"] += 1
    if status == "ERROR" or record_type == "ERROR_MESSAGE":
        state["saw_error"] = True
        state["saw_rate_limit"] = state["saw_rate_limit"] or mentions_rate_limit(obj.get("error"))
    if record_type != "PLANNER_RESPONSE":
        return
    state["steps"] += 1
    state["model"] = normalize_model(obj.get("model"), state["model"])
    state["tok_in"] += int(obj.get("input_tokens") or 0)
    state["tok_out"] += int(obj.get("output_tokens") or 0)
    state["tok_cached"] += int(obj.get("cache_read_tokens") or 0)
    state["saw_done"] = state["saw_done"] or status == "DONE"
    for call in obj.get("tool_calls") or []:
        if isinstance(call, dict):
            count_tool(state, call.get("name") or call.get("function_name") or call.get("tool_name"))

def new_agy_state() -> dict[str, Any]:
    return {"model": "unknown", "access": "read-only", "first_ts": None, "last_ts": None,
            "tok_in": 0, "tok_cached": 0, "tok_out": 0, "steps": 0, "compactions": 0, "checkpoints": 0,
            "saw_done": False, "saw_error": False, "saw_rate_limit": False, "tool_counts": Counter()}

def parse_agy_file(path: Path, max_lines: int) -> tuple[TelemetryObservation | None, dict[str, Any]]:
    rows, lines_read, capped, malformed, read_error = iter_jsonl_bounded(path, max_lines)
    state = new_agy_state()
    for obj in rows:
        handle_agy_record(obj, state)
    row = file_row(path, "agy", lines_read, capped, malformed, read_error)
    row.update({"compactions": state["compactions"], "checkpoints": state["checkpoints"], "compactionEvents": state["compactions"],
                "steps": state["steps"], "toolCounts": dict(sorted(state["tool_counts"].items())), "toolRatios": tool_ratios(state["tool_counts"])})
    if state["steps"] == 0 and not state["saw_error"] and not state["compactions"]:
        return None, row
    censor = "rate_limit" if state["saw_rate_limit"] else "none"
    accepted = None if censor != "none" else (False if state["saw_error"] and not state["saw_done"] else (True if state["saw_done"] else None))
    input_total = state["tok_in"] + state["tok_cached"]
    total = input_total + state["tok_out"] if input_total + state["tok_out"] > 0 else None
    cache_pct = min(100.0, round(100.0 * state["tok_cached"] / input_total, 1)) if input_total > 0 else None
    obs = TelemetryObservation(
        source_kind="agy", agent_id=redact_text(f"agy:{state['model']}"), model=redact_text(state["model"], "unknown"),
        task_class=infer_task_class(state["access"], ()), access=state["access"],
        state=("RATE_LIMITED" if state["saw_rate_limit"] else ("DONE" if accepted else ("ERROR" if state["saw_error"] else "UNKNOWN"))),
        accepted=accepted, censor_kind=censor, exec_sec=duration_sec(state["first_ts"], state["last_ts"]),
        steps=state["steps"] or None, total_tokens=total, cache_hit_pct=cache_pct,
        observed_at_utc=iso_time(state["last_ts"] or state["first_ts"], path))
    row["model"] = obs.model
    row["state"] = obs.state
    return obs, row

def safe_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0

def discover_codex_files(codex_dir: Path) -> list[Path]:
    if not codex_dir.is_dir(): return []
    try:
        files = [p for p in codex_dir.rglob("rollout-*.jsonl") if p.is_file()]
    except OSError:
        return []
    return sorted(files, key=safe_mtime, reverse=True)

def discover_agy_files(agy_dir: Path) -> list[Path]:
    if not agy_dir.is_dir(): return []
    patterns = ("*/.system_generated/logs/transcript.jsonl", "brain/*/.system_generated/logs/transcript.jsonl", "*/transcript.jsonl", "transcript.jsonl")
    found: dict[str, Path] = {}
    for pattern in patterns:
        try:
            for path in agy_dir.glob(pattern):
                if path.is_file():
                    found.setdefault(str(path).lower(), path)
        except OSError:
            pass
    return sorted(found.values(), key=safe_mtime, reverse=True)

def select_bounded_files(codex_files: list[Path], agy_files: list[Path], max_files: int) -> list[tuple[str, Path]]:
    selected: list[tuple[str, Path]] = []
    c_index = a_index = 0
    while len(selected) < max_files:
        progressed = False
        if c_index < len(codex_files):
            selected.append(("codex", codex_files[c_index])); c_index += 1; progressed = True
        if len(selected) < max_files and a_index < len(agy_files):
            selected.append(("agy", agy_files[a_index])); a_index += 1; progressed = True
        if not progressed:
            break
    return selected[:max_files]

def rows_aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    tools: Counter = Counter()
    models: Counter = Counter()
    for row in rows:
        tools.update({str(k): int(v) for k, v in (row.get("toolCounts") or {}).items()})
        models[str(row.get("model") or "unknown")] += 1
    compactions = sum(int(row.get("compactions") or 0) for row in rows)
    checkpoints = sum(int(row.get("checkpoints") or 0) for row in rows)
    return {
        "files": len(rows), "linesRead": sum(int(row.get("linesRead") or 0) for row in rows),
        "lineCappedFiles": sum(1 for row in rows if row.get("lineCapped")),
        "malformedLines": sum(int(row.get("malformedLines") or 0) for row in rows),
        "readErrors": sum(1 for row in rows if row.get("readError")), "compactions": compactions,
        "checkpoints": checkpoints, "compactionEvents": compactions,
        "models": dict(sorted(models.items())), "toolCounts": dict(sorted(tools.items())), "toolRatios": tool_ratios(tools)}

def summarize(rows: list[dict[str, Any]], observations: list[dict[str, Any]]) -> dict[str, Any]:
    summary = rows_aggregate(rows)
    state_counts: Counter = Counter(str(obs.get("state") or "UNKNOWN") for obs in observations)
    censor_counts: Counter = Counter(str(obs.get("censor_kind") or "none") for obs in observations)
    by_source: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_source.setdefault(str(row.get("sourceKind") or "unknown"), []).append(row)
    summary.update({
        "observations": len(observations), "acceptedTrue": sum(1 for obs in observations if obs.get("accepted") is True),
        "acceptedFalse": sum(1 for obs in observations if obs.get("accepted") is False),
        "acceptedUnknown": sum(1 for obs in observations if obs.get("accepted") is None),
        "stateCounts": dict(sorted(state_counts.items())), "censorCounts": dict(sorted(censor_counts.items())),
        "bySource": {name: rows_aggregate(group) for name, group in sorted(by_source.items())}})
    return summary

def extract_session_telemetry(codex_dir: Path | None = None, agy_dir: Path | None = None,
                              max_files: int = 40, max_lines_per_file: int = 20000) -> dict[str, Any]:
    home = Path(os.environ.get("USERPROFILE") or str(Path.home()))
    codex_root = Path(codex_dir) if codex_dir is not None else home / ".codex" / "sessions"
    agy_root = Path(agy_dir) if agy_dir is not None else home / ".gemini" / "antigravity" / "brain"
    max_files = max(0, int(max_files))
    max_lines = max(1, int(max_lines_per_file))
    codex_files = discover_codex_files(codex_root)
    agy_files = discover_agy_files(agy_root)
    observations: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    for source, path in select_bounded_files(codex_files, agy_files, max_files):
        obs, row = parse_codex_file(path, max_lines) if source == "codex" else parse_agy_file(path, max_lines)
        rows.append(row)
        if obs is not None: observations.append(obs.to_dict())
    return {
        "schemaVersion": SCHEMA_VERSION, "generatedAtUtc": now_utc_iso(),
        "bounds": {"maxFiles": max_files, "maxLinesPerFile": max_lines,
                   "candidateFiles": {"codex": len(codex_files), "agy": len(agy_files)}, "selectedFiles": len(rows)},
        "observations": observations, "files": rows, "summary": summarize(rows, observations)}

def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex-dir", type=Path, default=None, help="Codex sessions root")
    parser.add_argument("--agy-dir", type=Path, default=None, help="Antigravity brain root")
    parser.add_argument("--max-files", type=int, default=40, help="maximum total input files")
    parser.add_argument("--max-lines-per-file", type=int, default=20000, help="physical line cap per file")
    parser.add_argument("--out", type=Path, default=None, help="optional UTF-8 JSON output path")
    parser.add_argument("--pretty", action="store_true", help="pretty-print stdout JSON")
    args = parser.parse_args(argv)
    result = extract_session_telemetry(args.codex_dir, args.agy_dir, args.max_files, args.max_lines_per_file)
    if args.out is not None:
        write_json(args.out, result)
        print(json.dumps({"status": "ok", "out": str(args.out), "files": len(result["files"]), "observations": len(result["observations"])}, ensure_ascii=False))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
