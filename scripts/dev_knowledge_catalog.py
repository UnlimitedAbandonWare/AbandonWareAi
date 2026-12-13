#!/usr/bin/env python3
"""Selectively search, validate, record, and gate-check historical dev knowledge.

Stdlib-only, zero cold Git subprocesses, zero network I/O, bounded UTF-8 byte
budget, live source-hash/symbol freshness verification, and anti-noise GitHub
publication materiality gating for AbandonWareAi.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import unicodedata
from typing import Any

SCHEMA = "awx.dev-knowledge-catalog.v1"
DEFAULT_CATALOG_REL = "docs/kb/historical-dev-knowledge-catalog.json"
MAX_CATALOG_BYTES = 512 * 1024
MAX_SOURCE_HASH_BYTES = 512 * 1024

VALIDITY_CLASSES = (
    "IMMEDIATE_REUSE",
    "ADAPT_FOR_CURRENT",
    "NEEDS_VERIFICATION",
    "CONFLICT_OR_OBSOLETE",
    "FAILURE_LESSON_PRESERVE",
)
RELIABILITY_TIERS = (
    "commit-verified",
    "test-verified",
    "artifact-verified",
    "session-inferred",
)
DECISIONS = ("adopted", "rejected", "conditional-off", "retired")
DOMAINS = (
    "retrieval",
    "rag-quality",
    "latency-perf",
    "agent-ops",
    "device-surface",
    "git-knowledge",
    "security-auth",
    "dormant-feature",
    "retired-policy",
)
MEMORY_TYPES = (
    "technical",
    "decision",
    "quantitative",
    "experience",
    "relational",
    "handoff",
    "anti-regression",
    "learning",
)
_QUERY_SYNONYMS: dict[str, tuple[str, ...]] = {
    "bm25": ("sparse", "rrf", "희소검색", "보류"),
    "sparse": ("bm25", "희소검색", "rrf"),
    "희소검색": ("sparse", "bm25"),
    "희소": ("sparse", "bm25"),
    "rrf": ("weighted", "reciprocal", "bm25", "융합"),
    "융합": ("fusion", "rrf", "hybrid"),
    "밀집": ("dense", "pinecone"),
    "dense": ("pinecone", "recall", "mrr"),
    "보류": ("defer", "conditional-off", "later"),
    "defer": ("보류", "conditional-off"),
    "인용": ("citation", "lineage", "evidence", "출처"),
    "citation": ("인용", "lineage", "evidence"),
    "계보": ("lineage", "provenance", "citation"),
    "그래프": ("graph", "graphrag", "neo4j", "witness"),
    "graphrag": ("graph", "neo4j", "witness", "그래프"),
    "neo4j": ("graph", "graphrag", "witness"),
    "퇴역": ("retired", "obsolete", "discarded"),
    "retired": ("퇴역", "obsolete"),
    "회귀": ("regression", "jaccard", "anti-regression"),
    "인계": ("handoff", "journal", "resume", "trace"),
    "handoff": ("인계", "journal", "resume"),
    "면접": ("interview", "portfolio", "learning"),
    "interview": ("면접", "portfolio", "learning"),
    "포트폴리오": ("portfolio", "interview", "learning"),
    "portfolio": ("포트폴리오", "interview", "learning"),
    "재사용": ("reuse", "trace", "dedupe"),
    "기억": ("memory", "recall", "catalog"),
    "메모리": ("memory", "recall", "catalog"),
    "반복": ("duplicate", "reuse", "618"),
    "리스": ("lease", "conflict", "overlap"),
    "충돌": ("conflict", "lease", "overlap"),
    "고정": ("pin", "1.0.1", "locked"),
    "루프백": ("loopback", "oauth", "isolated"),
}

_COMMIT_HISTORY_INTENT_RE = re.compile(
    r"(?:\b(?:commits?|git\s+log|blame|diffs?|history|bisect|sha|cherry-pick)\b"
    r"|\b[0-9a-f]{7,40}\b"
    r"|커밋\s*(?:이력|로그|해시|히스토리|추적|조회)"
    r"|변경\s*이력|히스토리|언제\s*(?:바뀜|변경|도입))",
    re.IGNORECASE,
)

_RELIABILITY_WEIGHT = {
    "commit-verified": 4,
    "test-verified": 3,
    "artifact-verified": 2,
    "session-inferred": 1,
}
_VALIDITY_WEIGHT = {
    "IMMEDIATE_REUSE": 5,
    "FAILURE_LESSON_PRESERVE": 4,
    "ADAPT_FOR_CURRENT": 3,
    "NEEDS_VERIFICATION": 2,
    "CONFLICT_OR_OBSOLETE": 1,
}
_FRESHNESS_WEIGHT = {
    "current": 3,
    "doc-only": 2,
    "drifted": 1,
    "deleted": 0,
}

_SECRET_VALUE_RE = re.compile(
    r"\b(?:authorization)[ \t]*[:=][ \t]*(?:Bearer|Basic|Token)\s+\S+"
    r"|\bBearer\s+[A-Za-z0-9._~+/=-]{6,}"
    r"|\b(?:set-cookie|cookie|authorization)[ \t]*[:=]\s*\S+"
    r"|\b[\w.-]*(?:api[_-]?key|secret|token|password|passwd|credential|private[_-]?key)s?"
    r"""\b["']?\s*[:=]\s*["']?[^\s"'*]{6,}"""
    r"|\b(?:gh[pousr]_[A-Za-z0-9]{12,}|github_pat_[A-Za-z0-9_]{15,}|"
    r"sk-[A-Za-z0-9_-]{12,}|AIza[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16})\b",
    re.IGNORECASE,
)
_SENSITIVE_KEY_RE = re.compile(
    r"(?:^|[_-])(?:api[-_]?key|apikey|secret|token|password|passwd|credential|private[-_]?key|auth[-_]?header)(?:s)?(?:$|[_-])",
    re.IGNORECASE,
)
_USER_PATH_RE = re.compile(
    r'(?:"[A-Za-z]:[/\\]Users[/\\][^"]+"|\'[A-Za-z]:[/\\]Users[/\\][^\']+\'|[A-Za-z]:[/\\]Users[/\\][^\s"\']+|/(?:Users|home)/[^\s"\']+)',
    re.IGNORECASE,
)
_TOKEN_RE = re.compile(r"[^\W_]{2,48}", re.UNICODE)

# Module-level cache: key = (resolved_catalog_path, mtime_ns, size) -> (catalog_dict, preindex_list)
_CATALOG_CACHE: dict[tuple[str, int, int], tuple[dict[str, Any], list[dict[str, Any]]]] = {}


def _force_utf8_stdio() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _norm_text(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text or "")).casefold()


def _tokenize(text: str) -> list[str]:
    seen: list[str] = []
    for tok in _TOKEN_RE.findall(_norm_text(text)):
        if tok not in seen:
            seen.append(tok)
    return seen[:48]


def _expand_query_tokens(ask: str) -> list[str]:
    base = _tokenize(ask)
    expanded = list(base)
    seen = set(base)
    for tok in base:
        for syn in _QUERY_SYNONYMS.get(tok, ()):
            sn = _norm_text(syn)
            if sn and sn not in seen:
                seen.add(sn)
                expanded.append(sn)
    return expanded[:48]


def infer_memory_types(entry: dict[str, Any]) -> list[str]:
    raw = entry.get("memoryTypes")
    if isinstance(raw, list):
        valid = [str(x).strip() for x in raw if str(x).strip() in MEMORY_TYPES]
        if valid:
            return list(dict.fromkeys(valid))
    inferred: list[str] = []
    vcls = str(entry.get("validityClass") or "")
    domain = str(entry.get("domain") or "")
    if entry.get("sourceBindings") or domain in ("retrieval", "rag-quality", "device-surface", "dormant-feature"):
        inferred.append("technical")
    if entry.get("decision") in DECISIONS or entry.get("rationale"):
        inferred.append("decision")
    if entry.get("quantitativeMetrics"):
        inferred.append("quantitative")
    if vcls in ("FAILURE_LESSON_PRESERVE", "CONFLICT_OR_OBSOLETE"):
        inferred.append("anti-regression")
    if vcls in ("FAILURE_LESSON_PRESERVE", "IMMEDIATE_REUSE") or domain == "agent-ops":
        inferred.append("experience")
    if entry.get("relations") or len(entry.get("sourceBindings") or []) >= 2:
        inferred.append("relational")
    if entry.get("reuseGuidance") or domain == "git-knowledge":
        inferred.append("handoff")
    if domain in ("rag-quality", "retrieval") or "interview" in " ".join(str(k).casefold() for k in (entry.get("keywords") or [])):
        inferred.append("learning")
    return list(dict.fromkeys(inferred)) or ["technical"]


def _norm_rel_path(path: str) -> str:
    clean = str(path or "").strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    return clean.strip("/")


def _path_overlap(a: str, b: str) -> bool:
    ac = _norm_rel_path(a).casefold()
    bc = _norm_rel_path(b).casefold()
    return bool(ac and bc and (ac == bc or ac.startswith(bc + "/") or bc.startswith(ac + "/")))


def _has_sensitive_text(text_or_obj: Any) -> str | None:
    if isinstance(text_or_obj, dict):
        for k, v in text_or_obj.items():
            if isinstance(k, str) and _SENSITIVE_KEY_RE.search(k) and v not in (None, "", False, 0, [], {}):
                return "secret-pattern"
            hit = _has_sensitive_text(k) or _has_sensitive_text(v)
            if hit:
                return hit
        return None
    if isinstance(text_or_obj, (list, tuple)):
        for v in text_or_obj:
            hit = _has_sensitive_text(v)
            if hit:
                return hit
        return None
    s = str(text_or_obj or "")
    if _SECRET_VALUE_RE.search(s):
        return "secret-pattern"
    if _USER_PATH_RE.search(s):
        return "user-home-path"
    return None


def _redact_ask(ask: str) -> str:
    cleaned = _SECRET_VALUE_RE.sub("[redacted]", str(ask or ""))
    return _USER_PATH_RE.sub("[redacted-path]", cleaned)


def _clip_utf8(text: str, max_bytes: int) -> str:
    raw = str(text or "").encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return str(text or "")
    if max_bytes <= 3:
        return raw[:max_bytes].decode("utf-8", errors="ignore")
    cut = raw[: max_bytes - 3].decode("utf-8", errors="ignore").rstrip()
    return cut + "..."


def _json_bytes(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _exact_disk_rel_path(base: Path, target: Path) -> str | None:
    """Return canonical on-disk repo-relative path to detect Windows/Linux case drift."""
    try:
        return target.resolve().relative_to(base.resolve()).as_posix()
    except (OSError, ValueError):
        return None


def catalog_path_for(root: Path | str, catalog_path: Path | str | None = None) -> Path:
    base = Path(root).resolve()
    if catalog_path is None:
        return base / DEFAULT_CATALOG_REL
    p = Path(catalog_path)
    return p if p.is_absolute() else (base / p)


def _build_preindex(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Build transient normalized search index entries kept parallel to JSON doc."""
    ascii_kw = re.compile(r"^[a-z0-9_.-]+$")
    index_rows: list[dict[str, Any]] = []
    for entry in doc.get("entries", []):
        if not isinstance(entry, dict):
            index_rows.append({})
            continue
        eid = str(entry.get("id") or "")
        bindings = entry.get("sourceBindings") or []
        epaths = [_norm_rel_path(b.get("path", "")) for b in bindings if isinstance(b, dict) and b.get("path")]
        epaths.extend(_norm_rel_path(p) for p in (entry.get("pathPrefixes") or []) if p)
        kw_specs: list[tuple[str, re.Pattern[str] | None]] = []
        for kw in entry.get("keywords") or []:
            kn = _norm_text(kw)
            if not kn:
                continue
            pat = re.compile(rf"(?<![a-z0-9_]){re.escape(kn)}(?![a-z0-9_])") if ascii_kw.fullmatch(kn) else None
            kw_specs.append((kn, pat))
        blob = _norm_text(
            " ".join([
                eid,
                str(entry.get("title") or ""),
                str(entry.get("domain") or ""),
                " ".join(infer_memory_types(entry)),
                " ".join(str(k) for k in (entry.get("keywords") or []) if k),
                " ".join(epaths),
                str(entry.get("summary") or ""),
                str(entry.get("rationale") or ""),
                str(entry.get("reuseGuidance") or ""),
                str(entry.get("validConditions") or ""),
                str(entry.get("revalidateWhen") or ""),
                " ".join(str(r) for r in (entry.get("relations") or []) if r),
                " ".join(str(c) for c in ((entry.get("provenance") or {}).get("rationaleLedgerIds") or [])),
            ])
        )
        index_rows.append({
            "id_norm": _norm_text(eid),
            "paths": epaths,
            "kw_specs": kw_specs,
            "blob_tokens": set(_tokenize(blob)),
        })
    return index_rows


def _load_cdr_virtual_entries(root: Path, existing_entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Project verified/repo-safe CDR entries into memory without mutating disk catalog."""
    reg_path = Path(root) / "configs" / "decision-rationale-registry.json"
    if not reg_path.is_file():
        return []
    linked_cdrs: set[str] = set()
    for e in existing_entries:
        if isinstance(e, dict):
            prov = e.get("provenance") if isinstance(e.get("provenance"), dict) else {}
            for cid in prov.get("rationaleLedgerIds") or []:
                linked_cdrs.add(str(cid).strip())
    try:
        raw_doc = json.loads(reg_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    raw_entries = raw_doc.get("entries") if isinstance(raw_doc, dict) else None
    if not isinstance(raw_entries, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw_entries:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or "").strip()
        if not cid or cid in linked_cdrs:
            continue
        sources = item.get("sources") if isinstance(item.get("sources"), dict) else {}
        bindings = []
        for sp, digest in sources.items():
            rel = _norm_rel_path(sp)
            if not rel:
                continue
            bindings.append({
                "path": rel,
                "symbol": "",
                "recordedSha256Prefix": str(digest)[:12].lower(),
                "optional": rel.startswith(("var/", "data/")),
            })
        out.append({
            "id": cid,
            "title": f"{item.get('topic', cid)}: {item.get('summary', '')}"[:96],
            "period": str(item.get("verifiedAt") or "")[:7] or "2026-12",
            "domain": "retrieval" if cid == "CDR-01" else "agent-ops",
            "validityClass": "IMMEDIATE_REUSE",
            "reliabilityTier": "test-verified",
            "wasPreviouslyLoaded": True,
            "decision": "adopted",
            "memoryTypes": ["decision", "quantitative", "anti-regression"],
            "summary": str(item.get("summary") or ""),
            "rationale": f"{item.get('conclusion', '')} {item.get('whyMetrics', '')}".strip(),
            "reuseGuidance": str(item.get("revalidateWhen") or item.get("validConditions") or ""),
            "validConditions": str(item.get("validConditions") or ""),
            "revalidateWhen": str(item.get("revalidateWhen") or ""),
            "lastVerifiedAt": str(item.get("verifiedAt") or "")[:10],
            "keywords": [cid, str(item.get("topic") or ""), *(str(a) for a in (item.get("aliases") or []))],
            "pathPrefixes": [b["path"] for b in bindings],
            "provenance": {"commits": [], "branches": [], "reports": [], "journals": [], "rationaleLedgerIds": [cid]},
            "sourceBindings": bindings,
            "quantitativeMetrics": [],
        })
    return out


def _load_catalog_with_index(
    root: Path | str, catalog_path: Path | str | None = None
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], str | None]:
    """Load catalog + parallel preindex using mtime/size cache (zero git subprocesses)."""
    path = catalog_path_for(root, catalog_path)
    try:
        st = path.stat()
    except OSError:
        return None, [], "catalog-missing"
    if st.st_size > MAX_CATALOG_BYTES:
        return None, [], "catalog-oversized"
    key = (str(path.resolve()), int(st.st_mtime_ns), int(st.st_size))
    cached = _CATALOG_CACHE.get(key)
    if cached is not None:
        return cached[0], cached[1], None
    try:
        raw = path.read_bytes()
        doc = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        return None, [], "catalog-corrupt"
    if not isinstance(doc, dict) or doc.get("schemaVersion") != SCHEMA or not isinstance(doc.get("entries"), list):
        return None, [], "catalog-schema-mismatch"
    index_rows = _build_preindex(doc)
    _CATALOG_CACHE.clear()
    _CATALOG_CACHE[key] = (doc, index_rows)
    return doc, index_rows, None


def load_catalog(root: Path | str, catalog_path: Path | str | None = None) -> tuple[dict[str, Any] | None, str | None]:
    """Load pure JSON-serializable catalog using mtime/size cache (zero git subprocesses)."""
    doc, _idx, err = _load_catalog_with_index(root, catalog_path)
    return doc, err


def evaluate_source_freshness(
    root: Path | str,
    source_bindings: list[dict[str, Any]] | None,
    *,
    file_cache: dict[str, tuple[str, bytes] | None] | None = None,
) -> dict[str, Any]:
    """Verify live file existence, symbol presence, and SHA-256 prefix without Git."""
    bindings = [b for b in (source_bindings or []) if isinstance(b, dict) and b.get("path")]
    if not bindings:
        return {"state": "doc-only", "checked": 0, "drifted": [], "deleted": []}
    base = Path(root).resolve()
    drifted: list[str] = []
    deleted: list[str] = []
    checked = 0
    for b in bindings:
        rel = _norm_rel_path(b["path"])
        if not rel or rel.startswith("..") or Path(rel).is_absolute():
            deleted.append(rel or "invalid")
            continue
        target = base / rel
        cached = file_cache.get(rel) if file_cache is not None else None
        if file_cache is not None and rel in file_cache:
            if cached is None:
                if not b.get("optional"):
                    deleted.append(rel)
                continue
            checked += 1
            actual_sha, data = cached
            actual_rel = _exact_disk_rel_path(base, target)
            if actual_rel is not None and actual_rel != rel:
                drifted.append(rel)
                continue
        else:
            if not target.is_file():
                if file_cache is not None:
                    file_cache[rel] = None
                if not b.get("optional"):
                    deleted.append(rel)
                continue
            checked += 1
            actual_rel = _exact_disk_rel_path(base, target)
            if actual_rel is not None and actual_rel != rel:
                drifted.append(rel)
                continue
            try:
                size = target.stat().st_size
                data = target.read_bytes() if size <= MAX_SOURCE_HASH_BYTES else b""
                actual_sha = hashlib.sha256(data).hexdigest() if data else ""
                if file_cache is not None:
                    file_cache[rel] = (actual_sha, data)
            except OSError:
                drifted.append(rel)
                continue
        rec_sha = str(b.get("recordedSha256Prefix") or "").strip().lower()
        if rec_sha and actual_sha and not actual_sha.startswith(rec_sha):
            drifted.append(rel)
            continue
        sym = str(b.get("symbol") or "").strip()
        if sym and data and sym.encode("utf-8") not in data:
            drifted.append(rel)
    if deleted:
        state = "deleted"
    elif drifted:
        state = "drifted"
    else:
        state = "current"
    return {"state": state, "checked": checked, "drifted": drifted, "deleted": deleted}


def _match_entry(
    entry: dict[str, Any],
    *,
    ask_norm: str,
    ask_tokens: list[str],
    syn_tokens: list[str] | None = None,
    target_paths: list[str],
    domain: str | None,
    idx: dict[str, Any] | None = None,
) -> tuple[int, dict[str, int]]:
    if not isinstance(idx, dict) or "id_norm" not in idx:
        eid_norm = _norm_text(str(entry.get("id") or ""))
        bindings = entry.get("sourceBindings") or []
        entry_paths = [_norm_rel_path(b.get("path", "")) for b in bindings if isinstance(b, dict) and b.get("path")]
        entry_paths.extend(_norm_rel_path(p) for p in (entry.get("pathPrefixes") or []) if p)
        kw_specs = [
            (_norm_text(k), re.compile(rf"(?<![a-z0-9_]){re.escape(_norm_text(k))}(?![a-z0-9_])") if re.fullmatch(r"[a-z0-9_.-]+", _norm_text(k)) else None)
            for k in (entry.get("keywords") or []) if k
        ]
        blob_tokens = set(_tokenize(_norm_text(" ".join([
            str(entry.get("id") or ""), str(entry.get("title") or ""), str(entry.get("domain") or ""),
            " ".join(str(k) for k in (entry.get("keywords") or []) if k), " ".join(entry_paths),
            str(entry.get("summary") or ""), str(entry.get("rationale") or ""), str(entry.get("reuseGuidance") or ""),
        ]))))
    else:
        eid_norm = idx["id_norm"]
        entry_paths = idx["paths"]
        kw_specs = idx["kw_specs"]
        blob_tokens = idx["blob_tokens"]

    exact_id = 1 if (ask_norm and eid_norm and (eid_norm == ask_norm or eid_norm in ask_norm)) else 0
    path_hits = 0
    for tp in target_paths:
        if any(_path_overlap(ep, tp) for ep in entry_paths):
            path_hits += 1

    phrase_hits = 0
    if ask_norm:
        for kn, pat in kw_specs:
            if pat is not None:
                if pat.search(ask_norm):
                    phrase_hits += 1
            elif kn in ask_norm:
                phrase_hits += 1

    token_hits = sum(1 for t in ask_tokens if t in blob_tokens)
    syn_hits = sum(1 for t in (syn_tokens or ()) if t in blob_tokens)
    domain_hit = 1 if (domain and str(entry.get("domain") or "") == domain) else 0

    score = (
        exact_id * 100
        + min(path_hits, 3) * 35
        + min(phrase_hits, 4) * 25
        + min(token_hits, 8) * 10
        + min(syn_hits, 4) * 4
        + domain_hit * 15
    )
    detail = {
        "exactId": exact_id,
        "pathHits": path_hits,
        "phraseHits": phrase_hits,
        "tokenHits": token_hits,
        "synHits": syn_hits,
        "domainHit": domain_hit,
    }
    return score, detail


def _compact_entry(entry: dict[str, Any], freshness: dict[str, Any], score: int, *, include_extended: bool = True) -> dict[str, Any]:
    prov = entry.get("provenance") if isinstance(entry.get("provenance"), dict) else {}
    commits = [str(c)[:12] for c in (prov.get("commits") or [])[:3]]
    reports = [str(r) for r in (prov.get("reports") or [])[:2]]
    rationale_ids = [str(x) for x in (prov.get("rationaleLedgerIds") or [])[:2]]
    metrics = []
    for m in (entry.get("quantitativeMetrics") or [])[:2]:
        if isinstance(m, dict) and m.get("metric"):
            metrics.append({
                "metric": str(m.get("metric"))[:64],
                "before": m.get("before"),
                "after": m.get("after"),
                "unit": str(m.get("unit") or "")[:24],
                "comparableNow": bool(m.get("comparableNow")),
            })
    summary_cap = 150 if include_extended else 180
    guidance_cap = 150 if include_extended else 180
    out: dict[str, Any] = {
        "id": str(entry.get("id") or ""),
        "title": _clip_utf8(entry.get("title") or "", 96),
        "period": str(entry.get("period") or ""),
        "domain": str(entry.get("domain") or ""),
        "validityClass": str(entry.get("validityClass") or ""),
        "reliabilityTier": str(entry.get("reliabilityTier") or ""),
        "wasPreviouslyLoaded": bool(entry.get("wasPreviouslyLoaded", False)),
        "sourceFreshness": freshness["state"],
        "score": score,
        "summary": _clip_utf8(entry.get("summary") or "", summary_cap),
        "reuseGuidance": _clip_utf8(entry.get("reuseGuidance") or "", guidance_cap),
        "commits": commits,
        "reports": reports,
        "metrics": metrics,
    }
    if include_extended:
        out["memoryTypes"] = infer_memory_types(entry)[:4]
        if rationale_ids:
            out["linkedRationaleIds"] = rationale_ids
        if entry.get("validConditions"):
            out["validConditions"] = _clip_utf8(entry["validConditions"], 56)
        if entry.get("revalidateWhen"):
            out["revalidateWhen"] = _clip_utf8(entry["revalidateWhen"], 56)
        if entry.get("lastVerifiedAt"):
            out["lastVerifiedAt"] = str(entry["lastVerifiedAt"])[:32]
    return out


def query_catalog(
    root: Path | str,
    *,
    ask: str = "",
    targets: list[str] | tuple[str, ...] | None = None,
    domain: str | None = None,
    memory_type: str | None = None,
    validity: str | None = None,
    include_obsolete: bool = False,
    previously_unloaded_only: bool = False,
    limit: int = 5,
    max_bytes: int = 1800,
    catalog_path: Path | str | None = None,
) -> dict[str, Any]:
    """Selectively query the historical knowledge catalog within UTF-8 byte budget."""
    doc, index_rows, err = _load_catalog_with_index(root, catalog_path)
    budget = max(256, int(max_bytes))
    safe_ask = _redact_ask(ask)
    if err or doc is None:
        err_payload: dict[str, Any] = {
            "schemaVersion": SCHEMA,
            "status": err or "catalog-unavailable",
            "ask": _clip_utf8(safe_ask, min(140, max(16, budget // 4))),
            "warnings": [],
            "entries": [],
            "totalMatched": 0,
            "bytes": budget,
        }
        actual_err_bytes = _json_bytes(err_payload)
        if actual_err_bytes > budget:
            err_payload["ask"] = _clip_utf8(err_payload["ask"], max(0, budget - (actual_err_bytes - len(err_payload["ask"].encode("utf-8")))))
        err_payload["bytes"] = _json_bytes(err_payload)
        err_payload["bytes"] = _json_bytes(err_payload)
        return err_payload

    ask_norm = _norm_text(ask)
    literal_tokens = _tokenize(ask)
    literal_set = set(literal_tokens)
    syn_tokens = [t for t in _expand_query_tokens(ask) if t not in literal_set]
    t_paths = [_norm_rel_path(t) for t in (targets or []) if _norm_rel_path(t)]
    has_selector = bool(literal_tokens or syn_tokens or t_paths or domain or memory_type or validity or previously_unloaded_only)

    limit_n = max(1, min(20, int(limit)))

    all_entries = list(doc.get("entries", []))
    all_index_rows = list(index_rows)
    if catalog_path is None:
        virtual_cdrs = _load_cdr_virtual_entries(Path(root), all_entries)
        if virtual_cdrs:
            v_idx = _build_preindex({"entries": virtual_cdrs})
            all_entries.extend(virtual_cdrs)
            all_index_rows.extend(v_idx)

    candidates: list[tuple[tuple[Any, ...], dict[str, Any], int]] = []
    warnings_scored: list[tuple[int, str, dict[str, str]]] = []

    for pos, entry in enumerate(all_entries):
        if not isinstance(entry, dict):
            continue
        vcls = str(entry.get("validityClass") or "")
        if domain and str(entry.get("domain") or "") != domain:
            continue
        if memory_type and memory_type not in infer_memory_types(entry):
            continue
        if validity and vcls != validity:
            continue
        if previously_unloaded_only and bool(entry.get("wasPreviouslyLoaded", True)):
            continue

        row_idx = all_index_rows[pos] if pos < len(all_index_rows) else None
        score, detail = _match_entry(
            entry, ask_norm=ask_norm, ask_tokens=literal_tokens, syn_tokens=syn_tokens, target_paths=t_paths, domain=domain, idx=row_idx,
        )
        if has_selector and (literal_tokens or syn_tokens or t_paths):
            relevant = (
                detail["exactId"] > 0
                or detail["pathHits"] > 0
                or detail["phraseHits"] > 0
                or (detail["tokenHits"] >= 2)
                or (len(literal_tokens) <= 1 and (detail["tokenHits"] >= 1 or detail["synHits"] >= 1))
                or (detail["tokenHits"] >= 1 and detail["synHits"] >= 1)
            )
            if not relevant:
                continue

        # Retired / conflict guardrail: always warn when request touches retired items
        if vcls == "CONFLICT_OR_OBSOLETE":
            if detail["phraseHits"] > 0 or detail["pathHits"] > 0 or detail["exactId"] > 0:
                wid = str(entry.get("id") or "")
                warnings_scored.append((score, wid, {
                    "id": wid,
                    "validityClass": vcls,
                    "warning": _clip_utf8(entry.get("summary") or entry.get("title") or "", 140),
                }))
            if not include_obsolete and validity != "CONFLICT_OR_OBSOLETE":
                continue

        if vcls == "FAILURE_LESSON_PRESERVE" and (
            detail["phraseHits"] > 0 or detail["pathHits"] > 0 or detail["exactId"] > 0
        ):
            wid = str(entry.get("id") or "")
            warnings_scored.append((score, wid, {
                "id": wid,
                "validityClass": vcls,
                "warning": _clip_utf8(entry.get("summary") or entry.get("title") or "", 140),
            }))

        pre_rank = (
            score,
            _RELIABILITY_WEIGHT.get(str(entry.get("reliabilityTier") or ""), 0),
            _VALIDITY_WEIGHT.get(vcls, 0),
            1 if not entry.get("wasPreviouslyLoaded", True) else 0,
            str(entry.get("period") or ""),
            str(entry.get("id") or ""),
        )
        candidates.append((pre_rank, entry, score))

    candidates.sort(key=lambda item: item[0], reverse=True)
    shortlist_n = min(len(candidates), max(limit_n * 2, limit_n + 2))
    file_cache: dict[str, tuple[str, bytes] | None] = {}
    scored_rows: list[tuple[tuple[Any, ...], dict[str, Any], dict[str, Any], int]] = []
    for pre_rank, entry, score in candidates[:shortlist_n]:
        freshness = evaluate_source_freshness(root, entry.get("sourceBindings"), file_cache=file_cache)
        vcls = str(entry.get("validityClass") or "")
        rank = (
            score,
            _RELIABILITY_WEIGHT.get(str(entry.get("reliabilityTier") or ""), 0),
            _VALIDITY_WEIGHT.get(vcls, 0),
            _FRESHNESS_WEIGHT.get(freshness["state"], 0),
            pre_rank[3],
            pre_rank[4],
            pre_rank[5],
        )
        scored_rows.append((rank, entry, freshness, score))

    scored_rows.sort(key=lambda item: item[0], reverse=True)
    if scored_rows and ask_norm and not domain and not validity and not memory_type:
        top_score = scored_rows[0][3]
        if top_score >= 70:
            min_score = min(45, max(25, int(top_score * 0.35)))
            scored_rows = [row for i, row in enumerate(scored_rows) if i == 0 or row[3] >= min_score]

    result: dict[str, Any] = {
        "schemaVersion": SCHEMA,
        "status": "ok",
        "ask": _clip_utf8(safe_ask, min(140, max(24, budget // 3))),
        "warnings": [],
        "entries": [],
        "totalMatched": len(candidates),
        "bytes": budget,
    }

    warnings_scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    warnings = [w for _s, _wid, w in warnings_scored]
    for w in warnings[:4]:
        cand_w = [*result["warnings"], w]
        if _json_bytes({**result, "warnings": cand_w}) <= budget:
            result["warnings"] = cand_w
        else:
            clip_w = {**w, "warning": _clip_utf8(w.get("warning") or "", max(32, budget - 160))}
            cand_w = [*result["warnings"], clip_w]
            if _json_bytes({**result, "warnings": cand_w}) <= budget:
                result["warnings"] = cand_w
            break

    for _, entry, freshness, score in scored_rows[:limit_n]:
        compact = _compact_entry(entry, freshness, score, include_extended=(budget >= 1500))
        cand_e = [*result["entries"], compact]
        if _json_bytes({**result, "entries": cand_e}) <= budget:
            result["entries"] = cand_e
        else:
            # Retry minimal projection without heavy optional fields so a dense match still fits cleanly
            lean = {
                k: v for k, v in compact.items()
                if k not in {
                    "metrics", "reports", "validConditions", "revalidateWhen",
                    "lastVerifiedAt", "linkedRationaleIds",
                }
            }
            lean["title"] = _clip_utf8(lean["title"], 64)
            lean["commits"] = lean.get("commits", [])[:1]
            lean["summary"] = _clip_utf8(lean["summary"], 96)
            lean["reuseGuidance"] = _clip_utf8(lean["reuseGuidance"], 96)
            cand_e = [*result["entries"], lean]
            if _json_bytes({**result, "entries": cand_e}) <= budget:
                result["entries"] = cand_e

    actual_bytes = _json_bytes(result)
    if actual_bytes > budget:
        result["ask"] = _clip_utf8(result["ask"], 16)
        actual_bytes = _json_bytes(result)
    while actual_bytes > budget and result["entries"]:
        result["entries"] = result["entries"][:-1]
        actual_bytes = _json_bytes(result)
    while actual_bytes > budget and result["warnings"]:
        result["warnings"] = result["warnings"][:-1]
        actual_bytes = _json_bytes(result)
    result["bytes"] = actual_bytes
    result["bytes"] = _json_bytes(result)
    return result


def format_compact_digest(result: dict[str, Any], max_bytes: int = 800) -> str:
    """Format query_catalog() output as compact lines strictly <= max_bytes UTF-8."""
    if not isinstance(result, dict):
        return ""
    lines: list[str] = []
    for w in result.get("warnings") or []:
        lines.append(f"! [{w.get('validityClass')}] {w.get('id')}: {w.get('warning')}")
    for e in result.get("entries") or []:
        tag = "NEW" if not e.get("wasPreviouslyLoaded") else "RECALL"
        lines.append(
            f"- [{e.get('validityClass')}/{e.get('sourceFreshness')}/{tag}] "
            f"{e.get('id')}: {e.get('summary')} -> {e.get('reuseGuidance')}"
        )
    out: list[str] = []
    for line in lines:
        candidate = "\n".join([*out, line])
        if len(candidate.encode("utf-8")) <= max_bytes:
            out.append(line)
        else:
            clipped = _clip_utf8(line, max(40, max_bytes - sum(len(x.encode("utf-8")) + 1 for x in out)))
            candidate = "\n".join([*out, clipped])
            if len(candidate.encode("utf-8")) <= max_bytes:
                out.append(clipped)
            break
    return "\n".join(out)


def recall_candidates(
    root: Path | str,
    *,
    ask: str = "",
    targets: list[str] | tuple[str, ...] | None = None,
    limit: int = 3,
    max_bytes: int = 800,
) -> list[dict[str, Any]]:
    """Return normalized experience rows compatible with grokbot_memory_primer & context pack."""
    q = query_catalog(root, ask=ask, targets=targets, limit=limit, max_bytes=max_bytes)
    if q.get("status") != "ok":
        return []
    rows: list[dict[str, Any]] = []
    for e in q.get("entries") or []:
        vcls = e.get("validityClass") or ""
        commits = e.get("commits") or []
        is_failure = vcls == "FAILURE_LESSON_PRESERVE"
        rows.append({
            "taskId": f"kb:{e.get('id')}",
            "commit": commits[0] if commits else "catalog",
            "paths": [r for r in (e.get("reports") or [])][:2],
            "pattern": "" if is_failure else e.get("summary", ""),
            "failedApproach": e.get("summary", "") if is_failure else "",
            "followUp": e.get("reuseGuidance", ""),
            "acceptanceClaim": f"{vcls}/{e.get('reliabilityTier')}",
            "scopeState": e.get("sourceFreshness", "current"),
            "updatedAtUtc": e.get("period", ""),
            "verified": e.get("reliabilityTier") in {"commit-verified", "test-verified", "artifact-verified"},
            "sourceFreshness": e.get("sourceFreshness", "current"),
            "catalogId": e.get("id"),
            "validityClass": vcls,
        })
    return rows


def validate_catalog(root: Path | str, catalog_path: Path | str | None = None) -> dict[str, Any]:
    """Validate schema, enums, 5-state coverage, provenance, and secret/user-path safety."""
    path = catalog_path_for(root, catalog_path)
    doc, err = load_catalog(root, path)
    if err or doc is None:
        return {"ok": False, "error": err or "catalog-unavailable", "path": str(path)}

    errors: list[str] = []
    seen_ids: set[str] = set()
    validity_counts = {v: 0 for v in VALIDITY_CLASSES}
    unloaded_count = 0
    secret_hits = 0

    for idx, entry in enumerate(doc.get("entries", [])):
        if not isinstance(entry, dict):
            errors.append(f"entry[{idx}]: not an object")
            continue
        eid = str(entry.get("id") or "").strip()
        if not eid:
            errors.append(f"entry[{idx}]: missing id")
        elif eid in seen_ids:
            errors.append(f"duplicate id: {eid}")
        else:
            seen_ids.add(eid)

        vcls = entry.get("validityClass")
        if vcls not in VALIDITY_CLASSES:
            errors.append(f"{eid}: invalid validityClass={vcls}")
        else:
            validity_counts[vcls] += 1

        if entry.get("reliabilityTier") not in RELIABILITY_TIERS:
            errors.append(f"{eid}: invalid reliabilityTier={entry.get('reliabilityTier')}")
        if entry.get("decision") not in DECISIONS:
            errors.append(f"{eid}: invalid decision={entry.get('decision')}")
        if entry.get("domain") not in DOMAINS:
            errors.append(f"{eid}: invalid domain={entry.get('domain')}")
        if "memoryTypes" in entry:
            mtypes = entry.get("memoryTypes")
            if not isinstance(mtypes, list) or not all(isinstance(mt, str) and mt in MEMORY_TYPES for mt in mtypes):
                errors.append(f"{eid}: invalid memoryTypes={mtypes}")
        for opt_str in ("validConditions", "revalidateWhen", "lastVerifiedAt"):
            if opt_str in entry and not isinstance(entry.get(opt_str), str):
                errors.append(f"{eid}: invalid {opt_str}")
        for opt_list in ("relatedIds", "relations"):
            if opt_list in entry:
                vals = entry.get(opt_list)
                if not isinstance(vals, list) or not all(isinstance(x, str) for x in vals):
                    errors.append(f"{eid}: invalid {opt_list}")
        if not bool(entry.get("wasPreviouslyLoaded", True)):
            unloaded_count += 1

        prov = entry.get("provenance")
        if not isinstance(prov, dict) or not any(prov.get(k) for k in ("commits", "branches", "reports", "journals", "rationaleLedgerIds")):
            errors.append(f"{eid}: missing provenance anchor")

        hit = _has_sensitive_text(entry)
        if hit:
            secret_hits += 1
            errors.append(f"{eid}: forbidden {hit}")

        for b in entry.get("sourceBindings") or []:
            if isinstance(b, dict) and b.get("path"):
                rel = _norm_rel_path(b["path"])
                if rel.startswith("..") or Path(b["path"]).is_absolute():
                    errors.append(f"{eid}: non-repo sourceBinding path")
                elif not b.get("optional"):
                    base_root = Path(root).resolve()
                    target_path = base_root / rel
                    if target_path.is_file():
                        actual_rel = _exact_disk_rel_path(base_root, target_path)
                        if actual_rel is not None and actual_rel != rel:
                            errors.append(f"{eid}:sourceBinding-case-mismatch:{rel}!={actual_rel}")

    missing_validity = [k for k, v in validity_counts.items() if v == 0]
    if missing_validity:
        errors.append(f"missing validityClass coverage: {','.join(missing_validity)}")

    return {
        "ok": len(errors) == 0,
        "schemaVersion": SCHEMA,
        "entryCount": len(doc.get("entries", [])),
        "previouslyUnloadedCount": unloaded_count,
        "validityCounts": validity_counts,
        "secretHits": secret_hits,
        "errors": errors,
    }


def record_entry(
    root: Path | str,
    entry: dict[str, Any],
    *,
    catalog_path: Path | str | None = None,
    dry_run: bool = False,
    upsert: bool = False,
) -> dict[str, Any]:
    """Append or conditionally update a verified knowledge record with dedupe and secret blocking."""
    if not isinstance(entry, dict):
        return {"ok": False, "outcome": "rejected", "reason": "entry-not-object"}
    eid = str(entry.get("id") or "").strip()
    if not eid:
        return {"ok": False, "outcome": "rejected", "reason": "missing-id"}
    if entry.get("validityClass") not in VALIDITY_CLASSES:
        return {"ok": False, "outcome": "rejected", "reason": "invalid-validity-class"}
    if entry.get("reliabilityTier") not in RELIABILITY_TIERS:
        return {"ok": False, "outcome": "rejected", "reason": "invalid-reliability-tier"}
    if entry.get("decision") not in DECISIONS:
        return {"ok": False, "outcome": "rejected", "reason": "invalid-decision"}
    if entry.get("domain") not in DOMAINS:
        return {"ok": False, "outcome": "rejected", "reason": "invalid-domain"}
    if "memoryTypes" in entry:
        mtypes = entry.get("memoryTypes")
        if not isinstance(mtypes, list) or not all(isinstance(mt, str) and mt in MEMORY_TYPES for mt in mtypes):
            return {"ok": False, "outcome": "rejected", "reason": "invalid-memory-types"}
    hit = _has_sensitive_text(entry)
    if hit:
        return {"ok": False, "outcome": "rejected", "reason": f"forbidden-{hit}"}

    path = catalog_path_for(root, catalog_path)
    if path.exists():
        doc, err = load_catalog(root, path)
        if err or doc is None:
            return {"ok": False, "outcome": "rejected", "reason": err or "catalog-unreadable"}
        doc = json.loads(json.dumps(doc))
    else:
        doc = {"schemaVersion": SCHEMA, "entries": []}
    for existing in doc["entries"]:
        if isinstance(existing, dict):
            existing.pop("_idx", None)

    prov = entry.get("provenance") if isinstance(entry.get("provenance"), dict) else {}
    commits = [str(c) for c in (prov.get("commits") or []) if c]
    outcome = "recorded"
    updated_idx: int | None = None
    for idx, existing in enumerate(doc["entries"]):
        if existing.get("id") == eid:
            if not upsert:
                return {"ok": True, "outcome": "duplicate", "reason": "duplicate-id", "id": eid}
            merged = dict(existing)
            for field in (
                "title", "period", "domain", "validityClass", "reliabilityTier",
                "decision", "summary", "rationale", "reuseGuidance",
                "validConditions", "revalidateWhen", "lastVerifiedAt",
                "memoryTypes", "relatedIds", "relations",
                "keywords", "pathPrefixes", "sourceBindings", "quantitativeMetrics",
            ):
                if field in entry and entry[field] not in (None, ""):
                    merged[field] = entry[field]
            old_prov = dict(existing.get("provenance") or {})
            for pk in ("commits", "branches", "reports", "journals", "rationaleLedgerIds"):
                merged_vals = list(dict.fromkeys([*(old_prov.get(pk) or []), *(prov.get(pk) or [])]))
                if merged_vals or pk in old_prov:
                    old_prov[pk] = merged_vals
            merged["provenance"] = old_prov
            doc["entries"][idx] = merged
            updated_idx = idx
            outcome = "updated"
            break
        ex_commits = (existing.get("provenance") or {}).get("commits") or []
        if commits and ex_commits and commits[0] == ex_commits[0] and existing.get("domain") == entry.get("domain"):
            return {"ok": True, "outcome": "duplicate", "reason": "duplicate-commit-domain", "id": existing.get("id")}

    if updated_idx is None:
        doc["entries"].append(entry)
    payload = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(payload) > MAX_CATALOG_BYTES:
        return {"ok": False, "outcome": "rejected", "reason": "catalog-max-bytes-exceeded"}
    if dry_run:
        return {"ok": True, "outcome": "plan", "plannedOutcome": outcome, "id": eid, "entryCount": len(doc["entries"]), "bytes": len(payload)}

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".catalog-", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    _CATALOG_CACHE.clear()
    return {"ok": True, "outcome": outcome, "id": eid, "entryCount": len(doc["entries"]), "bytes": len(payload)}


def evaluate_publication_materiality(candidate: dict[str, Any]) -> dict[str, Any]:
    """Decide whether a completed task merits GitHub publication/trailers (anti-noise gate)."""
    if not isinstance(candidate, dict):
        return {"publishAllowed": False, "score": 0, "threshold": 3, "reasons": [], "blockedReasons": ["invalid-candidate"]}

    blocked: list[str] = []
    reasons: list[str] = []
    score = 0

    hit = _has_sensitive_text(candidate)
    if hit:
        blocked.append(f"forbidden-{hit}")

    tier = str(candidate.get("reliabilityTier") or "")
    vcount = int(candidate.get("verifiedCheckCount") or 0)
    if tier in {"commit-verified", "test-verified"} or vcount >= 1:
        score += 2
        reasons.append("verified-check")
    else:
        blocked.append("unverified-work")

    paths = [str(p).replace("\\", "/").lower() for p in (candidate.get("paths") or []) if p]
    if paths and all(p.startswith(("var/", ".pytest_cache/", "data/agent-handoff/")) for p in paths):
        blocked.append("ephemeral-or-ops-only-churn")

    if str(candidate.get("decision") or "").strip():
        score += 1
        reasons.append("explicit-decision")
    if str(candidate.get("metricDelta") or "").strip():
        score += 1
        reasons.append("verified-metric-delta")
    if str(candidate.get("failedApproach") or "").strip():
        score += 1
        reasons.append("failure-lesson")
    if str(candidate.get("reportRef") or "").strip():
        score += 1
        reasons.append("linked-report")
    if bool(candidate.get("duplicateOfRecorded")):
        blocked.append("duplicate-provenance")

    if score < 3:
        blocked.append("materiality-score-below-threshold")

    return {
        "publishAllowed": len(blocked) == 0 and score >= 3,
        "score": score,
        "threshold": 3,
        "reasons": reasons,
        "blockedReasons": blocked,
    }


def _cmd_stats(root: Path, catalog_path: Path | None) -> dict[str, Any]:
    doc, err = load_catalog(root, catalog_path)
    if err or doc is None:
        return {"ok": False, "status": err or "catalog-unavailable"}
    entries = doc.get("entries", [])
    by_validity = {v: 0 for v in VALIDITY_CLASSES}
    by_domain: dict[str, int] = {}
    unloaded = 0
    for e in entries:
        v = str(e.get("validityClass") or "")
        if v in by_validity:
            by_validity[v] += 1
        d = str(e.get("domain") or "unknown")
        by_domain[d] = by_domain.get(d, 0) + 1
        if not bool(e.get("wasPreviouslyLoaded", True)):
            unloaded += 1
    return {
        "ok": True,
        "schemaVersion": SCHEMA,
        "totalEntries": len(entries),
        "previouslyUnloadedCount": unloaded,
        "byValidityClass": by_validity,
        "byDomain": by_domain,
    }


def conditional_recall(
    root: Path | str,
    *,
    ask: str = "",
    targets: list[str] | tuple[str, ...] | None = None,
    domain: str | None = None,
    memory_type: str | None = None,
    include_obsolete: bool = False,
    limit: int = 3,
    max_bytes: int = 1800,
    force_git: bool = False,
    catalog_path: Path | str | None = None,
) -> dict[str, Any]:
    """2-stage tiered recall: fast zero-Git catalog first; escalate to Git recall only when needed."""
    t0 = time.perf_counter()
    budget = max(256, int(max_bytes))
    cat_budget = max(256, budget - 200) if not force_git else min(budget, max(512, budget - 320))
    cat_res = query_catalog(
        root,
        ask=ask,
        targets=targets,
        domain=domain,
        memory_type=memory_type,
        include_obsolete=include_obsolete,
        limit=limit,
        max_bytes=cat_budget,
        catalog_path=catalog_path,
    )
    explicit_history = bool(_COMMIT_HISTORY_INTENT_RE.search(ask or ""))
    cat_entries = list(cat_res.get("entries") or [])
    cat_warnings = list(cat_res.get("warnings") or [])
    has_fresh_strong = any(
        e.get("sourceFreshness") in ("current", "doc-only")
        and int(e.get("score") or 0) >= 35
        and e.get("validityClass") != "NEEDS_VERIFICATION"
        for e in cat_entries
    ) or bool(cat_warnings)
    has_drift = any(
        e.get("sourceFreshness") in ("drifted", "deleted")
        or e.get("validityClass") == "NEEDS_VERIFICATION"
        for e in cat_entries[:1]
    )
    need_git = bool(force_git or explicit_history or not has_fresh_strong or has_drift)

    if not need_git:
        out = {
            **cat_res,
            "tierUsed": "catalog-fast",
            "gitFallbackTriggered": False,
            "escalationReason": "none",
            "gitEntries": [],
            "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 3),
        }
        while len(json.dumps(out, ensure_ascii=False).encode("utf-8")) > budget and len(out["entries"]) > 1:
            out["entries"] = out["entries"][:-1]
        out["bytes"] = len(json.dumps(out, ensure_ascii=False).encode("utf-8"))
        return out

    reason = (
        "force-git"
        if force_git
        else "explicit-commit-history"
        if explicit_history
        else "freshness-drift-or-verify"
        if has_drift
        else "catalog-miss"
    )
    git_only: list[dict[str, Any]] = []
    seen_ids = {str(e.get("id") or "") for e in cat_entries if e.get("id")}
    try:
        try:
            import git_experience_recall as ger
        except ImportError:
            from scripts import git_experience_recall as ger  # type: ignore
        ger_res = ger.recall(
            Path(root),
            ask=ask,
            targets=list(targets or ()),
            limit=limit,
            max_bytes=min(1200, max(450, budget // 2)),
            dedupe_provenance=True,
        )
        for row in ger_res.get("entries") or []:
            if not isinstance(row, dict):
                continue
            ref = str(row.get("ref") or "")
            src = str(row.get("source") or "")
            if (ref and ref in seen_ids) or src == "knowledge-catalog":
                continue
            git_only.append(row)
    except Exception:
        git_only = []

    out = {
        **cat_res,
        "tierUsed": "catalog+git-fallback",
        "gitFallbackTriggered": True,
        "escalationReason": reason,
        "gitEntries": git_only[:2],
        "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 3),
    }
    while len(json.dumps(out, ensure_ascii=False).encode("utf-8")) > budget and len(out["gitEntries"]) > 1:
        out["gitEntries"] = out["gitEntries"][:-1]
    while len(json.dumps(out, ensure_ascii=False).encode("utf-8")) > budget and len(out["entries"]) > 1:
        out["entries"] = out["entries"][:-1]
    while len(json.dumps(out, ensure_ascii=False).encode("utf-8")) > budget and out["gitEntries"]:
        slim_g = dict(out["gitEntries"][0])
        slim_g["summary"] = _clip_utf8(str(slim_g.get("summary") or ""), 80)
        slim_g["details"] = ""
        slim_g["pitfall"] = _clip_utf8(str(slim_g.get("pitfall") or ""), 64)
        out["gitEntries"] = [slim_g]
        if len(json.dumps(out, ensure_ascii=False).encode("utf-8")) > budget:
            out["gitEntries"] = []
            break
    out["bytes"] = len(json.dumps(out, ensure_ascii=False).encode("utf-8"))
    return out


def export_synergy_markdown(
    root: Path | str,
    *,
    surface: str = "all",
    max_bytes: int = 12000,
    catalog_path: Path | str | None = None,
) -> dict[str, Any]:
    """Build a sanitized, SHA-anchored synergy summary grouped by the 8 memory types."""
    doc, err = load_catalog(root, catalog_path)
    if err or doc is None:
        return {"ok": False, "error": err or "catalog-unavailable", "markdown": "", "bytes": 0}
    entries = list(doc.get("entries", []))
    if catalog_path is None:
        entries.extend(_load_cdr_virtual_entries(Path(root), entries))
    file_cache: dict[str, tuple[str, bytes] | None] = {}
    ranked_entries: list[tuple[tuple[Any, ...], dict[str, Any], str]] = []
    for e in entries:
        if not isinstance(e, dict) or _has_sensitive_text(e):
            continue
        vcls = str(e.get("validityClass") or "")
        if vcls == "CONFLICT_OR_OBSOLETE":
            continue
        fresh = evaluate_source_freshness(root, e.get("sourceBindings"), file_cache=file_cache)["state"]
        sort_key = (
            _FRESHNESS_WEIGHT.get(fresh, 0),
            1 if e.get("memoryTypes") else 0,
            str(e.get("lastVerifiedAt") or e.get("period") or ""),
            _VALIDITY_WEIGHT.get(vcls, 0),
            str(e.get("id") or ""),
        )
        ranked_entries.append((sort_key, e, fresh))
    ranked_entries.sort(key=lambda item: item[0], reverse=True)

    grouped: dict[str, list[str]] = {mt: [] for mt in MEMORY_TYPES}
    for _sk, e, fresh in ranked_entries:
        vcls = str(e.get("validityClass") or "")
        prov = e.get("provenance") if isinstance(e.get("provenance"), dict) else {}
        commits = ", ".join(str(c)[:8] for c in (prov.get("commits") or [])[:2]) or "-"
        reports = ", ".join(str(r) for r in (prov.get("reports") or [])[:1]) or "-"
        mtypes = infer_memory_types(e)
        reval = str(e.get("revalidateWhen") or "").strip()
        summary = _clip_utf8(str(e.get("summary") or ""), 150)
        line = f"- **{e.get('id')}** (`{vcls}/{fresh}`, commits `{commits}`, ref `{reports}`): {summary}"
        if reval:
            line += f" *(재검증: {_clip_utf8(reval, 90)})*"
        for mt in mtypes:
            grouped[mt].append(line)
    lines = [
        f"# AbandonWareAi 8대 기억 신호 시너지 피드 (`surface={surface}`)",
        "",
        f"- 정본 카탈로그: `{DEFAULT_CATALOG_REL}` (`{len(entries)}건`, 시크릿 0건)",
        "- 주의: GitHub 반영만으로 GPT Pro/DOT 내부 메모리가 자동 갱신되지 않으므로 이 문서와 `GITHUB_MEMORY_HUB.ko.md`를 진입점으로 사용한다.",
        "",
    ]
    labels = {
        "technical": "1. 기술적 기억 (구현 구조·메커니즘)",
        "decision": "2. 판단 기억 (채택·보류·철회 이유 및 조건)",
        "quantitative": "3. 정량 기억 (성능 측정·비교 조건)",
        "experience": "4. 경험 기억 (반복 오류·검증된 해결책)",
        "relational": "5. 관계 기억 (클래스·파이프라인 연결)",
        "handoff": "6. 인계 기억 (완료·미완료·다음 실행 조건)",
        "anti-regression": "7. 회귀 방지 기억 (오복원 위험·차단 기준)",
        "learning": "8. 학습 기억 (면접·포트폴리오 검증 자산)",
    }
    for mt in MEMORY_TYPES:
        rows = grouped.get(mt) or []
        lines.append(f"## {labels[mt]} ({len(rows)}건)")
        lines.extend(rows[:3] if rows else ["- (해당 항목 없음)"])
        lines.append("")
    md = _clip_utf8("\n".join(lines).rstrip() + "\n", max(512, int(max_bytes)))
    return {"ok": True, "surface": surface, "entryCount": len(entries), "bytes": len(md.encode("utf-8")), "markdown": md}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Selective historical development knowledge catalog CLI")
    sub = ap.add_subparsers(dest="command", required=True)

    q = sub.add_parser("query", help="Search historical knowledge selectively within UTF-8 byte cap")
    q.add_argument("--root", default=".")
    q.add_argument("--catalog", default=None)
    q.add_argument("--ask", default="")
    q.add_argument("--target", action="append", default=[])
    q.add_argument("--domain", choices=DOMAINS, default=None)
    q.add_argument("--memory-type", choices=MEMORY_TYPES, default=None)
    q.add_argument("--validity", choices=VALIDITY_CLASSES, default=None)
    q.add_argument("--include-obsolete", action="store_true")
    q.add_argument("--unloaded-only", action="store_true")
    q.add_argument("--limit", type=int, default=5)
    q.add_argument("--max-bytes", type=int, default=1800)
    q.add_argument("--json", action="store_true")

    cr = sub.add_parser("conditional-recall", help="2-stage recall: fast catalog first, escalate to git only on miss/drift/history intent")
    cr.add_argument("--root", default=".")
    cr.add_argument("--catalog", default=None)
    cr.add_argument("--ask", default="")
    cr.add_argument("--target", action="append", default=[])
    cr.add_argument("--domain", choices=DOMAINS, default=None)
    cr.add_argument("--memory-type", choices=MEMORY_TYPES, default=None)
    cr.add_argument("--include-obsolete", action="store_true")
    cr.add_argument("--limit", type=int, default=3)
    cr.add_argument("--max-bytes", type=int, default=1800)
    cr.add_argument("--force-git", action="store_true")
    cr.add_argument("--json", action="store_true")

    v = sub.add_parser("validate", help="Validate catalog schema, 5 validity states, and security")
    v.add_argument("--root", default=".")
    v.add_argument("--catalog", default=None)
    v.add_argument("--json", action="store_true")

    s = sub.add_parser("stats", help="Show counts by validity class and domain")
    s.add_argument("--root", default=".")
    s.add_argument("--catalog", default=None)
    s.add_argument("--json", action="store_true")

    r = sub.add_parser("record", help="Record a new verified catalog entry from JSON file or inline JSON")
    r.add_argument("--root", default=".")
    r.add_argument("--catalog", default=None)
    r.add_argument("--entry-json", required=True)
    r.add_argument("--upsert", action="store_true")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--json", action="store_true")

    ex = sub.add_parser("export-synergy", help="Export sanitized 8-signal synergy feed for GPT Pro / DOT / Codex Web")
    ex.add_argument("--root", default=".")
    ex.add_argument("--catalog", default=None)
    ex.add_argument("--surface", choices=("all", "gptpro", "dot", "codex-web"), default="all")
    ex.add_argument("--max-bytes", type=int, default=12000)
    ex.add_argument("--output", default="")
    ex.add_argument("--json", action="store_true")

    g = sub.add_parser("gate-publish", help="Evaluate GitHub publication materiality for a task")
    g.add_argument("--verified-checks", type=int, default=0)
    g.add_argument("--reliability", default="commit-verified")
    g.add_argument("--decision", default="")
    g.add_argument("--report-ref", default="")
    g.add_argument("--metric-delta", default="")
    g.add_argument("--failed-approach", default="")
    g.add_argument("--path", action="append", default=[])
    g.add_argument("--json", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    args = build_parser().parse_args(argv)
    if args.command == "query":
        res = query_catalog(
            Path(args.root),
            ask=args.ask,
            targets=args.target,
            domain=args.domain,
            memory_type=args.memory_type,
            validity=args.validity,
            include_obsolete=args.include_obsolete,
            previously_unloaded_only=args.unloaded_only,
            limit=args.limit,
            max_bytes=args.max_bytes,
            catalog_path=args.catalog,
        )
        if args.json:
            # Reserve os.linesep bytes (2 on Windows CRLF, 1 on POSIX LF) for stdout newline
            eol_bytes = len(os.linesep.encode("utf-8"))
            max_payload = max(254, args.max_bytes - eol_bytes)
            pretty = json.dumps(res, ensure_ascii=False, indent=2)
            if len(pretty.replace("\n", os.linesep).encode("utf-8")) + eol_bytes <= args.max_bytes:
                print(pretty)
            else:
                compact_res = res if res.get("status") != "ok" and _json_bytes(res) <= max_payload else query_catalog(
                    Path(args.root),
                    ask=args.ask,
                    targets=args.target,
                    domain=args.domain,
                    memory_type=args.memory_type,
                    validity=args.validity,
                    include_obsolete=args.include_obsolete,
                    previously_unloaded_only=args.unloaded_only,
                    limit=args.limit,
                    max_bytes=max_payload,
                    catalog_path=args.catalog,
                )
                if _json_bytes(compact_res) > max_payload:
                    compact_res = dict(compact_res, entries=[], warnings=[], ask="")
                    compact_res["bytes"] = _json_bytes(compact_res)
                print(json.dumps(compact_res, ensure_ascii=False, separators=(",", ":")))
        else:
            print(format_compact_digest(res, max_bytes=args.max_bytes) or "(no historical catalog matches)")
        return 0 if res.get("status") == "ok" else 2
    if args.command == "conditional-recall":
        res = conditional_recall(
            Path(args.root),
            ask=args.ask,
            targets=args.target,
            domain=args.domain,
            memory_type=args.memory_type,
            include_obsolete=args.include_obsolete,
            limit=args.limit,
            max_bytes=args.max_bytes,
            force_git=args.force_git,
            catalog_path=args.catalog,
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, separators=(",", ":")))
        else:
            head = f"[{res.get('tierUsed')}] gitFallback={res.get('gitFallbackTriggered')} reason={res.get('escalationReason')} elapsedMs={res.get('elapsedMs')}"
            digest = format_compact_digest(res, max_bytes=max(400, args.max_bytes - 160))
            extra = [
                f"- [git:{g.get('sourceFreshness', '?')}] {g.get('ref', '')}: {_clip_utf8(str(g.get('summary') or ''), 120)}"
                for g in (res.get("gitEntries") or [])
            ]
            print("\n".join([head, *([digest] if digest else []), *extra]))
        return 0 if res.get("status") == "ok" else 2
    if args.command == "validate":
        res = validate_catalog(Path(args.root), args.catalog)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"validate ok={res['ok']} entries={res.get('entryCount', 0)} errors={len(res.get('errors', []))}")
        return 0 if res.get("ok") else 2
    if args.command == "stats":
        res = _cmd_stats(Path(args.root), Path(args.catalog) if args.catalog else None)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 2
    if args.command == "record":
        raw = args.entry_json.strip()
        data = json.loads(raw) if raw.startswith("{") else json.loads(Path(raw).read_text(encoding="utf-8-sig"))
        res = record_entry(Path(args.root), data, catalog_path=args.catalog, dry_run=args.dry_run, upsert=args.upsert)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 2
    if args.command == "export-synergy":
        res = export_synergy_markdown(Path(args.root), surface=args.surface, max_bytes=args.max_bytes, catalog_path=args.catalog)
        if args.output and res.get("ok"):
            out_p = Path(args.output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(res["markdown"], encoding="utf-8")
        if args.json:
            print(json.dumps({k: v for k, v in res.items() if k != "markdown"} | ({"output": args.output} if args.output else {}), ensure_ascii=False, indent=2))
        else:
            print(res.get("markdown") or "")
        return 0 if res.get("ok") else 2
    if args.command == "gate-publish":
        res = evaluate_publication_materiality({
            "verifiedCheckCount": args.verified_checks,
            "reliabilityTier": args.reliability,
            "decision": args.decision,
            "reportRef": args.report_ref,
            "metricDelta": args.metric_delta,
            "failedApproach": args.failed_approach,
            "paths": args.path,
        })
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["publishAllowed"] else 3
    return 2


if __name__ == "__main__":
    sys.exit(main())
