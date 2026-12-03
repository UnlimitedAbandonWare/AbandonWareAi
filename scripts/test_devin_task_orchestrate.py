"""Unit tests for scripts/devin_task_orchestrate.py using the skill playbook file."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent


def load_mod():
    path = HERE / "devin_task_orchestrate.py"
    spec = importlib.util.spec_from_file_location("devin_task_orchestrate", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SAMPLE = {
    "schemaVersion": "awx.rag_debug.v1",
    "role": "wear",
    "action": "status",
    "ok": True,
    "status": "ready",
    "runtimes": [{"processId": 1, "role": "wear", "verboseApplied": False,
                  "ownership": {"ok": True}}],
    "readiness": {"webReady": "True"},
    "freshness": {
        "sourcesNewer": "false",
        "newestSource": "main/java/com/example/lms/assist/ConversateApiCueService.java",
        "servedAsset": {"match": "match", "sourceHash": "a" * 64, "servedHash": "a" * 64},
    },
    "pipeline": [
        {"stage": "transcript-input", "count": 0, "lastAt": "", "extracted": {}, "counts": {}},
        {"stage": "cue-gate", "count": 10, "lastAt": "2026-09-20T01:00:00.000+0900",
         "extracted": {"cueDecision": "NO_CUE", "hintPath": "FAST"},
         "counts": {"noCue": 10, "cue": 0}},
        {"stage": "hint-generate", "count": 0, "lastAt": "", "extracted": {}, "counts": {}},
    ],
    "secretToken": "sk-leak",
}


class OrchestrateTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_mod()

    def test_plan_evaluates_proposed_stack_without_a_playbook_match(self):
        result = self.mod.plan("Spring Boot 백엔드를 NestJS로 이전해줘")
        self.assertEqual(result["stackFit"]["verdict"], "ADAPT")
        self.assertEqual(result["stackFit"]["findings"][0]["tech"], "nestjs")
        self.assertEqual(self.mod.next_phase(result, ["preflight"])["nextPhase"]["id"], "stack-fit")

    def test_scoped_plan_routes_distinct_owners_without_automatic_restart(self):
        result = self.mod.plan("Keep the current stack", paths=[
            "main/java/com/example/lms/api/ChatApiController.java",
            "main/resources/static/js/chat.js",
            "frontend/src/app/page.jsx",
            "scripts/rationale_hub/hub_server.py",
            "scripts/test_stack_fit_guard.py",
            "scripts/chat_public_browser_verify.mjs",
            "project/src/main/java/Legacy.java",
        ])
        self.assertEqual(result["stackFit"]["verdict"], "FIT")
        self.assertEqual([lane["id"] for lane in result["executionLanes"]], [
            "spring", "spring-static", "next-dev", "python-worker",
            "python-tooling", "node-tooling", "owner-review",
        ])
        self.assertEqual(result["executionLanes"][3]["reload"], "owner-check-required")
        self.assertTrue(result["adoptionChecks"]["rollback"])

    def test_outside_root_paths_cannot_produce_execution_hints(self):
        result = self.mod.plan("Existing stack", paths=[
            "frontend/src/app/page.jsx", "../other/src/Worker.java",
        ])
        self.assertEqual(result["executionLanes"], [])
        self.assertEqual(result["executionScopeStatus"], "input-path-blocked")

    def test_missing_policy_fails_closed_in_plan_without_removing_playbook(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.mod.plan("과거 대화 참고 범위를 조절하게 소스 수정", root=Path(tmp))
        self.assertEqual(result["stackFit"]["verdict"], "DECLINE")
        self.assertEqual(result["stackFit"]["reason"], "input-unreadable")
        self.assertEqual(result["matchedPlaybooks"], ["hint-input-context"])

    def test_next_preserves_declined_stack_for_mixed_work(self):
        result = self.mod.plan(
            "이 버그를 최소 수정으로 패치해줘. dev.langchain4j 버전을 1.1.0으로 업그레이드해줘.")
        advanced = self.mod.next_phase(result, ["preflight", "stack-fit"])
        self.assertEqual(advanced["nextPhase"]["id"], "investigate-then-patch")
        self.assertEqual(advanced["stackFit"]["verdict"], "DECLINE")
        self.assertEqual(advanced["executionScopeStatus"], "undeclared")

    def test_self_test(self):
        result = self.mod.self_test()
        self.assertTrue(result["ok"], result)

    def test_complimentary_candidate_follows_role_and_survives_handoff(self):
        cases = {
            "query-expansion": ("gpt-5.6-luna", "light"),
            "evidence-compression": ("gpt-5.6-terra", "light"),
            "independent-review": ("gpt-6.1-sol", "high"),
        }
        for role, (model, group) in cases.items():
            with self.subTest(role=role):
                plan = self.mod.plan("Offline fixture", model_task=role,
                                     data_class="approved-synthetic", input_tokens=600, max_output_tokens=200)
                proposal = plan["complimentaryModelPlan"]
                self.assertEqual((proposal["candidate"], proposal["group"]), (model, group))
                self.assertEqual(proposal["reason"], "scoped_credit_pilot_required")
                self.assertEqual(proposal["execution"], "existing_approved_route")
                self.assertFalse(proposal["dispatchAllowed"])
                self.assertEqual(self.mod.next_phase(plan, ["preflight"])["complimentaryModelPlan"], proposal)

    def test_complimentary_plan_rejects_user_data_missing_estimate_or_oversize(self):
        cases = [
            ("public-chat", 100, 200, "data_not_approved"),
            ("private-source", 100, 200, "data_not_approved"),
            ("approved-public", None, 200, "token_estimate_missing_or_invalid"),
            ("approved-public", 100, 128001, "no_candidate_fits"),
            ("approved-public", 1100000, 200, "no_candidate_fits"),
        ]
        for data_class, input_tokens, max_output_tokens, reason in cases:
            with self.subTest(data_class=data_class, reason=reason):
                out = self.mod.plan("Offline fixture", model_task="query-expansion", data_class=data_class,
                                    input_tokens=input_tokens, max_output_tokens=max_output_tokens)["complimentaryModelPlan"]
                self.assertIsNone(out["candidate"])
                self.assertEqual(out["reason"], reason)
                self.assertFalse(out["dispatchAllowed"])

    def test_group_cap_and_catalog_failure_keep_existing_execution(self):
        too_large = self.mod.plan("Offline fixture", model_task="independent-review",
                                  data_class="approved-public", input_tokens=200000, max_output_tokens=200)
        self.assertEqual(too_large["complimentaryModelPlan"]["reason"], "no_candidate_fits")
        with tempfile.TemporaryDirectory() as tmp:
            missing = self.mod.plan("Offline fixture", root=Path(tmp), model_task="query-expansion",
                                    data_class="approved-public", input_tokens=100, max_output_tokens=200)
        self.assertEqual(missing["complimentaryModelPlan"]["reason"], "catalog_unavailable")
        self.assertFalse(missing["complimentaryModelPlan"]["dispatchAllowed"])

    def test_catalog_update_skips_retired_model_and_handles_yaml_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog = root / "configs/api-routing.yaml"
            catalog.parent.mkdir()
            catalog.write_text("""\
complimentary_openai:
  checked_on: 2026-12-02
  internal_target_percent: 80
  daily_group_tokens: {light: 1000}
  candidates:
    expired-model: {group: light, context: 1000, max_output: 200, status: retired}
    replacement-model: {group: light, context: 1000, max_output: 200, status: documented}
  task_order:
    query-expansion: [expired-model, replacement-model]
""", encoding="utf-8")
            result = self.mod.plan("Offline fixture", root=root, model_task="query-expansion",
                                   data_class="approved-synthetic", input_tokens=200, max_output_tokens=100)
        proposal = json.loads(json.dumps(result))["complimentaryModelPlan"]
        self.assertEqual(proposal["candidate"], "replacement-model")
        self.assertEqual(proposal["catalogCheckedOn"], "2026-12-02")
        self.assertEqual(proposal["internalTargetTokens"], 800)
        self.assertFalse(proposal["dispatchAllowed"])

    def test_combined_brief_orders_hint_before_listen(self):
        result = self.mod.plan(
            "지금부터 새 맥락과 과거 대화 참고 시간, 다른 탭 백그라운드 수음 끊김을 소스 수정해줘"
        )
        self.assertEqual(result["matchedPlaybooks"],
                         ["hint-input-context", "fold-background-listen"])
        ids = [p["id"] for p in result["phases"]]
        self.assertEqual(ids[0], "preflight")
        self.assertEqual(ids[1], "capture-before")
        self.assertEqual(ids[-1], "capture-after")
        self.assertLess(ids.index("select-hint-input"), ids.index("patch-listen"))

    def test_next_completes(self):
        planned = self.mod.plan("과거 대화 참고 범위를 조절하게 소스 수정")
        ids = [p["id"] for p in planned["phases"]]
        nxt = self.mod.next_phase(planned, ids)
        self.assertTrue(nxt["complete"])
        self.assertIsNone(nxt["nextPhase"])

    def test_plan_json_roundtrip(self):
        planned = self.mod.plan("늦은 응답이 되살아나지 않게 하고 주제 전환 시 과거 맥락을 줄여 주세요")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan.json"
            path.write_text(json.dumps(planned), encoding="utf-8")
            loaded = json.loads(path.read_text(encoding="utf-8"))
            nxt = self.mod.next_phase(loaded, ["preflight"])
            self.assertEqual(nxt["nextPhase"]["id"], "capture-before")

    def test_capture_redacts_and_hints(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            debug = root / "var" / "debug"
            debug.mkdir(parents=True)
            src = debug / "wear-20260920-010000-status.json"
            src.write_text(json.dumps(SAMPLE), encoding="utf-8")
            result = self.mod.capture(root, role="wear", task="t1", invoke=False, source=src)
            self.assertTrue(result["ok"])
            latest = json.loads((root / "data/agent-handoff/display-debug/latest.json").read_text(encoding="utf-8"))
            self.assertNotIn("secretToken", latest)
            seams = {row["seam"] for row in latest["patchHints"]}
            self.assertIn("fold-background-listen", seams)
            self.assertIn("cue-gate-or-hold", seams)
            task_latest = root / "data/agent-handoff/codex-autonomy/t1/debug-snapshots/latest.json"
            self.assertTrue(task_latest.is_file())

    def test_compare_count_delta(self):
        before = self.mod.redact_status(SAMPLE)
        after_raw = json.loads(json.dumps(SAMPLE))
        after_raw["pipeline"][0]["count"] = 3
        after = self.mod.redact_status(after_raw)
        diff = self.mod.compare(before, after)
        stages = [row["stage"] for row in diff["changedStages"]]
        self.assertIn("transcript-input", stages)

    def _capture_invoked(self, stdout=b"", code=0, error=None):
        """Keep an old ready snapshot present during every current-call failure."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            debug = root / "var/debug"
            debug.mkdir(parents=True)
            (debug / "wear-old-status.json").write_text(json.dumps(SAMPLE), encoding="utf-8")
            proc = subprocess.CompletedProcess([], code, stdout, b"")
            with patch.object(self.mod.subprocess, "run", return_value=proc,
                              side_effect=error):
                result = self.mod.capture(root, task="t1", invoke=True)
            saved = json.loads((root / result["path"]).read_text(encoding="utf-8"))
            return result, saved

    def test_invoke_failure_does_not_promote_old_ready_snapshot(self):
        result, saved = self._capture_invoked(code=1)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "evidence_needed")
        self.assertEqual(result["invokeExit"], 1)
        self.assertNotEqual(saved["status"], "ready")

    def test_invoke_without_current_json_does_not_reuse_history(self):
        result, saved = self._capture_invoked()
        self.assertFalse(result["ok"])
        self.assertFalse(result["captureObserved"])
        self.assertEqual(saved["observationState"], "unobserved")

    def test_invoke_consumes_its_own_result_not_newest_foreign_file(self):
        current = dict(SAMPLE, status="degraded-ownership", ok=False, exitCode=4)
        result, saved = self._capture_invoked(json.dumps(current).encode(), code=4)
        self.assertEqual(result["status"], "degraded-ownership")
        self.assertTrue(result["captureObserved"])
        self.assertFalse(result["runtimeReady"])
        self.assertEqual(saved["observationState"], "current")
        self.assertEqual(saved["sourceReceipt"]["channel"], "stdout")
        self.assertEqual(saved["sourceReceipt"]["role"], "wear")
        self.assertEqual(saved["sourceReceipt"]["action"], "status")
        self.assertEqual(len(saved["sourceReceipt"]["stdoutSha256"]), 64)
        self.assertNotIn("sourceFile", saved)
        self.assertNotIn("secretToken", saved)

    def test_invoke_timeout_and_malformed_stdout_remain_unobserved(self):
        for raw, error in [(b"", subprocess.TimeoutExpired("cmd", 90)),
                           (b"noise {\"status\":\"ready\"}", None),
                           (b"[]", None), (b"null", None), (b"{}", None)]:
            with self.subTest(raw=raw, error=type(error).__name__):
                result, saved = self._capture_invoked(raw, error=error)
                self.assertFalse(result["ok"])
                self.assertEqual(saved["observationState"], "unobserved")
                self.assertTrue(saved["reason"])

    def test_invoke_rejects_mismatched_role_action_and_exit(self):
        for change in ({"role": "dev"}, {"action": "verify"},
                       {"schemaVersion": "other"}, {"exitCode": 4}):
            with self.subTest(change=change):
                raw = dict(SAMPLE, exitCode=0)
                raw.update(change)
                result, saved = self._capture_invoked(json.dumps(raw).encode())
                self.assertFalse(result["ok"])
                self.assertEqual(saved["status"], "evidence_needed")

    def test_ready_stdout_does_not_override_failed_process(self):
        result, _ = self._capture_invoked(json.dumps(dict(SAMPLE, exitCode=1)).encode(), code=1)
        self.assertFalse(result["ok"])
        self.assertFalse(result["runtimeReady"])

    def test_current_ready_receipt_and_redaction(self):
        result, saved = self._capture_invoked(json.dumps(dict(SAMPLE, exitCode=0)).encode())
        self.assertTrue(result["ok"])
        self.assertTrue(result["captureObserved"])
        self.assertTrue(result["runtimeReady"])
        self.assertEqual(result["sourceReceipt"], saved["sourceReceipt"])
        self.assertNotIn("sk-leak", json.dumps(saved))

    def test_not_running_preserves_cli_exit_without_claiming_observation(self):
        for stdout in (b"", json.dumps(dict(SAMPLE, status="not-running", ok=False,
                                          exitCode=3)).encode()):
            with self.subTest(stdoutPresent=bool(stdout)), tempfile.TemporaryDirectory() as tmp:
                proc = subprocess.CompletedProcess([], 3, stdout, b"")
                with patch.object(self.mod.subprocess, "run", return_value=proc):
                    result = self.mod.capture(Path(tmp), invoke=True)
                self.assertEqual(result["status"], "not-running")
                self.assertFalse(result["ok"])
                self.assertEqual(result["captureObserved"], bool(stdout))
                with patch.object(self.mod, "capture", return_value=result), patch("builtins.print"):
                    self.assertEqual(self.mod.main(["capture", "--root", tmp, "--invoke"]), 0)

    def test_source_import_is_marked_historical_and_does_not_invoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "saved.json"
            src.write_text(json.dumps(SAMPLE), encoding="utf-8")
            with patch.object(self.mod.subprocess, "run", side_effect=AssertionError("unexpected invoke")):
                result = self.mod.capture(root, invoke=True, source=src)
            self.assertTrue(result["ok"])
            self.assertEqual(result["observationState"], "imported")
            self.assertFalse(result["runtimeReady"])
            self.assertIsNone(result["reason"])

    def test_current_json_with_invalid_nested_shape_is_unobserved(self):
        for change in ({"pipeline": 1}, {"runtimes": 1}, {"freshness": "invalid"},
                       {"freshness": {"servedAsset": "invalid"}}):
            with self.subTest(change=change):
                raw = dict(SAMPLE, exitCode=0)
                raw.update(change)
                result, saved = self._capture_invoked(json.dumps(raw).encode())
                self.assertFalse(result["ok"])
                self.assertEqual(saved["observationState"], "unobserved")
                self.assertEqual(saved["reason"], "debug-status-shape-invalid")

    def test_debug_wrappers_receive_single_json_mode_for_each_role(self):
        for role, bat in (("wear", "Debug-Meta-Display.bat"), ("dev", "Debug-RAG.bat")):
            with self.subTest(role=role):
                proc = subprocess.CompletedProcess([], 0, json.dumps(dict(SAMPLE, role=role, exitCode=0)).encode(), b"")
                with patch.object(self.mod.subprocess, "run", return_value=proc) as run:
                    self.mod.invoke_debug(HERE.parent, role)
                self.assertEqual(run.call_args.args[0][:3], ["cmd", "/c", bat])
                self.assertEqual(run.call_args.kwargs["env"]["AWX_RAG_JSON"], "1")
                wrapper = (HERE.parent / bat).read_text(encoding="utf-8")
                self.assertIn('if defined AWX_RAG_JSON set "RAG_JSON_ARG=-JsonStdout"', wrapper)
                self.assertIn('set "AWX_FWD_ARGS=%*"', wrapper)
                invocations = [line for line in wrapper.splitlines() if ' -File ' in line]
                self.assertEqual(len(invocations), 1)
                self.assertTrue(invocations[0].endswith(f'-Role {role} %RAG_JSON_ARG% %AWX_FWD_ARGS%'))


if __name__ == "__main__":
    unittest.main()
