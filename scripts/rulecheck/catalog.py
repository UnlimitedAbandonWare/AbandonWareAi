"""rulecheck rules catalog loader (D01 lane, 2026-11-09).

load() -> dict[id, Rule] from rules_catalog.yaml. Fail-soft: a missing or
unparseable yaml yields an empty catalog plus a RuntimeWarning - detectors
must still run on their built-in defaults (see _contract/CONTRACT.md).
Pure module: no network, no writes. stdlib + PyYAML only.
"""
from __future__ import annotations

import dataclasses
import fnmatch
import pathlib
import warnings
from typing import Dict, List, Optional

try:
    import yaml  # PyYAML (installed per contract)
except Exception:  # pragma: no cover - fail-soft
    yaml = None

ROOT = pathlib.Path(__file__).resolve().parents[2]  # ...\src
DEFAULT_PATH = pathlib.Path(__file__).resolve().parent / "rules_catalog.yaml"
SEVERITIES = ("BLOCK", "WARN", "INFO")
ID_PREFIXES = ("GUARD", "NOVA", "SECRET", "CONF", "GIT", "AGENT", "LEASE")


@dataclasses.dataclass(frozen=True)
class Rule:
    id: str                    # FAMILY-NAME, family in ID_PREFIXES
    title: str                 # one line
    severity: str              # BLOCK | WARN | INFO
    source: str                # "repo/relative/file.md:line" ('/' separators)
    applies_to: tuple          # glob list, matched on '/'-normalized repo paths
    detector: str              # det_* module name or "semantic"
    autofix: bool = False      # deterministic line-local fix exists
    rationale: str = ""        # one line
    superseded_by: str = ""    # ledger note when this rule replaced an older rule

    @property
    def source_file(self) -> str:
        return self.source.rsplit(":", 1)[0] if ":" in self.source else self.source

    @property
    def source_line(self) -> int:
        try:
            return int(self.source.rsplit(":", 1)[1])
        except (IndexError, ValueError):
            return 0


class Catalog(dict):
    """dict[id, Rule] carrying load-time metadata (path, issues)."""

    def __init__(self, *args, path: Optional[pathlib.Path] = None,
                 issues: Optional[List[str]] = None, **kw):
        super().__init__(*args, **kw)
        self.path = path
        self.issues = list(issues or [])


def _as_rule(d: dict) -> Rule:
    applies = d.get("applies_to") or []
    if isinstance(applies, str):
        applies = [applies]
    return Rule(
        id=str(d.get("id", "")).strip(),
        title=str(d.get("title", "")).strip(),
        severity=str(d.get("severity", "")).strip().upper(),
        source=str(d.get("source", "")).strip().replace("\\", "/"),
        applies_to=tuple(str(g).replace("\\", "/") for g in applies),
        detector=str(d.get("detector", "")).strip(),
        autofix=bool(d.get("autofix", False)),
        rationale=str(d.get("rationale", "")).strip(),
        superseded_by=str(d.get("superseded_by", "") or "").strip(),
    )


def load(path: Optional[pathlib.Path] = None) -> Catalog:
    """yaml -> Catalog. Missing/broken yaml -> empty Catalog + warning (fail-soft)."""
    p = pathlib.Path(path) if path else DEFAULT_PATH
    cat = Catalog(path=p)
    if yaml is None:
        cat.issues.append("yaml: PyYAML unavailable")
        warnings.warn("rules_catalog: PyYAML unavailable; empty catalog", RuntimeWarning)
        return cat
    if not p.exists():
        cat.issues.append(f"yaml: catalog file missing: {p}")
        warnings.warn(f"rules_catalog missing ({p}); empty catalog", RuntimeWarning)
        return cat
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except Exception as e:
        cat.issues.append(f"yaml: parse error: {type(e).__name__}")
        warnings.warn("rules_catalog parse error; empty catalog", RuntimeWarning)
        return cat
    for i, d in enumerate((data or {}).get("rules") or []):
        if not isinstance(d, dict):
            cat.issues.append(f"rule[{i}]: not a mapping")
            continue
        r = _as_rule(d)
        if not r.id:
            cat.issues.append(f"rule[{i}]: missing id")
            continue
        if r.id in cat:
            cat.issues.append(f"duplicate id: {r.id}")
            continue
        cat[r.id] = r
    return cat


def get(rule_id: str, catalog: Optional[Dict[str, Rule]] = None) -> Optional[Rule]:
    cat = catalog if catalog is not None else load()
    return cat.get(rule_id)


def for_file(path: str, catalog: Optional[Dict[str, Rule]] = None) -> List[Rule]:
    """Rules whose applies_to globs match a repo-relative path ('\\' normalized)."""
    cat = catalog if catalog is not None else load()
    rel = str(path).replace("\\", "/").lstrip("/")
    return [r for r in cat.values()
            if any(fnmatch.fnmatchcase(rel, g) for g in r.applies_to)]


def _field_issues(r: Rule) -> List[str]:
    """Per-rule checks incl. live-tree source file:line existence."""
    issues = []
    if r.severity not in SEVERITIES:
        issues.append(f"{r.id}: bad severity '{r.severity}'")
    if r.id.split("-", 1)[0] not in ID_PREFIXES:
        issues.append(f"{r.id}: unknown id prefix")
    if r.detector and not (r.detector.startswith("det_") or r.detector == "semantic"):
        issues.append(f"{r.id}: detector '{r.detector}' not det_*/semantic")
    if not r.applies_to:
        issues.append(f"{r.id}: empty applies_to")
    sf = ROOT / r.source_file
    if not r.source_file or not sf.exists():
        issues.append(f"{r.id}: source file missing: {r.source}")
    elif r.source_line <= 0:
        issues.append(f"{r.id}: source has no line number: {r.source}")
    else:
        with sf.open("r", encoding="utf-8", errors="replace") as fh:
            n = sum(1 for _ in fh)
        if r.source_line > n:
            issues.append(
                f"{r.id}: source line {r.source_line} > {n} in {r.source_file}")
    return issues


def validate(cat: Optional[Dict[str, Rule]] = None,
             path: Optional[pathlib.Path] = None) -> List[str]:
    """Return issue strings ([] = clean). Checks duplicate ids and field validity
    on every raw yaml entry (dropped dups included), and that every rule.source
    file:line exists in the live tree."""
    p = pathlib.Path(path) if path else getattr(cat, "path", None) or DEFAULT_PATH
    if cat is None:
        cat = load(p)
    issues = list(getattr(cat, "issues", []))
    raw_checked = False
    if yaml is not None and pathlib.Path(p).exists():
        try:
            data = yaml.safe_load(pathlib.Path(p).read_text(encoding="utf-8"))
            raw_rules = (data or {}).get("rules") or []
            raw_checked = isinstance(raw_rules, list)
            seen, dups = set(), set()
            for d in raw_rules:
                if not isinstance(d, dict):
                    continue
                r = _as_rule(d)
                if r.id and r.id in seen and r.id not in dups:
                    issues.append(f"duplicate id: {r.id}")
                    dups.add(r.id)
                seen.add(r.id)
                issues.extend(_field_issues(r))
        except Exception:
            raw_checked = False  # load() already recorded the parse issue
    if not raw_checked:
        for r in cat.values():
            issues.extend(_field_issues(r))
    out, seen_i = [], set()
    for i in issues:
        if i not in seen_i:
            seen_i.add(i)
            out.append(i)
    return out
