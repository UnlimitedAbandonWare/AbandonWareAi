#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""g2_agent_scenario.py — Even Realities G2 'Add agent' 시나리오 러너 (t369u, stdlib only).

Even 앱이 보내는 정확한 요청 모양을 --base(기본 http://127.0.0.1:18180)의
/api/chat/sync로 재현하고, 응답의 안경 출력 규격(최대 7줄, URL 없음)을 기록한다.

요청 모양 (EVEN REQUEST SHAPE, t369u 계약):
  POST {base}/api/chat/sync
  User-Agent: EvenCore/1.0, x-openclaw-agent-id: main
  Authorization: Bearer awxe_<48>   (env G2_AGENT_TOKEN 에서만 읽음 — 절대 출력하지 않고
                                   sha256[:8] fingerprint만 기록)
  body {"model":"openclaw","messages":[{"role":"user","content":"..."}]}
  (stream 키 없음)

모드:
  기본(토큰 없음)   : 무인증 shape check(분류된 non-200 기대) + Meta baseline
                      ('안녕', '2+2는?' — display-core.js 의 일반 display JSON 본문:
                      {"message":..., "sessionId":null, "inputType":"text"} +
                      Idempotency-Key/X-Request-Id/X-Budget-Ms 헤더)
  토큰 있음         : authed Even shape check 1회 + Meta baseline
  --queries <json>  : JSON 파일 경로 또는 인라인 JSON 배열. 각 항목을 Even 모양으로
                      전송(토큰 있으면 Bearer 부착), 호출당 timeout 30s 기록
  --selftest        : 유휴 포트(18180 아님)의 로컬 스텁 HTTP 서버로 전 경로 검증

기록: --out-dir(기본 이 레인의 OWN 폴더)에 scenario-<utc>-<tag>.jsonl.
  각 call 행: scenario, queryLen/querySha256, idx, path, http, ms, contentLen, lineCount,
  urlInText(false 여야 함), citationMarkers, fallback, fallbackReason,
  modelUsedSha256, finishReason(allowlist), classified, contentSha256(16).
  원문 query/본문/헤더/오류/베이스 URL은 기록하지 않는다. contentPreview는 항상 None.
  토큰 값·토큰을 포함한 URL은 어디에도 쓰지 않는다.

하드 캡: --max-calls(기본 12) — 라이브 HTTP 호출 총량 상한, 초과분은 skipped 기록.
종료코드: 0 실행 완료 / 1 --strict 위반 또는 selftest 실패 / 2 인자 오류.
"""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

EVEN_PATH = "/api/chat/sync"
EVEN_MODEL = "openclaw"
EVEN_UA = "EvenCore/1.0"
EVEN_AGENT_ID = "main"
TOKEN_ENV = "G2_AGENT_TOKEN"
DEFAULT_BASE = "http://127.0.0.1:18180"
DEFAULT_OUT_DIR = "data/agent-handoff/t369u/c-mustfix/scenarios"
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_CALLS = 12
MAX_BODY_READ = 256 * 1024
KST = timezone(timedelta(hours=9), "KST")

META_BASELINE = ("안녕", "2+2는?")

_URL_RE = re.compile(
    r"https?://\S+|www\.\S+|(?<![\w-])(?:[^\W_][\w-]*[.。．｡])+[^\W\d_][\w-]*",
    re.IGNORECASE)
_CITE_RE = re.compile(r"\[\d{1,2}\]")


def _now_kst() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def token_fingerprint(token: str | None) -> str | None:
    """토큰 원문은 절대 반환·출력하지 않고 sha256 앞 8자리만."""
    if not token:
        return None
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:8]


_SAFE_HEADERS = ("x-g2-fallback", "x-awx-fallback", "x-fallback",
                 "retry-after", "x-model-used")


def _text_info(value) -> dict:
    """Untrusted text is represented only by length and a digest at every sink."""
    if not isinstance(value, str):
        return {"len": 0, "sha256": None}
    return {"len": len(value), "sha256": hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]}


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate_base(base: str) -> str:
    """Accept an HTTPS origin or an explicit HTTP loopback origin; never echo input."""
    try:
        if not isinstance(base, str) or re.search(r"[\x00-\x20\x7f\\]", base):
            raise ValueError
        parsed = urllib.parse.urlsplit(base)
        host = parsed.hostname
        if (parsed.scheme not in ("https", "http") or not host
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in ("", "/") or "?" in base or "#" in base
                or re.search(r"awxe_", base, re.I)):
            raise ValueError
        host = host.encode("idna").decode("ascii").lower()
        if ":" in host:
            ipaddress.IPv6Address(host)
        elif not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host):
            raise ValueError
        if parsed.scheme == "http" and not _is_loopback(host):
            raise ValueError
        port = parsed.port
        if parsed.netloc.endswith(":") or (port is not None and not 1 <= port <= 65535):
            raise ValueError
        authority = "[" + host + "]" if ":" in host else host
        if port is not None and port != (443 if parsed.scheme == "https" else 80):
            authority += ":" + str(port)
        return parsed.scheme + "://" + authority
    except (ValueError, UnicodeError):
        raise ValueError("invalid-base-origin") from None


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never forward the request, including Authorization, through a redirect."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

    def http_error_302(self, req, fp, code, msg, headers):
        raise urllib.error.HTTPError(req.full_url, code, "redirect-refused", headers, fp)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def _http_post(url: str, headers: dict, body: dict,
               timeout: float, allowed_origin: str | None = None) -> tuple[int | None, int, dict | None, dict, dict]:
    """한 번의 POST. (status, ms, parsed_json, safe_resp_headers, err) 반환.
    Parsed data stays in memory; callers persist only counts, hashes and fixed reasons.
    Authorization requires the explicitly validated origin and exact sync path."""
    try:
        parsed = urllib.parse.urlsplit(url)
        origin = validate_base(urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "", "", "")))
        if (url != origin + EVEN_PATH or (allowed_origin is not None
                and origin != validate_base(allowed_origin))
                or (any(k.lower() == "authorization" for k in headers) and allowed_origin is None)):
            raise ValueError
    except (ValueError, UnicodeError):
        return None, 0, None, {}, {"class": "invalid-request-origin"}
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    for k, v in headers.items():
        req.add_header(k, v)

    def _safe(h) -> dict:
        out = {}
        try:
            for name in _SAFE_HEADERS:
                v = h.get(name)
                if isinstance(v, str) and v:
                    out[name] = v
        except Exception:
            pass
        return out

    t0 = time.monotonic()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
        with opener.open(req, timeout=timeout) as r:
            raw = r.read(MAX_BODY_READ)
            ms = int((time.monotonic() - t0) * 1000)
            sh = _safe(r.headers)
            try:
                return r.status, ms, json.loads(raw), sh, {"class": "http-" + str(r.status)}
            except ValueError:
                return r.status, ms, None, sh, {
                    "class": "non-json-body",
                    "bodyBytes": len(raw), "bodySha256": hashlib.sha256(raw).hexdigest()[:16]}
    except urllib.error.HTTPError as e:
        ms = int((time.monotonic() - t0) * 1000)
        sh = _safe(getattr(e, "headers", {}) or {})
        try:
            if 300 <= e.code < 400:
                return e.code, ms, None, {}, {"class": "redirect-refused"}
            raw = e.read(8192)
            try:
                js = json.loads(raw)
                return e.code, ms, js, sh, {"class": "http-" + str(e.code)}
            except ValueError:
                return e.code, ms, None, sh, {
                    "class": "http-" + str(e.code),
                    "bodyBytes": len(raw), "bodySha256": hashlib.sha256(raw).hexdigest()[:16]}
        except Exception:
            return e.code, ms, None, sh, {"class": "http-" + str(e.code)}
        finally:
            e.close()
    except Exception as e:  # URLError/timeout/socket — 대상 미도달
        ms = int((time.monotonic() - t0) * 1000)
        return None, ms, None, {}, {"class": "transport-failure"}


def even_headers(token: str | None) -> dict:
    h = {"User-Agent": EVEN_UA,
         "x-openclaw-agent-id": EVEN_AGENT_ID,
         "Content-Type": "application/json",
         "Accept": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    return h


def post_even(base: str, query: str, token: str | None, timeout: float):
    """Even 'Add agent' 정확한 모양: model/messages 만, stream 키 없음."""
    base = validate_base(base)
    body = {"model": EVEN_MODEL,
            "messages": [{"role": "user", "content": query}]}
    return _http_post(base + EVEN_PATH, even_headers(token), body, timeout, allowed_origin=base)


def post_display(base: str, message: str, timeout: float):
    """Meta Display 일반 JSON 본문 (display-core.js submit 과 동일한 wire 모양)."""
    base = validate_base(base)
    rid = str(uuid.uuid4())
    headers = {"Content-Type": "application/json",
               "Idempotency-Key": rid,
               "X-Request-Id": rid,
               "X-Budget-Ms": "80000"}
    body = {"message": message, "sessionId": None, "inputType": "text"}
    return _http_post(base + EVEN_PATH, headers, body, timeout, allowed_origin=base)


def even_content(js: dict | None) -> tuple[str | None, str | None]:
    """chat.completion 에서 (choices[0].message.content, finish_reason)."""
    if not isinstance(js, dict):
        return None, None
    try:
        ch = js["choices"][0]
        return ch["message"]["content"], ch.get("finish_reason")
    except Exception:
        return None, None


def display_content(js: dict | None) -> tuple[str | None, str | None]:
    """sync DTO 에서 (content, modelUsed)."""
    if not isinstance(js, dict):
        return None, None
    content = js.get("content") or js.get("answer") or js.get("text")
    return (content if isinstance(content, str) else None,
            js.get("modelUsed") if isinstance(js.get("modelUsed"), str) else None)


def analyze(text: str | None) -> dict:
    """안경 출력 규격 분석: 길이·줄수·URL 유무·[n] 마커."""
    if not isinstance(text, str):
        return {"contentLen": 0, "lineCount": 0, "urlInText": False,
                "citationMarkers": 0, "contentPreview": None, "contentSha256": None}
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return {"contentLen": len(text),
            "lineCount": len(lines),
            "urlInText": bool(_URL_RE.search(text)),
            "citationMarkers": len(_CITE_RE.findall(text)),
            "contentPreview": None,
            "contentSha256": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]}


def detect_fallback(js: dict | None, finish_reason: str | None,
                    model_used: str | None,
                    resp_headers: dict | None = None) -> tuple[bool, str | None]:
    """fallback 신호 탐지 — 서버가 노출하는 구조화 필드/헤더만 읽는다."""
    if isinstance(resp_headers, dict):
        for h in ("x-g2-fallback", "x-awx-fallback", "x-fallback"):
            v = resp_headers.get(h)
            if isinstance(v, str) and v:
                return True, "header:" + h
    if isinstance(js, dict):
        if js.get("fallback") is True:
            return True, "field:fallback"
        fr = js.get("fallbackReason")
        if isinstance(fr, str) and fr:
            return True, "field:fallbackReason"
        meta = js.get("metadata") or js.get("meta")
        if isinstance(meta, dict):
            if meta.get("fallback") is True or meta.get("fallbackUsed") is True:
                return True, "field:metadata"
            mfr = meta.get("fallbackReason")
            if isinstance(mfr, str) and mfr:
                return True, "field:metadata:fallbackReason"
    if isinstance(model_used, str) and "fallback" in model_used.lower():
        return True, "modelUsed:fallback"
    if isinstance(finish_reason, str) and finish_reason not in ("stop", "end_turn"):
        return True, "finish_reason:non-stop"
    return False, None


def classify_http(status: int | None, js: dict | None) -> str:
    """non-200 응답의 분류 코드 — 재시도 판단용."""
    if status is None:
        return "transport"
    table = {200: "ok", 400: "bad_request", 401: "auth_required",
             403: "forbidden_or_csrf", 404: "route_missing",
             405: "method_not_allowed", 408: "client_timeout",
             409: "conflict", 415: "unsupported_media",
             429: "rate_limited", 500: "server_error",
             502: "upstream_unavailable", 503: "service_unavailable",
             504: "gateway_timeout"}
    base = table.get(status, "http_" + str(status))
    return base


def load_queries(spec: str) -> list[dict]:
    """--queries 인자: JSON 파일 경로 또는 인라인 JSON. 항목은 문자열 또는
    {query|q|content|message, name?} 객체. 반환 [{name, query}]."""
    text = spec
    if os.path.isfile(spec):
        with open(spec, "r", encoding="utf-8-sig") as f:
            text = f.read()
    data = json.loads(text)
    if isinstance(data, dict):
        data = data.get("queries", [])
    if not isinstance(data, list):
        raise ValueError("queries must be a JSON array or {queries:[...]}")
    out = []
    for i, item in enumerate(data):
        if isinstance(item, str):
            q = item
            name = "q%d" % (i + 1)
        elif isinstance(item, dict):
            q = item.get("query") or item.get("q") or item.get("content") or item.get("message")
            name = item.get("name") or ("q%d" % (i + 1))
        else:
            raise ValueError("query item %d is not a string/object" % i)
        if not isinstance(q, str) or not q.strip():
            raise ValueError("query item %d has empty query" % i)
        out.append({"name": str(name)[:40], "query": q})
    return out


class _Budget:
    def __init__(self, max_calls: int):
        self.max_calls = max_calls
        self.used = 0

    def allow(self) -> bool:
        if self.used >= self.max_calls:
            return False
        self.used += 1
        return True


def _call_row(scenario: str, query: str, idx: int, path: str, shape: str,
              result, budget_ok: bool) -> dict:
    query_info = _text_info(query)
    row = {"type": "call", "scenario": scenario if scenario in
           ("query", "authed_shape", "unauth_shape", "meta_baseline") else "other",
           "idx": idx, "queryLen": query_info["len"], "querySha256": query_info["sha256"],
           "path": EVEN_PATH, "shape": "even" if shape == "even" else "display", "ts": _now_kst()}
    if not budget_ok:
        row.update({"skipped": "max-calls", "http": None, "ms": 0})
        return row
    status, ms, js, sh, err = result
    row["http"] = status
    row["ms"] = ms
    if sh:
        row["respHeaders"] = {name: _text_info(sh[name]) for name in _SAFE_HEADERS if name in sh}
    if err:
        reason = err.get("class")
        row["error"] = reason if reason in (
            "non-json-body", "redirect-refused", "invalid-request-origin", "transport-failure"
        ) else classify_http(status, None)
        row["errorDetailInfo"] = _text_info(err.get("detail"))
    if shape == "even":
        content, finish = even_content(js)
        model_used = js.get("model") if isinstance(js, dict) else None
    else:
        content, model_used = display_content(js)
        finish = None
    row["finishReason"] = finish if isinstance(finish, str) and finish in (
        "stop", "end_turn", "length", "content_filter", "tool_calls", "function_call"
    ) else ("other" if finish is not None else None)
    row["modelUsedInfo"] = _text_info(model_used)
    row["classified"] = classify_http(status, js)
    row.update(analyze(content))
    fb, fr = detect_fallback(js, finish, model_used, sh)
    row["fallback"] = fb
    if fr:
        row["fallbackReason"] = fr
    return row


def run_scenario(base: str, token: str | None, queries: list[dict] | None,
                 max_calls: int, timeout: float, out_dir: str,
                 tag: str, skip_meta: bool = False,
                 strict: bool = False) -> dict:
    """실행 + jsonl 기록. 반환 {rows, summary, outPath, callsUsed}."""
    base = validate_base(base)
    budget = _Budget(max_calls)
    rows: list[dict] = []
    authed = bool(token)
    stop_status = None

    def call(scenario, query, idx, shape):
        nonlocal stop_status
        denied = shape == "even" and stop_status is not None
        allowed = not denied and budget.allow()
        if shape == "even":
            res = post_even(base, query, token if authed else None, timeout) if allowed else None
        else:
            res = post_display(base, query, timeout) if allowed else None
        row = _call_row(scenario, query, idx, EVEN_PATH, shape, res, allowed)
        if denied:
            row["skipped"] = "credential-rejected-no-retry"
        if allowed and authed and shape == "even" and res[0] in (401, 403, 429):
            stop_status = res[0]
        rows.append(row)
        return row

    # 1) shape check — 토큰 없으면 무인증(분류된 non-200 기대), 있으면 인증 200 기대
    shape_q = "ping: 한 줄로만 답해 주세요."
    call("authed_shape" if authed else "unauth_shape", shape_q, 0, "even")

    # 2) queries
    for i, item in enumerate(queries or []):
        call("query", item["query"], i, "even")

    # 3) Meta baseline — display 일반 JSON 본문
    if not skip_meta:
        for i, msg in enumerate(META_BASELINE):
            call("meta_baseline", msg, i, "display")

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_name = "scenario-%s-%s-%s.jsonl" % (ts, _text_info(tag)["sha256"], uuid.uuid4().hex[:8])
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, out_name)
    fp = token_fingerprint(token)

    violations = []
    if stop_status is not None:
        violations.append("credential-rejected-no-retry")
    for r in rows:
        if r.get("skipped"):
            continue
        if r["scenario"] == "unauth_shape" and r.get("http") == 200:
            violations.append("unauth_shape returned 200 (expected classified non-200)")
        if r["scenario"] == "authed_shape" and r.get("http") is not None and r["http"] != 200:
            violations.append("authed_shape http=%s" % r["http"])
        if r["scenario"] == "query" and r.get("urlInText"):
            violations.append("query idx=%s urlInText=true" % r["idx"])

    summary = {"type": "summary", "schemaVersion": "awx.g2-agent-scenario.v1",
               "baseInfo": _text_info(base), "tagInfo": _text_info(tag), "ts": _now_kst(),
               "tokenPresent": authed, "tokenFingerprint": fp,
               "maxCalls": max_calls, "callsUsed": budget.used,
               "rowCount": len(rows),
               "skipped": sum(1 for r in rows if r.get("skipped")),
               "violations": violations,
               "strictOk": not violations,
               "g2StopReason": "credential-rejected-no-retry" if stop_status is not None else None,
               "g2StopStatus": stop_status}
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
        f.write(json.dumps(summary, ensure_ascii=False) + "\n")
    return {"rows": rows, "summary": summary, "outPath": out_path,
            "callsUsed": budget.used}


# ---------------- selftest ----------------

_STUB_TOKEN = "awxe_" + "T" * 48  # 테스트 전용 더미(실토큰 아님)


class _StubHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # 조용히
        pass

    def _send(self, code: int, obj: dict, headers: dict | None = None):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        if self.path != EVEN_PATH:
            return self._send(404, {"error": "no route"})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
        except Exception:
            return self._send(400, {"error": "bad json"})
        if "messages" in body:  # Even 모양
            auth = self.headers.get("Authorization", "")
            if not auth.startswith("Bearer "):
                return self._send(401, {"error": "unauthorized",
                                        "reasonCode": "auth_required"})
            q = ""
            try:
                q = body["messages"][0]["content"]
            except Exception:
                pass
            if "urlcase" in q:
                content = "자료는 https://example.com/doc 에 있습니다."
            elif "fallbackcase" in q:
                content = "근거 부족으로 기본 답변입니다."
                return self._send(200, self._completion(content, "stop"),
                                  {"x-g2-fallback": "evidence-timeout"})
            else:
                content = "짧은 답변입니다.\n두 번째 줄."
            return self._send(200, self._completion(content, "stop"))
        if "message" in body:  # display 모양
            return self._send(200, {"content": "기준 답변입니다.",
                                    "modelUsed": "local:social",
                                    "sessionId": 42})
        return self._send(400, {"error": "unknown shape"})

    @staticmethod
    def _completion(content: str, finish: str) -> dict:
        return {"id": "chatcmpl_stub", "object": "chat.completion",
                "created": 1700000000, "model": "stub-model",
                "choices": [{"index": 0, "finish_reason": finish,
                             "message": {"role": "assistant", "content": content}}]}


def _security_selftest(check, out_dir: str):
    """Offline boundary checks: no credential reads, DNS, sockets or provider calls."""
    import contextlib
    import io
    from email.message import Message
    from pathlib import Path
    from unittest.mock import patch

    invalid = ("file:///local", "http://remote.invalid", "https://user:pass@host.invalid",
               "https://host.invalid?secret=value", "https://host.invalid#part",
               "https://host.invalid/path", "https://host.invalid:bad", "https://host.invalid:",
               "https://host.invalid\n", "http://127.0.0.1.evil.invalid", "//host.invalid")
    with patch(__name__ + "._http_post") as post:
        for base in invalid:
            try:
                post_even(base, "synthetic", _STUB_TOKEN, 1)
                rejected = False
            except ValueError:
                rejected = True
            check("invalid origin rejected before transport", rejected and post.call_count == 0)
    for base in ("https://origin.invalid", "http://localhost:1234", "http://127.0.0.2:1234", "http://[::1]:1234"):
        check("allowed origin", bool(validate_base(base)))
    check("canonical default port", validate_base("HTTPS://ORIGIN.invalid:443/") == "https://origin.invalid")
    for url, origin in (("https://other.invalid" + EVEN_PATH, "https://origin.invalid"),
                        ("https://origin.invalid:444" + EVEN_PATH, "https://origin.invalid"),
                        ("https://origin.invalid" + EVEN_PATH, None)):
        result = _http_post(url, even_headers(_STUB_TOKEN), {}, 1, allowed_origin=origin)
        check("Authorization origin mismatch refused", result[4]["class"] == "invalid-request-origin")

    # Exercise urllib's complete opener/error path using synthetic responses, not just the handler method.
    for code in (301, 302, 303, 307, 308):
        for location in ("/other", "//other.invalid/capture", "https://origin.invalid:444/capture", "http://other.invalid/"):
            calls = []
            def fake_open(handler, req):
                calls.append(1)
                headers = Message()
                headers["Location"] = location
                reply = urllib.response.addinfourl(io.BytesIO(b"{}"), headers, req.full_url, code)
                reply.msg = "Synthetic redirect"
                return reply
            with patch.object(urllib.request.HTTPSHandler, "https_open", fake_open), \
                    patch.object(urllib.request.HTTPHandler, "http_open", fake_open):
                result = post_even("https://origin.invalid", "synthetic", _STUB_TOKEN, 1)
            check("redirect refused without second send", len(calls) == 1
                  and result[0] == code and result[4]["class"] == "redirect-refused")

    success = (200, 1, _StubHandler._completion("정상 합성 자료", "stop"), {}, {})
    for code in (401, 403, 429):
        failure = (code, 1, {"error": _STUB_TOKEN}, {}, {"class": "synthetic"})
        for prefix in ([], [success]):
            with patch(__name__ + ".post_even", side_effect=prefix + [failure]) as post:
                result = run_scenario("https://origin.invalid", _STUB_TOKEN,
                                      [{"query": "one"}, {"query": "two"}], 9, 1,
                                      out_dir, "security-denial", skip_meta=True)
            check("denial latches for credential", post.call_count == len(prefix) + 1
                  and result["summary"]["g2StopReason"] == "credential-rejected-no-retry"
                  and result["summary"]["strictOk"] is False)
    _sink_selftest(check, out_dir, patch, contextlib, io, Path)


def _sink_selftest(check, out_dir, patch, contextlib, io, path_type):
    """Verify persisted rows, summary, both stdout formats and errors with reflected synthetic data."""
    secret_url = "https://synthetic-user:synthetic-password@origin.invalid/path?synthetic-query=private"
    marker = _STUB_TOKEN + " " + secret_url
    completion = _StubHandler._completion(marker, marker)
    completion.update(model=marker, fallbackReason=marker, reasonCode=marker)
    reflected = (200, 1, completion, {name: marker for name in _SAFE_HEADERS},
                 {"class": marker, "detail": marker})
    row = _call_row("query", marker, 0, EVEN_PATH, "even", reflected, True)
    blob = json.dumps(row)
    check("all reflected row fields are hash-only", all(value not in blob for value in
          (_STUB_TOKEN, secret_url, "synthetic-password", "synthetic-query")))
    check("generic domain detector", analyze("example.pizza example.xn--p1ai")["urlInText"])
    check("raw content preview disabled", analyze(marker)["contentPreview"] is None)
    for json_output in (False, True):
        capture, errors = io.StringIO(), io.StringIO()
        args = ["--base", "https://origin.invalid", "--queries", json.dumps([marker]),
                "--tag", marker, "--max-calls", "1", "--skip-meta", "--out-dir", out_dir]
        if json_output:
            args.append("--json")
        with patch(__name__ + ".post_even", return_value=reflected), \
                patch.object(os.environ, "get", return_value=_STUB_TOKEN), \
                contextlib.redirect_stdout(capture), contextlib.redirect_stderr(errors):
            exit_code = main(args)
        saved = "".join(p.read_text(encoding="utf-8") for p in path_type(out_dir).glob("*.jsonl"))
        output = capture.getvalue() + errors.getvalue() + saved
        check("JSONL/stdout sinks contain no reflected private values", exit_code == 0
              and all(value not in output for value in (_STUB_TOKEN, secret_url, "synthetic-password", "synthetic-query")))
    for args in (["--base", "https://" + _STUB_TOKEN + ".invalid"],
                 ["--queries", marker], ["--max-calls", marker]):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            try:
                exit_code = main(args)
            except SystemExit as exc:
                exit_code = exc.code
        check("stderr rejects input without echo", exit_code == 2 and _STUB_TOKEN not in errors.getvalue()
              and secret_url not in errors.getvalue())


def selftest(out_dir: str, timeout: float) -> int:
    """Exercise local synthetic HTTP shapes and offline security boundaries."""
    fails = []

    def check(name, cond, detail=""):
        fails.append(None) if not cond else None
        print("  %s %s %s" % ("PASS" if cond else "FAIL", name, detail))
        if not cond:
            fails[-1] = name

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
    port = srv.server_address[1]
    check("stub port != 18180", port != 18180, "port=%d" % port)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = "http://127.0.0.1:%d" % port
    try:
        check("fingerprint len/shape",
              token_fingerprint(_STUB_TOKEN) == hashlib.sha256(
                  _STUB_TOKEN.encode()).hexdigest()[:8])
        check("no token -> None fp", token_fingerprint(None) is None)

        # (a) 토큰 없음: unauth + meta baseline
        res = run_scenario(base, None, None, max_calls=12, timeout=timeout,
                           out_dir=out_dir, tag="selftest-unauth", strict=True)
        s = res["summary"]
        r_un = res["rows"][0]
        check("unauth http=401 classified auth_required",
              r_un.get("http") == 401 and "auth_required" in r_un.get("classified", ""),
              str(r_un.get("classified")))
        metas = [r for r in res["rows"] if r["scenario"] == "meta_baseline"]
        check("meta baseline 2 calls 200 + modelUsed",
              len(metas) == 2 and all(r.get("http") == 200 for r in metas)
               and all(r.get("modelUsedInfo") == _text_info("local:social") for r in metas))
        check("unauth run callsUsed=3", s["callsUsed"] == 3, str(s["callsUsed"]))
        check("no violations on expected unauth", s["strictOk"] is True)

        # (b) 토큰 있음 + queries: clean/url/fallback/max-calls
        qs = load_queries(json.dumps(
            ["clean answer please",
             "urlcase please",
             "fallbackcase please",
             "fourth query"]))
        res2 = run_scenario(base, _STUB_TOKEN, qs, max_calls=4, timeout=timeout,
                            out_dir=out_dir, tag="selftest-token", strict=False)
        rows2 = res2["rows"]
        qrows = [r for r in rows2 if r["scenario"] == "query"]
        check("authed shape 200", rows2[0].get("http") == 200)
        check("clean query urlInText=false",
              qrows[0].get("urlInText") is False and qrows[0].get("contentLen", 0) > 0)
        check("urlcase query urlInText=true detected",
              qrows[1].get("urlInText") is True)
        check("max-calls cap: 4th skipped, no meta",
              res2["callsUsed"] == 4 and qrows[3].get("skipped") == "max-calls")
        check("fallbackcase header flag detected",
              qrows[2].get("fallback") is True
              and "x-g2-fallback" in str(qrows[2].get("fallbackReason")))
        check("fingerprint recorded, token hidden",
              res2["summary"]["tokenFingerprint"] == token_fingerprint(_STUB_TOKEN))
        with open(res2["outPath"], "rb") as f:
            blob = f.read()
        check("token bytes absent from jsonl", _STUB_TOKEN.encode() not in blob)
        # fallback 헤더 경로는 max-calls 에 밀려 실행 안 됨 — detect 단위검증으로 보강
        fb, fr = detect_fallback({"metadata": {"fallbackUsed": True}}, "stop", None)
        check("detect_fallback metadata.fallbackUsed", fb is True and "metadata" in (fr or ""))
        fb2, _ = detect_fallback(None, None, "qwen3:8b:fallback:local-lite")
        check("detect_fallback modelUsed contains fallback", fb2 is True)

        # (c) --strict 위반 전파
        res3 = run_scenario(base, _STUB_TOKEN, load_queries('["urlcase"]'),
                            max_calls=12, timeout=timeout, out_dir=out_dir,
                            tag="selftest-strict", strict=True)
        check("strict flags urlInText violation",
              res3["summary"]["strictOk"] is False and res3["summary"]["violations"])
    finally:
        srv.shutdown()
        srv.server_close()

    _security_selftest(check, out_dir)
    n_fail = len([f for f in fails if f])
    print("SELFTEST %s (%d checks failed)" % ("FAIL" if n_fail else "PASS", n_fail))
    return 1 if n_fail else 0


class _SafeArgumentParser(argparse.ArgumentParser):
    """Do not echo malformed argv values or filenames into stderr."""
    def error(self, message):
        self.exit(2, "invalid-arguments\n")


def main(argv=None) -> int:
    """Run the bounded scenario; stdout/stderr contain no request or response text."""
    ap = _SafeArgumentParser(
        description="G2 Even-agent scenario runner (stdlib only; token via env %s)" % TOKEN_ENV)
    ap.add_argument("--base", default=DEFAULT_BASE,
                    help="대상 베이스 URL (기본 %s)" % DEFAULT_BASE)
    ap.add_argument("--queries", default=None,
                    help="JSON 파일 경로 또는 인라인 JSON 배열(문자열 또는 {query,name} 객체)")
    ap.add_argument("--max-calls", type=int, default=DEFAULT_MAX_CALLS,
                    help="라이브 HTTP 호출 총량 하드 캡 (기본 %d)" % DEFAULT_MAX_CALLS)
    ap.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                    help="호출당 타임아웃 초 (기본 %.0f)" % DEFAULT_TIMEOUT)
    ap.add_argument("--out-dir", default=DEFAULT_OUT_DIR,
                    help="jsonl 출력 폴더 (기본 이 레인 OWN 폴더)")
    ap.add_argument("--tag", default="run", help="출력 파일/요약 태그")
    ap.add_argument("--skip-meta", action="store_true",
                    help="Meta baseline 2콜 생략")
    ap.add_argument("--strict", action="store_true",
                    help="규격 위반(urlInText/예상 외 상태) 시 exit 1")
    ap.add_argument("--selftest", action="store_true",
                    help="로컬 스텁 서버로 전 경로 검증 (18180 사용 안 함)")
    ap.add_argument("--json", action="store_true", help="요약 JSON만 stdout")
    a = ap.parse_args(argv)
    if a.max_calls < 1:
        ap.error("--max-calls must be >= 1")

    if a.selftest:
        try:
            return selftest(a.out_dir, min(a.timeout, 10.0))
        except Exception:
            print("selftest-execution-failed", file=sys.stderr)
            return 1

    try:
        base = validate_base(a.base)
    except ValueError:
        print("invalid-base-origin", file=sys.stderr)
        return 2
    queries = None
    if a.queries:
        try:
            queries = load_queries(a.queries)
        except (ValueError, OSError):
            print("queries-parse-error", file=sys.stderr)
            return 2

    token = os.environ.get(TOKEN_ENV) or None
    try:
        res = run_scenario(base, token, queries, a.max_calls, a.timeout,
                           a.out_dir, a.tag, a.skip_meta, a.strict)
    except Exception:
        # File/network errors may contain paths, URLs or response text; never print them.
        print("scenario-execution-failed", file=sys.stderr)
        return 2
    s = res["summary"]
    if a.json:
        print(json.dumps(s, ensure_ascii=False))
    else:
        fp = s["tokenFingerprint"] or "-"
        print("g2_agent_scenario baseSha=%s tokenFp=%s calls=%d/%d"
              % (s["baseInfo"]["sha256"], fp, s["callsUsed"], s["maxCalls"]))
        for r in res["rows"]:
            if r.get("skipped"):
                print("  SKIP   %-14s querySha=%s (%s)" % (r["scenario"], r["querySha256"], r["skipped"]))
                continue
            flags = []
            if r.get("urlInText"):
                flags.append("URL!")
            if r.get("fallback"):
                flags.append("FB:" + (r.get("fallbackReason") or "?"))
            print("  http=%-4s %-14s %5dms len=%-5d lines=%-2d %-28s %s"
                  % (str(r.get("http")), r["scenario"], r.get("ms", 0),
                     r.get("contentLen", 0), r.get("lineCount", 0),
                     str(r.get("classified"))[:28], " ".join(flags)))
        if s["violations"]:
            print("violations: " + "; ".join(s["violations"]))
    return 1 if (a.strict and not s["strictOk"]) else 0


if __name__ == "__main__":
    sys.exit(main())
