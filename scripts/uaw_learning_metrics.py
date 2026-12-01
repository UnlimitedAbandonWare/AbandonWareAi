"""Read-only, redacted UAW receipt-ledger metrics. No dispatch or provider calls."""
from __future__ import annotations

import argparse
from collections import Counter
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HEX = re.compile(r"[0-9a-f]{64}\Z")


def number(value, *, integer=False):
    try:
        return (type(value) in ((int,) if integer else (int, float))
                and math.isfinite(value) and value >= 0)
    except OverflowError:
        return False


def ratio(numerator, denominator, basis):
    valid = number(numerator) and number(denominator) and denominator > 0
    return {"numerator": numerator, "denominator": denominator,
            "value": numerator / denominator if valid else None,
            "status": "observed-ledger" if valid else "unknown", "basis": basis}


def cards_from(jobs):
    cards = []
    for job in jobs.values():
        if job.get("phase") != "collected" or job.get("evidenceResultObserved") is not True:
            continue
        rows = job.get("cards", [job["card"]] if "card" in job else [])
        if isinstance(rows, list):
            cards.extend(card for card in rows if isinstance(card, dict))
    return cards


def review_decisions(state, cards):
    """Bind each distinct review to the ordered scope that it classified."""
    runs = [state.get(key) for key in ("primaryRunId", "crossRunId")]
    if not all(isinstance(run, str) and run for run in runs) or runs[0] == runs[1]:
        return None
    keys = [card.get("cardId", card.get("topic")) for card in cards]
    if not keys or not all(isinstance(key, str) for key in keys) or len(set(keys)) != len(keys):
        return None
    cross = state.get("cross")
    narrowed = isinstance(cross, dict) and cross.get("omitPrimaryConflicts") is True
    decisions = []
    for name in ("primaryVerdict", "crossVerdict"):
        scope = cards
        if name == "crossVerdict" and narrowed:
            scope = [card for card, key in zip(cards, keys) if decisions[0][key] != "conflict"]
        scoped_keys = {card.get("cardId", card.get("topic")) for card in scope}
        digest = hashlib.sha256(json.dumps(scope, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if name == "crossVerdict" and narrowed and cross.get("evidenceSha256") != digest:
            return None
        verdict = state.get(name)
        if not isinstance(verdict, dict) or verdict.get("evidenceSha256") != digest:
            return None
        labels = [(key, label) for label in ("approved", "retry", "conflict")
                  for key in verdict.get(label, [])] if all(
                      isinstance(verdict.get(label), list) for label in ("approved", "retry", "conflict")) else []
        if (not all(isinstance(key, str) for key, _ in labels) or len(labels) != len(scoped_keys)
                or {key for key, _ in labels} != scoped_keys):
            return None
        decisions.append(dict(labels))
    return decisions


def row_counts(state, jobs, cards):
    rows = [job.get("candidateRows") for job in jobs.values() if "candidateRows" in job]
    candidates = sum(rows) if all(number(row, integer=True) for row in rows) else None
    if candidates is not None and candidates < len(cards):
        candidates = None
    rejected = Counter()
    for source in [state.get("admissionRejections", {}), *(job.get("rejections", {}) for job in jobs.values())]:
        if isinstance(source, dict):
            rejected.update({key: count for key, count in source.items() if number(count, integer=True)})
    return candidates, rejected


def quantify_web(state):
    raw_jobs = state.get("jobs")
    jobs = {key: job for key, job in raw_jobs.items() if isinstance(job, dict)} if isinstance(raw_jobs, dict) else {}
    cards = cards_from(jobs)
    candidates, rejected = row_counts(state, jobs, cards)
    reviews = review_decisions(state, cards)
    paired = len(reviews[1]) if reviews else None
    agreement = sum(reviews[0][key] == reviews[1][key] for key in reviews[1]) if reviews else None
    accepted = sum(all(review[key] == "approved" for review in reviews) for key in reviews[1]) if reviews else None
    reviewed = sum(len(review) for review in reviews) if reviews else None
    conflicts = sum(label == "conflict" for review in reviews for label in review.values()) if reviews else None
    staged, elapsed = state.get("acceptedCount"), state.get("elapsedSeconds")
    terminal = state.get("phase") in {"staged", "quarantined"} and bool(state.get("cycleFinishedAt"))
    valid_staged = (staged if number(staged, integer=True) and terminal and (
        staged == 0 or accepted is not None and staged <= accepted) else None)
    runs = {job["runId"] for job in jobs.values() if isinstance(job.get("runId"), str) and job["runId"]}
    completed = {job["runId"] for job in jobs.values() if isinstance(job.get("runId"), str)
                 and job["runId"] in runs and job.get("completionObserved") is True}
    covered = sum(bool(cards_from({key: job})) and isinstance(job.get("runId"), str)
                  and bool(job["runId"]) for key, job in jobs.items())
    return {"sessions": {"plannedTopics": len(jobs), "registeredResearchRuns": len(runs),
                         "completedReceipts": len(completed), "startedSessions": None},
            "harmony": {
                "topicCoverage": ratio(covered, len(jobs), "topics with receipt-verified reviewable cards / planned topics"),
                "duplicateRejectionRate": ratio(rejected["duplicate"], candidates, "duplicate rejections / observed candidate rows"),
                "reviewerAgreement": ratio(agreement, paired, "matching labels / input-bound independent review pairs"),
                "reviewConflictRate": ratio(conflicts, reviewed,
                                            "conflict labels / all input-bound review labels")},
            "efficiency": {
                "stagedArtifactsPerObservedSecond": ratio(valid_staged, elapsed if number(elapsed) else None,
                                                           "verified staged rows / persisted observed cycle seconds"),
                "crossReviewCardsOmitted": len(reviews[0]) - paired if reviews else None,
                "providerCalls": None, "tokenCount": None, "costUsd": None,
                "stagedArtifactsPerProviderCall": None, "stagedArtifactsPerResourceUnit": None},
            "validity": {
                "evidencePassRate": ratio(len(cards), candidates, "receipt-verified reviewable cards / observed candidate rows"),
                "independentReviewPassRate": ratio(accepted, paired, "both reviewers approve / input-bound review pairs"),
                "productQualityLiftPp": None},
            "interpretation": "Persisted coordinator ledger; no new provider validation or product training proof."}


def timestamp(value):
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None else None
    except (AttributeError, TypeError, ValueError):
        return None


def quantify_pool(state, control, clock):
    state = state if isinstance(state, dict) else {}
    control = control if isinstance(control, dict) else {}
    slots = state.get("slots")
    slots = slots if isinstance(slots, list) and all(isinstance(slot, dict) for slot in slots) else None
    counts = Counter(slot.get("phase") if isinstance(slot.get("phase"), str) else "UNKNOWN" for slot in slots or [])
    enabled = control.get("enabled")
    mode = control.get("mode", "auto")
    revision = control.get("revision", 0)
    valid = (type(control.get("schema")) is int and control["schema"] == 1 and type(enabled) is bool
             and mode in ("auto", "manual") and number(revision, integer=True))
    manual = mode == "manual"
    target = control.get("desiredTarget")
    if manual and (not number(target, integer=True) or not 1 <= target <= 999):
        valid = False
    if not manual and target is not None:
        valid = False
    resources = state.get("resources") if isinstance(state.get("resources"), dict) else {}
    sampled = timestamp(resources.get("sampledAt"))
    fresh = bool(sampled and -5 <= (clock - sampled).total_seconds() <= 120)
    effective = resources.get("effectiveDevinTarget")
    cpu, ram = resources.get("cpuPercent"), resources.get("freeRamGB")
    effective_valid = (fresh and valid and number(effective, integer=True) and slots is not None
                       and effective <= len(slots) and number(cpu) and cpu < 87 and number(ram) and ram >= 4
                       and (not manual or effective <= target) and (enabled or effective == 0))
    return {"physicalSlots": len(slots) if slots is not None else None,
            "configuredLogicalRoles": 2 * len(slots) if slots is not None else None,
            "desiredTarget": target if valid and manual else None,
            "controlMode": mode if valid else "invalid",
            "operatorState": ("ON" if enabled else "OFF") if valid else "INVALID",
            "resourceEffectiveTarget": 0 if valid and not enabled else effective if effective_valid else None,
            "resourcesFresh": fresh, "resourceSampleAt": sampled.isoformat() if sampled else None,
            "occupiedSlots": sum(count for phase, count in counts.items() if phase != "WAITING") if slots is not None else None,
            "runningSlots": counts["RUNNING"] if slots is not None else None,
            "queuedSlots": counts["RESERVED"] if slots is not None else None,
            "reviewSlots": sum(count for phase, count in counts.items() if isinstance(phase, str) and "REVIEW" in phase) if slots is not None else None,
            "heldSlots": sum(count for phase, count in counts.items() if isinstance(phase, str) and any(
                code in phase for code in ("HOLD", "UNKNOWN", "QUARANTINE"))) if slots is not None else None,
            "actualRunningSessions": None,
            "interpretation": "Slot phases are persisted ownership, not live process or provider session counts."}


def paired_lift(packet):
    unknown = {"status": "unavailable", "kind": "unobserved", "pairedCases": None,
               "baselineCorrect": None, "candidateCorrect": None, "deltaPp": None,
               "productQualityLiftPp": None}
    # Live uplift requires independently validated runtime receipts, absent from this reader.
    if not isinstance(packet, dict) or packet.get("kind") != "synthetic":
        return unknown
    pairs = packet.get("pairs")
    if not isinstance(pairs, list) or not pairs:
        return unknown
    seen_cases, seen_requests, baseline, candidate = set(), set(), 0, 0
    for pair in pairs:
        if not isinstance(pair, dict) or not isinstance(pair.get("pairId"), str) or pair["pairId"] in seen_cases:
            return unknown
        seen_cases.add(pair["pairId"])
        arms = [pair.get(name) for name in ("baseline", "candidate")]
        if not all(isinstance(arm, dict) for arm in arms):
            return unknown
        for arm in arms:
            request = arm.get("requestId")
            if (not isinstance(request, str) or not request or request in seen_requests
                    or type(arm.get("correct")) is not bool):
                return unknown
            seen_requests.add(request)
        for key in ("querySha256", "evidenceSha256"):
            if not isinstance(arms[0].get(key), str) or not HEX.fullmatch(arms[0][key]) or arms[0][key] != arms[1].get(key):
                return unknown
        baseline += arms[0]["correct"]
        candidate += arms[1]["correct"]
    return {"status": "synthetic-only", "kind": "synthetic", "pairedCases": len(pairs),
            "baselineCorrect": baseline, "candidateCorrect": candidate,
            "deltaPp": 100 * (candidate - baseline) / len(pairs), "productQualityLiftPp": None,
            "packetSha256": hashlib.sha256(json.dumps(packet, sort_keys=True).encode()).hexdigest()}


def synthetic_demo():
    pairs = []
    for index, before in enumerate((False, True)):
        digest = hashlib.sha256(f"public-synthetic-case-{index}".encode()).hexdigest()
        pair = {"pairId": f"synthetic-{index}"}
        for arm, correct in (("baseline", before), ("candidate", True)):
            pair[arm] = {"requestId": f"synthetic-{index}-{arm}", "querySha256": digest,
                         "evidenceSha256": digest, "correct": correct}
        pairs.append(pair)
    return {"kind": "synthetic", "pairs": pairs, "note": "Invented fixture scores; no model or product execution."}


def offline_evaluation(packet):
    """Preserve the existing evaluator's scored-pair denominator and offline scope."""
    unknown = {"status": "unavailable", "scoredPairs": None, "totalPairs": None,
               "baselineCorrect": None, "candidateCorrect": None, "deltaPp": None,
               "productQualityLiftPp": None, "receiptRevalidated": False}
    if not isinstance(packet, dict) or not isinstance(packet.get("reranker"), dict):
        return unknown
    score = packet["reranker"]
    keys = ("totalPairs", "scoredPairs", "baselineCorrect", "candidateCorrect")
    if (score.get("scope") != "offline" or not all(number(score.get(key), integer=True) for key in keys)
            or not 0 < score["scoredPairs"] <= score["totalPairs"]
            or max(score["baselineCorrect"], score["candidateCorrect"]) > score["scoredPairs"]
            or not all(isinstance(value, str) and HEX.fullmatch(value)
                       for value in (packet.get("studyDigest"), score.get("planSha256")))):
        return unknown
    delta = 100 * (score["candidateCorrect"] - score["baselineCorrect"]) / score["scoredPairs"]
    if type(score.get("deltaPp")) not in (int, float) or not math.isclose(score["deltaPp"], delta):
        return unknown
    return dict(unknown, status="persisted-offline-score", **{key: score[key] for key in keys},
                deltaPp=delta, studyDigest=packet["studyDigest"], planSha256=score["planSha256"])


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate-json-key")
        result[key] = value
    return result


def read_ledger(path, label):
    provenance = {"source": label, "status": "missing", "sha256": None, "bytes": None}
    if path is None:
        return {}, provenance
    path = Path(path)
    resolved = path.resolve()
    if resolved.suffix.lower() != ".json" or any(part.lower() in {".secrets", ".env", "auth.json"} for part in resolved.parts):
        provenance["status"] = "refused"
        return {}, provenance
    try:
        raw = path.read_bytes()
        provenance.update(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw), status="observed")
        value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite-json")))
        if not isinstance(value, dict):
            raise ValueError("not-object")
        return value, provenance
    except FileNotFoundError:
        return {}, provenance
    except (OSError, ValueError, UnicodeError):
        provenance["status"] = "invalid"
        return {}, provenance


def build_report(web, *, pool=None, control=None, evaluation=None, rag_evaluation=None, provenance=(), clock=None):
    clock = clock or dt.datetime.now(dt.timezone.utc)
    return {"schemaVersion": 1, "deliveryMarker": "UAW_SOL1_20261118_QUANTIFY",
            "generatedAt": clock.isoformat(), "web": quantify_web(web),
            "generalPool": quantify_pool(pool or {}, control or {}, clock),
            "pairedEvaluation": paired_lift(evaluation), "ragWeightEvaluation": offline_evaluation(rag_evaluation),
            "provenance": list(provenance),
            "limits": ["Logical roles and registered work are not started sessions.",
                       "Staged artifacts do not prove product use, training or quality lift.",
                       "Cost, tokens, provider calls and resource-normalized efficiency are unobserved.",
                       "No current provider entitlement, live process census or Telegram send was performed."]}


def markdown(report):
    lines = ["# UAW quantified learning (persisted ledgers)", "", f"Generated: {report['generatedAt']}", "",
             "| Metric | Numerator | Denominator | Value |", "|---|---:|---:|---:|"]
    for group in ("harmony", "efficiency", "validity"):
        for name, value in report["web"][group].items():
            if isinstance(value, dict):
                lines.append(f"| {name} | {value['numerator']} | {value['denominator']} | {value['value']} |")
    lines.extend(["", "Pool counts (persisted state):", "", "```json",
                  json.dumps(report["generalPool"], indent=2, allow_nan=False), "```", "",
                  "Paired evaluation: " + json.dumps(report["pairedEvaluation"], allow_nan=False), "",
                  "Existing RAG weight evaluation (offline, receipts not revalidated): "
                  + json.dumps(report["ragWeightEvaluation"], allow_nan=False), "",
                  "Sources (hashes bind this report to exact file bytes):", ""])
    lines.extend(f"- {item['source']}: {item['status']}; sha256={item['sha256']}" for item in report["provenance"])
    lines.extend(["", *["- " + limit for limit in report["limits"]], ""])
    return "\n".join(lines)


def write_report(path, content, forbidden):
    path = Path(path).resolve()
    if not path.is_relative_to(ROOT) or path in forbidden or path.suffix.lower() not in {".json", ".md"}:
        raise ValueError("output-outside-report-boundary")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(content)
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web-state", type=Path, default=ROOT / "var/uaw-autolearn-boot/state.json")
    parser.add_argument("--pool-state", type=Path)
    parser.add_argument("--control-state", type=Path)
    parser.add_argument("--evaluation", type=Path)
    parser.add_argument("--synthetic-demo", action="store_true")
    parser.add_argument("--json-output", type=Path)
    parser.add_argument("--markdown-output", type=Path)
    args = parser.parse_args(argv)
    paths = [args.web_state, args.pool_state, args.control_state, args.evaluation]
    loaded = [read_ledger(path, label) for path, label in zip(paths, ("web", "pool", "control", "evaluation"))]
    evaluation = synthetic_demo() if args.synthetic_demo else loaded[3][0]
    report = build_report(loaded[0][0], pool=loaded[1][0], control=loaded[2][0], evaluation=evaluation,
                          rag_evaluation=loaded[3][0],
                          provenance=[item[1] for item in loaded])
    content = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    forbidden = {path.resolve() for path in paths if path is not None}
    if args.json_output:
        write_report(args.json_output, content, forbidden)
    if args.markdown_output:
        write_report(args.markdown_output, markdown(report), forbidden)
    summary = {"deliveryMarker": report["deliveryMarker"], "sources": [p["status"] for p in report["provenance"]],
                      "productQualityLiftPp": None, "pairedEvaluationKind": report["pairedEvaluation"]["kind"]}
    print(json.dumps(summary if args.json_output or args.markdown_output else report, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
