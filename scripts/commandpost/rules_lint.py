# rules_lint.py — cleanup-20261024 brief D. Read-only one-line rule linter.
# Checks: (a) skills frontmatter, (b) stale restart-restriction phrases,
# (c) agents_md_budget check, (d) DOT_MEMORY_PACK presence.
# Usage: python -B scripts/commandpost/rules_lint.py [--verbose] [--json]
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

ROOT = Path(__file__).resolve().parents[2]
FM_RE = re.compile(r"^---\n(.*?)\n---\n", re.S)

# Forbidden restart-restriction phrases. Written split so this file's own
# lines never contain a contiguous forbidden literal (self-scan safe).
FORBIDDEN = [
    "18180 " "무단 재기동",
    "18180 " "재기동 금지",
    "no " "18180 restart",
    "Request-" "Reload",
    "30분에 " "1회",
    "restart " "owner",
    "재기동 " "소유자",
    "CLAIM " "before restart",
    "announce " "before restart",
    "재기동 " "공지",
    "RELOAD_" "WINDOW",
    "no " "main18180",
    "18180 restart " "prohibited",
    "unauthorized " "restart",
]
LINE_OK_MARKS = ("SUPERSEDED", "[FREE-ACCESS-OK]")
PATH_SKIP_RE = re.compile(
    r"(?i)(DEMO1-RULE-SUPERSEDE-LEDGER\.md|\.bak|var[\\/]|"
    r"data[\\/]agent-handoff[\\/]codex-autonomy[\\/])"
)


def check_one_skill(path: Path):
    text = path.read_bytes().decode("utf-8-sig").replace("\r\n", "\n")
    m = FM_RE.match(text)
    if not m:
        return "nofence"
    if yaml is None:
        return "ok"  # fence present; full validation needs PyYAML
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return "yaml"
    if not isinstance(data, dict):
        return "yaml"
    name, desc = data.get("name"), data.get("description")
    if not isinstance(name, str) or not isinstance(desc, str):
        return "missingkey"
    if name != path.parent.name:
        return "name-mismatch"
    return "ok"


def check_skills(root: Path):
    base = root / ".agents" / "skills"
    results = {}
    for d in sorted(p for p in base.iterdir() if p.is_dir()):
        f = d / "SKILL.md"
        results[d.name] = "nofile" if not f.is_file() else check_one_skill(f)
    ok = sum(1 for v in results.values() if v == "ok")
    return ok, len(results), {k: v for k, v in results.items() if v != "ok"}


def scan_targets(root: Path):
    files = [root / "AGENTS.md"]
    files += sorted((root / "docs" / "agents-rules").glob("*.md"))
    files += sorted((root / ".agents" / "skills").rglob("SKILL.md"))
    files += [root / ".agents" / "skills" / "INDEX.md"]
    files += [root / "data" / "agent-queue" / "devin.md"]
    for ext in ("*.ps1", "*.py", "*.bat"):
        files += sorted((root / "scripts").rglob(ext))
    return [f for f in files if f.is_file() and not PATH_SKIP_RE.search(str(f))]


def scan_stale(root: Path):
    hits = []
    low = [p.lower() for p in FORBIDDEN]
    for f in scan_targets(root):
        rel = f.relative_to(root)
        for i, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if any(m in line for m in LINE_OK_MARKS):
                continue
            ll = line.lower()
            for j, p in enumerate(low):
                if p in ll:
                    hits.append((str(rel), i, FORBIDDEN[j]))
    return hits


def check_budget(root: Path):
    script = root / "scripts" / "agents_md_budget.py"
    if not script.is_file():
        return None
    r = subprocess.run(
        [sys.executable, "-B", str(script), "check"],
        cwd=str(root), capture_output=True, text=True, timeout=120,
    )
    return r.returncode == 0


def check_pack(root: Path):
    pack = root / "data" / "agent-handoff" / "DOT_MEMORY_PACK.md"
    agents = root / "AGENTS.md"
    block = agents.is_file() and "BEGIN DOT-MEMORY-PACK" in agents.read_text(
        encoding="utf-8", errors="replace"
    )
    return pack.is_file() and bool(block)


def run_checks(root: Path, with_budget: bool = True):
    ok, total, fails = check_skills(root)
    stale = scan_stale(root)
    budget = check_budget(root) if with_budget else None
    pack = check_pack(root)
    return {
        "skills_ok": ok,
        "skills_total": total,
        "skills_fail": fails,
        "stale": stale,
        "budget": budget,
        "pack": pack,
    }


def fmt(res):
    budget = "ok" if res["budget"] else "fail" if res["budget"] is False else "skip"
    pack = "ok" if res["pack"] else "missing"
    allok = (
        res["skills_ok"] == res["skills_total"]
        and not res["stale"]
        and res["budget"] is not False
        and res["pack"]
    )
    verdict = "OK" if allok else "FAIL"
    return (
        f"RULES_LINT {verdict} skills={res['skills_ok']}/{res['skills_total']} "
        f"stale={len(res['stale'])} budget={budget} pack={pack}"
    ), allok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--root", default=str(ROOT))
    args = ap.parse_args()
    res = run_checks(Path(args.root))
    line, allok = fmt(res)
    if args.json:
        print(json.dumps({**res, "stale": [list(h) for h in res["stale"]],
                          "verdict": line}, ensure_ascii=False))
    else:
        print(line)
    if args.verbose:
        for k, v in res["skills_fail"].items():
            print(f"  skill-fail {k}: {v}")
        for rel, i, p in res["stale"]:
            print(f"  stale {rel}:{i}: {p}")
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main())
