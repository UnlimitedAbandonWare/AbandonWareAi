"""chatgpt_oauth_flow offline contract tests; synthetic fixtures only, no real
network (loopback listener excepted), no secrets."""
import argparse
import contextlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.parse
import urllib.request
from pathlib import Path

SCRIPT = Path(__file__).with_name("chatgpt_oauth_flow.py")
SPEC = importlib.util.spec_from_file_location("chatgpt_oauth_flow", SCRIPT) if SCRIPT.exists() else None
F = importlib.util.module_from_spec(SPEC) if SPEC else None
if SPEC:
    SPEC.loader.exec_module(F)

REPO_ROOT = Path(__file__).resolve().parents[1]
YML = REPO_ROOT / "main" / "resources" / "application-meta-display.yml"

FAKE_ACCESS = "fake-access-token-9f8e7d6c5b4a"
FAKE_ACCESS_2 = "fake-access-token-rotated-1122334455"
FAKE_REFRESH = "fake-refresh-token-aabbccddeeff"
FAKE_ID = "fake-id-token-zzz"
FAKE_CODE = "fake-auth-code-12345"
ISSUED_CLIENT = "issued-client-abc123"
SECRET_STRINGS = [FAKE_ACCESS, FAKE_ACCESS_2, FAKE_REFRESH, FAKE_ID, FAKE_CODE]


def ns(**kw):
    return argparse.Namespace(**kw)


def fake_creds(now, expires_in=3600, refresh=FAKE_REFRESH):
    return {"schemaVersion": "awx.chatgpt-oauth.v1", "client_id": ISSUED_CLIENT,
            "access_token": FAKE_ACCESS, "refresh_token": refresh,
            "id_token": FAKE_ID, "token_type": "Bearer",
            "scope": "openid profile email", "obtained_at": now - 10,
            "expires_at": now + expires_in}


def make_root(tmp):
    root = Path(tmp)
    (root / ".secrets").mkdir(parents=True, exist_ok=True)
    (root / "data" / "agent-handoff" / "chatgpt-oauth").mkdir(parents=True, exist_ok=True)
    return root


def write_creds(root, creds):
    (root / ".secrets").mkdir(parents=True, exist_ok=True)
    (root / ".secrets" / "chatgpt_oauth_credentials.json").write_text(
        json.dumps(creds), encoding="utf-8")


FAKE_VERIFIER = "v" * 64
FAKE_STATE = "state-fixture-abc"


def fake_jwt(sub):
    """Unsigned fake JWT carrying only a 'sub' claim (offline fixtures)."""
    import base64
    payload = base64.urlsafe_b64encode(
        json.dumps({"sub": sub}).encode()).rstrip(b"=").decode()
    return f"fakeHeader.{payload}.fakeSig"


def write_pending(root, state=FAKE_STATE, verifier=FAKE_VERIFIER,
                  redirect="http://127.0.0.1:1455/auth/callback",
                  client=ISSUED_CLIENT, issued_at=1759200000.0):
    doc = {"schemaVersion": "awx.chatgpt-oauth-pending.v1", "state": state,
           "code_verifier": verifier, "redirect_uri": redirect,
           "client_id": client, "issued_at": issued_at, "nonce": "synthetic-login-nonce"}
    (root / ".secrets").mkdir(parents=True, exist_ok=True)
    (root / ".secrets" / "chatgpt_oauth_pending.json").write_text(
        json.dumps(doc), encoding="utf-8")
    return doc


def token_http(tok=None, status=200):
    """http_fn fake: POST token -> tok; GET models -> models list."""
    tok = tok or {"access_token": FAKE_ACCESS, "refresh_token": FAKE_REFRESH,
                  "expires_in": 3600, "token_type": "Bearer",
                  "scope": "openid profile email"}
    calls = []

    def fn(method, url, headers=None, form=None, json_body=None, timeout=20):
        calls.append({"method": method, "url": url, "form": form})
        if "oauth/token" in url:
            return status, {}, dict(tok)
        if url.endswith("/models"):
            return 200, {}, {"models": [{"slug": "gpt-5"}, {"slug": "gpt-5-mini"}]}
        return 500, {}, {"error": "unexpected"}
    fn.calls = calls
    return fn


def login_http(nonce, *, sub="subject-fixture", token_scope=None, expiry=3600, refresh=FAKE_REFRESH):
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    public.update(kid="fixture", alg="RS256")

    def sign(subject, value):
        return jwt.encode({"iss": F.OPENAI_ISSUER, "aud": ISSUED_CLIENT, "sub": subject,
                           "nonce": value, "exp": int(time.time()) + 600},
                          private, algorithm="RS256", headers={"kid": "fixture"})

    calls = []
    def fn(method, url, **kwargs):
        calls.append({"method": method, "url": url, "form": kwargs.get("form")})
        if url == F.OPENAI_JWKS:
            return 200, {}, {"keys": [public]}
        if url == F.TOKEN_ENDPOINT:
            return 200, {}, {"access_token": FAKE_ACCESS,  "refresh_token": refresh,
                             "id_token": sign(sub, nonce()), "expires_in": expiry,
                             "scope": F.SCOPE if token_scope is None else token_scope, "token_type": "Bearer"}
        return token_http()(method, url, **kwargs)
    fn.calls = calls
    fn.sign = sign
    return fn


def smoke_stream(events):
    chunks = []
    for ev, payload in events:
        chunks.append(f"event: {ev}\ndata: {json.dumps(payload)}\n\n".encode())
    return lambda url, headers, json_body, timeout=180: (200, {}, iter(chunks))


class FlowContractTest(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(F, "chatgpt_oauth_flow helper is not implemented")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = make_root(self.tmp.name)
        self.now = 1759200000.0

    def capture(self, fn, *a, **k):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = fn(*a, out=buf.write, **k)
        return rc, buf.getvalue()

    def test_store_stamp_compares_metadata_without_opening_credentials(self):
        import os
        path = F.cred_file(self.root)
        args = ns(root=str(self.root))
        self.assertEqual(self.capture(F.cmd_store_stamp, args), (0, "missing"))
        path.write_text("fixture-one", encoding="ascii")
        with mock.patch.object(Path, "open", side_effect=AssertionError("credential contents opened")):
            code, before = self.capture(F.cmd_store_stamp, args)
            self.assertEqual(code, 0)
            self.assertRegex(before, r"\Av1:[0-9a-f]{64}\Z")
            self.assertEqual(self.capture(F.cmd_store_stamp, args), (0, before))
        original = path.stat()
        replacement = path.with_name("replacement.json")
        replacement.write_text("fixture-two", encoding="ascii")
        os.utime(replacement, ns=(original.st_atime_ns, original.st_mtime_ns))
        replacement.replace(path)
        code, after = self.capture(F.cmd_store_stamp, args)
        self.assertEqual(code, 0)
        self.assertNotEqual(after, before)

    def test_pkce_s256(self):
        verifier, challenge = F.pkce_pair()
        self.assertEqual(len(verifier), 64)
        self.assertEqual(len(challenge), 43)
        self.assertNotIn("=", challenge)
        import base64, hashlib
        expect = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(challenge, expect)

    def test_host_id_urn_and_stable(self):
        hid = F.host_id(self.root)
        self.assertTrue(hid.startswith("urn:uuid:"), hid)
        self.assertEqual(F.host_id(self.root), hid)
        self.assertTrue((self.root / ".secrets" / "chatgpt_oauth_hostid.txt").exists())

    def test_authorize_url_dynamic_registration(self):
        authz = F.build_authorize_url(self.root, 1455)
        q = urllib.parse.parse_qs(
            urllib.parse.urlparse(authz["url"]).query)
        self.assertEqual(q["client_id"], [F.DYNAMIC_CLIENT_ID])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertEqual(q["redirect_uri"], ["http://127.0.0.1:1455/auth/callback"])
        self.assertTrue(q["ext_agent_host_id"][0].startswith("urn:uuid:"))
        self.assertIn("agent_name_hint", q)
        self.assertIn("offline_access", q["scope"][0])
        self.assertIn("chatgpt.tokens.use.direct", q["scope"][0])
        self.assertEqual(q["resource"], [F.RESOURCE])
        self.assertNotIn(FAKE_CODE, authz["url"])

    def test_login_offline(self):
        seen = {}

        def browser(url):
            seen["url"] = url
            q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            state = q["state"][0]
            redirect = q["redirect_uri"][0]
            seen["nonce"] = q["nonce"][0]

            def hit():
                time.sleep(0.2)
                cb = redirect + f"?code={FAKE_CODE}&state={state}&client_id={ISSUED_CLIENT}"
                urllib.request.urlopen(cb, timeout=5).read()
            threading.Thread(target=hit, daemon=True).start()
            return True

        http_fn = login_http(lambda: seen["nonce"])
        args = ns(root=str(self.root), port=0, wait=15, client_id=None,
                  no_browser=False, sync_models=True)
        rc, out = self.capture(F.cmd_login, args,
                               http_fn=http_fn, browser_fn=browser,
                               now=self.now)
        self.assertEqual(rc, 0, out)
        self.assertTrue("dynamic_agent_client" in seen["url"])
        # RFC 8707 resource indicator must be repeated at token exchange.
        self.assertEqual(http_fn.calls[0]["form"]["resource"], F.RESOURCE)
        self.assertEqual(http_fn.calls[0]["form"]["code_verifier"].__len__(), 64)
        creds = json.loads(
            (self.root / ".secrets" / "chatgpt_oauth_credentials.json")
            .read_text())
        self.assertEqual(creds["access_token"], FAKE_ACCESS)
        self.assertEqual(creds["client_id"], ISSUED_CLIENT)
        catalog = json.loads(F.models_file(self.root).read_text())
        self.assertEqual(catalog["models"], ["gpt-5", "gpt-5-mini"])
        self.assertEqual(catalog["catalog_account_fingerprint"], F.account_fingerprint(creds))
        self.assertEqual([call["method"] for call in http_fn.calls], ["POST", "GET", "GET"])
        for s in SECRET_STRINGS:
            self.assertNotIn(s, out)

    def test_status_masks_and_reports(self):
        write_creds(self.root, fake_creds(self.now))
        rc, out = self.capture(F.cmd_status, ns(root=str(self.root)), now=self.now)
        self.assertEqual(rc, 0)
        self.assertIn("expires_at", out)
        self.assertIn("remaining", out)
        self.assertIn("openid profile email", out)
        self.assertIn("status: valid", out)
        for s in SECRET_STRINGS:
            self.assertNotIn(s, out)

    def test_get_token_fresh(self):
        write_creds(self.root, fake_creds(self.now))
        rc, out = self.capture(F.cmd_get_token,
                               ns(root=str(self.root), buffer=300),
                               http_fn=token_http(), now=self.now)
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), FAKE_ACCESS)

    def test_get_token_auto_refresh(self):
        write_creds(self.root, fake_creds(self.now, expires_in=100))
        new = {"access_token": FAKE_ACCESS_2, "expires_in": 3600}
        rc, out = self.capture(F.cmd_get_token,
                               ns(root=str(self.root), buffer=300),
                               http_fn=token_http(tok=new), now=self.now)
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), FAKE_ACCESS_2)
        creds = json.loads(
            (self.root / ".secrets" / "chatgpt_oauth_credentials.json")
            .read_text())
        self.assertEqual(creds["access_token"], FAKE_ACCESS_2)
        self.assertEqual(creds["refresh_token"], FAKE_REFRESH)  # non-rotating kept

    def test_refresh_requires_refresh_token(self):
        write_creds(self.root, fake_creds(self.now, refresh=None))
        with self.assertRaises(F.FlowError) as cm:
            F.cmd_refresh(ns(root=str(self.root)), http_fn=token_http(),
                          out=lambda *a: None, now=self.now)
        self.assertEqual(cm.exception.code, 3)

    def test_login_offline_clears_pending(self):
        """A listener-mode login that completes consumes its pending state."""
        seen = {}
        def browser(url):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            state, redirect = q["state"][0], q["redirect_uri"][0]
            seen["nonce"] = q["nonce"][0]

            def hit():
                time.sleep(0.2)
                cb = redirect + f"?code={FAKE_CODE}&state={state}&client_id={ISSUED_CLIENT}"
                urllib.request.urlopen(cb, timeout=5).read()
            threading.Thread(target=hit, daemon=True).start()
            return True

        args = ns(root=str(self.root), port=0, wait=15, client_id=None,
                  no_browser=False, manual_url=None)
        rc, _ = self.capture(F.cmd_login, args, http_fn=login_http(lambda: seen["nonce"]),
                             browser_fn=browser, now=self.now)
        self.assertEqual(rc, 0)
        self.assertFalse(
            (self.root / ".secrets" / "chatgpt_oauth_pending.json").exists())

    def test_login_timeout_keeps_pending_for_manual_url(self):
        """Safety-net contract: a timed-out listener leaves pending state so
        --manual-url can still finish the same authorize request."""
        args = ns(root=str(self.root), port=0, wait=1, client_id=None,
                  no_browser=True, manual_url=None)
        with self.assertRaises(F.FlowError) as cm:
            F.cmd_login(args, http_fn=token_http(),
                        browser_fn=lambda u: None,
                        out=lambda *a: None, now=self.now)
        self.assertEqual(cm.exception.code, 5)
        pending = json.loads(
            (self.root / ".secrets" / "chatgpt_oauth_pending.json").read_text())
        self.assertEqual(pending["code_verifier"].__len__(), 64)
        self.assertTrue(pending["state"])

    def test_login_manual_url_offline(self):
        pending = write_pending(self.root)
        http_fn = login_http(lambda: pending["nonce"])
        url = ("http://127.0.0.1:1455/auth/callback"
               f"?code={FAKE_CODE}&state={FAKE_STATE}&client_id={ISSUED_CLIENT}")
        args = ns(root=str(self.root), port=0, wait=15, client_id=None,
                  no_browser=True, manual_url=url)
        rc, out = self.capture(F.cmd_login, args, http_fn=http_fn,
                               browser_fn=lambda u: None, now=self.now)
        self.assertEqual(rc, 0, out)
        self.assertFalse(
            (self.root / ".secrets" / "chatgpt_oauth_pending.json").exists())
        creds = json.loads(
            (self.root / ".secrets" / "chatgpt_oauth_credentials.json")
            .read_text())
        self.assertEqual(creds["access_token"], FAKE_ACCESS)
        self.assertEqual(creds["client_id"], ISSUED_CLIENT)
        self.assertEqual(http_fn.calls[0]["form"]["code_verifier"], FAKE_VERIFIER)
        self.assertEqual(http_fn.calls[0]["form"]["code"], FAKE_CODE)
        for s in SECRET_STRINGS:
            self.assertNotIn(s, out)

    def test_login_manual_url_state_mismatch(self):
        write_pending(self.root, state="state-current-run")
        url = ("http://127.0.0.1:1455/auth/callback"
               f"?code={FAKE_CODE}&state=state-foreign-run")
        args = ns(root=str(self.root), port=0, wait=15, client_id=None,
                  no_browser=True, manual_url=url)
        with self.assertRaises(F.FlowError) as cm:
            F.cmd_login(args, http_fn=token_http(),
                        browser_fn=lambda u: None,
                        out=lambda *a: None, now=self.now)
        self.assertEqual(cm.exception.code, 5)
        self.assertFalse(
            (self.root / ".secrets" / "chatgpt_oauth_credentials.json").exists())
        # Rejected paste must not consume the real pending state.
        self.assertTrue(
            (self.root / ".secrets" / "chatgpt_oauth_pending.json").exists())

    def test_login_manual_url_requires_pending(self):
        url = ("http://127.0.0.1:1455/auth/callback"
               f"?code={FAKE_CODE}&state={FAKE_STATE}")
        args = ns(root=str(self.root), port=0, wait=15, client_id=None,
                  no_browser=True, manual_url=url)
        with self.assertRaises(F.FlowError) as cm:
            F.cmd_login(args, http_fn=token_http(),
                        browser_fn=lambda u: None,
                        out=lambda *a: None, now=self.now)
        self.assertEqual(cm.exception.code, 5)

    def test_login_manual_url_error_param(self):
        write_pending(self.root)
        url = ("http://127.0.0.1:1455/auth/callback"
               f"?error=access_denied&state={FAKE_STATE}")
        args = ns(root=str(self.root), port=0, wait=15, client_id=None,
                  no_browser=True, manual_url=url)
        with self.assertRaises(F.FlowError) as cm:
            F.cmd_login(args, http_fn=token_http(),
                        browser_fn=lambda u: None,
                        out=lambda *a: None, now=self.now)
        self.assertEqual(cm.exception.code, 5)

    def test_managed_browser_open_failure_preserves_existing_credentials(self):
        previous = fake_creds(self.now)
        write_creds(self.root, previous)
        path = F.cred_file(self.root)
        original = path.read_bytes()
        http_fn = token_http()
        args = ns(root=str(self.root), port=0, wait=1, client_id=None, no_browser=False, managed=True)
        with self.assertRaises(F.FlowError) as failure:
            F.cmd_login(args, http_fn=http_fn, browser_fn=lambda _: False, out=lambda _: None, now=self.now)
        self.assertEqual(failure.exception.code, 6)
        self.assertEqual(http_fn.calls, [])
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse(F.pending_file(self.root).exists())

    def test_reauthentication_validates_identity_before_replacing_credentials(self):
        for outcome in ("same", "different", "wrong_nonce", "missing_scope", "bad_expiry", "bad_refresh"):
            with self.subTest(outcome=outcome):
                seen = {}
                http_fn = login_http(lambda: seen["nonce"] if outcome != "wrong_nonce" else "wrong",
                                     sub="other-fixture" if outcome == "different" else "subject-fixture",
                                     token_scope="openid" if outcome == "missing_scope" else None,
                                     expiry=0 if outcome == "bad_expiry" else 3600,
                                     refresh={"invalid": True} if outcome == "bad_refresh" else FAKE_REFRESH)
                write_creds(self.root, dict(fake_creds(self.now), access_token=FAKE_ACCESS_2,
                                           id_token=http_fn.sign("subject-fixture", "prior")))
                before = F.cred_file(self.root).read_bytes()
                def open_browser(url):
                    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
                    seen["nonce"] = query["nonce"][0]
                    self.assertEqual(query["client_id"], [ISSUED_CLIENT])
                    redirect = query["redirect_uri"][0]
                    def finish():
                        with urllib.request.urlopen(redirect + f"?code={FAKE_CODE}&state={query['state'][0]}", timeout=5) as response:
                            response.read()
                    threading.Thread(target=finish, daemon=True).start()
                    return True

                args = ns(root=str(self.root), port=0, wait=2, client_id=None, no_browser=False, managed=True)
                if outcome == "same":
                    self.assertEqual(F.cmd_login(args, http_fn=http_fn, browser_fn=open_browser, out=lambda _: None), 0)
                    self.assertEqual(F.load_credentials(self.root)["access_token"], FAKE_ACCESS)
                else:
                    with self.assertRaises(F.FlowError):
                        F.cmd_login(args, http_fn=http_fn, browser_fn=open_browser, out=lambda _: None)
                    self.assertEqual(F.cred_file(self.root).read_bytes(), before)
                self.assertFalse(F.pending_file(self.root).exists())

    def test_discard_only_recognized_expired_pending(self):
        write_creds(self.root, fake_creds(self.now))
        original = F.cred_file(self.root).read_bytes()
        write_pending(self.root, issued_at=self.now - 10)
        args = ns(root=str(self.root), discard_expired_pending=True)
        with self.assertRaises(F.FlowError):
            F.cmd_login(args, out=lambda _: None, now=self.now)
        self.assertTrue(F.pending_file(self.root).exists())
        import socket
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            redirect = f"http://127.0.0.1:{listener.getsockname()[1]}/auth/callback"
            legacy = write_pending(self.root, issued_at=self.now - 601, redirect=redirect)
            legacy.pop("nonce")
            F.pending_file(self.root).write_text(json.dumps(legacy), encoding="utf-8")
            with self.assertRaises(F.FlowError):
                F.cmd_login(args, out=lambda _: None, now=self.now)
            self.assertTrue(F.pending_file(self.root).exists())
        self.assertEqual(F.cmd_login(args, out=lambda _: None, now=self.now), 0)
        self.assertFalse(F.pending_file(self.root).exists())
        self.assertEqual(F.cred_file(self.root).read_bytes(), original)

    def test_watch_token_once_refresh(self):
        write_creds(self.root, fake_creds(self.now, expires_in=100))
        new = {"access_token": FAKE_ACCESS_2, "expires_in": 3600}
        args = ns(root=str(self.root), buffer=300, interval=60, lead=600,
                  max_runs=0, once=True)
        rc, out = self.capture(F.cmd_watch_token, args,
                               http_fn=token_http(tok=new), now=self.now)
        self.assertEqual(rc, 0, out)
        self.assertIn("refreshed", out)
        creds = json.loads(
            (self.root / ".secrets" / "chatgpt_oauth_credentials.json")
            .read_text())
        self.assertEqual(creds["access_token"], FAKE_ACCESS_2)
        for s in SECRET_STRINGS:
            self.assertNotIn(s, out)

    def test_watch_token_once_fresh_noop(self):
        write_creds(self.root, fake_creds(self.now, expires_in=3600))
        http_fn = token_http()
        args = ns(root=str(self.root), buffer=300, interval=60, lead=600,
                  max_runs=0, once=True)
        rc, out = self.capture(F.cmd_watch_token, args, http_fn=http_fn,
                               now=self.now)
        self.assertEqual(rc, 0, out)
        self.assertIn("ok remaining", out)
        self.assertEqual(http_fn.calls, [])

    def test_watch_token_requires_credentials(self):
        args = ns(root=str(self.root), buffer=300, interval=60, lead=600,
                  max_runs=0, once=True)
        with self.assertRaises(F.FlowError) as cm:
            F.cmd_watch_token(args, http_fn=token_http(),
                              out=lambda *a: None, now=self.now)
        self.assertEqual(cm.exception.code, 2)

    def test_watch_token_max_runs_with_failure_retry(self):
        """A transient refresh failure retries next cycle instead of dying."""
        write_creds(self.root, fake_creds(self.now, expires_in=100))
        attempts = {"n": 0}

        def flaky(method, url, headers=None, form=None, json_body=None,
                  timeout=20):
            attempts["n"] += 1
            if attempts["n"] == 1:
                return 500, {}, {"error": "transient"}
            return 200, {}, {"access_token": FAKE_ACCESS_2, "expires_in": 3600}

        args = ns(root=str(self.root), buffer=300, interval=60, lead=600,
                  max_runs=2, once=False)
        rc, out = self.capture(F.cmd_watch_token, args, http_fn=flaky,
                               now=self.now, sleep_fn=lambda s: None)
        self.assertEqual(rc, 0, out)
        self.assertEqual(attempts["n"], 2)
        self.assertIn("refresh failed (1/3)", out)

    def _assert_terminal_watch(self, status, error, reason):
        """A terminal response must not reach the next watchdog cycle."""
        write_creds(self.root, fake_creds(self.now, expires_in=100))
        attempts, sleeps = [], []

        def rejected(*args, **kwargs):
            attempts.append(1)
            return status, {}, {"error": error}

        args = ns(root=str(self.root), buffer=300, interval=60, lead=600,
                  max_runs=3, once=False)
        with self.assertRaises(F.FlowError) as cm:
            self.capture(F.cmd_watch_token, args, http_fn=rejected,
                         now=self.now, sleep_fn=sleeps.append)
        self.assertEqual(len(attempts), 1, "terminal grant was submitted again")
        self.assertEqual(sleeps, [], "terminal error entered a retry delay")
        self.assertEqual(cm.exception.code, 3)
        self.assertEqual(cm.exception.http_status, status)
        self.assertEqual(cm.exception.reason_code, reason)
        self.assertFalse(cm.exception.retryable)

    def test_watch_token_terminal_401_does_not_retry(self):
        self._assert_terminal_watch(401, "unknown", "unauthorized")

    def test_watch_token_terminal_403_does_not_retry(self):
        self._assert_terminal_watch(403, "unknown", "forbidden")

    def test_watch_token_terminal_429_does_not_retry(self):
        self._assert_terminal_watch(429, "unknown", "rate_limited")

    def test_watch_token_invalid_grant_does_not_retry(self):
        self._assert_terminal_watch(400, "invalid_grant", "invalid_grant")

    def test_watch_token_invalid_client_does_not_retry(self):
        self._assert_terminal_watch(400, {"code": "invalid_client"}, "invalid_client")

    @staticmethod
    def _connection_observations(**changes):
        result = dict(credentialState="present", accessState="fresh",
                      directScopeState="granted", ownerState="matched",
                      catalogState="ready", catalogCount=2,
                      requestedModelState="available", lastProviderOutcome="unknown")
        result.update(changes)
        return result

    def test_connection_status_fresh_scope_missing_is_not_ready(self):
        self.assertTrue(callable(getattr(F, "build_connection_status", None)),
                        "missing pure connection-status projection")
        snapshot = F.build_connection_status(self._connection_observations(
            directScopeState="missing", catalogState="missing", catalogCount=None))
        self.assertEqual(snapshot["readiness"], "not_ready")
        self.assertIn("scope_missing", snapshot["reasonCodes"])
        self.assertIn("catalog_missing", snapshot["reasonCodes"])
        self.assertEqual(snapshot["recoveryAdvice"]["action"], "review_permissions")

    def test_connection_status_preserves_unknown_and_specific_recovery(self):
        self.assertTrue(callable(getattr(F, "build_connection_status", None)))
        cases = [
            ({}, "ready", "none"),
            ({"ownerState": "unknown"}, "unknown", "check_status"),
            ({"ownerState": "mismatch"}, "not_ready", "review_owner"),
            ({"catalogState": "missing", "catalogCount": None}, "not_ready", "refresh_catalog"),
            ({"catalogCount": 0}, "not_ready", "refresh_catalog"),
            ({"requestedModelState": "unavailable"}, "not_ready", "choose_model"),
            ({"accessState": "expired"}, "not_ready", "check_status"),
            ({"lastProviderOutcome": "invalid_grant"}, "not_ready", "open_connection_management"),
            ({"lastProviderOutcome": "invalid_client"}, "not_ready", "review_client_configuration"),
            ({"lastProviderOutcome": "forbidden"}, "not_ready", "review_access"),
            ({"lastProviderOutcome": "rate_limited"}, "not_ready", "wait"),
            ({"lastProviderOutcome": "transient_error"}, "not_ready", "retry_later"),
        ]
        for changes, readiness, advice in cases:
            with self.subTest(changes=changes):
                got = F.build_connection_status(self._connection_observations(**changes))
                self.assertEqual(got["readiness"], readiness)
                self.assertEqual(got["recoveryAdvice"]["action"], advice)
                self.assertFalse(got["recoveryAdvice"]["automatic"])
        callback = F.build_connection_status({"lastProviderOutcome": "callback_received"})
        self.assertEqual(callback["readiness"], "unknown")
        self.assertEqual(callback["generationState"], "unverified")
        ready = F.build_connection_status(self._connection_observations())
        self.assertEqual(ready["generationState"], "unverified")

    def test_connection_status_metadata_has_zero_side_effects(self):
        self.assertTrue(callable(getattr(F, "build_connection_status", None)))
        data = self._connection_observations(access_token=FAKE_ACCESS,
            owner="OWNER-SENTINEL", scope="SCOPE-SENTINEL", path="PATH-SENTINEL",
            client_id="CLIENT-SENTINEL", callback_url="URL-SENTINEL")
        before = json.dumps(data, sort_keys=True)
        with mock.patch.object(F, "http", side_effect=AssertionError("network")), \
             mock.patch.object(F, "load_credentials", side_effect=AssertionError("read")), \
             mock.patch.object(F, "save_credentials", side_effect=AssertionError("write")):
            output = F.build_connection_status(data)
        self.assertEqual(json.dumps(data, sort_keys=True), before)
        text = json.dumps(output)
        for sentinel in [FAKE_ACCESS, "OWNER-SENTINEL", "SCOPE-SENTINEL",
                         "PATH-SENTINEL", "CLIENT-SENTINEL", "URL-SENTINEL"]:
            self.assertNotIn(sentinel, text)
        for day in (29, 30, 31):
            self.assertEqual(F.build_connection_status(dict(data, ageDays=day)), output)

    def test_connection_status_json_preserves_legacy_status(self):
        write_creds(self.root, fake_creds(self.now))
        before = F.cred_file(self.root).read_bytes()
        rc, legacy = self.capture(F.cmd_status, ns(root=str(self.root)), now=self.now)
        self.assertEqual(rc, 0)
        self.assertIn("status: valid", legacy)
        rc, output = self.capture(F.cmd_status,
            ns(root=str(self.root), json_output=True), now=self.now)
        self.assertEqual(rc, 0)
        self.assertTrue(output.lstrip().startswith("{"), "status --json returned legacy text")
        snapshot = json.loads(output)
        self.assertEqual(snapshot["readiness"], "not_ready")
        self.assertEqual(snapshot["ownerState"], "unknown")
        self.assertEqual(snapshot["generationState"], "unverified")
        self.assertEqual(F.cred_file(self.root).read_bytes(), before)
        for sentinel in SECRET_STRINGS + [str(self.root), ISSUED_CLIENT, "openid profile email"]:
            self.assertNotIn(sentinel, output)

    def test_connection_status_json_cli_absent_is_safe(self):
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "--root",
            str(self.root), "status", "--json"], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, "JSON status option was rejected")
        output = json.loads(result.stdout)
        self.assertEqual(output["credentialState"], "missing")
        self.assertEqual(output["readiness"], "not_ready")
        self.assertNotIn(str(self.root), result.stdout)

    def test_connection_status_json_extreme_expiry_is_invalid(self):
        creds = fake_creds(self.now)
        creds["expires_at"] = 10 ** 1000
        write_creds(self.root, creds)
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "--root",
            str(self.root), "status", "--json"], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, "malformed expiry crashed metadata projection")
        snapshot = json.loads(result.stdout)
        self.assertEqual(snapshot["credentialState"], "invalid")
        self.assertEqual(snapshot["accessState"], "unknown")
        self.assertEqual(snapshot["readiness"], "not_ready")
        for secret in SECRET_STRINGS:
            self.assertNotIn(secret, result.stdout + result.stderr)

    def test_connection_status_json_invalid_utf8_credential_is_invalid(self):
        path = F.cred_file(self.root)
        path.write_bytes(b"\xff")
        before = path.read_bytes()
        with mock.patch.object(F, "http", side_effect=AssertionError("network")), \
             mock.patch.object(F, "_refresh", side_effect=AssertionError("refresh")), \
             mock.patch.object(F, "save_credentials", side_effect=AssertionError("write")):
            try:
                rc, output = self.capture(F.cmd_status,
                    ns(root=str(self.root), json_output=True), now=self.now)
            except UnicodeError:
                self.fail("invalid UTF-8 credential escaped the JSON boundary")
        self.assertEqual(rc, 2, "invalid bytes must not become a successful credential")
        snapshot = json.loads(output)
        self.assertEqual(snapshot["credentialState"], "invalid")
        self.assertEqual(snapshot["readiness"], "not_ready")
        self.assertEqual(snapshot["generationState"], "unverified")
        self.assertEqual(path.read_bytes(), before)
        self.assertNotIn(str(self.root), output)
        self.assertNotIn("UnicodeDecodeError", output)
        with self.assertRaises(UnicodeError):
            F.load_credentials(self.root)  # Keep the protected loader strict.

    def test_connection_status_json_invalid_utf8_catalog_is_invalid(self):
        credentials = fake_creds(self.now)
        credentials["scope"] = "chatgpt.tokens.use.direct"
        write_creds(self.root, credentials)
        catalog = F.models_file(self.root)
        catalog.write_bytes(b"\xff")
        before = F.cred_file(self.root).read_bytes()
        with mock.patch.object(F, "http", side_effect=AssertionError("network")), \
             mock.patch.object(F, "_refresh", side_effect=AssertionError("refresh")), \
             mock.patch.object(F, "save_credentials", side_effect=AssertionError("write")):
            try:
                rc, output = self.capture(F.cmd_status,
                    ns(root=str(self.root), json_output=True), now=self.now)
            except UnicodeError:
                self.fail("invalid UTF-8 catalog escaped the JSON boundary")
        self.assertEqual(rc, 0)  # Metadata query success is not authentication success.
        snapshot = json.loads(output)
        self.assertEqual(snapshot["catalogState"], "invalid")
        self.assertEqual(snapshot["readiness"], "not_ready")
        self.assertEqual(snapshot["generationState"], "unverified")
        self.assertIn("catalog_invalid", snapshot["reasonCodes"])
        self.assertEqual(F.cred_file(self.root).read_bytes(), before)
        self.assertEqual(catalog.read_bytes(), b"\xff")
        for value in SECRET_STRINGS + [str(self.root), "chatgpt.tokens.use.direct"]:
            self.assertNotIn(value, output)

    def test_http_parses_body_larger_than_8k(self):
        """Regression: real http() must not truncate JSON bodies at 8192 bytes
        (live /v1/models catalog exceeded the cap -> _snippet -> count 0)."""
        import http.server as httpd
        big = json.dumps({"models": [{"slug": f"m-{i}", "pad": "x" * 200}
                                     for i in range(60)]}).encode()
        self.assertGreater(len(big), 8192)

        class H(httpd.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(big)

            def log_message(self, *a):
                pass

        srv = httpd.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.handle_request, daemon=True).start()
        try:
            st, _, body = F.http(
                "GET", f"http://127.0.0.1:{srv.server_address[1]}/models")
        finally:
            srv.server_close()
        self.assertEqual(st, 200)
        self.assertNotIn("_snippet", body)
        self.assertEqual(len(body["models"]), 60)

    def test_sync_models_offline(self):
        write_creds(self.root, fake_creds(self.now))
        rc, out = self.capture(F.cmd_sync_models,
                               ns(root=str(self.root), buffer=300),
                               http_fn=token_http(), now=self.now)
        self.assertEqual(rc, 0, out)
        doc = json.loads(
            (self.root / "data" / "agent-handoff" / "chatgpt-oauth" / "models.json")
            .read_text())
        self.assertEqual(doc["status"], "synced")
        self.assertEqual(doc["count"], 2)
        self.assertEqual(doc["models"], ["gpt-5", "gpt-5-mini"])
        for s in SECRET_STRINGS:
            self.assertNotIn(s, out)
            self.assertNotIn(s, json.dumps(doc))

    def _write_sync_model_catalog(self, models, fingerprint):
        fetched = "2026-01-01T00:00:00+00:00"
        doc = {"schemaVersion": "awx.chatgpt-oauth-models.v1",
               "status": "synced",
               "syncedAtUtc": fetched,
               "catalog_fetched_at": fetched,
               "catalog_account_fingerprint": fingerprint,
               "count": len(models),
               "models": models}
        path = F.models_file(self.root)
        path.write_text(json.dumps(doc), encoding="utf-8")
        return path

    def test_sync_models_if_stale_refreshes_missing_empty_and_corrupt_catalog(self):
        creds = fake_creds(self.now)
        write_creds(self.root, creds)
        fingerprint = F.account_fingerprint(creds)
        for state in ("missing", "empty", "corrupt"):
            with self.subTest(state=state):
                path = F.models_file(self.root)
                if path.exists():
                    path.unlink()
                if state == "empty":
                    self._write_sync_model_catalog([], fingerprint)
                elif state == "corrupt":
                    raw = '{"models":' + ("x" * 64)
                    self.assertGreaterEqual(len(raw.encode("utf-8")), 64)
                    path.write_text(raw, encoding="utf-8")
                calls = []

                def http_fn(method, url, headers=None, form=None, json_body=None,
                            timeout=20):
                    calls.append({"method": method, "url": url, "timeout": timeout})
                    return 200, {}, {"models": [{"slug": "gpt-5"}]}

                rc, out = self.capture(
                    F.cmd_sync_models,
                    ns(root=str(self.root), buffer=300, if_stale=True, timeout=10),
                    http_fn=http_fn, now=self.now)
                self.assertEqual(rc, 0, out)
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0]["method"], "GET")
                self.assertTrue(calls[0]["url"].endswith("/models"))
                doc = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(doc["status"], "synced")
                self.assertEqual(doc["models"], ["gpt-5"])

    def test_sync_models_if_stale_account_mismatch_refreshes_catalog(self):
        creds_a = fake_creds(self.now)
        creds_a["id_token"] = fake_jwt("sync-acct-A")
        creds_b = fake_creds(self.now)
        creds_b["id_token"] = fake_jwt("sync-acct-B")
        path = self._write_sync_model_catalog(
            ["gpt-5"], F.account_fingerprint(creds_a))
        write_creds(self.root, creds_b)
        calls = []

        def http_fn(method, url, headers=None, form=None, json_body=None,
                    timeout=20):
            calls.append({"method": method, "url": url, "timeout": timeout})
            return 200, {}, {"models": [{"slug": "gpt-5"}, {"slug": "gpt-5-mini"}]}

        rc, out = self.capture(
            F.cmd_sync_models,
            ns(root=str(self.root), buffer=300, if_stale=True, timeout=10),
            http_fn=http_fn, now=self.now)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(calls), 1)
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["catalog_account_fingerprint"],
                         F.account_fingerprint(creds_b))
        self.assertNotEqual(doc["catalog_account_fingerprint"],
                            F.account_fingerprint(creds_a))
        for raw_account in ("sync-acct-A", "sync-acct-B"):
            self.assertNotIn(raw_account, json.dumps(doc))
            self.assertNotIn(raw_account, out)

    def test_sync_models_if_stale_valid_cache_reuse_skips_http(self):
        creds = fake_creds(self.now)
        write_creds(self.root, creds)
        path = self._write_sync_model_catalog(
            ["gpt-5-cached"], F.account_fingerprint(creds))
        before = path.read_bytes()
        calls = []

        def http_fn(method, url, headers=None, form=None, json_body=None,
                    timeout=20):
            calls.append({"method": method, "url": url, "timeout": timeout})
            return 500, {}, {"error": "must not be called"}

        rc, out = self.capture(
            F.cmd_sync_models,
            ns(root=str(self.root), buffer=300, if_stale=True, timeout=10),
            http_fn=http_fn, now=self.now)
        self.assertEqual(rc, 0, out)
        self.assertIn("sync-models SKIP: catalog ready (1 models)", out)
        self.assertEqual(calls, [])
        self.assertEqual(path.read_bytes(), before)

    def test_sync_models_timeout_validation_is_bounded(self):
        write_creds(self.root, fake_creds(self.now))
        calls = []

        def http_fn(method, url, headers=None, form=None, json_body=None,
                    timeout=20):
            calls.append({"method": method, "url": url, "timeout": timeout})
            return 200, {}, {"models": [{"slug": "gpt-5"}]}

        for bad in (0, -0.1, float("nan"), float("inf"), "not-a-number"):
            with self.subTest(timeout=bad):
                with self.assertRaises(F.FlowError) as cm:
                    F.cmd_sync_models(
                        ns(root=str(self.root), buffer=300, if_stale=False,
                           timeout=bad),
                        http_fn=http_fn, out=lambda *a: None, now=self.now)
                self.assertEqual(cm.exception.code, 5)
                self.assertIn("out of range", str(cm.exception))
                self.assertEqual(calls, [])

        rc, out = self.capture(
            F.cmd_sync_models,
            ns(root=str(self.root), buffer=300, if_stale=False, timeout=0.25),
            http_fn=http_fn, now=self.now)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["timeout"], 0.25)

    def test_sync_models_terminal_401_403_429_single_call_no_retry(self):
        for status, reason in ((401, "unauthorized"), (403, "forbidden"),
                               (429, "rate_limited")):
            with self.subTest(status=status):
                write_creds(self.root, fake_creds(self.now))
                calls = []

                def rejected(method, url, headers=None, form=None,
                             json_body=None, timeout=20):
                    calls.append({"method": method, "url": url,
                                  "timeout": timeout})
                    return status, {}, {"error": "synthetic rejection"}

                with self.assertRaises(F.FlowError) as cm:
                    F.cmd_sync_models(
                        ns(root=str(self.root), buffer=300, if_stale=False,
                           timeout=10),
                        http_fn=rejected, out=lambda *a: None, now=self.now)
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0]["method"], "GET")
                self.assertTrue(calls[0]["url"].endswith("/models"))
                self.assertEqual(cm.exception.code, 5)
                self.assertEqual(cm.exception.http_status, status)
                self.assertEqual(cm.exception.reason_code, reason)
                self.assertFalse(cm.exception.retryable)

    def test_smoke_offline_pass(self):
        write_creds(self.root, fake_creds(self.now))
        stream = smoke_stream([
            ("response.output_text.delta", {"type": "response.output_text.delta", "delta": "OK"}),
            ("response.completed", {"type": "response.completed",
                "response": {"usage": {"input_tokens": 7, "output_tokens": 1}}})])
        rc, out = self.capture(
            F.cmd_test_smoke,
            ns(root=str(self.root), buffer=300, model="gpt-5", prompt="x"),
            http_fn=token_http(), stream_fn=stream, now=self.now)
        self.assertEqual(rc, 0, out)
        doc = json.loads(
            (self.root / "data" / "agent-handoff" / "chatgpt-oauth" /
             "smoke_evidence.json").read_text())
        self.assertEqual(doc["status"], "pass")
        self.assertTrue(doc["completed"])
        self.assertEqual(doc["usage"]["input_tokens"], 7)
        self.assertEqual(doc["outputTextChars"], 2)
        for s in SECRET_STRINGS:
            self.assertNotIn(s, out)
            self.assertNotIn(s, json.dumps(doc))

    def test_smoke_offline_terminal_fail(self):
        write_creds(self.root, fake_creds(self.now))
        stream = smoke_stream([
            ("response.failed", {"type": "response.failed",
                "response": {"error": {"code": "subscription_sharing_usage_limit_exceeded"}}})])
        rc, _ = self.capture(
            F.cmd_test_smoke,
            ns(root=str(self.root), buffer=300, model="gpt-5", prompt="x"),
            http_fn=token_http(), stream_fn=stream, now=self.now)
        self.assertEqual(rc, 4)

    def test_account_fingerprint_irreversible_and_stable(self):
        creds = fake_creds(self.now)
        creds["id_token"] = fake_jwt("account-subject-AAA")
        fp = F.account_fingerprint(creds)
        self.assertRegex(fp, r"^[0-9a-f]{12}$")
        self.assertNotIn("account-subject-AAA", fp)
        self.assertEqual(fp, F.account_fingerprint(dict(creds)))
        # Token rotation under the same sub must not move the fingerprint.
        rotated = dict(creds, access_token=FAKE_ACCESS_2,
                       refresh_token="fake-refresh-rotated-99")
        self.assertEqual(fp, F.account_fingerprint(rotated))

    def test_account_fingerprint_changes_with_account(self):
        a = fake_creds(self.now)
        a["id_token"] = fake_jwt("acct-A")
        b = fake_creds(self.now)
        b["id_token"] = fake_jwt("acct-B")
        self.assertNotEqual(F.account_fingerprint(a), F.account_fingerprint(b))
        # Without id_token the refresh_token is the identity source.
        c = fake_creds(self.now)
        c.update(id_token=None, refresh_token="rt-account-A")
        d = fake_creds(self.now)
        d.update(id_token=None, refresh_token="rt-account-B")
        self.assertNotEqual(F.account_fingerprint(c), F.account_fingerprint(d))
        self.assertIsNone(F.account_fingerprint({}))

    def test_status_shows_fingerprint_without_secrets(self):
        creds = fake_creds(self.now)
        creds["id_token"] = fake_jwt("acct-A")
        write_creds(self.root, creds)
        rc, out = self.capture(F.cmd_status, ns(root=str(self.root)),
                               now=self.now)
        self.assertEqual(rc, 0)
        self.assertIn("account_fingerprint:", out)
        self.assertIn("catalog_account_match:", out)
        self.assertNotIn("acct-A", out)
        for s in SECRET_STRINGS:
            self.assertNotIn(s, out)

    def test_sync_models_writes_catalog_account_fingerprint(self):
        creds = fake_creds(self.now)
        creds["id_token"] = fake_jwt("acct-A")
        write_creds(self.root, creds)
        rc, out = self.capture(F.cmd_sync_models,
                               ns(root=str(self.root), buffer=300),
                               http_fn=token_http(), now=self.now)
        self.assertEqual(rc, 0, out)
        doc = json.loads(
            (self.root / "data" / "agent-handoff" / "chatgpt-oauth" /
             "models.json").read_text())
        self.assertEqual(doc["catalog_account_fingerprint"],
                         F.account_fingerprint(creds))
        self.assertTrue(doc["catalog_fetched_at"])
        self.assertEqual(doc["catalog_fetched_at"], doc["syncedAtUtc"])
        for s in SECRET_STRINGS + ["acct-A"]:
            self.assertNotIn(s, json.dumps(doc))
            self.assertNotIn(s, out)

    def test_status_catalog_match_flags_foreign_catalog(self):
        # Catalog fetched under account A.
        creds_a = fake_creds(self.now)
        creds_a["id_token"] = fake_jwt("acct-A")
        write_creds(self.root, creds_a)
        rc, _ = self.capture(F.cmd_sync_models,
                             ns(root=str(self.root), buffer=300),
                             http_fn=token_http(), now=self.now)
        self.assertEqual(rc, 0)
        # Same account -> match yes.
        rc, out = self.capture(F.cmd_status, ns(root=str(self.root)),
                               now=self.now)
        self.assertIn("catalog_account_match: yes", out)
        # Credentials replaced by account B -> must flag mismatch.
        creds_b = fake_creds(self.now)
        creds_b["id_token"] = fake_jwt("acct-B")
        write_creds(self.root, creds_b)
        rc, out = self.capture(F.cmd_status, ns(root=str(self.root)),
                               now=self.now)
        self.assertEqual(rc, 0)
        self.assertIn("catalog_account_match: no", out)

    def test_secrets_redaction_and_permissions(self):
        """Every output/artifact channel is free of raw token material."""
        outputs = []
        write_creds(self.root, fake_creds(self.now))
        _, st = self.capture(F.cmd_status, ns(root=str(self.root)), now=self.now)
        outputs.append(st)
        _, gt = self.capture(F.cmd_get_token,
                             ns(root=str(self.root), buffer=300),
                             http_fn=token_http(), now=self.now)
        outputs.append(gt.replace(FAKE_ACCESS, ""))  # sole raw channel
        _, rf = self.capture(F.cmd_refresh, ns(root=str(self.root)),
                             http_fn=token_http(), now=self.now)
        outputs.append(rf)
        _, sm = self.capture(F.cmd_sync_models,
                             ns(root=str(self.root), buffer=300),
                             http_fn=token_http(), now=self.now)
        outputs.append(sm)
        stream = smoke_stream([("response.completed", {"response": {"usage": {}}})])
        _, sk = self.capture(
            F.cmd_test_smoke,
            ns(root=str(self.root), buffer=300, model="gpt-5", prompt="x"),
            http_fn=token_http(), stream_fn=stream, now=self.now)
        outputs.append(sk)
        all_text = "\n".join(outputs)
        for s in [FAKE_REFRESH, FAKE_ID, FAKE_CODE]:
            self.assertNotIn(s, all_text)
        # Artifacts outside the creds file hold no token material either.
        for p in (self.root / "data").rglob("*.json"):
            body = p.read_text(encoding="utf-8")
            for s in SECRET_STRINGS:
                self.assertNotIn(s, body, str(p))
        # Credentials land under gitignored .secrets only.
        cp = self.root / ".secrets" / "chatgpt_oauth_credentials.json"
        self.assertTrue(cp.exists())
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("/.secrets/", gitignore)

    def test_yml_configuration_bridge(self):
        body = YML.read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"(?m)^chatgpt:", body)), 1)
        block = re.search(r"(?ms)^chatgpt:\n((?:  .*\n?)*)", body)
        self.assertIsNotNone(block)
        sect = block.group(1)
        for key in ("enabled: ${CHATGPT_OAUTH_ENABLED:",
                    "credentials-file: ${CHATGPT_OAUTH_CREDENTIALS:",
                    "models-file: ${CHATGPT_OAUTH_MODELS:",
                    "token-endpoint: https://auth.openai.com/api/accounts/oauth/token",
                    "refresh-buffer-seconds: 300"):
            self.assertIn(key, sect, key)
        # No other top-level section may claim these names.
        for stray in ("chatgpt.tokens.use.direct", "BEGIN PRIVATE", "access_token:"):
            self.assertNotIn(stray, body)

    def test_sse_parser_contract(self):
        # 1) split UTF-8 + heartbeat + delta + completed
        payload = json.dumps(
            {"type": "response.output_text.delta", "delta": "한"}).encode()
        comp = json.dumps({"type": "response.completed",
                           "response": {"usage": {}}}).encode()
        raw = (b": heartbeat\n\nevent: response.output_text.delta\ndata: " +
               payload + b"\n\nevent: response.completed\ndata: " + comp + b"\n\n")
        cut = len(b": heartbeat\n\nevent: response.output_text.delta\ndata: ") + \
            len(payload) // 2
        evs = list(F.sse_events([raw[:cut], raw[cut:]]))
        self.assertEqual(len(evs), 2)
        self.assertTrue(any(e == "response.completed" for e, _ in evs))
        # 2) failed-after-200 is terminal-fail, never success
        raw2 = (b'data: {"type":"response.failed","response":{"error":{"code":"x"}}}\n\n')
        evs2 = list(F.sse_events([raw2]))
        self.assertTrue(any(json.loads(d)["type"] == "response.failed"
                            for _, d in evs2))
        # 3) [DONE] sentinel/EOF alone is not completion
        evs3 = list(F.sse_events([b"data: [DONE]\n\n"]))
        self.assertFalse(any(e == "response.completed" for e, _ in evs3))

    def test_cli_status_subprocess(self):
        r = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--root", str(self.root), "status"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("not_configured", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
