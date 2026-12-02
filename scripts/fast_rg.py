#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fast_rg.py: Bounded ripgrep runner for Codex / Devin agents.
Enforces:
  1. Default timeout (10s) to avoid 233s runaway searches.
  2. Bounded match limits (max 50 matches by default, --max-count per file).
  3. --max-filesize 1M so giant generated/binary files are skipped.
  4. Automatic inclusion of repo-root .rgignore/.ignore patterns plus
     default -g exclusion globs for giant build/cache dirs, so exclusions
     hold even when rg is invoked from a foreign cwd.
  5. --no-messages: ACL-denied dirs (os error 5) cannot spam stderr.
  6. Graceful fallback on missing binary.
  7. Clean no-match is success, while native search errors are preserved.
"""

import sys
import os
import subprocess
import argparse
import shutil

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# Dirs pruned entirely via -g (independent of ignore-file discovery/cwd).
# !**/d prunes the dir itself during traversal; !**/d/** also prunes children
# when the dir is passed explicitly as the search root (explicit roots bypass
# ignore matching, so children would otherwise be searched).
DEFAULT_EXCLUDE_DIRS = (
    "build", "out", "target", "run", "gradle-user-home", "node_modules",
    ".gradle", ".git", "__pycache__", "_patch_artifacts", "_tmp_offline",
)
QUEUE_LOCK_DIR = "data/agent-queue/locks"
DEFAULT_EXCLUDE_GLOBS = tuple(
    g for d in DEFAULT_EXCLUDE_DIRS for g in (f"!**/{d}", f"!**/{d}/**")
) + (
    "!**/.archive", "!**/.archive/**",
    f"!**/{QUEUE_LOCK_DIR}", f"!**/{QUEUE_LOCK_DIR}/**",
    "!**/confirm-live-*",
    "!*.jar", "!*.class", "!*.tar.gz", "!*.zip", "!*.log",
)
DEFAULT_MAX_FILESIZE = "1M"


def _repo_ignore_files():
    return [
        os.path.join(REPO_ROOT, name)
        for name in (".rgignore", ".ignore")
        if os.path.isfile(os.path.join(REPO_ROOT, name))
    ]


def run_fast_rg(pattern, search_path=".", max_depth=None, max_matches=50,
                timeout_sec=10, glob_filter=None, max_filesize=DEFAULT_MAX_FILESIZE,
                default_excludes=True):
    rg_bin = shutil.which("rg") or shutil.which("rg.exe")

    if not rg_bin:
        # Fallback to python file walk
        return fallback_search(pattern, search_path, max_matches, default_excludes=default_excludes)

    cmd = [
        rg_bin, "--no-heading", "--line-number", "--color", "never",
        "--no-messages",
        "--max-count", str(max_matches),
        "--max-filesize", str(max_filesize),
    ]
    for ignore_file in _repo_ignore_files():
        cmd.extend(["--ignore-file", ignore_file])
    if default_excludes:
        for g in DEFAULT_EXCLUDE_GLOBS:
            cmd.extend(["--glob", g])
    if max_depth:
        cmd.extend(["--max-depth", str(max_depth)])
    if glob_filter:
        cmd.extend(["--glob", glob_filter])

    cmd.extend(["--", pattern, search_path])

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout_sec,
            errors="replace"
        )
        lines = proc.stdout.splitlines()[:max_matches]
        if proc.returncode in (0, 1):
            return 0, lines
        details = proc.stderr.splitlines()[:max_matches]
        return proc.returncode, details or [f"ERROR: rg exited with {proc.returncode}"]
    except subprocess.TimeoutExpired:
        return 124, [f"TIMEOUT: rg exceeded {timeout_sec}s threshold"]
    except Exception as e:
        return 1, [f"ERROR: {e}"]


# var children stay searchable only via these mandated read paths
_FALLBACK_VAR_WHITELIST = (
    os.path.join("var", "debug"),
    os.path.join("var", "dev-admin-token.txt"),
    os.path.join("var", "meta-display-db", "export"),
)


def _fallback_skip_dir(dirname, rel_root):
    if dirname.startswith("."):
        return True
    return dirname in DEFAULT_EXCLUDE_DIRS or dirname.startswith("confirm-live-")


def _fallback_var_allowed(rel_d):
    # keep dirs that are whitelisted, live under one, or contain one
    return any(
        rel_d == w or rel_d.startswith(w + os.sep) or w.startswith(rel_d + os.sep)
        for w in _FALLBACK_VAR_WHITELIST
    )


def _fallback_path_excluded(path):
    normalized = os.path.normcase(os.path.abspath(path)).replace(os.sep, "/").rstrip("/") + "/"
    return "/.archive/" in normalized or f"/{QUEUE_LOCK_DIR}/" in normalized


def fallback_search(pattern, search_path, max_matches, *, default_excludes=True):
    results = []
    if default_excludes and _fallback_path_excluded(search_path):
        return 0, results
    for root, dirs, files in os.walk(search_path):
        rel_root = os.path.relpath(root, search_path)
        kept = []
        for d in dirs:
            if default_excludes and _fallback_path_excluded(os.path.join(root, d)):
                continue
            rel_d = os.path.normpath(os.path.join(rel_root, d))
            under_var = rel_d == "var" or rel_d.startswith("var" + os.sep)
            if under_var and not _fallback_var_allowed(rel_d):
                continue
            if not under_var and _fallback_skip_dir(d, rel_root):
                continue
            kept.append(d)
        dirs[:] = kept
        for f in files:
            if f.endswith((".jar", ".zip", ".tar.gz", ".class", ".log")):
                continue
            fp = os.path.join(root, f)
            try:
                with open(fp, "r", encoding="utf-8", errors="ignore") as fp_in:
                    for i, line in enumerate(fp_in, 1):
                        if pattern in line:
                            results.append(f"{fp}:{i}:{line.strip()}")
                            if len(results) >= max_matches:
                                return 0, results
            except Exception:
                pass
    return 0, results


def main():
    parser = argparse.ArgumentParser(description="Bounded ripgrep wrapper")
    parser.add_argument("pattern", help="Regex or literal pattern to search")
    parser.add_argument("path", nargs="?", default=".", help="Path to search")
    parser.add_argument("--max-depth", type=int, default=None)
    parser.add_argument("--max-matches", "--max-count", dest="max_matches",
                        type=int, default=50)
    parser.add_argument("--timeout-sec", "--timeout", dest="timeout_sec",
                        type=int, default=10)
    parser.add_argument("--max-filesize", default=DEFAULT_MAX_FILESIZE)
    parser.add_argument("--glob", dest="glob_filter", default=None)
    parser.add_argument("--no-default-excludes", action="store_true",
                        help="do not pass built-in -g exclusions for giant dirs")

    args = parser.parse_args()
    code, lines = run_fast_rg(
        args.pattern,
        search_path=args.path,
        max_depth=args.max_depth,
        max_matches=args.max_matches,
        timeout_sec=args.timeout_sec,
        glob_filter=args.glob_filter,
        max_filesize=args.max_filesize,
        default_excludes=not args.no_default_excludes,
    )
    for l in lines:
        print(l, file=sys.stdout if code == 0 else sys.stderr)
    sys.exit(code)


if __name__ == "__main__":
    main()
