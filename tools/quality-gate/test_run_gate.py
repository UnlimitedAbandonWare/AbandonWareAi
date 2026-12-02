import json
import io
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

# [WHY 2026-10-25] `python -B -m unittest <path>` from the repo root imports
# [WHY 2026-10-25] this file as a namespace-package member, so the test's own
# [WHY 2026-10-25] directory never lands on sys.path; insert it and the repo
# [WHY 2026-10-25] root from __file__ so the imports below work under every
# [WHY 2026-10-25] documented invocation (04a006d9 wave5 convention).
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repo root
sys.path.insert(0, str(Path(__file__).resolve().parent))      # sibling modules

import run_gate as gate


class QualityGateTest(unittest.TestCase):
    def test_owned_trace_carries_actual_identity_and_only_allowlisted_fields(self):
        body = {'sessionId': 7, 'traceTurnId': 9}
        snapshot = {'traceTurnId': 9, 'assistantMessageId': 8, 'diagnostics': {
            'observedModel': 'received-M', 'observedProvider': 'fixture',
            'fallbackCount': 1, 'executionMode.httpAttempts': 2,
            'provider.mainAttemptCount': 999, 'privateText': 'not exported'}}
        receipt = gate.project_trace(body, snapshot)
        self.assertTrue(receipt['validated'])
        self.assertEqual(receipt['diagnostics']['observedModel'], 'received-M')
        self.assertEqual(set(receipt['diagnostics']),
            {'observedModel', 'observedProvider', 'fallbackCount', 'executionMode.httpAttempts'})

    def test_wrong_turn_missing_provider_and_claimed_model_do_not_prove_identity(self):
        body = {'sessionId': 7, 'traceTurnId': 9}
        for snapshot in [
            {'traceTurnId': 10, 'assistantMessageId': 8, 'diagnostics': {'observedModel': 'M', 'observedProvider': 'fixture'}},
            {'traceTurnId': 9, 'assistantMessageId': 8, 'diagnostics': {'observedModel': 'M'}},
            {'traceTurnId': 9, 'assistantMessageId': 8, 'diagnostics': {'selectedModel': 'M', 'modelUsed': 'M'}}]:
            self.assertFalse(gate.project_trace(body, snapshot)['validated'])

    def test_conflicting_actual_response_and_trace_fail_closed(self):
        body = {'sessionId': 7, 'traceTurnId': 9, 'observedModel': 'response-M', 'observedProvider': 'fixture'}
        snapshot = {'traceTurnId': 9, 'assistantMessageId': 8,
                    'diagnostics': {'observedModel': 'different-M', 'observedProvider': 'fixture'}}
        self.assertFalse(gate.project_trace(body, snapshot)['validated'])

    def test_nonpositive_or_boolean_response_ids_cannot_open_a_trace(self):
        snapshot = {'traceTurnId': 9, 'assistantMessageId': 8,
                    'diagnostics': {'observedModel': 'M', 'observedProvider': 'fixture'}}
        for session in [None, 0, -1, True, '7']:
            self.assertFalse(gate.project_trace({'sessionId': session, 'traceTurnId': 9}, snapshot)['validated'])

    def test_trace_access_failure_has_one_get_and_no_retry(self):
        opener = SimpleNamespace(open=unittest.mock.Mock(side_effect=urllib.error.HTTPError(
            'http://127.0.0.1:18180/owned', 403, 'Forbidden', {}, io.BytesIO(b''))))
        receipt = gate.capture_trace(opener, 'http://127.0.0.1:18180',
            {'sessionId': 7, 'traceTurnId': 9}, 1)
        self.assertFalse(receipt['validated'])
        self.assertEqual(receipt['httpStatus'], 403)
        self.assertEqual(opener.open.call_count, 1)
        self.assertEqual(opener.open.call_args.args[0].full_url,
            'http://127.0.0.1:18180/api/chat/sessions/7/traces/turn_9/html?format=json')

    def test_missing_pointer_has_no_network_call(self):
        opener = SimpleNamespace(open=unittest.mock.Mock())
        self.assertFalse(gate.capture_trace(opener, 'http://127.0.0.1:18180', {}, 1)['validated'])
        opener.open.assert_not_called()

    def test_missing_evidence_is_unknown_not_zero(self):
        row = gate.project({'content': 'answer'}, 200, {}, 10, 'q1')
        self.assertIsNone(row['evidenceCount'])
        self.assertIsNone(gate.summarize([row])['zeroEvidenceRate'])

    def test_explicit_empty_evidence_is_zero(self):
        row = gate.project({'content': 'answer', 'evidence': []}, 200, {}, 10, 'q1')
        self.assertEqual(row['evidenceCount'], 0)
        self.assertEqual(gate.summarize([row])['zeroEvidenceRate'], 1)

    def test_requested_model_is_not_observed_provider(self):
        row = gate.project({'content': 'answer', 'modelUsed': 'requested'}, 200, {}, 10, 'q1')
        self.assertIsNone(row['observedProvider'])

    def test_rescue_urls_require_valid_attribution(self):
        body = {'content': 'answer', 'googleSearchRescue': {'reasonCode': 'TIMEOUT',
                'answer': {'metadata': {'groundingChunks': [{'web': {'uri': 'https://fake.invalid'}}]}}}}
        self.assertEqual(gate.project(body, 200, {}, 10, 'q1')['rescueSources'], [])

    def test_unjudged_answer_is_not_correct(self):
        summary = gate.summarize([gate.project({'content': 'answer'}, 200, {}, 10, 'q1')])
        self.assertIsNone(summary['answerAccuracy'])
        self.assertEqual(summary['judgedCount'], 0)

    def test_partial_or_different_dataset_cannot_compare(self):
        baseline = {'contract': {'goldenSha256': 'x'}, 'complete': True, 'rows': [{'id': 'q1'}], 'summary': {}}
        current = {'contract': {'goldenSha256': 'x'}, 'complete': False, 'rows': [{'id': 'q1'}], 'summary': {}}
        self.assertEqual(gate.compare(baseline, current)[0], 'INCOMPARABLE')
        current['complete'] = True
        current['contract']['goldenSha256'] = 'y'
        self.assertEqual(gate.compare(baseline, current)[0], 'INCOMPARABLE')

    def test_regression_returns_failure(self):
        before = {'contract': {}, 'complete': True, 'rows': [{'id': 'q1', 'correct': True}],
                  'summary': {'answerAccuracy': 1, 'p95Ms': 100, 'httpSuccessRate': 1}}
        after = {**before, 'summary': {'answerAccuracy': 0, 'p95Ms': 100, 'httpSuccessRate': 1}}
        self.assertEqual(gate.compare(before, after)[0], 'REGRESSION')

    def test_losing_citations_cannot_improve_quality_by_shrinking_the_denominator(self):
        rows = [{'id': ident, 'correct': True, 'citationRequired': True,
                 'citationCorrect': cited, 'citations': ['https://example.org/source'],
                 'evidenceCount': 0, 'generationSucceeded': True, 'latencyMs': 100}
                for ident, cited in [('q1', True), ('q2', False)]]
        after_rows = [dict(row) for row in rows]
        after_rows[1].update(citationRequired=False, citationCorrect=None, citations=[])
        before = {'contract': {}, 'complete': True, 'rows': rows, 'summary': gate.summarize(rows)}
        after = {**before, 'rows': after_rows, 'summary': gate.summarize(after_rows)}
        self.assertEqual(before['summary']['citationAccuracy'], .5)
        self.assertEqual(after['summary']['citationAccuracy'], 1)
        self.assertEqual(gate.compare(before, after)[0], 'REGRESSION')
        self.assertIn('citationCoverageLost', gate.compare(before, after)[1])
        self.assertEqual(before['summary']['citationRequiredCount'], 2)
        self.assertEqual(after['summary']['citationJudgedCount'], 1)
        self.assertEqual(after['summary']['citationCoverageRate'], .5)

    def test_new_citations_on_another_row_cannot_mask_existing_row_citation_loss(self):
        rows = [{'id': 'q1', 'correct': True, 'citationRequired': True, 'citationCorrect': True},
                {'id': 'q2', 'correct': True, 'citationRequired': False, 'citationCorrect': None}]
        after_rows = [dict(row) for row in rows]
        after_rows[0].update(citationRequired=False, citationCorrect=None)
        after_rows[1].update(citationRequired=True, citationCorrect=True)
        before = {'contract': {}, 'complete': True, 'rows': rows, 'summary': gate.summarize(rows)}
        after = {**before, 'rows': after_rows, 'summary': gate.summarize(after_rows)}
        self.assertEqual(before['summary']['citationAccuracy'], after['summary']['citationAccuracy'])
        self.assertEqual(gate.compare(before, after), ('REGRESSION', ['citationCoverageLost']))

    def test_uncited_rows_remain_not_applicable_and_have_explicit_denominators(self):
        rows = [{'id': 'q1', 'correct': True, 'citationRequired': False, 'citationCorrect': None}]
        summary = gate.summarize(rows)
        self.assertIsNone(summary['citationAccuracy'])
        self.assertEqual(summary['citationRequiredCount'], 0)
        self.assertEqual(summary['citationJudgedCount'], 0)
        self.assertEqual(summary['citationCoverageRate'], 0)
        report = {'contract': {}, 'complete': True, 'rows': rows, 'summary': summary}
        self.assertEqual(gate.compare(report, report), ('NO_REGRESSION', []))

    def test_unjudged_complete_comparison_cannot_pass(self):
        report = {'contract': {}, 'complete': True, 'rows': [{'id': 'q1', 'correct': None}], 'summary': {}}
        self.assertEqual(gate.compare(report, report)[0], 'INCOMPARABLE')

    def test_http_200_provider_failure_is_not_answer_success(self):
        row = gate.project({'content': 'LLM call failed', 'generationTermination': {
            'status': 'failed', 'reason': 'rate_limited'}}, 200, {}, 10, 'q1')
        self.assertFalse(row['generationSucceeded'])
        self.assertEqual(gate.summarize([row])['httpSuccessRate'], 0)

    def test_regular_citation_is_projected_and_requires_judgment(self):
        row = gate.project({'content': 'answer', 'evidence': [{'marker': '[W1]', 'source': 'https://example.org/real'}]}, 200, {}, 10, 'q1')
        self.assertEqual(row['citations'], ['https://example.org/real'])
        row['correct'] = True
        report = {'contract': {}, 'complete': True, 'rows': [row], 'summary': gate.summarize([row])}
        self.assertEqual(gate.compare(report, report)[0], 'INCOMPARABLE')

    def test_judge_invalid_json_and_out_of_range_fail(self):
        for value in ['not json', '{"correct":2,"citationCorrect":true}', '{}', '[]', 'null']:
            with self.assertRaises(ValueError): gate.parse_judgment(value)

    def test_judge_extra_fields_cannot_overwrite_observed_receipts(self):
        row = gate.project({'content': 'answer', 'observedModel': 'actual-model',
            'evidence': [{'source': 'https://example.org/unknown'}]}, 200, {}, 10, 'q')
        original = {key: row[key] for key in ('observedModel', 'citationRequired', 'generationSucceeded', 'citations')}
        judged = gate.parse_judgment(json.dumps({'correct': True, 'citationCorrect': True,
            'observedModel': 'requested-model', 'citationRequired': False,
            'generationSucceeded': False, 'citations': [], 'traceReceipt': {'validated': True}}))
        row.update(judged)
        self.assertEqual(set(judged), {'correct', 'citationCorrect'})
        self.assertEqual({key: row[key] for key in original}, original)
        self.assertFalse(gate.citation_content_available({
            'sourceText': 'Checked fact.', 'expectedSource': 'https://example.org/reference'}, row))

    def test_judge_format_diagnostic_never_exports_text_or_extra_keys(self):
        for text, shape in [('private-sentinel', 'invalid'),
                            ('```json\n{"correct":true,"citationCorrect":null}\n```', 'invalid'),
                            ('{"correct":true,"citationCorrect":null,"private-sentinel":"private-value"}', 'object')]:
            receipt = gate.judge_format_receipt(text)
            self.assertEqual(receipt['jsonShape'], shape)
            self.assertEqual(receipt['textHash'], gate.sha(text))
            self.assertNotIn('private-sentinel', json.dumps(receipt))
            self.assertNotIn('private-value', json.dumps(receipt))
        self.assertTrue(gate.judge_format_receipt('```json\n{}\n```')['codeFenced'])

    def test_failed_judge_cannot_turn_valid_json_into_a_quality_pass(self):
        model = 'fixture-api'
        policy = SimpleNamespace(load_catalog=lambda **kw: [{'id': model, 'status': 'configured'}],
            load_policy=lambda: {}, lane_of=lambda *args: 'api', OK_STATUSES={'configured'},
            check=lambda *args, **kw: {'verdict': 'OK'})
        spec = SimpleNamespace(loader=SimpleNamespace(exec_module=lambda module: None))
        answer = ({'content': 'synthetic answer', 'observedModel': model, 'observedProvider': 'fixture',
                   'sessionId': 7, 'traceTurnId': 9, 'evidence': []}, 200, {}, 10)
        judge = ({'content': '{"correct":true,"citationCorrect":null}', 'observedModel': model,
                  'generationTermination': {'status': 'failed', 'reason': 'rate_limited'}}, 200, {}, 10)
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gate.importlib.util, 'spec_from_file_location', return_value=spec), \
             patch.object(gate.importlib.util, 'module_from_spec', return_value=policy), \
             patch.object(gate, 'capture_trace', return_value={'validated': True, 'diagnostics': {
                 'observedModel': model, 'observedProvider': 'fixture'}}) as traces, \
             patch.object(gate, 'send', side_effect=[answer, judge]):
            out = Path(directory) / 'fresh'
            code = gate.main(['--baseline', '--model', model, '--judge-model', model,
                              '--limit', '1', '--out', str(out)])
            report = json.loads((out / 'results.json').read_text())
        self.assertEqual(code, 1)
        self.assertEqual(report['stopReason'], 'judge_generation_failed')
        self.assertFalse(report['complete'])
        self.assertIsNone(report['summary']['answerAccuracy'])
        self.assertEqual(traces.call_count, 1)

    def test_answer_and_judge_use_owned_actual_observations(self):
        model = 'fixture-api'
        policy = SimpleNamespace(load_catalog=lambda **kw: [{'id': model, 'status': 'configured'}],
            load_policy=lambda: {}, lane_of=lambda *args: 'api', OK_STATUSES={'configured'},
            check=unittest.mock.Mock(return_value={'verdict': 'OK'}))
        spec = SimpleNamespace(loader=SimpleNamespace(exec_module=lambda module: None))
        answer = ({'content': 'synthetic answer', 'sessionId': 7, 'traceTurnId': 9, 'evidence': []}, 200, {}, 10)
        judge = ({'content': '{"correct":true,"citationCorrect":false}',
                  'sessionId': 10, 'traceTurnId': 12}, 200, {}, 10)
        receipts = [{'validated': True, 'traceTurnId': turn, 'assistantMessageId': turn-1,
                     'diagnostics': {'observedModel': 'actual-api', 'observedProvider': 'fixture'}}
                    for turn in (9, 12)]
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gate.importlib.util, 'spec_from_file_location', return_value=spec), \
             patch.object(gate.importlib.util, 'module_from_spec', return_value=policy), \
             patch.object(gate, 'capture_trace', side_effect=receipts) as traces, \
             patch.object(gate, 'send', side_effect=[answer, judge]):
            out = Path(directory) / 'fresh'
            code = gate.main(['--baseline', '--model', model, '--judge-model', model,
                              '--limit', '1', '--out', str(out)])
            report = json.loads((out / 'results.json').read_text(encoding='utf-8'))
        self.assertEqual(code, 0)
        self.assertEqual(report['rows'][0]['observedModel'], 'actual-api')
        self.assertEqual(report['rows'][0]['observationSource'], 'owned_trace')
        self.assertEqual(report['traceGetAttempts'], 2)
        self.assertEqual(report['summary']['answerAccuracy'], 1)
        self.assertIsNone(report['rows'][0]['citationCorrect'])
        self.assertEqual(report['rows'][0]['citationStatus'], 'NOT_APPLICABLE')
        self.assertIsNone(report['summary']['citationAccuracy'])
        self.assertEqual([call.args[1] for call in policy.check.call_args_list], ['actual-api', 'actual-api'])
        self.assertIs(traces.call_args_list[0].args[0], traces.call_args_list[1].args[0])

    def test_judge_parse_failure_retries_once_then_judges(self):
        model = 'fixture-api'
        policy = SimpleNamespace(load_catalog=lambda **kw: [{'id': model, 'status': 'configured'}],
            load_policy=lambda: {}, lane_of=lambda *args: 'api', OK_STATUSES={'configured'},
            check=unittest.mock.Mock(return_value={'verdict': 'OK'}))
        spec = SimpleNamespace(loader=SimpleNamespace(exec_module=lambda module: None))
        answer = ({'content': 'synthetic answer', 'sessionId': 7, 'traceTurnId': 9, 'evidence': []}, 200, {}, 10)
        bad_judge = ({'content': 'not json', 'sessionId': 10, 'traceTurnId': 12}, 200, {}, 10)
        good_judge = ({'content': '{"correct":true,"citationCorrect":null}',
                       'sessionId': 11, 'traceTurnId': 13}, 200, {}, 10)
        receipts = [{'validated': True, 'traceTurnId': turn, 'assistantMessageId': turn - 1,
                     'diagnostics': {'observedModel': 'actual-api', 'observedProvider': 'fixture'}}
                    for turn in (9, 13)]
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gate.importlib.util, 'spec_from_file_location', return_value=spec), \
             patch.object(gate.importlib.util, 'module_from_spec', return_value=policy), \
             patch.object(gate, 'capture_trace', side_effect=receipts), \
             patch.object(gate, 'send', side_effect=[answer, bad_judge, good_judge]):
            out = Path(directory) / 'fresh'
            code = gate.main(['--baseline', '--model', model, '--judge-model', model,
                              '--limit', '1', '--out', str(out)])
            report = json.loads((out / 'results.json').read_text(encoding='utf-8'))
        self.assertEqual(code, 0)
        self.assertEqual(report['judgePostAttempts'], 2)
        self.assertEqual(report['rows'][0]['correct'], True)
        self.assertEqual(report['summary']['answerAccuracy'], 1)

    def test_judge_429_never_retries(self):
        model = 'fixture-api'
        policy = SimpleNamespace(load_catalog=lambda **kw: [{'id': model, 'status': 'configured'}],
            load_policy=lambda: {}, lane_of=lambda *args: 'api', OK_STATUSES={'configured'},
            check=unittest.mock.Mock(return_value={'verdict': 'OK'}))
        spec = SimpleNamespace(loader=SimpleNamespace(exec_module=lambda module: None))
        answer = ({'content': 'synthetic answer', 'sessionId': 7, 'traceTurnId': 9, 'evidence': []}, 200, {}, 10)
        judge_429 = ({'reasonCode': 'rate_limited'}, 429, {}, 10)
        receipt = {'validated': True, 'traceTurnId': 9, 'assistantMessageId': 8,
                   'diagnostics': {'observedModel': 'actual-api', 'observedProvider': 'fixture'}}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gate.importlib.util, 'spec_from_file_location', return_value=spec), \
             patch.object(gate.importlib.util, 'module_from_spec', return_value=policy), \
             patch.object(gate, 'capture_trace', return_value=receipt), \
             patch.object(gate, 'send', side_effect=[answer, judge_429]):
            out = Path(directory) / 'fresh'
            code = gate.main(['--baseline', '--model', model, '--judge-model', model,
                              '--limit', '1', '--out', str(out)])
            report = json.loads((out / 'results.json').read_text(encoding='utf-8'))
        self.assertEqual(code, 1)
        self.assertEqual(report['stopReason'], 'judge_rate_limited')
        self.assertEqual(report['judgePostAttempts'], 1)
        self.assertFalse(report['complete'])

    def test_judge_parse_failure_twice_stops_run(self):
        model = 'fixture-api'
        policy = SimpleNamespace(load_catalog=lambda **kw: [{'id': model, 'status': 'configured'}],
            load_policy=lambda: {}, lane_of=lambda *args: 'api', OK_STATUSES={'configured'},
            check=unittest.mock.Mock(return_value={'verdict': 'OK'}))
        spec = SimpleNamespace(loader=SimpleNamespace(exec_module=lambda module: None))
        answer = ({'content': 'synthetic answer', 'sessionId': 7, 'traceTurnId': 9, 'evidence': []}, 200, {}, 10)
        bad1 = ({'content': 'not json', 'sessionId': 10, 'traceTurnId': 12}, 200, {}, 10)
        bad2 = ({'content': '[1,2]', 'sessionId': 11, 'traceTurnId': 14}, 200, {}, 10)
        receipt = {'validated': True, 'traceTurnId': 9, 'assistantMessageId': 8,
                   'diagnostics': {'observedModel': 'actual-api', 'observedProvider': 'fixture'}}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gate.importlib.util, 'spec_from_file_location', return_value=spec), \
             patch.object(gate.importlib.util, 'module_from_spec', return_value=policy), \
             patch.object(gate, 'capture_trace', return_value=receipt), \
             patch.object(gate, 'send', side_effect=[answer, bad1, bad2]):
            out = Path(directory) / 'fresh'
            code = gate.main(['--baseline', '--model', model, '--judge-model', model,
                              '--limit', '1', '--out', str(out)])
            report = json.loads((out / 'results.json').read_text(encoding='utf-8'))
        self.assertEqual(code, 1)
        self.assertEqual(report['stopReason'], 'judge_parse_failed')
        self.assertEqual(report['judgePostAttempts'], 2)
        self.assertFalse(report['complete'])

    def test_golden_distribution(self):
        golden = gate.load_golden(Path(__file__).with_name('golden.jsonl'))
        self.assertEqual(len(golden), 120)
        self.assertEqual({k: sum(r['category'] == k for r in golden) for k in
                          ['fact_web', 'internal_rag', 'relation', 'interview']},
                         {'fact_web': 40, 'internal_rag': 40, 'relation': 20, 'interview': 20})

    def test_web_questions_have_checked_primary_source_content(self):
        golden = gate.load_golden(Path(__file__).with_name('golden.jsonl'))
        for row in golden:
            if row['category'] != 'fact_web': continue
            self.assertTrue(row.get('sourceText'), row['id'])
            self.assertEqual(row.get('sourceCheckedAt'), '2026-10-11')
            self.assertTrue(row.get('sourceVersion'), row['id'])

    def test_missing_web_source_content_cannot_enter_a_judged_run(self):
        row = {'id': 'q', 'category': 'fact_web', 'question': 'synthetic',
               'expected': 'expected', 'sourceType': 'web', 'expectedSource': 'https://example.org'}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'fixture.jsonl'; path.write_text(json.dumps(row), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'web_source_content_missing'): gate.load_golden(path)

    def test_unmapped_citation_cannot_be_judged_from_unrelated_reference(self):
        row = gate.project({'content': 'answer', 'evidence': [{'source': 'https://example.org/unknown'}]}, 200, {}, 10, 'q')
        question = {'sourceText': 'Checked fact.', 'expectedSource': 'https://example.org/reference'}
        self.assertFalse(gate.citation_content_available(question, row))
        question['expectedSource'] = 'https://example.org/unknown'
        self.assertTrue(gate.citation_content_available(question, row))

    def test_filtered_citation_is_required_and_unknown_not_not_applicable(self):
        row = gate.project({'content': 'answer', 'evidence': [{'source': 'https://example.org/?query=private'}]}, 200, {}, 10, 'q')
        self.assertTrue(row['citationRequired'])
        self.assertEqual(row['citationUnmappedCount'], 1)
        self.assertEqual(row['citations'], [])


if __name__ == '__main__': unittest.main()
