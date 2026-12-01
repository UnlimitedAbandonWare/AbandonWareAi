"""Single-owner hourly tick digest for the GrokBot helper lane.

Reads bounded SAFE metadata only: work_journal journals, checkpoint cycle
records, relay queue JSONL cursors, the grokbot sessions index, and an optional
operator snapshot JSON. It dedupes immutable IDs and mutable result revisions,
keeps incremental byte cursors,
and atomically publishes state.json / current_status.md / report.md under
data/agent-handoff/grokbot-hourly/.

It never executes commands, spawns jobs, touches the network, kills processes,
or mutates queues. Snapshot text is untrusted metadata, never instructions.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import uuid
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_work_checkpoint as ck  # digest/contents/write_json/root_path/relative_path/no_links
import work_journal as wj           # BASE/SCHEMA/KINDS constants reused

SCHEMA = "awx.grokbot-tick-digest.v1"
DEFAULT_OWNER = "GrokBot-t333u-digest"
STATE_DIR = "data/agent-handoff/grokbot-hourly"
JOURNAL_BASE = wj.BASE  # data/agent-handoff/codex-autonomy
QUEUE_FILES = (
    "data/agent-relay/queue.jsonl",
    "data/agent-relay/inbox.jsonl",
    "data/agent-relay/closes.jsonl",
    "data/agent-relay/SENT.jsonl",
)
SESSIONS_INDEX = "data/agent-handoff/grokbot/sessions_index.json"
OUTCOMES = ("DONE", "PARTIAL", "NOT_RUN", "BLOCKED", "UNKNOWN")
KST = timezone(timedelta(hours=9), name="KST")
MAX_PROCESSED_IDS = 512
MAX_JOURNAL_SCAN = 64
MAX_CYCLE_SCAN = 64
MAX_CYCLES_PER_TASK = 8
MAX_NEW_LINES = 256
MAX_LINE_BYTES = 256 * 1024
MAX_READ_BYTES = 4 * 1024 * 1024
MAX_ITEMS = 64
MAX_FACTS = 64
MAX_TEXT = 500
MAX_PARSE_CACHE = 256
_HEX64_RE = re.compile(r"[0-9a-f]{64}")
API_CALL_CAP = 10
NO_RETRY_STATUSES = (401, 403, 429)
EXIT_OK, EXIT_USAGE, EXIT_CONFLICT, EXIT_ERROR = 0, 2, 7, 1

# 비밀 계열 필드명은 메타데이터에서 제외한다(부분 문자열 매치).
_DENY_PARTS = ("token", "secret", "password", "passwd", "apikey", "api_key",
               "authorization", "cookie", "credential", "bearer",
               "client_secret", "private_key", "qrcode", "passphrase")
_DENY_EXACT = {"qr", "pin", "otp", "totp", "seed", "auth", "set-cookie",
               "x-api-key", "privatekey"}
_MASK_RES = (
    (re.compile(r"Bearer\s+[A-Za-z0-9._\-+/=]{8,}"), "Bearer <redacted>"),
    (re.compile(r"sk-[A-Za-z0-9]{8,}"), "sk-<redacted>"),
    (re.compile(r"https?://[^\s/@:]+:[^\s/@]+@"), "https://<redacted>@"),
    (re.compile(r"([?&](?:token|key|sig|signature|code)=)[^&\s]+", re.I),
     r"\1<redacted>"),
)


def _iso(dt):
    return dt.isoformat() if isinstance(dt, datetime) else None


def _parse_ts(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _denied_key(key):
    low = str(key).lower()
    return low in _DENY_EXACT or any(part in low for part in _DENY_PARTS)


def _clean_text(value, stats, limit=MAX_TEXT):
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", str(value))
    for pattern, repl in _MASK_RES:
        new = pattern.sub(repl, text)
        if new != text:
            stats["redactedValues"] += 1
            text = new
    return text[:limit]


def _sanitize(obj, stats, depth=0):
    """메타데이터 형태만 유지: 비밀 계열 키 제거, 문자열 마스크, 깊이/길이 제한."""
    if depth > 6:
        stats["droppedFields"] += 1
        return None
    if isinstance(obj, dict):
        out = {}
        for key, value in list(obj.items())[:64]:
            if _denied_key(key):
                stats["droppedFields"] += 1
                continue
            out[str(key)[:80]] = _sanitize(value, stats, depth + 1)
        return out
    if isinstance(obj, (list, tuple)):
        return [_sanitize(v, stats, depth + 1) for v in list(obj)[:64]]
    if isinstance(obj, str):
        return _clean_text(obj, stats)
    if isinstance(obj, (int, float, bool)) or obj is None:
        return obj
    return _clean_text(repr(obj), stats, 200)


def _bounded_read(path, limit=MAX_READ_BYTES):
    with path.open("rb") as stream:
        return stream.read(limit)


def _load_json_file(path, stats, counter, info=None, fail_cache=None,
                    cache_key=None):
    """size/mtime 시그니처가 같으면 지난 역직렬화 실패를 재시도하지 않는다."""
    try:
        info = info if info is not None else path.stat()
    except OSError:
        stats[counter] += 1
        return None
    sig = "{}:{}".format(info.st_size, info.st_mtime_ns)
    if fail_cache is not None and cache_key is not None \
            and fail_cache.get(cache_key) == sig:
        stats[counter] += 1          # 실패 자체는 매 틱 동일하게 집계한다
        stats["parseCacheHits"] += 1
        return None
    try:
        raw = ck.contents(path) if info.st_size <= ck.MAX_BYTES \
            else _bounded_read(path)
    except OSError:
        stats[counter] += 1
        return None
    if raw is None:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        stats[counter] += 1
        if fail_cache is not None and cache_key is not None:
            fail_cache[cache_key] = sig
        return None
    if fail_cache is not None and cache_key is not None:
        fail_cache.pop(cache_key, None)
    return parsed


def _valid_result(data, checkpoint=False):
    """Reject incomplete observations; no observation is not a failed check."""
    if not isinstance(data, dict) or not isinstance(data.get("status"), str) \
            or not data["status"].strip():
        return False
    if not checkpoint:
        return True
    code = data.get("verificationExitCode")
    return (code is None or type(code) is int) \
        and (data["status"] != "verified" or code == 0)


def _result_revision(data, fields):
    """Hash result metadata separately from its baseline, never report prose.

    A revision is an observation, not proof of progress or goal completion.
    Missing baseline fields stay missing; the digest cannot verify their writer.
    """
    baseline_fields = ("manifestSha256", "plannedScope", "goalId", "goalRevision",
                       "sourceSnapshotHash", "environmentId", "buildHash",
                       "configHash", "route", "inputHash")
    def fingerprint(names):
        value = {key: data[key] for key in names if key in data}
        raw = json.dumps(value, sort_keys=True, ensure_ascii=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return {"baseline": fingerprint(baseline_fields),
            "observation": fingerprint(fields)}


def _dedupe_items(items, processed, revisions, stats):
    """Keep bounded entity IDs and the last valid result of mutable entities.

    Legacy ID-only state is primed without replay. Missing/invalid source reads
    never replace an entity's last valid revision with an empty observation.
    """
    processed = list(dict.fromkeys(processed))
    seen = set(processed)
    revisions = {key: value for key, value in revisions.items()
                 if key in seen and isinstance(value, dict)
                 and set(value) == {"baseline", "observation"}
                 and all(isinstance(v, str) and _HEX64_RE.fullmatch(v)
                         for v in value.values())}
    fresh = []
    for item in items:
        entity = item["id"]
        revision = item.get("revision")
        previous = revisions.get(entity)
        changed = revision is not None and previous is not None and revision != previous
        if entity not in seen or changed:
            if changed:
                item["changeKind"] = ("baseline-change" if revision["baseline"] !=
                                      previous["baseline"] else "revision")
                if item["changeKind"] == "baseline-change":
                    item["detail"] = "baseline-change; revalidation-required; " + item["detail"]
            fresh.append(item)
        else:
            stats["dedupedSkipped"] += 1
        if entity in seen and changed:
            processed.remove(entity)
        if entity not in seen or changed:
            processed.append(entity)
        seen.add(entity)
        if revision is not None:
            revisions[entity] = revision
    processed = processed[-MAX_PROCESSED_IDS:]
    return fresh, processed, {key: revisions[key] for key in processed if key in revisions}


def scan_journals(root, stats, limit=MAX_JOURNAL_SCAN, fail_cache=None):
    """codex-autonomy 저널 메타데이터(최신 mtime 순, 상한 bounded)."""
    items = []
    base = ck.relative_path(root, JOURNAL_BASE)
    if not base.is_dir():
        return items
    candidates = []
    for task in base.iterdir():
        if not task.is_dir():
            continue
        journal = task / "journal.json"
        try:
            info = journal.stat()
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode):
            candidates.append((info.st_mtime, task.name, journal, info))
    for _mtime, task_id, journal, info in sorted(
            candidates, key=lambda c: (c[0], c[1]), reverse=True)[:limit]:
        ref = JOURNAL_BASE + "/" + task_id + "/journal.json"
        data = _load_json_file(journal, stats, "journalParseErrors",
                               info=info, fail_cache=fail_cache, cache_key=ref)
        stats["journalsScanned"] += 1
        if not _valid_result(data) or data.get("schemaVersion") != wj.SCHEMA:
            if data is not None:
                stats["journalParseErrors"] += 1
            continue
        items.append({
            "id": "journal:" + str(data.get("taskId") or task_id),
            "kind": "journal", "at": data.get("updatedAtUtc"),
            "ref": ref,
            "detail": "{}/{}/{}".format(data.get("agent"), data.get("status"),
                                        data.get("result")),
            "revision": _result_revision(data, ("status", "result")),
        })
    return items


def scan_cycles(root, stats, limit=MAX_CYCLE_SCAN, fail_cache=None):
    """태스크 디렉터리 안 checkpoint.json 사이클 메타데이터."""
    items = []
    base = ck.relative_path(root, JOURNAL_BASE)
    if not base.is_dir():
        return items
    for task in sorted(base.iterdir(), key=lambda p: p.name):
        if not task.is_dir() or len(items) >= limit:
            continue
        cycles = []
        for d in task.iterdir():
            if not d.is_dir():
                continue
            checkpoint = d / "checkpoint.json"
            try:
                cinfo = checkpoint.stat()
            except OSError:
                continue
            if stat.S_ISREG(cinfo.st_mode):
                cycles.append((cinfo.st_mtime, d, checkpoint, cinfo))
        for _mtime, cycle, checkpoint, cinfo in sorted(
                cycles, key=lambda c: c[0],
                reverse=True)[:MAX_CYCLES_PER_TASK]:
            if len(items) >= limit:
                break
            ref = (JOURNAL_BASE + "/" + task.name + "/" + cycle.name
                   + "/checkpoint.json")
            data = _load_json_file(checkpoint, stats, "cycleParseErrors",
                                   info=cinfo, fail_cache=fail_cache,
                                   cache_key=ref)
            stats["cyclesScanned"] += 1
            if not _valid_result(data, checkpoint=True):
                if data is not None:
                    stats["cycleParseErrors"] += 1
                continue
            items.append({
                "id": "cycle:" + task.name + "/" + cycle.name,
                "kind": "checkpoint", "at": data.get("updatedAtUtc"),
                "ref": ref,
                "detail": "status={} exit={}".format(
                    data.get("status"), data.get("verificationExitCode")),
                "revision": _result_revision(data, ("status", "verificationExitCode",
                                                     "logSha256")),
            })
    return items


def scan_queue_file(root, rel, prior, stats, max_lines=MAX_NEW_LINES):
    """JSONL 증분 커서: 회전/절단 감지, 파싱 실패 시 오프셋 미진행."""
    path = ck.relative_path(root, rel)
    cursor = {"offset": 0, "size": 0, "mtimeUtc": None, "sig": None,
              "resetReason": None, "parseError": None, "pending": False}
    if not path.is_file():
        return [], cursor
    info = path.stat()
    size = info.st_size
    cursor["size"] = size
    cursor["mtimeUtc"] = _iso(datetime.fromtimestamp(info.st_mtime, timezone.utc))
    records, position = [], 0
    with path.open("rb") as stream:
        cursor["sig"] = hashlib.sha256(stream.read(4096)).hexdigest()[:24]
        if isinstance(prior, dict) and prior.get("size") == size \
                and prior.get("mtimeUtc") == cursor["mtimeUtc"] \
                and prior.get("sig") == cursor["sig"]:
            return [], dict(prior, parseError=None,
                            pending=prior.get("pending", False))
        offset = prior.get("offset", 0) if isinstance(prior, dict) else 0
        offset = offset if type(offset) is int and offset >= 0 else 0
        if isinstance(prior, dict):
            if size < offset:
                cursor["resetReason"] = "truncated"
                offset = 0
            elif prior.get("sig") and prior.get("sig") != cursor["sig"]:
                cursor["resetReason"] = "rotated-signature"
                offset = 0
        position = offset
        stream.seek(offset)
        while len(records) < max_lines:
            line = stream.readline(MAX_LINE_BYTES + 1)
            if not line:
                break
            if len(line) > MAX_LINE_BYTES and not line.endswith(b"\n"):
                cursor["parseError"] = "oversize-line"
                break
            try:
                record = json.loads(line.decode("utf-8", errors="replace"))
            except ValueError:
                cursor["parseError"] = "bad-json-line"
                break
            if not isinstance(record, dict):
                cursor["parseError"] = "non-object-line"
                break
            position = stream.tell()  # 성공적으로 파싱된 바이트만 진행
            records.append(record)
        if len(records) >= max_lines and stream.read(1):
            cursor["pending"] = True
    if cursor["parseError"]:
        stats["queueParseErrors"] += 1
    cursor["offset"] = position
    stats["queueLinesNew"] += len(records)
    stats["queueFilesRead"] += 1
    return records, cursor


def _record_id(record, rel):
    for key in ("id", "msgId", "messageId", "uuid", "ts", "at", "time"):
        value = record.get(key)
        if isinstance(value, (str, int, float)) and str(value):
            return "q:" + str(value)[:80]
    raw = json.dumps(record, sort_keys=True, ensure_ascii=True)[:4096]
    return "qsha:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def scan_sessions_index(root, stats, fail_cache=None):
    path = ck.relative_path(root, SESSIONS_INDEX)
    if not path.is_file():
        return None
    data = _load_json_file(path, stats, "sessionsParseErrors",
                           fail_cache=fail_cache, cache_key=SESSIONS_INDEX)
    if not isinstance(data, dict):
        return None
    stats["sessionsIndexRead"] = 1
    return {
        "id": "sessions:" + str(data.get("generatedAtUtc") or "unknown"),
        "kind": "sessions-index", "at": data.get("generatedAtUtc"),
        "ref": SESSIONS_INDEX,
        "detail": "sessions={} topics={} obs={}".format(
            data.get("totalSessions"), data.get("totalTopics"),
            data.get("totalObservations")),
    }


def classify_health(snapshot, state, now_kst):
    """PID 단독·전송단절은 healthy/dead 증거가 아니다."""
    health = snapshot.get("health") if isinstance(snapshot, dict) else None
    health = health if isinstance(health, dict) else {}
    as_of = _parse_ts(health.get("asOfKst")) or _parse_ts(snapshot.get("snapshotAtKst"))
    stale = bool(as_of and (now_kst - as_of) > timedelta(days=1))
    evidence = [str(v)[:160] for v in (health.get("evidence") or [])[:8]]
    if health.get("transportDisconnected"):
        return {"classification": "unknown",
                "basis": "transport-disconnect-not-dead-not-replaced",
                "dead": False, "replaced": False, "stale": stale,
                "asOfKst": _iso(as_of), "evidence": evidence}
    if health.get("observedActive") and health.get("taskCompleteAtKst"):
        return {"classification": "stale" if stale else "active",
                "basis": "task-complete+corroboration", "dead": False,
                "replaced": False, "stale": stale,
                "asOfKst": _iso(as_of), "evidence": evidence}
    if health.get("pidAlive"):
        return {"classification": "unknown",
                "basis": "pid-alone-not-healthy", "dead": False,
                "replaced": False, "stale": stale,
                "asOfKst": _iso(as_of), "evidence": evidence}
    return {"classification": "unknown", "basis": "no-health-evidence",
            "dead": False, "replaced": False, "stale": stale,
            "asOfKst": _iso(as_of), "evidence": evidence}


def api_budget(snapshot, stats):
    spend = snapshot.get("apiSpend") if isinstance(snapshot, dict) else None
    spend = spend if isinstance(spend, dict) else {}
    try:
        observed = int(spend.get("observedCalls") or 0)
    except (TypeError, ValueError):
        observed = 0
    observed = max(0, observed)
    statuses = [s for s in (spend.get("statuses") or []) if isinstance(s, int)]
    no_retry = sorted({s for s in statuses if s in NO_RETRY_STATUSES})
    return {"cap": API_CALL_CAP, "observed": observed,
            "counted": min(observed, API_CALL_CAP), "over": observed > API_CALL_CAP,
            "statuses": sorted(set(statuses))[:16], "noRetryStatuses": no_retry,
            "retry": "never" if no_retry else "none-needed"}


def plan_action(fresh, health, snapshot):
    kinds = {item.get("signalKind") or item.get("kind") for item in fresh}
    triggers = sorted(kinds & {"dotask", "source", "error"})
    if triggers:
        return "propose-devin", "propose-devin:focused signals=" + ",".join(triggers)
    if health.get("stale"):
        return "propose-devin", "propose-devin:stale-health>1d"
    return "noop", "noop"


def _atomic_write_text(path, text):
    ck.no_links(path)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def status_lines(state, fresh, facts, stats):
    counts = state["counts"]
    lines = [
        "# grokbot-hourly tick digest",
        "owner: {}".format(state["owner"]),
        "runId: {}".format(state["runId"]),
        "stage: {}".format(state["stage"]),
        "outcome: {}".format(state["outcome"]),
        "updateKST: {}".format(state["updateKST"]),
        "snapshotAtKst: {}".format(state.get("snapshotAtKst")),
        "health: {} ({})".format(state["health"]["classification"],
                                 state["health"]["basis"]),
        "healthStale>1d: {}".format(state["health"]["stale"]),
        "dailyHealth: {} {}".format(
            "claimed" if stats.get("dailyHealthClaimed") else "already-claimed-or-none",
            state["lastDailyHealth"].get("kstDate")),
        "nextAction: {}".format(state["nextAction"]),
        "apiBudget: observed={} counted={}/{} over={} retry={}".format(
            state["apiBudget"]["observed"], state["apiBudget"]["counted"],
            state["apiBudget"]["cap"], state["apiBudget"]["over"],
            state["apiBudget"]["retry"]),
        "newItems: {} dedupedSkipped: {}".format(
            len(fresh), counts.get("dedupedSkipped", 0)),
        "scanned: journals={} cycles={} queueFiles={} queueLines={} sessionsIdx={} signals={}".format(
            counts.get("journalsScanned", 0), counts.get("cyclesScanned", 0),
            counts.get("queueFilesRead", 0), counts.get("queueLinesNew", 0),
            counts.get("sessionsIndexRead", 0), counts.get("signalsRead", 0)),
        "parseErrors: {} droppedFields: {} redacted: {}".format(
            counts.get("journalParseErrors", 0) + counts.get("cycleParseErrors", 0)
            + counts.get("queueParseErrors", 0) + counts.get("sessionsParseErrors", 0),
            counts.get("droppedFields", 0), counts.get("redactedValues", 0)),
        "notRun: {} dotGoal: {}".format(len(state.get("notRun", [])),
                                        state.get("dotGoal")),
    ]
    if fresh:
        lines.append("-- evidence:")
        lines += ["- {} {} {}".format(i["id"], i["kind"], i.get("detail") or "")
                  for i in fresh[:6]]
    if facts:
        lines.append("-- facts (snapshot, dated):")
        lines += ["- " + f for f in facts[:6]]
    return lines[:30]


def report_text(state, fresh, facts, stats):
    lines = [
        "외부 API: 0 (digest makes no network calls; snapshot apiSpend "
        "observed={} counted={}/{})".format(
            state["apiBudget"]["observed"], state["apiBudget"]["counted"],
            state["apiBudget"]["cap"]),
        "# grokbot-hourly digest report",
        "VERDICT: {}".format(state["outcome"]),
        "owner: {} runId: {} stage: {}".format(
            state["owner"], state["runId"], state["stage"]),
        "updateKST: {} snapshotAtKst: {}".format(
            state["updateKST"], state.get("snapshotAtKst")),
        "nextAction: {}".format(state["nextAction"]),
        "",
        "## snapshot facts (dated snapshot claims, not fresh live checks)",
    ]
    lines += ["- " + f for f in facts] or ["- (none)"]
    lines += [
        "",
        "## health",
        "- classification: {} ({}) dead={} replaced={} stale={}".format(
            state["health"]["classification"], state["health"]["basis"],
            state["health"]["dead"], state["health"]["replaced"],
            state["health"]["stale"]),
        "- dailyHealth kstDate: {} claimedThisTick: {}".format(
            state["lastDailyHealth"].get("kstDate"),
            bool(stats.get("dailyHealthClaimed"))),
        "",
        "## dedupe and cursors",
        "- processedIds={} newItems={} dedupedSkipped={}".format(
            len(state["lastProcessedIds"]), len(fresh),
            state["counts"].get("dedupedSkipped", 0)),
    ]
    for rel, cur in sorted(state["fileOffsets"].items()):
        lines.append("- {} offset={} size={} reset={} parseError={} pending={}".format(
            rel, cur.get("offset"), cur.get("size"), cur.get("resetReason"),
            cur.get("parseError"), cur.get("pending")))
    lines += ["", "## fresh items (bounded metadata)"]
    lines += ["- {} {} {} {}".format(i["id"], i["kind"], i.get("at"), i.get("detail") or "")
              for i in fresh[:MAX_ITEMS]] or ["- (none)"]
    lines += [
        "",
        "## NOT_RUN / unknown",
        "- dotGoal: {}".format(state.get("dotGoal")),
    ]
    lines += ["- " + n for n in state.get("notRun", [])]
    lines += [
        "",
        "## notes",
        "- no autoexec/network/jobspawn/kill/queue from this wrapper",
        "- no healthy-runtime restart at 09:00 or any tick; proposals only",
        "- parent cheap master recipe: hourly single-owner digest over existing"
        " journal/checkpoint/queue metadata; unknown stays NOT_RUN",
    ]
    return "\n".join(lines) + "\n"


def run_tick(root, owner=DEFAULT_OWNER, state_dir=STATE_DIR, snapshot=None,
             now=None, max_journals=MAX_JOURNAL_SCAN, max_cycles=MAX_CYCLE_SCAN,
             max_lines=MAX_NEW_LINES, dry_run=False):
    stats = {"journalParseErrors": 0, "cycleParseErrors": 0,
             "queueParseErrors": 0, "sessionsParseErrors": 0,
             "journalsScanned": 0, "cyclesScanned": 0, "queueFilesRead": 0,
             "queueLinesNew": 0, "sessionsIndexRead": 0, "signalsRead": 0,
             "dedupedSkipped": 0, "droppedFields": 0, "redactedValues": 0,
             "dailyHealthClaimed": 0, "parseCacheHits": 0}
    root = ck.root_path(root)
    sdir = ck.relative_path(root, state_dir)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now_kst = now.astimezone(KST)
    today = now_kst.date().isoformat()
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    snapshot = _sanitize(snapshot, stats) or {}

    state_path = sdir / "state.json"
    prior, prior_note, prior_sha = None, "absent", None
    if state_path.is_file():
        raw = ck.contents(state_path)
        prior_sha = ck.digest(raw) if raw else None
        try:
            prior = json.loads(raw) if raw else None
        except ValueError:
            prior, prior_note = None, "corrupt-reset"
    if isinstance(prior, dict) and prior.get("schemaVersion") == SCHEMA:
        old_owner = prior.get("owner")
        if old_owner and old_owner != owner:
            return {"status": "refused", "reason": "owner-conflict",
                    "owner": old_owner, "stateSha256": prior_sha,
                    "published": False, "exit": EXIT_CONFLICT}
        processed = [str(v)[:120] for v in prior.get("lastProcessedIds") or []]
        processed = processed[-MAX_PROCESSED_IDS:]
        revisions = prior.get("lastProcessedRevisions")
        revisions = revisions if isinstance(revisions, dict) else {}
        offsets = prior.get("fileOffsets") if isinstance(prior.get("fileOffsets"), dict) else {}
        last_daily = prior.get("lastDailyHealth") if isinstance(prior.get("lastDailyHealth"), dict) else {}
        cache = prior.get("parseFailCache")
        fail_cache = ({str(k)[:160]: str(v)[:80] for k, v in cache.items()
                       if isinstance(v, str)}
                      if isinstance(cache, dict) else {})
    else:
        if prior is not None and prior_note == "absent":
            prior_note = "schema-mismatch-reset"
        processed, offsets, last_daily, revisions, fail_cache = [], {}, {}, {}, {}

    items = []
    items += scan_journals(root, stats, max_journals, fail_cache=fail_cache)
    items += scan_cycles(root, stats, max_cycles, fail_cache=fail_cache)
    sessions = scan_sessions_index(root, stats, fail_cache=fail_cache)
    if sessions:
        items.append(sessions)
    new_offsets = {}
    for rel in QUEUE_FILES:
        records, cursor = scan_queue_file(root, rel, offsets.get(rel), stats, max_lines)
        new_offsets[rel] = cursor
        for record in records:
            items.append({"id": _record_id(record, rel), "kind": "queue",
                          "at": record.get("at") or record.get("ts"),
                          "ref": rel,
                          "detail": str(record.get("kind") or record.get("type") or "")[:64]})
    for rel, cur in (offsets or {}).items():
        new_offsets.setdefault(rel, cur)
    signals = []
    for sig in (snapshot.get("signals") or [])[:MAX_ITEMS]:
        if isinstance(sig, dict) and sig.get("id"):
            signals.append(sig)
    stats["signalsRead"] = len(signals)
    for sig in signals:
        items.append({"id": "sig:" + str(sig["id"])[:80],
                      "kind": "signal",
                      "signalKind": str(sig.get("kind") or "info")[:40],
                      "at": sig.get("at"), "ref": "snapshot",
                      "detail": str(sig.get("summary") or "")[:160]})
    facts = [_clean_text(f, stats) for f in
             (snapshot.get("facts") or [])[:MAX_FACTS] if str(f).strip()]
    not_run = [_clean_text(n, stats, 200) for n in
               (snapshot.get("notRun") or [])[:MAX_ITEMS] if str(n).strip()]

    fresh, processed, revisions = _dedupe_items(items, processed, revisions, stats)

    health = classify_health(snapshot, prior or {}, now_kst)
    budget = api_budget(snapshot, stats)
    action, next_action = plan_action(fresh, health, snapshot)
    if last_daily.get("kstDate") != today:
        last_daily = {"kstDate": today, "verdict": health["classification"],
                      "basis": health["basis"], "evidence": health["evidence"][:4]}
        stats["dailyHealthClaimed"] = 1
    scanned = (stats["journalsScanned"] + stats["cyclesScanned"]
               + stats["queueFilesRead"] + stats["sessionsIndexRead"])
    parse_errors = (stats["journalParseErrors"] + stats["cycleParseErrors"]
                    + stats["queueParseErrors"] + stats["sessionsParseErrors"])
    # 실행자 exit 코드는 결과를 증명하지 않는다 — 수집된 증거가 verdict를 정한다.
    if scanned == 0 and not fresh and not signals:
        outcome = "NOT_RUN"
    elif parse_errors or not_run:
        outcome = "PARTIAL"
    else:
        outcome = "DONE"

    state = {
        "schemaVersion": SCHEMA, "owner": owner,
        "runId": uuid.uuid4().hex, "stage": "publish", "outcome": outcome,
        "updatedAtUtc": _iso(now), "updateKST": _iso(now_kst),
        "snapshotAtKst": snapshot.get("snapshotAtKst"),
        "dotGoal": str(snapshot.get("dotGoal") or "UNKNOWN")[:200],
        "lastProcessedIds": processed, "fileOffsets": new_offsets,
        "lastProcessedRevisions": revisions,
        "parseFailCache": dict(list(fail_cache.items())[-MAX_PARSE_CACHE:]),
        "lastDailyHealth": last_daily,
        "evidence": fresh[:MAX_ITEMS], "facts": facts,
        "notRun": not_run, "nextAction": next_action,
        "apiBudget": budget, "health": health, "counts": dict(stats),
        "priorState": {"note": prior_note, "sha256": prior_sha},
    }
    status = "\n".join(status_lines(state, fresh, facts, stats)) + "\n"
    report = report_text(state, fresh, facts, stats)
    published = False
    if not dry_run:
        sdir.mkdir(parents=True, exist_ok=True)
        ck.write_json(state_path, state)
        _atomic_write_text(sdir / "current_status.md", status)
        _atomic_write_text(sdir / "report.md", report)
        published = True
    return {"status": "ok", "exit": EXIT_OK, "outcome": outcome,
            "action": action, "published": published, "state": state,
            "statusText": status, "reportText": report, "stats": dict(stats)}


def main(argv=None):
    parser = argparse.ArgumentParser(description="single-owner grokbot tick digest")
    parser.add_argument("--root", default=".")
    parser.add_argument("--state-dir", default=STATE_DIR)
    parser.add_argument("--owner", default=DEFAULT_OWNER)
    parser.add_argument("--snapshot", default=None,
                        help="snapshot JSON path, or '-' for stdin")
    parser.add_argument("--now", default=None, help="ISO timestamp override")
    parser.add_argument("--max-journals", type=int, default=MAX_JOURNAL_SCAN)
    parser.add_argument("--max-cycles", type=int, default=MAX_CYCLE_SCAN)
    parser.add_argument("--max-lines", type=int, default=MAX_NEW_LINES)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    snapshot = {}
    if args.snapshot:
        try:
            raw = sys.stdin.read() if args.snapshot == "-" else Path(args.snapshot).read_bytes()
            snapshot = json.loads(raw)
        except (OSError, ValueError) as error:
            print(json.dumps({"status": "error", "reason": "snapshot-unreadable",
                              "detail": str(error)[:160]}))
            return EXIT_USAGE
    now = _parse_ts(args.now) if args.now else None
    try:
        result = run_tick(args.root, owner=args.owner, state_dir=args.state_dir,
                          snapshot=snapshot, now=now, max_journals=args.max_journals,
                          max_cycles=args.max_cycles, max_lines=args.max_lines,
                          dry_run=args.dry_run)
    except ck.CheckpointError as error:
        print(json.dumps({"status": "error", "reason": str(error)}))
        return EXIT_USAGE
    except OSError as error:
        print(json.dumps({"status": "error", "reason": "io:" + str(error)[:160]}))
        return EXIT_ERROR
    summary = {k: result[k] for k in ("status", "exit", "published")
               if k in result}
    if result.get("outcome"):
        summary["outcome"] = result["outcome"]
    if result.get("reason"):
        summary["reason"] = result["reason"]
    print(json.dumps(summary, ensure_ascii=True))
    return result["exit"]


if __name__ == "__main__":
    sys.exit(main())
