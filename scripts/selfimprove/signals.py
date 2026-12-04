#!/usr/bin/env python3
"""w2-04 normalized seven-signal schema, bounded extractors, and advisory proposal builder."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from selfimprove.common import bounded, events as load_rule_events, read_json, utc  # noqa: E402

SIGNAL_SCHEMA = "awx.selfimprove-signal.v1"
SEVEN_SIGNALS = (
    "task_outcome",
    "devin_lifecycle",
    "tool_skill_roi",
    "correction_pattern",
    "context_regression",
    "handoff_synergy",
    "patch_effect",
)
VALID_ARMS = ("control", "treatment", "baseline", "observed")
RULE_INDUCED_FRICTION_TYPES = (
    "duplicate_verify",
    "dead_skill_ref",
    "stale_pack",
    "reread_bloat",
    "false_stall",
)
RULE_TIERS = ("T0", "T1", "T2", "T3", "T4")
FIXED_CORE_TARGET_PREFIXES = ("fixed_core", "fixed-core", "fixedcore", "fixed.core", "core.fixed")
FLUID_STRATEGY_TARGET_PREFIXES = ("fluid.", "fluid_strategy.", "fluid-strategy.")
_SAFE_ATOM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/+-]{0,95}$")
_FORBIDDEN_KEY_RE = re.compile(
    r"(secret|password|passwd|api_?key|authorization|bearer|cookie|raw_?prompt|prompt_?text"
    r"|(?:^|_)(?:access|auth|bearer|api|refresh|client|id|oauth|session)_?tokens?$"
    r"|(?:access|auth|bearer|api|refresh|client|id|oauth|session)Token|^token$)",
    re.I,
)
_REDACT_VALUE_RE = re.compile(r"(sk-[A-Za-z0-9_-]{12,}|Bearer\s+\S+)", re.I)


def _sha16(data: object) -> str:
    raw = json.dumps(data, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _safe_atom(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"invalid-{field}")
    text = value.strip()
    if text != value or not _SAFE_ATOM_RE.fullmatch(text) or _REDACT_VALUE_RE.search(text):
        raise ValueError(f"invalid-{field}")
    return text


def normalize_friction_attribution(raw: object) -> dict:
    """Normalize rule-induced friction metadata to bounded atoms; prose and secret-shaped values are invalid."""
    if not isinstance(raw, dict):
        raise ValueError("invalid-friction-attribution")
    friction = raw.get("frictionType", raw.get("friction_type"))
    if friction not in RULE_INDUCED_FRICTION_TYPES:
        raise ValueError("invalid-friction-type")
    rule_id = _safe_atom(raw.get("ruleId", raw.get("rule")), "rule-id")
    revision = raw.get("ruleRevision", raw.get("revision"))
    if type(revision) is not int or not 0 <= revision <= 999999:
        raise ValueError("invalid-rule-revision")
    tier_raw = raw.get("ruleTier", raw.get("tier"))
    if not isinstance(tier_raw, str) or tier_raw.strip() != tier_raw:
        raise ValueError("invalid-rule-tier")
    tier = tier_raw.upper()
    if tier not in RULE_TIERS:
        raise ValueError("invalid-rule-tier")
    count = raw.get("count", 1)
    if type(count) is not int or not 1 <= count <= 100000:
        raise ValueError("invalid-friction-count")
    clean = {
        "frictionType": friction,
        "ruleId": rule_id,
        "ruleRevision": revision,
        "ruleTier": tier,
        "count": count,
    }
    evidence_hash = raw.get("evidenceHash")
    if evidence_hash is not None:
        clean["evidenceHash"] = _safe_atom(evidence_hash, "evidence-hash")
    return clean


def friction_attribution_from_metrics(metrics: object) -> dict | None:
    if not isinstance(metrics, dict) or ("frictionType" not in metrics and "friction_type" not in metrics):
        return None
    return normalize_friction_attribution(metrics)


def classify_target_zone(target_id: object, kind: object = None) -> str:
    """Classify a candidate target into the strict mutation zones used by CAS trials."""
    target = str(target_id or "").strip()
    kind_text = str(kind or "").strip().lower()
    if not target or not _SAFE_ATOM_RE.fullmatch(target):
        return "invalid"
    lower = target.lower()
    if kind_text in ("fixed_core", "fixed-core", "fixedcore") or any(lower.startswith(p) for p in FIXED_CORE_TARGET_PREFIXES):
        return "fixed_core"
    if kind_text == "fluid_parameter" and any(lower.startswith(p) for p in FLUID_STRATEGY_TARGET_PREFIXES):
        return "fluid_strategy"
    return "advisory"


def attribute_friction_signals(
    rows: object,
    *,
    match: dict | None = None,
    arm: str = "observed",
    signal_id: str = "correction_pattern",
) -> list[dict]:
    """Aggregate rule-attributed friction rows into normal seven-signal events without copying raw input keys."""
    if arm not in VALID_ARMS:
        raise ValueError("unsupported-signal-arm")
    if signal_id not in SEVEN_SIGNALS:
        raise ValueError("unsupported-signal-id")
    aggregated = {}
    order = []
    for raw in list(rows or []):
        attr = normalize_friction_attribution(raw)
        key = (attr["frictionType"], attr["ruleId"], attr["ruleRevision"], attr["ruleTier"])
        if key not in aggregated:
            aggregated[key] = dict(attr)
            order.append(key)
            continue
        total = aggregated[key]["count"] + attr["count"]
        if total > 100000:
            raise ValueError("invalid-friction-count")
        aggregated[key]["count"] = total
    events = []
    base_match = dict(match or {})
    for key in order:
        attr = aggregated[key]
        ev_match = dict(base_match)
        if not ev_match.get("matchId"):
            ev_match["matchId"] = "friction-" + _sha16(attr)
        metrics = dict(attr)
        metrics["attributionHash"] = _sha16(attr)
        events.append(validate({
            "schemaVersion": SIGNAL_SCHEMA,
            "signalId": signal_id,
            "arm": arm,
            "match": ev_match,
            "metrics": metrics,
        }))
    return events


def friction_attribution_summary(signal_events: object) -> list[dict]:
    """Summarize validated friction attribution already present on signal events."""
    rows = {}
    order = []
    for raw in list(signal_events or []):
        try:
            ev = validate(raw)
        except (ValueError, TypeError):
            continue
        attr = ev.get("attribution")
        if not attr:
            continue
        key = (attr["frictionType"], attr["ruleId"], attr["ruleRevision"], attr["ruleTier"])
        if key not in rows:
            rows[key] = dict(attr)
            rows[key]["count"] = 0
            rows[key]["evidenceIds"] = []
            order.append(key)
        rows[key]["count"] = min(100000, rows[key]["count"] + int(attr.get("count") or 1))
        if ev.get("eventId") and ev["eventId"] not in rows[key]["evidenceIds"]:
            rows[key]["evidenceIds"].append(ev["eventId"])
            rows[key]["evidenceIds"] = rows[key]["evidenceIds"][-5:]
    return [rows[key] for key in order]


def sanitize_metrics(metrics: object) -> dict:
    """Keep only allowlisted scalar/compact-list metric entries; strip secrets or raw prompt keys."""
    if metrics is None:
        return {}
    if not isinstance(metrics, dict):
        raise ValueError("invalid-signal-metrics")
    clean = {}
    for key, val in metrics.items():
        if not isinstance(key, str) or not key.strip() or _FORBIDDEN_KEY_RE.search(key):
            continue
        if isinstance(val, (bool, int, float)):
            clean[key] = val
        elif isinstance(val, str):
            clean[key] = _REDACT_VALUE_RE.sub("[REDACTED]", val)[:160]
        elif isinstance(val, list) and len(val) <= 16:
            safe_list = []
            for item in val:
                if isinstance(item, (bool, int, float)):
                    safe_list.append(item)
                elif isinstance(item, str):
                    safe_list.append(_REDACT_VALUE_RE.sub("[REDACTED]", item)[:80])
            clean[key] = safe_list
    return clean


def _normalize_match(match: object) -> dict:
    if not isinstance(match, dict):
        raise ValueError("invalid-signal-match")
    mid = str(match.get("matchId") or "").strip()
    if not mid:
        raise ValueError("missing-match-id")
    host = str(match.get("host") or "shared").strip().lower()
    if host not in ("codex", "agy", "shared"):
        host = "shared"
    return {
        "matchId": mid[:64],
        "host": host,
        "taskClass": str(match.get("taskClass") or "orch")[:48],
        "workloadHash": str(match.get("workloadHash") or "default")[:32],
        "policyHash": str(match.get("policyHash") or "swe21-max-free")[:32],
        "resourceState": str(match.get("resourceState") or "ready")[:32],
        "expectedReceiptsHash": str(match.get("expectedReceiptsHash") or "none")[:32],
    }


def validate(raw: object) -> dict:
    """Validate and normalize one seven-signal event; never admits secret or unkeyed shapes."""
    if not isinstance(raw, dict):
        raise ValueError("signal-must-be-dict")
    schema = raw.get("schemaVersion", SIGNAL_SCHEMA)
    if schema != SIGNAL_SCHEMA:
        raise ValueError("unsupported-signal-schema")
    sig_id = raw.get("signalId")
    if sig_id not in SEVEN_SIGNALS:
        raise ValueError("unsupported-signal-id")
    arm = raw.get("arm", "observed")
    if arm not in VALID_ARMS:
        raise ValueError("unsupported-signal-arm")
    match = _normalize_match(raw.get("match"))
    metrics = sanitize_metrics(raw.get("metrics"))
    ts = str(raw.get("ts") or utc().isoformat())
    eid = str(raw.get("eventId") or "").strip() or _sha16(
        {"signalId": sig_id, "arm": arm, "match": match, "metrics": metrics}
    )
    clean = {
        "schemaVersion": SIGNAL_SCHEMA,
        "eventId": eid[:64],
        "signalId": sig_id,
        "arm": arm,
        "ts": ts,
        "match": match,
        "metrics": metrics,
    }
    attribution = friction_attribution_from_metrics(metrics)
    if attribution is not None:
        clean["attribution"] = attribution
    return clean


def _read_jsonl_tail(path: Path, limit: int = 200) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]:
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                rows.append(obj)
        except ValueError:
            pass
    return rows


def _latest_audit(root: Path, audit_report: dict | None = None) -> dict:
    if isinstance(audit_report, dict):
        return audit_report
    orch_dir = root / "data/agent-handoff/orch-stabilize-20261127"
    for name in ("after_efficiency_3d_12f.json", "baseline_efficiency_3d_12f.json"):
        cand = read_json(orch_dir / name, None)
        if isinstance(cand, dict) and cand.get("totals"):
            return cand
    return {}


def _pack_stale(root: Path) -> bool:
    try:
        import build_codex_context_pack as pack_mod
        codex_skills = Path.home() / ".codex/skills"
        skills_dir = codex_skills if codex_skills.is_dir() else (root / ".agents/skills")
        pack_path = root / str(getattr(pack_mod, "DEFAULT_OUT", "data/agent-handoff/toolopt1101-context-pack/CONTEXT_PACK.md"))
        res = pack_mod.startup_digest(root, skills_dir, pack_path, max_files=1024, max_bytes=16777216)
        check = (res.get("check") if isinstance(res, dict) else None) or ((res.get("digest") or {}).get("check") if isinstance(res, dict) else None)
        return str(check or "").upper() != "FRESH"
    except Exception:
        return True


def _file_sha256(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _resolve_artifact_path(root: Path, raw: object) -> Path | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    p = Path(raw.strip())
    return p if p.is_absolute() else (root / p)


def _canon_claim_path(raw: object) -> str:
    return str(raw or "").strip().replace("\\", "/").lstrip("./").rstrip("/").lower()


def _claim_paths_overlap(a: str, b: str) -> bool:
    return bool(a and b and (a == b or a.startswith(b + "/") or b.startswith(a + "/")))


def _handoff_overlap_duplicates(claims: object) -> int:
    if not isinstance(claims, list):
        return 0
    worker_paths = []
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        worker = str(claim.get("worker") or claim.get("id") or "").strip()
        paths = sorted({_canon_claim_path(p) for p in (claim.get("paths") or []) if _canon_claim_path(p)})
        if worker and paths:
            worker_paths.append((worker, paths))
    if len(worker_paths) < 2:
        return 0
    overlaps = 0
    counted_workers: set[str] = set()
    for i, (w_i, p_i) in enumerate(worker_paths):
        for w_j, p_j in worker_paths[i + 1:]:
            if w_i == w_j:
                continue
            if any(_claim_paths_overlap(a, b) for a in p_i for b in p_j):
                if w_j not in counted_workers:
                    counted_workers.add(w_j)
                    overlaps += 1
    return overlaps


def _native_acceptance_valid(result_doc: object) -> bool:
    if not isinstance(result_doc, dict):
        return False
    if str(result_doc.get("status") or "").upper() not in ("DONE", "PASS"):
        return False
    acceptance = result_doc.get("acceptance")
    if not isinstance(acceptance, list) or not acceptance:
        return False
    for row in acceptance:
        if not isinstance(row, dict):
            return False
        verdict = str(row.get("result") or row.get("status") or row.get("verdict") or "").upper()
        if verdict != "PASS" or not str(row.get("evidence") or "").strip():
            return False
    return True


def _rate(num: int, den: int) -> float:
    return round(num / den, 4) if den > 0 else 0.0


def _collect_fleet_and_rework(root: Path, fleet_paths: list[Path] | None = None) -> tuple[dict, dict]:
    if fleet_paths is None:
        df_dir = root / "data/agent-handoff/devin-fleet"
        if df_dir.is_dir():
            candidates = sorted(
                df_dir.glob("*.fleet-progress.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:10]
        else:
            candidates = []
        fleet_paths = candidates
    else:
        fleet_paths = [Path(p) for p in fleet_paths]

    manifest_pairs: list[tuple[str, str]] = []
    receipt_tuples: list[tuple[str, ...]] = []
    d_req = d_launched = d_collected = d_term = d_acc = 0
    s_att = s_collected = s_conc = s_acc = s_hold = 0
    rl = unconf = miss_dispatch = miss_accept = 0
    failover_ms = sol_worker_ms = sol_verify_ms = rework_receipts = miss_rework = 0
    seen_rework_dirs: set[str] = set()

    for p in fleet_paths:
        if not p.is_file():
            continue
        m_sha = _file_sha256(p)
        manifest_pairs.append((p.name, m_sha))
        doc = read_json(p, {})
        if not isinstance(doc, dict):
            continue
        entries: list[tuple[str, dict, bool]] = []
        if isinstance(doc.get("jobs"), dict):
            for name, row in doc["jobs"].items():
                if isinstance(row, dict):
                    entries.append((str(name), row, False))
        elif isinstance(doc.get("workers"), list):
            for idx, row in enumerate(doc["workers"]):
                if isinstance(row, dict):
                    entries.append((str(row.get("id") or row.get("name") or idx), row, True))

        for name, row, is_legacy in entries:
            job_inst_id = hashlib.sha256(f"{m_sha}:{name}".encode("utf-8")).hexdigest()[:16]
            sol_fb = row.get("solFallback") if isinstance(row.get("solFallback"), dict) else None
            is_sol = (str(row.get("executor") or "") == "sol62_fallback") or sol_fb is not None
            stage = str(row.get("stage") or "").upper()
            st = str(row.get("state") or row.get("status") or "").upper()
            reason = str(row.get("reason") or row.get("holdReason") or "").lower()
            if "rate_limit" in reason or st == "RATE_LIMITED":
                rl += 1

            if is_sol:
                art_dir = _resolve_artifact_path(root, (sol_fb or {}).get("artifactDir"))
                handoff_p = (art_dir / "handoff.json") if art_dir else None
                res_p = (art_dir / "result.json") if art_dir else None
                ver_p = (art_dir / "verify-sol2.json") if art_dir else None
                has_handoff = bool(handoff_p and handoff_p.is_file())
                has_res = bool(res_p and res_p.is_file())
                has_ver = bool(ver_p and ver_p.is_file())
                if has_handoff or has_res:
                    s_att += 1
                else:
                    miss_dispatch += 1
                if has_handoff:
                    receipt_tuples.append((job_inst_id, "handoff.json", _file_sha256(handoff_p)))
                if has_res:
                    s_collected += 1
                    receipt_tuples.append((job_inst_id, "result.json", _file_sha256(res_p)))
                if has_ver:
                    receipt_tuples.append((job_inst_id, "verify-sol2.json", _file_sha256(ver_p)))
                ver_doc = read_json(ver_p, {}) if has_ver else {}
                res_doc = read_json(res_p, {}) if has_res else {}
                if stage in ("PASS", "FAIL"):
                    s_conc += 1
                if stage == "SOL_DELIVERY_HOLD":
                    s_hold += 1
                sol_ok = (
                    (has_handoff or has_res)
                    and stage == "PASS"
                    and isinstance(ver_doc, dict)
                    and ver_doc.get("ok") is True
                    and str(ver_doc.get("verdict") or "").upper() == "PASS"
                    and ver_doc.get("independentSession") is True
                    and bool(ver_doc.get("evidence"))
                )
                if sol_ok:
                    s_acc += 1
                elif has_res:
                    unconf += 1
                if stage == "PASS" and not sol_ok:
                    miss_accept += 1

                if (row.get("continuityHandoffId") or has_handoff) and art_dir is not None:
                    dir_key = str(art_dir.resolve())
                    if dir_key not in seen_rework_dirs:
                        seen_rework_dirs.add(dir_key)
                        rework_receipts += 1
                        if isinstance(res_doc, dict) and has_res:
                            failover_ms += int(round(1000.0 * float(res_doc.get("failoverLatencySec") or 0.0)))
                            sol_worker_ms += int(round(1000.0 * float(res_doc.get("durationSec") or 0.0)))
                        else:
                            miss_rework += 1
                        if isinstance(ver_doc, dict) and has_ver:
                            sol_verify_ms += int(round(1000.0 * float(ver_doc.get("durationSec") or 0.0)))
                        else:
                            miss_rework += 1
                continue

            # Native Devin (v1 or legacy)
            d_req += 1
            run_id = str(row.get("run_id") or "").strip()
            res_p = (root / "data/agent-handoff/devin-sub" / run_id / "result.json") if run_id else None
            has_res = bool(res_p and res_p.is_file())
            if is_legacy:
                launched = bool(run_id or row.get("delegated"))
            else:
                devin_dir = str(row.get("devin_run_dir") or "").strip()
                launched = bool(run_id and (row.get("registrationStartedAt") or devin_dir or has_res))
            if launched:
                d_launched += 1
            if run_id and has_res:
                receipt_tuples.append(("native", run_id, _file_sha256(res_p)))
            elif row.get("registrationStartedAt"):
                miss_dispatch += 1
            if has_res:
                d_collected += 1
            if st in ("DONE", "FAILED", "NEEDS_CONFIRM") or (is_legacy and row.get("terminal")):
                d_term += 1
            res_doc = read_json(res_p, {}) if has_res else {}
            expected_sha = str(row.get("resultSha256") or "").lower()
            canon_sha = hashlib.sha256(
                json.dumps(res_doc, sort_keys=True, ensure_ascii=True).encode("utf-8")
            ).hexdigest().lower() if has_res and isinstance(res_doc, dict) else ""
            sha_ok = (not expected_sha) or (has_res and expected_sha in (_file_sha256(res_p).lower(), canon_sha))
            native_ok = (
                (stage == "PASS" and has_res and sha_ok and _native_acceptance_valid(res_doc))
                if not is_legacy
                else bool(row.get("accepted"))
            )
            if native_ok:
                d_acc += 1
            elif has_res or st == "DONE":
                unconf += 1
            if stage == "PASS" and not native_ok:
                miss_accept += 1

    receipt_tuples.sort()
    cohort_hash = (
        hashlib.sha256(json.dumps(receipt_tuples, separators=(",", ":")).encode("utf-8")).hexdigest()[:32]
        if receipt_tuples
        else ""
    )
    manifest_pairs.sort()
    manifest_hash = (
        hashlib.sha256(json.dumps(manifest_pairs, separators=(",", ":")).encode("utf-8")).hexdigest()[:32]
        if manifest_pairs
        else ""
    )
    total_launched = d_launched + s_att
    total_acc = d_acc + s_acc
    fleet_doc = {
        "requested": d_req + s_att,
        "launched": total_launched,
        "terminal": d_term + s_conc,
        "returned": d_collected + s_collected,
        "accepted": total_acc,
        "rateLimited": rl,
        "unconfirmed": unconf,
        "fleets": len(manifest_pairs),
        "devinRequested": d_req,
        "devinLaunched": d_launched,
        "devinCollected": d_collected,
        "devinTerminal": d_term,
        "devinAccepted": d_acc,
        "solAttempts": s_att,
        "solCollected": s_collected,
        "solConclusive": s_conc,
        "solAccepted": s_acc,
        "solDeliveryHold": s_hold,
        "acceptedRateLaunched": _rate(total_acc, total_launched),
        "devinAcceptedRateLaunched": _rate(d_acc, d_launched),
        "devinAcceptedRateTerminal": _rate(d_acc, d_term),
        "solAcceptedRateAttempts": _rate(s_acc, s_att),
        "solAcceptedRateConclusive": _rate(s_acc, s_conc),
        "missingDispatchReceipts": miss_dispatch,
        "missingAcceptanceReceipts": miss_accept,
        "receiptItemCount": len(receipt_tuples),
        "receiptCohortHash": cohort_hash or "no_receipts",
        "fleetManifestHash": manifest_hash or "no_manifests",
        "receiptStatus": "ok" if receipt_tuples else "no_receipts",
    }
    rework_doc = {
        "failoverMs": failover_ms,
        "solWorkerMs": sol_worker_ms,
        "solVerifyMs": sol_verify_ms,
        "reworkMs": failover_ms + sol_worker_ms + sol_verify_ms,
        "reworkReceipts": rework_receipts,
        "missingReworkReceipts": miss_rework,
    }
    return fleet_doc, rework_doc


def _fleet_metrics(root: Path, fleet_paths: list[Path] | None = None) -> dict:
    fleet_doc, _ = _collect_fleet_and_rework(root, fleet_paths=fleet_paths)
    return fleet_doc


def collect_seven_signals(
    root: Path,
    output: Path | None = None,
    *,
    match_id: str | None = None,
    arm: str = "treatment",
    host: str = "shared",
    workload_hash: str | None = None,
    audit_report: dict | None = None,
    fleet_paths: list[Path] | None = None,
) -> list[dict]:
    """Extract normalized seven-signal telemetry from sanitized local receipts and audits."""
    root = Path(root).resolve()
    out = Path(output).resolve() if output else bounded(root, "var/selfimprove")
    audit = _latest_audit(root, audit_report)
    totals = audit.get("totals") or {}
    waste = audit.get("tokenWaste") or {}
    wb = audit.get("waitBreakdown") or {}
    roi = audit.get("offloadRoi") or {}

    fleet_doc, rework_doc = _collect_fleet_and_rework(root, fleet_paths=fleet_paths)
    base_match = {
        "matchId": match_id or f"live-{utc().strftime('%Y%m%d%H%M')}",
        "host": host,
        "taskClass": "orch",
        "workloadHash": workload_hash or _sha16({"cmd": totals.get("commands", 0), "tok": totals.get("sessionTokens", 0), "manifests": fleet_doc.get("fleetManifestHash")}),
        "policyHash": "swe21-max-free",
        "resourceState": "ready",
        "expectedReceiptsHash": fleet_doc["receiptCohortHash"],
    }

    stop_rows = _read_jsonl_tail(out / "stop-receipts.jsonl", limit=64)
    stop_ok = any(r.get("corruptArtifacts", 1) == 0 and not r.get("partial") for r in stop_rows)
    coord = read_json(root / "var/central-coord/state.json", {})
    raw_claims = coord.get("claims") or [] if isinstance(coord, dict) else []
    claims = len(raw_claims)
    dup_work = _handoff_overlap_duplicates(raw_claims)
    vqueue = len(coord.get("verifyQueue") or []) if isinstance(coord, dict) else 0
    toggles_path = out / "toggles.json"
    tog_bytes = toggles_path.stat().st_size if toggles_path.is_file() else 0
    arch_rows = _read_jsonl_tail(out / "baselines/archive/receipts.jsonl", limit=16)

    rule_rows = load_rule_events(out) if (out / "events.jsonl").is_file() else []
    by_type = {}
    for row in rule_rows[-500:]:
        tid = str(row.get("type_id") or "UNCLASSIFIED")
        by_type[tid] = by_type.get(tid, 0) + 1
    top_kind = max(by_type, key=by_type.get) if by_type else "NONE"

    jroot = root / "data/agent-handoff/codex-autonomy"
    verified_closed = 0
    if jroot.is_dir():
        for jdir in sorted(jroot.iterdir(), key=lambda p: p.name, reverse=True)[:32]:
            jdoc = read_json(jdir / "journal.json", {})
            if isinstance(jdoc, dict) and jdoc.get("result") == "verified":
                verified_closed += 1

    serial = (wb.get("serial") or {}).get("calls", 0)
    batch = (wb.get("batch") or {}).get("calls", 0)
    repolls = (wb.get("serial") or {}).get("repollCalls", 0)

    specs = (
        ("task_outcome", {
            "admitted": max(1, len(stop_rows)),
            "terminal": len(stop_rows),
            "outcome": "PASS" if stop_ok else "WARN",
            "receiptBacked": bool(stop_ok),
            "commandSuccessRate": float(roi.get("commandSuccessRate") or 0.0),
        }),
        ("devin_lifecycle", fleet_doc),
        ("tool_skill_roi", {
            "measuredTokens": int(totals.get("sessionTokens") or 0),
            "commands": int(totals.get("commands") or 0),
            "serialWaits": int(serial),
            "batchWaits": int(batch),
            "repollCalls": int(repolls),
            "rereadBytes": int(waste.get("docRereadBytes") or 0),
            "estWastedTokens": int(waste.get("estWastedTokens") or 0),
        }),
        ("correction_pattern", {
            "topTypeHash": _sha16(top_kind),
            "topTypeCount": int(by_type.get(top_kind, 0)),
            "totalIncidents": sum(by_type.values()),
            "repeatRuns": int(totals.get("repeatRuns") or 0),
            "encodingErrors": int(totals.get("encodingErrors") or 0),
        }),
        ("context_regression", {
            "stalePack": _pack_stale(root),
            "policyMatch": (root / "data/agent-handoff/LIVE_STATE.md").is_file(),
            "agentsRereads": int(waste.get("agentsMdReads") or 0),
            "skillRereads": int(waste.get("skillMdReads") or 0),
            "rereadBytes": int(waste.get("docRereadBytes") or 0),
        }),
        ("handoff_synergy", {
            "activeClaims": claims,
            "verifyQueue": vqueue,
            "duplicateWork": dup_work,
            "reworkMs": rework_doc["reworkMs"],
            "failoverMs": rework_doc["failoverMs"],
            "solWorkerMs": rework_doc["solWorkerMs"],
            "solVerifyMs": rework_doc["solVerifyMs"],
            "reworkReceipts": rework_doc["reworkReceipts"],
            "missingReworkReceipts": rework_doc["missingReworkReceipts"],
            "delegationRatio": float(roi.get("delegationRatioObserved") or 0.0),
        }),
        ("patch_effect", {
            "verifiedClosed": verified_closed,
            "togglesBytes": tog_bytes,
            "togglesUnderCap": (0 < tog_bytes < 65536) if tog_bytes else True,
            "archiveReceipts": len(arch_rows),
            "reverted": False,
        }),
    )
    return [
        validate({"schemaVersion": SIGNAL_SCHEMA, "signalId": sid, "arm": arm, "match": base_match, "metrics": metrics})
        for sid, metrics in specs
    ]


def emit_matched_pair(
    root: Path,
    output: Path,
    *,
    baseline_audit: dict,
    candidate_audit: dict,
    match_id: str = "audit-3d-12f",
    host: str = "codex",
) -> list[dict]:
    """Emit paired control vs treatment events across all seven signals from two audit snapshots."""
    shared_wl = _sha16({"matchId": match_id, "host": host, "window": "matched-audit"})
    ctrl = collect_seven_signals(
        root, output, match_id=match_id, arm="control", host=host, workload_hash=shared_wl, audit_report=baseline_audit
    )
    treat = collect_seven_signals(
        root, output, match_id=match_id, arm="treatment", host=host, workload_hash=shared_wl, audit_report=candidate_audit
    )
    return ctrl + treat


def propose_candidates_from_signals(signal_events: list[dict]) -> list[dict]:
    """Build bounded, review-gated candidate proposals from accumulated seven-signal observations."""
    if not signal_events:
        return []
    by_sig = {}
    match_ids = []
    for raw in signal_events:
        try:
            ev = validate(raw)
        except ValueError:
            continue
        by_sig.setdefault(ev["signalId"], []).append(ev)
        mid = ev["match"]["matchId"]
        if mid not in match_ids:
            match_ids.append(mid)

    candidates = []
    friction_rows = friction_attribution_summary(signal_events)
    roi_evs = by_sig.get("tool_skill_roi") or []
    if roi_evs:
        latest_roi = roi_evs[-1]["metrics"]
        if int(latest_roi.get("rereadBytes") or 0) > 100000 or int(latest_roi.get("repollCalls") or 0) > 20:
            candidates.append({
                "targetId": "fluid.batch_and_compact",
                "kind": "fluid_parameter",
                "beforeRevision": 1,
                "proposal": {
                    "briefProfile": "compact",
                    "readyBatchLimit": 10,
                    "contextWeights": {"fixed": 35, "fluid": 45, "exp": 20},
                },
                "evidenceIds": [e["eventId"] for e in roi_evs][-5:] or [roi_evs[-1]["eventId"]],
                "sessionIds": match_ids[-4:] or ["live"],
                "controlHash": _sha16(roi_evs[0]["metrics"]),
                "canaryHash": _sha16(latest_roi),
                "explicitCorrection": False,
                "score": 2.0,
            })
            relevant_friction = [row for row in friction_rows if row["frictionType"] in ("duplicate_verify", "reread_bloat", "false_stall")]
            if relevant_friction:
                candidates[-1]["frictionAttribution"] = relevant_friction[:5]

    corr_evs = by_sig.get("correction_pattern") or []
    if corr_evs and int(corr_evs[-1]["metrics"].get("repeatRuns") or 0) > 5:
        candidates.append({
            "targetId": "note.repeat_correction_pattern",
            "kind": "shared_memory_note",
            "beforeRevision": 1,
            "proposal": {"note": "Repeated command friction detected; prefer cached tool pick and batched verification."},
            "evidenceIds": [e["eventId"] for e in corr_evs][-5:],
            "sessionIds": match_ids[-4:] or ["live"],
            "controlHash": _sha16(corr_evs[0]["metrics"]),
            "canaryHash": _sha16(corr_evs[-1]["metrics"]),
            "explicitCorrection": True,
            "score": 1.5,
        })
        if friction_rows:
            candidates[-1]["frictionAttribution"] = friction_rows[:5]
    return candidates


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_col = sub.add_parser("collect", help="Collect sanitized seven-signal telemetry JSON")
    p_col.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    p_col.add_argument("--output", default=None)
    p_col.add_argument("--arm", default="treatment", choices=VALID_ARMS)
    p_col.add_argument("--host", default="shared", choices=("codex", "agy", "shared"))
    p_col.add_argument("--audit", default=None)
    p_col.add_argument("--match-id", default=None)
    p_col.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    out = Path(args.output).resolve() if args.output else bounded(root, "var/selfimprove")
    audit_doc = read_json(Path(args.audit), None) if args.audit else None
    rows = collect_seven_signals(root, out, match_id=args.match_id, arm=args.arm, host=args.host, audit_report=audit_doc)
    print(json.dumps({"schemaVersion": SIGNAL_SCHEMA, "count": len(rows), "signals": rows}, ensure_ascii=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
