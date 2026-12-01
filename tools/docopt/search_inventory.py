#!/usr/bin/env python3
"""search_inventory.py - one-table inventory of search info sources (docopt P2).

Collects every search-related info source agents/product use: web-search lanes,
grounding workers, probe optimizers, RAG search config, search skills/wiki.
Read-only, stdlib + PyYAML, zero network. Emits search_sources.json + SEARCH.md
+ query_samples.jsonl for the P4 ranking step.

Usage: python -B tools/docopt/search_inventory.py --root . \
  --out <search_sources.json> --md <SEARCH.md> --samples <query_samples.jsonl>
"""
import argparse
import datetime
import json
import os
import re
import sys

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

KST = datetime.timezone(datetime.timedelta(hours=9))

# tier string in api-routing.yaml -> cost_class
TIER_COST = {"free_local": "free", "subscription": "oauth",
             "low_cost": "paid", "paid_quality": "paid"}

# scripts the brief names as search-info owners + their roles
SCRIPT_ROLES = {
    "gemini_search_worker.py": ("grounded-llm", "paid",
                                "gemini grounding worker"),
    "web_search_probe_optimizer.py": ("repo-internal", "free",
                                      "probe optimizer"),
    "agy_websearch_hook.py": ("repo-internal", "free",
                              "citation-gate hook"),
    "grok_websearch_hook.py": ("repo-internal", "free",
                               "citation-gate hook"),
    "agy_websearch_install.py": ("repo-internal", "free",
                                 "websearch hook installer"),
    "grok_websearch_install.py": ("repo-internal", "free",
                                  "websearch hook installer"),
    "auto_search_budget_assist_20261008.py": ("repo-internal", "free",
                                            "read-only assist"),
    "display_search_capability_assist.py": ("repo-internal", "free",
                                            "read-only assist"),
    "display_gemini_websearch_assist.py": ("repo-internal", "free",
                                           "read-only assist"),
    "answer_search_export_lineage_assist_20261010.py": ("repo-internal", "free",
                                                      "read-only assist"),
    "search_decision_query.py": ("repo-internal", "free",
                                 "internal search decision api"),
}

SKILL_ROLES = {
    "awx-uaw-web-research": "web-search skill",
    "demo1-web-search-probe": "web-search skill",
    "demo1-gemini-search-worker": "web-search skill",
    "demo1-search-recovery": "web-search skill",
    "demo1-retrieval-sparse-facts": "retrieval skill",
    "demo1-rag-hybrid-eval": "retrieval skill",
    "demo1-rag-strategy-orchestration": "retrieval skill",
    "demo1-rag-platform": "retrieval skill",
    "demo1-rag-resilience-observability": "retrieval skill",
    "demo1-api-routing-inventory": "routing skill",
    "demo1-api-spec-drift-guard": "routing skill",
    "demo1-agent-api-spend-guard": "spend-guard skill",
}

WIKI_FILES = ["web-search.md", "retrieval.md", "rerank.md", "embedding.md",
              "graphrag-kg.md", "prompt-and-memory.md"]

SECRET_RE = [
    re.compile(r"sk-[A-Za-z0-9_\-]{6,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{8,}"),
    re.compile(r"ghp_[0-9A-Za-z]{6,}"),
    re.compile(r"(?i)(api[_-]?key|token|secret)=[A-Za-z0-9_\-\.]{8,}"),
]

QUERY_RE = re.compile(r"(?i)(query|question|검색|search|grounding)")

RAG_YML_KEYS = [
    "search.rrf.k", "search.rrf.weights", "search.reranker.enabled",
    "search.reranker.topN", "search.reranker.batchSize",
    "rag.tesseract.source-prior", "naver.search.timeout-ms",
    "naver.search.web-top-k", "naver.filters.domain-policy",
    "probe.search.enabled", "retrieval.vector.enabled",
    "upstash.cache.ttl-seconds", "budget.request-time-ms",
]


def mask_secrets(text):
    for rx in SECRET_RE:
        text = rx.sub("***", text)
    return text


def _flatten_lines(path):
    """Indent-stack yaml flattener -> list[(dotted_key, value_str, lineno)].

    Only scalar leaves are emitted (parents with children get value None and are
    still listed so e.g. search.rrf.weights is seen)."""
    rows = []
    stack = []  # (indent, key)
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return rows
    for i, raw in enumerate(lines, 1):
        line = raw.rstrip("\n")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^(\s*)(?:-\s*)?([\w.\-]+)\s*:\s*(.*)$", line)
        if not m:
            continue
        indent = len(m.group(1))
        key, val = m.group(2), m.group(3).strip()
        while stack and stack[-1][0] >= indent:
            stack.pop()
        stack.append((indent, key))
        dotted = ".".join(k for _, k in stack)
        if val and not val.startswith("|") and not val.startswith(">"):
            val = val.split(" #")[0].strip().strip('"').strip("'")
            rows.append((dotted, val, i))
        else:
            rows.append((dotted, None, i))
    return rows


def _scan_rag_yml(root):
    """configs/application-rag.yml interesting search/rag keys -> records."""
    rel = "configs/application-rag.yml"
    rows = _flatten_lines(os.path.join(root, rel))
    out = []
    flat = {k: (v, ln) for k, v, ln in rows}
    for want in RAG_YML_KEYS:
        for k, (v, ln) in flat.items():
            if k == want or k.startswith(want + "."):
                out.append({
                    "id": f"ragyml:{k}", "kind": "rag-config",
                    "cost_class": "free",
                    "caps": f"value={v}" if v is not None else "parent",
                    "output": "spring rag runtime",
                    "owner": rel, "role": "rag config",
                    "evidence": f"{rel}:{ln}",
                })
    return out


def _scan_api_routing(root):
    """configs/api-routing.yaml routes.search/embed lanes -> records."""
    rel = "configs/api-routing.yaml"
    path = os.path.join(root, rel)
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return out
    section = None  # current routes.* block
    cur = None  # current lane dict
    sect_line = {}
    for i, raw in enumerate(lines, 1):
        m = re.match(r"^  (\w[\w\-]*):\s*$", raw)
        if m and re.match(r"^  \S", raw) and not raw.startswith("    "):
            section = m.group(1)
            sect_line[section] = i
            continue
        mid = re.match(r"^    - id:\s*(\S+)", raw)
        if mid and section in ("search", "embed", "llm"):
            if cur:
                out.append(cur)
            cur = {"id": mid.group(1), "tier": None, "env": None,
                   "line": i, "section": section, "base_url": None}
            continue
        if cur and section == cur["section"]:
            mt = re.match(r"^      tier:\s*(\S+)", raw)
            me = re.match(r"^      env:\s*\[([^\]]*)\]", raw)
            mb = re.match(r'^      base_url:\s*"([^"]+)"', raw)
            if mt:
                cur["tier"] = mt.group(1)
            if me:
                cur["env"] = me.group(1).strip()
            if mb:
                cur["base_url"] = mb.group(1)
    if cur:
        out.append(cur)
    recs = []
    for lane in out:
        if lane["section"] == "search":
            kind, role = "web-official", "web-search provider lane"
        elif lane["section"] == "embed":
            kind, role = "web-official", "embed provider lane"
        else:
            kind, role = "grounded-llm" if lane["id"] == "gemini" else \
                "web-official", "llm provider lane"
        cost = TIER_COST.get(lane.get("tier") or "", "paid")
        env_names = lane.get("env") or ""
        caps = f"tier={lane.get('tier') or '?'}; env=[{env_names}]"
        recs.append({
            "id": f"lane:{lane['section']}.{lane['id']}",
            "kind": kind, "cost_class": cost, "caps": caps,
            "output": lane.get("base_url") or "(provider api)",
            "owner": rel, "role": role,
            "evidence": f"{rel}:{lane['line']}",
        })
    return recs


_SUB_RE = re.compile(r'add_parser\("([^"]+)"\)')
_OPT_RE = re.compile(r'add_argument\("(--[\w\-]+)"')
_PATH_RE = re.compile(r'"((?:data|var|logs?|cache|scripts)[/\\][^"]+)"')
_CAP_RE = re.compile(r"^([A-Z_]*(?:CAP|LIMIT|MAX|BUDGET|TTL)[A-Z_]*)\s*=\s*(\S+)")


def _parse_script(path):
    """Extract docstring, argparse subcommands/options, output paths, caps."""
    info = {"docstring": "", "subcommands": [], "options": [],
            "output_paths": [], "caps": []}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return info
    m = re.search(r'^"""(.*?)"""', text, re.S | re.M)
    if m:
        info["docstring"] = " ".join(m.group(1).split())[:300]
    info["subcommands"] = sorted(set(_SUB_RE.findall(text)))
    info["options"] = sorted(set(_OPT_RE.findall(text)))
    info["output_paths"] = sorted(set(
        p.replace("\\", "/") for p in _PATH_RE.findall(text)))
    for i, line in enumerate(text.splitlines(), 1):
        cm = _CAP_RE.match(line.strip())
        if cm:
            info["caps"].append(f"{cm.group(1)}={cm.group(2)} @:{i}")
    return info


def _scan_scripts(root):
    recs = []
    for name, (kind, cost, role) in SCRIPT_ROLES.items():
        rel = f"scripts/{name}"
        p = os.path.join(root, rel)
        if not os.path.isfile(p):
            continue
        info = _parse_script(p)
        caps = "; ".join(info["caps"]) if info["caps"] else "(no cap const)"
        output = "; ".join(info["output_paths"]) if info["output_paths"] \
            else "stdout"
        ev = f"{rel}:1"
        recs.append({
            "id": f"script:{name[:-3]}", "kind": kind, "cost_class": cost,
            "caps": caps, "output": output, "owner": rel, "role": role,
            "evidence": ev,
            "subcommands": info["subcommands"],
            "options": info["options"][:20],
            "summary": info["docstring"][:200],
        })
    return recs


def _scan_skills(root):
    recs = []
    base = os.path.join(root, ".agents", "skills")
    for name, role in SKILL_ROLES.items():
        rel = f".agents/skills/{name}/SKILL.md"
        if not os.path.isfile(os.path.join(base, name, "SKILL.md")):
            continue
        recs.append({"id": f"skill:{name}", "kind": "repo-internal",
                     "cost_class": "free", "caps": "(skill doc)",
                     "output": "agent context", "owner": rel, "role": role,
                     "evidence": f"{rel}:1"})
    return recs


def _scan_wiki_and_spec(root):
    recs = []
    for f in WIKI_FILES:
        rel = f"docs/wiki/{f}"
        if os.path.isfile(os.path.join(root, rel)):
            recs.append({"id": f"wiki:{f[:-3]}", "kind": "repo-internal",
                         "cost_class": "free", "caps": "(wiki doc)",
                         "output": "agent context", "owner": rel,
                         "role": "wiki doc", "evidence": f"{rel}:1"})
    rel = "docs/API_ROUTING_SPEC.md"
    p = os.path.join(root, rel)
    if os.path.isfile(p):
        kws = ["search", "grounding", "embed", "rerank", "brave", "gemini"]
        hits = []
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                for i, line in enumerate(fh, 1):
                    for k in kws:
                        if k in line.lower():
                            hits.append(f"{k}@{i}")
                            break
        except OSError:
            pass
        recs.append({"id": "spec:API_ROUTING_SPEC", "kind": "repo-internal",
                     "cost_class": "free",
                     "caps": f"kw hits: {', '.join(hits[:12])}",
                     "output": "spec doc", "owner": rel, "role": "spec doc",
                     "evidence": f"{rel}:1"})
    return recs


def _overlap_groups(recs):
    """role -> [ids] for roles with >=2 members (same-job overlaps)."""
    groups = {}
    for r in recs:
        groups.setdefault(r.get("role") or "?", []).append(r["id"])
    return {g: sorted(ids) for g, ids in groups.items() if len(ids) >= 2}


def _collect_query_samples(root, recs, cap=200):
    """Pull past queries from declared output paths / cache / logs; fallback to
    handoff EVIDENCE/STATUS search lines -> SHORT_CORPUS."""
    samples = []
    cand_dirs = []
    for r in recs:
        for tok in (r.get("output") or "").split(";"):
            tok = tok.strip()
            if tok and ("/" in tok) and not tok.startswith("("):
                cand_dirs.append(os.path.join(root, tok))
    # common agent-state/cache locations declared in scripts; real query
    # logs (usage-*.jsonl, hook logs, cache cards) are walked first so the
    # cap is not eaten by fallback command.log lines.
    for extra in ["var", "data/agent-state", "scripts",
                  "data/agent-handoff"]:
        cand_dirs.append(os.path.join(root, extra))
    real_src, fallback_src = [], []
    seen_files = set()
    for d in cand_dirs:
        if os.path.isfile(d):
            cand = [d]
        elif os.path.isdir(d):
            cand = []
            for dp, dn, fn in os.walk(d):
                dn[:] = [x for x in dn if x not in {".git", "node_modules"}]
                for f in fn:
                    if f.endswith((".jsonl", ".log")) or \
                            (f.endswith(".json") and "cache" in dp):
                        cand.append(os.path.join(dp, f))
        else:
            continue
        for p in cand:
            base = os.path.basename(p)
            if base.startswith("usage-") or "hook" in base:
                real_src.append(p)
            else:
                fallback_src.append(p)
    n_real = 0
    for p in real_src + fallback_src:
        is_real = p in set(real_src)
        k = os.path.normcase(p)
        if k in seen_files:
            continue
        seen_files.add(k)
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if len(samples) >= cap:
                        break
                    line = line.strip()
                    if not line or not QUERY_RE.search(line):
                        continue
                    q = None
                    try:
                        obj = json.loads(line)
                        for key in ("query", "question", "q", "text",
                                    "ephemeralMessage"):
                            if isinstance(obj, dict) and obj.get(key):
                                q = str(obj[key])
                                break
                    except (json.JSONDecodeError, ValueError):
                        pass
                    if q is None:
                        q = line
                    q = mask_secrets(q)[:200]
                    samples.append({"source": os.path.relpath(p, root)
                                    .replace("\\", "/"), "q": q,
                                    "kind": "query-log" if is_real
                                    else "fallback-line"})
                    if is_real:
                        n_real += 1
        except OSError:
            continue
        if len(samples) >= cap:
            break
    return samples, n_real


def scan(root):
    root = os.path.abspath(root)
    sources = []
    sources += _scan_rag_yml(root)
    sources += _scan_api_routing(root)
    sources += _scan_scripts(root)
    sources += _scan_skills(root)
    sources += _scan_wiki_and_spec(root)
    overlaps = _overlap_groups(sources)
    return {"generated_kst": datetime.datetime.now(KST)
            .strftime("%Y-%m-%d %H:%M KST"),
            "sources": sources, "overlaps": overlaps,
            "summary": {"count": len(sources),
                        "kinds": _count(sources, "kind"),
                        "costs": _count(sources, "cost_class"),
                        "overlap_groups": len(overlaps)}}


def _count(recs, key):
    out = {}
    for r in recs:
        out[r.get(key) or "?"] = out.get(r.get(key) or "?", 0) + 1
    return dict(sorted(out.items()))


def _md(res):
    s = res["summary"]
    out = ["# SEARCH.md - search info source map (docopt P2, %s)" %
           res["generated_kst"], "",
           "| id | kind | cost | role | caps/governance | output | evidence |",
           "|---|---|---|---|---|---|---|"]
    for r in res["sources"]:
        caps = (r.get("caps") or "").replace("|", "/")
        outp = (r.get("output") or "").replace("|", "/")
        out.append("| %s | %s | %s | %s | %s | %s | %s |" %
                   (r["id"], r["kind"], r["cost_class"], r.get("role", "?"),
                    caps[:80], outp[:60], r["evidence"]))
    out += ["", "## overlap groups (same-job duplicates for P4)"]
    for g, ids in sorted(res["overlaps"].items()):
        out.append("- **%s** (%d): %s" % (g, len(ids), ", ".join(ids)))
    out += ["", "## summary",
            "- sources: %d | kinds: %s | costs: %s | overlap groups: %d" %
            (s["count"], s["kinds"], s["costs"], s["overlap_groups"]),
            "- blanks: fields left empty = not found in source (not hidden)"]
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--out", default=None)
    ap.add_argument("--md", default=None)
    ap.add_argument("--samples", default=None)
    ap.add_argument("--sample-cap", type=int, default=200)
    a = ap.parse_args(argv)
    res = scan(a.root)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    print("search_inventory: sources=%d kinds=%s overlaps=%d" %
          (res["summary"]["count"], res["summary"]["kinds"],
           res["summary"]["overlap_groups"]))
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    if a.md:
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(_md(res))
    if a.samples:
        samples, n_real = _collect_query_samples(a.root, res["sources"],
                                               a.sample_cap)
        with open(a.samples, "w", encoding="utf-8") as f:
            f.write(json.dumps({"_meta": True, "real_query_lines": n_real,
                                "SHORT_CORPUS": len(samples) - n_real},
                               ensure_ascii=False) + "\n")
            for s in samples:
                f.write(json.dumps(s, ensure_ascii=False) + "\n")
        print("query_samples: %d (real=%d, fallback=%d)" %
              (len(samples), n_real, len(samples) - n_real))
    return 0


if __name__ == "__main__":
    sys.exit(main())
