"""patch_rebase_check.py — 3-way guard for prepared patches on a shared worktree.

Problem (2026-10-10, demo-1): a full-file staged patch nearly erased foreign
`lensGesture` hunks that landed after the patch's preimage was captured
(data/agent-handoff/codex-nova-focus-refresh-start-cfc9a3d5/
followup-final-staged.patch.INVALIDATED.json).

Rule: never apply a whole-file copy or a diff cut against a stale preimage.
Apply hunk-by-hunk (3-way) — this tool FAILs when a prepared artifact would
erase or conflict with lines that appeared in the live file after the
preimage was taken.

Modes:
  file  --base PREIMAGE --staged PREPARED_COPY --live CURRENT_FILE [--label N] [--json]
        base    = the file bytes the author verified when preparing the patch
                  (pass a nonexistent path to mean "new file")
        staged  = the prepared replacement file
        live    = the file as it exists in the worktree right now
        exit 0  every foreign (base->live) region is preserved in staged
        exit 1  a foreign region is silently erased or both sides edited it
        exit 2  usage/IO error

  diff  --patch UNIFIED.diff --live-dir DIR [--json]
        Validates every hunk's preimage (context + '-' lines, contiguous)
        against the live file, refuses whole-file replacements of existing
        files, and reports new files/deletions.
        exit 0/1/2 as above.

Output: text lines, or a JSON object with
  {mode, result, findings:[{kind,path?,detail,first?}], stats}
Findings kinds: foreign-erased | conflict | stale-context |
whole-file-replacement | missing-live | missing-patch-target | integrated |
new-file | delete-file | noop

This is a guard only — it never writes, never applies, never touches git.
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

SCHEMA = "awx.patch-rebase-check.v1"


# ---------------------------------------------------------------- file mode

def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def _non_equal_regions(base: list[str], other: list[str]) -> list[tuple[str, int, int, int, int]]:
    sm = difflib.SequenceMatcher(a=base, b=other, autojunk=False)
    return [(t, i1, i2, j1, j2) for t, i1, i2, j1, j2 in sm.get_opcodes() if t != "equal"]


def _overlaps(a1: int, a2: int, b1: int, b2: int) -> bool:
    return a1 < b2 and b1 < a2


def _contains_block(haystack: list[str], needle: list[str]) -> bool:
    if not needle:
        return True
    n = len(needle)
    return any(haystack[k:k + n] == needle for k in range(len(haystack) - n + 1))


def check_file(base_path, staged_path, live_path, label: str | None = None) -> dict:
    base_p, staged_p, live_p = Path(base_path), Path(staged_path), Path(live_path)
    findings: list[dict] = []
    name = label or str(live_p)
    if not staged_p.is_file():
        return {"mode": "file", "path": name, "result": "fail",
                "findings": [{"kind": "missing-staged", "detail": str(staged_p)}], "stats": {}}
    staged = _lines(staged_p)
    base = _lines(base_p) if base_p.is_file() else []
    if not live_p.is_file():
        return {"mode": "file", "path": name, "result": "fail",
                "findings": [{"kind": "missing-live", "detail": str(live_p)}], "stats": {}}
    live = _lines(live_p)
    if staged == live:
        return {"mode": "file", "path": name, "result": "pass",
                "findings": [{"kind": "noop", "detail": "staged equals live"}], "stats": {}}

    foreign = _non_equal_regions(base, live)     # what another session changed
    own = _non_equal_regions(base, staged)       # what this patch changes
    for tag, i1, i2, j1, j2 in foreign:
        live_block = live[j1:j2]
        touching = [r for r in own if _overlaps(i1, i2, r[1], r[2])]
        if live_block and _contains_block(staged, live_block):
            findings.append({"kind": "integrated",
                             "detail": f"live[{j1}:{j2}] foreign lines preserved inside staged",
                             "first": live_block[0]})
        elif not live_block and not _contains_block(staged, base[i1:i2]):
            findings.append({"kind": "integrated",
                             "detail": f"foreign deletion of base[{i1}:{i2}] also absent from staged"})
        elif touching:
            findings.append({"kind": "conflict",
                             "detail": f"both sides edited base[{i1}:{i2}] and staged drops the foreign lines",
                             "first": live_block[0] if live_block else base[i1] if i1 < len(base) else ""})
        else:
            findings.append({"kind": "foreign-erased",
                             "detail": f"live[{j1}:{j2}] foreign change absent from staged (whole copy would erase it)",
                             "first": live_block[0] if live_block else base[i1] if i1 < len(base) else ""})
    bad = [f for f in findings if f["kind"] in ("foreign-erased", "conflict")]
    return {"mode": "file", "path": name,
            "result": "fail" if bad else "pass",
            "findings": findings,
            "stats": {"foreignRegions": len(foreign), "ownRegions": len(own),
                      "erased": sum(1 for f in findings if f["kind"] == "foreign-erased"),
                      "conflict": sum(1 for f in findings if f["kind"] == "conflict"),
                      "integrated": sum(1 for f in findings if f["kind"] == "integrated")}}


# ---------------------------------------------------------------- diff mode

_HUNK = "@@ "
_PREFIXES = ("a/", "b/")


def _strip_prefix(p: str) -> str:
    for pre in _PREFIXES:
        if p.startswith(pre):
            return p[2:]
    return p


def _parse_unified(text: str) -> list[dict]:
    files: list[dict] = []
    cur: dict | None = None
    hunk: dict | None = None
    for raw in text.splitlines():
        if raw.startswith("--- "):
            cur = {"old": raw[4:].split("\t")[0].strip(), "new": None, "hunks": []}
            files.append(cur)
            hunk = None
        elif raw.startswith("+++ ") and cur is not None:
            cur["new"] = raw[4:].split("\t")[0].strip()
        elif raw.startswith(_HUNK) and cur is not None:
            hunk = {"header": raw, "preimage": []}
            cur["hunks"].append(hunk)
        elif hunk is not None:
            if raw.startswith(" "):
                hunk["preimage"].append(raw[1:])
            elif raw.startswith("-"):
                hunk["preimage"].append(raw[1:])
                cur.setdefault("removed", 0)
                cur["removed"] += 1
            elif raw.startswith("\\"):
                pass
    return files


def check_diff(patch_path, live_dir) -> dict:
    patch_p, live_root = Path(patch_path), Path(live_dir)
    if not patch_p.is_file():
        return {"mode": "diff", "result": "fail",
                "findings": [{"kind": "missing-patch", "detail": str(patch_p)}], "stats": {}}
    files = _parse_unified(patch_p.read_text(encoding="utf-8", errors="replace"))
    if not files:
        return {"mode": "diff", "result": "fail",
                "findings": [{"kind": "empty-patch", "detail": str(patch_p)}], "stats": {}}
    findings: list[dict] = []
    for f in files:
        old = f["old"]
        new = f.get("new")
        rel = _strip_prefix(new) if new and new != "/dev/null" else _strip_prefix(old)
        if old == "/dev/null":
            findings.append({"kind": "new-file", "detail": rel})
            continue
        live_f = live_root / rel
        if not live_f.is_file():
            findings.append({"kind": "missing-live", "detail": rel})
            continue
        live = _lines(live_f)
        if new == "/dev/null":
            findings.append({"kind": "delete-file", "detail": rel})
            continue
        removed_total = f.get("removed", 0)
        if live and removed_total >= len(live):
            findings.append({"kind": "whole-file-replacement",
                             "detail": f"{rel}: patch removes all {len(live)} live lines; use 3-way file mode instead of a blind copy"})
            continue
        stale = 0
        for h in f["hunks"]:
            pre = h["preimage"]
            if not _contains_block(live, pre):
                stale += 1
                findings.append({"kind": "stale-context",
                                 "detail": f"{rel} {h['header']}: preimage not contiguous in live file",
                                 "first": pre[0] if pre else ""})
        if stale == 0:
            findings.append({"kind": "clean", "detail": f"{rel}: {len(f['hunks'])} hunk(s) preimage verified"})
    bad = [x for x in findings if x["kind"] in ("stale-context", "missing-live", "whole-file-replacement")]
    return {"mode": "diff", "result": "fail" if bad else "pass",
            "findings": findings,
            "stats": {"files": len(files),
                      "staleHunks": sum(1 for x in findings if x["kind"] == "stale-context")}}


# --------------------------------------------------------------------- cli

def _emit(out: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps({**{"schemaVersion": SCHEMA}, **out}, ensure_ascii=False))
        return
    label = out.get("path") or out.get("mode")
    print(f"PATCH_REBASE_CHECK mode={out['mode']} {label} result={out['result'].upper()} stats={out.get('stats')}")
    for f in out["findings"]:
        mark = "FAIL" if f["kind"] in ("foreign-erased", "conflict", "stale-context",
                                       "whole-file-replacement", "missing-live",
                                       "missing-staged", "missing-patch", "empty-patch") else "info"
        first = f" first={f['first']!r}" if f.get("first") else ""
        print(f"  {mark} {f['kind']}: {f['detail']}{first}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="patch_rebase_check.py",
                                 description="3-way guard: refuses patches that erase foreign worktree changes")
    sub = ap.add_subparsers(dest="mode", required=True)
    pf = sub.add_parser("file")
    pf.add_argument("--base", required=True)
    pf.add_argument("--staged", required=True)
    pf.add_argument("--live", required=True)
    pf.add_argument("--label")
    pf.add_argument("--json", action="store_true")
    pd = sub.add_parser("diff")
    pd.add_argument("--patch", required=True)
    pd.add_argument("--live-dir", required=True)
    pd.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.mode == "file":
            out = check_file(args.base, args.staged, args.live, args.label)
        else:
            out = check_diff(args.patch, args.live_dir)
    except OSError as exc:  # unreadable inputs
        print(f"PATCH_REBASE_CHECK error: {exc}", file=sys.stderr)
        return 2
    _emit(out, args.json)
    return 0 if out["result"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
