#!/usr/bin/env python3
"""agy_devin.py — Antigravity to Devin One-Shot Dispatch Helper.

Enables Antigravity (agy) or users to generate a fully SWE-2 compliant Devin brief
with standard 18-skill preset and instantly dispatch it via devin_runner.py in a single command.

Usage:
  python -B scripts/agy_devin.py launch --topic "lens-sync" --goal "G2 렌즈 캡션 오동작 수정" --files "main/resources/.../receiver.js"
  python -B scripts/agy_devin.py launch --brief "C:\\Users\\nninn\\Downloads\\PASTE_DEVIN_foo.txt"
  python -B scripts/agy_devin.py status
  python -B scripts/agy_devin.py monitor <run_id>
"""
from __future__ import annotations

import argparse
import datetime as dt
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import List, Optional

try:
    from scripts.agent_doc_anchor import extract_anchors
except ImportError:
    try:
        from agent_doc_anchor import extract_anchors
    except ImportError:
        extract_anchors = None

try:  # WMI spawn + process probes proven in scripts/agy_fanout.py (read-only import)
    import agy_fanout as _af
except ImportError:
    try:
        from scripts import agy_fanout as _af
    except ImportError:
        _af = None

REPO_ROOT = Path(__file__).resolve().parents[1]
DOWNLOADS_DIR = Path(r"C:\Users\nninn\Downloads")
DEVIN_RUNNER = REPO_ROOT / "scripts" / "devin_runner.py"
ATIF_TELEMETRY = REPO_ROOT / "scripts" / "devin_atif_telemetry.py"
DEVIN_SUPERVISOR = REPO_ROOT / "scripts" / "agy_devin_supervisor.py"
DEVIN_RUNS_DIR = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch") / "runs"
ROUTER = Path.home() / "grokbot-tools" / "auto-route" / "auto_route.py"
SUPERVISION_ROOT = REPO_ROOT / "var" / "agy-supervision"
SUPERVISION_MAX_SECONDS = 10800
ROUTE_ACTIVE = {"DEVIN", "CODEX", "ESCALATE_PENDING"}
ROUTE_ID = re.compile(r"[a-zA-Z0-9_-]{1,96}\Z")
WATCHABLE = {"WATCH_PENDING", "RUNNING", "BUDGET", "AWAITING_APPROVAL"}
QUERY_TIMEOUT_SEC = 300.0    # one-shot status/pulse/inspect/reap/manage passes
SUBMIT_TIMEOUT_SEC = 900.0   # dispatch admission only (the runner returns after devin_dispatch.ps1 exits)
WAIT_TIMEOUT_SEC = 1980.0    # devin_runner default --timeout 1800 + margin


def _run_detached_stdio(cmd: List[str], timeout: Optional[float]) -> int:
    """Run a child so a headless caller (e.g. the grok telegram bridge) can never hang.

    stdin=DEVNULL turns any interactive approval or read into instant EOF
    (headless auto-approval) instead of blocking on an inherited handle nobody
    can write to. stdout/stderr go to a temp file rather than the inherited
    pipe: the dispatcher spawns a detached grandchild (Start-Process) that
    keeps whatever stdio it inherited for its entire lifetime, and a held-open
    pipe write end would keep the caller's pipe readers waiting for EOF long
    after this child exits. A file handle has no EOF semantics, so upstream
    pipe readers unblock when our child exits.
    """
    try:
        with tempfile.TemporaryFile(mode="w+b") as sink:
            proc = subprocess.run(cmd, check=False, stdin=subprocess.DEVNULL,
                                  stdout=sink, stderr=subprocess.STDOUT, timeout=timeout)
            sink.seek(0)
            out = sink.read()
    except subprocess.TimeoutExpired:
        print(f"[HEADLESS TIMEOUT] child killed after {timeout}s: {cmd[0]}; "
              "already-dispatched runs continue detached")
        return 124
    except OSError as e:
        print(f"[HEADLESS SPAWN FAIL] {type(e).__name__}: {cmd[0]}")
        return 126
    if out:
        sys.stdout.write(out.decode("utf-8", errors="replace"))
        sys.stdout.flush()
    return proc.returncode


def _wait_exit_file(exit_f: Path, timeout: float, poll: float = 2.0) -> Optional[int]:
    """Poll for the wrapper's exit-code file; returns the recorded code or None on timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            digits = re.sub(r"\D", "", exit_f.read_text(encoding="ascii", errors="replace"))
            if digits:
                return int(digits)
        except OSError:
            pass
        time.sleep(poll)
    return None


def _run_outside_job(cmd: List[str], timeout: float) -> tuple[int, str]:
    """Run cmd through WMI Win32_Process.Create so it lives outside the caller's job object.

    Antigravity runs run_command inside a Windows job whose whole tree is reaped when
    the command exits: a plain subprocess.run child dies with it, and so does the
    child.ps1 that devin_dispatch.ps1 Start-Process spawns, seconds after launch.
    A WMI-created process is parented to WmiPrvSE (outside this job, same session),
    so the dispatched devin.exe actually survives. Output goes to temp files (no pipe
    handles a detached grandchild could hold open) and the exit code is read back
    from a file; the .cmd needs a literal %ERRORLEVEL%, so the Python %-format
    source below writes %%ERRORLEVEL%% (each %% emits one %).
    """
    work = Path(tempfile.mkdtemp(prefix="agydev-launch-"))
    out_f, exit_f, wrapper = work / "runner.out.txt", work / "runner.exit.txt", work / "runner.cmd"
    q = lambda s: '"%s"' % s
    wrapper.write_text(
        "@echo off\r\n%s > %s 2>&1\r\necho %%ERRORLEVEL%% > %s\r\n"
        % (" ".join(q(a) for a in cmd), q(str(out_f)), q(str(exit_f))),
        encoding="ascii")
    pid, err = _af.spawn_outside_job('cmd.exe /d /c "%s"' % wrapper, REPO_ROOT)
    if err:
        return 126, "[WMI SPAWN FAIL] %s\n" % err
    rc = _wait_exit_file(exit_f, timeout)
    try:
        out = out_f.read_text(encoding="utf-8", errors="replace")
    except OSError:
        out = ""
    if rc is None:
        return 124, out + ("\n[RUNNER TIMEOUT] no exit code after %ds "
                         "(wmi pid=%s detached; a dispatched run may still be live)" % (int(timeout), pid))
    return rc, out


def _verify_devin_started(run_name: str, budget_sec: float = 90.0, hold_sec: float = 20.0,
                          poll_sec: float = 4.0) -> tuple[Optional[int], str]:
    """Prove a dispatched run survived: a devin.exe carrying run_name on its command line
    must be observed twice, at least hold_sec apart, within budget_sec."""
    deadline = time.monotonic() + budget_sec
    run_dir = DEVIN_RUNS_DIR / run_name
    first_seen = None
    pid = None
    while time.monotonic() < deadline:
        hit = next((p for p in _af.procs(("devin.exe",)) if run_name in (p.get("CommandLine") or "")), None)
        if hit:
            pid = int(hit.get("ProcessId") or 0)
            if first_seen is None:
                first_seen = time.monotonic()
            elif time.monotonic() - first_seen >= hold_sec:
                return pid, ""
        elif (run_dir / "exit_code.txt").is_file():
            try:
                code = (run_dir / "exit_code.txt").read_text(encoding="ascii", errors="replace").strip()
            except OSError:
                code = "?"
            return None, "devin exited already (exit_code.txt=%s)" % code
        time.sleep(poll_sec)
    if first_seen is not None:
        return None, "devin.exe pid=%s seen but not stable for %ss within %ss" % (pid, int(hold_sec), int(budget_sec))
    return None, "no devin.exe with RunDir on CommandLine within %ss" % int(budget_sec)


def _launch_and_confirm(cmd: List[str], timeout: float) -> int:
    """Dispatch devin_runner outside the caller's job; print STARTED only after the spawned
    devin.exe is proven alive so an agy job teardown can no longer fake a running state."""
    if _af is None:
        print("FAILED reason=agy_fanout_unavailable (WMI spawn helper missing)")
        return 1
    rc, out = _run_outside_job(cmd, timeout)
    if out:
        sys.stdout.write(out if out.endswith("\n") else out + "\n")
        sys.stdout.flush()
    if rc == 124:
        print("FAILED reason=runner_timeout")
        return 124
    if rc == 126:
        print("FAILED reason=wmi_spawn_failed")
        return 126
    if rc != 0:
        m = re.search(r"reason=([A-Za-z0-9_.=-]+)", out) or re.search(r"code=([A-Z_]+)", out)
        print("FAILED reason=dispatch_%s" % (m.group(1) if m else "exit_%d" % rc))
        return rc
    queued = _af.last_json(out)
    if (queued and queued.get("ok") is True and queued.get("queued") is True
            and queued.get("started") is False and queued.get("subRunId")):
        print("QUEUED subRunId=%s (native start pending)" % queued["subRunId"])
        return 0
    m = re.search(r"Assigned RunDir:\s*(\S+)", out)
    if not m:
        print("FAILED reason=no_assigned_rundir_in_runner_output")
        return 1
    run_name = m.group(1)
    pid, reason = _verify_devin_started(run_name)
    if pid is None:
        print("FAILED reason=%s runDir=%s" % (reason, run_name))
        return 1
    live_log = _af.fsize(DEVIN_RUNS_DIR / run_name / "runner-output" / "command.live.log")
    print("STARTED pid=%d runDir=%s liveLog=%d" % (pid, run_name, live_log))
    return 0


STANDARD_SKILL_PRESET = "@demo1-vibe-max-agency"


def create_brief(topic: str, goal: str, files: List[str], steps: Optional[List[str]] = None,
                 out_dir: Optional[Path] = None) -> Path:
    """Creates a standard SWE-2 compliant Devin brief in Downloads (or out_dir for tests/dry runs)."""
    target_dir = Path(out_dir) if out_dir is not None else DOWNLOADS_DIR
    now = dt.datetime.now()
    date_str = now.strftime("%Y%m%d-%H%M")
    safe_topic = topic.replace(" ", "-").replace("_", "-").strip()
    safe_topic = "".join(c if (c.isalnum() or c == "-") else "-" for c in safe_topic).strip("-") or "task"
    run_id = f"{safe_topic}_{date_str}"
    brief_path = target_dir / f"PASTE_DEVIN_{run_id}.txt"
    if brief_path.exists():
        base_id = f"{safe_topic}_{now.strftime('%Y%m%d-%H%M%S')}"
        run_id, n = base_id, 1
        brief_path = target_dir / f"PASTE_DEVIN_{run_id}.txt"
        while brief_path.exists():
            n += 1
            run_id = f"{base_id}-{n}"
            brief_path = target_dir / f"PASTE_DEVIN_{run_id}.txt"
    ledger_id = run_id.replace("_", "-")

    # Clean and format files into a single comma-separated line for regex extraction
    clean_files = [f.strip().replace("\\", "/") for f in files if f.strip()]
    if not clean_files:
        files_line = "scripts/agy_devin.py"  # fallback default
    else:
        files_line = ", ".join(clean_files)

    if not steps:
        steps = [
            "D1: 대상 파일의 문제 원인 확인 및 최소 단위 코드 수정 (추가 의존성/프레임워크 금지)",
            "D2: 포커스 검증 테스트 수행 및 정상 동작 확인 (RED -> GREEN 자가 diff 검증 루프)",
            "D3: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 단일 라인 보고 후 종료",
        ]
    steps_str = "\n".join(s.strip() for s in steps if s.strip())

    front_bookend = ""
    back_bookend = "[ANTI-STOP] 작업을 완료하고 보고서를 작성한 뒤 종료하세요."
    if extract_anchors:
        try:
            front_bookend, back_bookend = extract_anchors(clean_files, goal)
        except Exception as e:
            print(f"[WARN] Failed to extract targeted anchors: {e}")
    else:
        print("[WARN] agent_doc_anchor.extract_anchors unavailable; brief lacks invariant anchors")

    content = f"""DISPATCH GATE: Devin Sub
{STANDARD_SKILL_PRESET}
[ANTI-STOP] 끝까지 멈추지 말고 지시된 파일을 수정하고 검증하세요.

# PASTE_DEVIN_{run_id}
- 상태: SUB-MANAGED
- Project Root: C:\\AbandonWare\\demo-1\\demo-1\\src
Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src
외부 API: 0회 (실호출 0)
ledger: data\\agent-handoff\\devin-{ledger_id}\\

## 0. 한 줄 목표
{goal.strip()}

{front_bookend}

수정 허용: {files_line}

## 작업 단계
{steps_str}

## 데빈 툴킷 & 웹서치 우선순위 (UAW.txt Harmony Bridge)
- UAW 4대 출처 우선순위 (UAW §1730): W1_AUTH (공식 T1) > W2_FRESH (최신) > W3_TECH (API/기술) > W4_LOCAL (로컬 팩트)
- 검색 플러그인 자동 장착 (Exa AI Search + Gemini Google Search Grounding 통합):
  * 실시간 웹/코드 통합 검색 (Exa API 자동 감지 및 Gemini Google Grounding 폴백):
    python -B scripts/devin_search_plugin.py search "<검색어>" [--plate W1_AUTH|W2_FRESH|W3_TECH|W4_LOCAL]
  * 코드베이스 및 기술 스택 전용 검색:
    python -B scripts/devin_search_plugin.py code-search "<코드/라이브러리/에러>"
  * 상태 및 MCP 연동 확인:
    python -B scripts/devin_search_plugin.py status
- 4-Devin 상호 오케스트레이션 보드 동기화 (무중단 파이프라인):
  * 하트비트 및 진행 상태 기록:
    python -B scripts/devin_4x_orchestrator.py heartbeat --worker <worker_id> --phase <phase> --note "<메모>"
  * 동료 에이전트 핸드오프 메시지 전달:
    python -B scripts/devin_4x_orchestrator.py handoff --from-worker <worker_id> --to-worker <target_id> --msg "<전달내용>"
- 사실/라인/코드 존재 검증 (Zero-Drift 팩트 체커):
  공개 근거와 파일:라인을 관리 Devin/SOL 검토 패킷에 첨부
- MCP 플러그인 도구 자동 활용 (mcp1110):
  * exa / exa-code: 최신 코드베이스 및 API 구현체 실시간 검색 (https://mcp.exa.ai/mcp)
  * deepwiki: GitHub 리포지토리 및 라이브러리 공식 위키/문서 검색
  * openaiDeveloperDocs: 공식 개발자 문서 검색
  * codex_sol / codex-review: SOL 6.1 코드 품질 및 UAW 서킷브레이커 검수
- 데빈 CLI 자가 diff 검증 루프 (/loop 패러다임) & ATIF 궤적 실시간 기록:
  수정 후 즉시 diff를 자체 검토하고 포커스 테스트를 통과할 때까지 자가 교정하세요.
  conversation.export (ATIF-v1.7)에 기록되는 스텝 및 도구 호출이 실시간 검증의 증거가 됩니다.
- 사전 보안/보호파일 검토:
  관리 큐에서 수정 파일 범위를 읽기 전용 검토로 지정
- 관리자 권한 파워쉘 무인 실행 (포트 정리, 서비스 제어, 시스템 점검):
  python -B scripts/devin_agy.py admin-run "<PowerShell명령>"
- 가상 컴퓨터(Computer Use) 실패 시 가상 브라우저 자동 폴백 및 관리자 권한 자동 승격:
  python -B scripts/devin_agy.py escalate-run "<목표>" [--url "<대상URL>"] [--retries 2]

## 수용 조건 (Acceptance)
- A1: 수정 대상 파일의 변경이 의도대로 적용되고 관련 테스트 또는 빌드가 통과함 (exit code 0)
- A2: 수정 허용 파일 외 타 파일 무변경 및 회귀 없음
- A3: 미실행 항목은 반드시 NOT_RUN 으로 기록하고, NOT_RUN 이 있으면 완료가 아님
- A4: data\\agent-handoff\\ 아래 보고서 및 실증 로그 기록

## 절대 금지
- git push, git commit, git add -A, git reset 금지 (agent_git_vibe_commit.py 외 커밋 금지)
- .env, .secrets, 토큰 및 비밀값 열람·출력·커밋 금지 (환경변수 이름만 사용)
- 외부 유료 API 실호출 금지
- 전체 테스트 스위트(:test) 실행 금지
- chat.js 파일 수정 금지 (예외 불가)
- 타 에이전트 lease 파일 수정 금지

{back_bookend}
"""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target_dir,
                                     prefix=".agy-brief-", suffix=".tmp", delete=False) as stream:
        staging = Path(stream.name)
        try:
            stream.write(content)
            stream.close()
            os.link(staging, brief_path)
        finally:
            stream.close()
            staging.unlink(missing_ok=True)
    print(f"[BRIEF CREATED] {brief_path}")
    return brief_path


def run_devin_runner_auto(brief_path: Path, wait: bool = False, dry_run: bool = False, force: bool = False,
                          wait_slot: float = 0.0) -> int:
    """Dispatches the brief using devin_runner.py auto."""
    cmd = [sys.executable, "-B", str(DEVIN_RUNNER), "auto", str(brief_path)]
    if not wait:
        cmd.append("--no-wait")
    if dry_run:
        cmd.append("--dry-run")
    if force:
        cmd.append("--force")
    if wait_slot and wait_slot > 0:
        cmd.extend(["--wait-slot", str(wait_slot)])

    print(f"[RUNNER DISPATCH] {' '.join(cmd)}")
    timeout = WAIT_TIMEOUT_SEC if wait else max(SUBMIT_TIMEOUT_SEC, wait_slot + 120.0)
    if dry_run or wait:
        return _run_detached_stdio(cmd, timeout)
    return _launch_and_confirm(cmd, timeout)


def cmd_launch(args: argparse.Namespace) -> int:
    if os.environ.get("AWX_AGY_WORKER_ORIGIN") == "devin":
        print("BLOCKED reason=nested-antigravity-worker")
        return 2
    if args.brief:
        brief_path = Path(args.brief)
        if not brief_path.is_file():
            # Try finding in downloads
            candidate = DOWNLOADS_DIR / args.brief
            if candidate.is_file():
                brief_path = candidate
            else:
                print(f"[ERROR] Brief file not found: {args.brief}")
                return 1
    else:
        if not args.topic or not args.goal:
            print("[ERROR] Both --topic and --goal are required when --brief is not provided.")
            return 1
        raw_files = args.files or []
        files = []
        for item in raw_files:
            files.extend([f.strip() for f in item.split(",") if f.strip()])

        steps = [s.strip() for s in args.steps.split(";") if s.strip()] if args.steps else None
        brief_path = create_brief(args.topic, args.goal, files, steps)

    rc = run_devin_runner_auto(brief_path, wait=args.wait, dry_run=args.dry_run, force=args.force,
                                wait_slot=getattr(args, "wait_slot", 0.0))
    if rc == 0 and not args.dry_run:
        if getattr(args, "watch", False):
            print(f"\n[SUPERVISOR WATCH] Engaging Antigravity Devin Supervisor for '{brief_path.stem}'...")
            cmd_watch = [sys.executable, "-B", str(DEVIN_SUPERVISOR), "watch", brief_path.stem]
            return _run_detached_stdio(cmd_watch, SUPERVISION_MAX_SECONDS + 120)
        else:
            # Record fleet state immediately after submission.
            print("\n[SUPERVISOR MANAGEMENT] Running immediate fleet management pass...")
            _run_detached_stdio([sys.executable, "-B", str(DEVIN_SUPERVISOR), "manage"], QUERY_TIMEOUT_SEC)

    return rc


def cmd_status(args: argparse.Namespace) -> int:
    cmd = [sys.executable, "-B", str(DEVIN_RUNNER), "status"]
    if getattr(args, "json", False):
        cmd.append("--json")
    rc = _run_detached_stdio(cmd, QUERY_TIMEOUT_SEC)
    if not getattr(args, "json", False) and getattr(args, "atif", False):
        print("\n--- Devin ATIF Trajectory Pulse ---")
        cmd_atif = [sys.executable, "-B", str(ATIF_TELEMETRY), "pulse", "--hours", "12"]
        _run_detached_stdio(cmd_atif, QUERY_TIMEOUT_SEC)
    return rc


def cmd_pulse(args: argparse.Namespace) -> int:
    cmd = [sys.executable, "-B", str(ATIF_TELEMETRY), "pulse", "--hours", str(args.hours)]
    if getattr(args, "json", False):
        cmd.append("--json")
    return _run_detached_stdio(cmd, QUERY_TIMEOUT_SEC)


def cmd_inspect(args: argparse.Namespace) -> int:
    cmd = [sys.executable, "-B", str(ATIF_TELEMETRY), "inspect", args.target]
    return _run_detached_stdio(cmd, QUERY_TIMEOUT_SEC)


def cmd_monitor(args: argparse.Namespace) -> int:
    cmd = [sys.executable, "-B", str(DEVIN_RUNNER), "monitor", args.target]
    return _run_detached_stdio(cmd, WAIT_TIMEOUT_SEC)


def cmd_reap(args: argparse.Namespace) -> int:
    cmd = [sys.executable, "-B", str(DEVIN_RUNNER), "reap"]
    if getattr(args, "force", False):
        cmd.append("--force")
    return _run_detached_stdio(cmd, QUERY_TIMEOUT_SEC)


def _supervision_state(job: Path) -> dict:
    try:
        return json.loads((job / "state.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"jobId": job.name, "state": "INITIALIZING"}


def _checkpoint(job: Path, state: dict, status: str, **fields) -> dict:
    state = dict(state, **fields, state=status, updatedAt=dt.datetime.now(dt.timezone.utc).isoformat())
    tmp = job / f"state.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(state), encoding="utf-8")
    try:
        tmp.replace(job / "state.json")
    except PermissionError:
        # A Windows reader may still hold the old snapshot open.
        time.sleep(.05)
        tmp.replace(job / "state.json")
    return state


@contextmanager
def _supervision_lock(job: Path):
    # The operating system releases the lock if the supervising process exits.
    with (job / "supervisor.lock").open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (PermissionError, BlockingIOError):
            yield False
        else:
            yield True


def _router(job: Path, *argv: str) -> tuple[int, dict]:
    script = os.environ.get("AWX_AGY_ROUTE_SCRIPT", str(ROUTER))
    env = dict(os.environ, AWX_AUTO_ROUTE_STATE=str(job / "router"), AWX_AUTO_ROUTE_REPO=str(REPO_ROOT),
               PYTHONIOENCODING="utf-8")
    try:
        child = subprocess.run([sys.executable, "-B", script, *argv], cwd=REPO_ROOT, env=env,
                               capture_output=True, timeout=240, check=False)
        result = json.loads(child.stdout)
        if isinstance(result, dict):
            return child.returncode, result
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return 6, {}  # Never expose dispatcher stdout/stderr or retry an uncertain send.


def _launch_supervisor(job: Path, state: dict, seconds: int) -> tuple[int, dict]:
    flags = ({"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
             if os.name == "nt" else {"start_new_session": True})
    try:
        child = subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "route-supervision",
                                  "_worker", job.name, "--seconds", str(seconds)],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 close_fds=True, **flags)
    except OSError:
        return 7, dict(state, supervisorLaunch="NOT_STARTED")
    return 0, dict(state, supervisorLaunch="REQUESTED", requestedPid=child.pid)


def _start_supervision(root: Path, args: argparse.Namespace) -> tuple[int, dict]:
    if bool(args.allow) != (args.access == "edit"):
        return 2, {"state": "INVALID_SCOPE", "reason": "edit requires explicit --allow; read-only permits none"}
    try:
        targets = {(REPO_ROOT / path).resolve() for path in args.allow}
        if len(targets) > 12 or any(target.is_dir() for target in targets):
            return 2, {"state": "INVALID_FILE_SCOPE"}
        paths = sorted(target.relative_to(REPO_ROOT).as_posix() for target in targets)
        source = Path(args.brief).resolve(strict=True)
        if (source.suffix.lower() not in (".md", ".txt") or source.stat().st_size > 60000
                or any(part.lower().startswith((".env", ".secrets")) for part in source.parts)):
            return 2, {"state": "INVALID_BRIEF_OR_PATH"}
        brief = source.read_text(encoding="utf-8-sig").rstrip()
    except (OSError, ValueError):
        return 2, {"state": "INVALID_BRIEF_OR_PATH"}
    if "." in paths or not any(line.strip().lower().startswith("acceptance:") and line.split(":", 1)[1].strip()
                               for line in brief.splitlines()):
        return 2, {"state": "MISSING_ACCEPTANCE_OR_FILE_SCOPE"}
    identity = json.dumps([args.lane, args.access, paths, brief]).encode("utf-8")
    job = root / hashlib.sha256(identity).hexdigest()[:24]
    try:
        job.mkdir(parents=True)
    except FileExistsError:
        if job.resolve() != job or not job.is_dir():
            return 2, {"state": "INVALID_JOB_PATH"}
    with _supervision_lock(job) as locked:
        saved = _supervision_state(job)
        if not locked:
            return (0 if saved.get("routeId") else 7), saved
        if saved["state"] != "INITIALIZING":
            return (0 if saved.get("routeId") else 7), saved
        if (job / "router" / "ledger.json").exists():
            return 7, _checkpoint(job, saved, "DELIVERY_UNKNOWN")
        code, state = _submit_supervision(job, args, paths, brief)
    return (code, state) if code else _launch_supervisor(job, state, args.seconds)


def _submit_supervision(job: Path, args: argparse.Namespace, paths: list[str], brief: str) -> tuple[int, dict]:
    (job / "router").mkdir(exist_ok=True)
    snapshot = job / "brief.md"
    snapshot.write_text(f"{brief.rstrip()}\n\nAntigravity supervision ID: {job.name}\n", encoding="utf-8")
    # The router's scoped handoff prevents paths mentioned in the brief from becoming write authority.
    handoff = job / "scope.json"
    handoff.write_text(json.dumps({"schemaVersion": 1, "scopeId": job.name, "laneId": args.lane,
                                   "role": "Antigravity delegated lane", "assignment": "Apply the scoped brief.",
                                   "summary": "", "files": paths}), encoding="utf-8")
    state = _checkpoint(job, {"jobId": job.name, "lane": args.lane, "access": args.access}, "SUBMITTING")
    allowed = [arg for path in paths for arg in ("--allow", path)]
    code, result = _router(job, "route", "--text-file", str(snapshot), "--lane", args.lane,
                           "--access", args.access, "--handoff-file", str(handoff), *allowed)
    rid = result.get("route_id")
    if (code or result.get("ok") is not True or result.get("dispatched") is not True
            or not isinstance(rid, str) or not ROUTE_ID.fullmatch(rid)):
        status = "ADMISSION_HOLD" if code == 4 else "DELIVERY_UNKNOWN"
        return 7, _checkpoint(job, state, status, routerExit=code)
    return 0, _checkpoint(job, state, "WATCH_PENDING", routeId=rid)


def _watch_supervision(job: Path, seconds: int) -> int:
    deadline = time.monotonic() + seconds
    with _supervision_lock(job) as locked:
        if not locked:
            return 0
        state = _supervision_state(job)
        rid = state.get("routeId")
        if not rid or state["state"] not in WATCHABLE:
            return 7
        while True:
            state = _checkpoint(job, state, "POLLING", supervisorPid=os.getpid())
            code, out = _router(job, "status", rid)
            if (code or out.get("ok") is not True or out.get("route_id") != rid
                    or (out.get("final") and out.get("phase") != "END")):
                _checkpoint(job, state, "POLL_UNCONFIRMED")
                return 7
            phase, final, status = out.get("phase"), out.get("final"), out.get("state")
            state = dict(state, phase=phase, routerFinal=final, routerState=status)
            if phase == "END":
                outcome = _route_outcome(status, final)
                _checkpoint(job, state, outcome)
                return 0 if outcome == "REVIEW_REQUIRED" else 7
            if status == "AWAITING_APPROVAL":
                _checkpoint(job, state, status)
                return 7
            if phase == "ESCALATE_PENDING" and state.get("access") == "edit":
                # The router does not persist the verify-only flag through capacity HOLD.
                _checkpoint(job, state, "FOLLOWUP_SCOPE_UNCONFIRMED")
                return 7
            left = deadline - time.monotonic()
            if left <= 0:
                _checkpoint(job, state, "BUDGET")
                return 8
            state = _checkpoint(job, state, "RUNNING")
            time.sleep(min(left, max(1, min(20, seconds // 10))))


def _resume_supervision(job: Path, seconds: int) -> tuple[int, dict]:
    with _supervision_lock(job) as locked:
        state = _supervision_state(job)
        if not locked:
            active = state["state"] in ("SUBMITTING", "WATCH_PENDING", "RUNNING", "POLLING")
            return (0 if active else 7), dict(state, supervisorLaunch="ALREADY_MONITORED" if active else "BUSY")
        if state["state"] in ("SUBMITTING", "DELIVERY_UNKNOWN", "POLLING", "POLL_UNCONFIRMED"):
            state = _reconcile_supervision(job, state)
        if not state.get("routeId") or state["state"] not in WATCHABLE:
            return 7, state
    return _launch_supervisor(job, state, seconds)


def _reconcile_supervision(job: Path, state: dict) -> dict:
    # Router status without an ID is read-only; it cannot launch a second verifier.
    code, out = _router(job, "status")
    recent = out.get("recent", [])
    if (code or out.get("ok") is not True or not isinstance(recent, list)
            or len(recent) != 1 or not isinstance(recent[0], dict)):
        return state
    record = recent[0]
    rid, phase, final = record.get("id"), record.get("phase"), record.get("final")
    if not isinstance(rid, str) or not ROUTE_ID.fullmatch(rid) or state.get("routeId", rid) != rid:
        return state
    if phase == "END":
        outcome = _route_outcome(record.get("state"), final)
        return _checkpoint(job, state, outcome, routeId=rid, phase=phase, routerFinal=final)
    if phase == "ESCALATE_PENDING" and state.get("access") == "edit":
        return _checkpoint(job, state, "FOLLOWUP_SCOPE_UNCONFIRMED", routeId=rid, phase=phase)
    # An interrupted DEVIN poll might already have dispatched a verifier without recording it.
    # Only a durable transition to CODEX makes retrying that poll safe.
    if phase in ROUTE_ACTIVE and (not state.get("routeId") or phase == "CODEX"):
        return _checkpoint(job, state, "WATCH_PENDING", routeId=rid, phase=phase)
    return state


def _route_outcome(status: str | None, final: str | None) -> str:
    if final == "PASS" and status == "DONE":
        return "REVIEW_REQUIRED"
    if final == "BLOCKED" and status == "BLOCKED_AUTH":
        return "BLOCKED_AUTH"
    return final if final in ("PARTIAL", "BLOCKED", "FAIL", "ERROR", "CANCELLED", "UNCONFIRMED") else "ROUTE_UNVERIFIED"


def _supervision_seconds(value: str) -> int:
    seconds = int(value)
    if not 1 <= seconds <= SUPERVISION_MAX_SECONDS:
        raise argparse.ArgumentTypeError(f"supervision budget must be 1–{SUPERVISION_MAX_SECONDS} seconds")
    return seconds


def _cmd_route_supervision(args: argparse.Namespace) -> int:
    if args.route_action != "status" and os.environ.get("AWX_AGY_WORKER_ORIGIN") == "devin":
        print(json.dumps({"state": "BLOCKED", "reason": "nested-antigravity-worker"}))
        return 2
    root = Path(os.environ.get("AWX_AGY_SUPERVISION_ROOT", str(SUPERVISION_ROOT))).resolve()
    if args.route_action == "start":
        code, out = _start_supervision(root, args)
    else:
        job = root / args.job
        if not re.fullmatch(r"[a-f0-9]{24}", args.job) or job.resolve().parent != root or not job.is_dir():
            code, out = 2, {"state": "UNKNOWN_JOB"}
        elif args.route_action == "_worker":
            return _watch_supervision(job, args.seconds)
        elif args.route_action == "resume":
            code, out = _resume_supervision(job, args.seconds)
        else:
            code, out = 0, _supervision_state(job)
    print(json.dumps(out))
    return code


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Antigravity to Devin One-Shot Dispatch Helper")
    subparsers = parser.add_subparsers(dest="action", required=True)

    # launch
    p_launch = subparsers.add_parser("launch", help="Create brief (optional) and dispatch to Devin CLI")
    p_launch.add_argument("--brief", help="Existing brief path or name in Downloads")
    p_launch.add_argument("--topic", help="Task topic name (e.g. lens-sync, search-fix)")
    p_launch.add_argument("--goal", help="One-line goal description")
    p_launch.add_argument("--files", nargs="*", help="List of allowed files to modify (comma-separated or multiple)")
    p_launch.add_argument("--steps", help="Semicolon-separated custom steps (optional)")
    p_launch.add_argument("--wait", action="store_true", help="Wait for Devin run completion instead of async background")
    p_launch.add_argument("--watch", action="store_true", help="Actively supervise Devin run live until completion via Supervisor")
    p_launch.add_argument("--dry-run", action="store_true", help="Perform preflight and admission check without spawning Devin")
    p_launch.add_argument("--force", action="store_true", help="Bypass non-blocking preflight warnings")
    p_launch.add_argument("--wait-slot", type=float, default=0.0,
                          help="Seconds to wait (exp backoff) for free capacity/singleton instead of failing on conflict")

    # status
    p_status = subparsers.add_parser("status", help="Check active Devin fleet and capacity status")
    p_status.add_argument("--json", action="store_true", help="Output JSON")
    p_status.add_argument("--atif", action="store_true", help="Include ATIF trajectory fleet pulse")

    # pulse
    p_pulse = subparsers.add_parser("pulse", help="Devin fleet ATIF trajectory pulse (steps, tools, cache%%, stall)")
    p_pulse.add_argument("--hours", type=int, default=24, help="Lookback window in hours (default: 24)")
    p_pulse.add_argument("--json", action="store_true", help="Output JSON")

    # inspect
    p_inspect = subparsers.add_parser("inspect", help="Deep inspection of Devin ATIF trajectory by session_id or run")
    p_inspect.add_argument("target", help="Session ID, run directory name, or keyword")

    # monitor
    p_monitor = subparsers.add_parser("monitor", help="Monitor a Devin run by RunDir ID or keyword")
    p_monitor.add_argument("target", help="Run directory name, hash, or keyword")

    # reap
    p_reap = subparsers.add_parser("reap", help="Reap dead / stale Devin locks")
    p_reap.add_argument("--force", action="store_true", help="Archive dead locks immediately")

    # supervisor
    p_sup = subparsers.add_parser("supervisor", help="Antigravity Devin Autonomous Circumstance Supervisor")
    p_sup.add_argument("subaction", nargs="?", default="pulse", choices=["pulse", "manage", "watch", "unblock", "reap", "daemon"],
                       help="Supervisor subaction (default: pulse)")
    p_sup.add_argument("target", nargs="?", help="Target run directory, keyword, or PID for watch/inspect")
    p_sup.add_argument("--json", action="store_true", help="Output JSON (for pulse)")

    route = subparsers.add_parser("route-supervision", help="Keep one Antigravity route moving across chat turns")
    actions = route.add_subparsers(dest="route_action", required=True)
    start = actions.add_parser("start", help="Submit a scoped brief once and supervise its accepted route")
    start.add_argument("--brief", required=True)
    start.add_argument("--lane", required=True, choices=("devin", "codex"))
    start.add_argument("--access", required=True, choices=("edit", "read-only"))
    start.add_argument("--allow", action="append", default=[])
    for action in ("status", "resume", "_worker"):
        child = actions.add_parser(action)
        child.add_argument("job")
        if action != "status":
            child.add_argument("--seconds", type=_supervision_seconds, default=SUPERVISION_MAX_SECONDS)
    start.add_argument("--seconds", type=_supervision_seconds, default=SUPERVISION_MAX_SECONDS)

    args = parser.parse_args(argv)
    if args.action == "launch":
        return cmd_launch(args)
    elif args.action == "status":
        return cmd_status(args)
    elif args.action == "pulse":
        return cmd_pulse(args)
    elif args.action == "inspect":
        return cmd_inspect(args)
    elif args.action == "monitor":
        return cmd_monitor(args)
    elif args.action == "reap":
        return cmd_reap(args)
    elif args.action == "route-supervision":
        return _cmd_route_supervision(args)
    elif args.action == "supervisor":
        cmd = [sys.executable, "-B", str(DEVIN_SUPERVISOR), args.subaction]
        if getattr(args, "target", None):
            cmd.append(args.target)
        if getattr(args, "json", False):
            cmd.append("--json")
        timeout = None if args.subaction == "daemon" else SUPERVISION_MAX_SECONDS + 120
        return _run_detached_stdio(cmd, timeout)
    return 1


if __name__ == "__main__":
    sys.exit(main())
