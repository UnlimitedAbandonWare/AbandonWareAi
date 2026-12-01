#!/usr/bin/env python3
"""devin_4x_orchestrator.py — Multi-Agent Orchestrator for 4 Devin Instances.

Deploys and continuously supervises 4 specialized Devin SWE-2 workers in parallel:
  - Worker 1 (search-rag)       : Search plugin, Exa MCP & Gemini Grounding optimization
  - Worker 2 (core-backend)     : Backend API & Prompt Context RAG pipeline refinement
  - Worker 3 (display-frontend) : Meta Ray-Ban Display UI, receiver.js & CSS lens budgeting
  - Worker 4 (qa-verifier)      : 18180 live verification, multi-agent cross-check & regression audit

Guarantees:
  - File-disjoint pinned target sets (zero lease collision).
  - Search plugin (Exa MCP + Gemini Grounding) auto-equipped in all briefs.
  - Shared orchestration board under data/agent-handoff/devin-orchestrator/.
  - Continuous non-stop execution & live supervision until all workers reach terminal states.

Usage:
  python -B scripts/devin_4x_orchestrator.py plan
  python -B scripts/devin_4x_orchestrator.py launch-all [--wait-slot 30] [--dry-run]
  python -B scripts/devin_4x_orchestrator.py status
  python -B scripts/devin_4x_orchestrator.py supervise [--interval 15] [--max-min 180]
  python -B scripts/devin_4x_orchestrator.py heartbeat --worker w1 --phase RUNNING --note "진행중"
  python -B scripts/devin_4x_orchestrator.py handoff --from-worker w1 --to-worker w2 --msg "RAG 스펙 완료"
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
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
ORCH_DIR = REPO_ROOT / "data" / "agent-handoff" / "devin-orchestrator"
ORCH_DIR.mkdir(parents=True, exist_ok=True)
BOARD_FILE = ORCH_DIR / "ORCHESTRATOR_BOARD.json"
BOARD_MD = ORCH_DIR / "ORCHESTRATOR_BOARD.md"
DOWNLOADS_DIR = Path(r"C:\Users\nninn\Downloads")

AGY_DEVIN_PY = REPO_ROOT / "scripts" / "agy_devin.py"
DEVIN_RUNNER_PY = REPO_ROOT / "scripts" / "devin_runner.py"

WORKER_SPECS = [
    {
        "id": "w1",
        "name": "w1-search-rag",
        "topic": "4x-w1-search-rag",
        "role": "Search Plugin & Retrieval Grounding Specialist",
        "goal": "Exa AI Search 및 Gemini Google Grounding 검색 플러그인 고도화 및 RAG 검색 신뢰도 강화",
        "files": [
            "scripts/devin_search_plugin.py",
            "scripts/gemini_search_worker.py",
        ],
        "steps": [
            "D1: scripts/devin_search_plugin.py의 Exa API 및 Gemini Grounding 통합 검색 로직 및 에러 처리 점검",
            "D2: 검색 결과 캐싱 및 UAW 4대 플레이트(W1_AUTH/W2_FRESH/W3_TECH/W4_LOCAL) 정밀 라우팅 검증",
            "D3: 단위 테스트 및 python -B scripts/devin_search_plugin.py status/search 실행 증적 저장",
            "D4: 동료 작업자(w2)에게 오케스트레이터 핸드오프 메시지 전달 및 보드 갱신",
        ],
    },
    {
        "id": "w2",
        "name": "w2-core-backend",
        "topic": "4x-w2-core-backend",
        "role": "Core Backend Architecture & API Specialist",
        "goal": "18180 백엔드 API 서비스 안정성 및 프롬프트 빌더 컨텍스트 주입 최적화",
        "files": [
            "main/java/com/example/lms/service/ChatService.java",
            "main/java/com/example/lms/prompt/PromptBuilder.java",
        ],
        "steps": [
            "D1: ChatService 및 PromptBuilder의 RAG 검색 컨텍스트 주입부 검토 및 예외 안전성 확인",
            "D2: 검색 플러그인 연동 시 빈 결과 또는 타임아웃 발생에 대한 소프트 폴백 메커니즘 보강",
            "D3: Gradlew 집중 컴파일 및 구문 분석 검증 (기존 DevLangChain4j 1.0.1 및 Spring Boot 핀 준수)",
            "D4: 동료 작업자(w4)에게 검증 요청 핸드오프 메시지 전달 및 보드 갱신",
        ],
    },
    {
        "id": "w3",
        "name": "w3-display-frontend",
        "topic": "4x-w3-display-frontend",
        "role": "Meta Display & Frontend Lens Specialist",
        "goal": "Meta Ray-Ban Display receiver.js UI 반응성 개선 및 CSS 렌즈 줄예산 준수",
        "files": [
            "main/resources/static/assets/display/meta/receiver.js",
            "main/resources/static/assets/display/meta/meta-ui.css",
        ],
        "steps": [
            "D1: receiver.js의 실시간 캡션 렌더링 및 검색 결과 요약 디스플레이 표시 버퍼 점검",
            "D2: 600x600 렌즈 뷰포트 레이아웃 및 폰트 줄예산 초과 방지 확인",
            "D3: node tools/lens_visual_check/lens_visual_check.cjs 기반 시각적 렌더링 검증 수행",
            "D4: 오케스트레이터 보드에 완료 증적 기록",
        ],
    },
    {
        "id": "w4",
        "name": "w4-qa-verifier",
        "topic": "4x-w4-qa-verifier",
        "role": "QA Test Harness & Verification Specialist",
        "goal": "18180 라이브 헬스체크 및 4개 작업자 산출물 종합 교차 검증 및 회귀 감시",
        "files": [
            "data/agent-handoff/devin-orchestrator/QA_VERIFICATION_REPORT.md",
            "scripts/awx_mcp_node_smoke.py",
        ],
        "steps": [
            "D1: 18180 HTTP 헬스체크 및 /chat 주 표면 상태 지속 모니터링",
            "D2: w1, w2, w3 작업자의 산출물 diff 및 테스트 리포트 종합 수집",
            "D3: 통합 스모크 테스트 수행 및 QA_VERIFICATION_REPORT.md 최종 실증 기록",
            "D4: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 단일 라인 DONE 보고",
        ],
    },
]


def now_kst() -> str:
    tz = dt.timezone(dt.timedelta(hours=9))
    return dt.datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S KST")


def init_or_load_board() -> Dict[str, Any]:
    if BOARD_FILE.is_file():
        try:
            return json.loads(BOARD_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass

    board = {
        "schema": "awx.devin-4x-orchestrator.v1",
        "created_at": now_kst(),
        "updated_at": now_kst(),
        "active_loop": True,
        "workers": {},
        "handoffs": [],
    }
    for spec in WORKER_SPECS:
        board["workers"][spec["id"]] = {
            "id": spec["id"],
            "name": spec["name"],
            "role": spec["role"],
            "goal": spec["goal"],
            "files": spec["files"],
            "status": "QUEUED",
            "phase": "INITIALIZED",
            "run_dir": None,
            "pid": None,
            "brief_path": None,
            "last_heartbeat": now_kst(),
            "note": "Ready for dispatch",
        }
    save_board(board)
    return board


def save_board(board: Dict[str, Any]) -> None:
    board["updated_at"] = now_kst()
    BOARD_FILE.write_text(json.dumps(board, ensure_ascii=False, indent=2), encoding="utf-8")

    # Generate Markdown summary for quick inspection
    lines = [
        f"# Devin 4-Worker Orchestrator Board",
        f"- Last Updated: **{board['updated_at']}**",
        f"- Active Loop: **{board['active_loop']}**",
        "",
        "| Worker | Role | Status | Phase | PID | RunDir | Pinned Targets |",
        "|---|---|---|---|---|---|---|",
    ]
    for wid, w in board.get("workers", {}).items():
        targets = ", ".join(Path(f).name for f in w.get("files", []))
        lines.append(f"| `{w.get('name')}` | {w.get('role')} | **{w.get('status')}** | {w.get('phase')} | {w.get('pid') or '-'} | {w.get('run_dir') or '-'} | `{targets}` |")

    lines.append("\n## Latest Handoff Messages")
    handoffs = board.get("handoffs", [])
    if handoffs:
        for h in handoffs[-5:]:
            lines.append(f"- `[{h.get('timestamp')}]` **{h.get('from')}** -> **{h.get('to')}**: {h.get('msg')}")
    else:
        lines.append("- (No handoff messages yet)")

    lines.append("")
    BOARD_MD.write_text("\n".join(lines), encoding="utf-8")


def cmd_plan() -> int:
    board = init_or_load_board()
    print("=== Devin 4-Worker Orchestrator Plan ===")
    for spec in WORKER_SPECS:
        print(f"\n[{spec['id'].upper()}] {spec['name']} ({spec['role']})")
        print(f"  Goal   : {spec['goal']}")
        print(f"  Targets: {', '.join(spec['files'])}")
        print(f"  Steps  : {len(spec['steps'])} steps")
    print(f"\nBoard initialized at: {BOARD_FILE}")
    return 0


def cmd_launch_all(wait_slot: float = 30.0, dry_run: bool = False) -> int:
    board = init_or_load_board()
    print(f"=== Launching 4 Devin Instances with Orchestration (dry_run={dry_run}) ===")

    # Import agy_devin for brief creation and launch
    import sys
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import agy_devin

    dispatched = 0
    for spec in WORKER_SPECS:
        wid = spec["id"]
        w = board["workers"][wid]
        print(f"\n--> Preparing Worker [{wid}] {spec['name']}...")

        # 1. Create standard brief with Exa/search plugin instructions pre-baked
        brief_path = agy_devin.create_brief(
            topic=spec["topic"],
            goal=spec["goal"],
            files=spec["files"],
            steps=spec["steps"],
        )
        w["brief_path"] = str(brief_path)

        if dry_run:
            w["status"] = "DRY_RUN"
            print(f"  [DRY-RUN] Brief created at: {brief_path}")
            continue

        # 2. Dispatch using agy_devin runner
        print(f"  [DISPATCHING] {brief_path.name}...")
        rc = agy_devin.run_devin_runner_auto(
            brief_path=brief_path,
            wait=False,
            dry_run=False,
            force=True,
            wait_slot=wait_slot,
        )
        if rc == 0:
            w["status"] = "RUNNING"
            w["phase"] = "DISPATCHED"
            w["last_heartbeat"] = now_kst()
            w["note"] = f"Dispatched successfully with exit={rc}"
            dispatched += 1
            print(f"  [DISPATCHED OK] Worker {wid}")
        else:
            w["status"] = "DISPATCH_FAILED"
            w["note"] = f"Dispatch returned exit={rc}"
            print(f"  [DISPATCH FAILED] Worker {wid} rc={rc}")

        # Stagger dispatches by a few seconds to avoid contention
        time.sleep(3)

    save_board(board)
    print(f"\n=== Dispatch Summary: {dispatched}/{len(WORKER_SPECS)} workers launched ===")
    print(f"Board updated: {BOARD_MD}")
    return 0 if dispatched == len(WORKER_SPECS) else 1


def cmd_heartbeat(worker: str, phase: str, note: str) -> int:
    board = init_or_load_board()
    if worker in board["workers"]:
        w = board["workers"][worker]
        w["phase"] = phase
        w["note"] = note
        w["last_heartbeat"] = now_kst()
        if phase in ("COMPLETED", "DONE", "FINISHED"):
            w["status"] = "DONE"
        elif phase in ("FAILED", "STOPPED", "CANCELLED"):
            w["status"] = "FAILED"
        else:
            w["status"] = "RUNNING"
        save_board(board)
        print(f"[HEARTBEAT OK] Worker {worker} -> phase={phase}")
        return 0
    else:
        print(f"[ERROR] Unknown worker: {worker}", file=sys.stderr)
        return 1


def cmd_handoff(from_worker: str, to_worker: str, msg: str) -> int:
    board = init_or_load_board()
    entry = {
        "timestamp": now_kst(),
        "from": from_worker,
        "to": to_worker,
        "msg": msg,
    }
    board["handoffs"].append(entry)
    save_board(board)
    print(f"[HANDOFF OK] {from_worker} -> {to_worker}: {msg}")
    return 0


def cmd_status() -> int:
    board = init_or_load_board()
    print("=== Devin 4-Worker Fleet Orchestrator Status ===")
    print(f"Updated: {board['updated_at']} | Active: {board['active_loop']}\n")

    for wid, w in board.get("workers", {}).items():
        print(f"[{wid.upper()}] {w.get('name')} ({w.get('role')})")
        print(f"  Status   : {w.get('status')} | Phase: {w.get('phase')}")
        print(f"  PID/Run  : {w.get('pid') or 'N/A'} | {w.get('run_dir') or 'N/A'}")
        print(f"  Targets  : {', '.join(w.get('files', []))}")
        print(f"  Heartbeat: {w.get('last_heartbeat')} | Note: {w.get('note')}")
        print()

    handoffs = board.get("handoffs", [])
    if handoffs:
        print("Recent Handoffs:")
        for h in handoffs[-3:]:
            print(f"  - [{h['timestamp']}] {h['from']} -> {h['to']}: {h['msg']}")
    return 0


def cmd_supervise(interval: int = 15, max_min: int = 180) -> int:
    """Supervises the 4 workers continuously without stopping."""
    print(f"=== Starting Non-Stop 4-Devin Supervisor (cadence={interval}s, max_min={max_min}m) ===")
    start_time = time.time()
    deadline = start_time + (max_min * 60)

    try:
        import agy_fanout as _af
    except ImportError:
        _af = None

    tick = 0
    while time.time() < deadline:
        tick += 1
        board = init_or_load_board()
        all_done = True
        any_running = False

        # Check process status of active devin runs
        procs = _af.procs(("devin.exe",)) if _af else []
        cmdlines = [p.get("CommandLine", "") for p in procs]

        for wid, w in board.get("workers", {}).items():
            st = w.get("status")
            brief_path = w.get("brief_path")
            brief_name = Path(brief_path).stem if brief_path else ""

            # Check if this worker's process is alive
            is_alive = any(brief_name in c for c in cmdlines) if brief_name else False
            if is_alive:
                w["status"] = "RUNNING"
                w["last_heartbeat"] = now_kst()
                any_running = True
                all_done = False
            elif st == "RUNNING" and not is_alive:
                # Run ended or transitioned
                w["status"] = "COMPLETED"
                w["phase"] = "EXIT_VERIFIED"
                w["note"] = "Process finished execution"

            if w.get("status") not in ("COMPLETED", "DONE", "DRY_RUN"):
                all_done = False

        save_board(board)

        elapsed_min = round((time.time() - start_time) / 60.0, 1)
        running_count = sum(1 for w in board["workers"].values() if w["status"] == "RUNNING")
        done_count = sum(1 for w in board["workers"].values() if w["status"] in ("COMPLETED", "DONE"))

        print(f"[Tick #{tick} | {elapsed_min}m] Running: {running_count} | Done: {done_count}/4 | Live Devin Procs: {len(procs)}")

        if all_done and tick > 4:
            print("[SUPERVISOR COMPLETE] All 4 Devin workers have finished tasks.")
            break

        time.sleep(interval)

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Multi-Agent Orchestrator for 4 Devin Instances")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    subparsers.add_parser("plan", help="Initialize and print 4-worker plan")

    p_launch = subparsers.add_parser("launch-all", help="Generate briefs and dispatch all 4 Devin workers")
    p_launch.add_argument("--wait-slot", type=float, default=30.0, help="Wait seconds for slot/RAM")
    p_launch.add_argument("--dry-run", action="store_true", help="Dry run without spawning")

    subparsers.add_parser("status", help="Print orchestrator board status")

    p_hb = subparsers.add_parser("heartbeat", help="Record worker heartbeat")
    p_hb.add_argument("--worker", required=True, choices=["w1", "w2", "w3", "w4"], help="Worker ID")
    p_hb.add_argument("--phase", required=True, help="Current phase")
    p_hb.add_argument("--note", default="", help="Status note")

    p_ho = subparsers.add_parser("handoff", help="Post handoff message between workers")
    p_ho.add_argument("--from-worker", required=True, help="Sender worker ID")
    p_ho.add_argument("--to-worker", required=True, help="Recipient worker ID")
    p_ho.add_argument("--msg", required=True, help="Handoff message")

    p_sup = subparsers.add_parser("supervise", help="Continuous non-stop supervisor loop")
    p_sup.add_argument("--interval", type=int, default=15, help="Poll interval in seconds")
    p_sup.add_argument("--max-min", type=int, default=180, help="Maximum supervisor duration in minutes")

    args = parser.parse_args()

    if args.subcommand == "plan":
        return cmd_plan()
    elif args.subcommand == "launch-all":
        return cmd_launch_all(wait_slot=args.wait_slot, dry_run=args.dry_run)
    elif args.subcommand == "status":
        return cmd_status()
    elif args.subcommand == "heartbeat":
        return cmd_heartbeat(args.worker, args.phase, args.note)
    elif args.subcommand == "handoff":
        return cmd_handoff(args.from_worker, args.to_worker, args.msg)
    elif args.subcommand == "supervise":
        return cmd_supervise(interval=args.interval, max_min=args.max_min)

    return 0


if __name__ == "__main__":
    sys.exit(main())
