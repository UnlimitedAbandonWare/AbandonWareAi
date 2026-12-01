"""Rates over observed failing sessions; idempotent, advisory-toggle-only rollback."""
from .common import read_json, write_json, write_text


def measure(rows, output, after_sessions=3):
    toggles = read_json(output/"toggles.json",{})
    metrics, reverted = [], []
    before = read_json(output/"toggles.json",{})
    observations = read_json(output/"observations.json",[])
    cursor = read_json(output/"cursor.json",{})
    projection = cursor.get('classification_projection',cursor.get("schema",0))
    for kind, state in sorted(toggles.items()):
        baseline_ids = set(state["baseline_ids"])
        new = [row for row in rows if row["id"] not in baseline_ids and row["ts"] > state["baseline_last"]]
        sessions = ({s["session"] for s in observations if s["first"]>state["baseline_last"]}
                    if observations else {row["session"] for row in new})-set(state["baseline_sessions"])
        exposed = [row for row in new if row["session"] in sessions]
        count = sum(row["type_id"] == kind for row in exposed)
        baseline_rate = state["baseline_count"]/max(1,len(state["baseline_sessions"]))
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
                        "baseline_sessions":len(state["baseline_sessions"]),"baseline_rate":baseline_rate,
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
