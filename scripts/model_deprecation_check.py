"""model_deprecation_check — scan demo-1 sources for live references to
retired/deprecated provider model ids listed in configs/deprecations.yaml.

A hit is "live" when the id appears outside comments outside allowlisted
paths. Commented lines, javadoc, denylist entries, docs, and ledger preimages
are ignored (see `allowlist` in the registry).

Usage:
  python -B scripts/model_deprecation_check.py scan [--root .] [--format json|text]
  python -B scripts/model_deprecation_check.py list
  python -B scripts/model_deprecation_check.py scan --warn-days 30
  python -B scripts/model_deprecation_check.py impact --input confirmed-changes.json

Impact input is a JSON array of records with confirmed, provider, kind,
subject and source fields, plus optional effective and replacement fields.
It emits JSON with active source locations for confirmed changes.

Exit codes: 0 = clean (warnings allowed), 1 = live retired/shutdown hits,
2 = config/IO error.
"""
from __future__ import annotations

import argparse
import fnmatch
import io
import json
import os
import re
import stat
import sys
import tokenize
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY = ROOT / "configs" / "deprecations.yaml"

SCAN_EXTS = {".java", ".yaml", ".yml", ".properties", ".xml", ".kts", ".gradle"}
HASH_COMMENT_EXTS = {".yaml", ".yml", ".properties"}
SLASH_COMMENT_EXTS = {".java", ".kts", ".gradle"}

IMPACT_ROOTS = ("main/java", "main/resources", "scripts/apikit/providers")
IMPACT_EXTS = SCAN_EXTS | {".py", ".json", ".toml"}
API_SUBJECT = re.compile(r"(?:[A-Za-z0-9][\w.-]*(?:/[\w.-]+)*|/v\d+[\w./-]+)", re.ASCII)
SOURCE_HOSTS = {
    "gemini": {"ai.google.dev", "aistudio.google.com"},
    "openai": {"developers.openai.com", "platform.openai.com", "openai.com"},
    "groq": {"console.groq.com", "groq.com"},
}
IMPACT_ACTIONS = {
    "retirement": "Review the model pin, its replacement, and fallback routing.",
    "pricing": "Review usage, budget limits, and fallback cost for these callers.",
    "limits": "Review quotas, concurrency, and rate-limit handling for these callers.",
    "structure": "Review the request adapter and run a contract test for these callers.",
}
API_ORIGINS = {
    "gemini": "generativelanguage.googleapis.com",
    "openai": "api.openai.com",
}


# ---------- registry loading (PyYAML if present, else fixed-subset parser) ---

def _mini_yaml(text: str) -> dict:
    """Parse the fixed subset used by configs/deprecations.yaml:
    top-level scalars and top-level lists of `key: value` maps or strings."""
    out: dict = {}
    key = None
    for raw in text.splitlines():
        if raw.lstrip().startswith("#"):
            continue
        stripped = raw.split("#", 1)[0].rstrip().strip()
        if not stripped:
            continue
        if not raw.startswith((" ", "\t")) and ":" in stripped:
            k, _, v = stripped.partition(":")
            key = k.strip()
            out[key] = _scalar(v) if v.strip() else []
            continue
        if key is None:
            continue
        if stripped.startswith("- "):
            item = stripped[2:]
            if ":" in item:
                k2, _, v2 = item.partition(":")
                entry = {k2.strip(): _scalar(v2)}
                if not isinstance(out.get(key), list):
                    out[key] = []
                out[key].append(entry)
                out.setdefault("__last", None)
                out["__last"] = entry
            else:
                if not isinstance(out.get(key), list):
                    out[key] = []
                out[key].append(_scalar(item))
            continue
        last = out.get("__last")
        if isinstance(last, dict) and ":" in stripped:
            k2, _, v2 = stripped.partition(":")
            last[k2.strip()] = _scalar(v2)
    out.pop("__last", None)
    return out


def _scalar(v: str):
    v = v.strip().strip('"').strip("'")
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    return v


def load_registry(path=None):
    p = Path(path) if path else DEFAULT_REGISTRY
    text = p.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore
        data = yaml.safe_load(text)
        return data if isinstance(data, dict) else {}
    except ImportError:
        return _mini_yaml(text)


# ---------- comment-aware scanning ---------------------------------------------

def _strip_java_comments(lines):
    """Yield code-only lines for .java/.kts/.gradle (// and /* */ aware)."""
    pieces = re.compile(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|//|/\*|\*/''')
    in_block = False
    for line in lines:
        out = []
        start = 0
        while start < len(line):
            if in_block:
                end = line.find("*/", start)
                if end == -1:
                    break
                in_block, start = False, end + 2
                continue
            marker = pieces.search(line, start)
            if marker is None:
                out.append(line[start:])
                break
            out.append(line[start:marker.start()])
            if marker[0] == "//":
                break
            if marker[0] == "/*":
                in_block = True
            else:
                out.append(marker[0])
            start = marker.end()
        yield "".join(out)


def live_lines(path: Path):
    """Return [(lineno, code)] with comments removed per file type."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    ext = path.suffix.lower()
    if ext == ".py":
        try:
            tokens = tokenize.generate_tokens(io.StringIO("\n".join(lines)).readline)
            for token in tokens:
                if token.type == tokenize.COMMENT:
                    line, start = token.start
                    lines[line - 1] = lines[line - 1][:start]
        except (SyntaxError, tokenize.TokenError):
            return []
    if ext in SLASH_COMMENT_EXTS:
        return [(i + 1, c) for i, c in enumerate(_strip_java_comments(lines))]
    if ext in HASH_COMMENT_EXTS:
        out = []
        for i, line in enumerate(lines):
            if line.lstrip().startswith("#"):
                continue
            out.append((i + 1, line))
        return out
    return [(i + 1, l) for i, l in enumerate(lines)]


def _is_allowlisted(rel: str, patterns):
    rel = rel.replace("\\", "/")
    return any(fnmatch.fnmatch(rel, pat) for pat in patterns)


def _eol_past(entry, today):
    eol = entry.get("eol")
    if not eol:
        return False
    try:
        return date.fromisoformat(str(eol)) <= today
    except ValueError:
        return False


def scan(root=None, registry=None, warn_days=None, today=None):
    root = Path(root) if root else ROOT
    reg = registry if registry is not None else load_registry()
    today = today or date.today()
    allow = reg.get("allowlist") or []
    roots = reg.get("scanRoots") or ["main", "configs"]

    dead, watch = {}, {}
    for e in reg.get("deprecations") or []:
        if isinstance(e, dict) and e.get("id"):
            status = str(e.get("status", "retired"))
            if status == "deprecated" and not _eol_past(e, today):
                watch[str(e["id"])] = e
            else:
                dead[str(e["id"])] = e
    for e in reg.get("watch") or []:
        if isinstance(e, dict) and e.get("id"):
            mid = str(e["id"])
            if _eol_past(e, today):
                e = dict(e, status="shutdown")
                dead[mid] = e
            else:
                watch[mid] = e

    hits, warnings = [], []
    warn_before = None
    if warn_days is not None:
        from datetime import timedelta
        warn_before = today + timedelta(days=int(warn_days))

    for relroot in roots:
        base = root / relroot
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in SCAN_EXTS:
                continue
            rel = str(path.relative_to(root))
            if _is_allowlisted(rel, allow):
                continue
            for lineno, code in live_lines(path):
                for mid, entry in dead.items():
                    if re.search(r"(?<![\w./-])" + re.escape(mid) + r"(?![\w./-])", code):
                        hits.append({"file": rel.replace("\\", "/"), "line": lineno,
                                     "id": mid, "status": entry.get("status"),
                                     "replacement": entry.get("replacement")})
                for mid, entry in watch.items():
                    if re.search(r"(?<![\w./-])" + re.escape(mid) + r"(?![\w./-])", code):
                        warnings.append({"file": rel.replace("\\", "/"), "line": lineno,
                                         "id": mid, "status": entry.get("status"),
                                         "replacement": entry.get("replacement"),
                                         "eol": entry.get("eol")})
    if warn_before is not None:
        for e in list(dead.values()) + list(watch.values()):
            eol = e.get("eol")
            if not eol:
                continue
            try:
                d = date.fromisoformat(str(eol))
            except ValueError:
                continue
            if today < d <= warn_before:
                warnings.append({"id": e.get("id"), "status": "eol_soon",
                                 "eol": str(eol), "replacement": e.get("replacement")})
    return {"hits": hits, "warnings": warnings,
            "registrySize": len(dead) + len(watch)}


def impact_files(root):
    """Scope the report to runtime source and provider adapters."""
    def safe_path(path):
        name = path.name.lower()
        if name.startswith(".") or re.search(r"secret|credential|dpapi|allowlist|^auth[._-]", name):
            return False
        info = path.lstat()
        return not (stat.S_ISLNK(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)

    for name in IMPACT_ROOTS:
        base = root
        for part in Path(name).parts:
            base /= part
            if not base.exists() or not safe_path(base) or not base.is_dir():
                break
        else:
            for directory, dirs, files in os.walk(base):
                directory = Path(directory)
                dirs[:] = sorted(d for d in dirs if safe_path(directory / d))
                for name in sorted(files):
                    path = directory / name
                    if path.suffix.lower() in IMPACT_EXTS and safe_path(path) and path.is_file():
                        yield path


def confirmed_changes(payload):
    if not isinstance(payload, list):
        raise ValueError("expected an array of provider changes")
    changes = []
    seen = set()
    for row in payload:
        if not isinstance(row, dict) or not isinstance(row.get("confirmed"), bool):
            raise ValueError("provider change requires an explicit confirmed flag")
        if not row["confirmed"]:
            continue
        provider, kind, subject, source = (row.get(key) for key in ("provider", "kind", "subject", "source"))
        if not all(isinstance(value, str) for value in (provider, kind, subject, source)):
            raise ValueError("provider change requires provider, kind, subject, and source strings")
        if not API_SUBJECT.fullmatch(subject):
            raise ValueError("invalid model ID or API path")
        url = urlsplit(source)
        if (kind not in IMPACT_ACTIONS or url.scheme != "https"
                or url.netloc not in SOURCE_HOSTS.get(provider, ()) or url.query
                or not re.fullmatch(r"/[a-zA-Z0-9_./-]+", url.path)
                or not re.fullmatch(r"[a-zA-Z0-9_.-]*", url.fragment)
                or source != url.geturl()):
            raise ValueError("unsupported change kind or official source URL")
        effective = row.get("effective")
        if effective is not None and (not isinstance(effective, str)
                                      or date.fromisoformat(effective).isoformat() != effective):
            raise ValueError("effective must be YYYY-MM-DD")
        replacement = row.get("replacement")
        if replacement is not None and (not isinstance(replacement, str)
                                        or not API_SUBJECT.fullmatch(replacement)):
            raise ValueError("invalid replacement model ID or API path")
        key = (provider, kind, subject, effective, replacement)
        if key in seen:
            continue
        seen.add(key)
        changes.append({"provider": provider, "kind": kind, "subject": subject,
                        "source": source, "effective": effective, "replacement": replacement,
                        "action": IMPACT_ACTIONS[kind], "locations": []})
    return changes


def source_impact(root, payload):
    changes = confirmed_changes(payload)
    if not changes:
        return []
    patterns = []
    for row in changes:
        subject = row["subject"]
        if row["kind"] == "limits" and subject == API_ORIGINS.get(row["provider"]):
            pattern = r"(?<![\w./-])https://" + re.escape(subject) + r"(?=/|[\s\"'\x60}]|$)"
        else:
            prefix = "" if subject.startswith("/") else r"(?<![\w./-])"
            if row["provider"] == "openai" and row["kind"] in {"pricing", "limits"}:
                # ChatGPT OAuth routes do not use the public API's prices or tier limits.
                prefix += r"(?<!chatgpt-oauth:)"
            pattern = prefix + re.escape(subject) + r"(?![\w./-])"
        patterns.append((row, re.compile(pattern)))
    for path in impact_files(root):
        for line, code in live_lines(path):
            for row, pattern in patterns:
                if pattern.search(code):
                    row["locations"].append({"file": path.relative_to(root).as_posix(), "line": line})
    return [row for row in changes if row["locations"]]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd")
    for name in ("scan", "list"):
        p = sub.add_parser(name)
        p.add_argument("--root", default=str(ROOT))
        p.add_argument("--config", default=None)
        p.add_argument("--format", choices=["json", "text"], default="text")
        if name == "scan":
            p.add_argument("--warn-days", type=int, default=None)
        p.add_argument("--today", default=None, help="YYYY-MM-DD override")
    impact = sub.add_parser("impact", help="report confirmed provider changes with runtime references")
    impact.add_argument("--root", default=str(ROOT))
    impact.add_argument("--input", type=Path, required=True)
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):  # secondbot-1018: no subcommand crashed with AttributeError
        ap.print_help()
        return 2

    if args.cmd == "impact":
        try:
            if not Path(args.root).is_dir():
                raise ValueError("invalid source root")
            payload = json.loads(args.input.read_text(encoding="utf-8"))
            result = source_impact(Path(args.root), payload)
        except (OSError, ValueError):
            print('{"error":"provider_impact_input_or_scan_failed"}', file=sys.stderr)
            return 2
        print(json.dumps({"impacts": result}, ensure_ascii=False, indent=2))
        return 0

    try:
        reg = load_registry(args.config)
    except OSError as exc:
        print(json.dumps({"error": "registry_load_failed", "detail": str(exc)}))
        return 2

    if args.cmd == "list":
        entries = reg.get("deprecations") or []
        print(json.dumps({"deprecations": entries, "watch": reg.get("watch") or []},
                         ensure_ascii=False, indent=2))
        return 0

    today = date.fromisoformat(args.today) if args.today else date.today()
    res = scan(root=args.root, registry=reg, warn_days=args.warn_days, today=today)
    if args.format == "json":
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        for h in res["hits"]:
            print(f"HIT {h['file']}:{h['line']} id={h['id']} "
                  f"status={h['status']} -> use {h.get('replacement') or '?'}")
        for w in res["warnings"]:
            loc = f"{w['file']}:{w['line']}" if w.get("file") else "(registry)"
            print(f"WARN {loc} id={w['id']} status={w.get('status')} "
                  f"eol={w.get('eol')} -> {w.get('replacement') or '?'}")
        print(f"scan complete: {len(res['hits'])} live hits, "
              f"{len(res['warnings'])} warnings, registry={res['registrySize']} ids")
    return 1 if res["hits"] else 0


if __name__ == "__main__":
    sys.exit(main())
