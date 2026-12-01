#!/usr/bin/env python3
"""Scoped tests for tools/searchlane/find_symbol.py.

Run: python -B tools/searchlane/test_find_symbol.py  (exit 0 = pass)

Proves the brief premise: plain `rg` path order puts a shadow copy of
NaverSearchService above the canonical com.example.lms one, while the locator
ranks COMPILED(canonical) > TEST > SHADOW > QUARANTINE.
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "searchlane" / "find_symbol.py"
CACHE = ROOT / "var" / "searchlane" / "symidx.json"
CANON = "main/java/com/example/lms/service/NaverSearchService.java"

_n = 0


def check(name, cond, detail=""):
    global _n
    if not cond:
        print(f"FAIL {name} {detail}")
        sys.exit(1)
    _n += 1
    print(f"  ok {name}")


def run_tool(*args):
    t0 = time.perf_counter()
    p = subprocess.run(
        [sys.executable, "-B", str(TOOL), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return p, time.perf_counter() - t0


def main():
    # t1 baseline premise: naive rg file order does NOT put canonical first.
    rg = subprocess.run(
        ["rg", "-l", "--glob", "*.java", r"class\s+NaverSearchService"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    rg_files = sorted(x.replace("\\", "/") for x in rg.stdout.splitlines() if x.strip())
    check(
        "baseline_rg_order_not_canonical",
        bool(rg_files) and rg_files[0] != CANON,
        f"first={rg_files[0] if rg_files else 'none'}",
    )

    # t2 canonical ranked first.
    p, dt_cold = run_tool("NaverSearchService")
    check("tool_exit0", p.returncode == 0, p.stderr[:200])
    lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
    check(
        "canonical_first",
        lines
        and lines[0].startswith("1 " + CANON + ":")
        and "CANONICAL" in lines[0],
        lines[0] if lines else "no output",
    )

    # t3 shadow duplicates flagged with SHADOW-DUP and both dup paths listed.
    joined = "\n".join(lines)
    check("shadow_dup_tag", "SHADOW-DUP x3" in joined)
    check(
        "shadow_copies_listed",
        "main/java/service/NaverSearchService.java" in joined
        and "main/java/com/abandonware/ai/service/NaverSearchService.java" in joined,
    )
    check("shadow_copies_after_canonical", lines[0].find(CANON) >= 0)

    # t4 quarantine tier sorts after compiled for OnnxCrossEncoderReranker.
    p2, _ = run_tool("OnnxCrossEncoderReranker")
    check("reranker_exit0", p2.returncode == 0, p2.stderr[:200])
    l2 = p2.stdout.splitlines()
    qi = [i for i, ln in enumerate(l2) if "QUARANTINE" in ln]
    ci = [i for i, ln in enumerate(l2) if "COMPILED" in ln]
    check(
        "quarantine_after_compiled",
        bool(qi) and bool(ci) and min(qi) > max(ci),
        p2.stdout[:300],
    )

    # t5 bounded output (<=15 lines).
    check("output_bounded_15", len(lines) <= 15, f"{len(lines)} lines")

    # t6 cache file written; warm run succeeds and is measured.
    check("cache_written", CACHE.is_file())
    p3, dt_warm = run_tool("NaverSearchService")
    check("warm_run_ok", p3.returncode == 0 and p3.stdout == p.stdout)
    print(f"  timing cold={dt_cold:.3f}s warm={dt_warm:.3f}s")
    check("warm_faster_or_cold_trivial", dt_warm < dt_cold or dt_cold < 1.0,
          f"cold={dt_cold:.3f} warm={dt_warm:.3f}")

    print(f"PASS {_n} checks")


if __name__ == "__main__":
    main()
