#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""devin_7x_orchestrator.py — Devin 7-Worker Unlimited Concurrency Swarm Orchestrator.

Deploys 7 specialized Devin SWE-2 workers in parallel with 100% file-disjoint target sets
to completely prevent common script collisions (lease conflicts), leveraging Devin's
unlimited concurrency and deep context capabilities:

  - Worker 1 (d1-g2-answer-pipeline)        : G2 Answer Pipeline Latency & Async Stream Tracer (P0)
  - Worker 2 (d2-meta-display-receiver)     : Meta Smart Glasses HUD & Web Receiver Sync (P1)
  - Worker 3 (d3-fast-cache-vector-routing) : Fast Cache & Vector Store Embedding Priority Router (P1)
  - Worker 4 (d4-common-script-concurrency) : Common Script Zero-Collision & Concurrency Hygiene Guard (P0)
  - Worker 5 (d5-search-budget-hybrid)      : Search API Budget & Hybrid Provider Zero-Result Recovery (P1)
  - Worker 6 (d6-primary-surface-telemetry) : Primary Surface (18180 /chat) Telemetry & RAM Sentinel (P1)
  - Worker 7 (d7-fleet-synthesis-lead)      : 7-Worker Concurrency Synthesis & 40-Min Fleet Commander (P0)

Guarantees:
  - 100% File-disjoint pinned target sets (zero lease collision).
  - Explicit prohibition against touching common scripts (__patch_drop__, wiki_refresh, agent_scope_lease).
  - Launch staggering (4s interval) to prevent singleton lock contention.
  - Multi-agent signal routing via scripts/orchestra_signal.py.
  - 40-Minute continuous supervision loop.

Usage:
  python -B scripts/devin_7x_orchestrator.py plan
  python -B scripts/devin_7x_orchestrator.py launch-all [--wait-slot 30] [--dry-run]
  python -B scripts/devin_7x_orchestrator.py status
  python -B scripts/devin_7x_orchestrator.py supervise [--duration-min 40] [--interval 15]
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
BOARD_FILE = ORCH_DIR / "ORCHESTRATOR_BOARD_7X.json"
BOARD_MD = ORCH_DIR / "ORCHESTRATOR_BOARD_7X.md"
DOWNLOADS_DIR = Path(r"C:\Users\nninn\Downloads")
SIGNAL_PY = REPO_ROOT / "scripts" / "orchestra_signal.py"

WORKER_SPECS = [
    {
        "id": "d1",
        "name": "d1-g2-answer-pipeline",
        "topic": "7x-d1-g2-answer-pipeline",
        "priority": "P0",
        "role": "G2 Answer Pipeline Latency & Async Stream Tracer",
        "goal": "G2AgentAnswerPipeline.java 및 비동기 스트리밍 지연 요인 심층 추적, Grounding과 타임아웃 간 트레이드오프 분석 및 직렬 지연 완화 사양 수립",
        "recipient": "codex",
        "files": [
            "docs/kb/2026-11-18-g2-answer-pipeline-optimization.md",
            "data/agent-handoff/g2-pipeline-perf.json",
        ],
        "steps": [
            "D1: main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java 읽기 전용 분석 및 비동기 지연 병목 지점 특정",
            "D2: data/agent-handoff/g2-pipeline-perf.json 에 스트리밍 단계별 지연 실측치, 버퍼 크기, 예산 초과 원인 기록",
            "D3: docs/kb/2026-11-18-g2-answer-pipeline-optimization.md 에 Grounding 정확도 유지 기반 직렬 지연 제거 및 최적화 사양 작성",
            "D4: scripts/orchestra_signal.py new 로 codex 대상 P0 신호 발행 및 오케스트레이터 보드 갱신",
        ],
    },
    {
        "id": "d2",
        "name": "d2-meta-display-receiver",
        "topic": "7x-d2-meta-display-receiver",
        "priority": "P1",
        "role": "Meta Smart Glasses HUD & Web Receiver Sync",
        "goal": "static/meta/receiver.js 및 스마트 안경 600x600 단안 뷰포트 계약 검증, URL 0개 원칙 및 버퍼링 지연 제로화 규격 수립",
        "recipient": "codex",
        "files": [
            "docs/kb/2026-11-18-meta-display-receiver-sync.md",
            "data/agent-handoff/meta-receiver-spec.json",
        ],
        "steps": [
            "D1: static/meta/receiver.js 및 메타 디스플레이 단안 레이아웃(600x600) 렌더링 규격 점검",
            "D2: data/agent-handoff/meta-receiver-spec.json 에 텍스트 버퍼링 지연, 줄예산, TTS fail-soft 계약 명시",
            "D3: docs/kb/2026-11-18-meta-display-receiver-sync.md 에 스마트 안경 실시간 텍스트 전달 및 URL 0개 원칙 보증 가이드 작성",
            "D4: scripts/orchestra_signal.py new 로 codex 대상 P1 신호 발행 및 오케스트레이터 보드 갱신",
        ],
    },
    {
        "id": "d3",
        "name": "d3-fast-cache-vector-routing",
        "topic": "7x-d3-fast-cache-vector-routing",
        "priority": "P1",
        "role": "Fast Cache & Vector Store Embedding Priority Router",
        "goal": "임베딩 제공자 우선순위(API-first -> Ollama fallback) 및 RAG 캐시 만료/축출 정책 수립, 제로 리절트 복구 라우팅 매트릭스 작성",
        "recipient": "grokbot",
        "files": [
            "docs/kb/2026-11-18-fast-cache-vector-routing.md",
            "data/agent-handoff/cache-routing-matrix.json",
        ],
        "steps": [
            "D1: docs/agents-rules/DEMO1-EMBEDDING-API-FIRST.md 및 캐시 구조(Fast Cache) 읽기 분석",
            "D2: data/agent-handoff/cache-routing-matrix.json 에 제공자 우선순위, dimension_lock(1536) 규격, TTL 정책 정의",
            "D3: docs/kb/2026-11-18-fast-cache-vector-routing.md 에 벡터 스토어 검색 속도 극대화 및 폴백 라우팅 가이드 작성",
            "D4: scripts/orchestra_signal.py new 로 grokbot 대상 P1 신호 발행 및 오케스트레이터 보드 갱신",
        ],
    },
    {
        "id": "d4",
        "name": "d4-common-script-concurrency",
        "topic": "7x-d4-common-script-concurrency",
        "priority": "P0",
        "role": "Common Script Zero-Collision & Concurrency Hygiene Guard",
        "goal": "멀티 데빈 동시 가동 시 __patch_drop__/source_edit_session.ps1 및 공통 스크립트 lease 충돌 원천 차단, 비겹침 파일 파티셔닝 자동화 및 싱글톤 락 지연 해소 가이드 수립",
        "recipient": "agy",
        "files": [
            "docs/kb/2026-11-18-common-script-concurrency-hygiene.md",
            "data/agent-handoff/lease-conflict-guard.json",
        ],
        "steps": [
            "D1: scripts/codex_session_friction.py 실패 사례(lease-conflict 3건) 및 source_edit_session.ps1 충돌 패턴 정밀 분석",
            "D2: data/agent-handoff/lease-conflict-guard.json 에 공통 스크립트 접근 격리 규칙, 파티셔닝 스키마, 락 타임아웃 방어 메트릭 정의",
            "D3: docs/kb/2026-11-18-common-script-concurrency-hygiene.md 에 다중 데빈 무충돌 동시성 보장 가이드 작성",
            "D4: scripts/orchestra_signal.py new 로 agy 대상 P0 신호 발행 및 오케스트레이터 보드 갱신",
        ],
    },
    {
        "id": "d5",
        "name": "d5-search-budget-hybrid",
        "topic": "7x-d5-search-budget-hybrid",
        "priority": "P1",
        "role": "Search API Budget & Hybrid Provider Zero-Result Recovery",
        "goal": "외부 검색 4대 폴백 계층(Brave Search API -> Exa MCP -> Gemini Grounding -> Ollama)의 타임아웃/할당량 고갈 시 fail-soft 및 제로 결과 자가 복구 규격 수립",
        "recipient": "grokbot",
        "files": [
            "docs/kb/2026-11-18-search-budget-hybrid-recovery.md",
            "data/agent-handoff/search-recovery-rules.json",
        ],
        "steps": [
            "D1: scripts/devin_search_plugin.py 및 UAW 검색 플레이트(W1~W4) 구현 분석",
            "D2: data/agent-handoff/search-recovery-rules.json 에 429 쿨다운, 401 fail-soft, 제로 결과 쿼리 확장 규칙 정의",
            "D3: docs/kb/2026-11-18-search-budget-hybrid-recovery.md 에 검색 예산 방어 및 복구 자동화 지침서 작성",
            "D4: scripts/orchestra_signal.py new 로 grokbot 대상 P1 신호 발행 및 오케스트레이터 보드 갱신",
        ],
    },
    {
        "id": "d6",
        "name": "d6-primary-surface-telemetry",
        "topic": "7x-d6-primary-surface-telemetry",
        "priority": "P1",
        "role": "Primary Surface (18180 /chat) Telemetry & RAM Sentinel",
        "goal": "데빈 7개 이상 대량 동시 가동 시 18180 포트 무중단 유지, 가용 RAM 4GB 상시 방어, 백그라운드 좀비 프로세스 자동 리핑 규격 수립",
        "recipient": "codex",
        "files": [
            "docs/kb/2026-11-18-primary-surface-telemetry-sentinel.md",
            "data/agent-handoff/surface-telemetry-card.json",
        ],
        "steps": [
            "D1: 18180 /chat HTTP 200 상태 및 Win32 프로세스별 메모리 점유 현황 점검",
            "D2: data/agent-handoff/surface-telemetry-card.json 에 표면 가용성 SLA, RAM 임계치(최소 4GB), 프로세스 수명 관리 규칙 명시",
            "D3: docs/kb/2026-11-18-primary-surface-telemetry-sentinel.md 에 고동시성 실행 중 주 표면 무중단 운영 체계 문서화",
            "D4: scripts/orchestra_signal.py new 로 codex 대상 P1 신호 발행 및 오케스트레이터 보드 갱신",
        ],
    },
    {
        "id": "d7",
        "name": "d7-fleet-synthesis-lead",
        "topic": "7x-d7-fleet-synthesis-lead",
        "priority": "P0",
        "role": "7-Worker Concurrency Synthesis & 40-Min Fleet Commander",
        "goal": "d1~d6의 산출물을 종합하여 파일 충돌 없는 데빈 무제한 동시성 종합 원장(DEVIN_7X_EXECUTION_LEDGER.json) 구축 및 40분 오케스트레이션 사이클 최종 검증 영수증 발행",
        "recipient": "agy",
        "files": [
            "docs/kb/2026-11-18-devin-7x-fleet-synthesis-report.md",
            "data/agent-handoff/orchestra/DEVIN_7X_EXECUTION_LEDGER.json",
        ],
        "steps": [
            "D1: d1~d6 워커의 산출물 파일 생성 여부, 스키마 일치성 및 무결성 지속 모니터링",
            "D2: data/agent-handoff/orchestra/DEVIN_7X_EXECUTION_LEDGER.json 에 7개 워커의 최종 완결 상태 및 검증 영수증 집계",
            "D3: docs/kb/2026-11-18-devin-7x-fleet-synthesis-report.md 에 공통 스크립트 충돌 제로화 평가 및 40분 오케스트레이션 종합 보고서 작성",
            "D4: scripts/orchestra_signal.py new 로 agy 대상 P0 패치 리포트 발행 및 오케스트레이터 보드 최종 PASS 기록",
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
        "schema": "awx.devin-7x-orchestrator.v1",
        "created_at": now_kst(),
        "updated_at": now_kst(),
        "active_loop": True,
        "duration_target_min": 40,
        "workers": {},
        "signals": [],
    }
    for spec in WORKER_SPECS:
        board["workers"][spec["id"]] = {
            "id": spec["id"],
            "name": spec["name"],
            "priority": spec["priority"],
            "role": spec["role"],
            "goal": spec["goal"],
            "recipient": spec["recipient"],
            "files": spec["files"],
            "status": "QUEUED",
            "phase": "INITIALIZED",
            "run_dir": None,
            "pid": None,
            "brief_path": None,
            "signal_id": None,
            "last_heartbeat": now_kst(),
            "note": "Ready for dispatch",
        }
    save_board(board)
    return board


def save_board(board: Dict[str, Any]) -> None:
    board["updated_at"] = now_kst()
    BOARD_FILE.write_text(json.dumps(board, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# Devin 7-Worker Unlimited Concurrency Swarm Board",
        f"- Last Updated: **{board['updated_at']}**",
        f"- Active Loop: **{board['active_loop']}** (Target: {board.get('duration_target_min', 40)} min)",
        "",
        "| Worker | Priority | Role | Status | Phase | Target Pinned Files | Recipient | Signal |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for wid, w in board.get("workers", {}).items():
        targets = "<br>".join(Path(f).name for f in w.get("files", []))
        lines.append(
            f"| `{w.get('name')}` | **{w.get('priority')}** | {w.get('role')} | "
            f"**{w.get('status')}** | {w.get('phase')} | `{targets}` | `{w.get('recipient')}` | `{w.get('signal_id') or '-'}` |"
        )

    lines.append("\n## Latest Swarm Signals")
    signals = board.get("signals", [])
    if signals:
        for s in signals[-7:]:
            lines.append(f"- `[{s.get('timestamp')}]` **{s.get('from')}** -> **{s.get('to')}** ({s.get('priority')}): {s.get('summary')} (ID: `{s.get('id')}`)")
    else:
        lines.append("- (No signals emitted yet)")

    lines.append("")
    BOARD_MD.write_text("\n".join(lines), encoding="utf-8")


def emit_orchestra_signal(from_agent: str, to_agent: str, priority: str, kind: str, summary: str, notes: str, files: List[str]) -> Optional[str]:
    """Emits an awx.orchestra-signal.v1 signal via scripts/orchestra_signal.py."""
    cmd = [
        sys.executable, "-B", str(SIGNAL_PY), "new",
        "--from", from_agent,
        "--to", to_agent,
        "--priority", priority,
        "--kind", kind,
        "--lane", "DEVIN",
        "--evidence-tier", "확인됨",
        "--summary", summary,
        "--notes", notes,
    ]
    if files:
        cmd.extend(["--files"] + files)
    try:
        proc = subprocess.run(cmd, cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15)
        if proc.returncode == 0:
            res = json.loads(proc.stdout)
            return res.get("id")
    except Exception as e:
        print(f"[WARN] Failed to emit orchestra signal: {e}", file=sys.stderr)
    return None


def cmd_plan() -> int:
    board = init_or_load_board()
    print("=== Devin 7-Worker Unlimited Concurrency Swarm Plan ===")
    for spec in WORKER_SPECS:
        print(f"\n[{spec['id'].upper()}] {spec['name']} ({spec['role']}) — Priority: {spec['priority']}")
        print(f"  Goal     : {spec['goal']}")
        print(f"  Recipient: {spec['recipient']}")
        print(f"  Targets  : {', '.join(spec['files'])}")
        print(f"  Steps    : {len(spec['steps'])} steps")
    print(f"\nBoard initialized at: {BOARD_FILE}")
    print(f"Markdown board at   : {BOARD_MD}")
    return 0


def cmd_launch_all(wait_slot: float = 30.0, dry_run: bool = False) -> int:
    board = init_or_load_board()
    print(f"=== Launching 7 Devin Instances with Unlimited Concurrency (dry_run={dry_run}) ===")

    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import agy_devin

    dispatched = 0
    for spec in WORKER_SPECS:
        wid = spec["id"]
        w = board["workers"][wid]
        print(f"\n--> Preparing Worker [{wid}] {spec['name']} ({spec['priority']})...")

        # Create standard SWE-2 compliant brief with collision-prevention header
        collision_prevention_note = (
            "규약: 절대 __patch_drop__/source_edit_session.ps1, scripts/wiki_refresh.py, "
            "scripts/agent_scope_lease.py 등 공통 스크립트를 직접 수정하거나 실행하여 전역 lease를 잠그지 마십시오. "
            "할당된 단독 산출물 파일에만 연구 및 분석 결과를 기록하십시오."
        )
        steps_with_prevention = [collision_prevention_note] + spec["steps"]

        brief_path = agy_devin.create_brief(
            topic=spec["topic"],
            goal=spec["goal"],
            files=spec["files"],
            steps=steps_with_prevention,
        )
        w["brief_path"] = str(brief_path)

        # Emit initial signal
        sig_id = emit_orchestra_signal(
            from_agent="agy",
            to_agent=spec["recipient"],
            priority=spec["priority"],
            kind="devin-signal",
            summary=f"[{spec['id']}] {spec['role']} 작업 발주 및 무제한 동시성 가동",
            notes=spec["goal"],
            files=spec["files"],
        )
        w["signal_id"] = sig_id
        if sig_id:
            board["signals"].append({
                "timestamp": now_kst(),
                "from": "agy",
                "to": spec["recipient"],
                "priority": spec["priority"],
                "summary": f"[{spec['id']}] {spec['role']} 작업 발주",
                "id": sig_id,
            })
            print(f"  [SIGNAL EMITTED] ID={sig_id} -> to={spec['recipient']}")

        if dry_run:
            w["status"] = "DRY_RUN"
            print(f"  [DRY-RUN] Brief created at: {brief_path}")
            continue

        # Dispatch using agy_devin runner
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

        # Stagger launches by 4 seconds to eliminate singleton lock race conditions
        time.sleep(4)

    save_board(board)
    print(f"\n=== Dispatch Summary: {dispatched}/{len(WORKER_SPECS)} workers launched ===")
    print(f"Board updated: {BOARD_MD}")
    return 0 if (dry_run or dispatched == len(WORKER_SPECS)) else 1


def cmd_status() -> int:
    board = init_or_load_board()
    print("=== Devin 7-Worker Unlimited Concurrency Swarm Status ===")
    print(f"Updated: {board['updated_at']} | Active: {board['active_loop']}\n")

    for wid, w in board.get("workers", {}).items():
        files_exist = all((REPO_ROOT / f).exists() for f in w.get("files", []))
        exist_str = "ALL_FILES_EXIST" if files_exist else "PENDING_CREATION"
        print(f"[{wid.upper()}] {w.get('name')} ({w.get('role')}) — {w.get('priority')}")
        print(f"  Status   : {w.get('status')} | Phase: {w.get('phase')} | Artifacts: {exist_str}")
        print(f"  Signal   : {w.get('signal_id') or 'N/A'} -> {w.get('recipient')}")
        print(f"  Targets  : {', '.join(w.get('files', []))}")
        print(f"  Heartbeat: {w.get('last_heartbeat')} | Note: {w.get('note')}")
    return 0


def cmd_supervise(duration_min: int = 40, interval: int = 15) -> int:
    """Supervises the 7 workers continuously for duration_min minutes."""
    print(f"=== Starting Non-Stop 7-Devin Supervisor (target={duration_min}m, interval={interval}s) ===")
    start_time = time.time()
    deadline = start_time + (duration_min * 60)

    try:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import agy_fanout as _af
    except ImportError:
        _af = None

    tick = 0
    while time.time() < deadline:
        tick += 1
        board = init_or_load_board()
        all_done = True

        procs = _af.procs(("devin.exe",)) if _af else []
        cmdlines = [p.get("CommandLine", "") for p in procs]

        for wid, w in board.get("workers", {}).items():
            st = w.get("status")
            files_exist = all((REPO_ROOT / f).exists() for f in w.get("files", []))

            if files_exist:
                if st != "DONE":
                    w["status"] = "DONE"
                    w["phase"] = "COMPLETED"
                    w["note"] = "All target files successfully created."
                    w["last_heartbeat"] = now_kst()
                    print(f"[{now_kst()}] [WORKER DONE] {wid} -> All targets confirmed")
            else:
                all_done = False
                # Check if still running
                topic_match = any(w.get("name", "") in cl or wid in cl for cl in cmdlines)
                if topic_match:
                    w["status"] = "RUNNING"
                    w["phase"] = "EXECUTING"
                    w["last_heartbeat"] = now_kst()
                elif st == "RUNNING" and not topic_match:
                    w["status"] = "IN_PROGRESS"
                    w["phase"] = "AWAITING_VERDICT"
                    w["last_heartbeat"] = now_kst()

        board["active_loop"] = not all_done
        save_board(board)

        elapsed_sec = int(time.time() - start_time)
        rem_sec = max(0, int(deadline - time.time()))
        print(f"[{now_kst()}] Tick {tick} | Elapsed: {elapsed_sec//60}m {elapsed_sec%60}s | Remaining: {rem_sec//60}m | All Done: {all_done}")

        if all_done:
            print("\n[SUCCESS] All 7 Devin Workers completed their targets successfully!")
            break

        time.sleep(interval)

    board = init_or_load_board()
    board["active_loop"] = False
    save_board(board)
    print(f"\n=== Supervision Finished. Final Board: {BOARD_MD} ===")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Devin 7-Worker Unlimited Concurrency Swarm Orchestrator")
    subparsers = parser.add_subparsers(dest="cmd")

    subparsers.add_parser("plan", help="Display orchestration plan")

    launch_p = subparsers.add_parser("launch-all", help="Launch all 7 Devin workers in parallel")
    launch_p.add_argument("--wait-slot", type=float, default=30.0, help="Wait slot for singleton lock in seconds")
    launch_p.add_argument("--dry-run", action="store_true", help="Generate briefs and signals without dispatching")

    subparsers.add_parser("status", help="Check status of all workers and artifacts")

    sup_p = subparsers.add_parser("supervise", help="Continuous non-stop supervisor loop")
    sup_p.add_argument("--duration-min", type=int, default=40, help="Duration in minutes (default 40)")
    sup_p.add_argument("--interval", type=int, default=15, help="Poll interval in seconds")

    args = parser.parse_args()
    if args.cmd == "plan":
        return cmd_plan()
    elif args.cmd == "launch-all":
        return cmd_launch_all(wait_slot=args.wait_slot, dry_run=args.dry_run)
    elif args.cmd == "status":
        return cmd_status()
    elif args.cmd == "supervise":
        return cmd_supervise(duration_min=args.duration_min, interval=args.interval)
    else:
        parser.print_help()
        return 1


if __name__ == "__main__":
    sys.exit(main())
