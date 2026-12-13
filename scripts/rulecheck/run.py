"""Run offline rulecheck detectors and write redacted findings.

python -B scripts/rulecheck/run.py --files scripts/example.py --enforce
--files overrides --staged/--worktree; without --files those two modes conflict.
Exit 0: advisory or no BLOCK; 1: enforced BLOCK; 2: usage/inspection error.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import sys
import subprocess

# Detector lanes may import either the standalone core or scripts.rulecheck.core.
HERE = Path(__file__).resolve().parent
for location in (str(HERE.parents[1]), str(HERE)):
    if location not in sys.path:
        sys.path.insert(0, location)
import core
import collection
import report


_REMEDIATION = {
    "external-inspection-requires-files-and-owner-no-fix":
        "use --files <paths> with --external-root <abs dir> and --lease-owner <id>, no --fix",
    "lease-owner-requires-external-root": "pass --external-root together with --lease-owner",
    "foreign-lease-blocks-fixes": "drop --fix or wait for the foreign lease to expire",
    "missing-non-file-or-oversize-input": "--files entries must exist inside the root and be <=4MiB",
    "git-read-failed": "run inside the repository; a read-only Git call failed",
    "invalid-git-path-list": "Git returned an unexpected path list; retry or use --files",
    "unsupported-git-status": "diff contains an unsupported status; inspect it via --files",
    "linked-path": "input crosses a link/junction; pass a plain path inside the root",
    "unsafe-external-root": "--external-root must be an absolute, non-secret, non-linked path",
    "linked-external-root": "--external-root may not traverse a link/junction",
    "missing-external-root": "--external-root must be an existing directory",
    "git-command-not-read-only": "internal error: only read-only Git calls are permitted",
    "report-outside-root": "keep --json/--md inside the project root",
    "unsafe-report-target": "--json/--md may not overwrite an inspected input file",
    "linked-report-target": "--json/--md target must be a regular, non-linked file",
    "report-paths-collide": "use different paths for --json and --md",
}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true", help="inspect staged changes")
    parser.add_argument("--worktree", action="store_true",
                        help="inspect all worktree changes (default)")
    parser.add_argument("--files", nargs="+", metavar="PATH",
                        help="inspect only these root-relative files; overrides --staged/--worktree")
    parser.add_argument("--manifest", help="JSON/text file listing root-relative paths to inspect")
    parser.add_argument("--compact", action="store_true", help="emit one verdict line unless BLOCK")
    parser.add_argument("--semantic", action="store_true")
    parser.add_argument("--fix", action="store_true")
    parser.add_argument("--json", dest="json_out")
    parser.add_argument("--md", dest="md_out")
    parser.add_argument("--enforce", action="store_true")
    parser.add_argument("--external-root", help="Explicitly authorized root; --files only, no --fix.")
    parser.add_argument("--lease-owner", help="Actual acquired ownerId for the external root's native leases.")
    return parser


def _load_manifest_files(raw_path: str, root: Path) -> list[str]:
    """Read a JSON list/dict or line-delimited path manifest without reading secret files."""
    p = Path(raw_path)
    full = p if p.is_absolute() else (root / p)
    if not full.is_file():
        raise collection.InputError("missing-non-file-or-oversize-input")
    raw = full.read_text(encoding="utf-8-sig")
    if full.suffix.lower() == ".json":
        obj = json.loads(raw)
        items = obj if isinstance(obj, list) else (
            obj.get("files") or obj.get("targets") or obj.get("allowedPaths") or []
        )
        return [str(x).strip() for x in items if str(x).strip()]
    return [ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("#")]


def _merge_manifest_files(args, root: Path) -> None:
    if not args.manifest:
        return
    loaded = _load_manifest_files(args.manifest, root)
    merged = list(dict.fromkeys([*(args.files or []), *loaded]))
    if not merged:
        raise collection.InputError("missing-non-file-or-oversize-input")
    args.files = merged


def _resolve_mode(args):
    """--files wins over diff flags; --staged + --worktree alone is ambiguous."""
    if args.files is not None or args.manifest:
        return "files", bool(args.staged or args.worktree)
    if args.staged and args.worktree:
        return None, False
    return ("staged" if args.staged else "worktree"), False


def _usage_conflict() -> int:
    print("run.py: error: --staged and --worktree conflict; choose exactly one:",
          file=sys.stderr)
    print("  python -B scripts/rulecheck/run.py --worktree   # all worktree changes",
          file=sys.stderr)
    print("  python -B scripts/rulecheck/run.py --staged    # staged changes only",
          file=sys.stderr)
    print("  python -B scripts/rulecheck/run.py --files <paths>   # named files only",
          file=sys.stderr)
    return 2


def _error_code(exc: BaseException) -> str:
    """InputError carries a value-free slug; print it only if it still looks like one."""
    code = str(exc)
    return code if re.fullmatch(r"[a-z0-9-]+", code) else "input-error"


def _detect(changes, root, owner=None):
    # Legacy detectors consume environment context; bind it to the same root as
    # collection, then restore it even on failure. External scans use native locks.
    context = {"RULECHECK_ROOT": str(root)}
    if owner is not None:
        context.update(RULECHECK_OWNER=owner, RULECHECK_LEASE_DIR=None)
    previous = {key: os.environ.get(key) for key in context}
    try:
        for key, value in context.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        return _run_detectors(changes)
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _run_detectors(changes):
    findings, failed = [], False
    detectors = core.discover_detectors()
    landed = {p.stem for p in (HERE / "detectors").glob("det_*.py")}
    missing = landed - set(detectors)
    if missing or not detectors:
        findings.append(core.Finding("AGENT-DETECTOR-UNAVAILABLE", "WARN", "<runner>", 0,
                                     "A landed detector could not load; inspection is incomplete."))
        failed = True
    for name, detect in detectors.items():
        try:
            results = detect(changes)
            if any(f.severity not in core.SEVERITIES for f in results):
                raise ValueError("invalid-finding")
            findings.extend(results)
        except Exception:
            findings.append(core.Finding("AGENT-DETECTOR-ERROR", "WARN", "<runner>", 0,
                                         "A detector failed; exception details omitted."))
            failed = True
    return findings, failed


def _print_result(data: dict, file_count: int, json_path: Path, md_path: Path,
                  report_root: Path, compact: bool) -> None:
    counts_str = ", ".join(f"{key}={data['counts'].get(key, 0)}" for key in core.SEVERITIES)
    print(f"rulecheck {data['status']}: {file_count} files; {counts_str}")
    findings = [f for f in data["findings"] if not compact or f.get("severity") == "BLOCK"]
    for finding in findings[:20]:
        print(f"{finding['severity']} {finding['rule_id']} {finding['file']}:{finding['line']} {finding['message']}")
    if data["status"] == "BLOCK":
        print("hint: resolve the BLOCK findings (or rerun with --fix for deterministic "
              "line fixes), then re-run rulecheck.")
    if not compact:
        print("JSON: " + json_path.relative_to(report_root).as_posix())
        print("MD: " + md_path.relative_to(report_root).as_posix())


def main(argv=None) -> int:
    import json as _json  # stdlib
    globals().setdefault("json", _json)
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass
    args = _parser().parse_args(argv)
    report_root = Path(core.ROOT).resolve()
    try:
        _merge_manifest_files(args, report_root)
    except (ValueError, OSError):
        print("rulecheck ERROR: manifest-unreadable")
        return 2
    mode, files_override = _resolve_mode(args)
    if mode is None:
        return _usage_conflict()
    try:
        if files_override:
            print("note: --files overrides --staged/--worktree; inspecting listed files only")
        root = report_root
        if args.external_root is not None:
            if (mode != "files" or args.fix or not args.lease_owner or
                    not args.lease_owner.strip() or
                    any(ord(c) < 32 for c in args.lease_owner)):
                raise collection.InputError("external-inspection-requires-files-and-owner-no-fix")
            root = collection.external_root(args.external_root)
        elif args.lease_owner is not None:
            raise collection.InputError("lease-owner-requires-external-root")
        changes, findings = collection.collect(root, mode, args.files or [])
        found, error = _detect(changes, root, args.lease_owner)
        findings.extend(found)
        if args.fix and not error:
            if any(f.rule_id.startswith("LEASE-") and f.severity == "BLOCK" for f in findings):
                raise collection.InputError("foreign-lease-blocks-fixes")
            import autofix
            fixed = autofix.apply(findings, root)
            if fixed:
                changes, findings = collection.collect(root, mode, args.files or [])
                found, error = _detect(changes, root)
                findings.extend(found)
        if args.semantic:
            import semantic
            if args.external_root or args.fix or error or any(f.severity == "BLOCK" for f in findings):
                findings.append(semantic._notice("Review requires a clean, local, read-only inspection."))
            else:
                findings.extend(semantic.review(changes))
        data = report.build(findings, [f.path for f in changes], mode, error)
        if args.external_root is not None:
            data.update(inspectionRoot=root.as_posix(), inspectedFileCount=len(changes),
                        leaseOwnerHash=hashlib.sha256(args.lease_owner.encode("utf-8")).hexdigest())
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        # External input authorization never grants external report/source writes.
        folder = report_root / "var" / "rulecheck" / stamp
        json_path = report.output_path(report_root, args.json_out or folder / "report.json", data["files"])
        md_path = report.output_path(report_root, args.md_out or folder / "REPORT.md", data["files"])
        if not args.json_out or not args.md_out:
            # Preserve the frozen timestamp layout; refuse a collision rather than overwrite evidence.
            folder.parent.mkdir(parents=True, exist_ok=True)
            folder.mkdir(exist_ok=False)
        report.write(data, json_path, md_path)
        _print_result(data, len(changes), json_path, md_path, report_root, args.compact)
        return 2 if error else (1 if args.enforce and data["status"] == "BLOCK" else 0)
    except collection.InputError as exc:
        code = _error_code(exc)
        print("rulecheck ERROR: " + code)
        print("remediation: " + _REMEDIATION.get(code, "check the inputs and flags, then retry"))
        return 2
    except (OSError, UnicodeError, ValueError, subprocess.SubprocessError) as exc:
        print("rulecheck ERROR: inspection failed (" + type(exc).__name__ +
              "); details omitted.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
