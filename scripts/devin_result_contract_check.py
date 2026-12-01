# -*- coding: utf-8 -*-
"""Devin dispatch result-contract checker.

Contract per finished run (devin-dispatch dispatch header):
  * run dir stdout.txt ends with a `STATUS: DONE|PARTIAL|BLOCKED|FAILED` line
  * the run's `devin -> grok` channel line exists and names an evidence folder
  * <evidence>/REPORT.md first non-empty line is `VERDICT: ...`
  * code runs: the channel line carries `RED exit<n> -> GREEN exit<n> (...)` evidence
  * readonly runs: <evidence>/REPORT.md exists (RED->GREEN exempt)

Run kind comes from PROMPT.txt: a '수정 허용' (allowed-edit) list made only of
data/agent-handoff/** or *.md paths, or an explicit '읽기 전용'/'read-only'
notation, classifies the run as readonly; anything else is code.

Scans --runs-dir (dirs without meta.json are phantoms and skipped), matches
each run to its agent channel line by brief-name token subsequence, and emits
a Markdown table (+ optional JSON) under --out-dir.

Violations: status-missing, channel-line-missing, verdict-missing,
redgreen-missing (code kind), evidence-path-missing (readonly kind).
Runs with no stdout.txt yet are 'incomplete', not violations.
"""
import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_RUNS = r"C:\Users\nninn\grokbot-tools\devin-dispatch\runs"
DEFAULT_CHANNEL = r"C:\Users\nninn\Downloads\GROK_DOT_CHANNEL.md"
DEFAULT_OUT = r"data\agent-handoff\toolopt1101-contract-check"

RUN_RE = re.compile(r"^\d{8}-\d{6}_(?:PASTE_DEVIN_)?(.+?)_[0-9a-fA-F]{8}$")
STATUS_RE = re.compile(r"^\s*STATUS:\s*(DONE|PARTIAL|BLOCKED|FAILED)\s*$", re.M)
CHAN_RE = re.compile(
    r"^\[(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}) KST\]\s*devin -> \w+ \| "
    r"(?P<verdict>DONE|BLOCKED|PARTIAL|FAILED) \| (?P<task>[^:|]+?)"
    r"(?::|\|)(?P<rest>.*)$")
EVID_RE = re.compile(r"(data/agent-handoff/[^,\s|{};]+)")
RED_RE = re.compile(r"RED\s*(?:exit)?\s*\d+|RED\s*-*>\s*GREEN", re.I)
GREEN_RE = re.compile(r"GREEN\s*(?:exit)?\s*\d+|RED\s*-*>\s*GREEN", re.I)
GREEN_WORD = re.compile(r"GREEN", re.I)

ALLOW_RE = re.compile(r"수정\s*허용|허용\s*목록|쓰기\s*허용|allowed\s+(files|edits)",
                      re.I)
STOP_RE = re.compile(r"금지|제외|주의|테스트|정지|목표|단계|DONE|STATUS|##")
PAREN_RE = re.compile(r"[(\[][^)\]]*[)\]]")
RO_MARK_RE = re.compile(r"읽기\s*전용|read[\s-]?only|readonly|없음", re.I)
HANDOFF_PREFIX = "data/agent-handoff/"


def _path_tokens(text: str):
    """Path-looking tokens: contain a separator or end in an extension."""
    out = []
    for tok in re.split(r"[\s,]+", PAREN_RE.sub(" ", text)):
        tok = tok.strip("'\"`<>;:,")
        if not tok:
            continue
        if "/" in tok or "\\" in tok or re.search(r"\.[A-Za-z]{1,6}$", tok):
            out.append(tok)
    return out


def _allow_block(prompt: str):
    """Text of the '수정 허용' block: the marker line's tail plus following
    bullet lines that carry paths and are not a new section."""
    lines = prompt.splitlines()
    for i, ln in enumerate(lines):
        if not ALLOW_RE.search(ln):
            continue
        block = [ln.split(":", 1)[1] if ":" in ln else ""]
        for nxt in lines[i + 1:]:
            if not nxt.strip():
                break
            if STOP_RE.search(nxt) or not _path_tokens(nxt):
                break
            block.append(nxt)
            if len(block) > 6:
                break
        return "\n".join(block)
    return None


def _run_kind(prompt_path: Path) -> str:
    """readonly when the allowed-edit list is only data/agent-handoff/** or
    *.md paths, or carries an explicit read-only notation; else code."""
    try:
        prompt = prompt_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "code"
    block = _allow_block(prompt)
    if block is None:
        return "code"
    paths = _path_tokens(block)
    if not paths:
        return "readonly" if RO_MARK_RE.search(block) else "code"
    for p in paths:
        n = p.replace("\\", "/").lower().lstrip("./")
        if not (n.startswith(HANDOFF_PREFIX) or n.endswith(".md")):
            return "code"
    return "readonly"


def _rg(text: str) -> bool:
    """RED->GREEN evidence: red+green tokens in any accepted spelling, or a
    green result with a pass count (GREEN exit0 ... N pass)."""
    if not text:
        return False
    return bool((RED_RE.search(text) and GREEN_RE.search(text))
                or (GREEN_WORD.search(text) and "pass" in text.lower()))


def _brief_of(run_dir: Path, meta: dict) -> str:
    m = RUN_RE.match(run_dir.name)
    if m:
        return re.sub(r"_\d{8}$", "", m.group(1))
    b = Path(meta.get("brief", "")).stem
    b = re.sub(r"^PASTE_DEVIN_", "", b)
    return re.sub(r"_\d{8}$", "", b)


def _prefix(brief: str) -> str:
    return brief.split("-", 1)[0] + "-" if "-" in brief else brief


def _parse_started(meta: dict, run_dir: Path):
    ts = meta.get("startedAt")
    if ts:
        try:
            return datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime.fromtimestamp(run_dir.stat().st_mtime, timezone.utc)


def scan_runs(runs_dir: Path, hours: float):
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    runs, skipped = [], 0
    for d in sorted(runs_dir.iterdir()):
        if not d.is_dir():
            continue
        mp = d / "meta.json"
        if not mp.exists():
            skipped += 1
            continue
        try:
            meta = json.loads(mp.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            skipped += 1
            continue
        started = _parse_started(meta, d)
        if started < cutoff:
            continue
        sp = d / "stdout.txt"
        status = None
        if sp.exists():
            m = STATUS_RE.findall(sp.read_text(encoding="utf-8", errors="replace"))
            status = m[-1] if m else None
        runs.append({"dir": d.name, "path": d, "brief": _brief_of(d, meta),
                     "started": started.isoformat(), "stdout": sp.exists(),
                     "status": status, "kind": _run_kind(d / "PROMPT.txt")})
    return runs, skipped


def scan_channel(channel: Path):
    lines = []
    if not channel.exists():
        return lines
    for raw in channel.read_text(encoding="utf-8", errors="replace").splitlines():
        m = CHAN_RE.match(raw)
        if not m:
            continue
        rest = m.group("rest")
        evs = EVID_RE.findall(rest)
        ts = datetime.strptime(m.group("ts"), "%Y-%m-%d %H:%M")  # KST
        lines.append({
            "ts": m.group("ts"), "verdict": m.group("verdict"),
            "task": m.group("task").strip(),
            "ts_utc": (ts - timedelta(hours=9)).replace(tzinfo=timezone.utc),
            "evidence": evs[-1] if evs else None,
            "rg": _rg(rest),
            "raw": raw.strip()[:300],
        })
    return lines


NOISE = {"devin", "assist"}


def _idtok(s: str):
    """Identity tokens: drop pure-digit tokens (dates/hashes) and agent noise."""
    return {t for t in re.split(r"[-_\s.:]+", s.lower())
            if t and not t.isdigit() and t not in NOISE}


def _dig(s: str):
    return {t for t in re.split(r"[-_\s.:]+", s.lower()) if t.isdigit()}


def _dmatch(a, b) -> bool:
    """Digit-token overlap, allowing yymmdd(6) vs yyyymmdd(8) date forms."""
    if a & b:
        return True
    return any(len(x) == 6 and len(y) == 8 and y.endswith(x[-4:])
               or len(y) == 6 and len(x) == 8 and x.endswith(y[-4:])
               for x in a for y in b)


def _ev_base(evidence: str | None) -> str:
    return (evidence or "").rstrip("/").rsplit("/", 1)[-1]


def _task_match(task: str, evidence: str | None, brief: str) -> bool:
    """A channel line claims a run when the task text OR the evidence-folder
    basename contains the brief's id-tokens (>=2 tokens strong match). A
    1-token containment also counts when that token embeds a digit
    (asr425/continuity152) or the digit tokens overlap (deploy-1315)."""
    B = _idtok(brief)
    if not B:
        return False
    small = ""
    best = 0
    for S in (_idtok(task), _idtok(_ev_base(evidence))):
        for a, b in ((S, B), (B, S)):
            if a and a <= b and len(a) > best:
                best, small = len(a), next(iter(a)) if len(a) == 1 else ""
    if best >= 2:
        return True
    if best == 1 and (any(c.isdigit() for c in small)
                      or _dmatch(_dig(task + " " + (evidence or "")),
                                 _dig(brief))):
        return True
    return False


def match_line(brief: str, chan_lines, started_utc):
    """Best channel line for a run: earliest match at/after start-10m within
    +60m, else latest overall match (weak, still counts as matched)."""
    cands = [l for l in chan_lines
             if _task_match(l["task"], l["evidence"], brief)]
    if not cands:
        return None
    lo, hi = started_utc - timedelta(minutes=10), started_utc + timedelta(minutes=60)
    in_win = [l for l in cands if lo <= l["ts_utc"] <= hi]
    return in_win[0] if in_win else cands[-1]


def _report_path(root: Path, ev):
    """Resolve the report for an evidence token: dir -> /REPORT.md; a *.md path
    is read itself; any other file suffix -> sibling REPORT.md."""
    if not ev:
        return None
    p = root / ev.rstrip("/")
    if p.suffix.lower() == ".md":
        return p
    if p.suffix:
        return p.parent / "REPORT.md"
    return p / "REPORT.md"


def check_all(runs_dir: Path, channel: Path, root: Path, hours: float):
    runs, skipped = scan_runs(runs_dir, hours)
    chan = scan_channel(channel)
    results = []
    for r in runs:
        v = []
        if not r["stdout"]:
            r["verdict"] = "incomplete"
            results.append({**r, "violations": v})
            continue
        if r["status"] is None:
            v.append("status-missing")
        line = match_line(r["brief"], chan, datetime.fromisoformat(r["started"]))
        r["channel"] = line
        if line is None:
            v.append("channel-line-missing")
        else:
            ev = line["evidence"]
            rep = _report_path(root, ev)
            body = ""
            has_verdict = False
            if rep and rep.exists():
                body = rep.read_text(encoding="utf-8", errors="replace")
                shown = 0
                for ln in body.splitlines():
                    if not ln.strip():
                        continue
                    shown += 1
                    if "VERDICT:" in ln:
                        has_verdict = True
                        break
                    if shown >= 3:
                        break
            if not has_verdict:
                v.append("verdict-missing")
            if r["kind"] == "readonly":
                if rep is None or not rep.exists():
                    v.append("evidence-path-missing")
            elif not (line["rg"] or _rg(body)):
                v.append("redgreen-missing")
        r["verdict"] = "clean" if not v else "violation"
        results.append({**r, "violations": v})

    counts = {}
    for r in results:
        for t in r["violations"]:
            counts[t] = counts.get(t, 0) + 1

    pref = {}
    for r in results:
        if r["verdict"] == "incomplete":
            continue
        p = _prefix(r["brief"])
        e = pref.setdefault(p, {"prefix": p, "runs": 0, "compliant": 0, "briefs": []})
        e["runs"] += 1
        e["briefs"].append(r["brief"])
        if not r["violations"]:
            e["compliant"] += 1
    by_prefix = sorted(pref.values(), key=lambda e: -e["runs"])
    for e in by_prefix:
        e["rate"] = round(100.0 * e["compliant"] / e["runs"], 1)

    knd = {}
    for r in results:
        if r["verdict"] == "incomplete":
            continue
        k = r["kind"]
        e = knd.setdefault(k, {"kind": k, "runs": 0, "compliant": 0})
        e["runs"] += 1
        if not r["violations"]:
            e["compliant"] += 1
    by_kind = sorted(knd.values(), key=lambda e: e["kind"])
    for e in by_kind:
        e["rate"] = round(100.0 * e["compliant"] / e["runs"], 1)

    viol_briefs = {}
    for r in results:
        for t in r["violations"]:
            viol_briefs.setdefault(t, []).append(r["brief"])

    out_runs = []
    for r in results:
        d = {k: r[k] for k in ("dir", "brief", "started", "stdout", "status",
                               "verdict", "violations", "kind")}
        d["channel_line"] = r["channel"]["raw"] if r.get("channel") else None
        d["evidence"] = r["channel"]["evidence"] if r.get("channel") else None
        out_runs.append(d)

    return {"hours": hours, "runs_dir": str(runs_dir), "channel": str(channel),
            "scanned": len(results), "phantom_skipped": skipped,
            "violations": counts, "violating_briefs": viol_briefs,
            "by_prefix": by_prefix, "by_kind": by_kind, "runs": out_runs}


def render_md(rep: dict) -> str:
    L = [f"# Devin result-contract check ({rep['hours']}h window)", "",
         f"- runs scanned: {rep['scanned']} (phantom dirs skipped: {rep['phantom_skipped']})",
         f"- runs dir: `{rep['runs_dir']}`", f"- channel: `{rep['channel']}`", "",
         "## Violation counts", "", "| type | runs | briefs |", "|---|---|---|"]
    for t, n in sorted(rep["violations"].items()):
        L.append(f"| {t} | {n} | {', '.join(rep['violating_briefs'].get(t, []))} |")
    if not rep["violations"]:
        L.append("| (none) | 0 | |")
    L += ["", "## Compliance by brief prefix", "",
          "| prefix | runs | compliant | rate |", "|---|---|---|---|"]
    for e in rep["by_prefix"]:
        L.append(f"| {e['prefix']} | {e['runs']} | {e['compliant']} | {e['rate']}% |")
    L += ["", "## Compliance by run kind", "",
          "| kind | runs | compliant | rate |", "|---|---|---|---|"]
    for e in rep["by_kind"]:
        L.append(f"| {e['kind']} | {e['runs']} | {e['compliant']} | {e['rate']}% |")
    L += ["", "## Per-run detail", "",
          "| run | brief | kind | status | verdict | violations |",
          "|---|---|---|---|---|---|"]
    for r in rep["runs"]:
        L.append(f"| {r['dir']} | {r['brief']} | {r['kind']} | {r['status'] or '-'} | "
                 f"{r['verdict']} | {', '.join(r['violations']) or '-'} |")
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs-dir", default=DEFAULT_RUNS)
    ap.add_argument("--channel", default=DEFAULT_CHANNEL)
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--hours", type=float, default=24)
    ap.add_argument("--out-dir", default=DEFAULT_OUT)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    rep = check_all(Path(a.runs_dir), Path(a.channel), Path(a.root), a.hours)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    out_dir = Path(a.out_dir)
    if not out_dir.is_absolute():
        out_dir = Path(a.root) / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    md = out_dir / f"CONTRACT_{stamp}.md"
    md.write_text(render_md(rep), encoding="utf-8")
    print(f"WROTE {md}")
    if a.json:
        js = md.with_suffix(".json")
        js.write_text(json.dumps(rep, ensure_ascii=False, indent=2),
                      encoding="utf-8")
        print(f"WROTE {js}")
    print(f"runs={rep['scanned']} violations={rep['violations']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
