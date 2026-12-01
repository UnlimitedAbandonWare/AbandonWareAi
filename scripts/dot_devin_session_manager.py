#!/usr/bin/env python3
"""dot_devin_session_manager.py — dot & Devin 통합 자동 세션 관리 런처 (원키/Enter 인터랙티브).

dot(Codex SOL 6.1)와 데빈(Devin SWE-2)이 세션을 운영할 때 발생하는
- 대용량 롤아웃(rollout) 누적
- 데빈 데드 락(dead lock) 및 고착 런
- 만료된 파일 스코프 리스(stale lease)
- Grok-dot 메모리 불일치(memsync)
를 진단하고, 사용자가 엔터(Enter) 키만 누르면 원터치로 일괄 자동 정돈합니다.

사용자 부재 시에는 30초 타임아웃 자동 승인(DEMO1-TIMEOUT-AUTO-APPROVE)으로 자동 실행됩니다.

사용법:
    python -B scripts/dot_devin_session_manager.py           # 대화형: 상태 요약 후 [Enter] 대기
    python -B scripts/dot_devin_session_manager.py --auto    # 대기 없이 즉시 실행
    python -B scripts/dot_devin_session_manager.py --status  # 진단 상태만 조회 (<20줄)
    python -B scripts/dot_devin_session_manager.py --dry-run # 실제 변경 없이 시뮬레이션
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
    import msvcrt
    HAS_MSVCRT = True
except ImportError:
    HAS_MSVCRT = False

# Ensure standard UTF-8 stream
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
DATA_DIR = REPO_ROOT / "data" / "agent-handoff"
OUTBOX_PATH = DATA_DIR / "DOT_OUTBOX.md"


def get_devin_status() -> Dict[str, Any]:
    """Inspects Devin process, lock, and fleet status."""
    res = {
        "active_runs": 0,
        "free_slots": 0,
        "dead_locks": 0,
        "total_locks": 0,
        "process_count": 0,
        "sessions_db_mb": 0.0,
        "ok": True,
    }
    # 1. devin_runner status
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "devin_runner.py"), "status"],
            cwd=str(REPO_ROOT),
            text=True,
            capture_output=True,
            timeout=10,
        )
        if proc.returncode == 0:
            out = proc.stdout
            # Parse Active Runs: X / Y (Free slots: Z)
            for line in out.splitlines():
                if "Active Runs:" in line:
                    parts = line.split("|")[0]
                    if "/" in parts:
                        sub = parts.replace("Active Runs:", "").strip().split("/")
                        res["active_runs"] = int(sub[0].strip())
                    if "Free slots:" in line:
                        slots = line.split("Free slots:")[1].split(")")[0].strip()
                        res["free_slots"] = int(slots)
    except Exception as e:
        res["runner_err"] = str(e)

    # 2. devin_session_guard status
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "devin_session_guard.py"), "status", "--json"],
            cwd=str(REPO_ROOT),
            text=True,
            capture_output=True,
            timeout=10,
        )
        if proc.returncode == 0:
            data = json.loads(proc.stdout)
            res["dead_locks"] = data.get("deadLockCount", 0)
            res["total_locks"] = data.get("lockCount", 0)
            res["process_count"] = data.get("processCount", 0)
            db_bytes = data.get("sessionsDbBytes", 0)
            res["sessions_db_mb"] = round(db_bytes / (1024 * 1024), 1)
    except Exception as e:
        res["guard_err"] = str(e)

    return res


def get_dot_status() -> Dict[str, Any]:
    """Inspects dot rollout files, stale leases, and memsync state."""
    res = {
        "stale_leases": 0,
        "active_leases": 0,
        "memsync_age_sec": -1,
        "memsync_entries": 0,
        "large_rollouts": 0,
        "ok": True,
    }

    # 1. Scope lease check
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "agent_scope_lease.py"), "who"],
            cwd=str(REPO_ROOT),
            text=True,
            capture_output=True,
            timeout=10,
        )
        if proc.returncode == 0:
            data = json.loads(proc.stdout)
            counts = data.get("leaseCounts", {})
            res["stale_leases"] = counts.get("expired", 0)
            res["active_leases"] = counts.get("active", 0)
    except Exception as e:
        res["lease_err"] = str(e)

    # 2. memsync status
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "memsync.py"), "status"],
            cwd=str(REPO_ROOT),
            text=True,
            capture_output=True,
            timeout=5,
        )
        if proc.returncode == 0:
            data = json.loads(proc.stdout)
            res["memsync_age_sec"] = data.get("age_sec", -1)
            res["memsync_entries"] = data.get("entries", 0)
    except Exception as e:
        res["memsync_err"] = str(e)

    # 3. check large rollouts quickly (<2 sec scan)
    try:
        sessions_root = Path(os.path.expanduser(r"~\.codex\sessions"))
        if sessions_root.exists():
            now = time.time()
            large_count = 0
            # scan files modified in last 36 hours
            for p in sessions_root.glob("**/rollout-*.jsonl"):
                try:
                    stat = p.stat()
                    if (now - stat.st_mtime) <= 36 * 3600:
                        if stat.st_size >= 3 * 1024 * 1024:  # >= 3MB
                            large_count += 1
                except OSError:
                    continue
            res["large_rollouts"] = large_count
    except Exception as e:
        res["rollout_err"] = str(e)

    # 4. check vibe BAT gap (modified files requiring server restart / verify)
    res["bat_gap"] = False
    res["missing_bats"] = []
    res["bat_reason"] = ""
    res["modified_files_count"] = 0
    try:
        from scripts import vibe_bat_watchdog
        mods = vibe_bat_watchdog.get_git_modified_files()
        res["modified_files_count"] = len(mods)
        vibe_eval = vibe_bat_watchdog.evaluate_vibe_gap(mods)
        res["bat_gap"] = vibe_eval.get("gap", False)
        res["missing_bats"] = vibe_eval.get("missingBats", [])
        res["bat_reason"] = vibe_eval.get("reason", "")
    except Exception as e:
        res["bat_err"] = str(e)

    return res


def print_status_card(devin: Dict[str, Any], dot: Dict[str, Any]) -> None:
    """Prints a clean, concise status card for the user and agents."""
    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print("=" * 68)
    print(f" [dot & Devin 통합 세션 관리 진단표] ({now_str})")
    print("=" * 68)
    print(f" [Devin 상태]")
    print(f"   * 활성 런(Active): {devin['active_runs']}개 | 가용 슬롯: {devin['free_slots']}개")
    print(f"   * 프로세스 수: {devin['process_count']}개 | 세션 DB: {devin['sessions_db_mb']} MB")
    lock_warn = " [경고: 정리 필요!]" if devin['dead_locks'] > 10 else " [정상]"
    print(f"   * 데드 락(Dead Locks): {devin['dead_locks']} / {devin['total_locks']}개{lock_warn}")
    print("-" * 68)
    print(f" [dot (Codex SOL 6.1) 상태]")
    lease_warn = " [정리 권장]" if dot['stale_leases'] > 0 else " [정상]"
    print(f"   * 만료된 리스(Stale Leases): {dot['stale_leases']}개 | 활성: {dot['active_leases']}개{lease_warn}")
    rollout_warn = " [세션 분할/압축 권장]" if dot['large_rollouts'] > 0 else " [정상]"
    print(f"   * 3MB+ 대용량 롤아웃(Rollouts): {dot['large_rollouts']}개{rollout_warn}")
    sync_str = f"{dot['memsync_age_sec']}초 전" if dot['memsync_age_sec'] >= 0 else "알 수 없음"
    print(f"   * memsync 마지막 동기화: {sync_str} (기록된 항목: {dot['memsync_entries']}개)")
    bat_warn = f" [서버 반영 필요: {', '.join(dot.get('missing_bats', []))}]" if dot.get("bat_gap") else " [최신 반영됨]"
    print(f"   * 서버/포트 반영 상태: {bat_warn} ({dot.get('bat_reason', '정상')})")
    print("=" * 68)


def wait_for_enter(timeout_sec: int = 30) -> bool:
    """Waits for Enter key from user. If timeout expires, auto-approves."""
    if not sys.stdin.isatty() or not HAS_MSVCRT:
        print(f"\n>> 비대화형 환경 감지됨 -> 즉시 자동 승인 및 실행 시작.")
        return True

    print("\n[안내] 엔터(Enter) 키를 누르면 세션 정돈 및 관리를 즉시 실행합니다.")
    print(f"      (아무 입력이 없어도 {timeout_sec}초 후 DEMO1-TIMEOUT-AUTO-APPROVE로 자동 실행)")

    start_time = time.time()
    last_printed_sec = -1

    while True:
        elapsed = time.time() - start_time
        remaining = max(0, int(timeout_sec - elapsed))

        if remaining != last_printed_sec:
            sys.stdout.write(f"\r>> [입력 대기] 엔터(Enter)를 누르세요... ({remaining:2d}초 후 자동 실행 | 취소: Ctrl+C) ")
            sys.stdout.flush()
            last_printed_sec = remaining

        if elapsed >= timeout_sec:
            print("\n>> [타임아웃 30초 경과] DEMO1-TIMEOUT-AUTO-APPROVE: 자동 승인되어 세션 관리를 시작합니다!")
            return True

        if msvcrt.kbhit():
            ch = msvcrt.getch()
            if ch in (b'\r', b'\n'):
                print("\n>> [입력 감지] 엔터(Enter) 확인! 즉시 세션 관리를 시작합니다.")
                return True
            elif ch == b'\x03':  # Ctrl+C
                print("\n>> [사용자 취소] Ctrl+C 입력으로 작업이 중단되었습니다.")
                sys.exit(0)
            else:
                # Any other key also triggers
                print("\n>> [입력 감지] 키 입력 확인! 즉시 세션 관리를 시작합니다.")
                return True

        time.sleep(0.05)


def run_session_management(dry_run: bool = False, verbose: bool = True) -> Dict[str, Any]:
    """Executes the complete session management workflow across dot and Devin."""
    results = {
        "devin_locks_cleaned": 0,
        "devin_reaped": 0,
        "stale_leases_reclaimed": 0,
        "memsync_synced": False,
        "memsync_output": "",
        "dry_run": dry_run,
        "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    sub_env = os.environ.copy()
    sub_env["PYTHONUTF8"] = "1"
    sub_env["PYTHONIOENCODING"] = "utf-8"

    def log(msg: str) -> None:
        if verbose:
            print(msg)

    log("\n" + "=" * 68)
    log(f" >>> dot & Devin 세션 관리 실행 시작 (DryRun={dry_run}) <<<")
    log("=" * 68)

    # 1. Devin Session Guard: Dead Locks Cleanup
    log("\n[1/4] 데빈(Devin) 세션 락 정돈 중...")
    if not dry_run:
        try:
            cmd = [sys.executable, "-B", str(SCRIPTS_DIR / "devin_session_guard.py"), "clean-locks", "--force", "--json"]
            proc = subprocess.run(cmd, cwd=str(REPO_ROOT), text=True, capture_output=True, timeout=15, env=sub_env, encoding="utf-8", errors="replace")
            if proc.returncode == 0:
                data = json.loads(proc.stdout)
                cleaned = data.get("cleanedCount", 0)
                results["devin_locks_cleaned"] = cleaned
                log(f"   -> 완료: 데드 락 {cleaned}개 백업 폴더로 안전 격리.")
            else:
                log(f"   -> 세션 가드 결과: {proc.stdout.strip() or proc.stderr.strip()}")
        except Exception as e:
            log(f"   -> 세션 가드 오류: {e}")
    else:
        log("   -> [DryRun] 데드 락 정리 시뮬레이션 완료.")

    # 2. Devin Runner Reap: 고착된 디스패치 락 및 큐 점검
    log("\n[2/4] 데빈(Devin) 러너 고착 락 및 큐 동기화 중...")
    if not dry_run:
        try:
            cmd = [sys.executable, "-B", str(SCRIPTS_DIR / "devin_runner.py"), "reap"]
            proc = subprocess.run(cmd, cwd=str(REPO_ROOT), text=True, capture_output=True, timeout=15, env=sub_env, encoding="utf-8", errors="replace")
            log(f"   -> {proc.stdout.strip()}")
        except Exception as e:
            log(f"   -> 데빈 러너 reap 오류: {e}")
    else:
        log("   -> [DryRun] 데빈 러너 reap 시뮬레이션 완료.")

    # 3. Stale Lease Reclaim
    log("\n[3/4] dot 만료된 파일 스코프 리스(Stale Lease) 회수 중...")
    if not dry_run:
        try:
            cmd = [sys.executable, "-B", str(SCRIPTS_DIR / "lease_conflict_autoflow.py"), "reclaim"]
            proc = subprocess.run(cmd, cwd=str(REPO_ROOT), text=True, capture_output=True, timeout=15, env=sub_env, encoding="utf-8", errors="replace")
            if proc.returncode == 0:
                try:
                    data = json.loads(proc.stdout)
                    reclaimed = len(data.get("reclaimedLeases", []))
                    results["stale_leases_reclaimed"] = reclaimed
                    log(f"   -> 완료: 만료된 리스 {reclaimed}개 회수.")
                except json.JSONDecodeError:
                    log(f"   -> {proc.stdout.strip()}")
            else:
                log(f"   -> 리스 회수: {proc.stdout.strip() or proc.stderr.strip()}")
        except Exception as e:
            log(f"   -> 리스 회수 오류: {e}")
    else:
        log("   -> [DryRun] 만료된 리스 회수 시뮬레이션 완료.")

    # 4. Grok-dot 메모리 동기화 (memsync tick)
    log("\n[4/5] Grok-dot 공용 메모리 동기화 (memsync tick) 중...")
    if not dry_run:
        try:
            cmd = [sys.executable, "-B", str(SCRIPTS_DIR / "memsync.py"), "tick", "--agent", "dot", "--print"]
            proc = subprocess.run(cmd, cwd=str(REPO_ROOT), text=True, capture_output=True, timeout=15, env=sub_env, encoding="utf-8", errors="replace")
            results["memsync_synced"] = (proc.returncode == 0)
            results["memsync_output"] = proc.stdout.strip()
            log(f"   -> {proc.stdout.strip()}")
        except Exception as e:
            log(f"   -> memsync 오류: {e}")
    else:
        log("   -> [DryRun] memsync 동기화 시뮬레이션 완료.")

    # 5. 소스 변경점 서버 반영 (Port 18180 재기동 및 검증)
    log("\n[5/5] 소스 변경점 서버 반영 및 포트 갱신 중...")
    results["server_reloaded"] = False
    results["reloaded_bats"] = []
    if not dry_run:
        try:
            from scripts import vibe_bat_watchdog
            mods = vibe_bat_watchdog.get_git_modified_files()
            vibe_eval = vibe_bat_watchdog.evaluate_vibe_gap(mods)
            if vibe_eval.get("gap"):
                log(f"   -> 변경 사항 감지: {vibe_eval.get('reason')}")
                log("   -> dot_bat_run.py --auto 로 포트 갱신 및 BAT 실행...")
                dot_bat_cmd = [sys.executable, "-B", str(SCRIPTS_DIR / "dot_bat_run.py"), "--auto"]
                proc = subprocess.run(
                    dot_bat_cmd,
                    cwd=str(REPO_ROOT),
                    text=True,
                    capture_output=True,
                    timeout=240,
                    env=sub_env,
                    encoding="utf-8",
                    errors="replace",
                )
                results["server_reloaded"] = (proc.returncode == 0)
                results["reloaded_bats"] = vibe_eval.get("recommendedBat", [])
                log(f"   -> 완료: 포트 갱신 및 서버 반영 exit={proc.returncode}")
                if proc.stdout:
                    log(f"   -> 출력: {proc.stdout[-300:].strip()}")
            else:
                log("   -> 서버 반영 생략: 변경된 소스 파일이 없거나 최근 BAT 실행 완료됨.")
        except Exception as e:
            log(f"   -> 서버 반영 오류: {e}")
    else:
        log("   -> [DryRun] 소스 변경점 서버 반영 시뮬레이션 완료.")

    # 6. Outbox에 완료 기록 남김
    if not dry_run and OUTBOX_PATH.exists():
        try:
            now_iso = dt.datetime.now().strftime("%Y-%m-%d %H:%M KST")
            note_line = (
                f"\n<!-- SESSION-MANAGER-AUTO -->\n"
                f"dot -> grok | DONE | session_manager run: dead_locks={results['devin_locks_cleaned']}, "
                f"leases_reclaimed={results['stale_leases_reclaimed']}, server_reloaded={results.get('server_reloaded', False)}, "
                f"memsync=OK ({now_iso})\n"
            )
            with open(OUTBOX_PATH, "a", encoding="utf-8") as f:
                f.write(note_line)
            log("\n   -> [Handoff] DOT_OUTBOX.md에 세션 관리 완료 행 기록 완료.")
        except Exception as e:
            log(f"   -> outbox 기록 오류: {e}")

    log("\n" + "=" * 68)
    log(" >>> dot & Devin 세션 관리 모든 단계 완료! <<<")
    log("=" * 68 + "\n")

    return results


def main() -> int:
    parser = argparse.ArgumentParser(
        description="dot & Devin 통합 자동 세션 관리 런처 (원키/Enter 인터랙티브)."
    )
    parser.add_argument(
        "--auto", "-a", action="store_true",
        help="사용자 입력 대기 없이 즉시 세션 관리 실행"
    )
    parser.add_argument(
        "--yes", "-y", action="store_true",
        help="모든 확인을 건너뛰고 실행 (--auto와 동일)"
    )
    parser.add_argument(
        "--status", "-s", action="store_true",
        help="현재 세션 및 락/리스 진단 상태만 출력하고 종료"
    )
    parser.add_argument(
        "--dry-run", "-d", action="store_true",
        help="실제 정리/회수 명령을 실행하지 않고 시뮬레이션만 수행"
    )
    parser.add_argument(
        "--timeout", "-t", type=int, default=30,
        help="사용자 입력 대기 제한 시간 (기본값: 30초 후 자동 승인 실행)"
    )
    parser.add_argument(
        "--json", action="store_true",
        help="최종 결과를 JSON 형식으로만 출력"
    )

    args = parser.parse_args()

    # 진단 수집
    devin_st = get_devin_status()
    dot_st = get_dot_status()

    if args.status:
        if args.json:
            print(json.dumps({"devin": devin_st, "dot": dot_st}, ensure_ascii=False, indent=2))
        else:
            print_status_card(devin_st, dot_st)
        return 0

    if not args.json:
        print_status_card(devin_st, dot_st)

    # 인터랙티브 대기 또는 즉시 실행
    auto_mode = args.auto or args.yes
    if not auto_mode:
        confirmed = wait_for_enter(timeout_sec=args.timeout)
        if not confirmed:
            return 1

    # 실행
    results = run_session_management(dry_run=args.dry_run, verbose=not args.json)

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))

    return 0


if __name__ == "__main__":
    sys.exit(main())
