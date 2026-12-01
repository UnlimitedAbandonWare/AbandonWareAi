# -*- coding: utf-8 -*-
"""Offline verifier for devin-sub result evidence (UAW evidence contract).

A devin-sub run must end with result.md + result.json in its handoff folder:

  * result.md first line starts with ``BREADCRUMB:``
  * result.json is a JSON object with keys ``status`` (DONE|PARTIAL|FAILED|
    BLOCKED), ``summary`` (non-empty), ``evidence`` (list), ``acceptance``
    (list of {check, result, evidence}), ``changedFiles`` (list of paths)
  * every ``evidence`` entry classifies as either a file citation
    ``path.ext:N`` / ``path.ext:N-M`` / ``path.ext:N,M-O`` or a command record
    carrying an exit code ``<cmd> -> exit N`` (``exit=N`` / ``exit code N``
    spellings accepted, normalized to ``-> exit N``)
  * each ``acceptance`` item has a non-empty ``check``, a ``result`` of
    PASS|FAIL|NOT_RUN, and an ``evidence`` string that classifies like a top
    level evidence entry or at least embeds a ``path:line`` citation / an
    ``exit N`` record (NOT_RUN may carry a free-text reason instead)
  * ``status == DONE`` requires every acceptance result to be PASS

``--fix`` rewrites result.json evidence strings into canonical form in place
and re-validates. ``--root`` (default: repo root = parent of scripts/)
verifies that cited files exist and cited line numbers are in range;
``--no-file-check`` skips those lookups for fully offline folder inspection.

Exit: 0 = PASS, 1 = FAIL, 2 = usage/IO error.
"""
import argparse
import json
import re
import sys
from pathlib import Path

STATUSES = {"DONE", "PARTIAL", "FAILED", "BLOCKED"}
ACC_RESULTS = {"PASS", "FAIL", "NOT_RUN"}
REQUIRED_KEYS = ("status", "summary", "evidence", "acceptance", "changedFiles")

_PATH = r"(?:[A-Za-z]:[\\/])?(?:[\w\-.]+[\\/])*[\w\-.]+\.[A-Za-z0-9]{1,8}"
_LINES = r"\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*"
FILE_CIT_RE = re.compile(
    rf"^(?P<path>{_PATH}):(?P<lines>{_LINES})$")
LOOSE_CIT_RE = re.compile(
    rf"(?P<path>{_PATH})\s*(?::|#|\bline[s]?\b|\bL|@)\s*"
    rf"(?P<lines>L?\d+(?:\s*-\s*L?\d+)?(?:\s*,\s*L?\d+(?:\s*-\s*L?\d+)?)*)")
CMD_RE = re.compile(
    r"(?P<arrow>->|=>)?\s*exit\s*(?:ed|code|status)?\s*[:=]?\s*(?P<code>\d+)",
    re.I)
MD_CIT_RE = re.compile(rf"(?P<path>{_PATH}):(?P<lines>\d+(?:-\d+)?)")
_STRIP = " \t`'\"()[]{}<>;,"


def _norm_lines(lines: str) -> str:
    return re.sub(r"[L\s]", "", lines)


def _norm_path(path: str) -> str:
    return path.replace("\\", "/").lstrip("./")


def format_evidence(text: str) -> str:
    """Return the canonical spelling of an evidence entry.

    File citations become ``path.ext:N[-M][,N...]`` (slashes forward, ``L``
    prefixes and whitespace dropped, wrapper punctuation stripped). Command
    records become ``<cmd> -> exit N``. Unrecognized text is returned
    stripped but unchanged.
    """
    s = (text or "").strip().strip(_STRIP).strip()
    m = FILE_CIT_RE.match(s)
    if m:
        return f"{_norm_path(m.group('path'))}:{_norm_lines(m.group('lines'))}"
    m = LOOSE_CIT_RE.search(s)
    if m and m.group("lines"):
        frag = f"{_norm_path(m.group('path'))}:{_norm_lines(m.group('lines'))}"
        # only collapse when the path+lines fragment is the whole entry
        if FILE_CIT_RE.match(frag) and s.replace(m.group(0), "").strip(" .") == "":
            return frag
    m = CMD_RE.search(s)
    if m:
        cmd = s[: m.start()].strip().rstrip("->=").strip(" (,:;").strip()
        cmd = cmd or "cmd"
        return f"{cmd} -> exit {m.group('code')}"
    return s


def classify_evidence(text: str):
    """'file' for a path:line citation, 'cmd' for an exit-code record, else
    None."""
    s = format_evidence(text)
    if FILE_CIT_RE.match(s):
        return "file"
    if CMD_RE.search(s):
        return "cmd"
    return None


def _md_citations(md_text: str):
    out = []
    for m in MD_CIT_RE.finditer(md_text or ""):
        out.append(f"{_norm_path(m.group('path'))}:{m.group('lines')}")
    return out


def _line_max(lines: str) -> int:
    return max(int(p) for tok in lines.split(",") for p in tok.split("-"))


def _check_files(cites, root: Path, viol, max_bytes=5_000_000):
    cache = {}  # rel -> line count, None (missing), or -1 (skipped)
    reported = set()  # (rel, lines) already flagged out of range
    for cit in cites:
        m = FILE_CIT_RE.match(cit)
        if not m:
            continue
        rel = m.group("path")
        if rel not in cache:
            p = Path(rel)
            if not p.is_absolute():
                p = root / rel
            if not p.is_file():
                cache[rel] = None
            else:
                try:
                    if p.stat().st_size > max_bytes:
                        cache[rel] = -1
                    else:
                        cache[rel] = len(p.read_text(
                            encoding="utf-8", errors="replace").splitlines())
                except OSError:
                    cache[rel] = -1
            if cache[rel] is None:
                viol.append({"code": "file-missing", "detail": rel})
        n = cache[rel]
        if n is not None and n >= 0:
            end, key = _line_max(m.group("lines")), (rel, m.group("lines"))
            if end > n and key not in reported:
                reported.add(key)
                viol.append({"code": "line-out-of-range",
                             "detail": f"{rel}:{m.group('lines')} "
                                       f"(file has {n})"})


def validate_result(obj, md_text=None, root: Path | None = None):
    """Validate one parsed result.json (+ optional result.md text).

    Returns {"verdict": PASS|FAIL, "violations": [{code, detail}], "stats":{}}.
    """
    viol = []
    stats = {"evidence": 0, "file": 0, "cmd": 0, "acceptance": 0,
             "md_citations": 0}

    if not isinstance(obj, dict):
        return {"verdict": "FAIL", "stats": stats,
                "violations": [{"code": "result-json-invalid",
                                "detail": "top level is not an object"}]}

    for k in REQUIRED_KEYS:
        if k not in obj:
            viol.append({"code": "missing-key", "detail": k})

    status = obj.get("status")
    if status is not None and status not in STATUSES:
        viol.append({"code": "status-invalid", "detail": repr(status)})

    summary = obj.get("summary")
    if "summary" in obj and not (isinstance(summary, str) and summary.strip()):
        viol.append({"code": "summary-empty", "detail": "empty or non-string"})

    cites = []
    ev = obj.get("evidence")
    if "evidence" in obj:
        if not isinstance(ev, list):
            viol.append({"code": "evidence-invalid", "detail": "not a list"})
        else:
            stats["evidence"] = len(ev)
            if not ev:
                viol.append({"code": "evidence-empty", "detail": "[]"})
            for item in ev:
                if not isinstance(item, str):
                    viol.append({"code": "evidence-invalid",
                                 "detail": f"non-string {item!r}"})
                    continue
                kind = classify_evidence(item)
                if kind is None:
                    viol.append({"code": "evidence-unclassified",
                                 "detail": item[:80]})
                else:
                    stats[kind] += 1
                    if kind == "file":
                        cites.append(format_evidence(item))

    acc = obj.get("acceptance")
    acc_bad = []
    if "acceptance" in obj:
        if not isinstance(acc, list):
            viol.append({"code": "acceptance-invalid", "detail": "not a list"})
        else:
            stats["acceptance"] = len(acc)
            for i, item in enumerate(acc):
                if not isinstance(item, dict):
                    viol.append({"code": "acceptance-invalid",
                                 "detail": f"[{i}] not an object"})
                    continue
                res = item.get("result")
                if res not in ACC_RESULTS:
                    viol.append({"code": "acceptance-result-invalid",
                                 "detail": f"[{i}] result={res!r}"})
                elif res != "PASS":
                    acc_bad.append(res)
                if not (isinstance(item.get("check"), str)
                        and item["check"].strip()):
                    viol.append({"code": "acceptance-check-missing",
                                 "detail": f"[{i}]"})
                e = item.get("evidence")
                if res == "NOT_RUN":
                    if not (isinstance(e, str) and e.strip()):
                        viol.append({"code": "acceptance-evidence-missing",
                                     "detail": f"[{i}] NOT_RUN needs a reason"})
                else:
                    kind = classify_evidence(
                        e if isinstance(e, str) else "")
                    if kind:
                        stats[kind] += 1
                        if kind == "file":
                            cites.append(format_evidence(e))
                    elif isinstance(e, str) and _md_citations(e):
                        # free-text evidence that still carries file:line(s)
                        stats["file"] += 1
                        cites.extend(_md_citations(e))
                    elif isinstance(e, str) and CMD_RE.search(e):
                        stats["cmd"] += 1
                    else:
                        viol.append({"code": "acceptance-evidence-missing",
                                     "detail": f"[{i}] {str(e)[:60]!r}"})

    if status == "DONE" and acc_bad:
        viol.append({"code": "status-acceptance-conflict",
                     "detail": f"DONE with {sorted(set(acc_bad))} acceptance"})

    cf = obj.get("changedFiles")
    if "changedFiles" in obj:
        if not isinstance(cf, list) or any(not isinstance(x, str) for x in cf):
            viol.append({"code": "changedfiles-invalid",
                         "detail": "not a list of paths"})

    if md_text is not None:
        first = next((l for l in md_text.splitlines() if l.strip()), "")
        if not first.startswith("BREADCRUMB:"):
            viol.append({"code": "breadcrumb-missing",
                         "detail": first[:60] or "(empty file)"})
        mdc = _md_citations(md_text)
        stats["md_citations"] = len(mdc)
        cites.extend(mdc)

    if root is not None:
        _check_files(cites, root, viol)

    return {"verdict": "FAIL" if viol else "PASS",
            "violations": viol, "stats": stats}


def fix_result_json(path: Path):
    """Rewrite evidence strings in result.json to canonical form.

    Returns (changed, parsed-obj-or-None)."""
    try:
        obj = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return 0, None
    if not isinstance(obj, dict):
        return 0, obj
    changed = 0
    ev = obj.get("evidence")
    if isinstance(ev, list):
        for i, item in enumerate(ev):
            if isinstance(item, str):
                f = format_evidence(item)
                if f != item:
                    ev[i], changed = f, changed + 1
    acc = obj.get("acceptance")
    if isinstance(acc, list):
        for item in acc:
            if isinstance(item, dict) and isinstance(item.get("evidence"), str):
                f = format_evidence(item["evidence"])
                if f != item["evidence"]:
                    item["evidence"], changed = f, changed + 1
    if changed:
        path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    return changed, obj


def resolve_pair(target: Path):
    """Map a CLI target to (result.json path, result.md path)."""
    if target.is_dir():
        return target / "result.json", target / "result.md"
    if target.suffix.lower() == ".json":
        return target, target.with_suffix(".md")
    return target, target.parent / "result.md"


def verify(target: Path, root: Path | None, do_fix: bool,
           md: Path | None = None):
    jp, mp = resolve_pair(target)
    if md is not None:
        mp = md
    fixed = 0
    if do_fix and jp.is_file():
        fixed, _ = fix_result_json(jp)
    if not jp.is_file():
        return {"verdict": "FAIL", "fixed": fixed, "stats": {},
                "json": str(jp), "md": str(mp),
                "violations": [{"code": "result-json-missing",
                                "detail": str(jp)}]}
    try:
        obj = json.loads(jp.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError as e:
        return {"verdict": "FAIL", "fixed": fixed, "stats": {},
                "json": str(jp), "md": str(mp),
                "violations": [{"code": "result-json-invalid",
                                "detail": str(e)}]}
    md_text, md_missing = None, not mp.is_file()
    if not md_missing:
        md_text = mp.read_text(encoding="utf-8", errors="replace")
    rep = validate_result(obj, md_text=md_text, root=root)
    if md_missing:
        rep["violations"].insert(0, {"code": "result-md-missing",
                                     "detail": str(mp)})
        rep["verdict"] = "FAIL"
    rep.update({"fixed": fixed, "json": str(jp), "md": str(mp)})
    return rep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Verify devin-sub result.json/result.md evidence "
                    "(file:line citations + cmd exit records) against the "
                    "UAW evidence contract; --fix normalizes result.json.")
    ap.add_argument("target",
                    help="handoff folder or path to result.json")
    ap.add_argument("--md", help="explicit result.md path")
    ap.add_argument("--root", default=None,
                    help="repo root for file-existence/line-range checks "
                         "(default: parent of this script's scripts/ dir)")
    ap.add_argument("--no-file-check", action="store_true",
                    help="skip cited-file existence checks")
    ap.add_argument("--fix", action="store_true",
                    help="rewrite result.json evidence to canonical form")
    ap.add_argument("--json", action="store_true", dest="as_json",
                    help="print machine-readable report")
    a = ap.parse_args(argv)

    target = Path(a.target)
    if not target.exists():
        print(f"ERROR target not found: {target}", file=sys.stderr)
        return 2
    if a.no_file_check:
        root = None
    elif a.root:
        root = Path(a.root)
    else:
        root = Path(__file__).resolve().parent.parent

    rep = verify(target, root, a.fix,
                 md=Path(a.md) if a.md else None)

    if a.as_json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(f"{rep['verdict']} {target}")
        if rep.get("fixed"):
            print(f"  fixed {rep['fixed']} evidence entr"
                  f"{'y' if rep['fixed'] == 1 else 'ies'}")
        for v in rep["violations"]:
            print(f"  - {v['code']}: {v['detail']}")
        st = rep.get("stats") or {}
        if st:
            print(f"  evidence={st.get('evidence', 0)} "
                  f"(file={st.get('file', 0)}, cmd={st.get('cmd', 0)}) "
                  f"acceptance={st.get('acceptance', 0)} "
                  f"md_citations={st.get('md_citations', 0)}")
    return 0 if rep["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
