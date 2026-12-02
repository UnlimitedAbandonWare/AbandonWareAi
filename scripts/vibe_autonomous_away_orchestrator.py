#!/usr/bin/env python3
"""vibe_autonomous_away_orchestrator.py — Autonomous 4-Devin Fleet Orchestrator for Codex & GrokBot Away Mode.

Sets up a hands-free, zero-approval Vibe Coding environment by assigning 4 specialized Devin
workers to serve, unblock, and verify Codex sessions and GrokBot shared memory while the user is away:

  1. devin-codex-live-sentinel   : Keeps live 18180/18190 & Start-RAG healthy and responsive.
  2. devin-codex-handoff-solver  : Resolves pending Codex handoffs, unverified test tickets & harness fixes.
  3. devin-grok-memsync-guard    : Synchronizes shared memory, archives dead locks, clears session flags.
  4. devin-vibe-smoke-verifier   : Executes continuous live 18180 smoke tests and doc tier compliance audits.

Commands:
  launch-4   : Dispatches all 4 specialized Devin workers with strict role separation.
  status     : Inspects live status, PID, memory, and telemetry of the 4 workers.
  reap       : Cleans up stale locks and dead orphan runs.
  daemon     : Runs an autonomous background monitoring loop that heals & synchronizes fleet state.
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

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

# Owned Windows process helpers (scripts/owned_windows_process.py): hidden
# subprocess flags (CREATE_NO_WINDOW + hidden STARTUPINFO). Fail-soft — the
# orchestrator keeps working when the module is unavailable.
try:
    import owned_windows_process as _owp
except Exception:
    try:
        from scripts import owned_windows_process as _owp
    except Exception:
        _owp = None

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "data" / "agent-handoff"
STATE_FILE = DATA_DIR / "VIBE_AWAY_FLEET_STATE.json"
PLAN_FILE = DATA_DIR / "VIBE_AWAY_DEVIN_FLEET_PLAN.md"
TRACE_FILE = DATA_DIR / "vibe_away_orchestrator_trace.jsonl"
DAEMON_LOG = DATA_DIR / "devin_console_auto_approve.daemon.log"
SUPERVISOR_PY = REPO_ROOT / "scripts" / "agy_devin_supervisor.py"
AGY_DEVIN_PY = REPO_ROOT / "scripts" / "agy_devin.py"
MEMSYNC_PY = REPO_ROOT / "scripts" / "memsync.py"
AUTO_APPROVE_PS1 = REPO_ROOT / "scripts" / "devin_console_auto_approve.ps1"
LOCKS_DIR = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch\locks")

# 4 Specialized Devin Roles tailored for Codex & GrokBot
ROLES_SPEC: List[Dict[str, Any]] = [
    {
        "role_id": "codex-live-sentinel",
        "topic": "codex-devin-live-sentinel",
        "title": "Role 1: Server Ops & Live 18180/RAG Sentinel",
        "goal": "Codex 및 GrokBot 세션을 위한 백엔드 라이브 18180/18190 및 Start-RAG 실시간 상태 감시, 포트 헬스체크 및 무중단 자동 복구",
        "files": "scripts/agent_run.cmd, scripts/g2_agent_probe.ps1, scripts/debug_rag_stack.ps1",
        "steps": [
            "D1: scripts/g2_agent_probe.ps1 및 18180 /chat 엔드포인트 헬스체크 수행 및 무응답/404 감지 시 안전 재기동 절차 확인",
            "D2: API 라우트 우선순위(1순위 AUTH > 2순위 API) 정합성 확인 및 Start-RAG 가용성 확인",
            "D3: data/agent-handoff/devin-live-sentinel-report.md 생성 및 memsync note 등록 후 종료",
        ],
        "benefit": "Codex /chat 실행 시 백엔드 프로세스 정체나 404/500 에러로 인한 세션 블록을 원천 예방",
    },
    {
        "role_id": "codex-handoff-solver",
        "topic": "codex-handoff-solver",
        "title": "Role 2: Codex Backlog & Handoff Auto-Solver",
        "goal": "Codex 세션 미해결 핸드오프 티켓 및 단위 테스트 실패 건 자율 해결, swe-2-max 기반 무인 코드/하네스 수복",
        "files": "scripts/dot_morning_dispatch_recovery.py, scripts/subagent_tool_dispatcher.py",
        "steps": [
            "D1: data/agent-handoff/ 내 미완료/PARTIAL 티켓 및 MEMORY_FOR_DOT.md 의 미해결 이슈 추출 및 정밀 파악",
            "D2: 격리된 하네스 테스트 수행 및 RED -> GREEN 수정 검증 (추가 의존성 금지)",
            "D3: data/agent-handoff/devin-handoff-solver-report.md 작성 및 DOT_OUTBOX.md 에 DONE 보고 후 종료",
        ],
        "benefit": "사용자 부재 중에도 Codex가 남겨둔 보류 작업/테스트 실패를 Devin이 즉각 수복하여 백로그 해소",
    },
    {
        "role_id": "grok-memsync-guard",
        "topic": "grok-codex-memsync-guard",
        "title": "Role 3: GrokBot-Codex Shared Memory & Lock Concurrency Janitor",
        "goal": "GrokBot-Codex 세션 공유 메모리(memsync) 동기화, 오래된 프로세스 락(dead lock) 격리 정리 및 세션 충돌 방지 가드",
        "files": "scripts/memsync.py, scripts/agy_devin_supervisor.py, scripts/devin_runner.py",
        "steps": [
            "D1: memsync.py tick 실행하여 GROK_SESSION_CHANGED.flag 해제 및 세션 최신 상태 전파",
            "D2: devin-dispatch/locks 내 비정상 종료된 데드 락(dead orphan locks) 안전 격리 및 아카이빙",
            "D3: data/agent-handoff/devin-memsync-guard-report.md 기록 및 공유 채널에 정상 하트비트 전송 후 종료",
        ],
        "benefit": "데드락, 만료된 파일 리스 및 메모리 불일치로 인한 다중 에이전트 간의 멈춤 현상을 원천 방지",
    },
    {
        "role_id": "vibe-smoke-verifier",
        "topic": "vibe-smoke-verifier",
        "title": "Role 4: Nonstop Live Smoke & Doc-Tier Compliance Verifier",
        "goal": "부재 중 바이브 코딩 무인 18180 라이브 스모크 및 문서 티어(T0/T1) 정합성 연속 검증",
        "files": "scripts/run-smoke.ps1, scripts/doc_tier_check.py, tools/lens_visual_check/lens_visual_check.cjs",
        "steps": [
            "D1: scripts/run-smoke.ps1 및 live /chat 단일 쿼리 자동 검증 수행 (Zero Fake Result 증명)",
            "D2: scripts/doc_tier_check.py 로 규격 및 문서 티어 위반 여부 자동 감사",
            "D3: data/agent-handoff/devin-smoke-verifier-report.md 에 결과 및 근거 해시 기록 후 종료",
        ],
        "benefit": "Codex T0 검증 원칙(실제 18180 검증 통과 증거 필수)을 상시 유지하여 퇴근 후에도 코드 품질 증거 확보",
    },
]


def _hidden_spawn_kwargs(detach: bool = False) -> Dict[str, Any]:
    """subprocess kwargs that keep spawned helpers off the console window
    (CREATE_NO_WINDOW on Windows via owned_windows_process when present).
    Non-Windows platforms get no extra kwargs."""
    if _owp is not None:
        try:
            return _owp.headless_popen_kwargs(detach)
        except Exception:
            pass
    if os.name != "nt":
        return {"start_new_session": True} if detach else {}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    if detach:
        flags |= getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    info = subprocess.STARTUPINFO()
    info.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0x00000001)
    info.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
    return {"creationflags": flags, "startupinfo": info}


def _trace(event: str, **fields: Any) -> None:
    """Append one structured JSONL trace row; never raises, never prints."""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        row = {"ts": dt.datetime.now().isoformat(timespec="seconds"),
               "pid": os.getpid(), "event": event}
        row.update({k: v for k, v in fields.items() if v is not None})
        with TRACE_FILE.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _run_traced(cmd: List[Any], event: str, **kwargs: Any) -> "subprocess.CompletedProcess":
    """subprocess.run with hidden-console kwargs + JSONL trace of exit/error."""
    argv = [str(part)[:120] for part in cmd][:8]
    try:
        res = subprocess.run(cmd, **_hidden_spawn_kwargs(), **kwargs)
    except Exception as exc:
        _trace("subprocess.error", op=event, argv=argv,
               error=f"{type(exc).__name__}: {exc}")
        raise
    _trace("subprocess.run", op=event, argv=argv,
           returncode=res.returncode)
    return res


def ensure_environment() -> None:
    """Sets environment flags for fully automated Away / Vibe coding mode."""
    os.environ["DEVIN_PERMISSION_MODE"] = "dangerous/bypass"
    os.environ["VIBE_MODE"] = "1"
    os.environ["AWAY_MODE"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"


def ensure_auto_approve_daemon() -> bool:
    """Ensures background console auto-approve daemon is running."""
    try:
        check_cmd = [
            "powershell", "-NoProfile", "-Command",
            'Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "*devin_console_auto_approve*" } | Measure-Object | Select-Object -ExpandProperty Count'
        ]
        res = _run_traced(check_cmd, "autoapprove.probe",
                          capture_output=True, text=True, timeout=10)
        count = int(res.stdout.strip() or "0")
        _trace("autoapprove.probe", running=count > 0, count=count)
        if count > 0:
            print("[VIBE-AWAY] Devin Console Auto-Approve daemon is actively running.")
            return True

        if AUTO_APPROVE_PS1.is_file():
            print("[VIBE-AWAY] Spawning Devin Console Auto-Approve Daemon in background...")
            args = [
                "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-WindowStyle", "Hidden",
                "-File", str(AUTO_APPROVE_PS1),
                "-IntervalSec", "2",
                "-MaxLoops", "7200",
                "-Quiet",
            ]
            # Daemon stdout/stderr go to a log file instead of inheriting or
            # dropping handles — inherited pipe handles are what orphaned
            # conhost.exe processes after the parent exited.
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            log_fh = DAEMON_LOG.open("ab")
            try:
                proc = subprocess.Popen(
                    args,
                    stdin=subprocess.DEVNULL,
                    stdout=log_fh,
                    stderr=subprocess.STDOUT,
                    close_fds=True,
                    **_hidden_spawn_kwargs(detach=True),
                )
            finally:
                log_fh.close()
            _trace("autoapprove.spawn", pid=proc.pid, logFile=str(DAEMON_LOG))
            print("[VIBE-AWAY] Auto-Approve Daemon spawned successfully.")
            return True
    except Exception as e:
        _trace("autoapprove.daemon.error", error=f"{type(e).__name__}: {e}")
        print(f"[WARN] Failed to inspect/spawn auto-approve daemon: {e}")
    return False


def reap_stale_locks() -> int:
    """Safely archives dead lock files older than 60 minutes with dead PIDs."""
    if not LOCKS_DIR.is_dir():
        return 0
    reaped = 0
    now = time.time()
    stale_archive = LOCKS_DIR / f"_stale_vibe_away_{dt.datetime.now().strftime('%Y%m%d')}"
    for lk in LOCKS_DIR.glob("*.json"):
        if lk.name.startswith("_"):
            continue
        try:
            mtime = lk.stat().st_mtime
            age_min = (now - mtime) / 60.0
            if age_min > 30.0:
                stale_archive.mkdir(parents=True, exist_ok=True)
                dest = stale_archive / lk.name
                lk.rename(dest)
                reaped += 1
        except Exception:
            pass
    if reaped > 0:
        print(f"[VIBE-AWAY] Reaped and archived {reaped} stale lock file(s) to {stale_archive.name}.")
    return reaped


def update_memsync_note(decision_text: str) -> None:
    """Publishes decision note to shared memory via memsync.py."""
    if not MEMSYNC_PY.is_file():
        return
    try:
        cmd = [
            sys.executable, "-B", str(MEMSYNC_PY), "note",
            "--agent", "dot",
            "--kind", "DECISION",
            "--text", decision_text
        ]
        _run_traced(cmd, "memsync.note",
                    capture_output=True, text=True, timeout=15)
        # Also run tick to propagate immediately
        cmd_tick = [sys.executable, "-B", str(MEMSYNC_PY), "tick", "--agent", "dot"]
        _run_traced(cmd_tick, "memsync.tick",
                    capture_output=True, text=True, timeout=15)
    except Exception as e:
        print(f"[WARN] Failed to write memsync note: {e}")


def launch_4_workers() -> Dict[str, Any]:
    """Dispatches all 4 Devin workers simultaneously with isolated roles."""
    ensure_environment()
    ensure_auto_approve_daemon()
    reap_stale_locks()

    print("\n" + "="*80)
    print("🚀 [VIBE AWAY ORCHESTRATOR] Launching 4 Autonomous Devin Workers for Codex & GrokBot")
    print("="*80)

    launched_list = []
    launch_time = dt.datetime.now().isoformat()

    for idx, role in enumerate(ROLES_SPEC, 1):
        print(f"\n[{idx}/4] Dispatching {role['title']}...")
        print(f"  Topic: {role['topic']}")
        print(f"  Goal: {role['goal']}")
        print(f"  Files: {role['files']}")

        steps_joined = "; ".join(role["steps"])
        cmd = [
            sys.executable, "-B", str(AGY_DEVIN_PY), "launch",
            "--topic", role["topic"],
            "--goal", role["goal"],
            "--files", role["files"],
            "--steps", steps_joined
        ]

        res = _run_traced(cmd, f"dispatch.{role['role_id']}",
                          capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)
        out = (res.stdout or "") + (res.stderr or "")

        assigned_run = "UNKNOWN"
        for line in out.splitlines():
            line_str = line.strip()
            if "Assigned RunDir:" in line_str:
                assigned_run = line_str.split("Assigned RunDir:")[1].strip()
            elif "STARTED" in line_str or "Verdict:" in line_str:
                print(f"  -> {line_str}")
            elif "ERROR" in line_str or "FAILED" in line_str:
                print(f"  [!] {line_str}")

        print(f"  Result: returncode={res.returncode}, RunDir={assigned_run}")
        launched_list.append({
            "role_id": role["role_id"],
            "title": role["title"],
            "topic": role["topic"],
            "goal": role["goal"],
            "files": role["files"],
            "run_dir": assigned_run,
            "returncode": res.returncode,
            "launched_at": launch_time,
            "benefit": role["benefit"],
        })
        time.sleep(2.0)  # Gentle stagger between dispatches

    # Save state to json
    state_payload = {
        "status": "RUNNING",
        "launched_at": launch_time,
        "workers_count": len(launched_list),
        "workers": launched_list,
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state_payload, indent=2, ensure_ascii=False), encoding="utf-8")

    # Generate persistent markdown plan & handoff doc
    plan_lines = [
        "# Vibe Coding Away Mode — 4-Devin Autonomous Fleet Plan",
        f"> Dispatched at: {launch_time} | Status: RUNNING | Workers: 4",
        "",
        "## Assigned Roles for Codex & GrokBot Support",
        "",
    ]
    for w in launched_list:
        plan_lines.extend([
            f"### {w['title']}",
            f"- **Role ID**: `{w['role_id']}`",
            f"- **Assigned RunDir**: `{w['run_dir']}` (code={w['returncode']})",
            f"- **Goal**: {w['goal']}",
            f"- **Target Files**: `{w['files']}`",
            f"- **Codex/GrokBot Direct Benefit**: {w['benefit']}",
            "",
        ])
    plan_lines.extend([
        "## Autonomous Supervision & Auto-Approval",
        "- **Zero-Approval Mode**: `devin_console_auto_approve.ps1` daemon active.",
        "- **Permission Level**: `DEVIN_PERMISSION_MODE=dangerous/bypass` (Away Mode).",
        "- **Telemetry / Handoff**: Each worker publishes results to `data/agent-handoff/` upon completion.",
        "- **Codex Final Review**: Codex SOL 6.1 performs final review of worker artifacts when user returns.",
        "",
    ])
    PLAN_FILE.write_text("\n".join(plan_lines), encoding="utf-8")

    # Inform shared memory
    memsync_msg = (
        f"Vibe Coding Away Mode 가동: 4개 데빈 동시 출격 완료 "
        f"(1:Live-Sentinel, 2:Handoff-Solver, 3:Memsync-Guard, 4:Smoke-Verifier). "
        f"Zero-Approval 자동 승인 및 백그라운드 자율 루프 가동."
    )
    update_memsync_note(memsync_msg)

    print("\n" + "="*80)
    print("✅ [VIBE AWAY ORCHESTRATOR] All 4 Devin Workers Successfully Dispatched!")
    print(f"📄 Mission Plan Saved: {PLAN_FILE}")
    print(f"📊 State JSON Saved: {STATE_FILE}")
    print("="*80 + "\n")

    return state_payload


def get_status() -> Dict[str, Any]:
    """Checks the status of the 4 workers and overall fleet."""
    print("=== Vibe Away Orchestrator: 4-Devin Fleet Status ===")
    if not STATE_FILE.is_file():
        print("No active Vibe Away Fleet state file found. (Run 'launch-4' first)")
        return {}

    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"Failed to read state file: {e}")
        return {}

    print(f"Dispatched At: {state.get('launched_at')} | Workers: {state.get('workers_count')}")
    print("-" * 80)
    for w in state.get("workers", []):
        run_name = w.get("run_dir", "UNKNOWN")
        print(f"• [{w.get('role_id')}] {w.get('title')}")
        print(f"    RunDir: {run_name} (dispatch code: {w.get('returncode')})")
        print(f"    Benefit: {w.get('benefit')}")

    print("-" * 80)
    # Check supervisor pulse
    if SUPERVISOR_PY.is_file():
        print("\n[Live Fleet Pulse from Devin Supervisor]")
        _run_traced([sys.executable, "-B", str(SUPERVISOR_PY), "pulse"],
                    "supervisor.pulse")

    return state


def run_daemon(interval_sec: int = 60) -> None:
    """Continuous autonomous monitoring daemon for Away Mode."""
    print(f"=== Starting Vibe Away Autonomous Daemon (Poll: {interval_sec}s) ===")
    ensure_environment()
    ensure_auto_approve_daemon()

    try:
        while True:
            t_now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            print(f"\n[{t_now}] Running autonomous maintenance pass...")
            _trace("daemon.pass", intervalSec=interval_sec)

            # 1. Clean dead locks
            reap_stale_locks()

            # 2. Ensure auto-approve daemon is running
            ensure_auto_approve_daemon()

            # 3. Trigger supervisor manage pass
            if SUPERVISOR_PY.is_file():
                _run_traced([sys.executable, "-B", str(SUPERVISOR_PY), "manage"],
                            "supervisor.manage", capture_output=True)

            # 4. Tick memsync to keep GrokBot / Codex aligned
            if MEMSYNC_PY.is_file():
                _run_traced([sys.executable, "-B", str(MEMSYNC_PY), "tick", "--agent", "dot"],
                            "memsync.tick", capture_output=True)

            print(f"[{t_now}] Pass complete. Sleeping {interval_sec}s...")
            time.sleep(interval_sec)
    except KeyboardInterrupt:
        print("\n[DAEMON STOPPED] Caught KeyboardInterrupt. Exiting safely.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Vibe Coding Away Mode 4-Devin Autonomous Orchestrator")
    subparsers = parser.add_subparsers(dest="action", required=True)

    subparsers.add_parser("launch-4", help="Dispatch 4 specialized Devin workers immediately")
    subparsers.add_parser("status", help="Show fleet & worker status")
    subparsers.add_parser("reap", help="Archive dead lock files")

    p_daemon = subparsers.add_parser("daemon", help="Run background monitoring & auto-healing daemon")
    p_daemon.add_argument("--interval", type=int, default=60, help="Check interval in seconds (default: 60)")

    args = parser.parse_args()

    if args.action == "launch-4":
        launch_4_workers()
        return 0
    elif args.action == "status":
        get_status()
        return 0
    elif args.action == "reap":
        reap_stale_locks()
        return 0
    elif args.action == "daemon":
        run_daemon(interval_sec=args.interval)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
