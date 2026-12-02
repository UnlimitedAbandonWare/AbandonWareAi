#!/usr/bin/env python3
"""codex_context_budget.py — measure the fixed per-run context cost of Codex.

Aggregates, per item, bytes and estimated tokens for:
  - project AGENTS.md and the global ~/.codex/AGENTS.md
  - every discovered SKILL.md frontmatter description across the skill roots
    Codex actually lists (r0..r7 style: ~/.codex/skills, ~/.agents/skills,
    ~/.codex/skills/.system, plugin caches, repo .agents/skills)
  - the rendered model-visible skills list (``- name: desc (file: rX/path)``)
    versus the ~2% skills context budget (2% of the model context window)
  - AGENTS.md BEGIN/END marker balance and ``docs/agents-rules/*.md`` pointers
  - other repo-relative path references in AGENTS.md / INDEX.md that do not
    exist on disk

Usage:
    python -B scripts/codex_context_budget.py [--root .] [--json] [--top 30]

Token counts are estimates: ~0.25 tok/ASCII char, ~0.8 tok/non-ASCII char.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import io
if sys.stdout and hasattr(sys.stdout, "buffer"):
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    except Exception:
        pass
if sys.stderr and hasattr(sys.stderr, "buffer"):
    try:
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    except Exception:
        pass
from pathlib import Path

CTX_WINDOW_DEFAULT = 272000
SKILLS_BUDGET_PCT = 0.02
DESC_CLAMP = 64  # rendered description length cap observed in codex debug prompt-input

FRONT_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n", re.S)
NAME_RE = re.compile(r"^name:\s*[\"']?([^\"'\r\n]+)[\"']?\s*$", re.M)
DESC_RE = re.compile(r"^description:\s*(.*)$", re.M)
BEGIN_RE = re.compile(r"<!--\s*BEGIN\s+([A-Za-z0-9_.-]+)\s*-->")
END_RE = re.compile(r"<!--\s*END\s+([A-Za-z0-9_.-]+)\s*-->")
RULE_PTR_RE = re.compile(r"docs/agents-rules/[A-Za-z0-9_.-]+\.md")
PATH_REF_RE = re.compile(r"`((?:docs|scripts|\.agents|agent-prompts|configs|data|tools)/[A-Za-z0-9_\-./\\]+?)`")


def est_tokens(text: str) -> int:
    """Rough blended estimate: ASCII ~4 chars/tok, CJK etc. ~1.25 chars/tok."""
    if not text:
        return 0
    ascii_n = sum(1 for c in text if ord(c) < 128)
    other = len(text) - ascii_n
    return int(ascii_n / 4.0 + other / 1.25 + 0.5)


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def parse_frontmatter(text: str):
    """Return (meta_dict_or_None, body). meta=None means missing frontmatter."""
    m = FRONT_RE.match(text)
    if not m:
        return None, text
    meta_text = m.group(1)
    meta = {}
    name = NAME_RE.search(meta_text)
    desc = DESC_RE.search(meta_text)
    if name:
        meta["name"] = name.group(1).strip()
    if desc:
        meta["description"] = desc.group(1).strip().strip('"').strip("'")
    return meta, text[m.end():]


def skill_dirs(root: Path, cache_mode: bool):
    """Yield (rendered_path_prefix, name_dir, skill_md) for roots.

    Normal roots: <root>/<name>/SKILL.md.
    Cache roots (plugins cache): SKILL.md may sit anywhere below; the rendered
    path is the path relative to the cache root.
    """
    if not root.is_dir():
        return
    if not cache_mode:
        for child in sorted(root.iterdir()):
            md = child / "SKILL.md"
            if child.is_dir() and md.is_file():
                yield child.name, child, md
    else:
        for md in sorted(root.rglob("SKILL.md")):
            rel = md.parent.relative_to(root).as_posix()
            yield rel, md.parent, md


def discover_roots(repo_root: Path, home: Path):
    """Return ordered [(label, abs_root, cache_mode)] mirroring codex r0..r7."""
    roots = [
        ("r0", home / ".codex" / "skills", False),
        ("r1", home / ".agents" / "skills", False),
        ("r2", home / ".codex" / "skills" / ".system", False),
    ]
    cache = home / ".codex" / "plugins" / "cache"
    plugin_roots = set()
    if cache.is_dir():
        for md in sorted(cache.rglob("SKILL.md")):
            rel = md.parent.relative_to(cache).as_posix()
            parts = rel.split("/")
            if "skills" in parts:
                idx = parts.index("skills")
                plugin_roots.add(cache.joinpath(*parts[: idx + 1]))
            else:
                plugin_roots.add(cache / parts[0])
    for i, root in enumerate(sorted(plugin_roots, key=str)):
        roots.append((f"r{3 + i}", root, True))
    roots.append(("r7", repo_root / ".agents" / "skills", False))
    return roots


def analyze(root: Path, home: Path = None):
    repo_root = root.resolve()
    home = Path(home) if home else Path(os.path.expanduser("~"))
    items = []          # (kind, label, bytes, est_tokens, extra)
    issues = []         # (severity, kind, label, detail)
    skills = []         # dict(label, root_label, dir, name, desc, desc_chars, missing)

    # --- AGENTS.md files -------------------------------------------------
    agents = [
        ("project_agents", repo_root / "AGENTS.md"),
        ("global_agents", home / ".codex" / "AGENTS.md"),
    ]
    for kind, p in agents:
        if p.is_file():
            b = p.stat().st_size
            items.append((kind, str(p), b, est_tokens(read_text(p)), ""))
        else:
            issues.append(("warn", "missing-file", str(p), "AGENTS.md not found"))

    # --- skills ----------------------------------------------------------
    roots = discover_roots(repo_root, home)
    names_seen = {}
    for label, rroot, cache_mode in roots:
        for rel, sdir, md in skill_dirs(rroot, cache_mode):
            raw = read_text(md)
            meta, _ = parse_frontmatter(raw)
            name = sdir.name
            desc = ""
            if meta is None:
                issues.append(("error", "frontmatter-missing", f"{label}:{rel}",
                               "no --- frontmatter block"))
            else:
                name = meta.get("name") or sdir.name
                desc = meta.get("description") or ""
                if "name" not in meta:
                    issues.append(("warn", "frontmatter-no-name", f"{label}:{rel}", ""))
                if "description" not in meta:
                    issues.append(("warn", "frontmatter-no-desc", f"{label}:{rel}", ""))
            key = name.strip().lower()
            if key in names_seen:
                issues.append(("warn", "duplicate-name", name,
                               f"also at {names_seen[key]}"))
            else:
                names_seen[key] = f"{label}:{rel}"
            skills.append({
                "root": label, "dir": rel, "name": name, "desc": desc,
                "desc_chars": len(desc), "missing_front": meta is None,
                "bytes": md.stat().st_size,
            })

    rendered_skills_chars = 0
    for s in skills:
        desc = s["desc"][:DESC_CLAMP]
        line = f"- {s['name']}: {desc} (file: {s['root']}/{s['dir']}/SKILL.md)"
        rendered_skills_chars += len(line) + 1
        s["rendered_chars"] = len(line) + 1
        items.append(("skill", f"{s['root']}:{s['dir']}",
                      s["bytes"], est_tokens(s["desc"]), f"render={s['rendered_chars']}"))

    # --- indexes ---------------------------------------------------------
    for p in (repo_root / ".agents" / "skills" / "INDEX.md",
              repo_root / ".agents" / "skills-intent-index.yaml",
              repo_root / ".agents" / "skills" / "semantic-catalog.yaml"):
        if p.is_file():
            b = p.stat().st_size
            items.append(("index", str(p.relative_to(repo_root)), b, est_tokens(read_text(p)), ""))

    # --- AGENTS.md pointer / marker checks --------------------------------
    proj_agents = repo_root / "AGENTS.md"
    if proj_agents.is_file():
        text = read_text(proj_agents)
        begins = BEGIN_RE.findall(text)
        ends = set(END_RE.findall(text))
        for bid in begins:
            if bid not in ends:
                issues.append(("warn", "marker-unclosed", bid, "BEGIN without END"))
        for eid in ends:
            if eid not in set(begins):
                issues.append(("warn", "marker-orphan-end", eid, "END without BEGIN"))
        for ptr in sorted(set(RULE_PTR_RE.findall(text))):
            if not (repo_root / ptr).is_file():
                issues.append(("error", "pointer-missing", ptr, "referenced in AGENTS.md"))
        for ref in sorted(set(PATH_REF_RE.findall(text))):
            norm = ref.replace("\\", "/")
            if not (repo_root / norm).exists():
                issues.append(("info", "path-missing", norm, "referenced in AGENTS.md"))
        # per-block byte table
        lines = text.splitlines()
        cur_id, cur_start = None, 0
        for i, ln in enumerate(lines):
            mb = BEGIN_RE.search(ln)
            if mb:
                cur_id, cur_start = mb.group(1), i
            me = END_RE.search(ln)
            if me and cur_id == me.group(1):
                block = "\n".join(lines[cur_start:i + 1])
                items.append(("agents-block", cur_id, len(block.encode("utf-8")),
                              est_tokens(block), ""))
                cur_id = None

    # --- rules docs -------------------------------------------------------
    rules_dir = repo_root / "docs" / "agents-rules"
    if rules_dir.is_dir():
        for f in sorted(rules_dir.glob("*.md")):
            items.append(("rule-doc", f.name, f.stat().st_size,
                          est_tokens(read_text(f)), ""))

    # --- totals -----------------------------------------------------------
    skills_tok_full = sum(est_tokens(f"- {s['name']}: {s['desc']} (file: {s['root']}/{s['dir']}/SKILL.md)")
                          for s in skills)
    skills_tok_clamped = sum(est_tokens(f"- {s['name']}: {s['desc'][:DESC_CLAMP]} (file: {s['root']}/{s['dir']}/SKILL.md)")
                             for s in skills)
    budget_tokens = int(CTX_WINDOW_DEFAULT * SKILLS_BUDGET_PCT)
    report = {
        "root": str(repo_root),
        "ctx_window": CTX_WINDOW_DEFAULT,
        "skills_budget_tokens": budget_tokens,
        "skills": {
            "count": len(skills),
            "listed_chars": rendered_skills_chars,
            "est_tokens_full_desc": skills_tok_full,
            "est_tokens_clamped": skills_tok_clamped,
            "over_budget_full": skills_tok_full > budget_tokens,
            "over_budget_clamped": skills_tok_clamped > budget_tokens,
            "missing_frontmatter": [f"{s['root']}:{s['dir']}" for s in skills if s["missing_front"]],
        },
        "items": sorted(
            [{"kind": k, "label": l, "bytes": b, "est_tokens": t, "note": n}
             for k, l, b, t, n in items],
            key=lambda x: -x["est_tokens"]),
        "issues": [{"severity": s, "kind": k, "label": l, "detail": d}
                   for s, k, l, d in issues],
    }
    return report


def print_table(rep, top):
    print(f"root: {rep['root']}")
    sk = rep["skills"]
    print(f"skills: {sk['count']}  listed_chars={sk['listed_chars']}  "
          f"est_tok(full)={sk['est_tokens_full_desc']}  "
          f"est_tok(clamped)={sk['est_tokens_clamped']}  "
          f"budget={rep['skills_budget_tokens']}  "
          f"over_full={sk['over_budget_full']}  over_clamped={sk['over_budget_clamped']}")
    if sk["missing_frontmatter"]:
        print("missing frontmatter:", ", ".join(sk["missing_frontmatter"]))
    print(f"\n{'kind':<14} {'bytes':>8} {'est_tok':>8}  label")
    for it in rep["items"][:top]:
        note = f"  ({it['note']})" if it["note"] else ""
        print(f"{it['kind']:<14} {it['bytes']:>8} {it['est_tokens']:>8}  {it['label']}{note}")
    if rep["issues"]:
        print(f"\nissues ({len(rep['issues'])}):")
        for i in rep["issues"]:
            print(f"  [{i['severity']}] {i['kind']}: {i['label']} {i['detail']}".rstrip())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=".")
    ap.add_argument("--home", default=None, help="override user home (tests)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--top", type=int, default=30)
    args = ap.parse_args(argv)
    rep = analyze(Path(args.root), home=Path(args.home) if args.home else None)
    if args.json:
        json.dump(rep, sys.stdout, ensure_ascii=False, indent=2)
        print()
    else:
        print_table(rep, args.top)
    err = sum(1 for i in rep["issues"] if i["severity"] == "error")
    return 1 if err else 0


if __name__ == "__main__":
    sys.exit(main())
