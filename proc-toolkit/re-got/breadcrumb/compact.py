"""Preserve raw context and extract a bounded, local breadcrumb (stdlib only)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
import tempfile


DEFAULT_STORE_ROOT = Path(__file__).resolve().parents[3] / "var" / "re-store"
MAX_LINES = 40
_GOAL = re.compile(r"^\s*(?:#+\s*)?(?:goal|objective)\b\s*[:=-]?\s*(.*)", re.I)
_SIGNALS = tuple(re.compile(r"\b" + word + r"\b", re.I) for word in (
    "decisions?", "verdicts?", "PASS", "FAIL", "ERROR", "pid", "port", "NEXT", "suspects?",
))


def _validate_request(run: str, budget: int) -> None:
    if not isinstance(budget, int) or isinstance(budget, bool) or budget <= 0:
        raise ValueError("budget must be a positive integer")
    if (not isinstance(run, str) or not run.strip() or run in (".", "..")
            or any(c in run for c in '/\\:<>"|?*')
            or any(ord(c) < 32 or ord(c) == 127 or c in "\u0085\u2028\u2029" for c in run)
            or run.endswith((".", " "))):
        raise ValueError("run must be one safe directory name")
    stem = run.split(".", 1)[0].upper()
    if stem in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                *(f"LPT{i}" for i in range(1, 10))}:
        raise ValueError("run must not be a Windows device name")


def _save_raw(raw_dir: Path, text: str) -> Path:
    raw_dir.mkdir(parents=True, exist_ok=True)
    numbers = [int(p.stem) for p in raw_dir.glob("*.txt")
               if p.stem.isascii() and p.stem.isdecimal()]
    number = max(numbers, default=0) + 1
    while True:
        raw_path = raw_dir / f"{number}.txt"
        try:
            stream = raw_path.open("x", encoding="utf-8", newline="")
        except FileExistsError:
            number += 1
            continue
        with stream:
            stream.write(text)
        return raw_path


def _one_line(value: object) -> str:
    return " ".join(str(value).splitlines())


def _breadcrumb(run: str, text: str, raw_path: Path) -> str:
    lines = text.splitlines()
    tail = lines[-10:]
    goal = next((match.group(1) for line in lines if (match := _GOAL.match(line))),
                "not stated in context")
    summary = ["# Breadcrumb", f"Run: {run}", f"Goal: {goal}",
               f"Raw: {_one_line(raw_path)}",
               f"Raw history: {_one_line(raw_path.parent)}/*.txt"]
    evidence_budget = MAX_LINES - len(summary) - len(tail) - 2
    candidates = [(i, line) for i, line in enumerate(lines[:-len(tail)] if tail else [])
                  if any(pattern.search(line) for pattern in _SIGNALS)]
    # Keep the latest example of each signal before filling with recent evidence.
    selected = set()
    for pattern in _SIGNALS:
        latest = next((i for i, line in reversed(candidates) if pattern.search(line)), None)
        if latest is not None:
            selected.add(latest)
    for i, _ in reversed(candidates):
        if len(selected) >= evidence_budget:
            break
        selected.add(i)
    summary.append("## Decisions, verdicts, open suspects")
    summary.extend(line for i, line in candidates if i in selected)
    summary.append("## Last 10 lines")
    summary.extend(tail)
    return "\n".join(summary) + "\n"


def _write_breadcrumb(out: Path, content: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=out, prefix=".breadcrumb-", suffix=".tmp",
                                         delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        os.replace(temporary, out / "breadcrumb.md")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def maybe_compact(run: str, text: str, budget: int, store_root: str | Path,
                  out: str | Path) -> dict:
    """Return contract JSON; write nothing below 80% of the character budget."""
    _validate_request(run, budget)
    if not isinstance(text, str):
        raise ValueError("context must be text")
    # Integer comparison keeps the boundary exact, including large budgets.
    if len(text) * 5 < budget * 4:
        return {"compacted": False}
    raw_path = _save_raw(Path(store_root) / run / "raw", text)
    _write_breadcrumb(Path(out), _breadcrumb(run, text, raw_path))
    return {"compacted": True, "usage": len(text) / budget}


def _read_context(path: Path) -> str:
    # Reject both lexical names and resolved targets before reading any bytes.
    for candidate in (path, path.resolve()):
        if any(part.lower().startswith(".env") or part.lower() in (".secrets", "auth.json")
               for part in candidate.parts):
            raise ValueError("secret context paths are forbidden")
    # Byte decoding preserves BOMs and CRLFs in the mandatory raw copy.
    return path.read_bytes().decode("utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run", required=True)
    parser.add_argument("--context", required=True, type=Path)
    parser.add_argument("--budget-chars", required=True, type=int)
    parser.add_argument("--store-root", type=Path, default=DEFAULT_STORE_ROOT)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        _validate_request(args.run, args.budget_chars)
        text = _read_context(args.context)
        result = maybe_compact(args.run, text, args.budget_chars, args.store_root, args.out)
    except ValueError:
        print("compact: invalid input", file=sys.stderr)
        return 2
    except OSError:
        print("compact: I/O failure", file=sys.stderr)
        return 1
    except Exception:
        print("compact: internal failure", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
