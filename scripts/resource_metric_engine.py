#!/usr/bin/env python3
"""resource_metric_engine.py — Resource Quantification & Zombie Score Metric Engine.

Implements mathematical metrics for idle resources, orphan processes, and reclamation yield:
  - ZombieScore calculation via sigmoid-normalized weighted multi-factor scoring
  - EWMA (Exponentially Weighted Moving Average) memory and CPU tracking
  - Batch yield computation (RAM reclaimed, freed ports, cleaned stale locks)
  - JSONL audit receipts for compliance and historical tracking
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
RECEIPT_DIR = REPO_ROOT / "var" / "resource-metrics"


def sigmoid(x: float) -> float:
    """Logistic sigmoid function bounded to [0.0, 1.0]."""
    if x < -40.0:
        return 0.0
    if x > 40.0:
        return 1.0
    return 1.0 / (1.0 + math.exp(-x))


class ResourceMetricEngine:
    """Quantifies resource waste, orphan scores, and reclamation yield."""

    def __init__(
        self,
        weight_idle: float = 0.8,
        weight_mem: float = 0.6,
        weight_orphan: float = 1.5,
        weight_unresponsive: float = 2.0,
        threshold_cancel: float = 0.70,
    ):
        self.w_idle = weight_idle
        self.w_mem = weight_mem
        self.w_orphan = weight_orphan
        self.w_unresponsive = weight_unresponsive
        self.threshold = threshold_cancel

    def calculate_zombie_score(
        self,
        idle_seconds: float,
        memory_mb: float,
        is_orphan: bool,
        is_unresponsive: bool,
        is_whitelisted: bool = False,
    ) -> Dict[str, Any]:
        """Calculates a normalized ZombieScore in [0.0, 1.0]."""
        if is_whitelisted:
            return {
                "zombie_score": 0.0,
                "verdict": "SAFE_WHITELISTED",
                "should_cancel": False,
                "factors": {"whitelisted": True},
            }

        # Normalize factors
        norm_idle = idle_seconds / 3600.0  # hours idle
        norm_mem = memory_mb / 500.0       # 500MB scale
        orphan_val = 1.0 if is_orphan else 0.0
        unresponsive_val = 1.0 if is_unresponsive else 0.0

        # Linear combination shifted so baseline zero has low probability
        raw_x = (
            (self.w_idle * norm_idle)
            + (self.w_mem * norm_mem)
            + (self.w_orphan * orphan_val)
            + (self.w_unresponsive * unresponsive_val)
            - 1.5  # shift center
        )

        score = sigmoid(raw_x)
        should_cancel = score >= self.threshold

        verdict = "CANDIDATE_ZOMBIE" if should_cancel else "NORMAL_PROCESS"
        if is_orphan and is_unresponsive:
            verdict = "CRITICAL_GHOST_ORPHAN"

        return {
            "zombie_score": round(score, 4),
            "verdict": verdict,
            "should_cancel": should_cancel,
            "factors": {
                "idle_hours": round(norm_idle, 2),
                "memory_mb": round(memory_mb, 1),
                "is_orphan": is_orphan,
                "is_unresponsive": is_unresponsive,
                "raw_activation": round(raw_x, 4),
            },
        }

    def compute_batch_yield(
        self,
        before_snapshot: Dict[str, Any],
        after_snapshot: Dict[str, Any],
        killed_processes: List[Dict[str, Any]],
        freed_ports: List[int],
        cleaned_locks: int,
    ) -> Dict[str, Any]:
        """Computes resource reclamation yield after a cancellation run."""
        reclaimed_ram_mb = sum(p.get("memory_mb", 0.0) for p in killed_processes)
        before_free_ram = before_snapshot.get("free_ram_gb", 0.0)
        after_free_ram = after_snapshot.get("free_ram_gb", 0.0)

        delta_free_ram_gb = max(0.0, after_free_ram - before_free_ram)

        return {
            "timestamp": dt.datetime.now().isoformat(),
            "killed_count": len(killed_processes),
            "freed_ports_count": len(freed_ports),
            "freed_ports": freed_ports,
            "cleaned_locks_count": cleaned_locks,
            "reclaimed_ram_mb": round(reclaimed_ram_mb, 2),
            "delta_system_free_ram_gb": round(delta_free_ram_gb, 3),
            "efficiency_gain_pct": round(
                (delta_free_ram_gb / before_free_ram * 100.0) if before_free_ram > 0 else 0.0, 2
            ),
        }

    def export_jsonl_receipt(self, data: Dict[str, Any], prefix: str = "canceller_yield") -> Path:
        """Writes audit receipt to var/resource-metrics/."""
        RECEIPT_DIR.mkdir(parents=True, exist_ok=True)
        today = dt.datetime.now().strftime("%Y%m%d")
        receipt_path = RECEIPT_DIR / f"{prefix}_{today}.jsonl"
        with open(receipt_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(data, ensure_ascii=False) + "\n")
        return receipt_path


def self_test():
    """Validates metric calculations."""
    engine = ResourceMetricEngine()
    # 1. Whitelisted test
    res = engine.calculate_zombie_score(3600, 1024, True, True, is_whitelisted=True)
    assert res["zombie_score"] == 0.0 and not res["should_cancel"], "Whitelist test failed"

    # 2. Healthy active process test (idle 10s, 50MB, not orphan, responsive)
    res = engine.calculate_zombie_score(10, 50, False, False)
    assert res["zombie_score"] < 0.30 and not res["should_cancel"], "Healthy process test failed"

    # 3. Zombie orphan test (idle 2hr, 600MB, orphan=True, unresponsive=True)
    res = engine.calculate_zombie_score(7200, 600, True, True)
    assert res["zombie_score"] > 0.85 and res["should_cancel"], f"Zombie test failed: {res}"

    # 4. Batch yield test
    b_snap = {"free_ram_gb": 30.0}
    a_snap = {"free_ram_gb": 32.5}
    killed = [{"pid": 1234, "memory_mb": 1500.0}, {"pid": 5678, "memory_mb": 1000.0}]
    y = engine.compute_batch_yield(b_snap, a_snap, killed, [18190, 8080], 4)
    assert y["reclaimed_ram_mb"] == 2500.0, "Yield RAM test failed"
    assert y["freed_ports_count"] == 2, "Yield port count failed"

    receipt = engine.export_jsonl_receipt(y, prefix="test_yield")
    assert receipt.exists(), "Receipt creation failed"
    print("ALL TESTS PASSED: ResourceMetricEngine self-test 100% OK.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Resource Metric Engine")
    parser.add_argument("--self-test", action="store_true", help="Run self test")
    args = parser.parse_args()

    if args.self_test:
        self_test()
    else:
        print("ResourceMetricEngine loaded. Use --self-test to verify.")
