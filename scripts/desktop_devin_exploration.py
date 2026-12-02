"""Publish bounded Desktop exploration briefs and check parent-owned receipts."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import tempfile
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Mapping


SEOUL = dt.timezone(dt.timedelta(hours=9))
EXPIRES_AT = dt.datetime(2026, 12, 1, tzinfo=SEOUL)
TOPICS = {
    "routing": "Provider selection in the existing chat request path.",
    "retrieval": "Retrieval and evidence assembly in the existing RAG path.",
    "hooks": "Project capability hook and existing local dispatcher entry points.",
    "tests": "Focused regression checks for the active project paths.",
}
TEAMS = {
    "baseline": "Map the current implementation and identify the entry point.",
    "alternatives": "Propose one small compatible alternative and explain its trade-off.",
    "failure-modes": "Find one counterexample and specify a reproducible focused check.",
    "verification": "Compare frozen artifacts and verify the receipts independently.",
}
LANES = ("baseline", "alternatives", "failure-modes")
EXPLORATION_ANGLES = {
    "baseline": (
        "Find a dependency the stable team could remove from the critical path.",
        "Find a case where reversing the baseline's order changes the result.",
        "Find a test that would distinguish the baseline from a deceptively similar path.",
    ),
    "alternatives": (
        "Borrow one mechanism from scheduling and test it against the current limits.",
        "Explore redundancy where the existing path assumes a single observation is enough.",
        "Invert one design assumption and specify the smallest reversible experiment.",
    ),
    "failure-modes": (
        "Find an input where the existing checks would falsely approve a proposal.",
        "Find a boundary where a successful child could leave inconsistent parent state.",
        "Find a case where independent-looking evidence actually shares a failure source.",
    ),
}
CHILD_MARKERS = ("AWX_AUTO_ROUTE_DEPTH", "DEVIN_SUB_DEPTH", "CODEX_LOOP_ID",
                 "AWX_DESKTOP_DEVIN_EXPLORATION_CHILD")
HEX = re.compile(r"[0-9a-f]{64}")


def seoul_now() -> dt.datetime:
    return dt.datetime.now(SEOUL)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def record_digest(value) -> str:
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def valid_digest(value: str) -> bool:
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def canonical_id(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value
    except (AttributeError, TypeError, ValueError):
        return False


def eligible(env: Mapping[str, str], clock: dt.datetime) -> bool:
    return (
        clock.utcoffset() is not None and clock < EXPIRES_AT
        and env.get("AWX_DESKTOP_DEVIN_EXPLORATION") == "1"
        and bool(env.get("CODEX_APP_RUNTIME_CLI_PATH"))
        and env.get("AWX_AUTO_ROUTE_DISABLE") != "1"
        and not any(env.get(name) for name in (*CHILD_MARKERS, "CI"))
    )


@dataclass(frozen=True)
class Packet:
    lane: str
    name: str
    body: bytes

    @property
    def sha256(self) -> str:
        return digest(self.body)


def packets(topic: str, turn_key: str) -> tuple[Packet, ...]:
    if topic not in TOPICS or not valid_digest(turn_key):
        return ()
    batch_id = uuid.UUID(hex=turn_key[:32])
    return tuple(
        Packet(
            lane,
            f"PASTE_DEVIN_agydesk-{batch_id}-0-{position:02d}.txt",
            (
                f"# Desktop Devin exploration / {lane}\n"
                "Access: read-only\n"
                "READ-ONLY\n"
                f"\uc0c1\ud0dc: QUEUED #{position}\n"
                f"Turn reference: {turn_key}\n"
                f"Scope: {TOPICS[topic]}\n"
                f"Task: {TEAMS[lane]}\n"
                f"Exploration angle: {EXPLORATION_ANGLES[lane][int(turn_key[position - 1], 16) % 3]}\n"
                "Read matching code/tests only. "
                "Do not change files.\n"
                "No credentials, private prompts/logs, shell, providers, delegation, or runtime changes. "
                "CUBE_AUTO_V1 opt-out: CUBE_SKIPPED.\n"
                "Give one finding, file:line evidence, and one check. "
                "End with STATUS: DONE or STATUS: PARTIAL and Acceptance: evidence or NOT_RUN.\n"
            ).encode("utf-8"),
        )
        for position, lane in enumerate(LANES, 1)
    )


def publish_to_managed_queue(inbox: Path, packet: Packet) -> None:
    # Windows rename refuses an existing destination. The watcher only sees
    # PASTE_DEVIN_*.txt after all bytes for that individual packet are durable.
    with tempfile.NamedTemporaryFile(dir=inbox, prefix=".desktop-exploration-", delete=False) as staged:
        source = Path(staged.name)
        try:
            staged.write(packet.body)
            staged.flush()
            os.fsync(staged.fileno())
        except BaseException:
            staged.close()
            source.unlink(missing_ok=True)
            raise
    try:
        source.rename(inbox / packet.name)
    finally:
        source.unlink(missing_ok=True)


def enqueue_turn(
    topic: str,
    session: str,
    turn: str,
    *,
    env: Mapping[str, str],
    state: Path,
    free: Callable[[], bool],
    publish: Callable[[Packet], None],
    now: Callable[[], dt.datetime] = seoul_now,
) -> dict:
    """Claim one turn atomically. A partial or ambiguous publication stays fenced."""
    if not eligible(env, now()) or topic not in TOPICS:
        return {"status": "bypassed"}
    if not canonical_id(session) or not canonical_id(turn):
        return {"status": "missing-turn-identity"}
    turn_key = record_digest([session, turn])
    state.mkdir(parents=True, exist_ok=True)
    claim = state / turn_key
    try:
        claim.mkdir()
    except FileExistsError:
        return {"status": "duplicate", "turn": turn_key}
    receipt = {"status": "free-unverified", "turn": turn_key, "queued": []}
    try:
        try:
            verified = free() is True
        except Exception:
            verified = False
        if verified:
            receipt["status"] = "expired"
            for packet in packets(topic, turn_key):
                if not eligible(env, now()):
                    break
                receipt["status"] = "queue-error"
                publish(packet)
                receipt["queued"].append({
                    "lane": packet.lane, "name": packet.name, "sha256": packet.sha256,
                })
                receipt["status"] = "expired"
            else:
                receipt["status"] = "queued"
    except OSError:
        # A failed publication may have reached the watcher. Keep the claim.
        pass
    with (claim / "receipt.json").open("x", encoding="utf-8") as result:
        json.dump(receipt, result, sort_keys=True)
    return receipt


@dataclass(frozen=True)
class LaneReceipt:
    lane: str
    turn: str
    brief_sha256: str
    invocation: str
    status: str
    exit_code: int
    evidence_sha256: str


def successful(status: str, exit_code: int) -> bool:
    return status == "PASS" and type(exit_code) is int and exit_code == 0


def verified_launches(topic: str, turn: str, launches: tuple[LaneReceipt, ...]) -> bool:
    expected = {packet.lane: packet.sha256 for packet in packets(topic, turn)}
    if len(expected) != 3 or len(launches) != 3 or {row.lane for row in launches} != set(expected):
        return False
    if len({row.invocation for row in launches}) != 3 or len({row.evidence_sha256 for row in launches}) != 3:
        return False
    return all(
        row.turn == turn and row.brief_sha256 == expected[row.lane]
        and canonical_id(row.invocation) and successful(row.status, row.exit_code)
        and valid_digest(row.evidence_sha256)
        for row in launches
    )


def freeze_trial(
    topic: str,
    turn: str,
    baseline: bytes,
    proposal: bytes,
    cases: bytes,
    launches: tuple[LaneReceipt, ...],
) -> FrozenTrial | None:
    """Receipts must come from the parent's dispatcher and runner evidence reader."""
    if not verified_launches(topic, turn, launches):
        return None
    if not baseline or not proposal or not cases or baseline == proposal:
        return None
    left, right = sorted((digest(baseline), digest(proposal)))
    return FrozenTrial(
        topic, turn, left, right, digest(proposal), digest(cases),
        tuple(sorted(launches, key=lambda row: row.lane)),
    )


@dataclass(frozen=True)
class FrozenTrial:
    topic: str
    turn: str
    a: str
    b: str
    proposal: str
    cases: str
    launches: tuple[LaneReceipt, ...]

    @property
    def sha256(self) -> str:
        return record_digest(asdict(self))

    def blind_inputs(self, order: str) -> tuple[tuple[str, str], ...]:
        if order not in ("AB", "BA"):
            raise ValueError("invalid blind order")
        variants = {"A": self.a, "B": self.b}
        return tuple((label, variants[label]) for label in order)

    def challenge(self, order: str, label: str) -> str:
        return record_digest([self.sha256, order, label])


@dataclass(frozen=True)
class BlindGeneration:
    variant: str
    input_sha256: str
    cases_sha256: str
    challenge: str
    generation: str
    status: str
    exit_code: int
    evidence_sha256: str


@dataclass(frozen=True)
class Comparison:
    trial_sha256: str
    order: str
    winner: str
    evaluation: str
    evidence_sha256: str
    status: str
    exit_code: int
    generations: tuple[BlindGeneration, ...]


@dataclass(frozen=True)
class SolApproval:
    review: str
    model: str
    comparison_sha256: str
    verdict: str
    exit_code: int
    evidence_sha256: str


def comparison_digest(comparisons: tuple[Comparison, ...]) -> str:
    return record_digest([asdict(row) for row in sorted(comparisons, key=lambda row: row.order)])


def promotion_eligible(
    trial: FrozenTrial | None,
    comparisons: tuple[Comparison, ...],
    approvals: tuple[SolApproval, ...],
    *,
    now: Callable[[], dt.datetime] = seoul_now,
) -> bool:
    """Check validated local receipts from the parent. This function writes no files."""
    clock = now()
    if clock.utcoffset() is None or clock >= EXPIRES_AT:
        return False
    if trial is None or len(comparisons) != 2 or {row.order for row in comparisons} != {"AB", "BA"}:
        return False
    if not verified_launches(trial.topic, trial.turn, trial.launches):
        return False
    if (
        not all(valid_digest(value) for value in (trial.a, trial.b, trial.cases))
        or trial.a >= trial.b or trial.proposal not in (trial.a, trial.b)
    ):
        return False
    winner = "A" if trial.a == trial.proposal else "B"
    run_ids = {launch.invocation for launch in trial.launches}
    evidence = {launch.evidence_sha256 for launch in trial.launches}
    for row in comparisons:
        if row.trial_sha256 != trial.sha256 or row.winner != winner or not successful(row.status, row.exit_code):
            return False
        if not canonical_id(row.evaluation) or not valid_digest(row.evidence_sha256):
            return False
        run_ids.add(row.evaluation)
        evidence.add(row.evidence_sha256)
        if tuple((run.variant, run.input_sha256) for run in row.generations) != trial.blind_inputs(row.order):
            return False
        for run in row.generations:
            if (
                not canonical_id(run.generation) or not valid_digest(run.evidence_sha256)
                or run.cases_sha256 != trial.cases or not successful(run.status, run.exit_code)
                or run.challenge != trial.challenge(row.order, run.variant)
            ):
                return False
            run_ids.add(run.generation)
            evidence.add(run.evidence_sha256)
    if len(run_ids) != 9 or len(evidence) != 9:
        return False
    bound = comparison_digest(comparisons)
    return (
        len(approvals) == 2 and len({row.review for row in approvals}) == 2
        and len({row.evidence_sha256 for row in approvals}) == 2
        and all(
            canonical_id(row.review) and valid_digest(row.evidence_sha256)
            and row.review not in run_ids and row.evidence_sha256 not in evidence
            and row.model == "gpt-6.2-sol" and row.comparison_sha256 == bound
            and row.verdict == "APPROVE" and successful("PASS", row.exit_code)
            for row in approvals
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("topic", choices=sorted(TOPICS))
    parser.add_argument("session")
    parser.add_argument("turn")
    args = parser.parse_args()
    if sys.platform != "win32" or not eligible(os.environ, seoul_now()):
        return 0
    from uaw_autolearn_boot import free_model

    inbox = Path("C:/Users/nninn/Downloads")
    local = os.environ.get("LOCALAPPDATA")
    if not local or not inbox.is_dir():
        return 0
    enqueue_turn(
        args.topic, args.session, args.turn, env=os.environ,
        state=Path(local) / "AWX" / "desktop-devin-exploration",
        free=free_model, publish=lambda packet: publish_to_managed_queue(inbox, packet),
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ImportError, OSError):
        raise SystemExit(1) from None
