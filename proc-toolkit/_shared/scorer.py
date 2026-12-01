# -*- coding: utf-8 -*-
"""Deterministic local scorer for 20 proc-toolkit implementations. No JEV, no paid API."""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import harness

HERE = Path(__file__).resolve().parent
TOOLKIT = HERE.parent
SCORES = TOOLKIT / "scores"


def _loc(impl_dir: Path) -> int:
    n = 0
    skip = {"out", "__pycache__"}
    skip_names = {"HARNESS.json", "RESULTS.json"}
    for p in impl_dir.rglob("*"):
        if not p.is_file():
            continue
        if any(part in skip for part in p.parts):
            continue
        if p.name in skip_names:
            continue
        if p.suffix.lower() not in {".py", ".ps1", ".cmd", ".md"}:
            continue
        try:
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                n += 1
        except Exception:
            pass
    return n


def score_one(summary: dict) -> dict:
    tool = summary["tool"]
    impl = summary["impl"]
    impl_dir = TOOLKIT / tool / impl
    passed = int(summary.get("passed") or 0)
    total = int(summary.get("total") or 5)
    elapsed_ms = int(summary.get("elapsed_ms") or 0)
    peak_mb = float(summary.get("peak_mb") or 0)
    loc = _loc(impl_dir)
    schema_ok = all(not (c.get("schema_errors") or []) for c in summary.get("cases") or [])
    extra = 0
    for c in summary.get("cases") or []:
        if c.get("passed"):
            extra += 1
    base = passed * 20
    schema_bonus = 5 if schema_ok and passed == total else (2 if schema_ok else 0)
    # faster is better, cap 10; only reward completed runs
    elapsed_s = elapsed_ms / 1000.0
    speed_bonus = 0
    if passed:
        speed_bonus = max(0, min(10, int(10 - elapsed_s)))
    mem_bonus = 5 if peak_mb < 80 and passed else 0
    loc_bonus = 0
    if 20 <= loc <= 400 and passed:
        loc_bonus = 5
    elif loc > 0 and passed:
        loc_bonus = 2
    total_score = base + schema_bonus + speed_bonus + mem_bonus + loc_bonus
    return {
        "tool": tool,
        "impl": impl,
        "passed": passed,
        "total": total,
        "elapsed_ms": elapsed_ms,
        "peak_mb": peak_mb,
        "loc": loc,
        "schema_ok": schema_ok,
        "score": total_score,
        "breakdown": {
            "base_tests": base,
            "schema_bonus": schema_bonus,
            "speed_bonus": speed_bonus,
            "mem_bonus": mem_bonus,
            "loc_bonus": loc_bonus,
        },
        "reasons": [f"{c['case']}: {'PASS' if c.get('passed') else 'FAIL'} ({c.get('reason')})" for c in summary.get("cases") or []],
    }


def main() -> int:
    rows = []
    for tool in harness.TOOLS:
        for n in range(1, 6):
            impl = f"impl-{n}"
            summary = harness.run_one(tool, impl)
            rows.append(score_one(summary))
    rows_sorted = sorted(rows, key=lambda r: (-r["score"], r["elapsed_ms"], r["tool"], r["impl"]))
    by_tool: dict[str, list] = {}
    for r in rows_sorted:
        by_tool.setdefault(r["tool"], []).append(r)

    SCORES.mkdir(parents=True, exist_ok=True)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S KST")
    lines = [
        f"# proc-toolkit scoreboard ({now})",
        "",
        "Local deterministic scorer. No JEV API, no paid model/vision calls.",
        "Score = tests_passed*20 + schema_bonus + speed_bonus + mem_bonus + loc_bonus.",
        "",
        "| rank | tool | impl | score | tests | ms | MB | LOC |",
        "|---:|---|---|---:|---:|---:|---:|---:|",
    ]
    for i, r in enumerate(rows_sorted, 1):
        lines.append(
            f"| {i} | {r['tool']} | {r['impl']} | {r['score']} | {r['passed']}/{r['total']} | {r['elapsed_ms']} | {r['peak_mb']} | {r['loc']} |"
        )
    lines.append("")
    lines.append("## Winners by tool")
    lines.append("")
    winners = {}
    for tool, group in by_tool.items():
        g = sorted(group, key=lambda r: (-r["score"], r["elapsed_ms"]))
        top = g[0]
        winners[tool] = f"{top['impl']} ({top['score']})"
        lines.append(f"- {tool}: {top['impl']} score={top['score']} tests={top['passed']}/{top['total']}")
    lines.append("")
    lines.append("## Case notes")
    lines.append("")
    for r in rows_sorted:
        lines.append(f"### {r['tool']} {r['impl']}")
        for note in r["reasons"]:
            lines.append(f"- {note}")
        lines.append("")
    (SCORES / "SCOREBOARD.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    payload = {"at": now, "rows": rows_sorted, "winners": winners}
    (SCORES / "scores.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"at": now, "winners": winners, "top": rows_sorted[:5], "path": str(SCORES / "SCOREBOARD.md")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
