"""relay triage — route inbox items into data/agent-relay/queue.jsonl.

Routing order: hot_files single-owner override -> routing map by item type ->
roles -> adapter (owner). Records carry awx.orch.ticket.v1-compatible fields
(id, owner, state, targets, dependencies) plus relay metadata.
"""
from __future__ import annotations

from pathlib import Path

from . import core

QUEUE_STATE_OPEN = "OPEN"


def _hot_role(cfg: dict, files):
    """Return owning role if any touched file matches a hot_files entry."""
    hot = cfg.get("hot_files") or {}
    if not hot:
        return None
    basenames = {k.replace("\\", "/").rsplit("/", 1)[-1].lower() for k in hot}
    norm_keys = {k.replace("\\", "/").lower(): v for k, v in hot.items()}
    for f in files or []:
        nf = str(f).replace("\\", "/").lower()
        if nf in norm_keys:
            return norm_keys[nf]
        if nf.rsplit("/", 1)[-1] in basenames:
            for key, role in hot.items():
                if key.replace("\\", "/").rsplit("/", 1)[-1].lower() == nf.rsplit("/", 1)[-1]:
                    return role
    return None


def assign_role(cfg: dict, item: dict) -> str:
    role = _hot_role(cfg, item.get("files_touched"))
    if role:
        return role
    routing = cfg.get("routing") or {}
    return routing.get(item.get("type") or "finding", "doc")


def owner_for_role(cfg: dict, role: str) -> str:
    return (cfg.get("roles") or {}).get(role, "unassigned")


def cmd_triage(root: Path, cfg: dict) -> dict:
    state = core.state_dir(root)
    inbox = core.read_jsonl(state / core.INBOX)
    queue_path = state / core.QUEUE
    queued = core.read_jsonl(queue_path)
    seen = {q.get("source_item") for q in queued}
    added = []
    for item in inbox:
        iid = item.get("id")
        if not iid or iid in seen:
            continue
        role = assign_role(cfg, item)
        agent = owner_for_role(cfg, role)
        rec = {
            "schemaVersion": "awx.orch.ticket.v1",
            "id": f"relay-{iid}",
            "owner": agent,
            "state": QUEUE_STATE_OPEN,
            "targets": (item.get("files_touched") or [])[:8],
            "dependencies": [],
            "createdAt": core.epoch_now(),
            "role": role,
            "claim": item.get("claim"),
            "severity": item.get("severity"),
            "source_item": iid,
            "source_agent": item.get("source_agent"),
            "goal_key": item.get("goal_key") or core.goal_key(
                item.get("files_touched"), item.get("claim", "")
            ),
            "evidence": item.get("evidence", []),
            "raw_ref": item.get("raw_ref"),
            "updatedAtKst": core.kst_now(),
            "result": None,
            "escalated": False,
        }
        core.append_jsonl(queue_path, rec)
        added.append({"id": rec["id"], "role": role, "owner": agent})
        seen.add(iid)
    return {
        "schema": "awx.relay-triage.v1",
        "added": len(added),
        "queue_total": len(queued) + len(added),
        "items": added,
        "queue": str(queue_path),
    }
