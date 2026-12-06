"""Hot-reloadable core execution logic for `agy_fleet_mcp.py`.

Separating dynamic continuity, commander digest, and sentinel delta-gatekeeping
into this side-effect-free module allows long-lived (2-3h+) stdio MCP processes
to validate and atomically swap updated logic without restarting the IDE host.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

BINDING_SEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")


def dispatch_continuity_selector(selector: str, root: Path, cap_bytes: int = 1360) -> dict[str, Any] | None:
    """Handle `continuity:<binding>[:<expectedRev>]` selectors in `agy_turn_cockpit`."""
    raw = str(selector or "").strip()
    if not raw.lower().startswith("continuity:"):
        return None
    rest = raw.split(":", 1)[1].strip()
    parts = rest.split(":", 1)
    binding = parts[0].strip()
    expected_rev: int | None = None
    if len(parts) == 2 and parts[1].strip():
        if not parts[1].strip().isdigit():
            return {"ok": False, "error": "invalid_continuity_revision"}
        expected_rev = int(parts[1].strip())
    if not BINDING_ID_RE_MATCH(binding):
        return {"ok": False, "error": "invalid_continuity_binding"}
    try:
        import agy_context_sentinel as acs
        s_root = root / "var" / "agy-context-sentinel"
        store = acs.SentinelStore(binding, root_dir=s_root)
        if not store.exists():
            return {"ok": False, "error": f"continuity_binding_not_found:{binding}"}
        card = acs.build_anchor_delta_card(
            store, max_bytes=max(512, min(2400, int(cap_bytes) - 80)), repo_root=root,
        )
        if expected_rev is not None and int(card.get("stateRev") or 0) < expected_rev:
            return {
                "ok": False,
                "error": "continuity_revision_behind",
                "observedRev": card.get("stateRev"),
                "expectedRev": expected_rev,
            }
        return {"ok": True, "schema": acs.ANCHOR_CARD_SCHEMA, "card": card}
    except Exception as exc:
        return {"ok": False, "error": f"continuity_error:{type(exc).__name__}"}


def BINDING_ID_RE_MATCH(val: str) -> bool:
    return BINDING_SEL_RE.fullmatch(val) is not None


def commander_digest(root: Path, path: Path, state: dict[str, Any], progress_mod: Any) -> dict[str, Any]:
    """Read a decision receipt from an existing manifest (`agy` or `codex` owner) without advancing the fleet."""
    owner = state.get("executionOwner")
    if owner not in ("codex", "agy"):
        return {"ok": False, "reason": "commander-requires-codex-owner"}
    report = progress_mod.report(path, state)
    supervisor = report.get("supervisor") or {}
    age = supervisor.get("ageSec")
    live = (
        supervisor.get("manifest") == str(path)
        and supervisor.get("status") == "RUNNING"
        and supervisor.get("pidAlive") is True
        and supervisor.get("stale") is False
        and type(age) is int
        and age >= 0
    )
    status = report["status"]
    finalization = state.get("finalization") or {}
    review = report.get("solReview") or {}
    if status == "READY_FOR_REVIEW":
        accepted = (
            finalization.get("ok") is True
            and finalization.get("status") == "FINALIZED"
            and review.get("stage") == "PASS"
        )
        action = "REVIEW_FINAL_ACCEPTANCE" if accepted else "SOL_ACCEPTANCE_REQUIRED"
    elif status == "CONTINUE":
        action = "WAIT_FOR_DECISION" if live else "RECONCILE_SUPERVISOR"
    else:
        action = "REVIEW_BLOCKER"
    counts = report["detailedCounts"]
    jobs = report["jobs"].values()
    try:
        rel_manifest = path.relative_to(root).as_posix()
    except ValueError:
        rel_manifest = str(path)
    return {
        "ok": True,
        "manifest": rel_manifest,
        "executionOwner": owner,
        "status": status,
        "nextAction": action,
        "supervisorRunning": live,
        "reviewReceiptGaps": len(report.get("reviewReceiptGaps", [])),
        "counts": {
            **{
                key: counts.get(key, 0)
                for key in (
                    "total", "registered", "pending", "running", "terminal", "accepted",
                    "satisfied", "unrepairedFailures", "blocked", "blocked4xx", "solFallbackPassed",
                )
            },
            "started": sum(job.get("started") is True for job in jobs),
            "resultReceipts": sum(bool(job.get("resultSha256")) for job in jobs),
        },
    }


def sentinel_delta_pulse(root: Path, manifest_path: Path, doc: dict[str, Any], binding: str) -> dict[str, Any]:
    """Gatekeep a progress manifest poll through `agy_context_sentinel.gatekeep_fleet_pulse`."""
    if not BINDING_ID_RE_MATCH(binding):
        return {"ok": False, "reason": "invalid-sentinel-binding"}
    import agy_context_sentinel as acs
    s_root = root / "var" / "agy-context-sentinel"
    store = acs.SentinelStore(binding, root_dir=s_root)
    if not store.exists():
        owner = doc.get("executionOwner") if doc.get("executionOwner") in ("agy", "codex") else "agy"
        acs.init_sentinel(store, campaign_id=binding, goal=f"Fleet delta gatekeeper ({binding})", execution_owner=owner)
    jobs = doc.get("jobs") if isinstance(doc.get("jobs"), dict) else {}
    sup_state_path = manifest_path.with_name(manifest_path.name + ".supervisor") / "state.json"
    sup_running = False
    if sup_state_path.is_file():
        try:
            sdoc = json.loads(sup_state_path.read_text(encoding="utf-8-sig"))
            sup_running = bool(isinstance(sdoc, dict) and sdoc.get("status") == "RUNNING")
        except Exception:
            sup_running = False
    res = acs.gatekeep_fleet_pulse(store, manifest_path=str(manifest_path), jobs_map=jobs, supervisor_running=sup_running)
    return {"ok": True, **res}
