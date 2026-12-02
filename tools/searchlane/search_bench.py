#!/usr/bin/env python3
"""demo-1 Search Lane baseline bench (read-only).

Measures fixed-query-set search quality/efficiency against the live
127.0.0.1:18180 server using only endpoints confirmed in source:

- GET  /api/internal/search/decision   (SearchDebugController.java:57, dry-run
  decision layer: shouldSearch/depth/providers/topK, executed=false)
- GET  /api/internal/search/runtime-status (SearchDebugController.java:108,
  provider inventory + credential presence, names only)
- POST /internal/probe/websoak-kpi/run (WebSoakKpiProbeController.java:84,
  executes HybridWebSearchProvider.search; unmapped 404 on 2026-11-01 build)

stdlib only. Modes:
  --self-test   offline asserts on metric functions + fixture pipeline; exit 0/1
  --dry-run     full pipeline on embedded fixture (no network)
  (default)     live run against --base-url, <= --max-calls query calls,
                stops immediately on 401/403/429
"""
import argparse
import json
import math
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SCHEMA = "searchlane-bench/1"
DEFAULT_BASE = "http://127.0.0.1:18180"
TOPK = 5

FIXTURE = {
    "q01": {"status": 200, "body": {"ok": True, "executed": True, "outCount": 8,
        "items": [
            {"url": "https://www.samsung.com/uk/galaxy-z-fold7/?utm_source=x", "title": "Galaxy Z Fold7 출시"},
            {"url": "http://samsung.com/uk/galaxy-z-fold7/", "title": "Fold7 spec"},
            {"url": "https://news.naver.com/a/1", "title": "폴드7 출시일"},
            {"url": "https://news.naver.com/a/2", "title": "갤럭시"},
            {"url": "https://blog.naver.com/x", "title": "폴드7 리뷰"}],
        "elapsedMs": 812}},
    "q03": {"status": 200, "body": {"ok": True, "executed": True, "outCount": 6,
        "items": [
            {"url": "https://openai.com/index/gpt-5/", "title": "GPT-5 release"},
            {"url": "https://www.theverge.com/x", "title": "OpenAI GPT-5 release date"},
            {"url": "https://techcrunch.com/x", "title": "GPT-5"},
            {"url": "https://reddit.com/r/x", "title": "gpt 5"},
            {"url": "https://news.ycombinator.com/x", "title": "GPT-5 launch"}],
        "elapsedMs": 1540}},
    "q08": {"status": 200, "body": {"ok": True, "executed": True, "outCount": 4,
        "items": [
            {"url": "https://www.python.org/downloads/release/python-3140/", "title": "Python 3.14"},
            {"url": "https://peps.python.org/pep-0745/", "title": "PEP 745 - Python 3.14 release schedule"},
            {"url": "https://docs.python.org/3.14/", "title": "3.14 docs"},
            {"url": "https://realpython.com/x", "title": "Python 3.14 features"}],
        "elapsedMs": 640}},
}


def norm_text(s):
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s)).lower()
    return s


def normalize_url(u):
    """Dedupe key: lowercase host, drop scheme+www., strip tracking params
    (utm_*, fbclid, gclid, spm, ref), drop fragment and trailing slash.
    Scheme-insensitive: http/https variants of the same doc dedupe together."""
    if not u:
        return ""
    u = u.strip()
    p = urllib.parse.urlsplit(u)
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    drop = {"fbclid", "gclid", "dclid", "spm", "ref", "ref_src", "igshid"}
    kept = []
    for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True):
        lk = k.lower()
        if lk.startswith("utm_") or lk in drop:
            continue
        kept.append((k, v))
    query = urllib.parse.urlencode(kept)
    path = p.path or "/"
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    return urllib.parse.urlunsplit(("", host, path, query, ""))


def domain_of(u):
    host = urllib.parse.urlsplit(u.strip()).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def url_dup_rate(urls):
    if not urls or len(urls) < 2:
        return 0.0
    norm = [normalize_url(u) for u in urls if u]
    uniq = len(set(norm))
    return round(1.0 - (uniq / len(norm)), 4)


def hit_at_k(items, expected_keywords, k=5):
    """Fraction of expected_keywords found (substring, normalized) in top-k
    item url+title text. Returns None when expected list empty."""
    if not expected_keywords:
        return None
    blob = ""
    for it in (items or [])[:k]:
        if isinstance(it, dict):
            blob += " " + str(it.get("url", "")) + " " + str(it.get("title", ""))
        else:
            blob += " " + str(it)
    blob = norm_text(blob)
    hits = sum(1 for kw in expected_keywords if norm_text(kw) and norm_text(kw) in blob)
    return {"k": k, "expected": len(expected_keywords), "hits": hits,
            "ratio": round(hits / len(expected_keywords), 4)}


def domain_hits(domains_seen, expected_domains):
    if not expected_domains:
        return None
    seen = set(domains_seen or [])
    hits = sum(1 for d in expected_domains
               if any(dd == d or dd.endswith("." + d) for dd in seen))
    return {"expected": len(expected_domains), "hits": hits,
            "ratio": round(hits / len(expected_domains), 4)}


def pct(vals, p):
    vals = sorted(v for v in vals if v is not None)
    if not vals:
        return None
    if len(vals) == 1:
        return round(vals[0], 1)
    k = (len(vals) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(vals[int(k)], 1)
    return round(vals[f] + (vals[c] - vals[f]) * (k - f), 1)


def extract_items(body):
    """Find URL-bearing result list in a response body (keys: items, results,
    out, documents). Returns [] if none (endpoint doesn't expose URLs)."""
    if not isinstance(body, dict):
        return []
    for key in ("items", "results", "out", "documents", "urls"):
        v = body.get(key)
        if isinstance(v, list):
            out = []
            for it in v:
                if isinstance(it, dict):
                    out.append({"url": it.get("url") or it.get("link") or "",
                                "title": it.get("title") or it.get("name") or ""})
                elif isinstance(it, str):
                    out.append({"url": it, "title": ""})
            return out
    for key in ("samples",):
        v = body.get(key)
        if isinstance(v, list) and v and isinstance(v[0], dict):
            return extract_items(v[0])
    return []


def http_json(url, method="GET", body=None, timeout=25):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, round((time.monotonic() - t0) * 1000, 1), raw
    except urllib.error.HTTPError as e:
        raw = b""
        try:
            raw = e.read()
        except Exception:
            pass
        return e.code, round((time.monotonic() - t0) * 1000, 1), raw


def call_decision(base, q, timeout):
    url = base + "/api/internal/search/decision?" + urllib.parse.urlencode(
        {"q": q, "mode": "AUTO", "topK": TOPK})
    status, lat, raw = http_json(url, "GET", None, timeout)
    parsed = {}
    try:
        parsed = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        pass
    return status, lat, parsed, "decision"


def call_websoak(base, q, timeout):
    url = base + "/internal/probe/websoak-kpi/run"
    body = {"queries": [q], "iterations": 1, "topK": TOPK,
            "baselineFile": "", "useBaselineQueries": False, "dbgSearch": True}
    status, lat, raw = http_json(url, "POST", body, timeout)
    parsed = {}
    try:
        parsed = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        pass
    return status, lat, parsed, "websoak"


def record_from_response(qrec, status, lat, body, endpoint, run):
    rec = {"id": qrec["id"], "q": qrec["q"], "lang": qrec.get("lang"),
           "kind": qrec.get("kind"), "run": run, "endpoint": endpoint,
           "http_status": status, "latency_ms": lat}
    items = extract_items(body)
    if isinstance(body, dict):
        rec["executed"] = body.get("executed")
        for k in ("shouldSearch", "depth", "topK", "reason"):
            if body.get(k) is not None:
                rec[k] = body.get(k)
        if isinstance(body.get("providers"), list):
            rec["providers"] = [str(p) for p in body["providers"]]
        rec["server_elapsed_ms"] = body.get("elapsedMs")
        if body.get("outCount") is not None:
            rec["result_count"] = body.get("outCount")
        elif isinstance(body.get("samples"), list) and body["samples"]:
            s0 = body["samples"][0]
            rec["result_count"] = s0.get("outCount")
            rec["server_elapsed_ms"] = s0.get("elapsedMs")
    if items:
        rec["urls_observed"] = True
        urls = [it["url"] for it in items]
        rec["result_count"] = rec.get("result_count") or len(urls)
        doms = [domain_of(u) for u in urls if u]
        rec["unique_domains"] = len(set(doms))
        rec["url_dup_rate"] = url_dup_rate(urls)
        rec["hit_at_5"] = hit_at_k(items, qrec.get("expected_keywords"), 5)
        rec["domain_hit"] = domain_hits(doms, qrec.get("expected_domains"))
        rec["metric_run"] = "observed"
    else:
        rec["urls_observed"] = False
        rec["unique_domains"] = None
        rec["url_dup_rate"] = None
        rec["hit_at_5"] = None
        rec["domain_hit"] = None
        rec["metric_run"] = "not_observed"
        rec["metric_reason"] = "endpoint does not expose result URLs"
    if rec.get("result_count") is None:
        rec["result_count"] = len(items) if items else None
    return rec


def aggregate(records, calls_made, extra):
    lat = [r["latency_ms"] for r in records if r.get("latency_ms") is not None]
    srv = [r["server_elapsed_ms"] for r in records
           if r.get("server_elapsed_ms") is not None]
    rc = [r["result_count"] for r in records if r.get("result_count") is not None]
    dups = [r["url_dup_rate"] for r in records if r.get("url_dup_rate") is not None]
    hits = [r["hit_at_5"]["ratio"] for r in records
            if isinstance(r.get("hit_at_5"), dict)]
    prov = {}
    for r in records:
        for p in r.get("providers") or []:
            prov[p] = prov.get(p, 0) + 1
    agg = {
        "live_calls": calls_made,
        "queries_total": len(records),
        "queries_live": sum(1 for r in records if r["run"] == "live"),
        "queries_fixture": sum(1 for r in records if r["run"] == "fixture"),
        "queries_skipped_budget": sum(1 for r in records if r["run"] == "skipped_budget"),
        "queries_error": sum(1 for r in records if r["run"] == "error"),
        "urls_observed": sum(1 for r in records if r.get("urls_observed")),
        "metric_not_observed": sum(1 for r in records
                                   if r.get("metric_run") == "not_observed"),
        "latency_ms": {"p50": pct(lat, 50), "p95": pct(lat, 95)},
        "server_elapsed_ms": {"p50": pct(srv, 50), "p95": pct(srv, 95)},
        "result_count": {"mean": round(sum(rc) / len(rc), 2) if rc else None},
        "url_dup_rate_mean": round(sum(dups) / len(dups), 4) if dups else None,
        "hit_at_5_mean": round(sum(hits) / len(hits), 4) if hits else None,
        "provider_picks": prov,
    }
    agg.update(extra)
    return agg


def load_queries(path):
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def run_live(queries, base, endpoint, max_calls, timeout, status_probe):
    records, calls = [], 0
    ctx = {}
    if status_probe:
        url = base + "/api/internal/search/runtime-status"
        st, lat, raw = http_json(url, "GET", None, timeout)
        calls += 1
        try:
            ctx["runtime_status"] = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            ctx["runtime_status"] = {"http_status": st}
        if st in (401, 403, 429):
            ctx["auth_blocked"] = True
    stop = None
    for qrec in queries:
        if calls >= max_calls or stop:
            records.append({"id": qrec["id"], "q": qrec["q"], "run": "skipped_budget",
                            "http_status": None, "latency_ms": None,
                            "metric_run": "not_run", "urls_observed": False,
                            "result_count": None, "unique_domains": None,
                            "url_dup_rate": None, "hit_at_5": None,
                            "domain_hit": None})
            continue
        if endpoint == "websoak":
            st, lat, body, ep = call_websoak(base, qrec["q"], timeout)
        else:
            st, lat, body, ep = call_decision(base, qrec["q"], timeout)
        calls += 1
        if st in (401, 403, 429):
            rec = record_from_response(qrec, st, lat, body, ep, "live")
            rec["auth_blocked"] = True
            records.append(rec)
            stop = "auth_blocked_http_%d" % st
            continue
        if not body and st and st >= 400:
            records.append({"id": qrec["id"], "q": qrec["q"], "run": "error",
                            "endpoint": ep, "http_status": st, "latency_ms": lat,
                            "metric_run": "not_observed", "urls_observed": False,
                            "result_count": None, "unique_domains": None,
                            "url_dup_rate": None, "hit_at_5": None,
                            "domain_hit": None})
            if st == 404:
                stop = "endpoint_unmapped_http_404"
            continue
        records.append(record_from_response(qrec, st, lat, body, ep, "live"))
    extra = {"stop_reason": stop}
    if ctx:
        rs = ctx.get("runtime_status") or {}
        provs = rs.get("providers") if isinstance(rs, dict) else None
        if isinstance(provs, list):
            extra["provider_credentials"] = {
                p.get("id"): {"credentialPresent": p.get("credentialPresent"),
                              "providerEnabled": p.get("providerEnabled"),
                              "disabledReason": p.get("disabledReason")}
                for p in provs if isinstance(p, dict) and p.get("id")}
        if ctx.get("auth_blocked"):
            extra["stop_reason"] = "auth_blocked_runtime_status"
    return records, calls, extra


def run_fixture(queries):
    records = []
    for qrec in queries:
        fx = FIXTURE.get(qrec["id"])
        if fx is None:
            fx = {"status": 200, "body": {"ok": True, "executed": True,
                                          "outCount": 5, "items": [], "elapsedMs": 500}}
        records.append(record_from_response(qrec, fx["status"], fx["body"].get("elapsedMs"),
                                            fx["body"], "fixture", "fixture"))
    return records


def emit_baseline(mode, base, endpoint, records, calls, extra):
    return {"schema": SCHEMA, "mode": mode, "baseUrl": base, "endpoint": endpoint,
            "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "aggregate": aggregate(records, calls, extra),
            "queries": records}


def self_test():
    checks = []

    def ok(name, cond):
        checks.append((name, bool(cond)))

    ok("normalize strips www+utm+trailing slash",
       normalize_url("HTTPS://WWW.A.com/x/?utm_source=b&q=1") == "//a.com/x?q=1")
    ok("normalize drops fragment+scheme",
       normalize_url("https://a.com/x#frag") == "//a.com/x")
    ok("domain_of strips www",
       domain_of("https://www.b.com/p") == "b.com")
    urls = ["https://a.com/x?utm_source=z", "http://a.com/x",
            "https://b.com/y", "https://a.com/x"]
    ok("dup_rate catches scheme+utm variants",
       abs(url_dup_rate(urls) - (1 - 2 / 4)) < 1e-6)
    ok("dup_rate zero for <2 urls", url_dup_rate(["https://a.com"]) == 0.0)
    items = [{"url": "https://openai.com/x", "title": "GPT-5 release"},
             {"url": "https://b.com/y", "title": "other"}]
    h = hit_at_k(items, ["gpt-5", "release", "nomatch"], 5)
    ok("hit_at_5 ratio 2/3", h and h["hits"] == 2 and h["expected"] == 3
       and abs(h["ratio"] - 0.6667) < 1e-6)
    ok("hit_at_5 None when no expected", hit_at_k(items, [], 5) is None)
    ok("hit_at_5 korean", hit_at_k([{"url": "https://n.com", "title": "폴드7 출시"}],
                                   ["폴드7"], 5)["hits"] == 1)
    ok("pct p50", pct([100, 200, 300], 50) == 200.0)
    ok("pct p95 interp", pct([100, 200, 300, 400], 95) == 385.0)
    ok("pct empty None", pct([], 50) is None)
    ok("domain_hits suffix", domain_hits(["blog.naver.com"], ["naver.com"])["hits"] == 1)

    queries = load_queries(Path(__file__).parent / "queries.jsonl")
    ok("12 queries loaded", len(queries) == 12)
    recs = run_fixture(queries)
    ok("fixture records all 12", len(recs) == 12)
    r1 = next(r for r in recs if r["id"] == "q01")
    ok("fixture q01 dup detected", r1["url_dup_rate"] > 0)
    ok("fixture q01 hit@5 2/2", r1["hit_at_5"]["ratio"] == 1.0)
    ok("fixture q01 domains>=3", r1["unique_domains"] >= 3)
    agg = aggregate(recs, 0, {})
    ok("agg p50 present", agg["latency_ms"]["p50"] is not None)
    ok("agg hit mean", agg["hit_at_5_mean"] is not None)
    ok("agg urls observed", agg["urls_observed"] == 3)
    baseline = emit_baseline("self-test", "fixture://local", "fixture", recs, 0, {})
    ok("baseline schema", baseline["schema"] == SCHEMA)

    bad = [(n,) for n, c in checks if not c]
    for n, c in checks:
        print(("PASS" if c else "FAIL") + " " + n)
    print("self-test: %d/%d passed" % (len(checks) - len(bad), len(checks)))
    return 0 if not bad else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="demo-1 search lane baseline bench")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--queries", default=str(Path(__file__).parent / "queries.jsonl"))
    ap.add_argument("--base-url", default=DEFAULT_BASE)
    ap.add_argument("--endpoint", choices=["decision", "websoak"], default="decision")
    ap.add_argument("--max-calls", type=int, default=10)
    ap.add_argument("--timeout", type=float, default=25.0)
    ap.add_argument("--status-probe", action="store_true",
                    help="one extra GET runtime-status (counts toward calls)")
    ap.add_argument("--out", default=None, help="write baseline JSON here")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()

    queries = load_queries(args.queries)
    if args.dry_run:
        records = run_fixture(queries)
        baseline = emit_baseline("dry-run", "fixture://local", "fixture",
                                 records, 0, {"stop_reason": None})
    else:
        records, calls, extra = run_live(queries, args.base_url, args.endpoint,
                                       args.max_calls, args.timeout,
                                       args.status_probe)
        baseline = emit_baseline("live", args.base_url, args.endpoint,
                                 records, calls, extra)
    text = json.dumps(baseline, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print("wrote %s" % args.out)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
