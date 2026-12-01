"""Run a blinded RAG reranker comparison after each locally learned weight change."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from devin_accuracy_eval import (
    DISPATCH, RESULTS, ContractError, compare, digest, load_reviews, no_links, prepare, read_json, require,
)

BENCHMARK = Path(__file__).resolve().parent / "fixtures/uaw_rag_reranker_synthetic.json"
RUN_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[a-z0-9-]{1,120}")
PANELS = ("a", "b")
PENDING = {"PENDING", "RUNNING", "NEEDS_CONFIRM"}
TOPICS = {
    "rules": "규정과 상한",
    "revision": "적용 순서",
    "unanswerable": "금액이 공개되지 않은 질문",
    "comparison": "근거 수치",
    "exception": "긴급 복구에 한해서만 허용되는 예외",
}


def read_local(path):
    no_links(path.absolute())
    return read_json(path)


def dot(weights, features):
    require(isinstance(features, list) and len(features) == len(weights) and all(
        type(value) in (int, float) and abs(value) <= 10000 and math.isfinite(value) for value in features
    ), "invalid_rag_features")
    return math.fsum(w * x for w, x in zip(weights, features))


def train(benchmark, initial):
    require(benchmark["schema"] == "uaw.synthetic-rag-reranker.v1", "invalid_rag_benchmark")
    require(isinstance(initial, list) and 1 <= len(initial) <= 12, "invalid_initial_weights")
    dot([1] * len(initial), initial)
    weights = list(initial)
    step, iterations, training = (benchmark[key] for key in ("step", "iterations", "training"))
    require(type(step) in (float, int) and 0 < step <= 1 and type(iterations) is int
            and 1 <= iterations <= 16 and 1 <= len(training) <= 200, "invalid_training_schedule")
    for _ in range(iterations):
        for row in training:
            positive, negative = row["supported"], row["distractor"]
            if dot(weights, positive) <= dot(weights, negative):
                weights = [w + step * (p - n) for w, p, n in zip(weights, positive, negative)]
    dot([1] * len(weights), weights)
    return weights


def comparison_plan(benchmark, initial, learned):
    rows = benchmark["heldout"]
    require(len(rows) == 5 and {row["topic"] for row in rows} == TOPICS.keys(), "invalid_holdout_topics")
    corpus = digest(rows)
    common = {"baseModel": "synthetic-linear-rag-reranker", "corpus": corpus,
              "prompt": digest("literal-top-document-v1")}

    def answer(row, weights):
        # Stable fallback on a tie mirrors the original experiment.
        positive, negative = row["supported"], row["distractor"]
        top = positive if dot(weights, positive["features"]) > dot(weights, negative["features"]) else negative
        return {"answer": top["text"], "cite": True}

    manifest = {
        "datasetId": benchmark["datasetId"], "dataClass": "public-synthetic",
        "scope": "offline", "track": "weights",
        "trainingGroups": [row["sourceGroup"] for row in benchmark["training"]],
        "trainingContentSha256": [row["contentSha256"] for row in benchmark["training"]],
        "arms": {"baseline": dict(common, weights=digest(initial)),
                 "candidate": dict(common, weights=digest(learned))},
        "cases": [dict({key: row[key] for key in ("caseId", "topic", "sourceGroup", "question", "evidence")},
                       baseline=answer(row, initial), candidate=answer(row, learned)) for row in rows],
    }
    return prepare(manifest)


def begin(benchmark):
    # Synthetic review can describe a candidate. Each benchmark owns its baseline.
    initial = benchmark["initial"]
    learned = train(benchmark, initial)
    identity = digest(benchmark)
    weights = {"initial": initial, "learned": learned}
    if initial == learned:
        return {"inputDigest": identity, "phase": "unchanged", "weights": weights}
    plan = comparison_plan(benchmark, initial, learned)
    return {"inputDigest": identity, "phase": "judging", "weights": weights, "plan": plan,
            "studyDigest": digest([identity, weights]), "assignments": {panel: {} for panel in PANELS}}


def issue(state, jobs, save, policy, delegate):
    if not jobs:
        return
    reason = policy()
    if reason:
        if state.get("lastHold") != reason:
            state["lastHold"] = reason
            save(state)
        return
    state.pop("lastHold", None)
    for goal, title, context, destination, key in jobs:
        # Persist the reservation before dispatch. Ambiguous delivery stays held.
        if key in destination:
            continue
        destination[key] = "reserved"
        save(state)
        reply = delegate(title, goal, context)
        run = reply.get("run_id")
        if not reply.get("ok") or not isinstance(run, str) or not RUN_ID.fullmatch(run):
            state.update(phase="hold", lastHold="dispatch_unconfirmed")
            return
        destination[key] = run
        save(state)


def recovered_judge(receipt):
    """Recover a judge result when only the native citation display check failed."""
    value = receipt.get("runDir")
    if not isinstance(value, str) or not value:
        return False
    directory = Path(value)
    expected = DISPATCH.parents[1] / "devin-dispatch/runs"
    require(directory.is_absolute() and directory.parent == expected, "invalid_dispatch_run_directory")
    # The dispatcher archives completed codexsub folders without rewriting their receipts.
    evidence_dir = directory if directory.exists() else expected / "_archive" / "codexsub" / directory.name
    try:
        meta = read_local(evidence_dir / "meta.json")
        summary = read_local(evidence_dir / "runner-summary.json")
        runner = read_local(evidence_dir / "runner-output/run.json")
        gate = read_local(evidence_dir / "uaw-evidence.json")
    except FileNotFoundError:
        return False
    brief = DISPATCH / receipt["id"] / f"PASTE_DEVIN_codexsub-{receipt['id']}.txt"
    require(Path(meta["runDir"]) == directory and Path(meta["brief"]) == brief
            and Path(receipt["brief"]) == brief and meta["pid"] == receipt["pid"],
            "unbound_dispatch_metadata")
    child = runner.get("pid")
    require(runner["scope"] == "devin-dispatch" and type(child) is int and child > 0
            and all(item.get("status") == "passed" and item.get("exitCode") == 0
                    and item.get("verificationExitCode") == 0
                    and item.get("processExit", {}).get("confirmed") is True
                    and item["processExit"].get("scope") == "launched_process"
                    and item["processExit"].get("pid") == child
                    for item in (summary, runner)), "unbound_dispatch_exit")
    return (gate.get("readOnly") is True and gate.get("mode") == "enforce"
            and gate.get("action") == "evidence" and gate.get("kind") == "devin"
            and Path(gate["runDir"]) == directory and gate.get("hasFileLineCitation") is False
            and gate.get("verdictIn") == "DONE" and gate.get("verdictOut") == "EXITED_UNVERIFIED")


def ready_run(run, *, judge=False):
    require(isinstance(run, str) and RUN_ID.fullmatch(run), "unknown_dispatch")
    try:
        receipt = read_local(DISPATCH / run / "sub-run.json")
    except FileNotFoundError:
        return False
    require(receipt["id"] == run and receipt["access"] == "read-only"
            and receipt["dryRun"] is False, "devin_run_mismatch")
    if receipt["state"] in PENDING and not (
            judge and receipt["state"] == "NEEDS_CONFIRM" and recovered_judge(receipt)):
        return None
    require(receipt["state"] in {"DONE", "NEEDS_CONFIRM"} and receipt.get("modelArg") in {"swe-2-1-max", "swe-2-max", "swe-2-flash-max"}
            and bool(receipt["startedAt"] and receipt["endedAt"])
            and bool(re.search(r"\bswe-2(?:\.1|-1)?(?:-flash)?[- ]max\b", receipt.get("modelSeen", ""), re.I)),
            "devin_terminal_evidence_missing")
    return receipt["state"]


def review_jobs(state):
    for panel in PANELS:
        assigned = state["assignments"][panel]
        for row in state["plan"]["jobs"]:
            packet = row["packet"]
            case = packet["caseId"]
            if case not in assigned:
                yield (
                    f"Judge blinded public synthetic RAG retrieval pair {packet['taskDigest']} panel {panel}. "
                    "Use only the supplied question and authoritative evidence. Classify optionA and optionB "
                    "independently. For each return booleans correct and grounded and reason SUPPORTED, "
                    "CONTRADICTED, UNSUPPORTED or CORRECT_ABSTENTION. If the answer is correct and directly "
                    "supported, mark grounded true. Incorrect options are never grounded. Preserve caseId "
                    "and taskDigest exactly. In your own result.json set status DONE and evaluation "
                    "containing caseId, taskDigest, optionA and optionB. Do not use a shell, network, "
                    "other agents, credentials, Telegram or repository contents. End your last reply "
                    "with STATUS: DONE and a file:line citation for your own result.json.",
                    f"uaw-rag-rank-{panel}-{case}-{packet['taskDigest'][:8]}",
                    "Packet " + json.dumps(packet, ensure_ascii=False),
                    assigned, case,
                )


def panel_score(state):
    panels = state["assignments"]
    runs = [run for assignments in panels.values() for run in assignments.values()]
    require(len(runs) == len(set(runs)) == 10, "invalid_panel_assignments")
    readiness = [ready_run(run, judge=True) for run in runs]
    if not all(readiness):
        return None
    all_reviews = [{row["caseId"]: row for row in load_reviews(state["plan"], panels[panel])}
                   for panel in PANELS]
    require(all(len(review) == 5 for review in all_reviews), "incomplete_devin_panel")
    scores = [compare(state["plan"], list(table.values())) for table in all_reviews]
    first, second = all_reviews
    require(first.keys() == second.keys() and all(
        first[case][arm][label] == second[case][arm][label]
        for case in first for arm in ("optionA", "optionB") for label in ("correct", "grounded")
    ), "devin_panel_disagreement")
    reasons = {row["caseId"]: row["reason"] for row in scores[1]["feedback"]}
    for row in scores[0]["feedback"]:
        if row["reason"] != reasons[row["caseId"]]:
            row["reason"] = "REASON_DISAGREEMENT"
    scores[0]["devinNativeDone"] = readiness.count("DONE")
    scores[0]["devinVerifiedArtifacts"] = len(runs)
    return scores[0]


def author_job(state):
    score = state["score"]
    digest_key = state["studyDigest"]
    remaining = [dict(topic=TOPICS[row["topic"]], reason=row["reason"]) for row in score["feedback"]]
    facts = {key: score[key] for key in ("baselineCorrect", "candidateCorrect", "totalPairs", "deltaPp", "decision")}
    facts.update(weights=state["weights"], remaining=remaining)
    return (
        f"Write the Korean UAW RAG learning report for {digest_key}. Use only the supplied verified "
        "facts from ten Devin judgments on five holdout questions. Output a telegramSummary object in "
        "your own result.json with status DONE, with exactly learning, remaining, and next. Each value "
        "is one Korean sentence under 120 characters. Describe changed reranking weights and supported "
        "remaining errors, then the next evaluation. No identifiers, links, markup, invented feature names, "
        "tools, network, other agents or Telegram. The caller renders accuracy and weights separately. "
        "End your last reply with STATUS: DONE and a file:line citation for your own result.json.",
        f"uaw-rag-author-{digest_key[:14]}",
        "Study " + digest_key + " " + json.dumps(facts, ensure_ascii=False),
        state, "authorRunId",
    )


def tick(workspace, save_json, policy, delegate, *, stop_errors=()):
    benchmark = read_local(BENCHMARK)
    directory = workspace / "rag-reranker"
    no_links(directory.absolute())
    directory.mkdir(exist_ok=True)
    path = directory / "state.json"
    state = read_local(path) if path.exists() else {}
    save = lambda value: save_json(path, value)
    phase = state.get("phase")
    can_advance = phase in {"reported", "unchanged"} or state.get("lastHold") == "devin_panel_disagreement"
    if not phase or (can_advance and state["inputDigest"] != digest(benchmark)):
        state = begin(benchmark)
        save(state)
    if state["phase"] == "hold":
        return
    try:
        if state["phase"] == "judging":
            assignments = state["assignments"]
            require(all("reserved" not in row.values() for row in assignments.values()), "dispatch_unconfirmed")
            issue(state, list(review_jobs(state)), save, policy, delegate)
            if state["phase"] == "hold" or any(len(row) != 5 for row in assignments.values()):
                return
            score = panel_score(state)
            if score is None:
                return
            state.update(phase="authoring", score=score)
            save(state)
        if state["phase"] == "authoring":
            if "authorRunId" not in state:
                issue(state, [author_job(state)], save, policy, delegate)
            if state["phase"] == "hold" or "authorRunId" not in state:
                return
            run = state["authorRunId"]
            if not ready_run(run):
                return
            author = read_local(RESULTS / run / "result.json")
            receipt = read_local(DISPATCH / run / "sub-run.json")
            require(receipt["context"] == author_job(state)[2] and author["status"] == "DONE"
                    and isinstance(author["telegramSummary"], dict)
                    and set(author["telegramSummary"]) == {"learning", "remaining", "next"},
                    "unverified_rag_author")
            report = {"authorRunId": run, "studyDigest": state["studyDigest"],
                      "reranker": state["score"], "weights": state["weights"]}
            destination = directory / "report.json"
            no_links(destination.absolute())
            save_json(destination, report)
            state["phase"] = "reported"
            save(state)
    except stop_errors:
        raise
    except ContractError as exc:
        state.update(phase="hold", lastHold=str(exc))
        save(state)
    except (ValueError, KeyError, TypeError, OSError):
        state.update(phase="hold", lastHold="evaluation_evidence_unconfirmed")
        save(state)
