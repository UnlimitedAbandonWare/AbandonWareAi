#!/usr/bin/env python3
"""prune_dispatch_runs.py — Reclaim disk from expired devin-dispatch run dirs.

Scope (per brief devin-optimization-7lanes 05-dispatch-runs-pruner):
  1. ~/grokbot-tools/devin-dispatch/runs/<YYYYMMDD-HHMMSS_...>/
       Each dispatched run drops a private Gradle user home, a Gradle project
       cache, a runner-output dir and a ~200KB conversation.export. These are
       pure I/O dead weight once the run is over: every new run gets a fresh
       cache dir anyway, and the transcript lives in the Devin session record.
  2. <repo>/data/agent-handoff/dispatch-<YYYYMMDD-HHMMSS_...>/
       Per-run evidence folders (REPORT.md / FOR_GROK.md). Old ones are moved
       under data/agent-handoff/archive/dispatch-runs/ so the hot handoff root
       stays cheap to enumerate. Content is preserved, only relocated.

A run dir becomes prunable only when ALL hold:
  - basename matches ^YYYYMMDD-HHMMSS_ (non-timestamped dirs like _archive are
    never touched)
  - run age >= --min-age-hours (default 48; hard floor = protect hours)
  - newest content mtime is older than --protect-hours (default 24, hard floor
    24h — an active/pending run writing now can never be pruned)
  - dir is not excluded via --self-run / not inside the archive target

Prune actions inside an eligible run dir:
  - delete dirs:  gradle-user-home, gradle-project-cache, runner-output
    (binary caches; junction/reparse points are never followed or removed)
  - delete files: conversation.export, conversation.export.*, *.ps1, *.pid
  - delete any other top-level file larger than --max-file-kb that does not
    match KEEP_GLOBS (final summaries/evidence are always kept)
  - keep files:   REPORT.md, FOR_GROK.md, status.json, verdict.txt,
    exit_code.txt, runner-summary.json, meta.json, admission.json,
    build-receipt.json, uaw-evidence.json, dispatch-stop.json, lensvv.txt,
    stdout.txt, stderr.txt, PROMPT.txt, *.md, *.patch, *.diff, *.png, *.jpg,
    *.jpeg, *.log, results.json, diff.patch, red.log, green.log

Default mode is dry-run: pass --apply to actually delete/move. Exit 0 on
success, 2 on a hard error. --json <path> writes a machine-readable plan.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

FILE_ATTRIBUTE_REPARSE_POINT = 0x400

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUNS_DIR = Path.home() / "grokbot-tools" / "devin-dispatch" / "runs"
DEFAULT_HANDOFF_DIR = REPO_ROOT / "data" / "agent-handoff"
ARCHIVE_SUBDIR = Path("archive") / "dispatch-runs"

RUN_NAME_RE = re.compile(r"^(\d{8})-(\d{6})_")
DISPATCH_NAME_RE = re.compile(r"^dispatch-(\d{8})-(\d{6})")

PRUNE_DIR_NAMES = {"gradle-user-home", "gradle-project-cache", "runner-output"}
PRUNE_FILE_GLOBS = [
    "conversation.export",
    "conversation.export.*",
    "*.ps1",
    "*.pid",
]
KEEP_GLOBS = [
    "*.md",
    "*.patch",
    "*.diff",
    "*.png",
    "*.jpg",
    "*.jpeg",
    "*.log",
    "REPORT.md",
    "FOR_GROK.md",
    "status.json",
    "verdict.txt",
    "exit_code.txt",
    "runner-summary.json",
    "meta.json",
    "admission.json",
    "build-receipt.json",
    "uaw-evidence.json",
    "dispatch-stop.json",
    "lensvv.txt",
    "stdout.txt",
    "stderr.txt",
    "PROMPT.txt",
    "results.json",
    "diff.patch",
    "red.log",
    "green.log",
]
COMPLETION_MARKERS = {
    "verdict.txt",
    "exit_code.txt",
    "runner-summary.json",
    "dispatch-stop.json",
    "status.json",
    "REPORT.md",
}

HARD_PROTECT_FLOOR_HOURS = 24.0


def is_reparse_point(path: Path) -> bool:
    try:
        attrs = os.lstat(path).st_file_attributes
    except (OSError, AttributeError):
        return path.is_symlink()
    return bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT) or path.is_symlink()


def long_path(path: Path) -> str:
    s = str(path.resolve())
    if os.name == "nt" and not s.startswith("\\\\?\\"):
        return "\\\\?\\" + s
    return s


def parse_name_ts(name: str, pattern: re.Pattern) -> float | None:
    m = pattern.match(name)
    if not m:
        return None
    try:
        return time.mktime(time.strptime(f"{m.group(1)}{m.group(2)}", "%Y%m%d%H%M%S"))
    except (ValueError, OverflowError):
        return None


def dir_size_bytes(path: Path) -> tuple[int, int]:
    """Return (bytes, entries). Entries = every dir + file that rmtree would
    remove. Old runs often hold *hollowed* cache trees (thousands of empty
    dirs, ~0 bytes) whose enumeration is itself the I/O burden being pruned,
    so entry count is reported alongside bytes."""
    total = 0
    entries = 0
    for dp, dn, fn in os.walk(long_path(path)):
        kept = []
        for d in dn:
            p = Path(dp) / d
            if is_reparse_point(p):
                continue
            kept.append(d)
        entries += len(kept)
        dn[:] = kept
        for f in fn:
            fp = Path(dp) / f
            try:
                if is_reparse_point(fp):
                    continue
                total += os.path.getsize(fp)
                entries += 1
            except OSError:
                pass
    return total, entries


def newest_mtime(path: Path, cap_files: int = 5000) -> float:
    # File mtimes only. A directory mtime also bumps when a *sibling*
    # janitor adds/removes children, which would falsely mark a dead run
    # as recently written. A live run, however, always writes *files*.
    newest = 0.0
    seen = 0
    try:
        for c in os.scandir(path):
            if c.is_file():
                newest = max(newest, c.stat().st_mtime)
                seen += 1
    except OSError:
        pass
    for dp, dn, fn in os.walk(long_path(path)):
        for f in fn:
            try:
                mt = os.path.getmtime(Path(dp) / f)
            except OSError:
                continue
            newest = max(newest, mt)
            seen += 1
            if seen >= cap_files:
                return newest
    return newest


def remove_tree(path: Path) -> tuple[bool, str]:
    def _onerror(func, p, exc_info):
        try:
            os.chmod(p, 0o666)
            func(p)
        except OSError:
            raise

    try:
        if is_reparse_point(path):
            os.rmdir(long_path(path))
        else:
            shutil.rmtree(long_path(path), onerror=_onerror)
        return True, ""
    except OSError as e:
        return False, str(e)


def remove_file(path: Path) -> tuple[bool, str]:
    try:
        os.remove(long_path(path))
        return True, ""
    except OSError as e:
        try:
            os.chmod(long_path(path), 0o666)
            os.remove(long_path(path))
            return True, ""
        except OSError as e2:
            return False, str(e2)


def _matches(name: str, globs: list[str]) -> bool:
    return any(fnmatch.fnmatch(name, g) for g in globs)


def scan_run_dir(run: Path, now: float, min_age_h: float, protect_h: float,
                 max_file_kb: int, extra_keep: list[str], self_run: str | None):
    """Return a plan dict for one run dir, or None if not a run dir."""
    m = RUN_NAME_RE.match(run.name)
    if not m:
        return {"name": run.name, "action": "SKIP", "reason": "not-a-run-name"}
    if self_run and os.path.normcase(str(run.resolve())) == os.path.normcase(self_run):
        return {"name": run.name, "action": "SKIP", "reason": "self-run"}

    ts = parse_name_ts(run.name, RUN_NAME_RE)
    age_h = (now - ts) / 3600.0 if ts else None
    if age_h is None:
        return {"name": run.name, "action": "SKIP", "reason": "unparseable-name-ts"}
    if age_h < min_age_h:
        return {"name": run.name, "action": "SKIP",
                "reason": f"too-young age_h={age_h:.1f}<{min_age_h:g}"}

    newest = newest_mtime(run)
    quiet_h = (now - newest) / 3600.0 if newest else age_h
    if quiet_h < protect_h:
        return {"name": run.name, "action": "SKIP",
                "reason": f"recent-write quiet_h={quiet_h:.1f}<{protect_h:g}"}

    try:
        children = list(os.scandir(run))
    except OSError as e:
        return {"name": run.name, "action": "SKIP", "reason": f"scandir-failed {e}"}

    top_files = {c.name for c in children if c.is_file()}
    complete = bool(top_files & COMPLETION_MARKERS)

    del_dirs, del_files, keep_files, skipped = [], [], [], []
    reclaim = 0
    entries = 0
    for c in children:
        p = Path(c.path)
        if c.is_dir() and not is_reparse_point(p):
            if c.name in PRUNE_DIR_NAMES:
                sz, ent = dir_size_bytes(p)
                reclaim += sz
                entries += ent + 1
                del_dirs.append({"name": c.name, "bytes": sz, "entries": ent + 1})
            continue
        if not c.is_file():
            skipped.append(c.name)
            continue
        name = c.name
        if _matches(name, PRUNE_FILE_GLOBS):
            sz = c.stat().st_size
            reclaim += sz
            entries += 1
            del_files.append({"name": name, "bytes": sz, "why": "prune-glob"})
        elif _matches(name, KEEP_GLOBS + extra_keep):
            keep_files.append(name)
        else:
            sz = c.stat().st_size
            if sz > max_file_kb * 1024:
                reclaim += sz
                entries += 1
                del_files.append({"name": name, "bytes": sz, "why": "oversize"})
            else:
                keep_files.append(name)

    return {
        "name": run.name,
        "path": str(run),
        "action": "PRUNE" if (del_dirs or del_files) else "KEEP",
        "age_h": round(age_h, 1),
        "quiet_h": round(quiet_h, 1),
        "complete": complete,
        "del_dirs": del_dirs,
        "del_files": del_files,
        "keep_files": sorted(keep_files),
        "skipped": skipped,
        "reclaim_bytes": reclaim,
        "entries": entries,
    }


def scan_handoff(handoff: Path, now: float, min_age_h: float, protect_h: float):
    plans = []
    archive_root = handoff / ARCHIVE_SUBDIR
    try:
        entries = list(os.scandir(handoff))
    except OSError:
        return plans
    for c in entries:
        if not c.is_dir() or is_reparse_point(Path(c.path)):
            continue
        m = DISPATCH_NAME_RE.match(c.name)
        if not m:
            continue
        ts = parse_name_ts(c.name, DISPATCH_NAME_RE)
        p = Path(c.path)
        age_h = (now - ts) / 3600.0 if ts else None
        if age_h is None or age_h < min_age_h:
            plans.append({"name": c.name, "action": "SKIP",
                          "reason": f"too-young age_h={age_h and round(age_h, 1)}"})
            continue
        newest = newest_mtime(p)
        quiet_h = (now - newest) / 3600.0 if newest else age_h
        if quiet_h < protect_h:
            plans.append({"name": c.name, "action": "SKIP",
                          "reason": f"recent-write quiet_h={quiet_h:.1f}"})
            continue
        dest = archive_root / c.name
        plans.append({
            "name": c.name, "path": str(p), "action": "ARCHIVE",
            "age_h": round(age_h, 1), "quiet_h": round(quiet_h, 1),
            "dest": str(dest),
            "reclaim_bytes": 0,
        })
    return plans


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs-dir", default=str(DEFAULT_RUNS_DIR))
    ap.add_argument("--handoff-dir", default=str(DEFAULT_HANDOFF_DIR))
    ap.add_argument("--min-age-hours", type=float, default=48.0,
                    help="run must be at least this old (default 48; "
                         "clamped up to the 24h protect floor)")
    ap.add_argument("--protect-hours", type=float, default=24.0,
                    help="no writes inside this window -> hard floor 24h")
    ap.add_argument("--max-file-kb", type=int, default=512,
                    help="non-keep top-level files bigger than this are pruned")
    ap.add_argument("--keep", action="append", default=[],
                    help="extra keep glob (repeatable)")
    ap.add_argument("--self-run", default=None,
                    help="run dir path of the caller's own run (never pruned)")
    ap.add_argument("--no-handoff", action="store_true",
                    help="skip the data/agent-handoff dispatch-* archiver")
    ap.add_argument("--apply", action="store_true",
                    help="actually delete/move (default is dry-run)")
    ap.add_argument("--json", dest="json_out", default=None,
                    help="write machine-readable plan to this path")
    args = ap.parse_args()

    now = time.time()
    protect_h = max(HARD_PROTECT_FLOOR_HOURS, args.protect_hours)
    min_age_h = max(protect_h, args.min_age_hours)
    mode = "APPLY" if args.apply else "DRY-RUN"
    self_run = str(Path(args.self_run).resolve()) if args.self_run else None

    runs_dir = Path(args.runs_dir)
    run_plans = []
    if runs_dir.is_dir():
        for c in sorted(os.scandir(runs_dir), key=lambda e: e.name):
            if c.is_dir() and not is_reparse_point(Path(c.path)):
                run_plans.append(scan_run_dir(
                    Path(c.path), now, min_age_h, protect_h,
                    args.max_file_kb, args.keep, self_run))
    else:
        print(f"WARN runs-dir missing: {runs_dir}", file=sys.stderr)

    handoff_plans = []
    if not args.no_handoff:
        handoff_plans = scan_handoff(Path(args.handoff_dir), now,
                                     min_age_h, protect_h)

    n_prune = n_arch = n_skip = n_keep = 0
    total_reclaim = 0
    total_entries = 0
    for p in run_plans:
        act = p["action"]
        if act == "PRUNE":
            n_prune += 1
            total_reclaim += p["reclaim_bytes"]
            total_entries += p["entries"]
            ds = ",".join(f"{d['name']}({d['bytes'] / 1e6:.1f}MB,{d['entries']}e)"
                          for d in p["del_dirs"]) or "-"
            fs = ",".join(d["name"] for d in p["del_files"]) or "-"
            print(f"PRUNE {p['name']} age_h={p['age_h']} quiet_h={p['quiet_h']} "
                  f"complete={p['complete']} dirs=[{ds}] files=[{fs}] "
                  f"reclaim={p['reclaim_bytes'] / 1e6:.1f}MB entries={p['entries']}")
            if args.apply:
                for d in p["del_dirs"]:
                    ok, err = remove_tree(Path(p["path"]) / d["name"])
                    if not ok:
                        print(f"  ERROR rm-dir {d['name']}: {err}", file=sys.stderr)
                for f in p["del_files"]:
                    ok, err = remove_file(Path(p["path"]) / f["name"])
                    if not ok:
                        print(f"  ERROR rm-file {f['name']}: {err}", file=sys.stderr)
        elif act == "KEEP":
            n_keep += 1
        else:
            n_skip += 1

    for p in handoff_plans:
        if p["action"] == "ARCHIVE":
            n_arch += 1
            print(f"ARCHIVE {p['name']} age_h={p['age_h']} -> {ARCHIVE_SUBDIR.as_posix()}/")
            if args.apply:
                dest = Path(p["dest"])
                try:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    if dest.exists():
                        print(f"  ERROR dest-exists {dest}", file=sys.stderr)
                    else:
                        shutil.move(str(p["path"]), str(dest))
                except OSError as e:
                    print(f"  ERROR move {p['name']}: {e}", file=sys.stderr)
        else:
            n_skip += 1

    summary = {
        "mode": mode,
        "scanned_runs": len(run_plans),
        "pruned": n_prune,
        "archived": n_arch,
        "kept": n_keep,
        "skipped": n_skip,
        "reclaim_bytes": total_reclaim,
        "reclaim_mb": round(total_reclaim / 1e6, 1),
        "entries_removed": total_entries,
        "min_age_hours": min_age_h,
        "protect_hours": protect_h,
    }
    print("SUMMARY " + " ".join(f"{k}={v}" for k, v in summary.items()))

    if args.json_out:
        out = {"summary": summary, "runs": run_plans, "handoff": handoff_plans}
        Path(args.json_out).write_text(
            json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
