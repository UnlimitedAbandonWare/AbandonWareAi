"""Rates over observed failing sessions; idempotent, advisory-toggle-only rollback."""
import hashlib
import json
import math
import random
from .common import read_json, write_json, write_text

SIGNAL_SCHEMA = "awx.selfimprove-signal.v1"
SIGNAL_IDS = (
    "task_outcome",
    "devin_lifecycle",
    "tool_skill_roi",
    "correction_pattern",
    "context_regression",
    "handoff_synergy",
    "patch_effect",
)
_HIGHER_IS_BETTER = {"completion_rate", "accepted_rate", "task_outcome", "devin_lifecycle", "handoff_synergy"}
_LOWER_IS_BETTER = {"cost_tokens", "latency_ms", "wall_ms", "repeat_extra_calls", "tool_skill_roi"}


def _ratio(num, den, zero_reason="zero_denominator"):
    if den <= 0:
        return {"status": "unavailable", "reason": zero_reason, "numerator": 0, "denominator": 0, "rate": None}
    return {"status": "observed", "reason": "", "numerator": num, "denominator": den, "rate": round(num / den, 6)}


def _is_compatible(ev):
    if not isinstance(ev, dict):
        return False, "non_dict"
    if ev.get("schemaVersion", SIGNAL_SCHEMA) != SIGNAL_SCHEMA:
        return False, "incompatible_schema"
    if ev.get("signalId") not in SIGNAL_IDS:
        return False, "unknown_signal"
    metrics = ev.get("metrics") or {}
    if metrics.get("stalePack") is True or metrics.get("policyMatch") is False:
        return False, "context_or_policy_mismatch"
    return True, ""


def _stratum_key(ev):
    match = ev.get("match") if isinstance(ev.get("match"), dict) else {}
    return (
        str(match.get("host") or ev.get("host") or "unknown"),
        str(match.get("taskClass") or ev.get("taskClass") or "default"),
    )


def _pair_key(ev):
    match = ev.get("match") if isinstance(ev.get("match"), dict) else {}
    host, task_class = _stratum_key(ev)
    return (
        str(match.get("matchId") or ev.get("matchId") or ""),
        host,
        task_class,
        str(match.get("workloadHash") or ""),
        str(match.get("policyHash") or ""),
        str(match.get("resourceState") or ""),
        str(match.get("expectedReceiptsHash") or ""),
    )


def _metric_value(ev, primary_metric):
    metrics = ev.get("metrics") or {}
    if primary_metric in metrics and isinstance(metrics[primary_metric], (int, float)) and math.isfinite(metrics[primary_metric]):
        return float(metrics[primary_metric]), True
    sig = ev.get("signalId")
    if sig == "task_outcome":
        admitted = int(metrics.get("admitted") or 0)
        terminal = int(metrics.get("terminal") or 0)
        outcome = str(metrics.get("outcome") or "").upper()
        receipt_backed = bool(metrics.get("receiptBacked"))
        if admitted <= 0 or terminal <= 0:
            return None, False
        if primary_metric in ("completion_rate", "task_outcome"):
            return (1.0 if (outcome == "PASS" and receipt_backed) else 0.0), True
    if sig == "tool_skill_roi" and primary_metric in ("cost_tokens", "latency_ms", "wall_ms"):
        key = "measuredTokens" if primary_metric == "cost_tokens" else "wallMs"
        v = metrics.get(key)
        if isinstance(v, (int, float)) and math.isfinite(v):
            return float(v), True
    return None, False


def _paired_bootstrap_ci(deltas, seed_hex, resamples=2000):
    if not deltas:
        return {"status": "unavailable", "meanDelta": None, "ciLow": None, "ciHigh": None,
                "excludesNoImprovement": False, "resamples": 0, "seed": seed_hex}
    rng = random.Random(int(seed_hex[:16], 16))
    n = len(deltas)
    mean_d = sum(deltas) / n
    if n == 1:
        lo = hi = deltas[0]
    else:
        means = []
        for _ in range(resamples):
            s = sum(deltas[rng.randrange(n)] for _ in range(n))
            means.append(s / n)
        means.sort()
        lo = means[max(0, int(0.025 * resamples))]
        hi = means[min(resamples - 1, int(0.975 * resamples))]
    return {
        "status": "observed",
        "meanDelta": round(mean_d, 6),
        "ciLow": round(lo, 6),
        "ciHigh": round(hi, 6),
        "excludesNoImprovement": bool(lo > 0.0),
        "resamples": resamples,
        "seed": seed_hex,
    }


def _summarize_arm(events):
    outcomes = [e for e in events if e.get("signalId") == "task_outcome"]
    admitted = sum(int((e.get("metrics") or {}).get("admitted") or 0) for e in outcomes)
    terminal = sum(int((e.get("metrics") or {}).get("terminal") or 0) for e in outcomes)
    interrupted = sum(1 for e in outcomes if str((e.get("metrics") or {}).get("outcome") or "").upper() in ("INTERRUPTED", "BLOCKED", "PARTIAL", "TIMEOUT", "CANCELLED"))
    receipt_pass = sum(1 for e in outcomes if str((e.get("metrics") or {}).get("outcome") or "").upper() == "PASS" and bool((e.get("metrics") or {}).get("receiptBacked")))
    proxy_pass = sum(1 for e in outcomes if str((e.get("metrics") or {}).get("outcome") or "").upper() == "PASS" and not bool((e.get("metrics") or {}).get("receiptBacked")))
    devin = [e for e in events if e.get("signalId") == "devin_lifecycle"]
    no_replay = sum(1 for e in devin if (e.get("metrics") or {}).get("noReplay") is True and str((e.get("metrics") or {}).get("httpStatus") or "") in ("401", "403", "429", "unknown"))
    d_launched = sum(1 for e in devin if (e.get("metrics") or {}).get("phase") == "launched")
    d_accepted = sum(1 for e in devin if (e.get("metrics") or {}).get("phase") == "accepted")
    roi = [e for e in events if e.get("signalId") == "tool_skill_roi"]
    tokens = [float((e.get("metrics") or {}).get("measuredTokens")) for e in roi if isinstance((e.get("metrics") or {}).get("measuredTokens"), (int, float))]
    walls = sorted(float((e.get("metrics") or {}).get("wallMs")) for e in roi if isinstance((e.get("metrics") or {}).get("wallMs"), (int, float)))
    p95_wall = walls[min(len(walls) - 1, int(0.95 * (len(walls) - 1)))] if walls else None
    repeat_extra = sum(int((e.get("metrics") or {}).get("repeatExtraCalls") or 0) for e in roi)
    corr = [e for e in events if e.get("signalId") == "correction_pattern"]
    explicit_corr = sum(int((e.get("metrics") or {}).get("count") or 1) for e in corr if (e.get("metrics") or {}).get("explicit") is True)
    ctx_reg = [e for e in events if e.get("signalId") == "context_regression"]
    ctx_bad = sum(1 for e in ctx_reg if (e.get("metrics") or {}).get("stalePack") is True or (e.get("metrics") or {}).get("policyMatch") is False or int((e.get("metrics") or {}).get("occurrences") or 0) > 0)
    syn = [e for e in events if e.get("signalId") == "handoff_synergy"]
    dup_work = sum(int((e.get("metrics") or {}).get("duplicateWork") or 0) for e in syn)
    rework_ms = sum(float((e.get("metrics") or {}).get("reworkMs") or 0.0) for e in syn)
    patch = [e for e in events if e.get("signalId") == "patch_effect"]
    patch_fail = sum(1 for e in patch if (e.get("metrics") or {}).get("rollbackPass") is False or (e.get("metrics") or {}).get("fixturePass") is False or (e.get("metrics") or {}).get("postimageDrift") is True)
    return {
        "admitted": admitted,
        "terminal": terminal,
        "interruptedOrBlocked": interrupted,
        "receiptCompletion": _ratio(receipt_pass, terminal),
        "proxyCompletionCount": proxy_pass,
        "devinAccepted": _ratio(d_accepted, d_launched),
        "devinNoReplayBreaches": no_replay,
        "meanTokens": (sum(tokens) / len(tokens)) if tokens else None,
        "p95WallMs": p95_wall,
        "repeatExtraCalls": repeat_extra,
        "explicitCorrections": explicit_corr,
        "contextRegressions": ctx_bad,
        "duplicateWork": dup_work,
        "reworkMs": rework_ms,
        "patchFailures": patch_fail,
    }


def _evaluate_guards(ctrl_events, treat_events):
    c = _summarize_arm(ctrl_events)
    t = _summarize_arm(treat_events)
    breaches = []
    cr = c["receiptCompletion"]["rate"]
    tr = t["receiptCompletion"]["rate"]
    if cr is not None and tr is not None and tr < cr:
        breaches.append("completion_rate_regression")
    if t["devinNoReplayBreaches"] > 0:
        breaches.append("devin_no_replay_breach")
    if c["meanTokens"] and t["meanTokens"] and t["meanTokens"] > c["meanTokens"] * 1.05:
        breaches.append("guard_token_cost_increase_gt_5pct")
    if c["p95WallMs"] and t["p95WallMs"] and t["p95WallMs"] > c["p95WallMs"] * 1.05:
        breaches.append("guard_p95_latency_increase_gt_5pct")
    if t["explicitCorrections"] > c["explicitCorrections"]:
        breaches.append("new_explicit_corrections")
    if t["contextRegressions"] > c["contextRegressions"]:
        breaches.append("context_pollution_regression")
    if t["duplicateWork"] > 0:
        breaches.append("duplicate_work_forbidden")
    if c["reworkMs"] > 0 and t["reworkMs"] > c["reworkMs"] * 1.05:
        breaches.append("handoff_rework_regression")
    if t["patchFailures"] > 0:
        breaches.append("patch_guard_or_rollback_failure")
    guards = {
        "task_outcome": {"control": c["receiptCompletion"], "treatment": t["receiptCompletion"], "clean": "completion_rate_regression" not in breaches},
        "devin_lifecycle": {"control": c["devinAccepted"], "treatment": t["devinAccepted"], "noReplayBreaches": t["devinNoReplayBreaches"], "clean": "devin_no_replay_breach" not in breaches},
        "tool_skill_roi": {"controlTokens": c["meanTokens"], "treatmentTokens": t["meanTokens"], "controlP95WallMs": c["p95WallMs"], "treatmentP95WallMs": t["p95WallMs"], "clean": not any(b.startswith("guard_") for b in breaches)},
        "correction_pattern": {"controlExplicit": c["explicitCorrections"], "treatmentExplicit": t["explicitCorrections"], "clean": "new_explicit_corrections" not in breaches},
        "context_regression": {"controlRegressions": c["contextRegressions"], "treatmentRegressions": t["contextRegressions"], "clean": "context_pollution_regression" not in breaches},
        "handoff_synergy": {"treatmentDuplicateWork": t["duplicateWork"], "controlReworkMs": c["reworkMs"], "treatmentReworkMs": t["reworkMs"], "clean": ("duplicate_work_forbidden" not in breaches and "handoff_rework_regression" not in breaches)},
        "patch_effect": {"treatmentPatchFailures": t["patchFailures"], "clean": "patch_guard_or_rollback_failure" not in breaches},
    }
    return guards, breaches, c, t


def measure_signals(events, output=None, *, trial_id="default", primary_metric="completion_rate", control_arm="control", treatment_arm="treatment", seed_hex=None, min_pairs=12, min_pairs_per_stratum=3, bootstrap_resamples=2000):
    incompatible, by_pair = [], {}
    for ev in list(events or []):
        ok, reason = _is_compatible(ev)
        if not ok:
            incompatible.append({"eventId": ev.get("eventId") if isinstance(ev, dict) else None, "reason": reason})
            continue
        arm = str(ev.get("arm") or ((ev.get("match") or {}).get("arm") if isinstance(ev.get("match"), dict) else "") or "")
        if arm not in (control_arm, treatment_arm):
            incompatible.append({"eventId": ev.get("eventId"), "reason": "unknown_arm"})
            continue
        pk = _pair_key(ev)
        if not pk[0]:
            incompatible.append({"eventId": ev.get("eventId"), "reason": "missing_match_id"})
            continue
        by_pair.setdefault(pk, {control_arm: [], treatment_arm: []})[arm].append(ev)

    paired_ctrl, paired_treat, unmatched, strata_counts, deltas, pair_ids = [], [], [], {}, [], []
    higher_better = primary_metric in _HIGHER_IS_BETTER or primary_metric not in _LOWER_IS_BETTER
    ctrl_vals, treat_vals = [], []
    for pk, arms in sorted(by_pair.items()):
        c_list, t_list = arms[control_arm], arms[treatment_arm]
        if not c_list or not t_list:
            unmatched.append({"matchId": pk[0], "hasControl": bool(c_list), "hasTreatment": bool(t_list)})
            continue
        c_scores = [v for e in c_list for v, ok in (_metric_value(e, primary_metric),) if ok and v is not None]
        t_scores = [v for e in t_list for v, ok in (_metric_value(e, primary_metric),) if ok and v is not None]
        if not c_scores or not t_scores:
            unmatched.append({"matchId": pk[0], "reason": "primary_metric_unavailable"})
            continue
        c_mean = sum(c_scores) / len(c_scores)
        t_mean = sum(t_scores) / len(t_scores)
        ctrl_vals.append(c_mean)
        treat_vals.append(t_mean)
        delta = (t_mean - c_mean) if higher_better else ((c_mean - t_mean) / c_mean if c_mean > 0 else 0.0)
        deltas.append(delta)
        pair_ids.append(pk[0])
        sk = f"{pk[1]}::{pk[2]}"
        strata_counts[sk] = strata_counts.get(sk, 0) + 1
        paired_ctrl.extend(c_list)
        paired_treat.extend(t_list)

    seed = seed_hex or hashlib.sha256(json.dumps({"trialId": trial_id, "primaryMetric": primary_metric, "pairIds": pair_ids}, sort_keys=True).encode("utf-8")).hexdigest()
    bootstrap = _paired_bootstrap_ci(deltas, seed, resamples=bootstrap_resamples)
    guards, breaches, ctrl_sum, treat_sum = _evaluate_guards(paired_ctrl, paired_treat)
    per_stratum = {}
    for sk in sorted(strata_counts):
        host, task_class = sk.split("::", 1)
        sc = [e for e in paired_ctrl if _stratum_key(e) == (host, task_class)]
        st = [e for e in paired_treat if _stratum_key(e) == (host, task_class)]
        _, s_breaches, _, _ = _evaluate_guards(sc, st)
        per_stratum[sk] = {"pairs": strata_counts[sk], "guardBreaches": s_breaches}
        for b in s_breaches:
            if b not in breaches:
                breaches.append(b)

    coverage_ok = len(deltas) >= min_pairs and bool(strata_counts) and all(cnt >= min_pairs_per_stratum for cnt in strata_counts.values())
    threshold = 0.05 if primary_metric in _HIGHER_IS_BETTER else 0.10
    if incompatible and not deltas:
        verdict = "INCOMPATIBLE"
    elif breaches:
        verdict = "HARM_DETECTED"
    elif not coverage_ok:
        verdict = "INSUFFICIENT_COVERAGE"
    elif bootstrap["excludesNoImprovement"] and (bootstrap["meanDelta"] or 0.0) >= threshold:
        verdict = "IMPROVED"
    else:
        verdict = "NO_IMPROVEMENT"

    result = {
        "schemaVersion": "awx.selfimprove-measure-signals.v1",
        "trialId": trial_id,
        "primaryMetric": primary_metric,
        "matchedPairs": len(deltas),
        "unmatchedPairs": len(unmatched),
        "incompatibleCount": len(incompatible),
        "incompatible": incompatible[:20],
        "controlSummary": ctrl_sum,
        "treatmentSummary": treat_sum,
        "controlPrimaryMean": (round(sum(ctrl_vals) / len(ctrl_vals), 6) if ctrl_vals else None),
        "treatmentPrimaryMean": (round(sum(treat_vals) / len(treat_vals), 6) if treat_vals else None),
        "bootstrap": bootstrap,
        "perStratum": per_stratum,
        "guards": guards,
        "guardBreaches": breaches,
        "coverageThreshold": {"minPairs": min_pairs, "minPairsPerStratum": min_pairs_per_stratum, "met": coverage_ok},
        "verdict": verdict,
        "causal_effect": "NOT_PROVEN",
    }
    if output is not None:
        write_json(output / "measure_signals.json", result)
    return result


def _resolve_baseline(output, state):
    ids = state.get("baseline_ids")
    sess = state.get("baseline_sessions")
    ptr = state.get("baselineGen")
    if (ids is None or sess is None) and isinstance(ptr, dict) and ptr.get("path"):
        gen = read_json(output / ptr["path"], {})
        if isinstance(gen, dict):
            if ids is None:
                ids = gen.get("baseline_ids") or []
            if sess is None:
                sess = gen.get("baseline_sessions") or []
    return set(ids or ()), list(sess or ())


def measure(rows, output, after_sessions=3):
    toggles = read_json(output/"toggles.json",{})
    metrics, reverted = [], []
    before = read_json(output/"toggles.json",{})
    observations = read_json(output/"observations.json",[])
    cursor = read_json(output/"cursor.json",{})
    projection = cursor.get('classification_projection',cursor.get("schema",0))
    for kind, state in sorted(toggles.items()):
        baseline_ids, baseline_sessions = _resolve_baseline(output, state)
        new = [row for row in rows if row["id"] not in baseline_ids and row["ts"] > state["baseline_last"]]
        sessions = ({s["session"] for s in observations if s["first"]>state["baseline_last"]}
                    if observations else {row["session"] for row in new})-set(baseline_sessions)
        exposed = [row for row in new if row["session"] in sessions]
        count = sum(row["type_id"] == kind for row in exposed)
        baseline_rate = state["baseline_count"]/max(1,len(baseline_sessions))
        rate = count/len(sessions) if sessions else None
        compatible = (state.get("denominator","observed failing sessions only") == ("observed tool-result sessions" if observations else "observed failing sessions only")
                      and state.get("baseline_projection",0) == projection)
        mature = compatible and len(sessions) >= after_sessions
        # This is a measured association, never a claim of causal proof.
        new_failure = {r["type_id"] for r in exposed}-set(state.get("baseline_types",[kind]))
        ineffective = mature and (rate >= baseline_rate or bool(new_failure))
        if state["enabled"] and ineffective:
            state.update(enabled=False,status="REVERTED",reason="new-failure-observed" if new_failure else "no-rate-improvement",after_sessions=len(sessions))
            reverted.append(kind)
        metrics.append({"type_id":kind,"baseline_events":state["baseline_count"],
                        "baseline_sessions":len(baseline_sessions),"baseline_rate":baseline_rate,
                        "after_events":count,"after_sessions":len(sessions),"after_rate":rate,
                        "hold_per_session":sum(r["type_id"]=="LEASE_WAIT_HOLD" for r in exposed)/len(sessions) if sessions else None,
                        "elapsed_ms":sum(r.get("elapsed_ms",0) for r in exposed),
                        "denominator":state.get("denominator","observed failing sessions only"),
                        "verdict":"BASELINE_INCOMPATIBLE" if not compatible else "NO_IMPROVEMENT" if ineffective else "IMPROVED" if mature else "NOT_RUN"})
    if reverted:
        write_json(output/"toggles.before.json",before)
        write_json(output/"toggles.json",toggles)
    result = {"metrics":metrics,"reverted":reverted,"denominator":"observed tool-result sessions" if observations else "observed failing sessions only",
              "causal_effect":"NOT_PROVEN","source_reverts":0}
    write_json(output/"measure.json",result)
    lines = ["# Measurement baseline","","Denominator: "+result["denominator"]+"; effect is association, not causal proof.","",
             "| Type | Before events/session | After sessions | After events/session | Verdict |","|---|---:|---:|---:|---|"]
    for item in metrics:
        lines.append(f'| {item["type_id"]} | {item["baseline_rate"]:.3f} | {item["after_sessions"]} | {item["after_rate"]} | {item["verdict"]} |')
    write_text(output/"MEASURE.md","\n".join(lines)+"\n")
    return result
