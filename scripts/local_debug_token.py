#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""로컬 디버그 토큰 자동 주입 헬퍼 (demo-1 fixloop C5).

127.0.0.1/localhost 전용 HTTP 호출에 관리자 토큰을 자동으로 `X-Admin-Token`
헤더로 주입한다. 서버 측 가드: main/java/.../AdminTokenGuardInterceptor.java
(X-Admin-Token / X-Owner-Token / aw-admin-token 쿠키).

토큰 해석 순서는 scripts/meta_display_db_export.py:678-693 과 동일:
  --token 인자 > env DOMAIN_ALLOWLIST_ADMIN_TOKEN > AWX_ADMIN_TOKEN >
  LLM_OWNER_TOKEN > var/dev-admin-token.txt (첫 줄).

절대 토큰 값을 출력하지 않는다: 보고는 sha256[:12]+길이+출처만.
토큰 값이 응답 본문에 다시 나타나면 <redacted> 로 치환 후 출력.

종료 코드: 0 ok / 2 usage / 3 token 없음(--require-token) / 4 http 오류 /
5 연결 불가 / 6 비-localhost 거부 / 7 selftest 실패.
"""
from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEV_TOKEN_FILE = ROOT / "var" / "dev-admin-token.txt"
TOKEN_ENV_ORDER = ("DOMAIN_ALLOWLIST_ADMIN_TOKEN", "AWX_ADMIN_TOKEN", "LLM_OWNER_TOKEN")
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
SENSITIVE_HEADERS = {"x-admin-token", "x-owner-token", "authorization",
                     "cookie", "set-cookie", "proxy-authorization"}
DEFAULT_TTL_SEC = 12 * 3600  # status/ensure --rotate-if-stale 의 권고 신선도 창
MAX_BODY_PRINT = 8000

EXIT_USAGE = 2
EXIT_NO_TOKEN = 3
EXIT_HTTP = 4
EXIT_UNREACHABLE = 5
EXIT_NON_LOCAL = 6
EXIT_SELFTEST = 7


def emit(payload: dict, code: int = 0) -> int:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return code


def sha12(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def redact(text: str, *secrets_: str | None) -> str:
    """토큰 값이 본문에 재등장하면 마스킹한다 (에코 엔드포인트 대비)."""
    out = text
    for s in secrets_:
        if s:
            out = out.replace(s, "<redacted>")
    return out


def token_file(args) -> Path:
    p = getattr(args, "token_path", None) or os.environ.get("AWX_DEBUG_TOKEN_FILE", "")
    return Path(p) if p else DEV_TOKEN_FILE


def read_token_file(path: Path) -> str | None:
    try:
        first = path.read_text(encoding="utf-8").splitlines()[0].strip()
        return first or None
    except (OSError, IndexError):
        return None


def resolve_token(args) -> tuple[str | None, str | None]:
    tok = getattr(args, "token", None) or ""
    if tok.strip():
        return tok.strip(), "arg"
    for env in TOKEN_ENV_ORDER:
        v = os.environ.get(env, "").strip()
        if v:
            return v, f"env:{env}"
    path = token_file(args)
    v = read_token_file(path)
    if v:
        try:
            src = str(path.relative_to(ROOT))
        except ValueError:
            src = str(path)
        return v, src
    return None, None


def file_report(path: Path, ttl_sec: int) -> dict:
    rep: dict = {"path": str(path), "exists": path.is_file()}
    if path.is_file():
        st = path.stat()
        age = max(0, int(time.time() - st.st_mtime))
        rep.update({
            "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
            "ageSec": age,
            "freshWithinSec": ttl_sec,
            "fresh": age <= ttl_sec,
        })
    return rep


def describe_token(token: str | None, source: str | None) -> dict:
    if not token:
        return {"present": False}
    return {"present": True, "source": source,
            "sha256_12": sha12(token), "len": len(token)}


def check_local_url(url: str) -> tuple[bool, str]:
    """호스트 문자열만 검사한다. 비-localhost 는 DNS 조회도 하지 않고 거부."""
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError as e:
        return False, f"url-parse-error:{e}"
    if u.scheme not in ("http", "https"):
        return False, f"scheme-not-allowed:{u.scheme or 'none'}"
    host = (u.hostname or "").lower()
    if host not in LOCAL_HOSTS:
        return False, f"non-localhost-host:{host or 'none'}"
    return True, host


def safe_headers(headers) -> dict:
    """응답 헤더 보고: 민감 헤더는 값 대신 길이만."""
    out = {}
    for k, v in headers.items():
        out[k] = f"<set len={len(v)}>" if k.lower() in SENSITIVE_HEADERS else v[:200]
    return out


def do_request(args) -> tuple[dict, int]:
    ok, why = check_local_url(args.url)
    if not ok:
        return {"ok": False, "error": "refused", "reason": why}, EXIT_NON_LOCAL

    token, source = resolve_token(args)
    if args.require_token and not token:
        return {"ok": False, "error": "no-token",
                "hint": "set DOMAIN_ALLOWLIST_ADMIN_TOKEN/AWX_ADMIN_TOKEN/"
                        "LLM_OWNER_TOKEN or create var/dev-admin-token.txt"}, EXIT_NO_TOKEN

    body = None
    if args.data is not None:
        body = args.data.encode("utf-8")
    req = urllib.request.Request(args.url, data=body, method=args.method.upper())
    req.add_header("Accept", "application/json, */*")
    extra_names = []
    for h in args.header or []:
        if ":" in h:
            k, v = h.split(":", 1)
            req.add_header(k.strip(), v.strip())
            extra_names.append(k.strip().lower())
    injected = bool(token) and "x-admin-token" not in extra_names and "x-owner-token" not in extra_names
    if injected:
        req.add_header("X-Admin-Token", token)
    if body is not None and "content-type" not in extra_names:
        req.add_header("Content-Type", "application/json")

    try:
        with urllib.request.urlopen(req, timeout=args.timeout) as res:
            raw = res.read().decode("utf-8", "replace")
            return {"ok": True, "httpStatus": res.status,
                    "tokenSource": source or "none", "injected": injected,
                    "responseHeaders": safe_headers(res.headers),
                    "body": redact(raw[:MAX_BODY_PRINT], token)}, 0
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:
            raw = ""
        return {"ok": False, "httpStatus": e.code,
                "tokenSource": source or "none", "injected": injected,
                "authBlocked": e.code in (401, 403),
                "responseHeaders": safe_headers(e.headers or {}),
                "body": redact(raw[:MAX_BODY_PRINT], token)}, EXIT_HTTP
    except (urllib.error.URLError, OSError) as e:
        return {"ok": False, "error": "unreachable", "reason": str(e)[:300],
                "tokenSource": source or "none", "injected": injected}, EXIT_UNREACHABLE


def cmd_status(args) -> int:
    token, source = resolve_token(args)
    return emit({
        "ok": True,
        "token": describe_token(token, source),
        "file": file_report(token_file(args), args.ttl_sec),
        "envOrder": list(TOKEN_ENV_ORDER),
        "serverHeaders": ["X-Admin-Token", "X-Owner-Token"],
        "note": "demo.auth.proto-open 이면 토큰 없이도 통과; "
                "파일 값은 서버 domain.allowlist.admin-token/llm.owner-token 과 같아야 인증됨",
    })


def cmd_ensure(args) -> int:
    path = token_file(args)
    token = read_token_file(path) if path.is_file() else None
    rotated = False
    if token and (args.rotate or (args.rotate_if_stale and
                                  not file_report(path, args.ttl_sec)["fresh"])):
        token = None
        rotated = True
    created = False
    if not token:
        token = secrets.token_urlsafe(32)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(token + "\n", encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        created = True
    return emit({
        "ok": True, "created": created, "rotated": rotated,
        "token": describe_token(token, str(path)),
        "file": file_report(path, args.ttl_sec),
        "warning": ("토큰을 바꾸면 서버 설정(domain.allowlist.admin-token 또는 "
                    "llm.owner-token/LLM_OWNER_TOKEN)과 값이 같아야 한다. "
                    "실행 중 서버는 재기동 전까지 옛 값을 기대할 수 있다."
                    if created or rotated else None),
    })


def cmd_request(args) -> int:
    payload, code = do_request(args)
    payload.setdefault("url", args.url)
    return emit(payload, code)


def cmd_selftest(args) -> int:
    """127.0.0.1 에코 서버를 띄워 헤더 주입을 검증한다. 토큰 값은 비교만."""
    token, source = resolve_token(args)
    ephemeral = False
    if not token:
        token = secrets.token_urlsafe(24)  # 파일 기록 없이 메모리에서만 사용
        source, ephemeral = "ephemeral", True
    seen: dict = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen["x-admin-token"] = self.headers.get("X-Admin-Token")
            body = b'{"ok":true,"echo":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ns = argparse.Namespace(**vars(args))
        ns.url, ns.method, ns.data, ns.header = f"http://127.0.0.1:{port}/echo", "GET", None, []
        ns.timeout, ns.require_token, ns.token = 10, True, token
        payload, code = do_request(ns)
    finally:
        srv.shutdown()
        srv.server_close()

    delivered = seen.get("x-admin-token")
    checks = {
        "requestOk": payload.get("httpStatus") == 200,
        "injectedFlag": payload.get("injected") is True,
        "headerDelivered": delivered is not None and sha12(delivered) == sha12(token),
        "noTokenLeak": token not in json.dumps(payload, ensure_ascii=False),
        "nonLocalRefused": (not check_local_url("http://example.com/")[0]
                            and not check_local_url("http://127.0.0.1.evil.example/")[0]
                            and not check_local_url("ftp://127.0.0.1/")[0]
                            and check_local_url("http://localhost:18180/x")[0]),
    }
    passed = all(checks.values())
    return emit({
        "ok": passed, "checks": checks,
        "token": describe_token(token, source), "ephemeral": ephemeral,
        "echoPort": port,
    }, 0 if passed else EXIT_SELFTEST)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="localhost 전용 디버그 토큰 자동 주입 (토큰 값 출력 금지)")
    ap.add_argument("--token-path", default="", help="토큰 파일 경로 재지정 (기본 var/dev-admin-token.txt)")
    ap.add_argument("--token", default="", help="토큰 직접 지정 (최우선; 값은 출력되지 않음)")
    ap.add_argument("--ttl-sec", type=int, default=DEFAULT_TTL_SEC,
                    help="status/ensure 의 신선도 기준(초), 기본 43200")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="토큰 해석 상태 보고(값 없음)")
    pe = sub.add_parser("ensure", help="파일 없을 때만 생성; --rotate/--rotate-if-stale 로 재발급")
    pe.add_argument("--rotate", action="store_true")
    pe.add_argument("--rotate-if-stale", action="store_true")

    pr = sub.add_parser("request", help="127.0.0.1 전용 HTTP 호출 + X-Admin-Token 주입")
    pr.add_argument("url")
    pr.add_argument("--method", default="GET")
    pr.add_argument("--data", default=None)
    pr.add_argument("--header", action="append")
    pr.add_argument("--timeout", type=float, default=15)
    pr.add_argument("--require-token", action="store_true")

    sub.add_parser("selftest", help="로컬 에코 서버로 주입/거부 로직 검증")

    args = ap.parse_args()
    return {"status": cmd_status, "ensure": cmd_ensure,
            "request": cmd_request, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
