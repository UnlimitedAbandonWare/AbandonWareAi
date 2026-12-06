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
