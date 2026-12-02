"""Compare matched, aggregate before/after orchestration measurements offline."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

METRICS = ("elapsedMs", "inputTokens", "outputTokens", "toolCalls")
ARMS = ("before", "after")
INPUT_SCHEMA = "awx.swe21-vibe-eval-input.v1"
MAX_INPUT_BYTES = 1_048_576


def _known(row, field):
    value = row.get(field)
    return value if type(value) is int and value >= 0 else None


def _p95(values):
    ordered = sorted(values)
    rank = (95 * len(ordered) + 99) // 100
    return ordered[rank - 1] if rank else None


def compare(doc):
    if not isinstance(doc, dict) or doc.get("schemaVersion") != INPUT_SCHEMA:
        raise ValueError("invalid_schema")
    rows, kind = doc.get("rows"), doc.get("sourceKind")
    if not isinstance(rows, list) or kind not in ("fixture", "live"):
        raise ValueError("invalid_source")
    cases = {}
    counts = Counter()
    duplicates = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid_row")
        case, arm = row.get("caseId"), row.get("arm")
        if not isinstance(case, str) or not case.strip() or len(case) > 128 or arm not in ARMS:
            raise ValueError("invalid_case")
        counts[arm] += 1
        arms = cases.setdefault(case, {})
        if arm in arms:
            duplicates.add(case)
        arms[arm] = row

    paired = [arms for case, arms in cases.items() if case not in duplicates and len(arms) == 2]
    metrics = {}
    for field in METRICS:
        values = [(_known(pair["before"], field), _known(pair["after"], field)) for pair in paired]
        known = [(before, after) for before, after in values if before is not None and after is not None]
        before_sum = sum(before for before, _ in known)
        after_sum = sum(after for _, after in known)
        metrics[field] = {
            "knownPairs": len(known), "unknownPairs": len(values) - len(known),
            "beforeP95": _p95(before for before, _ in known),
            "afterP95": _p95(after for _, after in known),
            "meanDelta": round((after_sum - before_sum) / len(known), 3) if known else None,
            "changePct": round(100 * (after_sum - before_sum) / before_sum, 3) if before_sum else None,
        }
    return {"schemaVersion": "awx.swe21-vibe-eval.v1", "sourceKind": kind,
            "arms": {arm: counts[arm] for arm in ARMS}, "matchedCases": len(paired),
            "duplicateCases": len(duplicates), "unmatchedCases": len(cases) - len(duplicates) - len(paired),
            "metrics": metrics}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        with args.input.open("rb") as source:
            raw = source.read(MAX_INPUT_BYTES + 1)
        if len(raw) > MAX_INPUT_BYTES:
            raise ValueError("input_too_large")
        report = compare(json.loads(raw))
    except (OSError, ValueError):
        print(json.dumps({"ok": False, "reason": "invalid_or_unavailable_aggregate"}))
        return 2
    report["sourceSha256"] = hashlib.sha256(raw).hexdigest()
    print(json.dumps(report, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
