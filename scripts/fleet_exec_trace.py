#!/usr/bin/env python3
"""fleet_exec_trace.py — append-only, secret-redacted execution trace for Devin/SOL fleets.

Each fleet run appends one JSON record per line to:

    var/fleet-traces/<fleetId>/trace.json   (JSON Lines, one redacted record per line)
    var/fleet-traces/<fleetId>/trace.md     (human-readable table mirror)

Record fields (TRACE_FIELDS):
    run_id, attempt_id, role, requested_model, actual_model, selected_tools,
    fallback_chain, claim_gen, duration_ms, outcome, failure_reason, evidence_ref

Secrets are redacted before persistence: secret-shaped tokens (sk-*, Bearer, JWT,
AKIA*, ghp_*, xox*) are replaced with [REDACTED], and any dict key whose name
looks secret (api_key, token, password, secret, authorization, ...) has its value
replaced with [REDACTED]. Verification also scans stored records for residual
secret shapes so a missed redaction is reported instead of silently kept.

CLI:
    python -B scripts/fleet_exec_trace.py --fleet-id <id> --verify-trace
    python -B scripts/fleet_exec_trace.py --fleet-id <id> --summary
    python -B scripts/fleet_exec_trace.py --fleet-id <id> --record-json '{"run_id":"r1","outcome":"ok"}'
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from .central_exec_coordinator import Store
except ImportError:
    from central_exec_coordinator import Store

REPO_ROOT = Path(__file__).resolve().parents[1]
TRACE_ROOT = REPO_ROOT / "var" / "fleet-traces"

TRACE_FIELDS = (
    "run_id",
    "attempt_id",
    "role",
    "requested_model",
    "actual_model",
    "reasoning_effort",
    "agent_id",
    "selected_tools",
    "fallback_chain",
    "claim_gen",
    "duration_ms",
    "outcome",
    "failure_reason",
    "usage",
    "billing",
    "evidence_ref",
)

SECRET_KEY_NAME = re.compile(
    r"(?i)(api[_-]?key|access[_-]?key|secret|token|password|passwd|credential|authorization|auth|bearer|private[_-]?key|client[_-]?secret|refresh[_-]?token|session[_-]?key|cookie)"
)

SECRET_VALUE_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9_\-\.=]{8,}"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{16,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{16,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9\-]{8,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]

SECRET_KV_PATTERN = re.compile(
    r"(?i)(api[_-]?key|access[_-]?key|secret|token|password|passwd|credential|authorization|client[_-]?secret|refresh[_-]?token|session[_-]?key)"
    r"([\s]*[\"']?[\s]*[:=][\s]*[\"']?)"
    r"(\[REDACTED\][\w+/~-]*|[^\s\"',}\]]{4,})"
)


def redact_text(text: Any) -> Any:
    """Replace secret-looking substrings in a text blob with [REDACTED]."""
    if not isinstance(text, str):
        return text
    out = text
    for pat in SECRET_VALUE_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    out = SECRET_KV_PATTERN.sub(lambda m: m.group(1) + m.group(2) + "[REDACTED]", out)
    return out


SAFE_NUMERIC_COUNTER_KEYS = frozenset({
    "prompttokens",
    "completiontokens",
    "cachedtokens",
    "totaltokens",
    "inputtokens",
    "outputtokens",
    "reasoningoutputtokens",
    "prompt_tokens",
    "completion_tokens",
    "cached_tokens",
    "total_tokens",
    "input_tokens",
    "output_tokens",
    "reasoning_output_tokens",
})


def _is_safe_numeric_counter(key: Any, val: Any) -> bool:
    """Allow numeric LLM token-usage counters through key-based secret masking."""
    return (
        isinstance(val, (int, float))
        and not isinstance(val, bool)
        and str(key).strip().lower() in SAFE_NUMERIC_COUNTER_KEYS
    )


def redact_obj(obj: Any) -> Any:
    """Deep-redact strings; dict values under secret-looking keys are fully masked."""
    if isinstance(obj, str):
        return redact_text(obj)
    if isinstance(obj, dict):
        return {
            k: (
                v
                if _is_safe_numeric_counter(k, v)
                else ("[REDACTED]" if SECRET_KEY_NAME.search(str(k)) else redact_obj(v))
            )
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v) for v in obj]
    return obj


def sanitize_fleet_id(fleet_id: str) -> str:
    cleaned = "".join(c if (c.isalnum() or c in "-_.") else "-" for c in str(fleet_id).strip())
    cleaned = cleaned.strip("-.")
    return cleaned[:80] or "default"


def trace_dir_for(fleet_id: str) -> Path:
    return TRACE_ROOT / sanitize_fleet_id(fleet_id)


def _default_record() -> Dict[str, Any]:
    return {
        "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
        "run_id": "",
        "attempt_id": 0,
        "role": "general",
        "requested_model": "",
        "actual_model": "",
        "reasoning_effort": "",
        "agent_id": "",
        "selected_tools": [],
        "fallback_chain": [],
        "claim_gen": 0,
        "duration_ms": 0,
        "outcome": "unknown",
        "failure_reason": "",
        "usage": {},
        "billing": {},
        "evidence_ref": "",
    }


def normalize_record(record: Dict[str, Any]) -> Dict[str, Any]:
    """Fill defaults for all TRACE_FIELDS, then deep-redact secrets."""
    rec = _default_record()
    for k, v in (record or {}).items():
        rec[k] = v
    rec["ts"] = rec.get("ts") or dt.datetime.now(dt.timezone.utc).isoformat()
    if not rec["run_id"]:
        rec["run_id"] = "run-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d%H%M%S%f")
    if not rec.get("agent_id"):
        rec["agent_id"] = rec["run_id"]
    for f in TRACE_FIELDS:
        rec.setdefault(f, _default_record()[f])
    return redact_obj(rec)


def _md_cell(v: Any) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s.replace("|", "\\|").replace("\n", " ").replace("\r", " ")[:200]


def _append_md(md_path: Path, fleet_id: str, rec: Dict[str, Any]) -> None:
    if not md_path.is_file():
        md_path.write_text(
            f"# Fleet Execution Trace: {sanitize_fleet_id(fleet_id)}\n\n"
            "| ts | run_id | agent_id | attempt_id | role | requested_model | actual_model | reasoning_effort | outcome | duration_ms | usage | billing | failure_reason | evidence_ref |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n",
            encoding="utf-8",
        )
    row = (
        f"| {_md_cell(rec['ts'])} | {_md_cell(rec['run_id'])} | {_md_cell(rec['agent_id'])} | {_md_cell(rec['attempt_id'])} "
        f"| {_md_cell(rec['role'])} | {_md_cell(rec['requested_model'])} | {_md_cell(rec['actual_model'])} | {_md_cell(rec['reasoning_effort'])} "
        f"| {_md_cell(rec['outcome'])} | {_md_cell(rec['duration_ms'])} | {_md_cell(rec['usage'])} | {_md_cell(rec['billing'])} "
        f"| {_md_cell(rec['failure_reason'])} | {_md_cell(rec['evidence_ref'])} |\n"
    )
    with open(md_path, "a", encoding="utf-8") as f:
        f.write(row)


def append_trace(record: Dict[str, Any], fleet_id: str = "default") -> Dict[str, Any]:
    """Normalize, redact and append one trace record. Returns the stored record."""
    rec = normalize_record(record)
    d = trace_dir_for(fleet_id)
    with Store(d).mutex():
        with open(d / "trace.json", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        _append_md(d / "trace.md", fleet_id, rec)
    return rec


def _scan_residual_secrets(text: str) -> List[str]:
    hits = []
    # Strip intentional [REDACTED] placeholders so masked dict entries such as
    # {"api_key": "[REDACTED]"} do not trip SECRET_KV_PATTERN as false positives,
    # while unredacted tails like "[REDACTED]sk-..." remain detectable.
    cleaned = text.replace("[REDACTED]", "")
    for pat in SECRET_VALUE_PATTERNS:
        if pat.search(cleaned):
            hits.append(pat.pattern)
    if SECRET_KV_PATTERN.search(cleaned):
        hits.append(SECRET_KV_PATTERN.pattern)
    return hits


def _read_records(json_path: Path, errors: List[str]) -> List[Dict[str, Any]]:
    records = []
    if not json_path.is_file():
        errors.append("trace_file_missing")
        return records
    for i, line in enumerate(json_path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as e:
            errors.append(f"line_{i}_json_error:{e.msg}")
            continue
        if not isinstance(obj, dict):
            errors.append(f"line_{i}_not_object")
            continue
        records.append(obj)
    return records


def verify_trace(fleet_id: str) -> Dict[str, Any]:
    """Validate trace.json: parseable JSONL, all TRACE_FIELDS present, no residual secrets."""
    errors: List[str] = []
    d = trace_dir_for(fleet_id)
    records = _read_records(d / "trace.json", errors)
    outcomes: Dict[str, int] = {}
    for i, obj in enumerate(records, start=1):
        missing = [f for f in TRACE_FIELDS if f not in obj]
        if missing:
            errors.append(f"line_{i}_missing_fields:{','.join(missing)}")
        residual = _scan_residual_secrets(json.dumps(obj, ensure_ascii=False))
        if residual:
            errors.append(f"line_{i}_residual_secret")
        oc = str(obj.get("outcome", "unknown"))
        outcomes[oc] = outcomes.get(oc, 0) + 1
    return {
        "ok": not errors,
        "fleet_id": sanitize_fleet_id(fleet_id),
        "trace_dir": str(d),
        "records": len(records),
        "outcomes": outcomes,
        "last_ts": records[-1].get("ts") if records else "",
        "errors": errors,
    }


def trace_summary(fleet_id: str) -> Dict[str, Any]:
    d = trace_dir_for(fleet_id)
    errors: List[str] = []
    records = _read_records(d / "trace.json", errors)
    outcomes: Dict[str, int] = {}
    roles: Dict[str, int] = {}
    total_ms = 0
    for obj in records:
        oc = str(obj.get("outcome", "unknown"))
        outcomes[oc] = outcomes.get(oc, 0) + 1
        rl = str(obj.get("role", "general"))
        roles[rl] = roles.get(rl, 0) + 1
        try:
            total_ms += int(obj.get("duration_ms") or 0)
        except (TypeError, ValueError):
            pass
    return {
        "ok": not errors,
        "fleet_id": sanitize_fleet_id(fleet_id),
        "trace_dir": str(d),
        "records": len(records),
        "outcomes": outcomes,
        "roles": roles,
        "total_duration_ms": total_ms,
        "last_ts": records[-1].get("ts") if records else "",
        "errors": errors,
    }


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="Fleet execution trace writer/verifier")
    parser.add_argument("--fleet-id", required=True, help="Fleet identifier (sanitized to a directory name)")
    parser.add_argument("--verify-trace", action="store_true", help="Verify trace.json integrity and redaction")
    parser.add_argument("--summary", action="store_true", help="Print trace summary")
    parser.add_argument("--record-json", help="Append one trace record given as a JSON object string")
    args = parser.parse_args(argv)

    if args.record_json:
        try:
            record = json.loads(args.record_json)
        except json.JSONDecodeError as e:
            print(f"[TRACE] record-json parse error: {e}")
            return 2
        if not isinstance(record, dict):
            print("[TRACE] record-json must be a JSON object")
            return 2
        rec = append_trace(record, fleet_id=args.fleet_id)
        print(f"[TRACE] appended run_id={rec['run_id']} outcome={rec['outcome']} dir={trace_dir_for(args.fleet_id)}")
        return 0

    if args.verify_trace:
        res = verify_trace(args.fleet_id)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res["ok"] else 1

    res = trace_summary(args.fleet_id)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
