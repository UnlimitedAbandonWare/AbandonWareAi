#!/usr/bin/env python3
"""brief_queue_status.py — PASTE_* 지시서 ↔ 세션 보고/저널 짝짓기. OPEN 잔량을 본다.

짝짓기: 파일명 <AGENT>_<topic>_<yyyymmdd> 를 ledger/저널 쪽의 <agent>-<topic>
(또는 topic 조각 포함 taskId/journal purpose)과 비교한다. 모르면 UNMATCHED.

분류:
  OPEN      — 짝은 있는데 아직 보고/close 없음 (journal in_progress 포함)
  DONE      — REPORT Acceptance 전부 PASS 또는 사유 있는 NOT_RUN, 또는 journal close=verified
  BLOCKED   — REPORT Acceptance에 FAIL/누락, 또는 journal close가 blocked/abandoned
  SUPERSEDED— 같은 <agent>-<topic> 의 더 새 지시서가 Downloads에 존재
  UNMATCHED — 짝 없음

사용: python -B scripts/brief_queue_status.py [--downloads DIR] [--root .] [--out FILE]
출력: JSON {agents:{}, oldestOpen:[], advice, items:[...]} + 한 줄 요약. 종료 0.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from brief_lint import _write_utf8  # noqa: E402
from brief_round_gate import parse_verdicts  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DOWNLOADS = Path.home() / "Downloads"
ACC_HEAD_RE = re.compile(r"acceptance|완료\s*기준|수용\s*기준", re.IGNORECASE)
ACC_ID_RE = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*)?([A-Z]{1,3}\d{1,2})\b")
NAME_RE = re.compile(r"^PASTE_(?P<agent>[A-Za-z]+)_(?P<topic>.+?)_(?P<date>\d{8})(?:[^.]*)\.txt$",
                     re.IGNORECASE)
REPORT_NAMES = ("REPORT.md", "report.md", "final-report.md", "FINAL-REPORT.md")
OPEN_LIMIT = 3


def _request_text(value) -> str | None:
    """Public, bounded metadata only; unknown values cannot establish identity."""
    if not isinstance(value, str) or not value.strip() or len(value) > 1000:
        return None
    value = value.strip()
    if value.upper() in ("UNKNOWN", "NOT_RUN", "UNCONFIRMED"):
        return None
    return value


def _request_scope(row: dict) -> tuple[dict, list[str]]:
    fields = ("action", "impact", "destination", "cost", "ownerContext", "contentSha256", "scopeRef")
    scope = {key: _request_text(row.get(key)) for key in fields}
    missing = [key for key, value in scope.items() if value is None]
    scope["delta"] = _request_text(row.get("delta"))
    if scope["contentSha256"] and not re.fullmatch(r"[a-fA-F0-9]{64}", scope["contentSha256"]):
        missing.append("contentSha256")
    targets = row.get("targets")
    normalized = []
    if not isinstance(targets, list) or not targets:
        missing.append("targets")
    else:
        for target in targets:
            path = _request_text(target.get("path")) if isinstance(target, dict) else None
            identity = _request_text(target.get("identity")) if isinstance(target, dict) else None
            if identity and identity.upper() in ("NONE", "N/A", "NULL"):
                identity = None
            if path is None or identity is None or ".." in path.replace("\\", "/").split("/"):
                missing.append("targets")
                continue
            flavor, sensitive = target.get("pathFlavor"), target.get("caseSensitive", False)
            if flavor not in (None, "windows", "posix") or not isinstance(sensitive, bool):
                missing.append("targets")
                continue
            windows_path = (flavor == "windows" or (flavor is None and os.name == "nt"
                            and (re.match(r"^[A-Za-z]:[\\/]", path) or path.startswith("\\\\"))))
            # Opaque/POSIX and explicitly case-sensitive paths retain their spelling.
            normalized.append((path.replace("\\", "/").casefold() if windows_path and not sensitive else path, identity))
    scope["targets"] = [dict(path=path, identity=identity) for path, identity in sorted(set(normalized))]
    return scope, sorted(set(missing))


def _request_state(rows: list[dict], scope_hash: str | None, missing: list[str]) -> tuple[str, list[str]]:
    # This is report presentation, never an execution/permission decision.
    if any(row.get("executionState") == "DENIED" for row in rows):
        return "DENIED", []
    if any(row.get("executionState") == "UNKNOWN" for row in rows):
        return "EXECUTION_UNKNOWN", []
    if missing:
        return "UNKNOWN", []
    states, refs = set(), set()
    for row in rows:
        response = row.get("response")
        if response is None:
            continue
        if (not isinstance(response, dict) or response.get("scopeHash") != scope_hash
                or not _request_text(response.get("ref"))
                or response.get("state") not in ("RECORDED", "DECLINED", "PARTIAL")):
            states.add("UNKNOWN")
            continue
        states.add(response["state"])
        refs.add(response["ref"].strip())
    if "DECLINED" in states:
        return "DECLINED", sorted(refs)
    if ("UNKNOWN" in states or "RECORDED" in states
            or any(row.get("coverage") == "CURRENT_REQUEST" for row in rows)):
        # A local scope hash/reference is not evidence of the actual request or answer.
        return "UNKNOWN", sorted(refs)
    if "PARTIAL" in states:
        return "PARTIAL", sorted(refs)
    return "PENDING", sorted(refs)


def summarize_requests(payload: dict) -> dict:
    """Group public request metadata for queue display; no action is executed.

    Coverage/response references are caller annotations, not source-bound evidence.
    They cannot resolve a question. This reporter has no approval verifier and
    never infers permission from a review, lease, hash or test result.
    """
    if (not isinstance(payload, dict) or payload.get("schema") != "awx.request-presentation.v1"
            or not isinstance(payload.get("requests"), list) or len(payload["requests"]) > 2000):
        raise ValueError("request-presentation-input-invalid")
    groups, seen = {}, set()
    for row in payload["requests"]:
        if not isinstance(row, dict):
            raise ValueError("request-presentation-input-invalid")
        request_id, lane = _request_text(row.get("requestId")), _request_text(row.get("lane"))
        if request_id is None or lane is None or request_id in seen:
            raise ValueError("request-presentation-input-invalid")
        seen.add(request_id)
        scope, missing = _request_scope(row)
        coverage = row.get("coverage")
        coverage_ref = _request_text(row.get("coverageRef"))
        scope["coverage"] = coverage if coverage in ("CURRENT_REQUEST", "NEW_DELTA") else None
        scope["coverageRef"] = coverage_ref if coverage == "CURRENT_REQUEST" else None
        if coverage not in ("CURRENT_REQUEST", "NEW_DELTA"):
            missing.append("coverage")
        elif coverage == "CURRENT_REQUEST" and coverage_ref is None:
            missing.append("coverageRef")
        elif coverage == "NEW_DELTA" and scope["delta"] is None:
            missing.append("delta")
        scope_hash = None if missing else hashlib.sha256(json.dumps(
            scope, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        ref = {"requestId": request_id, "lane": lane}
        key = scope_hash if scope_hash is not None else "unknown:" + request_id
        if key not in groups:
            groups[key] = {"scope": scope, "scopeHash": scope_hash, "missingFields": sorted(set(missing)),
                           "requestRefs": [], "rows": []}
        groups[key]["requestRefs"].append(ref)
        groups[key]["rows"].append(row)
    cards = []
    for group in groups.values():
        state, response_refs = _request_state(group["rows"], group["scopeHash"], group["missingFields"])
        cards.append({**group["scope"], "scopeHash": group["scopeHash"], "state": state,
                      "missingFields": group["missingFields"], "requestRefs": group["requestRefs"],
                      "reportedResponseStates": sorted({r["response"]["state"] for r in group["rows"]
                          if isinstance(r.get("response"), dict)
                          and r["response"].get("state") in ("RECORDED", "DECLINED", "PARTIAL")}),
                      "unverifiedEvidence": sorted(
                          ({"CURRENT_REQUEST_NOT_BOUND"} if any(r.get("coverage") == "CURRENT_REQUEST" for r in group["rows"]) else set())
                          | ({"ANSWER_NOT_BOUND"} if any(isinstance(r.get("response"), dict)
                              and r["response"].get("state") == "RECORDED" for r in group["rows"]) else set())),
                      "responseRefs": response_refs})
    return {"schema": "awx.request-presentation-summary.v1", "presentationOnly": True,
            "inputCount": len(payload["requests"]), "currentRequestRefs": [], "cards": cards,
            "visibleQuestionCount": sum(c["state"] in ("PENDING", "PARTIAL", "UNKNOWN") for c in cards),
            "metadataReviewCount": sum(c["state"] == "UNKNOWN" for c in cards),
            "resultCheckCount": sum(c["state"] == "EXECUTION_UNKNOWN" for c in cards),
            "mergedReferenceCount": sum(len(c["requestRefs"]) - 1 for c in cards),
            "note": "Coverage and answer references are unverified annotations; no question resolution, execution or permission is inferred."}


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def scan_briefs(downloads: Path) -> list[dict]:
    items = []
    if not downloads.is_dir():
        return items
    for f in sorted(downloads.glob("PASTE_*.txt")):
        m = NAME_RE.match(f.name)
        if not m:
            items.append({"file": f.name, "agent": "UNKNOWN", "topic": _norm(f.stem),
                          "date": "", "unmatchedReason": "name-pattern"})
            continue
        items.append({"file": f.name, "agent": m.group("agent").lower(),
                      "topic": _norm(m.group("topic")), "date": m.group("date"),
                      "mtimeUtc": datetime.fromtimestamp(
                          f.stat().st_mtime, timezone.utc).isoformat()})
    # 같은 agent+topic 의 더 새 지시서가 있으면 구버전은 SUPERSEDED
    newest = {}
    for it in items:
        if "date" not in it:
            continue
        key = (it["agent"], it["topic"])
        newest[key] = max(newest.get(key, ""), it["date"])
    for it in items:
        if "date" in it and it["date"] < newest.get((it["agent"], it["topic"]), ""):
            it["supersededBy"] = newest[(it["agent"], it["topic"])]
    return items


def _scan_ledgers(root: Path) -> list[dict]:
    """보고/저널 인덱스: dirName, agentHint, taskId(저널), status, verdict."""
    rows = []
    handoff = root / "data" / "agent-handoff"
    if not handoff.is_dir():
        return rows
    for d in sorted(handoff.iterdir()):
        if not d.is_dir():
            continue
        row = {"dir": d.name, "norm": _norm(d.name), "reports": [], "journals": []}
        for name in REPORT_NAMES:
            if (d / name).is_file():
                row["reports"].append(d / name)
        for sub in sorted(d.iterdir()):
            if sub.is_dir():
                for name in REPORT_NAMES:
                    if (sub / name).is_file():
                        row["reports"].append(sub / name)
        rows.append(row)
    journal_root = handoff / "codex-autonomy"
    if journal_root.is_dir():
        for d in sorted(journal_root.iterdir()):
            jf = d / "journal.json"
            if not jf.is_file():
                continue
            try:
                j = json.loads(jf.read_bytes().decode("utf-8-sig"))
            except (OSError, ValueError):
                continue
            rows.append({"dir": f"codex-autonomy/{d.name}", "norm": _norm(d.name),
                         "taskId": d.name, "agent": j.get("agent"),
                         "status": j.get("status"), "result": j.get("result"),
                         "purpose": (j.get("purpose") or "")[:120],
                         "reports": [p for name in REPORT_NAMES
                                    if (p := d / name).is_file()]
                         + [p for sub in d.iterdir() if sub.is_dir()
                            for name in REPORT_NAMES if (p := sub / name).is_file()],
                         "updatedAtUtc": j.get("updatedAtUtc")})
    return rows


def _match(item: dict, ledgers: list[dict]) -> dict | None:
    topic = item["topic"]
    agent = item["agent"]
    # 1) 디렉터리 이름에 topic이 통째로 들어간 것 우선
    exact = [r for r in ledgers if topic and topic in r["norm"]]
    if exact:
        same_agent = [r for r in exact
                      if r.get("agent") and agent[:3] in str(r["agent"]).lower()
                      or agent in r["norm"]]
        return (same_agent or exact)[0]
    # 2) topic 토큰 전부 포함
    tokens = [t for t in topic.split("-") if len(t) > 2]
    if tokens:
        loose = [r for r in ledgers if all(t in r["norm"] for t in tokens)]
        if loose:
            return loose[0]
    return None


def _acceptance_verdict(report: Path) -> str:
    text = report.read_bytes().decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    start = next((i + 1 for i, ln in enumerate(lines) if ACC_HEAD_RE.search(ln)), None)
    if start is None:
        return "BLOCKED"  # 보고서는 있는데 Acceptance 섹션 없음
    wanted = [m.group(1) for ln in lines[start:start + 80]
              for m in [ACC_ID_RE.match(ln)] if m]
    if not wanted:
        return "BLOCKED"
    verdicts = parse_verdicts(text, wanted)
    for aid in wanted:
        v = verdicts.get(aid)
        if v is None or v["status"] not in ("PASS", "HOLD") and not (
                v and v["status"] == "NOT_RUN" and len(v.get("reason", "")) >= 5):
            return "BLOCKED"
    return "DONE"


def classify(item: dict, ledgers: list[dict]) -> dict:
    if "supersededBy" in item:
        item["status"] = "SUPERSEDED"
        return item
    row = _match(item, ledgers)
    if row is None:
        item["status"] = "UNMATCHED"
        return item
    item["matched"] = row["dir"]
    if row.get("reports"):
        item["status"] = _acceptance_verdict(row["reports"][0])
        item["report"] = row["reports"][0].name
        return item
    if row.get("status") == "in_progress" or row.get("status") is None:
        item["status"] = "OPEN"
        return item
    if row.get("status") in ("closed", "done"):
        item["status"] = "DONE" if row.get("result") in (None, "verified") else "BLOCKED"
        return item
    item["status"] = "OPEN"
    return item


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".")
    ap.add_argument("--downloads", default=str(DEFAULT_DOWNLOADS))
    ap.add_argument("--out", default=None, help="JSON 저장 경로")
    ap.add_argument("--today", default=None, help="yyyymmdd 만 보려면 지정")
    ap.add_argument("--requests", help="공개 메타데이터 요청 JSON을 카드 요약에 연결 (전송/실행 없음)")
    ap.add_argument("--requests-only", action="store_true", help="요청 요약만 표시; 지시서/저널은 읽지 않음")
    args = ap.parse_args(argv)

    if args.requests_only and not args.requests:
        ap.error("--requests-only requires --requests")
    request_presentation = None
    if args.requests:
        try:
            request_presentation = summarize_requests(json.loads(Path(args.requests).read_bytes().decode("utf-8-sig")))
        except (OSError, ValueError, UnicodeError) as exc:
            reason = ("ACCESS_DENIED" if isinstance(exc, PermissionError)
                      else "FILE_MISSING" if isinstance(exc, FileNotFoundError)
                      else "READ_ERROR" if isinstance(exc, OSError)
                      else "INVALID_ENCODING" if isinstance(exc, UnicodeError)
                      else "INVALID_JSON" if isinstance(exc, json.JSONDecodeError)
                      else "INVALID_METADATA")
            _write_utf8(json.dumps({"schema": "awx.brief-queue-status.v1", "error": "request-presentation-input-invalid",
                                    "reason": reason, "executionState": "NOT_RUN"}) + "\n")
            return 2

    items = [] if args.requests_only else scan_briefs(Path(args.downloads))
    if args.today:
        items = [i for i in items if i.get("date") == args.today]
    ledgers = [] if args.requests_only else _scan_ledgers(Path(args.root))
    for it in items:
        classify(it, ledgers)

    agents: dict[str, dict] = {}
    for it in items:
        a = agents.setdefault(it["agent"], {"OPEN": 0, "DONE": 0, "BLOCKED": 0,
                                            "SUPERSEDED": 0, "UNMATCHED": 0})
        a[it["status"]] = a.get(it["status"], 0) + 1
    open_items = [i for i in items if i["status"] == "OPEN"]
    open_items.sort(key=lambda i: (i.get("date", ""), i.get("mtimeUtc", "")))
    over = {a: n["OPEN"] for a, n in agents.items() if n["OPEN"] > OPEN_LIMIT}
    advice = (f"{', '.join(sorted(over))}: OPEN>{OPEN_LIMIT} → 새 지시서 보류 권고"
              if over else "에이전트당 OPEN<=3 — 지시서 발행 가능")
    if args.requests_only:
        advice = "요청 메타데이터만 표시 — 지시서/저널 상태는 NOT_RUN"
    payload = {
        "schema": "awx.brief-queue-status.v1",
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "agents": agents,
        "oldestOpen": [{"file": i["file"], "agent": i["agent"],
                        "date": i.get("date"), "matched": i.get("matched")}
                       for i in open_items[:5]],
        "advice": advice,
        "items": items,
    }
    if request_presentation is not None:
        payload["requestPresentation"] = request_presentation
    if args.requests_only:
        payload["queueInventoryState"] = "NOT_RUN"
    if args.out:
        Path(args.out).write_bytes((json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
                                   .encode("utf-8"))
    summary = "queue: " + ", ".join(
        f"{a}={c.get('OPEN', 0)}open" for a, c in sorted(agents.items())) or "queue: empty"
    _write_utf8(summary + "\n" + advice + "\n")
    _write_utf8(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
