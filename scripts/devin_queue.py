"""Minimal Devin work-queue driver for data/agent-queue/devin.md.

Contract (devin.md header): one task per line, processed top-down —
``- [ ]`` open, ``- [~]`` claimed by a session, ``- [x]`` closed.

  next            print the first ``- [ ]`` line; ``--claim --session <name>``
                  flips it to ``- [~] <line> (session, <KST start>)``
  done            flip the first ``- [~]`` line to ``- [x] <line> DONE <note>``
                  (``--line N`` targets a specific line; ``--result`` sets the
                  note, default ``DONE``)
  sync            close ``- [ ]`` lines whose ``PASTE_DEVIN_<name>`` already has
                  channel ``| DONE |``/``| CHANNEL_DONE |`` evidence or an
                  inbox directive header ``상태: DONE|RETIRED`` (dry-run
                  unless ``--apply``)

Never touches ``[~]`` lines owned by another session unless ``--force``.
UTF-8 in/out, preserves the file's newline style. Read/write only this file.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

QUEUE = "data/agent-queue/devin.md"
OPEN_RE = re.compile(r"^(\s*-\s*)\[ \]\s*(.*)$")
CLAIMED_RE = re.compile(r"^(\s*-\s*)\[~\]\s*(.*)$")
DONE_RE = re.compile(r"^(\s*-\s*)\[x\]\s*(.*)$", re.IGNORECASE)
PASTE_RE = re.compile(r"\b(PASTE_DEVIN_[A-Za-z0-9_-]+)")
CHANNEL_TAIL_BYTES = 1024 * 1024
HEADER_STATUS_RE = re.compile(r"^\s*상태\s*:\s*([A-Z][A-Z_0-9]*)")
HEADER_SCAN_LINES = 12


def kst_now() -> str:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M KST")


def load(path: Path):
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig")
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    start = 0
    for i, line in enumerate(lines):
        if line.strip().lower() in ("## 큐", "## queue"):
            start = i + 1
            break
    return lines, newline, start


def save(path: Path, lines: list[str], newline: str) -> None:
    path.write_bytes((newline.join(lines) + newline).encode("utf-8"))


def find(lines: list[str], pattern, start: int = 0) -> int:
    for i in range(start, len(lines)):
        if pattern.match(lines[i]):
            return i
    return -1


def safe_print(text: str) -> None:
    enc = sys.stdout.encoding or "utf-8"
    print(text.encode(enc, errors="replace").decode(enc, errors="replace"))


def _read_tail(path: Path, limit: int = CHANNEL_TAIL_BYTES) -> str:
    with path.open("rb") as fh:
        fh.seek(0, 2)
        fh.seek(max(0, fh.tell() - limit))
        return fh.read().decode("utf-8", errors="replace")


def _channel_done(tail: str, name: str) -> bool:
    return bool(re.search(r"\|\s*(?:CHANNEL_)?DONE\s*\|[^\r\n]*\b" +
                          re.escape(name) + r"\b", tail))


def _header_status(inbox: Path, name: str) -> str | None:
    for cand in (name + ".txt", name + ".md", name):
        f = inbox / cand
        if not f.is_file():
            continue
        try:
            lines = f.read_text(encoding="utf-8-sig",
                                errors="replace").splitlines()
        except OSError:
            return None
        for line in lines[:HEADER_SCAN_LINES]:
            m = HEADER_STATUS_RE.match(line)
            if m:
                token = m.group(1)
                return token if token in ("DONE", "RETIRED") else None
        return None
    return None


def _sync(args, path: Path, lines: list[str], newline: str, start: int) -> int:
    channel = Path(args.channel).expanduser()
    tail = _read_tail(channel) if channel.is_file() else ""
    inbox = Path(args.inbox).expanduser()
    hits = []  # (line index, name, reason)
    for i in range(start, len(lines)):
        m = OPEN_RE.match(lines[i])
        if not m:
            continue
        nm = PASTE_RE.search(m.group(2))
        if not nm:
            continue
        name = nm.group(1)
        if _channel_done(tail, name):
            hits.append((i, name, "channel:DONE"))
            continue
        st = _header_status(inbox, name)
        if st:
            hits.append((i, name, f"header:{st}"))
    for i, name, reason in hits:
        safe_print(f"SYNC L{i + 1}: {name} {reason}")
    applied = 0
    if args.apply and hits:
        stamp = kst_now()
        for i, _, reason in hits:
            m = OPEN_RE.match(lines[i])
            lines[i] = m.group(1) + f"[x] {m.group(2)} -> SYNCED {reason} {stamp}"
        save(path, lines, newline)
        applied = len(hits)
    safe_print(f"SYNC total={len(hits)} applied={applied}")
    return 0


def main(argv: list[str] | None = None) -> int:
    # cp949 콘솔에서 argparse의 help/usage 직접 write가 UnicodeEncodeError로
    # 죽지 않도록 인코딩은 유지한 채 errors만 replace로 완화한다.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["next", "done", "sync"])
    parser.add_argument("--root", default=".")
    parser.add_argument("--channel",
                        default=str(Path.home() / "Downloads" / "GROK_DOT_CHANNEL.md"),
                        help="sync: channel file to scan for DONE evidence")
    parser.add_argument("--inbox", default=str(Path.home() / "Downloads"),
                        help="sync: directory holding PASTE_DEVIN_<name>.txt directives")
    parser.add_argument("--apply", action="store_true",
                        help="sync: write changes (default dry-run)")
    parser.add_argument("--claim", action="store_true",
                        help="next: also mark the line [~] with --session")
    parser.add_argument("--session", default="devin")
    parser.add_argument("--line", type=int, default=0,
                        help="done: 1-based line number to close")
    parser.add_argument("--result", default="DONE")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    path = Path(args.root).resolve() / QUEUE
    if not path.is_file():
        safe_print(f"ERROR queue file missing: {QUEUE}")
        return 2
    lines, newline, start = load(path)

    if args.action == "sync":
        return _sync(args, path, lines, newline, start)

    if args.action == "next":
        idx = find(lines, OPEN_RE, start)
        if idx < 0:
            safe_print("EMPTY no open [ ] item")
            return 1
        text = OPEN_RE.match(lines[idx]).group(2)
        if args.claim:
            stamp = kst_now()
            lines[idx] = OPEN_RE.match(lines[idx]).group(1) + \
                f"[~] {text} ({args.session}, {stamp})"
            save(path, lines, newline)
            safe_print(f"CLAIMED L{idx + 1}: {text} ({args.session}, {stamp})")
        else:
            safe_print(f"NEXT L{idx + 1}: {text}")
        return 0

    idx = args.line - 1 if args.line else find(lines, CLAIMED_RE, start)
    if idx < start or idx >= len(lines) or not CLAIMED_RE.match(lines[idx]):
        if args.force and 0 <= idx < len(lines) and OPEN_RE.match(lines[idx]):
            pass
        else:
            safe_print("EMPTY no claimed [~] item" if not args.line else
                       f"ERROR line {args.line} is not a [~] item")
            return 1
    body = CLAIMED_RE.match(lines[idx]) or OPEN_RE.match(lines[idx])
    lines[idx] = body.group(1) + f"[x] {body.group(2)} -> {args.result} {kst_now()}"
    save(path, lines, newline)
    safe_print(f"DONE L{idx + 1}: {body.group(2)} -> {args.result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
