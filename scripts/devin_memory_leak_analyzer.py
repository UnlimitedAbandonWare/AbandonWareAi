#!/usr/bin/env python3
"""devin_memory_leak_analyzer.py — Devin 세션 기억 누락 및 컨텍스트 소실 패턴 분석기.

데빈(SWE-2)이 SOL 6.1 대비 겪는 기억 용량 한계, 지침 누락(Instruction Drop),
스코프 드리프트(Scope Drift), 컴팩션 유실(Compaction Loss) 패턴을 정량화하고
하이 에이전트 MCP 메모리 리로드가 필요한 지점을 진단합니다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "data" / "agent-handoff"
RUNS_DIR = REPO_ROOT / "var" / "devin-runs"

# 4대 핵심 기억 누락 시그니처
FORGET_PATTERNS = {
    "instruction_drop": re.compile(r"(?i)(forgot|ignored|dropped instruction|skipped acceptance|missed rule)"),
    "scope_drift": re.compile(r"(?i)(out of scope|unauthorized file|drifted from goal|unexpected modification)"),
    "compaction_loss": re.compile(r"(?i)(context truncated|token limit reached|context compaction|history lost|re-asking)"),
    "anti_stop_break": re.compile(r"(?i)(stopped early|unconfirmed exit|early halt|waiting user input)"),
}


def analyze_brief_retention(brief_text: str) -> Dict[str, Any]:
    """Analyzes whether critical memory anchors exist in a brief."""
    has_skills = "@SKILL.md" in brief_text
    has_anti_stop = "[ANTI-STOP]" in brief_text
    has_acceptance = "Acceptance" in brief_text or "수용 조건" in brief_text
    has_forbidden = "절대 금지" in brief_text or "Forbidden" in brief_text
    has_root = "Project Root" in brief_text or "C:\\AbandonWare\\demo-1\\demo-1\\src" in brief_text

    anchors_count = sum([has_skills, has_anti_stop, has_acceptance, has_forbidden, has_root])
    retention_score = round(anchors_count / 5.0, 2)

    return {
        "retention_score": retention_score,
        "has_skills_preset": has_skills,
        "has_anti_stop": has_anti_stop,
        "has_acceptance": has_acceptance,
        "has_forbidden_rules": has_forbidden,
        "has_root_anchor": has_root,
        "needs_reload": retention_score < 0.8,
    }


def scan_session_omissions(log_paths: List[Path]) -> Dict[str, Any]:
    """Scans log files for signs of memory drift or omissions."""
    findings = {k: 0 for k in FORGET_PATTERNS}
    examined_files = 0

    for path in log_paths:
        if not path.is_file():
            continue
        examined_files += 1
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
            for key, pattern in FORGET_PATTERNS.items():
                matches = pattern.findall(content)
                findings[key] += len(matches)
        except Exception:
            continue

    total_omissions = sum(findings.values())
    vulnerability_index = min(1.0, round(total_omissions / max(1, examined_files * 2), 2))

    return {
        "examined_files": examined_files,
        "findings": findings,
        "total_omissions": total_omissions,
        "vulnerability_index": vulnerability_index,
        "recommendation": (
            "HIGH_AGENT_MCP_RELOAD_MANDATORY"
            if vulnerability_index > 0.3 or total_omissions > 0
            else "NORMAL_RETENTION"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze Devin session memory omissions")
    parser.add_argument("--brief", help="Path to brief to check retention anchors")
    parser.add_argument("--json", action="store_true", help="Output JSON format")
    args = parser.parse_args()

    results: Dict[str, Any] = {
        "schema": "devin-memory-leak-analyzer.v1",
        "timestamp": datetime.now().isoformat(),
    }

    if args.brief:
        bp = Path(args.brief)
        if bp.is_file():
            text = bp.read_text(encoding="utf-8", errors="replace")
            results["brief_analysis"] = analyze_brief_retention(text)

    # Sample scan of recent handoff markdown files
    sample_logs = list(DATA_DIR.glob("**/*.md"))[:30]
    results["session_scan"] = scan_session_omissions(sample_logs)

    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
    else:
        print("=== Devin Session Memory Retention Report ===")
        print(f"Timestamp: {results['timestamp']}")
        if "brief_analysis" in results:
            ba = results["brief_analysis"]
            print(f"Brief Retention Score: {ba['retention_score']} (Needs Reload: {ba['needs_reload']})")
        ss = results["session_scan"]
        print(f"Examined Logs: {ss['examined_files']} files")
        print(f"Total Omission Signals: {ss['total_omissions']}")
        print(f"Vulnerability Index: {ss['vulnerability_index']}")
        print(f"Verdict: {ss['recommendation']}")

    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
