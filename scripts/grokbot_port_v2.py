#!/usr/bin/env python3
"""grokbot_port_v2.py -- helpers for scripts/grokbot_port.ps1.

Two jobs:

1) ``convert``: turn part1 ``memory_facts.md`` of a grokbot-migration bundle
   into the v2 import layout that ``grokbot_bot_import.py`` consumes:

     memory/MEMORY_PROFILE.md       top comments + lettered rule sections
                                    (## A. .. ## F. kept in order; sections
                                    after D are appended keeping their own
                                    ## headers)
     memory/MEMORY_LOG.md           the "## 로그" wrapper's "## YYYY-MM-DD"
                                    subsections with ★ episode lines
     memory/SHARED_USER_MEMORY.md   "## 공유 사용자 메모리" blocks (incl. the
                                    lettered "## G." extra-scope block)

   With ``--extra-log`` a part2 ``memory_log_extra.md`` ("- YYYY-MM-DD ..."
   dash lines) is converted to ★ lines under per-date headers and placed
   BEFORE the facts log block (same order as the hand-built 20261011 file).

2) ``verify``: check a 1..4-part bundle: parts exist, each zip opens,
   cross-part sha256 duplicates == 0, secret-pattern hits (minus the FAKE /
   self-ask allowlist) == 0. Prints JSON only -- the .ps1 renders the table.

Only counts/paths are printed; matched secret values are never echoed.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import zipfile

LETTER_HEAD_RE = re.compile(r"^##\s*([A-Z])\.")
LOG_WRAP_RE = re.compile(r"^##\s*로그")
DATE_HEAD_RE = re.compile(r"^##\s*(\d{4}-\d{2}-\d{2})")
SHARED_MARK_RE = re.compile(r"공유.*메모리|scope\s*=\s*user", re.IGNORECASE)
EXTRA_LINE_RE = re.compile(r"^-\s*(\d{4}-\d{2}-\d{2})(.*)$")

# value-shaped secrets only -- prose words like "token"/"API 키" must not hit.
# Token shapes carry a left boundary so task/skill names ("task-owned-...",
# "selfask-orphan-...", "self-ask-...") cannot trip the sk-/ghp_/... rules.
SECRET_RES = {
    "sk": re.compile(r"(?<![0-9A-Za-z_-])sk-[0-9A-Za-z_-]{20,}"),
    "ghp": re.compile(r"(?<![0-9A-Za-z_-])ghp_[0-9A-Za-z]{30,}"),
    "vck": re.compile(r"(?<![0-9A-Za-z_-])vck_[0-9A-Za-z]{20,}"),
    "aiza": re.compile(r"(?<![0-9A-Za-z_-])AIza[0-9A-Za-z_-]{30,}"),
    "password": re.compile(r"(?i:password|passwd)\s*[:=]\s*\S+"),
    "bearer": re.compile(r"(?i:bearer)\s+[0-9A-Za-z._~+/=-]{10,}"),
    "kv": re.compile(r"(?i:secret|token|api[_ -]?key)\s*[:=]\s*['\"]?[0-9A-Za-z._~+/-]{8,}"),
}
# false-positive allowlist: canary/test values (FAKE, THISSHOULDNEVERPRINT)
# and self-ask/selfask skill-name prefixes.
ALLOW_RE = re.compile(r"(?i)fake|self-?ask|thisshouldneverprint")

# a "real" credential is a literal value, not a code expression / placeholder.
# doc markers: brackets, ${...}, '...', MISSING/synthetic/fixture/example/
# placeholder/dummy, or a code identifier (dotted access, camelCase, dashed).
_DOC_MARK_RE = re.compile(r"[(){}[\]$<>]|\.\.\.|(?i:missing|synthetic|fixture|"
                          r"placeholder|dummy|example|changeme)")
_CODE_VALUE_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*(?:[.][A-Za-z0-9_$.()]+"
                            r"|-[A-Za-z0-9_-]+|[a-z][A-Z]).*$")
_HIGH_CONF_KINDS = frozenset({"sk", "ghp", "vck", "aiza"})

# paths the port kit actually installs/imports (rest of the bundle is
# reference-only workspace/brief dumps):
#   part1 skills/, memory_facts.md, HANDOVER.md, FIRST-RUN.md, manifest.json
#   part2 memory_log_extra.md | part3 none | part4 *.json, README.md
def payload_scope(part_idx: int, name: str) -> bool:
    n = name.lstrip("./")
    if part_idx == 1:
        return (n.startswith("skills/")
                or n in ("memory_facts.md", "HANDOVER.md", "FIRST-RUN.md",
                         "manifest.json"))
    if part_idx == 2:
        return os.path.basename(n) == "memory_log_extra.md"
    if part_idx == 3:
        return False
    if part_idx == 4:
        return n in ("profile.json", "settings.json", "README.md")
    return False


def classify_hit(line: str, kind: str) -> str:
    """'allowlisted'|'doc'|'real'|'ambiguous' for one pattern hit on a line."""
    if ALLOW_RE.search(line):
        return "allowlisted"
    if kind in _HIGH_CONF_KINDS:
        return "real"
    m = SECRET_RES[kind].search(line)
    seg = m.group(0) if m else line
    if _DOC_MARK_RE.search(seg):
        return "doc"
    value = re.split(r"[:=]|\s", seg, maxsplit=1)[-1].strip("'\"` ")
    if _CODE_VALUE_RE.match(value):
        return "doc"
    return "ambiguous"

TEXT_EXT = (".md", ".txt", ".json", ".toml", ".yaml", ".yml", ".tsv",
            ".ps1", ".py", ".sh", ".js", ".ts", ".cjs", ".csv", ".xml",
            ".ini", ".cfg", ".log", ".ndjson", ".jsonl", "")


def split_blocks(text: str):
    """Split into (top_comment_lines, [(header_line, body_lines)])."""
    comments, blocks, cur = [], [], None
    for line in text.splitlines():
        if line.startswith("## "):
            cur = [line.rstrip(), []]
            blocks.append(cur)
            continue
        if cur is None:
            comments.append(line.rstrip())
        else:
            cur[1].append(line.rstrip())
    return comments, [(h, b) for h, b in blocks]


def classify(header: str) -> str:
    if SHARED_MARK_RE.search(header):
        return "shared"
    if LOG_WRAP_RE.match(header):
        return "log-wrap"
    if DATE_HEAD_RE.match(header):
        return "log-date"
    if LETTER_HEAD_RE.match(header):
        return "profile"
    return "other"


def _pad_blanks(lines, need: int):
    """Ensure `lines` ends with at least `need` blank lines (append only)."""
    have = 0
    for ln in reversed(lines):
        if ln.strip():
            break
        have += 1
    lines += [""] * max(0, need - have)


def _emit_sections(out, sections):
    """Emit (block_index, header, body) sections verbatim.

    A section body keeps every source line including the blank line that
    separated it from the next heading, so adjacent sections keep their
    single source blank. A section that was not adjacent to the previously
    emitted one (moved past other blocks) gets one extra blank before it.
    """
    prev_i = None
    for i, header, body in sections:
        need = 1 if prev_i is None else (1 if i == prev_i + 1 else 2)
        if prev_i is None and not out:
            need = 0
        _pad_blanks(out, need)
        out.append(header)
        out += body
        prev_i = i
    return out


def convert_extra_log(text: str):
    """'- YYYY-MM-DD<sep>body' -> [(date, ['★ body', ...])] preserving order."""
    groups, order = {}, []
    for line in text.splitlines():
        m = EXTRA_LINE_RE.match(line.strip())
        if not m:
            continue
        date, rest = m.group(1), m.group(2)
        rest = rest.lstrip(" \t:(")
        if not rest:
            continue
        if date not in groups:
            groups[date] = []
            order.append(date)
        groups[date].append("★ " + rest)
    return [(d, groups[d]) for d in order]


def convert_facts(facts_text: str, extra_log_text: str | None = None,
                  port_date: str = "20261011"):
    """memory_facts.md (+optional extra log) -> {filename: text} v2 layout."""
    comments, blocks = split_blocks(facts_text)
    profile, logs, shared = [], [], []
    for i, (header, body) in enumerate(blocks):
        kind = classify(header)
        if kind == "shared":
            shared.append((i, header, body))
        elif kind == "log-date":
            logs.append((i, header, body))
        elif kind == "log-wrap":
            continue  # the '## 로그' wrapper title/comments are not emitted
        else:  # profile or other -- never drop content
            profile.append((i, header, body))

    # Keep only the contiguous '#' comment block right before the first '## '
    # header (drop earlier provenance lines like '# memory_facts ...' / '출처:').
    keep = list(comments)
    while keep and not keep[-1].strip():
        keep.pop()
    prof_lines = []
    for ln in reversed(keep):
        if ln.startswith("#"):
            prof_lines.insert(0, ln)
        else:
            break
    _emit_sections(prof_lines, profile)

    iso = f"{port_date[:4]}-{port_date[4:6]}-{port_date[6:8]}"
    log_lines = [f"# Grok Bot 작업 기록 ({iso} 이식판)", ""]
    if extra_log_text:
        for date, stars in convert_extra_log(extra_log_text):
            log_lines += [f"## {date}"] + stars + [""]
    _emit_sections(log_lines, logs)

    shared_lines = _emit_sections([], shared)

    return {
        "memory/MEMORY_PROFILE.md": "\n".join(prof_lines) + "\n",
        "memory/MEMORY_LOG.md": "\n".join(log_lines) + "\n",
        "memory/SHARED_USER_MEMORY.md": "\n".join(shared_lines) + "\n",
    }


def secret_hits(text: str):
    """Yield (line_no, kind, allowlisted) for value-shaped secret matches."""
    for n, line in enumerate(text.splitlines(), 1):
        for kind, rx in SECRET_RES.items():
            if rx.search(line):
                yield n, kind, bool(ALLOW_RE.search(line))
                break


def scan_text(text: str):
    return list(secret_hits(text))


def _entry_is_text(name: str, data: bytes) -> bool:
    ext = os.path.splitext(name)[1].lower()
    if ext not in TEXT_EXT:
        return False
    return b"\x00" not in data[:8192]


def verify_zips(zips):
    """Check each bundle part: exists, opens, cross-part dup, secret scan.

    Hit tiers (values never printed): 'real' = hard token shape outside the
    allowlist (blocks anywhere); 'ambiguous' = password/token/key assignment
    with a literal-looking value (blocks only inside the installed payload,
    otherwise reported as referenceHits); 'doc' = code expression/placeholder;
    'allowlisted' = FAKE / self-?ask / THISSHOULDNEVERPRINT fixtures.
    """
    parts, seen_hash, dup = [], {}, 0
    tally = {"real": 0, "payload": 0, "reference": 0, "doc": 0,
             "allowlisted": 0}
    hit_rows = []
    for idx, path in enumerate(zips, 1):
        row = {"zip": os.path.basename(path), "path": path, "part": idx}
        if not os.path.isfile(path):
            row["status"] = "MISSING"
            parts.append(row)
            continue
        try:
            zf = zipfile.ZipFile(path)
            names = [n for n in zf.namelist() if not n.endswith("/")]
        except (OSError, zipfile.BadZipFile) as exc:
            row["status"] = "BADZIP"
            row["error"] = str(exc)
            parts.append(row)
            continue
        entries = 0
        with zf:
            for name in names:
                data = zf.read(name)
                digest = hashlib.sha256(data).hexdigest()
                prev = seen_hash.get(digest)
                if prev is not None and prev[0] != idx:
                    dup += 1
                elif prev is None:
                    seen_hash[digest] = (idx, name)
                entries += 1
                if not _entry_is_text(name, data):
                    continue
                lines = data.decode("utf-8", errors="replace").splitlines()
                for ln, line in enumerate(lines, 1):
                    kind = next((k for k, rx in SECRET_RES.items()
                                 if rx.search(line)), None)
                    if kind is None:
                        continue
                    cls = classify_hit(line, kind)
                    if cls == "ambiguous":
                        cls = ("payload" if payload_scope(idx, name)
                               else "reference")
                    tally[cls] += 1
                    if cls in ("real", "payload", "reference") and \
                            len(hit_rows) < 200:
                        hit_rows.append({"part": idx, "file": name,
                                         "line": ln, "kind": kind,
                                         "tier": cls})
        row.update({"status": "OK", "entries": entries})
        parts.append(row)
    all_ok = all(p.get("status") == "OK" for p in parts)
    blocking = tally["real"] + tally["payload"]
    verdict = ("PASS" if all_ok and dup == 0 and blocking == 0 else "FAIL")
    return {"verdict": verdict, "parts": parts,
            "sha256CrossPartDuplicates": dup,
            "realHits": tally["real"], "payloadHits": tally["payload"],
            "referenceHits": tally["reference"], "docHits": tally["doc"],
            "allowlistedHits": tally["allowlisted"],
            "hits": hit_rows}


def cmd_convert(args) -> int:
    facts_path = args.facts
    if not os.path.isfile(facts_path):
        print(json.dumps({"ok": False, "error": f"memory_facts not found: {facts_path}"}))
        return 2
    facts = open(facts_path, encoding="utf-8").read()
    extra = None
    if args.extra_log and os.path.isfile(args.extra_log):
        extra = open(args.extra_log, encoding="utf-8").read()
    out = convert_facts(facts, extra, args.port_date)
    for rel, text in out.items():
        fp = os.path.join(args.out, *rel.split("/"))
        os.makedirs(os.path.dirname(fp), exist_ok=True)
        with open(fp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    comments, blocks = split_blocks(facts)
    letters = [LETTER_HEAD_RE.match(h).group(1)
               for h, _b in blocks if LETTER_HEAD_RE.match(h)]
    plan = {"ok": True, "out": args.out,
            "profileSections": letters,
            "logDates": [DATE_HEAD_RE.match(h).group(1)
                         for h, _b in blocks if DATE_HEAD_RE.match(h)],
            "extraLogDates": ([d for d, _s in convert_extra_log(extra)]
                              if extra else []),
            "files": {k: len(v.encode("utf-8")) for k, v in out.items()}}
    print(json.dumps(plan, ensure_ascii=False))
    return 0


def cmd_scan(args) -> int:
    hits, allow, files = 0, 0, 0
    for path in args.paths:
        if not os.path.isfile(path):
            continue
        files += 1
        data = open(path, "rb").read()
        if not _entry_is_text(path, data):
            continue
        for _ln, _k, a in secret_hits(data.decode("utf-8", errors="replace")):
            if a:
                allow += 1
            else:
                hits += 1
    print(json.dumps({"files": files, "secretHits": hits,
                      "secretHitsAllowlisted": allow}))
    return 0 if hits == 0 else 1


def cmd_verify(args) -> int:
    print(json.dumps(verify_zips(args.zip), ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("convert")
    p.add_argument("--facts", required=True)
    p.add_argument("--extra-log", default=None)
    p.add_argument("--out", required=True)
    p.add_argument("--port-date", default="20261011")
    p.set_defaults(fn=cmd_convert)
    p = sub.add_parser("scan")
    p.add_argument("paths", nargs="+")
    p.set_defaults(fn=cmd_scan)
    p = sub.add_parser("verify")
    p.add_argument("--zip", action="append", required=True)
    p.set_defaults(fn=cmd_verify)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
