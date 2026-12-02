#!/usr/bin/env python3
"""Unit tests for guest_demo_probe.py using a fake in-process HTTP server.

The fake emulates the guest-demo contract (signed-ish cookie, CSRF nonce,
5-session capacity, 10-question quota, 403 on non-demo paths) plus broken
variants that must make the probe FAIL.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import guest_demo_probe as probe

SECRET = b"fake-signing-key"


def sign(payload: str) -> str:
    return hashlib.sha256(SECRET + payload.encode()).hexdigest()


class FakeServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, mode: str):
        super().__init__(("127.0.0.1", 0), Handler)
        self.mode = mode          # off | on | leaky | uncapped | gated
        self.sessions: dict[str, dict] = {}
        self.lock = threading.Lock()

    def new_session(self) -> dict:
        now = int(time.time() * 1000)
        sid = str(uuid.uuid4())
        sess = {"id": sid, "assistId": "guest-" + str(uuid.uuid4()),
                "csrf": str(uuid.uuid4()), "expiresAt": now + 7_200_000,
                "questions": {}}
        self.sessions[sid] = sess
        return sess

    def token(self, sess: dict) -> str:
        payload = f"{sess['id']}.{sess['expiresAt']}"
        return payload + "." + sign(payload)

    def resolve(self, token: str | None):
        if not token or len(token) > 200:
            return None
        parts = token.split(".")
        if len(parts) != 3 or sign(parts[0] + "." + parts[1]) != parts[2]:
            return None
        sess = self.sessions.get(parts[0])
        if not sess or parts[1] != str(sess["expiresAt"]) or sess["expiresAt"] <= int(time.time() * 1000):
            return None
        return sess


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    # ---------- helpers ----------
    def _json(self, status: int, obj, cookie: str | None = None, clear: bool = False):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", f"novaGuest={cookie}; Path=/demo/nova; HttpOnly; SameSite=Strict")
        if clear:
            self.send_header("Set-Cookie", "novaGuest=; Path=/demo/nova; HttpOnly; Max-Age=0")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, cookie: str | None = None):
        body = b"<html><body>demo</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        if cookie:
            self.send_header("Set-Cookie", f"novaGuest={cookie}; Path=/demo/nova; HttpOnly; SameSite=Strict")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _cookie(self) -> str | None:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            part = part.strip()
            if part.startswith("novaGuest="):
                return part.split("=", 1)[1]
        return None

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return None
        try:
            return json.loads(self.rfile.read(n))
        except Exception:
            return None

    def _deny(self, status, code):
        self._json(status, {"reasonCode": code})

    # ---------- routing ----------
    def _handle(self, method: str):
        srv: FakeServer = self.server  # type: ignore[assignment]
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)

        if srv.mode == "off":
            if path.startswith("/demo/nova"):
                return self._deny(404, "guest_demo_disabled")
            if path == "/chat":
                body = b"<html><body>chat</body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                return self.wfile.write(body)
            return self._json(200, {})

        token = self._cookie()
        demo_path = path.startswith("/demo/nova")
        api = path in ("/demo/nova/session", "/demo/nova/state", "/demo/nova/question",
                       "/demo/nova/settings", "/demo/nova/rendered")

        # guest credential outside the demo surface -> hard deny (filter contract)
        if token and not demo_path and not path.startswith("/assets/display/display-focus"):
            return self._deny(403, "guest_forbidden")

        if not demo_path:
            return self._json(200, {})

        if path == "/demo/nova/config" and method == "GET":
            return self._json(200, {"enabled": True})

        with srv.lock:
            if path in ("/demo/nova", "/demo/nova/") and method == "GET":
                sess = srv.resolve(token)
                if sess is None:
                    if srv.mode != "uncapped" and len(srv.sessions) >= 5:
                        return self._deny(429, "guest_capacity")
                    sess = srv.new_session()
                return self._html(srv.token(sess))

            if api:
                sess = srv.resolve(token)
                if sess is None:
                    if srv.mode == "leaky" and srv.sessions:
                        # broken server: forged token silently maps to a victim session
                        return self._json(200, {"csrf": "victim", "questionsUsed": 3})
                    if srv.mode != "uncapped" and len(srv.sessions) >= 5:
                        return self._deny(429, "guest_capacity")
                    sess = srv.new_session()
                    if method != "GET":
                        # mint-then-reject: mutation is never replayed
                        return self._json(409, {"reasonCode": "guest_session_renewed"},
                                          cookie=srv.token(sess))
                    if path in ("/demo/nova/session", "/demo/nova/state"):
                        return self._json(200, self._state(sess), cookie=srv.token(sess))
                    return self._json(200, {"accepted": True}, cookie=srv.token(sess))
                if method in ("POST", "DELETE"):
                    presented = self.headers.get("X-Nova-Demo-CSRF")
                    if presented != sess["csrf"]:
                        return self._deny(403, "guest_csrf")

            if path == "/demo/nova/session" and method == "GET":
                if "owner" in params:
                    return self._deny(403, "guest_forbidden")
                if params:
                    return self._deny(400, "invalid_guest_request")
                return self._json(200, self._state(sess))

            if path == "/demo/nova/state" and method == "GET":
                return self._json(200, self._state(sess))

            if path == "/demo/nova/session" and method == "DELETE":
                srv.sessions.pop(sess["id"], None)
                return self._json(200, {"closed": True}, clear=True)

            if path == "/demo/nova/question" and method == "POST":
                body = self._body()
                if not isinstance(body, dict):
                    return self._deny(400, "invalid_guest_request")
                if "owner" in body:
                    return self._deny(403, "guest_forbidden")
                if not set(body) <= {"requestId", "text"}:
                    return self._deny(400, "invalid_guest_request")
                rid = body.get("requestId")
                if not isinstance(rid, str) or not isinstance(body.get("text"), str):
                    return self._deny(400, "invalid_guest_request")
                existing = sess["questions"].get(rid)
                digest = hashlib.sha256(body["text"].strip().encode()).hexdigest()
                if existing is not None:
                    if existing != digest:
                        return self._deny(409, "guest_request_conflict")
                    return self._json(200, self._state(sess))
                if srv.mode == "gated":
                    # Live mirror of the unverified-cost gate: replay/conflict
                    # logic still runs first, only NEW admissions are denied.
                    return self._deny(503, "guest_cost_unverified")
                if len(sess["questions"]) + 1 > 10:
                    return self._deny(429, "guest_quota")
                sess["questions"][rid] = digest
                return self._json(200, self._state(sess))

            if path == "/demo/nova/settings" and method == "POST":
                body = self._body()
                if not isinstance(body, dict) or "owner" in body:
                    return self._deny(403, "guest_forbidden")
                if not set(body) <= {"settingsVersion", "answerLengthChars"}:
                    return self._deny(400, "invalid_guest_request")
                return self._json(200, self._state(sess))

            if path == "/demo/nova/rendered" and method == "POST":
                return self._deny(409, "focus_session_stale")

            return self._deny(404, "not_found")

    @staticmethod
    def _state(sess):
        return {"settings": {"answerLengthChars": 400}, "settingsVersion": 0,
                "questionsUsed": len(sess["questions"]), "expiresAt": sess["expiresAt"],
                "csrf": sess["csrf"], "focus": {"state": "READY"}}

    do_GET = lambda self: self._handle("GET")      # noqa: E731
    do_POST = lambda self: self._handle("POST")    # noqa: E731
    do_DELETE = lambda self: self._handle("DELETE")  # noqa: E731


class ServerFixture:
    def __init__(self, mode):
        self.httpd = FakeServer(mode)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class GuestDemoProbeTest(unittest.TestCase):
    def run_probe(self, mode: str, **kwargs):
        fx = ServerFixture(mode)
        try:
            # Fixture ports are ephemeral and outside the production allowlist.
            return probe.run_checks(fx.base, allow_any_port=True, **kwargs)
        finally:
            fx.close()

    def test_flag_off_all_404_and_no_banner(self):
        result = self.run_probe("off")
        self.assertEqual(result["mode"], "off")
        self.assertEqual(result["verdict"], "PASS")
        by_id = {c["id"]: c for c in result["checks"]}
        self.assertEqual(by_id["off.demo_paths_404"]["verdict"], "PASS")
        self.assertEqual(by_id["off.banner_absent"]["verdict"], "PASS")
        self.assertTrue(all(c["verdict"] in ("PASS", "SKIP_FLAG_OFF") for c in result["checks"]))

    def test_flag_on_all_negative_paths_pass(self):
        result = self.run_probe("on")
        self.assertEqual(result["verdict"], "PASS", msg=json.dumps(result, indent=1))
        by_id = {c["id"]: c["verdict"] for c in result["checks"]}
        self.assertEqual(by_id["on.page_issues_cookie"], "PASS")
        self.assertEqual(by_id["on.no_token_issue"], "PASS")
        self.assertEqual(by_id["on.forged_rejected"], "PASS")
        self.assertEqual(by_id["on.foreign_csrf"], "PASS")
        self.assertEqual(by_id["on.client_fields_ignored"], "PASS")
        self.assertEqual(by_id["on.non_demo_forbidden"], "PASS")
        self.assertEqual(by_id["on.capacity_6th"], "PASS")
        self.assertEqual(by_id["on.close_revokes"], "PASS")
        self.assertEqual(by_id["on.quota_11th"], "SKIP_LLM")
        self.assertEqual(result["moneyCapKrw"], "UNKNOWN")

    def test_flag_on_fresh_reissue_and_noreplay_contract(self):
        result = self.run_probe("on")
        by_id = {c["id"]: c for c in result["checks"]}
        fresh = by_id["on.get_fresh_200"]
        self.assertEqual(fresh["verdict"], "PASS", msg=json.dumps(fresh))
        for kind in ("missing", "forged", "expired", "revoked"):
            self.assertIn(f"{kind}=200:reissued", fresh["observed"])
        noreplay = by_id["on.post_noreplay_409"]
        # [WHY 2026-10-25] replay/conflict need real question admissions -> SKIP_LLM without opt-in
        self.assertEqual(noreplay["verdict"], "SKIP_LLM", msg=json.dumps(noreplay))

    def test_gated_money_gate_reports_skip_gate_not_fail(self):
        result = self.run_probe("gated")
        by_id = {c["id"]: c for c in result["checks"]}
        # [WHY 2026-10-25] SKIP_GATE needs one admission POST to observe the gate -> SKIP_LLM here
        self.assertEqual(by_id["on.post_noreplay_409"]["verdict"], "SKIP_LLM")
        self.assertEqual(result["verdict"], "PASS",
                         msg=json.dumps(result, indent=1))

    def test_flag_on_quota_with_llm_opt_in(self):
        result = self.run_probe("on", quota_llm_ok=True)
        by_id = {c["id"]: c for c in result["checks"]}
        self.assertEqual(by_id["on.quota_11th"]["verdict"], "PASS",
                         msg=json.dumps(by_id["on.quota_11th"]))
        self.assertTrue(by_id["on.quota_11th"]["observed"].endswith("429"))

    def test_leaky_server_fails(self):
        result = self.run_probe("leaky")
        self.assertEqual(result["verdict"], "FAIL")
        by_id = {c["id"]: c["verdict"] for c in result["checks"]}
        self.assertEqual(by_id["on.forged_rejected"], "FAIL")

    def test_uncapped_server_fails_capacity(self):
        result = self.run_probe("uncapped")
        self.assertEqual(result["verdict"], "FAIL")
        by_id = {c["id"]: c["verdict"] for c in result["checks"]}
        self.assertEqual(by_id["on.capacity_6th"], "FAIL")

    def test_cli_json_exit_code(self):
        import subprocess, sys
        fx = ServerFixture("on")
        try:
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("guest_demo_probe.py")),
                 "--base", fx.base, "--json", "--allow-any-port"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["verdict"], "PASS")
        finally:
            fx.close()

    def test_cli_enforces_production_port_allowlist(self):
        import subprocess, sys
        fx = ServerFixture("on")  # ephemeral port: outside 18180/18190-18199
        try:
            denied = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("guest_demo_probe.py")),
                 "--base", fx.base, "--json"],
                capture_output=True, text=True, timeout=60)
            self.assertNotEqual(denied.returncode, 0)
            self.assertIn("allowlist", denied.stderr + denied.stdout)
            allowed = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("guest_demo_probe.py")),
                 "--base", fx.base, "--json", "--allow-any-port"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(allowed.returncode, 0, msg=allowed.stdout + allowed.stderr)
        finally:
            fx.close()


class ProbeDefaultGenerationTest(unittest.TestCase):
    """Real Client with a permissive memory transport; opt-in behavior only.

    This fixture does not prove server auth, quota, memory isolation or cost.
    """

    def observe_positive_posts(self, opt_in, initial_denial=None, quota_denial=None):
        from unittest.mock import patch
        events = []
        denials = []

        class MemoryConnection:
            def __init__(self, *args, **kwargs):
                pass

            def request(self, method, path, body=None, headers=None):
                payload = json.loads(body) if body else {}
                events.append((method, path, payload.get("text")))
                self.response_status = initial_denial if len(events) == 1 and initial_denial else 200
                if quota_denial and str(payload.get("text", "")).startswith("quota probe "):
                    self.response_status = quota_denial
                if self.response_status in (401, 403, 429, 503):
                    denials.append(len(events))

            def getresponse(self):
                connection = self
                class MemoryResponse:
                    status = connection.response_status

                    def getheaders(self):
                        return [("content-type", "application/json"),
                                ("set-cookie", "novaGuest=synthetic-fixture")]

                    def read(self):
                        return json.dumps({"csrf": "synthetic-nonce", "questionsUsed": 0,
                                           "owner": "guest:synthetic"}).encode()

                return MemoryResponse()

            def close(self):
                pass

        with patch("http.client.HTTPConnection", side_effect=MemoryConnection) as http, \
                patch("http.client.HTTPSConnection", side_effect=AssertionError("HTTPS forbidden")) as https, \
                patch("socket.socket", side_effect=AssertionError("socket forbidden")) as sockets:
            report = probe.run_checks("http://127.0.0.1:18190", quota_llm_ok=opt_in)
            self.assertEqual(0, https.call_count + sockets.call_count)
            self.assertEqual(len(events), http.call_count)
        self.last_dispatches = len(events)
        self.first_denial_dispatch = denials[0] if denials else None
        self.last_report = report
        positive = sum(method == "POST" and path == "/demo/nova/question"
                       for method, path, text in events)
        replay = next(check["verdict"] for check in report["checks"]
                      if check["id"] == "on.post_noreplay_409")
        return positive, replay

    def test_default_does_not_submit_any_question(self):
        positive, replay = self.observe_positive_posts(False)
        self.assertEqual(0, positive)
        self.assertEqual("SKIP_LLM", replay)

    def test_explicit_opt_in_retains_positive_question_check(self):
        positive, replay = self.observe_positive_posts(True)
        self.assertGreater(positive, 0)
        self.assertNotEqual("SKIP_LLM", replay)

    def test_initial_denial_stops_all_further_dispatch(self):
        for status in (401, 403, 429):
            with self.subTest(status=status):
                self.observe_positive_posts(False, initial_denial=status)
                self.assertEqual(1, self.last_dispatches)

    def test_quota_denial_stops_capacity_and_close_dispatch(self):
        for status in (401, 403, 429):
            with self.subTest(status=status):
                self.observe_positive_posts(True, quota_denial=status)
                self.assertIsNotNone(self.first_denial_dispatch)
                self.assertEqual(self.first_denial_dispatch, self.last_dispatches)

    def test_early_rate_limit_is_not_quota_pass(self):
        self.observe_positive_posts(True, quota_denial=429)
        quota = next(check for check in self.last_report["checks"] if check["id"] == "on.quota_11th")
        self.assertNotEqual("PASS", quota["verdict"])

    def test_closed_cost_stops_further_dispatch(self):
        self.observe_positive_posts(True, quota_denial=503)
        self.assertIsNotNone(self.first_denial_dispatch)
        self.assertEqual(self.first_denial_dispatch, self.last_dispatches)


if __name__ == "__main__":
    unittest.main(verbosity=2)
