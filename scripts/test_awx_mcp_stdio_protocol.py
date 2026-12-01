"""Client-owned pipe contracts; synchronization uses handler-entered events."""
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

# [WHY 2026-10-25] `python -m unittest <path>` loads this file as a
# [WHY 2026-10-25] namespace-package member, so neither the checkout root nor
# [WHY 2026-10-25] scripts/ lands on sys.path; insert both so `scripts.*` and
# [WHY 2026-10-25] sibling imports resolve under every documented invocation.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import awx_mcp_stdio_server as server


class ProtocolTest(unittest.TestCase):

    def test_direct_subscription_review_fails_closed_with_a_valid_closed_result(self):
        payload = {'mode':'review','requestId':'contract-1','reviewReason':'Find a counterexample',
                   'changeSummary':'Review supplied material','evidence':[]}
        reply = server.handle_request(dict(jsonrpc='2.0', id=91, method='tools/call',
                    params={'name':'codex_review_change','arguments':payload}))
        self.assertNotIn('error', reply)
        result = reply['result']['structuredContent']
        self.assertEqual('worker-ownership-required', result['reason'])
        self.assertEqual(0, result['attemptCount'])
        schema = next(row['outputSchema'] for row in server.list_tools() if row['name']=='codex_review_change')
        self.assertTrue(server.schema_matches(result, schema))
        self.assertNotIn('sessionId', result)

    def test_subscription_review_rejects_command_overrides_before_the_handler(self):
        with patch.dict(server.HANDLERS, codex_review_change=lambda _: self.fail('handler entered')):
            reply = server.handle_request(dict(jsonrpc='2.0', id=92, method='tools/call', params={
                'name':'codex_review_change','arguments':{'mode':'status','requestId':'contract-2','model':'other'}}))
        self.assertEqual(-32602,reply['error']['code'])

    def test_subscription_economy_profile_reaches_owned_worker_gate(self):
        reply = server.handle_request(dict(jsonrpc='2.0', id=93, method='tools/call', params={
            'name':'codex_review_change','arguments':{'mode':'review','requestId':'economy-1',
            'reviewProfile':'economy','reviewReason':'Check a public example',
            'changeSummary':'Bounded review','evidence':[]}}))
        self.assertNotIn('error', reply)
        self.assertEqual('worker-ownership-required', reply['result']['structuredContent']['reason'])


    def test_large_finite_integers_do_not_overflow_validation(self):
        for value in (10 ** 400, -(10 ** 400)):
            self.assertTrue(server.valid_id(value))
            self.assertTrue(server.schema_matches(value, {"type": "integer"}))
            self.assertTrue(server.schema_matches(value, {"type": "number"}))
        self.assertFalse(server.schema_matches(10 ** 400, {"type": "integer", "maximum": 9}))
        self.assertFalse(server.schema_matches(-(10 ** 400), {"type": "integer", "minimum": -9}))
        for value in (True, float("inf"), float("nan")):
            self.assertFalse(server.valid_id(value))
            self.assertFalse(server.schema_matches(value, {"type": "number"}))

    def test_enum_equality_uses_json_types_at_every_depth(self):
        cases = [(1.0, 1, True), (1, 1.0, True), (True, 1, False), (False, 0, False),
                 ({"n": True}, {"n": 1}, False), ([False], [0], False),
                 ([1.0, {"n": 2}], [1, {"n": 2.0}], True),
                 ({"a": 1, "b": 2}, {"b": 2.0, "a": 1.0}, True),
                 ([1], [1, 2], False), ({"a": 1}, {"b": 1}, False), ("1", 1, False)]
        for value, choice, expected in cases:
            with self.subTest(value=value, choice=choice):
                self.assertIs(expected, server.schema_matches(value, {"enum": [choice]}))

    def test_execution_timeout_extension_is_bounded_and_optional(self):
        params = {"name": "boot_verify", "arguments": {"nodeRole": "desktop"}}
        for meta in ([], {"awx/executionTimeoutMs": True}, {"awx/executionTimeoutMs": 0},
                     {"awx/executionTimeoutMs": "100"}, {"awx/executionTimeoutMs": 600001}):
            with self.subTest(meta=meta):
                reply = server.handle_request(dict(jsonrpc="2.0", id=0, method="tools/call", params={**params, "_meta": meta}))
                self.assertEqual(-32602, reply.get("error", {}).get("code"))
        for meta in ({}, {"vendor/extension": True}, {"awx/executionTimeoutMs": 500}):
            self.assertEqual("boot_verify", server.validate_tool_call({**params, "_meta": meta})[0])
        for requested, effective in ((600000, .7), (100, .1)):
            session = server.StdioSession(request_timeout=.7)
            session.receive(dict(jsonrpc="2.0", id=0, method="tools/call",
                params={**params, "_meta": {"awx/executionTimeoutMs": requested}}))
            self.assertEqual(effective, session.queue.get_nowait()[1]["timeout"])

    def test_error_stages_preserve_id_and_type(self):
        for request_id in (0, 1, "1", "", None):
            for method, params, code in (("missing", {}, -32601),
                                         ("tools/list", [], -32602),
                                         ("tools/call", {"name": "missing"}, -32602),
                                         ("resources/read", {"uri": "missing"}, -32002)):
                reply = server.handle_request(dict(jsonrpc="2.0", id=request_id, method=method, params=params))
                self.assertEqual(code, reply["error"]["code"])
                self.assertIs(type(request_id), type(reply["id"]))
                self.assertEqual(request_id, reply["id"])

    def test_notifications_do_not_reply_even_on_method_error(self):
        for method in ("notifications/initialized", "missing", "tools/list"):
            self.assertIsNone(server.handle_request(dict(jsonrpc="2.0", method=method)))

    def test_envelope_invalid_is_not_parse_error(self):
        for request in ([], {}, {"jsonrpc": "1.0", "id": 0, "method": "ping"},
                        {"jsonrpc": "2.0", "id": True, "method": "ping"}):
            self.assertEqual(-32600, server.handle_request(request)["error"]["code"])

    def test_schema_constraints_and_extensions(self):
        schema = {"type": "object", "required": ["n"], "properties": {"n": {"type": "integer", "minimum": 1, "maximum": 2}}}
        self.assertTrue(server.schema_matches({"n": 1, "extension": "allowed"}, schema))
        for value in ({}, {"n": True}, {"n": 0}, {"n": 3}, {"n": "1"}):
            self.assertFalse(server.schema_matches(value, schema))
        schema["additionalProperties"] = False
        self.assertFalse(server.schema_matches({"n": 1, "extension": 1}, schema))
        schema["additionalProperties"] = {"type": "string"}
        self.assertTrue(server.schema_matches({"n": 1, "extension": "yes"}, schema))

    def test_business_error_is_tool_result_internal_error_is_rpc(self):
        request = dict(jsonrpc="2.0", id=0, method="tools/call", params={"name": "boot_verify", "arguments": {"nodeRole": "desktop"}})
        with patch.dict(server.HANDLERS, boot_verify=lambda _: (_ for _ in ()).throw(RuntimeError("private fixture"))):
            reply = server.handle_request(request)
        self.assertTrue(reply["result"]["isError"])
        self.assertNotIn("private fixture", json.dumps(reply))
        with patch.object(server, "list_tools", side_effect=RuntimeError("private fixture")):
            self.assertEqual(-32603, server.handle_request(dict(jsonrpc="2.0", id=0, method="tools/list"))["error"]["code"])


class PipeTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.fixture = Path(self.directory.name) / "pipe_fixture.py"
        self.fixture.write_text('''import sys, time
sys.path.insert(0, %r)
import awx_mcp_stdio_server as server
def handler(args):
    mode = args.get("fixture", "complete")
    if mode in ("exit_without_reply", "clean_without_reply"):
        import os
        os._exit(17 if mode == "exit_without_reply" else 0)
    if mode == "invalid_output":
        return {}
    if mode == "child":
        import subprocess
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        from pathlib import Path
        Path(args["fixturePidPath"]).write_text(str(child.pid))
    if mode in ("wait", "child"):
        while True:
            time.sleep(.01)
    if mode == "native":
        # Simulate a native call with no cooperative Python checkpoints. The
        # file handshake happens after tracing is disabled, before blocking.
        sys.settrace(None)
        from pathlib import Path
        Path(args["fixturePidPath"]).write_text("native_entered")
        time.sleep(60)
    print("fixture noise must not reach protocol stdout")
    return {"ok": True, "commands": [], "executeSupported": False}
server.HANDLERS["boot_verify"] = handler
if "--tool-worker" in sys.argv:
    raise SystemExit(server.tool_worker())
raise SystemExit(server.StdioSession(worker_command=[sys.executable, __file__, "--tool-worker"], request_timeout=.7).run())
''' % str(server.ROOT / "scripts"), encoding="utf8")
        self.process = subprocess.Popen([sys.executable, str(self.fixture)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, text=True, bufsize=1)
        self.addCleanup(self.cleanup_process)
        self.output, self.events = queue.Queue(), queue.Queue()
        self.readers = []
        for stream, destination in ((self.process.stdout, self.output), (self.process.stderr, self.events)):
            reader = threading.Thread(target=self.collect, args=(stream, destination), daemon=True)
            reader.start()
            self.readers.append(reader)

    @staticmethod
    def collect(stream, destination):
        for line in stream:
            try:
                destination.put(json.loads(line))
            except ValueError:
                destination.put({"invalidJson": True})

    def cleanup_process(self):
        if self.process.poll() is None:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        for reader in self.readers:
            reader.join(timeout=2)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            stream.close()

    def send(self, value):
        self.process.stdin.write(json.dumps(value) + "\n")
        self.process.stdin.flush()

    def call(self, request_id, mode="complete"):
        self.send(dict(jsonrpc="2.0", id=request_id, method="tools/call", params={"name": "boot_verify", "arguments": {"nodeRole": "desktop", "fixture": mode, "fixturePidPath": str(Path(self.directory.name) / "owned-child.pid")}}))

    def event(self, name):
        for _ in range(20):
            event = self.events.get(timeout=5)
            if event.get("event") == name:
                return event
        self.fail("expected lifecycle event missing")

    def barrier(self):
        self.send(dict(jsonrpc="2.0", id="barrier", method="ping"))
        return self.output.get(timeout=5)

    def test_parse_error_and_notification_stdout(self):
        self.process.stdin.write("{\n")
        self.process.stdin.flush()
        self.assertEqual(-32700, self.output.get(timeout=5)["error"]["code"])
        self.send(dict(jsonrpc="2.0", method="notifications/initialized"))
        self.send(dict(jsonrpc="2.0", id=0, method="tools/call", params={"name": "missing"}))
        reply = self.output.get(timeout=5)
        self.assertEqual(0, reply["id"])
        self.assertEqual(-32602, reply["error"]["code"])
        self.assertEqual("barrier", self.barrier()["id"])

    def test_worker_exit_without_reply_terminates_original_request_once(self):
        for request_id, mode in ((0, "exit_without_reply"), ("0", "clean_without_reply")):
            with self.subTest(mode=mode):
                self.call(request_id, mode)
                finished = self.event("request_finished")
                reply = self.barrier()
                self.assertEqual(request_id, reply["id"])
                self.assertIs(type(request_id), type(reply["id"]))
                self.assertEqual(-32603, reply["error"]["code"])
                self.assertEqual("worker_response_missing", reply["error"]["message"])
                self.assertEqual("internal_error", finished["outcome"])
                self.assertTrue(finished["workerExited"])
                self.assertEqual("barrier", self.output.get(timeout=5)["id"])
        self.call("after-exit")
        self.assertEqual("after-exit", self.output.get(timeout=5)["id"])

    def test_notification_worker_exit_does_not_create_error_response(self):
        self.send(dict(jsonrpc="2.0", method="tools/call", params={"name": "boot_verify",
            "arguments": {"nodeRole": "desktop", "fixture": "exit_without_reply"}}))
        self.assertTrue(self.event("request_finished")["workerExited"])
        self.assertEqual("barrier", self.barrier()["id"])

    def test_large_integer_ids_preserve_success_error_and_session(self):
        for request_id, method, error in ((10 ** 400, "ping", None), (-(10 ** 400), "missing", -32601)):
            self.send(dict(jsonrpc="2.0", id=request_id, method=method))
            reply = self.output.get(timeout=5)
            self.assertIs(int, type(reply["id"]))
            self.assertEqual(request_id, reply["id"])
            self.assertEqual(error, reply.get("error", {}).get("code"))
        self.assertEqual("barrier", self.barrier()["id"])

    def test_large_integer_id_can_cancel_owned_work(self):
        request_id = 10 ** 400
        self.call(request_id, "wait")
        self.event("handler_entered")
        self.send(dict(jsonrpc="2.0", method="notifications/cancelled", params={"requestId": request_id}))
        finished = self.event("request_finished")
        self.assertEqual("cancelled", finished["outcome"])
        self.assertTrue(finished["workerExited"])
        self.assertEqual("barrier", self.barrier()["id"])

    def test_output_schema_failure_preserves_id_and_session(self):
        self.call(0, "invalid_output")
        reply = self.output.get(timeout=5)
        self.assertEqual(0, reply["id"])
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual("output_schema_validation_failed", reply["result"]["structuredContent"]["reason"])
        self.call("0")
        reply = self.output.get(timeout=5)
        self.assertEqual("0", reply["id"])
        self.assertFalse(reply["result"]["isError"])
        self.assertEqual("barrier", self.barrier()["id"])

    def test_cancel_running_and_continue_session(self):
        self.call(1, "wait")
        self.event("handler_entered")
        self.send(dict(jsonrpc="2.0", method="notifications/cancelled", params={"requestId": 1}))
        finished = self.event("request_finished")
        self.assertEqual("cancelled", finished["outcome"])
        self.assertTrue(finished["workerExited"])
        self.assertEqual("barrier", self.barrier()["id"])

    def test_request_timeout_cannot_extend_server_limit(self):
        self.send(dict(jsonrpc="2.0", id="0", method="tools/call", params={"name": "boot_verify",
            "arguments": {"nodeRole": "desktop", "fixture": "wait"}, "_meta": {"awx/executionTimeoutMs": 600000}}))
        self.event("handler_entered")
        reply = self.output.get(timeout=5)
        self.assertEqual("0", reply["id"])
        self.assertEqual(-32001, reply["error"]["code"])
        self.assertTrue(self.event("request_finished")["workerExited"])
        self.assertEqual("barrier", self.barrier()["id"])
        self.call("1")
        self.assertEqual("1", self.output.get(timeout=5)["id"])

    def test_completion_before_cancel_and_unknown_cancel(self):
        self.call(0)
        self.assertEqual(0, self.output.get(timeout=5)["id"])
        for request_id in (0, "absent"):
            self.send(dict(jsonrpc="2.0", method="notifications/cancelled", params={"requestId": request_id}))
        self.assertEqual("barrier", self.barrier()["id"])

    def test_cancel_queued_typed_id_does_not_cancel_numeric_running_id(self):
        self.call(1, "wait")
        self.event("handler_entered")
        self.call("1")
        self.send(dict(jsonrpc="2.0", method="notifications/cancelled", params={"requestId": "1"}))
        self.send(dict(jsonrpc="2.0", method="notifications/cancelled", params={"requestId": 1}))
        running = self.event("request_finished")
        queued = self.event("request_finished")
        self.assertTrue(running["workerStarted"])
        self.assertFalse(queued["workerStarted"])
        self.assertFalse(queued["workerExited"])
        self.assertEqual("barrier", self.barrier()["id"])

    def test_queue_capacity_fails_without_unbounded_workers(self):
        self.call(1, "wait")
        self.event("handler_entered")
        for request_id in range(10, 20):
            self.call(request_id)
        for _ in range(2):
            self.assertEqual(-32000, self.output.get(timeout=5)["error"]["code"])
        for request_id in [1] + list(range(10, 20)):
            self.send(dict(jsonrpc="2.0", method="notifications/cancelled", params={"requestId": request_id}))
        self.assertEqual("barrier", self.barrier()["id"])

    def test_native_blocking_work_uses_owned_bounded_cleanup(self):
        self.call(9, "native")
        self.event("handler_entered")
        marker = Path(self.directory.name) / "owned-child.pid"
        deadline = time.monotonic() + 3
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual("native_entered", marker.read_text())
        self.send(dict(jsonrpc="2.0", method="notifications/cancelled", params={"requestId": 9}))
        self.assertEqual("native_operation_blocked", self.event("cancellation_escalated")["reason"])
        self.assertTrue(self.event("request_finished")["workerExited"])
        self.assertEqual("barrier", self.barrier()["id"])

    def test_timeout_has_one_terminal_response(self):
        self.call(3, "wait")
        self.event("handler_entered")
        reply = self.output.get(timeout=5)
        self.assertEqual(3, reply["id"])
        self.assertEqual(-32001, reply["error"]["code"])
        self.assertEqual("timeout", self.event("request_finished")["outcome"])
        self.assertEqual("barrier", self.barrier()["id"])

    def test_eof_drains_queued_complete_request_before_shutdown(self):
        self.call(4)
        self.process.stdin.close()
        self.assertEqual(0, self.process.wait(timeout=5))
        reply = self.output.get(timeout=5)
        self.assertEqual(4, reply["id"])
        self.assertTrue(reply["result"]["structuredContent"]["ok"])
        self.assertEqual("completed", self.event("request_finished")["outcome"])
        closed = self.event("session_closed")
        self.assertEqual(0, closed["activeRequests"])
        self.assertFalse(closed["workerAlive"])

    def test_eof_cleans_running_worker_and_owned_child(self):
        self.call(5, "child")
        self.event("handler_entered")
        marker = Path(self.directory.name) / "owned-child.pid"
        deadline = time.monotonic() + 3
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        child = int(marker.read_text())
        self.process.stdin.close()
        self.assertEqual(0, self.process.wait(timeout=5))
        self.assertEqual(0, self.event("session_closed")["activeRequests"])
        if sys.platform == "win32":
            import ctypes
            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, child)
            if handle:
                code = ctypes.c_ulong()
                ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                ctypes.windll.kernel32.CloseHandle(handle)
                self.assertNotEqual(259, code.value)


class WarmReuseTest(unittest.TestCase):
    """Resident warm tool reuse: CREATE_NO_WINDOW, warm cache, single-flight, traces."""

    def setUp(self):
        self.trace_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.trace_dir.cleanup)
        env = patch.dict(os.environ, {"AWX_MCP_TRACE_DIR": self.trace_dir.name})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("AWX_WARM_REUSE", None)
        for store in (server._RESULT_CACHE, server._INFLIGHT, server._WARM_HANDLERS):
            store.clear()
        for key in server._REUSE_STATS:
            server._REUSE_STATS[key] = 0

    def trace_lines(self):
        path = Path(self.trace_dir.name) / "calls.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def warm_request(self, request_id=1, meta=True, arguments=None, name="boot_verify"):
        params = {"name": name, "arguments": arguments or {"nodeRole": "desktop"}}
        if meta:
            params["_meta"] = {"awx/warmReuse": True}
        return dict(jsonrpc="2.0", id=request_id, method="tools/call", params=params)

    def warm_state(self, request, timeout=5.0):
        return {"request": request, "cancel": threading.Event(), "workerStarted": False,
                "workerExited": False, "timeout": timeout, "reused": "none",
                "exitCode": -1, "errorMessage": "", "warmPath": False}

    def test_every_subprocess_spawn_carries_no_window_flag(self):
        expected = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        self.assertEqual(expected, server._SUBPROCESS_CREATIONFLAGS)
        with patch.object(server.subprocess, "Popen") as popen:
            popen.return_value._handle = 0
            popen.return_value.poll.return_value = 0
            try:
                server.OwnedWorker([sys.executable, "-c", "pass"])
            except Exception:
                pass  # Fake handle cannot join a job; the spawn flags were already recorded.
        popen.assert_called_once()
        self.assertEqual(expected, popen.call_args.kwargs.get("creationflags"))

    def test_warm_call_requires_opt_in_and_read_only_tool(self):
        self.assertIsNone(server._warm_eligible(self.warm_request(meta=False)["params"]))
        self.assertIsNone(server._warm_eligible({}))
        eligible = server._warm_eligible(self.warm_request()["params"])
        self.assertEqual("boot_verify", eligible[0])
        self.assertEqual(str(server.ROOT), eligible[1]["root"])
        fake_tools = {"tools": [{"name": "mut_tool", "readOnly": False,
                                 "input_schema": {"type": "object", "properties": {}}}]}
        with patch.object(server, "registry", return_value=fake_tools):
            params = {"name": "mut_tool", "arguments": {}, "_meta": {"awx/warmReuse": True}}
            self.assertIsNone(server._warm_eligible(params))
        self.assertIsNone(server._warm_eligible({"name": "missing_tool", "arguments": {},
                                                 "_meta": {"awx/warmReuse": True}}))

    def test_warm_call_runs_in_process_then_serves_ttl_cache(self):
        calls = []
        with patch.dict(server.HANDLERS, boot_verify=lambda args: (
                calls.append(args), {"commands": [], "executeSupported": False})[1]):
            session = server.StdioSession(request_timeout=5)
            reply1, outcome1 = session.execute(self.warm_state(self.warm_request(1)))
            reply2, outcome2 = session.execute(self.warm_state(self.warm_request(2)))
        self.assertEqual(("completed", "completed"), (outcome1, outcome2))
        self.assertEqual(1, len(calls))
        self.assertFalse(reply1["result"]["isError"])
        self.assertEqual(reply1["result"]["structuredContent"], reply2["result"]["structuredContent"])
        stats = server.reuse_stats()
        self.assertEqual(1, stats["counts"]["cacheHits"])
        self.assertEqual(1, stats["counts"]["cacheMisses"])
        self.assertEqual(1, stats["counts"]["inProcessCalls"])
        self.assertGreaterEqual(stats["counts"]["warmHandlers"], 1)
        lines = self.trace_lines()
        self.assertEqual(2, len(lines))
        self.assertEqual(("none", "ttl_cache"), (lines[0]["reused"], lines[1]["reused"]))
        self.assertEqual((0, 0), (lines[0]["exitCode"], lines[1]["exitCode"]))
        for row in lines:
            self.assertEqual({"ts", "service", "traceId", "tool", "reused", "durationMs",
                              "exitCode", "errorMessage", "outcome"}, set(row))
            self.assertEqual("boot_verify", row["tool"])

    def test_single_flight_deduplicates_concurrent_identical_calls(self):
        calls = []
        def slow(arguments):
            calls.append(arguments)
            time.sleep(.2)
            return {"commands": [], "executeSupported": False}
        with patch.dict(server.HANDLERS, boot_verify=slow):
            results = {}
            threads = [threading.Thread(target=lambda i=i: results.setdefault(
                i, server._warm_run("boot_verify", {"nodeRole": "desktop"}, 5)))
                for i in range(2)]
            for thread in threads:
                thread.start()
                time.sleep(.03)
            for thread in threads:
                thread.join(timeout=5)
        self.assertEqual(1, len(calls))
        outcomes = sorted(item[1] for item in results.values())
        self.assertEqual(["none", "single_flight"], outcomes)
        self.assertEqual(results[0][0]["structuredContent"], results[1][0]["structuredContent"])
        self.assertEqual(1, server.reuse_stats()["counts"]["singleFlightShared"])
        self.assertIn("single_flight", [row["reused"] for row in self.trace_lines()])

    def test_warm_failure_is_traced_and_not_cached(self):
        marker = "synthetic-never-logged-value"
        with patch.dict(server.HANDLERS, boot_verify=lambda _:
                        {"ok": False, "reason": "business_failure"}):
            session = server.StdioSession(request_timeout=5)
            reply1, _ = session.execute(self.warm_state(self.warm_request(1)))
            reply2, _ = session.execute(self.warm_state(self.warm_request(2)))
        self.assertTrue(reply1["result"]["isError"])
        self.assertTrue(reply2["result"]["isError"])
        stats = server.reuse_stats()
        self.assertEqual(0, stats["counts"]["cacheHits"])
        self.assertEqual(2, stats["counts"]["inProcessCalls"])
        lines = self.trace_lines()
        self.assertEqual(["business_failure", "business_failure"], [r["errorMessage"] for r in lines])
        self.assertEqual([1, 1], [r["exitCode"] for r in lines])
        self.assertNotIn(marker, json.dumps(lines))

    def test_reuse_stats_method_and_batch_diagnostics(self):
        reply = server.handle_request(dict(jsonrpc="2.0", id="stats", method="awx/reuseStats", params={}))
        self.assertNotIn("error", reply)
        body = reply["result"]
        self.assertTrue(body["ok"])
        self.assertIn("cacheHits", body["counts"])
        self.assertIn("readOnly", body["tools"])
        self.assertIn("calls.jsonl", body["traceFile"])
        calls = []
        with patch.dict(server.HANDLERS, boot_verify=lambda args: (
                calls.append(args), {"commands": [], "executeSupported": False})[1]):
            reply = server.handle_request(dict(jsonrpc="2.0", id="batch", method="awx/warmToolBatch",
                params={"calls": [
                    {"name": "boot_verify", "arguments": {"nodeRole": "desktop"}},
                    {"name": "boot_verify", "arguments": {"nodeRole": "desktop"}},
                    {"name": "archive_restore", "arguments": {}},
                    {"name": "missing_tool", "arguments": {}}]}))
        self.assertNotIn("error", reply)
        rows = reply["result"]["results"]
        self.assertEqual(4, len(rows))
        self.assertEqual("none", rows[0]["reused"])
        self.assertFalse(rows[0]["isError"])
        self.assertEqual("ttl_cache", rows[1]["reused"])
        self.assertTrue(rows[2]["isError"])
        self.assertTrue(rows[3]["isError"])
        self.assertEqual("unknown_tool", rows[3]["structuredContent"]["reason"])
        self.assertEqual(1, len(calls))
        self.assertEqual(1, server.reuse_stats()["counts"]["inProcessCalls"])
        for bad in ({"calls": []}, {"calls": "x"}, {"calls": [{}] * 9}, []):
            reply = server.handle_request(dict(jsonrpc="2.0", id="bad", method="awx/warmToolBatch", params=bad))
            self.assertEqual(-32602, reply["error"]["code"])


if __name__ == "__main__":
    unittest.main()
