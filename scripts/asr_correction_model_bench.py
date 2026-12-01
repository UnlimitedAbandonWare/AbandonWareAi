#!/usr/bin/env python3
"""asrfix 2026-11-12: latency + quality bake-off for the FAST ASR-correction path (short context, one call).

Keys come ONLY from process environment variables (never reads .env/.secrets files itself):
  GEMINI_API_KEY, OPENAI_API_KEY, AI_GATEWAY_API_KEY, XAI_API_KEY (optional; not configured in demo-1 as of 2026-11-12)
Rules: no retry; 401/403/429 stops that model immediately and is reported at the top; hard cap --max-calls (default 60).
Output: var/asr-bench/<ts>/results.json + summary.md (p50/p95 latency, proper-noun accuracy, over-correction on clean set).
Usage: python scripts/asr_correction_model_bench.py [--models gemini-lite,...] [--max-calls 60] [--dry-run]
"""
import argparse, json, os, statistics, sys, time, urllib.request, urllib.error, pathlib

SYSTEM = ("You fix speech-recognition errors in a Korean voice query. Judge first: if the sentence is already correct, "
          "return it unchanged. Otherwise fix ONLY misrecognized words, mainly proper nouns (game characters, places). "
          "Never answer, never add words. Return JSON only: {\"ok\":bool,\"text\":string}")
CASES = [  # (input, expected, kind)
    ("원신 스컹크 성유물 추천해줘", "원신 스커크 성유물 추천해줘", "garbled"),
    ("원신 스컹크는 파티 어떻게 짜", "원신 스커크는 파티 어떻게 짜", "garbled"),
    ("원신 마키바 돌파 재료 알려줘", "원신 마비카 돌파 재료 알려줘", "garbled"),
    ("원신 후리나 성유물 세팅", "원신 푸리나 성유물 세팅", "garbled"),
    ("원신 느비에트 무기 추천", "원신 느비예트 무기 추천", "garbled"),
    ("원신 아를레끼노 특성 우선순위", "원신 아를레키노 특성 우선순위", "garbled"),
    ("원신 나이다 별자리 몇 돌파가 좋아", "원신 나히다 별자리 몇 돌파가 좋아", "garbled"),
    ("원신 시틀랄리 파티 조합", "원신 시틀라리 파티 조합", "garbled"),
    ("원신 베넷트 서포터 세팅", "원신 베넷 서포터 세팅", "garbled"),
    ("원신 클로린 드 성유물 추천", "원신 클로린드 성유물 추천", "garbled"),
    ("스컹크 냄새 없애는 법", "스컹크 냄새 없애는 법", "clean"),
    ("원신 스커트 코디 추천해줘", "원신 스커트 코디 추천해줘", "clean"),
    ("원신 카페 콜라보 메뉴 알려줘", "원신 카페 콜라보 메뉴 알려줘", "clean"),
    ("오늘 서울 날씨 어때", "오늘 서울 날씨 어때", "clean"),
    ("원신 스커크 성유물 추천해줘", "원신 스커크 성유물 추천해줘", "clean"),
    ("주식 시장 전망 알려줘", "주식 시장 전망 알려줘", "clean"),
]
GEM = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
VGW = "https://ai-gateway.vercel.sh/v1/chat/completions"
MODELS = {  # name: (url, env key, model id)
    "gemini-lite": (GEM, "GEMINI_API_KEY", "gemini-3.5-flash-lite"),
    "gemini-flash": (GEM, "GEMINI_API_KEY", "gemini-3.8-flash"),
    "openai-mini": ("https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY", "gpt-5.4-mini"),
    "glm-flash": (VGW, "AI_GATEWAY_API_KEY", "zai/glm-4.7-flash"),
    "qwen-flash": (VGW, "AI_GATEWAY_API_KEY", "alibaba/qwen3.7-flash"),
    "xai-fast": ("https://api.x.ai/v1/chat/completions", "XAI_API_KEY", "grok-4-fast-non-reasoning"),
}
DEFAULT = "gemini-lite,gemini-flash,glm-flash"

def call(url, key, model, text, timeout=8.0):
    payload = {"model": model, "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}]}
    if "api.openai.com" in url:  # gpt-5.x: max_completion_tokens only — gpt-5.4-mini rejected reasoning_effort=minimal with http_400
        payload.update({"max_completion_tokens": 400})
    elif "generativelanguage" in url:  # thinking models: keep reasoning off for the fast path
        payload.update({"max_tokens": 400, "temperature": 0, "reasoning_effort": "none"})
    else:
        payload.update({"max_tokens": 400, "temperature": 0})
    body = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=body, headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        ms = (time.perf_counter() - t) * 1000
        content = data["choices"][0]["message"]["content"] or ""
        s = content[content.find("{"):content.rfind("}") + 1]
        try: out = json.loads(s).get("text", "").strip()
        except Exception: out = ""
        return ms, out, None, None
    except urllib.error.HTTPError as e:
        detail = None
        try:  # error body carries the rejected param/code; never a secret, capped short
            err_json = json.loads(e.read().decode("utf-8", "replace")).get("error") or {}
            detail = "|".join(str(err_json.get(k)) for k in ("param", "code", "message") if err_json.get(k))[:160] or None
        except Exception:
            pass
        return (time.perf_counter() - t) * 1000, "", f"http_{e.code}", detail
    except Exception as e:
        return (time.perf_counter() - t) * 1000, "", type(e).__name__, None

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--models", default=DEFAULT); ap.add_argument("--max-calls", type=int, default=60)
    ap.add_argument("--dry-run", action="store_true"); a = ap.parse_args()
    names = [m.strip() for m in a.models.split(",") if m.strip()]
    root = pathlib.Path(__file__).resolve().parent.parent
    out_dir = root / "var" / "asr-bench" / time.strftime("%Y%m%d-%H%M%S"); out_dir.mkdir(parents=True, exist_ok=True)
    calls, results, blocked = 0, {}, []
    for n in names:
        url, env, model = MODELS[n]; key = os.environ.get(env, "")
        if not key: results[n] = {"status": "NOT_RUN", "reason": f"{env} not in environment"}; continue
        if a.dry_run: results[n] = {"status": "DRY_RUN"}; continue
        rows = []
        for src, exp, kind in CASES:
            if calls >= a.max_calls: break
            calls += 1; ms, got, err, err_detail = call(url, key, model, src)
            rows.append({"kind": kind, "ms": round(ms), "exact": got == exp, "changed": bool(got) and got != src, "empty": not got, "err": err, "err_detail": err_detail})
            if err in ("http_401", "http_403", "http_429"): blocked.append(f"{n}:{err}"); break  # no retry
        ok = [r["ms"] for r in rows if not r["err"]]
        g = [r for r in rows if r["kind"] == "garbled"]; c = [r for r in rows if r["kind"] == "clean"]
        results[n] = {"model": model, "calls": len(rows), "errors": sum(1 for r in rows if r["err"]),
                      "p50_ms": round(statistics.median(ok)) if ok else None,
                      "p95_ms": round(sorted(ok)[max(0, int(len(ok) * 0.95) - 1)]) if ok else None,
                      "garbled_fixed": f"{sum(r['exact'] for r in g)}/{len(g)}",
                      "clean_overcorrected": f"{sum(r['changed'] for r in c)}/{len(c)}", "empty": sum(1 for r in rows if r["empty"] and not r["err"]), "rows": rows}
    (out_dir / "results.json").write_text(json.dumps({"blocked": blocked, "calls": calls, "results": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [f"외부 API: {calls} calls, blocked={blocked or 'none'}", "", "| model | p50 ms | p95 ms | garbled fixed | clean over-corrected | errors | empty |", "|---|---|---|---|---|---|---|"]
    for n, r in results.items():
        lines.append(f"| {n} | {r.get('p50_ms', r.get('status'))} | {r.get('p95_ms', r.get('reason', ''))} | {r.get('garbled_fixed', '')} | {r.get('clean_overcorrected', '')} | {r.get('errors', '')} | {r.get('empty', '')} |")
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8"); print("\n".join(lines)); print("OUT", out_dir)

if __name__ == "__main__":
    sys.exit(main())
