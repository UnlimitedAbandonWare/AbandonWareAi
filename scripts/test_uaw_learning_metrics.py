"""Offline falsifiers for receipt-ledger metrics; never starts a provider."""
import copy
from contextlib import redirect_stdout
import datetime as dt
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import uaw_learning_metrics as metrics


class LearningMetricsTest(unittest.TestCase):
    def setUp(self):
        self.clock = dt.datetime(2026, 11, 18, 12, tzinfo=dt.timezone.utc)
        self.cards = [{"topic": "rag", "cardId": "card-1", "claim": "public fixture"}]
        digest = hashlib.sha256(json.dumps(
            self.cards, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        verdict = {"approved": ["card-1"], "retry": [], "conflict": [], "evidenceSha256": digest}
        self.state = {"cycle": "fixture-cycle", "phase": "staged", "acceptedCount": 1,
                      "elapsedSeconds": 120, "cycleFinishedAt": self.clock.isoformat(),
                      "jobs": {"rag": {"phase": "collected", "runId": "research-one",
                                       "completionObserved": True, "evidenceResultObserved": True,
                                       "candidateRows": 2, "cards": self.cards,
                                       "rejections": {"duplicate": 1}},
                               "llm": {"phase": "submitted", "runId": "research-two"}},
                      "primaryRunId": "review-one", "crossRunId": "review-two",
                      "primaryVerdict": verdict, "crossVerdict": copy.deepcopy(verdict)}

    def test_exact_counts_and_rates_from_ledger(self):
        result = metrics.quantify_web(self.state)
        self.assertEqual(result["harmony"]["topicCoverage"]["numerator"], 1)
        self.assertEqual(result["harmony"]["topicCoverage"]["denominator"], 2)
        self.assertEqual(result["harmony"]["duplicateRejectionRate"]["value"], 0.5)
        self.assertEqual(result["harmony"]["reviewerAgreement"]["value"], 1)
        self.assertEqual(result["validity"]["evidencePassRate"]["value"], 0.5)
        self.assertEqual(result["validity"]["independentReviewPassRate"]["value"], 1)
        self.assertEqual(result["efficiency"]["stagedArtifactsPerObservedSecond"]["value"], 1 / 120)
        self.assertIsNone(result["sessions"]["startedSessions"])
        self.assertIsNone(result["efficiency"]["providerCalls"])
        self.assertIsNone(result["efficiency"]["costUsd"])
        self.assertIsNone(result["validity"]["productQualityLiftPp"])

    def test_empty_denominators_are_unknown(self):
        result = metrics.quantify_web({})
        for metric in result["harmony"].values():
            self.assertIsNone(metric["value"])
        self.assertIsNone(result["validity"]["evidencePassRate"]["value"])

    def test_collected_phase_and_run_ids_do_not_invent_receipts_or_starts(self):
        del self.state["jobs"]["rag"]["evidenceResultObserved"]
        del self.state["jobs"]["rag"]["completionObserved"]
        result = metrics.quantify_web(self.state)
        self.assertEqual(result["sessions"]["registeredResearchRuns"], 2)
        self.assertEqual(result["sessions"]["completedReceipts"], 0)
        self.assertEqual(result["harmony"]["topicCoverage"]["numerator"], 0)
        self.assertIsNone(result["validity"]["independentReviewPassRate"]["value"])

    def test_reused_review_run_or_wrong_digest_fails_closed(self):
        for mutation in ("reused", "wrong-digest", "overlapping-decisions", "incomplete"):
            with self.subTest(mutation=mutation):
                state = copy.deepcopy(self.state)
                if mutation == "reused":
                    state["crossRunId"] = state["primaryRunId"]
                elif mutation == "wrong-digest":
                    state["crossVerdict"]["evidenceSha256"] = "0" * 64
                elif mutation == "overlapping-decisions":
                    state["crossVerdict"]["retry"] = ["card-1"]
                else:
                    state["crossVerdict"]["approved"] = []
                result = metrics.quantify_web(state)
                self.assertIsNone(result["harmony"]["reviewerAgreement"]["value"])
                self.assertIsNone(result["efficiency"]["stagedArtifactsPerObservedSecond"]["value"])

    def test_disagreement_and_conflict_have_exact_denominators(self):
        self.state["crossVerdict"].update(approved=[], conflict=["card-1"])
        self.state["acceptedCount"] = 0
        result = metrics.quantify_web(self.state)
        self.assertEqual(result["harmony"]["reviewerAgreement"]["value"], 0)
        self.assertEqual(result["harmony"]["reviewConflictRate"]["value"], 0.5)
        self.assertEqual(result["validity"]["independentReviewPassRate"]["value"], 0)

    def test_bound_cross_scope_counts_only_observed_pairs(self):
        omitted = {"topic": "rag", "cardId": "card-2", "claim": "primary conflict"}
        subset_sha = self.state["crossVerdict"]["evidenceSha256"]
        self.cards.append(omitted)
        primary = self.state["primaryVerdict"]
        primary["evidenceSha256"] = hashlib.sha256(json.dumps(
            self.cards, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        primary["conflict"] = ["card-2"]
        self.state["cross"] = {"omitPrimaryConflicts": True, "evidenceSha256": subset_sha}
        result = metrics.quantify_web(self.state)
        self.assertEqual(result["harmony"]["reviewerAgreement"]["denominator"], 1)
        self.assertEqual(result["harmony"]["reviewConflictRate"]["denominator"], 3)
        self.assertEqual(result["efficiency"]["crossReviewCardsOmitted"], 1)
        self.assertEqual(result["efficiency"]["stagedArtifactsPerObservedSecond"]["numerator"], 1)
        self.state["cross"]["evidenceSha256"] = "0" * 64
        self.assertIsNone(metrics.quantify_web(self.state)["harmony"]["reviewerAgreement"]["value"])

    def test_duplicate_run_id_does_not_multiply_completed_sessions(self):
        self.state["jobs"]["llm"] = copy.deepcopy(self.state["jobs"]["rag"])
        result = metrics.quantify_web(self.state)
        self.assertEqual(result["sessions"]["registeredResearchRuns"], 1)
        self.assertEqual(result["sessions"]["completedReceipts"], 1)
        self.assertIsNone(result["harmony"]["reviewerAgreement"]["value"])

    def test_invalid_numbers_never_become_success(self):
        for value in (True, -1, float("nan"), float("inf"), "120"):
            with self.subTest(value=value):
                self.state["elapsedSeconds"] = value
                result = metrics.quantify_web(self.state)
                self.assertIsNone(result["efficiency"]["stagedArtifactsPerObservedSecond"]["value"])
        self.state["jobs"]["rag"]["candidateRows"] = -1
        self.assertIsNone(metrics.quantify_web(self.state)["validity"]["evidencePassRate"]["value"])

    def test_resource_staleness_and_logical_roles_remain_separate(self):
        pool = {"slots": [{"phase": "RUNNING"}, {"phase": "WAITING"}],
                "resources": {"sampledAt": (self.clock - dt.timedelta(hours=1)).isoformat(),
                              "cpuPercent": 5, "freeRamGB": 20, "effectiveDevinTarget": 40}}
        control = {"schema": 1, "enabled": True, "mode": "manual", "desiredTarget": 40}
        result = metrics.quantify_pool(pool, control, self.clock)
        self.assertEqual((result["physicalSlots"], result["configuredLogicalRoles"]), (2, 4))
        self.assertEqual((result["desiredTarget"], result["occupiedSlots"]), (40, 1))
        self.assertIsNone(result["resourceEffectiveTarget"])
        self.assertIsNone(result["actualRunningSessions"])
        pool["resources"]["sampledAt"] = self.clock.isoformat()
        self.assertIsNone(metrics.quantify_pool(pool, control, self.clock)["resourceEffectiveTarget"])
        pool["resources"]["effectiveDevinTarget"] = 2
        self.assertEqual(metrics.quantify_pool(pool, control, self.clock)["resourceEffectiveTarget"], 2)

    def test_off_preserves_desired_target_and_supported_full_integer_range(self):
        for target in (1, 15, 20, 30, 40, 999):
            with self.subTest(target=target):
                control = {"schema": 1, "enabled": False, "mode": "manual", "desiredTarget": target}
                result = metrics.quantify_pool({}, control, self.clock)
                self.assertEqual(result["desiredTarget"], target)
                self.assertEqual(result["resourceEffectiveTarget"], 0)
                self.assertEqual(result["operatorState"], "OFF")
                self.assertFalse(result["resourcesFresh"])

    def test_control_object_schema_revision_and_auto_target_are_strict(self):
        for control in ([], {"schema": True, "enabled": True}, {"schema": 2, "enabled": True},
                        {"schema": 1, "enabled": True, "revision": -1},
                        {"schema": 1, "enabled": True, "revision": True},
                        {"schema": 1, "enabled": True, "mode": "auto", "desiredTarget": 40}):
            self.assertEqual(metrics.quantify_pool({}, control, self.clock)["operatorState"], "INVALID")

    def test_off_invalid_control_and_future_samples_fail_closed(self):
        pool = {"slots": [], "resources": {"sampledAt": self.clock.isoformat(),
                                            "cpuPercent": 2, "freeRamGB": 20,
                                            "effectiveDevinTarget": 0}}
        for control in ({"enabled": False, "schema": 1}, {"enabled": "false", "schema": 2},
                        {"enabled": True, "schema": 2, "mode": "manual", "desiredTarget": True}):
            result = metrics.quantify_pool(pool, control, self.clock)
            self.assertIsNone(result["desiredTarget"])
            self.assertIn(result["operatorState"], ("OFF", "INVALID"))
        pool["resources"]["sampledAt"] = (self.clock + dt.timedelta(minutes=10)).isoformat()
        self.assertFalse(metrics.quantify_pool(pool, {"schema": 1, "enabled": True}, self.clock)["resourcesFresh"])

    def test_synthetic_paired_lift_is_bound_and_never_product_lift(self):
        pair = metrics.synthetic_demo()
        result = metrics.paired_lift(pair)
        self.assertEqual((result["pairedCases"], result["deltaPp"], result["kind"]), (2, 50, "synthetic"))
        self.assertIsNone(result["productQualityLiftPp"])
        self.assertEqual(result["packetSha256"], hashlib.sha256(json.dumps(pair, sort_keys=True).encode()).hexdigest())
        pair["pairs"][0]["candidate"]["querySha256"] = "0" * 64
        self.assertEqual(metrics.paired_lift(pair)["status"], "unavailable")

    def test_paired_replay_same_request_and_unproven_live_are_rejected(self):
        for mutation in ("same-request", "replay", "unproven-live", "bad-score"):
            with self.subTest(mutation=mutation):
                packet = metrics.synthetic_demo()
                if mutation == "same-request":
                    packet["pairs"][0]["candidate"]["requestId"] = packet["pairs"][0]["baseline"]["requestId"]
                elif mutation == "replay":
                    packet["pairs"].append(copy.deepcopy(packet["pairs"][0]))
                elif mutation == "unproven-live":
                    packet["kind"] = "live"
                else:
                    packet["pairs"][0]["candidate"]["correct"] = "true"
                self.assertEqual(metrics.paired_lift(packet)["status"], "unavailable")

    def test_file_provenance_missing_malformed_and_redaction(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "state.json"
            data, provenance = metrics.read_ledger(path, "web")
            self.assertEqual((data, provenance["status"]), ({}, "missing"))
            path.write_text('{"claim": "DO_NOT_LEAK", "jobs": {}}', encoding="utf-8")
            data, provenance = metrics.read_ledger(path, "web")
            report = metrics.build_report(data, provenance=[provenance], clock=self.clock)
            self.assertEqual(provenance["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertNotIn("DO_NOT_LEAK", json.dumps(report))
            self.assertNotIn(temp, json.dumps(report))
            path.write_text('{"elapsedSeconds": NaN}', encoding="utf-8")
            self.assertEqual(metrics.read_ledger(path, "web")[1]["status"], "invalid")
            path.write_text('{"phase":"staged","phase":"research"}', encoding="utf-8")
            self.assertEqual(metrics.read_ledger(path, "web")[1]["status"], "invalid")

    def test_existing_rag_evaluator_keeps_scored_pairs_and_offline_scope(self):
        packet = {"studyDigest": "1" * 64, "reranker": {
            "scope": "offline", "planSha256": "2" * 64, "totalPairs": 6, "scoredPairs": 5,
            "baselineCorrect": 1, "candidateCorrect": 4, "deltaPp": 60}}
        result = metrics.offline_evaluation(packet)
        self.assertEqual((result["totalPairs"], result["scoredPairs"], result["deltaPp"]), (6, 5, 60))
        self.assertFalse(result["receiptRevalidated"])
        self.assertIsNone(result["productQualityLiftPp"])
        for key, value in (("scoredPairs", 0), ("baselineCorrect", 7), ("scope", "live"), ("deltaPp", 300)):
            bad = copy.deepcopy(packet)
            bad["reranker"][key] = value
            self.assertEqual(metrics.offline_evaluation(bad)["status"], "unavailable")

    def test_malformed_optional_state_cannot_break_status_or_invent_coverage(self):
        for jobs in (None, [], {"rag": None}, {"rag": {"phase": "collected", "runId": {},
                                                       "evidenceResultObserved": True, "cards": "invalid"}}):
            result = metrics.quantify_web({"jobs": jobs})
            self.assertEqual(result["harmony"]["topicCoverage"]["numerator"], 0)
        self.assertFalse(metrics.number(10 ** 500))
        self.assertEqual(metrics.quantify_pool({"slots": [{"phase": {}}]}, {}, self.clock)["heldSlots"], 1)

    def test_cli_is_read_only_and_protects_inputs_and_output_boundary(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(metrics, "ROOT", Path(temp)):
            root = Path(temp)
            source = root / "state.json"
            source.write_text(json.dumps(self.state), encoding="utf-8")
            before = source.read_bytes()
            output, markdown = root / "metrics.json", root / "metrics.md"
            argv = ["--web-state", str(source), "--json-output", str(output),
                    "--markdown-output", str(markdown), "--synthetic-demo"]
            with redirect_stdout(io.StringIO()):
                self.assertEqual(metrics.main(argv), 0)
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(report["provenance"][0]["sha256"], hashlib.sha256(before).hexdigest())
            self.assertIn("synthetic", markdown.read_text(encoding="utf-8"))
            self.assertEqual(before, source.read_bytes())
            with self.assertRaisesRegex(ValueError, "output-outside-report-boundary"):
                metrics.write_report(source, "overwrite", {source})
            with self.assertRaisesRegex(ValueError, "output-outside-report-boundary"):
                metrics.write_report(root.parent / "unowned-output.json", "{}", set())


if __name__ == "__main__":
    unittest.main()
