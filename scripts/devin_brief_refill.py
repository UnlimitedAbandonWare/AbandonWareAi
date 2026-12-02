"""devin_brief_refill.py - propose next brief candidates when the devin queue
is starving (free slots >= --min-free-slots AND waiting < --max-waiting).
Proposal only: never writes to dispatch state, locks, or the queue.

Free slots = dispatch.config.json maxConcurrent - active locks\*.json
  (names starting with _stale or containing 'singleton' are excluded).
Waiting   = eligible Downloads\\PASTE_DEVIN_*.txt + unresolvable '- [ ]' lines
  in data/agent-queue/devin.md. Eligibility mirrors devin_dispatch.ps1
  -Watch: '상태: QUEUED #n' mark / queue-file ref / auto-enqueue mtime
  >= AutoSince, minus already-ran (state.json name or sha256, RERUN-OK
  exempts the name check only), hard status markers, DISPATCH GATE, and
  scope_unproven (no pinned files and no read-only marker).
Candidates: data/agent-digest/INDEX.md PARTIAL|HOLD|BLOCKED|FAIL rows in the
  last --window-hours, channel BLOCKED lines, REPORT.md 'NEXT'/'남은' lines.
  Each gets origin run, expected fix files, and overlap vs files pinned by
  active lock JSONs.
Output: <out-dir>/PROPOSAL_<yyyymmdd-hhmm>.md (top --top) or a single
  'NO_REFILL ...' line when the gate fails. Always exit 0 on scan errors-free.
Usage: python -B scripts/devin_brief_refill.py [--json] [--top 5] [overrides]
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys

DEFAULT_DISPATCH = r"C:\Users\nninn\grokbot-tools\devin-dispatch"
DEFAULT_CONFIG = os.path.join(DEFAULT_DISPATCH, "dispatch.config.json")
DEFAULT_STATE = os.path.join(DEFAULT_DISPATCH, "state.json")
DEFAULT_LOCKS = os.path.join(DEFAULT_DISPATCH, "locks")
DEFAULT_RUNS = os.path.join(DEFAULT_DISPATCH, "runs")
DEFAULT_DOWNLOADS = r"C:\Users\nninn\Downloads"
DEFAULT_QUEUE = os.path.join("data", "agent-queue", "devin.md")
DEFAULT_EVERGREEN = os.path.join("data", "agent-queue", "devin-evergreen.md")
DEFAULT_INDEX = os.path.join("data", "agent-digest", "INDEX.md")
DEFAULT_CHANNEL = r"C:\Users\nninn\Downloads\GROK_DOT_CHANNEL.md"
DEFAULT_HANDOFF = os.path.join("data", "agent-handoff")
DEFAULT_OUT = os.path.join("data", "agent-handoff", "toolopt1101-brief-refill")

DIGEST_ROW_RE = re.compile(r"^\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|")
DIGEST_TS_RE = re.compile(r"(\d{2})-(\d{2})\s+(\d{2}):(\d{2})")
CHAN_TS_RE = re.compile(r"\[(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})\s+KST\]")
UNCHECKED_RE = re.compile(r"^\s*- \[ \]")
FILE_RE = re.compile(
    r"[A-Za-z0-9_./\\-]+\.(?:py|ps1|java|js|ts|cjs|html|css|json|ya?ml|md|txt|gradle|bat|cmd)")
VERDICT_BAD = ("PARTIAL", "HOLD", "BLOCKED", "FAIL")

# Mirrors devin_dispatch.ps1 -Watch candidate rules.
QUEUED_MARK_RE = re.compile(r"상태\s*:\s*QUEUED\s*#\s*(\d+)")  # L895
HARD_STATUS_RE = re.compile(
    r"(?im)^\s*(상태|Status)\s*:\s*"
    r"(RETIRED|HOLD|SKIP|OVERVIEW|SUPERSEDED|DONE)\b")  # L920
LEAD_WORD_RE = re.compile(
    r"(?m)^\s*(RETIRED|HOLD|SKIP|OVERVIEW|SUPERSEDED|DONE)\b")  # L921
RERUN_OK_RE = re.compile(r"RERUN-OK")  # L929
QUEUE_REF_RE = re.compile(
    r"^- \[ \].*?(PASTE_DEVIN_[^\s|]+\.txt)")  # L902/L934
PIN_LINE_RE = re.compile(
    r"^\s*(?:[-*]\s*)*(수정\s*(허용|대상)|허용\s*파일|pinned|allowed\s*files|"
    r"source\s*files|test\s*files|comment\s*files|write\s*scope)\s*[:(]",
    re.I)  # L209
PIN_FILE_RE = re.compile(
    r"[A-Za-z0-9_:.\\/\-]+\.(java|py|ps1|psm1|js|ts|tsx|jsx|html|css|md|"
    r"json|ya?ml|kts?|sql|properties|xml|txt|cs|sh|bat)\b", re.I)  # L211
READONLY_RE = re.compile(
    r"(?im)(?:^\s*(?:Access\s*:\s*read-only|읽기\s*전용)\s*$|"
    r"\bDo not change files\.\s*$)")  # L238
DEFAULT_AUTO_SINCE = "2026-10-18T15:00:00+09:00"  # dispatcher L43

_ERRORS = []


def _warn(func, exc, ctx=None):
    """Surface a swallowed failure: one [NMB] line on stderr + collect it."""
    msg = str(exc).replace("\r", " ").replace("\n", " ")[:80]
    entry = "[NMB] %s: %s: %s" % (func, type(exc).__name__, msg)
    if ctx:
        entry += " (%s)" % ctx
    _ERRORS.append(entry)
    sys.stderr.write(entry + "\n")


def _read(path, limit=None):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.readlines()[:limit] if limit else f.read()
    except FileNotFoundError:
        return [] if limit else ""  # nmb1110: best-effort — optional input absent
    except OSError as e:
        _warn("_read", e, os.path.basename(str(path)))
        return [] if limit else ""


def _norm(p):
    return p.strip().strip('"').replace("\\", "/")


def active_locks(locks_dir):
    """Active run locks: *.json files, excluding _stale*/singleton."""
    out = []
    try:
        names = os.listdir(locks_dir)
    except FileNotFoundError:
        return out  # nmb1110: best-effort — no locks dir means no locks
    except OSError as e:
        _warn("active_locks", e)
        return out
    for n in names:
        p = os.path.join(locks_dir, n)
        if not os.path.isfile(p) or not n.endswith(".json"):
            continue
        if n.startswith("_stale") or "singleton" in n:
            continue
        out.append(p)
    return out


def max_concurrent(config_path):
    try:
        return int(json.loads(_read(config_path)).get("maxConcurrent", 0))
    except (ValueError, AttributeError) as e:
        _warn("max_concurrent", e)
        return 0


def pinned_files(lock_paths):
    pinned = set()
    for lp in lock_paths:
        try:
            data = json.loads(_read(lp))
        except ValueError as e:
            _warn("pinned_files", e, os.path.basename(lp))
            continue
        for f in data.get("files") or []:
            pinned.add(_norm(str(f)))
    return pinned


def run_names(runs_dir):
    try:
        return [n for n in os.listdir(runs_dir)
                if os.path.isdir(os.path.join(runs_dir, n))]
    except FileNotFoundError:
        return []  # nmb1110: best-effort — no runs dir means nothing ran
    except OSError as e:
        _warn("run_names", e)
        return []


def state_ran(state_path):
    """state.json -> (installedAt, ran brief-name stems, ran sha256 hashes)."""
    raw = _read(state_path)
    try:
        data = json.loads(raw)
    except ValueError as e:
        if raw.strip():  # nmb1110: corrupt state hides already-ran -> report
            _warn("state_ran", e)
        data = {}
    names, hashes = set(), set()
    for key, row in (data.get("runs") or {}).items():
        base = str(key).split("~", 1)[0]
        if re.fullmatch(r"[0-9a-fA-F]{64}", base):
            hashes.add(base.lower())
        stem = os.path.splitext(os.path.basename(
            (row or {}).get("brief") or ""))[0].lower()
        if stem:
            names.add(stem)
    return data.get("installedAt"), names, hashes


def queue_refs_and_pending(queue_file, evergreen_file, downloads_dir):
    """Unchecked '- [ ]' lines -> (resolvable brief refs, unreferenced count)."""
    refs, pending = set(), 0
    for qf in (queue_file, evergreen_file):
        for line in _read(qf).splitlines():
            if not UNCHECKED_RE.match(line):
                continue
            m = QUEUE_REF_RE.match(line)
            if m and os.path.isfile(os.path.join(downloads_dir, m.group(1))):
                refs.add(m.group(1))
            else:
                pending += 1
    return refs, pending


def scope_files(text):
    """Get-PinnedFiles equivalent: paths on 수정 허용/pinned-style lines."""
    out = []
    for ln in text.splitlines():
        if not PIN_LINE_RE.match(ln):
            continue
        for m in PIN_FILE_RE.finditer(ln.split("금지")[0]):
            out.append(m.group(0))
    return out


def scope_proven(text):
    return bool(scope_files(text)) or bool(READONLY_RE.search(text))


def _sha256_file(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError as e:
        _warn("_sha256_file", e, os.path.basename(str(path)))
        return ""


def classify_briefs(downloads_dir, run_dirs, ran_names, ran_hashes, qrefs,
                    auto_since):
    """Classify each PASTE_DEVIN_*.txt as eligible or blocked(reason).

    Order mirrors devin_dispatch.ps1 -Watch: already-ran (hash then name)
    applies to every path (L929/L1009); QUEUED #n mark or queue-file ref is
    a candidate (L895/L902/L934); else hard status marker (L920/921),
    DISPATCH GATE (L922), then auto-enqueue mtime >= AutoSince (L909/914);
    candidates need proven scope (L238/239).
    """
    eligible, blocked, detail = [], {}, []
    try:
        names = sorted(os.listdir(downloads_dir))
    except FileNotFoundError:
        return eligible, blocked, detail  # nmb1110: best-effort — empty inbox
    except OSError as e:
        _warn("classify_briefs", e)
        return eligible, blocked, detail
    rdirs = [rd.lower() for rd in run_dirs]
    for n in names:
        if not (n.startswith("PASTE_DEVIN_") and n.endswith(".txt")):
            continue
        path = os.path.join(downloads_dir, n)
        if not os.path.isfile(path):
            continue
        head = _read(path, limit=12)
        head12, head3 = "".join(head), "".join(head[:3])
        stem = n[:-4].lower()
        reason = None
        if _sha256_file(path) in ran_hashes:
            reason = "already_ran"
        elif (stem in ran_names or any(stem in rd for rd in rdirs)) \
                and not RERUN_OK_RE.search(head12):
            reason = "already_ran"
        elif QUEUED_MARK_RE.search(head12) or n in qrefs:
            pass
        elif HARD_STATUS_RE.search(head12) or LEAD_WORD_RE.search(head3):
            reason = "status_marker"
        elif "DISPATCH GATE" in head12:
            reason = "dispatch_gate"
        else:
            try:
                mtime = dt.datetime.fromtimestamp(os.path.getmtime(path))
            except OSError:
                # nmb1110: best-effort — file may vanish between listdir/stat
                mtime = None
            if mtime is None or mtime < auto_since:
                reason = "stale_unmarked"
        if reason is None and not scope_proven(_read(path)):
            reason = "scope_unproven"
        if reason is None:
            eligible.append(n)
        else:
            blocked[reason] = blocked.get(reason, 0) + 1
        detail.append({"name": n, "reason": reason})
    return eligible, blocked, detail


def _digest_ts(cell, now):
    m = DIGEST_TS_RE.search(cell)
    if not m:
        return None
    mo, d, h, mi = (int(g) for g in m.groups())
    try:
        ts = dt.datetime(now.year, mo, d, h, mi)
    except ValueError:
        return None  # nmb1110: best-effort — malformed digest date cell
    if ts > now + dt.timedelta(hours=1):
        try:
            ts = ts.replace(year=now.year - 1)
        except ValueError:
            return None  # nmb1110: best-effort — Feb-29 year rollover
    return ts


def digest_candidates(index_path, since, now):
    cands = []
    for line in _read(index_path).splitlines():
        m = DIGEST_ROW_RE.match(line)
        if not m:
            continue
        when, agent, verdict, rid, task, digest = [c.strip() for c in m.groups()]
        if when.lower().startswith("when") or verdict == "verdict":
            continue
        vup = verdict.upper()
        if not any(b in vup for b in VERDICT_BAD):
            continue
        ts = _digest_ts(when, now)
        if ts is None or ts < since:
            continue
        text = " ".join([task, digest, rid])
        cands.append({
            "id": rid or digest or task[:40],
            "source": "digest",
            "verdict": verdict,
            "agent": agent,
            "when": when,
            "ts": ts.strftime("%Y-%m-%d %H:%M"),
            "task": task[:200],
            "origin": digest,
            "expectedFiles": extract_files(text),
        })
    return cands


def channel_candidates(channel_path, since):
    cands = []
    for line in _read(channel_path).splitlines():
        if "BLOCKED" not in line.upper():
            continue
        m = CHAN_TS_RE.search(line)
        ts = None
        if m:
            try:
                ts = dt.datetime.strptime(
                    m.group(1) + " " + m.group(2), "%Y-%m-%d %H:%M")
            except ValueError:
                ts = None  # nmb1110: best-effort — malformed channel ts
        if ts is not None and ts < since:
            continue
        parts = line.split("|")
        task = parts[2].strip() if len(parts) > 2 else line.strip()
        cid = task.split(":")[0].strip()[:60] or task[:60]
        cands.append({
            "id": "chan:" + cid,
            "source": "channel",
            "verdict": "BLOCKED",
            "agent": "",
            "when": ts.strftime("%Y-%m-%d %H:%M") if ts else "",
            "ts": ts.strftime("%Y-%m-%d %H:%M") if ts else "",
            "task": task[:200],
            "origin": "GROK_DOT_CHANNEL.md",
            "expectedFiles": extract_files(task),
        })
    return cands


def report_candidates(handoff_dir, since_ts):
    cands = []
    for root, _dirs, files in os.walk(handoff_dir):
        for fn in files:
            if fn != "REPORT.md":
                continue
            p = os.path.join(root, fn)
            try:
                if os.path.getmtime(p) < since_ts:
                    continue
            except OSError:
                continue  # nmb1110: best-effort — file vanished mid-walk
            rel = os.path.relpath(p, handoff_dir)
            for i, line in enumerate(_read(p).splitlines(), 1):
                if "NEXT" not in line.upper() and "남은" not in line:
                    continue
                cands.append({
                    "id": "next@%s:L%d" % (rel.replace("\\", "/"), i),
                    "source": "report-next",
                    "verdict": "NEXT",
                    "agent": "",
                    "when": dt.datetime.fromtimestamp(
                        os.path.getmtime(p)).strftime("%Y-%m-%d %H:%M"),
                    "ts": dt.datetime.fromtimestamp(
                        os.path.getmtime(p)).strftime("%Y-%m-%d %H:%M"),
                    "task": line.strip()[:200],
                    "origin": rel.replace("\\", "/"),
                    "expectedFiles": extract_files(line),
                })
    return cands


def extract_files(text):
    seen, out = set(), []
    for m in FILE_RE.finditer(text or ""):
        f = _norm(m.group(0))
        if f not in seen and not f.startswith("PASTE_"):
            seen.add(f)
            out.append(f)
    return out


def build_proposal(cands, pinned, top):
    dedup = {}
    for c in cands:
        dedup.setdefault(c["id"], c)
        c["overlap"] = any(f in pinned for f in c["expectedFiles"])
        c["overlapFiles"] = [f for f in c["expectedFiles"] if f in pinned]
    ordered = sorted(dedup.values(),
                     key=lambda c: (c["ts"] or "", c["source"]), reverse=True)
    return ordered[:top]


def render_md(payload):
    lines = [
        "# devin brief refill proposal %s" % payload["generatedAt"],
        "",
        "freeSlots=%s activeLocks=%s maxConcurrent=%s waiting=%s "
        "(eligible=%s blocked=%s queuePending=%s)" % (
            payload["freeSlots"], payload["activeLocks"],
            payload["maxConcurrent"], payload["waiting"],
            payload["waitingEligible"], payload["waitingBlocked"],
            payload["queuePending"]),
        "",
        "| # | id | source | verdict | when | overlap | expectedFiles | origin |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for i, c in enumerate(payload["candidates"], 1):
        lines.append("| %d | %s | %s | %s | %s | %s | %s | %s |" % (
            i, c["id"], c["source"], c["verdict"], c["when"],
            "YES " + ",".join(c["overlapFiles"]) if c["overlap"] else "no",
            ", ".join(c["expectedFiles"]) or "-",
            c["origin"]))
    if payload["queuedBriefs"]:
        lines += ["", "queuedBriefs:", ""]
        lines += ["- " + q for q in payload["queuedBriefs"]]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--state-file", default=DEFAULT_STATE)
    ap.add_argument("--locks-dir", default=DEFAULT_LOCKS)
    ap.add_argument("--runs-dir", default=DEFAULT_RUNS)
    ap.add_argument("--downloads-dir", default=DEFAULT_DOWNLOADS)
    ap.add_argument("--queue-file", default=DEFAULT_QUEUE)
    ap.add_argument("--evergreen-file", default=DEFAULT_EVERGREEN)
    ap.add_argument("--auto-since", default=DEFAULT_AUTO_SINCE,
                    help="auto-enqueue mtime floor (dispatcher -AutoSince)")
    ap.add_argument("--digest-index", default=DEFAULT_INDEX)
    ap.add_argument("--channel-file", default=DEFAULT_CHANNEL)
    ap.add_argument("--handoff-dir", default=DEFAULT_HANDOFF)
    ap.add_argument("--out-dir", default=DEFAULT_OUT)
    ap.add_argument("--min-free-slots", type=int, default=3)
    ap.add_argument("--max-waiting", type=int, default=3)
    ap.add_argument("--window-hours", type=int, default=48)
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--json", action="store_true",
                    help="print JSON payload to stdout")
    a = ap.parse_args(argv)

    del _ERRORS[:]
    now = dt.datetime.now()
    since = now - dt.timedelta(hours=a.window_hours)
    locks = active_locks(a.locks_dir)
    maxc = max_concurrent(a.config)
    free = maxc - len(locks)
    rdirs = run_names(a.runs_dir)
    installed_at, ran_names, ran_hashes = state_ran(a.state_file)
    try:
        auto_since = dt.datetime.fromisoformat(a.auto_since)
    except ValueError as e:
        _warn("main(auto_since)", e, a.auto_since)
        auto_since = dt.datetime(1970, 1, 1)
    if auto_since.tzinfo is not None:
        auto_since = auto_since.astimezone().replace(tzinfo=None)
    qrefs, qpend = queue_refs_and_pending(
        a.queue_file, a.evergreen_file, a.downloads_dir)
    qbriefs, blocked, brief_detail = classify_briefs(
        a.downloads_dir, rdirs, ran_names, ran_hashes, qrefs, auto_since)
    waiting = len(qbriefs) + qpend

    if free < a.min_free_slots or waiting >= a.max_waiting:
        print("NO_REFILL freeSlots=%d waiting=%d eligible=%d blocked=%s "
              "(minFreeSlots=%d maxWaiting=%d)" %
              (free, waiting, len(qbriefs), json.dumps(
                  blocked, ensure_ascii=False, sort_keys=True),
               a.min_free_slots, a.max_waiting))
        return 0

    pinned = pinned_files(locks)
    cands = (digest_candidates(a.digest_index, since, now)
             + channel_candidates(a.channel_file, since)
             + report_candidates(a.handoff_dir, since.timestamp()))
    payload = {
        "decision": "PROPOSE",
        "generatedAt": now.strftime("%Y-%m-%d %H:%M"),
        "freeSlots": free, "activeLocks": len(locks),
        "maxConcurrent": maxc, "waiting": waiting,
        "waitingEligible": len(qbriefs), "waitingBlocked": blocked,
        "queuedBriefs": qbriefs, "queuePending": qpend,
        "installedAt": installed_at, "autoSince": a.auto_since,
        "briefDetail": brief_detail,
        "windowHours": a.window_hours,
        "pinnedFiles": sorted(pinned),
        "candidates": build_proposal(cands, pinned, a.top),
        "errors": list(_ERRORS),
    }
    os.makedirs(a.out_dir, exist_ok=True)
    stamp = now.strftime("%Y%m%d-%H%M")
    md_path = os.path.join(a.out_dir, "PROPOSAL_%s.md" % stamp)
    with open(md_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(render_md(payload))
    payload["proposalPath"] = md_path
    if a.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print("PROPOSAL %s candidates=%d" % (md_path, len(payload["candidates"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
