#!/usr/bin/env python3
"""GET /api/chat/models defaultChoice 우선순위 가드 (devin uaw-13).

계약 근거 (main/java/com/example/lms/service/ChatModelCatalogService.java):
  - :127  OAuth-first 기본값: OAuth 계정 카탈로그 첫 슬러그(luna 계열)만 defaultChoice.
  - :248  OAuth 부재 시 llmrouter.* selectable 중 defaultRouteRank 최소가 기본.
  - :275  defaultRouteRank: groq=30 > gemini=20 > paid/기타=10 (낮을수록 우선).
  - :287  listRank 목록 순서: oauth|luna|terra(0) -> 기타(1) -> gemini(2) -> groq(3).
사용자 정책(2026-11-02): /chat 기본 = ChatGPT OAuth Luna/Terra -> 유료 API -> Gemini;
  groq는 기본/1순위 금지.

사용:
  python -B scripts/test_catalog_default_priority.py --base http://127.0.0.1:18180 [--save out.json]
  python -B scripts/test_catalog_default_priority.py --offline saved.json
exit: 0 PASS, 1 계약 위반 FAIL, 2 인자/입력 오류, 3 대상 도달 실패.
"""
import argparse
import json
import sys
import urllib.request
import urllib.error

OAUTH_PROVIDER = "chatgpt_oauth"
NON_DEFAULT_PROVIDERS = {"ollama", "local", "local_llm", OAUTH_PROVIDER}


def fam(choice):
    """listRank와 동일: id/provider 소문자 기준 패밀리 순위."""
    name = (str(choice.get("id", "")) + "/" + str(choice.get("provider", ""))).lower()
    if "oauth" in name or "luna" in name or "terra" in name:
        return 0
    if "groq" in name:
        return 3
    if "gemini" in name:
        return 2
    return 1


def is_groq(choice):
    name = (str(choice.get("id", "")) + "/" + str(choice.get("provider", ""))).lower()
    return "groq" in name


def default_class(choice):
    """defaultRouteRank의 클래스 랭크(라우트 순서 타이브레이크 제외)."""
    p = str(choice.get("provider", "")).lower()
    if "groq" in p:
        return 30
    if "gemini" in p:
        return 20
    return 10


def server_default_candidates(choices):
    """서버측 기본 후보: selectable llmrouter.* 이고 로컬/OAuth 제공자가 아닌 행."""
    out = []
    for c in choices:
        if not c.get("selectable"):
            continue
        if not str(c.get("id", "")).startswith("llmrouter."):
            continue
        if str(c.get("provider", "")).lower() in NON_DEFAULT_PROVIDERS:
            continue
        out.append(c)
    return out


def unwrap(payload):
    """배열 또는 {'choices'|'models'|'data':[...]} 래핑 모두 허용."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("choices", "models", "data"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return None


def run_checks(choices, source):
    defaults = [c for c in choices if c.get("defaultChoice")]
    sel_oauth = [c for c in choices if c.get("selectable") and fam(c) == 0]
    candidates = server_default_candidates(choices)
    checks = []

    # C1: groq는 절대 기본이 아니다 (하드 룰, 11-02 groq api3 기본 사고 재발 방지).
    groq_def = [c for c in defaults if is_groq(c)]
    checks.append({
        "name": "groq_never_default",
        "status": "FAIL" if groq_def else "PASS",
        "detail": "groq default: " + ",".join(c.get("id", "?") for c in groq_def) if groq_def
                  else "no groq defaultChoice",
    })

    # C2: defaultChoice는 최대 1개.
    checks.append({
        "name": "at_most_one_default",
        "status": "FAIL" if len(defaults) > 1 else "PASS",
        "detail": "defaultChoice count=%d" % len(defaults),
    })

    # C3: selectable OAuth(Luna/Terra) 계열이 있으면 기본은 그 계열이어야 한다.
    if sel_oauth:
        ok = len(defaults) == 1 and fam(defaults[0]) == 0
        checks.append({
            "name": "oauth_first_default",
            "status": "PASS" if ok else "FAIL",
            "detail": "selectable oauth rows=%d, default=%s" % (
                len(sel_oauth), defaults[0].get("id") if defaults else "none"),
        })
    elif candidates:
        # C4: OAuth 부재 -> 기본은 selectable 후보 중 최소 클래스(유료10>gemini20>groq30).
        best = min(default_class(c) for c in candidates)
        if not defaults:
            st, dt = "FAIL", "no defaultChoice though %d selectable llmrouter candidates" % len(candidates)
        elif default_class(defaults[0]) != best:
            st, dt = "FAIL", "default %s class=%d but best selectable class=%d" % (
                defaults[0].get("id"), default_class(defaults[0]), best)
        else:
            st, dt = "PASS", "default %s class=%d == best" % (defaults[0].get("id"), best)
        checks.append({"name": "paid_before_gemini_before_groq", "status": st, "detail": dt})
    else:
        checks.append({
            "name": "priority_default",
            "status": "PASS",
            "detail": "no selectable oauth/llmrouter candidates; default count=%d" % len(defaults),
        })

    # C5: 목록 순서 계약 models.order (oauth -> 기타 -> gemini -> groq, 비내림차순).
    fams = [fam(c) for c in choices]
    bad = [i for i in range(1, len(fams)) if fams[i] < fams[i - 1]]
    checks.append({
        "name": "list_order_oauth_gemini_groq",
        "status": "FAIL" if bad else "PASS",
        "detail": "non-decreasing violated at idx %s" % bad if bad else "order ok (%d rows)" % len(fams),
    })

    verdict = "FAIL" if any(c["status"] == "FAIL" for c in checks) else "PASS"
    d = defaults[0] if defaults else {}
    return {
        "schema": "awx.catalog-priority-guard.v1",
        "source": source,
        "verdict": verdict,
        "choiceCount": len(choices),
        "defaultChoice": {"id": d.get("id"), "provider": d.get("provider"),
                          "modelId": d.get("modelId"), "endpointId": d.get("endpointId")},
        "selectableOauthCount": len(sel_oauth),
        "serverDefaultCandidateCount": len(candidates),
        "checks": checks,
    }


def fetch(base, timeout):
    url = base.rstrip("/") + "/api/chat/models"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    ap = argparse.ArgumentParser(description="/api/chat/models defaultChoice 우선순위 가드")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--base", help="예: http://127.0.0.1:18180")
    g.add_argument("--offline", help="저장된 /api/chat/models JSON 파일")
    ap.add_argument("--save", help="live 모드에서 받은 JSON을 이 파일에 저장")
    ap.add_argument("--timeout", type=float, default=5.0)
    args = ap.parse_args()

    if args.base:
        try:
            payload = fetch(args.base, args.timeout)
        except urllib.error.HTTPError as e:
            print(json.dumps({"verdict": "UNREACHABLE", "httpStatus": e.code,
                              "reason": "HTTP %s on /api/chat/models" % e.code}))
            return 3
        except Exception as e:
            print(json.dumps({"verdict": "UNREACHABLE", "reason": type(e).__name__ + ": " + str(e)[:200]}))
            return 3
        source = args.base.rstrip("/") + "/api/chat/models"
        if args.save:
            with open(args.save, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=1)
    else:
        try:
            with open(args.offline, "r", encoding="utf-8-sig") as f:
                payload = json.load(f)
        except Exception as e:
            print(json.dumps({"verdict": "INPUT_ERROR", "reason": str(e)[:200]}))
            return 2
        source = "offline:" + args.offline

    choices = unwrap(payload)
    if choices is None:
        print(json.dumps({"verdict": "INPUT_ERROR",
                          "reason": "payload is not a list and has no choices/models/data array"}))
        return 2

    result = run_checks(choices, source)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    d = result["defaultChoice"]
    print("%s default=%s provider=%s choices=%d (%s)" % (
        result["verdict"], d.get("id"), d.get("provider"), result["choiceCount"], source))
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
