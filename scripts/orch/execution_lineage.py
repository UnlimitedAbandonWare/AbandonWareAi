#!/usr/bin/env python3
"""Cross-Platform Conditional Execution Lineage Linker (AGY <-> Codex <-> Devin <-> GitHub).

Stdlib-only, byte-locked JSONL under `var/central-coord/execution_lineage.jsonl`.
Connects commander sessions, SOL/Devin run IDs, native Devin CLI session IDs, base Git SHAs,
changed files & postimage SHA-256s, test results, 9-state failure reasons, adoption verdicts,
and reusable lessons without fabricating missing history (`"UNCONFIRMED"` when unobserved).
"""
from __future__ import annotations

import argparse
import contextlib
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.orch import devin_session_hub as hub  # noqa: E402

LINEAGE_SCHEMA = "awx.execution-lineage.v1"
DEFAULT_LINEAGE_REL = "var/central-coord/execution_lineage.jsonl"
VALID_DISPOSITIONS = frozenset({"ADOPTED", "REJECTED", "SUPERSEDED", "PARTIAL_REUSED", "UNCONFIRMED"})
_SECRET_VAL_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsk-[A-Za-z0-9]{16,}|\bgh[pousr]_[A-Za-z0-9]{16,}|\bcog_[A-Za-z0-9]{12,}",
    re.I,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _redact(text: Any, cap: int = 240) -> str:
    s = str(text or "").strip()
    if not s:
        return ""
    return _SECRET_VAL_RE.sub("[REDACTED]", s)[:cap]


@contextlib.contextmanager
def _lineage_lock(jsonl_path: Path, timeout_sec: float = 10.0):
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = jsonl_path.with_suffix(jsonl_path.suffix + ".lock")
    fh = open(lock_path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            deadline = time.monotonic() + timeout_sec
            while True:
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.03)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if os.name == "nt":
            import msvcrt
            with contextlib.suppress(OSError):
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        fh.close()


def _read_current_records(jsonl_path: Path) -> list[dict[str, Any]]:
    try:
        lines = jsonl_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return []
    seen = set()
    records = []
    for ln in reversed(lines):
        try:
            row = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        key = str(row.get("lineageKey") or "")
        if key:
            if key in seen:
                continue
            seen.add(key)
        records.append(row)
    return records


def normalize_lineage_record(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate, sanitize, and default unobserved fields to UNCONFIRMED (zero fabrication)."""
    disp = str(raw.get("disposition") or "UNCONFIRMED").upper()
    if disp not in VALID_DISPOSITIONS:
        disp = "UNCONFIRMED"
    run_id = _redact(raw.get("devinRunId") or "UNCONFIRMED", 120) or "UNCONFIRMED"
    cmd_sess = _redact(raw.get("commanderSession") or "UNCONFIRMED", 120) or "UNCONFIRMED"
    base_sha = _redact(raw.get("baseCommitSha") or "UNCONFIRMED", 64) or "UNCONFIRMED"
    changed = []
    for item in (raw.get("changedFiles") or [])[:16]:
        if isinstance(item, dict) and item.get("path"):
            changed.append({
                "path": _redact(str(item["path"]).replace("\\", "/"), 160),
                "sha256": _redact(item.get("sha256") or "UNCONFIRMED", 64),
            })
        elif isinstance(item, str) and item.strip():
            changed.append({"path": _redact(item.replace("\\", "/"), 160), "sha256": "UNCONFIRMED"})
    tests = []
    for t in (raw.get("testResults") or [])[:10]:
        if isinstance(t, dict):
            tests.append({
                "check": _redact(t.get("check") or "", 160),
                "result": _redact(t.get("result") or "UNCONFIRMED", 24),
                "evidence": _redact(t.get("evidence") or "UNCONFIRMED", 160),
            })
    key_seed = f"{cmd_sess}|{run_id}|{base_sha}|{disp}|{_redact(raw.get('reviewerRef'), 80)}"
    lkey = hashlib.sha256(key_seed.encode("utf-8")).hexdigest()[:20]
    return {
        "schema": LINEAGE_SCHEMA,
        "lineageKey": str(raw.get("lineageKey") or lkey),
        "recordedAtUtc": str(raw.get("recordedAtUtc") or _utc_now()),
        "requestSummary": _redact(raw.get("requestSummary") or "UNCONFIRMED", 200),
        "commanderSession": cmd_sess,
        "commanderSurface": _redact(raw.get("commanderSurface") or "UNCONFIRMED", 32),
        "executorRole": _redact(raw.get("executorRole") or "Devin-Worker", 48),
        "devinRunId": run_id,
        "nativeSessionId": _redact(raw.get("nativeSessionId") or "UNCONFIRMED", 80) or "UNCONFIRMED",
        "ownedPaths": [_redact(str(p).replace("\\", "/"), 160) for p in (raw.get("ownedPaths") or [])[:12]],
        "baseCommitSha": base_sha,
        "gitCommitOrPr": _redact(raw.get("gitCommitOrPr") or "UNCONFIRMED", 120) or "UNCONFIRMED",
        "changedFiles": changed,
        "testResults": tests,
        "state9": _redact(raw.get("state9") or "UNCONFIRMED", 40),
        "failureOrRetryReason": _redact(raw.get("failureOrRetryReason") or "", 180),
        "disposition": disp,
        "reviewerRef": _redact(raw.get("reviewerRef") or "UNCONFIRMED", 120) or "UNCONFIRMED",
        "reusableGuidance": {
            "condition": _redact((raw.get("reusableGuidance") or {}).get("condition") or "", 140),
            "lesson": _redact((raw.get("reusableGuidance") or {}).get("lesson") or "", 200),
            "evidenceRef": _redact((raw.get("reusableGuidance") or {}).get("evidenceRef") or "UNCONFIRMED", 160),
        },
    }


def record_lineage(root: Path, raw: dict[str, Any], *, store_rel: str = DEFAULT_LINEAGE_REL) -> dict[str, Any]:
    """Append a new run or an accepted successor to its unconfirmed observation."""
    jsonl_path = Path(root) / store_rel
    rec = normalize_lineage_record(raw)
    key = rec["lineageKey"]
    with _lineage_lock(jsonl_path):
        previous = next((row for row in _read_current_records(jsonl_path) if row.get("lineageKey") == key), None)
        if previous is not None:
            promote = (
                key == f"sub:{rec['devinRunId']}"
                and previous.get("devinRunId") == rec["devinRunId"]
                and previous.get("commanderSession") in ("UNCONFIRMED", rec["commanderSession"])
                and previous.get("disposition") == "UNCONFIRMED"
                and rec["disposition"] == "ADOPTED"
                and rec["reviewerRef"] not in ("UNCONFIRMED", "trace_index")
            )
            if not promote:
                return {"ok": True, "deduped": True, "lineageKey": key, "record": previous}
            # A later acceptance does not replace the run's previously recorded source anchors.
            rec["baseCommitSha"] = previous.get("baseCommitSha") or "UNCONFIRMED"
            if rec["gitCommitOrPr"] == "UNCONFIRMED":
                rec["gitCommitOrPr"] = previous.get("gitCommitOrPr") or "UNCONFIRMED"
        with open(jsonl_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return {"ok": True, "deduped": False, "lineageKey": key, "record": rec}


def _accepted_pass(receipt: dict[str, Any]) -> bool:
    return receipt.get("accepted") is True and str(receipt.get("acceptanceStatus") or "").upper() == "PASS"


def harvest_recent_lineage(
    root: Path,
    *,
    limit: int = 30,
    skip_git_log: bool = False,
    sub_root: Path = hub.DEFAULT_SUB_ROOT,
    dispatch_root: Path = hub.DEFAULT_DISPATCH_ROOT,
    store_rel: str = DEFAULT_LINEAGE_REL,
) -> dict[str, Any]:
    """Record run receipts. Keep `skip_git_log` for callers that previously requested it."""

    added, deduped = 0, 0
    for rec in hub._iter_recent_sub_records(sub_root, limit=max(1, min(120, int(limit)))):
        rid = str(rec.get("id") or "")
        out_rel = str(rec.get("outRel") or f"data/agent-handoff/devin-sub/{rid}")
        res_doc = hub._read_json(root / out_rel / "result.json")
        meta = hub.extract_native_session_meta(rec, dispatch_root)
        c9 = hub.classify_run_state(rec, result_doc=res_doc, atif_hot_loop=bool(meta.get("hotLoop")))
        owned = [str(p).replace("\\", "/") for p in (rec.get("allowedPaths") or [])]
        changed = (res_doc.get("changedFiles") if isinstance(res_doc, dict) else None) or []
        tests = (res_doc.get("acceptance") if isinstance(res_doc, dict) else None) or []
        verifies = rec.get("verifies") or []
        accepted = rec.get("state") in ("DONE", "NEEDS_CONFIRM") and _accepted_pass(rec)
        passed_verifiers = sum(
            isinstance(v, dict) and v.get("state") == "DONE" and _accepted_pass(v) for v in verifies
        )
        if accepted or passed_verifiers:
            disp = "ADOPTED"
        elif c9["state9"] == "TASK_EXECUTION_FAILED":
            disp = "REJECTED"
        else:
            disp = "UNCONFIRMED"
        reviewer_ref = "UNCONFIRMED"
        if passed_verifiers:
            reviewer_ref = f"verifies:{passed_verifiers}"
        elif accepted:
            reviewer_ref = "sub_receipt"
        cmd_sess = str(rec.get("campaign") or rec.get("orchestrationSession") or rec.get("parentTaskId") or "UNCONFIRMED")
        surf = "agy" if cmd_sess.startswith("agy") else ("codex" if "codex" in cmd_sess else "UNCONFIRMED")
        reply = record_lineage(
            root,
            {
                "lineageKey": f"sub:{rid}",
                "requestSummary": rec.get("title") or rec.get("goal"),
                "commanderSession": cmd_sess,
                "commanderSurface": surf,
                "executorRole": f"Devin ({rec.get('requestedModel') or 'swe-2-1-max'})",
                "devinRunId": rid,
                "nativeSessionId": meta.get("nativeSessionId") or "UNCONFIRMED",
                "ownedPaths": owned,
                "changedFiles": changed,
                "testResults": tests,
                "state9": c9["state9"],
                "failureOrRetryReason": c9["reason"],
                "disposition": disp,
                "reviewerRef": reviewer_ref,
                "reusableGuidance": {
                    "condition": f"scope={','.join(owned[:2]) or 'read-only'} state9={c9['state9']}",
                    "lesson": str((res_doc or {}).get("summary") or c9["recommendedAction"])[:180],
                    "evidenceRef": f"{out_rel}/result.json" if isinstance(res_doc, dict) else "UNCONFIRMED",
                },
            },
            store_rel=store_rel,
        )
        if reply.get("deduped"):
            deduped += 1
        else:
            added += 1
    return {"ok": True, "schema": LINEAGE_SCHEMA, "added": added, "deduped": deduped}


def query_lineage(
    root: Path,
    *,
    keyword: str = "",
    file_path: str = "",
    error_kind: str = "",
    session_id: str = "",
    limit: int = 8,
    store_rel: str = DEFAULT_LINEAGE_REL,
) -> dict[str, Any]:
    """Conditional bounded lineage lookup (never loads full history into agent prompt context)."""
    jsonl_path = Path(root) / store_rel
    if not jsonl_path.is_file():
        return {"ok": True, "schema": LINEAGE_SCHEMA, "totalIndexed": 0, "matched": 0, "items": []}
    kw = keyword.strip().lower()
    fp = file_path.strip().replace("\\", "/").lower()
    ek = error_kind.strip().lower()
    sid = session_id.strip().lower()

    records = _read_current_records(jsonl_path)
    items: list[dict[str, Any]] = []
    for row in records:
        if sid and sid not in f"{row.get('commanderSession','')} {row.get('devinRunId','')} {row.get('nativeSessionId','')}".lower():
            continue
        if fp:
            row_paths = [str(p).lower() for p in (row.get("ownedPaths") or [])] + [
                str(c.get("path") or "").lower() for c in (row.get("changedFiles") or []) if isinstance(c, dict)
            ]
            if not any(fp in p for p in row_paths) and fp not in str(row.get("requestSummary") or "").lower():
                continue
        if ek and ek not in f"{row.get('state9','')} {row.get('failureOrRetryReason','')}".lower():
            continue
        if kw:
            hay = f"{row.get('requestSummary','')} {row.get('reusableGuidance',{}).get('lesson','')} {row.get('ownedPaths','')}".lower()
            if not all(t in hay for t in kw.split()[:4]):
                continue
        items.append({
            "devinRunId": row.get("devinRunId"),
            "nativeSessionId": row.get("nativeSessionId"),
            "commanderSession": row.get("commanderSession"),
            "state9": row.get("state9"),
            "disposition": row.get("disposition"),
            "gitCommitOrPr": row.get("gitCommitOrPr"),
            "ownedPaths": (row.get("ownedPaths") or [])[:3],
            "lesson": (row.get("reusableGuidance") or {}).get("lesson", "")[:140],
            "evidenceRef": (row.get("reusableGuidance") or {}).get("evidenceRef", "UNCONFIRMED"),
        })
        if len(items) >= max(1, min(25, int(limit))):
            break
    return {
        "ok": True,
        "schema": LINEAGE_SCHEMA,
        "totalIndexed": len(records),
        "matched": len(items),
        "items": items,
    }


def dispatch_mcp_selector(raw: str, root: Path, *, target_paths: str = "") -> dict[str, Any]:
    """Entrypoint for `agy_turn_cockpit(focus='lineage:<action>[:<arg>]')`."""
    rest = raw.split(":", 1)[1].strip() if ":" in raw else "query"
    action, _, arg = rest.partition(":")
    act = (action or "query").strip().lower()
    arg = arg.strip()
    targets = [t.strip() for t in str(target_paths or "").split(",") if t.strip()]
    fp = targets[0] if targets else ""
    if act == "harvest":
        return harvest_recent_lineage(root, limit=int(arg) if arg.isdigit() else 25, skip_git_log=True)
    if act == "session":
        return query_lineage(root, session_id=arg, file_path=fp, limit=6)
    if act == "error":
        return query_lineage(root, error_kind=arg, file_path=fp, limit=6)
    return query_lineage(root, keyword=arg, file_path=fp, limit=6)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Cross-Platform Conditional Execution Lineage Linker")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_h = sub.add_parser("harvest")
    p_h.add_argument("--limit", type=int, default=30)
    p_q = sub.add_parser("query")
    p_q.add_argument("--keyword", default="")
    p_q.add_argument("--file", default="")
    p_q.add_argument("--error-kind", default="")
    p_q.add_argument("--session-id", default="")
    p_q.add_argument("--limit", type=int, default=8)
    p_r = sub.add_parser("record")
    p_r.add_argument("--json-file", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "harvest":
        res = harvest_recent_lineage(REPO_ROOT, limit=args.limit)
    elif args.cmd == "record":
        doc = json.loads(Path(args.json_file).read_text(encoding="utf-8-sig"))
        res = record_lineage(REPO_ROOT, doc)
    else:
        res = query_lineage(
            REPO_ROOT, keyword=args.keyword, file_path=args.file,
            error_kind=args.error_kind, session_id=args.session_id, limit=args.limit,
        )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
