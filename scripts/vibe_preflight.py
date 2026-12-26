"""vibe_preflight - one-call session-startup cockpit (stdlib only, read-only).

Collapses the 4-8 shell calls agents make at session start into a single
<500ms probe. Checks (all observations, never guesses, never mutations):

  contextPack   data/agent-handoff/toolopt1101-context-pack/CONTEXT_PACK.md
  memsync       shared-memory heartbeat/state + SHARED_MEMORY/OUTBOX mtimes
  leases        __patch_drop__/source-edit-locks/*.lock (active/expired)
  journals      data/agent-handoff/codex-autonomy/*/journal.json in_progress
  liveState     data/agent-handoff/LIVE_STATE.md freshness
  codexSession  newest ~/.codex/sessions rollout token_count (tail read)
  activePack    optional --active-pack: in-process CONTEXT_PACK staleness
                digest (same verdict as build_codex_context_pack --check)
  toolPick      optional --with-tool-pick "<ask>": in-process dot_tool_pick
                digest (same pick as dot_tool_pick.py "<ask>", no subprocess)
  live18180     optional --check-live HTTP probe of the primary surface

Usage: python -B scripts/vibe_preflight.py [--json] [--root DIR]
       [--codex-home DIR] [--check-live] [--live-url URL]
       [--active-pack] [--with-tool-pick "<ask>"]
Exit 0 always; degraded surfaces are fields, not exit codes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from datetime import datetime, timezone, timedelta

KST = timezone(timedelta(hours=9))
TAIL_BYTES = 262144
JOURNAL_HEAD = 768
CAP_TEXT = 160


def _now():
    return datetime.now(timezone.utc)


def _age_min(mtime):
    return round((time.time() - mtime) / 60.0, 1)


def _read_json(path, cap=524288):
    try:
        if os.stat(path).st_size > cap:
            return None
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _file_row(path):
    row = {"present": path.is_file()}
    if not row["present"]:
        return row
    try:
        stat = path.stat()
        row["bytes"] = stat.st_size
        row["ageMin"] = _age_min(stat.st_mtime)
    except OSError as exc:
        row["error"] = type(exc).__name__
    return row


def _sha12(path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    except OSError:
        return None


def check_context_pack(root):
    path = root / "data/agent-handoff/toolopt1101-context-pack/CONTEXT_PACK.md"
    row = _file_row(path)
    row["status"] = "ok" if row.get("present") else "warn"
    if row["present"]:
        row["sha256"] = _sha12(path)
        if row.get("ageMin", 0) > 60:
            row["status"] = "warn"
            row["reason"] = "stale>60m"
    return row


def check_memsync(root):
    h = root / "data/agent-handoff"
    hb_raw = _read_json(h / "shared-memory/heartbeat.json")
    st_raw = _read_json(h / "shared-memory/state.json")
    hb = hb_raw if isinstance(hb_raw, dict) else {}
    state = st_raw if isinstance(st_raw, dict) else {}
    row = {
        "status": "ok",
        "heartbeatTs": hb.get("ts"),
        "heartbeatPid": hb.get("pid"),
        "version": hb.get("version"),
        "stateEntries": (state.get("stats") or {}).get("entries")
        if isinstance(state.get("stats"), dict) else None,
        "grokSessionChanged": (h / "GROK_SESSION_CHANGED.flag").is_file(),
        "sharedMemory": _file_row(h / "SHARED_MEMORY.md"),
        "memoryForDot": _file_row(h / "MEMORY_FOR_DOT.md"),
        "dotOutbox": _file_row(h / "DOT_OUTBOX.md"),
    }
    if (hb_raw is not None and not isinstance(hb_raw, dict)) or (
            st_raw is not None and not isinstance(st_raw, dict)):
        row["status"] = "warn"
        row["reason"] = "memsync-malformed-json"
    elif not hb and not state:
        row["status"] = "warn"
        row["reason"] = "memsync-state-absent"
    return row


def _lease_state(path, now):
    try:
        import risk_tier_oracle
    except ImportError:
        from scripts import risk_tier_oracle  # type: ignore
    state, _doc = risk_tier_oracle.lease_state_for_lock(path, now=now)
    return state


def check_leases(root):
    row = {"status": "ok", "lockDir": "__patch_drop__/source-edit-locks",
           "active": 0, "expired": 0, "unreadable": 0, "total": 0,
           "sampleTopics": []}
    lock_root = root / row["lockDir"]
    try:
        locks = sorted(p for p in lock_root.iterdir() if p.suffix == ".lock")
    except OSError:
        row["status"] = "ok"
        row["note"] = "lock-dir-absent"
        return row
    now = _now()
    for lock in locks:
        row["total"] += 1
        state = _lease_state(lock, now)
        row[state] = row.get(state, 0) + 1
        if len(row["sampleTopics"]) < 5 and state != "expired":
            row["sampleTopics"].append(lock.name[:60])
    return row


def _top_level_fields(head):
    """Extract depth-1 status/agent/endedAtUtc without matching nested dicts."""
    found = {}
    i, n, depth = 0, len(head), 0
    while i < n and len(found) < 3:
        ch = head[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth <= 0:
                break
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        elif ch == '"' and depth == 1:
            j = head.find('"', i + 1)
            while j != -1 and head[j - 1] == "\\":
                j = head.find('"', j + 1)
            if j == -1:
                break
            key = head[i + 1:j]
            k = j + 1
            while k < n and head[k] in " \t\r\n":
                k += 1
            if k < n and head[k] == ":":
                k += 1
                while k < n and head[k] in " \t\r\n":
                    k += 1
                if key == "events":
                    break
                if key in ("status", "agent", "endedAtUtc") and k < n:
                    if head[k] == '"':
                        v_end = head.find('"', k + 1)
                        while v_end != -1 and head[v_end - 1] == "\\":
                            v_end = head.find('"', v_end + 1)
                        if v_end != -1:
                            found[key] = head[k + 1:v_end]
                            i = v_end
                            i += 1
                            continue
                    elif head[k:k + 4] == "null":
                        found[key] = None
                        i = k + 3
            i = j
        elif ch == '"':
            j = head.find('"', i + 1)
            while j != -1 and head[j - 1] == "\\":
                j = head.find('"', j + 1)
            if j == -1:
                break
            i = j
        i += 1
    return found


def _journal_status(path):
    """Fast raw head-read skipping closed journals before parsing fields."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except OSError:
        return {"status": None, "agent": None, "ended": False}
    try:
        raw = os.read(fd, JOURNAL_HEAD)
    except OSError:
        return {"status": None, "agent": None, "ended": False}
    finally:
        os.close(fd)
    if b'"in_progress"' not in raw and (
        b'"status"' in raw or len(raw) < JOURNAL_HEAD
    ):
        return {"status": None, "agent": None, "ended": False}
    fields = _top_level_fields(raw.decode("utf-8", "replace"))
    status = fields.get("status")
    agent = fields.get("agent")
    ended = bool(fields.get("endedAtUtc"))
    if status == "in_progress" or "status" not in fields:
        doc = _read_json(path)
        if isinstance(doc, dict):
            events = doc.get("events")
            scope = doc.get("plannedScope")
            return {
                "status": doc.get("status", status),
                "agent": doc.get("agent", agent),
                "ended": bool(doc.get("endedAtUtc")),
                "purpose": doc.get("purpose"),
                "updatedAtUtc": doc.get("updatedAtUtc"),
                "startedAtUtc": doc.get("startedAtUtc"),
                "eventCount": len(events) if isinstance(events, list) else 0,
                "scopeCount": len(scope) if isinstance(scope, list) else 0,
            }
    return {"status": status, "agent": agent, "ended": ended}


def _parse_journal_time(value):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _purpose_key(value):
    return " ".join(str(value or "").split()).casefold()


def _journal_mtime(path):
    try:
        return datetime.fromtimestamp(os.path.getmtime(path), timezone.utc)
    except OSError:
        return None


def check_journals(root):
    row = {"status": "ok", "inProgress": 0, "agents": [], "sample": [],
           "liveRecentCount": 0, "staleOver14dCount": 0, "ageUnknownCount": 0,
           "staleThresholdDays": 14,
           "duplicatePurposeGroups": [], "duplicatePurposeGroupCount": 0,
           "duplicatePurposeRows": 0, "duplicatePurposeBasis": "normalized-exact-purpose",
           "resumeCandidates": [], "resumeCandidateCount": 0,
           "resumeCandidateBasis": "latest-in-progress-per-normalized-purpose"}
    base = root / "data/agent-handoff/codex-autonomy"
    try:
        entries = [(e.name, os.path.join(e.path, "journal.json"))
                   for e in os.scandir(base) if e.is_dir()]
    except OSError:
        row["note"] = "journal-dir-absent"
        return row
    jpaths = [p for _, p in entries]
    if len(jpaths) > 200:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=32) as pool:
            statuses = list(pool.map(_journal_status, jpaths, chunksize=128))
    else:
        statuses = [_journal_status(p) for p in jpaths]
    hits = []
    now = _now()
    stale_before = now - timedelta(days=14)
    for (name, path), meta in zip(entries, statuses):
        status = meta.get("status")
        agent = meta.get("agent")
        if status != "in_progress" or meta.get("ended"):
            continue
        row["inProgress"] += 1
        updated_at = _parse_journal_time(meta.get("updatedAtUtc"))
        started_at = _parse_journal_time(meta.get("startedAtUtc"))
        file_mtime = _journal_mtime(path)
        if updated_at:
            updated, age_basis = updated_at, "updatedAtUtc"
        elif started_at:
            updated, age_basis = started_at, "startedAtUtc"
        else:
            updated, age_basis = file_mtime, "fileMtime" if file_mtime else None
        age_days = (round((now - updated).total_seconds() / 86400.0, 1)
                    if updated else None)
        if updated is None:
            row["ageUnknownCount"] += 1
            age_class = "unknown"
        elif updated <= stale_before:
            row["staleOver14dCount"] += 1
            age_class = "staleOver14d"
        else:
            row["liveRecentCount"] += 1
            age_class = "liveRecent"
        hits.append({
            "taskId": name,
            "agent": agent,
            "purposeKey": _purpose_key(meta.get("purpose")),
            "updated": updated,
            "updatedAtUtc": updated_at.isoformat() if updated_at else None,
            "observedAtUtc": updated.isoformat() if updated else None,
            "ageBasis": age_basis,
            "ageDays": age_days,
            "ageClass": age_class,
            "eventCount": int(meta.get("eventCount") or 0),
            "scopeCount": int(meta.get("scopeCount") or 0),
        })
    for hit in sorted(hits, key=lambda h: h["taskId"]):
        if hit["agent"] and hit["agent"] not in row["agents"]:
            row["agents"].append(hit["agent"])
        if len(row["sample"]) < 5:
            row["sample"].append(hit["taskId"][:60])
    row["agents"] = row["agents"][:8]

    purpose_groups = {}
    for hit in hits:
        if hit["purposeKey"]:
            purpose_groups.setdefault(hit["purposeKey"], []).append(hit)
    duplicate_groups = []
    for key, group in purpose_groups.items():
        if len(group) < 2:
            continue
        ordered = sorted(group, key=lambda h: (h["updated"] or datetime.min.replace(tzinfo=timezone.utc),
                                               h["taskId"]), reverse=True)
        duplicate_groups.append({
            "purposeSha256": hashlib.sha256(key.encode("utf-8")).hexdigest()[:12],
            "count": len(group),
            "newestTaskId": ordered[0]["taskId"],
            "taskIds": sorted(h["taskId"] for h in group)[:5],
            "truncated": len(group) > 5,
        })
    duplicate_groups.sort(key=lambda g: (-g["count"], g["purposeSha256"]))
    row["duplicatePurposeGroupCount"] = len(duplicate_groups)
    row["duplicatePurposeRows"] = sum(g["count"] for g in duplicate_groups)
    row["duplicatePurposeGroups"] = duplicate_groups[:8]
    row["duplicatePurposeGroupsTruncated"] = max(0, len(duplicate_groups) - 8)

    latest_by_purpose = {}
    for hit in hits:
        key = hit["purposeKey"] or ("task:" + hit["taskId"])
        current = latest_by_purpose.get(key)
        sort_key = hit["updated"] or datetime.min.replace(tzinfo=timezone.utc)
        if current is None or sort_key > (current[0]["updated"] or datetime.min.replace(tzinfo=timezone.utc)):
            latest_by_purpose[key] = (hit, len(purpose_groups.get(hit["purposeKey"], ())) or 1)
    candidates = sorted(latest_by_purpose.values(),
                        key=lambda pair: (pair[0]["updated"] or datetime.min.replace(tzinfo=timezone.utc),
                                          pair[0]["taskId"]), reverse=True)
    row["resumeCandidateCount"] = len(candidates)
    row["resumeCandidates"] = [{
        "taskId": hit["taskId"],
        "agent": hit["agent"],
        "updatedAtUtc": hit["updatedAtUtc"],
        "observedAtUtc": hit["observedAtUtc"],
        "ageBasis": hit["ageBasis"],
        "ageDays": hit["ageDays"],
        "ageClass": hit["ageClass"],
        "eventCount": hit["eventCount"],
        "scopeCount": hit["scopeCount"],
        "duplicatePurposeRowCount": group_size,
    } for hit, group_size in candidates[:8]]
    row["resumeCandidatesTruncated"] = max(0, len(candidates) - 8)
    return row


def check_live_state(root):
    row = _file_row(root / "data/agent-handoff/LIVE_STATE.md")
    row["status"] = "ok" if row.get("present") else "warn"
    return row


def _newest_rollout(sessions):
    try:
        years = sorted((p for p in sessions.iterdir() if p.is_dir()),
                       key=lambda p: p.name, reverse=True)
    except OSError:
        return None
    for year in years[:2]:
        try:
            months = sorted((p for p in year.iterdir() if p.is_dir()),
                            key=lambda p: p.name, reverse=True)
        except OSError:
            continue
        for month in months[:2]:
            try:
                days = sorted((p for p in month.iterdir() if p.is_dir()),
                              key=lambda p: p.name, reverse=True)
            except OSError:
                continue
            for day in days[:3]:
                try:
                    files = sorted(day.glob("rollout-*.jsonl"),
                                   key=lambda p: p.stat().st_mtime,
                                   reverse=True)
                except OSError:
                    continue
                if files:
                    return files[0]
    return None


def _tail_tokens(path):
    try:
        size = path.stat().st_size
        with open(path, "rb") as fh:
            fh.seek(max(0, size - TAIL_BYTES))
            tail = fh.read().decode("utf-8", "replace")
    except OSError as exc:
        return {"status": "locked", "error": type(exc).__name__}
    info = None
    for line in reversed(tail.splitlines()):
        if '"token_count"' not in line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        payload = obj.get("payload")
        if isinstance(payload, dict) and payload.get("type") == "token_count":
            info = payload
            break
    if not isinstance(info, dict) or not isinstance(info.get("info"), dict):
        return {"status": "no-token-events"}
    body = info["info"]
    last_u = body.get("last_token_usage")
    total_u = body.get("total_token_usage")
    rate_limits = info.get("rate_limits")
    rate = rate_limits.get("primary") if isinstance(rate_limits, dict) else None
    last = last_u.get("total_tokens") if isinstance(last_u, dict) else None
    total = total_u.get("total_tokens") if isinstance(total_u, dict) else None
    window = body.get("model_context_window")
    row = {"status": "ok", "lastTokens": last, "totalTokens": total,
           "contextWindow": window,
           "rateUsedPercent": (rate.get("used_percent")
                               if isinstance(rate, dict) else None)}
    if (isinstance(last, (int, float)) and not isinstance(last, bool)
            and isinstance(window, (int, float))
            and not isinstance(window, bool) and window > 0):
        row["contextUsedPercent"] = round(100.0 * last / window, 1)
    return row


def check_codex_session(codex_home):
    sessions = codex_home / "sessions"
    row = {"status": "ok", "sessionsDir": str(sessions)}
    if not sessions.is_dir():
        row.update(status="warn", reason="sessions-dir-absent")
        return row
    rollout = _newest_rollout(sessions)
    if rollout is None:
        row.update(status="warn", reason="no-rollout-files")
        return row
    row["file"] = rollout.name
    row.update(_tail_tokens(rollout))
    return row


def _is_local_http_url(url, urlparse_mod):
    parsed = urlparse_mod.urlsplit(str(url))
    host = (parsed.hostname or "").lower()
    return (parsed.scheme in ("http", "https")
            and host in ("127.0.0.1", "localhost", "::1"))


def check_live(url, timeout):
    from urllib import parse as urlparse
    from urllib import request as urlrequest
    from urllib.error import HTTPError, URLError
    if not _is_local_http_url(url, urlparse):
        return {"status": "warn", "up": False,
                "error": "non-local-url-blocked", "ms": 0}

    class _LocalOnlyRedirect(urlrequest.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            target = urlparse.urljoin(req.full_url, str(newurl))
            if not _is_local_http_url(target, urlparse):
                raise HTTPError(target, code, "non-local-redirect-blocked",
                                headers, fp)
            return super().redirect_request(
                req, fp, code, msg, headers, target)

    start = time.monotonic()
    try:
        if getattr(urlrequest.urlopen, "__module__", "") == "urllib.request":
            resp_ctx = urlrequest.build_opener(
                _LocalOnlyRedirect()).open(url, timeout=timeout)
        else:
            resp_ctx = urlrequest.urlopen(url, timeout=timeout)
        with resp_ctx as resp:
            final_url = resp.geturl() if hasattr(resp, "geturl") else url
            if final_url and not _is_local_http_url(final_url, urlparse):
                return {"status": "warn", "up": False,
                        "error": "non-local-redirect-blocked",
                        "ms": round((time.monotonic() - start) * 1000)}
            code = resp.getcode()
        return {"status": "ok", "up": True, "code": code,
                "ms": round((time.monotonic() - start) * 1000)}
    except HTTPError as exc:
        ms = round((time.monotonic() - start) * 1000)
        if exc.msg == "non-local-redirect-blocked":
            return {"status": "warn", "up": False, "code": exc.code,
                    "error": "non-local-redirect-blocked", "ms": ms}
        return {"status": "ok", "up": True, "code": exc.code, "ms": ms}
    except (URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return {"status": "warn", "up": False,
                "error": str(reason)[:CAP_TEXT],
                "ms": round((time.monotonic() - start) * 1000)}


def tool_pick_route(doc):
    if not isinstance(doc, dict):
        return {"intent": None, "skill": None, "routeSource": "none"}
    raw_skill = doc.get("skill")
    if isinstance(raw_skill, dict):
        skill = raw_skill.get("name")
    elif isinstance(raw_skill, str):
        skill = raw_skill.strip() or None
    else:
        skill = None
    intent = doc.get("intent")
    fallback = doc.get("routerFallback")
    match_status = str(doc.get("matchStatus") or "").strip()
    primary = str(fallback.get("primary") or "").strip() if isinstance(fallback, dict) else ""
    fallback_resolved = (isinstance(fallback, dict) and fallback.get("status") == "resolved"
                         and bool(primary))
    fallback_owned = fallback_resolved and (
        raw_skill is None
        or (match_status in ("static-no-match-atf-hit", "static-and-atf-no-match")
            and skill == primary)
    )
    if fallback_owned:
        return {"intent": intent or fallback.get("intent"),
                "skill": primary, "routeSource": "router-fallback"}
    source = "static" if skill else "none"
    return {"intent": intent, "skill": skill, "routeSource": source}


def check_tool_pick(root, ask, for_agent=None, uaw_cached_only=True):
    """In-process dot_tool_pick digest — same pick as the CLI, no subprocess."""
    try:
        try:
            from dot_tool_pick import pick as _pick
        except ModuleNotFoundError:
            from scripts.dot_tool_pick import pick as _pick
    except ModuleNotFoundError:
        return {"status": "skip", "reason": "dot-tool-pick-module-absent"}
    try:
        doc = _pick(Path(root), str(ask or ""), for_agent=for_agent,
                    uaw_cached_only=uaw_cached_only)
    except TypeError:
        try:
            doc = _pick(Path(root), str(ask or ""), for_agent=for_agent)
        except Exception as exc:
            return {"status": "warn", "reason": type(exc).__name__}
    except Exception as exc:
        return {"status": "warn", "reason": type(exc).__name__}
    if not isinstance(doc, dict):
        return {"status": "warn", "reason": "pick-returned-non-dict"}
    route = tool_pick_route(doc)
    preflight = doc.get("preflight")
    command = preflight.get("nextCommand") if isinstance(preflight, dict) else doc.get("primaryCommand")
    row = {"status": "ok",
           "intent": route["intent"],
           "triggerId": doc.get("triggerId"),
           "skill": route["skill"],
           "routeSource": route["routeSource"],
           "primaryCommand": str(command or "")[:160],
           "routeMode": doc.get("routeMode"),
           "verifiedExisting": bool(doc.get("verifiedExisting")),
           "executionStatus": doc.get("executionStatus") or "NOT_RUN"}
    missing = doc.get("missingPaths")
    if missing:
        row["missingPaths"] = missing[:4]
    return row


def check_active_pack(root, codex_home):
    """In-process CONTEXT_PACK staleness digest (cache=False -> zero writes)."""
    try:
        try:
            from build_codex_context_pack import pack_digest
        except ModuleNotFoundError:
            from scripts.build_codex_context_pack import pack_digest
    except ModuleNotFoundError:
        return {"status": "skip", "reason": "pack-builder-module-absent"}
    pack = root / "data/agent-handoff/toolopt1101-context-pack/CONTEXT_PACK.md"
    try:
        digest = pack_digest(root, Path(codex_home) / "skills", pack,
                             cache=False)
    except Exception as exc:
        return {"status": "warn", "reason": type(exc).__name__}
    row = {"status": "ok", "check": digest["check"],
           "sources": digest["sources"]}
    if digest["stale"]:
        row["staleTop"] = digest["staleTop"]
    if digest["check"] != "FRESH":
        row["status"] = "warn"
    return row


def check_historical_knowledge(root, ask=None, targets=None, max_bytes=1200):
    """In-process dev_knowledge_catalog lookup (<15ms, zero git subprocesses)."""
    if not ask and not targets:
        return {"status": "skip", "reason": "pass --with-historical-knowledge <ask>"}
    try:
        try:
            from dev_knowledge_catalog import query_catalog
        except ModuleNotFoundError:
            from scripts.dev_knowledge_catalog import query_catalog
    except ModuleNotFoundError:
        return {"status": "skip", "reason": "dev-knowledge-catalog-absent"}
    try:
        res = query_catalog(
            Path(root),
            ask=str(ask or ""),
            targets=list(targets or ()),
            limit=3,
            max_bytes=max_bytes,
        )
    except Exception as exc:
        return {"status": "warn", "reason": type(exc).__name__}
    if res.get("status") == "catalog-missing":
        return {"status": "skip", "reason": "catalog-absent"}
    if res.get("status") != "ok":
        return {"status": "warn", "reason": str(res.get("status") or "catalog-error")}
    return {
        "status": "ok",
        "totalMatched": int(res.get("totalMatched") or 0),
        "warnings": list(res.get("warnings") or []),
        "entries": [
            {
                "id": e.get("id"),
                "validityClass": e.get("validityClass"),
                "sourceFreshness": e.get("sourceFreshness"),
                "summary": e.get("summary"),
                "reuseGuidance": e.get("reuseGuidance"),
            }
            for e in (res.get("entries") or [])
        ],
        "bytes": int(res.get("bytes") or 0),
    }


def collect(root, codex_home, live_url=None, live_timeout=1.5,
            tool_pick=None, active_pack=False, for_agent=None,
            uaw_cached_only=True, risk_tier=None,
            historical_knowledge=None, knowledge_targets=None):
    skipped = []
    checks = {
        "contextPack": check_context_pack(root),
        "memsync": check_memsync(root),
        "leases": check_leases(root),
        "journals": check_journals(root),
        "liveState": check_live_state(root),
        "codexSession": check_codex_session(codex_home),
    }
    checks["toolPick"] = (
        check_tool_pick(root, tool_pick, for_agent,
                        uaw_cached_only=uaw_cached_only)
        if tool_pick is not None
        else {"status": "skip",
              "reason": "pass --with-tool-pick <ask>"})
    hk_ask = historical_knowledge if historical_knowledge is not None else tool_pick
    checks["historicalKnowledge"] = check_historical_knowledge(
        root, hk_ask, targets=knowledge_targets)
    checks["activePack"] = (check_active_pack(root, codex_home) if active_pack
                            else {"status": "skip",
                                  "reason": "pass --active-pack"})
    if live_url and risk_tier != "LOW":
        checks["live18180"] = check_live(live_url, live_timeout)
    elif risk_tier == "LOW":
        skipped.append("live18180")
        checks["live18180"] = {"status": "skip",
                               "reason": "risk-tier LOW fast path"}
    else:
        checks["live18180"] = {"status": "skip",
                               "reason": "pass --check-live to probe"}
    warn = any(c.get("status") in ("warn", "error", "locked", "no-token-events")
               for c in checks.values())
    result = {"schemaVersion": "awx.vibe-preflight.v1",
              "generatedAt": _now().isoformat(),
              "root": str(root), "verdict": "WARN" if warn else "OK",
              "checks": checks}
    if risk_tier is not None:
        result["riskTier"] = risk_tier
        result["skippedChecks"] = skipped
    return result


def _mark(check):
    return {"ok": "OK  ", "warn": "WARN", "skip": "SKIP",
            "locked": "WARN", "no-token-events": "WARN"}.get(
        check.get("status"), "????")


def _line_context_pack(c):
    if not c.get("present"):
        return "context-pack  WARN missing"
    extra = " sha256:" + str(c.get("sha256"))
    return "context-pack  %s age=%sm%s" % (_mark(c), c.get("ageMin"), extra)


def _line_memsync(c):
    flag = "flag" if c.get("grokSessionChanged") else "no-flag"
    return "memsync      %s hb=%s pid=%s v%s %s" % (
        _mark(c), c.get("heartbeatTs"), c.get("heartbeatPid"),
        c.get("version"), flag)


def _line_leases(c):
    return "leases       %s total=%s active=%s expired=%s unreadable=%s" % (
        _mark(c), c.get("total"), c.get("active"),
        c.get("expired"), c.get("unreadable"))


def _line_journals(c):
    return ("journals     %s in_progress=%s agents=%s liveRecentCount=%s "
            "staleOver14dCount=%s duplicatePurposeGroups=%s resumeCandidates=%s") % (
        _mark(c), c.get("inProgress"), ",".join(c.get("agents") or ["-"]),
        c.get("liveRecentCount"), c.get("staleOver14dCount"),
        c.get("duplicatePurposeGroupCount"), c.get("resumeCandidateCount"))


def _line_live_state(c):
    return "live-state   %s age=%sm" % (_mark(c), c.get("ageMin"))


def _line_session(c):
    if c.get("status") != "ok":
        return "codex-sess   %s %s (%s)" % (
            _mark(c), c.get("reason") or c.get("error"), c.get("file") or "-")
    pct = c.get("contextUsedPercent")
    return ("codex-sess   OK   ctx=%s/%s (%s%%) rate=%s%% %s"
            % (c.get("lastTokens"), c.get("contextWindow"), pct,
               c.get("rateUsedPercent"), c.get("file")))


def _line_tool_pick(c):
    if c.get("status") != "ok":
        return "tool-pick    WARN %s" % (c.get("reason") or "?")
    return "tool-pick    OK   intent=%s skill=%s src=%s | %s" % (
        c.get("intent") or "-", c.get("skill") or "-",
        c.get("routeSource") or "none",
        (c.get("primaryCommand") or "-")[:140])


def _line_active_pack(c):
    top = (" staleTop=" + ",".join(c["staleTop"])) if c.get("staleTop") else ""
    return "active-pack  %s %s sources=%s%s" % (
        _mark(c), c.get("check"), c.get("sources"), top)


def _line_live(c):
    if c.get("status") == "skip":
        return "live18180    SKIP --check-live to probe"
    if c.get("up"):
        return "live18180    OK   http %s in %sms" % (c.get("code"), c.get("ms"))
    return "live18180    WARN down: %s" % c.get("error")


def _line_historical_knowledge(c):
    if c.get("status") != "ok":
        return "hist-know    WARN %s" % (c.get("reason") or "?")
    top_ids = ",".join(e.get("id") or "" for e in (c.get("entries") or [])[:2]) or "-"
    return "hist-know    OK   matched=%s warnings=%s top=%s" % (
        c.get("totalMatched", 0), len(c.get("warnings") or []), top_ids)


def format_text(report):
    c = report["checks"]
    lines = [
        "vibe-preflight %s verdict=%s" % (
            datetime.now(KST).strftime("%Y-%m-%d %H:%M KST"),
            report["verdict"]),
        _line_context_pack(c["contextPack"]),
        _line_memsync(c["memsync"]),
        _line_leases(c["leases"]),
        _line_journals(c["journals"]),
        _line_live_state(c["liveState"]),
        _line_session(c["codexSession"]),
    ]
    if c["activePack"].get("status") != "skip":
        lines.append(_line_active_pack(c["activePack"]))
    if c["toolPick"].get("status") != "skip":
        lines.append(_line_tool_pick(c["toolPick"]))
    if (c.get("historicalKnowledge") or {}).get("status") not in (None, "skip"):
        lines.append(_line_historical_knowledge(c["historicalKnowledge"]))
    lines += [_line_live(c["live18180"]),
              "elapsed=%sms" % report.get("elapsedMs")]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--root", default=os.environ.get("VIBE_PREFLIGHT_ROOT"))
    parser.add_argument("--codex-home",
                        default=os.environ.get("VIBE_PREFLIGHT_CODEX_HOME"))
    parser.add_argument("--check-live", action="store_true")
    parser.add_argument("--live-url", default="http://127.0.0.1:18180/chat")
    parser.add_argument("--live-timeout", type=float, default=1.5)
    parser.add_argument("--with-tool-pick", metavar="ASK",
                        help="in-process dot_tool_pick digest for ASK")
    parser.add_argument("--with-historical-knowledge", metavar="ASK",
                        default=None,
                        help="in-process dev_knowledge_catalog query for ASK")
    parser.add_argument("--knowledge-target", action="append", default=None,
                        help="target repo-relative path for selective knowledge recall")
    parser.add_argument("--for", dest="for_agent", default=None,
                        choices=["grok", "devin", "codex", "agy"],
                        help="에이전트별 tool-pick 명령 변형")
    parser.add_argument("--active-pack", action="store_true",
                        help="in-process CONTEXT_PACK staleness digest")
    parser.add_argument("--uaw-refresh", dest="uaw_cached_only",
                        action="store_false", default=True,
                        help="tool-pick UAW weight를 라이브 세션 스캔으로 갱신")
    parser.add_argument("--no-uaw-refresh", dest="uaw_cached_only",
                        action="store_true",
                        help="tool-pick UAW weight는 신선 캐시만 읽는다 "
                             "(기본 동작 — fast path)")
    parser.add_argument("--risk-tier", choices=("LOW", "MEDIUM", "HIGH"),
                        default=None,
                        help="동적 위험 등급 (LOW는 라이브 네트워크 프로브 생략)")
    args = parser.parse_args(argv)

    start = time.monotonic()
    root = Path(args.root).resolve() if args.root else Path(
        __file__).resolve().parents[1]
    codex_home = (Path(args.codex_home) if args.codex_home
                  else Path.home() / ".codex")
    report = collect(root, codex_home,
                     live_url=args.live_url if args.check_live else None,
                     live_timeout=args.live_timeout,
                     tool_pick=args.with_tool_pick,
                     active_pack=args.active_pack,
                     for_agent=args.for_agent,
                     uaw_cached_only=args.uaw_cached_only,
                     risk_tier=args.risk_tier,
                     historical_knowledge=args.with_historical_knowledge,
                     knowledge_targets=args.knowledge_target)
    report["elapsedMs"] = round((time.monotonic() - start) * 1000, 1)
    out = (json.dumps(report, ensure_ascii=False, indent=1)
           if args.json else format_text(report))
    reconf = getattr(sys.stdout, "reconfigure", None)
    if callable(reconf):
        try:
            reconf(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass
    try:
        sys.stdout.write(out + "\n")
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "ascii"
        sys.stdout.write(
            out.encode(enc, "replace").decode(enc, "replace") + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
