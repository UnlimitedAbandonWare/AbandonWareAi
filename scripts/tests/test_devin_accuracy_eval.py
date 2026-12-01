from copy import deepcopy
from hashlib import sha256
import unittest

from scripts import devin_accuracy_eval as ev


def manifest(track="rag"):
    first = {"baseModel": "model-v1", "weights": "a" * 64,
             "corpus": "b" * 64, "prompt": "c" * 64}
    second = dict(first)
    second["corpus" if track == "rag" else "weights"] = "d" * 64
    return {"datasetId": "fixed-v1", "dataClass": "public-synthetic",
            "scope": "offline", "track": track, "trainingGroups": ["train-1"],
            "trainingContentSha256": [sha256(b"unrelated training input.").hexdigest()],
            "arms": {"baseline": first, "candidate": second},
            "cases": [{"caseId": "case-1", "topic": "citations", "sourceGroup": "holdout-1",
                       "question": "What is the public limit?", "evidence": "The limit is 42.",
                       "baseline": {"answer": "Unknown.", "cite": False},
                       "candidate": {"answer": "42.", "cite": True}}]}


def record(plan, *, regress=False, job_index=0):
    case = plan["jobs"][job_index]["packet"]
    yes = {"correct": True, "grounded": True, "reason": "SUPPORTED"}
    no = {"correct": False, "grounded": False, "reason": "UNSUPPORTED"}
    a, b = (yes, no) if regress else (no, yes)
    a, b = (dict(a, grounded=a["grounded"] and case["optionA"]["cite"]),
            dict(b, grounded=b["grounded"] and case["optionB"]["cite"]))
    return {"caseId": case["caseId"], "taskDigest": case["taskDigest"],
            "optionA": a, "optionB": b}


def all_correct_result(source_groups):
    study = manifest()
    case = study["cases"][0]
    study["cases"] = [
        dict(case, caseId=f"case-{index}", sourceGroup=group,
             question=f"WHAT IS THE PUBLIC LIMIT IN EXAMPLE {index}?",
             evidence=f"The limit in example {index} is {index}.",
             candidate=dict(case["candidate"], answer=f"{index}."))
        for index, group in enumerate(source_groups, start=1)
    ]
    plan = ev.prepare(study, baseline_first=lambda: True)
    reviews = [record(plan, job_index=index) for index in range(len(plan["jobs"]))]
    return ev.compare(plan, reviews)


class DevinAccuracyTest(unittest.TestCase):
    def test_paired_currency_and_feedback(self):
        for track in ("rag", "weights"):
            with self.subTest(track=track):
                plan = ev.prepare(manifest(track), baseline_first=lambda: True)
                result = ev.compare(plan, [record(plan)])
                self.assertEqual((0, 100, 100), tuple(result[key] for key in (
                    "baselineAccuracyPct", "candidateAccuracyPct", "deltaPp")))
                self.assertEqual("REVIEW_CANDIDATE", result["decision"])
                self.assertEqual(1, result["wins"])

    def test_no_score_when_receipts_missing(self):
        plan = ev.prepare(manifest(), baseline_first=lambda: True)
        result = ev.compare(plan, [])
        self.assertIsNone(result["deltaPp"])
        self.assertEqual(["case-1"], result["missingCases"])
        self.assertEqual("HOLD_INCOMPLETE", result["decision"])

    def test_regression_blocks_candidate_even_when_other_metrics_exist(self):
        plan = ev.prepare(manifest(), baseline_first=lambda: True)
        result = ev.compare(plan, [record(plan, regress=True)])
        self.assertEqual("HOLD_REGRESSION", result["decision"])
        self.assertEqual("citations", result["feedback"][0]["topic"])

    def test_mixed_arms_and_leakage_rejected(self):
        invalid = manifest("weights")
        invalid["arms"]["candidate"]["corpus"] = "e" * 64
        with self.assertRaisesRegex(ValueError, "arms_not_isolated"):
            ev.prepare(invalid)
        invalid = manifest()
        invalid["trainingGroups"].append("holdout-1")
        with self.assertRaisesRegex(ValueError, "training_holdout_overlap"):
            ev.prepare(invalid)

    def test_renamed_training_question_and_duplicate_holdout_are_rejected(self):
        leaked = manifest("weights")
        leaked["trainingContentSha256"] = [sha256(b"what is the public limit?").hexdigest()]
        leaked["cases"][0]["question"] = "  WHAT is the public limit? "
        with self.assertRaisesRegex(ValueError, "training_holdout_content_overlap"):
            ev.prepare(leaked)
        repeated = manifest()
        repeated["cases"].append(dict(repeated["cases"][0], caseId="other", sourceGroup="other-source"))
        with self.assertRaisesRegex(ValueError, "duplicate_holdout_question"):
            ev.prepare(repeated)

    def test_bad_receipt_and_rehashed_wrong_packet_rejected(self):
        plan = ev.prepare(manifest(), baseline_first=lambda: True)
        result = record(plan)
        for receipts in ([result, result], [dict(result, taskDigest="0" * 64)]):
            with self.assertRaises(ValueError):
                ev.compare(plan, receipts)
        tampered = deepcopy(plan)
        tampered["jobs"][0]["packet"]["optionA"]["answer"] = "different"
        with self.assertRaises(ValueError):
            ev.compare(tampered, [result])

    def test_reversed_blinding_is_unmixed(self):
        plan = ev.prepare(manifest(), baseline_first=lambda: False)
        self.assertEqual(100, ev.compare(plan, [record(plan, regress=True)])["deltaPp"])

    def test_cohort_identity_is_stable_under_ordering_but_binds_truth_evidence(self):
        study = manifest()
        first = ev.prepare(study, baseline_first=lambda: True)
        reverse = ev.prepare(study, baseline_first=lambda: False)
        self.assertNotEqual(first["planSha256"], reverse["planSha256"])
        original = ev.compare(first, [])["cohortSha256"]
        self.assertEqual(original, ev.compare(reverse, [])["cohortSha256"])
        study["cases"][0]["evidence"] = "The current limit is 43."
        updated = ev.prepare(study, baseline_first=lambda: True)
        self.assertNotEqual(original, ev.compare(updated, [])["cohortSha256"])

    def test_identical_options_cannot_score_as_different(self):
        identical = manifest()
        case = identical["cases"][0]
        case["baseline"] = dict(case["candidate"])
        for baseline_first in (True, False):
            plan = ev.prepare(identical, baseline_first=lambda: baseline_first)
            receipt = record(plan)
            for differing_label in ("correct", "grounded"):
                with self.subTest(baseline_first=baseline_first, differing_label=differing_label):
                    a = receipt["optionA"] if differing_label == "correct" else dict(
                        receipt["optionB"], grounded=False)
                    with self.assertRaisesRegex(ValueError, "identical_arm_label_mismatch"):
                        ev.compare(plan, [dict(receipt, optionA=a)])
            result = ev.compare(plan, [dict(receipt, optionA=receipt["optionB"])])
            self.assertEqual((0, 1, "HOLD_NO_IMPROVEMENT"),
                             (result["deltaPp"], result["ties"], result["decision"]))

    def test_same_answer_with_different_citations_can_score_differently(self):
        study = manifest()
        case = study["cases"][0]
        case["baseline"]["answer"] = case["candidate"]["answer"]
        plan = ev.prepare(study, baseline_first=lambda: True)
        result = ev.compare(plan, [record(plan)])
        self.assertEqual((1, 0, 1), (result["wins"], result["baselineGrounded"], result["candidateGrounded"]))

    def test_offline_five_all_correct_has_lower_bound_below_target(self):
        result = all_correct_result([f"holdout-{index}" for index in range(1, 6)])
        self.assertEqual((5, 5), (result["candidateCorrect"], result["scoredPairs"]))
        self.assertEqual("REVIEW_CANDIDATE", result["decision"])

        evidence = result["accuracyEvidence"]
        self.assertIsInstance(evidence["method"], str)
        self.assertTrue(evidence["method"].strip())
        self.assertEqual(5, evidence["distinctSourceGroups"])
        self.assertAlmostEqual(54.928, evidence["candidateLower95Pct"], places=3)
        self.assertIs(evidence["target90Supported"], False)

    def test_repeated_source_group_withholds_case_level_lower_bound(self):
        result = all_correct_result(["holdout-1"] * 5)
        self.assertEqual((5, 5), (result["candidateCorrect"], result["scoredPairs"]))

        evidence = result["accuracyEvidence"]
        self.assertEqual(1, evidence["distinctSourceGroups"])
        self.assertIsNone(evidence["candidateLower95Pct"])
        self.assertIs(evidence["target90Supported"], False)

    def test_offline_bound_above_target_remains_review_only(self):
        result = all_correct_result([f"holdout-{index}" for index in range(1, 30)])
        self.assertEqual((29, 29), (result["candidateCorrect"], result["scoredPairs"]))
        self.assertEqual("REVIEW_CANDIDATE", result["decision"])

        evidence = result["accuracyEvidence"]
        self.assertEqual(29, evidence["distinctSourceGroups"])
        self.assertIs(evidence["samplingAndIndependenceVerified"], False)
        self.assertGreater(evidence["candidateLower95Pct"], 90.0)
        self.assertIs(evidence["target90Supported"], False)


if __name__ == "__main__":
    unittest.main()
