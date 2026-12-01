#!/usr/bin/env python3
"""Unified Jev-ExtremeZ Pipeline Bridge (`scripts/jev_extremez_bridge.py`).

Coordinates end-to-end decisions between Jev Gateway evaluation and ExtremeZ query bursting:
  - If Jev advises FOCUS (exit 0): ExtremeZ is suppressed to maintain immediate task focus.
  - If Jev advises EXPAND (exit 3) or detects contradiction: ExtremeZ is activated to fan-out subqueries.
  - Fail-soft fallback: If Jev errors or is disabled, defaults to ExtremeZ local deterministic heuristics.

Offline-first and safe: uses mock fixtures and local subprocess pipelines.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
JEV_TOOLKIT = SCRIPTS_DIR / "jev_toolkit.py"
EXTREMEZ_TOOLKIT = SCRIPTS_DIR / "extremez_toolkit.py"


def evaluate_pipeline(
    query: str,
    base_docs: int = 1,
    authority: float = 0.5,
    contra: float = 0.8,
    force_jev_decision: str | None = None
) -> dict:
    """Run combined Jev -> ExtremeZ decision pipeline."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    
    # 1. Run Jev Focus vs Expand Gate
    jev_result = {"mode": "UNKNOWN", "exitCode": -1, "detail": ""}
    
    if force_jev_decision:
        jev_mode = force_jev_decision.upper()
        jev_result = {"mode": jev_mode, "exitCode": 3 if jev_mode == "EXPAND" else 0, "detail": "forced"}
    elif JEV_TOOLKIT.is_file():
        cmd_jev = [sys.executable, "-B", str(JEV_TOOLKIT), "focus", "--query", query, "--json"]
        res_jev = subprocess.run(cmd_jev, capture_output=True, env=env)
        jev_result["exitCode"] = res_jev.returncode
        try:
            parsed = json.loads(res_jev.stdout.decode("utf-8", errors="replace"))
            fallback = "FOCUS" if res_jev.returncode == 0 else ("EXPAND" if res_jev.returncode == 3 else "UNKNOWN")
            jev_result["mode"] = str(parsed.get("verdict") or parsed.get("decision") or fallback).upper()
            jev_result["detail"] = parsed
        except Exception:
            jev_result["mode"] = "FOCUS" if res_jev.returncode == 0 else ("EXPAND" if res_jev.returncode == 3 else "UNKNOWN")
    else:
        jev_result["mode"] = "FAIL_SOFT_PASSTHROUGH"
        
    # 2. Determine ExtremeZ policy based on Jev decision
    jev_expand = (jev_result["mode"] == "EXPAND" or jev_result["exitCode"] == 3)
    
    # If Jev strictly dictates FOCUS, ExtremeZ is suppressed
    if jev_result["mode"] == "FOCUS" and contra < 0.70:
        return {
            "pipelineVerdict": "NORMAL_FOCUSED",
            "jevDecision": jev_result,
            "extremeZ": {
                "activated": False,
                "mode": "NORMAL",
                "suppressedReason": "suppressed_by_jev_focus"
            },
            "subqueryCount": 0
        }
        
    # Otherwise run ExtremeZ simulation
    cmd_ez = [
        sys.executable, "-B", str(EXTREMEZ_TOOLKIT), "simulate",
        "--query", query,
        "--docs", str(base_docs),
        "--authority", str(authority),
        "--contra", str(contra),
        "--json"
    ]
    if jev_expand:
        cmd_ez.append("--high-risk-tail")
        
    res_ez = subprocess.run(cmd_ez, capture_output=True, env=env)
    ez_data = {}
    try:
        ez_data = json.loads(res_ez.stdout.decode("utf-8", errors="replace"))
    except Exception:
        ez_data = {"activated": res_ez.returncode == 3, "mode": "EXTREMEZ_BURST" if res_ez.returncode == 3 else "NORMAL"}
        
    verdict = "EXTREMEZ_BURST_ENGAGED" if ez_data.get("activated") else "STANDARD_RETRIEVAL"
    
    return {
        "pipelineVerdict": verdict,
        "jevDecision": jev_result,
        "extremeZ": ez_data,
        "subqueryCount": 12 if ez_data.get("activated") else 1
    }


def main():
    parser = argparse.ArgumentParser(description="Jev-ExtremeZ Dynamic Pipeline Bridge")
    parser.add_argument("--query", type=str, required=True, help="User query text")
    parser.add_argument("--docs", type=int, default=1, help="Base document count")
    parser.add_argument("--authority", type=float, default=0.5, help="Authority score")
    parser.add_argument("--contra", type=float, default=0.8, help="Contradiction score")
    parser.add_argument("--force-jev", choices=["FOCUS", "EXPAND"], default=None, help="Force Jev verdict")
    parser.add_argument("--json", action="store_true", help="Output JSON format")
    
    args = parser.parse_args()
    
    result = evaluate_pipeline(
        query=args.query,
        base_docs=args.docs,
        authority=args.authority,
        contra=args.contra,
        force_jev_decision=args.force_jev
    )
    
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"=== Jev-ExtremeZ Pipeline Result ===")
        print(f"  Pipeline Verdict: {result['pipelineVerdict']}")
        print(f"  Jev Decision: {result['jevDecision']['mode']}")
        print(f"  ExtremeZ Activated: {result['extremeZ'].get('activated', False)}")
        print(f"  Subquery Fan-out Count: {result['subqueryCount']}")
        
    return 0 if result["pipelineVerdict"] != "EXTREMEZ_BURST_ENGAGED" else 3


if __name__ == "__main__":
    sys.exit(main())
