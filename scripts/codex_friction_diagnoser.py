#!/usr/bin/env python3
"""Codex friction diagnoser (read-only).

Builds on scripts/codex_session_friction.py core metrics but tracks concrete
failing commands and error signatures, then maps each friction class to a
recommended fix prescription so the next session can avoid the same stumble.

Scans Codex rollout *.jsonl session logs and extracts:
  - failed CommandExecution items (status=failed / non-zero exit, stderr text)
  - OUTPUT_TRUNCATION markers inside tool outputs
  - failed McpToolCall items

Friction classes (brief taxonomy + observed extras):
  PERMISSION_DENIED, TIMEOUT, LEASE_CONFLICT, OUTPUT_TRUNCATION,
  ASSERTION_FAILED, SECRET_GUARD, ENCODING, USAGE_ERROR, SHELL_PARSE,
  IO_MISSING, EMPTY_RESULT, MCP_FAILURE, OTHER

Usage:
    python -B scripts/codex_friction_diagnoser.py
        [--sessions-dir PATH]   (default: ~/.codex/sessions)
        [--today]               (default: files dated today only)
        [--days N]              (last N calendar days incl. today)
        [--top N]               (max signatures/examples per class; default 10)
        [--samples N]           (evidence examples kept per signature; default 3)
        [--out-json PATH]
        [--out-md PATH]
        [--repo-root PATH]      (missing-script existence checks; default: .)
        [--pretty]

Never prints secret VALUES: samples pass through the same _redact masking as
codex_session_friction.
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_session_friction as csf  # noqa: E402  (shared metric base)

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, ValueError, OSError):
        pass

SCHEMA_VERSION = "awx.codex-friction-diagnosis.v1"

# --- friction classes --------------------------------------------------------
CLASSES = [
    "PERMISSION_DENIED", "TIMEOUT", "LEASE_CONFLICT", "OUTPUT_TRUNCATION",
    "ASSERTION_FAILED", "SECRET_GUARD", "GATE_BLOCKED", "ENCODING",
    "USAGE_ERROR", "SHELL_PARSE", "IO_MISSING", "EMPTY_RESULT",
    "MCP_FAILURE", "OTHER",
]

PERMISSION_RE = re.compile(
    r"access (?:is )?denied|permission[ -]?denied|permissionerror|os error 5\b"
    r"|unauthorizedaccess|access to the path|액세스가 거부", re.IGNORECASE)
LEASE_RE = re.compile(
    r"lease[- ]?conflict|source-lease-drift|index-lock|targetconflict"
    r"|dirty-overlap|owner-evidence-needed|agent_scope_lease|lease expired"
    r"|hold-scope|blocking.*lease|lease.*blocking", re.IGNORECASE)
TIMEOUT_RE = re.compile(
    r"timed? ?out|timeout|deadline exceeded|selector deadline"
    r"|no response .* (?:for|within)|elapsed .* limit", re.IGNORECASE)
TRUNCATION_RE = re.compile(
    rb"truncated output|original token count|truncated, original length"
    rb"|tokens truncated|chars truncated|output was truncated", re.IGNORECASE)
ASSERTION_RE = re.compile(
    r"assertion(?:failed)?error|assertion failed|junit.*fail|there were failing tests"
    r"|failures=\s*[1-9]|tests? (?:run|completed).*(?:failed|failures)"
    r"|verificationexitcode\"?\s*[:=]\s*[1-9]|expected\s*[:<].*but (?:was|got)"
    r"|FAILED$|pytest failed|gradle test.*fail|build failed.*test", re.IGNORECASE)
SECRET_GUARD_RE = re.compile(
    r"secret-pattern|firstBlockingRule.{0,40}secret|secret-scan|credential guard",
    re.IGNORECASE)
GATE_BLOCKED_RE = re.compile(
    r'"firstBlockingRule"|"holdScope"|"targetConflict"|"reason"\s*:\s*"[a-z][a-z0-9_\-]+"'
    r'|"status"\s*:\s*"(?:evidence_needed|hold|blocked)"|"ok"\s*:\s*false',
    re.IGNORECASE)
USAGE_ERROR_RE = re.compile(
    r"unrecognized argument|invalid choice|expected one argument"
    r"|missing required|unknown option|usage:", re.IGNORECASE)
SHELL_PARSE_RE = re.compile(
    r"ParserError|unexpected token|missing closing|tokenizererror"
    r"|구문 오류|expression or statement", re.IGNORECASE)
IO_MISSING_RE = re.compile(
    r"cannot find (?:the )?path|filenotfound|no such file|not found \(os error 2\)"
    r"|does not exist|경로를 찾을 수 없습니다|지정된 파일을 찾을 수 없습니다",
    re.IGNORECASE)
SEARCH_TOOL_RE = re.compile(
    r"\b(rg|findstr|Select-String|SelectString|grep)\b", re.IGNORECASE)

# --- recommended fix prescriptions (Korean, actionable) ----------------------
CLASS_FIXES = {
    "PERMISSION_DENIED": [
        "rg/findstr가 잠긴 디렉터리를 훑지 않도록 검색 범위를 repo 루트+명시 경로로 좁히고 `rg --glob '!data/**' --glob '!.awx-backups/**' --glob '!var/**'`처럼 거부가 관측된 하위 트리(data/, .awx-backups/, var/, docs/agent, .codex/, .pytest_cache/)는 제외 glob으로 뺀다.",
        "접근이 필요한 대상인지 먼저 분류한다. 권한 없는 경로는 후보에서 제외하고, 쓰기 전 `scripts/agent_scope_lease.py who`/`verify`로 소유권을 확인한다.",
        "다른 프로세스가 점유한 파일은 재시도하지 말고 점유 프로세스(PID)를 확인한 뒤 종료되거나 대상을 바꾼다.",
        "관리자 권한이 필요한 경로는 정책상 우회 금지다. 읽기 전용 대안(로그 집계, 허용 미러)로 진행하거나 사용자 승인 경로를 남긴다.",
    ],
    "TIMEOUT": [
        "장기 실행(빌드·테스트·서버 기동)은 완전 분리 실행(`Start-Process -RedirectStandardOutput/Error -WindowStyle Hidden`) 뒤 별도 명령으로 상태를 폴링한다. 기동과 헬스체크를 한 명령에 합치지 않는다(DEMO1-SPLIT-EXEC).",
        "재실행 전에 이전 프로세스 PID 생존 여부를 확인하고 좀비 프로세스를 정리한다. 같은 명령을 무조건 다시 돌리지 않는다.",
        "응답 없는 서비스는 포트/헬스 URL(`Invoke-WebRequest -TimeoutSec`)부터 확인하고 기동 로그의 첫 오류를 본다.",
        "예상 장기 작업은 진행 파일/로그 tail로 진척을 확인하는 체크포인트 루프를 쓰고, 무응답 대기 시간을 줄인다.",
    ],
    "LEASE_CONFLICT": [
        "쓰기 전 `__patch_drop__/source_edit_session.ps1 -Action status -TargetManifest <file>`로 `targetConflict.allowed`를 확인한다. false면 해당 파일만 HOLD로 두고 독립 범위를 계속한다.",
        "`scripts/agent_scope_lease.py who`로 현재 소유자를 확인한다. 남의 lease는 강제 해제하지 않고 채널에 인계 요청을 남긴다.",
        "lease 재획득 전 work_journal/preimage 해시로 기존 작업 산출물이 보존됐는지 확인하고, 바뀐 preimage면 병합 계획부터 세운다.",
        "같은 목표의 병렬 세션이 의심되면 `scripts/codex_parallel_preflight.py`로 중복 청구를 확인한 뒤 차선을 분리한다.",
    ],
    "OUTPUT_TRUNCATION": [
        "대량 출력은 통째로 읽지 않는다. `Select-Object -First/-Last`, `Select-String`, 패턴 필터로 필요 구간만 추출한다.",
        "파일은 offset/limit 또는 행 범위로 분할해서 읽는다(`read` 도구 offset·limit).",
        "검색은 `rg --max-count N`, `rg -l`(파일명만)로 먼저 좁힌 뒤 후보 파일만 상세 연다.",
        "빌드·테스트 출력은 로그 파일로 리다이렉트하고 tail 요약만 확인한다. `Test-Path scripts/vibe_test_sieve.py`로 존재를 확인했으면 `python -B scripts/vibe_test_sieve.py -- <cmd>`로 감싸 첫 오류 요약(≤40줄)만 받는다.",
    ],
    "ASSERTION_FAILED": [
        "실패한 테스트/빌드 출력에서 첫 오류 줄만 추출해 어설션 실패·컴파일 오류·검증 게이트 실패를 구분한다. assert를 완화하거나 지우지 않는다.",
        "실패 테스트를 focused 단독 재현으로 최소 케이스까지 좁힌 뒤 근본 원인을 수정한다.",
        "검증 게이트(preimage/hash/lease) 실패는 검사를 끄지 말고 입력 선행조건(바뀐 preimage, 만료 lease)을 해결한다.",
        "스위트 전체 재실행 대신 scoped 테스트만 돌리고, 실패 건수와 첫 실패 지점을 증거로 기록한다.",
    ],
    "SECRET_GUARD": [
        "secret-pattern hold는 우회 금지다. .env/.secrets/auth.json 등 비밀 파일 읽기 시도를 중단하고 다른 근거로 진행한다.",
        "로그·산출물·핸드오프에 비밀값이 섞이지 않도록 마스킹을 유지하고, 이미 노출됐으면 해당 출력을 폐기한다.",
        "비밀이 필요한 등록 작업은 대화로 값을 받지 않는 로컬 마스킹 입력 경로를 쓴다.",
    ],
    "GATE_BLOCKED": [
        "게이트 거절(reason/firstBlockingRule 코드)은 우회하지 않는다. reason 코드를 읽고 빠진 선행조건(증거·lease·인수)을 충족한 뒤 재시도한다.",
        "uaw_brief_gate/evidence_needed 류는 지시서 형식이나 필수 근거가 빠졌다는 뜻이다. brief 계약(대상 경로·검증 명령·Acceptance)을 대조해 보완한다.",
        "같은 gate 결과가 반복되면 reason을 기록하고 차단된 단계만 HOLD로 둔다. 독립 작업은 계속하고 채널에 reason을 전달한다.",
        "pc_codex_cap 등 자원 한도 reason은 레인 계획·quota(`codex_lane_quota.py status`)를 확인한 뒤 해당 실행만 보류한다.",
    ],
    "ENCODING": [
        "콘솔 깨짐(cp949/UnicodeDecodeError)은 `python -B`, `chcp 65001`, `PYTHONIOENCODING=utf-8`와 명시적 파일 인코딩으로 회피한다.",
        "파일 읽기/쓰기는 `-Encoding utf8`/`encoding='utf-8'`를 명시하고 BOM이 필요한 파일에만 BOM을 쓴다.",
        "혼합 인코딩 원본(세션 로그)은 `errors='replace'`로 읽어 파싱을 끊지 않는다.",
    ],
    "USAGE_ERROR": [
        "`--help` 추측 대신 실제 CLI 계약 문서/README에서 인수를 확인한 뒤 재실행한다.",
        "rulecheck 집중 검사는 `python -B scripts/rulecheck/run.py --files <변경 파일>`이다. `--staged`+`--worktree` 동시 지정은 exit 2 충돌, `--files`가 둘을 override한다.",
        "checkpoint_doctor.py는 `--run`/`--latest`/`--state`/`--check-launch`/`--request-contract` 중 정확히 하나의 액션 인수가 필수다. 없으면 usage만 출력하고 exit 2.",
        "인수 오류가 반복되면 같은 스크립트의 argparse/param() 정의를 직접 읽어 이름·타이포를 대조한다.",
        "인계받은 명령은 그대로 재실행하기 전에 현재 버전의 옵션 존재 여부를 확인한다.",
    ],
    "SHELL_PARSE": [
        "PowerShell에서 `&&`/`||`는 쓰지 않는다. `;`와 `if ($LASTEXITCODE -eq 0) { }`로 분리한다.",
        "따옴표가 중첩된 명령은 한 줄 `-Command` 대신 임시 스크립트 파일로 분리한다.",
        "명령 문자열 안에 리터럴 `$`/역따옴표가 있으면 이스케이프 규칙을 확인하고, 깨진 구문은 단순한 형태로 다시 작성한다.",
    ],
    "IO_MISSING": [
        "실행 전 `Test-Path -LiteralPath`로 대상 존재를 확인하고, 없으면 `rg --files`/`Get-ChildItem`로 실제 경로를 먼저 찾는다.",
        "demo-1 경로 고정값: 빌드 파일은 `build.gradle`이 아니라 `build.gradle.kts`(루트 + `app/build.gradle.kts`), 정본 소스는 repo 루트의 `main/java`·`main/resources`다(`src/main`, `app/src/main/java_clean`, `project/src`는 비활성).",
        "`rg: main\\... os error 2`처럼 상대경로 대상이 통째로 없으면 cwd가 repo 루트(`C:\\AbandonWare\\demo-1\\demo-1\\src`)인지 먼저 확인하고 `Set-Location`으로 고정한다.",
        "이동·삭제된 스크립트는 디스크의 scripts/* 색인으로 현재 이름을 대조한다. 추측 경로로 재시도하지 않는다.",
    ],
    "EMPTY_RESULT": [
        "rg/findstr의 exit 1은 '결과 없음'이지 오류가 아니다. 같은 패턴 재실행 대신 대상 파일 존재와 검색 범위를 먼저 확인한다.",
        "빈 결과가 반복되면 동의어·관련 식별자·색인 파일로 검색 전략을 바꾼다.",
        "빈 결과 자체가 정보인지 판정한다(대상 부재 확인). 그 경우 실패가 아니라 근거로 기록한다.",
    ],
    "MCP_FAILURE": [
        "MCP 도구 실패는 `mcp_list_tools`로 해당 서버의 실제 도구명과 입력 스키마를 다시 확인한 뒤 재호출한다. 인수를 추측하지 않는다.",
        "401/403/429는 재시도 금지 규칙이므로 다른 경로(로컬 실행·다른 서버)로 진행한다.",
        "서버 다운이면 로컬 대체 수단(파일 검색·직접 스크립트)으로 독립 범위를 계속하고 실패는 보고에 남긴다.",
    ],
    "OTHER": [
        "출력의 첫 비어 있지 않은 오류 줄을 추출해 위 분류 중 하나로 재분류한다. 원인 미상인 채 재실행하지 않는다.",
        "같은 실패가 같은 명령으로 반복되면 명령을 바꿔 원인을 분리한다(인수 하나씩 제거).",
        "분류가 불가능하면 세션·명령·오류 줄을 증거로 남기고 다음 독립 작업으로 넘어간다.",
    ],
}

# signature-specific extra hint: (regex on normalized blob, fix text)
SIGNATURE_HINTS = [
    (re.compile(r"os error 5|access is denied|액세스가 거부", re.IGNORECASE),
     "즉시 처방: 거부된 하위 트리(data/, .awx-backups/, var/, docs/agent, .pytest_cache/ 등)를 `rg --glob '!<dir>/**'`로 제외하고 repo 루트 기준 경로로 다시 검색한다."),
    (re.compile(r"rg.*build\.gradle(?!\.kts)", re.IGNORECASE),
     "즉시 처방: 이 repo에는 `build.gradle`이 없다. `build.gradle.kts`(루트)와 `app/build.gradle.kts`를 대상으로 다시 검색한다."),
    (re.compile(r"rg:.*\bmain[\\/]|rg: main", re.IGNORECASE),
     "즉시 처방: cwd가 repo 루트인지 확인한다. 정본 소스는 루트의 `main/java`·`main/resources`다(`src/main`·`app/src` 아님)."),
    (re.compile(r"usage: run\.py|--staged.{0,20}--worktree|--worktree.{0,20}--staged", re.IGNORECASE),
     "즉시 처방: rulecheck는 `python -B scripts/rulecheck/run.py --files <변경 파일>`로 집중 검사한다. `--staged`와 `--worktree`를 함께 쓰면 exit 2."),
    (re.compile(r"usage: checkpoint_doctor", re.IGNORECASE),
     "즉시 처방: checkpoint_doctor.py는 `--run`/`--latest`/`--state`/`--check-launch`/`--request-contract` 중 하나의 액션 인수가 필수다."),
    (re.compile(r"볼륨 레이블|os error 123|volume label", re.IGNORECASE),
     "즉시 처방: 경로 구문 오류다. 따옴표·역슬래시 이스케이프를 확인하고 glob은 `--glob` 인수로, 검색 루트는 위치 인수로 분리한다."),
    (re.compile(r"rulecheck (?:BLOCK|ERROR)", re.IGNORECASE),
     "즉시 처방: rulecheck 차단을 우회하지 않는다. REPORT.md의 BLOCK finding을 허용 파일에서 해결하고 같은 `--files`로 재검한다."),
    (re.compile(r"failed to find expected lines|invalid hunk", re.IGNORECASE),
     "즉시 처방: apply_patch 전 대상 파일을 다시 읽어 현재 preimage와 hunk를 맞춘다."),
    (re.compile(r"cannot create a new goal|unfinished goal", re.IGNORECASE),
     "즉시 처방: 기존 goal을 먼저 정리(close)한 뒤 새 goal을 연다."),
    (re.compile(r"only plain serializable|not serializable", re.IGNORECASE),
     "즉시 처방: 저장 payload를 순수 JSON 가능 타입으로 변환한다."),
    (re.compile(r"index\.lock|index-lock", re.IGNORECASE),
     "즉시 처방: index lock은 독립 범위 작업을 계속하고 git 인덱스 의존 단계만 HOLD로 둔다."),
]

PATH_TOKEN_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|/[\w.\-]+/|[\\/](?:[\w.\-]+[\\/])+)[^\s\"']*", re.IGNORECASE)
NUM_RE = re.compile(r"\d+")
UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


ERR_TOKEN_RE = re.compile(
    r"error|exception|fail|denied|cannot|can't|unable|traceback|assert|lease"
    r"|secret|truncat|missing|not found|unexpected|invalid|refus|hold|block"
    r"|exit ?code|오류|거부|실패|액세스|찾을 수 없습니다|timed? ?out|timeout"
    r"|evidence_needed|\"reason\"", re.IGNORECASE)


def pick_signature_line(text):
    """가장 유용한 한 줄 선택: Traceback은 마지막 줄, 오류 토큰 포함 첫 줄 우선,
    경로만 있는 줄은 다른 후보가 있으면 건너뛴다."""
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    if lines[0].lower().startswith("traceback"):
        return lines[-1]
    meaningful = [ln for ln in lines
                  if normalize_signature(ln) not in ("<path>", "<id>", "<n>")]
    pool = meaningful or lines
    for ln in pool:
        if ERR_TOKEN_RE.search(ln):
            return ln
    return pool[-1] if len(pool) > 1 else pool[0]


def normalize_signature(text):
    """서명 정규화: 경로/숫자/UUID 치환, 소문자, 길이 제한."""
    line = str(text or "").strip()
    if not line:
        return "(no-output)"
    line = UUID_RE.sub("<id>", line)
    line = PATH_TOKEN_RE.sub("<path>", line)
    line = NUM_RE.sub("<n>", line)
    line = re.sub(r"[\s]+", " ", line).strip(" .:;|")
    return line[:110] or "(no-output)"


def classify_event(command_text, stderr_blob, stdout_blob, exit_code):
    """실패한 CommandExecution -> (class, reason-tag, signature-line)."""
    blob = "\n".join(x for x in (stderr_blob, stdout_blob) if x)
    ordered = (
        ("PERMISSION_DENIED", PERMISSION_RE), ("LEASE_CONFLICT", LEASE_RE),
        ("TIMEOUT", TIMEOUT_RE), ("SECRET_GUARD", SECRET_GUARD_RE),
        ("ASSERTION_FAILED", ASSERTION_RE), ("GATE_BLOCKED", GATE_BLOCKED_RE),
        ("ENCODING", re.compile(
            r"unicode(de|en)codeerror|cp949|codec can't (?:de|en)code"
            r"|illegal multibyte", re.IGNORECASE)),
        ("USAGE_ERROR", USAGE_ERROR_RE), ("SHELL_PARSE", SHELL_PARSE_RE),
        ("IO_MISSING", IO_MISSING_RE),
    )
    for klass, rx in ordered:
        for ln in blob.splitlines():
            if rx.search(ln):
                return klass, "%s-line" % klass.lower(), ln
    if (exit_code in (1, "1") and not blob.strip()
            and SEARCH_TOOL_RE.search(command_text or "")):
        return "EMPTY_RESULT", "search-exit1-no-output", ""
    return "OTHER", "unclassified", pick_signature_line(blob)


def _cmd_text(command):
    if isinstance(command, list) and command:
        return str(command[-1])
    return str(command or "")


def _duration_secs(item):
    dur = item.get("duration") or {}
    try:
        return float(dur.get("secs") or 0) + float(dur.get("nanos") or 0) / 1e9
    except (AttributeError, TypeError, ValueError):
        return 0.0


def _add_event(store, klass, signature, session, command="", exit_code=None,
               stderr="", wall=0.0, source="CommandExecution", samples=3,
               extra=None):
    sig_key = "%s|%s" % (klass, signature)
    sig = store["signatures"][sig_key]
    sig["class"] = klass
    sig["signature"] = signature
    sig["count"] += 1
    sig["sessions"].add(session)
    store["by_class"][klass] += 1
    store["classes_with_sessions"][klass].add(session)
    for name in csf.script_names(command):
        store["by_class_scripts"][klass][name] += 1
    if command:
        head = command.strip().splitlines()[0].strip() if command.strip() else ""
        if head:
            store["by_class_cmds"][klass][head[:90]] += 1
    if len(sig["samples"]) < samples:
        sample = {"session": session, "source": source,
                  "command": csf._redact(command)[:200],
                  "exitCode": exit_code,
                  "stderr": csf._redact(stderr)[:180],
                  "wallSeconds": round(wall, 1)}
        if extra:
            sample.update(extra)
        sig["samples"].append(sample)


def scan_file(path, store, samples):
    session_name = path.name
    try:
        stream = open(path, "rb")
    except OSError as exc:
        store["errors"].append("%s: %s" % (session_name, exc))
        return
    with stream:
        for line in stream:
            if not line.strip():
                continue
            store["bytes_scanned"] += len(line)
            rec = csf.decode_record(line, store, warn=False)
            if not rec:
                continue
            rtype = rec.get("type")
            payload = rec.get("payload")
            if not isinstance(payload, dict):
                payload = {}
            ts = rec.get("timestamp") or ""
            if rtype == "compacted":
                store["linked"]["compactions"] += 1
                continue
            if rtype == "response_item" and payload.get("type") in (
                    "function_call_output", "custom_tool_call_output"):
                output = payload.get("output", "")
                blob = (output if isinstance(output, str)
                        else json.dumps(output, ensure_ascii=False))
                raw = blob.encode("utf-8", errors="replace")
                if TRUNCATION_RE.search(raw):
                    for m in csf.TRUNC_TOKEN_RE.finditer(raw):
                        store["linked"]["trunc_token_sum"] += int(m.group(1))
                    for m in csf.TRUNC_LEN_RE.finditer(raw):
                        store["linked"]["trunc_len_sum"] += int(m.group(1))
                    m_tok = csf.TRUNC_TOKEN_RE.search(raw)
                    m_len = csf.TRUNC_LEN_RE.search(raw)
                    marker = (m_tok or m_len or TRUNCATION_RE.search(raw)).group(0)
                    _add_event(store, "OUTPUT_TRUNCATION",
                               normalize_signature(marker.decode("utf-8", "replace")
                                                   if isinstance(marker, bytes) else marker),
                               session_name, source="tool-output",
                               stderr=blob[:300], samples=samples,
                               extra={"timestamp": ts})
                continue
            if not (rtype == "event_msg" and payload.get("type") == "item_completed"):
                continue
            item = payload.get("item") or {}
            itype = item.get("type")
            if itype == "CommandExecution":
                store["linked"]["commands"] += 1
                status = item.get("status")
                exit_code = item.get("exit_code")
                failed = status == "failed" or (
                    exit_code is not None and str(exit_code) not in ("0", "None"))
                if not failed:
                    continue
                store["linked"]["failed_commands"] += 1
                command = _cmd_text(item.get("command"))
                stderr = str(item.get("stderr") or "")[:4000]
                stdout = str(item.get("stdout") or "")[:4000]
                if not stderr and not stdout:
                    stdout = str(item.get("aggregated_output") or "")[:4000]
                klass, tag, sig_line = classify_event(
                    command, stderr, stdout, exit_code)
                if klass == "OTHER" and TRUNCATION_RE.search(
                        (stderr + "\n" + stdout).encode("utf-8", "replace")):
                    klass, tag = "OUTPUT_TRUNCATION", "trunc-marker-in-failed-cmd"
                    sig_line = "truncated tool output"
                signature = normalize_signature(sig_line)
                _add_event(store, klass, signature, session_name,
                           command=command, exit_code=exit_code,
                           stderr=stderr or stdout, wall=_duration_secs(item),
                           samples=samples, extra={"tag": tag, "timestamp": ts})
            elif itype == "McpToolCall":
                failed = (item.get("status") == "failed"
                          or (isinstance(item.get("result"), dict)
                              and item["result"].get("isError")))
                if not failed:
                    continue
                store["linked"]["mcp_failed"] += 1
                err = ""
                try:
                    for part in (item.get("result") or {}).get("content") or []:
                        err += str(part.get("text", "")) + "\n"
                except AttributeError:
                    pass
                sig = "%s.%s" % (item.get("server", "?"), item.get("tool", "?"))
                _add_event(store, "MCP_FAILURE",
                           "%s|%s" % (sig, normalize_signature(err)),
                           session_name, source="McpToolCall",
                           stderr=err[:300], samples=samples,
                           extra={"timestamp": ts})
    store["files_matched"] += 1


def hint_for(signature, blob=""):
    fixes = []
    for rx, fix in SIGNATURE_HINTS:
        if rx.search(signature) or rx.search(blob):
            fixes.append(fix)
    return fixes


def build_report(store, args, start, end):
    signatures = []
    for key, sig in store["signatures"].items():
        klass = sig["class"]
        entry = {
            "signatureKey": key,
            "class": klass,
            "signature": sig["signature"],
            "count": sig["count"],
            "sessions": len(sig["sessions"]),
            "samples": sig["samples"],
            "recommendedFixes": list(CLASS_FIXES.get(klass, CLASS_FIXES["OTHER"]))
            + hint_for(sig["signature"]),
        }
        signatures.append(entry)
    signatures.sort(key=lambda e: (-e["count"], e["signatureKey"]))
    if args.top:
        per_class = defaultdict(list)
        for entry in signatures:
            per_class[entry["class"]].append(entry)
        top = [entry for klass in sorted(per_class)
               for entry in per_class[klass][:args.top]]
    else:
        top = signatures

    by_class = {}
    for klass in CLASSES:
        count = store["by_class"].get(klass, 0)
        if not count:
            continue
        sigs = [s for s in signatures if s["class"] == klass]
        by_class[klass] = {
            "count": count,
            "sessions": len(store["classes_with_sessions"][klass]),
            "topSignatures": [{"signature": s["signature"], "count": s["count"]}
                              for s in sigs[:5]],
            "topCommands": store["by_class_cmds"][klass].most_common(5),
            "topScripts": store["by_class_scripts"][klass].most_common(5),
            "recommendedFixes": CLASS_FIXES.get(klass, CLASS_FIXES["OTHER"]),
        }
    return {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "window": {"mode": "today" if args.today else "days",
                   "days": args.days, "start": start.isoformat(),
                   "end": end.isoformat()},
        "sessionsDir": str(Path(args.sessions_dir)),
        "filesScanned": store["files_scanned"],
        "filesMatched": store["files_matched"],
        "bytesScanned": store["bytes_scanned"],
        "totals": {
            "events": sum(store["by_class"].values()),
            "byClass": {k: v for k, v in sorted(
                store["by_class"].items(), key=lambda kv: -kv[1])},
        },
        "linkedMetrics": dict(store["linked"]),
        "signatures": top,
        "byClass": by_class,
        "errors": store["errors"][:20],
        "diagnostics": dict(store["counters"]),
    }


def render_md(report, args):
    lines = []
    w = report["window"]
    lines.append("# 코덱스 세션 마찰 진단서 (FRICTION_AND_ERRORS)")
    lines.append("")
    lines.append("- 생성: `%s`" % report["generatedAtUtc"])
    lines.append("- 창: `%s` ~ `%s` (`--%s`, days=%d)"
                 % (w["start"], w["end"], "today" if w["mode"] == "today"
                    else "days %d" % w["days"], w["days"]))
    lines.append("- 대상 파일: 스캔 %d개 중 %d개 매칭, %.1f MiB 읽음"
                 % (report["filesScanned"], report["filesMatched"],
                    report["bytesScanned"] / 1048576.0))
    lm = report["linkedMetrics"]
    lines.append("- 연계 지표(codex_session_friction): 완료 명령 %d건 / 실패 %d건"
                 " / compaction %d건 / 잘린 토큰 합 %s / 잘린 바이트 합 %s"
                 " / MCP 실패 %d건"
                 % (lm.get("commands", 0), lm.get("failed_commands", 0),
                    lm.get("compactions", 0), str(lm.get("trunc_token_sum", 0)),
                    str(lm.get("trunc_len_sum", 0)), lm.get("mcp_failed", 0)))
    lines.append("")
    lines.append("## 클래스별 발생 요약")
    lines.append("")
    lines.append("| 클래스 | 이벤트 | 세션 수 |")
    lines.append("| --- | ---: | ---: |")
    for klass, row in sorted(report["byClass"].items(),
                             key=lambda kv: -kv[1]["count"]):
        lines.append("| %s | %d | %d |" % (klass, row["count"], row["sessions"]))
    lines.append("")
    lines.append("> `EMPTY_RESULT`는 rg/findstr류의 exit 1(결과 없음)로 실제 오류가"
                 " 아니라 빈 결과 신호다. 실패율 산정에서 분리해서 읽는다.")
    lines.append("")
    lines.append("## 유형별 원인·대응 가이드")
    for klass, row in sorted(report["byClass"].items(),
                             key=lambda kv: -kv[1]["count"]):
        lines.append("")
        lines.append("### %s — %d건 (세션 %d개)"
                     % (klass, row["count"], row["sessions"]))
        lines.append("")
        if row["topSignatures"]:
            lines.append("주요 오류 서명:")
            for sig in row["topSignatures"]:
                lines.append("- `%s` — %d건" % (sig["signature"], sig["count"]))
            lines.append("")
        if row["topCommands"]:
            lines.append("반복 실패 명령(상위):")
            for cmd, n in row["topCommands"]:
                lines.append("- `%s` — %d건" % (cmd.replace("`", "'"), n))
            lines.append("")
        if row["topScripts"]:
            lines.append("연관 스크립트:")
            for name, n in row["topScripts"]:
                lines.append("- `%s` — %d건" % (name, n))
            lines.append("")
        lines.append("코덱스를 위한 권장 처방(Recommended Fix):")
        for i, fix in enumerate(row["recommendedFixes"], 1):
            lines.append("%d. %s" % (i, fix))
        lines.append("")
    lines.append("## 재발 방지 체크리스트 (다음 세션 시작 시)")
    lines.append("")
    lines.append("- [ ] 대량 검색·읽기 전에 범위를 좁혔는가 (경로 한정, `-l`, `--max-count`, `--glob '!data/**'`/`'!.awx-backups/**'` 제외)?")
    lines.append("- [ ] cwd가 repo 루트이고 정본 경로(`build.gradle.kts`, `main/java`, `main/resources`)를 썼는가?")
    lines.append("- [ ] 쓰기 전에 `source_edit_session.ps1 -Action status -TargetManifest`로 lease 충돌을 확인했는가?")
    lines.append("- [ ] 장기 명령을 분리 실행하고 별도 폴링으로 결과를 확인했는가?")
    lines.append("- [ ] 실패 명령의 첫 오류 줄을 분류한 뒤 같은 명령을 재실행했는가?")
    lines.append("- [ ] rulecheck는 `python -B scripts/rulecheck/run.py --files <변경 파일>`로 집중 검사했는가?")
    lines.append("- [ ] `vibe_preflight.py`/`vibe_test_sieve.py`/`vibe_cockpit.py` 사용 전 `Test-Path`로 존재를 확인했는가?")
    lines.append("- [ ] 비밀 파일(.env/.secrets/auth.json) 읽기를 시도하지 않았는가?")
    lines.append("- [ ] 빌드·테스트 실패 시 assert를 끄지 않고 scoped 재현으로 원인을 좁혔는가?")
    lines.append("")
    lines.append("---")
    lines.append("원천: `%s` rollout-*.jsonl — 원문 명령·출력은 로컬에만 보관,"
                 " 서명·집계만 이 문서에 포함." % report["sessionsDir"])
    lines.append("")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sessions-dir", default=str(Path.home() / ".codex" / "sessions"))
    ap.add_argument("--today", action="store_true",
                    help="파일명 날짜가 오늘인 세션만 스캔 (기본 동작)")
    ap.add_argument("--days", type=int, default=None,
                    help="오늘 포함 과거 N일 창 (지정 시 --today 대신 사용)")
    ap.add_argument("--top", type=int, default=10,
                    help="클래스당 최대 서명 수 (0=무제한)")
    ap.add_argument("--samples", type=int, default=3,
                    help="서명당 보관할 증거 예시 수")
    ap.add_argument("--out-json", default=None)
    ap.add_argument("--out-md", default=None)
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--pretty", action="store_true")
    args = ap.parse_args(argv)

    if args.days is None:
        args.days = 1
        args.today = True
    elif args.days < 1:
        ap.error("--days must be >= 1")
    today = date.today()
    end = today + timedelta(days=1)
    start = today - timedelta(days=args.days - 1)
    args.today = args.days == 1

    root = Path(args.sessions_dir)
    if not root.is_dir():
        print(json.dumps({"status": "error", "reason": "sessions-dir-missing",
                          "path": str(root)}))
        return 2

    store = {
        "files_scanned": 0, "files_matched": 0, "bytes_scanned": 0,
        "by_class": Counter(), "classes_with_sessions": defaultdict(set),
        "by_class_scripts": defaultdict(Counter),
        "by_class_cmds": defaultdict(Counter),
        "signatures": defaultdict(lambda: {
            "class": "OTHER", "signature": "", "count": 0,
            "sessions": set(), "samples": []}),
        "linked": {"commands": 0, "failed_commands": 0, "compactions": 0,
                   "trunc_token_sum": 0, "trunc_len_sum": 0, "mcp_failed": 0},
        "counters": Counter(), "errors": [],
    }
    files = [p for p in root.rglob("rollout-*.jsonl") if p.is_file()]
    store["files_scanned"] = len(files)
    for path in files:
        d = csf.file_date(path, warn=False)
        if d is None or not (start <= d <= end):
            continue
        scan_file(path, store, max(1, args.samples))

    report = build_report(store, args, start, end)
    text = json.dumps(report, ensure_ascii=False,
                      indent=2 if args.pretty else None, default=str)
    if args.out_json:
        outp = Path(args.out_json)
        outp.parent.mkdir(parents=True, exist_ok=True)
        outp.write_text(text + "\n", encoding="utf-8")
    if args.out_md:
        mdp = Path(args.out_md)
        mdp.parent.mkdir(parents=True, exist_ok=True)
        mdp.write_text(render_md(report, args), encoding="utf-8")
    summary = {"schemaVersion": SCHEMA_VERSION,
               "filesMatched": report["filesMatched"],
               "events": report["totals"]["events"],
               "byClass": report["totals"]["byClass"],
               "signatures": len(report["signatures"]),
               "jsonOut": args.out_json, "mdOut": args.out_md}
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
