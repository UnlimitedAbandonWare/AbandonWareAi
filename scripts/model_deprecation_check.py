"""model_deprecation_check — scan demo-1 sources for live references to
retired/deprecated provider model ids listed in configs/deprecations.yaml.

A hit is "live" when the id appears outside comments outside allowlisted
paths. Commented lines, javadoc, denylist entries, docs, and ledger preimages
are ignored (see `allowlist` in the registry).

Usage:
  python -B scripts/model_deprecation_check.py scan [--root .] [--format json|text]
  python -B scripts/model_deprecation_check.py list
  python -B scripts/model_deprecation_check.py scan --warn-days 30

Exit codes: 0 = clean (warnings allowed), 1 = live retired/shutdown hits,
2 = config/IO error.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY = ROOT / "configs" / "deprecations.yaml"

SCAN_EXTS = {".java", ".yaml", ".yml", ".properties", ".xml", ".kts", ".gradle"}
HASH_COMMENT_EXTS = {".yaml", ".yml", ".properties"}
SLASH_COMMENT_EXTS = {".java", ".kts", ".gradle"}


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
    in_block = False
    for line in lines:
        out = []
        i = 0
        while i < len(line):
            if in_block:
                end = line.find("*/", i)
                if end == -1:
                    i = len(line)
                    break
                in_block = False
                i = end + 2
                continue
            if line.startswith("//", i):
                break
            if line.startswith("/*", i):
                in_block = True
                i += 2
                continue
            out.append(line[i])
            i += 1
        yield "".join(out)


def live_lines(path: Path):
    """Return [(lineno, code)] with comments removed per file type."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    ext = path.suffix.lower()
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
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):  # secondbot-1018: no subcommand crashed with AttributeError
        ap.print_help()
        return 2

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
