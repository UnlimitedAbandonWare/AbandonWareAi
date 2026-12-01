"""Prepare blinded Devin packets and compare isolated retrieval or memory changes.

Only public reviewed or synthetic inputs may be exported. The CLI never
generates answers, calls an operations endpoint, sends packets or deploys.

Memory comparisons isolate the corpus version. Retention and correction need
current grounded support. Unsupported and wrong-owner controls need correct
abstention. Source-group declarations and binomial bounds do not establish
that a fixed holdout represents production traffic.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import secrets
import sys
import unicodedata
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.answer_quality.core import ContractError, ID, digest, read_json, require
from scripts.answer_quality.runs import no_links

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "data/agent-handoff/devin-sub"
DISPATCH = Path.home() / "grokbot-tools/devin-sub/runs"
SCHEMA = "demo1.devin-accuracy.v1"
TRACK_FIELDS = {"rag": "corpus", "weights": "weights", "memory": "corpus"}
MEMORY_TOPICS = {"retention": "SUPPORTED", "correction": "SUPPORTED",
                 "unsupported": "CORRECT_ABSTENTION", "wrong-owner": "CORRECT_ABSTENTION"}
ARM_FIELDS = {"baseModel", "weights", "corpus", "prompt"}
STUDY_FIELDS = ("datasetId", "dataClass", "scope", "track", "trainingGroups", "trainingContentSha256", "arms")
REASONS = {"SUPPORTED", "CONTRADICTED", "UNSUPPORTED", "CORRECT_ABSTENTION"}
ARMS = {"baseline", "candidate"}


def _id(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def _hex(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "abcdef0123456789" for c in value)


def question_sha256(question):
    normalized = " ".join(unicodedata.normalize("NFKC", question).casefold().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _packet_hash(packet):
    payload = json.dumps(packet, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _study(manifest):
    track = manifest["track"]
    require(track in TRACK_FIELDS, "invalid_track")
    require(manifest["dataClass"] in {"public-synthetic", "public-reviewed"}, "input_not_public")
    require(manifest["scope"] in {"offline", "product"}, "invalid_scope")
    require(_id(manifest["datasetId"]), "invalid_dataset_id")
    groups = manifest["trainingGroups"]
    require(isinstance(groups, list) and len(groups) <= 10000 and all(map(_id, groups)), "invalid_training_groups")
    hashes = manifest["trainingContentSha256"]
    require(isinstance(hashes, list) and len(hashes) <= 10000 and all(map(_hex, hashes)),
            "invalid_training_content_hashes")
    require(track == "rag" or (bool(groups) and bool(hashes)), "missing_training_provenance")
    arms = manifest["arms"]
    require(set(arms) == ARMS, "invalid_arms")
    for arm in arms.values():
        require(set(arm) == ARM_FIELDS and _id(arm["baseModel"])
                and all(_hex(arm[key]) for key in ARM_FIELDS - {"baseModel"}), "invalid_arm_identity")
    changed = {key for key in ARM_FIELDS if arms["baseline"][key] != arms["candidate"][key]}
    require(changed == {TRACK_FIELDS[track]}, "arms_not_isolated")
    return set(groups), set(hashes)


def _case(case, training, questions, track):
    require(all(_id(case[key]) for key in ("caseId", "topic", "sourceGroup")), "invalid_case_id")
    require(track != "memory" or case["topic"] in MEMORY_TOPICS, "invalid_memory_topic")
    train_groups, train_hashes = training
    require(case["sourceGroup"] not in train_groups, "training_holdout_overlap")
    for field in ("question", "evidence"):
        require(isinstance(case[field], str) and bool(case[field].strip())
                and len(case[field]) <= 1200, "invalid_public_text")
    question_hash = question_sha256(case["question"])
    require(question_hash not in train_hashes, "training_holdout_content_overlap")
    require(question_hash not in questions, "duplicate_holdout_question")
    questions.add(question_hash)
    for arm in ARMS:
        v = case[arm]
        require(set(v) == {"answer", "cite"} and type(v["cite"]) is bool
                and isinstance(v["answer"], str) and 1 <= len(v["answer"]) <= 1200, "invalid_answer")


def prepare(manifest, baseline_first=None):
    """Freeze a study and blind cases individually. Keep the plan local."""
    training = _study(manifest)
    cases = manifest["cases"]
    require(isinstance(cases, list) and 1 <= len(cases) <= 100, "invalid_case_count")
    study = {key: manifest[key] for key in STUDY_FIELDS}
    study_hash = digest(study)
    jobs, seen, questions = [], set(), set()
    choose = baseline_first or (lambda: secrets.randbelow(2) == 0)
    for case in cases:
        _case(case, training, questions, manifest["track"])
        case_id = case["caseId"]
        require(case_id not in seen, "duplicate_case")
        seen.add(case_id)
        a, b = ("baseline", "candidate") if choose() else ("candidate", "baseline")
        packet = {"caseId": case_id, "studySha256": study_hash, "question": case["question"], "evidence": case["evidence"],
                  "optionA": case[a], "optionB": case[b]}
        packet["taskDigest"] = _packet_hash(packet)
        jobs.append({"topic": case["topic"], "sourceGroup": case["sourceGroup"], "armA": a, "packet": packet})
    plan = dict(study)
    plan.update(schemaVersion=SCHEMA, jobs=jobs)
    return dict(plan, planSha256=digest(plan))


def _jobs(plan):
    require(plan["schemaVersion"] == SCHEMA, "invalid_plan_schema")
    require(plan["planSha256"] == digest({k: v for k, v in plan.items() if k != "planSha256"}),
            "plan_digest_mismatch")
    training = _study(plan)
    study_hash = digest({key: plan[key] for key in STUDY_FIELDS})
    rows, questions = {}, set()
    for job in plan["jobs"]:
        packet = job["packet"]
        case_id = packet["caseId"]
        require(job["armA"] in ARMS and case_id not in rows
                and packet["studySha256"] == study_hash, "invalid_plan_job")
        require(packet["taskDigest"] == _packet_hash({k: v for k, v in packet.items() if k != "taskDigest"}),
                "packet_digest_mismatch")
        _case(dict(caseId=case_id, topic=job["topic"], sourceGroup=job["sourceGroup"],
                   question=packet["question"], evidence=packet["evidence"],
                   baseline=packet["optionA"], candidate=packet["optionB"]), training, questions, plan["track"])
        rows[case_id] = job
    require(1 <= len(rows) <= 100, "invalid_case_count")
    return rows


def _decision(before, after, grounding_losses, incomplete, wins, losses):
    if incomplete:
        return "HOLD_INCOMPLETE"
    if losses or grounding_losses:
        return "HOLD_REGRESSION"
    if after <= before or not wins:
        return "HOLD_NO_IMPROVEMENT"
    return "REVIEW_CANDIDATE"


def _cohort_sha256(jobs):
    """Bind cases and evidence independently of answer text and arm order."""
    return digest([
        {"caseId": key, "topic": job["topic"], "sourceGroup": job["sourceGroup"],
         "question": job["packet"]["question"], "evidence": job["packet"]["evidence"]}
        for key, job in sorted(jobs.items())
    ])


def _lower_95(successes, total):
    """Invert the upper binomial tail for the exact one-sided lower bound."""
    if not successes:
        return 0.0
    coefficients = [(k, math.comb(total, k)) for k in range(successes, total + 1)]
    low, high = 0.0, 1.0
    for _ in range(54):
        p = (low + high) / 2
        tail = math.fsum(c * p**k * (1 - p)**(total - k) for k, c in coefficients)
        if tail < 0.05:
            low = p
        else:
            high = p
    return low


def _accuracy_evidence(jobs, baseline, candidate, wins, losses, missing):
    total = len(jobs)
    groups = len({job["sourceGroup"] for job in jobs.values()})
    computable = not missing and groups == total
    lower = _lower_95(candidate, total) if computable else None
    discordant = wins + losses
    paired_p = None
    if computable and discordant:
        paired_p = min(1, 2 * sum(math.comb(discordant, k) for k in range(min(wins, losses) + 1)) / 2**discordant)
    return {"method": "clopper-pearson-one-sided-95", "distinctSourceGroups": groups,
            "samplingAndIndependenceVerified": False,
            "boundStatus": "incomplete" if missing else "conditional" if computable else "repeated-source-groups",
            "baselineLower95Pct": round(100 * _lower_95(baseline, total), 6) if computable else None,
            "candidateLower95Pct": round(100 * lower, 6) if lower is not None else None,
            "pairedExactTwoSidedP": paired_p,
            "conditionalBoundReaches90": lower is not None and lower >= 0.90,
            "target90Supported": False}


def _memory_mark(mark, expected):
    grounded = expected == mark["reason"] == "SUPPORTED" and mark["grounded"]
    return dict(mark, correct=mark["reason"] == expected and (grounded or expected == "CORRECT_ABSTENTION"),
                grounded=grounded)


def _memory_evidence(jobs, scored):
    metrics = {}
    for topic in MEMORY_TOPICS:
        cases = [case for case, job in jobs.items() if job["topic"] == topic]
        observed = [scored[case] for case in cases if case in scored]
        row = {"totalCases": len(cases), "scoredCases": len(observed)}
        for i, arm in enumerate(("baseline", "candidate")):
            count = sum(pair[i]["correct"] for pair in observed)
            row[arm + "Matches"] = count
            row[arm + "Pct"] = round(100 * count / len(cases), 6) if cases and len(observed) == len(cases) else None
        metrics[topic] = row
    return metrics


def compare(plan, reviews):
    """Count only fully paired cases. Hold missing, contradictory or regressing runs."""
    jobs = _jobs(plan)
    memory_track = plan["track"] == "memory"
    scored, feedback = {}, []
    for receipt in reviews:
        case_id = receipt["caseId"]
        require(case_id in jobs and case_id not in scored, "duplicate_or_unknown_receipt")
        job = jobs[case_id]
        require(receipt["taskDigest"] == job["packet"]["taskDigest"], "receipt_packet_mismatch")
        x, y = receipt["optionA"], receipt["optionB"]
        for mark, option in zip((x, y), ("optionA", "optionB")):
            require(type(mark["correct"]) is bool and type(mark["grounded"]) is bool
                    and mark["reason"] in REASONS, "invalid_review_label")
            require(mark["correct"] == (mark["reason"] in {"SUPPORTED", "CORRECT_ABSTENTION"})
                    and (not mark["grounded"] or (mark["correct"] and job["packet"][option]["cite"])),
                    "inconsistent_review_label")
        if job["packet"]["optionA"] == job["packet"]["optionB"]:
            require(x["correct"] == y["correct"] and x["grounded"] == y["grounded"]
                    and (not memory_track or x["reason"] == y["reason"]),
                    "identical_arm_label_mismatch")
        before, after = (x, y) if job["armA"] == "baseline" else (y, x)
        expected = MEMORY_TOPICS[job["topic"]] if memory_track else None
        if expected is not None:
            before, after = _memory_mark(before, expected), _memory_mark(after, expected)
        scored[case_id] = (before, after)
        if not after["correct"] or (before["grounded"] and not after["grounded"]):
            row = {"caseId": case_id, "topic": job["topic"], "reason": after["reason"],
                   "baselineReason": before["reason"], "groundingLost": before["grounded"] and not after["grounded"]}
            if expected is not None:
                row.update(expectedReason=expected, candidateGrounded=after["grounded"])
            feedback.append(row)
    pairs = scored.values()
    base = sum(a["correct"] for a, _ in pairs)
    cand = sum(b["correct"] for _, b in pairs)
    wins = sum(b["correct"] and not a["correct"] for a, b in pairs)
    losses = sum(a["correct"] and not b["correct"] for a, b in pairs)
    grounding_losses = sum(a["grounded"] and not b["grounded"] for a, b in pairs)
    missing = sorted(jobs.keys() - scored.keys())
    total = len(jobs)
    pct = lambda count: None if missing else round(100 * count / total, 6)
    gain = pct(cand - base)
    output = {"schemaVersion": SCHEMA, "planSha256": plan["planSha256"], "cohortSha256": _cohort_sha256(jobs),
            "scope": plan["scope"],
            "dataClass": plan["dataClass"],
            "generationEvidence": "caller_supplied",
            "track": plan["track"], "totalPairs": total, "scoredPairs": len(scored),
            "missingCases": missing, "baselineCorrect": base, "candidateCorrect": cand,
            "baselineAccuracyPct": pct(base), "candidateAccuracyPct": pct(cand), "deltaPp": gain,
            "relativeLiftPct": round(100 * (cand - base) / base, 6) if base and not missing else None,
            "wins": wins, "losses": losses, "ties": len(scored) - wins - losses,
            "pairedOutcomes": {"bothCorrect": base - losses, "bothIncorrect": len(scored) - base - wins,
                               "candidateOnly": wins, "baselineOnly": losses},
            "baselineGrounded": sum(a["grounded"] for a, _ in pairs),
            "candidateGrounded": sum(b["grounded"] for _, b in pairs),
            "groundingLosses": grounding_losses, "feedback": feedback,
            "accuracyEvidence": _accuracy_evidence(jobs, base, cand, wins, losses, missing),
            "decision": _decision(base, cand, grounding_losses, missing, wins, losses)}
    if memory_track:
        output["memoryEvidence"] = _memory_evidence(jobs, scored)
    return output


def _issued_packet(context):
    require(isinstance(context, str) and context.startswith("Packet "), "dispatch_context_missing")
    return json.JSONDecoder().raw_decode(context[len("Packet "):])[0]


def load_reviews(plan, assignments):
    """Open owned terminal Devin artifacts only, matching the issued task."""
    jobs = _jobs(plan)
    require(isinstance(assignments, dict) and set(assignments) <= jobs.keys()
            and all(_id(rid) for rid in assignments.values())
            and len(set(assignments.values())) == len(assignments), "invalid_dispatch_assignments")
    reviews = []
    for case_id, run_id in assignments.items():
        issued_path = DISPATCH / run_id / "sub-run.json"
        result_path = RESULTS / run_id / "result.json"
        no_links(issued_path)
        no_links(result_path)
        issued = read_json(issued_path)
        packet = jobs[case_id]["packet"]
        require(issued["id"] == run_id and issued["access"] == "read-only"
                and issued["outRel"] == "data/agent-handoff/devin-sub/" + run_id
                and _issued_packet(issued["context"]) == packet, "dispatch_packet_mismatch")
        if issued["state"] not in {"DONE", "NEEDS_CONFIRM"} or not result_path.is_file():
            continue
        require(issued.get("modelArg") in {"swe-2-1-max", "swe-2-max", "swe-2-flash-max"} and bool(issued["startedAt"]), "devin_start_unconfirmed")
        artifact = read_json(result_path)
        if artifact["status"] != "DONE" or "evaluation" not in artifact:
            continue
        payload = artifact["evaluation"]
        require(payload["caseId"] == case_id, "result_assignment_mismatch")
        reviews.append(payload)
    return reviews


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    new = sub.add_parser("prepare")
    new.add_argument("--input", type=Path, required=True)
    new.add_argument("--out", type=Path, required=True)
    packet = sub.add_parser("packet")
    packet.add_argument("--plan", type=Path, required=True)
    packet.add_argument("--case", required=True)
    score = sub.add_parser("compare")
    score.add_argument("--plan", type=Path, required=True)
    score.add_argument("--assignments", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            plan = prepare(read_json(args.input))
            no_links(args.out.absolute())
            with args.out.open("x", encoding="utf-8") as stream:
                json.dump(plan, stream, ensure_ascii=False, indent=2)
            out = {"status": "PREPARED", "planSha256": plan["planSha256"],
                   "cases": [j["packet"]["caseId"] for j in plan["jobs"]]}
        else:
            plan = read_json(args.plan)
            out = (_jobs(plan)[args.case]["packet"] if args.command == "packet"
                   else compare(plan, load_reviews(plan, read_json(args.assignments))))
    except (ContractError, OSError, KeyError, TypeError, ValueError, AttributeError, UnicodeError) as exc:
        out = {"status": "INVALID_INPUT",
               "reason": str(exc) if isinstance(exc, ContractError) else "input_io_or_schema_error"}
        print(json.dumps(out, ensure_ascii=False))
        return 2
    print(json.dumps(out, ensure_ascii=False))
    return {"HOLD_INCOMPLETE": 4, "HOLD_REGRESSION": 1}.get(out.get("decision"), 0)


if __name__ == "__main__":
    raise SystemExit(main())
