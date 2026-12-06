"""Offline regression checks for the scheduled AutoLearn coordinator."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import uaw_autolearn_boot as boot
import uaw_rag_weight_eval as rag_evaluation


class DispatchPolicyTest(unittest.TestCase):
    def test_relocated_archive_bypasses_empty_compatibility_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tools = root / 'tools'
            base = tools / 'devin-dispatch/runs'
            original = base / 'research-run'
            archived = base / '_archive/codexsub/research-run'
            (archived / 'runner-output').mkdir(parents=True)
            storage = root / 'physical-archive'
            moved = storage / 'codexsub/research-run'
            moved.mkdir(parents=True)
            boot.save(moved / 'meta.json', {'runDir': str(original)})
            with patch.object(boot, 'TOOLS', tools), patch.object(
                    boot, 'DEVIN_ARCHIVE', storage, create=True):
                self.assertEqual(moved, boot.devin_handle(original, base))
                boot.save(moved / 'meta.json', {'runDir': str(base / 'other-run')})
                self.assertIsNone(boot.devin_handle(original, base))

    def test_complete_legacy_archive_keeps_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = root / 'devin-dispatch/runs'
            original = base / 'research-run'
            archived = base / '_archive/codexsub/research-run'
            archived.mkdir(parents=True)
            boot.save(archived / 'meta.json', {'runDir': str(original)})
            with patch.object(boot, 'TOOLS', root):
                self.assertEqual(archived, boot.devin_handle(original, base))
                self.assertIsNone(boot.devin_handle(root / 'outside/research-run', base))

    def test_research_brief_shares_intake_scope_for_all_four_topics(self):
        fixtures = {
            'rag': 'document retrieval',
            'llm': 'large language model',
            'ai-evaluation': 'model monitoring',
            'ai-agents': 'tool-use',
        }
        self.assertEqual(fixtures.keys(), boot.refinement.TOPICS.keys())
        method_question = 'Does the filtering method improve recall?'
        claim = 'The filtering method raised recall by 8 points on the synthetic benchmark.'
        reply = subprocess.CompletedProcess([], 0, '{"ok":true,"run_id":"fixture-run"}', '')
        with patch.object(boot, 'process', return_value=reply) as call:
            for topic, term in fixtures.items():
                with self.subTest(topic=topic):
                    self.assertEqual(boot.refinement.quality_reason(topic, method_question, claim), 'out-of-scope')
                    scoped_question = f'Does the filtering method improve recall in {term}?'
                    self.assertEqual(boot.refinement.quality_reason(topic, scoped_question, claim), '')
                    boot.submit_devin(topic, '2026-11-15', '20261115-02')
                    args = call.call_args.args[0]
                    goal = args[args.index('--goal') + 1]
                    self.assertIn(boot.refinement.TOPICS[topic][1], goal)
                    self.assertIn('If the source does not support the topic connection, omit the card.', goal)

    def test_new_cycle_changes_request_and_restart_is_idempotent(self):
        goals = []
        reply = subprocess.CompletedProcess([], 0, '{"ok":true,"run_id":"fixture-run"}', '')
        with patch.object(boot, 'process', return_value=reply) as call:
            for cycle in ('20261115-02', '20261115-02', '20261115-03'):
                boot.submit_devin('llm', '2026-11-15', cycle)
                args = call.call_args.args[0]
                goals.append(args[args.index('--goal') + 1])
        self.assertEqual(goals[0], goals[1])
        self.assertNotEqual(goals[0], goals[2])

    def test_feedback_is_bounded_public_paper_identity(self):
        papers = [f'https://arxiv.org/abs/2611.{number:05}' for number in range(12)]
        reply = subprocess.CompletedProcess([], 0, '{"ok":true,"run_id":"fixture-run"}', '')
        with patch.object(boot, 'process', return_value=reply) as call:
            boot.submit_devin('llm', '2026-11-15', '20261115-03', True,
                              papers + ['PRIVATE', 'https://example.org/private', None])
            args = call.call_args.args[0]
            goal = args[args.index('--goal') + 1]
        self.assertNotIn('PRIVATE', goal)
        self.assertNotIn('example.org/private', goal)
        self.assertEqual(sum(paper in goal for paper in papers), 8)
        self.assertIn('Last cycle had weak or duplicate evidence', goal)

    def probe(self, reply, research=False):
        config = {"tfFallback": {"enabled": True, "scopeOwners": ["*"]}}
        with patch.object(boot, "load", return_value=config), patch.object(boot, "process", return_value=reply) as call:
            result = boot.dispatch_policy(research=research)
        return result, call

    def test_review_uses_scoped_codex_policy_without_disabling_global_fallback(self):
        reply = subprocess.CompletedProcess([], 0, '{"autoLearnScopedNoRelaunch":true}', '')
        result, call = self.probe(reply)
        self.assertEqual(result, '')
        self.assertEqual(call.call_count, 1)
        self.assertTrue(str(call.call_args.args[0][-2]).replace('\\', '/').endswith('codex-dispatch/codex_dispatch.ps1'))

    def test_review_requires_valid_positive_policy_receipt(self):
        for code, output in ((1, ''), (0, 'invalid'), (0, '{}'), (0, '{"autoLearnScopedNoRelaunch":false}')):
            with self.subTest(code=code, output=output):
                result, call = self.probe(subprocess.CompletedProcess([], code, output, ''))
                self.assertTrue(result)
                self.assertEqual(call.call_count, 1)

    def test_review_policy_provider_limit_is_not_retried(self):
        for code in (401, 403, 429):
            with self.subTest(code=code), patch.object(boot, 'load', return_value={}), patch.object(
                    boot, 'process', side_effect=boot.ProviderLimit(f'http-{code}')) as call:
                with self.assertRaises(boot.ProviderLimit):
                    boot.dispatch_policy(research=False)
                self.assertEqual(call.call_count, 1)


class AutoLearnTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name)
        self.state_path = self.workspace / "state.json"
        self.clock = dt.datetime(2026, 11, 15, 12, tzinfo=boot.KST)
        self.api = self.mock("api_status", return_value={"http": 404})
        self.policy = self.mock("dispatch_policy", return_value="")
        self.catalog = self.mock("free_model", return_value=True)
        self.dispatch = self.mock("submit_devin", side_effect=self.research_receipt)
        self.reviews = self.mock("submit_sol")
        self.tools = self.workspace / "tools"
        self.root = self.workspace / "project"
        self.mock("TOOLS", new=self.tools)
        self.mock("ROOT", new=self.root)

    def mock(self, name, **options):
        mocker = patch.object(boot, name, **options)
        self.addCleanup(mocker.stop)
        return mocker.start()

    @staticmethod
    def research_receipt(topic, day, cycle, retry=False, seen_papers=(), *, model=None):
        return {"ok": True, "run_id": f"fixture-{topic}-{cycle}"}

    def tick(self, state):
        with patch.object(boot, "now", return_value=self.clock):
            boot.tick(state, self.state_path, self.workspace)
        return state

    def test_invalid_optional_rag_input_still_runs_main_cycle(self):
        invalid = self.write(self.workspace / "benchmark.json", {"schema": "invalid", "initial": [0.5]})
        with patch.object(boot, "WORK", self.workspace), patch.object(rag_evaluation, "BENCHMARK", invalid), \
                patch.object(boot, "advance") as main, patch.object(boot, "process") as launch, \
                redirect_stderr(io.StringIO()) as messages:
            self.tick({})
        main.assert_called_once()
        launch.assert_not_called()
        self.assertIn("invalid_rag_benchmark", messages.getvalue())

    def test_optional_rag_dispatch_rate_limit_stops_main_cycle(self):
        refusal = subprocess.CompletedProcess([], 1, '{"ok":false,"reason":"HTTP 429"}', "")
        with patch.object(boot, "WORK", self.workspace), patch.object(boot, "advance") as main, \
                patch.object(boot, "process", return_value=refusal) as launch:
            state = self.tick({})
        main.assert_not_called()
        launch.assert_called_once()
        self.assertTrue(state["providerStopped"])
        self.assertEqual(state["phase"], "stopped")

    def status(self, state):
        return boot.worker_status(state, self.clock)

    def shift(self, *, minutes=0, days=0):
        self.clock += dt.timedelta(minutes=minutes, days=days)

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        boot.save(path, data)
        return path

    def research_status(self, run_id, receipt):
        return self.write(self.tools / "devin-sub/runs" / run_id / "sub-run.json", receipt)

    def sol_receipt(self, cards, cycle, folder, review_name, model="gpt-6.1-sol"):
        brief, tag = boot.review_target(folder, cycle, review_name)
        brief.write_bytes(b"synthetic public review")
        run_dir = self.root / "var/grokbot-codex-runs" / (tag + "-fixture")
        run_dir.mkdir(parents=True)
        self.write(run_dir / "meta.json",
                   {"model": model, "effort": "ultra", "profile": "cli", "brief": str(brief),
                    "runDir": str(run_dir), "briefHash": hashlib.sha256(brief.read_bytes()).hexdigest()[:16]})
        self.write(run_dir / "summary.json", {"model": model, "childExit": 0})
        verdict = {"approved": [boot.review_key(card) for card in cards], "retry": [], "conflict": [],
                   "evidenceSha256": boot.review_digest(cards)}
        (run_dir / "last_message.md").write_text("REVIEW_JSON: " + json.dumps(verdict), encoding="utf-8")
        (run_dir / "exit_code.txt").write_text("0", encoding="utf-8")
        return {"ok": True, "runDir": str(run_dir)}

    def research_card_receipt(self, run_id, row):
        url = row["url"]
        directory = self.tools / "devin-dispatch/runs" / run_id
        self.research_status(run_id, {"state": "DONE", "runDir": str(directory)})
        directory.mkdir(parents=True)
        (directory / "exit_code.txt").write_text("0", encoding="utf-8")
        calls = [{"tool_call_id": "s", "function_name": "web_search"},
                 {"tool_call_id": "f", "function_name": "webfetch", "arguments": {"url": url}}]
        results = [{"source_call_id": "s", "content": "Public results"},
                   {"source_call_id": "f", "content": "Public document"}]
        self.write(directory / "conversation.export",
                   {"agent": {"model_name": "SWE-2.1 Max"},
                    "steps": [{"tool_calls": calls, "observation": {"results": results}}]})
        self.write(self.root / "data/agent-handoff/devin-sub" / run_id / "result.json",
                   {"status": "DONE", "evidenceCards": [row]})

    def row(self, serial, question, claim):
        return {"url": f"https://arxiv.org/abs/2611.{serial:05}", "observedOn": self.clock.date().isoformat(),
                "question": question, "claim": claim}

    def test_legacy_terminal_becomes_eligible_on_same_day(self):
        state = {"schemaVersion": 2, "day": "2026-11-15", "cycle": "20261115",
                 "phase": "staged", "cycleStartedAt": "2026-11-15T10:00:00+09:00",
                 "elapsedSeconds": 1200, "crossVerdict": {"fixture": "previous-cycle"}}
        self.tick(state)
        self.assertEqual((state["cycle"], state["phase"], self.dispatch.call_count),
                         ("20261115-02", "research", 4))
        self.assertIsNone(state["crossVerdict"])

    @patch.object(boot, "DAILY_CYCLE_LIMIT", 4)
    def test_cooldown_restart_and_daily_cap(self):
        state = self.tick({})
        self.assertEqual(state["cycle"], "20261115-01")
        persisted = boot.load(self.state_path)
        self.assertEqual(self.tick(persisted)["cycle"], state["cycle"])
        self.assertEqual(self.dispatch.call_count, 4)
        self.catalog.assert_called_once()
        for suffix in (2, 3, 4):
            clock = self.clock
            persisted.update(phase="staged", cycleFinishedAt=clock.isoformat())
            self.shift(minutes=29)
            self.assertEqual(self.tick(persisted)["cycle"], f"20261115-{suffix - 1:02}")
            self.assertEqual(self.status(persisted)["nextEligibleAt"], (clock + boot.CYCLE_COOLDOWN).isoformat())
            self.shift(minutes=1)
            self.assertEqual(self.tick(persisted)["cycle"], f"20261115-{suffix:02}")
        persisted.update(phase="staged", cycleFinishedAt=self.clock.isoformat())
        self.shift(minutes=30)
        self.tick(persisted)
        self.assertEqual(self.status(persisted)["eligibilityReason"], "daily-cycle-limit")
        self.assertEqual(self.status(persisted)["nextEligibleAt"], "2026-11-16T00:00:00+09:00")
        self.assertEqual(self.dispatch.call_count, 16)
        self.assertEqual(self.status(persisted)["cumulativeMetrics"]["researchRuns"], 16)
        self.clock = dt.datetime(2026, 11, 16, tzinfo=boot.KST)
        self.assertEqual(self.tick(persisted)["cycle"], "20261116-01")

    def test_existing_directories_prevent_cycle_identity_reuse(self):
        (self.workspace / "20261115").mkdir()
        (self.workspace / "20261115-03").mkdir()
        state = self.tick({})
        self.assertEqual(state["cycle"], "20261115-04")
        self.assertEqual(self.dispatch.call_count, 4)

    def test_actual_cap_spans_full_day_and_empty_cycles_back_off(self):
        self.assertEqual((boot.CYCLE_COOLDOWN, boot.DAILY_CYCLE_LIMIT),
                         (dt.timedelta(minutes=30), 48))
        state = self.tick({})
        state.update(phase="quarantined", cycleFinishedAt=self.clock.isoformat())
        self.shift(minutes=30)
        self.tick(state)
        self.assertEqual(self.status(state)["eligibilityReason"], "empty-generation-cooldown")
        self.assertEqual(self.status(state)["nextEligibleAt"], "2026-11-15T13:00:00+09:00")
        (self.workspace / "20261115-48").mkdir()
        self.shift(minutes=30)
        self.tick(state)
        self.assertEqual(self.status(state)["eligibilityReason"], "daily-cycle-limit")
        self.assertEqual(self.dispatch.call_count, 4)

    def test_concurrent_worker_respects_cycle_lock(self):
        started, release = threading.Event(), threading.Event()

        def submit(topic, day, cycle, retry=False, seen_papers=(), *, model=None):
            started.set()
            if not release.wait(5):
                raise TimeoutError("fixture did not release launch")
            return self.research_receipt(topic, day, cycle, retry)

        self.dispatch.side_effect = submit
        with patch.object(boot, "now", return_value=self.clock), ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(boot.run_cycle, self.workspace)
            try:
                self.assertTrue(started.wait(5))
                second = pool.submit(boot.run_cycle, self.workspace)
                self.assertEqual(second.result(timeout=5), {"phase": "busy"})
            finally:
                release.set()
            self.assertEqual(first.result(timeout=5)["cycle"], "20261115-01")
        self.assertEqual(self.dispatch.call_count, 4)
        self.catalog.assert_called_once()

    def test_interrupted_later_reservation_fences_earlier_missing_topics(self):
        state = {"day": "2026-11-15", "cycle": "20261115", "phase": "research", "schemaVersion": 2,
                 "jobs": {"ai-agents": {"phase": "reserved"}}}
        for _ in range(2):
            self.tick(state)
            self.shift(days=1)
        self.assertEqual((state["phase"], state["reason"]), ("delivery-unknown", "devin-dispatch-interrupted"))
        self.assertIsNone(self.status(state)["nextEligibleAt"])
        self.dispatch.assert_not_called()
        self.api.assert_not_called()

    def test_unknown_dispatch_is_never_relaunched(self):
        self.dispatch.side_effect = None
        self.dispatch.return_value = {"ok": False, "reason": "missing-receipt"}
        with patch.object(boot, "now", return_value=self.clock):
            start = boot.run_cycle(self.workspace)
        self.shift(days=2)
        with patch.object(boot, "now", return_value=self.clock):
            after = boot.run_cycle(self.workspace)
        self.assertEqual(start["phase"], "delivery-unknown")
        self.assertEqual(after["reason"], start["reason"])
        self.assertIsNone(after["nextEligibleAt"])
        self.dispatch.assert_called_once()

    def test_product_auth_limit_stops_without_retry(self):
        for code in (401, 403, 429):
            with self.subTest(http=code):
                self.api.reset_mock()
                self.api.return_value = {"http": code}
                state = self.tick({})
                self.tick(state)
                self.assertEqual(state["reason"], "product-access-stopped")
                self.assertIsNone(self.status(state)["nextEligibleAt"])
                self.api.assert_called_once()
        self.dispatch.assert_not_called()
        self.catalog.assert_not_called()

    def test_bound_provider_limit_is_seen_before_launching_missing_topics(self):
        run_id = "fixture-ratelimit-001"
        self.research_status(run_id, {"state": "FAILED", "reason": "HTTP 429"})
        state = {"day": "2026-11-15", "cycle": "20261115", "phase": "research", "schemaVersion": 2,
                 "jobs": {"ai-agents": {"phase": "submitted", "runId": run_id}}}
        self.tick(state)
        self.shift(minutes=40)
        self.tick(state)
        self.assertEqual((state["phase"], state["reason"]), ("stopped", "devin-provider-limit"))
        self.dispatch.assert_not_called()
        self.catalog.assert_not_called()
        with self.assertRaises(boot.ProviderLimit):
            boot.dispatch_reply(subprocess.CompletedProcess([], 1, "", "HTTP 403"))
        with self.assertRaises(boot.ProviderLimit):
            boot.dispatch_reply(subprocess.CompletedProcess([], 0, '{"status":429}', ""))

    def test_native_rejection_and_cancellation_are_not_evidence(self):
        url = "https://arxiv.org/abs/2611.00101"
        trace = self.workspace / "native-permission.export"
        calls = [{"tool_call_id": "rejected", "function_name": "webfetch", "arguments": {"url": url}},
                 {"tool_call_id": "canceled", "function_name": "webfetch", "arguments": {"url": url + "v2"}}]
        outputs = [{"source_call_id": "rejected", "content": "Tool execution was rejected by the user."},
                   {"source_call_id": "canceled", "content": "Tool call canceled because another tool call was rejected."}]
        row = {"agent": {"model_name": "SWE-2 Max"}, "steps": [
            {"tool_calls": calls, "observation": {"results": outputs[1:]}}]}
        self.write(trace, row)
        self.assertEqual(boot.web_receipt(trace), ("swe-2-max", set(), False))
        row["steps"][0]["observation"]["results"] = outputs
        row["agent"]["extra"] = {"permission_mode": "Normal"}
        self.write(trace, row)
        diagnostics = {}
        with self.assertRaises(PermissionError):
            boot.web_receipt(trace, diagnostics=diagnostics)
        self.assertEqual(diagnostics, {"nativePermissionMode": "normal"})
        row["agent"]["extra"]["permission_mode"] = "unrecognized-fixture-value"
        self.write(trace, row)
        with self.assertRaises(PermissionError):
            boot.web_receipt(trace, diagnostics=diagnostics)
        self.assertEqual(diagnostics, {"nativePermissionMode": "UNKNOWN"})

    def test_native_rejection_holds_a_bound_needs_confirm_cycle(self):
        state = self.tick({})
        run_id = state["jobs"]["rag"]["runId"]
        row = self.row(101, "How was RAG measured on multilingual documents?",
                       "The benchmark measured 51 percent recall after document retrieval.")
        self.research_card_receipt(run_id, row)
        run_dir = self.tools / "devin-dispatch/runs" / run_id
        self.research_status(run_id, {"state": "NEEDS_CONFIRM", "runDir": str(run_dir)})
        trace = run_dir / "conversation.export"
        data = boot.load(trace)
        data["agent"]["extra"] = {"permission_mode": "normal"}
        data["steps"][0]["observation"]["results"][1]["content"] = "Tool execution was rejected by the user."
        boot.save(trace, data)
        with patch.object(boot, "primary_abstract") as fetch:
            for _ in range(2):
                self.shift(minutes=40)
                with patch.object(boot, "now", return_value=self.clock):
                    status = boot.run_cycle(self.workspace)
            fetch.assert_not_called()
        self.assertEqual((status["phase"], status["evidenceGap"]),
                         ("stopped", "native-tool-confirmation-required"))
        self.assertEqual(status["metrics"]["rejectionCounts"], {"native-collection-permission-denied": 1})
        self.assertEqual(status["metrics"]["nativePermissionModes"], {"normal": 1, "UNKNOWN": 3})
        self.assertIsNone(status["nextEligibleAt"])
        self.assertEqual(self.dispatch.call_count, 4)
        self.reviews.assert_not_called()

    def test_exit_zero_and_done_without_result_is_incomplete(self):
        state = self.tick({})
        run_id = state["jobs"]["rag"]["runId"]
        row = self.row(101, "How was RAG measured on multilingual documents?",
                       "The benchmark measured 51 percent recall after document retrieval.")
        self.research_card_receipt(run_id, row)
        (self.root / "data/agent-handoff/devin-sub" / run_id / "result.json").unlink()
        state = self.tick(boot.load(self.state_path))
        status = self.status(state)
        metrics = status["metrics"]
        self.assertEqual((metrics["agentDoneReceipts"], metrics["completedResearchRuns"], metrics["stagedRows"]),
                         (1, 0, 0))
        self.assertEqual(metrics["rejectionCounts"], {"devin-result-missing": 1})
        self.reviews.assert_not_called()

    def test_free_gate_checks_once_per_day_and_calendar_continuity(self):
        self.catalog.return_value = False
        state = self.tick({})
        self.shift(minutes=5)
        self.tick(state)
        self.assertEqual(self.status(state)["eligibilityReason"], "account-model-unconfirmed")
        self.assertEqual(self.status(state)["nextEligibleAt"], "2026-11-16T00:00:00+09:00")
        self.catalog.assert_called_once()
        self.clock = dt.datetime(2026, 12, 1, tzinfo=boot.KST)
        self.tick(state)
        self.assertEqual(self.status(state)["eligibilityReason"], "account-model-unconfirmed")
        self.assertEqual(self.status(state)["nextEligibleAt"], "2026-12-02T00:00:00+09:00")
        self.assertEqual(self.catalog.call_count, 2)
        self.shift(minutes=5)
        self.tick(state)
        self.assertEqual(self.catalog.call_count, 2)
        self.dispatch.assert_not_called()
        self.catalog.return_value = True
        self.shift(days=1)
        self.tick(state)
        self.assertEqual((state["cycle"], state["phase"]), ("20261202-01", "research"))
        self.assertEqual(self.catalog.call_count, 3)
        self.assertEqual(self.dispatch.call_count, 4)

    def test_migrated_waiting_state_preserves_existing_catalog_cooldown(self):
        state = {"day": "2026-11-14", "cycle": "20261114", "phase": "waiting-free-model", "schemaVersion": 2,
                 "catalogCheckedOn": "2026-11-15", "acceptedCount": 1}
        self.tick(state)
        self.dispatch.assert_not_called()
        self.assertEqual(self.status(state)["eligibilityReason"], "account-model-unconfirmed")
        self.shift(days=1)
        self.tick(state)
        self.assertEqual(state["cycle"], "20261116-01")

    def test_history_dedupes_paper_versions_before_fetch(self):
        first = self.row(101, "How was RAG measured on multilingual documents?",
                         "The benchmark measured 51 percent recall after document retrieval.")
        old = dict(first, url=first["url"] + "v1", topic="rag",
                   candidateId=boot.refinement.candidate_id("rag", first["claim"]),
                   researchRunId="fixture-history-001")
        source = self.write(self.workspace / "20261114/reviewed.json",
                            {"cycle": "20261114", "candidates": [old], "sha256": boot.review_digest([old]),
                             "reviewRunIds": ["fixture-primary-001", "fixture-cross-001"]})
        time = (self.clock - dt.timedelta(days=1)).timestamp()
        os.utime(source, (time, time))
        state = self.tick({})
        self.assertEqual(state["lastSuccessfulGenerationAt"], "2026-11-14T12:00:00+09:00")
        self.assertEqual(self.status(state)["cumulativeMetrics"]["stagedRows"], 1)
        updated = dict(first, url=first["url"] + "v2", question="What RAG benchmark reranking test varied?",
                       claim="The reranking benchmark varied latency across document sizes.")
        result, urls = {"evidenceCards": [updated]}, {updated["url"]}
        with patch.object(boot, "primary_abstract",
                          return_value="The RAG benchmark measured 51 percent recall after document "
                                       "retrieval and the reranking benchmark varied latency across "
                                       "document sizes.") as fetch:
            cards, rows, rejects = boot.collect_cards(result, "rag", state["day"], urls,
                                                      dict(state, schemaVersion=2))
            self.assertEqual((len(cards), rows, rejects, fetch.call_count), (1, 1, {}, 1))
            fetch.reset_mock()
            cards, rows, rejects = boot.collect_cards(result, "rag", state["day"], urls, state)
            self.assertEqual((cards, rows, rejects), ([], 1, {"duplicate-primary-paper": 1}))
            fetch.assert_not_called()
        print("history fixture: primary fetches 1 -> 0, duplicate-primary-paper=1")

    def test_topic_budget_prefers_measured_findings_with_same_inputs(self):
        rows = [
            self.row(101, "Which setup did the RAG benchmark examine?",
                     "The benchmark compared document retrieval with query rewriting."),
            self.row(102, "How much did RAG recall improve with a reranker?",
                     "The reranking benchmark measured 12 points higher recall."),
            self.row(103, "How was RAG latency measured with a cache?",
                     "The benchmark measured latency at 32 concurrent requests."),
        ]
        urls = {row["url"] for row in rows}
        supported_abstract = ("The RAG evaluation benchmark compared document retrieval with query rewriting, "
                              "measured 12 points higher reranking recall, and measured latency at 32 "
                              "concurrent requests.")
        with patch.object(boot, "primary_abstract", return_value=supported_abstract) as fetch:
            cards, total, rejects = boot.collect_cards({"evidenceCards": rows}, "rag", self.clock.date().isoformat(),
                                                       urls, {"schemaVersion": 2, "jobs": {}})
            self.assertEqual((len(cards), total, rejects, fetch.call_count), (3, 3, {}, 3))
            fetch.reset_mock()
            cards, total, rejects = boot.collect_cards({"evidenceCards": rows}, "rag", self.clock.date().isoformat(),
                                                       urls, {"schemaVersion": 3, "jobs": {}})
            self.assertEqual([card["url"] for card in cards], [rows[1]["url"], rows[2]["url"]])
            self.assertEqual((total, rejects, fetch.call_count), (3, {"topic-review-limit": 1}, 2))
        print("topic fixture: primary fetches and review inputs 3 -> 2, topic-review-limit=1")

    def test_supported_effect_beats_model_version_digit(self):
        strong = self.row(101, "How much does RAG reranking improve retrieval recall?",
                          "RAG reranking improved held-out recall by twelve percentage points over the baseline.")
        weak = dict(strong, claim="RAG benchmark discussed latency when evaluating Llama 3")
        for rows in ([strong, weak], [weak, strong]):
            with self.subTest(order=rows[0]["claim"]), patch.object(
                    boot, "primary_abstract",
                    return_value="The RAG reranking benchmark improved held-out recall by twelve percentage "
                                 "points over the baseline."):
                cards, _, _ = boot.collect_cards({"evidenceCards": rows}, "rag", self.clock.date().isoformat(),
                                                {strong["url"]}, {"schemaVersion": 3, "jobs": {}})
                self.assertEqual([card["claim"] for card in cards], [strong["claim"]])

    def test_native_receipt_wrappers_and_order_preserve_failure(self):
        url = "https://arxiv.org/abs/2611.01234"
        fetch = {"tool_call_id": "f", "function_name": "webfetch", "arguments": {"url": url}}
        cases = [("Tool execution was rejected", boot.NativeCollectionDenied),
                 ({"error": "Tool execution was rejected by the user"}, boot.NativeCollectionDenied),
                 ('{"error":"Tool execution was rejected by the user"}', boot.NativeCollectionDenied),
                 ("Result: HTTP 429 too many requests", boot.ProviderLimit),
                 ({"error": {"code": 403, "message": "Forbidden"}}, boot.ProviderLimit)]
        for content, expected in cases:
            for reordered in (False, True):
                with self.subTest(content=content, reordered=reordered):
                    observation = {"observation": {"results": [{"source_call_id": "f", "content": content}]}}
                    steps = [observation, {"tool_calls": [fetch]}] if reordered else [dict(observation, tool_calls=[fetch])]
                    with patch.object(boot, "load", return_value={"steps": steps}), self.assertRaises(expected):
                        boot.web_receipt(None)
        for content, succeeds in [("Tool call was canceled", False), ("Tool call cancellation", False),
                                  ({"unknown": "untyped output"}, False),
                                  ("Study was rejected by reviewers; rate limit values were listed.", True),
                                  ("Primary document", True)]:
            with self.subTest(content=content):
                step = {"tool_calls": [fetch], "observation": {"results": [{"source_call_id": "f", "content": content}]}}
                with patch.object(boot, "load", return_value={"steps": [step]}):
                    self.assertEqual(url in boot.web_receipt(None)[1], succeeds)

    def test_new_primary_pins_6_2_before_launch(self):
        state = {"cycle": "20261118-99"}
        folder = self.workspace / state["cycle"]
        folder.mkdir()

        def record_model(cards, cycle, folder, role, model):
            self.assertEqual(boot.load(self.state_path)["reviewModel"], "gpt-6.2-sol")
            return self.sol_receipt(cards, cycle, folder, role, model)

        self.reviews.side_effect = record_model
        boot.dispatch_review(state, self.state_path, folder, [], "review")
        self.assertEqual(state["reviewModel"], "gpt-6.2-sol")
        self.assertEqual(state["review"]["phase"], "submitted")
        self.reviews.assert_called_once_with([], state["cycle"], folder, "review", "gpt-6.2-sol")

    def test_old_primary_keeps_cross_on_6_1(self):
        state = {"cycle": "20261118-99", "primaryRunId": "legacy-primary"}
        folder = self.workspace / state["cycle"]
        folder.mkdir()
        self.reviews.side_effect = self.sol_receipt
        boot.dispatch_review(state, self.state_path, folder, [], "cross")
        self.assertEqual(state["reviewModel"], "gpt-6.1-sol")
        self.reviews.assert_called_once_with([], state["cycle"], folder, "cross", "gpt-6.1-sol")

    def test_expected_model_rejects_corrupt_pins(self):
        with self.assertRaisesRegex(ValueError, "invalid-review-model"):
            boot.expected_review_model({"reviewModel": "unknown-model"})

    def test_explicit_actual_model_mismatch_quarantines_review(self):
        state = self.tick({})
        folder = self.workspace / state["cycle"]
        reply = self.sol_receipt([], state["cycle"], folder, "review", "gpt-6.2-sol")
        meta = Path(reply["runDir"]) / "meta.json"
        metadata = boot.load(meta)
        metadata["modelCheck"] = {"state": "ALERT", "actual": "gpt-6.1-sol"}
        self.write(meta, metadata)
        state.update(phase="review", reviewModel="gpt-6.2-sol", review={
            "phase": "submitted", "runDir": reply["runDir"], "evidenceSha256": boot.review_digest([]),
        })
        self.tick(state)
        self.assertEqual(state["phase"], "quarantined")
        self.assertEqual(state["reason"], "sol-review-unavailable")

    def test_primary_veto_stops_before_cross_review(self):
        state = self.tick({})
        jobs = {
            "llm": {"phase": "collected", "cards": [{"topic": "llm", "cardId": "retry-key"}]},
            "rag": {"phase": "collected", "cards": [{"topic": "rag", "cardId": "conflict-key"}]},
            "ai-agents": {"phase": "empty", "reason": "uncollected"},
        }
        state.update(phase="cross-ready", jobs=jobs, primaryRunId="primary-fixture",
                     primaryVerdict={"approved": [], "retry": ["retry-key"], "conflict": ["conflict-key"]})
        self.tick(state)
        self.assertEqual(state["reason"], "primary-review-no-approvals")
        self.assertEqual(self.status(state)["metrics"]["rejectionCounts"], {"judge-rejected": 1, "conflict": 1})
        self.assertFalse((self.workspace / state["cycle"] / "reviewed.json").exists())
        self.reviews.assert_not_called()
        self.assertEqual(state["retryTopics"], ["ai-agents", "llm"])

    def test_cross_omits_only_primary_conflict_and_recovers_reserved_scope(self):
        state = self.tick({})
        observe = self.clock.date().isoformat()
        approved = dict(self.row(101, "What recall did RAG measure in retrieval?",
                                 "The RAG benchmark measured 51 percent recall."),
                        topic="rag", cardId="approved", primaryAbstract="The RAG benchmark measured 51 percent recall.")
        conflict = dict(self.row(102, "What latency did the RAG retrieval benchmark measure?",
                                 "The RAG benchmark measured 20 milliseconds of latency."),
                        topic="rag", cardId="conflict", primaryAbstract="The RAG benchmark measured 20 milliseconds of latency.")
        retry = dict(self.row(103, "What accuracy did the RAG retrieval benchmark measure?",
                              "The RAG benchmark measured 65 percent answer accuracy."),
                     topic="rag", cardId="retry", primaryAbstract="The RAG benchmark measured 65 percent answer accuracy.")
        cards = [approved, conflict, retry]
        state.update(phase="cross-ready", primaryRunId="primary-fixture", reviewModel="gpt-6.2-sol",
                     jobs={"rag": {"phase": "collected", "cards": cards, "evidenceResultObserved": True,
                                   "runId": "research-fixture", "candidateRows": 3}},
                     primaryVerdict={"approved": ["approved"], "conflict": ["conflict"], "retry": ["retry"],
                                     "evidenceSha256": boot.review_digest(cards)})
        self.reviews.side_effect = self.sol_receipt
        self.tick(state)
        submitted = state["cross"].copy()
        self.assertEqual(self.reviews.call_args.args[0], [approved, retry])
        # Crash after provider launch, before recording the returned directory.
        recovered = boot.load(self.state_path)
        self.assertEqual(recovered["cross"]["phase"], "reserved")
        with patch.object(boot, "recover_sol", return_value=submitted["runDir"]):
            self.tick(recovered)
        self.reviews.assert_called_once()
        self.assertEqual(recovered["cross"]["evidenceSha256"], boot.review_digest([approved, retry]))
        self.assertEqual(recovered["phase"], "staged")
        artifact = boot.load(self.workspace / state["cycle"] / "reviewed.json")
        self.assertEqual([row["observedOn"] for row in artifact["candidates"]], [observe])
        self.assertEqual({row["cardId"]: row["reason"] for row in artifact["quarantined"]},
                         {"conflict": "conflict", "retry": "judge-rejected"})
        self.assertEqual(self.status(recovered)["quantifiedLearning"]["harmony"]["reviewerAgreement"]["denominator"], 2)

    def test_topic_aliases_preserve_scope_guards(self):
        quality = boot.refinement.quality_reason
        self.assertEqual(quality("ai-evaluation", "What did the LLM evaluation measure?",
                                 "The benchmark measured accuracy across six held-out tasks.",
                                 "The LLM evaluation measured accuracy."), "")
        self.assertEqual(quality("ai-agents", "How did LLM function calling affect the benchmark?",
                                 "The benchmark measured function calling errors for LLMs.",
                                 "The LLM function-calling benchmark measured errors."), "")
        self.assertEqual(quality("ai-agents", "How did function calling affect this code?",
                                 "The benchmark measured function calling latency in a sorting program."),
                         "out-of-scope")

    def test_verified_receipts_stage_once_and_status_distinguishes_product_use(self):
        self.mock("primary_abstract", return_value="The RAG benchmark measured 51 percent recall.")
        self.reviews.side_effect = self.sol_receipt
        state = self.tick({})
        self.assertEqual(self.status(state)["metrics"]["completedResearchRuns"], 0)
        self.assertEqual(self.status(state)["metrics"]["pendingResearchRuns"], 4)
        row = self.row(101, "How was RAG measured on multilingual documents?",
                       "The benchmark measured 51 percent recall after document retrieval.")
        for topic, job in state["jobs"].items():
            if topic == "rag":
                self.research_card_receipt(job["runId"], row)
            else:
                self.research_status(job["runId"], {"state": "FAILED"})
        for phase in ("review", "cross-ready", "cross"):
            self.shift(minutes=5)
            with patch.object(boot, "now", return_value=self.clock):
                self.assertEqual(boot.run_cycle(self.workspace)["phase"], phase)
        self.assertEqual(self.reviews.call_count, 2)
        state = boot.load(self.state_path)
        status = self.status(state)
        self.assertEqual((status["metrics"]["completedResearchRuns"], status["metrics"]["terminalResearchRuns"],
                          status["metrics"]["primaryReviewCompleted"], status["metrics"]["stagedRows"]),
                         (1, 4, 1, 0))
        expected_artifact = self.workspace / state["cycle"] / "reviewed.json"
        write = boot.save

        def interrupt(path, value):
            if path == self.state_path and value.get("phase") == "staged":
                raise OSError("fixture interruption after reviewed artifact")
            write(path, value)

        self.shift(minutes=5)
        finished = self.clock.isoformat()
        with patch.object(boot, "save", side_effect=interrupt), self.assertRaises(OSError):
            self.tick(state)
        self.assertEqual(boot.load(self.state_path)["phase"], "publishing")
        before = expected_artifact.read_bytes()
        self.shift(minutes=5)
        state = self.tick(boot.load(self.state_path))
        self.assertEqual(before, expected_artifact.read_bytes())
        self.assertEqual(self.reviews.call_count, 2)
        status = self.status(state)
        self.assertEqual(status["lastSuccessfulGenerationAt"], finished)
        self.assertEqual(status["metrics"]["crossReviewCompleted"], 1)
        self.assertEqual(status["cumulativeMetrics"]["stagedRows"], 1)
        quantified = status["quantifiedLearning"]
        self.assertEqual(quantified["harmony"]["reviewerAgreement"]["value"], 1)
        self.assertEqual(quantified["validity"]["independentReviewPassRate"]["value"], 1)
        self.assertEqual(quantified["sessions"]["registeredResearchRuns"], 4)
        self.assertIsNone(quantified["sessions"]["startedSessions"])
        self.assertIsNone(quantified["validity"]["productQualityLiftPp"])
        self.assertEqual(boot.load(self.state_path)["crossVerdict"], state["crossVerdict"])
        self.assertEqual(status["agentCorpus"]["indexedRows"], 1)
        self.assertEqual(status["agentCorpus"]["state"], "indexed")
        from uaw_evidence_index import search, sync_index

        db, _ = sync_index(self.workspace, self.root / "data/tool-learning-rag/public-evidence-index.json")
        self.assertEqual(len(search(db, "RAG benchmark recall")), 1)
        self.assertEqual(status["productUse"], {"state": "not-observed", "observedRows": None})
        self.assertEqual(boot.load(expected_artifact)["productRunOnce"], "not-run")

    def test_dynamic_cooldown_scales_backoff_with_cycle_outcome(self):
        self.assertEqual(boot.EMPTY_CYCLE_COOLDOWN, 2 * boot.CYCLE_COOLDOWN)
        finished = self.clock
        cases = (("staged", boot.CYCLE_COOLDOWN, "generation-cooldown"),
                 ("quarantined", boot.EMPTY_CYCLE_COOLDOWN, "empty-generation-cooldown"))
        for phase, delay, reason in cases:
            probe = {"schemaVersion": 2, "day": "2026-11-15", "cycle": "20261115-01",
                     "phase": phase, "cycleFinishedAt": finished.isoformat()}
            with self.subTest(phase=phase, check="boundary"):
                self.assertEqual(boot.next_generation(probe, finished + delay - dt.timedelta(seconds=1)),
                                 (finished + delay, reason))
                self.assertEqual(boot.next_generation(probe, finished + delay),
                                 (finished + delay, "eligible"))
        state = self.tick({})
        self.assertEqual(self.dispatch.call_count, 4)
        for phase, delay, reason in cases:
            with self.subTest(phase=phase, check="live-tick"):
                state.update(phase=phase, cycleFinishedAt=self.clock.isoformat())
                status = self.status(state)
                self.assertEqual((status["eligibilityReason"], status["nextEligibleAt"]),
                                 (reason, (self.clock + delay).isoformat()))
                self.shift(minutes=int(delay.total_seconds() // 60) - 1)
                self.tick(state)
                self.assertEqual(state["phase"], phase)
                self.shift(minutes=1)
                self.tick(state)
                self.assertEqual(state["phase"], "research")
        self.assertEqual(state["cycle"], "20261115-03")
        self.assertEqual((self.dispatch.call_count, self.catalog.call_count), (12, 3))

    def test_dispatch_policy_deferral_parks_launch_for_one_cooldown(self):
        state = self.tick({})
        self.assertEqual(self.catalog.call_count, 1)
        state.update(phase="staged", cycleFinishedAt=self.clock.isoformat())
        self.shift(minutes=30)
        self.policy.return_value = "shared-rate-limit-requeue-enabled"
        self.tick(state)
        self.assertEqual((state["cycle"], state["phase"]), ("20261115-01", "staged"))
        deferred = self.clock + boot.CYCLE_COOLDOWN
        status = self.status(state)
        self.assertEqual((status["eligibilityReason"], status["nextEligibleAt"]),
                         ("shared-rate-limit-requeue-enabled", deferred.isoformat()))
        self.assertEqual((self.dispatch.call_count, self.catalog.call_count), (4, 1))
        self.shift(minutes=29)
        self.tick(state)
        self.assertEqual(state["cycle"], "20261115-01")
        self.policy.return_value = ""
        self.shift(minutes=1)
        self.tick(state)
        self.assertEqual((state["cycle"], state["phase"]), ("20261115-02", "research"))
        self.assertNotIn("launchDeferredUntil", state)
        self.assertNotIn("launchDeferredReason", state)
        self.assertEqual((self.dispatch.call_count, self.catalog.call_count), (8, 2))

    def test_batch_over_size_limit_rejected_before_work_and_poll_counts_it(self):
        rows = [
            self.row(101, "How was RAG measured on multilingual documents?",
                     "The benchmark measured 51 percent recall after document retrieval."),
            self.row(102, "How much did RAG reranking improve retrieval recall?",
                     "The reranking benchmark measured 12 points higher recall."),
            self.row(103, "How was RAG latency measured with a cache?",
                     "The benchmark measured latency at 32 concurrent requests."),
            self.row(104, "Which setup did the RAG benchmark examine?",
                     "The benchmark compared document retrieval with query rewriting."),
        ]
        day = self.clock.date().isoformat()
        urls = {row["url"] for row in rows}
        supported_abstract = ("The RAG benchmark measured 51 percent recall after document retrieval; the "
                              "reranking benchmark measured 12 points higher recall; latency was measured at "
                              "32 concurrent requests.")
        with patch.object(boot, "primary_abstract", return_value=supported_abstract) as fetch:
            cards, total, rejects = boot.collect_cards(
                {"evidenceCards": rows[:boot.BATCH_SIZE]}, "rag", day, urls, {"schemaVersion": 2, "jobs": {}})
            self.assertEqual((len(cards), total, rejects, fetch.call_count), (3, 3, {}, 3))
            oversized, total, rejects = boot.collect_cards(
                {"evidenceCards": rows}, "rag", day, urls, {"schemaVersion": 2, "jobs": {}})
            self.assertEqual((oversized, total, rejects, fetch.call_count), ([], 4, {"invalid-batch": 1}, 3))
            malformed, total, rejects = boot.collect_cards(
                {"evidenceCards": "not-a-list"}, "rag", day, urls, {"schemaVersion": 2, "jobs": {}})
            self.assertEqual((malformed, total, rejects), ([], 0, {"invalid-batch": 1}))
            state = self.tick({})
            run_id = state["jobs"]["rag"]["runId"]
            directory = self.tools / "devin-dispatch/runs" / run_id
            self.research_status(run_id, {"state": "DONE", "runDir": str(directory)})
            directory.mkdir(parents=True)
            (directory / "exit_code.txt").write_text("0", encoding="utf-8")
            calls = [{"tool_call_id": "s", "function_name": "web_search"},
                     {"tool_call_id": "f", "function_name": "webfetch", "arguments": {"url": rows[0]["url"]}}]
            results = [{"source_call_id": "s", "content": "Public results"},
                       {"source_call_id": "f", "content": "Public document"}]
            self.write(directory / "conversation.export",
                       {"agent": {"model_name": "SWE-2.1 Max"},
                        "steps": [{"tool_calls": calls, "observation": {"results": results}}]})
            self.write(self.root / "data/agent-handoff/devin-sub" / run_id / "result.json",
                       {"status": "DONE", "evidenceCards": rows})
            for topic, job in state["jobs"].items():
                if topic != "rag":
                    self.research_status(job["runId"], {"state": "FAILED"})
            self.shift(minutes=5)
            self.tick(state)
        job = state["jobs"]["rag"]
        self.assertEqual((job["phase"], job["reason"], job["candidateRows"], job["evidenceResultObserved"]),
                         ("quarantined", "no-reviewable-cards", 4, False))
        metrics = self.status(state)["metrics"]
        self.assertEqual((metrics["candidateRows"], metrics["agentDoneReceipts"],
                          metrics["completedResearchRuns"]), (4, 1, 0))
        self.assertEqual(metrics["rejectionCounts"], {"devin-terminal": 3, "invalid-batch": 1})
        self.assertEqual((state["phase"], state["reason"]), ("quarantined", "no-supported-web-evidence"))

    def test_parallel_batches_dedupe_papers_across_topic_results(self):
        first = self.row(101, "How was RAG measured on multilingual documents?",
                         "The benchmark measured 51 percent recall after document retrieval.")
        state = {"schemaVersion": 3, "jobs": {"rag": {
            "phase": "collected",
            "cards": [dict(first, topic="rag", cardId="fixture-card", primaryAbstract="RAG benchmark")]}}}
        duplicate = dict(self.row(102, "How much did RAG reranking improve retrieval recall?",
                                  "The reranking benchmark measured 12 points higher recall."),
                         url=first["url"])
        kept = self.row(103, "How was RAG latency measured with a cache?",
                        "The benchmark measured latency at 32 concurrent requests.")
        extra = self.row(104, "Which setup did the RAG benchmark examine?",
                         "The benchmark compared document retrieval with query rewriting.")
        day = self.clock.date().isoformat()
        urls = {row["url"] for row in (duplicate, kept, extra)}
        with patch.object(boot, "primary_abstract",
                          return_value="The RAG benchmark measured latency at 32 concurrent requests and "
                                       "compared document retrieval with query rewriting.") as fetch:
            cards, total, rejects = boot.collect_cards(
                {"evidenceCards": [duplicate, kept, extra]}, "rag", day, urls, state)
            self.assertEqual([card["url"] for card in cards], [kept["url"], extra["url"]])
            self.assertEqual((total, rejects, fetch.call_count), (3, {"duplicate-primary-paper": 1}, 2))
            state["jobs"]["rag"]["cards"].extend(cards)
            late = dict(self.row(105, "How did the LLM benchmark measure retrieval recall?",
                                 "The LLM benchmark measured 20 percent recall with document retrieval."),
                        url=kept["url"])
            cards, total, rejects = boot.collect_cards(
                {"evidenceCards": [late]}, "llm", day, {late["url"]}, state)
            self.assertEqual((cards, total, rejects, fetch.call_count),
                             ([], 1, {"duplicate-primary-paper": 1}, 2))

    def test_freshqa_grounding_quarantines_claims_beyond_the_primary_text(self):
        abstract = "The reranking benchmark measured 12 points higher recall."
        rows = [
            self.row(101, "How much did RAG reranking improve retrieval recall?",
                     "The reranking benchmark measured 12 points higher recall."),
            self.row(102, "What recall gain did the RAG reranking benchmark report?",
                     "The reranking benchmark measured 47 points higher recall."),
            self.row(103, "Where did the reranking benchmark measure higher recall?",
                     "The reranking benchmark measured 12 points higher recall across nine global "
                     "production clusters."),
        ]
        day = self.clock.date().isoformat()
        urls = {row["url"] for row in rows}
        with patch.object(boot, "primary_abstract", return_value=abstract):
            cards, total, rejects = boot.collect_cards({"evidenceCards": rows}, "rag", day, urls,
                                                       {"schemaVersion": 2, "jobs": {}})
        self.assertEqual([card["url"] for card in cards], [rows[0]["url"]])
        self.assertEqual((total, rejects), (3, {"claim-not-grounded": 2}))
        self.assertEqual(boot.grounding_reason(rows[0]["claim"], abstract), "")
        self.assertEqual(boot.grounding_reason(rows[1]["claim"], abstract), "claim-not-grounded")
        self.assertEqual(boot.grounding_reason(rows[2]["claim"], abstract), "claim-not-grounded")
        self.assertEqual(boot.grounding_reason("The benchmark recall result.", ""), "claim-not-grounded")

    def test_parallel_workers_two_and_three_times_still_share_one_cycle(self):
        for followers in (1, 2):
            with self.subTest(workers=followers + 1), tempfile.TemporaryDirectory() as other:
                workspace = Path(other)
                started, release = threading.Event(), threading.Event()

                def submit(topic, day, cycle, retry=False, seen_papers=(), *, model=None):
                    started.set()
                    if not release.wait(5):
                        raise TimeoutError("fixture did not release launch")
                    return self.research_receipt(topic, day, cycle, retry)

                self.dispatch.reset_mock()
                self.catalog.reset_mock()
                self.dispatch.side_effect = submit
                with patch.object(boot, "now", return_value=self.clock), ThreadPoolExecutor(
                        max_workers=followers + 1) as pool:
                    leader = pool.submit(boot.run_cycle, workspace)
                    try:
                        self.assertTrue(started.wait(5))
                        busy = [pool.submit(boot.run_cycle, workspace) for _ in range(followers)]
                        for future in busy:
                            self.assertEqual(future.result(timeout=5), {"phase": "busy"})
                    finally:
                        release.set()
                    self.assertEqual(leader.result(timeout=5)["cycle"], "20261115-01")
                self.assertEqual(self.dispatch.call_count, 4)
                self.catalog.assert_called_once()


if __name__ == "__main__":
    unittest.main()
