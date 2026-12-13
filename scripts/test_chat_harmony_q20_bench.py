"""Q20 benchmark contract tests using only an owned loopback HTTP server."""

from contextlib import redirect_stderr, redirect_stdout, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
import unittest

import chat_harmony_q20_bench as bench


QUERY = "Synthetic Q20 query marker 2bcdb41e"
ANSWER = "Synthetic public answer marker 710db349"
SECRET = "mock credential marker 876bc671"
MODEL = {
    "selected": "chatgpt-oauth:gpt-6.2-sol",
    "alternates": ["chatgpt-oauth:gpt-5.6-sol"],
    "resolverCommand": "python -B scripts/test_model_policy.py resolve --purpose quality",
    "resolverExit": 0,
    "modelSelectionMode": "strict",
    "strictModelSelection": True,
}
SEARCH = {
    "useRag": True, "useWebSearch": True, "searchMode": "AUTO",
    "webProviders": ["NAVER", "BRAVE"], "webTopK": 5, "memoryMode": "ephemeral",
    "mode": "balanced", "maxTokens": 768, "inputType": "text",
}
SCHEMA_FIELDS = set("""
    schema runId baseline status startedAt completedAt finished stopReason target requestCap
    requestsAttempted modelPin searchPin categoryCounts releaseStateCounts timingSummaryMs
    rawQueryTextPolicy results
""".split())


def sse(event, data, *, crlf=False):
    separator = "\r\n" if crlf else "\n"
    lines = [f"event: {event}"] if event else []
    lines.extend("data: " + line for line in json.dumps(data, ensure_ascii=False).splitlines())
    return separator.join([*lines, "", ""]).encode("utf-8")


def final_frame(state="NOT_REQUIRED", reason="verification_not_required", **fields):
    return {
        "type": "final", "data": ANSWER, "observedModel": "gpt-6.2-sol",
        "observedProvider": "chatgpt_oauth", "ragUsed": True, "sessionId": 10, "traceTurnId": 11,
        "executionTrace": {"facts": {
            "finalAnswer.releaseStatus": state, "finalAnswer.releaseReason": reason,
            "chat.llm.oauthTransports": 4, "chat.llm.oauthResponses": 3,
            "rag.dynamic.searchCalls": 1, "executionMode.httpAttempts": 9,
        }},
        **fields,
    }


class TestQ20Benchmark(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.dir = Path(temporary.name)
        self.query_path = self.dir / "queries.json"
        self.pin_path = self.dir / "pin.json"
        self.out = self.dir / "out.json"
        self.traces = self.dir / "traces.ndjson"
        self.queries = [
            {"id": f"Q{i + 1:02}", "category": category, "highRisk": i == 1,
             "riskDomain": "medical" if i == 1 else None,
             "query": text, "queryHash": bench.sha256(text)}
            for i, (category, text) in enumerate((
                ("general", QUERY),
                ("insufficient_evidence", QUERY + " second"),
                ("search_failure", QUERY + " third"),
            ))
        ]
        self.query_path.write_text(json.dumps({"queries": self.queries}), encoding="utf-8")
        self.pin_path.write_text(json.dumps({"modelPin": MODEL, "searchPin": SEARCH}), encoding="utf-8")
        self.requests = []
        self.responses = []
        requests = self.requests
        responses = self.responses
        self.release_response = Event()

        class MockHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def do_POST(self):
                size = int(self.headers.get("Content-Length", "0"))
                requests.append((self.path, dict(self.headers), json.loads(self.rfile.read(size))))
                if len(requests) > len(responses):
                    self.send_error(500)
                    return
                responses[len(requests) - 1](self)

            def do_GET(self):
                requests.append((self.path, {}, None))
                self.send_error(500)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
        thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.release_response.set)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def args(self, cap=20, timeout=2, arm="B1"):
        return [
            "--base-url", self.base_url, "--queries", str(self.query_path), "--pin-from",
            str(self.pin_path), "--arm", arm, "--cap", str(cap), "--out", str(self.out),
            "--traces", str(self.traces), "--timeout-sec", str(timeout),
        ]

    def run_bench(self, **kwargs):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            exit_code = bench.main(self.args(**kwargs))
        output = self.out.read_text(encoding="utf-8")
        traces = self.traces.read_text(encoding="utf-8")
        for content in (output, traces, stdout.getvalue(), stderr.getvalue()):
            for marker in (QUERY, ANSWER, SECRET):
                self.assertNotIn(marker, content)
        return exit_code, json.loads(output), [json.loads(line) for line in traces.splitlines()]

    @staticmethod
    def stream(chunks):
        def reply(handler):
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
            handler.send_header("Content-Length", str(sum(len(chunk) for chunk, _ in chunks)))
            handler.end_headers()
            with suppress(OSError):
                for chunk, delay in chunks:
                    time.sleep(delay)
                    handler.wfile.write(chunk)
                    handler.wfile.flush()
        return reply

    @staticmethod
    def status(code, **headers):
        def reply(handler):
            handler.send_response(code)
            handler.send_header("Content-Length", "0")
            for key, value in headers.items():
                handler.send_header(key, value)
            handler.end_headers()
        return reply

    def test_normal_stream_matches_pins_schema_citations_and_public_ttft(self):
        first = sse("status", {"type": "token", "data": QUERY}, crlf=True)
        first += sse("heartbeat", {"data": SECRET})
        first += sse("evidence", {"data": ANSWER, "evidence": [{}, {}, {}]})
        first += sse("thought", {"data": SECRET})
        first += sse("token", {"type": "token", "data": " \t"})
        token = sse(None, {"type": "token", "data": "검증"})
        split = token.index("검".encode("utf-8")) + 1
        final = final_frame(evidence=[
            {"title": ANSWER, "url": "https://example.invalid/" + SECRET},
            {"title": QUERY, SECRET: 91028463},
        ], html=ANSWER, statusSignal={"message": QUERY})
        self.responses.extend([
            self.stream([(first, 0), (token[:split], 0.05), (token[split:], 0.01),
                         (sse("final", final), 0.04)]),
            self.stream([(sse("final", final_frame()), 0)]),
            self.stream([(sse("final", final_frame()), 0)]),
        ])
        code, report, traces = self.run_bench(arm="B2")
        self.assertEqual(code, 0)
        self.assertEqual(set(report), SCHEMA_FIELDS)
        self.assertEqual(report["schema"], "awx.chat-harmony.b2.v1")
        self.assertEqual(report["baseline"], "B2")
        self.assertEqual(report["status"], "COMPLETE")
        self.assertTrue(report["finished"])
        self.assertIsNone(report["stopReason"])
        self.assertEqual(report["modelPin"], MODEL)
        self.assertEqual(report["searchPin"], SEARCH)
        self.assertEqual(report["requestsAttempted"], 3)
        self.assertEqual(len(self.requests), 3)
        for query, (path, headers, payload) in zip(self.queries, self.requests):
            self.assertEqual(path, "/api/chat/stream")
            self.assertEqual(headers["Accept"], "text/event-stream")
            self.assertEqual(headers["Content-Type"], "application/json")
            self.assertIn("X-Request-Id", headers)
            self.assertNotIn("Cookie", headers)
            self.assertEqual(payload, {
                "message": query["query"], "model": MODEL["selected"], "modelSelectionMode": "strict",
                "strictModelSelection": True, **SEARCH,
            })
        row = report["results"][0]
        events = [e for e in traces if e["queryHash"] == row["queryHash"] and e["rowType"] == "sse_event"]
        self.assertEqual([e["type"] for e in events],
                         ["status", "heartbeat", "evidence", "thought", "token", "token", "final"])
        self.assertEqual(row["ttftMs"], events[-2]["arrivalMs"])
        self.assertGreater(row["ttftMs"], events[-3]["arrivalMs"])
        self.assertLess(row["ttftMs"], row["totalMs"])
        self.assertEqual(row["citationCount"], 2)
        self.assertEqual((row["modelCalls"], row["searchCalls"]), (3, 1))
        self.assertEqual(row["answerBodySha256"], bench.sha256(ANSWER))
        self.assertEqual(row["finalDataSha256"], events[-1]["dataSha256"])
        self.assertEqual(events[-1]["executionTrace"]["facts"]["chat.llm.oauthResponses"], 3)
        self.assertEqual(events[-1]["evidence"][0]["title"]["sha256"], bench.sha256(ANSWER))
        self.assertNotIn("91028463", self.traces.read_text(encoding="utf-8"))

    def test_final_only_hold_uses_final_evidence_and_has_no_token_timing(self):
        self.responses.append(self.stream([
            (sse("status", {"data": QUERY}), 0),
            (sse("final", final_frame("HOLD", "verification_insufficient", evidence=[])), 0),
        ]))
        code, report, _ = self.run_bench(cap=1)
        row = report["results"][0]
        self.assertEqual((code, row["releaseState"], row["abstainReason"]),
                         (1, "HOLD", "verification_insufficient"))
        self.assertEqual(row["firstBodyEvent"], "final")
        self.assertIsNone(row["ttftMs"])
        self.assertIsNone(report["timingSummaryMs"]["ttftMean"])
        self.assertEqual(row["citationCount"], 0)

    def test_http_429_stops_immediately_without_waiting_for_error_body(self):
        def rate_limited(handler):
            handler.send_response(429)
            handler.send_header("Content-Length", "500")
            handler.send_header("Retry-After", "1")
            handler.end_headers()
            self.release_response.wait(3)

        self.responses.extend([self.stream([(sse("final", final_frame()), 0)]), rate_limited])
        code, report, traces = self.run_bench(timeout=1)
        self.assertEqual((code, report["status"], report["finished"], report["stopReason"]),
                         (1, "PARTIAL", False, "http_429"))
        self.assertEqual(report["requestsAttempted"], 2)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(report["results"][1]["httpStatus"], 429)
        self.assertLess(report["results"][1]["totalMs"], 900)
        self.assertEqual(traces[-1]["clientError"], "http_429")

    def test_http_401_stops_without_retry(self):
        self.responses.append(self.status(401))
        code, report, _ = self.run_bench()
        self.assertEqual((code, report["stopReason"], len(self.requests)), (1, "http_401", 1))

    def test_http_403_stops_without_retry(self):
        self.responses.append(self.status(403))
        code, report, _ = self.run_bench()
        self.assertEqual((code, report["stopReason"], len(self.requests)), (1, "http_403", 1))

    def test_sse_rate_limit_stops_even_when_more_events_are_buffered(self):
        events = sse("error", {"type": "error", "data": {
            "error": {"code": "RATE_LIMIT_EXCEEDED", "message": SECRET},
        }}) + sse("final", final_frame())
        self.responses.append(self.stream([(events, 0)]))
        code, report, traces = self.run_bench()
        self.assertEqual((code, report["stopReason"], len(self.requests)), (1, "http_rate_limit", 1))
        self.assertEqual(report["results"][0]["httpStatus"], 200)
        self.assertEqual([item["rowType"] for item in traces], ["sse_event", "query_summary"])
        self.assertEqual(traces[0]["type"], "error")

    def test_rate_limit_signal_stops_even_if_stream_ends_without_separator(self):
        frame = sse("error", {"code": "too_many_requests", "message": SECRET}).rstrip(b"\n")
        self.responses.append(self.stream([(frame, 0)]))
        code, report, traces = self.run_bench()
        self.assertEqual((code, report["stopReason"], len(self.requests)), (1, "http_rate_limit", 1))
        self.assertTrue(traces[0]["truncated"])

    def test_cap_is_hard_and_keeps_full_dataset_category_counts(self):
        self.responses.append(self.stream([(sse("final", final_frame()), 0)]))
        code, report, traces = self.run_bench(cap=1)
        self.assertEqual((code, report["stopReason"], report["requestsAttempted"], len(self.requests)),
                         (1, "request_cap", 1, 1))
        self.assertEqual(sum(report["categoryCounts"].values()), 3)
        self.assertEqual({row["queryHash"] for row in traces}, {self.queries[0]["queryHash"]})

    def test_zero_cap_cli_opens_no_connection(self):
        args = self.args(cap=0)
        del args[2:6]  # Exercise both W0 defaults without transmitting any query.
        result = subprocess.run(
            [sys.executable, "-B", str(Path(bench.__file__)), *args],
            capture_output=True, text=True, timeout=5,
        )
        report = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual((result.returncode, report["stopReason"], report["requestsAttempted"]),
                         (1, "request_cap", 0))
        self.assertEqual(self.requests, [])
        self.assertEqual(self.traces.read_bytes(), b"")
        self.assertEqual(report["modelPin"], MODEL)
        self.assertEqual(report["searchPin"], SEARCH)
        self.assertEqual(sum(report["categoryCounts"].values()), 20)

    def test_redirect_does_not_send_a_followup_request(self):
        self.responses.append(self.status(307, Location=self.base_url + "/extra"))
        code, report, _ = self.run_bench(cap=1)
        self.assertEqual((code, report["results"][0]["httpStatus"], len(self.requests)), (1, 307, 1))

    def test_timeout_records_incomplete_stream(self):
        chunks = [(sse("heartbeat", {"data": SECRET}), delay) for delay in (0, 0.03, 0.03, 0.2)]
        self.responses.append(self.stream(chunks))
        code, report, traces = self.run_bench(cap=1, timeout=0.15)
        self.assertEqual((code, report["results"][0]["clientError"]), (1, "request_timeout"))
        self.assertIsNone(report["results"][0]["ttftMs"])
        self.assertEqual(traces[0]["type"], "heartbeat")

    def test_rejects_nonisolated_target_before_any_request(self):
        for url in ("http://127.0.0.1:18180", "http://127.0.0.1:18190", "http://example.invalid:18197"):
            with self.subTest(url=url):
                self.base_url = url
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as failure:
                    bench.main(self.args())
                self.assertEqual(failure.exception.code, 2)
        self.assertEqual(self.requests, [])
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
