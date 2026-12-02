#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""source_rank.py — docopt P4 검색·정보원 랭킹 + 결과 캐시 (오프라인, 되돌릴 수 있는 도구).

질문 하나를 받아 "어디서 먼저 찾을지(저장소 안 -> 캐시 -> 무료 웹 -> 유료 grounding)·
어떤 쿼리로·몇 회까지"를 규칙표(tools/docopt/source-rank.yaml)로 정한다.

사용:
  python -B tools/docopt/source_rank.py plan "<질문>"
  python -B tools/docopt/source_rank.py cache get "<질문>" [--intent api-spec]
  python -B tools/docopt/source_rank.py cache put "<질문>" --url <u> --summary "<s>" --source <name>
  python -B tools/docopt/source_rank.py replay <jsonl> [--md <out.md>]

오류 지문은 scripts/web_search_probe_optimizer.py 의 extract_fingerprint 를 import 재사용한다(수정 금지).
유료 grounding 은 scripts/gemini_search_worker.py 호출 "명령"만 계획에 적는다(실제 호출은 cap 안에서 선택).
"""
import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = Path(__file__).with_name("source-rank.yaml")
KST = timezone(timedelta(hours=9))

# 외부 호출(실행 시 비용/네트워크 발생)로 간주하는 cost_class
EXTERNAL_SOURCES = {"web-official", "web-general", "paid-grounding"}
REPO_ANCHOR_RE = re.compile(r"[A-Za-z_][\w.]*(?:Test|Tests|Error|Exception|IT)\b|\s>\s")


def load_config(path=CONFIG_PATH):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def norm_query(q):
    return re.sub(r"\s+", " ", (q or "").strip().lower().rstrip("?"))


def cache_key(q):
    return hashlib.sha256(norm_query(q).encode("utf-8")).hexdigest()[:16]


class SourceRanker:
    """실행(run) 단위 상태: used_external(cap 카운터) + failed(401/403/429 동일 실행 재시도 금지)."""

    def __init__(self, root=ROOT, config=None, cache_file=None, external_cap=None):
        self.root = Path(root)
        self.config = config or load_config()
        dfl = self.config.get("defaults", {})
        self.cache_file = Path(cache_file) if cache_file else self.root / dfl.get(
            "cache_file", "data/agent-handoff/devin-docopt-6c7db31a/cache/search-cache.jsonl")
        self.cap = int(external_cap if external_cap is not None
                       else dfl.get("external_cap_per_run", 3))
        self.per_step_cap = int(dfl.get("per_step_cap", 1))
        self.year = str(dfl.get("year", "2026"))
        self.summary_max = int(dfl.get("summary_max_chars", 500))
        self.failed = {}          # source -> http status (같은 실행에서 재시도 안 함)
        self.used_external = 0
        self._fp_fn = None        # lazy: scripts/web_search_probe_optimizer.extract_fingerprint

    # ---------- 의도 분류 ----------
    def classify(self, q):
        intents = self.config.get("intents", {})
        rf = intents.get("repo-fact", {})
        rx = rf.get("file_ref_regex")
        if rx and re.search(rx, q):
            return "repo-fact"
        ql = q.lower()
        ed = intents.get("error-debug", {})
        if any(m.lower() in ql for m in ed.get("markers", [])):
            return "error-debug"
        best, best_n = "general", 0
        for name, cfg in intents.items():
            if name in ("repo-fact", "error-debug", "general"):
                continue
            n = sum(1 for k in cfg.get("keywords", []) if k.lower() in ql)
            if n > best_n:
                best, best_n = name, n
        return best if best_n else "general"

    def _repo_anchor(self, q):
        rx = self.config["intents"]["repo-fact"].get("file_ref_regex")
        return bool((rx and re.search(rx, q)) or REPO_ANCHOR_RE.search(q))

    def _vendor_domain(self, q):
        ql = q.lower()
        for kw, dom in self.config.get("vendors", {}).items():
            if kw in ql:
                return dom
        return None

    def _fingerprint(self, text):
        if self._fp_fn is None:
            try:
                sys.path.insert(0, str(self.root / "scripts"))
                import web_search_probe_optimizer as wpo
                self._fp_fn = wpo.extract_fingerprint
            except Exception:
                self._fp_fn = False
        if not self._fp_fn:
            return {}
        try:
            return self._fp_fn(text) or {}
        except Exception:
            return {}

    def _fp_terms(self, q):
        fp = self._fingerprint(q)
        terms = []
        for v in fp.values():
            if isinstance(v, str):
                terms.append(v)
            elif isinstance(v, (list, tuple, set)):
                terms += [str(x) for x in list(v)[:4]]
        joined = " ".join(dict.fromkeys(t for t in terms if t))[:200].strip()
        return (joined or q), fp

    # ---------- 캐시 ----------
    def cache_get(self, q, intent):
        cfg = self.config["intents"].get(intent, {})
        ttl = int(cfg.get("ttl_days", 0))
        if ttl <= 0 or not self.cache_file.exists():
            return None
        key = cache_key(q)
        best = None
        for line in self.cache_file.read_text(encoding="utf-8").splitlines():
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if obj.get("k") == key and obj.get("intent") == intent and not obj.get("_error"):
                best = obj
        if not best:
            return None
        return best if (time.time() - float(best.get("epoch", 0))) <= ttl * 86400 else None

    def cache_put(self, q, intent="", url="", summary="", source="manual"):
        intent = intent or self.classify(q)
        summary = (summary or "")[: self.summary_max]
        rec = {"k": cache_key(q), "intent": intent, "q": q[:200], "url": url,
               "summary": summary, "source": source, "epoch": time.time(),
               "ts": datetime.now(KST).isoformat(timespec="seconds")}
        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        with self.cache_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    def record_error(self, source, status):
        self.failed[source] = int(status)
        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        with self.cache_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"_error": True, "source": source, "status": int(status),
                                "epoch": time.time(),
                                "ts": datetime.now(KST).isoformat(timespec="seconds")},
                               ensure_ascii=False) + "\n")

    # ---------- 계획 ----------
    def _render(self, st, q, intent, repo_q, fp_terms, domain):
        tmpl = st.get("query") or st.get("command") or "{q}"
        query = tmpl.format(q=q, repo_q=repo_q, year=self.year,
                            official_domain=domain or "", fp_terms=fp_terms)
        if not domain:
            query = re.sub(r"site:\s*", "", query)
        query = re.sub(r"\s+", " ", query).strip()
        out = {"source": st["source"], "query": query, "why": st.get("why", ""),
               "cost_class": st.get("cost_class", "repo"),
               "cap": int(st.get("cap", self.per_step_cap)),
               "external": st.get("cost_class") in EXTERNAL_SOURCES}
        if st.get("command"):
            out["command"] = st["command"].format(q=q, year=self.year)
        return out

    def plan(self, q):
        intent = self.classify(q)
        cfg = self.config["intents"][intent]
        anchored = self._repo_anchor(q)
        domain = self._vendor_domain(q)
        m = re.search(self.config["intents"]["repo-fact"].get("file_ref_regex"), q)
        repo_q = m.group(0) if m else q
        fp_terms, fp = (self._fp_terms(q) if intent == "error-debug" else (q, {}))
        ttl = int(cfg.get("ttl_days", 0))
        has_cache = any(s.get("source") == "cache" for s in cfg.get("steps", []))
        if has_cache and ttl > 0:
            hit = self.cache_get(q, intent)
            if hit:
                return {"question": q, "intent": intent, "cache": "hit",
                        "steps": [{"source": "cache-hit", "query": hit.get("q", q),
                                   "url": hit.get("url"), "summary": hit.get("summary"),
                                   "why": f"TTL {ttl}d 내 재사용", "cost_class": "cache",
                                   "cap": 0, "external": False}],
                        "fallbacks": [], "blocked": [], "external_calls": 0,
                        "stop_reason": None, "anchored": anchored}
        steps, fallbacks, blocked, stop, ext = [], [], [], None, 0
        for st in cfg.get("steps", []):
            src = st["source"]
            if src == "cache":
                continue
            r = self._render(st, q, intent, repo_q, fp_terms, domain)
            if st.get("requires") == "no-repo-anchor" and anchored:
                r["why"] += " (repo anchor → fallback 보류)"
                fallbacks.append(r)
                continue
            if src in self.failed:
                blocked.append(src)
                continue
            if r["external"]:
                if ext >= 1:
                    fallbacks.append(r)
                    continue
                if self.used_external >= self.cap:
                    stop = "STOP_CAP"
                    fallbacks.append(r)
                    continue
                ext += 1
                self.used_external += 1
                steps.append(r)
            else:
                (fallbacks if ext >= 1 else steps).append(r)
        plan = {"question": q, "intent": intent,
                "cache": "miss" if has_cache else "skip",
                "steps": steps, "fallbacks": fallbacks, "blocked": blocked,
                "external_calls": ext, "stop_reason": stop, "anchored": anchored}
        if fp:
            plan["fingerprint"] = fp
        return plan

    # ---------- 재생 ----------
    def replay(self, jsonl_path):
        rows = []
        for line in Path(jsonl_path).read_text(encoding="utf-8").splitlines():
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if obj.get("_meta"):
                continue
            q = obj.get("q") or obj.get("query") or obj.get("text")
            if q:
                rows.append(q)
        extish = re.compile(r"(?i)(api|최신|news|가격|비교|http|출시|model|모델)")
        intents, per, suspicious = {}, [], []
        before = after = hits = stopped = 0
        for q in rows:
            self.used_external = 0  # 행마다 독립 실행으로 간주 (cap 은 실행 단위)
            p = self.plan(q)
            before += 1  # naive: 모든 쿼리 외부 웹 1회 이상
            after += p["external_calls"]
            intents[p["intent"]] = intents.get(p["intent"], 0) + 1
            if p["cache"] == "hit":
                hits += 1
            if p["stop_reason"] == "STOP_CAP":
                stopped += 1
            if p["cache"] == "miss" and p["external_calls"] > 0:
                first_ext = next(s for s in p["steps"] if s["external"])
                self.cache_put(q, intent=p["intent"], url="replay:simulated",
                               summary="replay-sim", source=first_ext["source"])
            if p["external_calls"] == 0 and extish.search(q) and len(suspicious) < 5:
                suspicious.append({"q": q[:80], "intent": p["intent"]})
            per.append({"q": q[:80], "intent": p["intent"], "cache": p["cache"],
                        "external_calls": p["external_calls"]})
        reduction = round(100.0 * (before - after) / before, 1) if before else 0.0
        return {"queries": len(rows), "before_external": before,
                "after_external": after, "reduction_pct": reduction,
                "cache_hits": hits, "stop_cap_rows": stopped,
                "intents": intents, "suspicious_internal": suspicious,
                "rows": per}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="source_rank")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("q")
    c = sub.add_parser("cache")
    c.add_argument("op", choices=["get", "put"])
    c.add_argument("q")
    c.add_argument("--intent", default="")
    c.add_argument("--url", default="")
    c.add_argument("--summary", default="")
    c.add_argument("--source", default="manual")
    r = sub.add_parser("replay")
    r.add_argument("jsonl")
    r.add_argument("--md", default="")
    a = ap.parse_args(argv)
    rk = SourceRanker(root=ROOT)
    if a.cmd == "plan":
        print(json.dumps(rk.plan(a.q), ensure_ascii=False, indent=2))
    elif a.cmd == "cache":
        if a.op == "get":
            intent = a.intent or rk.classify(a.q)
            hit = rk.cache_get(a.q, intent)
            print(json.dumps(hit or {"cache": "miss", "intent": intent},
                             ensure_ascii=False))
        else:
            rec = rk.cache_put(a.q, intent=a.intent, url=a.url,
                               summary=a.summary, source=a.source)
            print(json.dumps(rec, ensure_ascii=False))
    elif a.cmd == "replay":
        rep = rk.replay(a.jsonl)
        if a.md:
            lines = ["# P4 replay — 외부 호출 감소량", "",
                     "| 지표 | 값 |", "|---|---|",
                     f"| 쿼리 수 | {rep['queries']} |",
                     f"| naive 외부 호출 before | {rep['before_external']} |",
                     f"| plan 외부 호출 after | {rep['after_external']} |",
                     f"| 감소율 | {rep['reduction_pct']}% |",
                     f"| 캐시 hit | {rep['cache_hits']} |",
                     f"| STOP_CAP 행 | {rep['stop_cap_rows']} |",
                     "", "## intent 분포", ""]
            lines += [f"- {k}: {v}" for k, v in sorted(rep["intents"].items())]
            lines += ["", "## 내부 라우팅 의심 사례 (≤5)", ""]
            lines += [f"- [{s['intent']}] {s['q']}" for s in rep["suspicious_internal"]] or ["- (없음)"]
            Path(a.md).write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(json.dumps({k: v for k, v in rep.items() if k != "rows"},
                         ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
