#!/usr/bin/env python3
"""safe_apply_patch — apply an isolated-verified patch as a unified diff ONLY.

Copying a whole verified file over the worktree can silently erase foreign
hunks merged since verification, so the only accepted input is a unified/git
diff. Application is: plain `git apply` per file section; when that fails, a
per-file three-way merge (patch `index` blob / HEAD as base + `git merge-file`)
that preserves foreign hunks or reports a real conflict. The git index is
never touched (`git apply --3way` itself refuses dirty worktrees), and any
failure restores every target byte-for-byte.

Exit codes:
  0 applied (or --check-only pass)
  2 usage/tool error (git missing, patch unreadable, ...)
  3 patch conflict — every target restored/untouched
  4 input is not a unified diff (whole-file overwrite refused)
  5 declared base drifted (only with --strict-base)

Base drift: `--base <path=sha256>` (repeatable) or `--base-manifest <json>`
records each target's sha256 at verification time. A live mismatch prints
`STALE_BASE <path>` as a warning — or refuses under --strict-base.

Usage:
  python -B scripts/safe_apply_patch.py --patch fix.diff [--repo .]
      [--git F:\\git\\cmd\\git.exe] [--base p=sha ...] [--base-manifest m.json]
      [--strict-base] [--check-only] [--json]
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "awx.safe-apply-patch.v2"
DIFF_GIT = re.compile(r"^diff --git a/(\S+) b/(\S+)", re.M)
RENAME_TO = re.compile(r"^rename to (.+)$", re.M)
RENAME_FROM = re.compile(r"^rename from (.+)$", re.M)
HUNK_HDR = re.compile(r"^@@ -\d+", re.M)
OLD_NEW = re.compile(r"^--- .+\n\+\+\+ .+", re.M)
PLUS_FILE = re.compile(r"^\+\+\+ b/(\S+)", re.M)
MINUS_FILE = re.compile(r"^--- a/(\S+)", re.M)
DEV_NULL_OUT = re.compile(r"^\+\+\+ /dev/null", re.M)
DEV_NULL_IN = re.compile(r"^--- /dev/null", re.M)
INDEX_LINE = re.compile(r"^index ([0-9a-f]{6,64})\.\.[0-9a-f]{6,64}", re.M)
BINARY = re.compile(r"GIT binary patch|Binary files .+ differ")


def find_git(explicit):
    for cand in (explicit, os.environ.get("GIT"), shutil.which("git"),
                 r"F:\git\cmd\git.exe"):
        if cand and Path(cand).is_file():
            return str(cand)
    return None


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def is_unified_diff(text):
    return bool(DIFF_GIT.search(text) or (OLD_NEW.search(text) and HUNK_HDR.search(text)))


def split_sections(text):
    """One git-diff file section each; a plain unified diff stays one section."""
    parts = [p for p in re.split(r"(?m)^(?=diff --git )", text) if p.strip()]
    sections = []
    for part in parts:
        m = DIFF_GIT.search(part)
        target = m.group(2) if m else None
        if target is None:
            m2 = PLUS_FILE.search(part)
            target = m2.group(1) if m2 else None
        rn = RENAME_TO.search(part)
        if rn:
            target = rn.group(1).strip()
        sections.append({
            "text": part,
            "target": (target or "").strip().strip('"').replace("\\", "/") or None,
            "isNew": bool(DEV_NULL_IN.search(part)),
            "isDelete": bool(DEV_NULL_OUT.search(part)),
            "isBinary": bool(BINARY.search(part)),
        })
    return sections


def git_bytes(git, repo, *argv):
    r = subprocess.run([git, "-C", str(repo), *argv],
                       capture_output=True, timeout=120)
    return r.stdout if r.returncode == 0 else None


def base_bytes(git, repo, section, rel):
    """Exact patch base: `index <old>..` blob first, then HEAD:<rel>, then index."""
    m = INDEX_LINE.search(section)
    if m:
        blob = git_bytes(git, repo, "cat-file", "blob", m.group(1))
        if blob is not None:
            return blob
    for spec in ("HEAD:%s" % rel, ":%s" % rel):
        blob = git_bytes(git, repo, "show", spec)
        if blob is not None:
            return blob
    return None


def apply_section_to_bytes(git, tmpdir, section_text, base, rel):
    """Lay `base` at tmpdir/<rel>, apply the one-file section, return new bytes."""
    target = Path(tmpdir) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(base if base is not None else b"")
    r = subprocess.run([git, "-C", str(tmpdir),
                        "-c", "core.autocrlf=false", "-c", "core.eol=lf",
                        "apply", "--verbose", "-"],
                       input=section_text.encode("utf-8"), capture_output=True, timeout=120)
    if r.returncode != 0:
        return None
    try:
        return target.read_bytes()
    except OSError:
        return None


def merge_file(git, tmpdir, current, base, other, tag):
    """git merge-file -p -> (merged_bytes, conflict_count). Pure file op, no repo."""
    d = Path(tmpdir) / tag
    d.mkdir(parents=True, exist_ok=True)
    cur, bas, oth = d / "cur", d / "base", d / "other"
    cur.write_bytes(current or b"")
    bas.write_bytes(base or b"")
    oth.write_bytes(other or b"")
    r = subprocess.run([git, "merge-file", "-p", "-L", "worktree", "-L", "base",
                        "-L", "patch", str(cur), str(bas), str(oth)],
                       capture_output=True, timeout=120)
    if r.returncode < 0:
        return None, -1
    return r.stdout, r.returncode


def load_bases(args):
    bases = {}
    for item in args.base or []:
        if "=" in item:
            path, _, sha = item.rpartition("=")
            bases[path.replace("\\", "/")] = sha.strip().lower()
    if args.base_manifest:
        doc = json.loads(Path(args.base_manifest).read_text(encoding="utf-8-sig"))
        rows = doc.get("targets", []) if isinstance(doc, dict) else \
            (doc if isinstance(doc, list) else [])
        for row in rows:
            if isinstance(row, dict) and row.get("path") and row.get("sha256"):
                bases[str(row["path"]).replace("\\", "/")] = str(row["sha256"]).lower()
    return bases


def section_apply_check(git, repo, section_text):
    r = subprocess.run([git, "-C", str(repo), "apply", "--check", "-"],
                       input=section_text.encode("utf-8"),
                       capture_output=True, timeout=120)
    return r.returncode == 0, (r.stderr or b"").decode("utf-8", "replace")


def section_apply(git, repo, section_text):
    r = subprocess.run([git, "-C", str(repo), "apply", "--verbose", "-"],
                       input=section_text.encode("utf-8"),
                       capture_output=True, timeout=120)
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--patch", required=True, help="unified diff file ('-' = stdin)")
    ap.add_argument("--repo", default=str(ROOT))
    ap.add_argument("--git", default=None)
    ap.add_argument("--base", action="append", help="path=sha256 recorded at verification time")
    ap.add_argument("--base-manifest", help="json {targets:[{path,sha256}]} or [{path,sha256}]")
    ap.add_argument("--strict-base", action="store_true",
                    help="refuse (exit 5) when a declared base sha no longer matches")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    result = {"schemaVersion": SCHEMA, "applied": False, "conflicts": [],
              "staleBase": [], "targets": [], "methods": {}}

    git = find_git(args.git)
    if not git:
        result["error"] = "git not found (tried --git, $GIT, PATH, F:/git/cmd/git.exe)"
        return emit(result, args, 2)

    if args.patch == "-":
        text = sys.stdin.buffer.read().decode("utf-8", "replace")
    else:
        try:
            text = Path(args.patch).read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            result["error"] = "patch unreadable: %s" % e
            return emit(result, args, 2)

    if not is_unified_diff(text):
        result["error"] = ("input is not a unified diff -- whole-file overwrite is refused; "
                           "produce a `git diff`/unified patch instead")
        return emit(result, args, 4)

    repo = Path(args.repo)
    sections = split_sections(text)
    targets = [s["target"] for s in sections if s["target"]]
    targets += [m.group(1).strip() for m in RENAME_FROM.finditer(text)]
    seen = set()
    targets = [t for t in targets if not (t in seen or seen.add(t))]
    result["targets"] = targets
    if not sections or not targets:
        result["error"] = "no target files parsed from the diff"
        return emit(result, args, 2)

    # base-drift check (verification-time sha vs live bytes)
    bases = load_bases(args)
    for path, want in bases.items():
        live = repo / path
        got = sha256(live.read_bytes()) if live.is_file() else None
        if got != want:
            result["staleBase"].append({"path": path, "want": want, "live": got})
    if result["staleBase"]:
        for s in result["staleBase"]:
            print("STALE_BASE %s (want=%s live=%s)"
                  % (s["path"], (s["want"] or "")[:12], (s["live"] or "missing")[:12]),
                  file=sys.stderr)
        if args.strict_base:
            result["error"] = "declared base sha drifted -- re-verify the patch against live files"
            return emit(result, args, 5)

    # snapshot every target so a mid-apply failure restores byte-for-byte
    snapshot = {}
    for rel in targets:
        p = repo / rel
        snapshot[rel] = p.read_bytes() if p.is_file() else None

    tmpdir = tempfile.mkdtemp(prefix="sap-")
    plan = {}  # rel -> ("direct", None) | ("3way", merged_bytes) | ("delete", None)
    try:
        for i, sec in enumerate(sections):
            rel = sec["target"]
            work = repo / rel if rel else None
            if not rel:
                result["conflicts"].append({"file": "?", "line": None,
                                            "kind": "unparseable-section"})
                continue
            ok, err = section_apply_check(git, repo, sec["text"])
            if ok:
                plan[rel] = ("direct", None)
                continue
            if sec["isBinary"]:
                result["conflicts"].append({"file": rel, "line": None,
                                            "kind": "binary-unmergeable"})
                continue
            if sec["isNew"]:
                result["conflicts"].append({"file": rel, "line": None,
                                            "kind": "already-exists"
                                            if work.is_file() else "new-file-check-failed"})
                continue
            base = base_bytes(git, repo, sec["text"], rel)
            if base is None:
                result["conflicts"].append({"file": rel, "line": None,
                                            "kind": "no-base-blob"})
                continue
            patched = apply_section_to_bytes(git, tmpdir, sec["text"], base, rel)
            if patched is None and not sec["isDelete"]:
                result["conflicts"].append({"file": rel, "line": None,
                                            "kind": "base-apply-failed"})
                continue
            cur = snapshot.get(rel)
            if sec["isDelete"]:
                if cur is not None and cur != base:
                    result["conflicts"].append({"file": rel, "line": None,
                                                "kind": "delete-drifted"})
                    continue
                plan[rel] = ("delete", None)
                continue
            # merge inputs share one eol convention: blobs are LF-normalized
            # while the worktree may be CRLF; merged bytes keep cur's eol
            to_lf = lambda b: (b or b"").replace(b"\r\n", b"\n")
            merged, nconf = merge_file(git, tmpdir, to_lf(cur), to_lf(base),
                                       to_lf(patched), "f%d" % i)
            if merged is not None and nconf == 0 and cur and b"\r\n" in cur:
                merged = merged.replace(b"\n", b"\r\n")
            if merged is None or nconf > 0:
                result["conflicts"].append({"file": rel, "line": None,
                                            "kind": "3way-conflict",
                                            "hunks": nconf if nconf > 0 else None,
                                            "detail": err.strip()[:160]})
                continue
            plan[rel] = ("3way", merged)

        if result["conflicts"]:
            return emit(result, args, 3)
        result["methods"] = {rel: plan[rel][0] for rel in plan}
        if args.check_only:
            result["checkOnly"] = True
            return emit(result, args, 0)

        # apply: direct sections via git apply; 3way sections write merged bytes;
        # delete sections remove the file. Any failure -> restore snapshot.
        applied, failed = [], None
        for i, sec in enumerate(sections):
            rel = sec["target"]
            method, merged = plan[rel]
            if method == "direct":
                code, out = section_apply(git, repo, sec["text"])
                if code != 0:
                    failed = {"file": rel, "kind": "apply-failed", "detail": out.strip()[:200]}
                    break
            elif method == "delete":
                (repo / rel).unlink(missing_ok=True)
            else:
                p = repo / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(merged)
            applied.append(rel)
        if failed:
            result["conflicts"] = [failed]
            restored = []
            for rel, data in snapshot.items():
                p = repo / rel
                try:
                    if data is None:
                        if p.is_file():
                            p.unlink()
                    elif not p.is_file() or p.read_bytes() != data:
                        p.parent.mkdir(parents=True, exist_ok=True)
                        p.write_bytes(data)
                    restored.append(rel)
                except OSError:
                    pass
            result["restoredTargets"] = restored
            return emit(result, args, 3)

        result["applied"] = True
        result["postSha256"] = {
            rel: (sha256((repo / rel).read_bytes()) if (repo / rel).is_file() else None)
            for rel in targets}
        return emit(result, args, 0)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def emit(result, args, code):
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        if code == 0:
            word = "CHECK_OK" if result.get("checkOnly") else "APPLIED"
            methods = ",".join("%s:%s" % kv for kv in sorted((result.get("methods") or {}).items()))
            print("%s targets=%s methods=%s" % (word, ",".join(result["targets"]), methods or "-"))
        else:
            print("exit=%d %s" % (code, result.get("error", "conflict")))
            for c in result.get("conflicts", []):
                hunks = " hunks=%s" % c["hunks"] if c.get("hunks") else ""
                print("  conflict %s%s%s %s"
                      % (c["file"], ":%d" % c["line"] if c.get("line") else "", hunks, c["kind"]))
            for s in result.get("staleBase", []):
                print("  STALE_BASE %s" % s["path"])
    return code


if __name__ == "__main__":
    sys.exit(main())
