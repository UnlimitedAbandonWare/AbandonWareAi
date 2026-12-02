#!/usr/bin/env python3
"""devin_cap_unblock.py — Devin execution limit & concurrency unblocker.

Safely lifts and maximizes Devin execution limits across dispatch configurations:
1. dispatch.config.json:
   - maxConcurrent: 40 -> 60 (or custom)
   - perOwnerMax: 2 -> 30 (removes 2-task per owner throttle)
   - maxStartsPerTick: 4 -> 20 (lifts batch start rate limit)
   - startStaggerSec: 20 -> 3 (reduces startup delay)
   - capAfterRateLimit: 12 -> 30
   - perOwnerMaxOverrides: agy, user, devin, default -> 30+
2. devin_dispatch.ps1:
   - Math::Min clamp: 40 -> 100
3. pool-target.json:
   - max: 40 -> 60
4. Verifies via devin_runner status.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Dict

DISPATCH_DIR = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch")
DISPATCH_CONFIG = DISPATCH_DIR / "dispatch.config.json"
DISPATCH_PS1 = DISPATCH_DIR / "devin_dispatch.ps1"
POOL_TARGET = DISPATCH_DIR / "pool-target.json"


def backup_file(path: Path, tag: str) -> Path:
    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    bak_path = path.with_suffix(f"{path.suffix}.bak-{tag}-{ts}")
    shutil.copy2(path, bak_path)
    print(f"[BACKUP] Created {bak_path}")
    return bak_path


def unblock_dispatch_config(target_cap: int = 60, per_owner_max: int = 30) -> Dict[str, Any]:
    if not DISPATCH_CONFIG.is_file():
        raise FileNotFoundError(f"Config not found: {DISPATCH_CONFIG}")

    backup_file(DISPATCH_CONFIG, "capunblock")
    raw = DISPATCH_CONFIG.read_text(encoding="utf-8-sig")
    data = json.loads(raw)

    old_cap = data.get("maxConcurrent", 40)
    old_owner_max = data.get("perOwnerMax", 2)
    old_stagger = data.get("startStaggerSec", 20)
    old_tick_starts = data.get("maxStartsPerTick", 4)

    data["maxConcurrent"] = target_cap
    data["perOwnerMax"] = per_owner_max
    data["maxStartsPerTick"] = max(20, data.get("maxStartsPerTick", 4))
    data["startStaggerSec"] = 3
    data["capAfterRateLimit"] = max(30, data.get("capAfterRateLimit", 12))

    overrides = data.setdefault("perOwnerMaxOverrides", {})
    for key in ["agy", "user", "devin", "codex", "tt", "dsc", "default"]:
        overrides[key] = max(overrides.get(key, 0), per_owner_max)

    ts_kst = dt.datetime.now().strftime("%Y-%m-%d %H:%M KST")
    data["_note_unblock_20261111"] = (
        f"{ts_kst} user request: unblock Devin execution limits to max: "
        f"maxConcurrent {old_cap}->{target_cap}, perOwnerMax {old_owner_max}->{per_owner_max}, "
        f"startStaggerSec {old_stagger}->3, maxStartsPerTick {old_tick_starts}->20."
    )

    DISPATCH_CONFIG.write_text(json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8")
    print(f"[UNBLOCK CONFIG] maxConcurrent: {old_cap} -> {target_cap}, perOwnerMax: {old_owner_max} -> {per_owner_max}")
    return data


def unblock_dispatch_ps1(clamp_ceiling: int = 100) -> bool:
    if not DISPATCH_PS1.is_file():
        raise FileNotFoundError(f"Dispatcher script not found: {DISPATCH_PS1}")

    content = DISPATCH_PS1.read_text(encoding="utf-8", errors="replace")
    pat = r"\$MaxConcurrent\s*=\s*\[Math\]::Max\(1,\s*\[Math\]::Min\(\d+,\s*\$MaxConcurrent\)\)"
    match = re.search(pat, content)
    if not match:
        print("[WARN] MaxConcurrent clamp pattern not found in devin_dispatch.ps1")
        return False

    backup_file(DISPATCH_PS1, "capunblock")
    new_line = (
        f"$MaxConcurrent = [Math]::Max(1, [Math]::Min({clamp_ceiling}, $MaxConcurrent))  "
        f"# devincap-unblock 2026-11-11 user: clamp lifted to {clamp_ceiling}"
    )
    new_content = content[:match.start()] + new_line + content[match.end():]
    DISPATCH_PS1.write_text(new_content, encoding="utf-8")
    print(f"[UNBLOCK DISPATCHER] Raised clamp ceiling to {clamp_ceiling}")
    return True


def unblock_pool_target(target_cap: int = 60) -> None:
    if not POOL_TARGET.is_file():
        return
    try:
        backup_file(POOL_TARGET, "capunblock")
        data = json.loads(POOL_TARGET.read_text(encoding="utf-8-sig"))
        data["max"] = max(target_cap, data.get("max", 40))
        data["desired"] = max(20, data.get("desired", 10))
        data["updatedAt"] = dt.datetime.now().isoformat()
        data["note_capunblock"] = f"2026-11-11: unblocked max to {target_cap}"
        POOL_TARGET.write_text(json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8")
        print(f"[UNBLOCK POOL TARGET] Raised pool max to {target_cap}")
    except Exception as e:
        print(f"[WARN] Failed to update pool-target.json: {e}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Unblock Devin execution limits and raise concurrency caps")
    parser.add_argument("--cap", type=int, default=60, help="Target global maxConcurrent cap (default 60)")
    parser.add_argument("--owner-max", type=int, default=30, help="Target perOwnerMax limit (default 30)")
    parser.add_argument("--clamp", type=int, default=100, help="Dispatcher clamp ceiling (default 100)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate without writing files")
    args = parser.parse_args()

    print("=== Devin Execution Limit Unblocker ===")
    if args.dry_run:
        print(f"[DRY-RUN] Would unblock to cap={args.cap}, perOwnerMax={args.owner_max}, clamp={args.clamp}")
        return 0

    unblock_dispatch_config(target_cap=args.cap, per_owner_max=args.owner_max)
    unblock_dispatch_ps1(clamp_ceiling=args.clamp)
    unblock_pool_target(target_cap=args.cap)

    print("\n[VERIFY] Checking devin_runner status...")
    repo_root = Path(__file__).resolve().parents[1]
    runner_py = repo_root / "scripts" / "devin_runner.py"
    if runner_py.is_file():
        subprocess.run([sys.executable, "-B", str(runner_py), "status"], check=False)

    return 0


if __name__ == "__main__":
    sys.exit(main())
