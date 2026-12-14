"""Shared path, unit, verification, and repository policy for local Git automation."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shlex
import stat
import subprocess
import sys
import tempfile

import conditional_local_git as gate
import git_staged_guard as staged_guard

SCRIPTS = Path(__file__).resolve().parent
MAX_PATHS = gate.MAX_COMMIT_PATHS
MAX_DELETIONS = gate.MAX_COMMIT_DELETIONS
OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
TEMP_DIRS = {"var", "run", "build", ".gradle", "__pycache__", ".pytest_cache", "node_modules", "scratch", "logs", "tmp"}
TEMP_SUFFIXES = (".bak", ".pyc", ".log", ".tmp", ".temp", ".pid", ".swp")
SOURCE_EXTENSIONS = {".py", ".ps1", ".java", ".js", ".cjs", ".mjs", ".ts", ".css",
                     ".html", ".xml", ".yml", ".yaml", ".gradle", ".kt", ".sh", ".bat"}
DOC_EXTENSIONS = {".md", ".rst", ".adoc"}
REVIEW_TOOLS = ("skill_frontmatter_lint.py", "doc_tier_check.py")


class CycleError(Exception):
    """A bounded, public reason code for a deferred operation."""


def valid_path(path: str) -> bool:
    return (isinstance(path, str) and bool(path)
            and not any(ch in path for ch in '\\:*?"<>|')
            and not any(ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF for ch in path)
            and all(part not in ("", ".", "..") and not part.endswith((".", " "))
                    and not PureWindowsPath(part).is_reserved() for part in path.split("/")))


def classify_path(path: str) -> str:
    name = path.replace("\\", "/").lower()
    parts = name.split("/")
    leaf = parts[-1]
    if (not valid_path(name) or any(p in {"auth.json", ".secrets", ".git"}
                                    or p.startswith(".env") for p in parts)
            or leaf.endswith((".mv.db", ".trace.db"))):
        return "forbidden"
    if name == "run/g2-runtime/readme.md":
        return "docs_skill"
    if (any(p in TEMP_DIRS or p.startswith(("usersnninnappdatalocaltemp", ".bak"))
            or ".bak." in p or p.endswith(TEMP_SUFFIXES) for p in parts)
            or name.startswith(("tests/_tmp_offline/", "proc-toolkit/re-got/confirm/confirm-live-"))):
        return "temp_junk"
    if gate.path_forbidden(name) or staged_guard.path_rule(name):
        return "forbidden"
    if (leaf.startswith("test_") or leaf.endswith(("test.java", ".test.js", ".test.cjs", ".test.ts"))
            or any(p in {"tests", "test"} for p in parts[:-1])):
        return "test"
    if name.startswith(("docs/", ".agents/skills/")) or PurePosixPath(name).suffix in DOC_EXTENSIONS:
        return "docs_skill"
    return "source"


def selectable(path: str, explicit: bool = False) -> bool:
    lower = path.lower()
    if classify_path(path) not in {"source", "docs_skill", "test"}:
        return False
    if lower.startswith(".githooks/") or PurePosixPath(lower).name in {"agents.md", "agents.override.md"}:
        return False
    if not explicit and lower.startswith("main/java/"):
        return False
    return True


def area(path: str) -> str:
    parts = path.lower().split("/")
    if parts[0] in {"docs", ".agents", "main", "app", "src", "project"} and len(parts) > 2:
        return "/".join(parts[:2])
    return parts[0] if len(parts) > 1 else "."


def _module(path: str) -> tuple[str, str]:
    p = PurePosixPath(path.lower())
    stem = p.stem.removeprefix("test_")
    if p.parent.as_posix() == "scripts":
        return area(path), stem
    if path.lower().startswith(".agents/skills/") and len(p.parts) > 3:
        return area(path), p.parts[2]
    return area(path), p.parent.as_posix()


def chunk_commit_units(entries, max_paths=MAX_PATHS, max_deletions=MAX_DELETIONS):
    if not 1 <= max_paths <= MAX_PATHS or not 0 <= max_deletions <= MAX_DELETIONS:
        raise ValueError("invalid-unit-limits")
    by_path = {row["path"]: row for row in entries if selectable(row["path"])}
    stems = {_module(p) for p in by_path if not PurePosixPath(p).name.startswith("test_")}

    def group(path):
        current_area, module = _module(path)
        matches = [stem for key, stem in stems
                   if key == current_area and (module == stem or module.startswith(stem + "_"))]
        return current_area, max(matches, key=len, default=module) if path.startswith("scripts/test_") else module

    grouped = {}
    for path, row in sorted(by_path.items(), key=lambda item: (item[0].startswith("scripts/test_"), item[0])):
        if row.get("deleted") and max_deletions == 0:
            continue
        grouped.setdefault(group(path), []).append(row)
    units = []
    for (group_area, module), records in sorted(grouped.items()):
        paths, deletions = [], 0
        for row in records:
            deletion = int(bool(row.get("deleted")))
            if len(paths) == max_paths or deletions + deletion > max_deletions:
                units.append({"area": group_area, "module": module, "paths": paths, "deletions": deletions})
                paths, deletions = [], 0
            paths.append(row["path"])
            deletions += deletion
        if paths:
            units.append({"area": group_area, "module": module, "paths": paths, "deletions": deletions})
    return units


def infer_verify_commands(repo, paths):
    repo = Path(repo)
    commands = set()
    for path in paths:
        p = PurePosixPath(path)
        if path.startswith(".agents/skills/"):
            commands.add("python -B scripts/skill_frontmatter_lint.py")
        if path.startswith("docs/agents-rules/"):
            commands.add("python -B scripts/doc_tier_check.py")
        if path == ".agents/skills-intent-index.yaml" and safe_regular(repo, "scripts/dot_tool_pick.py"):
            commands.add("python -B scripts/dot_tool_pick.py --verify")
        if path.startswith(("main/java/", "src/test/java/")) and p.suffix == ".java" and safe_regular(repo, "gradlew.bat"):
            cls = p.stem if p.stem.endswith("Test") else f"{p.stem}Test"
            for jtest in (repo / "src/test/java").rglob(f"{cls}.java") if (repo / "src/test/java").is_dir() else ():
                jrel = jtest.relative_to(repo / "src/test/java").with_suffix("").as_posix().replace("/", ".")
                if re.fullmatch(r"[A-Za-z0-9_.]+", jrel):
                    commands.add(f"gradlew.bat test --tests {jrel}")
        if p.parent.as_posix() != "scripts" or p.suffix not in {".py", ".ps1"}:
            continue
        stem = p.stem
        if p.suffix == ".ps1":
            stem = stem.removeprefix("run_").removeprefix("install_").removesuffix("_task")
        tests = ([repo / path] if p.name.startswith("test_") else
                 (repo / "scripts").glob(f"test_{stem}*{p.suffix}"))
        for test in tests:
            rel = test.relative_to(repo).as_posix()
            if not valid_path(rel) or not test.is_file() or not safe_regular(repo, rel):
                continue
            if p.suffix == ".py":
                commands.add(f"python -B {shlex.quote(rel)}")
            else:
                commands.add(f"powershell -NoProfile -ExecutionPolicy Bypass -File {shlex.quote(rel)}")
    return sorted(commands)


def format_commit_message(title, reason, verify, constraint):
    values = (title, reason, verify, constraint)
    if any(not value.strip() or any(ord(ch) < 32 for ch in value) for value in values):
        raise ValueError("invalid-commit-message")
    return f"{title.strip()}\n\nReason: {reason.strip()}\nVerify: {verify.strip()}\nConstraint: {constraint.strip()}\n"


def run(argv, repo, timeout=60, data=None):
    environment = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["GIT_TERMINAL_PROMPT"] = "0"
    try:
        return subprocess.run(argv, cwd=repo, env=environment, capture_output=True, input=data,
                              stdin=subprocess.DEVNULL if data is None else None,
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise CycleError("command-timeout") from exc
    except OSError as exc:
        raise CycleError("command-unavailable") from exc


def git(repo, *args, timeout=60):
    return run([gate.git_exe(), "--no-optional-locks", "--literal-pathspecs", "-c",
                "core.fsmonitor=false", *args], repo, timeout)


def git_text(repo, *args):
    result = git(repo, *args)
    return result.stdout.decode("utf-8").strip() if result.returncode == 0 else ""


def exact_root(repo):
    top = git_text(repo, "rev-parse", "--show-toplevel")
    return bool(top) and Path(top).resolve() == repo


def safe_regular(repo, path, missing=False, directory=False):
    """Reject symlinks and Windows reparse points without following them."""
    walk = repo
    segments = path.split("/")
    for index, part in enumerate(segments):
        walk /= part
        try:
            info = walk.lstat()
        except FileNotFoundError:
            return missing
        except OSError:
            return False
        if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
                or not (stat.S_ISDIR(info.st_mode) if directory or index < len(segments) - 1
                        else stat.S_ISREG(info.st_mode))):
            return False
    return True


def postimages(repo, paths, scan=False):
    result = {}
    for path in paths:
        if not safe_regular(repo, path, missing=True):
            raise CycleError("unsafe-path")
        try:
            with (repo / path).open("rb") as stream:
                body = stream.read(staged_guard.MAX_BYTES + 1)
        except FileNotFoundError:
            result[path] = None
            continue
        except OSError as exc:
            raise CycleError("candidate-unreadable") from exc
        if len(body) > staged_guard.MAX_BYTES:
            raise CycleError("candidate-oversized")
        if scan:
            matched = [name for name, pattern in staged_guard.PATTERNS if re.search(pattern, body)]
            if matched:
                import git_guard_fast as guard_fast
                blob_oid = guard_fast._blob_oid("sha1", body)
                allow_entries = guard_fast.load_allow(repo)
                rule_key = ",".join(matched)
                if not (blob_oid and guard_fast.is_allowed(
                        {"path": path, "rule": rule_key, "oid": blob_oid}, allow_entries)):
                    raise CycleError("secret-scan-blocked")
        result[path] = hashlib.sha256(body).hexdigest()
    return result


def tool_json(repo, script, args, timeout=60):
    result = run([sys.executable, "-B", str(SCRIPTS / script), *args], repo, timeout)
    try:
        payload = json.loads(result.stdout)
    except (ValueError, UnicodeError) as exc:
        raise CycleError("tool-output-unavailable") from exc
    if not isinstance(payload, dict):
        raise CycleError("tool-output-unavailable")
    return result.returncode, payload


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".receipt-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=True, indent=2)
            stream.write("\n")
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def emit(payload, code):
    print(json.dumps(payload, ensure_ascii=True, separators=(",", ":")))
    return code
