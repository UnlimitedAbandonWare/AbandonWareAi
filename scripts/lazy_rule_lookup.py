"""lazy_rule_lookup.py -- quick keyword/filename lookup over coding rules.

Reads only docs/agents-rules/coding-rules/QUICK_SUMMARY.json (<2KB) and never
loads the full rule markdown. Usage:
  --query/-q TEXT   keyword(s), AND-matched case-insensitive over id, cat,
                    src, keys, targets, constraint
  --file/-f  NAME   match rules whose target glob or src covers NAME
                    (cat=common rules with target "*" always match)
  --all             print every rule (default when no selector given)
  --json            emit the matched rule objects as JSON
Exit 0 on a successful query (even with zero hits), 1 if the summary file
cannot be loaded, 2 on argparse usage errors.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent.parent
SUMMARY = ROOT / "docs" / "agents-rules" / "coding-rules" / "QUICK_SUMMARY.json"


def load_rules(path=SUMMARY):
    """Return (rules, error). error is None on success."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [], "cannot load summary {0}: {1}".format(path, exc)
    return data.get("rules", []), None


def _haystack(rule):
    parts = [rule.get("id", ""), rule.get("cat", ""), rule.get("src", ""),
             rule.get("constraint", "")]
    parts += rule.get("keys", []) + rule.get("targets", [])
    return " ".join(str(p) for p in parts).lower()


def match_query(rules, query):
    """AND-match every whitespace-separated term over each rule's haystack."""
    terms = [t.lower() for t in query.split() if t.strip()]
    if not terms:
        return list(rules)
    return [r for r in rules if all(t in _haystack(r) for t in terms)]


def match_file(rules, name):
    """Match rules covering NAME via src, exact/substring target, /** glob, or '*'."""
    name = name.lower().replace("\\", "/")
    hits = []
    for r in rules:
        cands = [r.get("src", "")] + list(r.get("targets", []))
        for cand in cands:
            c = str(cand).lower().replace("\\", "/")
            if not c:
                continue
            if c == "*" or (c.endswith("/**") and name.startswith(c[:-3])):
                hits.append(r)
                break
            if c in name or name in c or name.endswith(c):
                hits.append(r)
                break
    return hits


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Lazy lookup over coding-rules QUICK_SUMMARY.json")
    ap.add_argument("--query", "-q", help="keyword(s), AND-matched")
    ap.add_argument("--file", "-f", help="filename/path to match against rule targets")
    ap.add_argument("--all", action="store_true", help="print all rules")
    ap.add_argument("--json", action="store_true", help="emit JSON")
    args = ap.parse_args(argv)

    rules, err = load_rules()
    if err:
        print(err, file=sys.stderr)
        return 1

    if args.all or not (args.query or args.file):
        hits = rules
    else:
        hits = match_query(rules, args.query) if args.query else []
        if args.file:
            ids = {r.get("id") for r in hits}
            hits += [r for r in match_file(rules, args.file)
                     if r.get("id") not in ids]

    if args.json:
        print(json.dumps(hits, ensure_ascii=False, indent=2))
    else:
        if not hits:
            print("no rules matched")
        for r in hits:
            print("[{0}] {1} ({2})".format(r.get("cat", "?"), r.get("id", "?"),
                                          r.get("src", "?")))
            print("  targets: {0}".format(", ".join(r.get("targets", []))))
            print("  rule: {0}".format(r.get("constraint", "")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
