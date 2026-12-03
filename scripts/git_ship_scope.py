"""Read-only core-source scope classification for the git ship pipeline.

This module inventories the full worktree porcelain stream, separates harmless
CRLF-only noise, classifies core source into eight stable domains, filters
runtime/secret/junk/oversize candidates, quarantines bulk deletion waves, and
creates deterministic commit messages.  It never stages, commits, resets, or
otherwise mutates git state.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from types import SimpleNamespace

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

try:  # pragma: no cover - package import is not the normal scripts/ path mode
    from . import git_auto_commit_policy as policy
    from . import git_backlog_triage as backlog
    from . import git_ship
    from . import git_staged_guard as staged_guard
except ImportError:
    import git_auto_commit_policy as policy
    import git_backlog_triage as backlog
    import git_ship
    import git_staged_guard as staged_guard

SCHEMA = "awx.git-ship-scope.v1"
LEGACY_REMOVALS_REL = "configs/git-legacy-removals.json"
MAX_AREA_BULK_DELETIONS = 15
MAX_TOTAL_BULK_DELETIONS = 30
READY_STATUSES = {" M", " D", "??"}
DOMAIN_OTHER = "other"
_ENV_TEMPLATE_SUFFIXES = (".example", ".sample", ".template")
_CREDENTIAL_KEY_RE = re.compile(
    r"(?i)(?:api[_-]?key|secret|token|password|passwd|auth|credential|private[_-]?key|dsn|connection[_-]?string)"
)
_SAFE_PLACEHOLDER_RE = re.compile(
    r"(?i)^(?:your[_a-z0-9-]*|replace[_a-z0-9-]*|change[_a-z0-9-]*|dummy[_a-z0-9-]*|"
    r"example[_a-z0-9-]*|placeholder[_a-z0-9-]*|sample[_a-z0-9-]*|todo[_a-z0-9-]*|"
    r"none|null|empty|false|true|0+|x{3,}|<[^>\r\n]+>|\$\{[^}\r\n]+\})$"
)
_SAFE_LOCAL_URL_RE = re.compile(
    r"(?i)^(?:https?|ws|wss|redis|bolt|postgres(?:ql)?|mysql|jdbc:[a-z0-9:]+)://"
    r"(?:localhost|127\.0\.0\.1|0\.0\.0\.0)(?::\d+)?(?:/[^\s@]*)?$"
)

CORE_DOMAINS = (
    "backend-core",
    "rag-llm",
    "meta-display",
    "web-ui",
    "scripts-ops",
    "test-harness",
    "docs-skills",
    "build-config",
)

DOMAIN_LABELS = {
    "backend-core": "backend core",
    "rag-llm": "RAG/LLM pipeline",
    "meta-display": "Meta display surface",
    "web-ui": "web UI",
    "scripts-ops": "operations scripts",
    "test-harness": "test harness",
    "docs-skills": "docs and skills",
    "build-config": "build configuration",
    "mixed": "mixed core files",
}

_DOMAIN_TYPES = {
    "docs-skills": "docs",
    "test-harness": "test",
    "build-config": "build",
}


class ScopeError(RuntimeError):
    """Controlled read-only collection failure with a public reason code."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def _decode(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="surrogateescape")
    return str(value)


def _sanitize(text: str, limit: int = 240) -> str:
    try:
        return git_ship.sanitize(text, limit)
    except Exception:
        lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
        return " | ".join(lines)[:limit]


def _run_git(g, root: Path, args, timeout: int = 60) -> SimpleNamespace:
    """Run a read-only git command through a git_ship.Git-like object.

    The fallback path reuses git_auto_commit_policy.git(), which strips GIT_*
    environment variables, disables prompts and optional locks, and returns
    bytes.  This function only normalizes the two runner shapes; callers choose
    read-only subcommands.
    """
    argv = [str(a) for a in args]
    try:
        if g is not None and hasattr(g, "run"):
            try:
                raw = g.run(argv, timeout=timeout)
            except TypeError:
                raw = g.run(argv)
            if isinstance(raw, tuple):
                rc = raw[0] if len(raw) > 0 else 1
                out = raw[1] if len(raw) > 1 else ""
                err = raw[2] if len(raw) > 2 else ""
            else:
                rc = getattr(raw, "returncode", 1)
                out = getattr(raw, "stdout", "")
                err = getattr(raw, "stderr", "")
            return SimpleNamespace(returncode=int(rc), stdout=_decode(out), stderr=_decode(err))
        proc = policy.git(Path(root), *argv, timeout=timeout)
        return SimpleNamespace(
            returncode=proc.returncode,
            stdout=_decode(proc.stdout),
            stderr=_decode(proc.stderr),
        )
    except subprocess.TimeoutExpired:
        return SimpleNamespace(returncode=124, stdout="", stderr="git-timeout")
    except Exception as exc:
        message = str(exc) or type(exc).__name__
        rc = 124 if "timeout" in message.lower() else 125
        return SimpleNamespace(returncode=rc, stdout="", stderr=_sanitize(message))


def _norm(path: str) -> str:
    return str(path or "").replace("\\", "/")


def is_env_template(path: str) -> bool:
    clean = _norm(path).strip("/")
    if not clean or not policy.valid_path(clean) or staged_guard.path_rule(clean):
        return False
    lower_parts = tuple(p.lower() for p in PurePosixPath(clean).parts)
    if any(p in {".secrets", ".git", "auth.json", "node_modules"} for p in lower_parts):
        return False
    leaf = lower_parts[-1]
    return leaf in {".env.example", ".env.sample", ".env.template"} or (
        leaf.startswith(".env.") and leaf.endswith(_ENV_TEMPLATE_SUFFIXES)
    )


def _is_safe_placeholder_value(raw_val: str) -> bool:
    val = raw_val.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        val = val[1:-1].strip()
    if not val:
        return True
    if re.match(r"(?i)^(?:sk-|gsk_|pcsk_|aiza|akia|gh[pousrt]_|github_pat_|xox[baprs]-|vck_|hf_|sbp_|sb_secret_|eyj)", val):
        return False
    return bool(_SAFE_PLACEHOLDER_RE.fullmatch(val) or _SAFE_LOCAL_URL_RE.fullmatch(val))


def scan_env_template_file(file_path: Path, max_bytes: int = 2 * 1024 * 1024) -> str | None:
    """Inspect ONLY .env.example/.sample/.template files for real secrets vs placeholders."""
    try:
        blob = Path(file_path).read_bytes()
    except OSError:
        return "template-unreadable"
    if len(blob) > max_bytes or b"\0" in blob:
        return "template-binary-or-oversize"
    for name, pattern in staged_guard.PATTERNS:
        for match in re.finditer(pattern, blob):
            snippet = match.group(0).decode("utf-8", errors="replace")
            rhs = snippet.split("=", 1)[-1].split(":", 1)[-1].strip()
            if name in ("private-key", "aws-access-key", "github-token", "slack-token", "provider-key", "supabase-key"):
                if not _is_safe_placeholder_value(snippet):
                    return name
            elif not _is_safe_placeholder_value(rhs):
                return name
    for raw_line in blob.decode("utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.removeprefix("export ").split("=", 1)
        val_clean = re.sub(r"\s+#.*$", "", val.strip())
        if "://" in val_clean and re.search(r"://[^/@\s]+:[^/@\s]+@", val_clean):
            if not _is_safe_placeholder_value(val_clean):
                return "url-credentials"
        if _CREDENTIAL_KEY_RE.search(key.strip()) and not _is_safe_placeholder_value(val_clean):
            if len(val_clean.strip("'\"")) >= 8:
                return "sensitive-assignment"
    return None


def load_verified_legacy_removals(root: Path) -> dict[str, dict]:
    target = Path(root) / LEGACY_REMOVALS_REL
    try:
        doc = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}
    except (OSError, ValueError):
        return {}
    entries = doc.get("entries", []) if isinstance(doc, dict) else []
    out: dict[str, dict] = {}
    for item in entries:
        if not isinstance(item, dict) or item.get("verifiedZeroCallers") is not True:
            continue
        rel = _norm(item.get("path", "")).strip("/")
        oid = str(item.get("preimageBlobOid") or "").strip().lower()
        if (rel and re.fullmatch(r"[0-9a-f]{40}", oid)
                and str(item.get("reason", "")).strip() and str(item.get("replacement", "")).strip()):
            out[rel] = {**item, "preimageBlobOid": oid}
    return out


def classify_domain(path):
    """Classify a repository-relative path into one of eight core domains.

    Paths outside the product/core surface return DOMAIN_OTHER.  The rules are
    intentionally deterministic and ordered: tests, display, RAG, and web UI
    specializations are recognized before their broader parent trees.
    """
    p = _norm(path).lower().strip("/")
    if not p:
        return DOMAIN_OTHER
    pure = PurePosixPath(p)
    parts = pure.parts
    leaf = parts[-1] if parts else ""
    suffix = pure.suffix

    if is_env_template(p):
        return "build-config"

    if p.startswith("rule-breaker/runs/") or p == "rule-breaker/runs":
        return DOMAIN_OTHER

    if (p.startswith(("src/test/", "tests/"))
            or leaf.startswith("test_")
            or leaf.endswith(("test.java", "tests.java", ".test.js", ".test.cjs", ".test.ts"))
            or any(part in {"test", "tests"} for part in parts[:-1])):
        return "test-harness"

    if (p.startswith(("main/resources/static/assets/display/", "main/resources/static/meta/",
                      "display/", "simulator/"))
            or (p.startswith("main/java/") and any(part in {"meta", "display", "simulator"} for part in parts))
            or leaf.startswith(("g2_", "mrbd_"))):
        return "meta-display"

    if (p.startswith("main/java/")
            and (any(part in {"rag", "llm", "prompt", "prompts"} for part in parts)
                 or leaf.startswith("chatworkflow"))):
        return "rag-llm"

    if p.startswith(("main/resources/static/", "main/resources/templates/")):
        return "web-ui"

    if p.startswith(("main/java/", "main/resources/")):
        return "backend-core"

    if (p.startswith(("docs/", ".agents/skills/", "agent-prompts/", "rule-breaker/docs/"))
            or p == "rule-breaker/readme.md"
            or leaf in {"agents.md", "agents.override.md"}):
        return "docs-skills"

    if (p.startswith(("scripts/", "tools/", "rule-breaker/src/", "rule-breaker/ops/"))
            or (p.startswith("rule-breaker/") and suffix in {".js", ".mjs", ".cjs", ".ts", ".sh", ".ps1"})
            or ("/" not in p and suffix in {".bat", ".ps1", ".cmd", ".sh"})):
        return "scripts-ops"

    if (p.startswith(("gradle/", "configs/", ".githooks/", "rule-breaker/profiles/", "rule-breaker/personas/"))
            or (p.startswith("rule-breaker/") and leaf in {"package.json", "package-lock.json", "tsconfig.json"})
            or leaf in {"build.gradle", "build.gradle.kts", "settings.gradle",
                        "settings.gradle.kts", "gradle.properties", "gradle.lockfile",
                        ".gitignore", ".gitattributes"}
            or leaf.startswith("gradle-wrapper.")):
        return "build-config"

    return DOMAIN_OTHER


def _parse_porcelain_z(text: str) -> list[dict]:
    rows = []
    seen = set()
    for record in text.split("\0"):
        if not record:
            continue
        if len(record) < 4 or record[2] != " ":
            raise ScopeError("porcelain-parse-failed")
        xy = record[:2]
        path = record[3:]
        if not path or path in seen:
            raise ScopeError("porcelain-duplicate-or-empty-path")
        seen.add(path)
        rows.append({
            "path": path,
            "status": xy,
            "indexStatus": xy[0],
            "worktreeStatus": xy[1],
            "deleted": "D" in xy,
        })
    return rows


def _normalized_paths(paths) -> set[str]:
    return {_norm(p) for p in (paths or []) if isinstance(p, str) and p}


def _overlaps(path: str, scopes: set[str]) -> bool:
    return any(backlog.overlap(path, scoped) for scoped in scopes)


def _secretish(path: str, guard_rule: str | None) -> bool:
    if is_env_template(path) and guard_rule is None:
        return False
    leaf = PurePosixPath(path.lower()).name
    if guard_rule in {"credential-path", "credential-or-database-path", "private-profile"}:
        return True
    return (leaf.startswith((".env", "apikey", "api-key", "auth.json"))
            or leaf.endswith((".pem", ".key", ".p12", ".pfx", ".jks", ".keystore")))


def _apply_static_exclusions(row: dict, root: Path, max_bytes: int) -> None:
    path = row["path"]
    env_tpl = is_env_template(path)
    policy_class = "env_template" if env_tpl else policy.classify_path(path)
    guard_rule = staged_guard.path_rule(path)
    row["policyClass"] = policy_class
    row["guardRule"] = guard_rule
    row["sizeBytes"] = None

    reason = None
    detail = ""
    lower_path = path.lower().strip("/")
    if not policy.valid_path(path):
        reason, detail = "invalid-path", "invalid-index-path"
    elif lower_path == "rule-breaker/runs" or lower_path.startswith("rule-breaker/runs/"):
        reason, detail = "runtime-path", "rule-breaker-runs"
    elif guard_rule:
        if guard_rule == "runtime-data-path":
            reason = "runtime-path"
        elif guard_rule == "private-or-generated-path":
            reason = "generated-or-private-path"
        elif guard_rule == "invalid-index-path":
            reason = "invalid-path"
        elif guard_rule in {"credential-path", "credential-or-database-path", "private-profile"}:
            reason = "secret-path"
        else:
            reason = "path-rule"
        detail = guard_rule
    elif policy_class == "forbidden":
        reason = "secret-path" if _secretish(path, guard_rule) else "forbidden-path"
        detail = "git-auto-commit-policy"
    else:
        for rule_id, fn in git_ship.JUNK_RULES:
            if fn(path, row["status"]):
                reason, detail = "junk-path", rule_id
                break
        if reason is None and policy_class == "temp_junk":
            reason, detail = "temp-junk", "git-auto-commit-policy"

    if reason is None and not policy.safe_regular(root, path, missing=True):
        reason, detail = "unsafe-path", "symlink-reparse-or-nonregular"

    if reason is None and not row["deleted"]:
        try:
            size = (root / path).stat().st_size
        except FileNotFoundError:
            size = None
        except OSError:
            reason, detail = "candidate-unreadable", "stat-failed"
        else:
            row["sizeBytes"] = size
            if size is not None and size > max_bytes:
                reason, detail = "oversize-blob", f"size>{max_bytes}"

    if reason is None and not env_tpl and not policy.selectable(path, explicit=True):
        reason, detail = "protected-or-nonselectable", "selectable-policy"

    if reason is not None:
        row["action"] = "excluded"
        row["reason"] = reason
        row["detail"] = detail


def _crlf_only(root: Path, rows: list[dict]) -> set[str]:
    candidates = [{"path": row["path"], "status": row["status"], "deleted": row["deleted"]}
                  for row in rows if row["action"] is None and row["status"] == " M"]
    if not candidates:
        return set()
    try:
        return set(backlog._crlf_only_paths(Path(root), candidates))
    except Exception:
        # Defer only changes the scanner confirms are CRLF-only.
        return set()


def _bulk_delete_state(rows: list[dict]) -> dict:
    candidates = [row for row in rows
                  if row["deleted"] and row.get("action") is None]
    by_area = Counter(row["area"] for row in candidates)
    total = sum(by_area.values())
    area_wave = any(count > MAX_AREA_BULK_DELETIONS for count in by_area.values())
    total_wave = total > MAX_TOTAL_BULK_DELETIONS
    return {
        "active": area_wave or total_wave,
        "areaWave": area_wave,
        "totalWave": total_wave,
        "total": total,
        "areas": dict(sorted(by_area.items())),
        "areaThreshold": MAX_AREA_BULK_DELETIONS,
        "totalThreshold": MAX_TOTAL_BULK_DELETIONS,
        "candidatePaths": sorted(row["path"] for row in candidates),
    }


def _core_leak_candidate(path: str) -> bool:
    return (classify_domain(path) != DOMAIN_OTHER
            and policy.classify_path(path) in {"source", "docs_skill", "test"}
            and not staged_guard.path_rule(path)
            and policy.selectable(path, explicit=True))


_IGNORED_EXPAND_SKIP_PREFIXES = (
    "var/", "data/", "build/", "app/build/", "app/bin/", ".gradle/",
    "node_modules/", "logs/", "run/", "rule-breaker/runs/", "scratch/", ".archive/", ".ruff_cache/",
    ".pytest_cache/", "__pycache__/", ".codex", ".secrets/", ".env",
    "__patch_drop__/", "usersnninnappdatalocaltemp", ".playwright-cli/",
    ".venv/", "venv/", "target/", "dist/", "out/",
)
_IGNORED_EXPAND_BATCH_SIZE = 80
# Leave room below the Windows command-line limit for the executable, root and flags.
_IGNORED_EXPAND_ARG_UNITS = 16_000


def _should_expand_ignored_dir(rel_dir: str) -> bool:
    clean = _norm(rel_dir).strip("/")
    if not clean or staged_guard.path_rule(clean):
        return False
    lower_dir = (clean + "/").lower()
    if lower_dir.startswith(_IGNORED_EXPAND_SKIP_PREFIXES):
        return False
    return any(policy.selectable(f"{clean}/{probe}", explicit=True)
               for probe in ("probe.py", "probe.md", "ProbeTest.java"))


def _ignored_dir_batches(dirs):
    batch = []
    batch_units = 0
    for directory in dirs:
        quoted = subprocess.list2cmdline([directory])
        arg_units = len(quoted.encode("utf-16-le", errors="surrogatepass")) // 2 + 1
        if batch and (len(batch) == _IGNORED_EXPAND_BATCH_SIZE
                      or batch_units + arg_units > _IGNORED_EXPAND_ARG_UNITS):
            yield batch
            batch = []
            batch_units = 0
        batch.append(directory)
        batch_units += arg_units
    if batch:
        yield batch


def check_ignored_core_leaks(g, root):
    """Return core-looking files hidden by ignore rules.

    The primary leak class is an untracked core file omitted from porcelain
    because .gitignore/exclude matches it.  Tracked files that newly match an
    ignore rule are reported separately as configuration drift diagnostics.
    Only git ls-files/read-ignore metadata is used; no file contents are read.
    """
    root = Path(root)
    untracked = _run_git(g, root, ["ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z"])
    if untracked.returncode:
        return {"ok": None, "schema": SCHEMA, "reason": "ignored-scan-failed",
                "error": _sanitize(untracked.stderr or untracked.stdout), "leaks": [],
                "count": 0, "warning": "ignored-scan-failed"}
    tracked = _run_git(g, root, ["ls-files", "-c", "-i", "--exclude-standard", "-z"])
    if tracked.returncode:
        return {"ok": None, "schema": SCHEMA, "reason": "ignored-scan-failed",
                "error": _sanitize(tracked.stderr or tracked.stdout), "leaks": [],
                "count": 0, "warning": "ignored-scan-failed"}

    raw_items = [p for p in untracked.stdout.split("\0") if p]
    untracked_paths = [p for p in raw_items if not p.endswith("/")]
    expand_dirs = sorted(p for p in raw_items if p.endswith("/") and _should_expand_ignored_dir(p))
    for batch in _ignored_dir_batches(expand_dirs):
        expanded = _run_git(
            g, root,
            ["ls-files", "-o", "-i", "--exclude-standard", "-z", "--", *batch],
        )
        if expanded.returncode:
            return {"ok": None, "schema": SCHEMA, "reason": "ignored-scan-failed",
                    "error": _sanitize(expanded.stderr or expanded.stdout), "leaks": [],
                    "count": 0, "warning": "ignored-scan-failed"}
        untracked_paths.extend(p for p in expanded.stdout.split("\0") if p and not p.endswith("/"))
    untracked_paths = sorted(set(untracked_paths))
    leaks = [{"path": path, "domain": classify_domain(path), "kind": "untracked-ignored-core"}
             for path in untracked_paths if _core_leak_candidate(path)]

    tracked_paths = [p for p in tracked.stdout.split("\0") if p]
    tracked_leaks = [{"path": path, "domain": classify_domain(path), "kind": "tracked-ignored-core"}
                     for path in sorted(tracked_paths) if _core_leak_candidate(path)]

    return {
        "ok": not leaks,
        "schema": SCHEMA,
        "leaks": leaks,
        "count": len(leaks),
        "warning": "ignored-core-leak" if leaks else "",
        "untrackedIgnoredCoreCount": len(leaks),
        "trackedIgnoredCore": tracked_leaks,
        "trackedIgnoredCoreCount": len(tracked_leaks),
    }


def hold_dependent_paths(ready: dict[str, dict], held: dict[str, str], dependency_groups) -> None:
    """Move ready paths linked to any hold into held, preserving existing reasons.

    Both maps use normalized repository paths. Only paths present in either map
    participate. Each group and its memberships are visited at most once per pass.
    """
    for path in held:
        ready.pop(path, None)
    if not ready or not held:
        return

    groups = []
    groups_by_path = defaultdict(list)
    for group in dependency_groups or ():
        members = {path for path in _normalized_paths(group) if path in ready or path in held}
        if len(members) < 2:
            continue
        group_index = len(groups)
        groups.append(members)
        for path in members:
            groups_by_path[path].append(group_index)

    pending = list(held)
    visited_groups = set()
    while pending:
        for group_index in groups_by_path.get(pending.pop(), ()):
            if group_index in visited_groups:
                continue
            visited_groups.add(group_index)
            for path in groups[group_index]:
                if path in ready:
                    del ready[path]
                    held[path] = "dependency-group-held"
                    pending.append(path)


def _hold_dependency_groups(rows, groups):
    ready = {row["path"]: row for row in rows if row["action"] == "ready"}
    held = {row["path"]: row["reason"] for row in rows if row["action"] != "ready"}
    hold_dependent_paths(ready, held, groups)
    for row in rows:
        if row["action"] == "ready" and row["path"] in held:
            row.update(action="deferred", reason=held[row["path"]])


def collect_and_classify(g, root, lease_paths=None, coord_paths=None, max_mb=2.0, *,
                         dependency_groups=None):
    """Collect full-repo porcelain and classify every row without mutation.

    lease_paths and coord_paths are treated as do-not-touch overlap scopes.  A
    row becomes ready only when it is an unstaged modification/deletion or an
    untracked file, passes path/junk/size/ownership gates, belongs to one of
    the eight core domains, and is not part of an active bulk deletion wave.
    Changed members of a dependency group are deferred together if any member is held.
    """
    root = Path(root)
    try:
        max_bytes = int(float(max_mb) * 1024 * 1024)
    except (TypeError, ValueError):
        raise ScopeError("invalid-max-mb") from None
    if max_bytes <= 0:
        raise ScopeError("invalid-max-mb")

    proc = _run_git(g, root, [
        "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"])
    if proc.returncode:
        raise ScopeError("status-failed", _sanitize(proc.stderr or proc.stdout))
    rows = _parse_porcelain_z(proc.stdout)

    for row in rows:
        path = row["path"] = _norm(row["path"])
        row["domain"] = classify_domain(path)
        row["area"] = policy.area(path) if policy.valid_path(path) else "invalid"
        row["action"] = None
        row["reason"] = ""
        row["detail"] = ""
        _apply_static_exclusions(row, root, max_bytes)

    lease_scopes = _normalized_paths(lease_paths)
    coord_scopes = _normalized_paths(coord_paths)
    crlf_only = _crlf_only(root, rows)

    for row in rows:
        if row["action"] is not None:
            continue
        path = row["path"]
        if _overlaps(path, lease_scopes):
            row.update(action="deferred", reason="foreign-lease")
        elif _overlaps(path, coord_scopes):
            row.update(action="deferred", reason="coordinator-claim")
        elif path in crlf_only:
            row.update(action="deferred", reason="crlf-only")
        elif row["status"] not in READY_STATUSES:
            row.update(action="deferred", reason="staged-or-unmerged")

    verified_removals = load_verified_legacy_removals(root)
    deleted_paths = {row["path"] for row in rows if row["deleted"]}
    removal_groups = []
    for row in rows:
        spec = verified_removals.get(row["path"])
        if row["deleted"] and spec:
            replacement = _norm(spec["replacement"])
            removal_groups.append((row["path"], replacement))
            if row["action"] is not None:
                continue
            if replacement in deleted_paths:
                row.update(action="deferred", reason="legacy-replacement-deleted")
                continue
            expected_oid = spec["preimageBlobOid"]
            head_oid_proc = _run_git(g, root, ["rev-parse", "--verify", "--quiet", f"HEAD:{row['path']}"])
            actual_oid = head_oid_proc.stdout.strip().lower() if head_oid_proc.returncode == 0 else ""
            if actual_oid != expected_oid:
                row.update(action="deferred", reason="legacy-removal-preimage-mismatch")
                continue
            if row["domain"] != DOMAIN_OTHER:
                row.update(action="ready", reason="verified-legacy-removal", detail=str(spec["replacement"]))

    bulk = _bulk_delete_state(rows)
    if bulk["active"]:
        bulk_paths = set(bulk["candidatePaths"])
        for row in rows:
            if row["path"] in bulk_paths:
                row.update(action="quarantined", reason="bulk-delete-wave",
                           detail="area>15-or-total>30")
    bulk.pop("candidatePaths", None)

    for row in rows:
        if row["action"] is not None:
            continue
        if row["domain"] == DOMAIN_OTHER:
            row.update(action="deferred", reason="non-core-review")
        else:
            row.update(action="ready", reason="core-change")

    _hold_dependency_groups(rows, [*(dependency_groups or ()), *removal_groups])

    ready = [row for row in rows if row["action"] == "ready"]
    deferred = [row for row in rows if row["action"] == "deferred"]
    excluded = [row for row in rows if row["action"] == "excluded"]
    quarantined = [row for row in rows if row["action"] == "quarantined"]
    domain_counts = Counter(row["domain"] for row in ready)
    domains = {domain: [] for domain in CORE_DOMAINS}
    for row in ready:
        domains.setdefault(row["domain"], []).append(row["path"])
    domains = {domain: sorted(paths) for domain, paths in sorted(domains.items()) if paths}
    ignored = check_ignored_core_leaks(g, root)

    return {
        "ok": True,
        "schema": SCHEMA,
        "root": str(root),
        "maxMb": float(max_mb),
        "entries": rows,
        "ready": ready,
        "deferred": deferred,
        "excluded": excluded,
        "quarantined": quarantined,
        "counts": {
            "porcelain": len(rows),
            "ready": len(ready),
            "deferred": len(deferred),
            "excluded": len(excluded),
            "quarantined": len(quarantined),
            "crlfOnly": len(crlf_only),
        },
        "domainCounts": dict(sorted(domain_counts.items())),
        "domains": domains,
        "crlfOnly": sorted(crlf_only),
        "bulkDelete": bulk,
        "ignoredCoreLeaks": ignored,
    }


def _parallel_value(mapping_or_sequence, path: str, index: int):
    if isinstance(mapping_or_sequence, dict):
        return mapping_or_sequence.get(path)
    if mapping_or_sequence is None:
        return None
    try:
        return list(mapping_or_sequence)[index]
    except (IndexError, TypeError):
        return None


def _status_kind(status) -> str:
    text = str(status or "")
    if "D" in text:
        return "delete"
    if text == "??" or "A" in text:
        return "add"
    if "R" in text or "C" in text:
        return "rename"
    if "M" in text:
        return "modify"
    return "other"


def _message_object(paths: list[str], unique_domains: list[str]) -> str:
    if len(paths) == 1:
        pure = PurePosixPath(paths[0])
        stem = pure.stem or pure.name or "file"
        if stem.startswith("test_"):
            stem = stem[5:]
        words = re.sub(r"[^A-Za-z0-9]+", " ", stem).strip().lower()
        return words or "file"
    if len(unique_domains) == 1:
        return DOMAIN_LABELS.get(unique_domains[0], "core files")
    return DOMAIN_LABELS["mixed"]


def generate_commit_message(paths, status_map=None, domains=None):
    """Generate a deterministic Reason/Verify/Constraint commit message.

    The generator deliberately does not claim that verification ran.  It uses
    only domain, action, count, and sanitized file-stem semantics, never file
    contents, so it is safe for scope-planning receipts.
    """
    if isinstance(paths, str):
        paths = [paths]
    clean = []
    for path in paths or []:
        normalized = _norm(path)
        if normalized and normalized not in clean:
            clean.append(normalized)
    if not clean:
        raise ValueError("empty-commit-paths")

    domain_values = domains if isinstance(domains, dict) or domains is None else list(domains)
    status_values = status_map if isinstance(status_map, dict) or status_map is None else list(status_map)
    resolved_domains = []
    resolved_statuses = []
    for index, path in enumerate(clean):
        domain = _parallel_value(domain_values, path, index) or classify_domain(path)
        status = _parallel_value(status_values, path, index) or ""
        resolved_domains.append(str(domain))
        resolved_statuses.append(status)

    unique_domains = list(dict.fromkeys(resolved_domains))
    scope = unique_domains[0] if len(unique_domains) == 1 else "mixed"
    kinds = [_status_kind(status) for status in resolved_statuses]
    deletes = kinds.count("delete")
    adds = kinds.count("add")
    renames = kinds.count("rename")

    if deletes == len(clean):
        verb = "remove"
    elif deletes:
        verb = "restructure"
    elif adds == len(clean):
        verb = "add"
    elif renames == len(clean):
        verb = "rename"
    else:
        verb = "update"

    if len(unique_domains) == 1 and unique_domains[0] in _DOMAIN_TYPES:
        commit_type = _DOMAIN_TYPES[unique_domains[0]]
    elif deletes:
        commit_type = "refactor"
    else:
        commit_type = "chore"

    object_label = _message_object(clean, unique_domains)
    subject = f"{commit_type}({scope}): {verb} {object_label}"
    if len(subject) > 72:
        subject = subject[:69].rstrip() + "..."

    file_word = "file" if len(clean) == 1 else "files"
    action_noun = {"add": "addition", "update": "update", "remove": "removal",
                   "restructure": "restructure", "rename": "rename"}[verb]
    reason = f"preserve scoped {action_noun} in {scope} ({len(clean)} {file_word})"
    verify = "not run by message generator; run focused verification before commit"
    constraint = (f"domain-scope={scope}; files={len(clean)}/{policy.MAX_PATHS}; "
                  f"deletions={deletes}/{policy.MAX_DELETIONS}")
    return policy.format_commit_message(subject, reason, verify, constraint)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--max-mb", type=float, default=2.0)
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    runner = git_ship.Git(str(root))
    try:
        report = collect_and_classify(runner, root, max_mb=args.max_mb)
    except ScopeError as exc:
        report = {"ok": False, "schema": SCHEMA, "reason": exc.reason,
                  "error": exc.detail}
        print(json.dumps(report, ensure_ascii=True, sort_keys=True))
        return 2
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
