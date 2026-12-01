#!/usr/bin/env python3
# scripts/agent_digest_rollup.py
"""Agent digest weekly rollup -- folds data/agent-digest/INDEX.md into a
one-page per-agent summary: verdict distribution, UNKNOWN ratio, repeated
topics (>= --min-repeat), and the PARTIAL/HOLD attention list.

Reads INDEX.md only (never writes it). Row date comes from the digest
folder (data/agent-digest/<yyyymmdd>/); the when(KST) MM-DD column is only a
fallback (year inferred from --today). Duplicate ids keep the last row.

Outputs under data/agent-digest/rollup/:
  WEEKLY_<yyyymmdd>.md    <=120 lines, always written
  WEEKLY_<yyyymmdd>.json  only with --json (payload also goes to stdout)

Usage:
  python -B scripts/agent_digest_rollup.py [--days 7] [--json]
      [--root <dir>] [--today YYYYMMDD] [--min-repeat 3]
Exit 0 on success, including a missing INDEX.md (zeroed payload + errors[]);
exit 2 only when the rollup artifact cannot be written.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KST = timezone(timedelta(hours=9))
SCHEMA = "awx.agent-digest-rollup.v1"
MD_LINE_CAP = 118
ATTENTION_CAP = 30
REPEAT_CAP = 15

_FOLDER_DATE = re.compile(r"agent-digest[\\/](\d{8})[\\/]")
_WHEN = re.compile(r"(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{2})")
_TOKEN = re.compile(r"[A-Z_]+")
_PURE_DIGITS = re.compile(r"^\d{4,}$")          # 0015, 120651, 20251030, 261031
_HEXISH = re.compile(r"^[0-9a-f]{6,}$")         # trailing content hashes


def _verdict_family(raw: str) -> str:
    """'DONE?(green log)' -> DONE; 'FAIL?(only red)' -> FAIL; CHANNEL_DONE kept."""
    m = _TOKEN.match((raw or "").strip().upper())
    tok = m.group(0) if m else "UNKNOWN"
    if tok == "CHANNEL_DONE":
        return tok
    for fam in ("DONE", "PARTIAL", "FAIL", "HOLD", "BLOCKED", "UNKNOWN",
                "QUEUED", "SKIPPED"):
        if tok == fam or tok.startswith(fam + "_"):
            return fam
    return "OTHER"


def _row_date(row: dict, today: date) -> date | None:
    """Digest folder yyyymmdd wins; when(KST) MM-DD is the fallback."""
    m = _FOLDER_DATE.search(row.get("digest") or "")
    if m:
        try:
            return datetime.strptime(m.group(1), "%Y%m%d").date()
        except ValueError:
            pass
    w = _WHEN.search(row.get("when") or "")
    if w:
        mm, dd = int(w.group(1)), int(w.group(2))
        try:
            d = date(today.year, mm, dd)
        except ValueError:
            return None
        if d > today:
            d = date(today.year - 1, mm, dd)
        return d
    return None


def _topic(row: dict) -> str:
    """Normalize an id to its recurring task slug: strip devinrun/run-id,
    dates, sequence digits and content hashes so re-runs cluster together."""
    raw = (row.get("id") or row.get("task") or "").strip().lower()
    if not raw:
        raw = Path(row.get("digest") or "").stem.lower()
    toks = [t for t in re.split(r"[-_]+", raw) if t]
    kept = [t for t in toks
            if t != "devinrun" and not _PURE_DIGITS.match(t)
            and not _HEXISH.match(t)]
    return "-".join(kept).strip("-") or raw or "(untitled)"


def parse_index(index_path: Path) -> tuple[list[dict], int]:
    """Markdown table -> row dicts. Returns (rows, malformed_count)."""
    rows, malformed = [], 0
    for i, line in enumerate(index_path.read_text(
            encoding="utf-8", errors="replace").splitlines()):
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = s.split("|")[1:-1]
        if len(cells) < 6:
            malformed += 1
            continue
        if cells[0].strip() in ("when(KST)", "---") or set(cells[0]) <= {"-", ":"}:
            continue
        rows.append({
            "when": cells[0].strip(),
            "agent": cells[1].strip() or "unknown",
            "verdict": cells[2].strip(),
            "id": cells[3].strip(),
            "task": "|".join(cells[4:-1]).strip() if len(cells) > 6
                    else cells[4].strip(),
            "digest": cells[-1].strip(),
            "line": i + 1,
        })
    return rows, malformed


def dedupe(rows: list[dict]) -> list[dict]:
    """Same id -> last row wins; empty ids fall back to digest path."""
    seen: dict[str, dict] = {}
    for i, r in enumerate(rows):
        key = r["id"] or r["digest"] or f"row{i}"
        seen[key] = r
    return list(seen.values())


def build_rollup(index_path: Path, today: date, days: int,
                 min_repeat: int) -> dict:
    rows, malformed = parse_index(index_path)
    deduped = dedupe(rows)
    cutoff = today - timedelta(days=days - 1) if days > 0 else None

    in_window, undated, out_of_window = [], 0, 0
    for r in deduped:
        d = _row_date(r, today)
        r["date"] = d.isoformat() if d else None
        if d is None:
            undated += 1
            continue
        if cutoff and d < cutoff:
            out_of_window += 1
            continue
        r["family"] = _verdict_family(r["verdict"])
        r["topic"] = _topic(r)
        in_window.append(r)

    agents: dict[str, dict] = {}
    topics: dict[tuple[str, str], dict] = {}
    attention = []
    for r in in_window:
        a = agents.setdefault(r["agent"], {"total": 0, "verdicts": {}})
        a["total"] += 1
        a["verdicts"][r["family"]] = a["verdicts"].get(r["family"], 0) + 1
        t = topics.setdefault((r["agent"], r["topic"]),
                              {"agent": r["agent"], "topic": r["topic"],
                               "count": 0, "verdicts": {}})
        t["count"] += 1
        t["verdicts"][r["family"]] = t["verdicts"].get(r["family"], 0) + 1
        if r["family"] in ("PARTIAL", "HOLD"):
            attention.append({"date": r["date"], "agent": r["agent"],
                              "verdict": r["verdict"], "id": r["id"],
                              "topic": r["topic"]})

    for a in agents.values():
        a["unknownRatio"] = round(
            a["verdicts"].get("UNKNOWN", 0) / a["total"], 3) if a["total"] else 0

    repeated = sorted((t for t in topics.values() if t["count"] >= min_repeat),
                      key=lambda t: (-t["count"], t["agent"], t["topic"]))
    attention.sort(key=lambda a: (a["date"] or "", a["agent"]))
    return {
        "rowsParsed": len(rows), "rowsDeduped": len(deduped),
        "rowsInWindow": len(in_window), "skippedUndated": undated,
        "skippedOutOfWindow": out_of_window, "skippedMalformed": malformed,
        "window": {"days": days,
                   "from": cutoff.isoformat() if cutoff else None,
                   "to": today.isoformat()},
        "agents": dict(sorted(agents.items(),
                              key=lambda kv: -kv[1]["total"])),
        "repeatedTopics": repeated,
        "attention": attention,
        "indexPath": str(index_path),
    }


def render_markdown(r: dict, md_name: str) -> str:
    L = [f"# Agent digest weekly rollup — {r['window']['to']} "
         f"(last {r['window']['days']}d: {r['window']['from']}..{r['window']['to']})",
         f"- index: {r['indexRel']} — {r['rowsParsed']} rows parsed, "
         f"{r['rowsDeduped']} unique ids, {r['rowsInWindow']} in window",
         f"- generated {r['generatedAtKst']} | skipped: undated "
         f"{r['skippedUndated']}, out-of-window {r['skippedOutOfWindow']}, "
         f"malformed {r['skippedMalformed']}",
         "",
         "## per-agent verdicts",
         "| agent | total | DONE | PARTIAL | FAIL | HOLD | BLOCKED | "
         "CHANNEL_DONE | UNKNOWN | other | UNKNOWN% |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    fams = ("DONE", "PARTIAL", "FAIL", "HOLD", "BLOCKED", "CHANNEL_DONE",
            "UNKNOWN")
    for name, a in r["agents"].items():
        v = a["verdicts"]
        other = a["total"] - sum(v.get(f, 0) for f in fams)
        row = (f"| {name} | {a['total']} | "
               + " | ".join(str(v.get(f, 0)) for f in fams)
               + f" | {other} | {round(a['unknownRatio'] * 100)}% |")
        L.append(row)
    if not r["agents"]:
        L.append("| (none in window) | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0% |")

    L += ["", f"## repeated topics (>={r['minRepeat']}x in window)",
          "| agent | topic | count | verdicts |", "|---|---|---|---|"]
    reps = r["repeatedTopics"][:REPEAT_CAP]
    if reps:
        for t in reps:
            vs = " ".join(f"{k}x{v}" for k, v in sorted(t["verdicts"].items()))
            L.append(f"| {t['agent']} | {t['topic']} | {t['count']} | {vs} |")
        if len(r["repeatedTopics"]) > REPEAT_CAP:
            L.append(f"| … | (+{len(r['repeatedTopics']) - REPEAT_CAP} more) |  |  |")
    else:
        L.append("| (none) |  |  |  |")

    att = r["attention"]
    L += ["", f"## PARTIAL/HOLD attention ({len(att)})"]
    for a in att[:ATTENTION_CAP]:
        L.append(f"- {a['date']} {a['agent']} {a['verdict']} "
                 f"`{a['id'] or a['topic']}`")
    if len(att) > ATTENTION_CAP:
        L.append(f"- (+{len(att) - ATTENTION_CAP} more not shown)")
    if not att:
        L.append("- (none)")

    L += ["", "## notes",
          "- INDEX.md is read-only; same id -> last row wins; row date = "
          "digest folder yyyymmdd (when() MM-DD fallback)",
          f"- artifact: {md_name} (+ .json when --json)"]
    return "\n".join(L[:MD_LINE_CAP]) + "\n"


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    ap = argparse.ArgumentParser(
        description="Weekly rollup of data/agent-digest/INDEX.md (read-only)")
    ap.add_argument("--root", default=str(ROOT), help="project root")
    ap.add_argument("--days", type=int, default=7,
                    help="window in calendar days incl. today (0 = all rows)")
    ap.add_argument("--today", default=None,
                    help="anchor YYYYMMDD for the window (default: real today)")
    ap.add_argument("--min-repeat", type=int, default=3,
                    help="topic repeat threshold")
    ap.add_argument("--json", action="store_true",
                    help="also write WEEKLY_<date>.json and print the payload")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    try:
        today = (datetime.strptime(args.today, "%Y%m%d").date()
                 if args.today else datetime.now(KST).date())
    except ValueError:
        print(f"bad --today: {args.today!r} (want YYYYMMDD)", file=sys.stderr)
        return 2

    digest_dir = root / "data" / "agent-digest"
    index_path = digest_dir / "INDEX.md"
    errors: list[str] = []
    if index_path.is_file():
        try:
            rollup = build_rollup(index_path, today, args.days,
                                  args.min_repeat)
        except OSError as e:
            rollup = None
            errors.append(f"index read failed: {e}"[:200])
    else:
        rollup = None
        errors.append("INDEX.md missing")

    if rollup is None:
        rollup = {"rowsParsed": 0, "rowsDeduped": 0, "rowsInWindow": 0,
                  "skippedUndated": 0, "skippedOutOfWindow": 0,
                  "skippedMalformed": 0,
                  "window": {"days": args.days,
                             "from": ((today - timedelta(days=args.days - 1))
                                      .isoformat() if args.days > 0 else None),
                             "to": today.isoformat()},
                  "agents": {}, "repeatedTopics": [], "attention": [],
                  "indexPath": str(index_path)}

    now = datetime.now(KST)
    stamp = today.strftime("%Y%m%d")
    rollup["schemaVersion"] = SCHEMA
    rollup["generatedAtKst"] = now.strftime("%Y-%m-%d %H:%M KST")
    rollup["minRepeat"] = args.min_repeat
    rollup["errors"] = errors
    try:
        rollup["indexRel"] = str(index_path.relative_to(root)).replace("\\", "/")
    except ValueError:
        rollup["indexRel"] = str(index_path)

    out_dir = digest_dir / "rollup"
    md_name = f"WEEKLY_{stamp}.md"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        md_path = out_dir / md_name
        md_path.write_text(render_markdown(rollup, md_name), encoding="utf-8")
    except OSError as e:
        print(f"rollup write failed: {e}", file=sys.stderr)
        return 2
    rollup["outputMd"] = str(md_path)

    if args.json:
        json_path = out_dir / f"WEEKLY_{stamp}.json"
        try:
            json_path.write_text(
                json.dumps(rollup, ensure_ascii=False, indent=2),
                encoding="utf-8")
            rollup["outputJson"] = str(json_path)
        except OSError as e:
            errors.append(f"json write failed: {e}"[:200])
        print(json.dumps(rollup, ensure_ascii=False, indent=2))
    else:
        print(f"wrote: {md_path} "
              f"({rollup['rowsInWindow']} rows in window, "
              f"{len(rollup['repeatedTopics'])} repeated topics, "
              f"{len(rollup['attention'])} attention)")
        for e in errors:
            print(f"note: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
