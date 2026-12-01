#!/usr/bin/env python3
"""doc_inventory.py - one-pass inventory of agent-read docs + priority score v1.

docopt package P1 (ledger data/agent-handoff/devin-docopt-6c7db31a).
Read-only, stdlib + PyYAML, zero network. Scans docs/**, .agents/skills md,
AGENTS.md, configs/*.yml|yaml, data/agent-queue/*.md; classifies each file via
scripts/doc_tier_check.py load_registry/classify (import, never edits it) with a
direct-yaml fallback; emits inventory.json, TOP50.md, BASELINE.md.

Usage: python -B tools/docopt/doc_inventory.py --root . \
  --out <inventory.json> --top <TOP50.md> --baseline <BASELINE.md>
"""
import argparse
import datetime
import fnmatch
import hashlib
import json
import os
import sys

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

# ---- score v1 weights (single table, tune here only) ----
WEIGHTS = {
    "tier": {"T0": 100, "T1": 80, "T2": 50, "T3": 20, "T4": 5},
    "ref_per": 4, "ref_max": 20,
    "fresh_3d": 15, "fresh_14d": 8, "fresh_60d": 0, "stale_60d": -10,
    "tok_20k": -15, "tok_5k": -5,
    "unclassified": -5,
}

DOC_EXTS = {".md", ".txt", ".yaml", ".yml", ".html", ".css", ".js", ".cjs", ".json"}
PRUNE_DIRS = {"node_modules", ".git", "build", ".gradle", ".venv", "venv", "runs", "var"}
KST = datetime.timezone(datetime.timedelta(hours=9))

REF_INDEX_FILES = ["AGENTS.md", "docs/agents-rules/AGENTS-INDEX.md",
                   "docs/agents-rules/MAP.md", ".agents/skills/INDEX.md",
                   "docs/wiki/index.md"]
BASELINE_BUNDLE = ["AGENTS.md", "docs/agents-rules/AGENTS-INDEX.md",
                   "docs/agents-rules/MAP.md", ".agents/skills/INDEX.md",
                   "docs/wiki/index.md"]


def relpath(root, p):
    return os.path.relpath(p, root).replace("\\", "/")


def load_tier_registry(root):
    """Load doc-tier-registry.yaml; prefer doc_tier_check.load_registry, fall
    back to a direct yaml.safe_load (AUTO_DECIDED: import may fail if the
    protected script's deps move)."""
    reg_path = os.path.join(root, "docs", "agents-rules", "doc-tier-registry.yaml")
    try:
        scripts = os.path.join(root, "scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        import doc_tier_check
        return doc_tier_check.load_registry(root, reg_path)
    except Exception:
        if yaml is None:
            return {"docs": []}
        with open(reg_path, encoding="utf-8") as f:
            return yaml.safe_load(f) or {"docs": []}


def classify(reg, rp):
    """Same contract as doc_tier_check.classify: first matching docs[] row wins."""
    try:
        import doc_tier_check
        return doc_tier_check.classify(reg, rp)
    except Exception:
        pass
    for d in reg.get("docs", []):
        if fnmatch.fnmatch(rp, d["pattern"]) or fnmatch.fnmatch(os.path.basename(rp), d["pattern"]):
            return d
    return {"pattern": "*", "tier": "T2", "device": "any", "facets": "all", "why": "unclassified"}


def _walk_docs(base):
    """Walk base -> (files, errors). errors collect os.walk onerror OSErrors so a
    permission-denied subtree never kills the scan."""
    out, errs = [], []

    def onerr(e):
        errs.append(e)

    for dp, dn, fn in os.walk(base, onerror=onerr):
        dn[:] = [d for d in dn if d not in PRUNE_DIRS]
        for f in fn:
            if ".bak" in f:
                continue
            if os.path.splitext(f)[1].lower() in DOC_EXTS:
                out.append(os.path.join(dp, f))
    return out, errs


def _candidates(root):
    """Yield candidate absolute paths for every inventory target."""
    seen = set()

    def emit(p):
        k = os.path.normcase(os.path.abspath(p))
        if k not in seen and os.path.isfile(p):
            seen.add(k)
            return p
        return None

    p = emit(os.path.join(root, "AGENTS.md"))
    if p:
        yield p
    # docs/** is produced by _walk_docs in scan() (needs error collection)
    skills = os.path.join(root, ".agents", "skills")
    for dp, dn, fn in os.walk(skills):
        dn[:] = [d for d in dn if d not in PRUNE_DIRS]
        for f in fn:
            if ".bak" in f:
                continue
            if f == "SKILL.md" or (dp == skills and f.endswith(".md")):
                p = emit(os.path.join(dp, f))
                if p:
                    yield p
    cfg = os.path.join(root, "configs")
    if os.path.isdir(cfg):
        for f in sorted(os.listdir(cfg)):
            if os.path.splitext(f)[1].lower() in (".yml", ".yaml"):
                p = emit(os.path.join(cfg, f))
                if p:
                    yield p
    aq = os.path.join(root, "data", "agent-queue")
    if os.path.isdir(aq):
        for f in sorted(os.listdir(aq)):
            if f.endswith(".md"):
                p = emit(os.path.join(aq, f))
                if p:
                    yield p


def _ref_index(root):
    """basename -> mention count across the fixed index files."""
    text = []
    for rf in REF_INDEX_FILES:
        p = os.path.join(root, rf)
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                text.append(f.read())
        except OSError:
            pass
    return "\n".join(text)


def _score(item, now):
    w = WEIGHTS
    why = []
    t = item["tier"]
    s = w["tier"].get(t, 0)
    why.append(f"tier={t}:{s}")
    r = min(item["refs"] * w["ref_per"], w["ref_max"])
    if r:
        s += r
        why.append(f"refs={item['refs']}:+{r}")
    try:
        age = (now - datetime.datetime.fromisoformat(item["mtime_kst"])).days
    except Exception:
        age = 9999
    if age <= 3:
        s += w["fresh_3d"]; why.append(f"fresh<=3d:+{w['fresh_3d']}")
    elif age <= 14:
        s += w["fresh_14d"]; why.append(f"fresh<=14d:+{w['fresh_14d']}")
    elif age <= 60:
        why.append("fresh<=60d:0")
    else:
        s += w["stale_60d"]; why.append(f"stale>60d:{w['stale_60d']}")
    if item["est_tokens"] > 20000:
        s += w["tok_20k"]; why.append(f"est_tokens>20k:{w['tok_20k']}")
    elif item["est_tokens"] > 5000:
        s += w["tok_5k"]; why.append(f"est_tokens>5k:{w['tok_5k']}")
    if "unclassified" in item["flags"]:
        s += w["unclassified"]; why.append(f"unclassified:{w['unclassified']}")
    return s, " ".join(why)


def _file_item(root, path, reg, ref_text):
    rp = relpath(root, path)
    try:
        st = os.stat(path)
    except OSError:
        return None, {"path": rp, "reason": "stat-failed"}
    try:
        with open(path, "rb") as f:
            data = f.read()
    except PermissionError as e:
        return None, {"path": rp, "reason": f"PermissionError: {e}"}
    except OSError as e:
        return None, {"path": rp, "reason": str(e)}
    sha = hashlib.sha1(data).hexdigest()[:12]
    d = classify(reg, rp)
    flags = []
    base = os.path.basename(rp)
    if ".bak" in base:
        flags.append("backup")
    if "/archive" in "/" + rp or "agent-archive" in rp:
        flags.append("archive")
    if d.get("pattern") == "*":
        flags.append("unclassified")
    refs = ref_text.count(base) if base else 0
    lines = data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)
    return {
        "path": rp, "bytes": st.st_size, "lines": lines,
        "mtime_kst": datetime.datetime.fromtimestamp(st.st_mtime, KST).isoformat(timespec="seconds"),
        "sha12": sha, "tier": d.get("tier", "T2"), "device": d.get("device", "any"),
        "facets": d.get("facets", "all"), "refs": refs,
        "est_tokens": st.st_size // 3, "flags": flags,
    }, None


def scan(root):
    """Full inventory -> dict(files, skipped, summary). Pure python, no network."""
    root = os.path.abspath(root)
    reg = load_tier_registry(root)
    ref_text = _ref_index(root)
    files, skipped = [], []
    cand = list(_candidates(root))
    try:
        docs_files, walk_errs = _walk_docs(os.path.join(root, "docs"))
        for e in walk_errs:
            skipped.append({"path": getattr(e, "filename", "docs"), "reason": str(e)})
        seen = {os.path.normcase(os.path.abspath(p)) for p in cand}
        cand += [p for p in docs_files if os.path.normcase(os.path.abspath(p)) not in seen]
    except PermissionError as e:
        skipped.append({"path": "docs", "reason": str(e)})
    except OSError as e:
        skipped.append({"path": "docs", "reason": str(e)})
    by_sha = {}
    for p in cand:
        item, err = _file_item(root, p, reg, ref_text)
        if err:
            skipped.append(err)
            continue
        by_sha.setdefault(item["sha12"], []).append(item["path"])
        files.append(item)
    for paths in by_sha.values():
        if len(paths) > 1:
            for it in files:
                if it["path"] in paths:
                    it["flags"].append("dup")
    now = datetime.datetime.now(KST)
    for it in files:
        it["score"], it["why"] = _score(it, now)
    files.sort(key=lambda x: (-x["score"], x["path"]))
    tiers = {}
    for it in files:
        tiers[it["tier"]] = tiers.get(it["tier"], 0) + 1
    return {"files": files, "skipped": skipped,
            "summary": {"count": len(files), "skipped": len(skipped),
                        "tiers": dict(sorted(tiers.items())),
                        "unclassified": sum(1 for i in files if "unclassified" in i["flags"])}}


def _md_top(files, n=50):
    out = ["# TOP%d by score v1 (docopt P1, %s)" % (n, datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")),
           "", "| score | tier | est_tokens(추정) | refs | path | why |",
           "|---|---|---|---|---|---|"]
    for it in files[:n]:
        out.append("| %d | %s | %d | %d | %s | %s |" %
                   (it["score"], it["tier"], it["est_tokens"], it["refs"], it["path"], it["why"]))
    return "\n".join(out) + "\n"


def _md_baseline(res, root):
    by_path = {i["path"]: i for i in res["files"]}
    tot_b = tot_t = 0
    rows = []
    for b in BASELINE_BUNDLE:
        it = by_path.get(b)
        if it:
            tot_b += it["bytes"]; tot_t += it["est_tokens"]
            rows.append("| %s | %d | %d |" % (b, it["bytes"], it["est_tokens"]))
        else:
            rows.append("| %s | MISSING | - |" % b)
    ps = by_path.get("docs/PROJECT_STATUS.md")
    big = sorted(res["files"], key=lambda x: -x["bytes"])[:20]
    out = ["# BASELINE - 기본 읽기 묶음 + tier 분포 (docopt P1, %s)" % datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M KST"),
           "", "## 기본 읽기 묶음 (default read bundle)",
           "| file | bytes | est_tokens(추정) |", "|---|---|---|", *rows,
           "| **합계** | **%d** | **%d** |" % (tot_b, tot_t), "",
           "## PROJECT_STATUS.md",
           ("- %d bytes, %d est_tokens(추정)" % (ps["bytes"], ps["est_tokens"])) if ps else "- not found",
           "", "## tier 분포", "| tier | files |", "|---|---|"]
    for t, c in res["summary"]["tiers"].items():
        out.append("| %s | %d |" % (t, c))
    out += ["", "- unclassified('*' fallback) files: **%d**" % res["summary"]["unclassified"],
            "- explicit-tier files: **%d**" % (res["summary"]["count"] - res["summary"]["unclassified"]),
            "", "## 상위 20 큰 문서", "| bytes | est_tokens(추정) | tier | path |", "|---|---|---|---|"]
    for it in big:
        out.append("| %d | %d | %s | %s |" % (it["bytes"], it["est_tokens"], it["tier"], it["path"]))
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--out", default=None)
    ap.add_argument("--top", default=None)
    ap.add_argument("--baseline", default=None)
    a = ap.parse_args(argv)
    res = scan(a.root)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    print("doc_inventory: files=%d skipped=%d tiers=%s unclassified=%d" %
          (res["summary"]["count"], res["summary"]["skipped"],
           res["summary"]["tiers"], res["summary"]["unclassified"]))
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    if a.top:
        with open(a.top, "w", encoding="utf-8") as f:
            f.write(_md_top(res["files"]))
    if a.baseline:
        with open(a.baseline, "w", encoding="utf-8") as f:
            f.write(_md_baseline(res, a.root))
    return 0


if __name__ == "__main__":
    sys.exit(main())
