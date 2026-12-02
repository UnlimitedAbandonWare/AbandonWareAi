# -*- coding: utf-8 -*-
"""session_inventory_fast.py -- parallel high-throughput scanner for ~/.codex/sessions/**/*.jsonl.

Drop-in performance replacement for
data/agent-handoff/codex-cleanup-20261116/d1-session-inventory/inventory_sessions.py.

Design goals:
  1. Identical classification semantics and aggregate output (0% drift vs legacy script
     on the same directory snapshot; only generated_at/timing/engine keys differ).
  2. ProcessPoolExecutor fan-out across cores for the CPU-bound JSONL sampling work.
  3. Bounded chunked streaming I/O: head <= HEAD_BYTES, tail <= TAIL_BYTES, IO_CHUNK
     sized reads -- memory per file is capped regardless of file size.
  4. CLI: --root --out --workers --benchmark (and --list for an explicit file list).

Parity notes (must stay true):
  * Head sample = read HEAD_BYTES+1 truncated to HEAD_BYTES; when size > HEAD_BYTES
    the last head line is dropped unconditionally (lines = lines[:-1]).
  * Tail sample = last TAIL_BYTES; when sampled, the first tail line is dropped
    unconditionally (t_lines = t_lines[1:] when t_lines non-empty).
  * event_msg payload types are appended even when missing/None -- a trailing
    payload-less event_msg ends the reverse scan with last_evt=None -> "no_event".
  * end_state histogram and eof counter only see files that reach the tail pass
    (zero_byte / unreadable / stat_failed never enter it).
  * Aggregates are merged in sorted file order so Counter tie-order matches the
    legacy single-thread pass bit for bit.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from typing import Any, Dict, Iterable, List, Optional, Tuple

HEAD_BYTES = 1024 * 1024  # 1 MiB head sample per file
TAIL_BYTES = 256 * 1024   # 256 KiB tail sample for end-state classification
IO_CHUNK = 256 * 1024     # bounded streaming read unit
TINY = 1024
EVENT_TYPES = {"event_msg", "response_item", "turn_context"}
OLD_CUTOFF = "2026-11-09"  # <= this session-date counts as >=7 days old on 2026-11-16
LARGE = 1024 * 1024
TERMINAL_OK = {"task_complete", "turn_aborted"}
BUCKETS = ["0", "<1KB", "1-10KB", "10-100KB", "100KB-1MB", "1-10MB", ">10MB"]


def session_date(rel_path: str) -> str:
    parts = rel_path.replace("\\", "/").split("/")
    if len(parts) >= 4:
        return "-".join(parts[:3])
    return ""


def bucket(sz: int) -> str:
    if sz == 0:
        return "0"
    if sz < 1024:
        return "<1KB"
    if sz < 10 * 1024:
        return "1-10KB"
    if sz < 100 * 1024:
        return "10-100KB"
    if sz < 1024 * 1024:
        return "100KB-1MB"
    if sz < 10 * 1024 * 1024:
        return "1-10MB"
    return ">10MB"


def _read_head(fh) -> bytes:
    """Chunked bounded read equivalent to fh.read(HEAD_BYTES + 1)[:HEAD_BYTES]."""
    parts: List[bytes] = []
    remaining = HEAD_BYTES + 1
    while remaining > 0:
        chunk = fh.read(min(IO_CHUNK, remaining))
        if not chunk:
            break
        parts.append(chunk)
        remaining -= len(chunk)
    return b"".join(parts)[:HEAD_BYTES]


def _read_tail(fh, size: int) -> bytes:
    """Chunked bounded read of the last TAIL_BYTES (identical to seek+read)."""
    fh.seek(max(0, size - TAIL_BYTES))
    parts: List[bytes] = []
    remaining = TAIL_BYTES
    while remaining > 0:
        chunk = fh.read(min(IO_CHUNK, remaining))
        if not chunk:
            break
        parts.append(chunk)
        remaining -= len(chunk)
    return b"".join(parts)


def _process_single_file(args: Tuple[str, str]) -> Dict[str, Any]:
    """Worker: classify one .jsonl exactly like the legacy loop body.

    Returns {"rec": <legacy-shaped rec or stat_failed marker>,
             "type_hist": {record_type: count}, "io_bytes": int}.
    """
    full_path, root_dir = args
    rel = os.path.relpath(full_path, root_dir).replace("\\", "/")
    d = session_date(rel)

    try:
        st = os.stat(full_path)
    except OSError as e:
        return {"rec": {"stat_failed": True, "path": rel, "error": str(e)},
                "type_hist": {}, "io_bytes": 0}

    size = st.st_size
    rec: Dict[str, Any] = {
        "path": rel,
        "size": size,
        "date": d,
        "mtime": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
    }
    if size == 0:
        rec["category"] = "zero_byte"
        return {"rec": rec, "type_hist": {}, "io_bytes": 0}

    sampled = size > HEAD_BYTES
    n_valid = n_lines = n_events = n_meta = n_bad = 0
    type_hist: Dict[str, int] = collections.Counter()
    try:
        with open(full_path, "rb") as fh:
            buf = _read_head(fh)
            tbuf = _read_tail(fh, size) if sampled else buf
    except OSError as e:
        rec["category"] = "unreadable"
        rec["error"] = str(e)
        return {"rec": rec, "type_hist": {}, "io_bytes": 0}

    io_bytes = len(buf) + (len(tbuf) if sampled else 0)

    lines = buf.split(b"\n")
    if sampled:
        lines = lines[:-1]  # tail is a read-boundary artifact, not real truncation
    for line in lines:
        line = line.strip()
        if not line:
            continue
        n_lines += 1
        try:
            obj = json.loads(line)
            n_valid += 1
            t = obj.get("type", "?")
            type_hist[t] += 1
            if t in EVENT_TYPES:
                n_events += 1
            if t == "session_meta":
                n_meta += 1
        except Exception:
            n_bad += 1

    # --- tail pass: end-state classification (verbatim legacy semantics) -------
    t_lines = tbuf.split(b"\n")
    if sampled and t_lines:
        t_lines = t_lines[1:]  # first tail line may be cut mid-line by the seek
    last_rec_type = None
    tail_events: List[Any] = []
    last_nonempty = None
    for line in t_lines:
        line = line.strip()
        if not line:
            continue
        last_nonempty = line
        try:
            obj = json.loads(line)
            last_rec_type = obj.get("type")
            if last_rec_type == "event_msg":
                pt = (obj.get("payload") or {}).get("type")
                tail_events.append(pt)
        except Exception:
            pass
    eof_bad = False
    if last_nonempty is not None:
        try:
            json.loads(last_nonempty)
        except Exception:
            eof_bad = True
    last_evt = None
    for pt in reversed(tail_events):
        if pt != "token_count":
            last_evt = pt
            break
    else:
        last_evt = tail_events[-1] if tail_events else None

    rec["eof_truncated"] = eof_bad
    rec["last_event"] = last_evt if last_evt else ("no_event_in_tail" if sampled else "no_event")
    rec["last_record_type"] = last_rec_type

    if n_valid == 0:
        c = "unparseable"
    elif n_events == 0:
        c = "meta_only"
    elif size < TINY:
        c = "tiny_residue"
    else:
        c = "normal"
    rec.update(category=c, lines_sampled=n_lines, valid_records=n_valid,
               bad_records=n_bad, events=n_events, meta=n_meta, sampled=sampled)
    return {"rec": rec, "type_hist": dict(type_hist), "io_bytes": io_bytes}


class _CpuSampler:
    """Background psutil sampler: machine % and this process-tree's CPU seconds."""

    def __init__(self, interval: float = 0.05):
        self.interval = interval
        self.machine_samples: List[float] = []
        self.proc_cpu_seconds = 0.0
        self._stop = False
        self._thread = None
        self._ok = False
        try:
            import psutil  # noqa: F401
            self._ok = True
        except Exception:
            self._ok = False

    def _tree_cpu_seconds(self, psutil) -> float:
        total = 0.0
        try:
            me = psutil.Process(os.getpid())
            procs = [me] + me.children(recursive=True)
            for p in procs:
                try:
                    t = p.cpu_times()
                    total += t.user + t.system
                except Exception:
                    pass
        except Exception:
            pass
        return total

    def _run(self):
        import psutil
        prev_tree = self._tree_cpu_seconds(psutil)
        while not self._stop:
            self.machine_samples.append(psutil.cpu_percent(interval=self.interval))
            cur = self._tree_cpu_seconds(psutil)
            if cur >= prev_tree:
                self.proc_cpu_seconds += cur - prev_tree
            prev_tree = cur

    def __enter__(self):
        if self._ok:
            import threading
            self._stop = False
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc):
        if self._thread is not None:
            self._stop = True
            self._thread.join(timeout=2.0)

    def report(self, wall_sec: float, workers: int) -> Dict[str, Any]:
        ncpu = os.cpu_count() or 1
        util = (self.proc_cpu_seconds / wall_sec) if wall_sec > 0 else 0.0
        return {
            "cpu_util_pct_process_tree": round(util / ncpu * 100.0, 1),
            "avg_busy_cores_process_tree": round(util, 2),
            "cpu_util_pct_machine_mean": round(sum(self.machine_samples) / len(self.machine_samples), 1)
            if self.machine_samples else None,
            "workers": workers,
            "cpu_count": ncpu,
        }


def discover_files(root_dir: str, explicit_list: Optional[str] = None
                   ) -> Tuple[List[str], int]:
    files: List[str] = []
    walk_dirs = 0
    if explicit_list:
        with open(explicit_list, "r", encoding="utf-8") as fh:
            files = [ln.strip() for ln in fh if ln.strip()]
        files.sort()
        return files, 0
    for dirpath, _dirs, names in os.walk(root_dir):
        walk_dirs += 1
        for n in names:
            if n.endswith(".jsonl"):
                files.append(os.path.join(dirpath, n))
    files.sort()
    return files, walk_dirs


def scan_sessions(root_dir: str, workers: Optional[int] = None,
                  explicit_list: Optional[str] = None,
                  benchmark: bool = False) -> Dict[str, Any]:
    t0 = time.perf_counter()
    files, walk_dirs = discover_files(root_dir, explicit_list)
    t_discovery = time.perf_counter() - t0

    worker_count = workers if workers and workers > 0 else (os.cpu_count() or 4)
    tasks = [(p, root_dir) for p in files]

    recs: List[Dict[str, Any]] = []
    stat_failed: List[Dict[str, Any]] = []
    type_hist = collections.Counter()
    io_bytes_total = 0

    t1 = time.perf_counter()
    with _CpuSampler() as sampler:
        if worker_count <= 1:
            results: Iterable[Dict[str, Any]] = map(_process_single_file, tasks)
        else:
            pool = ProcessPoolExecutor(max_workers=worker_count)
            results = pool.map(_process_single_file, tasks, chunksize=1)
        try:
            for r in results:
                rec = r["rec"]
                if rec.pop("stat_failed", False):
                    stat_failed.append({"path": rec["path"], "error": rec.get("error", "")})
                    continue
                recs.append(rec)
                type_hist.update(r["type_hist"])
                io_bytes_total += r["io_bytes"]
        finally:
            if worker_count > 1:
                pool.shutdown(wait=True)
    t_processing = time.perf_counter() - t1
    total_time = time.perf_counter() - t0

    # ---- aggregates (merged in sorted file order, like the legacy pass) -------
    agg_day = collections.defaultdict(lambda: [0, 0])
    hist = collections.OrderedDict((b, [0, 0]) for b in BUCKETS)
    cat = collections.defaultdict(lambda: [0, 0])
    end_hist = collections.Counter()
    eof_truncated_cnt = 0
    safe_delete: List[Dict[str, Any]] = []
    old_large: List[Dict[str, Any]] = []
    old_small: List[Dict[str, Any]] = []
    unclosed: List[Dict[str, Any]] = []

    for r in recs:
        size = r["size"]
        d = r["date"]
        agg_day[d][0] += 1
        agg_day[d][1] += size
        hist[bucket(size)][0] += 1
        hist[bucket(size)][1] += size
        cat[r["category"]][0] += 1
        cat[r["category"]][1] += size
        if "last_event" in r:  # only files that reached the tail pass
            end_hist[r["last_event"]] += 1
        if r.get("eof_truncated"):
            eof_truncated_cnt += 1

        old = r["date"] <= OLD_CUTOFF if r["date"] else False
        if r["category"] in ("zero_byte", "unparseable", "meta_only",
                             "unreadable", "tiny_residue"):
            r2 = dict(r)
            r2["reason"] = r["category"]
            safe_delete.append(r2)
            continue
        if r.get("eof_truncated") or (
            r.get("last_event") not in TERMINAL_OK
            and not str(r.get("last_event", "")).startswith("no_event")
        ):
            unclosed.append(dict(r, reason="unclosed_or_abnormal_end:" + str(r.get("last_event"))))
        if old and r["size"] >= LARGE:
            old_large.append(dict(r, reason="age>=7d_and_size>=1MB"))
        elif old and r["size"] < 4 * 1024:
            old_small.append(dict(r, reason="age>=7d_and_size<4KB"))

    _all: Dict[str, Dict[str, Any]] = {}
    for r in safe_delete + unclosed + old_large + old_small:
        _all[r["path"]] = r
    dedup_bytes = sum(r["size"] for r in _all.values())

    def mb(b: int) -> float:
        return round(b / 1048576.0, 2)

    total_bytes = sum(r["size"] for r in recs)

    summary: Dict[str, Any] = {
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "root": root_dir,
        "total_files": len(recs),
        "walk_dirs": walk_dirs,
        "stat_failed": stat_failed,
        "total_bytes": total_bytes,
        "total_mb": mb(total_bytes),
        "per_day": {d: {"files": v[0], "bytes": v[1], "mb": mb(v[1])}
                    for d, v in sorted(agg_day.items())},
        "size_histogram": {b: {"files": v[0], "bytes": v[1], "mb": mb(v[1])}
                           for b, v in hist.items()},
        "categories": {c: {"files": v[0], "bytes": v[1], "mb": mb(v[1])}
                       for c, v in sorted(cat.items())},
        "record_type_histogram_head_sample": dict(type_hist.most_common()),
        "end_state_histogram": dict(end_hist.most_common()),
        "eof_truncated_files": eof_truncated_cnt,
        "anomaly_unclosed_sessions": {
            "files": len(unclosed),
            "bytes": sum(r["size"] for r in unclosed),
            "mb": mb(sum(r["size"] for r in unclosed)),
        },
        "old_cutoff_date": OLD_CUTOFF,
        "recommend_delete_safe": {
            "files": len(safe_delete),
            "bytes": sum(r["size"] for r in safe_delete),
            "mb": mb(sum(r["size"] for r in safe_delete)),
        },
        "review_old_large_ge7d_ge1mb": {
            "files": len(old_large),
            "bytes": sum(r["size"] for r in old_large),
            "mb": mb(sum(r["size"] for r in old_large)),
        },
        "review_old_small_ge7d_lt4kb": {
            "files": len(old_small),
            "bytes": sum(r["size"] for r in old_small),
            "mb": mb(sum(r["size"] for r in old_small)),
        },
        "recommended_total_delete_or_review": {
            "files": len(_all),
            "bytes": dedup_bytes,
            "mb": mb(dedup_bytes),
        },
    }
    summary["engine"] = {
        "name": "session_inventory_fast.py",
        "mode": "process_pool" if worker_count > 1 else "sequential",
        "workers": worker_count,
        "io_chunk_bytes": IO_CHUNK,
        "head_bytes": HEAD_BYTES,
        "tail_bytes": TAIL_BYTES,
    }
    summary["timing"] = {
        "discovery_sec": round(t_discovery, 3),
        "processing_sec": round(t_processing, 3),
        "total_sec": round(total_time, 3),
        "scanned_bytes": total_bytes,
        "sampled_read_bytes": io_bytes_total,
        "throughput_scan_mb_per_sec": round((total_bytes / 1048576.0) / total_time, 2)
        if total_time > 0 else 0.0,
        "throughput_read_mb_per_sec": round((io_bytes_total / 1048576.0) / total_time, 2)
        if total_time > 0 else 0.0,
    }
    if benchmark:
        summary["benchmark"] = sampler.report(t_processing, worker_count)

    candidates = {
        "summary": summary,
        "recommend_delete_safe": safe_delete,
        "anomaly_unclosed_sessions": unclosed,
        "review_old_large_ge7d_ge1mb": old_large,
        "review_old_small_ge7d_lt4kb": old_small,
    }
    return {"summary": summary, "candidates": candidates}


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Parallel high-performance codex session inventory "
                    "(semantics identical to inventory_sessions.py)")
    ap.add_argument("--root", default=os.path.expanduser(r"~\.codex\sessions"),
                    help="sessions root directory")
    ap.add_argument("--out", default=".",
                    help="output directory for fast_summary.json / fast_candidates.json")
    ap.add_argument("--workers", type=int, default=0,
                    help="worker processes (default: cpu_count; 1 = sequential, no pool)")
    ap.add_argument("--benchmark", action="store_true",
                    help="attach CPU utilization + throughput benchmark block")
    ap.add_argument("--list", default=None,
                    help="optional UTF-8 file with one absolute .jsonl path per line "
                         "(scan exactly this set, skipping os.walk)")
    args = ap.parse_args()

    result = scan_sessions(args.root, workers=args.workers,
                           explicit_list=args.list, benchmark=args.benchmark)
    summary = result["summary"]

    os.makedirs(args.out, exist_ok=True)
    cand_path = os.path.join(args.out, "fast_candidates.json")
    sum_path = os.path.join(args.out, "fast_summary.json")
    with open(cand_path, "w", encoding="utf-8") as fh:
        json.dump(result["candidates"], fh, ensure_ascii=False, indent=1)
    with open(sum_path, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1)

    print(json.dumps({
        "status": "PASS",
        "summary_path": sum_path,
        "candidates_path": cand_path,
        "total_files": summary["total_files"],
        "total_mb": summary["total_mb"],
        "timing": summary["timing"],
        "categories": summary["categories"],
        "end_state_histogram": summary["end_state_histogram"],
        "eof_truncated_files": summary["eof_truncated_files"],
        "anomaly_unclosed_sessions": summary["anomaly_unclosed_sessions"],
        "recommend_delete_safe": summary["recommend_delete_safe"],
        "review_old_large_ge7d_ge1mb": summary["review_old_large_ge7d_ge1mb"],
        "recommended_total_delete_or_review": summary["recommended_total_delete_or_review"],
        "benchmark": summary.get("benchmark"),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
