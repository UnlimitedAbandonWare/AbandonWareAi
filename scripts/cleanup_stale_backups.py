#!/usr/bin/env python3
"""cleanup_stale_backups.py — Audit and safely quarantine stale rollback/.bak residuals.

Scope (per brief devin-rollback-stale-cleanup-20261113-1148):
  1. <repo>/scripts/**            — residual edit backups next to live tooling
  2. ~/grokbot-tools/**           — same class; residuals here collide with
                                    lease target scans and apply_patch
                                    preimage/context matching.

Residual name markers (file must still end with a backup suffix):
  .bak*  .orig  .rej  .prepatch  .save  .backup  .old  .broken  .disabled
  .bak_<tag>  .bak-<tag>  *~  (also mid-name markers like RESULT.bak-x.json)

A residual becomes a QUARANTINE CANDIDATE only when ALL hold:
  - it is a regular file (no dirs, no symlinks/reparse points)
  - its live sibling original exists in the same directory
  - mtime is older than --min-age-hours (default 24h)
  - no path part is in EXCLUDED_DIR_NAMES / matches EXCLUDED_DIR_RE
  - its basename is not referenced as a restore anchor in REFERENCE_DOCS

Cleanup is reversible: --execute MOVES candidates into
  data/agent-handoff/devin-devin-rollback-stale-cleanup-20261113-1148/quarantine/
preserving relative paths and writing quarantine-manifest.json (sha256 + bytes
+ original sibling) plus RESULTS.json / REPORT.md. Nothing is hard-deleted.
--restore moves manifest entries back. --verify checks manifest integrity and
confirms zero remaining candidates.

Protected paths (never moved):
  - data/device-resources, .env*, .secrets, auth.json, .git
  - main/, frontend/, node_modules/, __patch_drop__/, tmp/, var/, runs/,
    copy-*/archive-*/backup*/snapshot*/quarantine*/staging*/stage-*/build/dist/
    .venv*/venv/ dirs, inbox/outbox queue dirs
  - files modified within --min-age-hours
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time

FILE_ATTRIBUTE_REPARSE_POINT = 0x400

REPO_ROOT = Path(__file__).resolve().parents[1]
GROK_TOOLS = Path.home() / "grokbot-tools"
REPORT_DIR = REPO_ROOT / "data" / "agent-handoff" / "devin-devin-rollback-stale-cleanup-20261113-1148"
RESULTS_JSON = REPORT_DIR / "AUDIT_RESULTS.json"
REPORT_MD = REPORT_DIR / "AUDIT_REPORT.md"
QUAR_DIR = REPORT_DIR / "quarantine"
MANIFEST_JSON = REPORT_DIR / "quarantine-manifest.json"

STALE_SECONDS = 24 * 3600

# Residual marker: a backup suffix somewhere after the live extension.
RESIDUAL_RE = re.compile(
    r"(?i)\.(?:bak|orig|rej|prepatch|save|backup|old|broken|disabled|swp|copy)"
    r"(?:[-_.][^\\]*)?$"
)
TILDE_RE = re.compile(r"~$")

# Directory parts that exclude a file from candidacy anywhere in either root.
EXCLUDED_DIR_NAMES = {
    ".git", "node_modules", "__pycache__", "__patch_drop__", ".secrets",
    "tmp", "tmp-view", "var", "runs", "inbox", "outbox", "dist", "build",
    "main", "frontend", "device-resources",
    "backup", "backups", "bak", "archive", "archives", "snapshot", "snapshots",
}
EXCLUDED_DIR_RE = re.compile(
    r"(?i)^(?:copy|archive|backup|backups|snapshot|quarantine|staging|stage|"
    r"cleaner|apply|bak|\.venv|venv|env)[-_]"
)
EXCLUDED_TOP_NAMES = {
    # whole grokbot-tools subtrees that are records/staging, not tool dirs
    "tmp", "tmp-view", "var", "runs", "backup", "backups", "bak", "stage3",
    "stage-20261009", "staging-20261009", "apply-2110", "cleaner-20261101",
    "md40-stage", "__patch_drop__", "data", "reports", "briefs", "handoff",
    "channel", "memhub", "skill_absorb_20261110",
}

SECRET_NAME_RE = re.compile(r"(?i)^(?:\.env|\.secrets|auth\.json|.*\.(?:pem|key|pfx|p12|jks))")

# Docs that may name a .bak file as a rollback/restore anchor.
REFERENCE_DOCS = [
    REPO_ROOT / "AGENTS.md",
    Path.home() / ".codeium" / "windsurf" / "memories" / "global_rules.md",
    GROK_TOOLS / "AGENTS.global.md",
    GROK_TOOLS / "AGENTS.repo.md",
    GROK_TOOLS / "README.md",
]
REFERENCE_DOC_GLOBS = [
    (REPO_ROOT / "docs" / "agents-rules", "*.md"),
    (REPO_ROOT / ".windsurf" / "rules", "*"),
]


def is_long(p: Path) -> str:
    """Windows long-path safe absolute string."""
    s = str(p)
    if s.startswith("\\\\?\\"):
        return s
    return "\\\\?\\" + s if len(s) > 240 else s


def sha256_of(p: Path) -> str:
    h = hashlib.sha256()
    with open(is_long(p), "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def is_residual_name(name: str) -> bool:
    return bool(RESIDUAL_RE.search(name) or TILDE_RE.search(name))


def original_candidates(name: str) -> list[str]:
    """Derive possible live-original names by removing the residual marker."""
    outs: list[str] = []
    m = re.search(r"(?i)\.(?:bak|orig|rej|prepatch|save|backup|old|broken|disabled|swp|copy)(?:[-_.]|$)", name)
    if m:
        base = name[: m.start()]
        tail = name[m.end():]
        outs.append(base)
        if "." in tail:
            outs.append(base + "." + tail.rsplit(".", 1)[1])
    if name.endswith("~"):
        outs.append(name[:-1])
    return [o for o in dict.fromkeys(outs) if o]


def live_original(file: Path) -> Path | None:
    for cand in original_candidates(file.name):
        sib = file.parent / cand
        if not os.path.isfile(is_long(sib)):
            continue
        if not is_residual_name(sib.name) or sib.name != file.name:
            return sib
    return None


def dir_parts_under(root: Path, p: Path) -> list[str]:
    try:
        rel = p.relative_to(root)
    except ValueError:
        return []
    return list(rel.parts[:-1])


def is_protected_path(root: Path, p: Path) -> str | None:
    """Return a reason code when p sits inside an excluded subtree."""
    parts = dir_parts_under(root, p)
    low = [x.lower() for x in parts]
    if root == GROK_TOOLS and parts and parts[0] in EXCLUDED_TOP_NAMES:
        return "excluded-top:" + parts[0]
    for part in low:
        if part in EXCLUDED_DIR_NAMES:
            return "excluded-dir:" + part
    for part in parts:
        if EXCLUDED_DIR_RE.match(part):
            return "excluded-dir-re:" + part
    if SECRET_NAME_RE.match(p.name):
        return "secret-name"
    return None


def load_reference_text() -> str:
    chunks: list[str] = []
    docs = [d for d in REFERENCE_DOCS if d.is_file()]
    for d, g in REFERENCE_DOC_GLOBS:
        if d.is_dir():
            docs.extend(sorted(d.glob(g)))
    for d in docs:
        try:
            chunks.append(d.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            pass
    return "\n".join(chunks)


def _is_reparse(entry) -> bool:
    """True for symlinks/junctions — never descend or move them."""
    try:
        if entry.is_symlink():
            return True
        st = entry.stat(follow_symlinks=False)
        return bool(st.st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT)
    except (OSError, AttributeError):
        return entry.is_symlink()


def iter_residual_files(root: Path):
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if _is_reparse(entry):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name in EXCLUDED_DIR_NAMES or EXCLUDED_DIR_RE.match(entry.name):
                                continue
                            if root == GROK_TOOLS and cur == root and entry.name in EXCLUDED_TOP_NAMES:
                                continue
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False) and is_residual_name(entry.name):
                            yield Path(entry.path)
                    except OSError:
                        continue
        except OSError:
            continue


def classify(root: Path, p: Path, ref_text: str, now: float, min_age: int) -> dict:
    rel = str(p.relative_to(root)) if p.is_relative_to(root) else str(p)
    rec = {"path": str(p), "rel": rel, "scope": "scripts" if root != GROK_TOOLS else "grokbot-tools"}
    reason = is_protected_path(root, p)
    if reason:
        rec["disposition"] = "keep_protected"
        rec["reason"] = reason
        return rec
    try:
        st = os.stat(is_long(p))
    except OSError as e:
        rec["disposition"] = "keep_error"
        rec["reason"] = "stat-failed:" + type(e).__name__
        return rec
    rec["bytes"] = st.st_size
    rec["mtimeUtc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime))
    if (now - st.st_mtime) < min_age:
        rec["disposition"] = "keep_recent"
        rec["reason"] = "mtime<min-age"
        return rec
    if p.name in ref_text:
        rec["disposition"] = "keep_referenced"
        rec["reason"] = "restore-anchor-named-in-docs"
        return rec
    orig = live_original(p)
    if orig is None:
        rec["disposition"] = "keep_orphan"
        rec["reason"] = "no-live-original"
        return rec
    rec["original"] = str(orig)
    rec["disposition"] = "candidate"
    rec["reason"] = "stale-residual-with-live-original"
    return rec


def audit(min_age: int) -> dict:
    now = time.time()
    ref_text = load_reference_text()
    records: list[dict] = []
    roots = [REPO_ROOT / "scripts"]
    if GROK_TOOLS.is_dir():
        roots.append(GROK_TOOLS)
    for root in roots:
        for p in sorted(iter_residual_files(root)):
            records.append(classify(root, p, ref_text, now, min_age))
    by_disp: dict[str, int] = {}
    bytes_by_disp: dict[str, int] = {}
    for r in records:
        by_disp[r["disposition"]] = by_disp.get(r["disposition"], 0) + 1
        bytes_by_disp[r["disposition"]] = bytes_by_disp.get(r["disposition"], 0) + r.get("bytes", 0)
    return {
        "generatedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "minAgeSeconds": min_age,
        "roots": [str(r) for r in roots],
        "counts": by_disp,
        "bytes": bytes_by_disp,
        "records": records,
    }


def write_reports(result: dict) -> None:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    RESULTS_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [
        "# cleanup_stale_backups — residual bak/rollback audit",
        f"- generated: {result['generatedAtUtc']}",
        f"- mode: {result.get('mode', 'audit')}",
        f"- roots: {', '.join(result['roots'])}",
        "",
        "## Disposition counts",
    ]
    for k in sorted(result["counts"]):
        lines.append(f"- {k}: {result['counts'][k]} ({result['bytes'].get(k, 0)} bytes)")
    lines += ["", "## Records"]
    for r in result["records"]:
        extra = f" <- original {r['original']}" if r.get("original") else ""
        if r.get("quarantine"):
            extra += f" -> {r['quarantine']}"
        lines.append(f"- [{r['disposition']}] {r['scope']}/{r['rel']} ({r.get('bytes', '?')}B; {r['reason']}){extra}")
    REPORT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_dry_run(min_age: int) -> dict:
    result = audit(min_age)
    result["mode"] = "dry-run"
    write_reports(result)
    c = result["counts"]
    print(f"=== AUDIT: {sum(c.values())} residuals | candidate={c.get('candidate', 0)} "
          f"orphan={c.get('keep_orphan', 0)} referenced={c.get('keep_referenced', 0)} "
          f"protected={c.get('keep_protected', 0)} recent={c.get('keep_recent', 0)} ===")
    print(f"reclaimable-if-quarantined: {result['bytes'].get('candidate', 0)} bytes")
    return result


def run_execute(min_age: int) -> dict:
    result = audit(min_age)
    result["mode"] = "execute"
    QUAR_DIR.mkdir(parents=True, exist_ok=True)
    manifest = {"generatedAtUtc": result["generatedAtUtc"], "entries": []}
    moved = 0
    for r in result["records"]:
        if r["disposition"] != "candidate":
            continue
        src = Path(r["path"])
        dst = QUAR_DIR / r["scope"] / r["rel"]
        try:
            digest = sha256_of(src)
        except OSError as e:
            r["disposition"] = "move_failed"
            r["reason"] = "hash-failed:" + type(e).__name__
            continue
        os.makedirs(is_long(dst.parent), exist_ok=True)
        n = 0
        real_dst = dst
        while os.path.exists(is_long(real_dst)):
            n += 1
            real_dst = dst.with_name(dst.name + f".dup{n}")
        try:
            shutil.move(is_long(src), is_long(real_dst))
        except OSError as e:
            r["disposition"] = "move_failed"
            r["reason"] = "move-failed:" + type(e).__name__
            continue
        ok = sha256_of(real_dst) == digest
        r["quarantine"] = str(real_dst)
        r["sha256"] = digest
        if not ok:
            r["disposition"] = "move_failed"
            r["reason"] = "postmove-hash-mismatch"
            continue
        r["disposition"] = "quarantined"
        moved += 1
        manifest["entries"].append({
            "src": str(src), "dst": str(real_dst), "sha256": digest,
            "bytes": r.get("bytes"), "original": r.get("original"),
            "scope": r["scope"], "rel": r["rel"],
        })
        # Persist incrementally so a mid-run crash never orphans moved files.
        MANIFEST_JSON.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    result["counts"]["quarantined"] = moved
    write_reports(result)
    print(f"=== EXECUTE: quarantined={moved} -> {QUAR_DIR} (manifest: {MANIFEST_JSON}) ===")
    return result


def run_verify() -> bool:
    if not MANIFEST_JSON.is_file():
        print("[FAIL] no quarantine manifest; run --execute first")
        return False
    manifest = json.loads(MANIFEST_JSON.read_text(encoding="utf-8"))
    bad = []
    for e in manifest["entries"]:
        dst = Path(e["dst"])
        if not os.path.isfile(is_long(dst)) or sha256_of(dst) != e["sha256"]:
            bad.append(e["dst"])
        if os.path.exists(is_long(Path(e["src"]))):
            bad.append("src-still-present:" + e["src"])
    remaining = [r for r in audit(STALE_SECONDS)["records"] if r["disposition"] == "candidate"]
    manifested = {e["dst"] for e in manifest["entries"]}
    unmanifested = []
    if QUAR_DIR.is_dir():
        for dirpath, _dirs, files in os.walk(QUAR_DIR):
            for fn in files:
                fp = str(Path(dirpath) / fn)
                if fp not in manifested:
                    unmanifested.append(fp)
    if bad or remaining or unmanifested:
        for b in bad[:20]:
            print(f"[FAIL] {b}")
        for r in remaining[:20]:
            print(f"[FAIL] remaining candidate: {r['path']}")
        for u in unmanifested[:20]:
            print(f"[FAIL] unmanifested quarantine file: {u}")
        print(f"[UNVERIFIED] bad={len(bad)} remaining={len(remaining)} unmanifested={len(unmanifested)}")
        return False
    print(f"[VERIFIED] {len(manifest['entries'])} quarantined entries intact; 0 residual candidates remain")
    return True


def run_reconcile() -> int:
    """Rebuild manifest entries for quarantine files lacking one (crash repair)."""
    manifest = {"generatedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "entries": []}
    if MANIFEST_JSON.is_file():
        manifest = json.loads(MANIFEST_JSON.read_text(encoding="utf-8"))
    manifested = {e["dst"] for e in manifest["entries"]}
    added = 0
    if QUAR_DIR.is_dir():
        for dirpath, _dirs, files in os.walk(QUAR_DIR):
            for fn in files:
                fp = Path(dirpath) / fn
                if str(fp) in manifested:
                    continue
                rel = fp.relative_to(QUAR_DIR)
                if len(rel.parts) < 2:
                    continue
                scope, sub = rel.parts[0], Path(*rel.parts[1:])
                sub_name = re.sub(r"\.dup\d+$", "", sub.name)
                sub = sub.with_name(sub_name)
                root = REPO_ROOT / "scripts" if scope == "scripts" else GROK_TOOLS
                manifest["entries"].append({
                    "src": str(root / sub), "dst": str(fp), "sha256": sha256_of(fp),
                    "bytes": os.stat(is_long(fp)).st_size, "original": None,
                    "scope": scope, "rel": str(sub), "reconstructed": True,
                })
                added += 1
    MANIFEST_JSON.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"=== RECONCILE: {added} entries rebuilt, total={len(manifest['entries'])} ===")
    return 0


def run_restore() -> int:
    if not MANIFEST_JSON.is_file():
        print("[FAIL] no quarantine manifest")
        return 1
    manifest = json.loads(MANIFEST_JSON.read_text(encoding="utf-8"))
    restored = 0
    for e in manifest["entries"]:
        src, dst = Path(e["src"]), Path(e["dst"])
        if not os.path.isfile(is_long(dst)) or os.path.exists(is_long(src)):
            continue
        os.makedirs(is_long(src.parent), exist_ok=True)
        try:
            shutil.move(is_long(dst), is_long(src))
            restored += 1
        except OSError:
            pass
    print(f"=== RESTORE: {restored}/{len(manifest['entries'])} moved back ===")
    return 0


def main():
    ap = argparse.ArgumentParser(description="Audit and safely quarantine stale rollback/.bak residuals.")
    ap.add_argument("--dry-run", action="store_true", help="Audit only; write RESULTS.json/REPORT.md.")
    ap.add_argument("--execute", action="store_true", help="Quarantine candidates (move, never delete).")
    ap.add_argument("--verify", action="store_true", help="Verify quarantine integrity and zero remaining candidates.")
    ap.add_argument("--restore", action="store_true", help="Move quarantined files back per manifest.")
    ap.add_argument("--reconcile", action="store_true", help="Rebuild manifest entries for unmanifested quarantine files.")
    ap.add_argument("--min-age-hours", type=float, default=24.0, help="Stale threshold (default 24h).")
    args = ap.parse_args()

    min_age = int(args.min_age_hours * 3600)
    if args.dry_run:
        run_dry_run(min_age)
    elif args.execute:
        run_execute(min_age)
    elif args.verify:
        sys.exit(0 if run_verify() else 1)
    elif args.restore:
        sys.exit(run_restore())
    elif args.reconcile:
        sys.exit(run_reconcile())
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
