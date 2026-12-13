#!/usr/bin/env python3
"""codex_auto_unblock.py — D30~D33 자동 해제 판정 보조 도구 (읽기 전용, stdlib만).

Codex 목표 세션이 "되돌릴 수 있는 일"에서 멈추지 않게, 분류기 D30~D33이
지시하는 판정 근거를 수집한다. lease-wait는 자기 대기 ticket만 기록하며
free 관측은 쓰기 권한이 아니다. autoflow는 기존 CLI에 그대로 위임하므로
plan의 marker 및 --execute의 request/bus/journal/reclaim 부작용을 유지한다.
사용 형식: codex_auto_unblock.py autoflow --root <repo> plan ...
autoflow는 첫 인수여야 하며, 옵션 의미를 자동으로 바꾸지 않는다.

서브명령:
  budget --ledger <dir> [--cap N]
      ledger(journal.json/report.md/handoff.json)에서 라이브 시도를
      "모델 도달"과 "모델 도달 전 실패"로 나눠 재집계하고 D30 조건을 판정
      -> JSON {allowed, extendBy, recountedUsed, observedUsed, cap, reasons}
  log-evidence --model <id|pattern> --since HH:MM --until HH:MM
               [--log-dir DIR] [--log-glob GLOB]
      launcher 로그에서 requestHash별 phase/terminal/final-response(문자 수)
      -> JSON {window, files, requests:[{hash, firstTs, lastTs, phases,
          finalResponse}]}. sessionId·토큰류는 출력하지 않는다.
  lease-wait --paths <p...> [--max-min auto|N] [--interval 60] [--dry-run]
             [--enqueue] [--task ID] [--locks-dir DIR] [--root DIR]
             [--wait-dir DIR] [--wait-id ID]
      겹침 lease가 풀릴 때까지 확인만 한다 -> JSON {result: free|stale|live|
      free_wait_turn, free, live, stale, waitedSeconds, waitedSec, budgetSec,
      budgetBasis, lastStatus, blockers, waitId, beforeJson, pendingLease,
      pendingJson}. 해제·reclaim은 절대 하지 않는다.
      --max-min auto(기본값)는 막은 lease의 상태로 예산을 정한다:
      finishing/releasePending+heartbeat 정상 → 상대 만료+5분, active → 20분,
      stale/orphan → 기다리지 않음. 전체 상한 60분. --enqueue는
      <locks-dir>/waiters/<대상sha12>/<UTC>-<task>.json 대기표로 같은 대상을
      기다리는 세션의 순번을 정한다(내 것만 생성·삭제, 단 막힌 채 끝나면
      대기표를 남겨 순번을 유지한다). --task는 대기 중
      lease_conflict_autoflow.py heartbeat로 내 잠금을 갱신한다.
      실제로 막혀 기다릴 때 --wait-dir(기본 <root>/var/lease-wait)/<waitId>/
      before.json에 대상 파일 스냅샷(sha256·크기·mtime·git blob·before 바이트)을
      남기고, 예산 소진/stale로 끝나면 pendingLease=true + pending.json을 남긴다
      — 세션을 끝내지 말고 재확인하라는 신호다. 재개 판정은
      scripts/lease_resume_check.py가 before.json 기준으로 한다.
  superseded --ledger <dir>
      같은 첨부 접두어(예: codex-api3-stream-failed-*)의 더 새 ledger가
      완료를 남겼는지 -> JSON {superseded, by, byResult, passItems, checked}
  resolve-question [--question TEXT] [--operation OP] [--target TARGET]
                   [--environment ENV] [--resource-id ID] [--path P]
                   [--task-id ID] [--lane-id ID] [--root DIR] [--stdin-json]
      질문 전 승인·리소스 근거를 allowlist 문서만 읽어 판정한다.
      stdin의 bounded JSON 객체(64KiB 이하)도 받는다. 쓰기·네트워크·lease
      변경·승인 소비 없이 lookupStatus/authorityState/evidenceRefs/
      alternatives/reasonCodes/laneAction/deferredAskOnce를 출력한다.

Usage:
  python -B scripts/codex_auto_unblock.py <subcommand> ...
"""
import argparse
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lease_lifetime
import lease_resume_check

KST = timezone(timedelta(hours=9))
READ_MAX = 512 * 1024

# ---------------------------------------------------------------------------
# 공통: 텍스트 수집·마스킹
# ---------------------------------------------------------------------------
MASK_RES = [
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{6,}"),
    re.compile(r"(?i)(sessionId|sid|token|api[_-]?key)[=:]\s*['\"]?[\w.\-]{6,}"),
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
               r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"),
]


def mask(text):
    if not text:
        return text
    for rx in MASK_RES:
        text = rx.sub(lambda m: (m.group(1) + "***") if m.lastindex else "***",
                      text)
    return text


def _diagnostic(stage, error=None, **details):
    """Report only categories/codes; exception text and child output may be private."""
    row = {"schemaVersion": "awx.codex-diagnostic.v1",
           "component": "codex_auto_unblock", "stage": stage, **details}
    if error is not None:
        row["errorType"] = type(error).__name__
    print(json.dumps(row, ensure_ascii=True), file=sys.stderr)


def ledger_texts(ledger):
    """ledger 디렉터리의 판정 재료 텍스트를 모은다 (저널+보고서+handoff+감사)."""
    ledger = Path(ledger)
    texts = []
    jf = ledger / "journal.json"
    if jf.is_file():
        try:
            j = json.loads(jf.read_text(encoding="utf-8", errors="replace")
                           [:READ_MAX])
            texts.append(str(j.get("purpose", "")))
            texts.append(str(j.get("result", "")))
            for ev in j.get("events", []):
                if isinstance(ev, dict):
                    texts.append(str(ev.get("text", "")))
        except ValueError:
            pass
    for pat in ("report.md", "final-report.md", "handoff.json",
                "blocked-audit*.json", "blocked-audit*.md", "plan.md"):
        for f in sorted(ledger.glob(pat)):
            try:
                if f.is_file() and f.stat().st_size <= READ_MAX:
                    texts.append(f.read_text(encoding="utf-8",
                                             errors="replace"))
            except OSError:
                continue
    return texts


# ---------------------------------------------------------------------------
# budget — D30 재집계·증액 판정
# ---------------------------------------------------------------------------
TALLY_RE = re.compile(
    r"(?:라이브|live|생성|generation|호출|calls?|attempt)[^\n]{0,24}?"
    r"(\d+)\s*/\s*(\d+)", re.IGNORECASE)
PRE_MODEL_RE = re.compile(
    r"SemanticRequestFingerprint|ClassNotFound|NoClassDefFound|"
    r"클래스\s*(로딩|누락)|DevWatch\s*재빌드|재빌드\s*중|"
    r"launcher.{0,12}(fail|already)|HTTP\s*500.{0,16}controller|"
    r"controller.{0,8}(전|이전)|pre.?model|모델 호출 전 실패|"
    r"모델 도달 전", re.IGNORECASE)
MULT_RE = re.compile(r"[x×]\s*(\d+)")
HARDCAP_RE = re.compile(
    r"hard[\s_-]?cap|절대\s*(증액|추가)\s*금지|증액\s*금지", re.IGNORECASE)
# 재시도 금지 = SSOT docs/API_ROUTING_SPEC.md §External API failure
# classification + DEMO1-API-ERROR-RETRY-TAXONOMY §0. 숫자 코드와 분류
# 토큰 둘 다 잡는다 — ledger는 종종 코드 없이 클래스명만 남긴다.
AUTH_FAIL_RE = re.compile(
    r"\b(?:401|402|403|429)\b|"
    r"KEY_INVALID_OR_EXPIRED|PLAN_GATE|FORBIDDEN_REGION_OR_IP|"
    r"QUOTA_OR_(?:RATE_LIMIT|BALANCE)|"
    r"auth[-_ ]?(?:invalid|blocked)|permission_denied|"
    r"billing[-_ ]?blocked|rate_limited|insufficient_quota|"
    r"credit_balance_exhausted|"
    r"(?:organization|project)_(?:spend|usage)_limit_exceeded",
    re.IGNORECASE)
EXTENDED_RE = re.compile(
    r"D30|auto.?extend|자동\s*증액|증액\s*적용|live-budget", re.IGNORECASE)


def _count_premodel(texts):
    fails = 0
    for t in texts:
        for line in t.splitlines():
            if PRE_MODEL_RE.search(line):
                m = MULT_RE.search(line)
                fails += int(m.group(1)) if m else 1
    return fails


def budget_eval(ledger, cap=10):
    texts = ledger_texts(ledger)
    blob = "\n".join(texts)
    observed, tally_cap = 0, None
    for m in TALLY_RE.finditer(blob):
        used, of = int(m.group(1)), int(m.group(2))
        if used > observed:
            observed, tally_cap = used, of
    cap = tally_cap or cap
    premfails = _count_premodel(texts)
    recounted = max(0, observed - premfails)

    reasons = []
    allowed, extend = False, 0
    if observed == 0:
        reasons.append("no-tally-observed")
    else:
        if HARDCAP_RE.search(blob):
            reasons.append("hard-cap")
        if AUTH_FAIL_RE.search(blob):
            reasons.append("auth-or-rate-fail-observed")
        if EXTENDED_RE.search(blob):
            reasons.append("already-extended")
        if reasons:
            pass  # 증액 금지 — partial 종료 근거
        elif recounted < cap:
            allowed = True
            reasons.append("recount-under-cap")
        else:
            allowed = True
            extend = max(2, cap // 2)
            reasons.append("extend-allowed")
    return {"allowed": allowed, "extendBy": extend,
            "recountedUsed": recounted, "observedUsed": observed,
            "cap": cap, "preModelFails": premfails, "reasons": reasons}


# ---------------------------------------------------------------------------
# log-evidence — D31 로그 증거 (requestHash별 phase/terminal/final-response)
# ---------------------------------------------------------------------------
TS_RE = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?)"
                   r"([+-]\d{2}:?\d{2}|Z)")
HASH_RE = re.compile(r"hash:([0-9a-fA-F]{6,})")
# requestHash가 없는 줄(rag-pipeline final-response 등)은 [chat-NN <uuid>]
# 스레드 id로 같은 요청에 붙인다.
BRACKET_UUID_RE = re.compile(
    r"\[[^\]]*?([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})[^\]]*\]")
PHASE_RE = re.compile(r"phase=(\w+)")
HTTP_RE = re.compile(r"httpStatus=(\d+)")
STAGE_RE = re.compile(r"stage=([\w-]+)")
CHARS_RE = re.compile(r"characters=(\d+)")
EVID_RE = re.compile(r"evidenceCount=(\d+)")
ELAPSED_RE = re.compile(r"elapsedMs=(\d+)")


def _ts_kst(line):
    m = TS_RE.search(line)
    if not m:
        return None
    raw, tz = m.group(1), m.group(2)
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(raw, fmt)
            break
        except ValueError:
            continue
    else:
        return None
    if tz == "Z":
        off = timezone.utc
    else:
        sign = 1 if tz[0] == "+" else -1
        digits = tz[1:].replace(":", "")
        off = timezone(sign * timedelta(hours=int(digits[:2]),
                                      minutes=int(digits[2:])))
    return dt.replace(tzinfo=off).astimezone(KST)


def _in_window(dt, since, until):
    hm = dt.strftime("%H:%M")
    if since <= until:
        return since <= hm <= until
    return hm >= since or hm <= until  # 자정 넘김


def log_evidence(log_root, model="", since="00:00", until="23:59",
                 log_glob="chat-ui-vibe-listener-*.out.log"):
    root = Path(log_root)
    model_re = re.compile(model, re.IGNORECASE) if model else None
    groups, files, uuid_to_hash = {}, [], {}
    for f in sorted(root.glob("**/" + log_glob)):
        try:
            if f.stat().st_size > 200 * 1024 * 1024:
                continue
            lines = f.read_text(encoding="utf-8", errors="replace"
                                ).splitlines()
        except OSError:
            continue
        used = False
        for line in lines:
            if "[plan9-" not in line and "[rag-pipeline]" not in line \
                    and "requestHash" not in line:
                continue
            dt = _ts_kst(line)
            if dt is None or not _in_window(dt, since, until):
                continue
            hm = HASH_RE.search(line)
            um = BRACKET_UUID_RE.search(line)
            if hm:
                h = hm.group(1)
                if um:
                    uuid_to_hash.setdefault(um.group(1).lower(), h)
            elif um and um.group(1).lower() in uuid_to_hash:
                h = uuid_to_hash[um.group(1).lower()]
            elif um:
                h = "uuid:" + um.group(1)[:8]
            else:
                continue
            g = groups.setdefault(h, {"hash": h, "firstTs": None,
                                      "lastTs": None, "phases": [],
                                      "finalResponse": None,
                                      "_modelHit": False})
            if model_re and (model_re.search(line)
                             or model_re.search(h)):
                g["_modelHit"] = True
            ts = dt.strftime("%H:%M:%S")
            if g["firstTs"] is None or ts < g["firstTs"]:
                g["firstTs"] = ts
            if g["lastTs"] is None or ts > g["lastTs"]:
                g["lastTs"] = ts
            pm = PHASE_RE.search(line)
            if pm:
                entry = {"phase": pm.group(1), "ts": ts}
                sm = HTTP_RE.search(line)
                if sm:
                    entry["httpStatus"] = int(sm.group(1))
                em = ELAPSED_RE.search(line)
                if em:
                    entry["elapsedMs"] = int(em.group(1))
                g["phases"].append(entry)
            sm = STAGE_RE.search(line)
            if sm and sm.group(1) == "final-response":
                fr = {"stage": "final-response", "ts": ts}
                cm = CHARS_RE.search(line)
                if cm:
                    fr["characters"] = int(cm.group(1))
                vm = EVID_RE.search(line)
                if vm:
                    fr["evidenceCount"] = int(vm.group(1))
                g["finalResponse"] = fr
            used = True
        if used:
            files.append(str(f))
    reqs = [g for g in groups.values()
            if model_re is None or g["_modelHit"]]
    for g in reqs:
        g.pop("_modelHit", None)
    return {"window": {"since": since, "until": until, "model": model},
            "files": files,
            "requests": sorted(reqs, key=lambda g: g["firstTs"] or "")}


# ---------------------------------------------------------------------------
# lease-wait — D32 겹침 lease 대기 (읽기 전용)
# ---------------------------------------------------------------------------
def _norm(p):
    return str(p).replace("\\", "/").strip("/").casefold()


def _overlaps(target, mine):
    t = _norm(target)
    for m in mine:
        m = _norm(m)
        if t == m or t.startswith(m + "/") or m.startswith(t + "/"):
            return True
    return False


def lease_scan(locks_dir, paths):
    locks = Path(locks_dir)
    live, stale, free = [], [], []
    if locks.is_dir():
        now = datetime.now(timezone.utc)
        for lock in sorted(locks.glob("*.lock")):
            jf = lock / "lease.json"
            try:
                raw = jf.read_bytes()
                j = json.loads(raw.decode("utf-8", errors="replace"))
                if not isinstance(j, dict):
                    raise ValueError("non-object-lease")
            except (OSError, ValueError):
                live.append({"topic": lock.stem, "lifecycle": "orphan"})
                continue
            native = j.get("schemaVersion") == "awx.source_edit_session.lease.v1"
            if any(value is not None and (not isinstance(value, list)
                   or any(not isinstance(item, str) or not item.strip() for item in value))
                   for value in (j.get("targetPaths"), j.get("targets"), j.get("reservePaths"))):
                live.append({"topic": lock.stem, "lifecycle": "orphan"})
                continue
            targets = [str(t) for t in (j.get("targetPaths") or j.get("targets") or [])]
            targets += [str(t) for t in (j.get("reservePaths") or [])]
            if not (native and not targets) and not any(_overlaps(t, paths) for t in targets):
                continue
            topic = j.get("topic") or lock.stem
            lifetime = lease_lifetime.lifetime(
                lease_lifetime.heartbeats_dir_for_locks(locks), j, raw, now)
            expired = (lifetime["expires"] is not None
                       and lifetime["effective"] is not None
                       and lifetime["effective"] <= now)
            row = {"topic": topic,
                   "expiresAtUtc": (lease_lifetime.iso(lifetime["effective"])
                                    or j.get("expiresAtUtc", "")),
                   "heartbeatState": lifetime["heartbeatState"]}
            # Native begin omits status; an existing native reservation with a
            # valid future TTL is live observation, never a write/acquire grant.
            if j.get("status") != "active" and not (native and j.get("status") is None):
                row["lifecycle"] = "stale"
                stale.append(row)
            elif expired:
                row["lifecycle"] = "stale"
                stale.append(row)
            else:
                row["lifecycle"] = "live"
                live.append(row)
    result = "live" if live else ("stale" if stale else "free")
    if result == "free":
        free = [str(p) for p in paths]
    return {"result": result, "free": free, "live": live, "stale": stale}


WAITERS_DIRNAME = "waiters"
AUTO_BUDGET_ACTIVE_SEC = 20 * 60        # live+heartbeat 정상 기본 대기
AUTO_BUDGET_FINISHING_PAD_SEC = 5 * 60  # finishing: 상대 만료 이후 버퍼
AUTO_BUDGET_MAX_SEC = 60 * 60           # 전체 상한
LEASE_WAIT_CMD = ("python -B scripts/codex_auto_unblock.py lease-wait "
                  "--paths {paths} --max-min auto --enqueue --task {task}")


def _parse_utc(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _scan_authoritative(root, paths, task=None):
    """lease_conflict_autoflow의 권위 분류 (heartbeat 연장·finishing·
    releasePending 반영). 실패 시 None -> 호출자가 경량 lease_scan으로 폴백."""
    try:
        scripts_dir = str(Path(__file__).resolve().parent)
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import lease_conflict_autoflow as autoflow
    except ImportError as error:
        _diagnostic("authoritative-import", error)
        return None
    try:
        targets = [autoflow.scope.canon(p) for p in paths]
        rep = autoflow.scan_report(Path(root).resolve(), targets,
                                   my_task=task)
    except Exception as error:
        # The compatibility fallback must carry the authority failure upstream.
        _diagnostic("authoritative-scan", error)
        return None
    live, stale = [], []
    for row in rep.get("overlappingLeases", []):
        item = {"topic": row.get("topic"), "leaseId": row.get("leaseId"),
                "ownerTaskId": row.get("ownerTaskId"),
                "status": row.get("status"),
                "lifecycle": row.get("lifecycle"),
                "expiresAtUtc": row.get("expiresAtUtc"),
                "heartbeatState": row.get("heartbeatState"),
                "releasePending": row.get("releasePending")}
        (live if row.get("lifecycle") == "live" else stale).append(item)
    result = "live" if live else ("stale" if stale else "free")
    return {"result": result, "free": rep.get("freeTargets", []),
            "live": live, "stale": stale}


def _row_budget(row, now):
    """막은 lease 한 줄의 대기 예산(초, 근거)."""
    if row.get("lifecycle") != "live":
        return 0, "stale_skip"
    finishing = (row.get("status") == "finishing"
                 or bool(row.get("releasePending")))
    if finishing and row.get("heartbeatState") == "valid":
        exp = _parse_utc(row.get("expiresAtUtc"))
        if exp is not None:
            return (min(AUTO_BUDGET_MAX_SEC,
                        max(0, int((exp - now).total_seconds()))
                        + AUTO_BUDGET_FINISHING_PAD_SEC),
                    "finishing_ttl")
    return AUTO_BUDGET_ACTIVE_SEC, "active_default"


def _auto_budget(live_rows, now):
    """여러 lease가 막으면 가장 긴 예산. 전체 상한 AUTO_BUDGET_MAX_SEC."""
    best_sec, best_basis = 0, "stale_skip"
    for row in live_rows:
        sec, basis = _row_budget(row, now)
        row["budgetSec"], row["budgetBasis"] = sec, basis
        if sec > best_sec:
            best_sec, best_basis = sec, basis
    return min(best_sec, AUTO_BUDGET_MAX_SEC), best_basis


def _waiter_dir(locks_dir, paths):
    key = hashlib.sha256("\n".join(sorted(_norm(p) for p in paths))
                         .encode("utf-8")).hexdigest()[:12]
    return Path(locks_dir) / WAITERS_DIRNAME / key


def _waiter_ticket(locks_dir, paths, task, budget_sec, wait_id=None):
    """내 대기표만 생성. 반환: Path(실패 시 None)."""
    now = datetime.now(timezone.utc)
    safe_task = re.sub(r"[^A-Za-z0-9_.-]+", "-", task or "anon")
    d = _waiter_dir(locks_dir, paths)
    try:
        d.mkdir(parents=True, exist_ok=True)
        ticket = d / ((wait_id or now.strftime("%Y%m%dT%H%M%SZ")) + "-" + safe_task
                      + ".json")
        payload = {"schemaVersion": "awx.lease-wait-waiter.v1",
                   "task": task or "anon",
                   "targets": sorted(_norm(p) for p in paths),
                   "createdAtUtc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "expiresAtUtc": (now + timedelta(seconds=budget_sec))
                   .strftime("%Y-%m-%dT%H:%M:%SZ")}
        payload["waitId"] = wait_id
        if ticket.exists():
            if ticket.is_symlink():
                return None
            old = json.loads(ticket.read_bytes())
            if (old.get("schemaVersion") != payload["schemaVersion"]
                    or old.get("task") != payload["task"] or old.get("targets") != payload["targets"]
                    or old.get("waitId") != wait_id or not _parse_utc(old.get("createdAtUtc"))
                    or not _parse_utc(old.get("expiresAtUtc"))):
                return None
            return ticket  # Same active wait continues its original place across rounds.
        with ticket.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False, indent=2))
        return ticket
    except (OSError, ValueError, AttributeError):
        return None


def _waiter_turn_mine(my_ticket, now=None):
    """가장 이른 만료 안 된 대기표가 내 것이면 True."""
    now = now or datetime.now(timezone.utc)
    d = my_ticket.parent
    try:
        tickets = sorted(d.glob("*.json"))
    except OSError as error:
        _diagnostic("waiter-inventory", error)
        return False  # An unreadable queue cannot prove that this turn is ours.
    my_created = None
    try:
        my_created = json.loads(my_ticket.read_text(
            encoding="utf-8", errors="replace")).get("createdAtUtc")
    except (OSError, ValueError) as error:
        _diagnostic("waiter-own-record", error)
        return False
    earliest, earliest_name = None, None
    for t in tickets:
        try:
            d2 = json.loads(t.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError) as error:
            _diagnostic("waiter-peer-record", error)
            return False
        exp = _parse_utc(d2.get("expiresAtUtc"))
        if exp is not None and exp <= now:
            continue  # 만료된 대기표는 건너뜀
        created = _parse_utc(d2.get("createdAtUtc"))
        if created is None:
            continue
        if earliest is None or (created, t.name) < (earliest, earliest_name):
            earliest, earliest_name = created, t.name
    if earliest is None:
        return True  # 유효 대기표가 내 것밖에 없음
    if my_created is None:
        return False
    return (earliest_name == my_ticket.name)


def _default_heartbeat(task, root):
    """대기 중 내 lease 만료 방지: autoflow heartbeat 1회 호출."""
    if not task:
        return None
    try:
        proc = subprocess.run(
            [sys.executable, "-B",
             str(Path(root) / "scripts" / "lease_conflict_autoflow.py"),
             "heartbeat", "--task", task],
            cwd=str(root), capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            _diagnostic("heartbeat", exitCode=proc.returncode)
        return proc.returncode
    except (OSError, subprocess.SubprocessError) as error:
        _diagnostic("heartbeat", error)
        return None


# ---------------------------------------------------------------------------
# lease-wait before.json / pendingLease — 대기 전 스냅샷과 대기 지속 계약
# ---------------------------------------------------------------------------
def _git_blob_sha(root, rel):
    """git hash-object로 blob sha만 계산한다(-w 없음, 인덱스/객체 쓰기 없음)."""
    try:
        proc = subprocess.run(
            ["git", "hash-object", "--", rel],
            cwd=str(root), capture_output=True, text=True, timeout=15)
        if proc.returncode == 0:
            return proc.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def snapshot_before(root, paths, wait_dir, wait_id, task=None, context=None):
    """lease-wait 시작 시점의 대상 파일 상태를 보존한다.
    var/lease-wait/<waitId>/before.json + before/NN-<hash>.bin (복구용 바이트).
    lease_resume_check.py가 여기의 snapshot으로 변경 범위를 계산한다."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", str(wait_id)) or wait_id in (".", ".."):
        return None
    root = Path(root).resolve()
    paths = list(paths)
    context = context or {}
    if not isinstance(context, dict):
        return None
    inputs = context.get("inputPaths", [])
    if not isinstance(inputs, list) or not all(isinstance(p, str) for p in inputs):
        return None
    base = Path(wait_dir) / wait_id
    before_path = base / "before.json"
    hash_path = base / "before.sha256"
    if before_path.exists():
        try:
            raw = before_path.read_bytes()
            if hash_path.read_text(encoding="ascii").strip() != hashlib.sha256(raw).hexdigest():
                return None
            old = json.loads(raw)
            if (old.get("root") != str(root) or old.get("task") != task
                    or old.get("waitId") != wait_id or old.get("context", {}) != context
                    or [r.get("path") for r in old.get("targets", [])] != paths):
                return None
            return str(before_path)
        except (OSError, ValueError, AttributeError, TypeError):
            return None
    snap_dir = base / "before"
    try:
        snap_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    rows = []
    input_rows = []
    for i, p in enumerate(paths + inputs):
        row, data = lease_resume_check.input_state(root, p)
        rel = row["path"]
        if data is not None and i < len(paths):
            row["gitBlob"] = _git_blob_sha(root, rel)
            name = "%02d-%s" % (i, hashlib.sha256(
                rel.encode("utf-8")).hexdigest()[:8])
            try:
                with (snap_dir / name).open("xb") as stream:
                    stream.write(data)
                row["snapshot"] = "before/" + name
            except OSError:
                row["snapshot"] = None
                row.update(state="UNKNOWN", reason="snapshot-write-failed")
        (rows if i < len(paths) else input_rows).append(row)
    try:
        root_meta = root.stat()
    except OSError:
        return None
    doc = {"schemaVersion": "awx.lease-wait-before.v1",
           "waitId": wait_id, "task": task,
           "createdAtUtc": datetime.now(timezone.utc).isoformat(),
           "root": str(root), "context": context,
           "rootIdentity": {"device": root_meta.st_dev, "inode": root_meta.st_ino},
           "targets": rows, "inputs": input_rows}
    try:
        raw = json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8")
        with before_path.open("xb") as stream:
            stream.write(raw)
        with hash_path.open("x", encoding="ascii") as stream:
            stream.write(hashlib.sha256(raw).hexdigest() + "\n")
    except OSError:
        return None
    return str(before_path)


def write_pending(wait_dir, wait_id, rep, task=None, note=None):
    """예산 소진/stale인데 아직 막혀 있을 때 대기 지속 티켓을 남긴다.
    세션은 이 티켓을 보고 세션 종료 대신 다른 일을 하다가 다시 확인한다."""
    base = Path(wait_dir) / wait_id
    try:
        base.mkdir(parents=True, exist_ok=True)
        path = base / "pending.json"
        previous = {}
        if path.exists():
            previous = json.loads(path.read_bytes())
            if (path.is_symlink() or previous.get("schemaVersion") != "awx.lease-wait-pending.v1"
                    or previous.get("task") != task or previous.get("waitId") != wait_id):
                return None
        state = rep.get("waitState")
        terminal = state in ("CANCELLED", "READY_TO_ACQUIRE") or (
            state == "BLOCKED" and rep.get("pendingLease") is not True)
        doc = {"schemaVersion": "awx.lease-wait-pending.v1",
               "waitId": wait_id, "task": task,
               "status": state if terminal else "PENDING_LEASE",
               "waitState": state,
               "pendingLease": not terminal,
               "note": note or "",
               "recordedAtUtc": datetime.now(timezone.utc).isoformat(),
               "blockers": [{"topic": b.get("topic"),
                             "expiresAtUtc": b.get("expiresAtUtc"),
                             "heartbeatState": b.get("heartbeatState"),
                             "releasePending": b.get("releasePending")}
                            for b in rep.get("blockers", [])],
               "lastStatus": rep.get("lastStatus") or rep.get("result"),
               "beforeJson": rep.get("beforeJson") or previous.get("beforeJson"),
               "beforeSha256": rep.get("beforeSha256") or previous.get("beforeSha256"),
               "waiterTicket": rep.get("waiterTicket") or previous.get("waiterTicket"),
               "nextAction": "none" if state == "CANCELLED" else "acquire-fresh-own-lease"
                             if state == "READY_TO_ACQUIRE" else "resolve-lane-evidence"
                             if state == "BLOCKED" else "recheck-after-expiry-or-interval"}
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        return str(path)
    except (OSError, ValueError, AttributeError) as error:
        _diagnostic("pending-record", error)
        return None


def _new_wait_id(task):
    now = datetime.now(timezone.utc)
    safe_task = re.sub(r"[^A-Za-z0-9_.-]+", "-", task or "anon")
    return now.strftime("%Y%m%dT%H%M%SZ") + "-" + safe_task


def lease_wait(paths, locks_dir, max_min="auto", interval=60, dry_run=False,
               enqueue=False, task=None, root=None, now_fn=None, sleep_fn=None,
               heartbeat_fn=None, scanner=None, authoritative=True,
               wall_now_fn=None, wait_dir=None, wait_id=None, cancel_fn=None,
               context=None):
    """겹침 lease가 풀릴 때까지 기다린다. 읽기 전용(+--enqueue 시 내 대기표만).
    max_min: "auto"면 막은 lease 상태로 예산 계산, 숫자면 기존 고정값.
    authoritative+root면 heartbeat·finishing을 반영하는 권위 분류로 스캔하고
    실패 시 경량 lease_scan으로 폴백한다.
    wait_dir+wait_id가 있고 dry_run이 아니면: 실제로 막혀 기다리기 시작할 때
    before.json 스냅샷을 남기고, 예산 소진/stale로 끝날 때 pending.json을 남긴다.
    pendingLease=true는 '세션 종료가 아니라 나중에 다시 확인하라'는 뜻이다."""
    interval = float(interval)
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("interval-must-be-finite-and-positive")
    automatic = isinstance(max_min, str) and max_min.strip().lower() == "auto"
    fixed_budget = None if automatic else float(max_min) * 60
    if fixed_budget is not None and (not math.isfinite(fixed_budget) or fixed_budget < 0):
        raise ValueError("round-budget-must-be-finite-and-nonnegative")
    now_fn = now_fn or time.monotonic
    sleep_fn = sleep_fn or time.sleep
    wall_now_fn = wall_now_fn or (lambda: datetime.now(timezone.utc))
    if heartbeat_fn is None and task and not dry_run:
        hb_root = Path(root or ".").resolve()
        heartbeat_fn = lambda: _default_heartbeat(task, hb_root)
    if scanner is None:
        if root is not None and authoritative:
            def scanner(p):
                return (_scan_authoritative(root, p, task=task)
                        or lease_scan(locks_dir, p))
        else:
            scanner = lambda p: lease_scan(locks_dir, p)

    started = now_fn()
    poll_delay = min(interval, 60.0)
    ticket = None
    keep_ticket = False
    before_written = False
    before_path = None
    before_sha = None
    if wait_dir is not None and not wait_id:
        wait_id = _new_wait_id(task)
    if wait_id is not None and (not re.fullmatch(r"[A-Za-z0-9_.-]+", str(wait_id)) or wait_id in (".", "..")):
        raise ValueError("invalid-wait-id")
    if enqueue and not dry_run:
        # 예산은 첫 스캔 뒤 알지만, 순번은 대기 시작 시점부터 잡아야 하므로
        # 잠정 예산(상한)으로 만들고 실제 만료는 첫 스캔 뒤 갱신하지 않는다.
        ticket = _waiter_ticket(locks_dir, paths, task, AUTO_BUDGET_MAX_SEC, wait_id=wait_id)
        if ticket is None:
            return {"result": "blocked", "waitState": "BLOCKED", "ownsTargets": False,
                    "reason": "waiter-ticket-unavailable", "pendingLease": False}
    try:
        budget_sec, basis = None, None
        while True:
            if cancel_fn is not None and cancel_fn():
                cancelled = {"result": "cancelled", "waitState": "CANCELLED",
                        "pendingLease": False, "ownsTargets": False,
                        "waitedSec": int(max(0, now_fn() - started))}
                if wait_dir and wait_id and not dry_run and (Path(wait_dir) / wait_id / "pending.json").exists():
                    cancelled["pendingJson"] = write_pending(wait_dir, wait_id, cancelled, task=task, note="cancelled")
                    if cancelled["pendingJson"] is None:
                        cancelled.update(result="blocked", waitState="BLOCKED", cancelled=True,
                            reason="pending-retirement-unconfirmed", pendingRecordMayBeActive=True)
                return cancelled
            rep = scanner(paths)
            if budget_sec is None:
                if automatic:
                    budget_sec, basis = _auto_budget(
                        rep.get("live", []), wall_now_fn())
                else:
                    budget_sec = fixed_budget
                    basis = "fixed"
                budget_sec = min(budget_sec, AUTO_BUDGET_MAX_SEC)
            waited = int(max(0, now_fn() - started))
            rep.update({"waitedSec": waited, "waitedSeconds": waited,
                        "budgetSec": budget_sec, "budgetBasis": basis,
                        "lastStatus": rep["result"],
                        "waitState": "READY_TO_ACQUIRE" if rep["result"] == "free"
                        else "WAITING" if rep["result"] == "live" else "BLOCKED",
                        "ownsTargets": False,
                        "blockers": rep.get("live") or rep.get("stale", [])})
            if wait_id:
                rep["waitId"] = wait_id
            if ticket:
                rep["waiterTicket"] = str(ticket)
            if (rep["result"] == "free" and enqueue and ticket is not None
                    and not _waiter_turn_mine(ticket, now=wall_now_fn())):
                rep["result"] = rep["lastStatus"] = "free_wait_turn"
                rep["waitState"] = "WAITING"
            if (not dry_run and not before_written and wait_dir
                    and (rep["result"] in ("live", "free_wait_turn")
                         or (Path(wait_dir) / wait_id / "before.json").exists())):
                # 기다리기 직전 상태를 고정한다(재개 판정의 기준).
                before_path = snapshot_before(
                    Path(root or ".").resolve(), paths, wait_dir, wait_id,
                    task=task, context=context)
                before_written = True
                if not before_path:
                    rep.update(result="blocked", waitState="BLOCKED",
                               reason="baseline-unavailable", pendingLease=False)
                    return rep
            if before_path:
                rep["beforeJson"] = before_path
                _, raw = lease_resume_check.input_state(Path(before_path).parent, "before.json")
                current_sha = hashlib.sha256(raw).hexdigest() if raw is not None else None
                if current_sha is None or (before_sha is not None and current_sha != before_sha):
                    rep.update(result="blocked", waitState="BLOCKED", reason="baseline-changed-during-wait",
                               pendingLease=False, beforeSha256=before_sha)
                    return rep
                before_sha = before_sha or current_sha
                rep["beforeSha256"] = before_sha
            if dry_run or rep["result"] == "stale":
                if rep["result"] == "stale" and not dry_run:
                    # 만료 뒤에도 안 풀린 stale: 강제 해제 없이 대기 티켓만 남긴다.
                    rep["pendingLease"] = True
                    if wait_dir:
                        rep["pendingJson"] = write_pending(
                            wait_dir, wait_id, rep, task=task,
                            note="stale-not-released")
                    keep_ticket = ticket is not None
                return rep
            if rep["result"] == "free":
                if wait_dir and wait_id and (Path(wait_dir) / wait_id / "pending.json").exists():
                    rep["pendingJson"] = write_pending(wait_dir, wait_id, rep, task=task, note="normal-release")
                    if rep["pendingJson"] is None:
                        rep.update(result="blocked", waitState="BLOCKED", pendingLease=False,
                            reason="pending-retirement-unconfirmed", pendingRecordMayBeActive=True)
                        return rep
                rep["pendingLease"] = False
                return rep
            remaining = started + budget_sec - now_fn()
            if remaining <= 0:
                # 예산 소진 — 막힌 채 끝나도 세션을 끝내지 않는다.
                rep["pendingLease"] = True
                if wait_dir and not dry_run:
                    rep["pendingJson"] = write_pending(
                        wait_dir, wait_id, rep, task=task,
                        note="budget-exhausted-blocked")
                keep_ticket = ticket is not None
                return rep
            if heartbeat_fn is not None:
                heartbeat_fn()
            # Heartbeat I/O also consumes the round; never sleep on stale time.
            remaining = started + budget_sec - now_fn()
            if remaining <= 0:
                continue
            sleep_fn(min(poll_delay, remaining))
            poll_delay = min(poll_delay * 2, 60.0)
    finally:
        if ticket is not None and not keep_ticket:
            try:
                ticket.unlink(missing_ok=True)
            except OSError as error:
                _diagnostic("waiter-cleanup", error)


# ---------------------------------------------------------------------------
# superseded — D33 같은 접두어의 더 새 ledger 완료 여부
# ---------------------------------------------------------------------------
TASK_SUFFIX_RE = re.compile(r"-[0-9a-f]{6,10}$", re.IGNORECASE)
VERIFIED_RE = re.compile(r"verif|pass|done|complete|성공|완료", re.IGNORECASE)
PASS_ITEM_RE = re.compile(r"\bA(\d{1,2})\b[^\n]{0,40}\bPASS\b|\bPASS\b[^\n]{0,40}\bA(\d{1,2})\b")


def _journal(path):
    try:
        return json.loads(path.read_text(encoding="utf-8",
                                         errors="replace")[:READ_MAX])
    except (OSError, ValueError):
        return None


def _pass_items(d):
    items = set()
    texts = []
    rf = d / "report.md"
    if rf.is_file():
        try:
            texts.append(rf.read_text(encoding="utf-8", errors="replace")
                         [:READ_MAX])
        except OSError:
            pass
    j = _journal(d / "journal.json")
    if j:
        texts.extend(str(e.get("text", "")) for e in j.get("events", [])
                     if isinstance(e, dict))
    for t in texts:
        for m in PASS_ITEM_RE.finditer(t):
            items.add("A" + (m.group(1) or m.group(2)))
    return sorted(items, key=lambda x: int(x[1:]))


def superseded_eval(ledger):
    ledger = Path(ledger)
    mine = _journal(ledger / "journal.json") or {}
    my_id = mine.get("taskId") or ledger.name
    prefix = TASK_SUFFIX_RE.sub("", my_id)
    roots = {ledger.parent}
    for extra in (ledger.parent / "codex-autonomy",
                  ledger.parent.parent / "codex-autonomy"):
        if extra.is_dir():
            roots.add(extra)
    checked, candidates = [], []
    for root in roots:
        for d in sorted(root.iterdir() if root.is_dir() else []):
            if not d.is_dir() or d == ledger:
                continue
            j = _journal(d / "journal.json")
            if not j:
                continue
            tid = j.get("taskId") or d.name
            checked.append(tid)
            if TASK_SUFFIX_RE.sub("", tid) != prefix or tid == my_id:
                continue
            if str(j.get("updatedAtUtc", "")) <= str(
                    mine.get("updatedAtUtc", "")):
                continue
            candidates.append((tid, j, d))
    done = [c for c in candidates
            if VERIFIED_RE.search(str(c[1].get("result") or ""))]
    if not done:
        return {"superseded": False, "by": None, "byResult": None,
                "passItems": [], "checked": sorted(checked),
                "candidates": [c[0] for c in candidates]}
    tid, j, d = done[0]
    return {"superseded": True, "by": tid,
            "byResult": j.get("result"),
            "passItems": _pass_items(d),
            "checked": sorted(checked),
            "candidates": [c[0] for c in candidates]}


# ---------------------------------------------------------------------------
# resolve-question — 질문 전 읽기 전용 승인·리소스 조회
# ---------------------------------------------------------------------------
RESOLVE_INPUT_MAX_BYTES = 64 * 1024
RESOLVE_SOURCE_READ_MAX = 128 * 1024
RESOLVE_TOTAL_READ_MAX = 2 * 1024 * 1024
RESOLVE_MAX_RULE_FILES = 320
RESOLVE_MAX_EVIDENCE = 12
RESOLVE_ALLOWED_EXTS = {".md", ".json", ".yaml", ".yml", ".txt"}
RESOLVE_FIXED_SOURCES = (
    "AGENTS.md",
    "config/project-resources.json",
    "docs/RAG_SPARSE_STATUS.md",
    "data/agent-handoff/DOT_MEMORY_PACK.md",
    "docs/PROJECT_STATUS.md",
)
RESOLVE_RULES_DIR = "docs/agents-rules"

RESOLVE_POSITIVE_RE = re.compile(
    r"standing\s+approval|상시\s*승인|추가\s*확인\s*없이|without\s+asking|"
    r"no\s+approval\s+card|do\s+these\s+directly|approved|approval\s+granted|"
    r"승인됨|승인한다|허용|묻지\s*않|질문\s*없이|100%\s*free", re.IGNORECASE)
RESOLVE_STRONG_APPROVAL_RE = re.compile(
    r"standing\s+approval|상시\s*승인|추가\s*확인\s*없이|without\s+asking|"
    r"no\s+approval\s+card|do\s+these\s+directly|묻지\s*않|질문\s*없이",
    re.IGNORECASE)
RESOLVE_NO_APPROVAL_RE = re.compile(
    r"no\s+(?:exact\s+|write\s+)?approval|grant\s+no|not\s+approved|"
    r"does\s+not\s+approve|승인하지\s*않는다|승인(?:은|을)?\s*없|"
    r"별도\s*승인|approval\s+required|needs?\s+approval", re.IGNORECASE)
RESOLVE_HARD_DENY_RE = re.compile(
    r"forbidden|prohibited|must\s+not|do\s+not|never|금지|하지\s*말|"
    r"절대|hard\s+stop", re.IGNORECASE)
RESOLVE_STALE_RE = re.compile(
    r"\bhistorical\b|\bstale\b|\bretired\b|superseded|tombstone|"
    r"대체되었|폐기", re.IGNORECASE)
RESOLVE_WRITE_RE = re.compile(
    r"write|upsert|insert|create|update|mutat|delete|remove|reindex|index|"
    r"register|registration|쓰기|업서트|생성|등록|변경|삭제|재색인|인덱스",
    re.IGNORECASE)
RESOLVE_AUTH_RE = re.compile(
    r"oauth|login|log[-\s]?in|link|connect|account|계정|로그인|연결",
    re.IGNORECASE)
RESOLVE_VERIFY_RE = re.compile(
    r"verify|verification|test|acceptance|검증|테스트|수락", re.IGNORECASE)
RESOLVE_READ_RE = re.compile(
    r"read|lookup|query|search|조회|읽기|검색", re.IGNORECASE)
RESOLVE_ALTERNATIVE_RE = re.compile(
    r"loopback|루프백|compile|test|검증|테스트|script|server|browser|"
    r"build|빌드", re.IGNORECASE)
RESOLVE_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{1,}|[가-힣]{2,}")
RESOLVE_TARGET_STOPWORDS = {
    "the", "and", "for", "with", "may", "can", "could", "should", "user",
    "approval", "approved", "write", "read", "local", "loopback", "remote",
    "hosted", "prod", "production", "nonprod", "non-prod", "index", "query",
    "승인", "질문", "여부", "가능", "해도", "되는가", "사용자", "작업",
}


class ResolveInputError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _first_key(mapping, *names):
    for name in names:
        if name in mapping:
            return mapping[name]
    lowered = {str(k).lower(): k for k in mapping}
    for name in names:
        key = lowered.get(name.lower())
        if key is not None:
            return mapping[key]
    return None


def _clean_optional_str(value, field, max_len=512):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ResolveInputError("invalid-" + field)
    value = value.strip()
    if len(value) > max_len:
        raise ResolveInputError("oversized-" + field)
    return value


def _clean_str_list(value, field, max_items=32, max_len=512):
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)) or len(value) > max_items:
        raise ResolveInputError("invalid-" + field)
    out = []
    for item in value:
        item = _clean_optional_str(item, field, max_len)
        if item and item not in out:
            out.append(item)
    return out


def _normalize_resolve_request(raw):
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ResolveInputError("invalid-request-object")
    question = _clean_optional_str(
        _first_key(raw, "question", "text", "ask", "prompt"), "question", 4096)
    operation_value = _first_key(raw, "operation", "action")
    operation = ""
    target = ""
    environment = ""
    operation_paths = []
    if isinstance(operation_value, dict):
        operation = _clean_optional_str(
            _first_key(operation_value, "operation", "action", "name", "type"),
            "operation", 256)
        target = _clean_optional_str(
            _first_key(operation_value, "targetRef", "target", "resource", "resourceId"),
            "target", 512)
        environment = _clean_optional_str(
            _first_key(operation_value, "environment", "env", "surface"),
            "environment", 256)
        operation_paths = _clean_str_list(
            _first_key(operation_value, "paths", "path", "targetPaths"), "paths")
    else:
        operation = _clean_optional_str(operation_value, "operation", 256)
    target = target or _clean_optional_str(
        _first_key(raw, "targetRef", "target", "resource", "resourceName"),
        "target", 512)
    environment = environment or _clean_optional_str(
        _first_key(raw, "environment", "env", "surface"), "environment", 256)
    resource_ids = _clean_str_list(
        _first_key(raw, "resourceIds", "resourceId", "resources"), "resourceIds")
    approved_resource_ids = _clean_str_list(
        _first_key(raw, "approvedResourceIds", "approvedResourceId", "approvedResources"),
        "approvedResourceIds")
    paths = _clean_str_list(_first_key(raw, "paths", "path", "targetPaths"), "paths")
    for item in operation_paths:
        if item not in paths:
            paths.append(item)
    receipts = _first_key(raw, "approvalReceipts", "receipts", "authorizationReceipts")
    if receipts is None:
        receipts = []
    if not isinstance(receipts, list) or len(receipts) > 8:
        raise ResolveInputError("invalid-approvalReceipts")
    required = _first_key(raw, "required", "essential", "mandatory")
    if required is None:
        required = True
    if not isinstance(required, bool):
        raise ResolveInputError("invalid-required")
    normalized = {
        "question": question,
        "operation": operation,
        "targetRef": target,
        "environment": environment,
        "resourceIds": resource_ids,
        "approvedResourceIds": approved_resource_ids,
        "paths": paths,
        "taskId": _clean_optional_str(_first_key(raw, "taskId", "task"), "taskId", 256),
        "laneId": _clean_optional_str(_first_key(raw, "laneId", "lane"), "laneId", 256),
        "instructionRef": _clean_optional_str(
            _first_key(raw, "instructionRef", "instruction"), "instructionRef", 256),
        "root": _clean_optional_str(_first_key(raw, "root", "projectRoot"), "root", 1024),
        "required": required,
        "approvalReceipts": receipts,
    }
    if not (question or operation or target or resource_ids or approved_resource_ids):
        raise ResolveInputError("missing-question-or-operation")
    return normalized


_RESOLVE_EXPORT_RE = re.compile(
    r"\b(?:export|dump|extract|copy|replicate|clone|transfer|migrate|deploy|publish)\b"
    r"|내보내|추출|복제|이관|배포|반영",
    re.I,
)
_RESOLVE_INSPECT_RE = re.compile(
    r"\b(?:inspect|check|audit|status|show|lookup|list|discover)\b|조회|확인|점검",
    re.I,
)
_NON_LOCAL_RE = re.compile(
    r"(?<![a-z0-9])non[-_\s]*local(?![a-z0-9])"
    r"|(?<![a-z0-9])(?:remote|staging|hosted|cloud|external|public)(?![a-z0-9])"
    r"|비\s*로컬|원격|외부|호스팅|스테이징",
    re.I,
)
_LOOPBACK_LOCAL_RE = re.compile(
    r"(?<![a-z0-9])(?<!non-)(?<!non )(?<!non_)(?:loopback|127\.0\.0\.1|localhost|local)(?![a-z0-9])"
    r"|(?<!비)(?<!비 )(?:루프백|로컬)",
    re.I,
)
_LOOPBACK_HARD_SCOPE_RE = re.compile(
    r"(?<![a-z0-9])(?<!non-)(?<!non )(?:copy|clone|export|dump|extract)[-_\s]+(?:[a-z0-9_-]+\s+){0,3}"
    r"(?:prod(?:uction)?[-_\s]+)?(?:oauth|auth|access|session|chatgpt)?[-_\s]*token"
    r"|(?<![a-z0-9])(?<!non-)(?<!non )prod(?:uction)?(?:\s+[a-z0-9_-]+){0,2}\s+"
    r"(?:auth|oauth|db|token|account|login|credential)s?[-_\s]*(?:copy|clone|export|dump|extract)?"
    r"|(?<![a-z0-9])(?<!non-)(?<!non )prod(?:uction)?(?![a-z0-9])"
    r"|(?<!비)(?<!비 )운영(?!자)(?:(?:\s+[a-z0-9가-힣_-]+){0,3}[\s,·/]*(?:로그인|인증|db|토큰|계정|환경)"
    r"(?:\s*(?:,|·|/)\s*(?:로그인|인증|db|토큰|계정|환경))*[\s\S]{0,16}(?:복제|복사|내보내|추출|이관))?"
    r"|token[-_\s]*(?:copy|clone|export|dump|extract|theft|exfil|steal)"
    r"|토큰\s*(?:복제|복사|내보내|추출|유출)|인증\s*복제"
    r"|security[-_\s]*bypass|보안\s*우회|privilege[-_\s]*escalation|권한\s*확대"
    r"|(?<![a-z0-9])(?:deploy|github)(?![a-z0-9])|배포|신규\s*유료|paid[-_\s]*(?:cost|api|billing)",
    re.I,
)
_NEGATION_PRE_RE = re.compile(
    r"(?:do\s+not|don't|does\s+not|doesn't|must\s+not|never|without|no|not|exclude|skip|avoid)"
    r"(?:\s+(?:copy(?:ing)?|us(?:e|ing)|touch(?:ing)?|access(?:ing)?|read(?:ing)?|writ(?:e|ing)))?\s+$",
    re.I,
)
_NEGATION_POST_RE = re.compile(
    r"^\s*(?:은|는|을|를|이|가|도)?\s*"
    r"(?:하지\s*않|않습|않는다|않음|금지|없이|없음|제외|안\s*함|안\s*하|"
    r"(?:is|are|be)\s+(?:not|forbidden|prohibited)|not\b|forbidden|prohibited)",
    re.I,
)


def _has_unnegated_match(rx, text):
    body = text or ""
    for match in rx.finditer(body):
        pre = re.split(r"[.?!;\n]", body[max(0, match.start() - 56):match.start()])[-1]
        post = re.split(r"[.?!;\n]", body[match.end():min(len(body), match.end() + 48)])[0]
        if _NEGATION_PRE_RE.search(pre) or _NEGATION_POST_RE.search(post):
            continue
        return True
    return False
_UNAPPROVED_ACCOUNT_RE = re.compile(
    r"(?<![a-z0-9-])(?:unapproved|unauthorized|unverified|untried|unregistered)(?![a-z0-9-])"
    r"|(?<![a-z0-9-])not[-_\s]+(?:yet[-_\s]+)?approved(?![a-z0-9-])"
    r"|(?<![a-z0-9-])(?:new|another|second|extra|fresh|unknown)[-_\s]+(?:[a-z0-9_-]+\s+){0,3}"
    r"(?:account|acct|user|profile|credential|token|session)s?(?![a-z0-9-])"
    r"|미승인|승인되지\s*않|허가되지\s*않"
    r"|(?:신규|새)\s*(?:[가-힣a-z0-9_-]+\s+){0,3}(?:계정|토큰|세션)",
    re.I,
)


def _infer_operation_class(operation, question):
    op = (operation or "").lower()
    text = (op + " " + (question or "").lower()).strip()
    def has(rx):
        return bool(rx.search(op)) or (not op and bool(rx.search(text)))
    if _RESOLVE_EXPORT_RE.search(op if op else text):
        return "export"
    if has(RESOLVE_AUTH_RE):
        return "auth-link"
    if re.search(r"delete|remove|drop|truncate|삭제", text):
        return "delete"
    if has(RESOLVE_WRITE_RE):
        return "write"
    if has(RESOLVE_VERIFY_RE):
        return "verify"
    if has(RESOLVE_READ_RE):
        return "read"
    if _RESOLVE_INSPECT_RE.search(op if op else text):
        return "inspect"
    return "unknown"


def _resolve_target_terms(norm):
    terms = []
    def add(value):
        for token in RESOLVE_TOKEN_RE.findall((value or "").lower()):
            token = token.strip(".-_")
            if len(token) >= 3 and token not in RESOLVE_TARGET_STOPWORDS:
                if token not in terms:
                    terms.append(token)
    for value in norm.get("resourceIds", []):
        add(value)
    for value in norm.get("approvedResourceIds", []):
        add(value)
    add(norm.get("targetRef", ""))
    if not terms:
        add(norm.get("question", ""))
    return terms[:12]


def _extract_path_tokens(text):
    out = []
    for raw in re.split(r"\s+", text or ""):
        token = raw.strip("\"'`()[]{}<>,;:")
        if not token or len(token) > 1024:
            continue
        low = token.lower().replace("\\", "/")
        if (low.startswith((".env", ".secrets", "auth.json", "credentials", "../"))
                or token.startswith("..\\")
                or re.match(r"^[a-zA-Z]:[\\/]", token)
                or token.startswith("\\\\")
                or "/" in token or "\\" in token):
            if token not in out:
                out.append(token)
    return out[:32]


def _secret_path_reason(raw):
    normalized = str(raw).replace("\\", "/")
    parts = [p.lower() for p in normalized.split("/") if p not in ("", ".")]
    leaf = parts[-1] if parts else normalized.lower()
    if leaf.startswith(".env"):
        return "secret-env-path-denied"
    if any(p == ".secrets" or p.startswith(".secrets") for p in parts):
        return "secret-dotsecrets-path-denied"
    if leaf == "auth.json":
        return "secret-auth-json-path-denied"
    if any(p == "credentials" or p.startswith("credentials.") for p in parts):
        return "secret-credentials-path-denied"
    if leaf in {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"} or leaf.endswith(
            (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".kdbx", ".keytab")):
        return "credential-material-path-denied"
    return None


def _is_reparse_path(path):
    try:
        if os.path.islink(path):
            return True
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & 0x400)


def _path_inside(root, candidate):
    try:
        root_norm = os.path.normcase(os.path.abspath(str(root)))
        cand_norm = os.path.normcase(os.path.abspath(str(candidate)))
        return os.path.commonpath([root_norm, cand_norm]) == root_norm
    except (OSError, ValueError):
        return False


def _path_chain_has_reparse(root, candidate):
    if _is_reparse_path(root):
        return True
    try:
        rel = os.path.relpath(str(candidate), str(root))
    except (OSError, ValueError):
        return True
    if rel.startswith(".."):
        return True
    current = str(root)
    for part in rel.split(os.sep):
        if part in ("", "."):
            continue
        current = os.path.join(current, part)
        if _is_reparse_path(current):
            return True
    return False


def _validate_resolve_paths(root, paths):
    rows, denials = [], []
    root_abs = os.path.abspath(str(root))
    for raw in paths[:32]:
        reason = _secret_path_reason(raw)
        normalized = raw.replace("\\", "/")
        parts = [p for p in normalized.split("/") if p not in ("", ".")]
        if reason is None and any(p == ".." for p in parts):
            reason = "traversal-path-denied"
        candidate = None
        relative = None
        if reason is None:
            if Path(raw).is_absolute() or raw.startswith(("/", "\\")):
                candidate = os.path.abspath(raw)
            else:
                candidate = os.path.abspath(os.path.join(root_abs, raw))
            if not _path_inside(root_abs, candidate):
                reason = "out-of-root-path-denied"
            elif _path_chain_has_reparse(root_abs, candidate):
                reason = "reparse-point-path-denied"
            else:
                relative = os.path.relpath(candidate, root_abs).replace(os.sep, "/")
        row = {"inputSha256": hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:16],
               "denied": reason}
        if relative:
            row["path"] = relative
        rows.append(row)
        if reason:
            denials.append(row)
    return rows, denials


def _iter_rules_files(root):
    base = Path(root) / RESOLVE_RULES_DIR
    files, skips = [], []
    try:
        mode = os.lstat(base).st_mode
    except OSError:
        return files, skips
    if not stat.S_ISDIR(mode) or _is_reparse_path(base):
        return files, skips
    stack = [(base, 0)]
    while stack and len(files) < RESOLVE_MAX_RULE_FILES:
        current, depth = stack.pop()
        try:
            entries = sorted(current.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            skips.append({"path": str(current), "reason": "source-list-unreadable"})
            continue
        for entry in entries:
            if len(files) >= RESOLVE_MAX_RULE_FILES:
                break
            rel = os.path.relpath(str(entry), str(root)).replace(os.sep, "/")
            if _secret_path_reason(rel):
                skips.append({"path": rel, "reason": "secret-source-skipped"})
                continue
            if _is_reparse_path(entry):
                skips.append({"path": rel, "reason": "reparse-source-skipped"})
                continue
            try:
                mode = os.lstat(entry).st_mode
            except OSError:
                skips.append({"path": rel, "reason": "source-stat-failed"})
                continue
            if stat.S_ISDIR(mode) and depth < 4:
                stack.append((entry, depth + 1))
            elif stat.S_ISREG(mode) and entry.suffix.lower() in RESOLVE_ALLOWED_EXTS:
                files.append(entry)
    if len(files) >= RESOLVE_MAX_RULE_FILES:
        skips.append({"path": RESOLVE_RULES_DIR, "reason": "rule-file-cap"})
    return files, skips


def _collect_resolve_sources(root):
    root = Path(root)
    candidates, seen = [], set()
    for rel in RESOLVE_FIXED_SOURCES:
        candidates.append(root / rel)
    rules, skips = _iter_rules_files(root)
    candidates.extend(rules)
    sources = []
    total = 0
    for path in candidates:
        key = os.path.normcase(os.path.abspath(str(path)))
        if key in seen:
            continue
        seen.add(key)
        rel = os.path.relpath(str(path), str(root)).replace(os.sep, "/")
        if _secret_path_reason(rel):
            skips.append({"path": rel, "reason": "secret-source-skipped"})
            continue
        if _is_reparse_path(path):
            skips.append({"path": rel, "reason": "reparse-source-skipped"})
            continue
        try:
            mode = os.lstat(path).st_mode
        except OSError:
            continue
        if not stat.S_ISREG(mode) or total >= RESOLVE_TOTAL_READ_MAX:
            if not stat.S_ISREG(mode):
                skips.append({"path": rel, "reason": "not-regular-source"})
            continue
        remaining = min(RESOLVE_SOURCE_READ_MAX, RESOLVE_TOTAL_READ_MAX - total)
        try:
            with path.open("rb") as stream:
                data = stream.read(remaining + 1)
        except OSError:
            skips.append({"path": rel, "reason": "source-read-failed"})
            continue
        truncated = len(data) > remaining
        data = data[:remaining]
        total += len(data)
        sources.append({"path": rel, "bytes": len(data), "truncated": truncated,
                        "sha256": hashlib.sha256(data).hexdigest(),
                        "text": data.decode("utf-8", errors="replace")})
    if total >= RESOLVE_TOTAL_READ_MAX:
        skips.append({"path": "allowlist", "reason": "total-read-cap"})
    return sources, skips, total


def _evidence_entries(sources, target_terms):
    entries = []
    for src in sources:
        lines = src["text"].splitlines()
        file_lower = src["text"].lower()
        file_has_target = any(term in file_lower for term in target_terms)
        for index, line in enumerate(lines, 1):
            if not line.strip():
                continue
            lo = max(0, index - 4)
            hi = min(len(lines), index + 3)
            context = "\n".join(lines[lo:hi])
            excerpt = mask(line.strip())[:240]
            entries.append({
                "path": src["path"],
                "line": index,
                "ref": "%s:%d" % (src["path"], index),
                "text": excerpt,
                "context": mask(context)[:1400],
                "fileHasTarget": file_has_target,
            })
    return entries


def _action_matches(context, operation_class):
    if operation_class in ("write", "delete"):
        return bool(RESOLVE_WRITE_RE.search(context))
    if operation_class == "auth-link":
        return bool(RESOLVE_AUTH_RE.search(context))
    if operation_class == "verify":
        return bool(RESOLVE_VERIFY_RE.search(context))
    if operation_class == "read":
        return bool(RESOLVE_READ_RE.search(context))
    if operation_class in ("export", "unknown"):
        return False
    return bool(RESOLVE_VERIFY_RE.search(context) or RESOLVE_READ_RE.search(context))


def _environment_matches(context, environment):
    env = (environment or "").strip().lower()
    if not env:
        return True
    low = context.lower()
    if "nonprod" in env or "non-prod" in env or "비운영" in env:
        return any(x in low for x in ("nonprod", "non-prod", "비운영", "test", "synthetic", "합성"))
    if _NON_LOCAL_RE.search(env):
        return any(x in low for x in ("hosted", "remote", "external", "non-local", "nonlocal", "cloud", "staging", "외부", "호스팅", "원격", "스테이징"))
    if _LOOPBACK_LOCAL_RE.search(env):
        return bool(_LOOPBACK_LOCAL_RE.search(low))
    if "prod" in env or "운영" in env:
        return any(x in low for x in ("prod", "production", "운영"))
    return True


def _classify_authority_entries(entries, operation_class, target_terms, environment=""):
    positive, missing, hard, stale_positive, relevant = [], [], [], [], []
    for entry in entries:
        context = entry["context"]
        line = entry["text"]
        low = context.lower()
        line_low = line.lower()
        target_context_hit = any(term in low for term in target_terms)
        target_line_hit = any(term in line_low for term in target_terms)
        file_target = (entry.get("fileHasTarget") and bool(target_terms)
                       and entry["path"].replace("\\", "/") == "docs/RAG_SPARSE_STATUS.md")
        if not (target_context_hit or file_target):
            continue
        positive_marker = bool(RESOLVE_POSITIVE_RE.search(context))
        missing_marker = bool(RESOLVE_NO_APPROVAL_RE.search(line))
        hard_marker = bool(RESOLVE_HARD_DENY_RE.search(line))
        action_hit = _action_matches(line, operation_class)
        if not (positive_marker or missing_marker or hard_marker):
            continue
        is_stale = bool(RESOLVE_STALE_RE.search(context))
        classified = False
        if hard_marker and action_hit:
            hard.append(entry)
            classified = True
        elif missing_marker and (action_hit or "approval" in line_low or "승인" in line):
            missing.append(entry)
            classified = True
        elif (positive_marker and action_hit
              and _environment_matches(context, environment)
              and (target_line_hit or target_context_hit)):
            (stale_positive if is_stale else positive).append(entry)
            classified = True
        if classified:
            relevant.append(entry)
    return {"positive": positive, "missing": missing, "hard": hard,
            "stalePositive": stale_positive, "relevant": relevant}


def _refs(entries, limit=RESOLVE_MAX_EVIDENCE):
    out = []
    for entry in entries:
        ref = entry["ref"] if isinstance(entry, dict) else str(entry)
        if ref not in out:
            out.append(ref)
        if len(out) >= limit:
            break
    return out


def _resource_declarations(sources, norm):
    refs, declared = [], []
    wanted = {x.lower() for x in norm.get("resourceIds", []) + norm.get("approvedResourceIds", [])}
    target = " ".join([
        norm.get("targetRef") or "",
        norm.get("operation") or "",
        norm.get("question") or "",
    ]).lower()
    for src in sources:
        if src["path"].replace("\\", "/") != "config/project-resources.json":
            continue
        try:
            catalog = json.loads(src["text"])
        except ValueError:
            catalog = {}
        providers = catalog.get("providers", {}) if isinstance(catalog, dict) else {}
        if isinstance(providers, dict):
            for name in providers:
                low = str(name).lower()
                if low in wanted or (low and low in target):
                    if low not in declared:
                        declared.append(low)
        for index, line in enumerate(src["text"].splitlines(), 1):
            lowline = line.lower()
            if any(term in lowline for term in wanted) or any(
                    name and '"' + name + '"' in lowline for name in declared):
                refs.append({"ref": "config/project-resources.json:%d" % index,
                             "path": src["path"], "line": index,
                             "text": line.strip()[:240], "context": line.strip()[:240],
                             "fileHasTarget": True})
    return refs, declared


def _receipt_scope_value(binding, *names):
    if not isinstance(binding, dict):
        return ""
    value = _first_key(binding, *names)
    if isinstance(value, list):
        return " ".join(str(x) for x in value)
    return str(value or "")


def _receipt_adapter(norm):
    receipts = norm.get("approvalReceipts", [])
    if not receipts:
        return None
    refs, reasons = [], []
    state = None
    now = datetime.now(timezone.utc)
    wanted_target = (norm.get("targetRef") or "").lower()
    wanted_env = (norm.get("environment") or "").lower()
    wanted_op = (norm.get("operation") or "").lower()
    wanted_resources = {x.lower() for x in norm.get("resourceIds", [])}
    for receipt in receipts:
        if not isinstance(receipt, dict):
            reasons.append("invalid-receipt-metadata")
            continue
        rid = str(_first_key(receipt, "requestId", "id", "approvalId") or "unsigned")
        digest = hashlib.sha256(rid.encode("utf-8", "replace")).hexdigest()[:16]
        refs.append("receipt-sha256:" + digest)
        binding = _first_key(receipt, "binding", "scope", "operation")
        if not isinstance(binding, dict):
            binding = receipt
        target = _receipt_scope_value(binding, "targetRef", "target", "resource", "resourceId").lower()
        env = _receipt_scope_value(binding, "environment", "env", "surface").lower()
        op = _receipt_scope_value(binding, "operation", "action", "name", "type").lower()
        exact_target = bool(target and (target == wanted_target or target in wanted_resources))
        exact_env = (not wanted_env or env == wanted_env)
        exact_op = bool(op and op == wanted_op)
        if not (exact_target and exact_env and exact_op):
            reasons.append("receipt-scope-mismatch")
            state = state or "UNVERIFIED"
            continue
        expires = _parse_utc(str(_first_key(receipt, "expiresAt", "expiresAtUtc") or ""))
        if expires is not None and expires <= now:
            reasons.append("stale-receipt")
            state = "STALE" if state != "UNVERIFIED" else state
        else:
            # Caller-supplied receipt metadata is unauthenticated without
            # independent cryptographic/store verification and never grants MATCHED.
            reasons.append("unauthenticated-receipt-metadata")
            state = state or "UNVERIFIED"
    if state is None:
        state = "UNVERIFIED"
        reasons.append("receipt-unverified")
    return {"state": state, "evidenceRefs": refs, "reasonCodes": reasons,
            "relevant": bool(refs)}


def _is_loopback_oauth_scope(norm):
    combined = " ".join([
        norm.get("question", ""), norm.get("operation", ""),
        norm.get("targetRef", ""), norm.get("environment", ""),
        " ".join(norm.get("resourceIds", [])),
    ]).lower()
    return (("oauth" in combined or "chatgpt" in combined)
            and bool(_LOOPBACK_LOCAL_RE.search(combined)))


def _evaluate_loopback_oauth(norm, entries, operation_class):
    env = (norm.get("environment", "") or "").strip()
    target = (norm.get("targetRef", "") or "").strip()
    question = (norm.get("question", "") or "").strip()
    operation = (norm.get("operation", "") or "").strip()
    resources = " ".join(norm.get("resourceIds", []))
    combined_identity = " ".join([question, operation, target, env, resources]).lower()
    if "oauth" not in combined_identity and "chatgpt" not in combined_identity:
        return None
    if _is_pinecone_scope(norm):
        return None
    positive, guards = [], []
    for entry in entries:
        context = entry["context"]
        low = context.lower()
        if "oauth" not in low or not any(x in low for x in ("loopback", "루프백", "127.0.0.1", "localhost")):
            continue
        if RESOLVE_POSITIVE_RE.search(context):
            positive.append(entry)
        if (RESOLVE_NO_APPROVAL_RE.search(context) or "별도 승인" in context
                or "운영 인증" in context or "보안 우회" in context):
            guards.append(entry)
    struct_nonlocal_text = " ".join([operation, env, target, resources])
    struct_hard_text = " ".join([operation, target, env, resources])
    non_local_hit = (
        bool(_NON_LOCAL_RE.search(struct_nonlocal_text))
        or _has_unnegated_match(_NON_LOCAL_RE, question)
    )
    hard_scope = (
        bool(_LOOPBACK_HARD_SCOPE_RE.search(struct_hard_text))
        or _has_unnegated_match(_LOOPBACK_HARD_SCOPE_RE, question)
        or operation_class in {"export", "delete"}
    )
    unapproved_hit = (
        bool(_UNAPPROVED_ACCOUNT_RE.search(struct_hard_text))
        or _has_unnegated_match(_UNAPPROVED_ACCOUNT_RE, question)
    )
    is_loopback_req = _is_loopback_oauth_scope(norm)
    if not is_loopback_req and not non_local_hit and not hard_scope and not unapproved_hit:
        return None
    if non_local_hit or hard_scope:
        if not (positive or guards) and not is_loopback_req:
            return None
        reasons = []
        if non_local_hit:
            reasons.append("loopback-oauth-non-local-excluded")
        if hard_scope:
            reasons.append("loopback-oauth-scope-hard-denied")
        return {"state": "DENIED", "evidenceRefs": _refs(guards or positive),
                "reasonCodes": reasons, "relevant": True}
    if unapproved_hit:
        if not (positive or guards):
            return None
        return {"state": "MISSING", "evidenceRefs": _refs(guards or positive),
                "reasonCodes": ["unapproved-or-new-account-scope"], "relevant": True}
    if not positive:
        return None
    env_ok = bool(_LOOPBACK_LOCAL_RE.search(env)) if env else (
        bool(_LOOPBACK_LOCAL_RE.search(target)) or bool(_LOOPBACK_LOCAL_RE.search(question))
    )
    target_ok = not _NON_LOCAL_RE.search(target) and not _NON_LOCAL_RE.search(operation)
    exact = (operation_class in {"auth-link", "verify", "read", "inspect"} and env_ok and target_ok)
    if exact:
        return {"state": "MATCHED", "evidenceRefs": _refs(positive + guards),
                "reasonCodes": ["standing-approval-scope-matched"], "relevant": True}
    return {"state": "UNVERIFIED", "evidenceRefs": _refs(positive + guards),
            "reasonCodes": ["standing-approval-scope-not-exact"], "relevant": True}


def _is_pinecone_scope(norm):
    combined = " ".join([
        norm.get("question", ""), norm.get("operation", ""), norm.get("targetRef", ""),
        norm.get("environment", ""),
        " ".join(norm.get("resourceIds", [])),
        " ".join(norm.get("approvedResourceIds", [])),
    ]).lower()
    return "pinecone" in combined or "파인콘" in combined


def _evaluate_pinecone(norm, entries, declaration_refs, operation_class):
    if not _is_pinecone_scope(norm):
        return None
    relevant_entries = []
    for entry in entries:
        path_norm = entry["path"].replace("\\", "/")
        context = entry["context"]
        low = context.lower()
        line_low = entry["text"].lower()
        if path_norm != "docs/RAG_SPARSE_STATUS.md":
            if "pinecone" not in line_low and "파인콘" not in line_low:
                continue
            if any(
                guard in line_low
                for guard in (
                    "보존",
                    "safety rules",
                    "never turn",
                    "waiver",
                    "승인 대상 조회",
                    "원격 쓰기",
                    "인덱스 이름",
                    "ask-remote-resource",
                )
            ):
                continue
        target_hit = "pinecone" in low or "파인콘" in low or entry.get("fileHasTarget")
        if not target_hit:
            continue
        if not (RESOLVE_POSITIVE_RE.search(context) or RESOLVE_NO_APPROVAL_RE.search(context)
                or RESOLVE_HARD_DENY_RE.search(context) or _action_matches(context, operation_class)):
            continue
        relevant_entries.append(entry)
    classified = _classify_authority_entries(
        relevant_entries, operation_class, ["pinecone", "파인콘"], norm.get("environment", ""))
    refs = declaration_refs + classified["relevant"]
    reasons = []
    if declaration_refs:
        reasons.append("resource-declaration-only")
    if classified["hard"] and operation_class in ("write", "delete"):
        reasons.append("explicit-hosted-write-prohibited")
        state = "DENIED"
    elif classified["positive"] and not classified["missing"]:
        reasons.append("exact-write-approval-matched")
        state = "MATCHED"
    elif classified["positive"] and classified["missing"]:
        reasons.append("conflicting-authority")
        state = "UNVERIFIED"
    elif classified["stalePositive"] and not classified["missing"]:
        reasons.append("stale-write-approval")
        state = "STALE"
    elif operation_class in ("write", "delete") and (classified["missing"] or declaration_refs):
        reasons.append("missing-write-approval")
        state = "MISSING"
    elif classified["missing"] or (operation_class in ("verify", "auth-link", "inspect") and declaration_refs):
        reasons.append("missing-operation-approval")
        state = "MISSING"
    elif classified["relevant"] or declaration_refs:
        reasons.append("authority-scope-unverified")
        state = "UNVERIFIED"
    else:
        return None
    return {"state": state, "evidenceRefs": _refs(refs), "reasonCodes": reasons,
            "relevant": True}


def _evaluate_generic(norm, entries, operation_class, target_terms):
    classified = _classify_authority_entries(
        entries, operation_class, target_terms, norm.get("environment", ""))
    if not classified["relevant"]:
        return None
    if classified["hard"]:
        state, reason = "DENIED", "explicit-authority-prohibition"
    elif classified["positive"] and not classified["missing"]:
        state, reason = "MATCHED", "standing-approval-scope-matched"
    elif classified["positive"] and classified["missing"]:
        state, reason = "UNVERIFIED", "conflicting-authority"
    elif classified["stalePositive"] and not classified["missing"]:
        state, reason = "STALE", "stale-authority-evidence"
    elif classified["missing"]:
        state, reason = "MISSING", "authority-not-found-in-allowlist"
    else:
        state, reason = "UNVERIFIED", "authority-scope-unverified"
    return {"state": state, "evidenceRefs": _refs(classified["relevant"]),
            "reasonCodes": [reason], "relevant": True}


def _find_resolve_alternatives(entries, norm, operation_class):
    if operation_class not in ("write", "delete"):
        return []
    rows = []
    for entry in entries:
        rel = entry["path"].replace("\\", "/")
        leaf = rel.rsplit("/", 1)[-1].lower()
        if not rel.startswith(RESOLVE_RULES_DIR + "/"):
            continue
        if "/proposals/" in rel or leaf in {"agents-index.md", "map.md"} or leaf.endswith("-index.md"):
            continue
        if (RESOLVE_ALTERNATIVE_RE.search(entry["text"])
                and RESOLVE_STRONG_APPROVAL_RE.search(entry["context"])):
            rows.append(entry)
    if not rows:
        return []
    groups = {}
    for row in rows:
        groups.setdefault(row["path"], []).append(row)
    def group_score(item):
        path, group = item
        bonus = 20 if ("away-mode" in path.lower() or "no-question" in path.lower()) else 0
        return (len(group) + bonus, path)
    rows = max(groups.items(), key=group_score)[1]
    loopback = any(("loopback" in row["context"].lower() or "루프백" in row["context"])
                   for row in rows)
    alt_id = "local-loopback-contract-check" if loopback else "local-build-test-verification"
    return [{"id": alt_id,
             "kind": "loopback" if loopback else "local-test",
             "covers": "local-contract-only-not-hosted-mutation",
             "summary": "Run the approved local/loopback build, test, or contract verification lane; it does not prove the hosted mutation.",
             "evidenceRefs": _refs(rows, 4)}]


def _dedupe_keep_order(items, limit=None):
    out = []
    for item in items:
        if item and item not in out:
            out.append(item)
        if limit is not None and len(out) >= limit:
            break
    return out


def _safe_label(value):
    value = str(value or "").strip()
    if not value:
        return None
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,120}", value):
        return value
    return "sha256:" + hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:16]


def _resolve_error_output(code, root=None):
    return {"schemaVersion": "awx.resolve-question.v1",
            "lookupStatus": "INDETERMINATE",
            "authorityState": "UNVERIFIED",
            "evidenceRefs": [], "alternatives": [],
            "reasonCodes": [code],
            "laneAction": "HOLD_BLOCKED_LANE_ONLY",
            "deferredAskOnce": False,
            "scopeDigest": "",
            "root": _safe_label(root or "")}


def resolve_question(request=None, root=None, **overrides):
    """읽기 전용 승인·리소스 조회. 쓰기/네트워크/lease/승인 소비를 하지 않는다."""
    raw = {}
    try:
        if isinstance(request, str):
            raw["question"] = request
        elif request is not None:
            if not isinstance(request, dict):
                raise ResolveInputError("invalid-request-object")
            raw.update(request)
        for key, value in overrides.items():
            if value is not None:
                raw[key] = value
        if root is not None:
            raw["root"] = str(root)
        norm = _normalize_resolve_request(raw)
    except ResolveInputError as error:
        return _resolve_error_output(error.code, root)

    root_value = norm.get("root") or str(Path(__file__).resolve().parents[1])
    root_abs = os.path.abspath(os.path.expanduser(root_value))
    operation_class = _infer_operation_class(norm.get("operation", ""), norm.get("question", ""))
    target_terms = _resolve_target_terms(norm)
    paths = list(norm.get("paths", []))
    for token in _extract_path_tokens(norm.get("question", "")):
        if token not in paths:
            paths.append(token)
    target = norm.get("targetRef", "")
    if target and ("/" in target or "\\" in target or target.lower().startswith(
            (".env", ".secrets", "auth.json", "credentials", ".."))):
        if target not in paths:
            paths.append(target)
    path_rows, path_denials = _validate_resolve_paths(root_abs, paths)
    scope_seed = {
        "operation": norm.get("operation", ""), "operationClass": operation_class,
        "targetSha256": hashlib.sha256(target.encode("utf-8", "replace")).hexdigest()[:16],
        "environment": norm.get("environment", ""),
        "resourceIds": sorted(x.lower() for x in norm.get("resourceIds", [])),
        "approvedResourceIds": sorted(x.lower() for x in norm.get("approvedResourceIds", [])),
        "pathSha256": sorted(row["inputSha256"] for row in path_rows),
    }
    scope_digest = hashlib.sha256(json.dumps(
        scope_seed, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()

    def output(lookup, authority, refs, alternatives, reasons, deferred, extra=None):
        result = {"schemaVersion": "awx.resolve-question.v1",
                  "lookupStatus": lookup,
                  "authorityState": authority,
                  "evidenceRefs": _dedupe_keep_order(refs, RESOLVE_MAX_EVIDENCE),
                  "alternatives": alternatives,
                  "reasonCodes": _dedupe_keep_order(reasons, 12),
                  "laneAction": "CONTINUE_LANE" if authority == "MATCHED" else "HOLD_BLOCKED_LANE_ONLY",
                  "deferredAskOnce": bool(deferred),
                  "scopeDigest": scope_digest}
        operation_label = _safe_label(norm.get("operation", "") or operation_class)
        target_label = _safe_label(target)
        environment_label = _safe_label(norm.get("environment", ""))
        if operation_label:
            result["operation"] = operation_label
        if target_label:
            result["targetRef"] = target_label
        if environment_label:
            result["environment"] = environment_label
        if norm.get("taskId"):
            result["taskId"] = norm["taskId"]
        if norm.get("laneId"):
            result["laneId"] = norm["laneId"]
        if extra:
            result.update(extra)
        return result

    if path_denials:
        codes = _dedupe_keep_order(row["denied"] for row in path_denials)
        return output("INDETERMINATE", "DENIED", [], [], codes, False,
                      {"inputPathFindings": [{"inputSha256": row["inputSha256"],
                                               "denied": row["denied"]}
                                              for row in path_denials],
                       "scan": {"sourceCount": 0, "readBytes": 0, "openedEvidenceFiles": 0}})

    sources, source_skips, read_bytes = _collect_resolve_sources(root_abs)
    scan_meta = {"sourceCount": len(sources), "readBytes": read_bytes,
                 "openedEvidenceFiles": len(sources),
                 "sourceSkips": [{"path": _safe_label(row.get("path", "")),
                                  "reason": row.get("reason", "")} for row in source_skips[:12]],
                 "truncatedSources": [src["path"] for src in sources if src["truncated"]][:12]}
    if not sources:
        return output("NOT_FOUND", "UNVERIFIED", [], [],
                      ["no-allowlisted-sources"], False, {"scan": scan_meta})

    target_terms = _resolve_target_terms(norm)
    entries = _evidence_entries(sources, target_terms)
    declaration_refs, declared_resources = _resource_declarations(sources, norm)
    receipt_eval = _receipt_adapter(norm)
    evaluations = []
    if receipt_eval:
        evaluations.append(receipt_eval)
    loopback_eval = _evaluate_loopback_oauth(norm, entries, operation_class)
    pinecone_eval = _evaluate_pinecone(norm, entries, declaration_refs, operation_class)
    if loopback_eval:
        evaluations.append(loopback_eval)
    if pinecone_eval:
        evaluations.append(pinecone_eval)
    if not (loopback_eval and loopback_eval.get("state") in {"MATCHED", "DENIED"}) and not pinecone_eval:
        generic_eval = _evaluate_generic(norm, entries, operation_class, target_terms)
        if generic_eval:
            evaluations.append(generic_eval)

    chosen = None
    if any(row.get("state") == "DENIED" for row in evaluations):
        chosen = next(row for row in evaluations if row.get("state") == "DENIED")
    elif any(row.get("state") == "MATCHED" for row in evaluations):
        chosen = next(row for row in evaluations if row.get("state") == "MATCHED")
    elif any(row.get("state") == "STALE" for row in evaluations):
        chosen = next(row for row in evaluations if row.get("state") == "STALE")
    elif any(row.get("state") == "MISSING" for row in evaluations):
        chosen = next(row for row in evaluations if row.get("state") == "MISSING")
    elif evaluations:
        chosen = evaluations[0]

    evidence_refs = []
    reason_codes = []
    if chosen is not None:
        evidence_refs.extend(chosen.get("evidenceRefs", []))
        reason_codes.extend(chosen.get("reasonCodes", []))
    if receipt_eval and chosen is not receipt_eval:
        for code in receipt_eval.get("reasonCodes", []):
            if code not in reason_codes:
                reason_codes.append(code)
        for ref in receipt_eval.get("evidenceRefs", []):
            if ref not in evidence_refs:
                evidence_refs.append(ref)
    for row in declaration_refs:
        if row["ref"] not in evidence_refs:
            evidence_refs.append(row["ref"])
    if declared_resources:
        reason_codes.append("resource-declaration-observed")

    if chosen is None:
        authority = "MISSING" if declaration_refs else "UNVERIFIED"
        lookup = "FOUND" if declaration_refs else "NOT_FOUND"
        if declaration_refs:
            reason_codes.append("resource-declaration-only")
    else:
        authority = chosen.get("state", "UNVERIFIED")
        lookup = "FOUND" if chosen.get("relevant") or evidence_refs else "NOT_FOUND"
    if "conflicting-authority" in reason_codes:
        lookup = "INDETERMINATE"
    if any(row.get("reason") in {"total-read-cap", "rule-file-cap"} for row in source_skips):
        lookup = "INDETERMINATE"
        reason_codes.append("source-scan-bounded-incomplete")

    alternatives = []
    if authority != "MATCHED":
        alternatives = _find_resolve_alternatives(entries, norm, operation_class)
        if alternatives:
            reason_codes.append("approved-local-alternative-found")
    deferred = (norm.get("required", True) and authority in {"MISSING", "STALE", "UNVERIFIED"})
    extra = {"scan": scan_meta}
    if declared_resources:
        extra["declaredResources"] = declared_resources[:8]
    return output(lookup, authority, evidence_refs, alternatives, reason_codes, deferred, extra)


def _read_bounded_json_stream(stream, max_bytes=RESOLVE_INPUT_MAX_BYTES):
    try:
        if stream is None or (hasattr(stream, "isatty") and stream.isatty()):
            return {}, None
        data = stream.read(max_bytes + 1)
    except (OSError, ValueError):
        return None, "input-read-failed"
    if data in (None, "", b""):
        return {}, None
    raw = data if isinstance(data, bytes) else str(data).encode("utf-8", "replace")
    if len(raw) > max_bytes:
        return None, "input-too-large"
    try:
        obj = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return None, "invalid-input-json"
    if not isinstance(obj, dict):
        return None, "invalid-request-object"
    return obj, None


# ---------------------------------------------------------------------------
def _safe_console_streams():
    """cp949 콘솔 크래시와 파이프 캡처 mojibake를 함께 막는다.

    파이프/파일 리다이렉션(에이전트·도구가 읽는 경로)은 UTF-8로 고정한다 —
    읽는 쪽이 UTF-8 JSON을 기대하기 때문이다. 진짜 콘솔은 인코딩을 유지하고
    errors="replace"만 바꿔 비-CP949 문자(—, ✖ 등)의 UnicodeEncodeError를
    '?' 대체로 방어한다."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="replace")
            else:
                stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    _safe_console_streams()
    if argv[:1] == ['autoflow']:
        import lease_conflict_autoflow
        return lease_conflict_autoflow.main(argv[1:])
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=
                                 argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("autoflow", help="existing lease-conflict autoflow CLI (arguments forwarded unchanged)", add_help=False)

    b = sub.add_parser("budget", help="D30 라이브 상한 재집계·증액 판정")
    b.add_argument("--ledger", required=True)
    b.add_argument("--cap", type=int, default=10)

    le = sub.add_parser("log-evidence",
                        help="D31 requestHash별 phase/final-response")
    le.add_argument("--model", default="",
                    help="모델 id 또는 requestHash 패턴 (정규식)")
    le.add_argument("--since", required=True, help="HH:MM (KST)")
    le.add_argument("--until", required=True, help="HH:MM (KST)")
    le.add_argument("--log-dir", default="var/rag-launcher")
    le.add_argument("--log-glob",
                    default="chat-ui-vibe-listener-*.out.log")

    lw = sub.add_parser("lease-wait",
                        help="D32 겹침 lease 대기 (읽기 전용)")
    lw.add_argument("--paths", nargs="+", required=True)
    lw.add_argument("--max-min", default="auto",
                    help="auto(기본, 상대 상태로 예산) 또는 숫자 분")
    lw.add_argument("--interval", type=int, default=60)
    lw.add_argument("--dry-run", action="store_true")
    lw.add_argument("--enqueue", action="store_true",
                    help="대기표를 만들어 같은 대상 대기 세션과 순번 조정")
    lw.add_argument("--task", default=None,
                    help="내 taskId — 대기 중 heartbeat 갱신·대기표 기록")
    lw.add_argument("--locks-dir", default=None,
                    help="기본 <root>/__patch_drop__/source-edit-locks; "
                         "명시하면 그 폴더만 경량 스캔")
    lw.add_argument("--root", default=".",
                    help="repo root — 권위 lease 분류(heartbeat 반영)용")
    lw.add_argument("--wait-dir", default=None,
                    help="before.json/pending.json 저장 폴더 "
                         "(기본 <root>/var/lease-wait)")
    lw.add_argument("--wait-id", default=None,
                    help="대기 식별자 — before.json 재사용·추적용")
    lw.add_argument("--goal-revision", default=None)
    lw.add_argument("--plan-revision", default=None)
    lw.add_argument("--input-path", action="append", default=[],
                    help="재개 시 다시 비교할 비밀 아닌 test/config/plan 입력")

    sp = sub.add_parser("superseded",
                        help="D33 더 새 ledger 완료 여부")
    sp.add_argument("--ledger", required=True)

    rq = sub.add_parser("resolve-question",
                        help="질문 전 읽기 전용 승인·리소스 조회")
    rq.add_argument("--question", "--text", dest="question", default=None)
    rq.add_argument("--operation", "--action", dest="operation", default=None)
    rq.add_argument("--target", "--target-ref", dest="target_ref", default=None)
    rq.add_argument("--environment", "--env", dest="environment", default=None)
    rq.add_argument("--resource-id", dest="resource_ids", action="append", default=[])
    rq.add_argument("--approved-resource-id", dest="approved_resource_ids",
                    action="append", default=[])
    rq.add_argument("--path", dest="paths", action="append", default=[])
    rq.add_argument("--task-id", dest="task_id", default=None)
    rq.add_argument("--lane-id", dest="lane_id", default=None)
    rq.add_argument("--root", dest="root", default=None,
                    help="조회 루트 (기본: 이 스크립트의 상위 repo root)")
    rq.add_argument("--stdin-json", action="store_true",
                    help="stdin의 bounded JSON 요청을 읽는다")
    rq.add_argument("--input-json", default=None,
                    help="bounded JSON 문자열 또는 '-'(stdin)")
    rq.add_argument("--optional", dest="required", action="store_false", default=None,
                    help="필수 작업이 아니면 deferredAskOnce를 세우지 않는다")

    args = ap.parse_args(argv)
    if args.cmd == "budget":
        out = budget_eval(args.ledger, args.cap)
    elif args.cmd == "log-evidence":
        out = log_evidence(args.log_dir, args.model, args.since,
                           args.until, args.log_glob)
    elif args.cmd == "lease-wait":
        locks_dir = args.locks_dir or str(
            Path(args.root) / "__patch_drop__" / "source-edit-locks")
        wait_dir = args.wait_dir or str(
            Path(args.root) / "var" / "lease-wait")
        out = lease_wait(args.paths, locks_dir, args.max_min,
                         args.interval, args.dry_run, enqueue=args.enqueue,
                         task=args.task, root=args.root,
                         authoritative=args.locks_dir is None,
                         wait_dir=None if args.dry_run else wait_dir,
                         wait_id=args.wait_id,
                         context={"goalRevision": args.goal_revision,
                                  "planRevision": args.plan_revision,
                                  "inputPaths": args.input_path})
    elif args.cmd == "resolve-question":
        req, input_error = {}, None
        use_stdin = (args.stdin_json or args.input_json == "-"
                     or (args.question is None and args.input_json is None
                         and not sys.stdin.isatty()))
        if use_stdin:
            req, input_error = _read_bounded_json_stream(sys.stdin)
        elif args.input_json is not None:
            raw = args.input_json.encode("utf-8", "replace")
            if len(raw) > RESOLVE_INPUT_MAX_BYTES:
                input_error = "input-too-large"
            else:
                try:
                    req = json.loads(raw.decode("utf-8", errors="replace"))
                    if not isinstance(req, dict):
                        input_error = "invalid-request-object"
                except ValueError:
                    input_error = "invalid-input-json"
        if input_error:
            out = _resolve_error_output(input_error, args.root)
        else:
            req = dict(req or {})
            if args.question is not None:
                req["question"] = args.question
            if args.operation is not None:
                req["operation"] = args.operation
            if args.target_ref is not None:
                req["targetRef"] = args.target_ref
            if args.environment is not None:
                req["environment"] = args.environment
            if args.resource_ids:
                req["resourceIds"] = args.resource_ids
            if args.approved_resource_ids:
                req["approvedResourceIds"] = args.approved_resource_ids
            if args.paths:
                req["paths"] = args.paths
            if args.task_id is not None:
                req["taskId"] = args.task_id
            if args.lane_id is not None:
                req["laneId"] = args.lane_id
            if args.required is not None:
                req["required"] = args.required
            out = resolve_question(req, root=args.root)
    else:
        out = superseded_eval(args.ledger)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
