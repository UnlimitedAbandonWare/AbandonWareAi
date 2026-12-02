#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Mine repeated commands, truncated tool outputs, and wait churn from Codex rollouts.

Bounded stdlib-only telemetry aggregator: emits counts, normalized command/path
keys (never printing secrets/env values), and concrete replacement suggestions.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys

KST = timezone(timedelta(hours=9))
DEFAULT_SESSIONS_DIR = Path.home() / ".codex" / "sessions"
TRUNC_RE = re.compile(r"original token count:\s*(\d+)")
FILE_ARG_RE = re.compile(r"([A-Za-z0-9_./-]+\.(?:py|java|ps1|json|md|js|ts|yaml|yml))\b")
CMD_KEY_RE = re.compile(r"^(Get-Content|gc|cat|rg|python(?:\.exe)?|powershell|node|git)\b", re.I)


def _norm_cmd(cmd: str) -> str:
    txt = " ".join(str(cmd or "").split())
    if not txt:
        return "empty"
    if len(txt) > 96:
        txt = txt[:96] + "..."
    return re.sub(r"[0-9a-f]{12,}", "<HEX>", txt)


CMD_ARG_RE = re.compile(
    r"""cmd\s*:\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)'|`((?:[^`\\]|\\.)*)`)""",
    re.S,
)


def _extract_exec_inner(raw_input: str | dict | None) -> list[str]:
    if not raw_input:
        return []
    if isinstance(raw_input, dict):
        js = str(raw_input.get("code") or raw_input.get("cmd") or "")
        if raw_input.get("cmd") and not raw_input.get("code"):
            return [str(raw_input["cmd"])]
    else:
        txt = str(raw_input)
        js = txt
        if txt.strip().startswith("{"):
            try:
                obj = json.loads(txt)
                js = str(obj.get("code") or obj.get("cmd") or txt)
                if obj.get("cmd") and not obj.get("code"):
                    return [str(obj["cmd"])]
            except ValueError:
                pass
    return [next((g for g in m.groups() if g is not None), "") for m in CMD_ARG_RE.finditer(js)]


def _classify_recommendation(key: str, hits: int, trunc_cnt: int) -> str:
    low = key.lower()
    if "get-content" in low or "slice" in low:
        return "use scripts/codex_batch_exec.py --slice or --slices-json (batch N reads into 1)"
    if low.startswith("rg "):
        return "use scripts/codex_safe_search.py --patterns ... --summary (0 ACL errors, bounded)"
    if "checkpoint_doctor" in low:
        return "use optimized checkpoint_doctor.py --latest or codex_turn_start_cli.py --for-codemode"
    if "gradlew" in low or "mvn" in low:
        return "offload test/build verification to Devin or sieve via codex_triage_cli.py"
    if "devin_sub_status" in low or "wait" in low:
        return "use devin_sub_wait_batch / devin_sub_results_batch / compact=True"
    if trunc_cnt > 0:
        return "add --max-bytes / --compact / --summary to avoid output truncation"
    return "batch or delegate repetitive check to Devin fleet"


def _scan_one_file(p: Path, cutoff, source_filter: str,
                   cmd_counts: Counter[str], file_read_counts: Counter[str]) -> dict | None:
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    meta = {}
    if lines:
        try:
            first = json.loads(lines[0])
            if first.get("type") == "session_meta":
                meta = first.get("payload") or {}
        except ValueError:
            pass
    if source_filter != "all" and str(meta.get("source") or "") != source_filter:
        return None
    ts = str(meta.get("timestamp") or "")[:10]
    if ts:
        try:
            if datetime.strptime(ts, "%Y-%m-%d").date() < cutoff:
                return None
        except ValueError:
            pass
    stats = {"calls": 0, "waits": 0, "fails": 0, "err5": 0, "truncs": 0, "trunc_tok": 0}
    for raw in lines:
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        if ev.get("type") != "response_item":
            continue
        pl = ev.get("payload") or {}
        ptype = pl.get("type")
        if ptype in ("function_call", "custom_tool_call"):
            stats["calls"] += 1
            if str(pl.get("name") or "") in ("wait", "wait_agent"):
                stats["waits"] += 1
            raw_in = pl.get("input") if ptype == "custom_tool_call" else pl.get("arguments")
            for cmd in _extract_exec_inner(raw_in):
                cmd_counts[_norm_cmd(cmd)] += 1
                if re.search(r"(?i)\b(get-content|gc|cat|slice)\b", cmd):
                    for fm in FILE_ARG_RE.findall(cmd):
                        file_read_counts[fm] += 1
        elif ptype in ("function_call_output", "custom_tool_call_output"):
            text = str(pl.get("output") or "")
            if "os error 5" in text or "액세스가 거부" in text:
                stats["err5"] += text.count("os error 5") or 1
            if (re.search(r"Exit code:\s*[1-9]\d*", text)
                    or re.search(r'"exit_code"\s*:\s*[1-9]\d*', text)):
                stats["fails"] += 1
            for m in TRUNC_RE.finditer(text):
                stats["truncs"] += 1
                stats["trunc_tok"] += int(m.group(1))
    return stats


def _collect_candidates(sessions_dir: Path, days: int, max_files: int) -> list[Path]:
    if not sessions_dir.exists():
        return []
    today = datetime.now(KST).date()
    date_files: list[Path] = []
    for delta in range(max(1, days) + 1):
        day = today - timedelta(days=delta)
        day_dir = sessions_dir / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}"
        if day_dir.is_dir():
            date_files.extend(day_dir.glob("*.jsonl"))
    candidates = date_files if date_files else list(sessions_dir.rglob("*.jsonl"))
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[: max_files * 6]


def scan_rollouts(sessions_dir: Path, days: int = 3, max_files: int = 40,
                  source_filter: str = "all") -> dict:
    cutoff = datetime.now(KST).date() - timedelta(days=max(0, days - 1))
    candidates = _collect_candidates(sessions_dir, days, max_files)
    scanned = wait_calls = failed_calls = err5_count = trunc_events = trunc_tokens_total = total_calls = 0
    cmd_counts: Counter[str] = Counter()
    file_read_counts: Counter[str] = Counter()
    for p in candidates:
        if scanned >= max_files:
            break
        st = _scan_one_file(p, cutoff, source_filter, cmd_counts, file_read_counts)
        if st is None:
            continue
        scanned += 1
        total_calls += st["calls"]
        wait_calls += st["waits"]
        failed_calls += st["fails"]
        err5_count += st["err5"]
        trunc_events += st["truncs"]
        trunc_tokens_total += st["trunc_tok"]

    repeats = [(k, v) for k, v in cmd_counts.most_common(30) if v >= 3]
    top_files = [(k, v) for k, v in file_read_counts.most_common(15) if v >= 2]
    recs = [
        {"pattern": k, "count": v, "recommendation": _classify_recommendation(k, v, trunc_events)}
        for k, v in repeats[:10]
    ]
    return {
        "schemaVersion": "awx.dup-trunc-miner.v1",
        "filesScanned": scanned,
        "sourceFilter": source_filter,
        "totalToolCalls": total_calls,
        "waitCalls": wait_calls,
        "failedOutputs": failed_calls,
        "osError5Hits": err5_count,
        "truncatedEvents": trunc_events,
        "truncatedOriginalTokens": trunc_tokens_total,
        "topRepeatedCommands": [{"command": k, "count": v} for k, v in repeats[:15]],
        "topRepeatedFiles": [{"file": k, "reads": v} for k, v in top_files],
        "recommendations": recs,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="codex_dup_trunc_miner.py", description=__doc__.splitlines()[0])
    p.add_argument("--sessions-dir", default=str(DEFAULT_SESSIONS_DIR))
    p.add_argument("--days", type=int, default=3)
    p.add_argument("--max-files", type=int, default=40)
    p.add_argument("--source", default="all", choices=("all", "vscode", "subagent", "exec"))
    p.add_argument("--json", action="store_true")
    p.add_argument("--out", help="optional JSON output file")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    rep = scan_rollouts(Path(args.sessions_dir), args.days, args.max_files, args.source)
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(rep, ensure_ascii=False))
    else:
        print(
            f"files={rep['filesScanned']} calls={rep['totalToolCalls']} waits={rep['waitCalls']} "
            f"fails={rep['failedOutputs']} err5={rep['osError5Hits']} "
            f"truncs={rep['truncatedEvents']} truncTokens={rep['truncatedOriginalTokens']}"
        )
        for row in rep["recommendations"][:5]:
            print(f"  {row['count']:3d}x  {row['pattern'][:64]} -> {row['recommendation']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
