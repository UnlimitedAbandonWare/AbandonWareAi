"""DOT bounded-autonomy 회복·승인 상태 분류기 (t337u-09, helper lane).

`t337u-01` 코어(CLI tick 프로토콜)가 소비하는 순수 stdlib 분류 모듈.
공개 API는 `classify_recovery(run, processes, now) -> dict` 하나다.

모듈은 절대 프로세스를 죽이거나 재개하지 않는다 — 반환 dict의
`action`/`reason`/`audit`만 보고하고, 실제 stop/resume 은 호출자가
기존 승인 경로(`run_verified_command.py` stop action, 디스패처 런처,
정상 가시 승인 surface)로 수행한다. 임포트 부작용 없음, 파일/네트워크/
표준입출력 접근 없음, 전역 상태 없음 — 입력의 순수 함수다.

레코드 어휘는 기존 근거와 맞춘다:
- `run_verified_command.py` run.json: runId/pid/status(running|passed|
  failed|stopped|interrupted|launch_failed)/startedAt/endedAt/exitCode/
  launchObservation/processExit/ownerRun/failures/interruptionReason/
  stopAttempt; 관찰값 still_running/process_state_unknown/
  orphaned_unconfirmed/finalized/stop_unconfirmed.
- `devin_dispatch.ps1` state.runs: runId/pid/startedAt/runDir/failures/
  verdict; "exit 0 alone is not DONE" + pid 재사용(StartTime > startedAt).
- t336u-10 분류: 'rejected' 라벨은 답변 증거 없으면 missing_interactive_ui
  이지 real user denial 이 아니다.
"""
from datetime import datetime, timezone
import hashlib
import math
import re

SCHEMA_VERSION = "awx.dot-autonomy-recovery.v1"

# --- 튜닝 상수 (모두 호출측 run 필드로 덮어쓸 수 있는 기본값) ---
DEFAULT_HEARTBEAT_STALE_SEC = 300.0   # 하트비트 이 시간 초과면 STALLED
DEFAULT_PID_TOLERANCE_SEC = 15.0      # launch 관측 시각 허용 오차
DEFAULT_MAX_RECOVERY_ATTEMPTS = 1     # 'other' 분류의 bounded 재시도 상한
MAX_PROGRESS_OBSERVATIONS = 3       # 최초 관측 + 새 근거 없는 연속 비교 두 번

# --- verdict / action 어휘 ---
VERDICTS = frozenset({
    "INVALID", "FOREIGN",
    "DONE", "EXITED_UNVERIFIED", "PARTIAL",
    "DENIED_FINAL", "STOP_NO_RETRY", "EXPIRED", "RETRY_EXHAUSTED",
    "NEEDS_UI",
    "TRANSPORT_UNKNOWN", "ALIVE", "STALLED", "ORPHANED",
    "FAILED_RETRYABLE",
})
ACTIONS = frozenset({
    "none", "observe", "resume", "needs_ui",
    "collect_evidence", "stop_review", "finalize",
})
TERMINAL_VERDICTS = frozenset({
    "INVALID", "FOREIGN", "DONE", "DENIED_FINAL", "STOP_NO_RETRY",
    "EXPIRED", "RETRY_EXHAUSTED",
})

# --- 마커 테이블 (모두 소문자 비교) ---
# 실 사용자 명시 거부 — FINAL, 어떤 방법/경로로도 재시도 없음
_DENIAL_MARKERS = frozenset({
    "user_denied", "user_denial", "denied_explicit", "denied_final",
    "explicit_denial",
})
# 답변 없는 프롬프트 기록 — 거절이 아니라 UI 부재 (t336u-10 규칙)
_AMBIGUOUS_REJECT_MARKERS = frozenset({
    "rejected", "tool_rejected", "rejected_by_user", "exec_rejected",
    "prompt_unanswered", "denied", "deny_rule", "policy_denied",
})
# rate/auth — 절대 재시도 금지
_STOP_MARKERS = frozenset({
    "rate_limit", "ratelimit", "rate-limited", "rate_limited",
    "unauthorized", "forbidden", "auth_failed", "key_invalid",
    "key_invalid_or_expired", "plan_gate", "forbidden_region_or_ip",
    "stopped_by_request", "stop_unconfirmed", "command_interrupted",
    "stopped", "interrupted",
})
_STOP_STATUSES = frozenset({"stopped", "interrupted"})
_EXPIRE_MARKERS = frozenset({
    "timeout", "timebox", "timed_out", "expired", "deadline_exceeded",
    "deadline", "lease_expired",
})
_UI_STATUSES = frozenset({
    "awaiting_approval", "awaiting_user", "needs_approval", "ask",
    "blocked", "approval_required", "waiting_ui", "hold",
})
_UI_MARKERS = frozenset({
    "missing_interactive_ui", "noninteractive", "no_ui", "needs_ui",
    "approval_needed",
})
_PARTIAL_TEST_STATES = frozenset({
    "partial", "unknown", "missing", "partial_summary",
    "unconfirmed", "unconfirmed_test_summary",
})
_TRANSPORT_UNKNOWN_MARKERS = frozenset({
    "transport_unknown", "process_state_unknown",
})
# 잡 집계에서 보조 프로세스로 분류되는 role/kind — node wrapper/ACP 자식은
# 별개 Devin/Codex 잡으로 세지 않는다
_AUX_ROLES = frozenset({
    "node-wrapper", "wrapper", "acp", "acp-child", "child",
    "descendant", "helper-child", "aux",
})
_DONE_STATUSES = frozenset({"passed"})
_DONE_VERDICTS = frozenset({"done"})
_RESUMABLE_STATUSES = frozenset({"failed", "launch_failed"})

_FIELD_HEARTBEAT = (
    "lastHeartbeatAt", "heartbeatAt", "lastToolActivityAt",
    "lastToolAt", "toolHeartbeatAt",
)
_FIELD_DEADLINE = (
    "expiresAt", "deadlineAt", "stopAt", "expires", "deadline",
)
_FIELD_TIMEOUT_SEC = (
    "runTimeoutSeconds", "runTimeoutSec", "timeboxSec", "timeoutSec",
)
_FIELD_CREATED = ("createdAt", "startTime", "creationTime", "createTime")
_FIELD_PROC_PATH = ("path", "imagePath", "image", "exe", "exePath", "name")
_FIELD_EXPECTED_PATH = (
    "processPath", "imagePath", "image", "exe", "exePath",
)

_AUTH_CODES = frozenset({401, 403, 429})


def _iso(ts):
    # epoch -> ISO-8601 UTC (audit 표기용)
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _coerce_time(value):
    """다양한 표기를 epoch 초로 정규화. 해석 불가면 None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc).timestamp()
        return value.timestamp()
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            pass
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    return None


def _markers(run):
    """분류에 쓰이는 문자열 신호를 한 곳에 모은다 (소문자)."""
    found = set()

    def add(value):
        if isinstance(value, str):
            token = value.strip().lower()
            if token:
                found.add(token)

    for key in ("status", "verdict", "errorClass", "lastErrorClass",
                "interruptionReason", "transport", "transportState",
                "phase", "outcome"):
        add(run.get(key))
    for key in ("failures", "markers", "reasonCodes", "flags"):
        value = run.get(key)
        if isinstance(value, str):
            add(value)
        elif isinstance(value, (list, tuple)):
            for item in value:
                add(item)
    last_error = run.get("lastError")
    if isinstance(last_error, dict):
        for key in ("class", "errorClass", "reason", "code"):
            add(last_error.get(key))
        status = last_error.get("httpStatus") or last_error.get("status")
        if isinstance(status, int):
            found.add("http_%d" % status)
    return found


def _http_statuses(run):
    """401/403/429 판정용 HTTP 상태 후보를 모은다."""
    codes = set()
    for key in ("httpStatus", "lastHttpStatus"):
        value = run.get(key)
        if isinstance(value, int):
            codes.add(value)
    last_error = run.get("lastError")
    if isinstance(last_error, dict):
        for key in ("httpStatus", "status"):
            value = last_error.get(key)
            if isinstance(value, int):
                codes.add(value)
    for token in _markers(run):
        match = re.fullmatch(r"(?:http_|status_|error_|code_)?(401|403|429)", token)
        if match:
            codes.add(int(match.group(1)))
    return codes


def _deadline_epoch(run, start):
    """run 레코드의 절대 마감 시각. 없으면 startedAt+runTimeoutSeconds."""
    for key in _FIELD_DEADLINE:
        epoch = _coerce_time(run.get(key))
        if epoch is not None:
            return epoch
    for key in _FIELD_TIMEOUT_SEC:
        limit = run.get(key)
        if isinstance(limit, (int, float)) and not isinstance(limit, bool) \
                and limit > 0 and start is not None:
            return start + float(limit)
    return None


def _heartbeat_epoch(run):
    for key in _FIELD_HEARTBEAT:
        epoch = _coerce_time(run.get(key))
        if epoch is not None:
            return epoch
    nested = run.get("heartbeat")
    if isinstance(nested, dict):
        for key in ("at", "lastAt", "observedAt"):
            epoch = _coerce_time(nested.get(key))
            if epoch is not None:
                return epoch
    return None


def _retry_state(run):
    """복구 시도 예산. 기본 max=1 (one bounded retry)."""
    attempts = run.get("recoveryAttempts")
    maximum = run.get("maxRecoveryAttempts")
    for key in ("retry", "recovery", "resume"):
        block = run.get(key)
        if isinstance(block, dict):
            if attempts is None:
                attempts = block.get("count", block.get("attempts"))
            if maximum is None:
                maximum = block.get("max", block.get("maxAttempts"))
    if not isinstance(attempts, int) or isinstance(attempts, bool) or attempts < 0:
        attempts = 0
    if not isinstance(maximum, int) or isinstance(maximum, bool) or maximum < 0:
        maximum = DEFAULT_MAX_RECOVERY_ATTEMPTS
    return {"count": attempts, "max": maximum, "allowed": attempts < maximum}


def _claim(run):
    """회복 클레임 소유권 — foreign 소유 작업에는 절대 액션을 내지 않는다."""
    owner = run.get("owner") or run.get("ownerAgent") or run.get("claimedOwner")
    claimant = (run.get("claimedBy") or run.get("claimer")
                or run.get("recoveryClaimant"))
    foreign = bool(run.get("foreign")) or bool(
        claimant and owner and claimant != owner)
    claimable = bool(owner) and not foreign
    return {"owner": owner, "claimant": claimant, "foreign": foreign,
            "claimable": claimable,
            "claimableReason": (None if claimable else
                                ("foreign_run" if foreign else "owner_unrecorded"))}


def _norm_processes(processes):
    """list/dict/None -> (표준 list|None, 해석가능 여부).

    None 이거나 해석 불가 타입이면 transport 미확인 — 죽음으로 취급하지 않는다.
    dict 형태는 {pid: record} 또는 {"items": [...]} 를 허용한다.
    """
    if processes is None:
        return None, False
    rows = []
    if isinstance(processes, dict):
        items = processes.get("items")
        if isinstance(items, list):
            iterable = items
        elif "pid" in processes:
            iterable = [processes]
        else:
            iterable = []
            for key, value in processes.items():
                if isinstance(value, dict):
                    row = dict(value)
                    row.setdefault("pid", key)
                    iterable.append(row)
    elif isinstance(processes, (list, tuple)):
        iterable = processes
    else:
        return None, False
    for entry in iterable:
        if not isinstance(entry, dict):
            continue
        row = dict(entry)
        pid = row.get("pid")
        if isinstance(pid, bool):
            continue
        if not isinstance(pid, int):
            try:
                pid = int(pid)
            except (TypeError, ValueError):
                continue
        row["pid"] = pid
        rows.append(row)
    return rows, True


def _expected_image(run):
    for key in _FIELD_EXPECTED_PATH:
        value = run.get(key)
        if isinstance(value, str) and value.strip():
            return value
    argv = run.get("commandArgv")
    if isinstance(argv, (list, tuple)) and argv and isinstance(argv[0], str):
        return argv[0]
    return None


def _basename(path):
    return re.split(r"[\\/]", str(path).strip())[-1].lower()


def _proc_identity(run, proc, anchor):
    """기록된 프로세스와 라이브 프로세스의 동일성 판정.

    동일성 = pid + 생성시각 + 이미지 경로 + runId. pid 는 재사용되므로
    생성시각이 anchor+오차 이후면 재사용 pid로 본다. 이미지 비교는 양쪽 값이
    모두 있을 때만 한다 — 없으면 pathUnverified 로 표기하고 판정하지 않는다.
    """
    out = {"identity": "match", "pathUnverified": False, "reasons": []}
    created = None
    for key in _FIELD_CREATED:
        created = _coerce_time(proc.get(key))
        if created is not None:
            break
    if created is None:
        out["reasons"].append("creation_unrecorded")
    tol = run.get("pidIdentityToleranceSec")
    if not isinstance(tol, (int, float)) or isinstance(tol, bool) or tol < 0:
        tol = DEFAULT_PID_TOLERANCE_SEC
    if created is not None and anchor is not None and created > anchor + tol:
        out["identity"] = "reused"
        out["reasons"].append("created_after_launch")
    proc_run = proc.get("runId")
    if proc_run is not None and run.get("runId") and proc_run != run["runId"]:
        out["identity"] = "reused"
        out["reasons"].append("runId_mismatch")
    expected = _expected_image(run)
    observed = None
    for key in _FIELD_PROC_PATH:
        value = proc.get(key)
        if isinstance(value, str) and value.strip():
            observed = value
            break
    if expected and observed:
        if _basename(expected) != _basename(observed):
            out["identity"] = "reused"
            out["reasons"].append("image_mismatch")
    else:
        out["pathUnverified"] = True
    return out


def _surviving_children(rows, run):
    """레코드 pid 아래 매달린 자식/동일 runId 잔존 프로세스."""
    pid = run.get("pid")
    run_id = run.get("runId")
    found = set()
    for row in rows or []:
        if row.get("pid") == pid:
            continue
        parent = row.get("parentPid", row.get("ppid"))
        if parent == pid or (run_id and row.get("runId") == run_id):
            found.add(row["pid"])
    return sorted(found)


def summarize_processes(processes):
    """라이브 프로세스 목록에서 실제 잡 수를 센다.

    runId 그룹 = 잡 1개 (wrapper + ACP 자식이 같은 runId 면 중복 아님).
    runId 없는 aux-role 엔트리는 잡이 아니다. 해석 불가 입력이면
    counted=False 로 미확인을 보존한다.
    """
    rows, ok = _norm_processes(processes)
    if not ok:
        return {"counted": False, "activeJobs": None, "auxProcesses": []}
    jobs = set()
    aux_pids = []
    for row in rows:
        role = str(row.get("role") or row.get("kind") or "").lower()
        is_aux = bool(row.get("aux")) or role in _AUX_ROLES
        if is_aux:
            aux_pids.append(row["pid"])
        run_id = row.get("runId")
        if run_id:
            jobs.add("run:%s" % run_id)
        elif not is_aux:
            jobs.add("pid:%s" % row["pid"])
    return {"counted": True, "activeJobs": len(jobs),
            "auxProcesses": sorted(set(aux_pids))}


def _progress_state(run, now, stale_after):
    """Compare explicit, valid observations independently of heartbeat.

    Optional caller contract: baselineFingerprint plus progressObservations
    containing observedAt, observationStatus='observed', baselineFingerprint,
    evidenceFingerprint. Fingerprints are SHA-256 hex; timestamps are strictly
    increasing and each comparison row must be fresh. Caller persists
    lastProgressCollectionFingerprint after a real
    evidence request; this pure classifier cannot acknowledge its own action.
    No worker/run ID enters that key, so changing workers cannot reset it.
    """
    result = {"status": "NOT_RUN", "noNewEvidenceStreak": 0,
              "reason": "progress_observations_not_supplied"}
    rows = run.get("progressObservations")
    if rows is None:
        return result
    result.update(status="UNKNOWN", reason="progress_observation_invalid")
    fingerprint = lambda value: isinstance(value, str) and bool(
        re.fullmatch(r"[0-9a-f]{64}", value))
    baseline = run.get("baselineFingerprint")
    if not isinstance(rows, list) or not rows or not fingerprint(baseline):
        return result
    previous_at, matching, changed_baseline = None, [], False
    for row in rows[-MAX_PROGRESS_OBSERVATIONS:]:
        if not isinstance(row, dict) or row.get("observationStatus") != "observed" \
                or not fingerprint(row.get("baselineFingerprint")) \
                or not fingerprint(row.get("evidenceFingerprint")):
            return result
        try:
            at = _coerce_time(row.get("observedAt"))
        except (ValueError, TypeError, OverflowError):
            return result
        if at is None or not math.isfinite(at) or at > now \
                or (previous_at is not None and at <= previous_at):
            return result
        if not math.isfinite(stale_after) or now - at > stale_after:
            result["reason"] = "progress_observation_stale"
            return result
        previous_at = at
        if row["baselineFingerprint"] != baseline:
            matching, changed_baseline = [], True
        else:
            matching.append(row["evidenceFingerprint"])
    if len(matching) < 2:
        result.update(status="BASELINE_CHANGED" if changed_baseline else "BASELINE",
                      reason="progress_baseline_revalidation" if changed_baseline
                      else "progress_baseline_only")
        return result
    streak = 0
    for previous in reversed(matching[:-1]):
        if previous != matching[-1]:
            break
        streak += 1
    result.update(status="NO_NEW_EVIDENCE" if streak else "NEW_EVIDENCE",
                  noNewEvidenceStreak=streak,
                  reason="progress_no_new_evidence" if streak else "evidence_changed")
    if streak >= MAX_PROGRESS_OBSERVATIONS - 1:
        key = hashlib.sha256((baseline + ":" + matching[-1]).encode("ascii")).hexdigest()
        result.update(collectionFingerprint=key, collectionRequested=(
            run.get("lastProgressCollectionFingerprint") == key))
    return result


def _progress_action(progress):
    """Request one observation or one evidence collection, never stop/resume."""
    if progress["status"] in {"UNKNOWN", "BASELINE", "BASELINE_CHANGED"}:
        return "observe", progress["reason"]
    if progress["noNewEvidenceStreak"] >= MAX_PROGRESS_OBSERVATIONS - 1:
        if progress.get("collectionRequested"):
            return "none", "progress_evidence_already_requested"
        return "collect_evidence", "progress_no_new_evidence"
    return "none", "alive_heartbeat_fresh"


def _decision(run, verdict, action, reason, *, now_epoch, processes_rows,
              extra=None):
    retry = _retry_state(run) if isinstance(run, dict) else {
        "count": 0, "max": DEFAULT_MAX_RECOVERY_ATTEMPTS, "allowed": False}
    terminal = verdict in TERMINAL_VERDICTS or bool(
        extra and extra.get("terminal"))
    prevent = verdict in {
        "INVALID", "FOREIGN", "DENIED_FINAL", "STOP_NO_RETRY",
        "EXPIRED", "RETRY_EXHAUSTED"} or bool(
            extra and extra.get("preventNewJobs"))
    jobs = summarize_processes(processes_rows) if processes_rows is not None \
        else {"counted": False, "activeJobs": None, "auxProcesses": []}
    never_replay = verdict in {
        "DENIED_FINAL", "STOP_NO_RETRY", "EXPIRED", "RETRY_EXHAUSTED",
        "FAILED_RETRYABLE", "ORPHANED"}
    decision = {
        "schemaVersion": SCHEMA_VERSION,
        "runId": run.get("runId") if isinstance(run, dict) else None,
        "verdict": verdict,
        "terminal": terminal,
        "action": action,
        "reason": reason,
        "preventNewJobs": prevent,
        "progress": {"status": "NOT_RUN", "noNewEvidenceStreak": 0},
        "retry": retry,
        "claim": _claim(run) if isinstance(run, dict) else {
            "owner": None, "claimant": None, "foreign": False,
            "claimable": False, "claimableReason": "invalid_run"},
        "jobs": jobs,
        "audit": {
            "evaluatedAt": _iso(now_epoch),
            "status": run.get("status") if isinstance(run, dict) else None,
            "pid": run.get("pid") if isinstance(run, dict) else None,
            "exitCode": run.get("exitCode") if isinstance(run, dict) else None,
            "evidence": [reason],
            "neverReplay": never_replay,
            "performedByModule": "classification_only_no_kill_no_resume",
        },
    }
    if extra:
        for key, value in extra.items():
            if key in ("terminal", "preventNewJobs"):
                continue
            decision[key] = value
    return decision


def classify_recovery(run, processes, now):
    """런의 회복·승인 상태를 분류해 결정 dict를 돌려준다.

    분류 순서 (위가 우선):
      0. INVALID    — 레코드 자체가 무효 (runId 없음 등)
      1. FOREIGN    — claimant != owner : 외국 작업 보존, 절대 액션 없음
      2. DENIED_FINAL — 명시 사용자 거부 : FINAL, 방법 변경 재시도 금지
      3. DONE       — 종결 + 완료 증거 (status passed / verdict DONE)
      4. STOP_NO_RETRY — 401/403/429·rate/auth·stopped/interrupted·stopAttempt
      5. EXPIRED    — interruptionReason timeout 또는 마감 경과 : 신규 잡 차단
      6. NEEDS_UI   — 승인 필요 + UI 부재 : 정상 가시 경로로만 재개
      7. PARTIAL / EXITED_UNVERIFIED — 부분 테스트·exit0 무증거
      8. FAILED_RETRYABLE / RETRY_EXHAUSTED — 'other' 분류 bounded 재시도
      9. 라이브 평가 — TRANSPORT_UNKNOWN / ALIVE / STALLED / ORPHANED
    """
    now_epoch = _coerce_time(now)
    if now_epoch is None:
        now_epoch = 0.0
        now_broken = True
    else:
        now_broken = False

    if not isinstance(run, dict) or not run.get("runId"):
        return _decision(run if isinstance(run, dict) else {}, "INVALID",
                         "none", "invalid_run_record", now_epoch=now_epoch,
                         processes_rows=None,
                         extra={"terminal": True, "preventNewJobs": True})

    rows, observed = _norm_processes(processes)
    start = _coerce_time(run.get("startedAt"))
    launch = run.get("launchObservation")
    anchor = None
    if isinstance(launch, dict):
        anchor = _coerce_time(launch.get("observedAt"))
    if anchor is None:
        anchor = start
    markers = _markers(run)

    def decide(verdict, action, reason, **kw):
        return _decision(run, verdict, action, reason, now_epoch=now_epoch,
                         processes_rows=rows, extra=kw)

    # 1. FOREIGN — 회복 클레임 소유권
    if _claim(run)["foreign"]:
        return decide("FOREIGN", "none", "foreign_run")

    # 2. DENIED_FINAL — 명시 거부 증거만 인정
    denied = bool(run.get("userDenied")) or bool(run.get("denialEvidence"))
    denial = run.get("denial")
    if isinstance(denial, dict) and denial.get("answered"):
        denied = True
    if denied or markers & _DENIAL_MARKERS:
        return decide("DENIED_FINAL", "finalize", "user_denied_final",
                      process=None)

    # 3. DONE — passed 또는 명시 DONE verdict 만 완료로 인정
    status = str(run.get("status") or "").lower()
    verdict_field = str(run.get("verdict") or "").lower()
    done = (status in _DONE_STATUSES or verdict_field in _DONE_VERDICTS
            or bool(run.get("doneEvidence")))
    if done:
        return decide("DONE", "none", "completed_with_evidence")

    # 3.5 timeout 중단은 stop 이 아니라 만료다 — stop 판정보다 먼저 본다
    if run.get("interruptionReason") in ("timeout", "timebox"):
        return decide("EXPIRED", "finalize", "timeout")

    # 4. STOP_NO_RETRY — 401/403/429·rate/auth·명시 stop 계열
    codes = _http_statuses(run) & _AUTH_CODES
    stop_markers = markers & _STOP_MARKERS
    if status in _STOP_STATUSES or run.get("stopAttempt") is not None:
        stop_markers = stop_markers | {"status_%s" % status}
    if codes or stop_markers:
        if codes:
            reason = "http_%d" % min(codes)
        else:
            reason = sorted(stop_markers)[0]
        return decide("STOP_NO_RETRY", "finalize", reason)

    # 5. EXPIRED — 마감 경과/timeout 은 신규 잡 차단
    deadline = _deadline_epoch(run, start)
    expire_reason = None
    if markers & _EXPIRE_MARKERS:
        expire_reason = sorted(markers & _EXPIRE_MARKERS)[0]
    elif deadline is not None and now_epoch >= deadline:
        expire_reason = "deadline_passed"
    if expire_reason:
        extra = {}
        pid = run.get("pid")
        if observed and isinstance(pid, int) and not isinstance(pid, bool):
            proc = next((r for r in rows if r["pid"] == pid), None)
            if proc is not None:
                ident = _proc_identity(run, proc, anchor)
                if ident["identity"] == "match":
                    extra["process"] = {
                        "pid": pid, "matched": True, "stillAlive": True,
                        "pathUnverified": ident["pathUnverified"]}
        return decide("EXPIRED", "finalize", expire_reason, **extra)

    # 6. NEEDS_UI — 승인 필요 + UI 부재 : 자동 승인 없는 정상 가시 재개
    if status in _UI_STATUSES or markers & _UI_MARKERS \
            or (markers & _AMBIGUOUS_REJECT_MARKERS):
        ui_missing = bool(markers & _UI_MARKERS) \
            or bool(markers & _AMBIGUOUS_REJECT_MARKERS) \
            or run.get("interactive") is False \
            or run.get("uiAvailable") is False
        reason = "missing_interactive_ui" if ui_missing else "awaiting_answer"
        return decide("NEEDS_UI", "needs_ui", reason)

    # 7. 부분 테스트 / exit0-무증거 (종결 계열)
    tests = run.get("testEvidence") or run.get("tests") or run.get("testCounts")
    partial = bool(run.get("partialTests"))
    if isinstance(tests, dict):
        partial = partial or str(tests.get("status") or "").lower() \
            in _PARTIAL_TEST_STATES
    expected = run.get("expectedSuites")
    observed_suites = run.get("observedSuites")
    if isinstance(expected, list) and isinstance(observed_suites, list) \
            and sorted(expected) != sorted(observed_suites):
        partial = True
    if partial:
        return decide("PARTIAL", "collect_evidence", "partial_test_evidence")
    if run.get("exitCode") == 0:
        return decide("EXITED_UNVERIFIED", "collect_evidence",
                      "exit_zero_without_done_evidence")

    # 8. 'other' 실패 분류 — 정확히 하나의 bounded 재시도만 허용
    if status in _RESUMABLE_STATUSES or (
            not isinstance(run.get("exitCode"), bool)
            and isinstance(run.get("exitCode"), int)
            and run["exitCode"] != 0):
        retry = _retry_state(run)
        if retry["allowed"]:
            return decide("FAILED_RETRYABLE", "resume", "other_retryable",
                          failureClass="other")
        return decide("RETRY_EXHAUSTED", "finalize", "retry_bound_reached",
                      failureClass="other")

    # 9. 라이브 평가 — transport 미확인은 절대 죽음이 아니다
    transport = str(run.get("transport") or run.get("transportState")
                    or "").strip().lower()
    if not observed or transport == "unknown" \
            or markers & _TRANSPORT_UNKNOWN_MARKERS \
            or run.get("pid") is None:
        reason = "transport_unknown"
        if run.get("pid") is None:
            reason = "pid_unrecorded"
        return decide("TRANSPORT_UNKNOWN", "observe", reason)

    pid = run["pid"]
    proc = next((r for r in rows if r["pid"] == pid), None)
    if proc is None:
        children = _surviving_children(rows, run)
        retry = _retry_state(run)
        extra = {"failureClass": "orphan"}
        if children:
            extra["survivingChildren"] = children
        if retry["allowed"]:
            return decide("ORPHANED", "resume", "process_gone",
                          process={"pid": pid, "matched": False,
                                   "stillAlive": False},
                          **extra)
        return decide("ORPHANED", "finalize", "process_gone",
                      process={"pid": pid, "matched": False,
                               "stillAlive": False},
                      terminal=True, preventNewJobs=True, **extra)

    ident = _proc_identity(run, proc, anchor)
    if ident["identity"] == "reused":
        # stale pid 재사용 — 라이브 프로세스는 이 run의 것이 아니다
        retry = _retry_state(run)
        proc_info = {"pid": pid, "matched": False, "stillAlive": False,
                     "pidReused": True,
                     "reasons": ident["reasons"],
                     "pathUnverified": ident["pathUnverified"]}
        if retry["allowed"]:
            return decide("ORPHANED", "resume", "pid_reused",
                          process=proc_info, failureClass="orphan")
        return decide("ORPHANED", "finalize", "pid_reused",
                      process=proc_info, terminal=True, preventNewJobs=True,
                      failureClass="orphan")

    # 동일 프로세스 확인 — 실제 툴 하트비트가 alive 와 별개로 판정된다
    hb = _heartbeat_epoch(run)
    stale_after = run.get("heartbeatStaleSec", run.get("staleAfterSec"))
    if not isinstance(stale_after, (int, float)) \
            or isinstance(stale_after, bool) or stale_after <= 0:
        stale_after = DEFAULT_HEARTBEAT_STALE_SEC
    proc_info = {"pid": pid, "matched": True, "stillAlive": True,
                 "pathUnverified": ident["pathUnverified"]}
    if hb is None:
        return decide("ALIVE", "none", "heartbeat_unobserved",
                      process=proc_info,
                      heartbeat={"observed": False,
                                 "staleAfterSec": stale_after})
    age = now_epoch - hb
    hb_info = {"observed": True, "ageSec": age,
               "staleAfterSec": stale_after}
    if age > stale_after:
        return decide("STALLED", "stop_review", "heartbeat_stale",
                      process=proc_info, heartbeat=hb_info)
    progress = _progress_state(run, now_epoch, stale_after)
    return decide("ALIVE", *_progress_action(progress),
                  process=proc_info, heartbeat=hb_info, progress=progress)
