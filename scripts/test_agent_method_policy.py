"""Policy regression tests and complete schema v1 fixtures for router integration."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from agent_method_policy import DEFAULT_THRESHOLDS, evaluate


REQUEST_SHA = "a" * 64
BINDING = {"taskId": "task-1", "scopeId": "scope-1", "requestSha256": REQUEST_SHA,
           "snapshotId": "snapshot-1"}


def candidate(method, source, lane, **overrides):
    return {"id": method, "source": source, "lane": lane, "withinScope": True, "reversible": True,
            "successProbability": 0.9, "benefit": 0.8, "executionCost": 0.08,
            "verificationCost": 0.04, "switchCost": 0, "failureRiskCost": 0.02, **overrides}


def judgment(type_, kind="uncalibrated-real", **typed):
    return {**BINDING, "kind": kind, "evidenceRef": "judgment-1", "type": type_, **typed}


def schema_example():
    return {
        "schemaVersion": 1, "taskId": "task-1", "scopeId": "scope-1",
        "requestSha256": REQUEST_SHA, "baselineId": "incumbent",
        "candidates": [candidate("incumbent", "user", "codex", executionCost=0.20),
                       candidate("alternative", "devin", "devin", switchCost=0.01)],
        "assessment": {"complexity": 0.3, "uncertainty": 0.2,
                       "devinScopeEvidenceRef": "scope-proof-1", "utilityUnit": "normalized-value"},
        "constraints": {"authorityGranted": True, "overlappingWriter": False,
                        "priorWriterFinished": True, "snapshotId": "snapshot-1",
                        "pinnedLane": None, "maxMinutes": 180},
        "progress": {**BINDING, "elapsedMinutes": 3, "marginalValue": 0.4,
                     "informationValue": 0.1, "measurementCost": 0.2,
                     "acceptance": [{"id": "unit-check", "mandatory": True,
                                     "status": "PENDING", "evidenceRefs": []}]},
        "evidence": judgment("Choice", probabilities={"incumbent": 0.2, "alternative": 0.8}),
    }


class PolicyTests(unittest.TestCase):
    def assert_hold(self, packet, reason, request=REQUEST_SHA):
        result = evaluate(packet, request)
        self.assertEqual((result["action"], result["reasonCodes"], result["selectedMethod"]),
                         ("HOLD", [reason], None))
        return result

    def test_schema_example_switches_to_cheaper_reversible_method(self):
        packet = schema_example()
        before = copy.deepcopy(packet)
        result = evaluate(packet, REQUEST_SHA)
        self.assertEqual(result, {
            "action": "SWITCH", "lane": "devin", "selectedMethod": "alternative",
            "reasonCodes": ["REVERSIBLE_NET_GAIN_SUPPORTED"], "evidenceKind": "uncalibrated-real",
            "metrics": {"mandatoryPassed": 0, "mandatoryTotal": 1, "complexity": 0.3,
                        "uncertainty": 0.2, "utilityUnit": "normalized-value",
                        "judgment": {"type": "Choice", "topProbability": 0.8,
                                     "topSecondMargin": 0.8 - 0.2, "topSecondRatio": 4.0,
                                     "normalizedEntropy": 0.7219280948873623,
                                     "confidence": (0.8 - 0.5) / 0.5},
                        "baselineUtility": 0.4600000000000001,
                        "netGains": {"alternative": 0.10999999999999999},
                        "informationValueNet": -0.1},
            "thresholds": DEFAULT_THRESHOLDS,
            "nextStep": {"kind": "verify-required-acceptance", "maxMinutes": 10},
        })
        self.assertEqual(packet, before)

    def test_hard_gates_prevent_selecting_any_method(self):
        for key, value, reason in [
            ("authorityGranted", False, "AUTHORITY_DENIED"),
            ("overlappingWriter", True, "OVERLAPPING_WRITER"),
            ("priorWriterFinished", False, "PRIOR_WRITER_UNFINISHED"),
            ("maxMinutes", 3, "EXPLICIT_MAXIMUM_REACHED"),
        ]:
            with self.subTest(key=key):
                packet = schema_example()
                packet["constraints"].update({key: value, "pinnedLane": "devin"})
                result = self.assert_hold(packet, reason)
                self.assertEqual(result["lane"], "devin")
                self.assertIsNone(result["nextStep"])

    def test_request_and_every_progress_and_judgment_binding(self):
        self.assert_hold(schema_example(), "REQUEST_SHA_MISMATCH", "b" * 64)
        for section, reason in [("evidence", "EVIDENCE_BINDING_MISMATCH"),
                                ("progress", "PROGRESS_BINDING_MISMATCH")]:
            for key, value in zip(BINDING, ("other-task", "other-scope", "b" * 64, "stale-snapshot")):
                with self.subTest(section=section, key=key):
                    packet = schema_example()
                    packet[section][key] = value
                    self.assert_hold(packet, reason)

    def test_real_switch_needs_external_binding(self):
        decision = evaluate(schema_example())
        self.assertEqual(decision["reasonCodes"], ["EXTERNAL_REQUEST_BINDING_REQUIRED"])
        self.assertEqual(decision["action"], "KEEP")

    def test_complexity_uncertainty_and_devin_scope_evidence(self):
        for key, value in [("complexity", 0.7), ("uncertainty", 0.6), ("devinScopeEvidenceRef", None)]:
            with self.subTest(key=key):
                packet = schema_example()
                packet["assessment"][key] = value
                result = evaluate(packet, REQUEST_SHA)
                self.assertEqual((result["action"], result["lane"], result["selectedMethod"]),
                                 ("CONTINUE", "codex", "incumbent"))
        packet = schema_example()
        packet["candidates"][0]["lane"] = "devin"
        packet["candidates"][1].update(lane="codex", source="sol")
        packet["assessment"]["complexity"] = 0.9
        self.assertEqual(evaluate(packet, REQUEST_SHA)["lane"], "codex")
        packet["evidence"] = None
        self.assertEqual(self.assert_hold(packet, "BASELINE_INELIGIBLE")["lane"], "codex")

    def test_lane_pin_and_candidate_safety(self):
        packet = schema_example()
        packet["constraints"]["pinnedLane"] = "codex"
        self.assertEqual(evaluate(packet, REQUEST_SHA)["selectedMethod"], "incumbent")
        packet["constraints"]["pinnedLane"] = "devin"
        self.assertEqual(evaluate(packet, REQUEST_SHA)["lane"], "devin")
        packet["assessment"]["uncertainty"] = 0.9
        self.assertEqual(self.assert_hold(packet, "BASELINE_INELIGIBLE")["lane"], "devin")
        for field in ("withinScope", "reversible"):
            with self.subTest(field=field):
                packet = schema_example()
                packet["candidates"][1][field] = False
                self.assertEqual(evaluate(packet, REQUEST_SHA)["selectedMethod"], "incumbent")

    def test_threshold_overrides_are_reported(self):
        packet = schema_example()
        packet["thresholds"] = {"highComplexity": 0.2}
        result = evaluate(packet, REQUEST_SHA)
        self.assertEqual(result["lane"], "codex")
        self.assertEqual(result["thresholds"], DEFAULT_THRESHOLDS | {"highComplexity": 0.2})

    def test_baseline_wins_with_all_costs_and_near_tie_hysteresis(self):
        for cost in ("executionCost", "verificationCost", "switchCost", "failureRiskCost"):
            with self.subTest(cost=cost):
                packet = schema_example()
                packet["candidates"][1][cost] += 0.12
                result = evaluate(packet, REQUEST_SHA)
                self.assertLess(result["metrics"]["netGains"]["alternative"], 0)
                self.assertEqual(result["selectedMethod"], "incumbent")
        packet = schema_example()
        packet["candidates"][1]["switchCost"] = 0.10
        result = evaluate(packet, REQUEST_SHA)
        self.assertAlmostEqual(result["metrics"]["netGains"]["alternative"], 0.02)
        self.assertEqual(result["selectedMethod"], "incumbent")
        packet["candidates"][1]["successProbability"] = 0.8
        self.assertLess(evaluate(packet, REQUEST_SHA)["metrics"]["netGains"]["alternative"], 0)
        packet = schema_example()
        packet["evidence"]["probabilities"] = {"incumbent": 0.9, "alternative": 0.1}
        self.assertEqual(evaluate(packet, REQUEST_SHA)["selectedMethod"], "incumbent")

    def test_choice_near_tie_needs_decisive_margin_and_measures_only_net_value(self):
        packet = schema_example()
        packet["thresholds"] = {"minDecisionProbability": 0.5}
        packet["evidence"]["probabilities"] = {"incumbent": 0.49, "alternative": 0.51}
        self.assertEqual(evaluate(packet, REQUEST_SHA)["action"], "KEEP")
        packet["progress"]["informationValue"] = 0.2
        self.assertEqual(evaluate(packet, REQUEST_SHA)["action"], "KEEP")
        packet["progress"]["informationValue"] = 0.3
        packet["constraints"]["maxMinutes"] = 4
        result = evaluate(packet, REQUEST_SHA)
        self.assertEqual((result["action"], result["selectedMethod"]), ("MEASURE", "incumbent"))
        self.assertEqual(result["nextStep"], {"kind": "assess-within-scope-method", "maxMinutes": 1})

    def test_choice_confidence_for_two_and_ten_labels(self):
        packet = schema_example()
        two = evaluate(packet, REQUEST_SHA)["metrics"]["judgment"]
        packet["candidates"].extend(candidate(f"extra-{i}", "sol", "codex") for i in range(8))
        packet["evidence"]["probabilities"] = {"alternative": 0.8, "incumbent": 0.08,
                                               **{f"extra-{i}": 0.015 for i in range(8)}}
        ten = evaluate(packet, REQUEST_SHA)["metrics"]["judgment"]
        self.assertAlmostEqual(two["confidence"], (0.8 - 0.5) / (1 - 0.5))
        self.assertAlmostEqual(ten["confidence"], (0.8 - 0.1) / (1 - 0.1))
        self.assertEqual(two["topProbability"], ten["topProbability"])
        self.assertAlmostEqual(ten["topSecondMargin"], 0.72)
        self.assertAlmostEqual(ten["topSecondRatio"], 10)
        self.assertTrue(0 < ten["normalizedEntropy"] < 1)
        packet["evidence"]["probabilities"] = {row["id"]: 0.1 for row in packet["candidates"]}
        result = evaluate(packet, REQUEST_SHA)
        self.assertEqual(result["action"], "KEEP")
        self.assertAlmostEqual(result["metrics"]["judgment"]["normalizedEntropy"], 1)
        self.assertAlmostEqual(result["metrics"]["judgment"]["confidence"], 0)

    def test_score_adjacent_levels_mean_exceeds_cutoff_but_mass_fails(self):
        packet = schema_example()
        packet["evidence"] = judgment("Score", candidateId="alternative", levels=5,
                                      probabilities={"0": 0, "1": 0, "2": 0.5, "3": 0.5, "4": 0})
        result = evaluate(packet, REQUEST_SHA)
        self.assertEqual(result["action"], "KEEP")
        self.assertEqual(result["metrics"]["judgment"], {
            "type": "Score", "normalizedMean": 0.625, "probabilityAboveGainCutoff": 0.5,
        })
        packet["evidence"]["probabilities"].update({"2": 0.2, "3": 0.8})
        self.assertEqual(evaluate(packet, REQUEST_SHA)["action"], "SWITCH")
        packet["thresholds"] = {"scoreGainCutoff": 0.75}
        self.assertEqual(evaluate(packet, REQUEST_SHA)["metrics"]["judgment"]["probabilityAboveGainCutoff"], 0)

    def test_noul_scalar_probability_has_no_fabricated_distribution(self):
        packet = schema_example()
        packet["evidence"] = judgment("Noul", candidateId="alternative", p=0.65)
        result = evaluate(packet, REQUEST_SHA)
        self.assertEqual(result["action"], "SWITCH")
        self.assertEqual(result["metrics"]["judgment"], {"type": "Noul", "p": 0.65})
        packet["evidence"]["p"] = 0.64
        self.assertEqual(evaluate(packet, REQUEST_SHA)["action"], "KEEP")
        packet["evidence"]["probabilities"] = {"true": 0.64, "false": 0.36}
        self.assert_hold(packet, "INVALID_EVIDENCE")

    def test_synthetic_replay_and_absence_cannot_authorize_switch(self):
        for kind in ("synthetic", "replay", "absent"):
            with self.subTest(kind=kind):
                packet = schema_example()
                if kind == "absent":
                    del packet["evidence"]
                else:
                    packet["evidence"]["kind"] = kind
                result = evaluate(packet, REQUEST_SHA)
                self.assertEqual((result["action"], result["evidenceKind"]), ("KEEP", kind))
                if kind == "absent":
                    self.assertEqual(result["metrics"]["judgment"], {})

    def test_strict_probability_and_other_numeric_validation(self):
        for bad in (True, "0.8", float("nan"), float("inf"), -0.01, 1.01, 10**400):
            with self.subTest(value=bad):
                packet = schema_example()
                packet["evidence"]["probabilities"]["alternative"] = bad
                self.assert_hold(packet, "INVALID_NUMBER")
                packet = schema_example()
                packet["assessment"]["complexity"] = bad
                self.assert_hold(packet, "INVALID_NUMBER")
        packet = schema_example()
        packet["schemaVersion"] = True
        self.assert_hold(packet, "INVALID_SCHEMA_VERSION")
        packet = schema_example()
        packet["progress"]["elapsedMinutes"] = False
        self.assert_hold(packet, "INVALID_ELAPSED")

    def test_exact_labels_sum_ids_and_evidence_shapes(self):
        for probabilities, reason in [({"incumbent": 0.2, "unknown": 0.8}, "INVALID_DISTRIBUTION_LABELS"),
                                      ({"incumbent": 0.2, "alternative": 0.7}, "INVALID_DISTRIBUTION_SUM")]:
            with self.subTest(reason=reason):
                packet = schema_example()
                packet["evidence"]["probabilities"] = probabilities
                self.assert_hold(packet, reason)
        packet = schema_example()
        packet["evidence"] = judgment("Score", candidateId="alternative", levels=2,
                                      probabilities={"0": 0, "2": 1})
        self.assert_hold(packet, "INVALID_DISTRIBUTION_LABELS")
        packet["evidence"] = judgment("Noul", candidateId="incumbent", p=1)
        self.assert_hold(packet, "INVALID_EVIDENCE_CANDIDATE")
        packet = schema_example()
        packet["candidates"][1]["id"] = "incumbent"
        self.assert_hold(packet, "DUPLICATE_ID")
        packet = schema_example()
        packet["evidence"]["evidenceRef"] = "python do-something"
        result = self.assert_hold(packet, "INVALID_IDENTIFIER")
        self.assertNotIn("do-something", json.dumps(result))
        packet["evidence"] = []
        self.assert_hold(packet, "INVALID_EVIDENCE")

    def test_stop_at_three_minutes_with_180_ceiling(self):
        packet = schema_example()
        packet["progress"]["acceptance"][0].update(status="PASS", evidenceRefs=["test-exit-0"])
        packet["progress"]["acceptance"].append({"id": "optional", "mandatory": False,
                                                 "status": "PENDING", "evidenceRefs": []})
        result = evaluate(packet, REQUEST_SHA)
        self.assertEqual((result["action"], result["selectedMethod"], result["nextStep"]),
                         ("STOP", None, None))

    def test_pending_or_unsubstantiated_pass_survives_high_overall_pass_ratio(self):
        packet = schema_example()
        progress = packet["progress"]
        progress["acceptance"].extend({"id": f"optional-{i}", "mandatory": False, "status": "PASS",
                                       "evidenceRefs": ["test-exit-0"]} for i in range(19))
        progress.update(marginalValue=0, elapsedMinutes=179)
        packet["evidence"] = None
        for status in ("PENDING", "PASS"):
            progress["acceptance"][0]["status"] = status
            result = evaluate(packet, REQUEST_SHA)
            self.assertEqual(result["action"], "KEEP")
            self.assertEqual(result["metrics"]["mandatoryPassed"], 0)
            self.assertEqual(result["nextStep"], {"kind": "verify-required-only", "maxMinutes": 1})
        progress["acceptance"][0]["status"] = "FAIL"
        self.assert_hold(packet, "MANDATORY_ACCEPTANCE_FAILED")
        progress["acceptance"][0]["status"] = "DONE"
        self.assert_hold(packet, "INVALID_ENUM")

    def test_order_invariance_and_no_preference_by_source(self):
        packet = schema_example()
        result = evaluate(packet, REQUEST_SHA)
        packet["candidates"].reverse()
        packet["candidates"][0]["source"] = "sol"
        packet["evidence"]["probabilities"] = {"alternative": 0.8, "incumbent": 0.2}
        self.assertEqual(evaluate(packet, REQUEST_SHA), result)
        packet["evidence"]["probabilities"] = {"alternative": 0.5, "incumbent": 0.5}
        tied = evaluate(packet, REQUEST_SHA)
        packet["candidates"].reverse()
        self.assertEqual(evaluate(packet, REQUEST_SHA), tied)
        self.assertEqual(tied["selectedMethod"], "incumbent")

    def test_cli_valid_and_malformed_json_with_redacted_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "packet.json"
            cmd = [sys.executable, "-B", str(Path(__file__).with_name("agent_method_policy.py")),
                   str(path), "--request-sha256", REQUEST_SHA]
            path.write_text(json.dumps(schema_example()), encoding="utf-8")
            run = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=10)
            self.assertEqual(json.loads(run.stdout), evaluate(schema_example(), REQUEST_SHA))
            for payload, reason in [(' {"x": "private-data", "x": 2}', "DUPLICATE_JSON_KEY"),
                                    ('{"x": NaN}', "INVALID_NUMBER"),
                                    ('{"x": "private-data"', "INVALID_JSON_INPUT"),
                                    (' ' * 262145, "PACKET_TOO_LARGE")]:
                with self.subTest(reason=reason):
                    path.write_text(payload, encoding="utf-8")
                    run = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
                    self.assertEqual(run.returncode, 2)
                    self.assertEqual(json.loads(run.stdout)["reasonCodes"], [reason])
                    self.assertNotIn("private-data", run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()
