"""Turn an existing Codex efficiency audit into a compact, read-only receipt."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "awx.codex-token-diet.v1"
AUDIT_SCHEMA = "awx.codex-efficiency-audit.v1"
MAX_AUDIT_BYTES = 1_048_576


def advise(path: Path, max_age_hours: int, now: datetime) -> dict:
    base = {"schemaVersion": SCHEMA, "sessionsScanned": 0}
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_AUDIT_BYTES + 1)
    except OSError:
        return {**base, "status": "audit_unavailable"}
    if len(raw) > MAX_AUDIT_BYTES:
        return {**base, "status": "audit_too_large"}
    try:
        audit = json.loads(raw)
        if audit["schemaVersion"] != AUDIT_SCHEMA:
            raise ValueError
        generated = datetime.fromisoformat(audit["generatedAtUtc"])
        age = (now - generated).total_seconds()
    except (TypeError, ValueError, KeyError):
        return {**base, "status": "invalid_audit"}
    receipt = {**base, "auditSha256": hashlib.sha256(raw).hexdigest()}
    if age < 0 or age > max_age_hours * 3600:
        return {**receipt, "status": "stale_audit"}

    waste = audit.get("tokenWaste")
    if not isinstance(waste, dict):
        waste = {}
    fields = ("docRereadBytes", "truncatedOutputEvents", "estWastedTokens")
    metrics = {key: value if type(value := waste.get(key)) is int and value >= 0 else None
               for key in fields}
    actions = []
    if metrics["docRereadBytes"]:
        actions.append("reuse_file_hash_and_read_only_changed_ranges")
    if metrics["truncatedOutputEvents"]:
        actions.append("request_bounded_tool_output")
    complete = all(value is not None for value in metrics.values()) and not audit.get("errors")
    return {**receipt, "status": "ready" if complete else "partial_audit",
            "metrics": metrics, "actions": actions}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", type=Path, required=True, help="aggregate JSON from codex_efficiency_audit.py")
    parser.add_argument("--max-age-hours", type=int, default=24)
    args = parser.parse_args(argv)
    if args.max_age_hours < 1:
        parser.error("--max-age-hours must be positive")
    receipt = advise(args.audit, args.max_age_hours, datetime.now(timezone.utc))
    print(json.dumps(receipt, separators=(",", ":")))
    return 0 if receipt["status"] in ("ready", "partial_audit") else 1


if __name__ == "__main__":
    raise SystemExit(main())
