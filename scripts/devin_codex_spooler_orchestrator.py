#!/usr/bin/env python3
"""devin_codex_spooler_orchestrator.py — Devin 6-Worker Swarm Orchestrator for Codex Thread Concurrency Guard.

Coordinates 6 specialized Devin workers in parallel to design, implement,
and verify the Codex Thread Active-Writer Spooler & Semaphore System:

  - Worker 1 (d1-spool-engine)       : Local Spool Queue Storage Engine (FIFO/Priority)
  - Worker 2 (d2-active-detector)    : Preflight Active-Writer State Detector
  - Worker 3 (d3-semaphore-guard)    : Thread-scoped Semaphore & Distributed File Lock Guard
  - Worker 4 (d4-idle-flusher)       : Autonomous Idle Flusher Daemon
  - Worker 5 (d5-signal-connector)   : Orchestra Signal Bus (orchestra_signal.py) Bridge
  - Worker 6 (d6-concurrency-verifier): E2E Multi-Process Stress Verifier & Receipt Generator
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parents[1]
ORCH_DIR = REPO_ROOT / "data" / "agent-handoff" / "devin-codex-spooler"
ORCH_DIR.mkdir(parents=True, exist_ok=True)
BOARD_FILE = ORCH_DIR / "ORCHESTRATOR_BOARD_6X.json"
BOARD_MD = ORCH_DIR / "ORCHESTRATOR_BOARD_6X.md"
DOWNLOADS_DIR = Path(r"C:\Users\nninn\Downloads")
SIGNAL_PY = REPO_ROOT / "scripts" / "orchestra_signal.py"

WORKERS = [
    {
        "id": "d1",
        "name": "d1-spool-engine",
        "role": "Local Spool Storage Engine",
        "topic": "spooler-d1-storage-engine",
        "pinned": [
            "scripts/codex_spool_engine.py",
            "data/agent-handoff/devin-codex-spooler/d1_report.md",
        ],
        "goal": "data/agent-handoff/codex-queue/<threadId>/pending/ 및 history/ 디렉토리 구조, JSON 페이로드(msg_id, thread_id, prompt, priority, timestamp) 직렬화 및 우선순위/FIFO 큐잉 엔진 구현",
    },
    {
        "id": "d2",
        "name": "d2-active-detector",
        "role": "Preflight Active-Writer Detector",
        "topic": "spooler-d2-active-detector",
        "pinned": [
            "scripts/codex_active_detector.py",
            "data/agent-handoff/devin-codex-spooler/d2_report.md",
        ],
        "goal": "codex_app:send_message_to_thread 호출 직전 스레드의 Active Writer 및 Busy 상태를 초고속(10ms 이내) 검사하여 401ms 에러 회피 인터셉터 구현",
    },
    {
        "id": "d3",
        "name": "d3-semaphore-guard",
        "role": "Semaphore & File Lock Guard",
        "topic": "spooler-d3-semaphore-guard",
        "pinned": [
            "scripts/codex_semaphore_guard.py",
            "data/agent-handoff/devin-codex-spooler/d3_report.md",
        ],
        "goal": "스레드별 active_writer.lock 파일 세마포어 원자적 획득/해제 및 300초 초과 Stale 락 자동 청소(GC) 가드 구현",
    },
    {
        "id": "d4",
        "name": "d4-idle-flusher",
        "role": "Autonomous Idle Flusher Daemon",
        "topic": "spooler-d4-idle-flusher",
        "pinned": [
            "scripts/codex_idle_flusher.py",
            "data/agent-handoff/devin-codex-spooler/d4_report.md",
        ],
        "goal": "스레드가 유휴(idle) 상태로 전환되었을 때 pending 큐의 메시지를 지수 백오프(Exponential Backoff & Jitter)로 안전하게 순차 발송하는 플러시 워커 구현",
    },
    {
        "id": "d5",
        "name": "d5-signal-connector",
        "role": "Orchestra Signal Bus Bridge",
        "topic": "spooler-d5-signal-connector",
        "pinned": [
            "scripts/codex_signal_connector.py",
            "data/agent-handoff/devin-codex-spooler/d5_report.md",
        ],
        "goal": "orchestra_signal.py를 호출하여 THREAD_BUSY, MSG_SPOOLED, IDLE_DETECTED, FLUSH_COMPLETED 이벤트를 브로드캐스트하고 에이전트 간 동기화 보장",
    },
    {
        "id": "d6",
        "name": "d6-concurrency-verifier",
        "role": "E2E Concurrency Stress Verifier",
        "topic": "spooler-d6-concurrency-verifier",
        "pinned": [
            "tests/test_codex_spooler_concurrency.py",
            "data/agent-handoff/devin-codex-spooler/d6_report.md",
        ],
        "goal": "10개 이상의 동시 발송 시나리오에서 already has an active writer 에러 0건 증명, 100% 스풀 적재 후 idle 시 순차 도달 E2E 검증 및 영수증 발행",
    },
]


def emit_orchestra_signal(worker: Dict[str, Any]) -> None:
    """Publish an orchestra signal for each worker."""
    if not SIGNAL_PY.exists():
        return
    summary = f"[{worker['id']}] {worker['role']} — {worker['goal'][:60]}"
    cmd = [
        sys.executable,
        "-B",
        str(SIGNAL_PY),
        "new",
        "--from",
        "agy",
        "--to",
        "devin",
        "--kind",
        "devin-signal",
        "--lane",
        "DEVIN",
        "--priority",
        "P0",
        "--evidence-tier",
        "확인됨",
        "--summary",
        summary,
        "--notes",
        f"Worker: {worker['name']}\nPinned: {', '.join(worker['pinned'])}\nGoal: {worker['goal']}",
        "--files",
    ] + worker["pinned"]
    try:
        subprocess.run(cmd, cwd=str(REPO_ROOT), check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def generate_briefs() -> List[Path]:
    """Generate the 6 file-disjoint briefs in handoff folder and Downloads."""
    created = []
    for w in WORKERS:
        fname = f"PASTE_DEVIN_{w['name']}.txt"
        brief_path = ORCH_DIR / fname
        pinned_str = ", ".join(w["pinned"])

        content = f"""# DISPATCH HEADER (devin-dispatch, non-interactive run)
- 상태: CODEX_SPOOLER_FLEET (swarm-6x; file-disjoint)
- owner: {w['name']}
- Project Root: C:\\AbandonWare\\demo-1\\demo-1\\src
- 수정 허용: {pinned_str}
- Model: swe-2-1-max (legacy swe-2-max switchable)

## Role: {w['role']}
## Goal: {w['goal']}

## Acceptance Criteria:
1. 지정된 수정 허용 파일 외의 파일은 절대 수정하지 않는다 (100% File-disjoint).
2. orchestra_signal.py 를 통해 작업 진행 및 완료 상태를 보고한다.
3. 작업 완료 시 {w['pinned'][-1]} 에 검증 로그와 함께 'STATUS: DONE'을 기록한다.

VERIFY: python -B tests/test_codex_spooler_concurrency.py
EXPECT: Ran 1 test in .* OK
STATUS: QUEUED
"""
        brief_path.write_text(content, encoding="utf-8")
        # Copy to Downloads
        dl_path = DOWNLOADS_DIR / fname
        dl_path.write_text(content, encoding="utf-8")

        emit_orchestra_signal(w)
        created.append(brief_path)

    # Update Board
    board_data = {
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "mission": "Codex Thread Active-Writer Concurrency Guard & Spooler",
        "target_thread": "01a1ed6d-0c48-7183-bd98-2ad3b99ae58b",
        "status": "DISPATCHED_6X",
        "workers": {w["id"]: {"name": w["name"], "role": w["role"], "status": "QUEUED"} for w in WORKERS},
    }
    BOARD_FILE.write_text(json.dumps(board_data, indent=2, ensure_ascii=False), encoding="utf-8")

    md_lines = [
        "# Codex Thread Spooler 6X Devin Orchestrator Board",
        f"- Updated: {board_data['updated_at']}",
        "- Mission: Prevent 'already has an active writer' via preflight state check & local spool semaphore",
        "",
        "| ID | Worker | Role | Pinned Targets | Status |",
        "|---|---|---|---|---|",
    ]
    for w in WORKERS:
        md_lines.append(f"| {w['id']} | `{w['name']}` | {w['role']} | `{', '.join(w['pinned'])}` | QUEUED |")
    BOARD_MD.write_text("\n".join(md_lines), encoding="utf-8")

    return created


def check_status() -> Dict[str, Any]:
    """Check status of all 6 workers."""
    if not BOARD_FILE.exists():
        return {"error": "Board not initialized"}
    data = json.loads(BOARD_FILE.read_text(encoding="utf-8"))
    for w in WORKERS:
        report_file = REPO_ROOT / w["pinned"][-1]
        code_file = REPO_ROOT / w["pinned"][0]
        if report_file.exists() and code_file.exists():
            text = report_file.read_text(encoding="utf-8", errors="ignore")
            if "STATUS: DONE" in text:
                data["workers"][w["id"]]["status"] = "DONE"
            else:
                data["workers"][w["id"]]["status"] = "IN_PROGRESS"
        elif code_file.exists():
            data["workers"][w["id"]]["status"] = "IN_PROGRESS"
        else:
            data["workers"][w["id"]]["status"] = "QUEUED"

    BOARD_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data


def main():
    parser = argparse.ArgumentParser(description="Devin 6X Codex Spooler Orchestrator")
    parser.add_argument("action", choices=["launch", "status", "clean"], help="Action to execute")
    args = parser.parse_args()

    if args.action == "launch":
        created = generate_briefs()
        print(f"Dispatched 6 workers, created {len(created)} briefs and orchestra signals.")
        print(f"Board saved to {BOARD_FILE}")

    elif args.action == "status":
        st = check_status()
        print(json.dumps(st, indent=2, ensure_ascii=False))

    elif args.action == "clean":
        for w in WORKERS:
            dl_file = DOWNLOADS_DIR / f"PASTE_DEVIN_{w['name']}.txt"
            dl_file.unlink(missing_ok=True)
            local_file = ORCH_DIR / f"PASTE_DEVIN_{w['name']}.txt"
            local_file.unlink(missing_ok=True)
        print("Cleaned up brief files from Downloads and handoff.")


if __name__ == "__main__":
    main()
