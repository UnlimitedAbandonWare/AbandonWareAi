"""Behavioral regressions for the offline answer-quality contracts."""
import copy
import json
import math
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

from scripts.answer_quality import core


class ScoringContractTest(unittest.TestCase):
    def test_probability_expectation_is_quality_not_certainty(self):
        # Removing probability weighting or substituting confidence must fail.
        result = core.score_distribution({
            "type": "score", "score": 3.0, "confidence": 0.99,
            "probabilities": {"0": 0, "1": 0, "2": 0.5, "3": 0, "4": 0.5},
        })
        self.assertEqual(75.0, result["score"])
        self.assertEqual("SCORED", result["executionStatus"])

    def test_invalid_distribution_is_error_without_a_score(self):
        valid = {"type": "score", "score": 4,
                 "probabilities": {str(i): float(i == 4) for i in range(5)}}
        for change in ({"score": 3}, {"score": True}, {"type": "choice"},
                       {"probabilities": {"0": 1}},
                       {"probabilities": {"0": -1, "1": 1, "2": 1, "3": 0, "4": 0}},
                       {"probabilities": {str(i): .3 for i in range(5)}},
                       {"probabilities": {str(i): math.nan for i in range(5)}}):
            with self.subTest(change=change):
                result = core.score_distribution(dict(valid, **change))
                self.assertEqual("ERROR", result["executionStatus"])
                self.assertIsNone(result["score"])

    def test_huge_integer_is_invalid_not_an_unhandled_overflow(self):
        self.assertFalse(core.finite_number(10 ** 1000))
        result = core.score_distribution({'type': 'score', 'score': 10 ** 1000,
                                         'probabilities': {str(i): int(i == 4) for i in range(5)}})
        self.assertEqual('ERROR', result['executionStatus'])

    def test_missing_objective_is_inconclusive_and_empty_is_not_perfect(self):
        missing = core.objective_score(["a", "b"], [{"id": "a", "executed": True, "passed": True}])
        self.assertEqual((None, "INCONCLUSIVE", .5),
                         (missing["score"], missing["verdict"], missing["coverage"]))
        empty = core.objective_score([], [])
        self.assertIsNone(empty["score"])
        self.assertIsNone(empty["coverage"])
        self.assertEqual("NO_APPLICABLE_METRICS", empty["reasonCode"])

    def test_executed_failure_survives_other_missing_check(self):
        result = core.objective_score(["a", "b"], [{"id": "a", "executed": True, "passed": False}])
        self.assertEqual("FAIL", result["verdict"])
        self.assertIsNone(result["score"])

    def test_duplicate_objective_is_rejected(self):
        row = {"id": "a", "executed": True, "passed": True}
        with self.assertRaisesRegex(core.ContractError, "duplicate_check"):
            core.objective_score(["a"], [row, row])

    def test_required_error_does_not_shrink_semantic_denominator(self):
        metrics = {"a": {"executionStatus": "SCORED", "score": 100},
                   "b": {"executionStatus": "ERROR", "score": None}}
        result = core.semantic_score(metrics, {"a": .25, "b": .75}, {"a": True, "b": True})
        self.assertIsNone(result["score"])
        self.assertEqual(.25, result["coverage"])
        self.assertEqual(100, result["partialScore"])
        self.assertEqual("REVIEW", result["qualityVerdict"])

    def test_declared_na_is_excluded_but_failed_metric_cannot_claim_na(self):
        metrics = {"a": {"executionStatus": "SCORED", "score": 80},
                   "b": {"executionStatus": "NOT_APPLICABLE", "score": None}}
        result = core.semantic_score(metrics, {"a": .5, "b": .5}, {"a": True, "b": False})
        self.assertEqual((80, 1), (result["score"], result["coverage"]))
        bad = core.semantic_score(metrics, {"a": .5, "b": .5}, {"a": True, "b": True})
        self.assertIsNone(bad["score"])
        self.assertEqual("ERROR", bad["executionStatus"])

    def test_uncalibrated_scores_never_claim_quality_pass(self):
        result = core.semantic_score({"a": {"executionStatus": "SCORED", "score": 100}},
                                     {"a": 1}, {"a": True})
        self.assertEqual(100, result["score"])
        self.assertEqual("UNVALIDATED", result["calibrationStatus"])
        self.assertEqual("REVIEW", result["qualityVerdict"])

    def test_no_applicable_semantic_metrics_and_invalid_weights(self):
        result = core.semantic_score({"a": {"executionStatus": "NOT_APPLICABLE", "score": None}},
                                     {"a": 1}, {"a": False})
        self.assertIsNone(result["score"])
        self.assertIsNone(result["coverage"])
        for weights in ({"a": 0}, {"a": -1}, {"a": math.nan}, {"a": True}):
            with self.assertRaises(core.ContractError):
                core.semantic_score({}, weights, {"a": True})

    def test_same_input_is_deterministic_and_not_mutated(self):
        answer = {"type": "score", "score": 1, "probabilities": {str(i): float(i == 1) for i in range(5)}}
        original = copy.deepcopy(answer)
        self.assertEqual(core.score_distribution(answer), core.score_distribution(answer))
        self.assertEqual(original, answer)


def synthetic_case():
    return {"schemaVersion": "demo1.answer-quality.case.v1", "caseId": "SYNTH-LLM-001",
            "split": "holdout", "surface": "llm", "dataClass": "synthetic_public",
            "question": "가상 예제의 수는?", "instruction": "간단히 답하세요.",
            "retrievedContexts": [], "answerability": "answerable",
            "candidates": [{"candidateId": "baseline", "actualOutput": "2입니다."},
                           {"candidateId": "candidate", "actualOutput": "2입니다."}],
            "checks": {"mustMention": ["2"], "mustNotMention": []}, "tags": ["synthetic"]}


class InputContractTest(unittest.TestCase):
    def test_optional_nested_metadata_is_strict(self):
        for field, value in [('display', 'invalid'), ('display', {'scenario': 'x'}),
                             ('goldLabel', {'authorRole': 'agent', 'reviewedAt': 'today',
                                            'labelVersion': 'v1', 'ambiguity': '', 'unknown': 1}),
                             ('turnIndex', True)]:
            with self.subTest(field=field), self.assertRaises(core.ContractError):
                core.validate_cases([dict(synthetic_case(), **{field: value})])
        case = synthetic_case()
        case['candidates'][0]['renderEvents'] = 'invalid'
        with self.assertRaises(core.ContractError):
            core.validate_cases([case])

    def test_dataset_and_schema_agree_on_valid_and_invalid_types(self):
        import jsonschema
        root = Path(__file__).resolve().parents[2]
        schema = core.read_json(root / 'docs/evaluation/answer-quality/case.schema.json')
        cases = core.load_cases(root / 'docs/evaluation/answer-quality/cases.synthetic.jsonl')
        self.assertEqual(36, len(cases))
        self.assertEqual(72, sum(len(c['candidates']) for c in cases))
        for case in cases:
            jsonschema.validate(case, schema)
        for value in (0, None, [], True):
            case = dict(synthetic_case(), question=value)
            with self.assertRaises(core.ContractError):
                core.validate_cases([case])
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(case, schema)

    def test_duplicate_keys_nonfinite_and_oversize_rejected(self):
        for raw, reason in [(b'{"x":1,"x":2}', "duplicate_key"),
                            (b'{"x":NaN}', "nonfinite_json"),
                            (b'{"x":1e400}', "nonfinite_json"),
                            (b'{"x":Infinity}', "nonfinite_json"),
                            (b'x' * 101, "oversized_json")]:
            with self.subTest(reason=reason), self.assertRaisesRegex(core.ContractError, reason):
                core.strict_loads(raw, max_bytes=100)

    def test_valid_case_and_duplicate_ids(self):
        case = synthetic_case()
        self.assertEqual([case], core.validate_cases([case]))
        with self.assertRaisesRegex(core.ContractError, "duplicate_case"):
            core.validate_cases([case, copy.deepcopy(case)])

    def test_bad_schema_types_missing_final_and_unknown_fields(self):
        changes = [{"schemaVersion": "unknown"}, {"surface": "device"}, {"question": 3},
                   {"candidates": []}, {"reference": {"text": "", "sourceIds": []}},
                   {"dataClass": "private"}, {"unexpected": "field"}]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(core.ContractError):
                core.validate_cases([dict(synthetic_case(), **change)])
        for output in ("", "   ", None, 1):
            case = synthetic_case()
            case["candidates"][0]["actualOutput"] = output
            with self.assertRaises(core.ContractError):
                core.validate_cases([case])

    def test_partial_error_and_duplicate_candidates_rejected(self):
        for state in ("partial", "error", "timeout"):
            case = synthetic_case()
            case["candidates"][0]["state"] = state
            with self.assertRaisesRegex(core.ContractError, "missing_final"):
                core.validate_cases([case])
        case = synthetic_case()
        case["candidates"][1]["candidateId"] = "baseline"
        with self.assertRaisesRegex(core.ContractError, "duplicate_candidate"):
            core.validate_cases([case])

    def test_sources_cannot_cross_split_and_order_does_not_change_digest(self):
        a, b = synthetic_case(), synthetic_case()
        a.update(sourceFamily="SYNTH-F1", split="development")
        b.update(sourceFamily="SYNTH-F1", caseId="SYNTH-LLM-002")
        with self.assertRaisesRegex(core.ContractError, "split_leakage"):
            core.validate_cases([a, b])
        self.assertEqual(core.digest({"b": 1, "a": 2}), core.digest({"a": 2, "b": 1}))


class EndToEndCliTest(unittest.TestCase):
    def test_full_fixture_mock_replay_comparison_and_expected_failures(self):
        root = Path(__file__).resolve().parents[2]
        prefix = 'SYNTH-TEST-' + uuid.uuid4().hex[:10]
        base = root / 'output/answer-quality'

        def invoke(args, expected):
            proc = subprocess.run([sys.executable, '-X', 'utf8', '-B', 'scripts/answer_quality_eval.py', *args],
                                  cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(expected, proc.returncode, proc.stdout + proc.stderr)
            return json.loads(proc.stdout)

        invoke(['validate'], 0)
        for candidate in ('baseline', 'candidate'):
            result = invoke(['score', '--candidate', candidate, '--run', prefix + '-' + candidate], 1)
            self.assertEqual(36, result['summary']['rows'])
            self.assertEqual(9, result['summary']['objectiveFailures'])
            invoke(['verify-run', '--run-dir', str(base / (prefix + '-' + candidate))], 0)
        replay = invoke(['score', '--candidate', 'candidate', '--judge-mode', 'replay', '--replay-run',
                         str(base / (prefix + '-candidate')), '--run', prefix + '-replay'], 1)
        self.assertEqual(result['summary'], replay['summary'])
        comparison = invoke(['compare', '--baseline', str(base / (prefix + '-baseline')),
                             '--candidate', str(base / (prefix + '-candidate')),
                             '--out', str(base / (prefix + '-compare'))], 1)
        self.assertEqual((9, 9, 18), (comparison['wins'], comparison['losses'], comparison['ties']))
        invoke(['verify-run', '--run-dir', str(base / (prefix + '-compare'))], 0)
        invoke(['judge', '--mode', 'live'], 5)


if __name__ == "__main__":
    unittest.main()
