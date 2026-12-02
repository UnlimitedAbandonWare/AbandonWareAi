#!/usr/bin/env python3
"""resource_quant_report.py — Generates comprehensive quantitative resource management reports.

Aggregates:
  - System memory and CPU state
  - Active vs zombie process counts
  - Reclaimed memory and freed ports from var/resource-metrics/*.jsonl receipts
  - Markdown output to docs/reports/RESOURCE_QUANT_LATEST.md
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

try:
    import psutil
except ImportError:
    psutil = None

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
from resource_metric_engine import ResourceMetricEngine
from zombie_process_detector import ZombieProcessDetector

REPORT_DIR = REPO_ROOT / "docs" / "reports"
METRICS_DIR = REPO_ROOT / "var" / "resource-metrics"


class ResourceQuantReporter:
    """Generates quantitative resource analysis and markdown artifacts."""

    def __init__(self):
        self.engine = ResourceMetricEngine()
        self.detector = ZombieProcessDetector(self.engine)

    def collect_audit_receipts(self) -> Dict[str, Any]:
        """Aggregates all receipts in var/resource-metrics/."""
        total_killed = 0
        total_freed_ports = set()
        total_reclaimed_ram_mb = 0.0
        total_cleaned_locks = 0
        receipt_count = 0

        if METRICS_DIR.exists():
            for f in METRICS_DIR.glob("*.jsonl"):
                for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if not line.strip():
                        continue
                    try:
                        data = json.loads(line)
                        receipt_count += 1
                        total_killed += data.get("killed_count", 0)
                        for p in data.get("freed_ports", []):
                            total_freed_ports.add(p)
                        total_reclaimed_ram_mb += data.get("reclaimed_ram_mb", 0.0)
                        total_cleaned_locks += data.get("cleaned_locks_count", 0)
                    except Exception:
                        pass

        return {
            "total_receipts": receipt_count,
            "total_killed_processes": total_killed,
            "total_freed_ports": sorted(list(total_freed_ports)),
            "total_reclaimed_ram_mb": round(total_reclaimed_ram_mb, 2),
            "total_cleaned_locks": total_cleaned_locks,
        }

    def generate_report(self) -> str:
        """Builds a complete quantitative markdown report."""
        now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        vmem = psutil.virtual_memory() if psutil else None
        total_ram_gb = round(vmem.total / (1024**3), 2) if vmem else 0.0
        free_ram_gb = round(vmem.available / (1024**3), 2) if vmem else 0.0
        used_ram_pct = vmem.percent if vmem else 0.0

        candidates = self.detector.scan_processes()
        stale_ports = self.detector.scan_ports()
        receipts_agg = self.collect_audit_receipts()

        md = f"""# 리소스 관리 정량화 리포트 (Resource Quantification Report)
- **생성 일시**: {now_str}
- **시스템 전체 메모리**: {total_ram_gb} GB (현재 가용: {free_ram_gb} GB, 사용률: {used_ram_pct}%)
- **측정 엔진**: `ResourceMetricEngine` (볼츠만 시그모이드 정규화)

---

## 1. 정량화 핵심 지표 요약 (Key Quantification Metrics)

| 측정 항목 | 현재 측정값 | 누적 회수/정화 실적 | 비고 |
|---|---|---|---|
| **좀비/고아 후보 프로세스** | `{len(candidates)}` 개 | `{receipts_agg['total_killed_processes']}` 개 소탕 완료 | $ZombieScore \ge 0.70$ 대상 |
| **유령 점유 포트 (Dead Ports)** | `{len(stale_ports)}` 개 | `{len(receipts_agg['total_freed_ports'])}` 개 해제 ({', '.join(map(str, receipts_agg['total_freed_ports'])) or '없음'}) | 18180/18190/8080/5173/9898 감시 |
| **회수된 가용 메모리 (RAM)** | - | `{receipts_agg['total_reclaimed_ram_mb']:.2f}` MB | 고아 워킹셋 강제 환원 |
| **정화된 잔재 락/리스 파일** | - | `{receipts_agg['total_cleaned_locks']}` 건 | dead PID 및 TTL 초과 파일 |
| **감사 영수증 발행 건수** | - | `{receipts_agg['total_receipts']}` 건 | `var/resource-metrics/` 영구 보존 |

---

## 2. 실시간 고아 프로세스 후보 분석 (Top Candidates)

| PID | 프로세스명 | 부모 PID (PPID) | 점유 메모리 | 좀비 점수 ($ZombieScore$) | 판정 등급 |
|---|---|---|---|---|---|
"""
        if not candidates:
            md += "| - | 없음 (정상 상태) | - | - | 0.00 | ALL_CLEAR |\n"
        else:
            for c in candidates[:10]:
                md += f"| `{c['pid']}` | `{c['name']}` | `{c['ppid']}` | `{c['memory_mb']:.1f} MB` | `{c['zombie_score']:.2f}` | **{c['verdict']}** |\n"

        md += f"""
---

## 3. 포트 점유 및 헬스체크 현황

| 포트 | 점유 PID | 프로세스명 | 헬스체크 응답 | 상태 판정 |
|---|---|---|---|---|
"""
        if not stale_ports:
            md += "| - | 없음 (모든 타깃 포트 정상/미점유) | - | 정상 | **HEALTHY** |\n"
        else:
            for sp in stale_ports:
                md += f"| `{sp['port']}` | `{sp['pid']}` | `{sp['process_name']}` | `{'응답' if sp['responsive'] else '무응답'}` | **{sp['status']}** |\n"

        md += """
---

## 4. 자동 캔슬러 운용 가이드
- **즉각 캔슬 (Live Apply)**: `python -B scripts/zombie_process_canceller.py --apply`
- **유령 포트 강제 회수**: `python -B scripts/orphan_port_releaser.py --apply`
- **만료 리스/락 정화**: `python -B scripts/stale_lease_lock_cleaner.py --apply`
- **통합 원스톱 마스터 실행**: `python -B scripts/zombie_canceller_master.py --apply`
"""
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        report_file = REPORT_DIR / "RESOURCE_QUANT_LATEST.md"
        report_file.write_text(md, encoding="utf-8")
        return md


def main():
    reporter = ResourceQuantReporter()
    md = reporter.generate_report()
    print("=== Resource Quantification Report Generated ===")
    print(f"Artifact written to docs/reports/RESOURCE_QUANT_LATEST.md")
    # Print excerpt
    for line in md.splitlines()[:25]:
        print(line)


if __name__ == "__main__":
    main()
