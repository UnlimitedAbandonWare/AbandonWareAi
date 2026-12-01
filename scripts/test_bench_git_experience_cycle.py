"""Paired benchmark checks. Fixtures and CLI output tests stay in memory."""
from collections import Counter
import json
from pathlib import Path
from unittest.mock import patch

import pytest

import bench_git_experience_cycle as bench


def without_timing(value):
    if isinstance(value, dict):
        return {key: without_timing(item) for key, item in value.items()
                if key not in {"elapsedNs", "requestToVerifiedMs"}}
    if isinstance(value, list):
        return [without_timing(item) for item in value]
    return value


@pytest.fixture(scope="module")
def report():
    observed = []
    build_report = bench.audit.build_report

    def record_audit(*args, **kwargs):
        receipt = build_report(*args, **kwargs)
        observed.append((kwargs["max_files"], receipt))
        return receipt

    with (patch.object(bench.subprocess, "run", wraps=bench.subprocess.run) as executed,
          patch.object(bench.audit, "build_report", side_effect=record_audit)):
        result = bench.run_benchmark()
    (max_files, session_audit), = observed
    assert max_files == 2
    assert result["suites"]["realRepo"]["experienceReuseSignals"] == {
        "filesSelected": session_audit["window"]["filesSelected"],
        "observedFiles": session_audit["coverage"]["observed_files"],
        "counts": session_audit["experienceReuseSignals"],
    }
    commands = [call.args[0] for call in executed.call_args_list]
    verbs = [argv[argv.index("-C") + 2] for argv in commands]
    assert all("--no-optional-locks" in argv for argv in commands)
    assert set(verbs) <= {"rev-parse", "log", "grep", "show", "ls-tree", "diff", "-c"}
    subprocess_receipts = [op for suite in result["suites"].values()
                           for rows in suite["requests"].values() for row in rows
                           for op in row["operations"] if op.get("transport") == "subprocess"]
    assert len(commands) == len(subprocess_receipts) + 2  # Live HEAD bracketing.
    return result


def test_fixture_determinism_and_source_first_behavior(report):
    suite = report["suites"]["syntheticFixtures"]
    assert without_timing(suite) == without_timing(bench.run_fixtures())
    before, after = (suite["requests"][arm] for arm in ("before", "after"))
    for rows in (before, after):
        assert Counter(row["case"] for row in rows) == {"fresh": 2, "stale": 2, "noMatch": 2}
        assert all(row["gates"]["pinnedSourceVerified"] for row in rows)
        assert all(not row["reused"] for row in rows if row["case"] == "noMatch")
    assert all(row["attempts"][0]["passed"] is False for row in before if row["case"] == "stale")
    assert all(row["attempts"][0]["passed"] for row in after if row["case"] == "stale")
    assert any(row["reused"] for row in after if row["case"] == "fresh")
    for row in after:
        if row["case"] == "stale":
            assert {"ref": "1" * 40, "freshness": "drifted"} in row["inspected"]
            assert row["attempts"][0]["ref"] == suite["headBefore"]
    quality = suite["kpis"]["experienceReuseAndFreshnessAccuracy"]
    for arm, rate in (("before", 0.0), ("after", 1.0)):
        assert quality[arm]["staleVsHeadSourceFirst"] == {"count": int(rate * 2),
                                                         "total": 2, "rate": rate}
    assert suite["experienceReuseSignals"]["before"]["repeatFailureExtraAttempts"] > 0
    assert suite["experienceReuseSignals"]["after"]["repeatFailureExtraAttempts"] == 0


def test_quantitative_schema_and_receipt_math(report):
    assert report["schemaVersion"] == "awx.git-experience-cycle-benchmark.v1"
    names = {"requestToVerifiedMs", "duplicateSearchAndToolCalls", "contextBytesAndTokens",
             "experienceReuseAndFreshnessAccuracy", "regressionAndReworkRate",
             "acceptancePassRate"}
    assert set(report["suites"]) == {"realRepo", "syntheticFixtures"}
    for suite in report["suites"].values():
        assert set(suite["kpis"]) == names
        before, after = (suite["requests"][arm] for arm in ("before", "after"))
        assert [(r["task"], r["repeat"]) for r in before] == [(r["task"], r["repeat"]) for r in after]
        assert len(before) >= 4
        for arm, rows in suite["requests"].items():
            samples = [r["elapsedNs"] / 1_000_000 for r in rows]
            assert all(sample > 0 for sample in samples)
            assert suite["kpis"]["requestToVerifiedMs"][arm]["samples"] == samples
            outcomes = [value for row in rows for value in row["gates"].values()]
            acceptance = suite["kpis"]["acceptancePassRate"][arm]
            assert acceptance == {"passed": sum(outcomes), "total": len(outcomes),
                                  "rate": sum(outcomes) / len(outcomes)}
            calls = suite["kpis"]["duplicateSearchAndToolCalls"][arm]
            ops = Counter(event["layer"] for row in rows for event in row["operations"])
            assert (calls["gitCalls"], calls["toolCalls"]) == (ops["git"], ops["tool"])
            assert calls["searchCalls"] == sum(e["search"] for r in rows for e in r["operations"])
            counts = suite["kpis"]["regressionAndReworkRate"][arm]
            assert counts["rework"]["count"] == sum(len(r["attempts"]) > 1 for r in rows)
            assert counts["repeatFailure"]["count"] == sum(
                sum(not attempt["passed"] for attempt in r["attempts"]) > 1 for r in rows)
            for row in rows:
                for size in row["context"].values():
                    assert size["estimatedTokens"] == (size["utf8Bytes"] + 3) // 4
                expected_headers = ["BASE", "EVIDENCE", "HASHES", "ARTIFACTS",
                                    "DO-NOT-REPEAT", "REMAINING"]
                assert row["contract"]["commitTrailersPassed"]
                if arm == "after":
                    assert row["context"]["handoff"]["characters"] <= 1200
                    assert row["context"]["codemode"]["utf8Bytes"] <= 900
                    assert row["contract"]["handoffBlocks"] == expected_headers


def test_real_operations_and_read_only_provenance(report):
    real = report["suites"]["realRepo"]
    assert real["headBefore"] == real["headAfter"]
    assert len(real["headBefore"]) >= 40
    before, after = (real["requests"][arm] for arm in ("before", "after"))
    for rows in (before, after):
        git = [event for row in rows for event in row["operations"] if event["layer"] == "git"]
        assert git and all(event["transport"] == "subprocess" for event in git)
        assert any(event["operation"] == "show" and event["outputBytes"] > 0 for event in git)
        assert all(row["gates"]["pinnedSourceVerified"] for row in rows)
        assert all(row["attempts"] == [{"ref": real["headBefore"], "passed": True}] for row in rows)
    assert {"log", "grep"} <= {e["operation"] for r in before for e in r["operations"]}
    assert {
        "codex_git_inspect.commit_experience", "git_experience_recall.recall",
        "codex_turn_start_cli.check_git_experience", "codex_turn_start_cli.render_for_codemode",
        "devin_context_reset_plan.build_compressed_context",
        "agent_git_vibe_commit._message_with_experience",
        "codex_efficiency_audit.experienceReuseSignals",
    } <= {e["operation"] for r in after for e in r["operations"] if e["outcome"] == "ok"}
    assert all(not r["trailerKeys"] for r in before)
    assert all("Task-Id" in r["trailerKeys"] for r in after)
    assert not any(e["operation"] in {"add", "commit", "commit-tree", "update-index"}
                   for rows in (before, after) for r in rows for e in r["operations"])


def test_real_before_reports_observed_failure_without_scripted_retry(monkeypatch):
    def run_git(repo, args):
        return (b"", 128) if args[0] == "show" else (b"", 0)

    monkeypatch.setattr(bench, "_run_git", run_git)
    head = "a" * 40
    row = bench._real_before_row(bench.ROOT, head, "git-inspect", 1, "scripts/example.py", "example")
    assert row["attempts"] == [{"ref": head, "passed": False}]
    assert row["gates"]["pinnedSourceVerified"] is False


def test_cli_default_and_json_output(report, monkeypatch, capsys):
    written = {}
    monkeypatch.setattr(bench, "run_benchmark", lambda: report)
    monkeypatch.setattr(bench, "write_report", lambda path, text: written.update({path: text}))
    assert bench.main(["--json"]) == 0
    assert bench.DEFAULT_OUT.name == "benchmark-before-after.json"
    assert written[bench.DEFAULT_OUT] == capsys.readouterr().out
    assert json.loads(written[bench.DEFAULT_OUT]) == report
    assert bench.main(["--out", "custom-bench.json"]) == 0
    assert Path("custom-bench.json") in written
