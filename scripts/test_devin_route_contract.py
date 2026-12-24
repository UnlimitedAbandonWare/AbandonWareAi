"""No provider, registration or Git writes. Exercise normal and rolling entry points."""
import hashlib
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import devin_fleet_orchestrate as fleet
import devin_fleet_progress as progress
import devin_offload_cli as offload
import devin_orch_router as router
import devin_plan_tools as tools
import devin_runner as runner
import test_devin_fleet_progress as fixtures
from devin_fleet_legacy_finalize import worker_decision
from scripts.orch import devin_session_hub as hub


def test_mixed_receipts_are_order_invariant():
    a, b, c = ["brief-" + x * 24 for x in "abc"]
    good = dict(run_id=a, state="DONE", terminal=True, returned=True, accepted=True, acceptanceStatus="PASS")
    rows = [good, dict(good, run_id=b), dict(good, state="FAILED"), {"run_id": []}, None]
    for sequence in (rows, rows[::-1]):
        result = SimpleNamespace(returncode=1, stdout=json.dumps({"ok": False, "runs": sequence}))
        with patch.object(runner.subprocess, "run", return_value=result) as call:
            views = runner.read_sub_results([b, a, c, b, [], "bad"], 1)
        assert call.call_count == 1
        assert call.call_args.args[0][-6:] == ["--run-id", b, "--run-id", a, "--run-id", c]
        assert [row["accepted"] for row in views] == [True, False, False, True, False, False]
        assert views[1]["reason"] == "duplicate-sub-result"
        assert views[2]["state"] == "UNKNOWN"


def test_negative_batch_envelope_needs_a_missing_registration():
    a, b = ("brief-" + c * 24 for c in "ab")
    done = dict(run_id=a, state="DONE", terminal=True, returned=True, accepted=True, acceptanceStatus="PASS")
    missing = dict(run_id=b, state="UNKNOWN", reason="unknown_run_id")
    for query, rows, expected in (([a], [done], [False]), ([a, b], [done, missing], [True, False])):
        result = SimpleNamespace(returncode=1, stdout=json.dumps({"ok": False, "runs": rows}))
        with patch.object(runner.subprocess, "run", return_value=result):
            assert [row["accepted"] for row in runner.read_sub_results(query, 1)] == expected


def test_dependency_needs_return_and_exact_acceptance(tmp_path):
    rid = "brief-" + "a" * 24
    good = dict(id=rid, state="DONE", terminal=True, returned=True, accepted=True, acceptanceStatus="PASS")
    for changes in (dict(returned=False), dict(accepted=False), dict(acceptanceStatus="FAIL"), dict(state="FAILED")):
        assert hub._unaccepted_runs([rid], tmp_path, [dict(good, **changes)]) == [rid]
    assert hub._unaccepted_runs([rid], tmp_path, [good, good]) == [rid]
    assert hub._unaccepted_runs([rid], tmp_path, [good]) == []


def test_twenty_tasks_use_one_static_view_and_no_external_calls():
    tasks = [fixtures.task("probe%d" % i, capability="github", client="codex") for i in range(20)]
    with patch.object(tools.registry, "probe_all", return_value=[]) as prepare, \
            patch.object(tools, "usage_index", wraps=tools.usage_index) as usage, \
            patch.object(tools.registry, "_live_probe", side_effect=AssertionError), \
            patch.object(fleet, "run_devin_sub", side_effect=AssertionError):
        for n in (3, 4, 20):
            prepare.reset_mock()
            usage.reset_mock()
            specs, errors, conflicts = fleet.validate_plan(tasks[:n], auto_route=True)
            assert len(specs) == n and not errors and not conflicts
            assert all(s["toolRoute"]["client"] == "devin" for s in specs)
            prepare.assert_called_once_with(live=False)
            assert usage.call_count == 1
        assert fleet.validate_plan(tasks + tasks[:1], auto_route=True)[1]
    for extra in ({"client": "administrator"}, {"capability": "unknown"}, {"evidenceRefs": ["../x"]}):
        assert offload.validate_task(fixtures.task("bad", **extra))[1]


def test_parent_to_handoff_and_verdict_both_formats():
    for cap, goal, ref in [
            ("github", "GitHub의 scripts/main.py 변경을 읽어 줘", "sha256:" + "a" * 64),
            ("report_format", "지정한 보고서 형식만 검증해 줘", "data/agent-handoff/devin-demo/report.md")]:
        task = fixtures.task("check", goal=goal, requestId="audit-1", client="codex", evidenceRefs=[ref])
        for rolling in (False, True):
            if rolling:
                specs, _, _ = progress.normalize_plan({"tasks": [dict(task, after=[])]}, fleet, "v")
                spec = specs[0][1]
            else:
                specs, issues, _ = fleet.validate_plan([task], auto_route=True)
                assert not issues
                spec = specs[0]
            argv = offload._delegate_argv(spec)
            context = argv[argv.index("--context") + 1]
            payload = json.loads(context.split("(no grant): ", 1)[1])
            assert payload["client"] == "devin" and payload["access"] == "read-only"
            assert payload["capability"] == cap and payload["evidenceRefs"] == [ref]
            assert payload["requestId"] == "audit-1" and payload["usageStatus"] == "unobserved"
            assert worker_decision(spec, "HELD")["toolRoute"] == payload
            assert progress.registration_binding(spec, Path.cwd())["contextSha256"] == hashlib.sha256(
                context.strip().encode()).hexdigest()


def test_data_is_not_execution():
    for goal in ("Read scripts/runner.py for example-run", "Inspect branch browser and scripts/",
                 'Read "python script" example', "Read example-run status"):
        assert router._infer_capability({"goal": goal}) == "read_audit"
    assert router._infer_capability({"goal": "브라우저에서 UI를 확인해 줘"}) == "browser_verify"


class AdmissionChecks(unittest.TestCase):
    def test_seven_then_resume_only_unstarted(self):
        case = fixtures.FleetProgressTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        names = ["job%02d" % i for i in range(20)]
        case.write_plan(*(fixtures.task(name) for name in names))
        code, first = case.advance("--slots", "20", "--admission-slots", "7")
        self.assertEqual(code, 0)
        self.assertEqual(case.dispatched, names[:7])
        self.assertEqual(sum(j["stage"] == "READY" for j in first["jobs"].values()), 13)
        self.assertTrue(all(first["jobs"][n]["blockerReason"] == "admission-slots-full" for n in names[7:]))
        for name in names[:7]:
            case.complete(name)
        code, final = case.advance("--admission-slots", "20")
        self.assertEqual(code, 0)
        self.assertEqual(case.dispatched, names)
        self.assertEqual(len({j["run_id"] for j in final["jobs"].values()}), 20)
        for name in names[:7]:
            self.assertEqual(first["jobs"][name]["run_id"], final["jobs"][name]["run_id"])

def test_native_seed_requires_exact_ledger_binding_and_does_not_relaunch():
    rid = "brief-" + "c" * 24
    task = fixtures.task("existing", requireNativeDevin=True, existing_run_id=rid)
    specs, _, _ = progress.normalize_plan({"tasks": [task]}, fleet, "route")
    jobs = {"existing": {"stage": "ACTIVE", "run_id": rid}}
    with patch.object(progress, "lookup_registrations", return_value={"existing": "another"}) as ledger:
        assert progress._unconfirmed_native_seeds(jobs, dict(specs), fleet) == {"existing"}
        assert ledger.call_args.args[0]["existing"]["existing_run_id"] == rid
    assert jobs["existing"]["run_id"] == rid and jobs["existing"]["accepted"] is False
    for expected in ("PASS", "FAIL"):
        assert not progress.ready({"stage": "READY"}, {"existing": expected}, jobs)


def test_false_acceptance_blocks_only_the_dependent():
    bad = dict(state="DONE", stage="PASS", accepted=False)
    jobs = {"bad": bad}
    assert not progress.ready(dict(stage="READY"), {"bad": "PASS"}, jobs)
    assert progress.ready(dict(stage="READY"), {}, jobs)
    assert not progress.running_scope_overlap({"stage": "READY", "access": "read-only"}, jobs)


def test_metadata_and_paths_are_inert():
    for path in ("data/x.pem", "data/input.key#L1", "meta/test.p12", "data/../other", "data/auth.json"):
        assert offload.validate_task(fixtures.task("probe", evidenceRefs=[path]))[1]
    assert router._infer_capability({"goal": "Read github.com/o/r/pull/8"}) == "github"
    assert router._infer_capability({"goal": "Read branch:browser/verify script paths"}) == "read_audit"


def test_ties_only_for_fresh_same_executor_available_free_tool():
    base = dict(probe_status="available", configured=True, client="devin", server="search", suitability=82,
                est_latency_ms=100, est_token_overhead=200)
    rows = [dict(base, id=name) for name in ("deepwiki", "openaiDeveloperDocs")]
    usage = dict(id="openaiDeveloperDocs", capability="search_docs", client="devin",
                 server="search", calls=4, known=3, successes=2)
    request = fixtures.task("verify", capability="search_docs", client="codex")

    def selected(counts, expires="2099-01-01T00:00:00Z", changes=None):
        snapshot = dict(expiresAt=expires, candidates=[rows[0], dict(rows[1], **(changes or {}))],
                        toolUsage=[dict(usage, **counts)])
        with patch.object(tools.registry, "probe_all", return_value=rows):
            specs, errors, _ = fleet.validate_plan([request], auto_route=True,
                                                  queue_state={"toolObservations": snapshot})
        assert not errors
        return specs[0]["toolRoute"]["suggested"]

    assert selected({}) == "openaiDeveloperDocs"
    for change in (dict(client="codex"), dict(server="other"), dict(known=2), dict(successes=1),
                   dict(capability="github"), dict(id="other")):
        assert selected(change) == "deepwiki"
    for change in (dict(cost_tier="paid"), dict(probe_status="unavailable"), dict(configured=False)):
        assert selected({}, changes=change) == "deepwiki"
    assert selected({}, expires="2020-01-01T00:00:00Z") == "deepwiki"
    for change in (dict(expires_at="2020-01-01T00:00:00Z"), dict(expiresAt="bad"),
                   dict(client=None), dict(client="codex")):
        assert selected({}, changes=change) == "deepwiki"
    assert selected(dict(expires_at="2020-01-01T00:00:00Z")) == "deepwiki"


def test_invalid_candidates_cannot_enable_usage_or_crash_validation():
    snapshot = dict(expiresAt="2099-01-01T00:00:00Z", candidates=5)
    with patch.object(tools.registry, "probe_all", return_value=[]) as static:
        specs, errors, _ = fleet.validate_plan([fixtures.task("src", capability="github")],
                                              auto_route=True, tool_observations=snapshot)
    static.assert_called_once_with(live=False)
    assert not errors and specs[0]["toolRoute"]["blockedReason"] == "no_eligible_tool"


def test_full_handoff_to_files_without_provider(tmp_path):
    import devin_fleet_parallel_ext as parallel

    report = "data/agent-handoff/devin-fixture/report.md"
    requests = [
        fixtures.task("source", goal="Read GitHub PR changes at a pinned revision", requestId="ref-github",
                      evidenceRefs=["sha256:" + "b" * 64]),
        fixtures.task("format", goal="Check report format for the named file", requestId="ref-format",
                      evidenceRefs=[report]),
    ]
    parser = fleet.build_parser()
    for rolling in (False, True):
        directory = tmp_path / ("progress" if rolling else "legacy")
        directory.mkdir()
        mf = directory / ("x.fleet-progress.json" if rolling else "x.json")
        md = directory / "final.md"
        plan = directory / "plan.json"
        tasks = [dict(t, after=[]) for t in requests] if rolling else requests
        plan.write_text(json.dumps({"tasks": tasks}))
        arguments = ["--plan", str(plan), "--manifest", str(mf), "--store", str(directory / "store")]
        captured = {}

        def receive(argv, *_, **kwargs):
            if argv[0] == "delegate":
                request = json.loads(argv[argv.index("--context") + 1].split("(no grant): ", 1)[1])
                assert request["requestId"] not in captured
                captured[request["requestId"]] = request
                return {"ok": True, "run_id": fixtures.run_id(argv[argv.index("--title") + 1]), "state": "PENDING"}
            assert argv[0] == "status"
            return {"ok": True, "runs": []}

        with (patch.object(fleet, "_dyn_bridges", return_value=None),
              patch.object(fleet, "run_devin_sub", side_effect=receive),
              patch.object(tools.registry, "probe_all", return_value=[]),
              patch.object(parallel, "evidence_rollup", return_value={"workers": []})):
            if rolling:
                args = parser.parse_args(["advance", *arguments, "--admission-slots", "2"])
                progress.tick(mf, args, fleet)
            else:
                args = parser.parse_args(["launch", *arguments, "--auto-route", "--sequential"])
                assert fleet.cmd_launch(args)[0] == 0
            assert captured["ref-github"]["blockedReason"] == "no_eligible_tool"
            assert captured["ref-format"]["suggested"] == "devin_report_gate"
            assert captured["ref-format"]["formatStatus"] == "not-checked"
            args = parser.parse_args(["finalize", "--manifest", str(mf), "--sol-digest", str(md)])
            assert fleet.cmd_finalize(args)[0] == 1
            saved = json.loads(md.with_suffix(".json").read_text(encoding="utf-8"))
            assert saved["counts"]["accepted"] == 0
            assert saved["mdSha256"] == hashlib.sha256(md.read_bytes()).hexdigest()
            assert {d["toolRoute"]["requestId"]: d["toolRoute"] for d in saved["decisions"]} == captured
            assert all(d["usageStatus"] == "unobserved" for d in saved["decisions"])


def test_malformed_receipt_and_native_confirmation_are_distinct():
    rid = "brief-" + "d" * 24
    row = dict(run_id=rid, state="DONE", accepted=True, returned="yes", terminal=True, acceptanceStatus="PASS")
    observed = runner._row_view(rid, row)
    assert observed["state"] == "UNKNOWN" and not observed["accepted"] and observed["reason"]
    observed = runner._row_view(rid, dict(row, state="NEEDS_CONFIRM", accepted=False, returned=True))
    assert observed["nativeAcceptance"]["acceptanceStatus"] == "PASS"
    assert not observed["accepted"] and observed["reason"] == "receipt-unconfirmed"


def test_current_verdict_conflicts_do_not_pass():
    row = dict(state="DONE", accepted=True, returned=True, terminal=True, acceptanceStatus="PASS")
    receipt = dict(row, ok=True, result_json=dict(status="DONE", acceptance=[
        dict(check="checked", result="PASS", evidence="observed")]))
    for value in ("HOLD", "DONE_STOP_UNCONFIRMED", "FAIL"):
        assert progress.receipt_outcome(dict(row, verdict=value), receipt, ["checked"]) is None
        assert progress.receipt_outcome(row, dict(receipt, verdict=value), ["checked"]) is None
    assert progress.receipt_outcome(row, receipt, ["checked"]) == "PASS"
