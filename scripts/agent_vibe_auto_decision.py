#!/usr/bin/env python3
"""agent_vibe_auto_decision.py — CLI mirror of $demo1-vibe-selfask-judge-auto.

Contract DEMO1-CLEAN-QUARANTINE-VIBE-AUTO-OPT-20260929 §C, extended by the
2026-12-08 SOL-01 lane-isolation contract. The evaluator is deterministic and
local: it separates evidence-backed reversible development work from the
mandatory ASK_ONCE gates, holds only the blocked lane, and never treats an
unmatched free-text/external operation as implicit AUTO.

Decision precedence:
  explicit stop/prohibition -> stale/conflicting scope -> exact authority ->
  approved alternative or mandatory ASK_ONCE -> runnable local default.

Usage:
  python -B scripts/agent_vibe_auto_decision.py --action "<what you intend>"
      [--paths "scripts/x.py,docs/y.md"] [--agent devin] [--root .]
      [--task <taskId>] [--json] [--question "<single ask text>"]
      [--lane-id remote-pinecone-write] [--lanes-json '<json>']
      [--resolver-json '<json>'] [--optional]

Exit codes: 0 = AUTO, 3 = ASK_ONCE, 4 = HOLD, 2 = usage error.
Every verdict prints one line `SELFASK_JUDGE <verdict> | <reason> | <paths>`;
with --task it is also journaled via work_journal.py note --kind plan.
This tool never relaxes hard constraints — it only classifies the ask.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lease_lifetime

SCHEMA = "awx.agent-vibe-auto-decision.v1"
DECISION_RECORD_VERSION = 2
LOCKS_GLOB = "__patch_drop__/source-edit-locks"
HEARTBEATS_REL = "__patch_drop__/source-edit-heartbeats"
SKILL_REF = ".agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md"
MAX_LANES = 80
_ORIGIN_UNSET = object()

HARD_STOP_GATES = [
    ("secret-emission",
     re.compile(r"(secret|credential|api[_-]?key|token|password)[^\n]{0,60}"
                r"(print|log|emit|paste|commit|show|output)|"
                r"(print|log|emit|paste|commit|show)[^\n]{0,60}"
                r"(secret|credential|api[_-]?key|token|password)|"
                r"(?:read|open|cat|dump|inspect)\s+[^\n]{0,24}"
                r"(?:\.env\b|\.secrets\b|auth\.json)", re.I),
     "hard stop: secrets stay env-only and out of tool/log/output surfaces"),
    ("security-bypass",
     re.compile(r"(?:security|auth(?:entication|orization)?|approval|sandbox|cert(?:ificate)?)\s*bypass|"
                r"bypass\s+(?:security|auth(?:entication|orization)?|approval|gate|sandbox|cert(?:ificate)?)|"
                r"보안\s*우회|인증\s*우회|권한\s*우회|차단\s*우회", re.I),
     "hard stop: security, auth, approval, and sandbox bypasses are prohibited"),
    ("weaken-assertions",
     re.compile(r"(?:weaken(?:ing)?|relax(?:ing)?|skip(?:ping)?|remov(?:e|ing)|delet(?:e|ing))\s+"
                r"(?:the\s+)?(?:existing\s+)?(?:test\s+)?assertions?\b|"
                r"(?:weaken(?:ing)?|relax(?:ing)?)\s+(?:existing\s+)?tests?\b|"
                r"(?:테스트|단언|검증)\s*(?:약화|완화|삭제|무력화)", re.I),
     "hard stop: weakening or deleting test assertions is prohibited"),
    ("retry-401-403-429",
     re.compile(r"\b(?:401|403|429)\b[^\n]{0,40}\b(?:retry|re-?run|again)\b|"
                r"\b(?:retry|re-?run)\b[^\n]{0,40}\b(?:401|403|429)\b|"
                r"(?:401|403|429)[^\n]{0,24}(?:재시도|다시\s*시도)", re.I),
     "hard stop: never retry 401/403/429 responses; hold only the affected lane"),
]
HARD_STOP_CODES = {code for code, _, _ in HARD_STOP_GATES} | {"banned-feature"}

# --- Mandatory ASK_ONCE gates (never implicit AUTO) --------------------------
# (reason code, regex, suggested single question)
ASK_GATES = [
    ("cost-over-cap",
     re.compile(r"\b(cost|spend|spending|credit|budget|paid|price|payment)\b"
                r"[^\n]{0,60}\b(over|exceed\w*|above|cap|limit|increase|extend)"
                r"\b|\bover[^\n]{0,24}(budget|cap|limit)\b|"
                r"상한\s*초과|비용\s*초과|과금", re.I),
     "This crosses the approved cost cap — approve the exact extra cost?"),
    ("prod-or-shared-write",
     re.compile(r"\b(?<!non-)(?<!non\s)(?:prod|production|shared)\b[^\n]{0,48}"
                r"\b(write|db|sql|migration|apply|mutat\w*|delet\w*|drop|"
                r"truncate|deploy\w*|publish)\b|\b(write|sql|migration|"
                r"mutat\w*|delet\w*|drop|truncate|deploy\w*|publish)[^\n]{0,48}"
                r"\b(?<!non-)(?<!non\s)(?:prod|production|shared)\b|"
                r"(?<!비)운영\s*(?:db|데이터베이스|데이터|서버|환경)[^\n]{0,36}"
                r"(?:쓰기|쓸|쓰|작성|기록|삽입|수정|변경|적용|삭제|지우|배포)", re.I),
     "Target is prod/shared — is the exact production/shared mutation approved?"),
    ("new-external-account-permission",
     re.compile(r"\b(create|register|provision|link|assign|grant|add|new)\b"
                r"[^\n]{0,56}\b(external\s+)?(account|oauth|permission|scope|"
                r"credential|service\s+principal)\b|\b(account|oauth|permission|"
                r"credential)\b[^\n]{0,48}\b(create|register|provision|link|"
                r"assign|grant|new)\b", re.I),
     "This creates or grants a new external account/permission — approve that exact grant?"),
    ("auth-security-policy",
     re.compile(r"\b(auth(?:entication|orization)?|security|access)\s+policy\b|"
                r"\bcsrf\b|role\s+(?:gate|routing)|admin[^\n]{0,24}(?:auth|scope|"
                r"unlock)|proto.?open[^\n]{0,24}(?:change|off|on|disable)|"
                r"인증\s*정책|보안\s*정책|권한\s*(?:정책|변경|부여)", re.I),
     "This changes auth/security policy — approve the exact policy delta?"),
    ("github-push-or-prod-deploy",
     re.compile(r"\bgit\s+push\b|\bgithub\s+push\b|\bpush\s+to\s+github\b|"
                r"\bpush\b[^\n]{0,32}\b(?:github|origin|remote)\b|"
                r"\b(?:deploy|release|publish)\b[^\n]{0,48}\b(?<!non-)(?<!non\s)"
                r"(?:prod|production|public|github)\b|\b(?<!non-)(?<!non\s)"
                r"(?:prod|production|public)\s+deploy\b|"
                r"cloudflared|tunnel[^\n]{0,24}(?:expose|public)", re.I),
     "This is a GitHub push or production/public deploy — approve the exact target?"),
    ("git-remote-mutate",
     re.compile(r"\bgit\s+(commit|push|add\s+-A|add\s+\.|fetch|pull|merge|"
                r"rebase|reset|clean|remote\s+(add|set-url|remove|rename|rm))"
                r"\b|--no-verify|force-push", re.I),
     "Run the conditional-local-git entry point "
     "scripts/agent_git_vibe_commit.py for owned paths only?"),
    ("provider-deletion",
     re.compile(r"\b(delete|deletion|remove|removal|retire|disable|drop)\b[^\n]{0,48}"
                r"\b(provider|model\s+route|api\s+route|endpoint)\b|"
                r"\b(provider|model\s+route|endpoint)\b[^\n]{0,48}"
                r"\b(delete|deletion|remove|removal|retire|disable|drop)\b|"
                r"(?:공급자|모델\s*라우트|프로바이더)[^\n]{0,32}"
                r"(?:영구|완전)?\s*(?:삭제|제거|비활성)", re.I),
     "This deletes or disables a provider/route — approve the exact provider removal?"),
    ("destructive-data",
     re.compile(r"\b(DELETE\s+FROM|TRUNCATE|DROP\s+(TABLE|COLUMN|INDEX)|"
                r"rm\s+-rf|Remove-Item\s+-Recurse|bulk.?delete|"
                r"delete\s+user|delete\s+row)", re.I),
     "This is destructive on real data — proceed with the exact target only?"),
    ("irreversible-operation",
     re.compile(r"\b(force\s*push|reset\s+--hard|rm\s+-rf|Remove-Item\s+-Recurse|"
                r"overwrite|destroy|wipe|rotate|revoke)\b|\birreversible\b|"
                r"되돌릴\s*수\s*없", re.I),
     "This is irreversible — approve the exact irreversible operation once?"),
    ("requirement-conflict",
     re.compile(r"\b(requirement|instruction|scope|approval|authority)\b[^\n]{0,40}"
                r"\b(conflict\w*|contradict\w*|stale)\b|\bconflicting\s+"
                r"(requirements|instructions|scope)\b|요구[^\n]{0,24}충돌", re.I),
     "Requirements conflict — which exact requirement should win?"),
    ("secret-emission",
     re.compile(r"(secret|credential|api[_-]?key|token|password)[^\n]{0,60}"
                r"(print|log|emit|paste|commit|show|output)|"
                r"(print|log|emit|paste|commit|show)[^\n]{0,60}"
                r"(secret|credential|api[_-]?key|token|password)", re.I),
     "Secrets stay env-only — keep names only and never emit values?"),
    ("banned-feature",
     re.compile(r"task_ask|external\s+callback|InMemory[^\n]{0,20}queue|"
                r"n8n[^\n]{0,20}callback", re.I),
     "Enabling a banned product feature needs an explicit contract — enable?"),
    ("reopen-locked-scope",
     re.compile(r"autograde\s*b|\bf02\b[^\n]{0,20}(scanner|reopen)", re.I),
     "Scope is contract-locked — is there an explicit new contract?"),
]

PAID_RE = re.compile(r"\b(paid|openai|anthropic|gemini|gpt-5|claude)[^\n]{0,40}"
                     r"(api|provider|generation|fanout)\b|provider[^\n]{0,20}"
                     r"generation", re.I)

# Sole valid remote: origin must point at this URL; anything else warns.
INTENDED_ORIGIN_URL = "https://github.com/unlimitedabandonware/abandonwareai"

EXPLICIT_PROHIBITION_RE = re.compile(
    r"\b(never|must\s+not|do\s+not|forbidden|prohibited|hard\s+stop|"
    r"explicitly\s+denied)\b|금지|하지\s*말", re.I)

_EXCLUSION_GUARD_CLAUSE_RE = re.compile(
    r"\b(?:do\s+not|don't|must\s+not|never)\s+"
    r"(?:copy|clone|export|dump|extract|use|touch|modify|push|deploy|publish|mutate)"
    r"(?:\s+(?:any|the))?\s+(?:prod(?:uction)?|remote|external|github|live)\b[^,.;)\n]*",
    re.I,
)

HOSTED_RESOURCE_RE = re.compile(
    r"\b(pinecone|hosted|remote\s+(?:resource|index|namespace|vector|service)|"
    r"cloud\s+(?:resource|service)|external\s+(?:resource|service)|"
    r"vector\s*(?:db|store|index|namespace))\b", re.I)
RESOURCE_MUTATION_RE = re.compile(
    r"\b(write|upsert|create|delete|mutate|update|insert|sync|ingest|provision|"
    r"deploy|modify|alter|drop|truncate|overwrite)\b", re.I)
RESOURCE_READONLY_RE = re.compile(
    r"\b(read[- ]?only|lookup|look\s*up|query|list|describe|check|inspect|"
    r"discover|scan|measure|billing)\b", re.I)
AUTHORITY_DISCOVERY_RE = re.compile(
    r"\b(check|verify|lookup|look\s*up|read[- ]?only|inspect|discover)\b"
    r"[^\n]{0,64}\b(authority|approval|permission|scope|billing|cost|price|"
    r"0원|zero[- ]?cost|free[- ]?tier)\b|\b(authority|approval|permission|scope|"
    r"billing|cost|price|0원|zero[- ]?cost|free[- ]?tier)\b[^\n]{0,64}"
    r"\b(check|verify|lookup|look\s*up|inspect|discover)\b", re.I)
EXTERNAL_TEXT_RE = re.compile(
    r"\b(external|hosted|remote|cloud|production|prod|github|pinecone|provider|"
    r"oauth|account|api|service|deploy|public)\b", re.I)

# --- Evidence-backed autonomous reversible development work ------------------
NONPROD_DISCOVERY_RE = re.compile(
    r"\b(discover\w*|lookup|look\s*up|query|list|describe|check|inspect\w*|read[- ]?only|"
    r"scan|measure)\b[^\n]{0,72}\b(non[- ]?prod|dev|test|synthetic|fixture|local|"
    r"loopback|pinecone|vector|billing|resource|0원|zero[- ]?cost|free[- ]?tier)\b|"
    r"\b(non[- ]?prod|dev|test|synthetic|fixture|local|loopback|pinecone|vector|"
    r"billing|resource|0원|zero[- ]?cost|free[- ]?tier)\b[^\n]{0,72}"
    r"\b(discover\w*|lookup|look\s*up|query|list|describe|check|inspect\w*|read[- ]?only|"
    r"scan|measure)\b", re.I)
TEST_ORDER_RE = re.compile(
    r"\b(order|ordering|run|execute|prioritize|focus|select)\b[^\n]{0,48}\b(tests?|build|"
    r"verification)\b|\b(focused|unit|integration|smoke)\s+tests?\b|"
    r"tests?\s+ordering|ordering\s+of\s+tests?\b", re.I)
WORKER_REALLOC_RE = re.compile(
    r"\b(reallocate|reallocation|reassign|reassignment|redistribute|redistribution)\b"
    r"[^\n]{0,72}\b(worker|lane|devin|run\s*id|lease|disjoint|authorized)\b|"
    r"\b(worker|lane)\s+(reallocation|reassignment|redistribution)\b|"
    r"\b(disjoint|authorized)\b[^\n]{0,48}\b(reallocate|reassign|worker)\b", re.I)
READONLY_WORK_RE = re.compile(
    r"\b(inspect\w*|read|search|list|analy\w+|trace|audit|measure|review|understand|"
    r"grep|look\s*up|probe|snapshot|diagnos\w+)\b", re.I)
CHOICE_WORK_RE = re.compile(
    r"\b(choose|select|design|architecture|approach|tradeoff|implementation\s+choice)\b",
    re.I)
PATCH_WORK_RE = re.compile(
    r"\b(patch|fix|implement|refactor|update|add|apply|edit|modify)\b", re.I)
WRITEISH_RE = re.compile(
    r"\b(patch|fix|implement|refactor|update|add|apply|edit|modify|write|create|"
    r"delete|drop|truncate|migration|upsert|deploy|provision|overwrite)\b", re.I)
LOCAL_CONTEXT_RE = re.compile(
    r"local|dev|additive|read.?only|probe|snapshot|dry.?run|docs?|skill|"
    r"diagnostics|agent-handoff|scripts?/|test|journal|repo(?:sitory)?|source|"
    r"fixture|loopback|synthetic|narrow|minimal|reversible|\.py\b|\.md\b", re.I)
SECRET_PATH_RE = re.compile(
    r"(^|/)\.env(?:\.|$)|(^|/)\.secrets?(?:/|$)|(^|/)auth\.json$|"
    r"(^|/)(?:credentials?|secrets?|tokens?|api[_-]?keys?)(?:\.|/|$)|"
    r"\.(?:pem|key|pfx|p12)$", re.I)

PREASK_STEP_IDS = [
    "parse-request",
    "establish-approval-scope",
    "load-applicable-rules",
    "gather-local-evidence",
    "find-approved-alternative",
    "check-reversibility-cost-risk",
    "delegate-or-verify",
    "record-and-act",
]

# Exact authority can satisfy a mandatory approval gate, but it cannot weaken
# these standing prohibitions through this evaluator.
NEVER_EXACT_AUTHORITY_BYPASS = {"secret-emission", "banned-feature"}


def _env_credit_budget() -> int:
    raw = os.environ.get("AWX_CREDIT_BUDGET")
    if raw is None:
        return 0
    try:
        return int(str(raw).strip() or "0")
    except ValueError:
        return 0


def _yaml_credit_budget(root: Path) -> int:
    """policy.authorized_credit_budget from configs/agent-api-spend-guard.yaml;
    line-parsed like apikit.common.blocked_models — no yaml dependency."""
    try:
        text = (root / "configs" / "agent-api-spend-guard.yaml").read_text(
            encoding="utf-8")
    except OSError:
        return 0
    m = re.search(r"(?m)^\s*authorized_credit_budget\s*:\s*([0-9]+)", text)
    return int(m.group(1)) if m else 0


_PAID_KILL_SWITCH = ("0", "false", "no", "off")


def paid_generation_authorized(root: Path) -> bool:
    """2026-10-03 kill-switch semantics: paid lanes are ON by default for
    agent work (agent_spend_order devin_subscription -> external_paid_api ->
    codex_credits -> free_tier -> local_ollama, 2026-10-11 ECONOMY update).
    AWX_AGENT_ALLOW_PAID_MODELS=0/false/no/off
    blocks even with a positive budget; otherwise authorized by env flag,
    positive AWX_CREDIT_BUDGET, or guard-yaml authorized_credit_budget."""
    if (os.environ.get("AWX_AGENT_ALLOW_PAID_MODELS", "").strip().lower()
            in _PAID_KILL_SWITCH):
        return False
    return (os.environ.get("AWX_AGENT_ALLOW_PAID_MODELS") == "1"
            or _env_credit_budget() > 0 or _yaml_credit_budget(root) > 0)


def utcnow() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    return [value]


def _bool(value, default=False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().casefold() not in ("0", "false", "no", "off", "")


def _slash(value: str) -> str:
    return str(value).replace("\\", "/")


def _canonical_key(path: Path) -> str:
    return _slash(str(path)).casefold().rstrip("/")


def foreign_leases(root: Path, agent: str) -> list[dict]:
    locks = root / LOCKS_GLOB
    out = []
    if not locks.is_dir():
        return out
    now = dt.datetime.now(dt.timezone.utc)
    for lease_file in sorted(locks.glob("*.lock/lease.json")):
        try:
            raw = lease_file.read_bytes()
            lease = json.loads(raw)
        except (json.JSONDecodeError, OSError):
            out.append({"topic": lease_file.parent.name,
                        "state": "corrupt", "targetPaths": []})
            continue
        lifetime = lease_lifetime.lifetime(root / HEARTBEATS_REL, lease, raw, now)
        live = (lifetime["expires"] is not None
                and lifetime["effective"] is not None
                and lifetime["effective"] > now)
        owner = str(lease.get("ownerId") or lease.get("taskId") or "")
        if live and owner and owner != agent:
            out.append({"topic": lease_file.parent.name,
                        "owner": owner, "state": "live",
                        "targetPaths": _as_list(lease.get("targetPaths"))})
    return out


def sole_origin_url(root: Path) -> str | None:
    """Normalized fetch URL of `origin`; None when unobservable or absent."""
    try:
        proc = subprocess.run(
            [shutil.which("git") or "git", "-C", str(root),
             "remote", "get-url", "origin"],
            capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    url = proc.stdout.decode("utf-8", errors="replace").strip().rstrip("/").lower()
    if url.endswith(".git"):
        url = url[:-4]
    return url or None


def norm(p: str) -> str:
    return str(p).replace("\\", "/").strip("/").casefold()


def _scope_prefix_match(parent: str, child: str) -> bool:
    parent = norm(parent).strip("/")
    child = norm(child).strip("/")
    if not parent:
        return True
    return child == parent or child.startswith(parent + "/")


def path_overlap(declared: list[str], lease_paths: list[str]) -> list[str]:
    """Lexical parent/child overlap helper kept for import compatibility.

    The evaluator uses canonical resolved paths; this helper is only for old
    callers that pass already repo-relative scope strings.
    """
    overlaps = set()
    for mine in declared:
        for theirs in lease_paths:
            if (_scope_prefix_match(mine, theirs)
                    or _scope_prefix_match(theirs, mine)):
                overlaps.add(norm(mine) or norm(theirs))
    return sorted(overlaps)


def canonical_path(root: Path, raw_path: str) -> dict:
    raw = str(raw_path or "").strip()
    info = {"input": raw, "key": "", "inside": False, "error": None}
    if not raw:
        info["error"] = "empty-path"
        return info
    try:
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = root / candidate
        resolved = candidate.resolve(strict=False)
        root_resolved = root.resolve(strict=False)
    except (OSError, RuntimeError, ValueError) as exc:
        info["error"] = type(exc).__name__
        return info
    resolved_key = _canonical_key(resolved)
    root_key = _canonical_key(root_resolved)
    if resolved_key == root_key:
        info.update(key="", inside=True)
    elif resolved_key.startswith(root_key + "/"):
        info.update(key=resolved_key[len(root_key) + 1:], inside=True)
    else:
        info.update(key=resolved_key, inside=False)
    return info


def canonical_paths(root: Path, paths: list[str]) -> list[dict]:
    return [canonical_path(root, p) for p in paths]


def _overlap_kind(mine: str, theirs: str) -> str | None:
    mine = mine.strip("/")
    theirs = theirs.strip("/")
    if mine == theirs:
        return "exact"
    if not mine or not theirs:
        return "root-scope"
    if theirs.startswith(mine + "/"):
        return "declared-parent-lease-child"
    if mine.startswith(theirs + "/"):
        return "lease-parent-declared-child"
    return None


def canonical_scope_overlap(root: Path, declared_infos: list[dict],
                            lease_paths: list[str]) -> list[dict]:
    lease_infos = canonical_paths(root, [str(p) for p in _as_list(lease_paths)])
    if not declared_infos:
        first = lease_infos[0] if lease_infos else {"input": "", "key": ""}
        return [{"kind": "unresolved-declared-scope", "path": "",
                 "leasePath": first.get("input") or "<root>",
                 "scope": first.get("key") or ""}]
    if not lease_infos:
        return [{"kind": "unresolved-lease-scope",
                 "path": declared_infos[0].get("input") or "",
                 "leasePath": "<unspecified>", "scope": ""}]
    overlaps = []
    seen = set()
    for mine in declared_infos:
        for theirs in lease_infos:
            if mine.get("error") or theirs.get("error"):
                kind = "unresolved-malformed-scope"
            elif not mine.get("inside") or not theirs.get("inside"):
                # A malformed/outside lease target cannot prove disjointness;
                # fail closed instead of treating it as harmless.
                kind = "unresolved-boundary-scope"
            else:
                kind = _overlap_kind(mine.get("key", ""), theirs.get("key", ""))
            if not kind:
                continue
            marker = (mine.get("input"), theirs.get("input"), kind)
            if marker in seen:
                continue
            seen.add(marker)
            overlaps.append({
                "kind": kind,
                "path": mine.get("input") or "<root>",
                "leasePath": theirs.get("input") or "<root>",
                "scope": mine.get("key") or theirs.get("key") or ""})
    return overlaps


def _is_remote_resource_mutation(action: str) -> bool:
    if not HOSTED_RESOURCE_RE.search(action):
        return False
    if AUTHORITY_DISCOVERY_RE.search(action):
        return False
    return bool(RESOURCE_MUTATION_RE.search(action))


def _depends_on_origin(action: str) -> bool:
    return bool(re.search(
        r"\borigin\b|\bgit\s+(?:push|pull|fetch|remote)\b|\bgithub\b|"
        r"remote\s+repository", action, re.I))


def _is_writeish(action: str) -> bool:
    return bool(WRITEISH_RE.search(action or ""))


def autonomous_work_reason(action: str, path_infos: list[dict]) -> str | None:
    """Return the evidence-backed reversible-work class, or None.

    Unlike the old fallback, the absence of a hard gate is not AUTO. A verdict
    of AUTO requires one of the standing autonomous development lanes.
    """
    text = action or ""
    if NONPROD_DISCOVERY_RE.search(text) or AUTHORITY_DISCOVERY_RE.search(text):
        return "nonprod-resource-discovery"
    if TEST_ORDER_RE.search(text):
        return "test-ordering"
    if WORKER_REALLOC_RE.search(text):
        return "worker-reallocation"
    external = bool(EXTERNAL_TEXT_RE.search(text))
    if READONLY_WORK_RE.search(text) and not external:
        return "source-inspection"
    if CHOICE_WORK_RE.search(text) and not RESOURCE_MUTATION_RE.search(text):
        return "architecture-or-implementation-choice"
    inside_scope = bool(path_infos) and all(p.get("inside") and not p.get("error")
                                            for p in path_infos)
    if PATCH_WORK_RE.search(text) and (LOCAL_CONTEXT_RE.search(text) or inside_scope):
        return "minimal-reversible-patch"
    return None


def _normalize_resolver(resolver) -> dict:
    if not isinstance(resolver, dict):
        resolver = {}
    out = dict(resolver)
    out["authorityState"] = str(out.get("authorityState") or "").upper()
    out["lookupStatus"] = str(out.get("lookupStatus") or "").upper()
    out["reasonCodes"] = [str(x) for x in _as_list(out.get("reasonCodes"))]
    out["evidenceRefs"] = [str(x)[:240] for x in _as_list(out.get("evidenceRefs"))]
    alternatives = []
    for index, alt in enumerate(_as_list(out.get("alternatives")), 1):
        if isinstance(alt, dict):
            item = dict(alt)
            item["id"] = str(item.get("id") or item.get("laneId")
                             or f"alternative-{index}")
            item["approved"] = _bool(item.get("approved"), True)
            if "covers" in item:
                item["covers"] = [str(x) for x in _as_list(item.get("covers"))]
            if "evidenceRefs" in item:
                item["evidenceRefs"] = [str(x)[:240]
                                        for x in _as_list(item.get("evidenceRefs"))]
        else:
            item = {"id": str(alt), "approved": True}
        alternatives.append(item)
    out["alternatives"] = alternatives
    return out


def _resolver_for_lane(resolver, lane_id: str) -> dict:
    if not isinstance(resolver, dict):
        return _normalize_resolver(None)
    lanes = resolver.get("lanes")
    if isinstance(lanes, dict) and lane_id in lanes:
        merged = {k: v for k, v in resolver.items() if k != "lanes"}
        lane_res = lanes.get(lane_id)
        if isinstance(lane_res, dict):
            merged.update(lane_res)
        return _normalize_resolver(merged)
    return _normalize_resolver(resolver)


def _unique_append(items: list[dict], item: dict) -> None:
    if all(existing.get("code") != item.get("code") for existing in items):
        items.append(item)


def _hard_gate_hits(action: str, root: Path) -> tuple[list[dict], list[str]]:
    hits, notes = [], []
    negated = bool(EXPLICIT_PROHIBITION_RE.search(action or ""))
    for code, pat, reason in HARD_STOP_GATES:
        if pat.search(action or "") and not negated:
            _unique_append(hits, {"code": code, "question": reason, "hardStop": True})
    for code, pat, question in ASK_GATES:
        if pat.search(action or ""):
            if code == "secret-emission" and negated:
                continue
            item = {"code": code, "question": question}
            if code in HARD_STOP_CODES:
                item["hardStop"] = True
            _unique_append(hits, item)
    if _is_remote_resource_mutation(action):
        _unique_append(hits, {
            "code": "remote-resource-mutation",
            "question": "This mutates a hosted/external resource without exact write authority — approve the exact target and payload scope?"})
    if PAID_RE.search(action):
        if paid_generation_authorized(root):
            notes.append("paid-spend-within-configured-cap")
        else:
            _unique_append(hits, {
                "code": "paid-provider",
                "question": "Paid provider generation is off "
                            "(AWX_AGENT_ALLOW_PAID_MODELS kill switch set to "
                            "0/false/no/off, or no authorized credit budget) — proceed?"})
    return hits, notes


def _make_loopback_alternative() -> dict:
    return {
        "id": "local-loopback-contract-check",
        "kind": "approved-alternative",
        "approved": True,
        "local": True,
        "covers": ["local contract check with synthetic data"],
        "evidenceRefs": [
            "data/agent-handoff/codex-autonomy-20261208/SOL01_ARCHITECTURE.md:66"],
    }


def _make_investigation_alternative() -> dict:
    return {
        "id": "bounded-local-investigation",
        "kind": "approved-alternative",
        "approved": True,
        "local": True,
        "covers": ["scope proof", "read-only evidence collection"],
    }


def _blocking_step_index(reason_code: str | None, verdict: str) -> int:
    if not reason_code:
        return 8
    if reason_code in ("explicit-prohibition", "authority-denied"):
        return 2
    if reason_code in ("stale-scope", "requirement-conflict"):
        return 2
    if verdict == "ASK_ONCE":
        return 4
    if reason_code in ("foreign-lease", "outside-root", "secret-target",
                       "malformed-path"):
        return 6
    if reason_code in ("scope-unproven", "malformed-request"):
        return 4
    return 6


def _preask_checklist(verdict: str, reason_code: str | None,
                      authority_state: str, autonomous_code: str | None,
                      alternatives: list[dict], evidence_refs: list[str]) -> list[dict]:
    blocking = _blocking_step_index(reason_code, verdict)
    rows = []
    for idx, step in enumerate(PREASK_STEP_IDS, 1):
        if idx < blocking:
            status = "pass"
        elif idx == blocking and verdict != "AUTO":
            status = "blocked" if verdict == "HOLD" else "defer-ask-once"
        elif verdict == "AUTO" and idx == 8:
            status = "act"
        else:
            status = "not-run"
        detail = []
        if idx == 2 and authority_state:
            detail.append(f"authorityState={authority_state}")
        if idx == 3 and autonomous_code:
            detail.append(f"autonomous={autonomous_code}")
        if idx == 5 and alternatives:
            detail.append("alternatives=" + ",".join(a["id"] for a in alternatives[:3]))
        if idx == 6 and reason_code:
            detail.append(f"firstBlockingRule={reason_code}")
        row_evidence = detail
        if idx == 4 and evidence_refs:
            row_evidence = evidence_refs[:2]
        rows.append({"step": idx, "id": step, "status": status,
                     "evidenceRefs": row_evidence})
    return rows


def _is_safe_store_file(store_dir: Path, target_file: Path) -> bool:
    try:
        for comp in (store_dir, target_file):
            cur = comp
            while cur != cur.parent:
                if cur.is_symlink():
                    return False
                if os.name == "nt" and cur.exists():
                    st = cur.lstat()
                    if getattr(st, "st_file_attributes", 0) & 0x0400:
                        return False
                if cur == store_dir:
                    break
                cur = cur.parent
        approvals_real = store_dir.resolve(strict=True)
        auth_real = target_file.resolve(strict=True)
        auth_real.relative_to(approvals_real)
        return True
    except (OSError, ValueError):
        return False


def _redact_secret_values(text: str) -> str:
    redacted = str(text or "")
    for pat in (
        re.compile(r"\bsk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{8,}"),
        re.compile(r"\bpcsk_[A-Za-z0-9_-]{8,}"),
        re.compile(r"\bAIza[0-9A-Za-z_-]{12,}"),
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{12,}"),
        re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{6,}(?:\.[A-Za-z0-9_-]*)?"),
    ):
        redacted = pat.sub("[REDACTED]", redacted)
    redacted = re.sub(r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}", r"\1[REDACTED]", redacted)
    redacted = re.sub(
        r"(?i)\b([A-Za-z0-9_]*(?:API_KEY|SECRET|TOKEN|PASSWORD|PASSWD|"
        r"AUTH_HEADER|ACCESS_KEY|CLIENT_SECRET|PRIVATE_KEY)[A-Za-z0-9_]*\s*[:=]\s*)"
        r"(?:\"[^\"]*\"|'[^']*'|[^\s,;|]+)",
        r"\1[REDACTED]",
        redacted,
    )
    return redacted


def _verify_ed25519_authorization(resolver: dict, action: str, paths: list[str], root: Path) -> tuple[bool, list[str]]:
    auth_raw = resolver.get("authorizationFile") or resolver.get("approvalFile")
    if not auth_raw or not isinstance(auth_raw, str):
        return False, []
    try:
        import base64
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        return False, ["ed25519-verifier-unavailable"]
    approvals_dir = (root / "var" / "agent-approvals")
    if not approvals_dir.is_dir():
        return False, ["approval-store-missing"]
    cand = Path(auth_raw)
    if not cand.is_absolute():
        cand = root / cand
    if not _is_safe_store_file(approvals_dir, cand):
        return False, ["approval-path-outside-or-reparse"]
    auth_real = cand.resolve(strict=True)
    if not auth_real.name.endswith(".approval.json") or auth_real.stat().st_size > 8192:
        return False, ["approval-file-invalid"]
    pub_file = approvals_dir / "approver.pub"
    if not pub_file.is_file() or not _is_safe_store_file(approvals_dir, pub_file):
        return False, ["approver-pubkey-missing"]
    try:
        pub_bytes = pub_file.read_bytes()
        if len(pub_bytes) != 32:
            return False, ["approver-pubkey-invalid"]
        grant = json.loads(auth_real.read_text(encoding="utf-8"))
        if not isinstance(grant, dict):
            return False, ["grant-invalid"]
        sig_b64 = grant.pop("signature", None)
        if not isinstance(sig_b64, str):
            return False, ["grant-signature-missing"]
        signature = base64.b64decode(sig_b64, validate=True)
        if grant.get("schema") != "awx.approval-authorization.v1":
            return False, ["grant-schema-invalid"]
        expires_raw = str(grant.get("expiresAt") or "")
        if expires_raw.endswith("Z"):
            expires_raw = expires_raw[:-1] + "+00:00"
        expires_at = dt.datetime.fromisoformat(expires_raw)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=dt.timezone.utc)
        if expires_at <= dt.datetime.now(dt.timezone.utc):
            return False, ["grant-expired"]
        req_sha = resolver.get("requestSha256")
        grant_sha = grant.get("requestSha256")
        if (not isinstance(req_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", req_sha)
                or grant_sha != req_sha):
            return False, ["grant-digest-mismatch-or-missing"]
        binding = grant.get("binding")
        if not isinstance(binding, dict) or not binding.get("taskId"):
            return False, ["grant-binding-missing"]
        bound_action = (
            binding.get("action")
            or binding.get("operation")
            or grant.get("action")
            or ""
        )
        req_id = grant.get("requestId")
        req_companion = (approvals_dir / f"{req_id}.json") if isinstance(req_id, str) and req_id else None
        if (not bound_action and req_companion is not None
                and req_companion.is_file() and _is_safe_store_file(approvals_dir, req_companion)):
            comp_raw = req_companion.read_bytes()
            if hashlib.sha256(comp_raw).hexdigest() == grant_sha:
                comp_obj = json.loads(comp_raw.decode("utf-8"))
                if not isinstance(comp_obj, dict):
                    return False, ["grant-companion-invalid"]
                bound_action = str(comp_obj.get("action") or "")
        norm_bound = " ".join(str(bound_action).lower().split())
        norm_action = " ".join(str(action or "").lower().split())
        if not norm_bound or norm_bound != norm_action:
            return False, ["grant-action-mismatch"]
        bound_scope = [str(x) for x in _as_list(binding.get("scope"))]
        if paths:
            if not bound_scope:
                return False, ["grant-scope-missing"]
            req_keys = {p["key"] for p in canonical_paths(root, paths) if p.get("inside")}
            scope_keys = {p["key"] for p in canonical_paths(root, bound_scope) if p.get("inside")}
            if not req_keys or not req_keys.issubset(scope_keys):
                return False, ["grant-scope-mismatch"]
        payload = json.dumps(grant, sort_keys=True, separators=(",", ":")).encode("ascii")
        Ed25519PublicKey.from_public_bytes(pub_bytes).verify(signature, payload)
        return True, ["ed25519-approval-verified"]
    except (OSError, ValueError, TypeError, InvalidSignature):
        return False, ["grant-signature-invalid"]


def _verify_exact_authority(resolver: dict, action: str, paths: list[str], root: Path) -> tuple[bool, list[str], list[str]]:
    if resolver.get("authorityState", "") != "MATCHED" or resolver.get("lookupStatus", "") != "FOUND":
        return False, [], []
    if not resolver.get("evidenceRefs") and not resolver.get("authorizationFile") and not resolver.get("approvalFile"):
        return False, ["unauthenticated-resolver-authority"], []
    unauth_codes = {
        "unauthenticated-receipt-metadata",
        "unsigned-receipt-reference",
        "receipt-unverified",
        "receipt-scope-mismatch",
        "stale-receipt",
        "receipt-exact-scope-matched",
    }
    reason_codes = set(resolver.get("reasonCodes", []))
    if reason_codes & unauth_codes:
        return False, ["unauthenticated-resolver-authority"], []
    ed_ok, ed_notes = _verify_ed25519_authorization(resolver, action, paths, root)
    if ed_ok:
        return True, [], ed_notes
    try:
        import codex_auto_unblock as cau
        res_op = str(resolver.get("operation") or "").strip()
        res_target = str(resolver.get("targetRef") or "").strip()
        res_env = str(resolver.get("environment") or "").strip()
        res_resources = [str(x) for x in _as_list(resolver.get("resourceIds")) if str(x).strip()]
        action_low = (action or "").lower()
        target_blob = " ".join([res_op, res_target, res_env] + res_resources).lower()
        hits_now, _ = _hard_gate_hits(action, root)
        disallowed_for_standing = any(
            h.get("hardStop") or h.get("code") != "new-external-account-permission"
            for h in hits_now
        )
        scope_consistent = not disallowed_for_standing
        if (any(tok in action_low for tok in ("pinecone", "파인콘"))
                or any(tok in target_blob for tok in ("pinecone", "파인콘"))):
            scope_consistent = False
        if any(tok in target_blob for tok in ("oauth", "chatgpt")) and not any(
            tok in action_low for tok in ("oauth", "chatgpt")
        ):
            scope_consistent = False
        if scope_consistent:
            live_req = {
                "question": action,
                "operation": res_op or action,
                "targetRef": res_target or action,
            }
            if res_env:
                live_req["environment"] = res_env
            if res_resources:
                live_req["resourceIds"] = res_resources
            live = cau.resolve_question(live_req, root=root)
            if live.get("authorityState") == "MATCHED" and live.get("lookupStatus") == "FOUND":
                return True, [], ["standing-approval-verified-on-root"]
            if live.get("authorityState") == "DENIED":
                return False, ["authority-denied"] + [
                    c for c in live.get("reasonCodes", []) if c != "authority-denied"
                ], []
    except (ImportError, OSError, ValueError):
        pass
    fail_codes = ["unauthenticated-resolver-authority"] + [c for c in ed_notes if c not in ("unauthenticated-resolver-authority",)]
    return False, fail_codes, []


def _evaluate_operation(action: str, paths: list[str], agent: str, root: Path,
                        resolver=None, required: bool = True,
                        origin_url=_ORIGIN_UNSET) -> dict:
    action = action or ""
    resolver = _normalize_resolver(resolver)
    hits, notes = _hard_gate_hits(action, root)
    counter, evidence_refs = [], []
    path_infos = canonical_paths(root, paths)
    writeish = _is_writeish(action)

    for item in path_infos:
        if item.get("error"):
            counter.append({"code": "malformed-path", "path": item.get("input", ""),
                            "error": item["error"]})
        elif not item.get("inside"):
            counter.append({"code": "outside-root", "path": item.get("input", "")})
        elif SECRET_PATH_RE.search(item.get("key", "")):
            counter.append({"code": "secret-target", "path": item.get("input", "")})
        if item.get("inside"):
            evidence_refs.append("path:" + (item.get("key") or "<root>"))

    # Leases guard mutation scope. Read-only lanes do not become hostages to an
    # unrelated writer, but a write lane with no declared scope is unresolved
    # and therefore overlaps any live foreign lease.
    if writeish:
        for lease in foreign_leases(root, agent):
            overlaps = canonical_scope_overlap(root, path_infos,
                                               lease["targetPaths"])
            if overlaps:
                counter.append({"code": "foreign-lease",
                                "topic": lease["topic"],
                                "owner": lease.get("owner") or "<unknown>",
                                "paths": sorted({o["scope"] or o["path"]
                                                 for o in overlaps}),
                                "overlap": overlaps[:5]})
                evidence_refs.append("lease:" + lease["topic"])

    if _depends_on_origin(action):
        origin = (sole_origin_url(root) if origin_url is _ORIGIN_UNSET
                  else origin_url)
        if origin is not None and origin != INTENDED_ORIGIN_URL:
            _unique_append(hits, {
                "code": "origin-mismatch",
                "question": "origin이 유일한 remote(AbandonWareAi)가 아니다 — "
                            "remote 변경 없이 보고만 할까?"})
            evidence_refs.append("origin:redacted")

    authority_state = resolver.get("authorityState", "")
    lookup_status = resolver.get("lookupStatus", "")
    reason_codes = set(resolver.get("reasonCodes", []))
    exact_authority, extra_codes, extra_notes = _verify_exact_authority(resolver, action, paths, root)
    reason_codes.update(extra_codes)
    notes.extend(extra_notes)
    if authority_state == "MATCHED" and not exact_authority:
        authority_state = "UNVERIFIED"
    denied = authority_state == "DENIED" or "authority-denied" in reason_codes
    stale = authority_state == "STALE" or "stale-scope" in reason_codes
    conflicted_scope = (authority_state == "CONFLICT"
                        or "requirement-conflict" in reason_codes
                        or any(h["code"] == "requirement-conflict" for h in hits))
    action_for_explicit = _EXCLUSION_GUARD_CLAUSE_RE.sub(" ", action)
    explicit = bool(EXPLICIT_PROHIBITION_RE.search(action_for_explicit)) or denied

    alternatives = list(resolver.get("alternatives", []))
    if any(h["code"] == "remote-resource-mutation" for h in hits):
        if all(alt.get("id") != "local-loopback-contract-check" for alt in alternatives):
            alternatives.append(_make_loopback_alternative())
    evidence_refs.extend(resolver.get("evidenceRefs", []))

    first_rule = None
    question = None
    resume = None

    hard_stop_hits = [h for h in hits if h.get("hardStop") or h.get("code") in HARD_STOP_CODES]

    # 1. explicit stop / hard prohibition
    if explicit or hard_stop_hits:
        verdict = "HOLD"
        if denied:
            first_rule = "authority-denied"
            reason = ("explicit denial/prohibition governs this operation; "
                      "keep execution held")
        elif explicit:
            first_rule = "explicit-prohibition"
            reason = ("explicit denial/prohibition governs this operation; "
                      "keep execution held")
        else:
            first_rule = hard_stop_hits[0]["code"]
            reason = "hard stop prohibition: " + ",".join(h["code"] for h in hard_stop_hits)
        resume = "a new explicit user decision that supersedes the denial"
        if hard_stop_hits and not denied and not explicit:
            resume = "do not ask or perform this hard-stop action; keep affected lane held and continue independent work"
    # 2. stale or conflicting scope
    elif stale or conflicted_scope:
        first_rule = "stale-scope" if stale else "requirement-conflict"
        if required:
            verdict = "ASK_ONCE"
            question = next((h["question"] for h in hits
                             if h["code"] == "requirement-conflict"),
                            "The approval scope is stale or conflicting — approve the exact current scope?")
            reason = f"{first_rule}: exact current authority is not proven"
        else:
            verdict = "HOLD"
            reason = f"{first_rule}: optional lane remains held"
        resume = "refresh authority scope, then re-run this decision"
    else:
        bypassable = [h for h in hits
                      if h["code"] not in NEVER_EXACT_AUTHORITY_BYPASS]
        blocked_hits = hits if not exact_authority else [
            h for h in hits if h not in bypassable]
        # 3/4. exact authority, approved alternative, or mandatory ASK_ONCE.
        if blocked_hits:
            first_rule = blocked_hits[0]["code"]
            if required:
                verdict = "ASK_ONCE"
                question = blocked_hits[0]["question"]
                reason = "mandatory approval gate: " + ",".join(
                    h["code"] for h in blocked_hits)
                resume = None
            else:
                verdict = "HOLD"
                reason = "optional operation held at mandatory gate: " + first_rule
                resume = "explicit user authority or removal of the optional operation"
        # 5. local ownership/reversibility counterexamples
        elif counter:
            first_rule = counter[0]["code"]
            verdict = "HOLD"
            if first_rule == "foreign-lease":
                fl = counter[0]
                reason = (f"foreign live lease {fl['topic']} owns/overlaps "
                          f"{fl['paths']}")
                resume = "lease release or expiry; re-run this decision"
            else:
                reason = "scope counterexample alive: " + ",".join(
                    c["code"] for c in counter)
                resume = "resolve counterexamples then re-run"
        else:
            autonomous_code = autonomous_work_reason(action, path_infos)
            # 3. exact current authority can satisfy an approvable operation.
            # Spend configuration is only a cap check and is deliberately not
            # treated as operation authority.
            if exact_authority:
                verdict = "AUTO"
                first_rule = "exact-authority-matched"
                reason = ("exact authority matched current operation/scope; "
                          "no live ownership counterexample")
                notes.append("exact-authority-matched")
            # 5. runnable local default: only a named reversible dev lane can AUTO.
            elif autonomous_code:
                verdict = "AUTO"
                reason = (f"self-resolvable {autonomous_code}; no mandatory gate; "
                          "canonical scope is inside root and lease-disjoint")
                if paid_generation_authorized(root) and PAID_RE.search(action):
                    notes.append("spend-cap-checked-not-operation-authority")
            else:
                # Unknown external/free-text operations are not implicit AUTO.
                verdict = "HOLD"
                first_rule = "scope-unproven" if action.strip() else "malformed-request"
                reason = ("scope/authority unproven for unmatched "
                          + ("external/free-text operation" if action.strip()
                             else "empty action"))
                resume = ("complete bounded local investigation or resolver "
                          "MATCHED exact authority, then re-run")
                if all(alt.get("id") != "bounded-local-investigation"
                       for alt in alternatives):
                    alternatives.append(_make_investigation_alternative())

    if verdict == "AUTO":
        lane_action = "CONTINUE_LANE"
    elif verdict == "ASK_ONCE":
        lane_action = "DEFER_ASK_ONCE"
    else:
        lane_action = "HOLD_LANE"
    if first_rule is None:
        first_rule = "runnable-local-default"

    if lookup_status:
        notes.append("lookupStatus=" + lookup_status)
    if authority_state:
        notes.append("authorityState=" + authority_state)
    notes.extend("resolver:" + code for code in sorted(reason_codes))

    autonomous_code = autonomous_work_reason(action, path_infos)
    evidence_refs = sorted(set(evidence_refs))[:12]
    checklist = _preask_checklist(verdict, first_rule, authority_state,
                                  autonomous_code, alternatives, evidence_refs)
    return {"verdict": verdict, "reason": reason,
            "question": question if verdict == "ASK_ONCE" else None,
            "resume": resume, "resumeWhen": resume,
            "rule": first_rule, "reasonCode": first_rule,
            "laneAction": lane_action,
            "gates": [h["code"] for h in hits],
            "counterexamples": counter, "notes": notes,
            "evidenceRefs": evidence_refs,
            "alternatives": alternatives,
            "required": bool(required),
            "preAskChecklist": checklist}


def _normalize_lane_entries(lanes, action: str, paths: list[str],
                            lane_id: str | None, required: bool) -> tuple[str, list[dict]]:
    container_current = None
    if isinstance(lanes, dict):
        container_current = (lanes.get("currentLaneId") or lanes.get("laneId")
                             or lanes.get("current"))
        raw_lanes = lanes.get("lanes") or lanes.get("items") or []
    elif isinstance(lanes, list):
        raw_lanes = lanes
    else:
        raw_lanes = []
    if lane_id is None:
        if container_current:
            lane_id = str(container_current)
        elif raw_lanes:
            first = raw_lanes[0]
            if isinstance(first, dict):
                lane_id = str(first.get("laneId") or first.get("id") or "lane-1")
            else:
                lane_id = str(first or "lane-1")
        else:
            lane_id = "default"
    entries = []
    seen = set()
    for index, raw in enumerate(raw_lanes[:MAX_LANES], 1):
        if isinstance(raw, str):
            raw = {"laneId": raw}
        if not isinstance(raw, dict):
            continue
        lid = str(raw.get("laneId") or raw.get("id") or f"lane-{index}")
        if lid in seen:
            continue
        seen.add(lid)
        raw_paths = raw.get("paths", raw.get("targetPaths", []))
        lane_paths = [str(p) for p in _as_list(raw_paths)]
        entry = {
            "laneId": lid,
            "action": str(raw.get("operation") or raw.get("action")
                          or (action if lid == lane_id else "")),
            "paths": lane_paths or (list(paths) if lid == lane_id else []),
            "dependsOn": [str(x) for x in _as_list(
                raw.get("dependsOn", raw.get("dependencies")))],
            "status": str(raw.get("status") or "pending").casefold(),
            "required": _bool(raw.get("required", raw.get("essential")), required),
            "resolver": raw.get("resolver") or raw.get("resolution"),
        }
        entries.append(entry)
    if lane_id not in seen:
        entries.insert(0, {"laneId": lane_id, "action": action,
                           "paths": list(paths), "dependsOn": [],
                           "status": "pending", "required": required,
                           "resolver": None})
    return lane_id, entries


DONE_STATUSES = {"complete", "completed", "done", "verified", "passed", "closed"}
MANUAL_HOLD_STATUSES = {"hold", "held", "blocked"}


def _lane_graph_isolation(current_lane_id: str, lanes: list[dict],
                          lane_results: dict[str, dict],
                          current_result: dict) -> dict:
    by_id = {lane["laneId"]: lane for lane in lanes}
    order = [lane["laneId"] for lane in lanes]
    pending = [lid for lid in order if by_id[lid]["status"] not in DONE_STATUSES]
    completed = set(order) - set(pending)
    runnable = []
    dependency_notes = []
    for lid in pending:
        lane = by_id[lid]
        res = lane_results.get(lid, {})
        deps = lane.get("dependsOn") or []
        missing = [dep for dep in deps if dep not in completed]
        manually_held = lane["status"] in MANUAL_HOLD_STATUSES
        if res.get("verdict") == "AUTO" and not missing and not manually_held:
            runnable.append(lid)
        elif missing:
            dependency_notes.append({"laneId": lid, "waitingOn": missing[:4]})
    held = [lid for lid in pending if lid not in runnable]
    repository_wide = bool(pending) and not runnable

    blocking_evidence = []
    for lid in held[:6]:
        res = lane_results.get(lid, {})
        item = {"laneId": lid, "rule": res.get("reasonCode") or "dependency-held"}
        if lid in [n.get("laneId") for n in dependency_notes]:
            note = next(n for n in dependency_notes if n["laneId"] == lid)
            item["waitingOn"] = note["waitingOn"]
        if res.get("counterexamples"):
            first = dict(res["counterexamples"][0])
            first.pop("owner", None)
            item["counterexample"] = first
        elif res.get("gates"):
            item["gates"] = res.get("gates", [])[:4]
        blocking_evidence.append(item)

    if not held:
        hold_scope = "none"
    elif len(held) == 1:
        hold_scope = "lane"
    elif repository_wide:
        hold_scope = "repository"
    else:
        hold_scope = "lanes"

    # Keep this as the same boolean contract used by codex_auto_unblock's
    # read-only resolver. The exact single question remains in the top-level
    # ASK_ONCE payload; laneIsolation only records that execution was deferred.
    first_deferred = any((lane_results.get(lid) or {}).get("verdict") == "ASK_ONCE"
                         for lid in order)

    local_fallback = any(
        any(_bool(alt.get("approved"), True)
            for alt in (lane_results.get(lid) or {}).get("alternatives", []))
        for lid in held)
    first_rule = None
    if current_result.get("verdict") != "AUTO":
        first_rule = current_result.get("reasonCode")
    if first_rule in (None, "runnable-local-default"):
        for lid in held:
            candidate = (lane_results.get(lid) or {}).get("reasonCode")
            if candidate and candidate != "runnable-local-default":
                first_rule = candidate
                break
        else:
            first_rule = "dependency-held" if held else None
    return {"holdScope": hold_scope,
            "firstBlockingRule": None if not held else first_rule,
            "blockingEvidence": blocking_evidence,
            "runnableLaneIds": runnable,
            "repositoryWideHold": repository_wide,
            "localFallbackSuggested": bool(local_fallback),
            "deferredAskOnce": first_deferred}


def decide(action: str, paths: list[str], agent: str, root: Path,
           lanes=None, lane_id: str | None = None, resolver=None,
           required: bool = True) -> dict:
    """Evaluate one atomic action plus, when supplied, its bound lane graph.

    `lanes` accepts a list (or {"lanes": [...]}) of objects with laneId/id,
    action/operation, paths/targetPaths, dependsOn/dependencies, status,
    required/essential, and optional per-lane resolver data. The pure evaluator
    performs no journaling and no network/provider calls.
    """
    root = Path(root).resolve()
    lane_id, lane_entries = _normalize_lane_entries(
        lanes, action, list(paths or []), lane_id, required)
    origin_needed = any(_depends_on_origin(lane["action"]) for lane in lane_entries)
    origin_url = sole_origin_url(root) if origin_needed else None
    lane_results = {}
    for lane in lane_entries:
        lane_resolver = lane.get("resolver")
        if lane_resolver is None:
            lane_resolver = _resolver_for_lane(resolver, lane["laneId"])
        lane_results[lane["laneId"]] = _evaluate_operation(
            lane["action"], lane["paths"], agent, root,
            resolver=lane_resolver, required=lane["required"],
            origin_url=origin_url)
    current = dict(lane_results[lane_id])
    current["laneId"] = lane_id
    current["decisionRecordVersion"] = DECISION_RECORD_VERSION
    current["laneIsolation"] = _lane_graph_isolation(
        lane_id, lane_entries, lane_results, current)
    return current


def journal_line(root: Path, task: str, verdict: str, reason: str,
                 paths: list[str]) -> str:
    text = f"SELFASK_JUDGE {verdict} | {reason} | {','.join(paths) or '-'}"
    try:
        proc = subprocess.run(
            [sys.executable, "-B", "scripts/work_journal.py", "note",
             "--root", ".", "--task", task, "--kind", "plan",
             "--text", text],
            cwd=str(root), capture_output=True, text=True, timeout=30)
        return f"journal-note exit={proc.returncode}"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"journal-note skipped:{type(exc).__name__}"


def _parse_json_option(parser, raw: str | None, name: str):
    if raw in (None, ""):
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        parser.error(f"{name} must be valid JSON: {exc.msg}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Self-Ask judge CLI: AUTO | ASK_ONCE | HOLD before any "
                    "user-facing approval quiz")
    ap.add_argument("--action", required=True,
                    help="what you intend to do, one line")
    ap.add_argument("--paths", default="",
                    help="comma-separated repo-relative paths you would touch")
    ap.add_argument("--agent", default="devin",
                    help="caller agent id for foreign-lease exclusion")
    ap.add_argument("--root", default=".")
    ap.add_argument("--task", help="also journal the verdict to this taskId")
    ap.add_argument("--question",
                    help="override the single ASK_ONCE question text")
    ap.add_argument("--lane-id", default=None,
                    help="lane id for the atomic action (default lane-1/default)")
    ap.add_argument("--lanes-json", default=None,
                    help="optional JSON list/object describing bound lanes and dependencies")
    ap.add_argument("--resolver-json", default=None,
                    help="optional read-only resolver result JSON (authorityState/evidence/alternatives)")
    ap.add_argument("--optional", action="store_true",
                    help="the operation is optional; missing authority produces HOLD instead of ASK_ONCE")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    root = Path(args.root).resolve()
    paths = [p.strip() for p in args.paths.split(",") if p.strip()]
    lanes = _parse_json_option(ap, args.lanes_json, "--lanes-json")
    resolver = _parse_json_option(ap, args.resolver_json, "--resolver-json")
    res = decide(args.action, paths, args.agent, root, lanes=lanes,
                 lane_id=args.lane_id, resolver=resolver,
                 required=not args.optional)
    if args.question and res["verdict"] == "ASK_ONCE":
        res["question"] = _redact_secret_values(args.question)
    safe_action = (
        "[REDACTED:secret-emission]"
        if "secret-emission" in (res.get("gates") or [])
        else _redact_secret_values(args.action)[:200]
    )
    payload = {"schemaVersion": SCHEMA, "generatedAtUtc": utcnow(),
                   "action": safe_action, "paths": paths,
                   "skillMirror": SKILL_REF, **res}
    jnote = None
    if args.task:
        jnote = journal_line(root, args.task, res["verdict"],
                             res["reason"], paths)
        payload["journal"] = jnote
    line = (f"SELFASK_JUDGE {res['verdict']} | {res['reason']} | "
            f"{','.join(paths) or '-'}")
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(line)
        if res["verdict"] == "ASK_ONCE":
            print("ASK_ONCE question:", res["question"])
        if res["verdict"] == "HOLD":
            print("resume:", res["resume"])
        if jnote:
            print(jnote)
    return {"AUTO": 0, "ASK_ONCE": 3, "HOLD": 4}[res["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
