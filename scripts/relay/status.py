"""relay status — render data/agent-relay/BOARD.md from queue.jsonl.

Lease verdicts reuse the existing intent registry machinery in-process
(scripts.orch.intent.launch_conflicts reads __patch_drop__/source-edit-locks/*
/lease.json the same way brief_preflight does): GO when no foreign lease
overlaps the item's targets, QUEUED_BEHIND <owner> when one does, UNKNOWN
when the inventory cannot be read. Items untouched for stale_hours (config,
default 6) get a STALE flag. BROADCAST.md STALL reporting stays with
push_board.py — we only link it.
"""
from __future__ import annotations

from pathlib import Path

from . import core

try:
    from scripts.orch.intent import intent as _intent
except Exception:  # pragma: no cover
    _intent = None

try:
    from scripts.pc_audit import pca_common as _pc
except Exception:  # pragma: no cover
    _pc = None

STATE_LABELS = {
    "OPEN": "queued",
    "DISPATCHED": "in-progress",
    "DONE": "done",
    "BLOCKED": "blocked",
}


def _lease_verdicts(root: Path, queue, self_id: str) -> dict:
    """Return {item_id: verdict} using the existing intent launch-conflict scan."""
    if _intent is None:
        return {r.get("id"): "UNKNOWN" for r in queue}
    try:
        rows = _intent.load_rows(Path(root) / "data/agent-intents")
    except (ValueError, OSError):
        rows = []
    verdicts = {}
    for rec in queue:
        targets = rec.get("targets") or []
        if not targets:
            verdicts[rec.get("id")] = "GO(no-targets)"
            continue
        fake = {
            "agent": "devin",
            "session_id": self_id,
            "files_write": targets,
            "files_read_heavy": [],
            "outputs": [],
            "topics": [],
            "needs_restart": False,
            "goal": "relay-status",
            "status": "ACTIVE",
            "started_at": core.dt.datetime.now(core.dt.timezone.utc).isoformat(),
            "heartbeat_at": core.dt.datetime.now(core.dt.timezone.utc).isoformat(),
            "stale": False,
        }
        try:
            hits = _intent.launch_conflicts(Path(root), fake, rows)
        except (ValueError, OSError, KeyError, TypeError):
            verdicts[rec.get("id")] = "UNKNOWN"
            continue
        if not hits:
            verdicts[rec.get("id")] = "GO"
        else:
            peers = sorted({h.get("peer", "?") for h in hits})
            verdicts[rec.get("id")] = "QUEUED_BEHIND " + ",".join(peers[:3])
    return verdicts


def _task_of(rec: dict) -> str:
    raw = str(rec.get("raw_ref") or "").replace("\\", "/")
    if "/agent-handoff/" in raw:
        return raw.split("/agent-handoff/", 1)[1].split("/", 1)[0]
    return str(rec.get("claim") or "").strip().lstrip("✔- ").strip()


def _session_probe(root: Path, rec: dict):
    """has_status + last_event(KST) for the rec's handoff ledger."""
    root = Path(root)
    task = _task_of(rec)
    handoff = root / "data" / "agent-handoff" / task
    has_status = False
    raw = str(rec.get("raw_ref") or "")
    if raw and Path(raw).name.upper().startswith("STATUS") and (root / raw).is_file():
        has_status = True
    elif handoff.is_dir() and any(handoff.glob("STATUS*")):
        has_status = True
    last_event = None
    for cand in (root / "data" / "agent-handoff" / "codex-autonomy" / task / "journal.json",
                 handoff / "journal.json"):
        if cand.is_file():
            last_event = core.dt.datetime.fromtimestamp(cand.stat().st_mtime, core.KST)
            break
    if last_event is None and handoff.is_dir():
        times = [f.stat().st_mtime for f in handoff.iterdir() if f.is_file()]
        if times:
            last_event = core.dt.datetime.fromtimestamp(max(times), core.KST)
    if last_event is None:
        last_event = core.kst_parse(rec.get("updatedAtKst", ""))
    return task, has_status, last_event


def _is_stale(rec: dict, stale_hours: float) -> bool:
    stamp = core.kst_parse(rec.get("updatedAtKst", ""))
    if stamp is None:
        return True
    age = core.dt.datetime.now(core.KST) - stamp
    return age.total_seconds() >= stale_hours * 3600


def _session_stale(root: Path, rec: dict, live_topics, hours: float, now=None):
    """Shared 멈춘 세션 판정 (pca_common.session_stale):
    ledger STATUS 없음 + journal 마지막 이벤트 N시간 경과 + 활성 lease 없음."""
    if _pc is None:
        return {"stale": _is_stale(rec, hours), "journalAgeHours": None, "reasons": ["predicate-unavailable"]}
    _task, has_status, last_event = _session_probe(root, rec)
    live = _pc.task_has_live_lease(_task, live_topics)
    return _pc.session_stale(has_status=has_status, last_event=last_event,
                             has_live_lease=live, now=now, hours=hours)


def stale_hours_for(cfg: dict) -> float:
    """STALE threshold hours: env AWX_RELAY_STALE_HOURS > cfg session_stale_hours > 3."""
    import os
    env = os.environ.get("AWX_RELAY_STALE_HOURS")
    try:
        return float(env) if env else float(cfg.get("session_stale_hours") or 3)
    except (TypeError, ValueError):
        return 3.0


def render_board(root: Path, cfg: dict, task: str = "relay") -> str:
    state = core.state_dir(root)
    queue = core.read_jsonl(state / core.QUEUE)
    stale_hours = stale_hours_for(cfg)
    live_topics = _pc.live_lease_topics(Path(root) / "__patch_drop__" / "source-edit-locks") if _pc else set()
    open_recs = [r for r in queue if r.get("state") in ("OPEN", "DISPATCHED")]
    verdicts = _lease_verdicts(root, open_recs, task)
    lines = [
        "# Agent Relay Board",
        "",
        f"generated: {core.kst_now()} | schema awx.relay-board.v1",
        f"broadcast: {core.BROADCAST_MD} (STALL 기록은 push_board.py 소관 — 여기는 링크만)",
        "",
        "| id | state | role | owner | lease | stale | severity | claim |",
        "|---|---|---|---|---|---|---|---|",
    ]
    counts = {"queued": 0, "in-progress": 0, "done": 0, "blocked": 0}
    for rec in queue:
        label = STATE_LABELS.get(rec.get("state"), "queued")
        counts[label] = counts.get(label, 0) + 1
        lease = verdicts.get(rec.get("id"), "-") if label in ("queued", "in-progress") else "-"
        stale = "-"
        if label in ("queued", "in-progress"):
            probe = _session_stale(root, rec, live_topics, stale_hours)
            if probe["stale"]:
                age = probe.get("journalAgeHours")
                stale = f"STALE({age}h)" if age is not None else "STALE"
        claim = core.mask(str(rec.get("claim") or ""))[:60].replace("|", "\\|")
        esc = " ESC" if rec.get("escalated") else ""
        lines.append(
            f"| {rec.get('id')} | {label}{esc} | {rec.get('role')} | {rec.get('owner')} | "
            f"{lease} | {stale} | {rec.get('severity')} | {claim} |"
        )
    lines += [
        "",
        "## counts",
        f"- queued: {counts.get('queued', 0)}",
        f"- in-progress: {counts.get('in-progress', 0)}",
        f"- done: {counts.get('done', 0)}",
        f"- blocked: {counts.get('blocked', 0)}",
        "",
    ]
    return "\n".join(lines)


def cmd_status(root: Path, cfg: dict, task: str = "relay") -> dict:
    text = render_board(root, cfg, task)
    board = core.state_dir(root) / core.BOARD
    board.parent.mkdir(parents=True, exist_ok=True)
    board.write_text(text, encoding="utf-8")
    return {
        "schema": "awx.relay-status.v1",
        "board": str(board),
        "items": len(core.read_jsonl(core.state_dir(root) / core.QUEUE)),
    }
