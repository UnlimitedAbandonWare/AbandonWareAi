"""Hot-reloadable core execution logic for `agy_fleet_mcp.py`.

Separating dynamic continuity, commander digest, and sentinel delta-gatekeeping
into this side-effect-free module allows long-lived (2-3h+) stdio MCP processes
to validate and atomically swap updated logic without restarting the IDE host.
"""
from __future__ import annotations

import importlib
import json
from pathlib import Path
import re
import sys
from typing import Any

BINDING_SEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_CHALLENGER_ENGINE_MTIME: int | None = None
_NATIVE_POLICY_MTIME: int | None = None
_MUTUAL_VISION_MTIME: int | None = None
_GUARDRAIL_MTIME: int | None = None
_RECALL_ROUTER_MTIME: int | None = None
_TOOL_CLASSIFIER_MTIME: int | None = None


def _load_challenger_engine() -> Any:
    global _CHALLENGER_ENGINE_MTIME, _NATIVE_POLICY_MTIME
    import agy_native_policy as npol
    npol_file = getattr(npol, "__file__", None)
    if npol_file:
        try:
            cur_npol = Path(npol_file).stat().st_mtime_ns
            if _NATIVE_POLICY_MTIME is None or cur_npol != _NATIVE_POLICY_MTIME:
                npol = importlib.reload(npol)
            _NATIVE_POLICY_MTIME = cur_npol
        except OSError:
            pass
    import agy_challenger_engine as eng
    eng_file = getattr(eng, "__file__", None)
    if eng_file:
        try:
            cur_mtime = Path(eng_file).stat().st_mtime_ns
            if _CHALLENGER_ENGINE_MTIME is not None and cur_mtime != _CHALLENGER_ENGINE_MTIME:
                eng = importlib.reload(eng)
            _CHALLENGER_ENGINE_MTIME = cur_mtime
        except OSError:
            pass
    return eng


def _dispatch_challenger_selector(raw: str, root: Path, cap_bytes: int) -> dict[str, Any]:
    rest = raw.split(":", 1)[1].strip() if ":" in raw else "status"
    view, _, arg = rest.partition(":")
    view = (view or "status").strip().lower()
    arg = arg.strip()
    model_alias = {
        "gemini-4-neon": "neon",
        "gemini-4-carbon": "carbon",
        "gemini-4-hydrogen": "hydrogen",
    }
    try:
        eng = _load_challenger_engine()
        if view in ("", "status"):
            return eng.collect_status(root, campaign_id=arg, cap_bytes=cap_bytes)
        if view == "policy":
            import agy_native_policy as npol
            req0 = model_alias.get(arg.lower(), arg.lower())
            req = req0 if req0 in ("auto", "neon", "carbon", "hydrogen") else "auto"
            if req == "neon":
                pol = npol.resolve_model_execution_policy(selected_model=npol.NEON, repo_root=root)
            elif req == "carbon":
                pol = npol.resolve_model_execution_policy(selected_model=npol.CARBON, repo_root=root)
            elif req == "hydrogen":
                pol = npol.resolve_model_execution_policy(selected_model=npol.HYDROGEN, repo_root=root)
            else:
                st = eng.collect_status(root, cap_bytes=cap_bytes)
                return {"ok": True, "schema": st.get("schema"), "nativeModel": st.get("nativeModel"), "modelPolicy": st.get("modelPolicy")}
            return {"ok": True, "schema": eng.SCHEMA, "modelPolicy": pol}
        if view == "plan":
            if not arg:
                return {"ok": False, "error": "challenger_plan_goal_required"}
            model_arg = None
            goal_str = arg
            head, sep, tail = arg.partition(":")
            head_req = model_alias.get(head.strip().lower(), head.strip().lower())
            if sep and head_req in ("auto", "neon", "carbon", "hydrogen") and tail.strip():
                model_arg = head_req
                goal_str = tail.strip()
            return eng.build_dynamic_plan(root, goal=goal_str, model=model_arg)
        if view == "metrics":
            base_root = root / "var" / "change-challenger-20261213"
            return eng.quantify_before_after(
                base_root / "baseline",
                base_root / "after",
                evidence_dir=base_root / "evidence",
            )
        return {"ok": False, "error": f"unknown_challenger_view:{view}"}
    except Exception as exc:
        return {"ok": False, "error": f"challenger_error:{type(exc).__name__}"}


def _load_guardrail_module(root: Path) -> Any:
    global _GUARDRAIL_MTIME
    root_s = str(root)
    scripts_s = str(root / "scripts")
    for p in (root_s, scripts_s):
        if p not in sys.path:
            sys.path.insert(0, p)
    import conditional_change_guardrail as mod
    mod_file = getattr(mod, "__file__", None)
    if mod_file:
        try:
            cur = Path(mod_file).stat().st_mtime_ns
            if _GUARDRAIL_MTIME is not None and cur != _GUARDRAIL_MTIME:
                mod = importlib.reload(mod)
            _GUARDRAIL_MTIME = cur
        except OSError:
            pass
    return mod


def _dispatch_mutual_vision_selector(raw: str, root: Path, cap_bytes: int, target_paths: str = "") -> dict[str, Any]:
    global _MUTUAL_VISION_MTIME
    try:
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from scripts.orch import mutual_vision as mv
        mv_file = getattr(mv, "__file__", None)
        if mv_file:
            try:
                cur = Path(mv_file).stat().st_mtime_ns
                if _MUTUAL_VISION_MTIME is not None and cur != _MUTUAL_VISION_MTIME:
                    mv = importlib.reload(mv)
                _MUTUAL_VISION_MTIME = cur
            except OSError:
                pass
        return mv.dispatch_mutual_vision_selector(
            raw, root, target_paths=target_paths, cap_bytes=max(480, min(6000, int(cap_bytes))),
        )
    except Exception as exc:
        return {"ok": False, "error": f"mutual_vision_unavailable:{type(exc).__name__}"}


def _clip_packet_to_cap(pkt: dict[str, Any], cap_bytes: int) -> dict[str, Any]:
    def _wlen(obj: dict[str, Any]) -> int:
        return len(json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8"))

    out = dict(pkt)
    if _wlen(out) <= cap_bytes:
        return out
    for field in ("aliasNotes", "resolvedHistory", "resolvedIds", "selfAsk"):
        if field in out and _wlen(out) > cap_bytes:
            out.pop(field, None)
    if isinstance(out.get("card"), str) and _wlen(out) > cap_bytes:
        out["card"] = out["card"].encode("utf-8")[:460].decode("utf-8", errors="ignore").rstrip() + "..."
    if _wlen(out) > cap_bytes:
        out.pop("card", None)
    if isinstance(out.get("items"), list):
        out["items"] = list(out["items"])
        while out["items"] and _wlen(out) > cap_bytes:
            out["items"].pop()
    for field in ("triggers", "leaseTrace", "stageTotals", "actionableRecommendations", "categories", "sizeDistribution"):
        if field in out and _wlen(out) > cap_bytes:
            out.pop(field, None)
    for list_field in ("sessions", "events", "topDetectedIssues"):
        if isinstance(out.get(list_field), list) and _wlen(out) > cap_bytes:
            out[list_field] = list(out[list_field])
            while out[list_field] and _wlen(out) > cap_bytes:
                out[list_field].pop()
    if isinstance(out.get("error"), str) and _wlen(out) > cap_bytes:
        out["error"] = out["error"][:120]
    return out


def _dispatch_guard_selector(raw: str, root: Path, cap_bytes: int) -> dict[str, Any]:
    rest = raw.split(":", 1)[1].strip() if ":" in raw else "patterns"
    action, _, arg = rest.partition(":")
    action = (action or "patterns").strip().lower()
    arg = arg.strip()
    try:
        guard = _load_guardrail_module(root)
        if action == "check":
            if not arg:
                return {"ok": False, "error": "guard_check_prompt_required"}
            rep = guard.evaluate_request(arg, root=root, client="agy")
            card = guard.format_korean_guardrail_card(rep, request_summary=arg[:120])
            pkt = {
                "ok": True,
                "schema": rep.get("schema"),
                "verdictCode": rep.get("verdictCode"),
                "verdict": rep.get("verdict"),
                "fastPath": rep.get("fastPath"),
                "signalIds": [s.get("id") for s in (rep.get("signals") or [])][:5],
                "resolvedIds": [r.get("id") for r in (rep.get("resolvedHistory") or [])][:4],
                "aliasNotes": rep.get("aliasNotes") or [],
                "selfAsk": rep.get("selfAsk"),
                "card": card,
                "elapsedMs": rep.get("elapsedMs"),
            }
            return _clip_packet_to_cap(pkt, max(480, min(6000, int(cap_bytes))))
        if action in ("patterns", "status"):
            pats = guard._load_patterns(root)
            active_n, resolved_n = 0, 0
            for p in pats:
                st = guard._eval_source_bindings(root, p)
                if st.get("resolvedInSource"):
                    resolved_n += 1
                else:
                    active_n += 1
            sig_sum = guard.harvest_signals(root)
            return _clip_packet_to_cap({
                "ok": True,
                "schema": guard.SCHEMA,
                "patternCount": len(pats),
                "activeInSource": active_n,
                "resolvedInSource": resolved_n,
                "signals": sig_sum,
            }, max(480, min(6000, int(cap_bytes))))
        if action == "benchmark":
            bm_file = root / guard.BENCHMARK_OUT_REL
            doc = guard._cached_read_json(bm_file) if bm_file.is_file() else None
            if not isinstance(doc, dict):
                doc = guard.run_benchmark(root)
            return _clip_packet_to_cap({
                "ok": True,
                "schema": doc.get("schema"),
                "totalCases": doc.get("totalCases"),
                "baseline": doc.get("baseline"),
                "enhanced": doc.get("enhanced"),
            }, max(480, min(6000, int(cap_bytes))))
        return _clip_packet_to_cap({"ok": False, "error": f"unknown_guard_action:{action[:80]}"}, max(480, min(6000, int(cap_bytes))))
    except Exception as exc:
        return {"ok": False, "error": f"guard_error:{type(exc).__name__}"}


def _load_recall_router(root: Path) -> Any:
    global _RECALL_ROUTER_MTIME
    for p in (str(root), str(root / "scripts")):
        if p not in sys.path:
            sys.path.insert(0, p)
    import conditional_memory_router as mod
    mod_file = getattr(mod, "__file__", None)
    if mod_file:
        try:
            cur = Path(mod_file).stat().st_mtime_ns
            if _RECALL_ROUTER_MTIME is not None and cur != _RECALL_ROUTER_MTIME:
                mod = importlib.reload(mod)
            _RECALL_ROUTER_MTIME = cur
        except OSError:
            pass
    return mod


def _load_tool_classifier(root: Path) -> Any:
    global _TOOL_CLASSIFIER_MTIME
    for p in (str(root), str(root / "scripts")):
        if p not in sys.path:
            sys.path.insert(0, p)
    import tool_failure_classifier as mod
    mod_file = getattr(mod, "__file__", None)
    if mod_file:
        try:
            cur = Path(mod_file).stat().st_mtime_ns
            if _TOOL_CLASSIFIER_MTIME is not None and cur != _TOOL_CLASSIFIER_MTIME:
                mod = importlib.reload(mod)
            _TOOL_CLASSIFIER_MTIME = cur
        except OSError:
            pass
    return mod


def _dispatch_recall_selector(raw: str, root: Path, cap_bytes: int, target_paths: str = "") -> dict[str, Any]:
    rest = raw.split(":", 1)[1].strip() if ":" in raw else ""
    force_stage2 = False
    force_stage3 = False
    low_rest = rest.lower()
    if low_rest.startswith("stage2:"):
        force_stage2 = True
        rest = rest.split(":", 1)[1].strip()
    elif low_rest.startswith("stage3:"):
        force_stage2 = True
        force_stage3 = True
        rest = rest.split(":", 1)[1].strip()
    targets = [t.strip() for t in str(target_paths or "").split(",") if t.strip()]
    if not rest and not targets:
        return {"ok": False, "error": "recall_query_or_target_required"}
    try:
        router = _load_recall_router(root)
        res = router.conditional_recall(
            root,
            ask=rest[:240],
            targets=targets[:6],
            max_bytes=max(480, min(2000, int(cap_bytes))),
            force_stage2=force_stage2,
            force_stage3=force_stage3,
            allow_git_fallback=False,
        )
        s2 = res.get("stage2") or {}
        pkt = {
            "ok": True,
            "schema": res.get("schema"),
            "stageReached": res.get("stageReached"),
            "sufficient": res.get("sufficient"),
            "historicalScans": res.get("historicalScans"),
            "triggers": (res.get("stage1") or {}).get("triggers") or [],
            "driftedCdrIds": s2.get("driftedCdrIds") or [],
            "items": (s2.get("items") or [])[:4],
            "card": router.format_compact_card(res, max_bytes=480),
            "elapsedMs": res.get("elapsedMs"),
        }
        return _clip_packet_to_cap(pkt, max(480, min(6000, int(cap_bytes))))
    except Exception as exc:
        return {"ok": False, "error": f"recall_error:{type(exc).__name__}"}


def _dispatch_tools_selector(raw: str, root: Path, cap_bytes: int) -> dict[str, Any]:
    rest = raw.split(":", 1)[1].strip() if ":" in raw else "health"
    action, _, arg = rest.partition(":")
    action = (action or "health").strip().lower()
    arg = arg.strip()
    try:
        clf = _load_tool_classifier(root)
        if action in ("", "health", "audit"):
            audit = clf.audit_workspace(root)
            pkt = {
                "ok": True,
                "schema": audit.get("schema"),
                "leaseTrace": audit.get("leaseTrace"),
                "stageTotals": (audit.get("fleetProgressAudit") or {}).get("stageTotals"),
                "invokeTimeoutsObserved": (audit.get("fleetProgressAudit") or {}).get("invokeTimeoutsObserved"),
            }
            return _clip_packet_to_cap(pkt, max(480, min(6000, int(cap_bytes))))
        if action == "classify":
            if not arg:
                return {"ok": False, "error": "tools_classify_error_text_required"}
            res = clf.classify_failure(arg[:300])
            return _clip_packet_to_cap({"ok": True, **res}, max(480, min(6000, int(cap_bytes))))
        return {"ok": False, "error": f"unknown_tools_action:{action}"}
    except Exception as exc:
        return {"ok": False, "error": f"tools_error:{type(exc).__name__}"}


def _dispatch_devin_hub_selector(raw: str, root: Path, cap_bytes: int, target_paths: str = "") -> dict[str, Any]:
    try:
        for p in (str(root), str(root / "scripts")):
            if p not in sys.path:
                sys.path.insert(0, p)
        from scripts.orch import devin_session_hub as dhub
        importlib.reload(dhub)
        res = dhub.dispatch_mcp_selector(raw, root, target_paths=target_paths)
        return _clip_packet_to_cap(res, max(480, min(6000, int(cap_bytes))))
    except Exception as exc:
        return {"ok": False, "error": f"devin_hub_error:{type(exc).__name__}"}


def _dispatch_lineage_selector(raw: str, root: Path, cap_bytes: int, target_paths: str = "") -> dict[str, Any]:
    try:
        for p in (str(root), str(root / "scripts")):
            if p not in sys.path:
                sys.path.insert(0, p)
        from scripts.orch import execution_lineage as elin
        importlib.reload(elin)
        res = elin.dispatch_mcp_selector(raw, root, target_paths=target_paths)
        return _clip_packet_to_cap(res, max(480, min(6000, int(cap_bytes))))
    except Exception as exc:
        return {"ok": False, "error": f"lineage_error:{type(exc).__name__}"}


def dispatch_continuity_selector(selector: str, root: Path, cap_bytes: int = 1360, *, target_paths: str = "") -> dict[str, Any] | None:
    """Handle `vision:*`, `alloc:*`, `guard:*`, `recall:*`, `tools:*`, `devin:*`, `lineage:*`, `continuity:*`, and `challenger:*` selectors in `agy_turn_cockpit`."""
    raw = str(selector or "").strip()
    low = raw.lower()
    if low.startswith("resume:"):
        task = raw.split(":", 1)[1]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", task):
            return {"ok": False, "error": "invalid-resume-task"}
        try:
            import agy_dot_relay as relay
            return relay.desktop_resume_card(root, task, min(1360, cap_bytes))
        except (OSError, TypeError, ValueError, KeyError, AttributeError):
            return {"ok": False, "error": "resume-evidence-unavailable"}
    if low == "vision" or low.startswith("vision:") or low == "alloc" or low.startswith("alloc:"):
        return _dispatch_mutual_vision_selector(raw, root, cap_bytes, target_paths)
    if low == "guard" or low.startswith("guard:"):
        return _dispatch_guard_selector(raw, root, cap_bytes)
    if low == "recall" or low.startswith("recall:"):
        return _dispatch_recall_selector(raw, root, cap_bytes, target_paths)
    if low == "tools" or low.startswith("tools:"):
        return _dispatch_tools_selector(raw, root, cap_bytes)
    if low == "devin" or low.startswith("devin:"):
        return _dispatch_devin_hub_selector(raw, root, cap_bytes, target_paths)
    if low == "lineage" or low.startswith("lineage:"):
        return _dispatch_lineage_selector(raw, root, cap_bytes, target_paths)
    if low.startswith("challenger:"):
        return _dispatch_challenger_selector(raw, root, cap_bytes)
    if not low.startswith("continuity:"):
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
    sup_running = False
    try:
        import devin_fleet_supervisor_helper as sup_helper
        sup_path = sup_helper.find_supervisor_state_file(manifest_path)
        sup_state = sup_helper.read_supervisor_state(sup_path)
        sup_running = bool(
            sup_state.get("exists")
            and not sup_state.get("corrupt")
            and str(sup_state.get("status") or "").upper() == "RUNNING"
            and sup_state.get("pidAlive") is True
            and sup_state.get("stale") is False
            and (sup_state.get("manifest") in (None, "", str(manifest_path)))
        )
    except Exception:
        sup_running = False
    res = acs.gatekeep_fleet_pulse(store, manifest_path=str(manifest_path), jobs_map=jobs, supervisor_running=sup_running)
    return {"ok": True, **res}
