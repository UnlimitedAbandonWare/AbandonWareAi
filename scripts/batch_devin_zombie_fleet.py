#!/usr/bin/env python3
"""batch_devin_zombie_fleet.py — Launches Devin Tasks D2 through D8 for the Zombie Resource Canceller Fleet."""
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
AGY_DEVIN = REPO_ROOT / "scripts" / "agy_devin.py"

TASKS = [
    {
        "topic": "orphan-port-releaser",
        "goal": "18180/18190/8080/5173/9898 고아 포트 및 소켓 누수 강제 회수기 구현",
        "files": "scripts/orphan_port_releaser.py,scripts/tests/test_orphan_port_releaser.py",
    },
    {
        "topic": "stale-lease-lock-cleaner",
        "goal": "만료 리스, 임시 락 및 고아 파일 잔재 정화기 구현",
        "files": "scripts/stale_lease_lock_cleaner.py,scripts/tests/test_stale_lease_lock_cleaner.py",
    },
    {
        "topic": "resource-quant-reporter",
        "goal": "자원 회수 메트릭 계량화 및 Markdown/JSONL 정량 리포터 CLI 구현",
        "files": "scripts/resource_quant_report.py,scripts/tests/test_resource_quant_report.py",
    },
    {
        "topic": "zombie-canceller-daemon",
        "goal": "주기적/임계치 기반 백그라운드 좀비 캔슬러 자동 감시 데몬 구현",
        "files": "scripts/zombie_canceller_daemon.py,scripts/tests/test_zombie_canceller_daemon.py",
    },
    {
        "topic": "runtime-resource-guard",
        "goal": "Start-RAG 및 런타임 기동 전후 선제적 포트/프로세스 자동 소탕 훅 구현",
        "files": "scripts/runtime_resource_guard.ps1,scripts/tests/test_runtime_resource_guard.ps1",
    },
    {
        "topic": "wmi-process-tree-scanner",
        "goal": "Win32_Process 기반 명령행 및 demo-1 작업 디렉토리 연관 고아 트리 정밀 식별기 구현",
        "files": "scripts/wmi_process_tree_scanner.py,scripts/tests/test_wmi_process_tree_scanner.py",
    },
    {
        "topic": "zombie-canceller-master",
        "goal": "8대 캔슬러 모듈 통합 원스톱 마스터 런처 CLI 및 배치 스크립트 구현",
        "files": "scripts/zombie_canceller_master.py,scripts/run_zombie_canceller.cmd",
    },
]

def main():
    print(f"=== Launching Zombie Resource Canceller Fleet (D2 ~ D8) ===")
    for i, t in enumerate(TASKS, start=2):
        print(f"\n[D{i}] Dispatching {t['topic']}...")
        cmd = [
            sys.executable, "-B", str(AGY_DEVIN), "launch",
            "--topic", t["topic"],
            "--goal", t["goal"],
            "--files", t["files"]
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        print(res.stdout)
        if res.stderr:
            print(f"[STDERR] {res.stderr}")
        time.sleep(2)  # small backoff between launches to reduce lock contention

if __name__ == "__main__":
    main()
