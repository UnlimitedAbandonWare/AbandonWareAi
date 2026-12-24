"""현재 Codex 대화의 저널 종료 → 로컬 Dot 카드 → 다음 입력에서 대조.

python -B scripts/awx_local_work_memory.py enable|status|disable
enable-project / disable-project로 이 작업본의 자동 등록과 동일 파일 재조회를 켜거나 끈다.
대화별 disable이 우선한다. 대화 원문, 외부 송신, 수신 ACK 없음.
"""
from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import re
import sys
import time

import awx_hyperconnect_relay as relay
import codex_work_checkpoint as ck

BASE = "var/awx-work-memory"
FLAG = b"awx.local-journal.v1\n"
TARGET = "chatgpt_dot"
RESULTS = {"verified", "partial", "blocked", "abandoned", "superseded"}


def _scope(root, session):
    ck.require(isinstance(session, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", session), "session-required")
    return ck.relative_path(ck.root_path(root), BASE + "/" + relay.sha256_hex(session.encode()))


PROJECT_FLAG = b"awx.local-project.v1\n"
TOOL_CAUSES = {"parser", "missing", "createprocess", "inaccessible", "nonzero"}
STOP_CAUSES = {"401", "403", "429", "blocked", "failed", "error", "timeout", "rate_limit", "quota_exhausted"}


def _project(root):
    return ck.relative_path(ck.root_path(root), BASE)


def _enabled(home):
    marker = ck.contents(home / "enabled")
    if ck.contents(home / "disabled") is not None:
        return False
    return marker == FLAG or (marker is None and ck.contents(home.parent / "project-enabled") == PROJECT_FLAG)


def set_project(root, active):
    base = _project(root)
    with relay.store_lock(base):
        flag = base / "project-enabled"
        value = ck.contents(flag)
        ck.require(value in (None, PROJECT_FLAG), "project-marker-mismatch")
        if active and value is None:
            relay.atomic_write_bytes(flag, PROJECT_FLAG)
        elif not active and value == PROJECT_FLAG:
            flag.unlink()


def _paths(values):
    # 파일명 일부나 대화 문구로 다른 작업을 고르지 않는다.
    return {relay.sha256_hex(os.path.normcase(p.replace("\\", "/")).encode())
            for p in values if isinstance(p, str) and p and not p.endswith(("/", "\\"))}


def _index(root, home, task, digest, signal, doc):
    base = home.parent
    if ck.contents(base / "project-enabled") != PROJECT_FLAG or not doc["plannedScope"]:
        return
    # 대화 로그는 격리하고 같은 파일을 다루는 작업에만 검증용 포인터를 남긴다.
    entry = dict(task=task, sha256=digest, signal=signal, owner=home.name, ended=doc["endedAtUtc"])
    with relay.store_lock(base):
        for key in _paths(doc["plannedScope"]):
            path = base / "scope" / key
            raw = ck.contents(path)
            if raw:
                old = relay.parse_strict_json(raw)
                if old == entry or old["ended"] >= entry["ended"]:
                    continue
            relay.atomic_write_bytes(path, relay.canonical_bytes(entry))


def _issues(doc, counts):
    issues = []
    if doc["result"] in {"partial", "blocked"}:
        issues.append("reported:" + doc["result"])
    for kind in ("hold", "lease_conflict"):
        if counts[kind]:
            issues.append(f"{kind}={counts[kind]}")
    return issues


def _journal(root, task):
    ck.require(isinstance(task, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", task), "task-id")
    relay.assert_secret_free(task)
    path = ck.relative_path(root, f"data/agent-handoff/codex-autonomy/{task}/journal.json")
    raw = ck.contents(path)
    ck.require(raw and len(raw) <= 256 * 1024, "journal-size")
    doc = relay.parse_strict_json(raw.decode("utf-8-sig"))
    ck.require(doc["schemaVersion"] == "awx.work_journal.v1" and doc["taskId"] == task, "journal-mismatch")
    return raw, doc


def _same_conversation(doc, session):
    return (isinstance(session, str) and session == os.environ.get("CODEX_THREAD_ID")
            and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", session.lower()) is not None
            and doc.get("desktopConversation") == session.lower())


def resume_in_conversation(root, task, session):
    # 재개 가능 여부는 체크포인트가 판정한다. 여기서는 저널의 대화 소유권만 확인한다.
    _, doc = _journal(root, task)
    return _same_conversation(doc, session)


def _source(root, task, home=None):
    if home is not None and home.name == "observations":
        ck.require(re.fullmatch(r"event-[a-f0-9]{32}", task), "invalid-event")
        raw = ck.contents(home / "source" / (task + ".json"))
        doc = relay.parse_strict_json(raw)
        issue = doc["issue"]
        ck.require(doc == {"id": task, "issue": issue} and
                   (issue in {"tool:" + c for c in TOOL_CAUSES} or
                    issue in {"stop:" + c for c in STOP_CAUSES}), "invalid-issue")
        return relay.sha256_hex(raw), "observed=" + issue, [issue], doc
    raw, doc = _journal(root, task)
    ck.require(doc["status"] == "closed" and doc["result"] in RESULTS, "journal-mismatch")
    counts = Counter(row["kind"] for row in doc["events"])
    summary = (f"reported={doc['result']} scope={len(doc['plannedScope'])} "
               f"change={counts['change']} verify={counts['verify']} hold={counts['hold']}")
    return relay.sha256_hex(raw), summary, _issues(doc, counts), doc


def _deliver(root, home, task, digest, summary, issues):
    observation = home.name == "observations"
    field = "observationSha256" if observation else "journalSha256"
    store, views = home / "store", home / "views"
    ck.no_links(store / "ledger.json")
    folder = ck.relative_path(views, "tasks/" + task)
    card = folder / "DOT_RELAY_chatgpt_dot.md"
    for path in (card, folder / "SIGNAL.json", views / "SIGNAL.json",
                 folder / "LATEST_HANDOFF.md", views / "LATEST_HANDOFF.md"):
        ck.no_links(path)
    ledger = relay.load_ledger(store)
    sid = ledger.get("latestByTask", {}).get(task)
    if sid:
        env = ledger["signals"][sid]["envelope"]
        ck.require(env["payload"][field] == digest and env["taskId"] == task
                   and env["payload"]["purpose"] == summary and env["signalId"] == sid, "journal-drift")
        if ledger["latestSignalId"] != sid:
            return "DUPLICATE", sid
    else:
        env = relay.build_signal_envelope(
            root, task_id=task, execution_id="close-" + digest, revision=1,
            actor_role="observation" if observation else "journal", actor_surface="codex_desktop", purpose=summary,
            latest_requirements=[], modified_files=[], completion_state="UNVERIFIED",
            receipts=[], design_deltas=[], open_issues=issues,
            next_action=("해당 실행의 실패 원인과 복구 여부 확인" if observation else
                         f"원본 대조 data/agent-handoff/codex-autonomy/{task}/journal.json"),
            observation_sha256=digest if observation else None,
            journal_sha256=None if observation else digest)
        sid = env["signalId"]
    record = ledger["signals"].get(sid, {})
    staged = record.get("relays", {}).get(TARGET)
    signal = relay.canonical_bytes(env)
    if not record or any(ck.contents(p / "SIGNAL.json") != signal for p in (folder, views)):
        result = relay.postprocess_and_store(root, store, views, env)
        ck.require(result["status"] in {"RECORDED", "DUPLICATE_SUPPRESSED"}, "store-conflict")
    if not staged or not card.is_file():
        relay.relay_to_targets(root, store, views, sid, [TARGET])
    # 주소는 저장된 임의 경로를 따르지 않고 현재 대화와 작업에서 다시 계산한다.
    current = relay.load_ledger(store)
    saved = current["signals"][sid]
    stamp = saved["relays"][TARGET]
    ck.require(current["latestSignalId"] == sid and saved["envelope"] == env
               and ck.digest(ck.contents(card)) == stamp["cardSha256"]
               and all(ck.contents(p / "SIGNAL.json") == signal for p in (folder, views)), "readback-mismatch")
    return ("DUPLICATE" if record else "REGISTERED"), sid


def _sync(root, home, task=None, *, offer=False):
    store = home / "store"
    ck.no_links(store / "ledger.json")
    pending = home / "pending.json"
    with relay.store_lock(home, timeout_sec=0.4):
        raw = ck.contents(pending)
        if raw:
            prior = relay.parse_strict_json(raw)
            restored = _complete(root, home, prior["task"], pending, prior["sha256"])
            if not offer and task is None:
                return restored
        if task is None:
            ledger = relay.load_ledger(store)
            if not ledger.get("latestSignalId"):
                return None
            task = ledger["signals"][ledger["latestSignalId"]]["envelope"]["taskId"]
        row = _complete(root, home, task, pending)
        if offer:
            # 훅에서 만든 출력과 작업 시작 CLI의 조회는 분리한다.
            last = home / "last-offer"
            if ck.contents(last) == row["signal"].encode():
                return None
            relay.atomic_write_bytes(last, row["signal"].encode())
        return row


def _complete(root, home, task, pending, expected=None):
    digest, summary, issues, doc = _source(root, task, home)
    if expected is not None:
        ck.require(expected == digest, "pending-drift")
    elif task not in relay.load_ledger(home / "store").get("latestByTask", {}):
        relay.atomic_write_bytes(pending, relay.canonical_bytes({"task": task, "sha256": digest}))
    status, sid = _deliver(root, home, task, digest, summary, issues)
    if home.name != "observations":
        _index(root, home, task, digest, sid, doc)
    pending.unlink(missing_ok=True)
    return {"status": status, "task": task, "summary": summary, "sha256": digest, "signal": sid}


def register(root, task):
    home = _scope(root, os.environ.get("CODEX_THREAD_ID"))
    if _enabled(home):
        return _sync(root, home, task)


def _describe(row):
    return f"로컬 보고(미검증) {row['summary']}. 관련될 때만 대조. 외부 수신 미확인."


def _checked(root, home, task, sid):
    # 재조회는 저장된 요약을 신뢰하지 않고 원본·신호·인계 카드를 대조한다.
    ck.no_links(home / "store/ledger.json")
    ledger = relay.load_ledger(home / "store")
    ck.require(ledger["latestByTask"][task] == sid, "signal-mismatch")
    record = ledger["signals"][sid]
    env = record["envelope"]
    digest, summary, issues, doc = _source(root, task, home)
    if home.name != "observations" and not _same_conversation(doc, os.environ.get("CODEX_THREAD_ID")):
        return None, None
    folder = ck.relative_path(home / "views", "tasks/" + task)
    field = "observationSha256" if home.name == "observations" else "journalSha256"
    ck.require(env["taskId"] == task and env["signalId"] == sid and
               env["payload"][field] == digest and env["payload"]["purpose"] == summary and
               ck.contents(folder / "SIGNAL.json") == relay.canonical_bytes(env) and
               ck.digest(ck.contents(folder / "DOT_RELAY_chatgpt_dot.md")) == record["relays"][TARGET]["cardSha256"],
               "lookup-mismatch")
    return {"task": task, "sha256": digest, "summary": summary, "signal": sid}, doc


def _match(root, home, paths):
    base = home.parent
    if ck.contents(base / "project-enabled") != PROJECT_FLAG:
        return
    candidates = []
    for key in _paths(paths):
        raw = ck.contents(base / "scope" / key)
        if raw:
            ref = relay.parse_strict_json(raw)
            # 더 최신이어도 다른 대화의 저장소는 열지 않는다.
            if ref.get("owner") == home.name:
                candidates.append(ref)
    if not candidates:
        return
    ref = max(candidates, key=lambda r: r["ended"])
    ck.require(relay.HEX64_RE.fullmatch(ref["owner"]), "invalid-owner")
    if not _enabled(home):
        return
    row, doc = _checked(root, home, ref["task"], ref["signal"])
    if row is None:
        return
    ck.require(row["sha256"] == ref["sha256"] and doc["endedAtUtc"] == ref["ended"]
               and _paths(paths) & _paths(doc["plannedScope"]), "scope-drift")
    return row


def _latest(root, home):
    ck.no_links(home / "store/ledger.json")
    ledger = relay.load_ledger(home / "store")
    sid = ledger.get("latestSignalId")
    if sid:
        return _checked(root, home, ledger["signals"][sid]["envelope"]["taskId"], sid)[0]


def lookup(root, paths, *, recover=False):
    """시작 CLI는 읽기만 한다. 새 저널을 열 때만 중단된 로컬 전달을 복구한다."""
    session = os.environ.get("CODEX_THREAD_ID")
    if not session:
        return
    home = _scope(root, session)
    if not _enabled(home):
        return
    if recover:
        for folder in (home, home / "observations"):
            if ck.contents(folder / "pending.json") is not None:
                _sync(root, folder)
    row = _match(root, home, paths) if paths else _latest(root, home)
    parts = [_describe(row)] if row else []
    observed = _latest(root, home / "observations")
    if observed:
        parts.append("최근 관측(해결 여부 미확인) " + observed["summary"])
    if parts:
        return " ".join(parts)


def observe(root, event, *, tool=None):
    session, turn = event.get("session_id"), event.get("turn_id")
    if (not session or session != os.environ.get("CODEX_THREAD_ID", session) or event.get("agent_id")
            or not isinstance(turn, str) or not turn or not isinstance(event.get("cwd"), str)
            or not event["cwd"] or not Path(event["cwd"]).resolve().is_relative_to(ck.root_path(root))):
        return
    home = _scope(root, session)
    if not _enabled(home):
        return
    if tool is not None:
        call = event.get("tool_use_id")
        if not call or tool not in TOOL_CAUSES or event.get("hook_event_name") != "PostToolUse":
            return
        issue = "tool:" + tool
    else:
        if event.get("hook_event_name") != "Stop":
            return
        call = None
        error = event.get("error")
        values = [event.get(k) for k in ("status", "reason", "stop_reason")]
        if isinstance(error, dict):
            values = [error.get(k) for k in ("status", "status_code", "statusCode", "code")] + values
        else:
            values.append(error)
        code = next((str(v).lower() for v in values if str(v).lower() in STOP_CAUSES), None)
        issue = "stop:" + code if code else None
    # 동일한 이벤트 중복 억제. 대화·명령·출력·실제 호출 식별자는 복사하지 않는다.
    key = relay.sha256_hex(relay.canonical_bytes([turn, call]))[:32]
    task = "event-" + key
    data = relay.canonical_bytes({"id": task, "issue": issue})
    if call is None:
        last = home / "last-stop.json"
        if ck.contents(last) != data:
            relay.atomic_write_bytes(last, data)
    if issue:
        obs = home / "observations"
        path = obs / "source" / (task + ".json")
        with relay.store_lock(obs, timeout_sec=0.4):
            raw = ck.contents(path)
            if raw is None:
                relay.atomic_write_bytes(path, data)
            else:
                ck.require(raw == data, "observation-drift")
        return _sync(root, obs, task)


REOFFER_DELAY_NS = 300 * 1_000_000_000


def _once(directory):
    """잠금 해제나 파일 교체 없이 빈 폴더의 최초 생성만 허용한다."""
    ck.no_links(directory)
    try:
        directory.mkdir()
        return True
    except FileExistsError:
        ck.no_links(directory)
        ck.require(directory.is_dir(), "invalid-offer-marker")
        return False


def reserve_session_offer(marker, turn, manual, legacy):
    """표시는 수신이 아닌 반환 시도다. 재제공은 새 턴에서만 허용한다."""
    retry = marker.with_name("retry-v1-" + marker.name.removeprefix("offered-v1-"))
    for path in (marker, retry):
        ck.no_links(path)
        ck.require(not path.exists() or path.is_dir(), "invalid-offer-marker")
    first = marker.is_dir()
    used = retry.is_dir()
    if manual:
        # 첫 수동 복구도 자동 재제공 기회를 소진한다. 그 뒤에는 명시 요청만 허용한다.
        if not (first or used or legacy):
            return False
        slot = None if used else retry
    elif used or legacy:
        return False
    elif not first:
        slot = marker
    elif time.time_ns() - marker.stat().st_mtime_ns < REOFFER_DELAY_NS:
        return False
    else:
        slot = retry
    turn_key = relay.sha256_hex(relay.canonical_bytes([marker.name, turn]))
    if not _once(marker.with_name("turn-v1-" + turn_key)):
        return False
    return slot is None or _once(slot)


def _journal_summary(doc, result):
    """기존 종료 저널의 분류·순서·단계 상태만 사용한다. 문구를 복사하지 않는다."""
    scope = {s.replace("\\", "/") for s in doc["plannedScope"] if isinstance(s, str)}
    memory = "scripts/awx_local_work_memory.py" in scope
    gate = "scripts/task_completion_gate.py" in scope
    subject = ("입력 훅과 세션 기억" if memory and gate else "세션 기억" if memory
               else "작업 재개와 입력 훅" if gate else "작업 저널" if "scripts/work_journal.py" in scope
               else "이전 작업")
    last, steps = {}, {}
    for pos, event in enumerate(doc["events"]):
        last[event["kind"]] = pos
        if "step" in event:
            step = event["step"]
            ck.require(isinstance(step["id"], str) and step["state"] in
                       ("ACTIVE", "PENDING", "INTERRUPTED", "DONE"), "invalid-step")
            steps[step["id"]] = step["state"]
    change = max(last.get("change", -1), last.get("external-change", -1))
    verify = last.get("verify", -1)
    if change >= 0:
        work = "변경 뒤 검증 기록 있음" if verify > change else "마지막 변경 뒤 검증 기록 없음"
    else:
        work = "검증 기록 있음" if verify >= 0 else "검증 기록 없음"
    if last.get("lease_conflict", -1) > last.get("lease_reclaim", -1):
        issue, check = "작업 소유권 충돌 기록", "편집 전 소유권 재확인"
    elif "INTERRUPTED" in steps.values():
        issue, check = "중단된 단계 있음", "기존 실행 상태와 재개 지점 확인"
    elif "hold" in last and last.get("recovery", -1) > last["hold"]:
        issue, check = "보류 후 복구 기록 있음", "보류 원인이 해소됐는지 확인"
    elif "hold" in last or doc["result"] == "blocked":
        issue, check = "보류 해소 여부 미확인", "보류 사유와 후속 근거 대조"
    elif doc["result"] in {"superseded", "abandoned"}:
        issue, check = "기존 작업 종료", "현재 지시와 후속 작업 확인"
    elif verify <= change:
        issue, check = "검증 결과 미확인", "현재 변경 범위에 맞는 검증 근거 확인"
    else:
        issue, check = "실제 통과 여부 미확인", "검증 기록과 결과 대조"
    return f"{subject} 인계({result}, 재검증 전) · {work} · {issue} · 다음 단계는 {check}"


# 더미 저널에서 명시한 코드만 고정된 문구로 바꾼다. 자유 형식 필드는 사용하지 않는다.
_REVIEW_CODES = {
    "goal": {"single_offer": "세션 기억 중복 방지", "resume": "명시적 작업 재개"},
    "checked": {"one_winner": "동시 입력에서 요약 한 건 반환", "revision": "체크포인트 버전 대조"},
    "hold": {"no_receipt": "실제 모델 수신 미확인", "busy": "잠금 충돌 미해결"},
    "next": {"interruption": "반환 직전 중단 시 누락 여부입니다.", "retry": "잠금 해제 후 버전 일치 여부입니다."},
}


def prepare_session_offer(root, session):
    """검증한 최신 종료 기록 한 건과 세션 안에서 사용할 중복 표시 경로를 반환한다."""
    if not session or session != os.environ.get("CODEX_THREAD_ID"):
        return None
    home = _scope(root, session)
    if not _enabled(home):
        return None
    path = home / "store/ledger.json"
    busy = (home / "pending.json", home / ".hyperconnect.lock", path.parent / ".hyperconnect.lock")
    if any(marker.exists() or marker.is_symlink() for marker in busy):
        return None
    raw = ck.contents(path)
    if raw is None:
        return None
    ledger = relay.parse_strict_json(raw)
    ck.require(ledger["schema"] == relay.LEDGER_SCHEMA, "ledger-schema")
    sid = ledger.get("latestSignalId")
    if not sid:
        return None
    ck.require(isinstance(sid, str) and re.fullmatch(r"[0-9a-f]{16}", sid), "signal-id")
    previous = ck.contents(home / "last-offer")
    record = ledger["signals"][sid]
    env = record["envelope"]
    ck.require(env["schema"] == relay.SCHEMA and env["actor"]["role"] == "journal"
               and env["actor"]["surface"] == "codex_desktop"
               and ck.contents(home / "views/SIGNAL.json") == relay.canonical_bytes(env)
               and relay.HEX64_RE.fullmatch(record["relays"][TARGET]["cardSha256"]), "incomplete-signal")
    row, doc = _checked(root, home, env["taskId"], sid)
    if row is None:
        return None
    ck.require(isinstance(doc["events"], list) and isinstance(doc["plannedScope"], list)
               and row["signal"] == sid and env["executionId"] == "close-" + row["sha256"], "invalid-journal")
    if (ck.contents(path) != raw or any(marker.exists() or marker.is_symlink() for marker in busy)
            or not _enabled(home) or ck.contents(home / "last-offer") != previous):
        return None
    if not _same_conversation(doc, session):
        return None
    # 모델에는 허용한 문구와 건수만 제공한다. 원문·경로·식별자·지문은 노출하지 않는다.
    result = {"verified": "검증 보고", "partial": "부분 완료", "blocked": "진행 보류",
              "abandoned": "중단", "superseded": "대체됨"}[doc["result"]]
    if "reviewHandoffV1" in doc:
        fields = doc["reviewHandoffV1"]
        ck.require(isinstance(fields, dict) and fields.keys() == _REVIEW_CODES.keys(), "handoff-fields")
        goal, checked, hold, next_step = (_REVIEW_CODES[k][fields[k]] for k in _REVIEW_CODES)
        text = (f"같은 대화의 인계 보고({result}, 재검증 전) · {goal} · {checked} · "
                f"{hold} · 다음 검토 항목은 {next_step}")
    else:
        text = _journal_summary(doc, result)
    key = relay.sha256_hex(relay.canonical_bytes(["offer-v1", sid, row["sha256"]]))
    return text, home / ("offered-v1-" + key), previous == sid.encode()


def recall(root, session):
    if not session or session != os.environ.get("CODEX_THREAD_ID", session):
        return None
    home = _scope(root, session)
    if not _enabled(home):
        return None
    notes = []
    for folder in (home / "observations", home):
        if not folder.is_dir():
            continue
        try:
            row = _sync(root, folder, offer=True)
            if row:
                notes.append(_describe(row) if folder == home else row["summary"] + "(해결 여부 미확인)")
        except Exception:
            notes.append("로컬 작업 기억 대조 HOLD")
    return " ".join(notes) or None


def main():
    root = Path(__file__).resolve().parents[1]
    home = _scope(root, os.environ.get("CODEX_THREAD_ID"))
    marker = home / "enabled"
    raw = ck.contents(marker)
    ck.require(raw in (None, FLAG), "marker-mismatch")
    off = home / "disabled"
    ck.require(ck.contents(off) in (None, FLAG), "disabled-marker-mismatch")
    if sys.argv[1:] in (["enable-project"], ["disable-project"]):
        set_project(root, sys.argv[1] == "enable-project")
    elif sys.argv[1:] == ["enable"]:
        home.mkdir(parents=True, exist_ok=True)
        if raw is None:
            with marker.open("xb") as stream:
                stream.write(FLAG)
        off.unlink(missing_ok=True)
    elif sys.argv[1:] == ["disable"]:
        if ck.contents(off) is None:
            relay.atomic_write_bytes(off, FLAG)
        if raw == FLAG:
            marker.unlink()
    elif sys.argv[1:] not in (["enable"], ["disable"], ["status"]):
        raise SystemExit(__doc__)
    ck.no_links(home / "store" / "ledger.json")
    ledger = relay.load_ledger(home / "store")
    obs = home / "observations"
    ck.no_links(obs / "store/ledger.json")
    print(json.dumps({"enabled": _enabled(home), "signals": len(ledger["signals"]),
                      "project": ck.contents(home.parent / "project-enabled") == PROJECT_FLAG,
                      "observations": len(relay.load_ledger(obs / "store")["signals"]),
                      "observationPending": (obs / "pending.json").is_file(),
                      "stopObserved": (home / "last-stop.json").is_file(),
                      "pending": (home / "pending.json").is_file(),
                      "offeredLatest": bool(ledger.get("latestSignalId")) and
                      ck.contents(home / "last-offer") == ledger["latestSignalId"].encode()}))


if __name__ == "__main__":
    main()
