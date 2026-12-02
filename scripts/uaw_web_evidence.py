"""Offline admission for reviewed public evidence.

The caller authenticates both runner receipts, supplies official document URLs
from trusted policy, and passes candidate IDs from prior admissions on retry.
This module binds receipts to payloads and returns decisions in memory.
"""

from __future__ import annotations

from argparse import ArgumentParser
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from hashlib import sha256
import json
import re
from typing import Collection, Literal, Sequence
from unicodedata import normalize
from urllib.parse import urlsplit

TOPICS = {
    "rag": ("RAG and retrieval evaluation",
            r"\brag\b|retrieval[- ]augmented|document retrieval|\brerank|\bfreshqa\b"),
    "llm": ("Large language model methods", r"\bllms?\b|large language models?|language model inference"),
    "ai-evaluation": ("AI engineering and evaluation",
                      r"model (?:evaluation|serving|monitoring)|\b(?:ai|ml) (?:evaluation|engineering|systems?)\b|"
                      r"\bllm evaluation\b|evaluation harness|model benchmark|\b(?:llmops|mlops)\b"),
    "ai-agents": ("AI agent tool use and evaluation",
                  r"\b(?:ai|llm|language model|autonomous) agents?\b|agentic|"
                  r"tool[- ](?:calling|use|agents?)|tool[- ]using (?:llm )?agents?|"
                  r"\b(?:llms?|large language models?)\b[^.!?]{0,60}\bfunction[- ]calling\b|"
                  r"\bfunction[- ]calling\b[^.!?]{0,60}\b(?:llms?|large language models?)\b|"
                  r"multi[- ]agent|\bagent (?:evaluation|benchmark)"),
}
LEGACY_TOPICS = {"freshness": "rag", "relevance": "rag"}
CONCRETE_FINDING = re.compile(
    r"\d|\b(?:benchmark\w*|latency|accuracy|recall|precision|dataset\w*|ablati\w*|"
    r"baseline\w*|error rate|success rate|throughput|failure\w*|"
    r"evaluat\w*|retriev\w*|rerank\w*|tool calls?|citation\w*|calibrat\w*|"
    r"fast[- ]changing|knowledge cutoff)\b", re.I)
MEASURED_RESULT = re.compile(
    r"\b(?:latency|accuracy|recall|precision|error rate|success rate|throughput|"
    r"baseline|ablation|failure rate)\b", re.I)


def topic_matches(topic: str, value: str) -> bool:
    entry = TOPICS.get(LEGACY_TOPICS.get(topic, topic))
    return entry is not None and re.search(entry[1], value, re.I) is not None


def fingerprints(question: str, claim: str) -> set[str]:
    return {
        _digest([kind, re.findall(r"[^\W_]+", normalize("NFKC", value).casefold())])
        for kind, value in (("question", question), ("claim", claim))
    }


def quality_reason(topic: str, question: str, claim: str, abstract: str | None = None) -> str:
    if not topic_matches(topic, f"{question} {claim}"):
        return "out-of-scope"
    if abstract is not None and not topic_matches(topic, abstract):
        return "primary-out-of-scope"
    if len(set(re.findall(r"[^\W_]+", claim.casefold()))) < 7 or not CONCRETE_FINDING.search(claim):
        return "trivial-claim"
    if re.search(r"^(?:what is|what are|define|what does .* stand for)\b", question.strip(), re.I):
        return "trivial-question"
    return ""


def review_priority(claim: str) -> tuple[int, int]:
    """Order evaluation signals, without treating this heuristic as source proof."""
    measured = bool(MEASURED_RESULT.search(claim))
    effect = re.search(r"\b(?:improv\w*|reduc\w*|increas\w*|decreas\w*|outperform\w*|lower|higher)\b", claim, re.I)
    quantity = re.search(r"\b\d+(?:\.\d+)?\s*(?:%|percent\b|percentage points?\b|points?\b|ms\b|milliseconds?\b|seconds?\b)", claim, re.I)
    return -int(measured and bool(effect or quantity)), -int(measured)


@dataclass(frozen=True, order=True)
class CandidateSeed:
    key: str
    topic: str
    claim: str
    time_sensitive: bool = True
    question: str = ""


@dataclass(frozen=True)
class SourceSupport:
    key: str
    topic: str
    claim: str
    url: str
    observed_on: date
    published_on: date | None = None


@dataclass(frozen=True)
class JudgeReview:
    key: str
    claim: str
    verdict: Literal["accept", "reject", "conflict"]
    verified_on: date
    verified_urls: tuple[str, ...] = ()


@dataclass(frozen=True)
class RunnerReceipt:
    role: Literal["research", "judge"]
    runner_id: str
    run_id: str
    payload_sha256: str


@dataclass(frozen=True)
class AdmittedCandidate:
    candidate_id: str
    seed: CandidateSeed
    support: tuple[SourceSupport, ...]


@dataclass(frozen=True)
class Quarantine:
    key: str | None
    reason: str


@dataclass(frozen=True)
class AdmissionResult:
    candidates: tuple[AdmittedCandidate, ...]
    quarantined: tuple[Quarantine, ...]


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=date.isoformat)


def _digest(value: object) -> str:
    return sha256(_json(value).encode("utf-8")).hexdigest()


def research_payload_sha256(topic: str, seeds: Sequence[CandidateSeed],
                            support: Sequence[SourceSupport]) -> str:
    """Digest the exact research payload, independent of row order."""
    return _digest(["research", topic, sorted(_json(asdict(row)) for row in seeds),
                    sorted(_json(asdict(row)) for row in support)])


def judge_payload_sha256(research: RunnerReceipt, reviews: Sequence[JudgeReview]) -> str:
    """Bind every review to the exact research receipt."""
    rows = []
    for review in reviews:
        row = asdict(review)
        row["verified_urls"] = sorted(review.verified_urls)
        rows.append(_json(row))
    return _digest(["judge", asdict(research), sorted(rows)])


def _words(value: str) -> str:
    return " ".join(value.split())


def candidate_id(topic: str, claim: str) -> str:
    return _digest([_words(topic).casefold(), _words(claim)])


def _official_identity(url: str) -> str | None:
    """Match exact HTTPS documents, excluding browser-only fragments."""
    if any(char.isspace() or ord(char) < 32 or char == "\\" for char in url):
        return None
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        return None
    if parsed.scheme != "https" or not host or parsed.username is not None:
        return None
    if port not in (None, 443):
        return None
    return parsed._replace(netloc=host.lower(), path=parsed.path or "/", fragment="").geturl()


def _verified_support(seed: CandidateSeed, claim: str, rows: Sequence[SourceSupport],
                      reviews: Collection[JudgeReview], as_of: date,
                      freshness_days: int) -> tuple[tuple[SourceSupport, ...], str]:
    current = [row for row in rows if not seed.time_sensitive
               or (as_of - row.observed_on).days <= freshness_days]
    if not current:
        return (), "stale" if rows else "unsupported"
    if any(_words(row.claim) != claim for row in current) or len(reviews) > 1:
        return (), "conflict"
    if not reviews:
        return (), "unreviewed"

    review = next(iter(reviews))
    if _words(review.claim) != claim:
        return (), "conflict"
    if review.verdict != "accept":
        return (), "conflict" if review.verdict == "conflict" else "judge-rejected"
    if type(review.verified_on) is not date:
        return (), "unreviewed"
    review_age = (as_of - review.verified_on).days
    if review_age < 0:
        return (), "unreviewed"
    if seed.time_sensitive and review_age > freshness_days:
        return (), "stale"

    confirmed = {_official_identity(url) for url in review.verified_urls}
    by_source = {}
    for row in current:
        if row.url not in confirmed or row.observed_on > review.verified_on:
            continue
        previous = by_source.get(row.url)
        rank = (row.observed_on, row.published_on or date.min, row.claim, row.topic)
        if previous is None or rank > previous[0]:
            by_source[row.url] = rank, row
    if not by_source:
        return (), "unverified-support"
    return tuple(by_source[url][1] for url in sorted(by_source)), ""


def admit_web_evidence(
    research: RunnerReceipt, judge: RunnerReceipt, cross_judge: RunnerReceipt, *, topic: str,
    seeds: Sequence[CandidateSeed], support: Sequence[SourceSupport],
    reviews: Sequence[JudgeReview], cross_reviews: Sequence[JudgeReview],
    official_urls: Collection[str], as_of: date,
    freshness_days: int, seen_candidate_ids: Collection[str] = (), limit: int = 8,
) -> AdmissionResult:
    """Admit at most limit candidates in key order and quarantine other rows.

    Use a caller-supplied date and maximum age in calendar days. Each judge
    must independently confirm the same current source. Current official
    sources that disagree on a seed key block it.
    Candidate IDs derive from topic and claim, so retries and key aliases can
    reuse the same deduplication state. Pass nonnegative freshness and limit.
    """
    if type(as_of) is not date or type(freshness_days) is not int or freshness_days < 0:
        raise ValueError("as_of must be a date and freshness_days a nonnegative integer")
    if type(limit) is not int or limit < 0 or not _words(topic):
        raise ValueError("limit must be nonnegative and topic must be nonempty")
    if topic not in TOPICS and topic not in LEGACY_TOPICS:
        return AdmissionResult((), (Quarantine(None, "out-of-scope"),))
    receipts = (research, judge, cross_judge)
    run_ids = {receipt.run_id.strip().casefold() for receipt in receipts}
    if (research.role != "research" or judge.role != "judge" or cross_judge.role != "judge"
            or len(run_ids) != 3 or "" in run_ids
            or any(not receipt.runner_id.strip() for receipt in receipts)
            or research.runner_id.strip().casefold() in {
                judge.runner_id.strip().casefold(), cross_judge.runner_id.strip().casefold()}):
        return AdmissionResult((), (Quarantine(None, "receipt-roles"),))
    if (research.payload_sha256 != research_payload_sha256(topic, seeds, support)
            or judge.payload_sha256 != judge_payload_sha256(research, reviews)
            or cross_judge.payload_sha256 != judge_payload_sha256(research, cross_reviews)):
        return AdmissionResult((), (Quarantine(None, "receipt-payload"),))

    subject = _words(topic).casefold()
    official = {_official_identity(url) for url in official_urls} - {None}
    sources_by_key = defaultdict(list)
    for row in support:
        identity = _official_identity(row.url)
        if identity not in official or _words(row.topic).casefold() != subject:
            continue
        if type(row.observed_on) is not date or row.observed_on > as_of:
            continue
        if row.published_on is not None and (
                type(row.published_on) is not date or row.published_on > row.observed_on):
            continue
        sources_by_key[row.key].append(SourceSupport(
            row.key, row.topic, row.claim, identity, row.observed_on, row.published_on))

    claims_by_key = defaultdict(set)
    sensitivity_by_claim = defaultdict(set)
    primary_by_key, cross_by_key = defaultdict(set), defaultdict(set)
    for seed in seeds:
        if _words(seed.topic).casefold() == subject:
            claim = _words(seed.claim)
            claims_by_key[seed.key].add(claim)
            sensitivity_by_claim[claim].add(seed.time_sensitive)
    for rows, by_key in ((reviews, primary_by_key), (cross_reviews, cross_by_key)):
        for review in rows:
            by_key[review.key].add(JudgeReview(
                review.key, _words(review.claim), review.verdict, review.verified_on,
                tuple(sorted(set(review.verified_urls)))))

    known = set(seen_candidate_ids)
    candidates, quarantined = [], []
    for seed in sorted(seeds):
        claim = _words(seed.claim)
        identity = candidate_id(subject, claim)
        if _words(seed.topic).casefold() != subject:
            reason = "unrelated"
        elif not seed.key.strip() or not claim or type(seed.time_sensitive) is not bool:
            reason = "invalid-seed"
        elif (quality := quality_reason(topic, seed.question, claim)):
            reason = quality
        elif len(claims_by_key[seed.key]) > 1 or len(sensitivity_by_claim[claim]) > 1:
            reason = "conflict"
        elif identity in known:
            reason = "duplicate"
        else:
            primary, primary_reason = _verified_support(
                seed, claim, sources_by_key[seed.key], primary_by_key[seed.key],
                as_of, freshness_days)
            cross, cross_reason = _verified_support(
                seed, claim, sources_by_key[seed.key], cross_by_key[seed.key],
                as_of, freshness_days)
            verified = tuple(row for row in primary if row in cross)
            reason = ("conflict" if "conflict" in (primary_reason, cross_reason) else
                      primary_reason or cross_reason or ("" if verified else "unverified-support"))
            if not reason and len(candidates) >= limit:
                reason = "candidate-limit"
            if not reason:
                candidates.append(AdmittedCandidate(identity, seed, verified))
                known.add(identity)
        if reason:
            quarantined.append(Quarantine(seed.key, reason))
    return AdmissionResult(tuple(candidates), tuple(quarantined))


def _self_test() -> None:
    from dataclasses import replace

    if not __debug__:
        raise RuntimeError("self-test requires assertions")
    today = date(2026, 11, 14)
    old = date(2026, 11, 1)
    url, second_url = "https://docs.example.org/models", "https://docs.example.org/releases"
    topic = "llm"
    seed = CandidateSeed("llm-latency", topic, "The LLM latency benchmark used 32 concurrent requests.")
    source = SourceSupport(seed.key, topic, seed.claim, url, today, old)
    review = JudgeReview(seed.key, seed.claim, "accept", today, (url,))

    def receipts(seeds, support, reviews, cross_reviews, attempt):
        research = RunnerReceipt("research", "researcher", "research-" + attempt,
                                 research_payload_sha256(topic, seeds, support))
        judge = RunnerReceipt("judge", "judge", "judge-" + attempt,
                              judge_payload_sha256(research, reviews))
        cross = RunnerReceipt("judge", "judge", "cross-" + attempt,
                              judge_payload_sha256(research, cross_reviews))
        return research, judge, cross

    def run(seeds=(seed,), support=(source,), reviews=(review,), *, cross_reviews=None,
            seen=(), limit=8, attempt="1", receipts_override=None):
        cross_reviews = reviews if cross_reviews is None else cross_reviews
        runners = receipts_override or receipts(seeds, support, reviews, cross_reviews, attempt)
        return admit_web_evidence(
            *runners, topic=topic, seeds=seeds, support=support, reviews=reviews, cross_reviews=cross_reviews,
            official_urls=(url, second_url), as_of=today, freshness_days=7,
            seen_candidate_ids=seen, limit=limit)

    def reasons(result):
        return tuple(row.reason for row in result.quarantined)

    accepted = run()
    assert len(accepted.candidates) == 1 and not accepted.quarantined
    assert accepted.candidates[0].support == (source,)
    assert reasons(run(support=(replace(source, observed_on=old),))) == ("stale",)
    assert reasons(run(reviews=(replace(review, verified_on=old),))) == ("stale",)
    unrelated = replace(seed, topic="Another product")
    assert reasons(run(seeds=(unrelated,))) == ("unrelated",)
    assert reasons(run(support=(replace(source, topic=unrelated.topic),))) == ("unsupported",)
    assert reasons(run(support=(replace(source, url=url + "?redirect=elsewhere"),))) == (
        "unsupported",)

    mirror = replace(source, url="https://DOCS.example.org:443/models#details")
    duplicate = run(seeds=(seed, seed), support=(mirror, source))
    assert duplicate.candidates == accepted.candidates and reasons(duplicate) == ("duplicate",)
    conflicting = replace(source, url=second_url, claim="The LLM latency benchmark used eight concurrent requests.")
    assert reasons(run(support=(source, conflicting))) == ("conflict",)
    stale_conflict = replace(conflicting, observed_on=old)
    assert run(support=(source, stale_conflict)).candidates == accepted.candidates
    assert reasons(run(reviews=(replace(review, verdict="conflict"),))) == ("conflict",)
    different_review = replace(review, claim=conflicting.claim, verdict="conflict")
    assert reasons(run(reviews=(review, different_review))) == ("conflict",)
    assert reasons(run(seeds=(seed, replace(seed, time_sensitive=False)))) == (
        "conflict", "conflict")

    seen = (accepted.candidates[0].candidate_id,)
    retry_seed = replace(seed, key="new-alias")
    retry = run(seeds=(retry_seed,), support=(replace(source, key=retry_seed.key),),
                reviews=(replace(review, key=retry_seed.key),), seen=seen, attempt="2")
    assert not retry.candidates and reasons(retry) == ("duplicate",)
    assert run(attempt="2") == accepted

    other = replace(seed, key="another-model", claim="The LLM baseline used eight concurrent requests per benchmark run.")
    seeds = (seed, other)
    support = (source, replace(source, key=other.key, claim=other.claim))
    reviews = (review, replace(review, key=other.key, claim=other.claim))
    triple = receipts(seeds, support, reviews, reviews, "1")
    limited = run(seeds, support, reviews, limit=1, receipts_override=triple)
    assert limited == run(seeds[::-1], support[::-1], reviews[::-1], limit=1, receipts_override=triple)
    assert limited.candidates[0].seed == other and reasons(limited) == ("candidate-limit",)
    assert reasons(run(seeds, support, (review,), receipts_override=triple)) == ("receipt-payload",)
    assert reasons(run(seeds, support, reviews, receipts_override=(triple[0], triple[1], triple[1]))) == (
        "receipt-roles",)
    assert reasons(run(cross_reviews=())) == ("unreviewed",)
    assert reasons(run(cross_reviews=(replace(review, verified_urls=(second_url,)),))) == ("unverified-support",)
    assert reasons(run(cross_reviews=(replace(review, verdict="conflict"),))) == ("conflict",)
    mislabeled = replace(seed, claim="Tomato plants had higher benchmark yield indoors.")
    assert reasons(run(seeds=(mislabeled,))) == ("out-of-scope",)
    assert not quality_reason("ai-agents", "How was AI agent tool use tested?",
                              "The tool use benchmark measured failures across 30 environments.")
    assert not quality_reason("ai-evaluation", "How did the model evaluation measure accuracy?",
                              "The model evaluation benchmark measured accuracy against two baselines.")
    print("PASS: taxonomy, freshness, dedupe, conflict, bounds and independent review receipts")


def main() -> int:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", required=True)
    parser.parse_args()
    _self_test()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
