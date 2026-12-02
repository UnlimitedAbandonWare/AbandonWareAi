"""rulecheck core contract (Grok Bot 2026-11-09, rulecheck-v1).

Shared, stdlib-only types for the demo-1 rule-violation checker.
Lanes (detectors, autofix, report, runner, semantic) import ONLY from here.
Changing this file = contract change: write a channel line first.
"""
from __future__ import annotations

import dataclasses
import importlib.util
import pathlib
import re
import subprocess
from typing import Callable, Dict, Iterable, List, Optional

SEVERITIES = ("BLOCK", "WARN", "INFO")
ROOT = pathlib.Path(__file__).resolve().parents[2]  # ...\src


@dataclasses.dataclass(frozen=True)
class Fix:
    """Deterministic, line-local fix. kind: replace_line | insert_after | delete_line."""
    kind: str
    line: int
    old: str = ""
    new: str = ""


@dataclasses.dataclass(frozen=True)
class Finding:
    rule_id: str            # id from rules_catalog.yaml, e.g. "GUARD-CITATION-REMOVED"
    severity: str           # BLOCK | WARN | INFO
    file: str               # src-relative, forward slashes
    line: int               # 1-based line in NEW text (0 = whole file / removed-only)
    message: str            # one line, never contains secret values
    fix: Optional[Fix] = None
    source: str = "static"  # static | semantic

    def to_dict(self) -> dict:
        d = dataclasses.asdict(self)
        return d


@dataclasses.dataclass
class ChangedFile:
    path: str                       # src-relative, forward slashes
    old_text: Optional[str]         # None = new file
    new_text: Optional[str]         # None = deleted file
    added_lines: Dict[int, str]     # new-file line no -> text
    removed_lines: List[str]        # removed line texts (order kept)


Detector = Callable[[List[ChangedFile]], List[Finding]]

_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def parse_unified_diff(diff_text: str) -> Dict[str, ChangedFile]:
    """Parse `git diff` unified output into ChangedFile stubs (texts filled by caller)."""
    out: Dict[str, ChangedFile] = {}
    cur: Optional[ChangedFile] = None
    new_ln = 0
    for raw in diff_text.splitlines():
        if raw.startswith("+++ "):
            p = raw[4:].strip()
            if p == "/dev/null":
                continue
            p = p[2:] if p.startswith("b/") else p
            cur = out.setdefault(p, ChangedFile(p, "", "", {}, []))
            continue
        if raw.startswith("--- "):
            continue
        m = _HUNK.match(raw)
        if m:
            new_ln = int(m.group(2))
            continue
        if cur is None:
            continue
        if raw.startswith("+"):
            cur.added_lines[new_ln] = raw[1:]
            new_ln += 1
        elif raw.startswith("-"):
            cur.removed_lines.append(raw[1:])
        elif raw.startswith(" "):
            new_ln += 1
    return out


def _git(args: List[str]) -> str:
    r = subprocess.run(["git", *args], cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return r.stdout if r.returncode == 0 else ""


def collect_changes(mode: str = "worktree", files: Optional[Iterable[str]] = None) -> List[ChangedFile]:
    """mode: worktree (git diff HEAD) | staged (git diff --cached) | files (whole files as added).
    Read-only git only."""
    if mode == "files":
        res = []
        for f in files or []:
            p = (ROOT / f)
            txt = p.read_text(encoding="utf-8", errors="replace") if p.exists() else None
            lines = {i + 1: l for i, l in enumerate((txt or "").splitlines())}
            res.append(ChangedFile(f.replace("\\", "/"), None, txt, lines, []))
        return res
    args = ["diff", "--cached", "-U0"] if mode == "staged" else ["diff", "HEAD", "-U0"]
    if files:
        args += ["--", *files]
    parsed = parse_unified_diff(_git(args))
    for cf in parsed.values():
        p = ROOT / cf.path
        cf.new_text = p.read_text(encoding="utf-8", errors="replace") if p.exists() else None
        cf.old_text = _git(["show", ("HEAD:" if mode != "staged" else ":") + cf.path]) or None
    return list(parsed.values())


def discover_detectors() -> Dict[str, Detector]:
    """Load scripts/rulecheck/detectors/det_*.py; each module exposes detect(changes)->[Finding]."""
    found: Dict[str, Detector] = {}
    d = pathlib.Path(__file__).resolve().parent / "detectors"
    for f in sorted(d.glob("det_*.py")):
        spec = importlib.util.spec_from_file_location("rulecheck_" + f.stem, f)
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)  # type: ignore[union-attr]
        except Exception:  # fail-soft: a broken lane must not kill the runner
            continue
        fn = getattr(mod, "detect", None)
        if callable(fn):
            found[f.stem] = fn
    return found
