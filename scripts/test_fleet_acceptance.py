"""Contract checks across native registration, fallback, and saved fleet state."""
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devin_fleet_progress as progress
import devin_fleet_rebalancer as reb
import sol62_fallback_executor as sol
from scripts.orch.dyn import hybrid_router


FULL = [f"check {n}" for n in range(9)]


def job(**overrides):
    return dict(dict(worker="w", run_id="run", acceptance=FULL[:8], omittedAcceptance=FULL[8:],
                     fullAcceptance=FULL, access="read-only", stage="REVIEW", started=True), **overrides)


def checks(items):
    return [dict(check=c, result="PASS", evidence="fixture") for c in items]


def outcome(worker, items):
    packet = sol.build_sol62_handoff_packet(worker)
    ver = dict(ok=True, verdict="PASS", independentSession=True, threadId="other",
               checks=checks(items), livePostimages=packet["preimageSha256"])
    return dict(handoff=packet, verification=ver, stage="PASS", ok=True, accepted=True)


def test_handoff_and_projection():
    w = job()
    spec = {"acceptance": FULL[:8]}
    assert sol.build_sol62_handoff_packet(w, plan_worker=spec)["acceptance"] == FULL
    assert sol.build_sol62_handoff_packet(job(fullAcceptance=[], omittedAcceptance=[], nextCheck=FULL[-1]))["acceptance"] == FULL
    partial = outcome(w, FULL[:8])
    for bad in (partial, dict(partial, verification={}), outcome(w, FULL[:8] + [FULL[0]])):
        updated = reb._apply_sol_fallback_to_worker(w, bad, "fixture")
        assert not updated["accepted"] and not updated["released"]
        other = dict(w)
        progress._record_sol_fallback_outcome(other, {"failureClass": "fixture"}, bad, sol, {})
        assert other["stage"] != "PASS" and not other["released"]
    good = reb._apply_sol_fallback_to_worker(w, outcome(w, FULL), "fixture")
    assert good["accepted"] and not reb.router.unregistered_acceptance(good)
    for changed in (dict(run_id="later"), dict(instructionEpoch=2), dict(fullAcceptance=FULL + ["more"])):
        stale = dict(good, **changed)
        assert reb.router.unregistered_acceptance(stale)
        assert not progress.ready({"stage": "READY"}, {"w": "PASS"}, {"w": stale})


def test_exact_receipt_after_independent_coverage(monkeypatch, tmp_path):
    row = dict(run_id="run", state="DONE", started=True, accepted=True, terminal=True, returned=True,
               acceptanceStatus="PASS", sessionId="native")
    result = dict(status="DONE", acceptance=checks(FULL[:8]))
    receipt = dict(row, ok=True, result_json=result)
    fleet = SimpleNamespace(offload=SimpleNamespace(DEVIN_SUB=None), REPO_ROOT=sol.REPO_ROOT,
                            run_devin_sub=lambda *a, **kw: dict(runs=[row], results=[receipt]))
    w = job(fullAcceptance=FULL[:8], omittedAcceptance=[])
    def collect():
        progress.collect(tmp_path / "state.json", {"w": w}, {"w": {"acceptance": FULL[:8], "fullAcceptance": FULL}}, fleet, {}, 0)
    collect()
    assert w["stage"] == "REVIEW" and w.get("pendingAcceptanceReview")
    assert not progress.ready({"stage": "READY"}, {"w": "PASS"}, {"w": w})
    for code in (401, 403, 429):
        assert not sol.classify_fallback_eligibility(w, dict(row, httpStatus=code))["eligible"]
    assert sol.classify_fallback_eligibility(w, row)["decision"] == "VERIFY_ONLY_SOL2"
    monkeypatch.setattr(sol, "_artifact_dir", lambda *a: tmp_path)
    monkeypatch.setattr(sol, "_record_trace", lambda *a, **kw: None)
    import json
    def verifier(*a, **kw):
        payload = dict(verdict="PASS", evidence=["fixture"], checks=checks(FULL))
        return dict(ok=True, threadId="independent", lastMessage="SOL62_VERIFY_JSON```json " + json.dumps(payload) + "```")
    res = sol.verify_existing_sol_fallback(w, row, verify_fn=verifier, sol_pool_path=tmp_path / "pool.json")
    assert res["accepted"] and res["verifyOnly"]
    progress._record_sol_fallback_outcome(w, {"failureClass": "fixture"}, res, sol, row)
    assert w.get("executor") != "sol62_fallback" and w["stage"] == "REVIEW"
    collect()
    assert w["stage"] == "PASS" and progress.ready({"stage": "READY"}, {"w": "PASS"}, {"w": w})
    row["returned"] = False
    collect()
    assert w["stage"] == "NO_RESULT" and not w["accepted"]
    assert not progress.ready({"stage": "READY"}, {"w": "PASS"}, {"w": w})
    row["returned"] = True
    collect()
    assert w["stage"] == "PASS"
    result["status"] = "PASS"
    assert progress.recheck_review_receipts({"w": w}, fleet)[0] == ["w"]
    collect()
    assert w["stage"] == "REVIEW"


def test_saved_edit_needs_current_postimages_and_independent_verifier():
    w = job(access="edit", allowed_paths=["scripts/fleet_acceptance.py"])
    result = outcome(w, FULL)
    for field, invalid in (("independentSession", False), ("livePostimages", {}), ("verdict", "FAIL")):
        denied = dict(result, verification=dict(result["verification"], **{field: invalid}))
        assert not reb._apply_sol_fallback_to_worker(w, denied, "fixture")["accepted"]
    saved = reb._apply_sol_fallback_to_worker(w, result, "fixture")
    assert saved["accepted"] and progress.ready_for_review({"w": saved})
    saved["allowed_paths"] = ["scripts/devin_fleet_progress.py"]
    assert not progress.ready_for_review({"w": saved})
    assert progress.recheck_review_receipts({"w": saved}, None)[0] == ["w"]


def test_overflow_tasks_stay_individual_and_cannot_unblock_crosswave():
    members = [dict(jobId=i, worker=i, job=job(worker=i), spec=dict(acceptance=FULL[:1]))
               for i in ("left", "right")]
    units = hybrid_router.consolidate_sol62_tasks(members)
    assert len(units) == 2 and all(u["kind"] == "single" for u in units)
    w = job(stage="PASS", findingCodes=["ok"])
    assert not progress._campaign_task_satisfied("w", {"w": w})
    assert not progress.ready({"stage": "READY"}, {"crosswave:finding:w:ok": "PASS"}, {"w": w})
    assert not progress._campaign_task_satisfied("prior", {"prior": dict(stage="FAIL"),
                                                           "repair": dict(w, on_failure=["prior"])})


def test_current_and_legacy_sidecars_require_digest_and_unique_lineage(tmp_path):
    from fleet_acceptance import required
    w = dict(worker="w", run_id="old", access="read-only")
    spec = reb.build_replacement_spec(w, {}, {}, plan_worker=dict(acceptance=FULL[:8], nextCheck=FULL[-1]))
    assert reb._materialize_overflow_ref(spec, tmp_path)
    reb._apply_respawn_to_worker(w, spec, dict(run_id="run", state="PENDING"), None, "hot_loop")
    entry = w["replacementHistory"][-1]
    assert entry["fullAcceptanceRef"] == w["fullAcceptanceRef"]
    assert required(w) == FULL
    entry.pop("fullAcceptanceRef")
    assert required(w) == FULL
    original = list(w["fullAcceptance"])
    w.update(stage="REVIEW", started=True)
    row = dict(run_id="run", state="DONE", started=True, accepted=True, terminal=True, returned=True,
               acceptanceStatus="PASS", sessionId="native")
    receipt = dict(row, ok=True, result_json=dict(status="DONE", acceptance=checks(FULL[:8])))
    fleet = SimpleNamespace(offload=SimpleNamespace(DEVIN_SUB=None),
                            run_devin_sub=lambda *args, **kwargs: dict(runs=[row], results=[receipt]))
    plan = dict(acceptance=FULL[:8], fullAcceptance=FULL + ["later check"])
    progress.collect(tmp_path / "jobs.json", {"w": w}, {"w": plan}, fleet, {}, 0)
    assert w["fullAcceptance"] == original
    assert required(w) == FULL + ["later check"]
    assert sol.classify_fallback_eligibility(w, row)["decision"] == "VERIFY_ONLY_SOL2"
    with pytest.raises(ValueError):
        required(dict(w, run_id="next"))
    with pytest.raises(ValueError):
        required(dict(w, replacementHistory=[entry, entry]))
    Path(w["fullAcceptanceRef"]).write_text("{}", encoding="utf8")
    with pytest.raises(ValueError):
        required(w)
