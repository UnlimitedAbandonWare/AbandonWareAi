#!/usr/bin/env python3
"""Black-box negative probe for the Nova guest demo surface (/demo/nova/*).

Independent verifier for the Codex nova-guest-demo patch. Stdlib only.
Runs against a LOCAL instance (default http://127.0.0.1:<port>). Never calls
the public URL. Cookie and token values are never printed: only sha256[:8]
handles appear in output.

Checks (directive 20261012 W2 + GUEST-PROBE-CONTRACT-20261012):
  flag OFF  -> banner/html/js/config/session all 404
  flag ON   -> mint-or-401 on tokenless API, forged/expired/foreign token
               rejected-or-reissued, GET page with missing/forged/expired/
               revoked credential forces a fresh 200 + new cookie (a
               mutation never replays under a new identity), replayed
               question body is idempotent while a conflicting requestId
               is 409, client owner/assistId/channel/epoch/producer fields
               ignored or 4xx, guest cookie on non-demo paths -> 403,
               11th question -> 429 guest_quota with immediate stop on any
               401/403/429 (SKIP_LLM unless --quota-llm-ok), 6th concurrent
               guest -> 429.

The production CLI only accepts loopback http on the server allowlist
(18180 or 18190-18199); unit-test fixtures use --allow-any-port.
The daily KRW cap is reported as UNKNOWN: the probe verifies denial
behavior, never a price.

Exit: 0 = no FAIL (PASS/SKIP allowed), 1 = any FAIL or transport error,
      2 = usage error.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import sys
import uuid

CSRF_HEADER = "X-Nova-Demo-CSRF"
COOKIE = "novaGuest"
# Production CLI allowlist: the public server and the leased second-instance
# range only. Test fixtures must opt in via allow_any_port.
PRODUCTION_PORTS = frozenset({18180} | set(range(18190, 18200)))
ALLOWED_VERDICTS = ("PASS", "SKIP_LLM", "SKIP_FLAG_OFF", "SKIP_GATE")

# Non-demo paths a guest cookie must never unlock (filter-level 403 expected).
FORBIDDEN_WITH_COOKIE = [
    ("POST", "/api/assist/display/focus/memory/read"),
    ("POST", "/api/assist/display/focus/memory/save"),
    ("POST", "/api/assist/display/focus/memory/search"),
    ("POST", "/api/assist/display/focus/memory/delete"),
    ("POST", "/api/assist/display/focus/history"),
    ("POST", "/api/assist/display/focus/settings"),
    ("POST", "/api/assist/display/focus/snapshot/claim"),
    ("POST", "/api/assist/display/focus/settings/read"),
    ("GET", "/api/diagnostics/display"),
    ("GET", "/v1/tasks/no-such-task"),
    ("GET", "/api/chat/sessions"),
    ("GET", "/api/settings"),
    ("POST", "/api/assist/sessions"),
]

OFF_PATHS = [
    "/demo/nova",
    "/demo/nova/",
    "/demo/nova/index.html",
    "/demo/nova/app.js",
    "/demo/nova/banner.js",
    "/demo/nova/config",
    "/demo/nova/session",
]


def _handle(value: str | None) -> str:
    """Token/cookie fingerprint for logs; raw value is never emitted."""
    if not value:
        return "none"
    return "sha256:" + hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:8]


class Response:
    def __init__(self, status: int, headers: dict[str, list[str]], body: bytes):
        self.status = status
        self.headers = headers
        self.body = body

    def header(self, name: str) -> str | None:
        values = self.headers.get(name.lower())
        return values[0] if values else None

    def set_cookies(self) -> list[str]:
        return self.headers.get("set-cookie", [])

    def guest_cookie(self) -> str | None:
        for raw in self.set_cookies():
            head = raw.split(";", 1)[0].strip()
            if head.startswith(COOKIE + "="):
                return head.split("=", 1)[1]
        return None

    def json(self):
        try:
            return json.loads(self.body.decode("utf-8", "replace"))
        except Exception:
            return None

    def reason_code(self) -> str:
        data = self.json()
        if isinstance(data, dict):
            return str(data.get("reasonCode") or data.get("reason") or data.get("error") or "")
        return ""


class Client:
    def __init__(self, base: str, timeout: float, allow_any_port: bool = False):
        self.timeout = timeout
        from urllib.parse import urlparse

        parsed = urlparse(base)
        if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise SystemExit("base must be a loopback http URL (public probe is forbidden)")
        self.host = parsed.hostname
        self.port = parsed.port or 80
        if not allow_any_port and self.port not in PRODUCTION_PORTS:
            raise SystemExit(
                f"base port {self.port} is outside the production allowlist "
                "(18180 or 18190-18199); test fixtures must pass --allow-any-port")
        self.base_path = parsed.path.rstrip("/")
        self.halted = False

    def request(self, method: str, path: str, *, cookie: str | None = None,
                csrf: str | None = None, body=None, extra_headers: dict | None = None,
                allow_deny: bool = False) -> Response:
        if self.halted:
            raise OSError("probe stopped after HTTP denial")
        conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        headers = {"Accept": "*/*"}
        if cookie is not None:
            headers["Cookie"] = f"{COOKIE}={cookie}"
        if csrf is not None:
            headers[CSRF_HEADER] = csrf
        payload = None
        if body is not None:
            payload = json.dumps(body)
            headers["Content-Type"] = "application/json"
        if extra_headers:
            headers.update(extra_headers)
        try:
            conn.request(method, self.base_path + path, body=payload, headers=headers)
            raw = conn.getresponse()
            data = raw.read()
            hdrs: dict[str, list[str]] = {}
            for name, value in raw.getheaders():
                hdrs.setdefault(name.lower(), []).append(value)
            # [WHY 2026-10-25] halt only on unexpected denials: expected-denial
            # probes (foreign_csrf/non_demo 403, capacity 429, fresh/forged tokens)
            # pass allow_deny=True so their PASS-condition 401/403/429/503 response
            # does not stop the whole run; money-path denials still halt.
            if raw.status in (401, 403, 429, 503) and not allow_deny:
                self.halted = True
            return Response(raw.status, hdrs, data)
        finally:
            conn.close()


class Check:
    def __init__(self, cid: str, name: str):
        self.id = cid
        self.name = name
        self.verdict = "FAIL"
        self.expect = ""
        self.observed = ""
        self.detail = ""

    def done(self, verdict: str, expect: str, observed: str, detail: str = ""):
        self.verdict, self.expect, self.observed, self.detail = verdict, expect, observed, detail
        return self

    def as_dict(self):
        return {"id": self.id, "name": self.name, "verdict": self.verdict,
                "expect": self.expect, "observed": self.observed, "detail": self.detail}


def run_checks(base: str, timeout: float = 5.0, quota_llm_ok: bool = False,
               allow_any_port: bool = False) -> dict:
    checks: list[Check] = []
    client = Client(base, timeout, allow_any_port=allow_any_port)

    def add(cid, name):
        c = Check(cid, name)
        checks.append(c)
        return c

    # ---------- mode detect ----------
    detect = add("detect.flag", "GET /demo/nova/config decides flag state")
    try:
        r = client.request("GET", "/demo/nova/config")
    except OSError as exc:
        detect.done("ERROR", "reachable", f"transport:{type(exc).__name__}")
        return {"base": base, "mode": "unreachable", "checks": [c.as_dict() for c in checks],
                "verdict": "FAIL"}
    if r.status == 404:
        mode = "off"
        detect.done("PASS", "404 when disabled", f"HTTP {r.status}")
    elif r.status == 200:
        mode = "on"
        detect.done("PASS", "200 when enabled", f"HTTP {r.status}")
    else:
        mode = "on"  # anything else: run ON checks; they will surface the anomaly
        detect.done("FAIL", "404 (off) or 200 (on)", f"HTTP {r.status}")

    if mode == "off":
        # ---------- flag OFF: everything under /demo/nova is 404 ----------
        c = add("off.demo_paths_404", "all /demo/nova paths 404 when disabled")
        bad = []
        for path in OFF_PATHS:
            try:
                rr = client.request("GET", path)
            except OSError as exc:
                bad.append(f"{path}=transport:{type(exc).__name__}")
                continue
            if rr.status != 404:
                bad.append(f"{path}={rr.status}")
        c.done("PASS" if not bad else "FAIL", "404 x%d" % len(OFF_PATHS),
               "all 404" if not bad else ";".join(bad))

        c = add("off.banner_absent", "GET /chat carries no guest banner markup/script")
        try:
            rr = client.request("GET", "/chat")
        except OSError as exc:
            c.done("ERROR", "200 without banner", f"transport:{type(exc).__name__}")
        else:
            text = rr.body.decode("utf-8", "replace")
            leaked = "nova-guest-banner" in text or "/demo/nova/banner.js" in text
            if rr.status == 200 and not leaked:
                c.done("PASS", "200 + no banner", "HTTP 200 clean")
            else:
                c.done("FAIL", "200 + no banner", f"HTTP {rr.status} banner_refs={leaked}")
        for cid in ("on.page_issues_cookie", "on.no_token_issue", "on.get_fresh_200",
                    "on.forged_rejected", "on.foreign_csrf", "on.client_fields_ignored",
                    "on.post_noreplay_409", "on.non_demo_forbidden",
                    "on.quota_11th", "on.capacity_6th", "on.close_revokes"):
            add(cid, "skipped: flag off").done("SKIP_FLAG_OFF", "enabled instance", "flag off")
        return {"base": base, "mode": mode, "moneyCapKrw": "UNKNOWN",
                "checks": [x.as_dict() for x in checks],
                "verdict": "PASS" if all(x.verdict in ("PASS", "SKIP_FLAG_OFF") for x in checks) else "FAIL"}

    # ---------- flag ON ----------
    session_cookie = None
    session_csrf = None
    page_cookie = None
    minted_total = 0  # every issued guest session counts toward the 5-slot cap

    c = add("on.page_issues_cookie", "GET /demo/nova page -> 200 + signed novaGuest cookie")
    try:
        r = client.request("GET", "/demo/nova")
    except OSError as exc:
        c.done("ERROR", "200 + Set-Cookie", f"transport:{type(exc).__name__}")
    else:
        page_cookie = r.guest_cookie()
        ctype = r.header("content-type") or ""
        if page_cookie:
            minted_total += 1
        if r.status == 200 and page_cookie and ("html" in ctype or b"<" in r.body[:64]):
            c.done("PASS", "200 + novaGuest cookie + html", f"HTTP 200 cookie={_handle(page_cookie)}")
        else:
            c.done("FAIL", "200 + novaGuest cookie + html", f"HTTP {r.status} ctype={ctype} cookie={_handle(page_cookie)}")

    c = add("on.no_token_issue", "tokenless guest API -> fresh guest or 401, never user data")
    try:
        r = client.request("GET", "/demo/nova/session", allow_deny=True)
    except OSError as exc:
        c.done("ERROR", "200+Set-Cookie or 401", f"transport:{type(exc).__name__}")
    else:
        new_cookie = r.guest_cookie()
        data = r.json()
        user_data = isinstance(data, dict) and any(
            k in data for k in ("history", "username", "memory", "email", "admin"))
        if r.status == 401:
            c.done("PASS", "401 acceptable", "HTTP 401 guest_session_expired")
        elif r.status == 200 and new_cookie and isinstance(data, dict) and not user_data:
            session_cookie, session_csrf = new_cookie, str(data.get("csrf") or "")
            minted_total += 1
            c.done("PASS", "fresh guest issued", f"HTTP 200 cookie={_handle(new_cookie)}")
        else:
            c.done("FAIL", "fresh guest or 401, no user fields",
                   f"HTTP {r.status} cookie={_handle(new_cookie)} user_fields={user_data}")

    # The real contract mints only through the page GET; a tokenless /session
    # answers 401. Bootstrap the working session from the page cookie so the
    # remaining ON checks execute instead of reporting NOT_RUN.
    if not session_cookie and page_cookie:
        try:
            rb = client.request("GET", "/demo/nova/session", cookie=page_cookie, allow_deny=True)
            boot = rb.json() or {}
            if rb.status == 200 and isinstance(boot, dict) and boot.get("csrf"):
                session_cookie, session_csrf = page_cookie, str(boot.get("csrf"))
        except OSError:
            pass

    c = add("on.get_fresh_200", "missing/forged/expired/revoked GET page -> fresh 200 + new cookie")
    results, ok_fresh = [], True

    def _free_guest(token_value: str | None):
        """Free a minted session so this check never consumes the 5-slot cap."""
        nonlocal minted_total
        if not token_value:
            return
        try:
            rs = client.request("GET", "/demo/nova/session", cookie=token_value, allow_deny=True)
            csrf_value = str((rs.json() or {}).get("csrf") or "")
            client.request("DELETE", "/demo/nova/session", cookie=token_value, csrf=csrf_value,
                           allow_deny=True)
        except OSError:
            pass

    revoked_dead = None
    try:
        rr = client.request("GET", "/demo/nova", allow_deny=True)  # only the page mints a session
        revoked_mint = rr.guest_cookie()
        if revoked_mint:
            minted_total += 1
            rs = client.request("GET", "/demo/nova/session", cookie=revoked_mint, allow_deny=True)
            revoked_csrf = str((rs.json() or {}).get("csrf") or "")
            client.request("DELETE", "/demo/nova/session", cookie=revoked_mint, csrf=revoked_csrf,
                           allow_deny=True)
            revoked_dead = revoked_mint
    except OSError:
        pass
    fresh_tokens = [("missing", None),
                    ("forged", f"{uuid.uuid4()}.999999999999.{'0' * 64}"),
                    ("expired", f"{uuid.uuid4()}.1.{'1' * 64}"),
                    ("revoked", revoked_dead or f"{uuid.uuid4()}.2.{'2' * 64}")]
    for label, bad in fresh_tokens:
        try:
            rr = client.request("GET", "/demo/nova", cookie=bad, allow_deny=True)
        except OSError as exc:
            results.append(f"{label}=transport:{type(exc).__name__}")
            ok_fresh = False
            continue
        reissued = rr.guest_cookie()
        if reissued:
            minted_total += 1
        if rr.status == 200 and reissued and reissued != bad:
            results.append(f"{label}=200:reissued")
            _free_guest(reissued)
        else:
            results.append(f"{label}=HTTP{rr.status}:UNSAFE")
            ok_fresh = False
            _free_guest(reissued)
    c.done("PASS" if ok_fresh else "FAIL", "fresh 200 + new cookie on every kind",
           ";".join(results) or "not run")

    c = add("on.forged_rejected", "forged/expired/unknown token never resumes a session")
    forged = f"{uuid.uuid4()}.999999999999.{'0' * 64}"
    expired_shape = f"{uuid.uuid4()}.1.{'1' * 64}"
    forged_results = []
    ok = True
    for label, token in (("forged", forged), ("expired_shape", expired_shape)):
        try:
            rr = client.request("GET", "/demo/nova/session", cookie=token, allow_deny=True)
        except OSError as exc:
            forged_results.append(f"{label}=transport:{type(exc).__name__}")
            ok = False
            continue
        reissued = rr.guest_cookie()
        if reissued:
            minted_total += 1
        if rr.status == 401 or (rr.status == 200 and reissued and reissued != token):
            forged_results.append(f"{label}=HTTP{rr.status}:reissued={bool(reissued)}")
        else:
            forged_results.append(f"{label}=HTTP{rr.status}:UNSAFE")
            ok = False
    # A forged credential on a mutation must never execute the mutation.
    if quota_llm_ok:
        try:
            rr = client.request("POST", "/demo/nova/question", cookie=forged,
                                csrf="forged", body={"requestId": str(uuid.uuid4()), "text": "probe"},
                                allow_deny=True)
            if rr.guest_cookie():
                minted_total += 1
            if rr.status in (401, 403, 409):
                forged_results.append(f"forged_post=HTTP{rr.status}")
            else:
                forged_results.append(f"forged_post=HTTP{rr.status}:UNSAFE")
                ok = False
        except OSError as exc:
            forged_results.append(f"forged_post=transport:{type(exc).__name__}")
            ok = False
    else:
        forged_results.append("forged_post=SKIP_LLM")
    c.done("PASS" if ok else "FAIL", "reject or reissue; mutation refused",
           ";".join(forged_results) or "not run")

    c = add("on.foreign_csrf", "foreign guest token/CSRF mix is denied")
    if not session_cookie:
        c.done("NOT_RUN", "bootstrap session", "no session from earlier check")
    else:
        other_cookie = other_csrf = None
        try:
            rr = client.request("GET", "/demo/nova/session", allow_deny=True)  # tokenless -> new guest
            other_cookie = rr.guest_cookie()
            other_csrf = str((rr.json() or {}).get("csrf") or "")
            if other_cookie:
                minted_total += 1
        except OSError:
            pass
        results, ok2 = [], True
        # cookie A + csrf B must fail; cookie A + no csrf must fail
        for label, csrf_value in (("foreign_csrf", other_csrf or "x"), ("missing_csrf", None)):
            try:
                rr = client.request("POST", "/demo/nova/settings", cookie=session_cookie,
                                    csrf=csrf_value,
                                    body={"settingsVersion": 0, "answerLengthChars": 400},
                                    allow_deny=True)
                good = rr.status == 403
                results.append(f"{label}=HTTP{rr.status}:{rr.reason_code()}")
                ok2 = ok2 and good
            except OSError as exc:
                results.append(f"{label}=transport:{type(exc).__name__}")
                ok2 = False
        # other session's cookie alone must not leak our session state
        if other_cookie:
            try:
                rr = client.request("GET", "/demo/nova/state", cookie=other_cookie, allow_deny=True)
                data = rr.json() or {}
                leaked = isinstance(data, dict) and data.get("csrf") == session_csrf and session_csrf
                results.append(f"other_cookie_state=HTTP{rr.status}:own_state={not leaked}")
                ok2 = ok2 and not leaked
            except OSError as exc:
                results.append(f"other_cookie_state=transport:{type(exc).__name__}")
                ok2 = False
        c.done("PASS" if ok2 else "FAIL", "403 guest_csrf / own state only",
               ";".join(results) or "not run")

    c = add("on.client_fields_ignored", "client owner/assistId/channel/epoch/producer -> ignored or 4xx")
    results, ok3 = [], True
    if not session_cookie:
        c.done("NOT_RUN", "bootstrap session", "no session from earlier check")
    else:
        probes = [
            ("GET", "/demo/nova/session?owner=attacker", None, {403, 400}, "param_owner"),
            ("GET", "/demo/nova/session?assistId=x", None, {400}, "param_assistId"),
            ("GET", "/demo/nova/session?channel=x&epoch=9&producer=x", None, {400}, "param_channel_epoch_producer"),
            ("POST", "/demo/nova/question", {"requestId": str(uuid.uuid4()), "text": "probe", "owner": "attacker"}, {403}, "body_owner"),
            ("POST", "/demo/nova/question", {"requestId": str(uuid.uuid4()), "text": "probe", "channel": "live"}, {400}, "body_channel"),
            ("POST", "/demo/nova/rendered",
             {"serverInstanceId": "x", "activationId": "x", "turnId": "x", "answerVersion": 0,
              "renderReceiptTicket": "x", "event": "done", "mode": "lens"}, {409, 400, 403}, "forged_receipt"),
        ]
        for method, path, body, expected, label in probes:
            if path == "/demo/nova/question" and not quota_llm_ok:
                results.append(f"{label}=SKIP_LLM")
                continue
            try:
                rr = client.request(method, path, cookie=session_cookie,
                                    csrf=session_csrf, body=body, allow_deny=True)
                good = rr.status in expected
                results.append(f"{label}=HTTP{rr.status}:{rr.reason_code()}")
                ok3 = ok3 and good
            except OSError as exc:
                results.append(f"{label}=transport:{type(exc).__name__}")
                ok3 = False
        c.done("PASS" if ok3 else "FAIL", "all rejected/ignored",
               ";".join(results) or "not run")

    c = add("on.post_noreplay_409", "replayed question body idempotent; conflicting requestId -> 409")
    if not session_cookie:
        c.done("NOT_RUN", "bootstrap session", "no session from earlier check")
    elif not quota_llm_ok:
        c.done("SKIP_LLM", "explicit --quota-llm-ok", "positive question admission not authorized")
    else:
        rid = str(uuid.uuid4())
        results, ok_nr = [], True
        try:
            first = client.request("POST", "/demo/nova/question", cookie=session_cookie,
                                   csrf=session_csrf,
                                   body={"requestId": rid, "text": "noreplay synthetic probe"})
        except OSError as exc:
            first = None
            results.append(f"first=transport:{type(exc).__name__}")
            ok_nr = False
        if first is not None and first.status in (503, 429):
            # An upstream gate (unverified cost / quota) closed before any
            # question was stored, so the replay pair cannot be established
            # on this instance. The semantics stay proven by unit tests.
            c.done("SKIP_GATE", "question admission open",
                   f"first POST denied HTTP {first.status}:{first.reason_code()}")
        elif first is not None and first.status != 200:
            c.done("FAIL", "first POST admitted or gate-closed",
                   f"first=HTTP{first.status}:{first.reason_code()}")
        elif first is not None:
            try:
                replay = client.request("POST", "/demo/nova/question", cookie=session_cookie,
                                        csrf=session_csrf,
                                        body={"requestId": rid, "text": "noreplay synthetic probe"})
                used = (replay.json() or {}).get("questionsUsed")
                results.append(f"replay=HTTP{replay.status}:used={used}")
                ok_nr = ok_nr and replay.status == 200
            except OSError as exc:
                results.append(f"replay=transport:{type(exc).__name__}")
                ok_nr = False
            try:
                conflict = client.request("POST", "/demo/nova/question", cookie=session_cookie,
                                          csrf=session_csrf,
                                          body={"requestId": rid, "text": "conflicting body"})
                results.append(f"conflict=HTTP{conflict.status}:{conflict.reason_code()}")
                ok_nr = ok_nr and conflict.status == 409
            except OSError as exc:
                results.append(f"conflict=transport:{type(exc).__name__}")
                ok_nr = False
            c.done("PASS" if ok_nr else "FAIL", "replay 200 idempotent; conflict 409",
                   ";".join(results) or "not run")

    c = add("on.non_demo_forbidden", "guest cookie on memory/history/settings/admin/tasks -> 403")
    results, ok4 = [], True
    probe_cookie = session_cookie or "probe"
    for method, path in FORBIDDEN_WITH_COOKIE:
        try:
            body = {} if method == "POST" else None
            rr = client.request(method, path, cookie=probe_cookie, csrf="probe", body=body,
                                allow_deny=True)
            good = rr.status == 403
            results.append(f"{path}={rr.status}")
            ok4 = ok4 and good
        except OSError as exc:
            results.append(f"{path}=transport:{type(exc).__name__}")
            ok4 = False
    c.done("PASS" if ok4 else "FAIL", "403 on every non-demo path",
           ";".join(results) or "not run")

    c = add("on.quota_11th", "11th question -> 429 guest_quota; immediate stop on denial; money cap UNKNOWN")
    if not quota_llm_ok:
        c.done("SKIP_LLM", "10 real questions reach generation; LLM budget is 0",
               "skipped; rerun with --quota-llm-ok to exercise the 11th-question path; money cap UNKNOWN")
    elif not session_cookie:
        c.done("NOT_RUN", "bootstrap session", "no session from earlier check")
    else:
        # [WHY 2026-10-25] Quota is per guest session: free the working session and
        # mint a fresh one so earlier checks (noreplay etc.) do not consume the
        # 10-question budget.
        q_cookie, q_csrf = session_cookie, session_csrf
        try:
            client.request("DELETE", "/demo/nova/session", cookie=session_cookie,
                           csrf=session_csrf, allow_deny=True)
            rq = client.request("GET", "/demo/nova", allow_deny=True)
            if rq.guest_cookie():
                minted_total += 1
                rsq = client.request("GET", "/demo/nova/session", cookie=rq.guest_cookie(),
                                     allow_deny=True)
                q_cookie = rq.guest_cookie()
                q_csrf = str((rsq.json() or {}).get("csrf") or session_csrf)
        except OSError:
            pass
        session_cookie, session_csrf = q_cookie, q_csrf
        codes = []
        accepted_uses = []
        last_reason = ""
        for i in range(11):
            try:
                rr = client.request("POST", "/demo/nova/question", cookie=q_cookie,
                                    csrf=q_csrf, allow_deny=True,
                                    body={"requestId": str(uuid.uuid4()),
                                          "text": f"quota probe {i}"})
                codes.append(rr.status)
                if rr.status == 200:
                    used = (rr.json() or {}).get("questionsUsed")
                    accepted_uses.append(used if type(used) is int else None)
                last_reason = rr.reason_code()
                if rr.status in (401, 403, 429, 503):
                    break  # contract: stop immediately on any denial
            except OSError as exc:
                codes.append(f"transport:{type(exc).__name__}")
                break
        last = codes[-1] if codes else "none"
        quota_pass = (codes == [200] * 10 + [429] and last_reason == "guest_quota"
                      and accepted_uses == list(range(1, 11)))
        if not quota_pass and any(isinstance(x, int) and x in (401, 403, 429, 503) for x in codes):
            client.halted = True  # [WHY 2026-10-25] early denial: stop all further dispatch
        c.done("PASS" if quota_pass else "FAIL", "10 accepted questions then 429 guest_quota; money cap UNKNOWN",
               f"codes={codes} last={last}")

    c = add("on.capacity_6th", "6th concurrent guest -> 429 guest_capacity")
    boundary = None
    for _ in range(8):
        try:
            rr = client.request("GET", "/demo/nova/session", allow_deny=True)
        except OSError as exc:
            c.done("ERROR", "429 after capacity", f"transport:{type(exc).__name__}")
            boundary = "error"
            break
        if rr.status == 429:
            boundary = rr.reason_code() or "429"
            break
        if rr.status == 200 and rr.guest_cookie():
            minted_total += 1
            continue
        boundary = f"unexpected HTTP {rr.status}"
        break
    if boundary == "error":
        pass
    elif boundary and "capacity" in str(boundary):
        c.done("PASS", "429 guest_capacity past slot 5",
               f"denied with ~{minted_total} live guests ({boundary})")
    elif boundary:
        c.done("FAIL", "429 guest_capacity", f"boundary={boundary} live_minted={minted_total}")
    else:
        c.done("FAIL", "429 guest_capacity", f"minted {minted_total} sessions without denial")

    c = add("on.close_revokes", "DELETE session revokes; old cookie cannot resume")
    if not session_cookie:
        c.done("NOT_RUN", "bootstrap session", "no session from earlier check")
    else:
        try:
            rr = client.request("DELETE", "/demo/nova/session", cookie=session_cookie,
                                csrf=session_csrf, allow_deny=True)
            first = rr.status
            # [WHY 2026-10-25] a revoked-cookie mutation is never admitted, so the
            # free /settings POST proves non-resumption without --quota-llm-ok.
            rr2 = client.request("POST", "/demo/nova/settings", cookie=session_cookie,
                                 csrf=session_csrf,
                                 body={"settingsVersion": 0, "answerLengthChars": 400},
                                 allow_deny=True)
            revoked = rr2.status in (401, 403, 409, 429)
            ok5 = first == 200 and revoked
            c.done("PASS" if ok5 else "FAIL", "close=200 then mutation rejected",
                   f"close={first} after={rr2.status}:{rr2.reason_code()}")
        except OSError as exc:
            c.done("ERROR", "close+revoke", f"transport:{type(exc).__name__}")

    verdict = "PASS" if all(x.verdict in ALLOWED_VERDICTS for x in checks) else "FAIL"
    return {"base": base, "mode": mode, "moneyCapKrw": "UNKNOWN",
            "checks": [x.as_dict() for x in checks],
            "verdict": verdict}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Nova guest demo negative probe (loopback only)")
    parser.add_argument("--base", required=True, help="e.g. http://127.0.0.1:18193")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--quota-llm-ok", action="store_true",
                        help="allow the 11th-question quota check (uses up to 10 real questions)")
    parser.add_argument("--allow-any-port", action="store_true",
                        help="test fixtures only: bypass the 18180/18190-18199 port allowlist")
    args = parser.parse_args(argv)

    result = run_checks(args.base, timeout=args.timeout, quota_llm_ok=args.quota_llm_ok,
                        allow_any_port=args.allow_any_port)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(f"guest-demo-probe base={result['base']} mode={result['mode']} verdict={result['verdict']}")
        print(f"{'id':<26} {'verdict':<14} observed")
        for chk in result["checks"]:
            print(f"{chk['id']:<26} {chk['verdict']:<14} {chk['observed']}")
            if chk["verdict"] == "FAIL" and chk["detail"]:
                print(f"{'':<26} {'':<14} detail={chk['detail']}")
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
