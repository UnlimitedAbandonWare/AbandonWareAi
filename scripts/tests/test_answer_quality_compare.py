"""Comparison must expose per-case regressions and refuse mismatched experiments."""
import copy
import unittest

from scripts.answer_quality import core, runs


def run(candidate, scores):
    rows = [{"caseId": f"SYNTH-{i}", "candidateId": candidate, "surface": "llm",
             "caseHash": f"case-{i}", "split": "holdout", "hardGates": [],
             "qualityVerdict": "REVIEW", "semantic": {"score": score},
             "objective": {"score": 100, "verdict": "PASS"}}
            for i, score in enumerate(scores)]
    return {"kind": "score", "identity": {"dataset": "fixed", "sourceIdentity": "fixed"}, "rows": rows}


class CompareContractTest(unittest.TestCase):
    def test_saved_comparison_cannot_forge_mean_without_changing_pairs(self):
        import tempfile
        from pathlib import Path
        result = runs.compare_runs(run('baseline', [0, 100]), run('candidate', [100, 75]))
        result.update(runId='SYNTH-FORGED', meanDelta=999)
        with tempfile.TemporaryDirectory() as temp:
            folder = runs.write_run(result, Path(temp) / 'SYNTH-FORGED', Path(temp))
            with self.assertRaisesRegex(core.ContractError, 'comparison_summary_mismatch'):
                runs.read_run(folder)

    def episode(self):
        rows = run('candidate', [100, 100])['rows']
        for index, row in enumerate(rows):
            row.update(episodeId='SYNTH-EP', turnIndex=index + 1, stabilityProbeId='SYNTH-ANCHOR',
                       anchorHash='fixed-anchor', turnObservation={'observedModel': 'fixture-a',
                       'requestedModel': 'fixture-a', 'contextCount': 1, 'historyCount': None})
        return rows

    def test_followup_with_same_anchor_retains_valid_denominator(self):
        result = runs.episode_stability(self.episode())
        self.assertEqual((1, 0, 0.0), (result['eligibleEpisodes'], result['followupFailures'], result['failureRate']))

    def test_followup_model_switch_is_separate_cohort(self):
        rows = self.episode()
        rows[1]['turnObservation']['observedModel'] = 'fixture-b'
        result = runs.episode_stability(rows)
        self.assertEqual(1, result['modelChanged'])
        self.assertEqual(0, result['eligibleEpisodes'])
        self.assertIsNone(result['failureRate'])

    def test_followup_missing_evidence_is_separate_cohort(self):
        rows = self.episode()
        rows[1]['turnObservation']['contextCount'] = 0
        result = runs.episode_stability(rows)
        self.assertEqual(1, result['evidenceChanged'])
        self.assertIsNone(result['failureRate'])

    def test_followup_stale_answer_is_failure_after_passing_first(self):
        rows = self.episode()
        rows[1]['hardGates'] = ['stale_turn']
        self.assertEqual(1.0, runs.episode_stability(rows)['failureRate'])

    def test_followup_only_not_run_is_incomplete_not_failure(self):
        rows = self.episode()
        rows[1]['semantic']['score'] = None
        result = runs.episode_stability(rows)
        self.assertEqual(1, result['incomplete'])
        self.assertEqual(0, result['followupFailures'])
        self.assertIsNone(result['failureRate'])

    def test_fixture_episodes_use_identical_question_reference_scope(self):
        from pathlib import Path
        cases = core.load_cases(Path(__file__).resolve().parents[2] /
                                'docs/evaluation/answer-quality/cases.synthetic.jsonl')
        episodes = {}
        for case in cases:
            if case.get('episodeId'):
                episodes.setdefault(case['episodeId'], []).append(case)
        self.assertEqual(9, len(episodes))
        for pair in episodes.values():
            for field in ('question', 'reference', 'retrievedContexts', 'stabilityProbeId', 'retrievalScopeId'):
                self.assertEqual(pair[0].get(field), pair[1].get(field), field)
            self.assertTrue(pair[0].get('stabilityProbeId'))
            self.assertEqual([pair[0]['caseId']], pair[1]['permittedHistory'])

    def test_average_improvement_does_not_hide_regression(self):
        result = runs.compare_runs(run("baseline", [0, 100]), run("candidate", [100, 75]))
        self.assertEqual((1, 1, 0), (result["wins"], result["losses"], result["ties"]))
        self.assertEqual(37.5, result["meanDelta"])
        self.assertEqual(1, result["exitCode"])
        self.assertEqual("SYNTH-1", result["worstRegressions"][0]["caseId"])

    def test_missing_score_is_incomplete_and_never_zero(self):
        result = runs.compare_runs(run("baseline", [100, 100]), run("candidate", [100, None]))
        self.assertEqual(4, result["exitCode"])
        self.assertEqual(1, result["incomplete"])
        self.assertIsNone(result["meanDelta"])

    def test_duplicate_pair_and_source_drift_are_invalid(self):
        a, b = run("baseline", [100]), run("candidate", [100])
        b["rows"].append(copy.deepcopy(b["rows"][0]))
        with self.assertRaisesRegex(core.ContractError, "duplicate_pair"):
            runs.compare_runs(a, b)
        b = run("candidate", [100])
        b["identity"]["sourceIdentity"] = "different"
        with self.assertRaisesRegex(core.ContractError, "comparison_identity"):
            runs.compare_runs(a, b)

    def test_hard_gate_regression_overrides_equal_scores(self):
        a, b = run("baseline", [100]), run("candidate", [100])
        b["rows"][0]["hardGates"] = ["stale_turn"]
        self.assertEqual(1, runs.compare_runs(a, b)["exitCode"])


if __name__ == "__main__":
    unittest.main()
