#!/usr/bin/env python3
"""compact_codex_desktop_cache.py — Reclaim Codex Desktop app cache/log disk
and offer a safe EmptyWorkingSet trim for bloated codex* processes.

Scope (per brief devin-optimization-7lanes 04-codex-cache-compact):
  Roots scanned (Windows app-data; configurable via --root):
    %LOCALAPPDATA%\\Codex                 (per-day codex-desktop session logs,
                                           ~1.7 GB observed 2026-11-18)
    %APPDATA%\\Codex                      (Electron userData: Cache, Code Cache,
                                           GPUCache, Dawn*Cache, Crashpad, ...)
    %LOCALAPPDATA%\\OpenAI\\Codex         (bin/runtimes + stray *.tmp-* files)
    %APPDATA%\\OpenAI\\Codex              (present in brief; missing on host -> skip)

What may be deleted (ALL must hold):
  - file lives under a "clean zone": any path segment whose lowercase name is
    in CLEAN_DIR_NAMES (cache/code cache/gpucache/dawn*/shadercache/
    cachestorage/scriptcache/crashpad/blob_storage/logs/crash dumps), and
    its extension is not a config extension (KEEP_EXTS: .json/.xml/.ini/...)
  - OR the file sits at a scan root and matches a temp pattern (*.tmp, name
    containing ".tmp-", *.dmp)
  - mtime older than --min-age-days (default 7, hard floor --protect-hours 24)
  - not a reparse point / symlink (junctions are never followed or removed)
  - not locked: rename-to-self probe succeeds, and for codex-desktop session
    logs the PID embedded in the filename is not alive

What is NEVER touched (config/auth/state, per acceptance):
  Preferences, Local State, save.json, prefs.json, window-state.json,
  browser-sidebar-local-servers.json, *.json at root, Local Storage,
  Session Storage, Session, Tabs, IndexedDB, Network (cookies), Databases,
  File System, blob_storage sibling state dirs not in CLEAN_DIR_NAMES,
  Dictionaries, web, notes, Partitions non-cache subtrees, DIPS*,
  SharedStorage*, bin/, runtimes/ executables, and any file younger than
  the protect window. Anything not whitelisted is simply not eligible —
  there is no blacklist to maintain.

Memory trim (opt-in, non-destructive):
  --trim-memory adds a phase that calls psapi.EmptyWorkingSet() on codex*
  processes whose RSS (psutil.Process().memory_info().rss) exceeds
  --trim-min-mb (default 512). Pages are only moved to the standby list and
  are faulted back on demand — this is the same operation Task Manager's
  "Empty working set" performs and cannot corrupt or kill the process.
  --trim-only runs the trim phase without the file scan.
  --pid <n> restricts trimming to one process.

Default mode is dry-run: pass --apply to actually delete files / trim.
Exit 0 on success, 2 on hard error. --json <path> writes a machine plan.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import sys
import time
from pathlib import Path

FILE_ATTRIBUTE_REPARSE_POINT = 0x400
PROCESS_SET_QUOTA = 0x0100
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

LOCALAPPDATA = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
APPDATA = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))

DEFAULT_ROOTS = [
    LOCALAPPDATA / "Codex",
    APPDATA / "Codex",
    LOCALAPPDATA / "OpenAI" / "Codex",
    APPDATA / "OpenAI" / "Codex",
]

# Directory names (lowercased) that mark a pure temp/cache zone. A file is
# eligible only if at least one path segment below the scan root matches.
CLEAN_DIR_NAMES = {
    "cache",
    "code cache",
    "gpucache",
    "shadercache",
    "grshadercache",
    "dawngraphitecache",
    "dawnwebgpucache",
    "graphitedawncache",
    "cachestorage",
    "scriptcache",
    "crashpad",
    "crash dumps",
    "blob_storage",
    "logs",
}

# Extensions never deleted even inside a clean zone (config-shaped files).
KEEP_EXTS = {".json", ".proto", ".xml", ".ini", ".cfg", ".toml", ".yaml", ".yml"}

# Root-level temp file patterns (name lowercased).
def _is_root_temp(name: str) -> bool:
    n = name.lower()
    return n.endswith(".tmp") or ".tmp-" in n or n.endswith(".dmp")

# codex-desktop-<uuid>-<pid>-t<i>-i<j>-<seq>-<n>.log
LOG_PID_RE = re.compile(
    r"^codex-desktop-[0-9a-fA-F-]+-(\d+)-t\d+-i\d+-\d+-\d+\.log$", re.IGNORECASE
)

DEFAULT_TRIM_NAME_RE = r"^codex"


def _lattrs(path: Path):
    try:
        return os.stat(path, follow_symlinks=False).st_file_attributes
    except (OSError, AttributeError):
        return 0


def _is_reparse(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
    except OSError:
        return True
    return bool(_lattrs(path) & FILE_ATTRIBUTE_REPARSE_POINT)


def _file_locked(path: Path) -> bool:
    """Rename-to-self probe: on Windows a file opened without delete sharing
    cannot be renamed, so a failed self-rename means 'in use — leave it'."""
    try:
        os.rename(path, path)
        return False
    except OSError:
        return True


def _pid_alive(pid: int) -> bool:
    try:
        import psutil

        return psutil.pid_exists(pid)
    except Exception:
        # psutil missing -> conservative: treat plausible PIDs as alive.
        return 0 < pid < 4_000_000


def _in_clean_zone(rel_parts) -> bool:
    return any(p.lower() in CLEAN_DIR_NAMES for p in rel_parts[:-1])


def scan_roots(roots, min_age_sec: float, protect_sec: float, now: float):
    """Walk each root; classify every file. Returns (plan, stats)."""
    plan = []
    stats = {
        "roots_missing": 0,
        "files_seen": 0,
        "bytes_seen": 0,
        "eligible_files": 0,
        "eligible_bytes": 0,
        "skip_young": 0,
        "skip_locked": 0,
        "skip_pid_alive": 0,
        "skip_reparse": 0,
        "skip_zone": 0,
        "errors": 0,
    }
    cutoff = now - max(min_age_sec, protect_sec)

    for root in roots:
        root = Path(root)
        if not root.exists():
            stats["roots_missing"] += 1
            continue
        if _is_reparse(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            # Never descend into reparse points / symlinks.
            kept = []
            for d in dirnames:
                dp = Path(dirpath) / d
                if _is_reparse(dp):
                    stats["skip_reparse"] += 1
                else:
                    kept.append(d)
            dirnames[:] = kept

            dpath = Path(dirpath)
            for fname in filenames:
                fpath = dpath / fname
                stats["files_seen"] += 1
                try:
                    st = os.stat(fpath, follow_symlinks=False)
                except OSError:
                    stats["errors"] += 1
                    continue
                stats["bytes_seen"] += st.st_size

                rel = fpath.relative_to(root).parts
                zone = _in_clean_zone(rel)
                root_temp = len(rel) == 1 and _is_root_temp(fname)
                if zone and fpath.suffix.lower() in KEEP_EXTS:
                    stats["skip_zone"] += 1
                    continue
                if not (zone or root_temp):
                    stats["skip_zone"] += 1
                    continue
                if st.st_mtime >= cutoff:
                    stats["skip_young"] += 1
                    continue
                if _is_reparse(fpath):
                    stats["skip_reparse"] += 1
                    continue
                m = LOG_PID_RE.match(fname)
                if m and _pid_alive(int(m.group(1))):
                    stats["skip_pid_alive"] += 1
                    continue
                if _file_locked(fpath):
                    stats["skip_locked"] += 1
                    continue
                stats["eligible_files"] += 1
                stats["eligible_bytes"] += st.st_size
                plan.append(
                    {
                        "path": str(fpath),
                        "size": st.st_size,
                        "mtime": int(st.st_mtime),
                        "zone": "zone" if zone else "root-temp",
                    }
                )
    return plan, stats


def collect_empty_dirs(roots):
    """After deletion, remove directories that are now empty AND are fully
    inside a clean zone (the clean-zone dir itself may be removed too)."""
    removed = []
    for root in roots:
        root = Path(root)
        if not root.exists() or _is_reparse(root):
            continue
        for dirpath, dirnames, filenames in os.walk(
            root, topdown=False, followlinks=False
        ):
            dpath = Path(dirpath)
            if dpath == root or _is_reparse(dpath):
                continue
            rel = dpath.relative_to(root).parts
            if not any(p.lower() in CLEAN_DIR_NAMES for p in rel):
                continue
            try:
                if not any(dpath.iterdir()):
                    dpath.rmdir()
                    removed.append(str(dpath))
            except OSError:
                pass
    return removed


def list_trim_candidates(name_re: str, min_mb: float, pid_filter):
    try:
        import psutil
    except ImportError:
        return [], "psutil not installed"
    rx = re.compile(name_re, re.IGNORECASE)
    out = []
    for p in psutil.process_iter(["pid", "name"]):
        try:
            name = p.info["name"] or ""
            if pid_filter and p.info["pid"] != pid_filter:
                continue
            if not pid_filter and not rx.search(name):
                continue
            rss = p.memory_info().rss
            out.append(
                {
                    "pid": p.info["pid"],
                    "name": name,
                    "rss_mb": round(rss / 1e6, 1),
                    "over_threshold": rss >= min_mb * 1e6,
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return out, None


def empty_working_set(pid: int):
    """Ask Windows to trim a process working set. Returns (ok, detail)."""
    if os.name != "nt":
        return False, "not-windows"
    k32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    h = k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return False, f"open-failed:{ctypes.GetLastError()}"
    try:
        ok = psapi.EmptyWorkingSet(h)
        return (bool(ok), "" if ok else f"ews-failed:{ctypes.GetLastError()}")
    finally:
        k32.CloseHandle(h)


def _rss_mb(pid: int):
    try:
        import psutil

        return round(psutil.Process(pid).memory_info().rss / 1e6, 1)
    except Exception:
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="actually delete/trim (default: dry-run)")
    ap.add_argument("--dry-run", action="store_true", help="explicit dry-run (default behavior)")
    ap.add_argument("--min-age-days", type=float, default=7.0)
    ap.add_argument("--protect-hours", type=float, default=24.0,
                    help="hard floor: nothing written in this window is touched")
    ap.add_argument("--root", action="append", default=None,
                    help="override scan roots (repeatable)")
    ap.add_argument("--trim-memory", action="store_true",
                    help="also run the EmptyWorkingSet trim phase")
    ap.add_argument("--trim-only", action="store_true",
                    help="run only the trim phase (no file scan)")
    ap.add_argument("--trim-min-mb", type=float, default=512.0,
                    help="only trim processes with RSS >= this many MB")
    ap.add_argument("--trim-name-re", default=DEFAULT_TRIM_NAME_RE,
                    help="process-name regex for trim candidates")
    ap.add_argument("--pid", type=int, default=None,
                    help="restrict trim phase to one pid")
    ap.add_argument("--json", dest="json_path", default=None,
                    help="write machine-readable plan/result to this path")
    args = ap.parse_args(argv)

    mode = "APPLY" if args.apply else "DRY"
    now = time.time()
    roots = [Path(r) for r in (args.root or DEFAULT_ROOTS)]
    result = {"mode": mode, "roots": [str(r) for r in roots], "ts": int(now)}

    if not args.trim_only:
        plan, stats = scan_roots(
            roots, args.min_age_days * 86400.0, args.protect_hours * 3600.0, now
        )
        deleted, del_bytes, errors = 0, 0, 0
        if args.apply:
            for item in plan:
                try:
                    Path(item["path"]).unlink()
                    deleted += 1
                    del_bytes += item["size"]
                except OSError:
                    errors += 1
            emptied = collect_empty_dirs(roots)
        else:
            emptied = []
        result["files"] = {
            "stats": stats,
            "plan": plan if not args.apply else None,
            "deleted": deleted,
            "deleted_bytes": del_bytes,
            "delete_errors": errors,
            "empty_dirs_removed": emptied,
        }
        print(
            f"[files] roots={len(roots)} missing={stats['roots_missing']} "
            f"seen={stats['files_seen']} ({stats['bytes_seen']/1e6:.1f}MB) "
            f"eligible={stats['eligible_files']} ({stats['eligible_bytes']/1e6:.1f}MB) "
            f"skip young={stats['skip_young']} locked={stats['skip_locked']} "
            f"pid_alive={stats['skip_pid_alive']} reparse={stats['skip_reparse']} "
            f"zone={stats['skip_zone']} err={stats['errors']}"
        )
        if args.apply:
            print(
                f"[files] APPLIED deleted={deleted} "
                f"({del_bytes/1e6:.1f}MB) errors={errors} "
                f"empty_dirs_removed={len(emptied)}"
            )
        else:
            top = sorted(plan, key=lambda x: -x["size"])[:15]
            for t in top:
                print(f"  would-delete {t['size']/1e6:8.1f}MB {t['path']}")

    if args.trim_memory or args.trim_only:
        cands, err = list_trim_candidates(
            args.trim_name_re, args.trim_min_mb, args.pid
        )
        if err:
            result["trim"] = {"error": err}
            print(f"[trim] {err}")
        else:
            results = []
            for c in cands:
                entry = dict(c)
                if not c["over_threshold"]:
                    entry["action"] = "below-threshold"
                elif not args.apply:
                    entry["action"] = "would-trim"
                else:
                    before = _rss_mb(c["pid"])
                    ok, detail = empty_working_set(c["pid"])
                    after = _rss_mb(c["pid"])
                    entry["action"] = "trimmed" if ok else f"trim-failed:{detail}"
                    entry["before_mb"] = before
                    entry["after_mb"] = after
                    if before is not None and after is not None:
                        entry["freed_mb"] = round(before - after, 1)
                results.append(entry)
            result["trim"] = {"candidates": results}
            for e in results:
                print(
                    f"[trim] pid={e['pid']:>6} {e['name']:<38} "
                    f"rss={e['rss_mb']:>8.1f}MB -> {e['action']}"
                    + (f" freed={e['freed_mb']}MB" if "freed_mb" in e else "")
                )

    if args.json_path:
        jp = Path(args.json_path)
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[json] wrote {jp}")

    elig = result.get("files", {}).get("stats", {}).get("eligible_files", 0)
    el_mb = result.get("files", {}).get("stats", {}).get("eligible_bytes", 0) / 1e6
    print(f"SUMMARY mode={mode} eligible_files={elig} eligible={el_mb:.1f}MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
