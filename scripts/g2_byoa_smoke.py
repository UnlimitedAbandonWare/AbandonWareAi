#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""g2_byoa_smoke.py — Even Realities G2 BYOA 에이전트 엔드포인트 실측 진단.

SSOT: docs/kb/2026-11-09-even-g2-byoa-agent-url-spec.md
표준 라이브러리만 사용. 비밀값/토큰을 출력하지 않는다.

검사:
  meta          GET  /api/public/g2/even-agent-connection  (endpointPath 규격)
  completions   POST /v1/chat/completions                  (OpenAI 호환 응답)
  rtt           위 POST 왕복 시간이 20초 하드 윈도우 이내인지
  root_fallback POST /                                     (루트 POST 폴백)
  route_probe   GET  /v1/chat/completions                  (405=매핑존재, 404=미구현) 정보성

판정: PASS / FAIL / NOT_RUN / INFO
종료코드: 0 = 진단기 자체 정상 실행, 1 = --strict에서 FAIL 존재, 2 = 인자 오류
"""
import argparse
import json
import ssl
import sys
import time
import urllib.error
import urllib.request

EVEN_UA = "Dart/3.8 (dart:io)"
EXPECTED_PATH = "/v1/chat/completions"
HARD_WINDOW_SEC = 20.0  # Even 앱 25~30s 컷오프 대비 서버 목표 <=20s


def _ctx(insecure):
    if insecure:
        return ssl.create_default_context()._replace(
            check_hostname=False, verify_mode=ssl.CERT_NONE)
    return None


def http_json(method, url, headers, body=None, timeout=HARD_WINDOW_SEC, ctx=None):
    """한 번의 HTTP 호출. (status, elapsed_ms, parsed_json_or_None, raw_head, err) 반환."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    for k, v in headers.items():
        req.add_header(k, v)
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            raw = r.read(65536)
            ms = int((time.monotonic() - t0) * 1000)
            try:
                return r.status, ms, json.loads(raw), raw[:300].decode("utf-8", "replace"), None
            except ValueError:
                return r.status, ms, None, raw[:300].decode("utf-8", "replace"), "non-json-body"
    except urllib.error.HTTPError as e:
        ms = int((time.monotonic() - t0) * 1000)
        try:
            raw = e.read(2048)
            head = raw[:300].decode("utf-8", "replace")
        except Exception:
            head = ""
        return e.code, ms, None, head, "http-error"
    except Exception as e:  # URLError/timeout/socket — 대상 미도달
        ms = int((time.monotonic() - t0) * 1000)
        return None, ms, None, "", f"transport:{type(e).__name__}"


def run_checks(base, token, insecure):
    base = base.rstrip("/")
    ctx = _ctx(insecure)
    bearer = token or "demo1-g2-smoke-probe"  # 비밀 아님 — 규격상 Bearer 헤더 존재 여부만 시험
    results = []

    # 1) 메타데이터 규격
    st, ms, js, head, err = http_json(
        "GET", base + "/api/public/g2/even-agent-connection",
        {"User-Agent": EVEN_UA}, ctx=ctx)
    if st is None:
        results.append(dict(check="meta", verdict="NOT_RUN", http=None, rttMs=ms,
                            detail=f"unreachable {err}"))
        meta_ok = False
    else:
        ep = (js or {}).get("endpointPath")
        ok = st == 200 and ep == EXPECTED_PATH
        results.append(dict(check="meta", verdict="PASS" if ok else "FAIL",
                            http=st, rttMs=ms,
                            detail=f"endpointPath={ep!r} expected={EXPECTED_PATH!r}"))
        meta_ok = True

    body = {"model": "demo1",
            "messages": [{"role": "user", "content": "ping"}],
            "stream": False}
    headers = {"User-Agent": EVEN_UA, "Content-Type": "application/json",
               "Authorization": "Bearer " + bearer}

    # 2) OpenAI 호환 POST
    st2, ms2, js2, head2, err2 = http_json(
        "POST", base + EXPECTED_PATH, headers, body, ctx=ctx)
    if st2 is None:
        v2, d2 = ("NOT_RUN" if not meta_ok else "FAIL"), f"transport {err2}"
    else:
        content = None
        try:
            content = js2["choices"][0]["message"]["content"]
        except Exception:
            pass
        ok2 = st2 == 200 and isinstance(content, str) and bool(content.strip())
        cls = ""
        if st2 in (401, 403):
            cls = " (auth/csrf-blocked or route unimplemented)"
        elif st2 == 404:
            cls = " (route missing)"
        v2 = "PASS" if ok2 else "FAIL"
        snippet = (content[:80] + "...") if ok2 and len(content) > 80 else (content or head2[:120])
        d2 = f"choices[0].message.content={'present' if ok2 else 'absent'} body={snippet!r}{cls}"
    results.append(dict(check="completions", verdict=v2, http=st2, rttMs=ms2, detail=d2))

    # 3) 왕복 지연 — POST 실측값 기준
    if st2 is None:
        results.append(dict(check="rtt", verdict="NOT_RUN", http=None, rttMs=ms2,
                            detail="no transport measurement"))
    else:
        ok3 = ms2 <= int(HARD_WINDOW_SEC * 1000)
        results.append(dict(check="rtt", verdict="PASS" if ok3 else "FAIL",
                            http=st2, rttMs=ms2,
                            detail=f"{ms2}ms vs hard-window {int(HARD_WINDOW_SEC*1000)}ms"))

    # 4) 루트 POST 폴백
    st4, ms4, js4, head4, err4 = http_json("POST", base + "/", headers, body, ctx=ctx)
    if st4 is None:
        v4, d4 = ("NOT_RUN" if not meta_ok else "FAIL"), f"transport {err4}"
    else:
        ok4 = st4 == 200 and isinstance(js4, dict) and js4.get("choices")
        v4 = "PASS" if ok4 else "FAIL"
        d4 = f"root POST http={st4} choices={'present' if ok4 else 'absent'}"
    results.append(dict(check="root_fallback", verdict=v4, http=st4, rttMs=ms4, detail=d4))

    # 5) GET 프루브 — 405면 핸들러 존재(POST만 거부), 404면 라우트 자체 없음. 정보성.
    st5, ms5, _j5, _h5, _e5 = http_json(
        "GET", base + EXPECTED_PATH, {"User-Agent": EVEN_UA}, ctx=ctx)
    hint = {405: "handler-mapped (POST rejected upstream)",
            404: "route not implemented",
            401: "handler exists, auth required",
            403: "security-filter rejection"}.get(st5, "unclassified")
    results.append(dict(check="route_probe", verdict="INFO", http=st5, rttMs=ms5,
                        detail=f"GET {EXPECTED_PATH} -> {st5} {hint}"))

    fails = [r for r in results if r["verdict"] == "FAIL"]
    notrun = [r for r in results if r["verdict"] == "NOT_RUN"]
    overall = "PASS" if not fails and not notrun else ("NOT_RUN" if notrun and not fails else "FAIL")
    return dict(tool="g2_byoa_smoke", baseUrl=base,
                hardWindowMs=int(HARD_WINDOW_SEC * 1000),
                userAgent=EVEN_UA, authHeaderSent=True,
                overall=overall, checks=results)


def main(argv=None):
    ap = argparse.ArgumentParser(description="G2 BYOA endpoint smoke diagnostics")
    ap.add_argument("--base-url", default="http://127.0.0.1:18180",
                    help="대상 베이스 URL (기본 http://127.0.0.1:18180)")
    ap.add_argument("--token", default=None,
                    help="Bearer 토큰 (미지정 시 규격 점검용 플레이스홀더 전송, 값은 출력되지 않음)")
    ap.add_argument("--json", action="store_true", help="JSON 결과를 stdout으로 출력")
    ap.add_argument("--out", default=None, help="JSON 결과를 파일로 저장할 경로")
    ap.add_argument("--insecure", action="store_true", help="TLS 검증 생략 (로컬 진단 전용)")
    ap.add_argument("--strict", action="store_true", help="FAIL/NOT_RUN 존재 시 exit 1")
    a = ap.parse_args(argv)

    rep = run_checks(a.base_url, a.token, a.insecure)
    if a.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(f"g2_byoa_smoke base={rep['baseUrl']} overall={rep['overall']}")
        for c in rep["checks"]:
            print(f"  {c['verdict']:7s} {c['check']:13s} http={c['http']} "
                  f"rtt={c['rttMs']}ms :: {c['detail']}")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(json.dumps(rep, ensure_ascii=False, indent=2) + "\n")
    return 1 if (a.strict and rep["overall"] != "PASS") else 0


if __name__ == "__main__":
    sys.exit(main())
