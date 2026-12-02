"""Consumer-level fixtures: this CLI computes readiness, never authority/execution.

The journal adapter is deliberately synthetic. Its bound receipt validator is
outside this lane; these tests do not claim native journal/receipt acceptance.
"""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("agent_work_pipeline.py")
STATE_SCHEMA = "awx.agent-work-pipeline-state.v1"
SOURCE_SHA = "a" * 64
OTHER_SHA = "b" * 64


def phase(name, deps=(), **extra):
    return {"id": name, "budgetTurns": 2, "dependsOn": list(deps), **extra}


def handoff_phase():
    return phase("apply", handoff={
        "action": "source-apply", "requestRef": "request-10", "requestRevision": "r2",
        "sourceBindings": [{"path": "scripts/example.py", "sha256": SOURCE_SHA}],
    })


def state(phases=None):
    return {"schemaVersion": STATE_SCHEMA, "phases": phases or {},
            "request": {"ref": "request-10", "revision": "r2", "phaseIds": ["apply"],
                        "actions": ["source-apply"], "targets": ["scripts/example.py"]}}


def journal_packet():
    return {"taskId": "fixture-task", "completionStages": {
        "authorCheck": {"status": "PASS"},
        "independentAcceptance": {"status": "PASS"},
        "sourceApplication": {"status": "NOT_RUN"},
        "runtimeVerification": {"status": "NOT_RUN"}},
        "sourceCloseEvidence": {"status": "PASS", "files": [{
            "path": "scripts/example.py", "postimageSha256": SOURCE_SHA,
            "verificationStatus": "PASS"}]}, "unresolved": []}


WRAPPER = """import importlib.util,json,pathlib,sys,types
target,packet,*args=sys.argv[1:]
if packet != '-':
    journal=types.ModuleType('work_journal')
    fixture=json.loads(pathlib.Path(packet).read_text(encoding='utf-8'))
    def handoff(root, task, **kwargs):
        assert task == 'fixture-task'
        assert kwargs.get('write') is False
        return fixture
    journal.handoff=handoff
    sys.modules['work_journal']=journal
spec=importlib.util.spec_from_file_location('pipeline_under_test',target)
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
raise SystemExit(module.main(args))
"""


def run_update(phases, snapshot=None, done=(), packet=None):
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        plan_path = base / "plan.json"
        plan_path.write_text(json.dumps({"phases": phases}), encoding="utf-8")
        args = ["update", "--plan", str(plan_path)]
        if snapshot is not None:
            state_path = base / "state.json"
            state_path.write_text(json.dumps(snapshot), encoding="utf-8")
            args += ["--state", str(state_path)]
        if done:
            args += ["--done", ",".join(done)]
        packet_path = "-"
        if packet is not None:
            packet_path = str(base / "journal.json")
            Path(packet_path).write_text(json.dumps(packet), encoding="utf-8")
            args += ["--task", "fixture-task"]
        before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in base.iterdir()}
        proc = subprocess.run([sys.executable, "-B", "-c", WRAPPER, str(SCRIPT),
                               packet_path, *args], capture_output=True, text=True,
                              encoding="utf-8", timeout=30, cwd=str(SCRIPT.parent))
        after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in base.iterdir()}
        if before != after:
            raise AssertionError("update mutated fixture inputs or created output")
        return proc.returncode, json.loads(proc.stdout) if proc.stdout.strip() else {
            "stderr": proc.stderr, "stdout": proc.stdout}


class TaskLocalWaitTests(unittest.TestCase):
    def test_waiting_A_and_dependent_B_leave_CDE_ready(self):
        plan = [phase("A"), phase("B", ["A"]), phase("C"), phase("D"), phase("E")]
        code, out = run_update(plan, state({"A": {"waitKind": "technical-review",
                                                   "waitTarget": "review-A",
                                                   "waitSince": "2026-11-03T00:00:00Z"}}))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["readyPhaseIds"], ["C", "D", "E"])
        self.assertEqual(out["waitingPhaseIds"], ["A", "B"])
        self.assertEqual(out["nextPhase"]["id"], "C")
        self.assertEqual(out["phaseStates"]["A"]["waitTarget"], "review-A")
        self.assertEqual(out["phaseStates"]["B"]["waitKind"], "technical-dependency")
        self.assertEqual(out["userDecisionPhaseIds"], [])

    def test_product_auth_is_distinct_and_does_not_block_independent_work(self):
        code, out = run_update([phase("A"), phase("C")], state({
            "A": {"waitKind": "product-auth", "waitTarget": "user-authentication"}}))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["phaseStates"]["A"]["waitKind"], "product-auth")
        self.assertEqual(out["readyPhaseIds"], ["C"])
        self.assertEqual(out["userDecisionPhaseIds"], [])

    def test_user_says_approved_does_not_clear_unknown_execution(self):
        snapshot = state({"A": {"waitKind": "execution-unknown", "decision": "approved"}})
        code, out = run_update([phase("A"), phase("C")], snapshot)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["readyPhaseIds"], ["C"])
        self.assertEqual(out["phaseStates"]["A"]["nextSafeAction"], "inspect-existing-execution")

    def test_missing_dependency_is_technical_even_if_named_done(self):
        code, out = run_update([phase("A", ["missing"]), phase("C")], state(), done=["missing"])
        self.assertEqual(code, 0, out)
        self.assertEqual(out["readyPhaseIds"], ["C"])
        self.assertEqual(out["phaseStates"]["A"]["reason"], "dependency-unknown")
        self.assertEqual(out["userDecisionPhaseIds"], [])

    def test_cycle_only_holds_cycle_and_its_dependents(self):
        code, out = run_update([phase("A", ["B"]), phase("B", ["A"]),
                                phase("C"), phase("D", ["B"])], state())
        self.assertEqual(code, 0, out)
        self.assertEqual(out["readyPhaseIds"], ["C"])
        self.assertIsNone(out["phaseStates"]["C"]["waitKind"])
        self.assertEqual(out["phaseStates"]["A"]["reason"], "dependency-cycle")
        self.assertEqual(out["userDecisionPhaseIds"], [])

    def test_missing_dependency_declaration_keeps_sequential_default(self):
        code, out = run_update([{"id": "A", "budgetTurns": 2},
                                {"id": "B", "budgetTurns": 2}], state({
                                    "A": {"waitKind": "materials"}}))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["readyPhaseIds"], [])
        self.assertIsNone(out["nextPhase"])

    def test_unknown_wait_kind_stays_local_unknown(self):
        code, out = run_update([phase("A"), phase("C")], state({
            "A": {"waitKind": "not-a-defined-kind"}}))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["phaseStates"]["A"]["waitKind"], "execution-unknown")
        self.assertEqual(out["readyPhaseIds"], ["C"])

    def test_denial_and_source_conflict_are_not_user_decisions(self):
        code, out = run_update([phase("A"), phase("B"), phase("C")], state({
            "A": {"waitKind": "denied"}, "B": {"waitKind": "source-conflict"}}))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["readyPhaseIds"], ["C"])
        self.assertEqual(out["userDecisionPhaseIds"], [])

    def test_existing_mode_without_state_keeps_contract(self):
        code, out = run_update([phase("A"), phase("B")], done=["A"])
        self.assertEqual(code, 0, out)
        self.assertEqual(out["nextPhase"]["id"], "B")
        self.assertNotIn("phaseStates", out)
        self.assertEqual(out["completeBasis"], "plan-only")

    def test_unknown_state_phase_is_rejected_without_writes(self):
        code, out = run_update([phase("A")], state({"foreign": {"waitKind": "none"}}))
        self.assertEqual(code, 2, out)
        self.assertEqual(out["reason"], "state-phase-unknown")

    def test_done_claim_does_not_clear_current_auth_denial_or_unknown_wait(self):
        for wait_kind in ("product-auth", "denied", "execution-unknown"):
            with self.subTest(wait_kind=wait_kind):
                code, out = run_update([phase("A"), phase("B", ["A"]), phase("C")],
                                       state({"A": {"waitKind": wait_kind}}), done=["A"])
                self.assertEqual(code, 0, out)
                self.assertEqual(out["readyPhaseIds"], ["C"])
                self.assertEqual(out["ignoredDonePhaseIds"], ["A"])
                self.assertNotIn("A", out["done"])

    def test_malformed_wait_kind_only_holds_its_lane(self):
        code, out = run_update([phase("A"), phase("C")], state({"A": {"waitKind": []}}))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["readyPhaseIds"], ["C"])
        self.assertEqual(out["phaseStates"]["A"]["waitKind"], "execution-unknown")


class NextStepHandoffTests(unittest.TestCase):
    def assert_held(self, plan=None, snapshot=None, packet=None, reason=None, wait_kind=None):
        code, out = run_update(plan or [handoff_phase()], snapshot or state(),
                               packet=packet if packet is not None else journal_packet())
        self.assertEqual(code, 0, out)
        self.assertIsNone(out["nextPhase"])
        self.assertEqual(out["readyPhaseIds"], [])
        row = out["phaseStates"]["apply"]
        if reason:
            self.assertEqual(row["reason"], reason)
        if wait_kind:
            self.assertEqual(row["waitKind"], wait_kind)
        self.assertEqual(out["handoffExecution"], "NOT_RUN")
        self.assertEqual(out["handoffDelivery"], "NOT_RUN")
        return out

    def test_reviewed_bound_next_phase_is_handed_to_existing_nextPhase(self):
        code, out = run_update([handoff_phase()], state(), packet=journal_packet())
        self.assertEqual(code, 0, out)
        self.assertEqual(out["nextPhase"]["id"], "apply")
        self.assertEqual(out["phaseStates"]["apply"]["handoffStatus"], "READY")
        self.assertEqual(out["userDecisionPhaseIds"], [])
        self.assertEqual(out["completionStages"]["runtimeVerification"]["status"], "NOT_RUN")
        self.assertEqual(out["handoffExecution"], "NOT_RUN")
        self.assertEqual(out["handoffDelivery"], "NOT_RUN")
        self.assertEqual(out["readinessBasis"], "caller-scope-and-current-journal-evidence; not-authorization")

    def test_request_revision_drift_waits_for_materials_without_asking_approval(self):
        snapshot = state()
        snapshot["request"]["revision"] = "r3"
        out = self.assert_held(snapshot=snapshot, reason="request-binding-mismatch", wait_kind="materials")
        self.assertEqual(out["userDecisionPhaseIds"], [])

    def test_new_action_outside_current_scope_is_distinct(self):
        snapshot = state()
        snapshot["request"]["phaseIds"] = ["other"]
        out = self.assert_held(snapshot=snapshot, reason="request-scope-mismatch", wait_kind="user-decision")
        self.assertEqual(out["userDecisionPhaseIds"], ["apply"])

    def test_deployment_is_never_prepared_even_if_caller_lists_it(self):
        item, snapshot = handoff_phase(), state()
        item["handoff"]["action"] = "deploy"
        snapshot["request"]["actions"] = ["deploy"]
        self.assert_held(plan=[item], snapshot=snapshot, reason="unsupported-handoff-action", wait_kind="user-decision")

    def test_missing_native_journal_is_technical_review(self):
        code, out = run_update([handoff_phase()], state())
        self.assertEqual(code, 0, out)
        self.assertIsNone(out["nextPhase"])
        self.assertEqual(out["phaseStates"]["apply"]["reason"], "journal-evidence-required")
        self.assertEqual(out["userDecisionPhaseIds"], [])

    def test_independent_review_is_required(self):
        packet = journal_packet()
        packet["completionStages"]["independentAcceptance"]["status"] = "NOT_RUN"
        self.assert_held(packet=packet, reason="review-or-checks-incomplete", wait_kind="technical-review")

    def test_source_drift_is_not_repaired_by_recorded_pass(self):
        packet = journal_packet()
        packet["sourceCloseEvidence"]["files"][0]["postimageSha256"] = OTHER_SHA
        self.assert_held(packet=packet, reason="source-binding-mismatch", wait_kind="source-conflict")

    def test_current_source_validation_must_still_pass(self):
        packet = journal_packet()
        packet["sourceCloseEvidence"]["status"] = "INVALIDATED"
        self.assert_held(packet=packet, reason="source-current-evidence-incomplete", wait_kind="source-conflict")

    def test_partial_source_coverage_is_not_ready(self):
        packet = journal_packet()
        packet["sourceCloseEvidence"]["files"].append({"path": "scripts/extra.py",
            "postimageSha256": SOURCE_SHA, "verificationStatus": "PASS"})
        self.assert_held(packet=packet, reason="source-binding-mismatch", wait_kind="source-conflict")

    def test_missing_source_materials_are_not_approval(self):
        item = handoff_phase()
        item["handoff"]["sourceBindings"] = []
        self.assert_held(plan=[item], reason="handoff-source-bindings-required", wait_kind="materials")

    def test_unresolved_journal_work_is_held_without_blocking_C(self):
        packet = journal_packet()
        packet["unresolved"] = [{"status": "hold"}]
        code, out = run_update([handoff_phase(), phase("C")], state(), packet=packet)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["readyPhaseIds"], ["C"])
        self.assertEqual(out["phaseStates"]["apply"]["reason"], "journal-unresolved")

    def test_explicit_wait_is_not_cleared_by_review_PASS(self):
        self.assert_held(snapshot=state({"apply": {"waitKind": "user-decision"}}), wait_kind="user-decision")

    def test_repeated_readiness_does_not_mutate_or_execute(self):
        plan, snapshot, packet = [handoff_phase()], state(), journal_packet()
        one = run_update(plan, snapshot, packet=packet)
        two = run_update(copy.deepcopy(plan), copy.deepcopy(snapshot), packet=copy.deepcopy(packet))
        self.assertEqual(one, two)
        self.assertEqual(one[0], 0, one)
        self.assertEqual(one[1]["handoffExecution"], "NOT_RUN")

    def test_missing_scope_materials_do_not_request_user_approval(self):
        snapshot = state()
        del snapshot["request"]["targets"]
        out = self.assert_held(snapshot=snapshot, reason="request-scope-incomplete", wait_kind="materials")
        self.assertEqual(out["userDecisionPhaseIds"], [])

    def test_invalid_request_binding_types_are_materials(self):
        item, snapshot = handoff_phase(), state()
        item["handoff"]["requestRevision"] = 7
        snapshot["request"]["revision"] = 7
        self.assert_held(plan=[item], snapshot=snapshot, reason="request-binding-mismatch", wait_kind="materials")

    def test_malformed_journal_stages_only_hold_handoff_lane(self):
        packet = journal_packet()
        packet["completionStages"]["independentAcceptance"] = None
        code, out = run_update([handoff_phase(), phase("C")], state(), packet=packet)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["readyPhaseIds"], ["C"])
        self.assertEqual(out["userDecisionPhaseIds"], [])

    def test_missing_unresolved_state_is_not_silently_clear(self):
        packet = journal_packet()
        del packet["unresolved"]
        self.assert_held(packet=packet, reason="journal-unresolved-state-unknown", wait_kind="materials")


if __name__ == "__main__":
    unittest.main()
