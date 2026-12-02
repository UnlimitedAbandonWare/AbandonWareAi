"""Synthetic reports cannot execute answer markup or silently alter evidence."""
import tempfile
import json
import hashlib
import unittest
from pathlib import Path

from scripts.answer_quality import core, report, runs


class ReportContractTest(unittest.TestCase):
    def test_forged_episode_metadata_cannot_pass_score_verification(self):
        fixtures = Path(__file__).resolve().parents[2] / 'docs/evaluation/answer-quality'
        inputs = runs.load_inputs(fixtures / 'cases.synthetic.jsonl', fixtures / 'dataset.manifest.json')
        result = runs.score_cases(inputs, 'candidate', {'mode': 'mock', 'runId': 'SYNTH-METADATA',
                                                       'sourceIdentity': 'source'})
        result['rows'][0].update(turnIndex=99, anchorHash='tampered-anchor')
        with self.assertRaisesRegex(core.ContractError, 'row_score_mismatch'):
            runs._verify_scores(result)

    def test_report_exposes_native_filters_identity_and_case_evidence(self):
        result = {'kind': 'score', 'runId': 'SYNTH-REPORT', 'identity': {'sourceIdentity': 'source-proof'},
                  'scoringInputs': {'cases': [{'caseId': 'SYNTH-X', 'question': 'fixed question',
                       'reference': {'text': 'fixed reference'}, 'retrievedContexts': [{'text': 'fixed context'}]}]},
                  'rows': [{'caseId': 'SYNTH-X', 'surface': 'llm', 'dataClass': 'synthetic_public'}]}
        html = report.render(result, {'rows': 1})
        for label in ('Surface', 'Tag', 'Split', 'Model', 'Candidate', 'Reason', 'Judge', 'Observation'):
            self.assertIn('<label>' + label, html)
        for value in ('source-proof', 'fixed question', 'fixed reference', 'fixed context'):
            self.assertIn(value, html)

    def test_consistently_rehashed_false_scores_are_rejected(self):
        root = Path(__file__).resolve().parents[2]
        fixtures = root / 'docs/evaluation/answer-quality'
        inputs = runs.load_inputs(fixtures / 'cases.synthetic.jsonl', fixtures / 'dataset.manifest.json')
        result = runs.score_cases(inputs, 'baseline', {'mode': 'mock', 'runId': 'SYNTH-FALSE',
                                                      'sourceIdentity': 'test-source'})
        # Preserve the recorded judge distribution but forge a consistent row/summary/manifest.
        result['rows'][0]['semantic']['score'] = 99
        result['summary'] = runs.summarize(result['rows'])
        with tempfile.TemporaryDirectory() as temp:
            folder = runs.write_run(result, Path(temp) / 'SYNTH-FALSE', Path(temp))
            with self.assertRaisesRegex(core.ContractError, 'row_score_mismatch'):
                runs.read_run(folder)

    def test_browser_timeline_artifact_has_a_separate_bounded_reader(self):
        # Browser timelines repeat frames; their artifact budget is distinct from dataset inputs.
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            result = {'schemaVersion': 'demo1.answer-quality.browser.v1', 'runId': 'SYNTH-BROWSER',
                      'deviceObserved': False, 'observations': [{'caseId': 'SYNTH-DISPLAY-001',
                          'candidateId': 'candidate', 'dataClass': 'synthetic_public', 'finalViewport': '합성',
                          'verdict': {'status': 'PASS', 'reasonCodes': []}, 'expectationMatched': True,
                          'timeline': ['SYNTHETIC-' * 1000] * 470}]}
            payload = core.canonical(result)
            self.assertGreater(len(payload), core.MAX_JSON_BYTES)
            (folder / 'browser-result.json').write_bytes(payload)
            manifest = {'schemaVersion': 'demo1.answer-quality.browser-manifest.v1',
                        'files': {'browser-result.json': hashlib.sha256(payload).hexdigest()}}
            (folder / 'manifest.json').write_bytes(core.canonical(manifest))
            self.assertTrue(runs.browser_report(folder).is_file())
            with self.assertRaisesRegex(core.ContractError, 'oversized_json'):
                core.read_json(folder / 'browser-result.json')

    def test_error_na_and_not_run_remain_distinct_in_html(self):
        outputs = []
        for state, reason in [('ERROR', 'model_mismatch'), ('NOT_APPLICABLE', 'reference_absent'),
                              ('NOT_RUN', 'judge_not_executed')]:
            row = {'caseId': 'SYNTH-X', 'surface': 'llm', 'dataClass': 'synthetic_public',
                   'semantic': {'score': None, 'executionStatus': state, 'reasonCode': reason},
                   'metrics': {'reference': {'score': None, 'executionStatus': state, 'reasonCode': reason}}}
            html = report.render({'kind': 'score', 'rows': [row]}, {})
            self.assertIn(reason, html)
            self.assertIn(state, html)
            outputs.append(html)
        self.assertEqual(3, len(set(outputs)))

    def test_serialization_roundtrip_preserves_report_bytes(self):
        result = {"kind": "compare", "rows": [], "runId": "SYNTH-X"}
        summary = {"wins": 1, "losses": 1, "nested": {"z": 0, "a": 1}}
        restored = json.loads(core.canonical(summary))
        self.assertEqual(report.render(result, summary), report.render(result, restored))

    def test_html_is_escaped_and_no_external_asset_or_script(self):
        data = {"kind": "score", "runId": "SYNTH-REPORT", "judgeMode": "mock", "rows": [{
            "caseId": "SYNTH-X", "surface": "llm", "candidateId": "candidate", "split": "holdout",
            "actualOutput": '</script><script>alert(1)</script><img src="https://example.invalid/x">',
            "dataClass": "synthetic_public", "qualityVerdict": "FAIL",
            "objective": {"score": 0}, "semantic": {"score": None}}]}
        html = report.render(data, {"rows": 1})
        self.assertNotIn("<script>", html)
        self.assertNotIn('<img src=', html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("UNVALIDATED", html)
        self.assertIn("mock", html)
        self.assertIn("NOT_RUN", html)

    def test_private_answer_is_not_reported(self):
        with self.assertRaisesRegex(core.ContractError, "report_provenance"):
            report.render({"kind": "score", "rows": [{"dataClass": "unverified", "actualOutput": "PRIVATE"}]}, {})

    def test_output_escape_and_existing_run_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaises(core.ContractError):
                runs.safe_output(root / '../escape', root)
            target = root / 'SYNTH-RUN'
            runs.safe_output(target, root)
            with self.assertRaisesRegex(core.ContractError, "run_exists"):
                runs.safe_output(target, root)


if __name__ == "__main__":
    unittest.main()
