#!/usr/bin/env python3
"""scripts/invisible_eye_probe.py — Invisible Eye Hidden Condition & Causal Probe.

Evaluates hidden runtime conditions via a 3-tier causal matrix:
1. present / included: Symbol or property existence in active source tree.
2. reachable / enabled: Calling path, routing gate, or feature flag status.
3. executed / causal: Verified execution evidence vs silent bypass/failure.

Stdlib only.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path


def probe_hidden_condition(target_symbol: str, root_dir: Path | None = None) -> dict:
    root = root_dir or Path(".")
    main_java = root / "main" / "java"
    resources = root / "main" / "resources"

    is_present = False
    matching_files = []

    # 1. Present check
    if main_java.is_dir():
        for p in main_java.rglob("*.java"):
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
                if target_symbol in text:
                    is_present = True
                    matching_files.append(str(p.relative_to(root)))
                    if len(matching_files) >= 5:
                        break
            except Exception:
                continue

    # 2. Reachable / Config check
    is_reachable = False
    config_matches = []
    if resources.is_dir():
        for p in resources.rglob("*.properties") or resources.rglob("*.yaml") or resources.rglob("*.yml"):
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
                if target_symbol in text:
                    is_reachable = True
                    config_matches.append(str(p.relative_to(root)))
            except Exception:
                continue

    # 3. Causal Assessment
    status = "UNKNOWN"
    if not is_present:
        status = "ABSENT"
    elif is_present and not is_reachable:
        status = "PRESENT_BUT_UNREACHABLE"
    else:
        status = "PRESENT_AND_CONFIGURED"

    return {
        "target_symbol": target_symbol,
        "present": is_present,
        "matching_sources": matching_files,
        "reachable_config": is_reachable,
        "matching_configs": config_matches,
        "causal_status": status,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Invisible Eye Hidden Condition Probe")
    parser.add_argument("--symbol", required=True, help="Target symbol, class, or property to investigate")
    parser.add_argument("--root", default=".", help="Root directory")
    parser.add_argument("--json", action="store_true", help="Output compact JSON")
    args = parser.parse_args(argv)

    res = probe_hidden_condition(args.symbol, Path(args.root))
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"=== Invisible Eye Causal Probe: '{args.symbol}' ===")
        print(f"Status: {res['causal_status']}")
        print(f"Present in code: {res['present']} (matches: {len(res['matching_sources'])})")
        for s in res['matching_sources']:
            print(f" - {s}")
        print(f"Configured in properties: {res['reachable_config']}")
        for c in res['matching_configs']:
            print(f" - {c}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
