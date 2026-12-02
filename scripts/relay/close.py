"""relay close — mark a queue item done with evidence; PARTIAL x same-goal
threshold (default 3) auto-escalates: orch-ticket-*.json via scripts.orch.queue
+ one '- [ ]' line in data/agent-queue/devin.md (existing rule:
docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md F10 and
docs/GROKBOT_BOT_RULES.md — 'same goal PARTIAL/HOLD 3회 → 종료+Devin 티켓').
"""
from __future__ import annotations

from pathlib import Path
import re

from . import core
from .brief import append_devin_queue

ESCALATION_RULE_REFS = [
    "docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md (F10 ECONOMY rules)",
    "docs/GROKBOT_BOT_RULES.md line ~87",
]

PARTIAL_RESULTS = {"PARTIAL", "HOLD"}


def _record_close(root: Path, rec: dict, result: str, evidence: str) -> None:
    row = {
        "schema": "awx.relay-close.v1",
        "id": rec.get("id"),
        "goal_key": rec.get("goal_key"),
        "result": result,
        "evidence": evidence,
        "ts_kst": core.kst_now(),
    }
    core.append_jsonl(core.state_dir(root) / core.CLOSES, row)


def _partial_count(root: Path, goal_key: str) -> int:
    closes = core.read_jsonl(core.state_dir(root) / core.CLOSES)
    return sum(
        1
        for c in closes
        if c.get("goal_key") == goal_key and str(c.get("result", "")).upper() in PARTIAL_RESULTS
    )


def _escalate(root: Path, cfg: dict, rec: dict, count: int) -> dict:
    goal = rec.get("goal_key") or rec.get("id")
    ticket_id = f"relay-esc-{goal}"
    targets = rec.get("targets") or ["docs/PROJECT_STATUS.md"]
    out = {"ticket": ticket_id, "created": False, "queue_line": False}
    try:
        from scripts.orch import queue as orch_queue

        orch_queue.add(Path(root), ticket_id, "user", targets, [])
        out["created"] = True
    except Exception as exc:  # noqa: BLE001 - duplicate/existing ticket is fine
        out["note"] = f"ticket-not-created: {str(exc)[:140]}"
    line = (
        f"- [ ] ESC relay {rec.get('id')} same-goal PARTIAL x{count} — "
        f"{core.mask(str(rec.get('claim') or ''))[:80]} | {ticket_id} | P1 | relay | open"
    )
    out["queue_line"] = append_devin_queue(root, line)
    out["rule_refs"] = ESCALATION_RULE_REFS
    return out


def cmd_close(root: Path, cfg: dict, item_id: str, evidence: str,
              result: str = "DONE") -> tuple[dict, int]:
    ev_path = Path(root) / evidence
    if not ev_path.is_file() and not Path(evidence).is_file():
        return {"schema": "awx.relay-close.v1", "ok": False,
                "reason": "evidence-missing", "evidence": evidence}, 2
    state = core.state_dir(root)
    queue = core.read_jsonl(state / core.QUEUE)
    rec = next((r for r in queue if r.get("id") == item_id
                or r.get("source_item") == item_id), None)
    if rec is None:
        return {"schema": "awx.relay-close.v1", "ok": False,
                "reason": "queue-item-not-found", "id": item_id}, 2
    result = result.upper()
    rec["state"] = "DONE"
    rec["result"] = result
    rec["evidence_ref"] = evidence
    rec["updatedAtKst"] = core.kst_now()
    _record_close(root, rec, result, evidence)
    out = {
        "schema": "awx.relay-close.v1",
        "ok": True,
        "id": rec["id"],
        "result": result,
    }
    threshold = int(cfg.get("partial_escalation_threshold") or 3)
    if result in PARTIAL_RESULTS:
        count = _partial_count(root, rec.get("goal_key"))
        out["same_goal_partial_count"] = count
        if count >= threshold and not rec.get("escalated"):
            rec["escalated"] = True
            out["escalation"] = _escalate(root, cfg, rec, count)
    core.write_jsonl(state / core.QUEUE, queue)
    return out, 0
