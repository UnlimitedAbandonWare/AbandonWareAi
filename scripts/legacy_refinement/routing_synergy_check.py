#!/usr/bin/env python3
"""Offline static audit of model-routing and agent-scheduling synergy.

The checker scans the active Java routing/gateway/admission surface and the
Python Devin/SOL/Grok scheduling surface without importing those modules or
making network calls.  It reports four independent evidence lanes:

* gate consistency across selection, execution, admission, policy, scheduling,
  and signal-routing stages;
* duplicate/redundant model or child-agent invocation risk;
* parent-deadline inheritance risk for fallback or child work;
* 401/403/429 non-retry compliance.

Findings are static risks, not proof of runtime failure.  Exit 0 means the
report was produced; use the finding list and scores for judgment.
"""
from __future__ import annotations

import argparse
import ast
from collections import defaultdict
from dataclasses import dataclass
import io
import json
from pathlib import Path
import re
import sys
import tokenize

SCHEMA = "awx.routing-synergy-check.v1"
MAX_FILE_BYTES = 2_000_000
MAX_SNIPPET = 160

# Curated active routing/scheduling seams.  The Java prefixes catch the routing
# package and gateway package; the Python list stays explicit so similarly
# named benchmark/probe scripts do not become accidental product evidence.
CORE_JAVA_PATHS = (
    "main/java/ai/abandonware/nova/orch/aop/LlmRouterAspect.java",
    "main/java/ai/abandonware/nova/orch/timebudget/TimeBudgetGuard.java",
    "main/java/ai/abandonware/nova/orch/zero100/Zero100BranchScheduler.java",
    "main/java/com/example/lms/llm/DynamicChatModelFactory.java",
    "main/java/com/example/lms/llm/ModelRuntimeHealthTracker.java",
    "main/java/com/example/lms/llm/TimedChatModelCaller.java",
    "main/java/com/example/lms/infrastructure/llm/ModelRouter.java",
)
JAVA_SCOPED_PREFIXES = (
    "main/java/ai/abandonware/nova/orch/router/",
    "main/java/com/example/lms/routing/",
    "main/java/com/example/lms/llm/gateway/",
)
CORE_PYTHON_PATHS = (
    "scripts/devin_orch_router.py",
    "scripts/subagent_router.py",
    "scripts/orchestra_route.py",
    "scripts/orch/dyn/hybrid_router.py",
    "scripts/orch/dyn/adaptive_allocator.py",
    "scripts/devin_fleet_orchestrate.py",
    "scripts/devin_fleet_progress.py",
    "scripts/devin_task_orchestrate.py",
    "scripts/sol62_fallback_executor.py",
    "scripts/central_exec_coordinator.py",
    "scripts/cli_subagent_interface.py",
    "scripts/devin_free_model_policy.py",
    "scripts/grok_cli_policy.py",
)

GATE_PATTERNS = {
    "route_eligibility": (
        r"\beligible\b", r"\beligibility\b", r"routeBlocking\s*\(",
        r"supports_edit\b", r"manual_only\b", r"isEnabled\s*\(",
    ),
    "admission_capacity": (
        r"\btryAcquire\s*\(", r"\bsaturated\s*\(", r"admitSlots\b",
        r"availableWorkerSlots\b", r"\boccupied\b", r"\bheadroom\b",
        r"maxConcurrent\b", r"in_flight\b", r"active_claims\b",
    ),
    "fallback_control": (
        r"\bfallback\b", r"\bfailover\b", r"usedRoutes\b", r"route_cycle\b",
        r"_CAPABILITY_FALLBACKS\b", r"fallback_candidates\b", r"retrySignalCreated\b",
    ),
    "auth_rate_limit": (
        r"(?<!\d)401(?!\d)", r"(?<!\d)403(?!\d)", r"(?<!\d)429(?!\d)",
        r"AUTH_MISSING\b", r"AUTH_ERROR\b", r"RATE_LIMIT(?:_COOLDOWN)?\b",
        r"auth_blocked\b", r"auth_failed\b", r"rate_limited\b", r"\bquota\b",
    ),
    "deadline_budget": (
        r"TimeBudgetContext\b", r"remainingMillis\s*\(", r"parentDeadline\b",
        r"parent_deadline\b", r"\bdeadline\b", r"\btimeout\b", r"\bbudget\b",
    ),
    "local_remote_split": (
        r"\bollama\b", r"ollama_3090\b", r"\blocal\b", r"\bremote\b",
        r"\bcloud\b", r"\bopenai\b", r"\boauth\b", r"\bdevin\b",
        r"\bsol\b", r"\bgrok\b", r"\bjunie\b",
    ),
    "invocation_dedup": (
        r"usedRoutes\b", r"route_cycle\b", r"attemptedProviders\b",
        r"limitRequestInferenceAttempts\b", r"\bdedup\w*\b", r"\bidempot\w*\b",
        r"\bin_flight\b", r"\bseen\b", r"\bclaim\w*\b", r"\blease\b",
    ),
}
GATE_REGEXES = {
    family: tuple(re.compile(pattern, re.I) for pattern in patterns)
    for family, patterns in GATE_PATTERNS.items()
}

REQUIRED_GATE_COVERAGE = {
    "java-selection": {"route_eligibility", "auth_rate_limit", "local_remote_split"},
    "java-execution": {"fallback_control", "auth_rate_limit", "deadline_budget", "invocation_dedup"},
    "java-admission": {"admission_capacity", "deadline_budget", "local_remote_split"},
    "python-policy": {"route_eligibility", "auth_rate_limit", "local_remote_split", "fallback_control"},
    "python-scheduling": {"admission_capacity", "auth_rate_limit", "deadline_budget", "local_remote_split"},
    "python-signal": {"auth_rate_limit", "fallback_control"},
}

STATUS_RE = re.compile(
    r"(?<!\d)(401|403|429)(?!\d)|AUTH_MISSING|AUTH_ERROR|RATE_LIMIT(?:_COOLDOWN)?|"
    r"auth_failed|authBlocked|auth_blocked|rate_limited|in_cooldown|\bquota\b",
    re.I,
)
NEGATED_RETRY_RE = re.compile(
    r"(?:never|no|non[-_ ]?|without|stop|forbid\w*|prohibit\w*|not).{0,45}\bretry\w*\b|"
    r"\b(?:stop_)?no[-_ ]?retry\w*\b|\bnon[-_ ]?retry\w*\b",
    re.I,
)
RETRY_RISK_RE = re.compile(
    r"sameRouteRetries|same_route_retry|\bretrying\b|\bretry\s*\(|\bretry_attempt\b|"
    r"\bretryCount\b|\bmaxRetries\b|\bresubmit\b|\brequeue\b|\breattempt\b",
    re.I,
)
PROTECTIVE_RE = re.compile(
    r"\bno[-_ ]?retry\b|\bnon[-_ ]?retry\b|never.{0,35}\bretry\b|\bstop\b|"
    r"auth_demote\b|\bdemote\b|\bcooldown\b|\bpark\b|routeBlocking\b|\bblocked\b|"
    r"terminalFailure\b|\bthrow\b|\braise\b|return\s+None|ASK_USER\b|\bquestion\b|"
    r"\bskip\b|\bcircuit\b|FAIL closed|fail.closed",
    re.I,
)
REROUTE_RE = re.compile(r"\bfallback\b|\bfailover\b|\bhandoff\b|next\s+(?:provider|route)", re.I)

JAVA_INVOCATION_RE = re.compile(
    r"\binvokeModel\s*\(|\bmodel\.chat\s*\(|\bchatModel\.chat\s*\(|\.doChat\s*\(|\.generate\s*\(",
    re.I,
)
PY_INVOCATION_RE = re.compile(
    r"\bsubprocess\.run\s*\(|\brun_tool\s*\(|\brun_subagent\s*\(|"
    r"\bcreate(?:_child)?_session\s*\(|\blaunch\w*(?:devin|agent|worker|session)\w*\s*\(|"
    r"\binvoke\w*(?:model|agent)\w*\s*\(|\.chat\s*\(",
    re.I,
)
DEDUP_GUARD_RE = re.compile(
    r"usedRoutes\b|route_cycle\b|attemptedProviders\b|limitRequestInferenceAttempts\b|"
    r"maxFallbackCalls\b|attempt_limit\b|\bdedup\w*\b|\bidempot\w*\b|\bin_flight\b|"
    r"active_claims\b|\bseen\b|\blease\b|\bclaim\w*\b|already(?:Running|InFlight)",
    re.I,
)
LOOP_RE = re.compile(r"\b(?:for|while)\b")
FIXED_TIMEOUT_RE = re.compile(r"\btimeout\s*=\s*(\d+(?:\.\d+)?)\b")
JAVA_TIMEOUT_RE = re.compile(
    r"Duration\.of(?:Millis|Seconds|Minutes)\s*\(\s*\d|\.timeout\s*\(\s*Duration\.of",
    re.I,
)
FRESH_BUDGET_RE = re.compile(
    r"new\s+(?:[\w.]+\.)?TimeBudget\s*\(|TimeBudget\.untilNanoDeadline\s*\(\s*System\.nanoTime\s*\(\s*\)\s*\+",
    re.I,
)
PARENT_GUARD_RE = re.compile(
    r"TimeBudgetContext\.get|remainingMillis\s*\(|cappedTo\s*\(|parentDeadline\b|parent_deadline\b|"
    r"\bremaining(?:Ms)?\b|\binitialBudget\b|\brequestBudget\b|Math\.min\s*\(|\bmin\s*\(",
    re.I,
)
LOCAL_RE = re.compile(
    r"\bollama\b|ollama_3090|local[-_ ]?(?:model|llm|inference|route|ollama)|LocalModel|localEndpoint",
    re.I,
)
REMOTE_RE = re.compile(
    r"\bopenai\b|\bgemini\b|\bcloud\b|\boauth\b|\bdevin\b|swe-2|gpt-|sol-6|\bsol\b|"
    r"\bgrok\b|\bjunie\b|remote[-_ ]?(?:model|provider|api|route)",
    re.I,
)


@dataclass(frozen=True)
class SourceModule:
    rel: str
    language: str
    stage: str
    text: str
    code: str
    lines: tuple[str, ...]
    code_lines: tuple[str, ...]


def _norm_rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _blank_range(chars: list[str], start: int, end: int) -> None:
    for idx in range(start, min(end, len(chars))):
        if chars[idx] not in "\r\n":
            chars[idx] = " "


def strip_java_comments(text: str) -> str:
    """Blank Java // and /* */ comments while preserving offsets and newlines."""
    chars = list(text)
    i = 0
    quote = ""
    escaped = False
    while i < len(chars):
        ch = chars[i]
        nxt = chars[i + 1] if i + 1 < len(chars) else ""
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = ""
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
            i += 1
            continue
        if ch == "/" and nxt == "/":
            start = i
            while i < len(chars) and chars[i] not in "\r\n":
                i += 1
            _blank_range(chars, start, i)
            continue
        if ch == "/" and nxt == "*":
            start = i
            i += 2
            while i + 1 < len(chars) and not (chars[i] == "*" and chars[i + 1] == "/"):
                i += 1
            end = min(len(chars), i + 2)
            _blank_range(chars, start, end)
            i = end
            continue
        i += 1
    return "".join(chars)


def strip_python_comments(text: str) -> str:
    """Blank Python comments and no-op docstrings while preserving line offsets."""
    chars = list(text)
    physical_lines = text.splitlines(keepends=True)
    line_offsets = [0]
    for match in re.finditer("\n", text):
        line_offsets.append(match.end())

    def offset(pos: tuple[int, int]) -> int:
        line, col = pos
        if line - 1 >= len(line_offsets):
            return len(chars)
        return min(len(chars), line_offsets[line - 1] + col)

    def ast_offset(pos: tuple[int, int]) -> int:
        """Convert AST's UTF-8 byte column to a Python character offset."""
        line, byte_col = pos
        if line - 1 >= len(line_offsets) or line - 1 >= len(physical_lines):
            return len(chars)
        prefix = physical_lines[line - 1].encode("utf-8", errors="replace")[:byte_col]
        col = len(prefix.decode("utf-8", errors="ignore"))
        return min(len(chars), line_offsets[line - 1] + col)

    try:
        tokens = tokenize.generate_tokens(io.StringIO(text).readline)
        for tok in tokens:
            if tok.type == tokenize.COMMENT:
                _blank_range(chars, offset(tok.start), offset(tok.end))
    except (tokenize.TokenError, IndentationError, SyntaxError, ValueError):
        # The scanner must remain total even for a partially edited fixture.
        return re.sub(r"(?m)#.*$", "", text)

    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return "".join(chars)
    for node in ast.walk(tree):
        value = getattr(node, "value", None)
        if isinstance(node, ast.Expr) and isinstance(value, ast.Constant) and isinstance(value.value, str):
            _blank_range(
                chars,
                ast_offset((value.lineno, value.col_offset)),
                ast_offset((value.end_lineno, value.end_col_offset)),
            )
    return "".join(chars)


def classify_stage(rel: str, language: str) -> str:
    lower = rel.lower()
    name = lower.rsplit("/", 1)[-1]
    if language == "java":
        if "localmodeladmission" in name or "timebudget" in name or "modelruntimehealthtracker" in name or "zero100branchscheduler" in name:
            return "java-admission"
        if "/gateway/" in lower or "fallback" in name or "timedchatmodelcaller" in name:
            return "java-execution"
        return "java-selection"
    if name in {
        "hybrid_router.py", "adaptive_allocator.py", "devin_fleet_orchestrate.py",
        "devin_fleet_progress.py", "devin_task_orchestrate.py", "sol62_fallback_executor.py",
        "central_exec_coordinator.py",
    }:
        return "python-scheduling"
    if name == "orchestra_route.py":
        return "python-signal"
    return "python-policy"


def read_module(root: Path, path: Path) -> SourceModule | None:
    try:
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            return None
        raw = path.read_bytes()
        text = raw.decode("utf-8", errors="replace")
    except OSError:
        return None
    rel = _norm_rel(path, root)
    language = "java" if path.suffix == ".java" else "python"
    code = strip_java_comments(text) if language == "java" else strip_python_comments(text)
    return SourceModule(
        rel=rel,
        language=language,
        stage=classify_stage(rel, language),
        text=text,
        code=code,
        lines=tuple(text.splitlines()),
        code_lines=tuple(code.splitlines()),
    )


def discover_modules(root: Path) -> list[SourceModule]:
    root = root.resolve()
    candidates: dict[str, Path] = {}
    for rel in CORE_JAVA_PATHS + CORE_PYTHON_PATHS:
        path = root / rel
        if path.is_file():
            candidates[rel] = path

    java_root = root / "main" / "java"
    if java_root.is_dir():
        for path in sorted(java_root.rglob("*.java")):
            try:
                rel = _norm_rel(path, root)
            except ValueError:
                continue
            if rel.startswith(JAVA_SCOPED_PREFIXES):
                candidates.setdefault(rel, path)

    modules = []
    for rel in sorted(candidates):
        module = read_module(root, candidates[rel])
        if module is not None:
            modules.append(module)
    return modules


def window(lines: tuple[str, ...], index: int, radius: int = 4) -> str:
    return "\n".join(lines[max(0, index - radius): index + radius + 1])


def gate_coverage(module: SourceModule) -> dict[str, bool]:
    return {
        family: any(regex.search(module.code) for regex in regexes)
        for family, regexes in GATE_REGEXES.items()
    }


def normalize_status(match: str) -> str:
    value = match.lower()
    if value in {"401", "403"} or "auth" in value or value == "quota":
        return "auth"
    return "rate_limit"


def status_action(lines: tuple[str, ...], index: int) -> str:
    context = window(lines, index, 4)
    compact = context.lower().replace("retryafter", "")
    loop_continue = bool(LOOP_RE.search(context) and re.search(r"\bcontinue\s*;", context))
    loop_repeats_child = False
    line = lines[index].strip() if index < len(lines) else ""
    if LOOP_RE.search(line):
        lookahead = "\n".join(lines[index:index + 7])
        loop_repeats_child = bool(PY_INVOCATION_RE.search(lookahead) or JAVA_INVOCATION_RE.search(lookahead))
    retry_risk = bool(RETRY_RISK_RE.search(compact)) or loop_continue or loop_repeats_child
    if retry_risk and not NEGATED_RETRY_RE.search(context):
        return "retry"
    if PROTECTIVE_RE.search(context):
        return "protective"
    if REROUTE_RE.search(context):
        return "reroute"
    return "observe"


def scan_status_actions(modules: list[SourceModule]) -> list[dict]:
    entries = []
    seen = set()
    for module in modules:
        for index, line in enumerate(module.code_lines):
            matches = list(STATUS_RE.finditer(line))
            if not matches:
                continue
            action = status_action(module.code_lines, index)
            statuses = sorted({normalize_status(match.group(0)) for match in matches})
            for status in statuses:
                key = (module.rel, index + 1, status, action)
                if key in seen:
                    continue
                seen.add(key)
                entries.append({
                    "file": module.rel,
                    "line": index + 1,
                    "language": module.language,
                    "stage": module.stage,
                    "status": status,
                    "action": action,
                })
    return entries


def add_finding(findings: list[dict], seen: set[tuple], finding_id: str, severity: str,
                file: str | None, line: int | None, detail: str) -> None:
    key = (finding_id, file, line, detail)
    if key in seen:
        return
    seen.add(key)
    evidence = file or "repository"
    if file and line:
        evidence = f"{file}:{line}"
    findings.append({
        "id": finding_id,
        "severity": severity,
        "file": file,
        "line": line,
        "evidence": evidence,
        "detail": detail,
    })


def analyze_nonretry(entries: list[dict], findings: list[dict], seen: set[tuple]) -> dict:
    retry_entries = [entry for entry in entries if entry["action"] == "retry"]
    protective_entries = [entry for entry in entries if entry["action"] == "protective"]
    auth_retry = [entry for entry in retry_entries if entry["status"] == "auth"]
    rate_retry = [entry for entry in retry_entries if entry["status"] == "rate_limit"]
    for entry in auth_retry:
        add_finding(
            findings, seen, "nonretry.auth-retry", "high", entry["file"], entry["line"],
            "401/403-class auth rejection appears to re-enter the same invocation path; policy requires stop/no-retry",
        )
    for entry in rate_retry:
        add_finding(
            findings, seen, "nonretry.rate-limit-retry", "medium", entry["file"], entry["line"],
            "429/rate-limit handling appears to retry or loop the same invocation instead of only cooling down or stopping",
        )
    score = 100.0 - 30.0 * len(auth_retry) - 15.0 * len(rate_retry)
    score += min(10.0, len(protective_entries) * 0.5)
    score = max(0.0, min(100.0, score))
    return {
        "score": round(score, 2),
        "statusSignalCount": len(entries),
        "protectedSignalCount": len(protective_entries),
        "retryRiskCount": len(retry_entries),
        "authRetryViolationCount": len(auth_retry),
        "rateLimitRetryRiskCount": len(rate_retry),
        "actions": entries,
    }


def invocation_surface(line: str, language: str) -> str:
    if language == "java":
        match = re.search(r"\b(invokeModel|model\.chat|chatModel\.chat|doChat|generate)\s*\(", line, re.I)
    else:
        match = re.search(
            r"\b(subprocess\.run|run_tool|run_subagent|create(?:_child)?_session|launch\w*|invoke\w*|chat)\s*\(",
            line,
            re.I,
        )
    return (match.group(1).lower() if match else "unknown")


def scan_invocations(modules: list[SourceModule], findings: list[dict], seen: set[tuple]) -> dict:
    per_module = []
    total_sites = 0
    guarded_duplicates = 0
    unguarded_loop = 0
    unguarded_repeat = 0
    retrying_unguarded = 0
    for module in modules:
        regex = JAVA_INVOCATION_RE if module.language == "java" else PY_INVOCATION_RE
        sites = []
        for index, line in enumerate(module.code_lines):
            if not regex.search(line):
                continue
            lookback = "\n".join(module.code_lines[max(0, index - 8):index + 1])
            surface = invocation_surface(line, module.language)
            sites.append({
                "line": index + 1,
                "surface": surface,
                "inLoop": bool(LOOP_RE.search(lookback)),
                "retryContext": bool(re.search(r"\bretry\b|\bfallback\b|\bcatch\b|\bcontinue\s*;", lookback, re.I)),
            })
        if not sites:
            continue
        total_sites += len(sites)
        counts = defaultdict(int)
        for site in sites:
            counts[site["surface"]] += 1
        guarded = bool(DEDUP_GUARD_RE.search(module.code))
        duplicate_surfaces = sorted(surface for surface, count in counts.items() if count > 1)
        module_loop = [site for site in sites if site["inLoop"]]
        module_retry = [site for site in sites if site["retryContext"]]
        if duplicate_surfaces and guarded:
            guarded_duplicates += sum(counts[surface] - 1 for surface in duplicate_surfaces)
        flagged_loop = False
        flagged_repeat = False
        flagged_retry = False
        for site in sites:
            if site["inLoop"] and not guarded and not flagged_loop:
                flagged_loop = True
                unguarded_loop += 1
                add_finding(
                    findings, seen, "duplicate.unguarded-loop-invocation", "high", module.rel, site["line"],
                    "model/child invocation is inside a loop without a visible route-cycle, idempotency, claim, or in-flight guard",
                )
            if site["retryContext"] and not guarded and not flagged_retry:
                flagged_retry = True
                retrying_unguarded += 1
                add_finding(
                    findings, seen, "duplicate.retrying-invocation", "medium", module.rel, site["line"],
                    "fallback/retry context can repeat an invocation without a visible deduplication or attempt-budget guard",
                )
        if duplicate_surfaces and not guarded and not flagged_repeat:
            flagged_repeat = True
            unguarded_repeat += 1
            first = next(site for site in sites if site["surface"] in duplicate_surfaces)
            add_finding(
                findings, seen, "duplicate.unguarded-repeat-invocation", "medium", module.rel, first["line"],
                "same invocation surface appears multiple times without an explicit dedup/cycle guard",
            )
        per_module.append({
            "file": module.rel,
            "language": module.language,
            "stage": module.stage,
            "invocationSites": len(sites),
            "surfaces": dict(sorted(counts.items())),
            "duplicateSurfaces": duplicate_surfaces,
            "loopSites": len(module_loop),
            "retryContextSites": len(module_retry),
            "dedupGuard": guarded,
        })
    risk = min(100.0, 25.0 * unguarded_loop + 12.0 * unguarded_repeat + 10.0 * retrying_unguarded)
    if risk == 0.0 and guarded_duplicates:
        risk = min(8.0, guarded_duplicates * 1.0)
    level = "high" if risk >= 50 else "medium" if risk >= 15 else "low" if risk else "none"
    return {
        "riskScore": round(risk, 2),
        "riskLevel": level,
        "invocationSiteCount": total_sites,
        "guardedDuplicateCount": guarded_duplicates,
        "unguardedLoopInvocationCount": unguarded_loop,
        "unguardedRepeatModuleCount": unguarded_repeat,
        "unguardedRetryContextModuleCount": retrying_unguarded,
        "modules": per_module,
    }


def nearby_parent_guard(lines: tuple[str, ...], index: int, radius: int = 8) -> bool:
    return bool(PARENT_GUARD_RE.search(window(lines, index, radius)))


def scan_deadline_risks(modules: list[SourceModule], findings: list[dict], seen: set[tuple]) -> dict:
    risks = []
    guarded_modules = 0
    for module in modules:
        module_guarded = bool(re.search(
            r"TimeBudgetContext\.get|remainingMillis\s*\(|parentDeadline\b|parent_deadline\b|remaining\b",
            module.code,
            re.I,
        ))
        if module_guarded:
            guarded_modules += 1
        fresh_seen = False
        fixed_seen = False
        for index, line in enumerate(module.code_lines):
            if FRESH_BUDGET_RE.search(line):
                if not nearby_parent_guard(module.code_lines, index, 9) and not fresh_seen:
                    fresh_seen = True
                    risks.append({"severity": "high", "file": module.rel, "line": index + 1})
                    add_finding(
                        findings, seen, "deadline.fresh-child-budget", "high", module.rel, index + 1,
                        "child/fallback work creates a fresh time budget without visible parent remaining-time cap",
                    )
            fixed = bool(JAVA_TIMEOUT_RE.search(line) if module.language == "java" else FIXED_TIMEOUT_RE.search(line))
            if fixed and not nearby_parent_guard(module.code_lines, index, 8) and not fixed_seen:
                fixed_seen = True
                risks.append({"severity": "medium", "file": module.rel, "line": index + 1})
                add_finding(
                    findings, seen, "deadline.unbounded-fixed-timeout", "medium", module.rel, index + 1,
                    "fixed child timeout is not visibly bounded by a parent deadline/remaining budget",
                )
            if module.language == "python" and re.search(r"\b(?:deadline|timeout)\s*=\s*time\.(?:time|monotonic)\s*\(\s*\)\s*\+", line):
                if not nearby_parent_guard(module.code_lines, index, 8):
                    risks.append({"severity": "high", "file": module.rel, "line": index + 1})
                    add_finding(
                        findings, seen, "deadline.reset-child-deadline", "high", module.rel, index + 1,
                        "child deadline is reset from local now instead of inherited/capped from the parent deadline",
                    )
    penalty = sum(18.0 if risk["severity"] == "high" else 10.0 for risk in risks)
    score = max(0.0, 100.0 - penalty)
    return {
        "score": round(score, 2),
        "deadlineGuardedModuleCount": guarded_modules,
        "riskCount": len(risks),
        "risks": risks,
    }


def analyze_gates(modules: list[SourceModule], entries: list[dict], findings: list[dict], seen: set[tuple]) -> dict:
    by_stage: dict[str, list[SourceModule]] = defaultdict(list)
    coverage_by_module = {}
    for module in modules:
        by_stage[module.stage].append(module)
        coverage_by_module[module.rel] = gate_coverage(module)

    stage_coverage = {}
    coverage_ratios = []
    gap_count = 0
    for stage in sorted(by_stage):
        union = {family: False for family in GATE_PATTERNS}
        for module in by_stage[stage]:
            for family, present in coverage_by_module[module.rel].items():
                union[family] = union[family] or present
        required = sorted(REQUIRED_GATE_COVERAGE.get(stage, set()))
        missing = [family for family in required if not union.get(family)]
        covered = [family for family in required if union.get(family)]
        ratio = len(covered) / len(required) if required else 1.0
        coverage_ratios.append(ratio)
        stage_coverage[stage] = {
            "moduleCount": len(by_stage[stage]),
            "requiredFamilies": required,
            "coveredFamilies": covered,
            "missingFamilies": missing,
            "coverageRatio": round(ratio, 4),
            "families": sorted(family for family, present in union.items() if present),
        }
        if missing:
            gap_count += 1
            first = by_stage[stage][0]
            add_finding(
                findings, seen, "gate.coverage-gap", "medium", first.rel, None,
                f"{stage} lacks static gate coverage for: {', '.join(missing)}",
            )

    protection = defaultdict(lambda: defaultdict(set))
    retries = defaultdict(lambda: defaultdict(set))
    for entry in entries:
        if entry["action"] in {"protective", "reroute"}:
            protection[entry["language"]][entry["status"]].add(entry["stage"])
        elif entry["action"] == "retry":
            retries[entry["language"]][entry["status"]].add(entry["stage"])
    divergence_count = 0
    for status in ("auth", "rate_limit"):
        java_protected = bool(protection["java"][status])
        python_protected = bool(protection["python"][status])
        if java_protected != python_protected and not retries["java"][status] and not retries["python"][status]:
            divergence_count += 1
            add_finding(
                findings, seen, "gate.status-protection-divergence", "medium", None, None,
                f"{status} protective routing evidence exists in only one language surface "
                f"(java={java_protected}, python={python_protected})",
            )

    overlaps = defaultdict(set)
    for module in modules:
        for family, present in coverage_by_module[module.rel].items():
            if present:
                overlaps[family].add(module.stage)
    overlapping_families = {
        family: sorted(stages) for family, stages in sorted(overlaps.items()) if len(stages) > 1
    }
    mean_ratio = sum(coverage_ratios) / len(coverage_ratios) if coverage_ratios else 0.0
    score = max(0.0, min(100.0, 100.0 * mean_ratio - 8.0 * divergence_count - 3.0 * gap_count))
    return {
        "score": round(score, 2),
        "consistent": divergence_count == 0 and gap_count == 0,
        "stageCoverage": stage_coverage,
        "overlappingFamilies": overlapping_families,
        "divergenceCount": divergence_count,
        "coverageGapCount": gap_count,
        "meanRequiredCoverage": round(mean_ratio, 4),
    }


def severity_weight(severity: str) -> float:
    return {"high": 8.0, "medium": 4.0, "low": 1.0}.get(severity, 0.0)


def module_language_signals(modules: list[SourceModule]) -> dict:
    out = {}
    for language in ("java", "python"):
        subset = [module for module in modules if module.language == language]
        coordinated = 0
        for module in subset:
            coverage = gate_coverage(module)
            coordination_families = (
                "fallback_control", "admission_capacity", "deadline_budget",
                "auth_rate_limit", "invocation_dedup",
            )
            if sum(bool(coverage[family]) for family in coordination_families) >= 3:
                coordinated += 1
        out[language] = {
            "moduleCount": len(subset),
            "localSignalModules": sum(bool(LOCAL_RE.search(module.code)) for module in subset),
            "remoteSignalModules": sum(bool(REMOTE_RE.search(module.code)) for module in subset),
            "coordinatedModules": coordinated,
        }
    return out


def language_required_coverage(modules: list[SourceModule], language: str) -> float:
    subset = [module for module in modules if module.language == language]
    if not subset:
        return 0.0
    stages = {module.stage for module in subset}
    required = set()
    for stage in stages:
        required.update(REQUIRED_GATE_COVERAGE.get(stage, set()))
    if not required:
        return 1.0
    union = set()
    for module in subset:
        union.update(family for family, present in gate_coverage(module).items() if present)
    return len(required & union) / len(required)


def synergy_scores(modules: list[SourceModule], findings: list[dict]) -> dict:
    signals = module_language_signals(modules)
    by_language_findings = {"java": [], "python": []}
    for finding in findings:
        file = finding.get("file") or ""
        language = "java" if file.endswith(".java") else "python" if file.endswith(".py") else None
        if language:
            by_language_findings[language].append(finding)
    scores = {}
    for language in ("java", "python"):
        sig = signals[language]
        if not sig["moduleCount"]:
            scores[language] = 0.0
            continue
        has_local = sig["localSignalModules"] > 0
        has_remote = sig["remoteSignalModules"] > 0
        base = 35.0 if has_local and has_remote else 10.0 if has_local or has_remote else 0.0
        coverage_component = 30.0 * language_required_coverage(modules, language)
        coordination_component = 25.0 * min(1.0, sig["coordinatedModules"] / 2.0)
        penalty = min(30.0, sum(severity_weight(item["severity"]) for item in by_language_findings[language]))
        scores[language] = round(max(0.0, min(100.0, base + coverage_component + coordination_component - penalty)), 2)
    total_modules = sum(signals[language]["moduleCount"] for language in ("java", "python"))
    overall = 0.0
    if total_modules:
        overall = sum(scores[language] * signals[language]["moduleCount"] for language in ("java", "python")) / total_modules
    return {
        "java": scores["java"],
        "python": scores["python"],
        "overall": round(overall, 2),
        "localSignalModules": {language: signals[language]["localSignalModules"] for language in ("java", "python")},
        "remoteSignalModules": {language: signals[language]["remoteSignalModules"] for language in ("java", "python")},
        "coordinatedModules": {language: signals[language]["coordinatedModules"] for language in ("java", "python")},
    }


def sort_findings(findings: list[dict]) -> list[dict]:
    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    return sorted(
        findings,
        key=lambda item: (
            order.get(item["severity"], 9),
            item.get("file") or "",
            item.get("line") or 0,
            item["id"],
        ),
    )


def evaluate(root: Path | str) -> dict:
    root = Path(root).resolve()
    modules = discover_modules(root)
    findings: list[dict] = []
    seen: set[tuple] = set()

    status_entries = scan_status_actions(modules)
    nonretry = analyze_nonretry(status_entries, findings, seen)
    gates = analyze_gates(modules, status_entries, findings, seen)
    duplicate = scan_invocations(modules, findings, seen)
    deadline = scan_deadline_risks(modules, findings, seen)

    # A same-route retry is both a non-retry compliance concern and duplicate-call evidence.
    retry_signal_count = nonretry["retryRiskCount"]
    duplicate["sameRouteRetrySignalCount"] = retry_signal_count
    if retry_signal_count:
        duplicate["riskScore"] = round(min(100.0, duplicate["riskScore"] + 10.0 * retry_signal_count), 2)
        duplicate["riskLevel"] = (
            "high" if duplicate["riskScore"] >= 50 else
            "medium" if duplicate["riskScore"] >= 15 else
            "low" if duplicate["riskScore"] else "none"
        )

    findings = sort_findings(findings)
    synergy = synergy_scores(modules, findings)
    severity_counts = defaultdict(int)
    for finding in findings:
        severity_counts[finding["severity"]] += 1
    files_java = sum(module.language == "java" for module in modules)
    files_python = sum(module.language == "python" for module in modules)
    return {
        "schemaVersion": SCHEMA,
        "mode": "static-offline",
        "root": str(root),
        "scanSurface": {
            "javaPrefixes": list(JAVA_SCOPED_PREFIXES),
            "javaCorePaths": list(CORE_JAVA_PATHS),
            "pythonCorePaths": list(CORE_PYTHON_PATHS),
        },
        "modules": [module.rel for module in modules],
        "filesScanned": {"java": files_java, "python": files_python, "total": len(modules)},
        "gateConsistency": gates,
        "duplicateCallRisk": duplicate,
        "parentDeadlineCompliance": deadline,
        "nonRetryCompliance": nonretry,
        "synergyScores": synergy,
        "findings": findings,
        "summary": {
            "findingCount": len(findings),
            "high": severity_counts["high"],
            "medium": severity_counts["medium"],
            "low": severity_counts["low"],
            "info": severity_counts["info"],
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="repository root or fixture tree (default: cwd)")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    root = Path(args.root)
    if not root.is_dir():
        print(f"ERROR root-not-a-directory:{root}", file=sys.stderr)
        return 2
    report = evaluate(root)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print(
            "routing synergy: overall={overall:.1f} java={java:.1f} python={python:.1f} "
            "gate={gate:.1f} duplicateRisk={dup:.1f} deadline={deadline:.1f} nonRetry={nonretry:.1f}".format(
                overall=report["synergyScores"]["overall"],
                java=report["synergyScores"]["java"],
                python=report["synergyScores"]["python"],
                gate=report["gateConsistency"]["score"],
                dup=report["duplicateCallRisk"]["riskScore"],
                deadline=report["parentDeadlineCompliance"]["score"],
                nonretry=report["nonRetryCompliance"]["score"],
            )
        )
        print(
            "findings={count} high={high} medium={medium} files={files}".format(
                count=report["summary"]["findingCount"],
                high=report["summary"]["high"],
                medium=report["summary"]["medium"],
                files=report["filesScanned"]["total"],
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
