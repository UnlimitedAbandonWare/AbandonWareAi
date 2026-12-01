"""Offline adapter boundary tests; no external sockets are permitted."""
import copy
import socket
import threading
import time
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from scripts.answer_quality import core, jev_adapter as adapter, runs
from scripts import jev_payload_guard
from scripts.tests.test_answer_quality_core import synthetic_case


def response():
    return {"model": "typesafe-ai/jev", "answers": {"relevance": {
        "type": "score", "score": 4, "probabilities": {str(i): int(i == 4) for i in range(5)}}},
        "providerMetadata": {"gateway": {"cost": "0", "routing": {"resolvedProvider": "typesafe-ai"}}},
        "usage": {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0}}


class TransportContractTest(unittest.TestCase):
    def test_documented_input_output_usage_does_not_require_optional_total(self):
        payload = response()
        del payload['usage']['totalTokens']
        metrics = adapter.decode_response(core.canonical(payload), ['relevance'])
        self.assertEqual('SCORED', metrics['relevance']['executionStatus'])
        self.assertEqual(100, metrics['relevance']['score'])

    def test_prepared_provenance_bound_body_passes_existing_payload_guard(self):
        case = synthetic_case()
        body = adapter.prepare_request(case, case['candidates'][0], ['relevance'], core.digest(case))
        self.assertEqual([], jev_payload_guard.inspect(body, len(core.canonical(body))))

    def test_cancelled_evaluation_never_scores_or_calls_network(self):
        with patch.object(socket, "create_connection", side_effect=AssertionError("network_forbidden")):
            result = adapter.evaluate("mock", {}, ["relevance"], fixture=response(), cancelled=True)
        self.assertEqual("CANCELLED", result["status"])
        self.assertIsNone(result["metrics"]["relevance"]["score"])
        self.assertEqual(0, result["outboundCalls"])

    def test_mutation_after_manifest_load_cannot_approve_itself(self):
        fixture = Path(__file__).resolve().parents[2] / 'docs/evaluation/answer-quality'
        inputs = runs.load_inputs(fixture / 'cases.synthetic.jsonl', fixture / 'dataset.manifest.json')
        inputs['cases'][0]['candidates'][0]['actualOutput'] = '[SYNTHETIC] unapproved replacement'
        with self.assertRaisesRegex(core.ContractError, 'provenance_mismatch'):
            runs.score_cases(inputs, 'baseline', {'mode': 'mock', 'runId': 'SYNTH-TEST', 'sourceIdentity': 'source'})

    def test_mock_replay_and_live_hold_make_no_network_calls(self):
        identity = {"caseId": "SYNTH-LLM-001", "candidateId": "baseline", "version": "v1"}
        with patch.object(socket, "create_connection", side_effect=AssertionError("network_forbidden")):
            first = adapter.evaluate("mock", identity, ["relevance"], fixture=response())
            second = adapter.evaluate("replay", identity, ["relevance"], replay=first["receipt"])
            live = adapter.evaluate("live", identity, ["relevance"])
        self.assertEqual(100, first["metrics"]["relevance"]["score"])
        self.assertEqual(first["metrics"], second["metrics"])
        self.assertTrue(second["cacheHit"])
        self.assertEqual("HOLD", live["status"])
        self.assertEqual(0, live["outboundCalls"])

    def test_http_errors_never_become_zero_or_retries(self):
        for status in (301, 302, 307, 401, 402, 403, 429, 500, 503):
            with self.subTest(status=status):
                result = adapter.decode_response(core.canonical(response()), ["relevance"], status)
                self.assertEqual("ERROR", result["relevance"]["executionStatus"])
                self.assertIsNone(result["relevance"]["score"])

    def test_model_question_cost_usage_and_probability_validation(self):
        variants = []
        for key, value in (("model", "other"), ("model", None), ("answers", {}),
                           ("answers", {"unexpected": {}}), ("usage", {}), ("providerMetadata", {})):
            variants.append(dict(response(), **{key: value}))
        bad = response()
        bad["answers"]["relevance"]["score"] = 0
        variants.append(bad)
        for value in variants:
            with self.subTest(value=value):
                metrics = adapter.decode_response(core.canonical(value), ["relevance"])
                self.assertEqual("ERROR", metrics["relevance"]["executionStatus"])
                self.assertIsNone(metrics["relevance"]["score"])

    def test_duplicate_nan_oversize_and_deadline(self):
        for raw in (b'{"model":1,"model":2}', b'{"x":NaN}', b'x' * 65537):
            self.assertEqual("ERROR", adapter.decode_response(raw, ["relevance"])["relevance"]["executionStatus"])
        self.assertEqual("deadline_exceeded", adapter.decode_response(
            core.canonical(response()), ["relevance"], elapsed_ms=10001)["relevance"]["reasonCode"])

    def test_replay_binds_identity_content_and_receipt_hash(self):
        first = adapter.evaluate("mock", {"caseId": "SYNTH-1"}, ["relevance"], fixture=response())
        wrong = adapter.evaluate("replay", {"caseId": "SYNTH-2"}, ["relevance"], replay=first["receipt"])
        self.assertEqual("ERROR", wrong["metrics"]["relevance"]["executionStatus"])
        tampered = copy.deepcopy(first["receipt"])
        tampered["response"]["answers"]["relevance"]["score"] = 0
        wrong = adapter.evaluate("replay", {"caseId": "SYNTH-1"}, ["relevance"], replay=tampered)
        self.assertEqual("ERROR", wrong["metrics"]["relevance"]["executionStatus"])

    def test_synthetic_question_does_not_approve_modified_answer_or_context(self):
        case = synthetic_case()
        approved = core.digest(case)
        request = adapter.prepare_request(case, case["candidates"][0], ["relevance"], approved)
        self.assertEqual("typesafe-ai/jev", request["model"])
        case["candidates"][0]["actualOutput"] = "unapproved synthetic marker is insufficient"
        with self.assertRaisesRegex(core.ContractError, "provenance_mismatch"):
            adapter.prepare_request(case, case["candidates"][0], ["relevance"], approved)

    def test_private_components_and_oversized_state_fail_before_send(self):
        case = synthetic_case()
        case["candidates"][0]["dataClass"] = "private"
        with self.assertRaises(core.ContractError):
            adapter.prepare_request(case, case["candidates"][0], ["relevance"], core.digest(case))
        case = synthetic_case()
        case["question"] = "가" * 2500
        case["candidates"][0]["actualOutput"] = "나" * 2500
        with self.assertRaisesRegex(core.ContractError, "state_oversized"):
            adapter.prepare_request(case, case["candidates"][0], ["relevance"], core.digest(case))


@contextmanager
def local_fixture(raw, *, status=200, delay=0, drip=0, cancel=None):
    """Serve only this test's synthetic bytes; retain counts, never headers/body values."""
    stopped = threading.Event()
    observed = {'requests': 0, 'authorizationPresent': False}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            observed['requests'] += 1
            observed['authorizationPresent'] = 'Authorization' in self.headers
            self.rfile.read(min(int(self.headers.get('Content-Length', '0')), 65537))
            self.send_response(status)
            if status in (301, 302, 307):
                self.send_header('Location', 'http://127.0.0.1:1/redirect-must-not-follow')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.flush()
            if cancel:
                cancel.set()
            if stopped.wait(delay):
                return
            try:
                chunks = [raw] if not drip else [raw[i:i + 1] for i in range(len(raw))]
                for chunk in chunks:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    if stopped.wait(drip):
                        break
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                observed['peerClosed'] = True

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    runner = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02})
    runner.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/answer-quality-fixture', observed
    finally:
        stopped.set()
        server.shutdown()
        server.server_close()
        runner.join(2)
        if runner.is_alive():
            raise AssertionError('fixture_server_not_closed')


class LocalFixtureTransportTest(unittest.TestCase):
    def invoke(self, endpoint, **options):
        case = synthetic_case()
        return adapter.evaluate_fixture(endpoint, case, case['candidates'][0], ['relevance'],
                                        core.digest(case), **options)

    def test_invalid_provenance_or_empty_questions_send_nothing(self):
        case = synthetic_case()
        approved = core.digest(case)
        with local_fixture(core.canonical(response())) as (endpoint, observed):
            with self.assertRaisesRegex(core.ContractError, 'invalid_questions'):
                adapter.evaluate_fixture(endpoint, case, case['candidates'][0], [], approved)
            case['candidates'][0]['actualOutput'] = 'unapproved replacement'
            with self.assertRaisesRegex(core.ContractError, 'provenance_mismatch'):
                adapter.evaluate_fixture(endpoint, case, case['candidates'][0], ['relevance'], approved)
            self.assertEqual(0, observed['requests'])

    def test_valid_local_request_is_single_guarded_send_and_is_reaped(self):
        with local_fixture(core.canonical(response())) as (endpoint, observed):
            result = self.invoke(endpoint)
        self.assertEqual('SCORED', result['status'])
        self.assertEqual(100, result['metrics']['relevance']['score'])
        self.assertEqual(1, observed['requests'])
        self.assertFalse(observed['authorizationPresent'])
        self.assertTrue(result['cleanupConfirmed'])
        self.assertEqual(0, result['workerExitCode'])
        self.assertEqual(0, result['externalCalls'])

    def test_real_http_failures_and_redirects_never_retry_or_score(self):
        for status in (301, 302, 307, 401, 402, 403, 429, 500, 503):
            with self.subTest(status=status), local_fixture(b'{}', status=status) as (endpoint, observed):
                result = self.invoke(endpoint)
                self.assertEqual(1, observed['requests'])
                self.assertEqual('ERROR', result['status'])
                self.assertIsNone(result['metrics']['relevance']['score'])
                self.assertTrue(result['cleanupConfirmed'])

    def test_oversized_socket_body_is_rejected(self):
        with local_fixture(b'x' * 65537) as (endpoint, observed):
            result = self.invoke(endpoint)
        self.assertEqual('oversized_response', result['reasonCode'])
        self.assertIsNone(result['metrics']['relevance']['score'])
        self.assertEqual(1, observed['requests'])

    def test_slow_and_dripping_bodies_obey_total_deadline(self):
        for delay, drip in ((3, 0), (0, .1)):
            with self.subTest(delay=delay, drip=drip), local_fixture(core.canonical(response()), delay=delay, drip=drip) as (endpoint, observed):
                started = time.monotonic()
                result = self.invoke(endpoint, timeout_ms=1500)
                self.assertLess(time.monotonic() - started, 4)
                self.assertEqual('deadline_exceeded', result['reasonCode'])
                self.assertTrue(result['cleanupConfirmed'])
                self.assertEqual(1, observed['requests'])

    def test_inflight_cancel_closes_exact_worker_without_retry(self):
        cancelled = threading.Event()
        with local_fixture(core.canonical(response()), delay=3, cancel=cancelled) as (endpoint, observed):
            result = self.invoke(endpoint, cancel_event=cancelled)
        self.assertEqual('CANCELLED', result['status'])
        self.assertIsNone(result['metrics']['relevance']['score'])
        self.assertTrue(result['cleanupConfirmed'])
        self.assertEqual(1, observed['requests'])

    def test_cancellation_before_fast_body_wins_at_result_acceptance(self):
        cancelled = threading.Event()
        with local_fixture(core.canonical(response()), cancel=cancelled) as (endpoint, observed):
            result = self.invoke(endpoint, cancel_event=cancelled)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(1, observed['requests'])
        self.assertEqual('CANCELLED', result['status'])
        self.assertIsNone(result['metrics']['relevance']['score'])
        self.assertTrue(result['cleanupConfirmed'])

    def test_external_or_main_endpoint_and_prestart_cancel_send_nothing(self):
        for endpoint in ('https://ai-gateway.vercel.sh/v1/evaluate',
                         'http://127.0.0.1:18180/answer-quality-fixture',
                         'http://127.0.0.1:50555/other'):
            with self.subTest(endpoint=endpoint), self.assertRaisesRegex(core.ContractError, 'fixture_endpoint_required'):
                self.invoke(endpoint)
        cancelled = threading.Event(); cancelled.set()
        with local_fixture(core.canonical(response())) as (endpoint, observed):
            result = self.invoke(endpoint, cancel_event=cancelled)
            self.assertEqual(0, observed['requests'])
            self.assertEqual(0, result['fixtureAttempts'])


if __name__ == "__main__":
    unittest.main()
