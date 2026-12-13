#!/usr/bin/env python3
"""6-dimension cross-desktop Mutual Vision synthesizer for Antigravity & Codex Desktop.

Provides selective, complementary, secret-redacted situational awareness across
progress/direction, experience/judgments, source/verification, quantitative KPIs,
cases/improvements, and shared capabilities within strict UTF-8 byte budgets.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = ROOT / "scripts"
for _p in (str(ROOT), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import central_exec_coordinator as coord  # noqa: E402
from shared_vision_hub import is_secret_path, redact  # noqa: E402
from scripts.orch import commander_state as proto_db  # noqa: E402
from scripts.orch.contracts import now_utc_iso  # noqa: E402
from scripts.orch.dyn.desktop_allocator import (  # noqa: E402
    _safe_devin_capacity,
    _safe_eye_summary,
    disaggregate_coordinator_claims,
    estimate_trace_reuse_savings,
    recommend_dynamic_allocation,
)
from scripts.orch.dyn.adaptive_allocator import load_allocation_strategy  # noqa: E402

MUTUAL_VISION_SCHEMA = "awx.mutual-vision-packet.v1"
DIMENSIONS: tuple[str, ...] = (
    "progressAndDirection",
    "experienceAndJudgments",
    "sourceAndVerification",
    "quantitativeMetrics",
    "casesAndImprovements",
    "capabilitiesAndAutomation",
)


def _split_targets(raw: Any) -> list[str]:
    if isinstance(raw, (list, tuple)):
        items = [str(x).strip() for x in raw]
    else:
        items = [s.strip() for s in str(raw or "").split(",")]
    return [x for x in items if x]


def _read_active_intents(repo_root: Path, limit: int = 5) -> list[dict[str, str]]:
    board = repo_root / "data" / "agent-intents" / "BOARD.md"
    if not board.is_file():
        return []
    rows: list[dict[str, str]] = []
    try:
        for line in board.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.startswith("|") or "| ACTIVE |" not in line:
                continue
            cols = [c.strip() for c in line.strip("|").split("|")]
            if len(cols) >= 5:
                rows.append({"session": cols[0][:40], "agent": cols[1][:20], "goal": cols[4][:120]})
                if len(rows) >= limit:
                    break
    except OSError:
        pass
    return rows


def _read_recent_campaigns(repo_root: Path, limit: int = 3) -> list[dict[str, Any]]:
    c_root = repo_root / "data" / "agent-handoff" / "agy-campaigns"
    if not c_root.is_dir():
        return []
    files = sorted(c_root.glob("*/campaign.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    out: list[dict[str, Any]] = []
    for fp in files:
        try:
            doc = json.loads(fp.read_text(encoding="utf-8-sig"))
            handoff = doc.get("commandHandoff") if isinstance(doc.get("commandHandoff"), dict) else {}
            out.append({
                "campaignId": str(doc.get("campaignId") or fp.parent.name),
                "executionOwner": doc.get("executionOwner", "agy"),
                "cycleStage": doc.get("cycleStage", "UNKNOWN"),
                "pendingHandoff": bool(handoff.get("pending")) or str(handoff.get("status") or "").upper() == "AWAITING_ACK",
            })
        except (OSError, ValueError):
            continue
    return out


def _collect_progress_and_direction(
    repo_root: Path, proto: dict[str, Any], coord_diag: dict[str, Any],
) -> dict[str, Any]:
    cmdrs = proto.get("commanders") if isinstance(proto.get("commanders"), dict) else {}
    active_states = {"READY", "CLAIMED", "WORKING", "WAITING", "RUNNING", "HEARTBEAT"}
    agy_active = [s for s, r in cmdrs.items() if s.startswith("agy-") and str(r.get("status") or "").upper() in active_states]
    codex_active = [s for s, r in cmdrs.items() if s.startswith("codex-") and str(r.get("status") or "").upper() in active_states]
    tasks = proto.get("tasks") if isinstance(proto.get("tasks"), dict) else {}
    bottlenecks = [tid for tid, t in tasks.items() if t.get("blocks")][:4]
    pending_handoffs = [
        str(s.get("id") or "") for s in (proto.get("signals") or [])
        if s.get("kind") == "HANDOFF"
    ][-4:]
    topo = proto.get("topology") if isinstance(proto.get("topology"), dict) else {}
    compact_topo = {
        "center": topo.get("centerOfGravity", "agy-focused"),
        "agy": topo.get("agyTargetSessions", 6),
        "codex": topo.get("codexTargetSessions", 3),
        "sol": topo.get("sol62Pool", 5),
        "devin": topo.get("devinPool", 20),
        "roleLock": bool(topo.get("roleLock", False)),
    }
    compact_claims = {
        "total": coord_diag.get("totalClaims", 0),
        "livePid": coord_diag.get("livePidWriters", 0),
        "queuedRun": coord_diag.get("queuedOrActiveRunClaims", 0),
        "ambiguous": coord_diag.get("ambiguousHoldClaims", 0),
        "verifyPending": coord_diag.get("verifyPendingCount", 0),
        "targetConflicts": coord_diag.get("targetConflictCount", 0),
    }
    return {
        "topology": compact_topo,
        "activeSlots": {"agy": agy_active, "codex": codex_active},
        "activeIntents": _read_active_intents(repo_root),
        "recentCampaigns": _read_recent_campaigns(repo_root),
        "dagBottlenecks": bottlenecks,
        "recentHandoffs": pending_handoffs,
        "claimsDisaggregated": compact_claims,
    }


def _read_sentinel_summaries(repo_root: Path, limit: int = 3) -> list[dict[str, Any]]:
    s_root = repo_root / "var" / "agy-context-sentinel"
    if not s_root.is_dir():
        return []
    files = sorted(s_root.glob("*/state.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    out: list[dict[str, Any]] = []
    for fp in files:
        try:
            doc = json.loads(fp.read_text(encoding="utf-8-sig"))
            anchor = doc.get("anchor") if isinstance(doc.get("anchor"), dict) else {}
            out.append({
                "source": "agy-sentinel",
                "ref": str(doc.get("campaignId") or fp.parent.name),
                "summary": str(anchor.get("goal") or "")[:140],
                "constraintsCount": len(anchor.get("constraints") or []),
                "tombstoneCount": len(doc.get("tombstones") or []),
            })
        except (OSError, ValueError):
            continue
    return out


def _read_agy_journal_and_stop_summaries(repo_root: Path, limit: int = 3) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    j_root = repo_root / "data" / "agent-handoff" / "codex-autonomy"
    if j_root.is_dir():
        try:
            j_files = sorted(j_root.glob("*/journal.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:12]
        except OSError:
            j_files = []
        for fp in j_files:
            try:
                doc = json.loads(fp.read_text(encoding="utf-8-sig"))
                if str(doc.get("agent") or "").lower() not in {"agy", "carbon"}:
                    continue
                out.append({
                    "source": "agy-journal",
                    "ref": str(doc.get("taskId") or fp.parent.name)[:24],
                    "freshness": str(doc.get("status") or "in_progress"),
                    "summary": str(doc.get("purpose") or "")[:140],
                })
                if len(out) >= limit:
                    break
            except (OSError, ValueError):
                continue
    stop_log = repo_root / "var" / "selfimprove" / "agy-stop-receipts.jsonl"
    if stop_log.is_file() and len(out) < limit:
        try:
            lines = stop_log.read_text(encoding="utf-8", errors="replace").splitlines()
            for raw in reversed(lines[-8:]):
                if not raw.strip():
                    continue
                rec = json.loads(raw)
                if isinstance(rec, dict) and rec.get("sessionIdHash"):
                    out.append({
                        "source": "agy-stop-receipt",
                        "ref": str(rec.get("sessionIdHash"))[:16],
                        "freshness": "observed",
                        "summary": f"at={str(rec.get('atUtc') or '')[:19]} inv={rec.get('invocationNum', 0)}",
                    })
                    break
        except (OSError, ValueError):
            pass
    return out[:limit]


def _query_dev_knowledge(repo_root: Path, focus: str, targets: list[str], limit: int = 2) -> list[dict[str, Any]]:
    if not focus.strip() and not targets:
        return []
    try:
        import dev_knowledge_catalog as dkc

        ask_q = " ".join([focus.strip(), *targets[:3]]).strip()
        res = dkc.query_catalog(repo_root, ask=ask_q, targets=targets or None, max_bytes=900, limit=limit + 2)
        items = res.get("entries") or res.get("matches") or []
        if targets and not items:
            res = dkc.query_catalog(repo_root, ask=ask_q, max_bytes=900, limit=limit + 2)
            items = res.get("entries") or res.get("matches") or []
        out: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("sourceFreshness") not in {"current", "doc-only"}:
                continue
            if item.get("validityClass") not in {"IMMEDIATE_REUSE", "FAILURE_LESSON_PRESERVE"}:
                continue
            out.append({
                "source": "dev-knowledge",
                "ref": str(item.get("id") or "")[:24],
                "freshness": str(item.get("sourceFreshness") or "current"),
                "summary": str(item.get("title") or item.get("summary") or "")[:140],
            })
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []


def _collect_experience_and_judgments(
    repo_root: Path, perspective: str, focus: str, targets: list[str],
) -> dict[str, Any]:
    codex_entries: list[dict[str, Any]] = []
    if focus.strip() or targets:
        try:
            import git_experience_recall as ger

            rec = ger.recall(repo_root, ask=focus, targets=targets, limit=4, max_bytes=900)
            for item in rec.get("entries") or []:
                if isinstance(item, dict):
                    codex_entries.append({
                        "source": item.get("source"),
                        "ref": str(item.get("ref") or "")[:16],
                        "freshness": item.get("sourceFreshness"),
                        "summary": str(item.get("summary") or "")[:140],
                        **({"pitfall": str(item["pitfall"])[:120]} if item.get("pitfall") else {}),
                    })
        except Exception:
            pass
    know_entries = _query_dev_knowledge(repo_root, focus, targets, limit=2)
    agy_entries = _read_sentinel_summaries(repo_root, limit=2) + _read_agy_journal_and_stop_summaries(repo_root, limit=2)
    maps: list[dict[str, Any]] = []
    try:
        from scripts.orch import know

        topic = (focus.strip().split()[0] if focus.strip() else "mutual-vision")[:40]
        rows = know.lookup(repo_root, topic)
        if not rows and topic != "mutual-vision":
            rows = know.lookup(repo_root, "mutual-vision")
        maps = [{"path": r["path"], "current": r["current"]} for r in rows[:3]]
    except Exception:
        pass

    seen: set[tuple[str, str]] = set()
    peer_raw = [*codex_entries, *know_entries] if perspective == "agy" else [*agy_entries, *know_entries]
    self_raw = agy_entries if perspective == "agy" else codex_entries
    peer_highlights, self_context = [], []
    for bucket, dst in ((peer_raw, peer_highlights), (self_raw, self_context)):
        for row in bucket:
            key = (str(row.get("source") or ""), str(row.get("ref") or ""))
            if key in seen:
                continue
            seen.add(key)
            dst.append(row)
    return {
        "perspective": perspective,
        "peerHighlights": peer_highlights[:4],
        "selfContext": self_context[:3],
        "verifiedMaps": maps,
    }


def _safe_sha12(repo_root: Path, rel_path: str) -> str | None:
    try:
        norm = coord.canon(rel_path)
    except Exception:
        return None
    if is_secret_path(norm):
        return None
    cand = (repo_root.resolve() / norm).resolve()
    try:
        cand.relative_to(repo_root.resolve())
    except ValueError:
        return None
    if not cand.is_file() or cand.is_symlink():
        return None
    try:
        with cand.open("rb") as fh:
            return hashlib.file_digest(fh, "sha256").hexdigest()[:12]
    except OSError:
        return None


def _collect_source_and_verification(
    repo_root: Path, targets: list[str], trace_info: dict[str, Any], coord_doc: dict[str, Any] | None = None,
) -> dict[str, Any]:
    target_hashes = {p: _safe_sha12(repo_root, p) for p in targets[:6]}
    if coord_doc is None:
        try:
            coord_doc = coord.read_status(coord.Store(repo_root / "var" / "central-coord"), read_only=True)
        except Exception:
            coord_doc = {"verifyQueue": []}
    vqueue = coord_doc.get("verifyQueue") or []
    pending_vq = [t for t in vqueue if isinstance(t, dict) and t.get("state") == "pending"]
    verified_vq = [t for t in vqueue if isinstance(t, dict) and t.get("state") == "verified"]
    stale_verified = 0
    for t in verified_vq[-3:]:
        pimgs = t.get("postimages") if isinstance(t.get("postimages"), dict) else {}
        if any(str(sha)[:12] != _safe_sha12(repo_root, p) for p, sha in list(pimgs.items())[:4]):
            stale_verified += 1
    return {
        "targetSha12": target_hashes,
        "verifyQueue": {
            "pendingCount": len(pending_vq),
            "verifiedCount": len(verified_vq),
            "staleVerifiedSampleCount": stale_verified,
        },
        "traceIndex": trace_info,
        "peerConclusionAdvisoryOnly": True,
    }


def _read_session_success_rate(repo_root: Path, filename: str) -> Any:
    ev_dir = repo_root / "var" / "session-evidence"
    candidates = [ev_dir / filename]
    if ev_dir.is_dir():
        pats = ("codex_friction*.json", "codex_efficiency*.json") if "codex" in filename.lower() else ("agy_patterns*.json",)
        matched: list[Path] = []
        for pat in pats:
            matched.extend(p for p in ev_dir.glob(pat) if p.is_file())
        matched.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
        candidates.extend(matched)
    for cand in candidates:
        if not cand.is_file():
            continue
        try:
            doc = json.loads(cand.read_text(encoding="utf-8-sig"))
            sr = (doc.get("toolOutcomes") or {}).get("successRate")
            if isinstance(sr, (int, float)) and not isinstance(sr, bool) and 0.0 <= float(sr) <= 1.0:
                return round(float(sr), 4)
        except (OSError, ValueError, TypeError):
            continue
    return "NOT_OBSERVED"


def _collect_quantitative_metrics(
    repo_root: Path, eye: dict[str, Any], devin_cap: dict[str, Any], strategy: dict[str, Any],
) -> dict[str, Any]:
    adm = eye.get("admission") if isinstance(eye.get("admission"), dict) else {}
    tclasses = strategy.get("taskClasses") if isinstance(strategy.get("taskClasses"), dict) else {}
    class_kpis = {
        k: {
            "primary": row.get("recommendedPrimary"),
            "devinAccept": (row.get("devin") or {}).get("acceptRate"),
            "solAccept": (row.get("sol62") or {}).get("acceptRate"),
        }
        for k, row in list(tclasses.items())[:4] if isinstance(row, dict)
    }
    reuse_block = strategy.get("patternReuse") if isinstance(strategy.get("patternReuse"), dict) else {}
    return {
        "hostAdmission": {
            "mode": adm.get("mode", "NOT_OBSERVED"),
            "cpuPct": adm.get("cpuPct", "NOT_OBSERVED"),
            "freeRamGB": adm.get("freeRamGB", "NOT_OBSERVED"),
            "effectiveSlots": adm.get("effectiveSlots", "NOT_OBSERVED"),
        },
        "devinCapacity": {
            "effectiveCap": devin_cap.get("effectiveCap", "NOT_OBSERVED"),
            "actionableHeadroom": devin_cap.get("actionableHeadroom", "NOT_OBSERVED"),
            "inCooldown": devin_cap.get("inCooldown", False),
        },
        "empiricalStrategyKpis": class_kpis or "NOT_OBSERVED",
        "verifiedStrategyReceipts": reuse_block.get("verifiedReceipts", "NOT_OBSERVED"),
        "codexToolSuccessRate": _read_session_success_rate(repo_root, "codex_baseline.json"),
        "agyToolSuccessRate": _read_session_success_rate(repo_root, "agy_baseline.json"),
    }


def _collect_cases_and_improvements(
    targets: list[str], strategy: dict[str, Any], trace_info: dict[str, Any],
    coord_diag: dict[str, Any], alloc: dict[str, Any], exp_block: dict[str, Any],
) -> dict[str, Any]:
    arms = (strategy.get("patternReuse") or {}).get("arms") if isinstance(strategy.get("patternReuse"), dict) else {}
    wins = [
        {"armId": k, "positiveBoost": v.get("positiveBoost"), "verifiedWins": v.get("verifiedWins")}
        for k, v in list((arms or {}).items())[:3] if isinstance(v, dict)
    ]
    pitfalls = [
        {"ref": r.get("ref"), "pitfall": r.get("pitfall")}
        for r in (exp_block.get("peerHighlights") or []) + (exp_block.get("selfContext") or [])
        if isinstance(r, dict) and r.get("pitfall")
    ]
    guards: list[dict[str, str]] = []
    try:
        from scripts.orch import trace_reuse_index as tri

        wanted = set(trace_info.get("counterexampleGuards") or [])
        for g in tri.COUNTEREXAMPLE_GUARDS:
            if wanted and g["id"] not in wanted:
                continue
            guards.append({"id": g["id"], "guard": str(g["guard"])[:120]})
            if len(guards) >= 2:
                break
    except Exception:
        pass
    improvements: list[str] = []
    if trace_info.get("directReuseHits"):
        improvements.append(f"reuse_verified_traces:{trace_info['directReuseHits']}")
    if targets and coord_diag.get("targetConflictCount", 0) == 0:
        improvements.append("target_scope_disjoint_parallel_ready")
    elif coord_diag.get("targetConflictCount", 0) > 0:
        improvements.append("target_scope_overlap_coordinate_with_owner")
    if coord_diag.get("verifyPendingCount", 0) > 0:
        improvements.append(f"drain_pending_verify_queue:{coord_diag['verifyPendingCount']}")
    improvements.append(f"dynamic_center:{alloc['desktopBalance']['centerOfGravity']}")
    return {
        "winningPatterns": wins,
        "failureCounterexamples": (pitfalls + guards)[:4],
        "improvementOpportunities": improvements[:5],
    }


def _collect_capabilities_and_automation(
    repo_root: Path, focus: str, targets: list[str], alloc: dict[str, Any],
) -> dict[str, Any]:
    picked: dict[str, Any] = {"skill": "none", "intent": "-"}
    try:
        import dot_tool_pick as dtp

        res = dtp.pick(repo_root, focus or " ".join(targets), for_agent="agy", uaw_cached_only=True)
        picked = {"skill": res.get("skill") or "none", "intent": res.get("intent") or "-"}
    except Exception:
        pass
    bal = alloc["desktopBalance"]
    pools = alloc["sharedPools"]
    return {
        "pickedRoute": picked,
        "sharedBridges": [
            "agy_fleet:vision:codex|vision:mutual|alloc:recommend",
            "codex_turn_start_cli:--mutual-vision",
            "shared_vision_hub:commander topology",
            "scripts/orch/dyn/desktop_allocator.py",
            "scripts/orch/trace_reuse_index.py",
            "scripts/orchestra_paste.py --continuation",
        ],
        "recommendedAllocation": {
            "centerOfGravity": bal["centerOfGravity"],
            "agySessions": bal["agySessions"],
            "codexSessions": bal["codexSessions"],
            "commandIntensity": pools["commandIntensity"],
            "sol62": pools["sol62"]["activeTotal"],
            "devin": pools["devin"]["activeWorkers"],
            "desktopBoundAgents": False,
            "roleLock": False,
        },
    }


def _shrink_values(obj: Any, list_cap: int, str_cap: int) -> Any:
    if isinstance(obj, dict):
        return {k: _shrink_values(v, list_cap, str_cap) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_shrink_values(x, list_cap, str_cap) for x in obj[:list_cap]]
    if isinstance(obj, str) and len(obj) > str_cap:
        return obj[: max(0, str_cap - 1)] + "…"
    return obj


def _prune_secondary_fields(clean: dict[str, Any]) -> dict[str, Any]:
    pruned = {k: (dict(v) if isinstance(v, dict) else v) for k, v in clean.items()}
    drop_map = {
        "progressAndDirection": ("dagBottlenecks", "recentHandoffs", "recentCampaigns", "activeIntents"),
        "experienceAndJudgments": ("selfContext",),
        "quantitativeMetrics": ("empiricalStrategyKpis",),
        "casesAndImprovements": ("winningPatterns",),
        "capabilitiesAndAutomation": ("sharedBridges", "pickedRoute"),
    }
    for sec, keys in drop_map.items():
        if isinstance(pruned.get(sec), dict):
            for k in keys:
                pruned[sec].pop(k, None)
    return pruned


def _ultra_compact_dimensions(clean: dict[str, Any]) -> dict[str, Any]:
    out = dict(clean)
    prog = clean.get("progressAndDirection") or {}
    exp = clean.get("experienceAndJudgments") or {}
    src = clean.get("sourceAndVerification") or {}
    qm = clean.get("quantitativeMetrics") or {}
    cases = clean.get("casesAndImprovements") or {}
    caps = clean.get("capabilitiesAndAutomation") or {}
    topo = prog.get("topology") if isinstance(prog.get("topology"), dict) else {}
    clm = prog.get("claimsDisaggregated") if isinstance(prog.get("claimsDisaggregated"), dict) else {}
    ha = qm.get("hostAdmission") if isinstance(qm.get("hostAdmission"), dict) else {}
    dc = qm.get("devinCapacity") if isinstance(qm.get("devinCapacity"), dict) else {}
    tr = src.get("traceIndex") if isinstance(src.get("traceIndex"), dict) else {}
    vq = src.get("verifyQueue") if isinstance(src.get("verifyQueue"), dict) else {}
    rec = caps.get("recommendedAllocation") if isinstance(caps.get("recommendedAllocation"), dict) else {}
    out["progressAndDirection"] = {"center": topo.get("center", "agy-focused"), "desktop": f"{topo.get('agy', 6)}:{topo.get('codex', 3)}", "claims": clm.get("total", 0), "conflicts": clm.get("targetConflicts", 0)}
    out["experienceAndJudgments"] = {"perspective": exp.get("perspective", "neutral"), "peerHighlights": _shrink_values(exp.get("peerHighlights", [])[:1], 1, 40)}
    out["sourceAndVerification"] = {"verifyPending": vq.get("pendingCount", 0), "traceIndex": {"indexedVerifiedTraces": tr.get("indexedVerifiedTraces", 0), "topReuseVerdict": tr.get("topReuseVerdict", "UNCONFIRMED")}}
    out["quantitativeMetrics"] = {"hostAdmission": {"cpuPct": ha.get("cpuPct", "NOT_OBSERVED"), "freeRamGB": ha.get("freeRamGB", "NOT_OBSERVED")}, "devinHeadroom": dc.get("actionableHeadroom", "NOT_OBSERVED")}
    out["casesAndImprovements"] = {"next": _shrink_values(cases.get("improvementOpportunities", [])[:1], 1, 40)}
    out["capabilitiesAndAutomation"] = {"recommendedAllocation": {k: rec.get(k) for k in ("centerOfGravity", "agySessions", "codexSessions", "commandIntensity", "sol62", "devin") if k in rec}}
    return out


def _fit_packet_to_budget(packet: dict[str, Any], max_bytes: int) -> dict[str, Any]:
    clean = redact(packet)
    cap = max(480, int(max_bytes))
    if len(json.dumps(clean, ensure_ascii=False, indent=2).encode("utf-8")) <= cap:
        return clean
    clean["truncated"] = True
    keep_verbatim = {"ok", "schema", "generatedAtUtc", "perspective", "truncated"}
    for l_cap, s_cap in ((3, 96), (2, 64), (1, 40)):
        trimmed = {
            k: (v if k in keep_verbatim else _shrink_values(v, l_cap, s_cap))
            for k, v in clean.items()
        }
        if len(json.dumps(trimmed, ensure_ascii=False, indent=2).encode("utf-8")) <= cap:
            return trimmed
    pruned = _shrink_values(_prune_secondary_fields(clean), 1, 40)
    if len(json.dumps(pruned, ensure_ascii=False, indent=2).encode("utf-8")) <= cap:
        return pruned
    if all(d in clean for d in DIMENSIONS):
        ultra = _ultra_compact_dimensions(clean)
        if len(json.dumps(ultra, ensure_ascii=False, indent=2).encode("utf-8")) <= cap:
            return ultra
    for dim in DIMENSIONS:
        if isinstance(clean.get(dim), dict):
            clean[dim] = {"summary": "budget-trimmed"}
    for opt in ("fluidRoles", "traceReuseSavings", "coordinatorHealth"):
        if len(json.dumps(clean, ensure_ascii=False, indent=2).encode("utf-8")) <= cap:
            break
        clean.pop(opt, None)
    return clean


def build_mutual_vision_packet(
    repo_root: Path = ROOT,
    *,
    perspective: str = "neutral",
    focus: str = "",
    target_paths: list[str] | str | None = None,
    max_bytes: int = 2400,
    proto_override: dict[str, Any] | None = None,
    eye_override: dict[str, Any] | None = None,
    devin_cap_override: dict[str, Any] | None = None,
    strategy_override: dict[str, Any] | None = None,
    coord_doc_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Synthesize a bounded, redacted 6-dimension Mutual Vision packet."""
    root = Path(repo_root)
    persp = str(perspective or "neutral").strip().lower()
    if persp == "mutual":
        persp = "agy"
    if persp not in ("agy", "codex", "neutral"):
        persp = "neutral"
    targets = _split_targets(target_paths)
    store_dir = root / "var" / "shared-vision" / "commanders"
    proto = proto_override if proto_override is not None else proto_db.get_symmetric_protocol_status(store_dir)
    eye = eye_override if eye_override is not None else _safe_eye_summary(root)
    devin_cap = devin_cap_override if devin_cap_override is not None else _safe_devin_capacity(root)
    strategy = strategy_override if strategy_override is not None else load_allocation_strategy(root)
    alloc = recommend_dynamic_allocation(
        root,
        focus=focus,
        target_paths=targets,
        eye_override=eye,
        devin_cap_override=devin_cap,
        strategy_override=strategy,
        proto_override=proto,
        coord_doc_override=coord_doc_override,
    )
    coord_diag = alloc["coordinatorHealth"]
    trace_info = alloc["traceReuseSavings"]
    exp_block = _collect_experience_and_judgments(root, persp, focus, targets)

    packet: dict[str, Any] = {
        "ok": True,
        "schema": MUTUAL_VISION_SCHEMA,
        "generatedAtUtc": now_utc_iso(),
        "perspective": persp,
        "truncated": False,
        "progressAndDirection": _collect_progress_and_direction(root, proto, coord_diag),
        "experienceAndJudgments": exp_block,
        "sourceAndVerification": _collect_source_and_verification(root, targets, trace_info, coord_doc=coord_doc_override),
        "quantitativeMetrics": _collect_quantitative_metrics(root, eye, devin_cap, strategy),
        "casesAndImprovements": _collect_cases_and_improvements(targets, strategy, trace_info, coord_diag, alloc, exp_block),
        "capabilitiesAndAutomation": _collect_capabilities_and_automation(root, focus, targets, alloc),
    }
    return _fit_packet_to_budget(packet, max_bytes=max_bytes)


def dispatch_mutual_vision_selector(
    selector: str,
    root: Path = ROOT,
    *,
    target_paths: str = "",
    cap_bytes: int = 1360,
) -> dict[str, Any] | None:
    """Handle `vision[:perspective[:focus]]` and `alloc[:recommend[:focus]]` MCP selectors."""
    raw = str(selector or "").strip()
    low = raw.lower()
    targets = _split_targets(target_paths)
    if low == "vision" or low.startswith("vision:"):
        parts = raw.split(":", 2)
        arg1 = parts[1].strip().lower() if len(parts) > 1 else "mutual"
        if arg1 in ("agy", "codex", "mutual", "neutral", ""):
            persp = arg1 or "mutual"
            focus_q = parts[2].strip() if len(parts) > 2 else ""
        else:
            persp = "mutual"
            focus_q = raw.split(":", 1)[1].strip()
        return build_mutual_vision_packet(root, perspective=persp, focus=focus_q, target_paths=targets, max_bytes=cap_bytes)
    if low == "alloc" or low.startswith("alloc:"):
        parts = raw.split(":", 2)
        arg1 = parts[1].strip() if len(parts) > 1 else ""
        focus_q = parts[2].strip() if len(parts) > 2 else ("" if arg1.lower() in ("", "recommend", "status") else arg1)
        res = recommend_dynamic_allocation(root, focus=focus_q, target_paths=targets)
        return _fit_packet_to_budget(res, max_bytes=cap_bytes)
    return None


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    ap = argparse.ArgumentParser(description="6-dimension cross-desktop Mutual Vision CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inspect")
    p.add_argument("--root", default=str(ROOT))
    p.add_argument("--for", dest="perspective", choices=("agy", "codex", "neutral", "mutual"), default="neutral")
    p.add_argument("--focus", default="")
    p.add_argument("--target", action="append", default=[])
    p.add_argument("--max-bytes", type=int, default=2400)
    p.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    pkt = build_mutual_vision_packet(
        Path(args.root).resolve(),
        perspective=args.perspective,
        focus=args.focus,
        target_paths=_split_targets(args.target),
        max_bytes=args.max_bytes,
    )
    print(json.dumps(pkt, ensure_ascii=False, indent=2 if args.json else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
