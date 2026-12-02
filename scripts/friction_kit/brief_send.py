"""brief_send.py — `fk send <brief>` dispatch gate (stdlib only).

Pipeline (see .agents/rules/brief-send-gate.md):
  1. sha256 dedup against data/agent-relay/SENT.jsonl -> 'already sent' exit 3
     (override: --again, row marked resend=true)
  2. overlap map verdict via scripts.brief_overlap_map (same extractor and
     overlap predicate as `fk check`): MERGE_INTO / UNKNOWN / active-lease
     conflict -> reason line, exit 3
  3. QUEUED_BEHIND <peer> -> prerequisite gate: peer's STATUS must be DONE
     (relay queue DONE row by briefSha/slug, or handoff STATUS.md verdict)
     else reason line, exit 3
  4. GO -> clipboard copy (clip.exe), append SENT.jsonl, exit 0

Nothing is ever sent to Devin/Codex — clipboard + ledger only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts import brief_overlap_map as bom  # noqa: E402

SENT = "SENT.jsonl"
QUEUE = "queue.jsonl"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read(path: Path) -> str:
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace")


def sent_log(root: Path) -> Path:
    return root / "data" / "agent-relay" / SENT


def prior_sends(root: Path, sha: str) -> list[dict]:
    path = sent_log(root)
    if not path.is_file():
        return []
    hits = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("sha256") == sha:
            hits.append(row)
    return hits


def prereq_done(root: Path, peer_slug: str, peer_sha: str | None) -> tuple[bool, str]:
    """Prior directive STATUS=DONE: relay queue DONE row or handoff STATUS."""
    queue = root / "data" / "agent-relay" / QUEUE
    if queue.is_file():
        for line in queue.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("state") != "DONE":
                continue
            if peer_sha and row.get("briefSha") == peer_sha:
                return True, f"queue:{row.get('id')}"
            hay = " ".join(str(row.get(k) or "") for k in ("claim", "raw_ref", "id")).lower()
            if peer_slug and peer_slug in hay:
                return True, f"queue:{row.get('id')}"
    handoff = root / "data" / "agent-handoff"
    if handoff.is_dir() and peer_slug:
        for directory in handoff.iterdir():
            if not directory.is_dir() or peer_slug not in directory.name.lower():
                continue
            for status in sorted(directory.glob("STATUS*")):
                try:
                    head = status.read_text(encoding="utf-8", errors="replace")[:4000]
                except OSError:
                    continue
                if re.search(r"\bDONE\b", head):
                    return True, f"status:{directory.name}/{status.name}"
    return False, "no-done-evidence"


def copy_clipboard(text: str) -> bool:
    try:
        proc = subprocess.run(["clip.exe"], input=b"\xff\xfe" + text.encode("utf-16-le"),
                              capture_output=True, timeout=10)
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def append_sent(root: Path, row: dict) -> None:
    path = sent_log(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def gate(root: Path, brief_path: Path, dirs, order, owners, again: bool) -> tuple[int, str, dict]:
    text = _read(brief_path)
    sha = _sha(brief_path)
    item = bom.Brief(brief_path, text, sha, bom.class_index(root))

    sent = prior_sends(root, sha)
    if sent and not again:
        return 3, f"already sent ({sent[-1].get('tsKst', '?')}) — resend with --again", {}

    items = [b for b in bom.scan_briefs(dirs, all_files=True, root=root) if b.sha256 != sha]
    items.append(item)
    ranked = bom.verdicts(items, order=order, owners=owners)
    verdict = ranked.get(item.slug)
    if verdict is None:
        return 3, "verdict-unavailable", {}
    if verdict.kind == "UNKNOWN":
        return 3, "no-scope-extracted — brief format drift, map it manually", {}
    if verdict.kind == "MERGE_INTO":
        return 3, f"MERGE_INTO {verdict.peer} ({verdict.why}) — fold into that directive", {}

    lease_hits = [h for h in bom.lease_overlaps(root, item)
                  if not str(h["owner"]).startswith("devin-conflict-free-kit")]
    if lease_hits:
        owners_hit = ",".join(sorted({h["owner"] for h in lease_hits}))
        return 3, f"active-lease-overlap: {owners_hit}", {}

    if verdict.kind == "QUEUED_BEHIND":
        blockers = verdict.file_peers or [p for p in verdict.peer.split(",") if p]
        by_slug = {b.slug: b for b in items}
        pending = []
        for peer_slug in blockers:
            peer = by_slug.get(peer_slug)
            done, how = prereq_done(root, peer_slug, peer.sha256 if peer else None)
            if not done:
                pending.append(f"{peer_slug}({how})")
        if pending:
            return 3, f"QUEUED_BEHIND {','.join(blockers)} — prerequisite STATUS!=DONE: {'; '.join(pending)}", {}
        verdict_label = f"GO(after:{','.join(blockers)})"
    else:
        verdict_label = "GO"

    row = {
        "schema": "awx.fk-sent.v1",
        "tsKst": datetime.now(bom.KST).strftime("%Y-%m-%d %H:%M:%S KST"),
        "sha256": sha,
        "brief": item.slug,
        "file": str(brief_path),
        "verdict": verdict_label,
        "targets": item.files_write,
        "config_keys": sorted(item.config_keys),
        "resend": bool(again and sent),
    }
    return 0, verdict_label, row


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("brief")
    parser.add_argument("--root", default=str(bom.intent.REPO))
    parser.add_argument("--brief-dirs", nargs="*", default=bom.DEFAULT_DIRS)
    parser.add_argument("--order", default="")
    parser.add_argument("--owners", default="configs/config-key-owners.yaml")
    parser.add_argument("--again", action="store_true")
    parser.add_argument("--no-clipboard", action="store_true")
    args = parser.parse_args(argv)

    root = Path(args.root)
    brief_path = Path(args.brief)
    if not brief_path.is_file():
        print(f"send: brief not found: {args.brief}")
        return 2

    owners = bom.load_owners(root / args.owners)
    code, reason, row = gate(root, brief_path, args.brief_dirs,
                             bom.parse_order(args.order) or None, owners, args.again)
    if code != 0:
        print(reason)
        return code

    if not args.no_clipboard:
        if not copy_clipboard(_read(brief_path)):
            print("clipboard-failed — retry after fixing clip.exe")
            return 3
        row["clipboard"] = "copied"
    append_sent(root, row)
    print(f"{reason} — clipboard copied, SENT.jsonl recorded ({row['brief']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
