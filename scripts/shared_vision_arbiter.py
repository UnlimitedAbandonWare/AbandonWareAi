#!/usr/bin/env python3
"""Shared-vision logical conflict arbiter (advisory; no source-lock authority).

The arbiter reads the derived var/shared-vision state and domain map, classifies
file/symbol/logical/duplicate conflicts, and reports conservative owner-state
reclaim candidates.  Ownership truth stays with the existing lease/coordinator
stores; this module never releases those stores and never treats TTL expiry or
an unknown/remote pid as proof of death.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "awx.shared-vision.arbiter.v1"
SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
DEFAULT_STORE = ROOT / "var" / "shared-vision"
DEFAULT_DOMAIN_CONFIG = ROOT / "configs" / "shared_vision_domains.json"
LOCK_TIMEOUT_SEC = 5
MAX_EXTRACT_FILES = 256
MAX_EXTRACT_BYTES = 1024 * 1024

VERDICTS = (
    "PARALLEL_OK",
    "COORDINATE_NOTIFY",
    "CONDITIONAL_WAIT",
    "REASSIGN_OR_COLLABORATE",
    "BLOCK_DUPLICATE",
    "BLOCK_STALE_BASE",
    "RECLAIM_AND_PROCEED",
)

try:  # keep the central process-owner probe as the single ownership classifier
    import central_exec_coordinator as _central
except ImportError:  # pragma: no cover - namespace-package import style
    try:
        from scripts import central_exec_coordinator as _central  # type: ignore
    except ImportError:
        _central = None

HEX_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|secret|password|credential|bearer|auth[_-]?token|"
    r"(?<![a-z0-9])(?:sk-[a-z0-9]|xox[baprs]-|ghp_[a-z0-9]|github_pat_|glpat-[a-z0-9_-]|"
    r"ya29\.[a-z0-9_.-]|aiza[0-9a-z_-]{10,}|hf_[a-z0-9]{10,}|eyj[a-z0-9_-]{10,}))"
)
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$")
STOP_TOKENS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "only", "into",
    "하는", "하고", "에서", "으로", "하다", "있다", "없다",
})
TERMINAL_STATES = frozenset({
    "released", "done", "abandoned", "closed", "complete", "completed",
    "verified_pass", "failed", "invalidated", "superseded",
    "reclaimed_dead_owner", "reclaimed",
})
AUTHORITY_SOURCES = frozenset({
    "central-coord", "central", "scope-lease", "lease", "coop-writer",
    "coop", "writer", "source-edit-lease",
})
SENSITIVE_PARTS = frozenset({
    ".git", ".env", ".secrets", ".aws", ".codex", "auth.json",
    "credentials", "credential", "secrets", "secret",
})

BUILTIN_DOMAIN_DOC = {
    "schemaVersion": "awx.shared-vision-domains.v1",
    "domains": {
        "rag-chat-core": {
            "pathGlobs": [
                "main/java/com/example/lms/api/ChatApi*.java",
                "main/java/com/example/lms/api/Rag*.java",
                "main/java/com/example/lms/api/actuator/Rag*.java",
                "main/java/com/example/lms/service/ChatService.java",
                "main/java/com/example/lms/service/ChatWorkflow*.java",
                "main/java/com/example/lms/service/Chat*RetrievalStep.java",
                "main/java/com/example/lms/service/chat/**",
                "main/java/com/example/lms/service/rag/**",
                "main/java/com/example/lms/rag/**",
                "main/java/com/example/lms/device/**",
                "main/resources/templates/chat-ui.html",
                "main/resources/static/js/chat.js",
            ],
            "configKeys": [
                "chat.defaults.useRag", "chat.run.*", "rag.hybrid.*",
                "rag.rerank.*", "retrieval.web.required",
                "retrieval.vector.required", "retrieval.kg.required",
            ],
            "impactsEdges": ["rag-prompt-llm", "rag-search-providers"],
        },
        "rag-prompt-llm": {
            "pathGlobs": [
                "main/java/com/example/lms/prompt/**",
                "main/java/com/example/lms/llm/**",
                "main/java/com/example/lms/service/prompt/**",
                "main/java/com/example/lms/service/llm/**",
                "main/java/com/example/lms/service/ChatPrompt*.java",
                "main/java/com/example/lms/service/ChatLlmGenerationStep.java",
                "main/resources/prompts/**",
                "main/resources/configs/models.manifest",
                "main/resources/configs/cloud-models.manifest",
                "main/resources/configs/model-loadouts.yaml",
            ],
            "configKeys": [
                "prompt.context.*", "prompt-pose.*", "llm.*",
                "openai.chat.*", "openai.retry.*",
            ],
            "impactsEdges": ["rag-chat-core"],
        },
        "rag-search-providers": {
            "pathGlobs": [
                "main/java/com/example/lms/search/**",
                "main/java/com/example/lms/service/web/**",
                "main/java/com/example/lms/service/agent/search/**",
                "main/java/com/example/lms/agent/search/**",
                "main/java/com/example/lms/service/NaverSearchService.java",
                "main/resources/configs/api-routing.yaml",
            ],
            "configKeys": [
                "gpt-search.*", "naver.*", "chat.search.*",
                "search.accumulation.*",
            ],
            "impactsEdges": ["rag-chat-core"],
        },
        "rag-spring-config": {
            "pathGlobs": [
                "main/java/com/example/lms/config/**",
                "main/resources/application*.y*ml",
                "main/resources/orchestration-stage-policy.yml",
            ],
            "configKeys": [
                "spring.config.import", "lms.use-rag", "embedding.*",
                "vector.store", "pinecone.*",
            ],
            "impactsEdges": [
                "rag-chat-core", "rag-prompt-llm", "rag-search-providers",
                "gradle-deps",
            ],
        },
        "gradle-deps": {
            "pathGlobs": [
                "build.gradle.kts", "settings.gradle.kts", "app/build.gradle.kts",
                "gradle/**", "**/gradle.lockfile", "gradle.properties", "gradlew*",
            ],
            "configKeys": ["spring-boot.version", "langchain4j.version"],
            "impactsEdges": ["rag-runtime-18180"],
        },
        "rag-runtime-18180": {
            "pathGlobs": [
                "Start-RAG.bat", "ForceRestart-RAG.bat",
                "scripts/start_rag_stack.ps1", "scripts/stop_rag_stack.ps1",
                "scripts/chat_patch_verify_cycle.py", "scripts/port_reload/**",
            ],
            "configKeys": [
                "server.port", "management.server.port", "netty.port",
                "spring.profiles.active",
            ],
            "impactsEdges": [
                "rag-chat-core", "rag-spring-config", "gradle-deps",
                "g2-runtime", "coord-orchestration",
            ],
        },
        "mrbd-display": {
            "pathGlobs": [
                "main/java/com/example/lms/display/meta/**",
                "main/java/com/example/lms/config/MetaDisplayHttpPortConfig.java",
                "main/java/com/example/lms/api/MetaDisplayDb*.java",
                "main/java/com/example/lms/assist/DisplayConversateController.java",
                "main/java/com/example/lms/device/MetaRaybanDisplaySurfaceAdapter.java",
                "main/resources/static/assets/display/**",
                "scripts/mrbd_*", "scripts/meta_display_*",
            ],
            "configKeys": ["meta.display.*", "conversate.*"],
            "impactsEdges": ["rag-chat-core", "rag-runtime-18180"],
        },
        "g2-runtime": {
            "pathGlobs": [
                "main/java/com/example/lms/g2/**",
                "main/java/com/example/lms/display/g2/**",
                "main/java/com/example/lms/api/even/**",
                "main/java/com/example/lms/api/EvenAgentConnectionController.java",
                "main/java/com/example/lms/device/EvenG2SurfaceAdapter.java",
                "main/resources/static/assets/g2-*/**",
                "run/g2-runtime/manage.py", "run/g2-runtime/README.md",
                "scripts/g2/**", "scripts/g2_*",
            ],
            "configKeys": ["awx.g2.*", "g2.display.*", "g2.output.*"],
            "impactsEdges": [
                "rag-chat-core", "rag-runtime-18180", "rag-search-providers",
            ],
        },
        "coord-orchestration": {
            "pathGlobs": [
                "scripts/central_exec_coordinator.py", "scripts/agent_scope_lease.*",
                "scripts/orchestra_*", "scripts/devin_fleet_orchestrate.py",
                "scripts/awx_mcp_*", "configs/agent-roles.yaml",
                "configs/agent-paths.yaml", "configs/orchestration-zones.yaml",
                "main/java/integrations/mcp/**", "src/glmAgentMcp/**",
                "scripts/shared_vision_*",
            ],
            "configKeys": ["executor_primary", "zones.*"],
            "impactsEdges": [],
        },
    },
}


class ArbiterError(ValueError):
    def __init__(self, reason, code=6):
        super().__init__(reason)
        self.code = code


def utc_now():
    return datetime.now(timezone.utc)


def iso_now():
    return utc_now().isoformat()


def redact_text(value, limit=160):
    text = str(value or "").strip()
    if not text:
        return ""
    if SECRET_RE.search(text):
        return "[redacted]"
    return text[:limit]


def canon_path(value):
    text = str(value or "").strip().replace("\\", "/")
    if not text or re.match(r"^[A-Za-z]:", text) or text.startswith("/"):
        return ""
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." or part.lower() == ".git" for part in parts):
        return ""
    return "/".join(parts).lower()


def paths_overlap(left, right):
    left, right = canon_path(left), canon_path(right)
    if not left or not right:
        return False
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


def path_prefix_overlap(left_paths, right_paths):
    exact, prefix = [], []
    for left in left_paths or []:
        for right in right_paths or []:
            if not left or not right:
                continue
            if left == right:
                exact.append(left)
            elif left.startswith(right + "/") or right.startswith(left + "/"):
                prefix.append(left + "|" + right)
    return sorted(set(exact)), sorted(set(prefix))


def _list(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _strings(value):
    return [str(item).strip() for item in _list(value) if str(item or "").strip()]


def _json_loads_bytes(raw):
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            return json.loads(raw.decode(encoding)), None
        except (UnicodeDecodeError, ValueError):
            continue
    return None, "json-corrupt"


def read_json_failsoft(path):
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        return None, "missing"
    except OSError as exc:
        return None, "io:" + exc.__class__.__name__
    return _json_loads_bytes(raw)


def expand_braces(pattern, limit=64):
    start = pattern.find("{")
    if start < 0:
        return [pattern]
    depth, end = 0, -1
    for index in range(start, len(pattern)):
        if pattern[index] == "{":
            depth += 1
        elif pattern[index] == "}":
            depth -= 1
            if depth == 0:
                end = index
                break
    if end < 0:
        return [pattern]
    choices = pattern[start + 1:end].split(",")
    expanded = []
    for choice in choices:
        for suffix in expand_braces(pattern[end + 1:], limit):
            expanded.append(pattern[:start] + choice + suffix)
            if len(expanded) >= limit:
                return expanded
    return expanded


def _glob_regex(pattern):
    out, index = [], 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            out.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("**", index):
            out.append(".*")
            index += 2
        elif pattern[index] == "*":
            out.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            out.append("[^/]")
            index += 1
        else:
            out.append(re.escape(pattern[index]))
            index += 1
    return "^" + "".join(out) + "$"


def glob_match(path, pattern):
    path = canon_path(path)
    pattern = str(pattern or "").strip().replace("\\", "/").lstrip("/").lower()
    if not path or not pattern:
        return False
    for expanded in expand_braces(pattern):
        if re.match(_glob_regex(expanded), path, re.IGNORECASE):
            return True
    return False


def _copy_builtin_domains():
    return json.loads(json.dumps(BUILTIN_DOMAIN_DOC))


def normalize_domain_config(raw):
    source = raw.get("domains") if isinstance(raw, dict) and isinstance(raw.get("domains"), dict) else raw
    if not isinstance(source, dict):
        source = {}
    domains = {}
    for name, body in source.items():
        if not str(name).strip():
            continue
        if isinstance(body, list):
            body = {"pathGlobs": body}
        if not isinstance(body, dict):
            body = {}
        edges = body.get("impactsEdges", body.get("impactEdges", body.get("edges", [])))
        if isinstance(edges, dict):
            edge_names = []
            for key, value in edges.items():
                edge_names.extend(_strings(value) or [str(key)])
        else:
            edge_names = _strings(edges)
        domains[str(name).strip()] = {
            "pathGlobs": _strings(body.get("pathGlobs", body.get("paths", body.get("globs")))),
            "configKeys": _strings(body.get("configKeys", body.get("keys"))),
            "impactsEdges": sorted(set(edge_names)),
        }
    return {"schemaVersion": "awx.shared-vision-domains.v1", "domains": domains}


def load_domain_config_with_errors(path=None):
    config_path = Path(path) if path else DEFAULT_DOMAIN_CONFIG
    raw, error = read_json_failsoft(config_path)
    if isinstance(raw, dict) and raw.get("domains"):
        return normalize_domain_config(raw), []
    builtin = normalize_domain_config(_copy_builtin_domains())
    if error == "missing":
        return builtin, ["domain-config-missing-using-builtins"]
    return builtin, ["domain-config-unusable-using-builtins"]


def load_domain_config(path=None):
    return load_domain_config_with_errors(path)[0]


def domains_for_paths(paths, domain_config):
    domains = (domain_config or {}).get("domains") or {}
    mapping = {}
    for path in sorted(set(paths or [])):
        matched = sorted(name for name, body in domains.items()
                         if any(glob_match(path, pattern) for pattern in body.get("pathGlobs") or []))
        mapping[path] = matched
    return mapping


def _merge_domain_edges(domain_config):
    edges = {}
    for name, body in ((domain_config or {}).get("domains") or {}).items():
        edges[name] = set(body.get("impactsEdges") or [])
    return edges


def _reachable_domains(start, edges, max_depth=2):
    # Logical impact is directioned in the map, but edit coupling is not: a
    # producer and its consumer can invalidate one another in either order.
    adjacent = {}
    for source, targets in edges.items():
        adjacent.setdefault(source, set()).update(targets)
        for target in targets:
            adjacent.setdefault(target, set()).add(source)
    seen, frontier = set(), {start}
    for _ in range(max_depth):
        nxt = set()
        for item in frontier:
            for target in adjacent.get(item, ()):
                if target not in seen and target != start:
                    seen.add(target)
                    nxt.add(target)
        frontier = nxt
    return seen


def domain_relation(left_domains, right_domains, domain_config):
    left, right = set(left_domains or []), set(right_domains or [])
    if not left or not right:
        return "none", []
    shared = sorted(left & right)
    if shared:
        return "same-domain", shared
    edges = _merge_domain_edges(domain_config)
    direct = sorted((a, b) for a in left for b in right
                    if b in edges.get(a, ()) or a in edges.get(b, ()))
    if direct:
        return "direct-impact", sorted({x for pair in direct for x in pair})
    transitive = sorted((a, b) for a in left for b in right
                        if b in _reachable_domains(a, edges, 2) or a in _reachable_domains(b, edges, 2))
    if transitive:
        return "transitive-impact", sorted({x for pair in transitive for x in pair})
    return "none", []


def _dig(row, *names):
    if not isinstance(row, dict):
        return None
    for name in names:
        if name in row:
            return row[name]
    for value in row.values():
        if isinstance(value, dict):
            for name in names:
                if name in value:
                    return value[name]
    return None


def _row_items(value):
    if isinstance(value, dict):
        rows = []
        for key, row in value.items():
            if isinstance(row, dict):
                copied = dict(row)
                copied.setdefault("_key", str(key))
                rows.append(copied)
        return rows
    return [row for row in _list(value) if isinstance(row, dict)]


def normalize_symbols(raw, default_paths=()):
    symbols = []
    defaults = sorted({path for path in (canon_path(path) for path in _list(default_paths)) if path})
    default_path = defaults[0] if len(defaults) == 1 else ""
    for item in _list(raw):
        if isinstance(item, dict):
            path = canon_path(item.get("path") or item.get("file") or "")
            name = str(item.get("name") or item.get("symbol") or "").strip()
            if name and not path:
                path = default_path
            if path and name:
                symbols.append(path + "::" + name)
            elif name:
                symbols.append(name)
            continue
        text = str(item or "").strip().replace("\\", "/")
        if not text:
            continue
        if "::" in text:
            path, name = text.split("::", 1)
            path = canon_path(path)
            name = name.strip()
        else:
            path, name = default_path, text.strip()
        if path and name:
            symbols.append(path + "::" + name)
        elif name:
            symbols.append(name)
    return sorted(set(symbols))


def split_symbol(symbol):
    text = str(symbol or "").replace("\\", "/")
    if "::" not in text:
        return "", text.strip()
    path, name = text.split("::", 1)
    return canon_path(path), name.strip()


def normalize_preimages(raw):
    result = {}
    if not isinstance(raw, dict):
        return result
    for key, value in raw.items():
        path = canon_path(key)
        if not path:
            continue
        if isinstance(value, dict):
            sha = value.get("sha256", value.get("preimageSha256", value.get("hash")))
            existed = value.get("existed", sha is not None)
            result[path] = {"sha256": sha.lower() if isinstance(sha, str) else None,
                            "existed": bool(existed)}
        elif isinstance(value, str) and value:
            result[path] = {"sha256": value.lower(), "existed": True}
        else:
            result[path] = {"sha256": None, "existed": False}
    return result


def normalize_entry(row, source="state", key=None):
    if not isinstance(row, dict):
        return None
    agent = redact_text(_dig(row, "agent", "worker", "requester", "ownerAgent") or key or "unknown", 80) or "unknown"
    task_obj = row.get("task") if isinstance(row.get("task"), dict) else {}
    task_id_raw = _dig(row, "taskId", "task_id", "goalId", "goal_id") or _dig(task_obj, "taskId", "task_id", "goalId", "goal_id")
    task_id = redact_text(task_id_raw or "", 120)
    entry_id = redact_text(_dig(row, "id", "entryId", "sessionId", "session_id", "intentId", "leaseId", "editBatchId", "claimId") or task_id or key or "unknown", 120)
    paths = []
    for value in (
        _dig(row, "paths", "editingFiles", "files", "targetPaths", "targets", "plannedScope", "files_write", "scope"),
        _dig(row, "changedPaths"),
    ):
        for item in _list(value):
            if isinstance(item, dict):
                item = item.get("path") or item.get("file") or ""
            path = canon_path(item)
            if path:
                paths.append(path)
    symbols = normalize_symbols(_dig(row, "symbols", "editingSymbols"), paths)
    for symbol in symbols:
        path, _name = split_symbol(symbol)
        if path:
            paths.append(path)
    domains = sorted(set(_strings(_dig(row, "domains", "logicalDomains"))))
    imports = sorted(set(x.lower() for x in _strings(_dig(row, "imports", "dependencies"))))
    config_keys = sorted(set(_strings(_dig(row, "configKeys", "config keys"))))
    flags = _dig(row, "buildTestRestartFlags", "flags") or {}
    if not isinstance(flags, dict):
        flags = {}
    resources = sorted(set(_strings(_dig(row, "resources", "surfaces"))))
    needs_restart = bool(
        _dig(row, "needsRestart", "needs_restart") or flags.get("restart")
        or flags.get("needsRestart") or "restart" in resources
        or "port-authority" in resources
    )
    ownership = _dig(row, "ownership", "owner") or {}
    if not isinstance(ownership, dict):
        ownership = {}
    pid = _dig(row, "pid", "ownerPid", "ownerProcessId")
    if pid is None:
        pid = ownership.get("pid", ownership.get("ownerPid", ownership.get("ownerProcessId")))
    pid_start = _dig(row, "pidStart", "pid_start")
    if pid_start is None:
        pid_start = ownership.get("pidStart", ownership.get("pid_start"))
    host_hash = _dig(row, "hostHash", "ownerHostHash")
    if host_hash is None:
        host_hash = ownership.get("hostHash", ownership.get("ownerHostHash"))
    status = str(_dig(row, "state", "status", "lifecycle") or "active").strip() or "active"
    base_obj = row.get("base") if isinstance(row.get("base"), dict) else {}
    base_commit_raw = (_dig(row, "baseCommit", "base_commit")
                       or _dig(base_obj, "commit", "baseCommit", "base_commit"))
    entry = {
        "id": entry_id or "unknown",
        "agent": agent,
        "taskId": task_id,
        "goal": redact_text(_dig(row, "goal", "purpose", "brief", "description") or "", 240),
        "paths": sorted(set(paths)),
        "symbols": symbols,
        "domains": domains,
        "imports": imports,
        "configKeys": config_keys,
        "baseCommit": str(base_commit_raw or "") or None,
        "needsRestart": needs_restart,
        "ports": sorted({int(p) for p in _list(_dig(row, "ports")) if str(p).isdigit()}),
        "resources": resources,
        "state": status,
        "pid": pid if isinstance(pid, int) or str(pid or "").isdigit() else None,
        "pidStart": pid_start,
        "hostHash": host_hash,
        "preimages": normalize_preimages(_dig(row, "preimages", "preimageHashes", "scopePreimages")),
        "updatedAt": _dig(row, "updatedAtUtc", "updatedAt", "heartbeatAtUtc", "lastActivityUtc", "acquiredAt"),
        "source": str(source or "state"),
    }
    if entry["pid"] is not None:
        entry["pid"] = int(entry["pid"])
    return entry


def _collect_entries(node, source="state", depth=0, rows=None):
    if rows is None:
        rows = []
    if depth > 4 or not isinstance(node, dict):
        return rows
    direct = (
        ("agents", "hub-agent"), ("sessions", "session"), ("goals", "goal"),
        ("tasks", "task"), ("claims", "central-coord"), ("writers", "coop-writer"),
    )
    for key, row_source in direct:
        if key in node:
            for row in _row_items(node.get(key)):
                entry = normalize_entry(row, row_source, row.get("_key"))
                if entry:
                    rows.append(entry)
    for key, row_source in (("central", "central-coord"), ("centralCoord", "central-coord"),
                            ("central-coord", "central-coord")):
        child = node.get(key)
        if isinstance(child, dict):
            for row in _row_items(child.get("claims")):
                entry = normalize_entry(row, row_source, row.get("_key"))
                if entry:
                    rows.append(entry)
    for key in ("coop", "coopVerify", "coop_verify", "coop-verify"):
        child = node.get(key)
        if isinstance(child, dict):
            for row in _row_items(child.get("writers")):
                entry = normalize_entry(row, "coop-writer", row.get("_key"))
                if entry:
                    rows.append(entry)
    intents = node.get("intents")
    if isinstance(intents, dict) and isinstance(intents.get("intents"), list):
        intent_rows = intents.get("intents")
    else:
        intent_rows = intents
    for row in _row_items(intent_rows):
        entry = normalize_entry(row, "change-plane", row.get("_key"))
        if entry:
            rows.append(entry)
    for container_key in ("stores", "sources", "projections", "coordination"):
        container = node.get(container_key)
        if isinstance(container, dict):
            for name, child in container.items():
                if isinstance(child, dict):
                    _collect_entries(child, str(name), depth + 1, rows)
    return rows


def _merge_entries(entries):
    merged = {}
    order = []
    for entry in entries:
        key = ((entry.get("agent") or "unknown").lower(),
               (entry.get("taskId") or entry.get("id") or "unknown").lower())
        if key not in merged:
            merged[key] = dict(entry)
            order.append(key)
            continue
        base = merged[key]
        for field in ("paths", "symbols", "domains", "imports", "configKeys", "resources", "ports"):
            base[field] = sorted(set(base.get(field) or []) | set(entry.get(field) or []))
        base["preimages"].update(entry.get("preimages") or {})
        for field in ("goal", "baseCommit", "pid", "pidStart", "hostHash", "updatedAt"):
            if base.get(field) in (None, "") and entry.get(field) not in (None, ""):
                base[field] = entry.get(field)
        if entry.get("needsRestart"):
            base["needsRestart"] = True
        if entry.get("source") not in str(base.get("source", "")).split("+"):
            base["source"] = str(base.get("source", "")) + "+" + str(entry.get("source", ""))
    return [merged[key] for key in order]


def _reclaim_keys(snapshot):
    ids, tasks = set(), set()
    for row in _row_items((snapshot or {}).get("reclaims")):
        if row.get("id"):
            ids.add(str(row.get("id")))
        if row.get("agent") and row.get("taskId"):
            tasks.add((str(row.get("agent")), str(row.get("taskId"))))
    return ids, tasks


def iter_state_entries(snapshot, include_terminal=False):
    entries = _merge_entries(_collect_entries(snapshot or {}))
    reclaimed_ids, reclaimed_tasks = _reclaim_keys(snapshot or {})
    result = []
    for entry in entries:
        if entry["id"] in reclaimed_ids or (entry["agent"], entry["taskId"]) in reclaimed_tasks:
            continue
        if not include_terminal and entry.get("state", "").lower() in TERMINAL_STATES:
            continue
        result.append(entry)
    return result


def resolve_store(store):
    path = Path(store or DEFAULT_STORE)
    if path.suffix.lower() == ".json":
        return path.parent, path
    return path, path / "state.json"


def load_snapshot(store=None):
    store_dir, state_path = resolve_store(store)
    raw, error = read_json_failsoft(state_path)
    if isinstance(raw, dict):
        snapshot = raw
        errors = []
    else:
        snapshot = {}
        errors = [] if error == "missing" else ["state-" + error]
    snapshot.setdefault("schemaVersion", "awx.shared-vision.state.v1")
    snapshot["_meta"] = {"storeDir": str(store_dir), "statePath": str(state_path), "loadErrors": errors}
    return snapshot


def snapshot_meta(snapshot):
    return (snapshot or {}).get("_meta") if isinstance((snapshot or {}).get("_meta"), dict) else {}


@contextmanager
def state_mutex(store_dir, write=False):
    store_dir = Path(store_dir)
    lock_path = store_dir / "state.lock"
    handle = None
    locked = False
    if write:
        store_dir.mkdir(parents=True, exist_ok=True)
        handle = lock_path.open("a+b")
    else:
        try:
            handle = lock_path.open("rb")
        except FileNotFoundError:
            yield
            return
    try:
        if write:
            handle.seek(0, os.SEEK_END)
            if handle.tell() < 1:
                handle.write(b"\0")
                handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            deadline = time.monotonic() + LOCK_TIMEOUT_SEC
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise ArbiterError("shared-vision-state-lock-busy", 3)
                    time.sleep(0.02)
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except BlockingIOError:
                raise ArbiterError("shared-vision-state-lock-busy", 3) from None
        yield
    finally:
        if locked:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        if handle is not None:
            handle.close()


def save_snapshot_atomic(state_path, snapshot):
    clean = dict(snapshot)
    clean.pop("_meta", None)
    state_path = Path(state_path)
    tmp = state_path.with_name(state_path.name + ".tmp." + str(os.getpid()))
    tmp.write_text(json.dumps(clean, ensure_ascii=True, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, state_path)


def owner_probe(entry):
    if _central is None:
        return {"bound": bool(entry.get("pid")), "state": "unknown", "live": False,
                "dead": False, "reused": False, "probeError": "central-probe-unavailable"}
    probe_row = {
        "pid": entry.get("pid"), "pidStart": entry.get("pidStart"),
        "hostHash": entry.get("hostHash"), "ownerHostHash": entry.get("hostHash"),
    }
    try:
        result = dict(_central._owner_probe(probe_row))
    except (TypeError, ValueError, AttributeError) as exc:
        result = {"bound": bool(entry.get("pid")), "state": "unknown", "live": False,
                  "dead": False, "reused": False, "probeError": exc.__class__.__name__}
    if result.get("state") == "unbound" and entry.get("pid"):
        result["state"] = "unknown"
    return result


def _tokens(text):
    words = re.findall(r"[0-9A-Za-z가-힣_]{2,}", str(text or "").lower())
    return {word for word in words if word not in STOP_TOKENS}


def jaccard(left, right):
    if not left or not right:
        return 0.0
    return len(left & right) / float(len(left | right))


def goal_similarity(left, right):
    return jaccard(_tokens(left), _tokens(right))


def _symbols_by_file(symbols):
    by_file, bare = {}, set()
    for symbol in symbols or []:
        path, name = split_symbol(symbol)
        if not name:
            continue
        if path:
            by_file.setdefault(path, set()).add(name)
        else:
            bare.add(name)
    return by_file, bare


def _module_names_for_path(path):
    path = canon_path(path)
    if not path:
        return set()
    parts = path.split("/")
    names = set()
    if path.endswith(".py"):
        stem = parts[-1][:-3]
        names.add(stem)
        if len(parts) > 1:
            names.add(".".join([part for part in parts[:-1] if part not in ("scripts", "src")] + [stem]))
            names.add(".".join(parts[:-1] + [stem]))
    elif path.endswith(".java") and "main" in parts and "java" in parts:
        index = parts.index("java")
        if index + 1 < len(parts):
            names.add(".".join(parts[index + 1:])[:-5])
    elif path.endswith((".js", ".mjs", ".cjs", ".ts")):
        stem = parts[-1].rsplit(".", 1)[0]
        names.add(stem)
        names.add("./" + stem)
    return {name.lower() for name in names if name}


def _direct_import_collision(left, right):
    left_modules = set().union(*(_module_names_for_path(path) for path in left.get("paths") or [])) if left.get("paths") else set()
    right_modules = set().union(*(_module_names_for_path(path) for path in right.get("paths") or [])) if right.get("paths") else set()
    left_imports = {str(x).lower().rstrip(".*") for x in left.get("imports") or []}
    right_imports = {str(x).lower().rstrip(".*") for x in right.get("imports") or []}
    hits = []
    for module in sorted(left_modules):
        if any(module == imp or imp.startswith(module + ".") for imp in right_imports):
            hits.append("right-imports:" + module)
    for module in sorted(right_modules):
        if any(module == imp or imp.startswith(module + ".") for imp in left_imports):
            hits.append("left-imports:" + module)
    return sorted(set(hits))


def analyze_pair(proposal, entry, domain_config):
    exact, prefix = path_prefix_overlap(proposal.get("paths") or [], entry.get("paths") or [])
    prop_symbols, prop_bare = _symbols_by_file(proposal.get("symbols") or [])
    entry_symbols, entry_bare = _symbols_by_file(entry.get("symbols") or [])
    same_symbols, disjoint_files, unknown_files = [], [], []
    for path in exact:
        left_names = set(prop_symbols.get(path, ()))
        right_names = set(entry_symbols.get(path, ()))
        shared = sorted((left_names & right_names) | (prop_bare & entry_bare))
        if shared:
            same_symbols.extend(path + "::" + name for name in shared)
        elif left_names and right_names:
            disjoint_files.append(path)
        else:
            unknown_files.append(path)
    if not exact and prop_bare & entry_bare and prefix:
        same_symbols.extend("<bare>::" + name for name in sorted(prop_bare & entry_bare))

    proposal_domains = set(proposal.get("domains") or [])
    entry_domains = set(entry.get("domains") or [])
    if not proposal_domains or not entry_domains:
        inferred = domains_for_paths(sorted(set((proposal.get("paths") or []) + (entry.get("paths") or []))), domain_config)
        if not proposal_domains:
            proposal_domains = set().union(*(inferred.get(path, []) for path in proposal.get("paths") or [])) if proposal.get("paths") else set()
        if not entry_domains:
            entry_domains = set().union(*(inferred.get(path, []) for path in entry.get("paths") or [])) if entry.get("paths") else set()
    relation, relation_domains = domain_relation(proposal_domains, entry_domains, domain_config)
    import_hits = _direct_import_collision(proposal, entry)
    shared_config_keys = sorted(set(proposal.get("configKeys") or []) & set(entry.get("configKeys") or []))
    similarity = goal_similarity(proposal.get("goal"), entry.get("goal"))
    shared_context = bool(exact or prefix or (set(proposal_domains) & set(entry_domains)))
    duplicate = similarity >= 0.55 and shared_context
    ports_shared = sorted(set(proposal.get("ports") or []) & set(entry.get("ports") or []))
    restart_collision = bool(proposal.get("needsRestart") and entry.get("needsRestart")) or bool(
        ports_shared and (proposal.get("needsRestart") or entry.get("needsRestart"))
    )
    owner = owner_probe(entry)
    authoritative = bool(set(str(entry.get("source") or "").split("+")) & AUTHORITY_SOURCES)

    config_like = any(
        path.endswith((".yml", ".yaml", ".properties")) or "/configs/" in path
        or path.rsplit("/", 1)[-1].startswith("application")
        for path in (proposal.get("paths") or []) + (entry.get("paths") or [])
    )
    conflict_types, notice_types = [], []
    if same_symbols:
        conflict_types.append("same-symbol")
    if unknown_files or prefix:
        conflict_types.append("file-overlap")
    if (relation == "direct-impact" or import_hits or shared_config_keys
            or (relation == "same-domain" and config_like and not exact)):
        conflict_types.append("logical-collision")
    elif relation in ("same-domain", "transitive-impact") and not exact:
        notice_types.append(relation)
    if duplicate:
        conflict_types.append("duplicate-goal")
    if restart_collision:
        conflict_types.append("restart-overlap")
    if disjoint_files:
        notice_types.append("parallel-functions")
        if authoritative:
            notice_types.append("file-claim-authority")

    row = {
        "with": entry.get("id"), "agent": entry.get("agent"), "taskId": entry.get("taskId"),
        "store": entry.get("source"), "exactPaths": exact, "prefixOverlaps": prefix,
        "sameSymbols": sorted(set(same_symbols)), "disjointSymbolFiles": disjoint_files,
        "unknownSymbolFiles": unknown_files,
        "proposalDomains": sorted(proposal_domains), "entryDomains": sorted(entry_domains),
        "domainRelation": relation, "relationDomains": relation_domains,
        "importCollision": import_hits, "sharedConfigKeys": shared_config_keys,
        "goalSimilarity": round(similarity, 4), "ports": ports_shared,
        "ownerState": owner.get("state"), "ownerLive": bool(owner.get("live")),
        "ownerDead": bool(owner.get("dead")), "ownerReused": bool(owner.get("reused")),
        "ownerBound": bool(owner.get("bound")), "authoritativeOwnerRecord": authoritative,
        "conflictTypes": sorted(set(conflict_types)), "noticeTypes": sorted(set(notice_types)),
    }
    return row


def _is_self(proposal, entry):
    p_task = str(proposal.get("taskId") or "").lower()
    e_task = str(entry.get("taskId") or "").lower()
    p_agent = str(proposal.get("agent") or "").lower()
    e_agent = str(entry.get("agent") or "").lower()
    if p_task and e_task and p_task == e_task:
        return True
    return bool(p_agent and e_agent and p_agent == e_agent and (not p_task or not e_task))


def choose_verdict(evaluations):
    conflict_rows = [row for row in evaluations if row.get("conflictTypes")]
    protected = [row for row in conflict_rows if not (row.get("ownerDead") or row.get("ownerReused"))]
    reclaimable = [row for row in conflict_rows if row.get("ownerDead") or row.get("ownerReused")]
    if protected:
        types = set().union(*(row["conflictTypes"] for row in protected))
        if "duplicate-goal" in types:
            return "BLOCK_DUPLICATE"
        if types & {"same-symbol", "file-overlap", "restart-overlap"}:
            return "CONDITIONAL_WAIT"
        if "logical-collision" in types:
            return "REASSIGN_OR_COLLABORATE"
        return "COORDINATE_NOTIFY"
    if reclaimable:
        return "RECLAIM_AND_PROCEED"
    notices = set().union(*(row.get("noticeTypes") or [] for row in evaluations)) if evaluations else set()
    if "file-claim-authority" in notices or notices & {"same-domain", "transitive-impact"}:
        return "COORDINATE_NOTIFY"
    return "PARALLEL_OK"


def decide_action(snapshot, proposal, domains=None, head=None, domain_config=None, **_kwargs):
    config = normalize_domain_config(domains) if domains and isinstance(domains, dict) and domains.get("domains") else domain_config
    if config is None:
        config = load_domain_config()
    elif isinstance(config, dict) and "domains" not in config:
        config = normalize_domain_config(config)
    normalized_proposal = normalize_entry({
        "agent": (proposal or {}).get("agent"),
        "taskId": (proposal or {}).get("taskId") or (proposal or {}).get("task_id"),
        "goal": (proposal or {}).get("goal"),
        "paths": (proposal or {}).get("paths") or (proposal or {}).get("path") or [],
        "symbols": (proposal or {}).get("symbols") or (proposal or {}).get("symbol") or [],
        "domains": (proposal or {}).get("domains") or [],
        "imports": (proposal or {}).get("imports") or [],
        "configKeys": (proposal or {}).get("configKeys") or [],
        "baseCommit": (proposal or {}).get("baseCommit") or (proposal or {}).get("base_commit"),
        "needsRestart": bool((proposal or {}).get("needsRestart") or (proposal or {}).get("needs_restart")),
        "ports": (proposal or {}).get("ports") or [],
        "state": "active",
    }, "proposal")
    entries = iter_state_entries(snapshot or {})
    evaluations = [analyze_pair(normalized_proposal, entry, config)
                   for entry in entries if not _is_self(normalized_proposal, entry)]
    meta = snapshot_meta(snapshot)
    observed_head = head or (snapshot_head(snapshot) if isinstance(snapshot, dict) else None)
    verdict = choose_verdict(evaluations)
    inferred = domains_for_paths(normalized_proposal.get("paths") or [], config)
    if not normalized_proposal.get("domains"):
        normalized_proposal["domains"] = sorted(set().union(*(inferred.get(path, []) for path in inferred)) if inferred else set())
    conflicts = [row for row in evaluations if row.get("conflictTypes")]
    prop_base = str(normalized_proposal.get("baseCommit") or "").strip().lower()
    head_str = str(observed_head or "").strip().lower()
    if prop_base and head_str and not (head_str.startswith(prop_base) or prop_base.startswith(head_str)):
        verdict = "BLOCK_STALE_BASE"
        conflicts.append({
            "with": "repository-head", "agent": None, "taskId": normalized_proposal.get("taskId"),
            "store": "git", "exactPaths": [], "prefixOverlaps": [], "sameSymbols": [],
            "disjointSymbolFiles": [], "unknownSymbolFiles": [],
            "proposalDomains": normalized_proposal.get("domains") or [],
            "entryDomains": [], "domainRelation": "none", "relationDomains": [],
            "importCollision": [], "sharedConfigKeys": [], "goalSimilarity": 0.0,
            "ports": [], "ownerState": "head", "ownerLive": False, "ownerDead": False,
            "ownerReused": False, "ownerBound": False, "authoritativeOwnerRecord": False,
            "conflictTypes": ["stale-base"], "noticeTypes": [],
            "baseCommit": prop_base, "head": head_str,
        })
    notifications = [row for row in evaluations if not row.get("conflictTypes") and row.get("noticeTypes")]
    return {
        "schemaVersion": SCHEMA,
        "generatedAtUtc": iso_now(),
        "verdict": verdict,
        "action": verdict,
        "ok": verdict in ("PARALLEL_OK", "COORDINATE_NOTIFY", "RECLAIM_AND_PROCEED"),
        "proposal": {
            "agent": normalized_proposal.get("agent"), "taskId": normalized_proposal.get("taskId"),
            "paths": normalized_proposal.get("paths"), "symbols": normalized_proposal.get("symbols"),
            "domains": normalized_proposal.get("domains"), "baseCommit": normalized_proposal.get("baseCommit"),
            "needsRestart": normalized_proposal.get("needsRestart"),
        },
        "head": observed_head,
        "participantsEvaluated": len(evaluations),
        "conflicts": conflicts,
        "notifications": notifications,
        "loadErrors": list(meta.get("loadErrors") or []),
        "authority": "advisory-only; existing lease/coordinator stores remain authoritative",
    }


def _sensitive_path(path):
    parts = {part.lower() for part in Path(str(path)).parts}
    if parts & SENSITIVE_PARTS:
        return True
    return any(part.startswith(".env") for part in parts)


def _safe_source_file(root, rel):
    rel = canon_path(rel)
    if not rel or _sensitive_path(rel):
        return None
    candidate = (Path(root) / rel.replace("/", os.sep)).resolve()
    try:
        candidate.relative_to(Path(root).resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def _python_symbols_and_imports(text):
    tree = ast.parse(text)
    symbols, imports = [], []

    def visit_body(body, prefix=""):
        for node in body:
            if isinstance(node, ast.ClassDef):
                symbols.append(prefix + node.name)
                visit_body(node.body, prefix + node.name + ".")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                symbols.append(prefix + node.name)
                visit_body(node.body, prefix + node.name + ".")
            elif isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.append(node.module)

    visit_body(tree.body)
    return sorted(set(symbols)), sorted(set(imports))


def _java_symbols_and_imports(text):
    symbols = re.findall(r"(?m)^\s*(?:public\s+|protected\s+|private\s+|abstract\s+|final\s+|sealed\s+|non-sealed\s+|static\s+)*(?:class|interface|enum|record)\s+([A-Za-z_$][\w$]*)", text)
    methods = re.findall(
        r"(?m)^\s*(?:public|protected|private|static|final|synchronized|abstract|native|\s)+[\w$<>\[\],.?]+\s+([A-Za-z_$][\w$]*)\s*\([^;{}]*\)\s*(?:throws\s+[\w.,\s]+)?\{",
        text,
    )
    controls = {"if", "for", "while", "switch", "catch", "return", "new", "do"}
    methods = [name for name in methods if name not in controls]
    imports = re.findall(r"(?m)^\s*import\s+(?:static\s+)?([\w.]+)(?:\.\*)?\s*;", text)
    return sorted(set(symbols + methods)), sorted(set(imports))


def _js_symbols_and_imports(text):
    symbols = re.findall(r"(?m)^\s*(?:export\s+)?(?:async\s+)?function\s*([A-Za-z_$][\w$]*)", text)
    symbols += re.findall(r"(?m)^\s*(?:export\s+)?class\s+([A-Za-z_$][\w$]*)", text)
    symbols += re.findall(r"(?m)^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>", text)
    imports = re.findall(r"(?m)^\s*import(?:\s+[^;]+?\s+from)?\s+['\"]([^'\"]+)['\"]", text)
    imports += re.findall(r"require\(\s*['\"]([^'\"]+)['\"]\s*\)", text)
    return sorted(set(symbols)), sorted(set(imports))


def _config_symbols_and_imports(text):
    symbols = re.findall(r"(?m)^([A-Za-z0-9_.-]+)\s*[:=]\s*[^#]*$", text)
    return sorted(set(symbols)), []


def extract_symbols_and_imports(root, paths):
    root = Path(root or ROOT).resolve()
    files, errors, all_symbols, imports_by = {}, {}, set(), {}
    seen = set()
    candidates = []
    for raw in _list(paths):
        rel = canon_path(raw)
        if not rel or _sensitive_path(rel):
            if rel:
                errors[str(raw)] = "sensitive-or-invalid-path"
            continue
        base = (root / rel.replace("/", os.sep)).resolve()
        try:
            base.relative_to(root)
        except ValueError:
            errors[rel] = "outside-root"
            continue
        if base.is_dir():
            for child in sorted(base.rglob("*")):
                if len(candidates) >= MAX_EXTRACT_FILES:
                    errors[rel] = "extract-file-cap"
                    break
                if child.is_file() and child.suffix.lower() in (".py", ".java", ".js", ".mjs", ".cjs", ".ts", ".yml", ".yaml", ".properties"):
                    candidates.append(child)
        elif base.is_file():
            candidates.append(base)
        else:
            errors[rel] = "missing"
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        try:
            rel = path.relative_to(root).as_posix().lower()
        except ValueError:
            continue
        try:
            if path.stat().st_size > MAX_EXTRACT_BYTES:
                raise ArbiterError("extract-file-too-large")
            text = path.read_text(encoding="utf-8", errors="replace")
            suffix = path.suffix.lower()
            if suffix == ".py":
                names, imports = _python_symbols_and_imports(text)
            elif suffix == ".java":
                names, imports = _java_symbols_and_imports(text)
            elif suffix in (".js", ".mjs", ".cjs", ".ts"):
                names, imports = _js_symbols_and_imports(text)
            elif suffix in (".yml", ".yaml", ".properties"):
                names, imports = _config_symbols_and_imports(text)
            else:
                names, imports = [], []
            refs = sorted(rel + "::" + name for name in names)
            files[rel] = {"symbols": sorted(set(names)), "symbolRefs": refs,
                          "imports": sorted(set(imports))}
            all_symbols.update(refs)
            imports_by[rel] = sorted(set(imports))
        except (OSError, UnicodeError, SyntaxError, ValueError, ArbiterError) as exc:
            errors[rel] = exc.__class__.__name__
    return {
        "schemaVersion": "awx.shared-vision.extract.v1",
        "files": files,
        "symbols": sorted(all_symbols),
        "imports": imports_by,
        "errors": errors,
        "fileCount": len(files),
    }


def read_git_head(root=None):
    root = Path(root or ROOT)
    git = root / ".git"
    try:
        if git.is_file():
            text = git.read_text(encoding="utf-8", errors="replace").strip()
            if text.startswith("gitdir:"):
                git = Path(text.split(":", 1)[1].strip())
                if not git.is_absolute():
                    git = (root / git).resolve()
        head = (git / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
    except (OSError, ValueError):
        return None
    if re.fullmatch(r"[0-9a-fA-F]{40,64}", head):
        return head.lower()
    if head.startswith("ref:"):
        ref = head.split(":", 1)[1].strip()
        try:
            value = (git / ref).read_text(encoding="utf-8", errors="replace").strip().split()[0]
            if re.fullmatch(r"[0-9a-fA-F]{40,64}", value):
                return value.lower()
        except (OSError, IndexError):
            pass
        try:
            for line in (git / "packed-refs").read_text(encoding="utf-8", errors="replace").splitlines():
                if line.endswith(" " + ref) and re.fullmatch(r"[0-9a-fA-F]{40,64}", line.split(" ", 1)[0]):
                    return line.split(" ", 1)[0].lower()
        except OSError:
            pass
    return None


def snapshot_head(snapshot, root=None):
    if isinstance(snapshot, dict):
        for key in ("head", "gitHead", "baseHead"):
            value = snapshot.get(key)
            if isinstance(value, str) and value:
                return value.lower()
        git = snapshot.get("git")
        if isinstance(git, dict):
            for key in ("head", "commit", "commitId"):
                value = git.get(key)
                if isinstance(value, str) and value:
                    return value.lower()
    return read_git_head(root)


def sha256_file(root, rel):
    path = _safe_source_file(root, rel)
    if path is None:
        return {"exists": False, "sha256": None}
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except OSError:
        return {"exists": False, "sha256": None}
    return {"exists": True, "sha256": digest.hexdigest()}


def pre_integration_check(snapshot, task_id, base_commit=None, root=None, head=None):
    root = Path(root or ROOT)
    entries = [entry for entry in iter_state_entries(snapshot or {}, include_terminal=True)
               if str(entry.get("taskId") or "").lower() == str(task_id or "").lower()]
    reasons, drift = [], []
    if not entries:
        reasons.append("integration-task-unproven")
    observed_base = base_commit or next((entry.get("baseCommit") for entry in entries if entry.get("baseCommit")), None)
    entry_bases = sorted({entry.get("baseCommit") for entry in entries if entry.get("baseCommit")})
    if base_commit and entry_bases and base_commit.lower() not in {x.lower() for x in entry_bases}:
        reasons.append("base-differs-from-registered-base")
    observed_head = (head or snapshot_head(snapshot or {}, root) or "").lower() or None
    if not observed_head:
        reasons.append("head-unproven")
    if not observed_base:
        reasons.append("base-commit-unproven")
    elif observed_head and str(observed_base).lower() != observed_head:
        reasons.append("base-commit-stale")
    preimages = {}
    paths = set()
    for entry in entries:
        preimages.update(entry.get("preimages") or {})
        paths.update(entry.get("paths") or [])
    if not preimages:
        reasons.append("preimage-unproven")
    else:
        for path in sorted(preimages):
            before = preimages[path]
            after = sha256_file(root, path)
            before_sha = before.get("sha256")
            before_exists = bool(before.get("existed"))
            if before_sha != after["sha256"] or before_exists != after["exists"]:
                drift.append({
                    "path": path, "beforeSha256": before_sha, "afterSha256": after["sha256"],
                    "beforeExisted": before_exists, "afterExists": after["exists"],
                })
        if drift:
            reasons.append("preimage-sha256-drift")
    verdict = "BLOCK_STALE_BASE" if reasons else "PARALLEL_OK"
    return {
        "schemaVersion": SCHEMA,
        "generatedAtUtc": iso_now(),
        "verdict": verdict,
        "action": verdict,
        "integrationReady": not reasons,
        "taskId": redact_text(task_id, 120),
        "baseCommit": observed_base,
        "head": observed_head,
        "entryBaseCommits": entry_bases,
        "reasons": sorted(set(reasons)),
        "preimageDrift": drift,
        "preimagesChecked": len(preimages),
        "pathsRegistered": sorted(paths),
        "authority": "advisory pre-integration gate; no integration or git write performed",
    }


def _owner_scan(entries):
    rows = []
    for entry in entries:
        probe = owner_probe(entry)
        rows.append({
            "id": entry.get("id"), "agent": entry.get("agent"), "taskId": entry.get("taskId"),
            "paths": entry.get("paths"), "source": entry.get("source"),
            "ownerState": probe.get("state"), "live": bool(probe.get("live")),
            "dead": bool(probe.get("dead")), "reused": bool(probe.get("reused")),
            "bound": bool(probe.get("bound")),
        })
    return rows


def reclaim_dead(snapshot, apply=False, store_dir=None, state_path=None):
    entries = iter_state_entries(snapshot or {})
    rows = _owner_scan(entries)
    candidates = [row for row in rows if row["dead"] or row["reused"]]
    protected = [row for row in rows if not (row["dead"] or row["reused"])]
    applied = 0
    apply_error = None
    if apply and candidates and state_path and Path(state_path).is_file():
        try:
            with state_mutex(store_dir, write=True):
                current, error = read_json_failsoft(state_path)
                if not isinstance(current, dict):
                    raise ArbiterError("state-corrupt-or-missing")
                current_entries = iter_state_entries(current)
                current_candidates = [row for row in _owner_scan(current_entries) if row["dead"] or row["reused"]]
                reclaims = current.setdefault("reclaims", [])
                existing = {(str(row.get("id")), str(row.get("agent")), str(row.get("taskId"))) for row in _row_items(reclaims)}
                now = iso_now()
                for row in current_candidates:
                    key = (str(row["id"]), str(row["agent"]), str(row["taskId"]))
                    if key in existing:
                        continue
                    reclaims.append({
                        "id": row["id"], "agent": row["agent"], "taskId": row["taskId"],
                        "ownerState": row["ownerState"], "reclaimedAtUtc": now,
                        "reclaimedBy": "shared_vision_arbiter",
                        "note": "derived-state reclaim marker only; foreign lock stores unchanged",
                    })
                    existing.add(key)
                    applied += 1
                if applied:
                    save_snapshot_atomic(state_path, current)
        except (OSError, ArbiterError) as exc:
            apply_error = getattr(exc, "args", [exc.__class__.__name__])[0]
    return {
        "schemaVersion": SCHEMA,
        "generatedAtUtc": iso_now(),
        "verdict": "RECLAIM_AND_PROCEED" if candidates else "PARALLEL_OK",
        "candidates": candidates,
        "candidateCount": len(candidates),
        "protected": protected,
        "protectedCount": len(protected),
        "applyRequested": bool(apply),
        "appliedCount": applied,
        "applyError": apply_error,
        "authority": "derived-state markers only; central/lease ownership stores unchanged",
    }


def build_parser():
    parser = argparse.ArgumentParser(prog="shared_vision_arbiter.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)

    def common(p):
        p.add_argument("--store", default=str(DEFAULT_STORE), help="shared-vision store dir or state.json")
        p.add_argument("--json", action="store_true", help="emit JSON (default)")

    decide = sub.add_parser("decide")
    common(decide)
    decide.add_argument("--agent", required=True)
    decide.add_argument("--task-id", required=True)
    decide.add_argument("--goal", default="")
    decide.add_argument("--path", action="append", default=[])
    decide.add_argument("--symbol", action="append", default=[])
    decide.add_argument("--base-commit", default=None)
    decide.add_argument("--needs-restart", action="store_true")

    reclaim = sub.add_parser("reclaim-dead")
    common(reclaim)
    reclaim.add_argument("--apply", action="store_true")

    pre = sub.add_parser("pre-integrate-check")
    common(pre)
    pre.add_argument("--task-id", required=True)
    pre.add_argument("--base-commit", default=None)
    return parser


def _stdio_replace_errors():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _print(payload):
    print(json.dumps(payload, ensure_ascii=True, sort_keys=True))


def main(argv=None):
    _stdio_replace_errors()
    args = build_parser().parse_args(argv)
    try:
        snapshot = load_snapshot(args.store)
        if args.action == "decide":
            proposal = {
                "agent": args.agent, "taskId": args.task_id, "goal": args.goal,
                "paths": args.path or [], "symbols": args.symbol or [],
                "baseCommit": args.base_commit, "needsRestart": bool(args.needs_restart),
            }
            _print(decide_action(snapshot, proposal))
            return 0
        if args.action == "reclaim-dead":
            store_dir, state_path = resolve_store(args.store)
            _print(reclaim_dead(snapshot, apply=args.apply, store_dir=store_dir, state_path=state_path))
            return 0
        if args.action == "pre-integrate-check":
            result = pre_integration_check(snapshot, args.task_id, args.base_commit)
            _print(result)
            return 7 if result["verdict"] == "BLOCK_STALE_BASE" else 0
        raise ArbiterError("action-unknown")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        _print({"schemaVersion": SCHEMA, "status": "error",
                "reason": "arbiter-io-or-args:" + exc.__class__.__name__})
        return 6


if __name__ == "__main__":
    sys.exit(main())
