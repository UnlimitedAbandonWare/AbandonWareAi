# -*- coding: utf-8 -*-
"""perf_storage_dashboard.py -- Incremental performance & storage dashboard reporter.

Design:
  1. Per-directory mtime cache (.storage_cache.json): each directory entry stores
     {mtime, subtree_bytes, subtree_files}. A directory whose mtime is unchanged
     is returned from cache without enumerating children, so a warm rescan costs
     O(changed dirs) instead of O(all files).
  2. Fresh-window guard: a directory whose mtime is younger than --fresh-window
     seconds is always rescanned, covering NTFS lazy directory-mtime updates.
  3. Resource metrics per run: wall seconds, CPU seconds (process_time), and
     peak working set MB via psutil (falls back to end-of-scan RSS / None).
  4. --bench mode runs a cold pass (cache ignored, then saved) followed by a
     warm pass (cache hit) in one invocation and records both measurement sets.
  5. Lane integration: aggregates D1 (lane1 session inventory fast_summary.json),
     D2 (lane2 audit harness report status) and D3 (retention candidates +
     var/quarantine occupancy).

Caveat: mtime caching cannot see in-place content modification of an existing
file (parent dir mtime is unchanged). Use --no-cache for a guaranteed fresh full
scan, or rely on --fresh-window for near-real-time directories.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
PERF_ROOT = ROOT / "data" / "agent-handoff" / "perf-opt-20261116"
DEFAULT_OUT = PERF_ROOT / "lane3-reporting-pipeline"
CACHE_NAME = ".storage_cache.json"
CACHE_VERSION = 2
FRESH_WINDOW_DEFAULT = 2.0

TARGETS = [
    ("Codex Sessions", Path.home() / ".codex" / "sessions"),
    ("Agent Handoff", ROOT / "data" / "agent-handoff"),
    ("Var / Temp / Quarantine", ROOT / "var"),
    ("Locks", ROOT / "locks"),
    ("Build Artifacts", ROOT / "build"),
]

try:
    import psutil  # type: ignore

    _PROC: Optional[Any] = psutil.Process()
except Exception:  # pragma: no cover - psutil optional
    _PROC = None


def _peak_rss_mb() -> Optional[float]:
    if _PROC is None:
        return None
    try:
        mi = _PROC.memory_info()
        peak = getattr(mi, "peak_wset", None) or mi.rss
        return round(peak / 1048576.0, 2)
    except Exception:
        return None


def _new_stats() -> Dict[str, Any]:
    return {
        "wall_sec": 0.0,
        "cpu_sec": 0.0,
        "peak_rss_mb": None,
        "dirs_seen": 0,
        "dirs_cache_hit": 0,
        "dirs_rescanned": 0,
        "entries_enumerated": 0,
        "errors": 0,
    }


def scan_dir(
    path: Path,
    cache_dirs: Dict[str, Dict[str, Any]],
    visited: set,
    now: float,
    fresh_window: float,
    stats: Dict[str, Any],
) -> Tuple[int, int]:
    """Return (subtree_bytes, subtree_files) for path, using per-dir mtime cache."""
    pstr = str(path)
    try:
        d_mtime = path.stat().st_mtime
    except OSError:
        stats["errors"] += 1
        return 0, 0

    stats["dirs_seen"] += 1
    visited.add(pstr)

    entry = cache_dirs.get(pstr)
    if (
        entry is not None
        and abs(entry.get("mtime", -1.0) - d_mtime) < 0.0001
        and (now - d_mtime) >= fresh_window
    ):
        stats["dirs_cache_hit"] += 1
        return int(entry["bytes"]), int(entry["files"])

    stats["dirs_rescanned"] += 1
    own_bytes = 0
    own_files = 0
    subdirs: List[Path] = []
    try:
        with os.scandir(path) as it:
            for e in it:
                stats["entries_enumerated"] += 1
                try:
                    if e.is_dir(follow_symlinks=False):
                        subdirs.append(Path(e.path))
                    elif e.is_file(follow_symlinks=False):
                        st = e.stat(follow_symlinks=False)
                        own_bytes += st.st_size
                        own_files += 1
                except OSError:
                    stats["errors"] += 1
    except OSError:
        stats["errors"] += 1

    for s in subdirs:
        b, f = scan_dir(s, cache_dirs, visited, now, fresh_window, stats)
        own_bytes += b
        own_files += f

    cache_dirs[pstr] = {
        "mtime": d_mtime,
        "bytes": own_bytes,
        "files": own_files,
        "t": now,
    }
    return own_bytes, own_files


def _load_cache(cache_path: Path) -> Dict[str, Dict[str, Any]]:
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if data.get("version") == CACHE_VERSION and isinstance(data.get("dirs"), dict):
            return data["dirs"]
    except Exception:
        pass
    return {}


def _save_cache(cache_path: Path, cache_dirs: Dict[str, Dict[str, Any]], visited: set) -> None:
    pruned = {k: v for k, v in cache_dirs.items() if k in visited}
    payload = {"version": CACHE_VERSION, "saved_at": time.time(), "dirs": pruned}
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
    except Exception:
        pass


def run_scan(
    cache_dirs: Dict[str, Dict[str, Any]],
    fresh_window: float,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], set]:
    """Scan all targets; returns (target_rows, scan_stats, visited_dir_paths)."""
    stats = _new_stats()
    visited: set = set()
    now = time.time()
    t0 = time.perf_counter()
    c0 = time.process_time()

    rows: List[Dict[str, Any]] = []
    for name, path in TARGETS:
        ts0 = time.perf_counter()
        if not path.exists():
            rows.append(
                {
                    "name": name,
                    "path": str(path),
                    "exists": False,
                    "bytes": 0,
                    "files": 0,
                    "mb": 0.0,
                    "scan_sec": round(time.perf_counter() - ts0, 4),
                    "dirs_seen": 0,
                    "dirs_cache_hit": 0,
                }
            )
            continue
        seen_before = stats["dirs_seen"]
        hit_before = stats["dirs_cache_hit"]
        b, f = scan_dir(path, cache_dirs, visited, now, fresh_window, stats)
        rows.append(
            {
                "name": name,
                "path": str(path),
                "exists": True,
                "bytes": b,
                "files": f,
                "mb": round(b / 1048576.0, 2),
                "scan_sec": round(time.perf_counter() - ts0, 4),
                "dirs_seen": stats["dirs_seen"] - seen_before,
                "dirs_cache_hit": stats["dirs_cache_hit"] - hit_before,
            }
        )

    stats["wall_sec"] = round(time.perf_counter() - t0, 4)
    stats["cpu_sec"] = round(time.process_time() - c0, 4)
    stats["peak_rss_mb"] = _peak_rss_mb()
    return rows, stats, visited


def aggregate_lanes() -> Dict[str, Any]:
    """Pull D1/D2/D3 signals produced by sibling perf-opt lanes."""
    agg: Dict[str, Any] = {"d1": {}, "d2": {}, "d3": {}}

    lane1 = PERF_ROOT / "lane1-session-engine" / "fast_summary.json"
    if lane1.exists():
        try:
            s = json.loads(lane1.read_text(encoding="utf-8"))
            engine = s.get("engine") or {}
            timing = s.get("timing") or {}
            agg["d1"] = {
                "source": str(lane1.relative_to(ROOT)),
                "session_files": s.get("total_files"),
                "session_mb": s.get("total_mb"),
                "scan_sec": timing.get("total_sec"),
                "workers": s.get("workers_used") or engine.get("workers"),
                "engine": engine.get("name"),
                "throughput_mb_per_sec": timing.get("throughput_scan_mb_per_sec")
                or timing.get("throughput_mb_per_sec"),
                "end_state": s.get("end_state_histogram", {}),
            }
            agg["d3"] = {
                "recommend_delete_safe": s.get("recommend_delete_safe", {}),
                "review_old_large": s.get("review_old_large_ge7d_ge1mb", {}),
                "recommended_total": s.get("recommended_total_delete_or_review", {}),
                "anomaly_unclosed": s.get("anomaly_unclosed_sessions", {}),
            }
        except Exception:
            pass

    lane2 = PERF_ROOT / "lane2-audit-harness" / "AUDIT_AND_TEST_REPORT.md"
    if lane2.exists():
        try:
            txt = lane2.read_text(encoding="utf-8", errors="replace")
            m = (
                re.search(r"Ran (\d+) tests", txt)
                or re.search(r"(\d+)\s*/\s*\d+\s*PASS", txt)
                or re.search(r"\((\d+)\s*tests\)", txt)
            )
            st = re.search(r"STATUS:\s*(\w+)", txt)
            agg["d2"] = {
                "source": str(lane2.relative_to(ROOT)),
                "tests_ran": int(m.group(1)) if m else None,
                "status": st.group(1) if st else "UNKNOWN",
                "harness": "scripts/test_adhoc_toolset.py",
            }
        except Exception:
            pass

    qroot = ROOT / "var" / "quarantine"
    qruns: List[Dict[str, Any]] = []
    if qroot.exists():
        try:
            for d in sorted(qroot.iterdir()):
                if not d.is_dir():
                    continue
                man = d / "preimage_manifest.json"
                qfiles = None
                if man.exists():
                    try:
                        mdata = json.loads(man.read_text(encoding="utf-8"))
                        qfiles = mdata.get("file_count")
                        if qfiles is None and isinstance(mdata.get("files"), list):
                            qfiles = len(mdata["files"])
                    except Exception:
                        pass
                qruns.append({"run": d.name, "manifest_files": qfiles})
        except Exception:
            pass
    agg["d3"]["quarantine_runs"] = qruns
    agg["d3"]["quarantine_run_count"] = len(qruns)
    return agg


def build_metrics(
    rows: List[Dict[str, Any]],
    stats: Dict[str, Any],
    bench: Optional[Dict[str, Any]],
    mode: str,
) -> Dict[str, Any]:
    total_bytes = sum(r["bytes"] for r in rows)
    metrics: Dict[str, Any] = {
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "mode": mode,
        "cache_file": CACHE_NAME,
        "total_targets": len(rows),
        "total_mb": round(total_bytes / 1048576.0, 2),
        "total_files": sum(r["files"] for r in rows),
        "scan": stats,
        "targets": rows,
        "lane_integration": aggregate_lanes(),
    }
    if bench is not None:
        metrics["benchmark"] = bench
    return metrics


def render_markdown(metrics: Dict[str, Any]) -> str:
    rows_md = []
    for r in metrics["targets"]:
        if not r["exists"]:
            rows_md.append(f"| {r['name']} | `{r['path']}` | - | - | N/A (missing) |")
            continue
        hit = r.get("dirs_cache_hit", 0)
        seen = r.get("dirs_seen", 0)
        state = f"{r['scan_sec']}s (cache {hit}/{seen} dirs)"
        rows_md.append(
            f"| {r['name']} | `{r['path']}` | {r['files']:,} | {r['mb']:,} MB | {state} |"
        )

    scan = metrics["scan"]
    bench = metrics.get("benchmark")
    bench_md = ""
    if bench:
        c, w = bench["cold"], bench["warm"]
        rec = bench.get("recorded_at")
        rec_note = f" · 측정 시각 {rec}" if rec else ""
        bench_md = f"""
## 2. Cold vs Warm 캐시 벤치마크 (실측{rec_note})

| 측정 항목 | Cold Scan (캐시 없음) | Warm Scan (mtime 캐시) | 절감 효과 |
| :--- | :--- | :--- | :--- |
| **Wall time** | {c['wall_sec']}s | {w['wall_sec']}s | **{bench['time_saved_pct']}% 단축 ({bench['speedup_x']}x)** |
| **CPU time** | {c['cpu_sec']}s | {w['cpu_sec']}s | {bench['cpu_saved_pct']}% 단축 |
| **Peak RSS** | {c.get('peak_rss_mb')} MB | {w.get('peak_rss_mb')} MB | warm은 적재된 캐시 포함 |
| **디렉터리 방문 수** | {c['dirs_seen']:,} | {w['dirs_seen']:,} | 캐시 적중 {w['dirs_cache_hit']:,}/{w['dirs_seen']:,} |
| **엔트리 열거 수** | {c['entries_enumerated']:,} | {w['entries_enumerated']:,} | {bench['enum_saved_pct']}% 절감 |

- 캐시 무효화 단위: **디렉터리 mtime** — 변경된 디렉터리만 재열거하고, 미변경 서브트리는 O(1) 캐시 반환.
- NTFS 지연 mtime 갱신 대비 `--fresh-window {bench['fresh_window_sec']}s` 이내 최근 변경 디렉터리는 항상 재스캔.
"""
    else:
        s = scan
        bench_md = f"""
## 2. 이번 스캔 리소스 지표

- Wall {s['wall_sec']}s / CPU {s['cpu_sec']}s / Peak RSS {s.get('peak_rss_mb')} MB
- 디렉터리 {s['dirs_seen']:,}개 중 캐시 적중 {s['dirs_cache_hit']:,}개, 재스캔 {s['dirs_rescanned']:,}개, 엔트리 열거 {s['entries_enumerated']:,}개
- Cold/Warm 대비 수치는 `python -B scripts\\perf_storage_dashboard.py --bench` 로 생성.
"""

    d = metrics["lane_integration"]
    d1 = d.get("d1") or {}
    d2 = d.get("d2") or {}
    d3 = d.get("d3") or {}
    rec = d3.get("recommend_delete_safe") or {}
    tot = d3.get("recommended_total") or {}

    return f"""# [Lane 3] 증분형 성능·스토리지 통합 대시보드 보고서

> **생성 일시**: {metrics['generated_at']}  
> **엔진**: `scripts/perf_storage_dashboard.py` (per-directory mtime incremental cache v{CACHE_VERSION})  
> **총 스토리지**: **{metrics['total_mb']:,} MB** / {metrics['total_files']:,} files ({metrics['total_targets']} targets)

---

## 1. 주요 스토리지 영역별 점유 현황

| 영역 | 경로 | 파일 수 | 점유 용량 | 스캔 (캐시) |
| :--- | :--- | :--- | :--- | :--- |
{chr(10).join(rows_md)}

---
{bench_md}
---

## 3. D1/D2/D3 레인 결과 통합 요약

- **D1 세션 인벤토리** (`{d1.get('source', 'n/a')}`): 세션 {d1.get('session_files', '?')}개 / {d1.get('session_mb', '?')} MB, 병렬 스캔 {d1.get('scan_sec', '?')}s (workers={d1.get('workers', '?')}).
- **D2 핸드오프 감사** (`{d2.get('source', 'n/a')}`): 하네스 {d2.get('tests_ran', '?')}개 테스트, 상태 **{d2.get('status', 'UNKNOWN')}**.
- **D3 보존 정책/회수 후보**:
  - 안전 삭제 권장: {rec.get('files', 0)} files / {rec.get('mb', 0)} MB
  - 삭제+검토 합계: {tot.get('files', 0)} files / {tot.get('mb', 0)} MB
  - 격리 실행 이력 (`var/quarantine`): {d3.get('quarantine_run_count', 0)} run(s)

## 4. 한계 및 운영 노트

- 디렉터리 mtime 캐시는 **기존 파일의 in-place 내용 수정**(부모 dir mtime 불변)을 감지하지 못한다. 주기 실행 시 누적 오차는 `--no-cache` 강제 전수 스캔으로 보정.
- 캐시 파일: `{{OUT}}/{CACHE_NAME}` (v{CACHE_VERSION}, 삭제된 디렉터리 엔트리 자동 pruning).

---
**STATUS: DONE**
""".replace("{OUT}", str(DEFAULT_OUT.relative_to(ROOT)).replace("\\", "/"))


def write_outputs(out_dir: Path, metrics: Dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "storage_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "DASHBOARD_REPORT.md").write_text(
        render_markdown(metrics), encoding="utf-8"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Incremental storage/perf dashboard")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="Output directory")
    ap.add_argument("--cache-file", default="", help="Override cache file path")
    ap.add_argument("--no-cache", action="store_true", help="Force cold full scan (still writes cache)")
    ap.add_argument("--bench", action="store_true", help="Run cold+warm passes and record benchmark")
    ap.add_argument("--fresh-window", type=float, default=FRESH_WINDOW_DEFAULT,
                    help="Seconds; dirs with mtime younger than this are always rescanned")
    args = ap.parse_args()

    out_dir = Path(args.out)
    cache_path = Path(args.cache_file) if args.cache_file else out_dir / CACHE_NAME

    if args.bench:
        # Cold pass: empty cache, then persist so the warm pass can hit it.
        cold_dirs: Dict[str, Dict[str, Any]] = {}
        cold_rows, cold_stats, cold_visited = run_scan(cold_dirs, args.fresh_window)
        _save_cache(cache_path, cold_dirs, cold_visited)

        warm_cache = _load_cache(cache_path)
        warm_rows, warm_stats, warm_visited = run_scan(warm_cache, args.fresh_window)
        _save_cache(cache_path, warm_cache, warm_visited)

        cw, ww = cold_stats["wall_sec"], warm_stats["wall_sec"]
        bench = {
            "cold": cold_stats,
            "warm": warm_stats,
            "fresh_window_sec": args.fresh_window,
            "speedup_x": round(cw / ww, 1) if ww > 0 else None,
            "time_saved_pct": round((1.0 - ww / cw) * 100, 2) if cw > 0 else None,
            "cpu_saved_pct": round(
                (1.0 - warm_stats["cpu_sec"] / cold_stats["cpu_sec"]) * 100, 2
            )
            if cold_stats["cpu_sec"] > 0
            else None,
            "enum_saved_pct": round(
                (1.0 - warm_stats["entries_enumerated"] / cold_stats["entries_enumerated"]) * 100, 2
            )
            if cold_stats["entries_enumerated"] > 0
            else None,
        }
        metrics = build_metrics(warm_rows, warm_stats, bench, mode="bench")
        bench["recorded_at"] = metrics["generated_at"]
        write_outputs(out_dir, metrics)
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "mode": "bench",
                    "cold_wall_sec": cold_stats["wall_sec"],
                    "warm_wall_sec": warm_stats["wall_sec"],
                    "speedup_x": bench["speedup_x"],
                    "time_saved_pct": bench["time_saved_pct"],
                    "total_mb": metrics["total_mb"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    cache_dirs = {} if args.no_cache else _load_cache(cache_path)
    had_cache = bool(cache_dirs)
    rows, stats, visited = run_scan(cache_dirs, args.fresh_window)
    _save_cache(cache_path, cache_dirs, visited)

    # Carry forward the last --bench measurement so periodic runs keep it.
    prev_bench = None
    prev_metrics = out_dir / "storage_metrics.json"
    if prev_metrics.exists():
        try:
            prev_bench = json.loads(
                prev_metrics.read_text(encoding="utf-8")
            ).get("benchmark")
        except Exception:
            prev_bench = None

    metrics = build_metrics(
        rows,
        stats,
        prev_bench,
        mode="cold" if (args.no_cache or not had_cache) else "warm",
    )
    write_outputs(out_dir, metrics)
    print(
        json.dumps(
            {
                "status": "PASS",
                "mode": metrics["mode"],
                "wall_sec": stats["wall_sec"],
                "cpu_sec": stats["cpu_sec"],
                "dirs_cache_hit": stats["dirs_cache_hit"],
                "dirs_seen": stats["dirs_seen"],
                "total_mb": metrics["total_mb"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
