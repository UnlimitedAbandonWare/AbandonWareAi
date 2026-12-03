"""Regression tests for the managed fleet metrics report."""

import json

import fleet_fallback_metrics as metrics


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
        {"run_id": "started", "state": "DONE", "started": True, "returned": True, "accepted": False,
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
