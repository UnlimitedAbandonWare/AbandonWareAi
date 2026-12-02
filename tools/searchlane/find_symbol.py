#!/usr/bin/env python3
"""find_symbol.py - symbol/class name -> canonical file:line locator (demo-1).

Usage:
    python -B tools/searchlane/find_symbol.py <Name> [--kind class|method]
           [--max 10] [--no-cache] [--root DIR]

Output lines: "rank path:line TAG..." (<=15 lines by default).

Ranking: COMPILED (root main sourceSet main/java) > AUX (src/glmAgentMcp/java) >
TEST (src/test/java, src/chatUiTest/java, src/glmAgentMcpTest/java) >
SHADOW (.java outside every compiled/test source set) > QUARANTINE
(any 'quarantine' path segment). Among compiled same-name duplicates, the copy
with most inbound references (FQCN imports + same-package simple-name uses)
wins CANONICAL; the rest are marked DUP and the winner carries SHADOW-DUP xN.

Source-set SSOT: build.gradle.kts:830-850 (main java=main/java,
test=src/test/java, aux sourceSets src/chatUiTest/java, src/glmAgentMcp/java,
src/glmAgentMcpTest/java), build.gradle.kts:218-264 checkSourceSetHygiene
(:app module keeps no sourceSets -> app/** is uncompiled) and
springBoot.mainClass=com.example.lms.LmsApplication (build.gradle.kts:983).

Cache: var/searchlane/symidx.json, incremental by mtime+size.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CACHE_REL = "var/searchlane/symidx.json"

COMPILED_ROOTS = ("main/java/",)
AUX_ROOTS = ("src/glmAgentMcp/java/",)
TEST_ROOTS = ("src/test/java/", "src/chatUiTest/java/", "src/glmAgentMcpTest/java/")
LIVE_PREFIX = ("com/example/lms/", "ai/abandonware/nova/", "com/acme/aicore/")
# Referencer roots that count as wiring evidence: the Spring scan base
# (com.example.lms), autoconfigured nova/aicore packages, and test source sets.
LIVE_REF_ROOTS = (
    "main/java/com/example/lms",
    "main/java/ai/abandonware/nova",
    "main/java/com/acme/aicore",
    "src/test/java",
    "src/chatUiTest/java",
    "src/glmAgentMcp/java",
    "src/glmAgentMcpTest/java",
)

TYPE_RE = re.compile(r"\b(class|interface|enum|record|@interface)\s+([A-Za-z_]\w*)")
PKG_RE = re.compile(r"^\s*package\s+([\w.]+)\s*;")
SKIP_DIRS = {
    ".git", ".gradle", ".idea", ".vscode", "build", "out", "node_modules",
    "__pycache__", ".pytest_cache", ".ruff_cache", ".superpowers",
}
TAG = {0: "COMPILED", 1: "AUX", 2: "TEST", 3: "SHADOW", 4: "QUARANTINE"}


def have_rg():
    try:
        subprocess.run(["rg", "--version"], capture_output=True, timeout=5)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def java_files(root: Path, use_rg: bool):
    """Return posix-relative paths of all *.java files under root."""
    if use_rg:
        p = subprocess.run(
            ["rg", "--files", "-g", "*.java", "-g", "!build/**"],
            cwd=root, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60,
        )
        if p.returncode in (0, 1):
            return [ln.strip().replace("\\", "/") for ln in p.stdout.splitlines() if ln.strip()]
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if fn.endswith(".java"):
                rel = os.path.relpath(os.path.join(dirpath, fn), root)
                out.append(rel.replace("\\", "/"))
    return sorted(out)


def scan_file(path: Path):
    """Extract package + declared type names -> line numbers."""
    pkg = ""
    types = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for i, line in enumerate(fh, 1):
                if not pkg and PKG_RE.match(line):
                    pkg = PKG_RE.match(line).group(1)
                if ("class" in line or "interface" in line or "enum" in line
                        or "record" in line):
                    s = line.lstrip()
                    if s.startswith(("//", "*", "/*")):
                        continue
                    for m in TYPE_RE.finditer(line):
                        types.setdefault(m.group(2), i)
    except OSError:
        return None
    return pkg, types


def load_index(root: Path, use_rg: bool, no_cache: bool):
    cache_path = root / CACHE_REL
    old = {}
    if not no_cache and cache_path.is_file():
        try:
            old = json.loads(cache_path.read_text(encoding="utf-8")).get("files", {})
        except (OSError, json.JSONDecodeError):
            old = {}
    files = {}
    for rel in java_files(root, use_rg):
        try:
            st = os.stat(root / rel)
        except OSError:
            continue
        ent = old.get(rel)
        if ent and ent.get("mt") == st.st_mtime_ns and ent.get("sz") == st.st_size:
            files[rel] = ent
            continue
        r = scan_file(root / rel)
        if r is None:
            continue
        files[rel] = {
            "mt": st.st_mtime_ns,
            "sz": st.st_size,
            "pkg": r[0],
            "types": r[1],
        }
    if not no_cache:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"version": 1, "files": files}, separators=(",", ":")),
            encoding="utf-8",
        )
        os.replace(tmp, cache_path)
    return files


def tier(rel: str) -> int:
    parts = rel.split("/")
    if "quarantine" in parts[:-1]:
        return 4
    if any(rel.startswith(r) for r in COMPILED_ROOTS):
        return 0
    if any(rel.startswith(r) for r in AUX_ROOTS):
        return 1
    if any(rel.startswith(r) for r in TEST_ROOTS):
        return 2
    return 3


def live_rank(rel: str) -> int:
    for i, p in enumerate(LIVE_PREFIX):
        if rel.startswith("main/java/" + p):
            return i
    return len(LIVE_PREFIX)


def rg_lines(args, root: Path):
    p = subprocess.run(["rg", *args], cwd=root, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=60)
    return p.stdout.splitlines()


def count_refs(rel: str, name: str, pkg: str, root: Path, use_rg: bool) -> int:
    """Inbound references that count as wiring evidence.

    - FQCN with a boundary guard `(^|[^A-Za-z0-9_.])` so
      'service.NaverSearchService' cannot match the tail of
      'com.example.lms.service.NaverSearchService'.
    - Only files under LIVE_REF_ROOTS count, so a self-contained shadow tree
      (e.g. main/java/service/** referencing itself) cannot bootstrap refs.
    - Plus same-package simple-name uses, but only for candidates that live
      under a live prefix themselves.
    """
    fqcn = f"{pkg}.{name}" if pkg else name
    boundary = r"(^|[^A-Za-z0-9_.])" + re.escape(fqcn) + r"\b"
    word = r"\b" + re.escape(name) + r"\b"
    ref_roots = [p for p in LIVE_REF_ROOTS if (root / p).is_dir()]
    pkgdir = "/".join(rel.split("/")[:-1])
    same_pkg_ok = live_rank(rel) < len(LIVE_PREFIX)
    refs = set()
    if use_rg:
        if ref_roots:
            for ln in rg_lines(
                ["-l", "-g", "*.java", "-e", boundary, "--", *ref_roots], root
            ):
                refs.add(ln.strip().replace("\\", "/"))
        if same_pkg_ok:
            for ln in rg_lines(
                ["-l", "-g", "*.java", "-e", word, "--", pkgdir], root
            ):
                refs.add(ln.strip().replace("\\", "/"))
    else:
        fqcn_re = re.compile(boundary)
        word_re = re.compile(word)
        for other in java_files(root, False):
            in_ref_root = any(other.startswith(p + "/") for p in ref_roots)
            same_pkg = same_pkg_ok and other.startswith(pkgdir + "/")
            if not (in_ref_root or same_pkg):
                continue
            try:
                txt = (root / other).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if (in_ref_root and fqcn_re.search(txt)) or (
                same_pkg and word_re.search(txt)
            ):
                refs.add(other)
    refs.discard(rel)
    return len(refs)


def find_methods(name: str, root: Path, use_rg: bool):
    """Loose method-definition locator: '<ret> name(' where name is not a
    call site (not preceded by '.' or 'new')."""
    hits = []
    pat = re.compile(
        r"^\s*(?:@\w[\w.]*(\s*\([^)]*\))?\s*)*"
        r"(?:public|protected|private|static|final|abstract|synchronized|native|default|\s)+"
        r"[\w<>\[\],.\s?*&]+\b" + re.escape(name) + r"\s*\("
    )
    cands = []
    if use_rg:
        for ln in rg_lines(["-n", "-g", "*.java", "-e",
                            r"\b" + re.escape(name) + r"\s*\("], root):
            m = re.match(r"^(.*?):(\d+):(.*)$", ln)
            if m:
                cands.append((m.group(1).replace("\\", "/"), int(m.group(2)), m.group(3)))
    else:
        word = re.compile(r"\b" + re.escape(name) + r"\s*\(")
        for rel in java_files(root, False):
            try:
                with open(root / rel, "r", encoding="utf-8", errors="replace") as fh:
                    for i, line in enumerate(fh, 1):
                        if word.search(line):
                            cands.append((rel, i, line))
            except OSError:
                continue
    for rel, ln, line in cands:
        if pat.match(line):
            hits.append((rel, ln))
    return hits


def main():
    ap = argparse.ArgumentParser(description="demo-1 symbol -> canonical file:line locator")
    ap.add_argument("name")
    ap.add_argument("--kind", choices=["class", "method"], default="class")
    ap.add_argument("--max", type=int, default=10)
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--root", default=str(ROOT))
    args = ap.parse_args()

    root = Path(args.root).resolve()
    use_rg = have_rg()
    t0 = time.perf_counter()

    if args.kind == "method":
        hits = [(rel, ln, "") for rel, ln in find_methods(args.name, root, use_rg)]
        pkgs = {}
    else:
        idx = load_index(root, use_rg, args.no_cache)
        hits = []
        pkgs = {}
        for rel, ent in idx.items():
            if args.name in ent.get("types", {}):
                hits.append((rel, ent["types"][args.name], ent.get("pkg", "")))
        pkgs = {rel: pkg for rel, _, pkg in hits}

    if not hits:
        print(f"no hits: {args.name} (kind={args.kind})")
        return 1

    rows = []
    for rel, ln, pkg in hits:
        t = tier(rel)
        rows.append({"rel": rel, "ln": ln, "tier": t, "pkg": pkg, "refs": 0})

    compiled = [r for r in rows if r["tier"] <= 1]
    if args.kind == "class" and len(compiled) > 1:
        for r in compiled:
            r["refs"] = count_refs(r["rel"], args.name, r["pkg"], root, use_rg)

    rows.sort(key=lambda r: (r["tier"], -r["refs"], live_rank(r["rel"]), r["rel"]))

    dup_sites = sum(1 for r in rows if r["tier"] in (0, 1, 3, 4))
    top = rows[0]
    top_tags = [TAG[top["tier"]]]
    if top["tier"] <= 1:
        top_tags.append("CANONICAL")
    if dup_sites >= 2:
        top_tags.append(f"SHADOW-DUP x{dup_sites}")
    if top["refs"]:
        top_tags.append(f"refs={top['refs']}")

    if top["tier"] > 1:
        print(f"NO-COMPILED-HIT {args.name}: only shadow/test/quarantine copies found")

    out = []
    seen_top = False
    for i, r in enumerate(rows[: args.max], 1):
        tags = top_tags if i == 1 else [TAG[r["tier"]]]
        if i > 1 and r["tier"] <= 1:
            tags.append("DUP")
        if i > 1 and r["refs"]:
            tags.append(f"refs={r['refs']}")
        if i == 1:
            seen_top = True
        out.append(f"{i} {r['rel']}:{r['ln']} {' '.join(tags)}")
    if not seen_top:
        out.insert(0, "")
    hidden = len(rows) - args.max
    if hidden > 0:
        out.append(f"... +{hidden} more")
    print("\n".join(out))
    elapsed = time.perf_counter() - t0
    print(f"# {elapsed:.2f}s cache={'off' if args.no_cache else 'on'} engine={'rg' if use_rg else 'py'}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
