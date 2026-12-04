#!/usr/bin/env python3
"""devin_search_plugin.py — Unified Search Plugin Bridge for Devin & Multi-Agent Swarms.

Seamlessly bridges:
  1. Exa AI Search (AI-native neural web & code search via Exa API / MCP)
  2. Gemini Search Grounding (via scripts/gemini_search_worker.py with Google Search grounding)
  3. UAW Multi-Plate Routing (W1_AUTH > W2_FRESH > W3_TECH > W4_LOCAL)

Features:
  - Zero-friction auto-fallback: If EXA_API_KEY is available, queries Exa; otherwise uses Google Search Grounding.
  - Zero-secrets guard: Never logs, outputs, or writes API keys or auth headers.
  - UAW plate routing: AUTO resolves via devin_agy.classify_plate; W4_LOCAL never
    leaves the repository (no external calls); W2_FRESH pins a 365-day Exa
    recency window; W3_TECH/code-search pins the GitHub lane.
  - Provider error classification: auth/rate_limit/timeout/network/empty/missing_key
    reasons surface in providerErrors and evidence (no silent fallbacks).
  - Unified result cache (var/devin-search-cache, 24h TTL, success-verdict only)
    on top of the Gemini worker's own card cache.
  - --dry-run emits the resolved route plan with zero outbound calls.
  - Generates verifiable evidence receipts under data/agent-handoff/devin-search/.
  - JSON and human-readable output formats for both CLI and agent consumption.

Usage:
  python -B scripts/devin_search_plugin.py status
  python -B scripts/devin_search_plugin.py research --query "Python subprocess timeout"
  python -B scripts/devin_search_plugin.py search "Spring Boot 3.4 DevTools auto reload"
  python -B scripts/devin_search_plugin.py search "Meta Ray-Ban Display CSS limits" --plate W3_TECH
  python -B scripts/devin_search_plugin.py search "local file layout" --plate W4_LOCAL
  python -B scripts/devin_search_plugin.py search "release notes" --plate W2_FRESH --dry-run
  python -B scripts/devin_search_plugin.py code-search "LangChain4j OllamaChatModel streaming"
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
HANDOFF_DIR = REPO_ROOT / "data" / "agent-handoff" / "devin-search"
GEMINI_SEARCH_SCRIPT = REPO_ROOT / "scripts" / "gemini_search_worker.py"
CODEX_CONFIG = Path.home() / ".codex" / "config.toml"
CACHE_DIR = REPO_ROOT / "var" / "devin-search-cache"

EXA_API_URL = "https://api.exa.ai/search"
EXA_TIMEOUT_SEC = 20
GEMINI_WORKER_TIMEOUT_SEC = 45
CACHE_TTL_S = 24 * 3600
FRESH_WINDOW_DAYS = 365
SCHEMA = "awx.devin-search-plugin.v1"

SUCCESS_PROVIDERS = {"exa_api", "gemini_google_search"}

DEFAULT_RESEARCH_MODEL = "swe-2-1-max"
LEGACY_RESEARCH_MODELS = frozenset({"swe-2-max", "swe-2-flash-max"})
ALLOWED_RESEARCH_MODELS = frozenset({DEFAULT_RESEARCH_MODEL, *LEGACY_RESEARCH_MODELS})
BLOCKED_RESEARCH_MODEL_RE = re.compile(r"(?:lightning|ultrafast|\bfast\b|--cloud|\bcloud\b|paid)", re.I)
RESEARCH_MODEL_ENV = "DEVIN_SEARCH_RESEARCH_MODEL"


def _managed_research_model() -> str:
    """Resolve the managed Devin Free model; fail closed to the current Free default."""
    try:
        try:
            from devin_free_model_policy import managed_model_id
        except ImportError:
            from scripts.devin_free_model_policy import managed_model_id
        model = managed_model_id()
    except Exception:
        model = None
    return model if model in ALLOWED_RESEARCH_MODELS else DEFAULT_RESEARCH_MODEL


def resolve_research_model(explicit_model: Optional[str] = None) -> str:
    """Return the managed Free default or a validated explicit legacy switchback."""
    candidate = explicit_model if explicit_model is not None else os.environ.get(RESEARCH_MODEL_ENV, "")
    candidate = candidate.strip().lower()
    if not candidate:
        return _managed_research_model()
    if candidate not in ALLOWED_RESEARCH_MODELS or BLOCKED_RESEARCH_MODEL_RE.search(candidate):
        raise ValueError(
            "Research model must be the managed Free default or an explicit legacy Free switchback "
            "(swe-2-max or swe-2-flash-max); paid, lightning, fast, and cloud routes are blocked."
        )
    return candidate


def now_kst_str() -> str:
    tz = dt.timezone(dt.timedelta(hours=9))
    return dt.datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S KST")


def _classify_plate(query: str) -> Optional[str]:
    """Reuses devin_agy.classify_plate (same dir); safe no-op on import failure."""
    try:
        scripts_dir = str(Path(__file__).resolve().parent)
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        from devin_agy import classify_plate  # noqa: E402
        return classify_plate(query)
    except Exception:
        return None


def resolve_plate(query: str, plate: str) -> str:
    """AUTO -> keyword classifier; explicit plate passes through."""
    if plate and plate != "AUTO":
        return plate
    return _classify_plate(query) or "AUTO"


def _exa_category(plate: str, is_code: bool) -> Optional[str]:
    return "github" if (is_code or plate == "W3_TECH") else None


def _exa_start_published(plate: str) -> Optional[str]:
    if plate != "W2_FRESH":
        return None
    start = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=FRESH_WINDOW_DAYS)
    return start.strftime("%Y-%m-%dT00:00:00.000Z")


def _append_hint(query: str, hint: str) -> str:
    """Appends only the hint tokens missing from the query (dedupe)."""
    q_tokens = {t.lower() for t in query.split()}
    missing = [t for t in hint.split() if t.lower() not in q_tokens]
    return query if not missing else f"{query} {' '.join(missing)}"


def _gemini_query(query: str, plate: str, is_code: bool) -> str:
    if is_code or plate == "W3_TECH":
        return f"site:github.com OR site:stackoverflow.com {query}"
    if plate == "W1_AUTH":
        return _append_hint(query, "official documentation")
    if plate == "W2_FRESH":
        return _append_hint(query, "latest release changelog")
    return query


def _load_codex_mcp_entries() -> Dict[str, Dict[str, Any]]:
    """Parse ~/.codex/config.toml safely via tomllib; never reads auth/secret files."""
    if not CODEX_CONFIG.is_file():
        return {}
    try:
        import tomllib
        data = tomllib.loads(CODEX_CONFIG.read_text(encoding="utf-8", errors="replace"))
        mcps = data.get("mcp_servers")
        return {str(k): v for k, v in mcps.items() if isinstance(v, dict)} if isinstance(mcps, dict) else {}
    except Exception:
        return {}


OFFICIAL_DOC_HINTS = (
    "openai", "codex", "responses api", "developers.openai.com", "mcp",
    "hooks", "pretooluse", "posttooluse", "agents.md",
)
REPO_ARCH_HINTS = (
    "deepwiki", "github.com/", "langchain4j", "playwright", "spring boot",
    "spring-boot", "devin", "docs.devin.ai", "gradle",
)
NO_RETRY_ERRORS = frozenset({"auth_failed", "rate_limited"})
RESEARCH_NO_RETRY_REASONS = frozenset({"devin_auth_failed", "devin_rate_limited"})
RESEARCH_DEVIN_COMPLETION_RANGE_SEC = (180, 300)


def _normalize_error_reason(raw: Optional[str]) -> str:
    s = (raw or "").strip().lower()
    if not s:
        return "unavailable"
    if s in ("empty", "no_results"):
        return "empty"
    if "timeout" in s or "timed_out" in s:
        return "timeout"
    if "missing_key" in s or "key_missing" in s:
        return "missing_key"
    if "script_missing" in s:
        return "script_missing"
    if s in ("auth", "auth_failed", "unauthorized", "forbidden") or "401" in s or "403" in s:
        return "auth_failed"
    if "rate_limit" in s or "quota" in s or "429" in s:
        return "rate_limited"
    if "network" in s:
        return "network"
    return "unavailable"


def classify_research_facet(facet: Dict[str, Any]) -> Dict[str, Any]:
    """Classify bounded research fallback states without implying a retry or endless wait."""
    route = str(facet.get("route") or "")
    reason = str(facet.get("reason") or "")
    run_state = str(facet.get("runState") or "").upper()
    has_run_id = bool(facet.get("runId"))

    if route in {"devin", "cache", "plan"}:
        return {
            "deadlineClass": "not_deadline",
            "fallbackClass": "none",
            "asyncFallback": False,
            "retryPolicy": "not_applicable",
            "operatorHint": "Inspect the reported sources; no fallback retry is implied.",
        }
    if reason == "devin_auth_failed":
        return {
            "deadlineClass": "not_deadline",
            "fallbackClass": "no_retry_auth",
            "asyncFallback": False,
            "retryPolicy": "stop_no_retry_401_403",
            "operatorHint": "Stop this provider path and use the host fallback once; do not re-delegate.",
        }
    if reason == "devin_rate_limited":
        return {
            "deadlineClass": "not_deadline",
            "fallbackClass": "no_retry_rate_limit",
            "asyncFallback": False,
            "retryPolicy": "stop_no_retry_429_quota",
            "operatorHint": "Stop this provider path and use the host fallback once; do not re-delegate.",
        }
    if reason == "devin_deadline_exceeded":
        if has_run_id:
            state_note = run_state or "UNOBSERVED"
            return {
                "deadlineClass": "deadline_exceeded",
                "fallbackClass": "async_deadline_fallback",
                "asyncFallback": True,
                "retryPolicy": "no_redelegation_poll_existing_run_id",
                "operatorHint": (
                    "Use the fallback tool now; the existing run may finish later "
                    f"(state={state_note}). Poll that runId instead of registering a duplicate."
                ),
            }
        return {
            "deadlineClass": "deadline_exceeded",
            "fallbackClass": "deadline_unregistered_fallback",
            "asyncFallback": False,
            "retryPolicy": "no_automatic_retry",
            "operatorHint": "Use the fallback tool now; no registered Devin run was observed.",
        }
    if reason == "devin_timeout":
        return {
            "deadlineClass": "bridge_timeout",
            "fallbackClass": "bridge_timeout_fallback",
            "asyncFallback": has_run_id,
            "retryPolicy": "no_automatic_retry",
            "operatorHint": "Use the fallback tool once; preserve any existing runId for later polling.",
        }
    return {
        "deadlineClass": "not_deadline",
        "fallbackClass": "sync_fallback" if route == "fallback" else "unclassified",
        "asyncFallback": False,
        "retryPolicy": "no_automatic_retry",
        "operatorHint": "Use the declared fallback once and report the unresolved reason truthfully.",
    }


def annotate_research_output(output: Dict[str, Any]) -> Dict[str, Any]:
    """Add explicit bounded-deadline and async-fallback metadata to a research receipt."""
    facets_in = output.get("facets") if isinstance(output, dict) else []
    rows = []
    async_deadline_count = 0
    deadline_count = 0
    no_retry_count = 0
    for facet in facets_in if isinstance(facets_in, list) else []:
        row = dict(facet) if isinstance(facet, dict) else {}
        row.update(classify_research_facet(row))
        async_deadline_count += 1 if row.get("asyncFallback") is True else 0
        deadline_count += 1 if row.get("deadlineClass") in {"deadline_exceeded", "bridge_timeout"} else 0
        no_retry_count += 1 if row.get("reason") in RESEARCH_NO_RETRY_REASONS else 0
        rows.append(row)
    trace = dict(output.get("trace") or {})
    budget_seconds = trace.get("devinBudgetSeconds")
    trace["waitPolicy"] = "bounded_async_fallback"
    trace["deadlinePolicy"] = {
        "blockingBudgetSeconds": budget_seconds,
        "devinTypicalCompletionSeconds": {
            "min": RESEARCH_DEVIN_COMPLETION_RANGE_SEC[0],
            "max": RESEARCH_DEVIN_COMPLETION_RANGE_SEC[1],
        },
        "onDeadline": "use_fallback_now_and_poll_existing_run_id",
        "onAuthOrRateLimit": "stop_no_retry_401_403_429",
    }
    trace["deadlineFallbacks"] = deadline_count
    trace["asyncDeadlineFallbacks"] = async_deadline_count
    trace["noRetryStopFacets"] = no_retry_count
    output["trace"] = trace
    output["facets"] = rows
    return output


def check_status() -> Dict[str, Any]:
    """Inspects search provider readiness and TOML-configured MCP endpoints."""
    has_exa_key = bool(os.environ.get("EXA_API_KEY", "").strip())
    has_gemini_key = bool(os.environ.get("GEMINI_API_KEY", "").strip())
    has_gemini_script = GEMINI_SEARCH_SCRIPT.is_file()

    mcps = _load_codex_mcp_entries()
    exa_entry = mcps.get("exa") or {}
    docs_entry = mcps.get("openaiDeveloperDocs") or {}
    wiki_entry = mcps.get("deepwiki") or {}

    has_exa_mcp = bool(exa_entry) and exa_entry.get("enabled", True) is not False
    has_docs_mcp = bool(docs_entry) and docs_entry.get("enabled", True) is not False
    has_wiki_mcp = bool(wiki_entry) and wiki_entry.get("enabled", True) is not False

    gemini_ready = has_gemini_key and has_gemini_script
    if not has_gemini_key:
        gemini_reason = "GEMINI_API_KEY env not set"
    elif not has_gemini_script:
        gemini_reason = "gemini_search_worker.py missing"
    else:
        gemini_reason = None

    primary_provider = (
        "exa_api" if has_exa_key
        else ("gemini_grounding" if gemini_ready
              else ("exa_mcp" if has_exa_mcp else "offline_fallback"))
    )

    return {
        "schema": SCHEMA,
        "checked_at": now_kst_str(),
        "primary_provider": primary_provider,
        "providers": {
            "exa_api": {
                "available": has_exa_key,
                "configured": has_exa_key,
                "probe_status": "available" if has_exa_key else "not_configured",
                "key_configured": has_exa_key,
                "disabledReason": None if has_exa_key else "EXA_API_KEY env not set",
            },
            "exa_mcp": {
                "available": has_exa_mcp,
                "configured": has_exa_mcp,
                "probe_status": "not_probed" if has_exa_mcp else "not_configured",
                "eligibleVia": "mcp_host",
                "endpoint": str(exa_entry.get("url") or "https://mcp.exa.ai/mcp"),
            },
            "openaiDeveloperDocs": {
                "available": has_docs_mcp,
                "configured": has_docs_mcp,
                "probe_status": "not_probed" if has_docs_mcp else "not_configured",
                "eligibleVia": "mcp_host",
                "endpoint": str(docs_entry.get("url") or "https://developers.openai.com/mcp"),
            },
            "deepwiki": {
                "available": has_wiki_mcp,
                "configured": has_wiki_mcp,
                "probe_status": "not_probed" if has_wiki_mcp else "not_configured",
                "eligibleVia": "mcp_host",
                "endpoint": str(wiki_entry.get("url") or "https://mcp.deepwiki.com/mcp"),
            },
            "gemini_google_search": {
                "available": gemini_ready,
                "configured": gemini_ready,
                "probe_status": "available" if gemini_ready else ("not_configured" if not has_gemini_key else "unavailable"),
                "script": str(GEMINI_SEARCH_SCRIPT),
                "disabledReason": gemini_reason,
            },
        },
        "uaw_plates": ["W1_AUTH", "W2_FRESH", "W3_TECH", "W4_LOCAL"],
        "cache": {"dir": str(CACHE_DIR), "ttlSeconds": CACHE_TTL_S},
        "status": "ready" if (has_exa_key or gemini_ready or has_exa_mcp) else "degraded",
    }


def route_search_plan(query: str, plate: str = "AUTO", is_code: bool = False,
                      status_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Select ordered search/doc providers by evidence need and scoped availability."""
    info = status_info or check_status()
    eff_plate = resolve_plate(query, "W3_TECH" if is_code else plate)
    q_low = (query or "").lower()
    if eff_plate == "W4_LOCAL":
        return {
            "plate": eff_plate,
            "route_class": "local_codebase",
            "ordered_candidates": ["codex_safe_search", "codex_git_inspect"],
            "recommended_mcp_route": None,
            "cli_chain": [],
        }

    candidates = []
    if any(h in q_low for h in OFFICIAL_DOC_HINTS) and info["providers"].get("openaiDeveloperDocs", {}).get("configured"):
        candidates.append("openaiDeveloperDocs")
    if any(h in q_low for h in REPO_ARCH_HINTS) and info["providers"].get("deepwiki", {}).get("configured"):
        candidates.append("deepwiki")
    if info["providers"].get("exa_mcp", {}).get("configured"):
        candidates.append("exa_mcp")
    if info["providers"].get("exa_api", {}).get("available"):
        candidates.append("exa_api")
    if info["providers"].get("gemini_google_search", {}).get("available"):
        candidates.append("gemini_google_search")

    mcp_route = next((c for c in candidates if c in ("openaiDeveloperDocs", "deepwiki", "exa_mcp")), None)
    cli_chain = [c for c in ("exa_api", "gemini_google_search") if info["providers"].get(c, {}).get("available")]
    route_class = (
        "official_docs" if "openaiDeveloperDocs" in candidates
        else "repo_docs" if "deepwiki" in candidates
        else "web_search"
    )
    return {
        "plate": eff_plate,
        "route_class": route_class,
        "ordered_candidates": candidates,
        "recommended_mcp_route": mcp_route,
        "cli_chain": cli_chain,
    }


def _classify_http_error(code: int) -> str:
    if code in (401, 403):
        return "auth_failed"
    if code == 429:
        return "rate_limited"
    if 500 <= code < 600:
        return "http_5xx"
    return f"http_{code}"


def query_exa_api(query: str, num_results: int = 5, category: Optional[str] = None,
                  start_published: Optional[str] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Calls Exa Search API directly if EXA_API_KEY is present.

    Returns (result, None) on success or (None, error_class). No retry on
    401/403/429; a single transport retry is left to the caller's fallback.
    """
    api_key = os.environ.get("EXA_API_KEY", "").strip()
    if not api_key:
        return None, "missing_key"

    payload: Dict[str, Any] = {
        "query": query,
        "useAutoprompt": True,
        "numResults": num_results,
        "contents": {
            "text": {"maxCharacters": 1500},
            "highlights": {"numSentences": 2},
        },
    }
    if category:
        payload["category"] = category
    if start_published:
        payload["startPublishedDate"] = start_published

    req = urllib.request.Request(
        EXA_API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "User-Agent": "demo-1-devin-search-plugin/1.0",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=EXA_TIMEOUT_SEC) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            results = []
            for item in data.get("results", []):
                highlights = item.get("highlights", [])
                snippet = " ".join(highlights) if highlights else (item.get("text", "")[:400])
                results.append({
                    "title": item.get("title", "No Title"),
                    "url": item.get("url", ""),
                    "snippet": snippet.strip(),
                    "score": item.get("score"),
                })
            if not results:
                return None, "empty"
            return {
                "provider": "exa_api",
                "query": query,
                "category": category,
                "startPublishedDate": start_published,
                "results": results,
                "total": len(results),
            }, None
    except urllib.error.HTTPError as e:
        err = _classify_http_error(e.code)
        sys.stderr.write(f"[WARN] Exa API query failed: {err} (HTTP {e.code})\n")
        return None, err
    except urllib.error.URLError as e:
        err = "timeout" if "timed out" in str(e.reason).lower() else "network"
        sys.stderr.write(f"[WARN] Exa API query failed: {err}: {e.reason}\n")
        return None, err
    except Exception as e:
        sys.stderr.write(f"[WARN] Exa API query failed: {type(e).__name__}: {e}\n")
        return None, "error"


def query_gemini_search_worker(query: str, plate: str = "AUTO",
                               depth: str = "L2") -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Invokes scripts/gemini_search_worker.py for Google Search Grounding.

    Returns (result, None) or (None, error_class). Worker verdicts are parsed
    even on nonzero exits so KEY_MISSING/AUTH_FAIL/RATE_LIMITED stay visible.
    """
    if not GEMINI_SEARCH_SCRIPT.is_file():
        return None, "script_missing"
    if not os.environ.get("GEMINI_API_KEY", "").strip():
        return None, "missing_key"

    cmd = [
        sys.executable,
        "-B",
        str(GEMINI_SEARCH_SCRIPT),
        "search",
        query,
        "--depth",
        depth,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=GEMINI_WORKER_TIMEOUT_SEC,
            check=False,
            cwd=str(REPO_ROOT),
        )
    except subprocess.TimeoutExpired:
        sys.stderr.write(f"[WARN] Gemini search worker timeout after {GEMINI_WORKER_TIMEOUT_SEC}s\n")
        return None, "timeout"
    except Exception as e:
        sys.stderr.write(f"[WARN] Gemini search worker invocation error: {e}\n")
        return None, "error"

    card = None
    out = proc.stdout.strip()
    if out:
        try:
            card = json.loads(out)
        except ValueError:
            card = None
    if proc.returncode == 0 and isinstance(card, dict):
        return {
            "provider": "gemini_google_search",
            "query": query,
            "plate": plate,
            "verdict": card.get("verdict"),
            "answer": card.get("answer", card.get("text", "")),
            "sources": card.get("sources", []),
            "cacheHit": card.get("cacheHit"),
            "raw": card,
        }, None
    verdict = card.get("verdict") if isinstance(card, dict) else None
    sys.stderr.write(
        f"[WARN] Gemini search worker exit={proc.returncode} "
        f"verdict={verdict} stderr={proc.stderr[:200]}\n")
    return None, _normalize_error_reason(verdict or f"exit_{proc.returncode}")


# --- unified result cache (24h, success-only) ---------------------------------

def _cache_key(query: str, plate: str, is_code: bool) -> str:
    raw = json.dumps({"q": query, "p": plate, "c": bool(is_code)},
                     ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _cacheable(result: Dict[str, Any]) -> bool:
    if result.get("provider") == "exa_api":
        return bool(result.get("results"))
    if result.get("provider") == "gemini_google_search":
        return result.get("verdict") == "GROUNDED_OK"
    return False


def cache_read(ckey: str) -> Optional[Dict[str, Any]]:
    path = CACHE_DIR / f"{ckey}.json"
    try:
        if not path.is_file():
            return None
        saved = json.loads(path.read_text(encoding="utf-8"))
        if time.time() - saved.get("savedEpoch", 0) > CACHE_TTL_S:
            return None
        res = saved.get("result")
        if res and res.get("provider") in SUCCESS_PROVIDERS and _cacheable(res):
            return res
        return None
    except Exception:
        return None


def cache_write(ckey: str, result: Dict[str, Any]) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        (CACHE_DIR / f"{ckey}.json").write_text(
            json.dumps({"savedEpoch": time.time(), "result": result},
                       ensure_ascii=False),
            encoding="utf-8")
    except Exception:
        pass


def record_search_evidence(query: str, result_data: Dict[str, Any]) -> Path:
    """Saves search results as evidence under data/agent-handoff/devin-search/."""
    HANDOFF_DIR.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_q = "".join(c if (c.isalnum() or c in "-_") else "-" for c in query.lower())[:30].strip("-")
    out_dir = HANDOFF_DIR / f"{ts}_{safe_q}"
    out_dir.mkdir(parents=True, exist_ok=True)

    (out_dir / "result.json").write_text(json.dumps(result_data, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_dir


def _local_only_result(query: str, plate: str) -> Dict[str, Any]:
    return {
        "provider": "local_only",
        "status": "LOCAL_ONLY",
        "query": query,
        "plate": plate,
        "message": "W4_LOCAL plate: local repository verification only - no external calls. "
                   "Use local source inspection for repository facts.",
        "results": [],
    }


def _dry_run_result(query: str, plate: str, is_code: bool,
                    status_info: Dict[str, Any]) -> Dict[str, Any]:
    route_plan = route_search_plan(query, plate, is_code, status_info=status_info)
    return {
        "provider": "dry_run",
        "status": "DRY_RUN",
        "query": query,
        "plate": plate,
        "routePlan": route_plan,
        "plan": {
            "exa_api": {
                "available": status_info["providers"]["exa_api"]["available"],
                "category": _exa_category(plate, is_code),
                "startPublishedDate": _exa_start_published(plate),
            },
            "exa_mcp": {
                "configured": status_info["providers"].get("exa_mcp", {}).get("configured", False),
                "endpoint": status_info["providers"].get("exa_mcp", {}).get("endpoint"),
            },
            "openaiDeveloperDocs": {
                "configured": status_info["providers"].get("openaiDeveloperDocs", {}).get("configured", False),
            },
            "deepwiki": {
                "configured": status_info["providers"].get("deepwiki", {}).get("configured", False),
            },
            "gemini_google_search": {
                "available": status_info["providers"]["gemini_google_search"]["available"],
                "query": _gemini_query(query, plate, is_code),
                "depth": "L2",
            },
        },
        "results": [],
    }


def execute_search(query: str, plate: str = "AUTO", is_code: bool = False,
                   json_output: bool = False, dry_run: bool = False,
                   use_cache: bool = True) -> int:
    """Executes search through primary provider or automatic fallback."""
    query_clean = query.strip()
    if not query_clean:
        print("[ERROR] Search query cannot be empty.", file=sys.stderr)
        return 1

    plate_effective = resolve_plate(query_clean, "W3_TECH" if is_code else plate)
    status_info = check_status()
    provider_errors: Dict[str, str] = {}
    result = None

    if plate_effective == "W4_LOCAL":
        result = _local_only_result(query_clean, plate_effective)
    elif dry_run:
        result = _dry_run_result(query_clean, plate_effective, is_code, status_info)
    else:
        ckey = _cache_key(query_clean, plate_effective, is_code)
        if use_cache:
            cached = cache_read(ckey)
            if cached is not None:
                result = dict(cached)
                result["cacheHit"] = True

        if result is None:
            stop_no_retry = False
            # Step 1: Try Exa API (direct API key path only; MCP host uses exa_mcp)
            if status_info["providers"]["exa_api"]["available"]:
                exa_res, exa_err = query_exa_api(
                    query_clean, num_results=5,
                    category=_exa_category(plate_effective, is_code),
                    start_published=_exa_start_published(plate_effective))
                if exa_res:
                    result = exa_res
                else:
                    norm_err = _normalize_error_reason(exa_err)
                    provider_errors["exa_api"] = norm_err
                    if norm_err in NO_RETRY_ERRORS:
                        stop_no_retry = True
            else:
                provider_errors["exa_api"] = "missing_key"

            # Step 2: Fallback to Gemini Google Search Grounding (blocked on 401/403/429)
            if not result and not stop_no_retry:
                if status_info["providers"]["gemini_google_search"]["available"]:
                    gemini_res, gemini_err = query_gemini_search_worker(
                        _gemini_query(query_clean, plate_effective, is_code),
                        plate=plate_effective, depth="L2")
                    if gemini_res:
                        result = gemini_res
                    else:
                        provider_errors["gemini_google_search"] = _normalize_error_reason(gemini_err)
                else:
                    if not os.environ.get("GEMINI_API_KEY", "").strip():
                        provider_errors["gemini_google_search"] = "missing_key"
                    elif not GEMINI_SEARCH_SCRIPT.is_file():
                        provider_errors["gemini_google_search"] = "script_missing"
                    else:
                        provider_errors["gemini_google_search"] = "unavailable"

        if not result:
            route_plan = route_search_plan(query_clean, plate_effective, is_code, status_info=status_info)
            result = {
                "provider": "offline_fallback",
                "query": query_clean,
                "status": "HOLD_NO_RETRY" if any(v in NO_RETRY_ERRORS for v in provider_errors.values()) else "NO_ONLINE_PROVIDER",
                "message": "Online search stopped on auth/quota error or providers unavailable.",
                "providerErrors": provider_errors,
                "routePlan": route_plan,
                "results": [],
            }
        elif use_cache and not result.get("cacheHit") and _cacheable(result):
            cache_write(ckey, result)

    result.setdefault("cacheHit", False)
    result["plate_requested"] = plate
    result["plate_effective"] = plate_effective
    if provider_errors and "providerErrors" not in result:
        result["providerErrors"] = provider_errors

    # Record evidence
    ev_dir = record_search_evidence(query_clean, result)
    result["evidence_dir"] = str(ev_dir)
    result["timestamp"] = now_kst_str()

    if json_output:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"=== Devin Search Plugin Result [{result.get('provider')}] ===")
        print(f"Query: {query_clean} | Plate: {plate} -> {plate_effective}")
        if result.get("provider") == "exa_api":
            for idx, item in enumerate(result.get("results", []), 1):
                print(f"[{idx}] {item.get('title')} ({item.get('url')})")
                if item.get("snippet"):
                    print(f"    {item.get('snippet')}")
        elif result.get("provider") == "gemini_google_search":
            print(f"Verdict: {result.get('verdict')}")
            if result.get("answer"):
                print(f"\n{result.get('answer')}\n")
            sources = result.get("sources", [])
            if sources:
                print("Sources:")
                for s in sources[:5]:
                    print(f"  - {s.get('title', '')} : {s.get('url', s.get('uri', ''))}")
        else:
            print(result.get("message", "Search finished."))
        if provider_errors:
            print(f"ProviderErrors: {json.dumps(provider_errors, ensure_ascii=False)}")
        print(f"\n[Evidence saved]: {ev_dir}")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Unified Search Plugin Bridge for Devin & Multi-Agent Swarms")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # status
    p_status = subparsers.add_parser("status", help="Check status of search providers and MCP plugins")
    p_status.add_argument("--json", action="store_true", help="Output in JSON")

    p_research = subparsers.add_parser("research", help="Queue compact, public-only developer web research")
    p_research.add_argument("--query", action="append", required=True,
                            help="Short rewritten public question; repeat for distinct investigation facets")
    p_research.add_argument("--depth", choices=("quick", "parallel", "deep"), default="quick")
    p_research.add_argument("--recent", action="store_true", help="Use a 15-minute freshness window")
    p_research.add_argument("--budget", type=int,
                            help="Bounded seconds to wait before an async fallback action; existing runIds are preserved")
    p_research.add_argument("--dry-run", action="store_true", help="Plan without dispatch, network, or cache writes")
    p_research.add_argument("--model", default=None,
                            help="Explicit legacy Free switchback (swe-2-max or swe-2-flash-max); "
                                 f"default is managed_model_id() or {DEFAULT_RESEARCH_MODEL}; "
                                 f"env {RESEARCH_MODEL_ENV} is also honored")
    p_research.add_argument("--host", choices=("codex", "antigravity"), default="codex")

    # search
    p_search = subparsers.add_parser("search", help="Execute web search with auto-routing")
    p_search.add_argument("query", help="Search query string")
    p_search.add_argument("--plate", default="AUTO", choices=["W1_AUTH", "W2_FRESH", "W3_TECH", "W4_LOCAL", "AUTO"], help="UAW Plate")
    p_search.add_argument("--json", action="store_true", help="Output in JSON")
    p_search.add_argument("--dry-run", action="store_true", help="Print resolved route plan with zero outbound calls")
    p_search.add_argument("--no-cache", action="store_true", help="Bypass the unified result cache")

    # code-search
    p_code = subparsers.add_parser("code-search", help="Execute technical code search")
    p_code.add_argument("query", help="Code search query string")
    p_code.add_argument("--plate", default="W3_TECH", help="UAW Plate")
    p_code.add_argument("--json", action="store_true", help="Output in JSON")
    p_code.add_argument("--dry-run", action="store_true", help="Print resolved route plan with zero outbound calls")
    p_code.add_argument("--no-cache", action="store_true", help="Bypass the unified result cache")

    args = parser.parse_args()

    if args.subcommand == "research":
        import devin_search_research as research_module

        def fallback_route(public_question: str) -> str:
            if args.host == "antigravity":
                return "codex_web_search"  # translated to the host tool in the receipt below
            route = route_search_plan(public_question)
            return route["recommended_mcp_route"] or "codex_web_search"

        try:
            requested_model = resolve_research_model(args.model)
            previous_model = research_module.MODEL
            research_module.MODEL = requested_model
            try:
                output = research_module.research(
                    args.query, depth=args.depth, recent=args.recent,
                    budget=args.budget, dry_run=args.dry_run, cache_root=CACHE_DIR,
                    fallback_route=fallback_route)
            finally:
                research_module.MODEL = previous_model
        except ValueError as error:
            print(str(error), file=sys.stderr)
            return 2
        output = annotate_research_output(output)
        if args.host == "antigravity":
            for facet in output["facets"]:
                if "fallbackTool" in facet:
                    facet["fallbackTool"] = "search_web"
        receipt = json.dumps(output, ensure_ascii=False, separators=(",", ":"))
        sys.stdout.buffer.write((receipt + "\n").encode("utf-8"))
        return 0

    if args.subcommand == "status":
        info = check_status()
        if args.json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f"=== Devin Search Plugin Status ===")
            print(f"Status: {info['status']} | Primary: {info['primary_provider']}")
            print(f"Exa API: {'READY' if info['providers']['exa_api']['available'] else 'NOT_SET'}")
            print(f"Exa MCP Endpoint: {'CONFIGURED' if info['providers']['exa_mcp']['available'] else 'NOT_FOUND'}")
            print(f"Gemini Grounding: {'READY' if info['providers']['gemini_google_search']['available'] else 'NOT_SET'}")
        return 0

    elif args.subcommand == "search":
        return execute_search(args.query, plate=args.plate, is_code=False,
                              json_output=args.json, dry_run=args.dry_run,
                              use_cache=not args.no_cache)

    elif args.subcommand == "code-search":
        return execute_search(args.query, plate=args.plate, is_code=True,
                              json_output=args.json, dry_run=args.dry_run,
                              use_cache=not args.no_cache)

    return 0


if __name__ == "__main__":
    sys.exit(main())
