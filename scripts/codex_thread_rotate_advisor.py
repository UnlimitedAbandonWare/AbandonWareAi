#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""codex_thread_rotate_advisor.py — Codex 장수 스레드 교체 시점 어드바이저.

Streams ~/.codex/sessions/**/rollout-*.jsonl (never loads a whole file),
computes per-thread start/last-update, last total_token_usage.input_tokens,
cached ratio, and SKILL.md/AGENTS.md read counts, then flags threads over
--max-input tokens or --max-days age whose last activity is inside
--active-days (default 2). Over-threshold threads idle longer than that
are 'dormant' — counted in REPORT.md/--json but not flagged. For each
flagged thread it writes data/agent-handoff/toolopt1101-codex-rotate/
HANDOFF_<id8>.md (digest path, CONTEXT_PACK path, 3-line open-work
summary) — paste-ready as the first message of a fresh Codex session —
plus REPORT.md. Existing HANDOFF files are never overwritten or deleted.
Read-only on sessions: never modifies/terminates Codex processes or
rollout files.
"""
import argparse
import glob
import io
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SESSIONS = os.path.join(os.path.expanduser("~"), ".codex", "sessions")
DEFAULT_OUT = ROOT / "data" / "agent-handoff" / "toolopt1101-codex-rotate"
DEFAULT_MAX_INPUT = 20_000_000
DEFAULT_MAX_DAYS = 3.0
DEFAULT_ACTIVE_DAYS = 2.0


def _parse_ts(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z") if dt else ""


def scan_rollout(path):
    """Stream one rollout file; return rolling per-thread stats (O(1) memory)."""
    st = {
        "session_id": None, "start": None, "last": None,
        "usage_ts": None, "usage": None,
        "skill_md_reads": 0, "agents_md_reads": 0,
        "last_assistant": "", "sources": [str(path)],
    }
    with io.open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line or '"timestamp"' not in line and '"type"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            ts = _parse_ts(d.get("timestamp"))
            if ts:
                if st["start"] is None or ts < st["start"]:
                    st["start"] = ts
                if st["last"] is None or ts > st["last"]:
                    st["last"] = ts
            p = d.get("payload") or {}
            typ = d.get("type")
            if typ == "session_meta":
                st["session_id"] = p.get("session_id") or p.get("id") or st["session_id"]
            elif typ == "token_usage_record":
                u = p.get("thread_token_usage") or p.get("usage")
                if u and ts and (st["usage_ts"] is None or ts >= st["usage_ts"]):
                    st["usage"], st["usage_ts"] = u, ts
            elif typ == "event_msg" and p.get("type") == "token_count":
                u = (p.get("info") or {}).get("total_token_usage")
                if u and ts and (st["usage_ts"] is None or ts >= st["usage_ts"]):
                    st["usage"], st["usage_ts"] = u, ts
            elif typ == "response_item" and p.get("type") in (
                    "custom_tool_call", "function_call"):
                blob = p.get("input") or p.get("arguments") or ""
                if isinstance(blob, str):
                    low = blob.lower()
                    st["skill_md_reads"] += "skill.md" in low
                    st["agents_md_reads"] += "agents.md" in low
            elif typ == "event_msg" and p.get("type") == "task_complete":
                if p.get("last_agent_message"):
                    st["last_assistant"] = p["last_agent_message"][:2000]
            elif typ == "response_item" and p.get("type") == "message" \
                    and p.get("role") == "assistant":
                texts = [c.get("text", "") for c in (p.get("content") or [])
                         if isinstance(c, dict)]
                t = " ".join(x for x in texts if x).strip()
                if t:
                    st["last_assistant"] = t[:2000]
    return st


def merge(threads, st):
    sid = st["session_id"]
    if not sid:  # filename fallback: rollout-...-<uuid>.jsonl
        sid = Path(st["sources"][0]).stem.rsplit("-", 5)[-1] or "unknown"
    t = threads.setdefault(sid, {
        "session_id": sid, "start": None, "last": None,
        "usage_ts": None, "usage": None, "msg_ts": None,
        "skill_md_reads": 0, "agents_md_reads": 0,
        "last_assistant": "", "sources": []})
    if st["start"] and (t["start"] is None or st["start"] < t["start"]):
        t["start"] = st["start"]
    if st["last"] and (t["last"] is None or st["last"] > t["last"]):
        t["last"] = st["last"]
    if st["usage_ts"] and (t["usage_ts"] is None or st["usage_ts"] >= t["usage_ts"]):
        t["usage"], t["usage_ts"] = st["usage"], st["usage_ts"]
    if st["last_assistant"] and (t["msg_ts"] is None or st["last"] >= t["msg_ts"]):
        t["last_assistant"], t["msg_ts"] = st["last_assistant"], st["last"]
    t["skill_md_reads"] += st["skill_md_reads"]
    t["agents_md_reads"] += st["agents_md_reads"]
    t["sources"] += st["sources"]
    return t


def _last8(sid):
    return sid.replace("-", "")[-8:]


def _find_digest(root, sid):
    last12 = sid.replace("-", "")[-12:]
    hits = sorted(glob.glob(str(root / "data" / "agent-digest" / "*"
                                 / f"codex_{last12}.md")),
                  key=os.path.getmtime)
    return hits[-1] if hits else ""


def _find_context_pack(root):
    hits = sorted(glob.glob(str(root / "data" / "agent-handoff" / "*"
                                 / "CONTEXT_PACK.md")),
                  key=os.path.getmtime)
    return hits[-1] if hits else ""


def _summary3(text):
    lines = [l.strip() for l in text.replace("\r", "").split("\n") if l.strip()]
    if not lines:
        return "(no assistant message recorded)"
    out = " / ".join(lines)[:600]
    return out if len(" / ".join(lines)) <= 600 else out + "…"


def write_handoff(out_dir, t, root):
    sid, id8 = t["session_id"], _last8(t["session_id"])
    digest = _find_digest(root, sid) or "(none found under data/agent-digest)"
    pack = _find_context_pack(root) or "(no CONTEXT_PACK.md under data/agent-handoff)"
    inp = (t["usage"] or {}).get("input_tokens", 0)
    cached = (t["usage"] or {}).get("cached_input_tokens", 0)
    pct = f"{100.0 * cached / inp:.0f}%" if inp else "n/a"
    flags = ", ".join(t["reasons"]) or "-"
    summary = _summary3(t["last_assistant"])
    body = f"""# HANDOFF {id8} — Codex thread rotation

- session_id: `{sid}`
- rollout source(s): {', '.join(t['sources'])}
- start: {_iso(t['start'])} / last update: {_iso(t['last'])} (age {t['age_days']:.1f} d)
- last input_tokens: {inp:,} (cached {pct})
- flag reasons: {flags}

## Digest
- latest digest: `{digest}`

## Context pack
- `{pack}`

## Open work (last assistant message, 3-line summary)
{summary}

## 새 Codex 세션 첫 메시지 초안 (paste-ready)
```
이전 스레드 {sid} ({_iso(t['start'])} 시작, 입력 {inp:,} 토큰, {t['age_days']:.1f}일) 에서 교체.
먼저 읽기: {pack}
digest: {digest}
열린 작업: {summary}
AGENTS.md DOT_MEMORY_PACK 부터 읽고, 위 digest/CONTEXT_PACK 으로 맥락을 복원한 뒤 계속.
```
"""
    p = Path(out_dir) / f"HANDOFF_{id8}.md"
    if p.exists():  # 기존 생성물은 삭제·덮어쓰기 금지
        return p
    p.write_text(body, encoding="utf-8")
    return p


def build_report(rows, flagged, dormant, out_dir, sessions_dir,
                 max_input, max_days, active_days):
    lines = [
        "# Codex thread rotate advisor",
        f"- scanned at: {_iso(datetime.now(timezone.utc))}",
        f"- sessions dir: `{sessions_dir}`",
        f"- thresholds: max_input={max_input:,}, max_days={max_days}, "
        f"active_days={active_days}",
        f"- threads: {len(rows)} scanned, **{len(flagged)} flagged**, "
        f"{len(dormant)} dormant (idle > {active_days}d, counted only)",
        "",
        "| id8 | start | last update | age(d) | input_tokens | cached | skill.md | agents.md | flags |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for t in rows:
        u = t["usage"] or {}
        inp = u.get("input_tokens", 0)
        c = u.get("cached_input_tokens", 0)
        pct = f"{100.0 * c / inp:.0f}%" if inp else "-"
        flags = ", ".join(t["reasons"]) or "-"
        if t["dormant"] and t["reasons"]:
            flags = f"dormant:{flags}"
        lines.append(
            f"| {_last8(t['session_id'])} | {_iso(t['start'])[:16]} | "
            f"{_iso(t['last'])[:16]} | {t['age_days']:.1f} | {inp:,} | {pct} | "
            f"{t['skill_md_reads']} | {t['agents_md_reads']} | {flags} |")
    (Path(out_dir) / "REPORT.md").write_text("\n".join(lines) + "\n",
                                           encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Codex long-thread rotation advisor")
    ap.add_argument("--sessions-dir", default=DEFAULT_SESSIONS)
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    ap.add_argument("--max-input", type=int, default=DEFAULT_MAX_INPUT)
    ap.add_argument("--max-days", type=float, default=DEFAULT_MAX_DAYS)
    ap.add_argument("--active-days", type=float, default=DEFAULT_ACTIVE_DAYS,
                    help="only flag threads whose last update is within "
                         "this many days; older = dormant (counted only)")
    ap.add_argument("--json", action="store_true",
                    help="print full JSON report to stdout")
    args = ap.parse_args(argv)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)

    threads = {}
    files = glob.glob(os.path.join(args.sessions_dir, "**", "rollout-*.jsonl"),
                      recursive=True)
    for f in files:
        try:
            merge(threads, scan_rollout(f))
        except OSError:
            continue

    rows, flagged, dormant = [], [], []
    for t in threads.values():
        u = t["usage"] or {}
        inp = u.get("input_tokens", 0)
        c = u.get("cached_input_tokens", 0)
        t["age_days"] = ((now - t["start"]).total_seconds() / 86400.0
                         if t["start"] else 0.0)
        t["idle_days"] = ((now - t["last"]).total_seconds() / 86400.0
                          if t["last"] else None)
        t["dormant"] = (t["idle_days"] is None
                        or t["idle_days"] > args.active_days)
        t["last_input_tokens"] = inp
        t["cached_ratio"] = round(c / inp, 4) if inp else 0.0
        reasons = []
        if inp > args.max_input:
            reasons.append("input_tokens")
        if t["age_days"] > args.max_days:
            reasons.append("age_days")
        t["reasons"] = reasons
        if reasons:
            (dormant if t["dormant"] else flagged).append(t)
        else:
            rows.append(t)
    rows.sort(key=lambda t: t["last_input_tokens"], reverse=True)
    flagged.sort(key=lambda t: t["last_input_tokens"], reverse=True)
    dormant.sort(key=lambda t: t["last_input_tokens"], reverse=True)

    for t in flagged:
        write_handoff(out_dir, t, ROOT)
    build_report(rows + flagged + dormant, flagged, dormant, out_dir,
                 args.sessions_dir, args.max_input, args.max_days,
                 args.active_days)

    def slim(t):
        return {"session_id": t["session_id"], "id8": _last8(t["session_id"]),
                "start": _iso(t["start"]), "last_update": _iso(t["last"]),
                "age_days": round(t["age_days"], 2),
                "idle_days": (round(t["idle_days"], 2)
                             if t["idle_days"] is not None else None),
                "dormant": t["dormant"],
                "last_input_tokens": t["last_input_tokens"],
                "cached_ratio": t["cached_ratio"],
                "skill_md_reads": t["skill_md_reads"],
                "agents_md_reads": t["agents_md_reads"],
                "reasons": t["reasons"], "sources": t["sources"]}

    all_threads = rows + flagged + dormant
    payload = {"scanned_files": len(files),
               "threads": [slim(t) for t in all_threads],
               "flagged": [slim(t) for t in flagged],
               "dormant": [slim(t) for t in dormant],
               "out_dir": str(out_dir),
               "thresholds": {"max_input": args.max_input,
                              "max_days": args.max_days,
                              "active_days": args.active_days}}
    if args.json:
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    else:
        print(f"scanned {len(files)} files, {len(all_threads)} threads, "
              f"{len(flagged)} flagged, {len(dormant)} dormant -> {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
