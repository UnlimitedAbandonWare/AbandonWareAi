"""Regression tests for the managed fleet metrics report."""

import json

import fleet_fallback_metrics as metrics
import pytest


def test_native_comparison_keeps_denominators_and_only_compares_observed_pairs(tmp_path):
    baseline_model = "gemini-4-neon"
    candidate_model = "gemini-4-argon"

    def run(model, run_id, elapsed):
        return {"basisSha256": "a" * 64, "runId": run_id, "status": "ACCEPTED",
                "observedModel": model, "observedMode": "standalone", "receiptSha256": "b" * 64,
                "workerId": "native-worker", "verifierId": "sol-verifier", "acceptanceSha256": "c" * 64,
                "metrics": {"elapsedSec": elapsed, "terminalAttempts": 3, "terminalPassed": 2}}

    packet = {"evidenceKind": "synthetic", "comparisonKind": "model",
              "baseline": {"model": baseline_model, "mode": "standalone"},
              "candidate": {"model": candidate_model, "mode": "standalone"},
              "cases": [
                  {"id": "matched", "baseline": run(baseline_model, "n1", 10),
                   "candidate": run(candidate_model, "a1", 8)},
                  {"id": "missing", "baseline": run(baseline_model, "n2", 12), "candidate": {"status": "NOT_RUN"}},
                  {"id": "switched", "baseline": run(baseline_model, "n3", 14),
                   "candidate": run(baseline_model, "a3", 4)},
                  {"id": "different-source", "baseline": run(baseline_model, "n4", 16),
                   "candidate": dict(run(candidate_model, "a4", 5), basisSha256="d" * 64)},
                  {"id": "self-verified", "baseline": run(baseline_model, "n5", 18),
                   "candidate": dict(run(candidate_model, "a5", 3), verifierId="native-worker")},
              ]}
    report = metrics.compare_native(packet)
    assert report["evidenceKind"] == "synthetic"
    assert report["receiptVerification"] == "caller-supplied-artifacts"
    assert report["candidate"]["counts"] == {"assigned": 5, "attested": 3, "accepted": 2, "notRun": 1}
    assert report["matchedCases"] == 1
    assert report["paired"]["elapsedSec"] == {"pairs": 1, "medianDelta": -2}
    assert report["paired"]["chargeMicros"] == {"pairs": 0, "medianDelta": None}
    assert report["paired"]["terminalSuccessPct"]["medianDelta"] == 0
    path = tmp_path / "native.json"
    path.write_text(json.dumps(packet), encoding="utf-8")
    assert metrics.main(["compare-native", "--input", str(path)]) == 0
    packet["cases"][0]["candidate"]["metrics"]["elapsedSec"] = 5e-324
    tiny = metrics.compare_native(packet)
    assert tiny["paired"]["acceptedPerWorkHour"] == {"pairs": 0, "medianDelta": None}
    json.dumps(tiny, allow_nan=False)
    with pytest.raises(ValueError, match="duplicate-native-receipt"):
        metrics.compare_native(dict(packet, evidenceKind="native-receipts"))
    with pytest.raises(ValueError, match="native-arms-must-differ"):
        metrics.compare_native(dict(packet, candidate=packet["baseline"]))
    packet["cases"][3]["candidate"]["metrics"]["elapsedSec"] = True
    with pytest.raises(ValueError, match="invalid-native-measure"):
        metrics.compare_native(packet)


def test_native_effort_comparison_requires_observed_effort_and_fixed_executor():
    planner = {"model": "gemini-4-neon", "mode": "orchestrator",
               "executor": "gemini-4-hydrogen", "executorEffort": "medium"}

    def run(run_id, effort, receipt, acceptance):
        return {"runId": run_id, "status": "ACCEPTED", "basisSha256": "a" * 64,
                "observedModel": planner["model"], "observedMode": planner["mode"],
                "observedExecutor": planner["executor"], "observedEffort": effort,
                "observedExecutorEffort": "medium", "receiptSha256": receipt * 64,
                "acceptanceSha256": acceptance * 64, "workerId": run_id, "verifierId": "sol-review"}

    before = run("high-turn", "high", "b", "c")
    after = run("extra-turn", "extra", "d", "e")
    packet = {"evidenceKind": "synthetic", "comparisonKind": "effort",
              "baseline": dict(planner, effort="high"), "candidate": dict(planner, effort="extra"),
              "cases": [{"id": "plan", "baseline": before, "candidate": after}]}

    report = metrics.compare_native(packet)
    assert report["matchedCases"] == 1
    assert report["candidate"]["effort"] == "extra"
    for change in ({"observedEffort": "high"}, {"observedEffort": None}, {"observedExecutorEffort": "high"}):
        case = dict(packet["cases"][0], candidate={**after, **change})
        result = metrics.compare_native(dict(packet, cases=[case]))
        assert result["matchedCases"] == 0
        assert result["candidate"]["counts"] == {"assigned": 1, "attested": 0, "accepted": 0, "notRun": 0}

    with pytest.raises(ValueError, match="native-effort-comparison-requires-fixed-pairing"):
        metrics.compare_native(dict(packet, candidate=dict(packet["candidate"], executorEffort="high")))


def test_conflicting_exact_rows_cannot_accept_one_registration():
    records = {"test-run": {"difficulty": "low"}}
    rows = [
        {"run_id": "test-run", "state": "PENDING"},
        {"run_id": "test-run", "state": "DONE", "started": True, "returned": True, "accepted": True},
    ]
    for batch in (rows, list(reversed(rows)), [rows[1], rows[1]]):
        report = metrics.summarize_exact_status(records, batch, now=0)
        assert report["requested"] == 1
        assert report["observed"] == 0
        assert report["ambiguousRunIds"] == 1
        assert report["acceptedPerRegistrationPct"] == 0


@pytest.mark.parametrize("reverse", [False, True])
def test_duplicate_exact_status_cannot_restore_registration_evidence(tmp_path, reverse):
    run = tmp_path / "runs" / "same"
    run.mkdir(parents=True)
    positive = {"state": "DONE", "nativeStarted": True, "returned": True, "accepted": True,
                "acceptanceStatus": "PASS", "independentVerification": True}
    (run / "sub-run.json").write_text(json.dumps({"id": run.name, **positive}), encoding="utf-8")
    rows = [
        {"run_id": run.name, **positive},
        {"run_id": run.name, "state": "BLOCKED", "nativeStarted": False,
         "returned": False, "accepted": False},
    ]
    if reverse:
        rows.reverse()
    fleet = tmp_path / "fleet"
    fleet.mkdir()
    (fleet / "one.fleet-progress.json").write_text(json.dumps({"jobs": {
        "test": {"run_id": run.name, "stage": "ACTIVE", "nativeDevin": {"run_id": run.name, **positive}},
    }}), encoding="utf-8")
    progress = metrics.analyze_fleet_manifests(fleet)

    conflict = metrics.analyze_sub_runs(run.parent, status_reader=lambda _: rows)
    assert conflict["exactStatus"]["observed"] == 0
    assert conflict["exactStatus"]["ambiguousRunIds"] == 1
    for source in ({}, progress):
        counts = metrics.compute_kpis(conflict, source)["devinRegistrationCounts"]
        assert counts["registered"] == 1
        assert counts["started"] == counts["returned"] == counts["independentlyAccepted"] == 0
        assert counts["startUnobserved"] == counts["returnUnobserved"] == counts["acceptanceUnobserved"] == 1

    unreported = metrics.analyze_sub_runs(run.parent, status_reader=lambda _: [])
    counts = metrics.compute_kpis(unreported, progress)["devinRegistrationCounts"]
    assert counts["started"] == counts["returned"] == counts["independentlyAccepted"] == 1


def test_manifest_overlap_counts_paths_and_affected_jobs_separately(tmp_path):
    jobs = {
        "first": {"stage": "ACTIVE", "access": "edit", "allowed_paths": ["A", "./a", "b", "c"]},
        "second": {"stage": "SUBMITTING", "access": "edit", "allowed_paths": ["a", "B", "c"]},
        "reader": {"stage": "ACTIVE", "access": "read-only", "allowed_paths": ["a", "b", "c"]},
    }
    (tmp_path / "sample.fleet-progress.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
    fleet = metrics.analyze_fleet_manifests(tmp_path)
    kpis = metrics.compute_kpis({}, fleet)
    assert fleet["duplicateRiskCount"] == 3
    assert kpis["pathOverlapCounts"] == {"affected": 2, "eligible": 2}
    assert kpis["pathOverlapImpactRatePct"] == 100
    assert kpis["duplicateExecRatePct"] is None


def test_exact_duplicate_rate_requires_same_work_binding_and_overlapping_intervals():
    base = {"scopePreimages": {"a.py": "a" * 64}, "contextSha256": "b" * 64}
    changed = {**base, "contextSha256": "c" * 64}
    records = {}
    rows = []
    for rid, task, binding, start, end in (
        ("a", "match", base, 100, 120),
        ("b", "match", base, 110, 130),
        ("c", "sequential", base, 100, 120),
        ("d", "sequential", base, 120, 130),
        ("e", "other-input", base, 100, 120),
        ("f", "other-input", changed, 110, 130),
        ("g", "unobserved", base, 110, None),
        ("h", "sequential", base, 110, 119),
    ):
        records[rid] = {"workIdentity": task, "workBinding": binding,
                        "purpose": "verify" if rid == "h" else "execute"}
        rows.append({"run_id": rid, "state": "DONE", "nativeStarted": True, "dispatchRunId": rid,
                     "startedAt": 1760000000 + start, "endedAt": 1760000000 + end if end else None})
    exact = metrics.summarize_exact_status(records, [None, *rows], now=0)
    kpis = metrics.compute_kpis({"exactStatus": exact}, {})
    assert kpis["duplicateExecCounts"]["duplicates"] == 1
    assert kpis["duplicateExecCounts"]["judgable"] == 3
    assert kpis["duplicateExecCounts"]["missing"] == 1
    assert kpis["duplicateExecRatePct"] == 33.33
    old = {"duplicateExecRatePct": 150}
    old_delta = metrics.compare_metrics(old, kpis)["kpis"]["duplicateExecRatePct"]
    assert old_delta["delta"] is None
    assert metrics.compare_metrics(kpis, kpis)["kpis"]["duplicateExecRatePct"]["delta"] == 0


def test_registration_metrics_union_progress_and_ledger_without_double_counting(tmp_path):
    root = tmp_path / "runs"
    manifest = tmp_path / "fleet"
    manifest.mkdir()
    for rid, record in {
        "a": {"state": "DONE", "nativeStarted": True, "returned": True, "accepted": True,
              "acceptanceStatus": "PASS",
              "verifies": [{"state": "DONE", "accepted": True, "acceptanceStatus": "PASS"}]},
        "b": {"state": "PENDING"},
    }.items():
        folder = root / rid
        folder.mkdir(parents=True)
        (folder / "sub-run.json").write_text(json.dumps({"id": rid, **record}), encoding="utf-8")
    jobs = {
        "first": {"run_id": "a", "stage": "PASS"},
        "second": {"run_id": "b", "stage": "ACTIVE"},
        "third": {"run_id": "c", "stage": "ACTIVE"},
    }
    (manifest / "a.fleet-progress.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
    report = metrics.build_report(sub_runs_dir=root, fleet_dir=manifest, trace_dir=tmp_path / "no-trace",
                                  sessions_dir=tmp_path / "no-sessions")
    kpis = report["kpis"]
    assert kpis["devinRegistrationCounts"]["registered"] == 3
    assert kpis["devinRegistrationCounts"]["started"] == 1
    assert kpis["devinRegistrationCounts"]["startUnobserved"] == 2
    assert kpis["devinRegistrationCounts"]["returned"] == 1
    assert kpis["devinRegistrationCounts"]["independentlyAccepted"] == 1
    assert kpis["devinLaunchSuccessRatePct"] == kpis["devinReplyPerRegistrationPct"] == 33.33
    assert kpis["devinAcceptancePerReplyPct"] == 100
    assert "None%" not in metrics.render_baseline_md(report)


@pytest.mark.parametrize(
    ("ledger", "progress", "expected", "coverage"),
    [
        ({"nativeStarted": None}, {"nativeStarted": True, "returned": True}, (100, 100), (0, 0)),
        ({"nativeStarted": True, "returned": True}, {"returned": None}, (100, 100), (0, 0)),
        ({"nativeStarted": True}, {"returned": True}, (100, 100), (0, 0)),
        ({"nativeStarted": False, "returned": False}, {}, (0, 0), (0, 0)),
        ({"nativeStarted": False, "returned": True},
         {"nativeStarted": True, "returned": False}, (None, None), (1, 1)),
    ],
)
def test_registration_observations_merge_by_id_and_leave_conflicts_unobserved(
    tmp_path, ledger, progress, expected, coverage,
):
    runs = tmp_path / "runs"
    run = runs / "same-id"
    run.mkdir(parents=True)
    (run / "sub-run.json").write_text(json.dumps({"id": "same-id", **ledger}), encoding="utf-8")
    manifest = tmp_path / "fleet"
    manifest.mkdir()
    (manifest / "one.fleet-progress.json").write_text(json.dumps({"jobs": {
        "same-task": {"run_id": "same-id", "stage": "PASS",
                      "nativeDevin": {"run_id": "same-id", "state": "DONE", **progress}},
    }}), encoding="utf-8")
    sub = metrics.analyze_sub_runs(runs)
    fleet = metrics.analyze_fleet_manifests(manifest)
    data = metrics.compute_kpis(sub, fleet)
    counts = data["devinRegistrationCounts"]
    assert counts["registered"] == 1
    assert (data["devinLaunchSuccessRatePct"], data["devinReplyPerRegistrationPct"]) == expected
    assert (counts["startUnobserved"], counts["returnUnobserved"]) == coverage


def test_sol_handoff_and_final_task_are_counted_once_across_receipts(tmp_path):
    root = tmp_path / "runs"
    manifest = tmp_path / "fleet"
    manifest.mkdir()
    run = root / "first"
    run.mkdir(parents=True)
    (run / "sub-run.json").write_text(json.dumps({
        "id": "first", "state": "FAILED", "nativeStarted": False, "returned": True,
        "fallback": {"provider": "sol"},
    }), encoding="utf-8")
    verify = {"ok": True, "verdict": "PASS", "independentSession": True}
    (manifest / "one.fleet-progress.json").write_text(json.dumps({"jobs": {
        "first": {"run_id": "first", "stage": "PASS", "executor": "sol62_fallback",
                  "sol2Verification": verify},
    }}), encoding="utf-8")
    (manifest / "two.fleet-progress.json").write_text(json.dumps({"jobs": {
        "copy": {"run_id": "first", "stage": "PASS", "executor": "sol62_fallback",
                 "sol2Verification": verify},
        "replacement": {"run_id": "second", "priorAttempt": {"run_id": "first"}, "stage": "PASS"},
    }}), encoding="utf-8")
    kpis = metrics.build_report(sub_runs_dir=root, fleet_dir=manifest, trace_dir=tmp_path / "no-trace",
                                sessions_dir=tmp_path / "no-sessions")["kpis"]
    assert kpis["sol62FallbackCounts"] == {"attempts": 1, "verifiedPass": 1}
    assert kpis["acceptanceCounts"] == {"accepted": 1, "total": 1}
    assert kpis["devinLaunchSuccessRatePct"] == 0
    assert kpis["alternateDeliveryCounts"]["returned"] == 1
    assert kpis["devinReplyPerRegistrationPct"] is None
    assert kpis["devinAcceptancePerRegistrationPct"] is None


@pytest.mark.parametrize(("ledger", "progress", "replacement", "expected", "accepted"), [
    (False, [True], False, 0, 0), (True, [False], False, 0, 0),
    (None, [True, False, True], False, 0, 0), (None, [False, True], False, 0, 0),
    (None, [True, None], False, 1, 1), (None, [None, True], False, 1, 1),
    (True, [True, True], False, 1, 1),
    (True, [None], False, 1, 1), (True, [False], True, 0, 1),
])
def test_sol_verdicts_merge_by_attempt_without_hiding_conflicts(tmp_path, ledger, progress, replacement,
                                                              expected, accepted):
    def review(verdict):
        return {} if verdict is None else {"independentVerification": verdict}

    root = tmp_path / "runs"
    run = root / "attempt"
    run.mkdir(parents=True)
    (run / "sub-run.json").write_text(json.dumps({
        "id": "attempt", "state": "DONE", "returned": True,
        "fallback": {"provider": "sol"}, **review(ledger),
    }), encoding="utf-8")
    fleet = tmp_path / "fleet"
    fleet.mkdir()
    jobs = {str(i): {"run_id": "attempt", "stage": "PASS", "executor": "sol62_fallback",
                     **review(verdict)} for i, verdict in enumerate(progress)}
    if replacement:
        jobs["retry"] = {"run_id": "retry", "stage": "PASS", "priorAttempt": {"run_id": "attempt"}}
    (fleet / "one.fleet-progress.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
    report = metrics.build_report(sub_runs_dir=root, fleet_dir=fleet, trace_dir=tmp_path / "no-trace",
                                  sessions_dir=tmp_path / "no-sessions")
    assert report["kpis"]["sol62FallbackCounts"] == {"attempts": 1, "verifiedPass": expected}
    assert report["kpis"]["acceptanceCounts"] == {"accepted": accepted, "total": 1}
    assert report["kpis"]["alternateDeliveryCounts"]["independentlyAccepted"] == (ledger is True and bool(expected))


@pytest.mark.parametrize("verdicts", [(True, False), (False, True)])
def test_ledger_sol_copies_cannot_restore_conflicting_acceptance(tmp_path, verdicts):
    fleet = tmp_path / "no-fleet"
    for folder, verdict in zip(("attempt", "copy"), verdicts):
        run = tmp_path / folder
        run.mkdir()
        (run / "sub-run.json").write_text(json.dumps({
            "id": "attempt", "state": "DONE", "accepted": verdict,
            "acceptanceStatus": "PASS" if verdict else "FAIL",
            "fallback": {"provider": "sol"}, "independentVerification": verdict,
        }), encoding="utf-8")
    report = metrics.build_report(sub_runs_dir=tmp_path, fleet_dir=fleet, trace_dir=tmp_path / "no-trace",
                                  sessions_dir=tmp_path / "no-sessions")
    assert report["subRuns"]["accepted"] == 0
    assert report["kpis"]["sol62FallbackCounts"] == {"attempts": 1, "verifiedPass": 0}
    assert report["kpis"]["acceptanceCounts"]["accepted"] == 0


@pytest.mark.parametrize("stages", [("PASS", "FAIL"), ("FAIL", "PASS"), ("PASS", "ACTIVE")])
def test_final_acceptance_requires_compatible_stage_observations(tmp_path, stages):
    jobs = {str(i): {"run_id": "attempt", "stage": stage} for i, stage in enumerate(stages)}
    (tmp_path / "one.fleet-progress.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
    kpis = metrics.compute_kpis({}, metrics.analyze_fleet_manifests(tmp_path))
    assert kpis["acceptanceCounts"] == {"accepted": int("FAIL" not in stages), "total": 1}


def test_latency_delta_requires_same_runs_with_usable_timestamps():
    records = {run_id: {"createdAt": "2026-12-02T00:00:00Z"} for run_id in ("a", "b")}

    def report(timed_id, seconds):
        rows = [dict(run_id=run_id, state="DONE", started=True, returned=True, accepted=True)
                for run_id in records]
        match = next(row for row in rows if row["run_id"] == timed_id)
        match["startedAt"] = match["endedAt"] = f"2026-12-02T00:00:{seconds:02}Z"
        return {"subRuns": {"exactStatus": metrics.summarize_exact_status(records, rows, now=0)}}

    baseline = report("a", 10)
    disjoint = metrics.compare_metrics(baseline, report("b", 20))["exactStatus"]
    matched = metrics.compare_metrics(baseline, report("a", 20))["exactStatus"]
    for metric in ("queueToStartSec", "intakeToEndSecForAccepted"):
        assert disjoint["latencyMedianSec"][metric]["delta"] is None
        assert matched["latencyMedianSec"][metric]["delta"] == 10


def test_exact_native_start_requires_explicit_launch_evidence():
    records = {run_id: {} for run_id in ("wrapper", "native", "alternate", "older")}
    rows = [
        {"run_id": "wrapper", "state": "RUNNING", "started": True, "nativeStarted": False},
        {"run_id": "native", "state": "DONE", "started": True, "nativeStarted": True,
         "returned": True, "accepted": True},
        {"run_id": "alternate", "state": "DONE", "started": True, "nativeStarted": False,
         "fallbackProvider": "sol", "returned": True},
        {"run_id": "older", "state": "RUNNING", "started": True},
    ]
    report = metrics.summarize_exact_status(records, rows, now=0)
    assert report["nativeStartPerRegistrationPct"] == 25
    assert report["nativeStartEvidence"] == {"reported": 3, "confirmed": 1}
    assert report["returnedPerStartedPct"] == 50
    assert report["acceptedPerReturnedPct"] == 50

    legacy_rows = [{key: value for key, value in row.items() if key != "nativeStarted"} for row in rows]
    legacy = metrics.summarize_exact_status(records, legacy_rows, now=0)
    assert legacy["nativeStartPerRegistrationPct"] is None

    fully_reported = metrics.summarize_exact_status(
        records, [*rows[:3], {**rows[3], "nativeStarted": False}], now=0,
    )
    old_report = {key: value for key, value in fully_reported.items() if key != "nativeStartEvidence"}
    old_report["nativeStartPerRegistrationPct"] = 75

    def compare(prior, current):
        return metrics.compare_metrics({"subRuns": {"exactStatus": prior}},
                                       {"subRuns": {"exactStatus": current}})["exactStatus"]["ratesPct"]

    assert compare(old_report, fully_reported)["nativeStartPerRegistrationPct"]["delta"] is None
    assert compare(report, fully_reported)["nativeStartPerRegistrationPct"]["delta"] is None
    assert compare(fully_reported, fully_reported)["nativeStartPerRegistrationPct"]["delta"] == 0


def test_sub_run_report_counts_only_accepted_completions(tmp_path):
    runs = tmp_path / "runs"
    receipts = [
        {"state": "DONE", "accepted": True, "acceptanceStatus": "PASS"},
        {"state": "DONE", "accepted": False, "acceptanceStatus": "FAIL"},
        {"state": "DONE"},
        {"state": "PENDING", "accepted": True, "acceptanceStatus": "PASS"},
    ]
    for index, receipt in enumerate(receipts):
        run = runs / str(index)
        run.mkdir(parents=True)
        (run / "sub-run.json").write_text(json.dumps(receipt), encoding="utf-8")

    report = metrics.build_report(
        sub_runs_dir=runs,
        fleet_dir=tmp_path / "no-fleet",
        trace_dir=tmp_path / "no-traces",
        sessions_dir=tmp_path / "no-sessions",
    )
    assert report["kpis"]["acceptanceCounts"] == {"accepted": 1, "total": 4}
    assert report["kpis"]["finalAcceptanceRatePct"] == 25.0
    assert report["kpis"]["devinRunCompletionRatePct"] == 75.0


def test_legacy_failed_launch_counts_one_registration(tmp_path):
    run = tmp_path / "runs" / "failed"
    run.mkdir(parents=True)
    (run / "sub-run.json").write_text(json.dumps({
        "id": "failed", "state": "FAILED",
        "startedAt": "2026-12-21T00:00:10Z", "endedAt": "2026-12-21T00:00:20Z",
    }), encoding="utf-8")

    report = metrics.build_report(
        sub_runs_dir=run.parent, fleet_dir=tmp_path / "no-fleet",
        trace_dir=tmp_path / "no-traces", sessions_dir=tmp_path / "no-sessions",
    )
    legacy = report["subRuns"]
    assert legacy["nativeDenominator"] == 1
    assert legacy["nativeLaunched"] == legacy["nativePostStartFailed"] == 1
    assert legacy["nativeFailedOrBlocked"] == 1
    assert legacy["nativePreStartFailedOrBlocked"] == legacy["accepted"] == 0
    assert report["kpis"]["devinLaunchSuccessRatePct"] is None
    assert report["kpis"]["acceptanceCounts"] == {"accepted": 0, "total": 1}
    assert "post-start failures=1" in metrics.render_baseline_md(report)


@pytest.mark.parametrize("record", [
    {"state": "PENDING", "nativeStarted": False},
    {"state": "PENDING", "nativeStarted": False, "reason": "free_recovery_wait"},
    {"state": "DONE", "nativeStarted": False, "alternateStarted": True, "fallback": {"provider": "sol"},
     "startedAt": "2026-12-21T00:00:10Z"},
])
def test_legacy_native_attempt_denominator_excludes_pending_and_alternate_only(tmp_path, record):
    run = tmp_path / "registered"
    run.mkdir()
    (run / "sub-run.json").write_text(json.dumps({"id": run.name, **record}), encoding="utf-8")

    summary = metrics.analyze_sub_runs(tmp_path)
    assert summary["total"] == 1
    assert summary["nativeDenominator"] == summary["nativeLaunched"] == summary["nativeFailedOrBlocked"] == 0
    assert metrics.compute_kpis(summary, {})["devinRegistrationCounts"]["registered"] == 1


def test_legacy_launch_failures_distinguish_start_evidence_and_block_status(tmp_path):
    records = {
        "auth401": {"state": "BLOCKED", "nativeStarted": False, "httpStatus": 401},
        "auth403": {"state": "BLOCKED", "nativeStarted": False, "httpStatus": 403},
        "rate429": {"state": "FAILED", "nativeStarted": True, "httpStatus": 429},
        "expired": {"state": "BLOCKED", "nativeStarted": False,
                    "stage": "REGISTRATION_HOLD", "reason": "queue_expired"},
        "unknown": {"state": "DELIVERY_UNKNOWN"},
        "pending": {"state": "PENDING", "nativeStarted": False},
        "wrapper": {"state": "DONE", "nativeStarted": False, "pid": 123,
                    "runDir": "wrapper", "response": "synthetic"},
    }
    for run_id, record in records.items():
        run = tmp_path / run_id
        run.mkdir()
        (run / "sub-run.json").write_text(
            json.dumps({"id": run_id, **record}), encoding="utf-8",
        )
    legacy = metrics.analyze_sub_runs(tmp_path)
    assert legacy["nativeDenominator"] == 5
    assert legacy["nativeLaunched"] == legacy["nativePostStartFailed"] == 1
    assert legacy["nativePreStartFailedOrBlocked"] == 3
    assert legacy["nativeFailedOrBlocked"] == 5
    assert legacy["accepted"] == 0
    assert (legacy["states"]["PENDING"], legacy["states"]["BLOCKED"], legacy["states"]["FAILED"]) == (1, 3, 1)
    assert legacy["failureClassBreakdown"] == {
        "AUTH_ERROR": 2, "RATE_LIMIT": 1, "DISPATCH_FAILURE": 1, "AMBIGUOUS_DELIVERY": 1,
    }
    counts = metrics.compute_kpis(legacy, {})["devinRegistrationCounts"]
    assert (counts["registered"], counts["queued"], counts["started"], counts["startUnobserved"]) == (7, 1, 1, 1)
    assert counts["returned"] == counts["independentlyAccepted"] == 0


def test_exact_late_return_counts_once_without_independent_acceptance(tmp_path):
    run = tmp_path / "one"
    run.mkdir()
    ledger = {"id": "one", "state": "NEEDS_CONFIRM", "nativeStarted": True}
    receipt = {**ledger, "state": "DONE", "returned": True}
    status = {"run_id": "one", "state": "DONE", "nativeStarted": True,
              "returned": True, "accepted": False}
    path = run / "sub-run.json"
    path.write_text(json.dumps(ledger), encoding="utf-8")
    before = metrics.analyze_sub_runs(tmp_path, status_reader=lambda _: [{**status, "returned": False}])
    path.write_text(json.dumps(receipt), encoding="utf-8")
    after = metrics.analyze_sub_runs(tmp_path, status_reader=lambda _: [
        status, {**status, "run_id": "unrelated", "accepted": True},
    ])
    assert before["exactStatus"]["byProvider"]["devin"]["returned"] == 0
    assert after["exactStatus"]["byProvider"]["devin"]["returned"] == 1
    counts = metrics.compute_kpis(after, {})["devinRegistrationCounts"]
    assert counts["registered"] == counts["returned"] == 1
    assert counts["independentlyAccepted"] == 0


def test_legacy_latency_delta_requires_the_same_timed_run_ids(tmp_path):
    runs = tmp_path / "runs"
    for run_id in ("a", "b"):
        (runs / run_id).mkdir(parents=True)

    def report(timed_id, seconds):
        timestamp = f"2026-12-21T00:00:{seconds:02}Z"
        for run_id in ("a", "b"):
            row = {"id": run_id, "createdAt": "2026-12-21T00:00:00Z",
                   "startedAt": "2026-12-21T00:00:00Z", "state": "DONE"}
            if run_id == timed_id:
                row.update(endedAt=timestamp, fallback={"provider": "sol", "claimedAt": timestamp})
            (runs / run_id / "sub-run.json").write_text(json.dumps(row), encoding="utf-8")
        return metrics.build_report(
            sub_runs_dir=runs, fleet_dir=tmp_path / "no-fleet",
            trace_dir=tmp_path / "no-traces", sessions_dir=tmp_path / "no-sessions",
        )

    baseline = report("a", 10)
    disjoint = metrics.compare_metrics(baseline, report("b", 20))["kpis"]
    matched = metrics.compare_metrics(baseline, report("a", 20))["kpis"]
    old = {"kpis": {key: {"medianSec": 10} for key in ("failoverLatencySec", "totalCompletionSec")}}
    mixed = metrics.compare_metrics(old, report("a", 20))["kpis"]
    for metric in ("failoverLatencyMedianSec", "totalCompletionMedianSec"):
        assert disjoint[metric]["delta"] is None
        assert matched[metric]["delta"] == 10
        assert mixed[metric]["delta"] is None


def test_exact_status_counts_execution_delivery_and_acceptance_separately(tmp_path):
    runs = tmp_path / "runs"
    for run_id, level in (("started", "high"), ("pending", "low"), ("fallback", "medium"), ("missing", "low")):
        folder = runs / run_id
        folder.mkdir(parents=True)
        (folder / "sub-run.json").write_text(json.dumps({
            "id": run_id, "difficulty": level, "createdAt": "2026-12-02T00:00:00Z",
        }), encoding="utf-8")
    rows = [
        {"run_id": "started", "state": "DONE", "started": True, "nativeStarted": True,
         "returned": True, "accepted": False,
         "startedAt": "2026-12-02T00:00:10Z"},
        {"run_id": "pending", "state": "PENDING", "reason": "model_cooldown_wait"},
        {"run_id": "fallback", "state": "DONE", "fallbackProvider": "junie",
         "started": True, "returned": True, "accepted": True, "endedAt": "2026-12-02T00:00:20Z"},
        {"run_id": "missing", "state": "UNKNOWN"},
        {"run_id": "foreign", "state": "DONE", "started": True, "returned": True, "accepted": True},
    ]

    data = metrics.analyze_sub_runs(runs, status_reader=lambda _: rows)["exactStatus"]
    assert (data["requested"], data["observed"]) == (4, 3)
    assert data["nativeStartPerRegistrationPct"] == data["acceptedPerRegistrationPct"] == 25
    assert data["returnedPerStartedPct"] == 100
    assert data["acceptedPerReturnedPct"] == 50
    assert data["byProviderAndDifficulty"]["junie/medium"]["accepted"] == 1
    assert data["queueToStartSec"]["medianSec"] == 10
    assert data["intakeToEndSecForAccepted"]["medianSec"] == 20

    later_rows = [dict(row, state="DONE", started=True, returned=True, accepted=True)
                  if row["run_id"] == "missing" else row for row in rows]
    later = metrics.analyze_sub_runs(runs, status_reader=lambda _: later_rows)["exactStatus"]
    report = lambda exact: {"subRuns": {"exactStatus": exact}}
    comparison = metrics.compare_metrics(report(data), report(later))["exactStatus"]
    assert comparison["sameRegistrationCohort"] is True
    assert comparison["stageCounts"]["accepted"] == {"before": 1, "after": 2, "delta": None}
    complete_prior = {**data, "observed": data["requested"]}
    complete = metrics.compare_metrics(report(complete_prior), report(later))["exactStatus"]
    assert complete["stageCounts"]["accepted"]["delta"] == 1

    disjoint = {**later, "cohortSha256": "another-cohort"}
    mismatch = metrics.compare_metrics(report(complete_prior), report(disjoint))["exactStatus"]
    assert mismatch["sameRegistrationCohort"] is False
    assert mismatch["stageCounts"]["accepted"] == {"before": 1, "after": 2, "delta": None}
    assert mismatch["ratesPct"]["acceptedPerRegistrationPct"]["delta"] is None
