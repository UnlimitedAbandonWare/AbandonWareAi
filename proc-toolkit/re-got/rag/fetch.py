#!/usr/bin/env python3
"""Offline BM25 retrieval for re-got; Python 3.11 standard library only."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Iterable


REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ROOTS = tuple(REPO_ROOT / name for name in (
    "docs/agents-rules", "proc-toolkit/scores", "proc-toolkit/_shared", "var/re-store",
))
MAX_FILE_BYTES = 512 * 1024
MAX_FILES = 2000
MAX_SNIPPET_CHARS = 320
_WORDS = re.compile(r"\w+", re.UNICODE)
_HANGUL = re.compile(r"[가-힣]+")

# Only the helper's pure BM25 functions are used. Its optional YAML import is
# inside load_config(), which this module never calls (nor its cache/CLI code).
_helper_spec = importlib.util.spec_from_file_location(
    "_re_got_stdlib_bm25", REPO_ROOT / "scripts/rag_eval/hard_negative_mine.py",
)
_helper = importlib.util.module_from_spec(_helper_spec)
_helper_spec.loader.exec_module(_helper)
bm25_index = _helper.bm25_index
bm25_scores = _helper.bm25_scores


def tokenize(text: str) -> list[str]:
    """Split on non-word characters, retaining words and Hangul bigrams."""
    tokens = []
    for word in _WORDS.findall(text.casefold()):
        tokens.append(word)
        for run in _HANGUL.findall(word):
            tokens.extend(run[i:i + 2] for i in range(len(run) - 1)
                          if run[i:i + 2] != word)
    return tokens


def _denied(path: Path) -> bool:
    for part in path.parts:
        name = part.casefold()
        if (name.startswith(".env") or name in {".secrets", "auth.json"}
                or name.endswith((".key", ".pem"))):
            return True
    return False


def _is_link(path: Path) -> bool:
    """Reject symlinks and Windows junction/reparse points without following."""
    info = path.lstat()
    return (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, "st_file_attributes", 0)
                    & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)))


def _safe_root(path: Path) -> bool:
    if _denied(path):
        return False
    try:
        return not any(_is_link(part) for part in (path, *path.parents))
    except OSError:
        return False


def _root_list(roots) -> list[Path]:
    if roots is None:
        return list(DEFAULT_ROOTS)
    if isinstance(roots, str):
        roots = [root.strip() for root in roots.split(";") if root.strip()]
    elif isinstance(roots, os.PathLike):
        roots = [roots]
    return [Path(os.path.abspath(os.fspath(root))) for root in roots]


def _candidate_files(roots: Iterable[Path]):
    """Yield eligible regular files once, in stable traversal order."""
    seen = set()
    count = 0
    for root in roots:
        if not _safe_root(root):
            continue
        if root.is_file():
            walks = [(str(root.parent), [], [root.name])]
        else:
            walks = os.walk(root, followlinks=False)
        for directory, dirs, files in walks:
            parent = Path(directory)
            allowed_dirs = []
            for name in sorted(dirs):
                path = parent / name
                try:
                    if not _denied(path) and not _is_link(path):
                        allowed_dirs.append(name)
                except OSError:
                    continue
            dirs[:] = allowed_dirs
            for name in sorted(files):
                path = parent / name
                identity = os.path.normcase(str(path))
                if identity in seen or _denied(path):
                    continue
                seen.add(identity)
                try:
                    info = path.lstat()
                    if (_is_link(path) or not stat.S_ISREG(info.st_mode)
                            or info.st_size > MAX_FILE_BYTES):
                        continue
                except OSError:
                    continue
                if count >= MAX_FILES:
                    return
                count += 1
                yield path


def _snippet(line: str, matches: set[str]) -> str:
    line = line.strip()
    folded = line.casefold()
    positions = [folded.find(term) for term in matches if term in folded]
    start = max(0, min(positions, default=0) - 80)
    return line[start:start + MAX_SNIPPET_CHARS]


def search(query: str, k: int = 5, roots=None) -> list[dict]:
    """Return up to k matching files with absolute paths and 1-based lines.

    roots may be an iterable of paths or a semicolon-delimited string. Explicit
    relative roots use the caller's cwd; omitted roots are anchored to the repo.
    Missing/unreadable/oversize/non-UTF-8/binary files are skipped without retry.
    """
    if k < 0:
        raise ValueError("k must be nonnegative")
    query_tokens = tokenize(query)
    if not query_tokens or k == 0:
        return []
    terms = set(query_tokens)
    documents = []
    locations = []
    for path in _candidate_files(_root_list(roots)):
        try:
            # The extra byte detects growth after the stat check. Never read an
            # unbounded file, even when another process is still appending it.
            with path.open("rb") as stream:
                raw = stream.read(MAX_FILE_BYTES + 1)
            if len(raw) > MAX_FILE_BYTES or b"\0" in raw:
                continue
            text = raw.decode("utf-8-sig")
        except (OSError, UnicodeError):
            continue
        tokens = []
        best_line, best_snippet, best_overlap = 1, "", 0
        for number, line in enumerate(text.splitlines(), 1):
            line_tokens = tokenize(line)
            tokens.extend(line_tokens)
            overlap = terms.intersection(line_tokens)
            if len(overlap) > best_overlap:
                best_line = number
                best_snippet = _snippet(line, overlap)
                best_overlap = len(overlap)
        if tokens:
            documents.append(tokens)
            locations.append((path, best_line, best_snippet))
    if not documents:
        return []
    scores = bm25_scores(query_tokens, bm25_index(documents))
    hits = [
        {"path": str(path), "line": line, "snippet": snippet, "score": float(score)}
        for (path, line, snippet), score in zip(locations, scores) if score > 0
    ]
    hits.sort(key=lambda hit: (-hit["score"], hit["path"]))
    return hits[:k]


def _nonnegative(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("k must be nonnegative")
    return number


def _cli_roots(value: str) -> list[str]:
    roots = [part.strip() for part in value.split(";") if part.strip()]
    if not roots:
        raise argparse.ArgumentTypeError("roots must contain at least one path")
    return roots


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--query", required=True)
    parser.add_argument("--k", type=_nonnegative, default=5)
    parser.add_argument("--roots", type=_cli_roots)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        payload = {"query": args.query, "hits": search(args.query, args.k, args.roots)}
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
        return 0
    except Exception as exc:
        # Exception type only: no private query, path, or file contents in logs.
        print("fetch: " + type(exc).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
