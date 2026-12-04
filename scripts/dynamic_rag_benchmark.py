#!/usr/bin/env python3
"""Compare observed Dynamic RAG measurements by stable scenario ID.

Inputs may be baseline/measurement files, captured /chat turns, or Playwright
JSON reports with `dynamic-rag-measurement` JSON attachments. The CLI reads
saved measurements and never sends a chat request.
"""

import argparse
import base64
import json
import math
from pathlib import Path
from statistics import mean


BASELINE = (Path(__file__).resolve().parents[1] / "data/agent-handoff/devin-fleet"
            / "dynamic-rag-before-baseline-20261201.json")
NOT_OBSERVED = "NOT_OBSERVED"
OBSERVED_ROUTE = "observedRoute"
DIRECT_FIELDS = {
    "searchCalls": "rag.dynamic.searchCalls",
    "dedupedCount": "rag.dynamic.dedupedCount",
    "ragCalls": "rag.dynamic.ragCalls",
    "ragEvidenceCount": "prompt.ragCount",
    "kgCalls": "rag.dynamic.kgCalls",
    "agentCalls": "rag.dynamic.agentCalls",
    "ttftMs": "providerTtftMs",
    "firstBodyMs": "controllerFirstBodyMs",
    "totalLatencyMs": "wallMs",
    "serverElapsedMs": "serverElapsedMs",
    "unnecessaryContextCount": "unnecessaryContextCount",
    "providerFallbackCount": "fallbackCount",
    "inputTokens": "inputTokens",
    "outputTokens": "outputTokens",
    "totalTokens": "totalTokens",
    "costUsd": "costUsd",
}
RATE_FIELDS = {
    "duplicateSearchSuppressed": "rag.dynamic.duplicateSearchSuppressed",
    "ragActivated": "ragUsed",
    "kgActivated": "rag.dynamic.kgActivated",
    "followUpAccuracy": "followUpCorrect",
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def attachment_rows(item, report_dir):
    for attachment in item.get("attachments", []):
        if attachment.get("name") != "dynamic-rag-measurement":
            continue
        if "body" in attachment:
            payload = json.loads(base64.b64decode(attachment["body"], validate=True))
        else:
            path = (report_dir / attachment["path"]).resolve(strict=True)
            if not path.is_relative_to(report_dir):
                raise ValueError("measurement attachment must be within the report directory")
            payload = read_json(path)
        yield from measurement_rows(payload, report_dir)
    for key in ("suites", "specs", "tests", "results"):
        for child in item.get(key, []):
            yield from attachment_rows(child, report_dir)


def measurement_rows(payload, report_dir):
    if isinstance(payload, list):
        yield from payload
    elif "suites" in payload or "attachments" in payload:
        yield from attachment_rows(payload, report_dir)
    else:
        for key in ("results", "measurements", "turns"):
            if key in payload:
                yield from payload[key]
                return
        yield payload


def read_measurements(path):
    by_id = {}
    for row in measurement_rows(read_json(path), path.resolve().parent):
        scenario = row.get("scenarioId") or row.get("id")
        if not isinstance(scenario, str) or not scenario.strip():
            raise ValueError("each measurement needs a stable id or scenarioId")
        if scenario in by_id:
            raise ValueError(f"duplicate measurement ID: {scenario}")
        by_id[scenario] = observations(row)
    if not by_id:
        raise ValueError("no Dynamic RAG measurements found")
    return by_id


def number(value):
    if type(value) is int and value >= 0:
        return value
    if type(value) is float and math.isfinite(value) and value >= 0:
        return value
    return None


def flag(value):
    return int(value) if type(value) is bool else None


def observed_identity(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if value.lower() not in ("", "unknown", "none", "not_observed", "unavailable") else None


def observations(row):
    # The live and history envelopes can both supply the per-answer receipt.
    fields = (row.get("turnTrace") or {}).get("fields") or {}
    receipt = row.get("executionTrace") or fields.get("executionTrace") or {}
    observed = {**(receipt.get("facts") or {}), **(row.get("facts") or {}), **row,
                **(row.get("metrics") or {})}
    metrics = {
        name: number(observed.get(name, observed.get(field)))
        for name, field in DIRECT_FIELDS.items()
    }
    metrics.update({
        name: flag(observed.get(name, observed.get(field))) for name, field in RATE_FIELDS.items()
    })
    # Only the transport counter of an OAuth-only turn covers all LLM sends.
    llm_calls = observed.get("llmCalls")
    if llm_calls is None and observed.get("chat.llm.authOnly") is True:
        llm_calls = observed.get("chat.llm.oauthTransports")
    metrics["llmCalls"] = number(llm_calls)

    # The stale outcome records a fresh-search decision. Cache eviction needs its own observation.
    reuse = observed.get("rag.dynamic.reuseOutcome")
    if reuse in ("reused", "no_eligible_prior_evidence", "staleness_requires_fresh_evidence"):
        reuse_hit = int(reuse == "reused")
        reuse_invalidated = int(reuse == "staleness_requires_fresh_evidence")
    else:
        reuse_hit = flag(observed.get("web.evidenceSupplier.priorEvidenceReused"))
        reuse_invalidated = None
    metrics["reuseHit"] = flag(observed["reuseHit"]) if "reuseHit" in observed else reuse_hit
    metrics["reuseInvalidated"] = (
        flag(observed["reuseInvalidated"]) if "reuseInvalidated" in observed else reuse_invalidated
    )
    metrics[OBSERVED_ROUTE] = tuple(observed_identity(observed.get(field))
                                    for field in ("observedProvider", "observedModel"))
    return metrics


def compare(before, after, *, require_observed_route_match=False):
    paired = []
    route_mismatch = 0
    route_missing = 0
    for key in sorted(before.keys() & after.keys()):
        routes = zip(before[key].get(OBSERVED_ROUTE, (None, None)),
                     after[key].get(OBSERVED_ROUTE, (None, None)))
        identities = list(routes)
        if any(left and right and left != right for left, right in identities):
            route_mismatch += 1
            continue
        if any(not left or not right for left, right in identities):
            route_missing += 1
            if require_observed_route_match:
                continue
        paired.append(key)

    metrics = next(iter(before.values()))
    summaries = {}
    for metric in metrics:
        if metric == OBSERVED_ROUTE:
            continue
        pairs = [(before[key][metric], after[key][metric]) for key in paired
                 if before[key][metric] is not None and after[key][metric] is not None]
        summaries[metric] = {
            "beforeObserved": sum(row[metric] is not None for row in before.values()),
            "afterObserved": sum(row[metric] is not None for row in after.values()),
            "pairedObserved": len(pairs),
            "beforePairedMean": mean(a for a, _ in pairs) if pairs else NOT_OBSERVED,
            "afterPairedMean": mean(b for _, b in pairs) if pairs else NOT_OBSERVED,
            "delta": mean(b - a for a, b in pairs) if pairs else NOT_OBSERVED,
        }
    return {
        "schema": "awx.dynamic-rag-benchmark.v1",
        "deltaDefinition": "mean(after - before) across observed pairs; flags are rates",
        "pairedScenarios": len(paired),
        "routeMismatchScenarios": route_mismatch,
        "routeMissingScenarios": route_missing,
        "requireObservedRouteMatch": require_observed_route_match,
        "beforeOnlyScenarios": len(before.keys() - after.keys()),
        "afterOnlyScenarios": len(after.keys() - before.keys()),
        "metrics": summaries,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, default=BASELINE)
    parser.add_argument("--after", type=Path, required=True)
    parser.add_argument("--output", type=Path, help="write aggregate JSON to this file")
    parser.add_argument("--require-observed-route-match", action="store_true",
                        help="exclude pairs lacking a matching observed provider and model in both arms")
    args = parser.parse_args(argv)
    try:
        report = compare(read_measurements(args.before), read_measurements(args.after),
                         require_observed_route_match=args.require_observed_route_match)
        output = json.dumps(report, indent=2, allow_nan=False) + "\n"
        if args.output:
            args.output.write_text(output, encoding="utf-8")
        else:
            print(output, end="")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.exit(2, f"measurement error: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
