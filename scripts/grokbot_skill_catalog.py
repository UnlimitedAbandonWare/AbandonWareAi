#!/usr/bin/env python3
# scripts/grokbot_skill_catalog.py
"""
GrokBot recipe / skill catalog (read-only, $0 local).

Indexes the live GrokBot handover pack (HANDOVER.md + recipe files) so an
agent can pull just the one recipe that matches an intent instead of
loading the whole pack. The pack location resolves through
PACK_DIR_CANDIDATES — first existing directory wins; live home is
`agent-prompts/devin-agy-grokbot-upgrade-20261002/handover` (the legacy
`.agents/skills/demo1-agy-directive-writer/references/grokbot-current/`
pack was retired 2026-11).

Usage:
  python -B scripts/grokbot_skill_catalog.py list            # table of recipes
  python -B scripts/grokbot_skill_catalog.py match "<kw>"    # best recipe + core steps
  python -B scripts/grokbot_skill_catalog.py show <name>     # one recipe, fuller view
  python -B scripts/grokbot_skill_catalog.py --json list|match ...
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
# [WHY 2026-11-26] 레거시 grokbot-current 팩 폐기(archive) — 라이브 팩은
# agent-prompts/devin-agy-grokbot-upgrade-20261002/handover 이다.
# 후보를 순서대로 확인해 첫 존재 dir를 쓰고, 모두 없으면 첫 후보를 돌려줘
# 빈 카탈로그로 fail-soft 한다.
PACK_DIR_CANDIDATES = (
    os.path.join(ROOT, "agent-prompts", "devin-agy-grokbot-upgrade-20261002",
                 "handover"),
    os.path.join(ROOT, ".agents", "skills", "demo1-agy-directive-writer",
                 "references", "grokbot-current"),
    os.path.join(ROOT, ".agents", "skills", "demo1-agy-directive-writer",
                 "references"),
)


def _resolve_pack_dir(candidates=PACK_DIR_CANDIDATES):
    for cand in candidates:
        if os.path.isdir(cand):
            return cand
    return candidates[0]


PACK_DIR = _resolve_pack_dir()
HANDOVER = os.path.join(PACK_DIR, "HANDOVER.md")
# [WHY 2026-11-11] uaw-dynamic-skill-bridge: 레시피 정적 점수에 볼츠만 동적
# 가중치를 결합하는 계수 (p * 후보수 * 계수 → 균등 분포 시 계수만큼 가산).
UAW_BLEND = 3.0


def _uaw_weights(names):
    """UAW 브릿지에서 스킬/레시피별 볼츠만 확률을 가져온다 (fail-soft -> {})."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import uaw_dynamic_skill_bridge as uaw
        r = uaw.rank_skills(list(names), root=ROOT)
        return {n: (v or {}).get("p", 0.0)
                for n, v in (r.get("scores") or {}).items()}
    except Exception:
        return {}


def _read(path):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except Exception:
        return ""


def _frontmatter(text):
    """Parse `---\\nkey: value\\n---` frontmatter; returns (dict, body)."""
    m = re.match(r"\A\s*---\s*\n(.*?)\n---\s*\n", text, re.S)
    if not m:
        return {}, text
    fm = {}
    for line in m.group(1).splitlines():
        kv = re.match(r"([A-Za-z_-]+)\s*:\s*(.*)", line)
        if kv:
            fm[kv.group(1).strip()] = kv.group(2).strip()
    return fm, text[m.end():]


def _sections(body):
    """Split markdown body on `## ` headings -> [{heading, preview, lines}].
    Headings inside ``` fences (brief templates) are not sections."""
    secs, cur, in_fence = [], None, False
    for line in body.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            if cur is not None:
                cur["lines"].append(line)
            continue
        h = re.match(r"^##\s+(.+?)\s*$", line) if not in_fence else None
        if h:
            if cur:
                secs.append(cur)
            cur = {"heading": h.group(1), "lines": []}
        elif cur is not None:
            cur["lines"].append(line)
    if cur:
        secs.append(cur)
    for s in secs:
        preview = next((l.strip() for l in s["lines"]
                        if l.strip() and not l.strip().startswith(("|", "```"))), "")
        s["preview"] = re.sub(r"\*\*", "", preview)[:160]
        del s["lines"]
    return secs


def _triggers(handover_text):
    """HANDOVER.md request-type table: `| "user says" | action | recipe.md |`."""
    trig = {}
    for line in handover_text.splitlines():
        if not line.strip().startswith("|") or ".md" not in line:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 3:
            continue
        target = cells[-1]
        for fname in re.findall(r"[\w.-]+\.md", target):
            trig.setdefault(fname, [])
            for q in re.findall(r"[\"“]([^\"”]+)[\"”]", cells[0]):
                trig[fname].append(q)
            if not trig[fname] and cells[0] and not cells[0].startswith("---"):
                trig[fname].append(cells[0])
    return trig


def parse_recipe(path, triggers=None):
    text = _read(path)
    if not text:
        return None
    fm, body = _frontmatter(text)
    fname = os.path.basename(path)
    title = ""
    for line in body.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
            break
    return {
        "name": fm.get("name") or fname.replace(".md", ""),
        "file": fname,
        "path": path,
        "title": title,
        "description": fm.get("description") or "",
        "triggers": (triggers or {}).get(fname, []),
        "sections": _sections(body),
    }


def load_catalog(pack_dir=None):
    """Load every recipe (*.md except HANDOVER.md) in the pack.

    Recipes the HANDOVER.md routing table still points at but whose files
    are absent are kept as `missing` stubs so match()/list can report
    "retired" instead of hiding the route."""
    pack = pack_dir or PACK_DIR
    triggers = _triggers(_read(os.path.join(pack, "HANDOVER.md")))
    recipes = []
    if not os.path.isdir(pack):
        return recipes
    seen = set()
    for fname in sorted(os.listdir(pack)):
        if not fname.endswith(".md") or fname == "HANDOVER.md":
            continue
        rec = parse_recipe(os.path.join(pack, fname), triggers)
        if rec:
            seen.add(fname)
            recipes.append(rec)
    for fname in sorted(set(triggers) - seen - {"HANDOVER.md"}):
        recipes.append({
            "name": fname[:-3] if fname.endswith(".md") else fname,
            "file": fname,
            "path": os.path.join(pack, fname),
            "title": "(retired — HANDOVER.md routing table references it, "
                     "but the file is absent from the pack)",
            "description": "",
            "triggers": triggers.get(fname, []),
            "sections": [],
            "missing": True,
        })
    return recipes


def match(query, catalog=None, limit=1):
    """Score recipes for a free-text intent; returns ranked list (best first)."""
    catalog = list(catalog) if catalog is not None else load_catalog()
    q_terms = [t for t in re.split(r"\s+", (query or "").lower()) if t]
    # Shared descriptions list supported agents/CLIs, not distinct task intent.
    # Keep distinctive description keywords and existing title/trigger evidence.
    description_matches = {
        t: sum(t in rec["description"].lower() for rec in catalog)
        for t in set(q_terms)
    }
    scored = []
    for rec in catalog:
        hay_name = (rec["name"] + " " + rec["title"]).lower()
        hay_trig = " ".join(rec["triggers"]).lower()
        hay_desc = rec["description"].lower()
        hay_head = " ".join(s["heading"] for s in rec["sections"]).lower()
        score = 0
        ql = (query or "").lower().strip()
        if ql and ql in hay_trig:
            score += 6
        for t in q_terms:
            if t in hay_name:
                score += 3
            if t in hay_trig:
                score += 2
            if t in hay_desc and description_matches[t] == 1:
                score += 2
            if t in hay_head:
                score += 1
        if score:
            scored.append((score, rec))
    # [WHY 2026-11-11] 세션 안정성·성공 확률이 높은 스킬 레시피 우선 랭킹:
    # UAW 볼츠만 동적 가중치를 정적 점수에 결합한다 (fail-soft 시 정적만).
    weights = _uaw_weights([r["name"] for _, r in scored])
    if weights:
        n = len(scored)
        scored = [(s + weights.get(r["name"], 0.0) * n * UAW_BLEND, r)
                  for s, r in scored]
    scored.sort(key=lambda x: (-x[0], x[1]["name"]))
    return [r for _, r in scored[:limit]]


def format_recipe(rec, full=False):
    """Compact core-procedure view (or fuller view when full=True)."""
    lines = [f"### {rec['name']}  (`{rec['file']}`)", rec["title"] or ""]
    if rec["description"]:
        lines.append(f"use: {rec['description']}")
    if rec["triggers"]:
        lines.append("user says: " + " | ".join(rec["triggers"][:3]))
    lines.append("steps:")
    for s in rec["sections"][: (12 if full else 6)]:
        lines.append(f"  - {s['heading']}" + (f" — {s['preview'][:100]}" if s["preview"] else ""))
    return "\n".join(lines)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="GrokBot recipe/skill catalog")
    parser.add_argument("command", choices=("list", "match", "show"))
    parser.add_argument("arg", nargs="?", default="", help="keyword (match) or name (show)")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    catalog = load_catalog()
    if args.command == "list":
        # [WHY 2026-11-11] UAW 동적 가중치로 세션 안정성 높은 레시피를 위로.
        weights = _uaw_weights([r["name"] for r in catalog])
        if weights:
            for r in catalog:
                r["uawScore"] = weights.get(r["name"], 0.0)
            catalog = sorted(catalog, key=lambda r: (-r["uawScore"], r["name"]))
        if args.as_json:
            print(json.dumps([{**{k: r[k] for k in ("name", "file", "title", "triggers")},
                               **({"uawScore": r["uawScore"]} if "uawScore" in r else {}),
                               **({"missing": True} if r.get("missing") else {})}
                              for r in catalog], ensure_ascii=False, indent=1))
            return 0
        retired = sum(1 for r in catalog if r.get("missing"))
        suffix = f", {retired} retired/absent" if retired else ""
        print(f"# GrokBot recipe catalog ({len(catalog)} recipes{suffix})")
        for r in catalog:
            trig = r["triggers"][0][:42] if r["triggers"] else ""
            mark = " [retired]" if r.get("missing") else ""
            print(f"- {r['name']:<32} {trig:<44} {r['file']}{mark}")
        return 0

    if args.command == "match":
        hits = match(args.arg, catalog)
        if args.as_json:
            print(json.dumps(hits, ensure_ascii=False, indent=1))
            return 0
        if not hits:
            print(f"(no recipe matched '{args.arg}') — run `list` to see all")
            return 2
        print(format_recipe(hits[0]))
        return 0

    # show
    for r in catalog:
        if args.arg and (args.arg in r["name"] or args.arg in r["file"]):
            print(format_recipe(r, full=True))
            return 0
    print(f"(recipe '{args.arg}' not found)")
    return 2


if __name__ == "__main__":
    sys.exit(main())
