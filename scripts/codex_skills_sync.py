"""Validate and mirror .agents/skills/ into a Codex user skills dir.

Schema: awx.codex-skills-sync.v1

Per-skill validation:
  1. SKILL.md exists and passes scripts/skill_frontmatter_lint.py checks
     (frontmatter parses, name == folder, non-empty description).
  2. agents/openai.yaml, when present, parses to a mapping whose 'interface'
     mapping carries a non-empty 'display_name'.
  3. Every mirrored file is < --max-file-kb KiB (default 8). Junk files
     (*.bak*, *.tmp, *.pyc, __pycache__, dotfiles, Thumbs.db) are excluded
     from the mirror and from the budget.

Sync (--apply --skills a,b | all):
  * Copies the skill folder into a staging dir inside --target, verifies
    staged SHA-256 against the source, moves an existing target folder to
    <target>/.backups/<name>-<timestamp> (exactly once), then renames the
    stage into place and re-verifies SHA-256. An already in-sync target is
    left untouched (no new backup). '.system', '.backups' and non-selected
    skills are never read for write or mutated.

Modes: default is a dry-run plan (no writes). --verify always prints a
read-only JSON report (validation + drift + planned action). --apply
performs the sync; --dry-run forces no writes even with --apply.
--strict exits 3 when any selected skill fails validation.

Exit codes: 0 ok | 2 usage/io | 3 strict validation violations | 4 sync failure.

Usage:
    python -B scripts\\codex_skills_sync.py --verify --dry-run
    python -B scripts\\codex_skills_sync.py --apply --skills demo1-db-agent-cli
    python -B scripts\\codex_skills_sync.py --apply --skills all --json
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time

try:  # running as `python -B scripts/codex_skills_sync.py`
    import skill_frontmatter_lint as _lint
except ImportError:  # imported as `from scripts import codex_skills_sync`
    from scripts import skill_frontmatter_lint as _lint

try:
    import yaml  # PyYAML (optional)
except ImportError:  # pragma: no cover
    yaml = None

SCHEMA = "awx.codex-skills-sync.v1"
DEFAULT_SOURCE = os.path.join(".agents", "skills")
DEFAULT_TARGET = os.path.join("~", ".codex", "skills")
DEFAULT_AGY_TARGET = os.path.join("~", ".gemini", "antigravity", "skills")
MAX_FILE_KB_DEFAULT = 8
BACKUP_DIRNAME = ".backups"
_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")
_IGNORED_NAMES = {"__pycache__", ".DS_Store", "Thumbs.db", "desktop.ini"}
_IGNORED_SUFFIXES = (".pyc", ".tmp", "~")


def _utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_ignored(rel):
    for part in rel.replace("\\", "/").split("/"):
        if part in _IGNORED_NAMES or part.endswith(_IGNORED_SUFFIXES):
            return True
        if part.startswith(".") or ".bak" in part:
            return True
    return False


def _iter_files(root):
    """Return (mirrored, excluded) repo-relative '/'-joined file paths."""
    mirrored, excluded = [], []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            rel = os.path.relpath(os.path.join(dirpath, fn), root)
            rel = rel.replace(os.sep, "/")
            (excluded if _is_ignored(rel) else mirrored).append(rel)
    return sorted(mirrored), sorted(excluded)


def _list_skill_dirs(source_root):
    if not os.path.isdir(source_root):
        return []
    out = []
    for d in sorted(os.listdir(source_root)):
        full = os.path.join(source_root, d)
        if os.path.isdir(full) and _NAME_RE.fullmatch(d):
            out.append(d)
    return out


def _validate_openai_yaml(skill_dir):
    """Violation list for <skill>/agents/openai.yaml (optional file)."""
    path = os.path.join(skill_dir, "agents", "openai.yaml")
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            text = fh.read()
    except OSError as exc:
        return [("openai-yaml-io", str(exc)[:160])]
    if yaml is not None:
        try:
            data = yaml.safe_load(text)
        except Exception as exc:
            return [("openai-yaml-error", str(exc).split("\n")[0][:160])]
        if not isinstance(data, dict):
            return [("openai-yaml-not-mapping", "openai.yaml is not a mapping")]
        iface = data.get("interface")
        name_ok = isinstance(iface, dict) and str(iface.get("display_name") or "").strip()
        if not name_ok:
            return [("openai-yaml-bad-interface", "missing interface.display_name")]
        return []
    has_iface = re.search(r"(?m)^interface\s*:", text)
    has_disp = re.search(r"(?m)^\s+display_name\s*:\s*\S", text)
    if not (has_iface and has_disp):
        return [("openai-yaml-bad-interface", "missing interface.display_name")]
    return []


def validate_skill(source_root, name, max_file_kb=MAX_FILE_KB_DEFAULT):
    """Build a validation+manifest entry for one skill folder."""
    skill_dir = os.path.join(source_root, name)
    entry = {"name": name, "path": skill_dir.replace(os.sep, "/"), "valid": True,
             "violations": [], "files": [], "excluded": [], "bytes": 0}
    if not os.path.isdir(skill_dir):
        entry["valid"] = False
        entry["violations"].append({"code": "unknown-skill",
                                    "detail": "no such skill folder under %s" % source_root})
        return entry
    mirrored, excluded = _iter_files(skill_dir)
    entry["excluded"] = excluded
    skill_md = os.path.join(skill_dir, "SKILL.md")
    if "SKILL.md" not in mirrored:
        entry["violations"].append({"code": "missing-skill-md", "detail": "SKILL.md not found"})
    else:
        for code, detail in _lint.lint_file(skill_md):
            entry["violations"].append({"code": code, "detail": detail})
    for code, detail in _validate_openai_yaml(skill_dir):
        entry["violations"].append({"code": code, "detail": detail})
    budget = max_file_kb * 1024
    for rel in mirrored:
        full = os.path.join(skill_dir, rel.replace("/", os.sep))
        size = os.path.getsize(full)
        entry["files"].append({"path": rel, "bytes": size, "sha256": _sha256(full)})
        entry["bytes"] += size
        if size >= budget:
            entry["violations"].append({"code": "file-too-large",
                                        "detail": "%s is %d bytes (budget <%d)" % (rel, size, budget)})
    entry["valid"] = not entry["violations"]
    return entry


def add_drift(entry, target_root):
    """Annotate a valid entry with target state, drift and planned action."""
    tdir = os.path.join(target_root, entry["name"])
    if not os.path.isdir(tdir):
        entry.update({"target": "absent", "inSync": False, "action": "create"})
        return entry
    tgt_map = {}
    tfiles, _ = _iter_files(tdir)
    for rel in tfiles:
        tgt_map[rel] = _sha256(os.path.join(tdir, rel.replace("/", os.sep)))
    src_map = {f["path"]: f["sha256"] for f in entry["files"]}
    missing = sorted(r for r in src_map if r not in tgt_map)
    mismatched = sorted(r for r, sha in src_map.items()
                        if r in tgt_map and tgt_map[r] != sha)
    extra = sorted(r for r in tgt_map if r not in src_map)
    in_sync = not (missing or mismatched or extra)
    entry.update({"target": "present", "inSync": in_sync,
                  "drift": {"missing": missing, "mismatched": mismatched, "extra": extra},
                  "action": "in-sync" if in_sync else "update"})
    return entry


def _backup_path(target_root, name):
    base = os.path.join(target_root, BACKUP_DIRNAME,
                        "%s-%s" % (name, time.strftime("%Y%m%d-%H%M%S")))
    path, i = base, 1
    while os.path.exists(path):
        i += 1
        path = "%s-%d" % (base, i)
    return path


def _hash_mismatch(root, files):
    bad = []
    for f in files:
        full = os.path.join(root, f["path"].replace("/", os.sep))
        if not os.path.isfile(full) or _sha256(full) != f["sha256"]:
            bad.append(f["path"])
    return bad


def apply_skill(source_root, target_root, entry, *, allow_update=True):
    """Stage -> hash-check -> backup once -> rename -> verify. Mutates entry."""
    name = entry["name"]
    src_dir = os.path.join(source_root, name)
    dst_dir = os.path.join(target_root, name)
    os.makedirs(target_root, exist_ok=True)
    stage = tempfile.mkdtemp(prefix=".%s.tmp-" % name, dir=target_root)
    backup = None
    try:
        for f in entry["files"]:
            rel_os = f["path"].replace("/", os.sep)
            dst = os.path.join(stage, rel_os)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(src_dir, rel_os), dst)
        bad = _hash_mismatch(stage, entry["files"])
        if bad:
            entry.update({"action": "failed", "error": "staged sha256 mismatch: %s" % bad})
            return entry
        if os.path.isdir(dst_dir):
            if not allow_update:
                entry.update(action="failed", error="existing_antigravity_skill_differs")
                return entry
            backup = _backup_path(target_root, name)
            os.makedirs(os.path.dirname(backup), exist_ok=True)
            os.rename(dst_dir, backup)
        try:
            os.rename(stage, dst_dir)
        except OSError:
            shutil.rmtree(stage, ignore_errors=True)
            if backup and os.path.isdir(backup) and not os.path.exists(dst_dir):
                os.rename(backup, dst_dir)
            raise
        bad = _hash_mismatch(dst_dir, entry["files"])
        if bad:
            shutil.rmtree(dst_dir, ignore_errors=True)
            if backup and os.path.isdir(backup):
                os.rename(backup, dst_dir)
                backup = None
            entry.update({"action": "failed", "rolledBack": backup is None,
                          "error": "post-copy sha256 mismatch: %s" % bad})
            return entry
        entry.update({"action": "synced", "backup": backup, "sha256Verified": True})
        return entry
    except OSError as exc:
        entry.update({"action": "failed", "error": str(exc)[:200], "backup": backup})
        return entry
    finally:
        if os.path.isdir(stage):
            shutil.rmtree(stage, ignore_errors=True)


def _parse_requested(values):
    out = []
    for v in values or []:
        out.extend(s.strip() for s in v.split(",") if s.strip())
    return out


def _print_text(report):
    for e in report["skills"]:
        mark = "OK" if e["valid"] else "INVALID"
        codes = ",".join(v["code"] for v in e["violations"])
        print("%s %-46s action=%-18s files=%d bytes=%d %s"
              % (mark, e["name"], e.get("action", "-"), len(e["files"]), e["bytes"], codes))
    print("[codex-skills-sync] selected=%d valid=%d invalid=%d dryRun=%s"
          % (report["selected"], report["valid"], report["invalid"], report["dryRun"]))


def _emit(report, as_json):
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_text(report)


def _build_parser():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--source", default=DEFAULT_SOURCE)
    p.add_argument("--target", help="override the selected host's skill directory")
    p.add_argument("--host", choices=("codex", "antigravity"), default="codex")
    p.add_argument("--parity", action="store_true", help="compare both hosts without writing")
    p.add_argument("--codex-target", default=DEFAULT_TARGET)
    p.add_argument("--antigravity-target", default=DEFAULT_AGY_TARGET)
    p.add_argument("--skills", action="append", default=[],
                   help="comma list of skill names, or 'all' (required for --apply)")
    p.add_argument("--apply", action="store_true", help="perform the sync")
    p.add_argument("--dry-run", action="store_true", help="force no writes")
    p.add_argument("--verify", action="store_true", help="read-only JSON report")
    p.add_argument("--strict", action="store_true",
                   help="exit 3 if any selected skill fails validation")
    p.add_argument("--max-file-kb", type=int, default=MAX_FILE_KB_DEFAULT)
    p.add_argument("--json", action="store_true")
    return p


def main(argv=None):
    _utf8_stdio()
    args = _build_parser().parse_args(argv)
    source_root = os.path.abspath(args.source)
    roots = {
        "codex": os.path.abspath(os.path.expanduser(args.codex_target)),
        "antigravity": os.path.abspath(os.path.expanduser(args.antigravity_target)),
    }
    target_root = os.path.abspath(os.path.expanduser(args.target)) if args.target else roots[args.host]
    if args.parity and (args.apply or args.target):
        print("[codex-skills-sync] --parity uses the two host targets and is read-only", file=sys.stderr)
        return 2
    if args.max_file_kb < 1:
        print("[codex-skills-sync] --max-file-kb must be >= 1", file=sys.stderr)
        return 2
    if not os.path.isdir(source_root):
        print("[codex-skills-sync] source not found: %s" % source_root, file=sys.stderr)
        return 2
    requested = _parse_requested(args.skills)
    want_apply = args.apply and not args.dry_run and not args.verify
    if want_apply and args.host == "antigravity" and not args.target:
        print("[codex-skills-sync] Antigravity apply requires an explicit --target", file=sys.stderr)
        return 2
    bad_names = [n for n in requested if not _NAME_RE.fullmatch(n)]
    if bad_names:
        print("[codex-skills-sync] refused skill names: %s" % bad_names, file=sys.stderr)
        return 2
    if want_apply and not requested:
        print("[codex-skills-sync] --apply requires --skills <a,b|all>", file=sys.stderr)
        return 2
    if not requested or "all" in requested:
        names = _list_skill_dirs(source_root)
    else:
        names = sorted(dict.fromkeys(requested))
    entries = [validate_skill(source_root, n, args.max_file_kb) for n in names]
    if want_apply and any(v["code"] == "unknown-skill" for e in entries for v in e["violations"]):
        print("[codex-skills-sync] unknown skill in --skills list", file=sys.stderr)
        return 2
    for e in entries:
        if e["valid"]:
            add_drift(e, target_root)
            if args.parity:
                e["hosts"] = {host: {k: v for k, v in add_drift(
                    {"name": e["name"], "files": e["files"]}, root
                ).items() if k in ("target", "inSync", "action", "drift")}
                              for host, root in roots.items()}
            if args.host == "antigravity" and want_apply and e["action"] == "update":
                e.update(action="failed", error="existing_antigravity_skill_differs")
        else:
            e.update({"target": "not-checked", "inSync": False, "action": "skipped-validation"})
    report = {"schemaVersion": SCHEMA, "source": source_root, "target": target_root,
              "targetExists": os.path.isdir(target_root), "maxFileKB": args.max_file_kb,
              "strict": args.strict, "dryRun": not want_apply, "skills": entries,
              "selected": len(entries), "valid": sum(1 for e in entries if e["valid"]),
              "invalid": sum(1 for e in entries if not e["valid"])}
    if args.parity:
        canonical = set(_list_skill_dirs(source_root))
        report["hosts"] = {host: {"target": root, "hostOnly": len(set(_list_skill_dirs(root)) - canonical)}
                           for host, root in roots.items()}
    if args.strict and report["invalid"]:
        _emit(report, args.json or args.verify or args.parity)
        return 3
    if want_apply:
        for e in entries:
            if e["valid"] and e.get("action") in ("create", "update"):
                apply_skill(source_root, target_root, e, allow_update=args.host == "codex")
        report["failed"] = [e["name"] for e in entries if e.get("action") == "failed"]
        report["synced"] = [e["name"] for e in entries if e.get("action") == "synced"]
    _emit(report, args.json or args.verify or args.parity)
    if report.get("failed"):
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
