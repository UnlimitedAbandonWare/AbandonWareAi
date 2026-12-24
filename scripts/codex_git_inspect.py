#!/usr/bin/env python3
"""Fast read-only git inspection for Codex Desktop (awx.codex-git-inspect.v1).

Narrow plumbing calls replace slow `git status` runs (index refresh can block
on the optional lock and fsmonitor). Every git call runs as
`git -c core.fsmonitor=false --no-optional-locks -C <repo> ...` under a hard
--timeout (default 10s) with GIT_OPTIONAL_LOCKS=0/GIT_TERMINAL_PROMPT=0, so a
wedged repo reports `git-timeout` instead of hanging an agent turn.

    python -B scripts/codex_git_inspect.py [--root R] [--git-exe E] \
        [--timeout 10] <command> [options] [--json]

Commands (all strictly read-only; never a mutating subcommand):
    head-rev                  current HEAD commit + branch
    diff-names                changed paths vs --base (default HEAD)
                              [--cached] [--untracked] [--path P]...
                              [--registered-worktree] (requires --path)
    diff-stat                 per-file +/-/binary counts vs --base
    file-hash <path>          worktree sha256/blob + index/HEAD blob ids
    changed-since <ref>       name-status entries vs an arbitrary ref
    commit-experience         selected commit metadata and source freshness
    index-lock                read-only index.lock/health report for the main
                              worktree and every linked worktree

Pathspecs are repo-relative scopes: absolute paths, `..`, drive-qualified
names and secret material (.env*, .secrets/, auth.json, key stores, lmsdb,
.git) are refused before git runs. Non-ASCII paths pass through as UTF-8
(-z plumbing; no quoting). stdout is one JSON object with --json, terse
lines otherwise. Exit 0 ok . 2 usage/policy . 3 repo/env/timeout.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conditional_local_git as gate  # noqa: E402
from owned_windows_process import Job, headless_popen_kwargs  # noqa: E402

SCHEMA = "awx.codex-git-inspect.v1"
DEFAULT_TIMEOUT = 10.0
MAX_TIMEOUT = 120.0
MAX_FILE_BYTES = 128 * 1024 * 1024
DIFF_OUTPUT_BYTES = 8192
COMPACT_DIFF_LIMIT = 29
MAX_EXPERIENCE_COMMITS = 100
EXPERIENCE_TRAILERS = ("Task-Id", "Failed-Approach", "Pattern", "Follow-Up",
                       "Agent", "Acceptance", "Decision", "Report-Ref",
                       "Metric-Delta")
REPEATED_TRAILERS = {"Failed-Approach", "Pattern", "Follow-Up", "Report-Ref", "Metric-Delta"}
PROJECTION_TRAILERS = ("Source-Commit", "Source-Head")
EXPERIENCE_VALUE_BYTES = 320
TASK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}\Z")
FULL_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", re.IGNORECASE)
TRAILER_LINE = re.compile(r"([A-Za-z][A-Za-z0-9-]*):[ \t]*(.*)")
TRAILER_PARAGRAPH = re.compile(r"\r?\n(?:[ \t]*\r?\n)+")
MESSAGE_LABEL_KEYS = {"reason", "verify", "constraint", "이유", "검증", "제약"}
DIFF_LINE = re.compile(
    r"(?im)^\s*(?:diff --git |@@ |--- [ab]/|\+\+\+ [ab]/|index [0-9a-f]{7,}\.\."
    r"|(?:Changed-Files|Files|Modified-Files)\s*:)"
)
_REPORT_REF_RE = re.compile(
    r"^(?:docs/|portfolio/|\.ai-context/|scripts/|README\.md|AGENTS\.md)"
    r"[A-Za-z0-9._/-]*(?::\d+(?:-\d+)?|#[A-Za-z0-9_.-]+)?$"
)
EXPERIENCE_CREDENTIAL = re.compile(
    r"\b(?:set-cookie|cookie|authorization)[ \t]*[:=]"
    r"|\b[\w.-]*(?:api[_-]?key|secret|token|password|passwd|credential|private[_-]?key)s?"
    r"""\b["']?\s*[:=]\s*\S""",
    re.IGNORECASE,
)
EXPERIENCE_SHA = re.compile(r"[0-9a-fA-F]{7,64}")
# Tightened to git-check-ref-format-safe refspecs: no `:`, `@{`, `..`, `//`,
# no leading/trailing `/`, no dot-leading components, no `.lock`/`.` suffix.
REF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/~^\-]{0,199}\Z")
EXTRA_FORBIDDEN_NAMES = {"auth.json"}
AMBIENT_GIT_ENV = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
)


class Denied(Exception):
    """Policy/usage/environment refusal carrying an exit code."""

    def __init__(self, reason: str, code: int = 2, **extra):
        super().__init__(reason)
        self.reason, self.code, self.extra = reason, code, extra


def run_owned_capture(argv, *, timeout, cwd=None, env=None,
                      stdin=subprocess.DEVNULL) -> subprocess.CompletedProcess:
    """Capture a finite child command and contain its Windows process tree."""
    options = dict(stdin=stdin, cwd=cwd, env=env)
    if os.name != "nt":
        return subprocess.run(argv, capture_output=True, timeout=timeout, **options)

    # File-backed capture cannot deadlock on inherited pipes, even if Job
    # assignment is unavailable and the fallback cannot stop a descendant.
    with ExitStack() as captures:
        try:
            stdout = captures.enter_context(tempfile.TemporaryFile())
            stderr = captures.enter_context(tempfile.TemporaryFile())
        except OSError as exc:
            raise Denied("git-capture-unavailable", 3, detail=type(exc).__name__) from None
        options.update(stdout=stdout, stderr=stderr, **headless_popen_kwargs(False))
        job = None
        try:
            try:
                job = Job()
                process = job.launch(argv, **options)
            except OSError as exc:
                if job is not None:
                    job.close()
                    job = None
                if isinstance(exc, FileNotFoundError) or str(exc) == "job_suspended_launch_stop_unconfirmed":
                    raise
                process = subprocess.Popen(argv, **options)
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                if job is not None:
                    job.close()
                else:
                    try:
                        subprocess.run(["taskkill.exe", "/T", "/F", "/PID", str(process.pid)],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, timeout=2,
                                       **headless_popen_kwargs(False))
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                    try:
                        process.kill()
                    except OSError:
                        pass
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
                stdout.seek(0)
                stderr.seek(0)
                exc.output, exc.stderr = stdout.read(), stderr.read()
                raise
            if job is not None:
                job.close()
            stdout.seek(0)
            stderr.seek(0)
            return subprocess.CompletedProcess(argv, process.returncode, stdout.read(), stderr.read())
        finally:
            if job is not None:
                job.close()


def run_git(repo: Path, args: list[str], git_exe: str | None = None,
            timeout: float = DEFAULT_TIMEOUT) -> subprocess.CompletedProcess:
    """`git -c core.fsmonitor=false --no-optional-locks -C <repo> <args>`.

    Bytes in/out; callers decode. 127 git-not-found, 124 git-timeout.
    """
    env = {k: v for k, v in os.environ.items() if k not in AMBIENT_GIT_ENV}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0",
               AWX_NONINTERACTIVE="1", PYTHONUTF8="1",
               GIT_LITERAL_PATHSPECS="1")
    exe = git_exe or gate.git_exe()
    argv = [exe, "-c", "core.fsmonitor=false", "--no-optional-locks",
            "-C", str(repo), *args]
    try:
        return run_owned_capture(argv, stdin=subprocess.DEVNULL, env=env, timeout=timeout)
    except OSError:
        return subprocess.CompletedProcess(argv, 127, b"", b"git-not-found")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(argv, 124, b"", b"git-timeout")


def _text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace").strip()


def _lines_z(payload: bytes) -> list[str]:
    return [part.decode("utf-8", "replace")
            for part in payload.split(b"\0") if part]


def _check_proc(proc: subprocess.CompletedProcess, what: str) -> None:
    if proc.returncode == 0:
        return
    if proc.returncode == 124:
        raise Denied("git-timeout", 3, detail=what)
    if proc.returncode == 127:
        raise Denied("git-not-found", 3, detail=what)
    raise Denied(f"{what}-failed", 3, gitExit=proc.returncode,
                 detail=gate.git_stderr_tail(proc.stderr))


def require_registered_worktree(canonical: Path, repo: Path,
                                git_exe: str | None, timeout: float) -> None:
    listed = run_git(canonical, ["worktree", "list", "--porcelain", "-z"],
                     git_exe, timeout)
    _check_proc(listed, "worktree-list")
    for record in listed.stdout.split(b"\0\0"):
        fields = _lines_z(record)
        if not fields or not fields[0].startswith("worktree "):
            continue
        if Path(fields[0][len("worktree "):]) != repo:
            continue
        if any(field.split(" ", 1)[0] == "prunable" for field in fields[1:]):
            break
        canonical_dir = run_git(canonical, ["rev-parse", "--absolute-git-dir"],
                                git_exe, timeout)
        identity = run_git(repo, ["rev-parse", "--path-format=absolute",
                                 "--show-toplevel", "--git-common-dir"],
                           git_exe, timeout)
        _check_proc(canonical_dir, "rev-parse")
        _check_proc(identity, "rev-parse")
        expected = [repo, Path(_text(canonical_dir.stdout))]
        if [Path(line) for line in _text(identity.stdout).splitlines()] == expected:
            return
        break
    raise Denied("repo-not-allowed", 3)


def resolve_repo(raw: str, git_exe: str | None, timeout: float, *,
                 registered_worktree: bool = False) -> Path:
    repo = Path(raw).resolve()
    canonical = gate.CANONICAL.resolve()
    _check_proc(run_git(repo, ["version"], git_exe, timeout), "version")
    if registered_worktree:
        require_registered_worktree(canonical, repo, git_exe, timeout)
    elif repo != canonical:
        marker = run_git(repo, ["config", "--local", "--get", "demo1.gittest"], git_exe, timeout)
        if marker.returncode in (124, 127):
            _check_proc(marker, "config")
        if marker.returncode != 0 or _text(marker.stdout) != "fixture":
            raise Denied("repo-not-allowed", 3)
    git_dir = run_git(repo, ["rev-parse", "--absolute-git-dir"], git_exe, timeout)
    if git_dir.returncode in (124, 127):
        _check_proc(git_dir, "rev-parse")
    if git_dir.returncode != 0:
        git_dir = run_git(repo, ["rev-parse", "--git-dir"], git_exe, timeout)
        if git_dir.returncode in (124, 127):
            _check_proc(git_dir, "rev-parse")
    resolved = _text(git_dir.stdout)
    if git_dir.returncode != 0 or not resolved or not (repo / resolved / "HEAD").exists():
        raise Denied("not-a-git-repo", 3)
    return repo


def _forbidden_path(path: str) -> bool:
    return gate.path_forbidden(path) or Path(path).name.lower() in EXTRA_FORBIDDEN_NAMES


def normalize_paths(raw_paths: list[str]) -> list[str]:
    """Repo-relative pathspec validation; secret-shaped paths are refused."""
    paths: list[str] = []
    for raw in raw_paths or []:
        norm = raw.strip().replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        if (not norm or norm.startswith("-") or norm.startswith("/")
                or ":" in norm or norm in (".", "..")
                or norm.startswith("../") or "/../" in norm
                or norm.endswith("/..")):
            raise Denied("invalid-path", 2, badPath=raw)
        if _forbidden_path(norm):
            raise Denied("forbidden-path", 2, badPath=norm)
        if norm not in paths:
            paths.append(norm)
    return paths


def check_ref(ref: str) -> str:
    if (not isinstance(ref, str) or not REF_RE.fullmatch(ref)
            or ref == "@" or ref.endswith(("/", ".", ".lock"))
            or any(bad in ref for bad in ("..", "@{", "//", "\\"))
            or any(part.startswith(".") for part in ref.split("/"))):
        raise Denied("invalid-ref", 2, badRef=str(ref))
    return ref


def cmd_head_rev(repo: Path, args, git_exe):
    head = run_git(repo, ["rev-parse", "HEAD"], git_exe, args.timeout)
    _check_proc(head, "rev-parse")
    commit = _text(head.stdout)
    branch = run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"],
                     git_exe, args.timeout)
    if branch.returncode in (124, 127):
        _check_proc(branch, "rev-parse")
    name = _text(branch.stdout) if branch.returncode == 0 else ""
    detached = not name or name == "HEAD"
    payload = {"ok": True, "repo": str(repo), "commit": commit,
               "short": commit[:12], "branch": "" if detached else name,
               "detached": detached}
    return 0, payload, [commit]


def _scoped_diff(args, *flags) -> list[str]:
    argv = ["diff", *flags, "-z"]
    if getattr(args, "cached", False):
        argv.append("--cached")
    argv += [check_ref(args.base), "--", *normalize_paths(args.path)]
    return argv


def cmd_diff_names(repo: Path, args, git_exe):
    proc = run_git(repo, _scoped_diff(args, "--name-only"), git_exe,
                   args.timeout)
    _check_proc(proc, "diff")
    tracked = sorted(set(_lines_z(proc.stdout)))
    others: list[str] = []
    if args.untracked:
        listed = run_git(repo, ["ls-files", "--others",
                                "--exclude-standard", "-z", "--",
                                *normalize_paths(args.path)],
                         git_exe, args.timeout)
        _check_proc(listed, "ls-files")
        others = sorted(set(_lines_z(listed.stdout)) - set(tracked))
    if args.registered_worktree:
        tracked = [path for path in tracked if not _forbidden_path(path)]
        others = [path for path in others if not _forbidden_path(path)]
    files = sorted(set(tracked) | set(others))
    payload = {"ok": True, "repo": str(repo), "base": args.base,
               "cached": bool(args.cached),
               "untracked": bool(args.untracked),
               "files": files, "count": len(files),
               "trackedFiles": tracked, "untrackedFiles": others}
    limit = getattr(args, "limit", None)
    compact = getattr(args, "compact", False)
    if limit is not None or compact:
        cap = limit if limit is not None else COMPACT_DIFF_LIMIT
        if compact:
            cap = min(cap, COMPACT_DIFF_LIMIT)
        return _limit_diff_names(payload, files, set(tracked), cap)
    return 0, payload, files


def _limit_diff_names(payload, files, tracked, cap):
    total = len(files)

    def sample(n):
        shown = files[:n]
        row = {**payload, "files": shown, "count": total,
               "trackedFiles": [path for path in shown if path in tracked],
               "untrackedFiles": [path for path in shown if path not in tracked],
               "omitted": total - n, "truncated": n < total}
        lines = [f"count={total} shown={n} omitted={total - n} truncated={str(n < total).lower()}"]
        lines.extend(json.dumps(path, ensure_ascii=False)[1:-1] for path in shown)
        return row, lines

    low, high = 0, min(total, cap, DIFF_OUTPUT_BYTES)
    while low < high:
        mid = (low + high + 1) // 2
        row, lines = sample(mid)
        wire = json.dumps({**row, "schemaVersion": SCHEMA, "command": "diff-names",
                           "exitCode": 0}, ensure_ascii=False)
        wire_bytes = len((wire + os.linesep).encode("utf-8"))
        text_bytes = len((os.linesep.join(lines) + os.linesep).encode("utf-8"))
        if max(wire_bytes, text_bytes) <= DIFF_OUTPUT_BYTES:
            low = mid
        else:
            high = mid - 1
    row, lines = sample(low)
    return 0, row, lines


def cmd_diff_stat(repo: Path, args, git_exe):
    proc = run_git(repo, _scoped_diff(args, "--numstat"), git_exe,
                   args.timeout)
    _check_proc(proc, "diff")
    entries = _numstat_entries(proc.stdout)
    payload = {"ok": True, "repo": str(repo), "base": args.base,
               "cached": bool(args.cached), "files": entries,
               "count": len(entries),
               "totalAdded": sum(e["added"] or 0 for e in entries),
               "totalDeleted": sum(e["deleted"] or 0 for e in entries)}
    text = ["%s\t%s\t%s" % ("-" if e["binary"] else e["added"],
                           "-" if e["binary"] else e["deleted"], e["path"])
            for e in entries]
    return 0, payload, text


def _numstat_entries(payload: bytes) -> list[dict]:
    """Parse `--numstat -z`; rename records carry an empty path then
    from\\0to\\0."""
    parts = payload.split(b"\0")
    entries, index = [], 0
    while index < len(parts):
        rec = parts[index]
        index += 1
        if not rec:
            continue
        fields = rec.split(b"\t", 2)
        if len(fields) < 3:
            continue
        row = {"path": fields[2].decode("utf-8", "replace")}
        if not row["path"] and index + 1 < len(parts):
            row["from"] = parts[index].decode("utf-8", "replace")
            row["path"] = parts[index + 1].decode("utf-8", "replace")
            index += 2
        binary = fields[0] == b"-" or fields[1] == b"-"
        row["added"] = None if binary else int(fields[0])
        row["deleted"] = None if binary else int(fields[1])
        row["binary"] = binary
        entries.append(row)
    return entries


def cmd_file_hash(repo: Path, args, git_exe):
    rel = normalize_paths([args.path])[0]
    target = repo / rel
    payload = {"ok": True, "repo": str(repo), "path": rel}
    if target.is_dir():
        raise Denied("path-is-directory", 2, badPath=rel)
    if target.exists() and not target.resolve().is_relative_to(repo):
        raise Denied("forbidden-path", 2, badPath=rel)
    payload["missing"] = not target.is_file()
    if not payload["missing"]:
        try:
            data = target.read_bytes()
        except OSError:
            raise Denied("file-unreadable", 3, badPath=rel)
        if len(data) > MAX_FILE_BYTES:
            raise Denied("file-too-large", 2, badPath=rel,
                         limit=MAX_FILE_BYTES)
        payload["sizeBytes"] = len(data)
        payload["worktreeSha256"] = hashlib.sha256(data).hexdigest()
        # hash-object (no -w) is read-only and applies the same filters a
        # commit would, so it matches index/HEAD ids on clean files.
        blob = run_git(repo, ["hash-object", "--", rel], git_exe,
                       args.timeout)
        _check_proc(blob, "hash-object")
        payload["worktreeBlobSha"] = _text(blob.stdout)
    for key, spec in (("indexSha", ":" + rel), ("headSha", "HEAD:" + rel)):
        proc = run_git(repo, ["rev-parse", "--verify", "--quiet", spec],
                       git_exe, args.timeout)
        if proc.returncode in (124, 127):
            _check_proc(proc, "rev-parse")
        value = _text(proc.stdout) if proc.returncode == 0 else ""
        payload[key] = value or None
    lead = "MISSING" if payload["missing"] else payload["worktreeSha256"]
    return 0, payload, [f"{lead}  {rel}"]


def cmd_changed_since(repo: Path, args, git_exe):
    ref = check_ref(args.ref)
    proc = run_git(repo, ["diff", "--name-status", "-z", ref, "--",
                          *normalize_paths(args.path)],
                   git_exe, args.timeout)
    _check_proc(proc, "diff")
    entries = _name_status_entries(proc.stdout)
    payload = {"ok": True, "repo": str(repo), "ref": ref,
               "files": entries, "count": len(entries)}
    text = ["%s\t%s%s" % (e["status"],
                          e["from"] + " -> " if "from" in e else "",
                          e["path"]) for e in entries]
    return 0, payload, text


def _name_status_entries(payload: bytes) -> list[dict]:
    """Parse `--name-status -z`: CODE\\0path\\0; renames CODE\\0from\\0to\\0."""
    parts = payload.split(b"\0")
    entries, index = [], 0
    while index < len(parts):
        status = parts[index].decode("utf-8", "replace")
        index += 1
        if not status or index >= len(parts):
            break
        path = parts[index].decode("utf-8", "replace")
        index += 1
        row = {"status": status, "code": status[:1], "path": path}
        if status[:1] in {"R", "C"} and index < len(parts):
            row["from"] = path
            row["path"] = parts[index].decode("utf-8", "replace")
            index += 1
        entries.append(row)
    return entries


def experience_secret(value: str) -> bool:
    if EXPERIENCE_CREDENTIAL.search(value):
        return True
    blob = value.encode("utf-8", "replace")
    return any(pattern.search(blob) for _, pattern in gate.SECRET_PATTERNS)


def task_id_safe(task_id: str) -> bool:
    return bool(TASK_ID_RE.fullmatch(task_id)) and not experience_secret(task_id)


def clean_experience_value(key: str, value: str) -> str:
    if not isinstance(value, str) or DIFF_LINE.search("\n".join(value.splitlines())):
        raise ValueError("invalid-experience-trailer")
    clean = " ".join("".join(c if c.isprintable() else " " for c in value).split())
    if DIFF_LINE.search(clean):
        raise ValueError("invalid-experience-trailer")
    if experience_secret(value) or experience_secret(clean):
        raise ValueError("experience-trailer-secret")
    try:
        size = len(clean.encode("utf-8"))
    except UnicodeError:
        raise ValueError("invalid-experience-trailer") from None
    if not clean or size > EXPERIENCE_VALUE_BYTES:
        raise ValueError("invalid-experience-trailer")
    if key == "Report-Ref" and (
        ".." in clean
        or any(p in clean.lower() for p in (".env", ".secret", "auth.json", "var/", "__patch_drop__/"))
        or not _REPORT_REF_RE.fullmatch(clean)
    ):
        raise ValueError("invalid-experience-trailer")
    return clean


def experience_text(value: str, max_bytes: int = EXPERIENCE_VALUE_BYTES) -> str:
    clean = " ".join(value.split())
    if experience_secret(value) or experience_secret(clean):
        return "[redacted]"
    return clean.encode("utf-8", "replace")[:max_bytes].decode("utf-8", "ignore")


def _experience_labels(body: str) -> dict[str, str]:
    labels = {label[:-1].casefold(): english[:-1]
              for korean, english in gate.LABELS for label in (korean, english)}
    sections: dict[str, list[str]] = {}
    active = None
    for line in body.splitlines():
        if line.startswith(("diff --git ", "---")):
            break
        key, colon, value = line.lstrip().partition(":")
        if colon and key.casefold() in labels:
            active = labels[key.casefold()]
            sections.setdefault(active, []).append(value)
        elif not line.strip() or (colon and not line[:1].isspace()):
            active = None
        elif active:
            sections[active].append(line)
    return {key: experience_text("\n".join(lines)) for key, lines in sections.items()}


def _experience_trailers(raw: str) -> dict[str, list[str]]:
    keys = {key.casefold(): key for key in EXPERIENCE_TRAILERS + PROJECTION_TRAILERS}
    trailers: dict[str, list[str]] = {}
    for line in raw.splitlines():
        key, colon, value = line.partition(":")
        canonical = keys.get(key.strip().casefold())
        if canonical and colon and value.strip():
            values = trailers.setdefault(canonical, [])
            safe = experience_text(value)
            if canonical in PROJECTION_TRAILERS and FULL_COMMIT.fullmatch(safe):
                safe = safe.lower()
            if safe not in values:
                values.append(safe)
    return trailers


def _legacy_projection_trailers(body: str, source: str) -> dict[str, list[str]]:
    """Read one legacy paragraph only when its full source SHA is terminal."""
    if DIFF_LINE.search(body):
        return {}
    paragraphs = TRAILER_PARAGRAPH.split(body.rstrip())
    if len(paragraphs) < 2:
        return {}
    terminal = TRAILER_LINE.fullmatch(paragraphs[-1])
    if not terminal or terminal[1].casefold() != "source-commit" or terminal[2].lower() != source:
        return {}
    keys = {key.casefold(): key for key in EXPERIENCE_TRAILERS}
    values: dict[str, list[str]] = {}
    preceding = paragraphs[-2].splitlines()
    if len(preceding) > 32:
        return {}
    for line in preceding:
        match = TRAILER_LINE.fullmatch(line)
        if not match or (key := keys.get(match[1].casefold())) is None:
            return {}
        try:
            value = clean_experience_value(key, match[2])
        except ValueError:
            return {}
        accepted = values.setdefault(key, [])
        if value not in accepted:
            if (accepted and key not in REPEATED_TRAILERS) or len(accepted) == 8:
                return {}
            accepted.append(value)
    task_ids = values.get("Task-Id", [])
    return values if task_ids and task_id_safe(task_ids[0]) else {}


def _experience_entries(payload: bytes):
    # Git adds one separator LF before the first name. The empty NUL field
    # before each header distinguishes records even when a commit has no names.
    fields = iter(payload.split(b"\0"))
    next(fields, None)
    for sha in fields:
        if not sha:
            continue
        short, date, subject, body, trailers = (_text(next(fields)) for _ in range(5))
        date = date[:-1] + "+00:00" if date.endswith("Z") else date
        first = next(fields, b"")
        names = []
        if first:
            names.append(first.removeprefix(b"\n"))
            for name in fields:
                if not name:
                    break
                names.append(name)
        paths = [name.decode("utf-8", "replace") for name in names]
        safe = [path for path in paths if not _forbidden_path(path)
                and not experience_secret(path)]
        parsed = _experience_trailers(trailers)
        source = parsed.get("Source-Commit", [])
        legacy = (_legacy_projection_trailers(body, source[0].lower())
                  if len(source) == 1 and FULL_COMMIT.fullmatch(source[0]) and not parsed.get("Task-Id")
                  else {})
        yield {"sha": _text(sha), "short": short, "authorDate": date,
               "subject": experience_text(subject), "changedFiles": safe,
               "labels": _experience_labels(body), "trailers": parsed, "_legacyTrailers": legacy,
               "sourceFreshness": "drifted" if len(safe) != len(paths) else "current"}


def _experience_journal(repo: Path, task_id: str) -> dict | None:
    import work_journal

    try:
        _, doc = work_journal.load(repo, task_id, locked=False)
    except (work_journal.ck.CheckpointError, OSError, ValueError, TypeError,
            AttributeError, RecursionError):
        return None
    return doc


def _journal_metadata(journal: dict | None) -> dict | None:
    if journal is None:
        return None
    return {key: experience_text(journal[key]) for key in ("taskId", "status", "result", "updatedAtUtc")
            if isinstance(journal.get(key), str)}


def _journal_covers_source(journal: dict | None, sha: str, paths: list[str]) -> bool:
    import work_journal

    scope = journal and journal.get("plannedScope")
    events = journal and journal.get("events")
    if (not paths or not isinstance(scope, list) or not isinstance(events, list)
            or not all(path in scope for path in paths)):
        return False
    for event in events:
        if not isinstance(event, dict):
            continue
        commits = event.get("commits")
        if isinstance(commits, list) and any(isinstance(s, str) and s.lower() == sha for s in commits):
            return True
        refs = event.get("refs")
        if isinstance(refs, list) and any(
            isinstance(ref, str) and (match := work_journal.COMMIT_REF.fullmatch(ref))
            and match[1].lower() == sha for ref in refs
        ):
            return True
        note = event.get("text")
        if isinstance(note, str) and any(
            re.fullmatch(r"AUTO:committed=" + sha, line, flags=re.IGNORECASE)
            for line in note.splitlines()
        ):
            return True
    return False


def _projected_patch_paths(repo, published, source, expected, git_exe, timeout) -> list[str]:
    if published == source:
        return []
    argv = ["--no-replace-objects", "show", "-s", "--no-notes", "--no-show-signature",
            "--format=%P%x00%(trailers:only,unfold)"]
    metadata = run_git(repo, [*argv, source, "--"], git_exe, timeout)
    if metadata.returncode or b"\0" not in metadata.stdout:
        return []
    parents, raw = _text(metadata.stdout).split("\0", 1)
    canonical = {key: values for key, values in _experience_trailers(raw).items()
                 if key in EXPERIENCE_TRAILERS}
    if not FULL_COMMIT.fullmatch(parents) or canonical != expected:
        return []
    # Match modes and full pre/post blob names for every changed path. A
    # projection can preserve its final tree while changing the patch itself.
    diff = ["--no-replace-objects", "diff-tree", "--no-commit-id", "--raw", "--no-abbrev", "--no-renames",
            "--no-ext-diff", "--no-textconv", "-r", "-z"]
    orig = run_git(repo, [*diff, parents, source, "--"], git_exe, timeout)
    tip = run_git(repo, ["--no-replace-objects", "rev-list", "--parents", "-1", published, "--"], git_exe, timeout)
    if orig.returncode or not orig.stdout or tip.returncode or len(_text(tip.stdout).split()) != 2:
        return []
    projected = run_git(repo, [*diff, published + "^", published, "--"], git_exe, timeout)
    if projected.returncode or orig.stdout != projected.stdout:
        return []
    try:
        paths = [part.decode("utf-8") for part in orig.stdout.split(b"\0")[1::2]]
    except UnicodeDecodeError:
        return []
    return paths if not any(_forbidden_path(path) or experience_secret(path) for path in paths) else []


def _experience_name_set(repo, argv, paths, git_exe, timeout, *, numstat=False) -> set[str]:
    if not paths:
        return set()
    # Avoid spawning many Windows git processes for bulk historical commits.
    if len(paths) > 32 and not numstat:
        proc = run_git(repo, list(argv), git_exe, timeout)
        _check_proc(proc, "experience-freshness")
        return set(_lines_z(proc.stdout)) & set(paths)
    # Leave room for Git's fixed argv and Windows command-line quoting.
    batches, batch, size = [], [], 0
    for path in paths:
        if batch and size + len(path) * 2 > 12000:
            batches.append(batch)
            batch, size = [], 0
        batch.append(path)
        size += len(path) * 2 + 3
    if batch:
        batches.append(batch)
    names = set()
    for batch in batches:
        proc = run_git(repo, [*argv, "--", *batch], git_exe, timeout)
        _check_proc(proc, "experience-freshness")
        if numstat:
            names.update(entry["path"] for entry in _numstat_entries(proc.stdout))
        else:
            names.update(_lines_z(proc.stdout))
    return names


def _experience_head_entries(repo, head, paths, git_exe, timeout) -> dict[str, tuple[str, str]]:
    proc = run_git(repo, ["ls-tree", "-r", "-z", head], git_exe, timeout)
    _check_proc(proc, "experience-head-tree")
    entries = {}
    for row in _lines_z(proc.stdout):
        info, _, path = row.partition("\t")
        if path in paths:
            mode, _, oid = info.split()
            entries[path] = (mode, oid)
    return entries


def _experience_hidden_edits(repo, tracked, paths, git_exe, timeout) -> set[str]:
    # Git trusts assume-unchanged and skip-worktree entries even without fsmonitor.
    proc = run_git(repo, ["ls-files", "-v", "-z"], git_exe, timeout)
    _check_proc(proc, "experience-index-flags")
    hidden = {row[2:] for row in _lines_z(proc.stdout) if row[0].islower() or row[0] == "S"}
    hidden &= paths
    if not hidden:
        return set()
    config = run_git(repo, ["config", "--bool", "--default", "true", "--get", "core.filemode"],
                     git_exe, timeout)
    _check_proc(config, "experience-filemode")
    check_mode = _text(config.stdout) == "true"
    changed = set()
    for path in sorted(hidden):
        mode, oid = tracked[path]
        if mode == "160000":
            continue
        target = repo / path
        if target.is_symlink():
            if mode != "120000":
                changed.add(path)
                continue
            link = os.fsencode(os.readlink(target))
            algorithm = "sha1" if len(oid) == 40 else "sha256"
            blob = hashlib.new(algorithm, f"blob {len(link)}\0".encode() + link).hexdigest()
        else:
            resolved = target.resolve()
            if (not target.is_file() or not resolved.is_relative_to(repo)
                    or _forbidden_path(resolved.relative_to(repo).as_posix())):
                changed.add(path)
                continue
            if check_mode and mode in {"100644", "100755"}:
                executable = bool(target.stat().st_mode & 0o100)
                if executable != (mode == "100755"):
                    changed.add(path)
                    continue
            proc = run_git(repo, ["hash-object", "--", path], git_exe, timeout)
            _check_proc(proc, "experience-worktree-blob")
            blob = _text(proc.stdout)
        if blob != oid:
            changed.add(path)
    return changed


def _mark_experience_freshness(repo, entries, head, git_exe, timeout) -> None:
    paths = {path for entry in entries for path in entry["changedFiles"]}
    if not paths:
        return
    query = lambda argv, paths: _experience_name_set(repo, argv, paths, git_exe, timeout)
    tracked = _experience_head_entries(repo, head, paths, git_exe, timeout)
    missing = {path for path, (mode, _) in tracked.items()
               if not os.path.lexists(repo / path) or (
                   mode != "160000" and not (repo / path).is_symlink() and (repo / path).is_dir())}
    present = tracked.keys() - missing
    diff_flags = ["-z", "--no-renames", "--no-ext-diff", "--no-textconv"]
    # Numstat reads worktree content. Keep it scoped to the already filtered paths.
    dirty = _experience_name_set(repo, ["diff-index", "--numstat", *diff_flags, head],
                                 sorted(present), git_exe, timeout, numstat=True)
    if present - dirty:
        dirty.update(_experience_hidden_edits(repo, tracked, present - dirty, git_exe, timeout))
    diff = ["diff", "--name-only", *diff_flags]
    for entry in entries:
        changed = set(entry["changedFiles"])
        deleted = changed - present
        drifted = changed & dirty
        comparable = changed - deleted - drifted
        if entry["sha"] != head and comparable:
            drifted.update(query([*diff, entry["sha"], head], sorted(comparable)))
        entry["pathFreshness"] = {
            path: "deleted" if path in deleted else "drifted" if path in drifted else "current"
            for path in sorted(changed)
        }
        if deleted:
            entry["sourceFreshness"] = "deleted"
        elif drifted:
            entry["sourceFreshness"] = "drifted"


def commit_experience(root, *, limit: int = 20, paths=None, grep: str | None = None,
                      since: str | None = None, git_exe: str | None = None,
                      timeout: float = DEFAULT_TIMEOUT, revision: str | None = None) -> list[dict]:
    """Return recent commit metadata. A missing affected path marks the commit deleted."""
    if type(limit) is not int or not 1 <= limit <= MAX_EXPERIENCE_COMMITS:
        raise Denied("invalid-experience-limit")
    if revision is not None and not EXPERIENCE_SHA.fullmatch(revision):
        raise Denied("invalid-experience-revision")
    paths = normalize_paths([paths] if isinstance(paths, str) else paths or [])
    repo = Path(root).resolve()
    identity = run_git(repo, ["rev-parse", "--show-toplevel", "HEAD"], git_exe, timeout)
    _check_proc(identity, "experience-head")
    top, head = _text(identity.stdout).splitlines()
    if Path(top).resolve() != repo:
        raise Denied("not-a-repo-root", 3)
    fmt = "%x00%H%x00%h%x00%aI%x00%s%x00%b%x00%(trailers:only,unfold)"
    argv = ["--no-replace-objects", "log", f"--max-count={limit}", "--no-notes", "--no-show-signature",
            f"--format={fmt}", "--encoding=UTF-8", "--name-only", "-z", "--full-diff",
            "--find-renames", "--diff-merges=first-parent"]
    if grep:
        argv.extend(("--extended-regexp", "--regexp-ignore-case", f"--grep={grep}"))
    if since:
        argv.append(f"--since={since}")
    requested = head
    if revision is not None:
        argv.append("--no-walk")
        requested = f"{revision.lower()}^{{commit}}"
    proc = run_git(repo, [*argv, requested, "--", *paths], git_exe, timeout)
    if proc.returncode not in (0, 124, 127):
        raise Denied("experience-log-failed", 3, gitExit=proc.returncode)
    _check_proc(proc, "experience-log")
    entries = list(_experience_entries(proc.stdout))
    if revision is not None:
        entries = [entry for entry in entries if entry["sha"].startswith(revision.lower())]
    _mark_experience_freshness(repo, entries, head, git_exe, timeout)
    journals = {}
    for entry in entries:
        trailers = entry["trailers"]
        legacy = entry.pop("_legacyTrailers")
        sources = trailers.pop("Source-Commit", [])
        heads = trailers.pop("Source-Head", [])
        if any(len(values) != 1 or not FULL_COMMIT.fullmatch(values[0])
               for values in (sources, heads) if values) or (sources and heads):
            entry["taskLinkStatus"] = "conflicting-trailers"
            trailers.pop("Task-Id", None)
            continue
        if heads:
            # A snapshot names its source tip, not an individual source patch.
            entry.update(sourceHead=heads[0].lower(), taskLinkStatus="snapshot-source-head")
            trailers.pop("Task-Id", None)
            continue
        if sources:
            entry["sourceCommit"] = sources[0].lower()
        proposed = legacy or trailers
        task_ids = proposed.get("Task-Id", [])
        if not task_ids:
            continue
        if (any(len(values) > 1 and key not in REPEATED_TRAILERS for key, values in proposed.items())
                or not task_id_safe(task_ids[0])):
            entry["taskLinkStatus"] = "conflicting-trailers"
            trailers.pop("Task-Id", None)
            continue
        task_id = task_ids[0]
        if task_id not in journals:
            journals[task_id] = _experience_journal(repo, task_id)
        journal = journals[task_id]
        if sources:
            entry["taskLinkStatus"] = "legacy-candidate" if legacy else "projection-unconfirmed"
            source = entry["sourceCommit"]
            matched_paths = (_projected_patch_paths(repo, entry["sha"], source, proposed, git_exe, timeout)
                             if _journal_covers_source(journal, source, entry["changedFiles"]) else [])
            if not _journal_covers_source(journal, source, matched_paths):
                entry["taskIdCandidate"] = task_id
                trailers.pop("Task-Id", None)
                continue
            entry.update(taskLinkStatus="projection-matched", trailers=proposed)
        else:
            entry["taskLinkStatus"] = ("direct-matched" if
                                       _journal_covers_source(journal, entry["sha"], entry["changedFiles"])
                                       else "direct-journal-unconfirmed")
        entry.update(taskId=task_id, journal=_journal_metadata(journal))
    return entries


def cmd_commit_experience(repo: Path, args, git_exe):
    entries = commit_experience(repo, limit=args.limit, paths=args.path, grep=args.grep,
                                since=args.since, git_exe=git_exe, timeout=args.timeout)
    payload = {"ok": True, "repo": str(repo), "commits": entries, "count": len(entries)}
    lines = [f"{e['short']}\t{e['sourceFreshness']}\t{e['subject']}" for e in entries]
    return 0, payload, lines


def cmd_index_lock(repo: Path, args, git_exe):
    """Report index.lock state for the main worktree and each linked worktree.

    Pure observation: `worktree list --porcelain` + per-worktree
    `rev-parse --git-path index` + stat() on the .lock siblings. Locks are
    never created, moved or deleted.
    """
    proc = run_git(repo, ["worktree", "list", "--porcelain"], git_exe,
                   args.timeout)
    _check_proc(proc, "worktree-list")
    paths = [line.split(" ", 1)[1]
             for line in _text(proc.stdout).splitlines()
             if line.startswith("worktree ")] or [str(repo)]
    rows, locked = [], 0
    for position, raw in enumerate(paths):
        row = {"worktree": raw, "main": position == 0,
               "index": None, "indexLock": None, "locked": False,
               "lockAgeSeconds": None, "lockBytes": None}
        wt = Path(raw)
        if not wt.is_dir():
            row["state"] = "missing"
        else:
            idx = run_git(wt, ["rev-parse", "--path-format=absolute",
                               "--git-path", "index"], git_exe,
                          args.timeout)
            if idx.returncode in (124, 127):
                _check_proc(idx, "rev-parse")
            if idx.returncode != 0:
                row["state"] = "unresolved"
            else:
                index = Path(_text(idx.stdout))
                lock = Path(str(index) + ".lock")
                row["index"] = str(index)
                row["indexLock"] = str(lock)
                try:
                    row["locked"] = lock.is_file()
                except OSError:
                    row["locked"] = False
                if row["locked"]:
                    locked += 1
                    try:
                        stat_ = lock.stat()
                        row["lockAgeSeconds"] = round(time.time()
                                                    - stat_.st_mtime, 3)
                        row["lockBytes"] = stat_.st_size
                    except OSError:
                        pass
        rows.append(row)
    missing_count = sum(r.get("state") == "missing" for r in rows)
    unresolved_count = sum(r.get("state") == "unresolved" for r in rows)
    payload = {"ok": True, "repo": str(repo),
               "worktreeCount": len(rows), "lockedCount": locked,
               "missingCount": missing_count, "unresolvedCount": unresolved_count,
               "healthy": locked == 0 and missing_count == 0 and unresolved_count == 0,
               "worktrees": rows}
    lines = ["%s%s locked=%s" % (r["worktree"],
                                 " (main)" if r["main"] else "", r["locked"])
             for r in rows]
    return 0, payload, lines


def _timeout(value: str) -> float:
    try:
        result = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("timeout must be seconds")
    if not 0.1 <= result <= MAX_TIMEOUT:
        raise argparse.ArgumentTypeError(
            "timeout must be 0.1..%gs" % MAX_TIMEOUT)
    return result


def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="codex_git_inspect.py",
        description="strictly read-only, timeout-bounded git inspection")
    parser.add_argument("--root",
                        default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--git-exe", default=None)
    parser.add_argument("--timeout", type=_timeout, default=DEFAULT_TIMEOUT)
    parser.add_argument("--json", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p, pathspec):
        for flag in ("--root", "--git-exe"):
            p.add_argument(flag, default=argparse.SUPPRESS)
        p.add_argument("--timeout", type=_timeout, default=argparse.SUPPRESS)
        p.add_argument("--json", action="store_true",
                       default=argparse.SUPPRESS)
        if pathspec:
            p.add_argument("--path", action="append", default=[])

    common(sub.add_parser("head-rev", help="HEAD commit + branch"), False)
    p = sub.add_parser("diff-names", help="changed paths vs --base")
    common(p, True)
    p.add_argument("--base", default="HEAD")
    p.add_argument("--cached", action="store_true")
    p.add_argument("--untracked", action="store_true")
    p.add_argument("--limit", type=int, help="maximum number of changed names to emit")
    p.add_argument("--compact", action="store_true", help="bounded changed names and exact total")
    p.add_argument("--registered-worktree", action="store_true",
                   help="inspect a registered project worktree with explicit path scopes")
    p = sub.add_parser("diff-stat", help="numstat vs --base")
    common(p, True)
    p.add_argument("--base", default="HEAD")
    p.add_argument("--cached", action="store_true")
    p = sub.add_parser("file-hash", help="hash one repo-relative path")
    common(p, False)
    p.add_argument("path")
    p = sub.add_parser("changed-since", help="name-status entries vs ref")
    common(p, True)
    p.add_argument("ref")
    p = sub.add_parser("commit-experience", help="recent commit metadata and source freshness")
    common(p, True)
    p.add_argument("--limit", type=int, default=20, help="number of commits (1..100)")
    p.add_argument("--grep", help="Git log message pattern")
    p.add_argument("--since", help="Git log date filter")
    common(sub.add_parser("index-lock",
                          help="read-only index.lock/health report"), False)
    args = parser.parse_args(argv)
    if getattr(args, "limit", None) is not None and args.limit <= 0:
        parser.error("--limit must be positive")
    return args


def dispatch(args, repo: Path, git_exe):
    handler = {"head-rev": cmd_head_rev, "diff-names": cmd_diff_names,
               "diff-stat": cmd_diff_stat, "file-hash": cmd_file_hash,
               "changed-since": cmd_changed_since,
               "commit-experience": cmd_commit_experience,
               "index-lock": cmd_index_lock}[args.command]
    return handler(repo, args, git_exe)


def main(argv=None) -> int:
    _utf8_stdio()
    args = parse_args(argv)
    try:
        registered = getattr(args, "registered_worktree", False)
        if registered and not normalize_paths(args.path):
            raise Denied("registered-worktree-scope-required")
        repo = resolve_repo(args.root, args.git_exe, args.timeout,
                            registered_worktree=registered)
        code, payload, lines = dispatch(args, repo, args.git_exe)
    except Denied as exc:
        code, payload, lines = exc.code, {
            "ok": False, "reason": exc.reason, **exc.extra}, []
    payload.setdefault("schemaVersion", SCHEMA)
    payload.setdefault("command", args.command)
    payload["exitCode"] = code
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        if code:
            print("ERROR %s" % payload.get("reason", "failed"),
                  file=sys.stderr)
        for line in lines:
            print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
