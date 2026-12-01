"""Combine bounded Git automation receipts and baseline counts for the handoff."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path

from git_auto_commit_policy import emit, safe_regular, write_json

DEFAULT_HANDOFF = "data/agent-handoff/git-autocommit-20261201"
MAX_RECEIPTS = 500
MAX_JSON_BYTES = 1024 * 1024


def read_receipt(path):
    try:
        with path.open("rb") as stream:
            body = stream.read(MAX_JSON_BYTES + 1)
        doc = json.loads(body) if len(body) <= MAX_JSON_BYTES else None
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def build_report(baseline, receipts, verification=None, daily=None):
    outcomes = Counter()
    deferrals = Counter()
    verify_total = 0
    verify_pass = 0
    committed_paths = 0
    for receipt in receipts:
        outcome = receipt.get("outcome", "unknown")
        outcomes[outcome] += 1
        if outcome == "deferred":
            deferrals[receipt.get("deferred") or "unknown"] += 1
        if outcome == "committed":
            committed_paths += len(receipt.get("paths") or [])
        rows = receipt.get("verification") or []
        verify_total += len(rows)
        verify_pass += sum(row.get("exit") == 0 for row in rows)
    return {"schemaVersion": "awx.git-autocommit-summary.v1",
            "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
            "baseline": {"trackedDirtyCount": (baseline.get("trackedDirty") or {}).get("total"),
                         "head": (baseline.get("gitState") or {}).get("head"),
                         "publishReview": (baseline.get("publishReviewOriginCodexBranch") or {}).get("verdict")},
            "receiptsRead": len(receipts), "outcomes": dict(outcomes), "deferrals": dict(deferrals),
            "committedPaths": committed_paths, "unitVerification": {"passed": verify_pass, "total": verify_total},
            "acceptance": verification, "latestDaily": daily}


def recent_receipts(repo):
    paths = []
    folder = repo / "var/git-autocommit/runs"
    for path in folder.glob("*.json"):
        if safe_regular(repo, path.relative_to(repo).as_posix()):
            paths.append((path.stat().st_mtime_ns, path.name, path))
    paths.sort(reverse=True)
    return [doc for _, _, path in paths[:MAX_RECEIPTS] if (doc := read_receipt(path))]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--baseline", type=Path, default=Path(DEFAULT_HANDOFF) / "wave1-baseline.json")
    parser.add_argument("--verification", type=Path)
    parser.add_argument("--output", type=Path, default=Path(DEFAULT_HANDOFF) / "summary-report.json")
    args = parser.parse_args(argv)
    repo = args.repo.resolve()
    baseline = read_receipt(repo / args.baseline)
    verification = read_receipt(repo / args.verification) if args.verification else None
    if baseline is None or args.verification and verification is None:
        return emit({"outcome": "deferred", "deferred": "missing-report-input"}, 2)
    try:
        from git_cycle_health import latest_daily

        result = build_report(baseline, recent_receipts(repo), verification, latest_daily(repo))
        write_json(repo / args.output, result)
    except (OSError, ValueError, TypeError):
        return emit({"outcome": "deferred", "deferred": "report-io-or-schema-error"}, 2)
    return emit({"outcome": "written", "receiptsRead": result["receiptsRead"], "outcomes": result["outcomes"]}, 0)


if __name__ == "__main__":
    raise SystemExit(main())
