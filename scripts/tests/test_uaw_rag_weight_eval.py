"""RAG-only learning replay with fake managed-dispatch receipts."""
from __future__ import annotations

import json
from unittest.mock import patch
import tempfile
from pathlib import Path
import sys
import unittest

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import devin_accuracy_eval as judge
import uaw_rag_weight_eval as workflow


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        working = tempfile.TemporaryDirectory()
        self.addCleanup(working.cleanup)
        self.root = Path(working.name)
        self.benchmark = self.root / "benchmark.json"
        write(self.benchmark, workflow.read_local(workflow.BENCHMARK))
        self.state = self.root / "rag-reranker/state.json"
        self.report = self.root / "rag-reranker/report.json"
        self.native = self.root / "runs"
        self.results = self.root / "results"
        for mod, name, value in ((workflow, "BENCHMARK", self.benchmark),
                                 (workflow, "DISPATCH", self.native), (judge, "DISPATCH", self.native),
                                 (workflow, "RESULTS", self.results), (judge, "RESULTS", self.results)):
            patcher = patch.object(mod, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.sent = []
        self.hold = ""

    def delegate(self, title, goal, context):
        run = f"20261116-173456-evaluation-{len(self.sent)}"
        self.sent.append(run)
        write(self.native / run / "sub-run.json", {
            "id": run, "context": context, "access": "read-only", "dryRun": False, "state": "PENDING",
            "outRel": "data/agent-handoff/devin-sub/" + run,
        })
        return {"ok": True, "run_id": run}

    def run_tick(self):
        workflow.tick(self.root, write, lambda: self.hold, self.delegate)

    def finish(self, run, artifact, native_state="DONE"):
        receipt = self.native / run / "sub-run.json"
        record = workflow.read_local(receipt)
        write(receipt, dict(record, state=native_state, modelArg="swe-2-max",
                            modelSeen="SWE-2 Max (test)", startedAt="test", endedAt="test"))
        write(self.results / run / "result.json", dict(status="DONE", **artifact))

    def complete_panels(self, *, disagreement=False):
        benchmark = workflow.read_local(self.benchmark)
        supported = {item["caseId"]: item["supported"]["text"] for item in benchmark["heldout"]}
        for index, run in enumerate(self.sent):
            receipt = workflow.read_local(self.native / run / "sub-run.json")
            packet = json.loads(receipt["context"][len("Packet "):])
            case = packet["caseId"]
            answer = {"caseId": case, "taskDigest": packet["taskDigest"]}
            for label in ("optionA", "optionB"):
                correct = packet[label]["answer"] == supported[case]
                answer[label] = {"correct": correct, "grounded": correct,
                                 "reason": "SUPPORTED" if correct else "CONTRADICTED"}
            if index >= 5:
                answer["optionA"]["answer"] = packet["optionA"]["answer"]
            if disagreement and index == 9:
                correct = not answer["optionA"]["correct"]
                answer["optionA"] = {"correct": correct, "grounded": correct,
                                     "reason": "SUPPORTED" if correct else "UNSUPPORTED"}
            self.finish(run, {"evaluation": answer})

    def test_new_update_dispatches_ten_and_reports_verified_author_once(self):
        self.run_tick()
        self.assertEqual(len(self.sent), 10)
        self.assertEqual(workflow.read_local(self.state)["weights"]["learned"], [0.6875, 0.5, 0.5])
        self.run_tick()
        self.assertFalse(self.report.exists())
        self.assertEqual(len(self.sent), 10)
        self.complete_panels()
        self.run_tick()
        self.assertEqual(len(self.sent), 11)
        self.assertFalse(self.report.exists())
        self.finish(self.sent[-1], {"telegramSummary": {
            "learning": "세 특성의 비중을 조정했습니다.",
            "remaining": "긴급 복구 예외가 남았습니다.",
            "next": "새 홀드아웃을 평가합니다.",
        }})
        self.run_tick()
        report = workflow.read_local(self.report)
        self.assertEqual(report["authorRunId"], self.sent[-1])
        self.assertEqual(report["reranker"]["baselineCorrect"], 1)
        self.assertEqual(report["reranker"]["candidateCorrect"], 4)
        self.assertEqual(report["reranker"]["deltaPp"], 60)
        self.assertEqual(report["reranker"]["feedback"][0]["topic"], "exception")
        self.run_tick()
        self.assertEqual(len(self.sent), 11)

    def test_closed_free_window_admits_no_work(self):
        self.hold = "provider_hold_or_free_window_closed"
        self.run_tick()
        self.assertFalse(self.sent)
        self.assertEqual(workflow.read_local(self.state)["lastHold"], self.hold)
        self.assertFalse(self.report.exists())

    def test_synthetic_review_never_changes_the_next_benchmark_baseline(self):
        benchmark = workflow.read_local(self.benchmark)
        previous = workflow.begin(benchmark)
        previous.update(phase="reported", score={"decision": "REVIEW_CANDIDATE"})
        write(self.state, previous)
        self.assertNotEqual(previous["weights"]["learned"], benchmark["initial"])
        benchmark["datasetId"] = "new-benchmark-same-features"
        write(self.benchmark, benchmark)
        self.run_tick()
        self.assertEqual(workflow.read_local(self.state)["weights"]["initial"], benchmark["initial"])

        # A feature-count change likewise starts from its own pinned baseline.
        write(self.state, previous)
        self.sent.clear()
        benchmark["initial"].append(0)
        for row in benchmark["training"]:
            row["supported"].append(0)
            row["distractor"].append(0)
        for row in benchmark["heldout"]:
            row["supported"]["features"].append(0)
            row["distractor"]["features"].append(0)
        write(self.benchmark, benchmark)

        self.run_tick()
        state = workflow.read_local(self.state)
        self.assertEqual(state["phase"], "judging")
        self.assertEqual(state["weights"]["initial"], benchmark["initial"])
        self.assertEqual(len(self.sent), 10)

    def test_disagreement_does_not_release_a_score(self):
        self.run_tick()
        self.complete_panels(disagreement=True)
        self.run_tick()
        self.assertEqual(workflow.read_local(self.state)["phase"], "hold")
        self.assertFalse(self.report.exists())
        self.assertEqual(len(self.sent), 10)

    def test_saved_ambiguous_reservation_does_not_resubmit(self):
        self.hold = "busy"
        self.run_tick()
        state = workflow.read_local(self.state)
        state["assignments"]["a"]["weights-01"] = "reserved"
        write(self.state, state)
        self.hold = ""
        self.run_tick()
        self.assertFalse(self.sent)
        self.assertEqual(workflow.read_local(self.state)["phase"], "hold")


    def test_archived_judge_receipts_bind_to_owned_native_process(self):
        native = self.root / "tools/devin-sub/runs"
        run = "20261116-173456-evaluation-archive"
        brief = native / run / f"PASTE_DEVIN_codexsub-{run}.txt"
        live = native.parents[1] / "devin-dispatch/runs" / run
        archive = live.parent / "_archive/codexsub" / live.name
        record = {
            "id": run, "access": "read-only", "dryRun": False, "state": "NEEDS_CONFIRM",
            "runDir": str(live), "brief": str(brief), "pid": 24, "modelArg": "swe-2-max",
            "modelSeen": "SWE-2 Max", "startedAt": "start", "endedAt": "end",
        }
        verdict = {"status": "passed", "exitCode": 0, "verificationExitCode": 0,
                   "processExit": {"confirmed": True, "scope": "launched_process", "pid": 25}}
        write(native / run / "sub-run.json", record)
        write(archive / "meta.json", {"runDir": str(live), "brief": str(brief), "pid": 24})
        write(archive / "runner-summary.json", verdict)
        write(archive / "runner-output/run.json", dict(verdict, scope="devin-dispatch", pid=25))
        write(archive / "uaw-evidence.json", {
            "readOnly": True, "mode": "enforce", "action": "evidence", "kind": "devin",
            "runDir": str(live), "hasFileLineCitation": False, "verdictIn": "DONE",
            "verdictOut": "EXITED_UNVERIFIED",
        })
        with patch.object(workflow, "DISPATCH", native):
            self.assertEqual(workflow.ready_run(run, judge=True), "NEEDS_CONFIRM")
            self.assertIsNone(workflow.ready_run(run))
            write(archive / "runner-output/run.json", dict(verdict, scope="devin-dispatch", pid=26))
            with self.assertRaisesRegex(ValueError, "unbound_dispatch_exit"):
                workflow.ready_run(run, judge=True)


if __name__ == "__main__":
    unittest.main()
