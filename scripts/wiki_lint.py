"""Lint source-grounded Markdown wiki pages without network or LLM calls.

Front matter is a JSON object (a YAML-compatible subset) delimited by ---.
Exit 0: PASS, 1: stale/broken/conflicting evidence, 2: invalid input or I/O.
Only explicit, globally named facts are compared; prose is never guessed.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat
import sys


# Consume the complete token, ending only at whitespace/Markdown punctuation.
# A sentence's terminal period is removed below; internal suffixes remain invalid.
CITATION = re.compile(r'''(?<![\w./-])((?:\.[A-Za-z0-9_-]+/)?[A-Za-z0-9_][A-Za-z0-9_./-]*\.[A-Za-z0-9]+):([^\s`"'\[\](){}<>;,!?]+)''')
SUFFIXES = {".java", ".js", ".cjs", ".mjs", ".py", ".md", ".yml", ".yaml", ".kts", ".gradle", ".bat", ".ps1", ".properties", ".toml"}
PREFIXES = ("main/java/", "main/resources/", "src/test/", "scripts/", "docs/", "configs/", "__patch_drop__/", ".agents/skills/")
ROOT_FILES = {"AGENTS.md", "build.gradle.kts", "settings.gradle.kts", "gradle.properties", "Start-RAG.bat", "Verify-RAG.bat", "Status-RAG.bat", "Close-RAG.bat", "Start-Meta-Display.bat"}


class WikiError(ValueError):
    pass


def safe_path(root: Path, value: str) -> Path:
    """Validate before reading, including Windows junctions and secret paths."""
    if not isinstance(value, str) or "\\" in value or ":" in value:
        raise WikiError("unsafe-source-path")
    rel = PurePosixPath(value)
    parts = [p.lower() for p in rel.parts]
    if rel.is_absolute() or ".." in rel.parts or rel.as_posix() != value:
        raise WikiError("unsafe-source-path")
    if any(p.startswith(".env") or p in {".secrets", ".git", ".auth", "node_modules", "build"}
           or "secret" in p or "storage-state" in p for p in parts):
        raise WikiError("private-source-rejected")
    if rel.suffix.lower() not in SUFFIXES or not (value in ROOT_FILES or value.startswith(PREFIXES)):
        raise WikiError("source-outside-code-doc-scope")
    candidate = root / value
    for component in (candidate, *candidate.parents):
        if component == root:
            break
        if component.exists() or component.is_symlink():
            info = component.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise WikiError("source-link-rejected")
    if not candidate.resolve().is_relative_to(root):
        raise WikiError("unsafe-source-path")
    return candidate


def load_pages(root: Path, wiki: str = "docs/wiki") -> list[dict]:
    directory = safe_path(root, wiki + "/index.md").parent
    paths = sorted(directory.glob("*.md"))
    if not paths:
        raise WikiError("wiki-pages-missing")
    pages = []
    for path in paths:
        name = path.relative_to(root).as_posix()
        safe_path(root, name)
        text = path.read_text(encoding="utf-8-sig")
        chunks = text.split("\n---\n", 1)
        if not text.startswith("---\n") or len(chunks) != 2:
            raise WikiError("front-matter-required")
        try:
            meta = json.loads(chunks[0][4:])
        except json.JSONDecodeError as exc:
            raise WikiError("front-matter-invalid-json") from exc
        if not isinstance(meta, dict) or not isinstance(meta.get("sources"), list) or not meta["sources"]:
            raise WikiError("sources-required")
        if not isinstance(meta.get("owner_session"), str) or not meta["owner_session"].strip():
            raise WikiError("owner-session-required")
        try:
            verified = datetime.fromisoformat(meta["verified_at"].replace("Z", "+00:00"))
            if verified.tzinfo is None:
                raise ValueError()
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise WikiError("verified-at-timezone-required") from exc
        sources = {}
        for source in meta["sources"]:
            if not isinstance(source, dict) or not re.fullmatch(r"[0-9a-f]{12}", str(source.get("sha12", ""))):
                raise WikiError("source-sha12-required")
            target = source.get("path")
            safe_path(root, target)
            if target in sources:
                raise WikiError("duplicate-source")
            sources[target] = source["sha12"]
        facts = meta.get("facts", {})
        if not isinstance(facts, dict) or any(not isinstance(k, str) or not k.strip()
                or type(v) not in (str, int, float, bool, type(None)) for k, v in facts.items()):
            raise WikiError("explicit-scalar-facts-required")
        pages.append({"path": name, "sources": sources, "facts": facts, "body": chunks[1]})
    return pages


def source_snapshot(root: Path, paths) -> dict:
    result = {}
    for name in sorted(set(paths)):
        path = safe_path(root, name)
        if not path.is_file():
            result[name] = None
            continue
        data = path.read_bytes()
        result[name] = {"sha12": hashlib.sha256(data).hexdigest()[:12],
                        "lines": len(data.decode("utf-8-sig").splitlines())}
    return result


def lint(root: Path, wiki: str = "docs/wiki") -> dict:
    pages = load_pages(root, wiki)
    snapshot = source_snapshot(root, (s for p in pages for s in p["sources"]))
    issues, facts = [], {}
    for page in pages:
        def issue(code, **detail):
            issues.append({"code": code, "page": page["path"], **detail})
        for name, expected in page["sources"].items():
            current = snapshot[name]
            if current is None:
                issue("BROKEN", source=name, reason="source-missing")
            elif current["sha12"] != expected:
                issue("STALE", source=name, expected=expected, actual=current["sha12"])
        citations = list(CITATION.finditer(page["body"]))
        if not citations:
            issue("BROKEN", reason="citations-missing")
        for match in citations:
            name, token = match.group(1), match.group(2).rstrip(".")
            safe_path(root, name)
            if not token.isdigit():
                issue("BROKEN", source=name, reason="invalid-line-token")
                continue
            line = int(token)
            if name not in page["sources"]:
                issue("UNDECLARED", source=name, line=line)
            elif snapshot[name] is not None and not 1 <= line <= snapshot[name]["lines"]:
                issue("BROKEN", source=name, line=line, reason="line-out-of-range")
        for key, value in page["facts"].items():
            canonical = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
            prior = facts.get(key)
            if prior and prior[0] != canonical:
                issue("CONFLICT", key=key, other_page=prior[1])
            else:
                facts[key] = (canonical, page["path"])
    return {"status": "FAIL" if issues else "PASS", "page_count": len(pages),
            "source_count": len(snapshot), "issues": issues}


def emit(result: dict):
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    print(f"wiki: {result['status']} pages={result.get('page_count', 0)} issues={len(result.get('issues', []))}")


def parser(description: str):
    result = argparse.ArgumentParser(description=description)
    result.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    result.add_argument("--wiki", default="docs/wiki", help="Repository-relative flat wiki directory")
    return result


def main(argv=None):
    args = parser(__doc__).parse_args(argv)
    try:
        result = lint(args.root.resolve(), args.wiki)
    except (WikiError, OSError, UnicodeError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, WikiError) else "wiki-input-unreadable"
        emit({"status": "ERROR", "issues": [{"code": "INPUT", "reason": reason}]})
        return 2
    emit(result)
    return 1 if result["issues"] else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
