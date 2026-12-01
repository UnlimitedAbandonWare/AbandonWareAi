"""List affected wiki pages; never rewrite evidence or call an LLM.

Default: compare recorded source hashes (includes uncommitted changes).
--changed: explicitly supplied changed files. --since: add read-only Git diff.
Exit 0: list generated (an empty list is valid), 2: input/Git failure.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

from wiki_lint import WikiError, load_pages, parser, safe_path, source_snapshot


def refresh(root, wiki, changed=None, since=None):
    pages = load_pages(root, wiki)
    names = set(changed or [])
    for name in names:
        safe_path(root, name)
    if since:
        if since.startswith("-") or any(c in since for c in "\r\n\0"):
            raise WikiError("git-ref-invalid")
        env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
        revision = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "--end-of-options", since + "^{commit}"],
                                  capture_output=True, env=env, timeout=20)
        commit = revision.stdout.decode("ascii", errors="replace").strip()
        if revision.returncode or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
            raise WikiError("git-ref-unresolved")
        proc = subprocess.run(["git", "-C", str(root), "diff", "--name-only", "-z", "--no-ext-diff", "--no-textconv", commit, "--"],
                              capture_output=True, env=env, timeout=20)
        if proc.returncode:
            raise WikiError("git-diff-failed")
        # Git may list unrelated private paths; only declared sources are used.
        names.update(proc.stdout.decode("utf-8").strip("\0").split("\0"))
    snapshot = None if changed is not None else source_snapshot(root, (s for p in pages for s in p["sources"]))
    tasks = []
    for page in pages:
        affected = set(page["sources"]) & names
        if snapshot is not None:
            affected.update(name for name, expected in page["sources"].items()
                            if snapshot[name] is None or snapshot[name]["sha12"] != expected)
        if affected:
            tasks.append({"page": page["path"], "sources": sorted(affected),
                          "action": "Re-read changed sources, update claims/citations and hashes after verification; run wiki_lint.py."})
    return {"status": "PASS", "mode": "paths" if changed is not None else "hash",
            "pages": [t["page"] for t in tasks], "tasks": tasks, "llm_calls": 0, "files_written": 0}


def main(argv=None):
    cli = parser(__doc__)
    cli.add_argument("--changed", action="append", help="Changed repository-relative source; repeatable")
    cli.add_argument("--since", help="Read-only git diff from this commit/ref to the working tree")
    args = cli.parse_args(argv)
    try:
        result = refresh(args.root.resolve(), args.wiki, args.changed, args.since)
    except (WikiError, OSError, UnicodeError, subprocess.TimeoutExpired, ValueError) as exc:
        reason = str(exc) if isinstance(exc, WikiError) else "wiki-input-unreadable"
        print(json.dumps({"status": "ERROR", "reason": reason, "pages": []}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    print(f"wiki refresh: {len(result['pages'])} page(s); no source edits or LLM calls")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
