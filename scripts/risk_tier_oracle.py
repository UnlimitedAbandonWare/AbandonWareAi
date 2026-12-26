#!/usr/bin/env python3
"""Canonical risk-tier classification and heartbeat-aware lease oracle.

Implements Workstream 3 dynamic risk tiers (LOW / MEDIUM / HIGH) backed by
configs/orchestration-zones.yaml invariants, and unifies lease expiry checks
across devin_pre_edit_guard, vibe_preflight, coop_verify, and agent_work_guard.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

try:
    import lease_lifetime
except ImportError:
    from scripts import lease_lifetime  # type: ignore


LOW = "LOW"
MEDIUM = "MEDIUM"
HIGH = "HIGH"

HASH64_RE = re.compile(r"^[a-fA-F0-9]{64}$")

HIGH_RISK_PREFIXES = (
    "main/java/",
    "main/resources/",
    "src/main/",
    "gradle/",
    "var/meta-display-db/",
    "configs/orchestration-zones.yaml",
    "configs/vibe-open.yaml",
    "scripts/devin_pre_edit_guard.py",
    "scripts/devin_pre_edit_guard.ps1",
    "scripts/agent_work_guard.py",
    "scripts/agent_scope_lease.py",
    "scripts/coop_verify.py",
    "scripts/vibe_preflight.py",
    "scripts/risk_tier_oracle.py",
    "scripts/task_completion_gate.py",
    "scripts/codex_question_classifier.py",
    "docs/primary_surface.md",
    "docs/agents-rules/demo1-three-zone-orchestration.md",
    "docs/agents-rules/demo1-role-devin-api-local-harness-sol61.md",
)

HIGH_RISK_BASENAMES = frozenset({
    "agents.md",
    "gemini.md",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "gradlew",
    "gradlew.bat",
    "start-rag.bat",
    "auth.json",
    "caddyfile",
})

LOW_RISK_PREFIXES = (
    "data/agent-handoff/",
    "data/agent-intents/",
    "docs/kb/",
    "docs/wiki/",
    "docs/grokbot-handoff/",
    "docs/reports/",
    "docs/diagnostics/",
    "docs/agent-archive/",
    "docs/superpowers/",
)

LOW_RISK_EXTS = frozenset({".md", ".txt", ".json", ".jsonl", ".log", ".csv"})

SECRET_PATH_RE = re.compile(
    r"(^|/)(?:\.env(?:\.[^/]+)?|\.secrets(?:/.*)?|auth\.json|[^/]*credentials[^/]*\.json)$",
    re.I,
)
HIGH_CMD_RE = re.compile(
    r"(?i)(?:\bgit\s+(?:push|pull|fetch|merge|rebase|reset|checkout|restore|stash|clean|commit\b)|"
    r"\bStart-RAG\b|\bcaddy(?:\.exe)?\b|\bgradlew(?:\.bat)?\b|--cloud\b|-lightning\b|"
    r"lmsdb|\.env\b|\.secrets\b|auth\.json)"
)
LOW_READONLY_CMD_RE = re.compile(
    r"(?i)^\s*(?:powershell(?:\.exe)?\s+[^\n]*?-command\s+['\"]?)?(?:rg|grep|findstr|"
    r"select-string|get-childitem|dir|ls|get-content|type|cat|head|tail|git\s+(?:status|diff|log|worktree\s+list)|"
    r"python(?:\.exe)?\s+-B\s+(?:-m\s+unittest|scripts/(?:dot_tool_pick|doc_tier_check|agents_md_budget|"
    r"rule_conflict_lint|rule_revision_review|vibe_preflight|codex_question_classifier)\.py))\b"
)


def _strip_leading_dotslash(value: str) -> str:
    while value.startswith("./"):
        value = value[2:]
    return value.rstrip("/")


def norm_rel_posix(root: Path, raw_path: str) -> tuple[str, bool, bool]:
    """Return (rel_posix_lower, inside_root, isolated_worktree)."""
    raw = str(raw_path or "").strip().strip("\"'").replace("\\", "/")
    if not raw:
        return "", True, False
    isolated = "/worktrees/agents/" in raw.lower() or raw.lower().startswith("worktrees/agents/")
    try:
        root_res = root.resolve()
        cand = Path(raw)
        if not cand.is_absolute():
            cand = root_res / raw
        abs_norm = os.path.normpath(str(cand))
        root_norm = os.path.normpath(str(root_res))
        rel = os.path.relpath(abs_norm, root_norm).replace("\\", "/")
        if rel == "..":
            return raw.lower(), False, isolated
        if rel.startswith("../") or re.match(r"^[A-Za-z]:/", rel):
            return raw.lower(), False, isolated
        if rel == ".":
            return "", True, isolated
        return _strip_leading_dotslash(rel.lower()), True, isolated
    except (OSError, ValueError):
        return raw.lower(), False, isolated


def is_secret_path(rel_posix_lower: str) -> bool:
    return bool(SECRET_PATH_RE.search(rel_posix_lower or ""))


def is_high_risk_path(rel_posix_lower: str) -> bool:
    rel = _strip_leading_dotslash(rel_posix_lower or "")
    if not rel:
        return False
    if is_secret_path(rel) or rel == ".git" or rel.startswith(".git/"):
        return True
    base = rel.rsplit("/", 1)[-1]
    if base in HIGH_RISK_BASENAMES or base.startswith("start-rag"):
        return True
    return any(rel == p.rstrip("/") or rel.startswith(p) for p in HIGH_RISK_PREFIXES)


def is_high_risk_scope(scope: list[str] | tuple[str, ...] | None) -> bool:
    for item in scope or ():
        rel = _strip_leading_dotslash(str(item or "").replace("\\", "/").strip().lower())
        if is_high_risk_path(rel):
            return True
    return False


def classify_path_risk(root: Path, raw_path: str) -> dict:
    """Classify a single target path into LOW / MEDIUM / HIGH risk tier."""
    rel, inside_root, isolated = norm_rel_posix(root, raw_path)
    if not inside_root:
        return {
            "path": raw_path,
            "relative": rel,
            "tier": HIGH,
            "reason": "outside-root",
            "fastPath": False,
            "requiresQuiescence": True,
            "requiresIsolation": True,
            "invariant": True,
            "isolatedWorktree": isolated,
        }
    if is_secret_path(rel):
        return {
            "path": raw_path,
            "relative": rel,
            "tier": HIGH,
            "reason": "protected-secret-or-auth",
            "fastPath": False,
            "requiresQuiescence": True,
            "requiresIsolation": True,
            "invariant": True,
            "isolatedWorktree": isolated,
        }
    if is_high_risk_path(rel):
        return {
            "path": raw_path,
            "relative": rel,
            "tier": HIGH,
            "reason": "fixed-core-or-product-runtime",
            "fastPath": False,
            "requiresQuiescence": True,
            "requiresIsolation": True,
            "invariant": True,
            "isolatedWorktree": isolated,
        }
    if any(rel == p.rstrip("/") or rel.startswith(p) for p in LOW_RISK_PREFIXES):
        return {
            "path": raw_path,
            "relative": rel,
            "tier": LOW,
            "reason": "handoff-or-docs-zone",
            "fastPath": True,
            "requiresQuiescence": False,
            "requiresIsolation": False,
            "invariant": False,
            "isolatedWorktree": isolated,
        }
    ext = Path(rel).suffix.lower()
    if ext in LOW_RISK_EXTS and not rel.startswith(("configs/", "scripts/", ".codex/", ".devin/", ".grok/")):
        return {
            "path": raw_path,
            "relative": rel,
            "tier": LOW,
            "reason": "non-config-text-or-doc",
            "fastPath": True,
            "requiresQuiescence": False,
            "requiresIsolation": False,
            "invariant": False,
            "isolatedWorktree": isolated,
        }
    return {
        "path": raw_path,
        "relative": rel,
        "tier": MEDIUM,
        "reason": "tooling-tests-or-config-fluid",
        "fastPath": False,
        "requiresQuiescence": False,
        "requiresIsolation": not isolated,
        "invariant": False,
        "isolatedWorktree": isolated,
    }


def classify_cmd_risk(root: Path, cmd: str, paths: list[str] | None = None) -> dict:
    """Classify a shell command and its candidate file paths into LOW / MEDIUM / HIGH."""
    raw = str(cmd or "").strip()
    path_rows = [classify_path_risk(root, p) for p in (paths or []) if p]
    if any(r["tier"] == HIGH for r in path_rows) or HIGH_CMD_RE.search(raw):
        return {
            "tier": HIGH,
            "reason": "high-risk-command-or-path",
            "fastPath": False,
            "requiresQuiescence": True,
            "paths": path_rows[:8],
        }
    if LOW_READONLY_CMD_RE.search(raw) and not any(r["tier"] == HIGH for r in path_rows):
        return {
            "tier": LOW,
            "reason": "readonly-or-focused-unit-check",
            "fastPath": True,
            "requiresQuiescence": False,
            "paths": path_rows[:8],
        }
    if path_rows and all(r["tier"] == LOW for r in path_rows):
        return {
            "tier": LOW,
            "reason": "low-risk-targets",
            "fastPath": True,
            "requiresQuiescence": False,
            "paths": path_rows[:8],
        }
    if not path_rows:
        if re.search(r"\b(?:remove-item|rmdir|erase|format-volume)\b|(?:^|\s|;|&|\|)(?:del|rm)\b", raw, re.I):
            return {
                "tier": MEDIUM,
                "reason": "destructive-command-unscoped",
                "fastPath": False,
                "requiresQuiescence": False,
                "paths": [],
            }
        return {
            "tier": LOW,
            "reason": "no-protected-targets",
            "fastPath": True,
            "requiresQuiescence": False,
            "paths": [],
        }
    return {
        "tier": MEDIUM,
        "reason": "fluid-scripts-or-tests",
        "fastPath": False,
        "requiresQuiescence": False,
        "paths": path_rows[:8],
    }


def canonical_lease_target(path: str) -> str:
    value = str(path or "").strip().strip("\"'").replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    return value.rstrip("/").lower()


def paths_overlap(left: str, right: str) -> bool:
    if not left or not right:
        return False
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


def lease_targets(locks_dir: Path, doc: dict) -> set[str]:
    targets: set[str] = set()
    for item in doc.get("targetPaths") or []:
        if isinstance(item, str):
            canon = canonical_lease_target(item)
            if canon:
                targets.add(canon)
    digest = doc.get("targetManifestHash")
    if not targets and isinstance(digest, str) and HASH64_RE.fullmatch(digest):
        scope_file = locks_dir.parent / "source-edit-scopes" / f"{digest.lower()}.json"
        if scope_file.is_file():
            try:
                mdoc = json.loads(scope_file.read_text(encoding="utf-8-sig"))
                for item in mdoc.get("targets") or []:
                    if isinstance(item, dict) and isinstance(item.get("path"), str):
                        canon = canonical_lease_target(item["path"])
                        if canon:
                            targets.add(canon)
                for item in mdoc.get("reservePaths") or []:
                    if isinstance(item, str):
                        canon = canonical_lease_target(item)
                        if canon:
                            targets.add(canon)
            except (OSError, ValueError, TypeError):
                pass
    return targets


def lease_state_for_lock(lock_dir: Path, now: datetime | None = None) -> tuple[str, dict | None]:
    """Return ('active'|'expired'|'unreadable', doc) honoring heartbeat extensions."""
    now = now or datetime.now(timezone.utc)
    lease_file = lock_dir / "lease.json"
    if not lease_file.is_file():
        return "unreadable", None
    try:
        lease_bytes = lease_file.read_bytes()
        doc = json.loads(lease_bytes.decode("utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return "unreadable", None
    if not isinstance(doc, dict):
        return "unreadable", None
    locks_dir = lock_dir.parent
    heartbeats_dir = lease_lifetime.heartbeats_dir_for_locks(locks_dir)
    life = lease_lifetime.lifetime(heartbeats_dir, doc, lease_bytes=lease_bytes, now=now)
    eff = life.get("effective")
    if life.get("expires") is None or eff is None:
        return "unreadable", doc
    return ("active" if eff > now else "expired"), doc


def find_foreign_lease_conflict(
    root: Path,
    rel_canon: str,
    own_topic: str = "",
    own_id: str = "",
    now: datetime | None = None,
    verified_owner=None,
) -> str | None:
    """Single canonical lease conflict check using lease_lifetime + target overlap."""
    locks_dir = root / "__patch_drop__" / "source-edit-locks"
    if not locks_dir.is_dir():
        return None
    now = now or datetime.now(timezone.utc)
    own_topic_l = own_topic.strip().lower()
    own_id_l = own_id.strip().lower()
    try:
        lock_dirs = sorted(p for p in locks_dir.iterdir() if p.is_dir() and p.name.lower().endswith(".lock"))
    except OSError:
        return None
    for lock_dir in lock_dirs:
        topic = lock_dir.name[:-5].lower()
        state, doc = lease_state_for_lock(lock_dir, now=now)
        if state != "active" or doc is None:
            continue
        lease_id = str(doc.get("leaseId") or "").strip().lower()
        # Topics are reusable. Only the current generation identifies an owner.
        if own_id_l and lease_id == own_id_l and (not own_topic_l or topic == own_topic_l):
            continue
        for target in lease_targets(locks_dir, doc):
            if paths_overlap(rel_canon, target):
                if verified_owner and verified_owner(lock_dir, doc):
                    break
                return (
                    f"source-edit guard: source-target-overlap on [{rel_canon}] - "
                    "an active foreign source-edit lease covers this target; hold this file, continue unrelated work"
                )
    return None
