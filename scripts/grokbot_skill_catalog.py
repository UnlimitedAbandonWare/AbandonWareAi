#!/usr/bin/env python3
# scripts/grokbot_skill_catalog.py
"""
GrokBot recipe / skill catalog (read-only, $0 local).

Indexes the live GrokBot handover pack (HANDOVER.md + recipe files) so an
agent can pull just the one recipe that matches an intent instead of
loading the whole pack. The active pack is
`agent-prompts/devin-agy-grokbot-upgrade-20261002/handover`.

Usage:
  python -B scripts/grokbot_skill_catalog.py list            # table of recipes
  python -B scripts/grokbot_skill_catalog.py match "<kw>"    # best recipe + core steps
  python -B scripts/grokbot_skill_catalog.py show <name>     # one recipe, fuller view
  python -B scripts/grokbot_skill_catalog.py --json list|match ...
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PACK_DIR = os.path.join(ROOT, "agent-prompts", "devin-agy-grokbot-upgrade-20261002",
                        "handover")
MANUAL_LINK = re.compile(
    r"\[Manual\]\((\.\./\.\./\.\./\.agents/skills/([a-z0-9-]+)/SKILL\.md)\)")


def _uaw_weights(names):
    """Read usable UAW weights from one snapshot, with a static fallback."""
    try:
        directory = os.path.dirname(os.path.abspath(__file__))
        if directory not in sys.path:
            sys.path.insert(0, directory)
        import uaw_dynamic_skill_bridge as uaw
        cache = uaw.load_fresh_cache(ROOT, skill_names=names, allow_full=True)
        if cache is None or cache.get("errors"):
            return {}
        r = uaw.rank_skills(list(names), root=ROOT, precomputed=cache)
        if r.get("degraded"):
            return {}
        scores = r.get("scores") or {}
        if not all(scores.get(n, {}).get("uses", 0) > 0
                   and type(scores[n].get("p")) in (int, float)
                   and 0 <= scores[n]["p"] <= 1 for n in names):
            return {}
        # Keep the circuit order when the open recipe still has a larger probability.
        if any(scores[n].get("circuitOpen") for n in names):
            ordered = sorted(names, key=lambda n: (bool(scores[n].get("circuitOpen")),
                                                   -scores[n]["p"], n))
            return {n: 1 - i / len(ordered) for i, n in enumerate(ordered)}
        return {n: scores[n]["p"] for n in names}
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


def _request_rows(handover_text):
    """Read request phrases, descriptions and destinations from the pack table."""
    for line in handover_text.splitlines():
        if not line.strip().startswith("|") or ".md" not in line:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 3 or not cells[0] or cells[0].startswith("---"):
            continue
        yield re.findall(r'["“]([^"”]+)["”]', cells[0]) or [cells[0]], cells[1], cells[2]


def _manual_referral(pack, link, phrases, description):
    relative, name = link.groups()
    root = Path(ROOT).resolve()
    skills_root = root / ".agents" / "skills"
    path = (Path(pack) / relative).resolve()
    if path != skills_root / name / "SKILL.md":
        return None
    return {"name": name, "file": path.relative_to(root).as_posix(),
            "path": str(path), "title": name, "description": description,
            "triggers": phrases, "sections": [], "manual": True,
            "missing": not path.is_file()}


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
    """Load live recipes and verified manual referrals; inventory missing targets."""
    pack = pack_dir or PACK_DIR
    if not os.path.isdir(pack):
        return []
    frontmatter, handover = _frontmatter(_read(os.path.join(pack, "HANDOVER.md")))
    context_terms = frontmatter.get("context-terms", "").lower().split()
    triggers, recipes = {}, []
    for phrases, description, target in _request_rows(handover):
        link = MANUAL_LINK.fullmatch(target)
        if link:
            referral = _manual_referral(pack, link, phrases, description)
            if referral is not None:
                recipes.append(referral)
            continue
        destination = re.fullmatch(r"([\w.-]+\.md)(?:\s+§\w+)?", target)
        if destination:
            triggers.setdefault(destination[1], []).extend(phrases)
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
    for recipe in recipes:
        if context_terms:
            recipe["contextTerms"] = context_terms
    return recipes


def match(query, catalog=None, limit=1):
    """Score recipes for a free-text intent; returns ranked list (best first)."""
    catalog = [r for r in (catalog if catalog is not None else load_catalog())
               if not r.get("missing")]
    context = {term for rec in catalog for term in rec.get("contextTerms", ())}
    q_terms = [term for term in (query or "").lower().split() if term not in context]
    ql = " ".join(q_terms)
    if not ql:
        return []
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
    # A missing or incomplete snapshot cannot break a keyword tie.
    weights = {}
    if len({score for score, _ in scored}) < len(scored):
        names = [rec["name"] for _, rec in scored]
        evidence = _uaw_weights(names)
        if all(type(evidence.get(n)) in (int, float) and 0 <= evidence[n] <= 1
               for n in names):
            weights = evidence
    scored.sort(key=lambda x: (-x[0], -weights.get(x[1]["name"], 0), x[1]["name"]))
    return [r for _, r in scored[:limit]]


def format_recipe(rec, full=False):
    """Compact core-procedure view (or fuller view when full=True)."""
    lines = [f"### {rec['name']}  (`{rec['file']}`)", rec["title"] or ""]
    if rec["description"]:
        lines.append(f"use: {rec['description']}")
    if rec["triggers"]:
        lines.append("user says: " + " | ".join(rec["triggers"][:3]))
    if rec.get("manual") and not rec.get("missing"):
        lines.append("Manual skill: " + rec["file"])
        return "\n".join(lines)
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
        names = [r["name"] for r in catalog if not r.get("missing")]
        weights = _uaw_weights(names) if names else {}
        if weights:
            for r in catalog:
                r["uawScore"] = weights.get(r["name"], 0.0)
            catalog = sorted(catalog, key=lambda r: (-r["uawScore"], r["name"]))
        if args.as_json:
            print(json.dumps([{**{k: r[k] for k in ("name", "file", "title", "triggers")},
                               **({"uawScore": r["uawScore"]} if "uawScore" in r else {}),
                               **({"manual": True} if r.get("manual") else {}),
                               **({"missing": True} if r.get("missing") else {})}
                              for r in catalog], ensure_ascii=False, indent=1))
            return 0
        retired = sum(1 for r in catalog if r.get("missing"))
        suffix = f", {retired} retired/absent" if retired else ""
        print(f"# GrokBot recipe catalog ({len(catalog)} recipes{suffix})")
        for r in catalog:
            trig = r["triggers"][0][:42] if r["triggers"] else ""
            mark = " [retired]" if r.get("missing") else " [manual]" if r.get("manual") else ""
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
