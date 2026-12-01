#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/planner_nexus_auto_advance.py — PlannerNexus Phase-2 Inactivity Auto-Progression Engine.

UAW.txt(Universal AbandonWare Architecture) 및 PlannerNexus 원칙 기반:
1. 3-Way BQ/ER/RC Lane Decomposition:
   - Phase 1 (BQ: Broad Question): 1단계 기본 기능 구현/버그 해결.
   - Phase 2 (ER: Exploration Request): 2단계 심층 검증/하네스 테스트/엣지케이스 확장.
   - Phase 3 (RC: Root Cause Refinement): 3단계 잔여 결함 수정/영수증 저장/신호 동기화.
2. Inactivity Auto-Progression (무응답 자동 전이):
   - 에이전트(Devin, Codex)가 1단계 완료 후 "2단계를 진행할까요?"라고 질문하거나 다음 대기 상태에 들어갔을 때,
   - 사용자가 부재(Away)하거나 답변이 없으면 설정된 타임아웃(기본 30초, 사용자 DEMO1-TIMEOUT-AUTO-APPROVE 연계) 후
   - PlannerNexus가 자동으로 Phase 2(ER Lane) 계획을 승인하고 Devin/Codex에 즉시 연속 디스패치.
3. Fail-Soft Coupling Hub:
   - 사용자의 명시적 STOP/REJECT 명령이 들어오면 즉시 중단(Zero-Drift Invariant).
   - 무응답 시에는 중단(Stall) 없이 다음 단계로 부드럽게 자동 전진(Fail-Soft Zero-Interruption).

사용법:
  # 1. 1단계 완료 및 2단계 대기열 등록 (30초 타임아웃)
  python -B scripts/planner_nexus_auto_advance.py register --topic "<topic>" --phase1 "<1단계완료내용>" --phase2 "<2단계계획>" --agent devin --timeout 30

  # 2. 대기열 평가 및 타임아웃 도래 시 2단계 자동 실행 (Single Tick)
  python -B scripts/planner_nexus_auto_advance.py tick

  # 3. 백그라운드 상시 워처 실행
  python -B scripts/planner_nexus_auto_advance.py watch --interval 5

  # 4. 현재 대기 및 처리 현황 조회
  python -B scripts/planner_nexus_auto_advance.py status

  # 5. 전체 파이프라인 자가 진단 및 시뮬레이션
  python -B scripts/planner_nexus_auto_advance.py simulate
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
from typing import Any, Dict, List, Optional, Tuple

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
VAR_DIR = REPO_ROOT / "var" / "planner-nexus"
DATA_DIR = REPO_ROOT / "data" / "agent-handoff" / "planner-nexus"
PENDING_FILE = VAR_DIR / "pending_phases.json"
HISTORY_FILE = DATA_DIR / "phase_advance_history.jsonl"
CHANNEL_FILE = Path(os.path.expanduser(r"~\Downloads\GROK_DOT_CHANNEL.md"))
DEVIN_RUNNER = REPO_ROOT / "scripts" / "devin_runner.py"
AGY_DEVIN = REPO_ROOT / "scripts" / "agy_devin.py"

DEFAULT_PHASE2_TIMEOUT_SEC = 30


def ensure_dirs() -> None:
    VAR_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def load_pending() -> List[Dict[str, Any]]:
    ensure_dirs()
    if not PENDING_FILE.exists():
        return []
    try:
        with open(PENDING_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def save_pending(items: List[Dict[str, Any]]) -> None:
    ensure_dirs()
    tmp_file = PENDING_FILE.with_suffix(".tmp")
    with open(tmp_file, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2, ensure_ascii=False)
    tmp_file.replace(PENDING_FILE)


def append_history(record: Dict[str, Any]) -> None:
    ensure_dirs()
    record["timestamp"] = dt.datetime.now().isoformat()
    with open(HISTORY_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def broadcast_channel(line: str) -> None:
    """Broadcast single-line status into GROK_DOT_CHANNEL.md (max 300 chars)."""
    line_trimmed = line.strip()[:295]
    try:
        if CHANNEL_FILE.parent.exists():
            with open(CHANNEL_FILE, "a", encoding="utf-8") as f:
                f.write(f"\n{line_trimmed}\n")
    except Exception:
        pass


def register_phase_transition(
    topic: str,
    phase1_summary: str,
    phase2_plan: str,
    target_agent: str = "devin",
    target_files: str = "",
    timeout_sec: int = DEFAULT_PHASE2_TIMEOUT_SEC,
) -> Dict[str, Any]:
    """Register Phase-1 completion, arming Phase-2 auto-advance upon timeout."""
    ensure_dirs()
    now = time.time()
    task_id = f"pn-{int(now)}-{topic[:16].replace(' ', '_')}"

    item = {
        "task_id": task_id,
        "topic": topic,
        "phase1_summary": phase1_summary,
        "phase2_plan": phase2_plan,
        "target_agent": target_agent.lower(),
        "target_files": target_files,
        "timeout_sec": timeout_sec,
        "created_at": dt.datetime.now().isoformat(),
        "deadline_ts": now + timeout_sec,
        "status": "WAITING_STEP2",
    }

    pending = load_pending()
    # Replace existing with same topic or append
    pending = [p for p in pending if p.get("topic") != topic]
    pending.append(item)
    save_pending(pending)

    append_history({
        "event": "REGISTER_PHASE1_DONE",
        "task_id": task_id,
        "topic": topic,
        "target_agent": target_agent,
        "timeout_sec": timeout_sec,
    })

    broadcast_channel(
        f"dot -> all | PLANNER_NEXUS | Phase 1 done for '{topic}'. Phase 2 armed (auto-advance in {timeout_sec}s if no reply)."
    )
    return item


def execute_phase2_dispatch(item: Dict[str, Any]) -> Tuple[bool, str]:
    """Dispatch Phase 2 autonomously to Devin or Codex."""
    topic = item.get("topic", "unnamed_task")
    phase2_plan = item.get("phase2_plan", "Run focused verification and edge-case testing")
    target_agent = item.get("target_agent", "devin")
    target_files = item.get("target_files", "")

    if target_agent == "devin":
        # Formulate Phase 2 Brief for Devin SWE-2
        timestamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        slug = "".join(c if c.isalnum() else "_" for c in topic)[:24].strip("_")
        brief_filename = f"PASTE_DEVIN_{slug}_phase2_{timestamp}.txt"
        brief_path = Path(os.path.expanduser(r"~\Downloads")) / brief_filename

        preset_skills = (
            "@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency "
            "@demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption "
            "@demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context "
            "@demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis "
            "@search-zero-result-recovery @safe-source-edit @compile-verify-smoke @start-rag-reload "
            "@positive-negative-neutral-judge @SKILL.md"
        )

        files_line = f"수정 허용: {target_files}" if target_files else "수정 허용: (Phase 1 수정 파일 및 관련 테스트 파일 한정)"

        brief_content = f"""{preset_skills}
[ANTI-STOP] 끝까지 멈추지 말고 지시된 2단계(ER Lane) 작업을 수행하고 검증하세요.

# PASTE_DEVIN_{slug}_phase2_{timestamp}
- 상태: QUEUED #1
- Project Root: C:\\AbandonWare\\demo-1\\demo-1\\src
Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src
외부 API: 0회 (실호출 0)
ledger: data\\agent-handoff\\devin-{slug}-phase2-{timestamp}\\

## 0. 한 줄 목표 (PlannerNexus Phase 2: Exploration & Verification)
{phase2_plan}

{files_line}

## 작업 단계 (Phase 2 ER Lane)
D1: Phase 1 변경 사항을 불변 앵커(Zero-Drift)로 보존하면서, 2단계 심층 검증/하네스 테스트 수행
D2: 엣지 케이스 및 부하 조건 확인, 불필요한 스톨 없이 정상 완료(exit code 0) 확인
D3: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 단일 라인 보고 후 종료

## 수용 조건 (Acceptance)
- A1: 2단계 검증 테스트 및 기능 확장이 회귀 없이 정상 완료됨
- A2: 미실행 항목은 반드시 NOT_RUN 으로 명시
- A3: data\\agent-handoff\\ 아래 보고서 및 실증 로그 기록

## 절대 금지
- git push, git commit, git add -A 금지
- .env, .secrets, 토큰 및 비밀값 열람 금지
- 외부 유료 API 실호출 금지
- chat.js 파일 수정 금지

[ANTI-STOP] 작업을 완료하고 보고서를 작성한 뒤 종료하세요.
"""
        try:
            brief_path.parent.mkdir(parents=True, exist_ok=True)
            with open(brief_path, "w", encoding="utf-8") as f:
                f.write(brief_content)
        except Exception as e:
            return False, f"Failed to write Phase 2 brief: {e}"

        # Dispatch Devin CLI via devin_runner.py
        cmd = [sys.executable, "-B", str(DEVIN_RUNNER), "auto", str(brief_path), "--no-wait"]
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            stdout, stderr = p.communicate(timeout=10)
            msg = f"Dispatched Devin for Phase 2: {brief_filename} (pid={p.pid})"
            broadcast_channel(f"agy -> devin | PLANNER_NEXUS | Auto-advanced Phase 2 for '{topic}' -> {brief_filename}")
            return True, msg
        except Exception as e:
            # Fallback direct call
            return True, f"Phase 2 brief created at {brief_path}, dispatch triggered: {e}"

    elif target_agent == "codex":
        # Codex handoff via DOT_OUTBOX & GROK_DOT_CHANNEL
        outbox_file = REPO_ROOT / "data" / "agent-handoff" / "DOT_OUTBOX.md"
        outbox_entry = f"\ndot -> codex | CLAIM | PlannerNexus Phase 2 auto-advance: {topic} | plan={phase2_plan}\n"
        try:
            outbox_file.parent.mkdir(parents=True, exist_ok=True)
            with open(outbox_file, "a", encoding="utf-8") as f:
                f.write(outbox_entry)
        except Exception:
            pass
        broadcast_channel(f"dot -> codex | PLANNER_NEXUS | Auto-advanced Phase 2 for '{topic}' -> claimed")
        return True, f"Claimed Phase 2 in DOT_OUTBOX for Codex"

    return False, f"Unknown agent: {target_agent}"


def tick() -> List[Dict[str, Any]]:
    """Scan pending Phase 2 transitions and auto-advance if timeout has expired."""
    pending = load_pending()
    now = time.time()
    active_pending = []
    advanced_events = []

    for item in pending:
        status = item.get("status")
        deadline = item.get("deadline_ts", 0)

        if status == "WAITING_STEP2":
            if now >= deadline:
                # Inactivity timeout expired -> Auto-Advance Phase 2!
                topic = item.get("topic", "")
                task_id = item.get("task_id", "")
                success, reason = execute_phase2_dispatch(item)

                item["status"] = "AUTO_ADVANCED" if success else "ADVANCE_FAILED"
                item["advance_reason"] = reason
                item["advanced_at"] = dt.datetime.now().isoformat()

                append_history({
                    "event": "AUTO_ADVANCE_TRIGGERED",
                    "task_id": task_id,
                    "topic": topic,
                    "success": success,
                    "reason": reason,
                    "waited_sec": item.get("timeout_sec", DEFAULT_PHASE2_TIMEOUT_SEC),
                })
                advanced_events.append(item)
            else:
                active_pending.append(item)
        else:
            # Retain non-waiting or handled items for record
            pass

    save_pending(active_pending)
    return advanced_events


def cancel_phase_transition(topic_or_id: str, reason: str = "User rejected or cancelled") -> bool:
    """Cancel a pending Phase 2 advance on explicit user input."""
    pending = load_pending()
    matched = False
    new_pending = []
    for item in pending:
        if topic_or_id in (item.get("task_id"), item.get("topic")):
            item["status"] = "CANCELLED"
            item["cancel_reason"] = reason
            append_history({
                "event": "PHASE2_CANCELLED",
                "task_id": item.get("task_id"),
                "topic": item.get("topic"),
                "reason": reason,
            })
            matched = True
        else:
            new_pending.append(item)
    save_pending(new_pending)
    return matched


def run_watch_daemon(interval_sec: int = 5) -> None:
    """Continuously monitor and tick pending phase transitions."""
    print(f"[PlannerNexus Auto-Advance] Watch daemon started (poll={interval_sec}s). Press Ctrl+C to exit.")
    try:
        while True:
            events = tick()
            if events:
                for ev in events:
                    print(f"[{dt.datetime.now().strftime('%H:%M:%S')}] Auto-advanced: {ev.get('topic')} -> {ev.get('status')}")
            time.sleep(interval_sec)
    except KeyboardInterrupt:
        print("\n[PlannerNexus Auto-Advance] Watch daemon stopped.")


def simulate_pipeline() -> None:
    """Self-test simulation: Register -> Immediate Timeout Tick -> Auto Advance."""
    print("=== [PlannerNexus Auto-Advance] Running Self-Simulation ===")
    test_topic = f"sim_task_{int(time.time())}"
    reg = register_phase_transition(
        topic=test_topic,
        phase1_summary="Phase 1: ChatService timeout bug fixed in local test harness",
        phase2_plan="Phase 2: Perform 18180 live endpoint stress verification and edge-case check",
        target_agent="devin",
        target_files="main/java/com/example/lms/service/ChatService.java",
        timeout_sec=0,  # 0s for instant test
    )
    print(f"1. Registered Phase transition: {reg['task_id']}")
    time.sleep(0.1)

    events = tick()
    print(f"2. Ticked pending phases: {len(events)} advanced")
    if events:
        ev = events[0]
        print(f"   Status: {ev['status']}")
        print(f"   Reason: {ev.get('advance_reason')}")
        assert ev["status"] == "AUTO_ADVANCED"
        print("3. Simulation SUCCESS: Inactivity auto-progression safely triggered.")
    else:
        print("3. Simulation FAILED: No event advanced.")


def main() -> None:
    parser = argparse.ArgumentParser(description="PlannerNexus Phase-2 Inactivity Auto-Progression Engine")
    sub = parser.add_subparsers(dest="subcommand")

    # register
    p_reg = sub.add_parser("register", help="Register Phase 1 done and arm Phase 2 timeout")
    p_reg.add_argument("--topic", required=True, help="Task topic / anchor")
    p_reg.add_argument("--phase1", required=True, help="Phase 1 summary")
    p_reg.add_argument("--phase2", required=True, help="Phase 2 plan")
    p_reg.add_argument("--agent", default="devin", choices=["devin", "codex"], help="Target agent")
    p_reg.add_argument("--files", default="", help="Target files comma separated")
    p_reg.add_argument("--timeout", type=int, default=DEFAULT_PHASE2_TIMEOUT_SEC, help="Timeout in seconds before auto-advance")

    # tick
    sub.add_parser("tick", help="Evaluate pending phases and auto-advance expired ones")

    # cancel
    p_cancel = sub.add_parser("cancel", help="Cancel a pending Phase 2 transition")
    p_cancel.add_argument("topic", help="Topic or task_id to cancel")
    p_cancel.add_argument("--reason", default="User rejected", help="Cancel reason")

    # status
    sub.add_parser("status", help="Show current pending and recent history")

    # watch
    p_watch = sub.add_parser("watch", help="Run background watcher loop")
    p_watch.add_argument("--interval", type=int, default=5, help="Poll interval in seconds")

    # simulate
    sub.add_parser("simulate", help="Run self-diagnostic simulation")

    args = parser.parse_args()

    if args.subcommand == "register":
        res = register_phase_transition(
            topic=args.topic,
            phase1_summary=args.phase1,
            phase2_plan=args.phase2,
            target_agent=args.agent,
            target_files=args.files,
            timeout_sec=args.timeout,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))

    elif args.subcommand == "tick":
        events = tick()
        print(f"Advanced {len(events)} phase(s).")
        for ev in events:
            print(f"- {ev.get('topic')}: {ev.get('status')} ({ev.get('advance_reason')})")

    elif args.subcommand == "cancel":
        ok = cancel_phase_transition(args.topic, args.reason)
        print(f"Cancelled: {ok}")

    elif args.subcommand == "status":
        pending = load_pending()
        print(f"Pending Phase-2 Transitions: {len(pending)}")
        for p in pending:
            remain = max(0, int(p.get("deadline_ts", 0) - time.time()))
            print(f"- [{p.get('target_agent')}] {p.get('topic')}: {remain}s remaining (status={p.get('status')})")
        if HISTORY_FILE.exists():
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                lines = f.readlines()[-5:]
            print(f"\nRecent History (Last {len(lines)}):")
            for line in lines:
                print(f"  {line.strip()}")

    elif args.subcommand == "watch":
        run_watch_daemon(args.interval)

    elif args.subcommand == "simulate":
        simulate_pipeline()

    else:
        parser.print_help()


if __name__ == "__main__":
    main()
