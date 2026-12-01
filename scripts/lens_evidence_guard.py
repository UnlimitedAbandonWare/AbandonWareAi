#!/usr/bin/env python3
"""Lens visual-verify completion guard (DEMO1-LENS-VISUAL-VERIFY). Stdlib only, read-only.

Given a run's brief/stdout and its start time, decide whether the run touched the
Meta Display lens layout and, if so, whether real-render evidence exists
(tools/lens_visual_check results.json, schema lens-visual-check.v1).

Prints the (possibly downgraded) verdict on the last line: VERDICT <value>.
DONE without LIVE_PASS evidence on a lens-touching run -> PARTIAL_LENSVV.
Never upgrades a verdict. Exit 0 always (a guard bug must not break dispatch).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LENS_FILES = (
    "main/resources/static/assets/display/meta/receiver.js",
    "main/resources/static/assets/display/meta/index.html",
)
LENS_GLOBS = ("main/resources/static/assets/display/meta/*.js",
              "main/resources/static/assets/display/meta/*.css",
              "main/resources/static/assets/display/*.css")
LENS_PATH_RE = re.compile(
    r"(?i)(assets[/\\]display[/\\]meta[/\\][\w.-]+\.(js|html|css)|meta[/\\](receiver\.js|index\.html))")
ALLOW_RE = re.compile(r"(수정\s*허용|변경\s*허용)")
DENY_RE = re.compile(r"(?i)(변경\s*금지|절대\s*금지|금지\s*목록|\bforbidden\b)")
# lensguard-staged-20261101: lens scope in directory/wildcard form as it appears on
# forbid lines (assets\display\**, meta\**, main\** which covers live lens files).
LENS_SCOPE_RE = re.compile(
    r"(?i)(assets[/\\]display|display[/\\]meta|meta[/\\][\w.*-]+|main[/\\]\*\*)")
BRIEF_MARK = "---- BRIEF FOLLOWS ----"


def brief_body(text: str) -> str:
    """Judge on the brief body only; the dispatch header boilerplate precedes the
    marker and must never feed allow/deny/lens detection."""
    i = text.find(BRIEF_MARK)
    return text[i + len(BRIEF_MARK):] if i >= 0 else text


LABEL_HEAD_RE = re.compile(r"^[ \t]*(?:(?:#+|[-*])[ \t]*)*$")  # label must start the line (as devin_dispatch Get-PinnedFiles)
LABEL_TAIL_RE = re.compile(r"^[ \t]*(?:\([^)\n]*\)[ \t]*)*[:\uff1a]?[ \t]*(?:\([^)\n]*\)[ \t]*)*[:\uff1a]?[ \t]*")


def _indent(s: str) -> int:
    return len(s) - len(s.lstrip(" \t"))


def allow_region(text: str) -> str:
    """Allowed-files text only. lensattr-20261019: the label line itself, plus its list when the
    label line carries no list (header style). Sibling bullets / context lines of the same
    paragraph (e.g. "Codex is landing meta\\receiver.js during your run") are NOT allowed files."""
    lines = text.splitlines()
    out = []
    for i, ln in enumerate(lines):
        for m in ALLOW_RE.finditer(ln):
            head = ln[: m.start()]
            if not LABEL_HEAD_RE.match(head):
                continue
            rest = ln[m.end():]
            part = [rest]
            if not LABEL_TAIL_RE.sub("", rest, count=1).strip():
                is_heading = head.strip().startswith("#")
                is_bullet = bool(re.search(r"[-*]", head))
                ind = _indent(ln)
                kids, sibs = [], []
                for nxt in lines[i + 1 : i + 31]:
                    if not nxt.strip() or (nxt.lstrip().startswith("#") and not is_heading) or (is_heading and nxt.lstrip().startswith("#")):
                        break
                    if is_heading:
                        kids.append(nxt)
                        continue
                    if _indent(nxt) > ind:
                        kids.append(nxt)
                        continue
                    if re.match(r"^[ \t]*[-*]", nxt) and not is_bullet:
                        kids.append(nxt)  # plain "수정 허용:" followed by a bullet list
                        continue
                    if is_bullet and not kids and re.match(r"^[ \t]*[-*]", nxt):
                        sibs.append(nxt)  # ambiguous flat list right after an empty bullet label (conservative)
                        continue
                    break
                part += kids or sibs
            out.append("\n".join(part))
            break
    region = "\n".join(out)
    # deny cut is applied per region line so a later deny line does not drop earlier allowed text
    res = []
    for ln in region.splitlines():
        d = DENY_RE.search(ln)
        res.append(ln[: d.start()] if d else ln)
    return "\n".join(res)[:2400]


def brief_touches_lens(text: str) -> bool:
    region = allow_region(brief_body(text))
    return bool(LENS_PATH_RE.search(region)) if region else False


def brief_forbids_lens(text: str) -> bool:
    r"""lensguard-staged-20261101: does the brief body forbid live lens/display edits?
    A deny-labelled line carrying a lens scope (assets\display\**, meta\**, main\** ...)
    means the run was never authorized to write live lens files (staged-patch only)."""
    for ln in brief_body(text).splitlines():
        if DENY_RE.search(ln) and LENS_SCOPE_RE.search(ln):
            return True
    return False


def filter_attributed(by_mtime: list[str], by_brief: bool, brief_text: str,
                      stdout_text: "str | None", extra_dirs: list[Path]) -> "tuple[list[str], list[str]]":
    """Split in-window lens mtime hits into (attributed, unattributed).
    lensguard-staged-20261101: when the brief forbids live lens edits and does not allow
    them either, any in-window mtime hit is foreign (parallel agents land lens files);
    mentions of lens paths in stdout or staged patches must not attribute it to this run."""
    if not by_mtime:
        return [], []
    if not by_brief and brief_forbids_lens(brief_text):
        return [], list(by_mtime)
    if stdout_text is not None and stdout_text.strip() and not run_mentions_lens(stdout_text, extra_dirs):
        return [], list(by_mtime)
    return list(by_mtime), []


def files_touched_since(since: float) -> list[str]:
    hits = []
    seen = set()
    for rel in LENS_FILES:
        seen.add(rel)
    for g in LENS_GLOBS:
        for p in ROOT.glob(g):
            seen.add(p.relative_to(ROOT).as_posix())
    for rel in sorted(seen):
        p = ROOT / rel
        try:
            if p.is_file() and p.stat().st_mtime >= since:
                hits.append(rel)
        except OSError:
            pass
    return hits


def find_evidence(since: float, extra_dirs: list[Path]) -> list[dict]:
    out = []
    roots = [ROOT / "data" / "agent-handoff" / "lens-visual-check"] + extra_dirs
    cands = []
    for base in roots:
        if not base.is_dir():
            continue
        depth0 = len(base.parts)
        for dirpath, dirnames, filenames in os.walk(base, onerror=lambda e: None):
            if len(Path(dirpath).parts) - depth0 >= 4:
                dirnames[:] = []
            if "results.json" in filenames:
                cands.append(Path(dirpath) / "results.json")
    for p in cands:
            try:
                if p.stat().st_mtime < since:
                    continue
                doc = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if doc.get("schema") == "lens-visual-check.v1":
                out.append({"path": str(p.relative_to(ROOT)) if ROOT in p.parents else str(p),
                            "mode": doc.get("mode"), "verdict": doc.get("verdict"),
                            "gate": doc.get("evidenceGate", ""), "sizes": doc.get("sizes", [])})
    return out


def decide(verdict: str, touched: bool, evidence: list[dict]) -> tuple[str, str]:
    v = (verdict or "").strip()
    if not touched:
        return v, "not lens-touching"
    if v not in ("DONE", "CHANNEL_DONE"):
        return v, "lens-touching, verdict already %s (not upgraded)" % (v or "empty")
    live = [e for e in evidence if str(e["gate"]).startswith("LIVE_PASS") and "600x600" in e["sizes"]]
    if live:
        return v, "LIVE_PASS evidence: " + live[-1]["path"]
    if any(str(e["gate"]).startswith("FAIL") for e in evidence):
        return "PARTIAL_LENSVV", "lens_visual_check FAIL in evidence"
    if evidence:
        return "PARTIAL_LENSVV", "only %s (no LIVE_PASS @600x600)" % evidence[-1]["gate"].split("(")[0]
    return "PARTIAL_LENSVV", "no lens_visual_check evidence (results.json) since run start"


def run_mentions_lens(stdout_text: str, extra_dirs: list[Path]) -> bool:
    """lensattr-20261019: did THIS run touch/mention a lens file? stdout or its own evidence patches."""
    if LENS_PATH_RE.search(stdout_text) or re.search(r"(?i)receiver\.js", stdout_text):
        return True
    for d in extra_dirs:
        try:
            for p in list(d.rglob("*.patch"))[:50] + list(d.rglob("*.diff"))[:50]:
                try:
                    if p.stat().st_size <= 4_000_000 and LENS_PATH_RE.search(p.read_text(encoding="utf-8", errors="replace")):
                        return True
                except OSError:
                    pass
        except OSError:
            pass
    return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--verdict", required=True)
    ap.add_argument("--brief", default="", help="PROMPT.txt or brief file")
    ap.add_argument("--stdout", default="", help="run stdout (optional, for evidence dir hints)")
    ap.add_argument("--since", type=float, default=0.0, help="run start, epoch seconds (default: brief mtime)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        text = Path(a.brief).read_text(encoding="utf-8", errors="replace") if a.brief else ""
        since = a.since or (Path(a.brief).stat().st_mtime - 5 if a.brief else time.time() - 3600)
        by_brief = brief_touches_lens(text)
        by_mtime = files_touched_since(since)
        extra = []
        st = None
        if a.stdout and Path(a.stdout).is_file():
            st = Path(a.stdout).read_text(encoding="utf-8", errors="replace")
            for m in re.finditer(r"data[/\\]agent-handoff[/\\][\w.\-/\\]+", st):
                p = ROOT / m.group(0).replace("\\", "/").rstrip("/.")
                if p.is_dir() and p != ROOT / "data" / "agent-handoff" and (ROOT / "data" / "agent-handoff") in p.parents:
                    extra.append(p)
        # lensattr-20261019: with up to 6 concurrent runs + Codex landing lens files, a lens-file mtime
        # inside the run window is only this run's if its stdout/evidence patches mention a lens file.
        # No stdout -> old conservative behaviour (count every mtime hit).
        # lensguard-staged-20261101: a forbid-scope brief can never own live lens mtime hits.
        attributed, unattributed = filter_attributed(by_mtime, by_brief, text, st, extra)
        by_mtime = attributed
        touched = by_brief or bool(by_mtime)
        ev = find_evidence(since, extra)
        new, why = decide(a.verdict, touched, ev)
        rep = {"schema": "lens-evidence-guard.v1", "in": a.verdict, "out": new, "why": why,
               "touchedByBrief": by_brief, "touchedFiles": by_mtime,
               "touchedFilesUnattributed": unattributed, "evidence": ev}
        print(json.dumps(rep, ensure_ascii=False) if a.json else "LENSVV %s -> %s | %s" % (a.verdict, new, why))
        print("VERDICT %s" % new)
    except Exception as e:  # never break the caller
        print("LENSVV_GUARD_ERROR %s" % e)
        print("VERDICT %s" % a.verdict)
    return 0


if __name__ == "__main__":
    sys.exit(main())
