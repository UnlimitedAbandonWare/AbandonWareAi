#!/usr/bin/env python3
# scripts/grokbot_memory_primer.py
"""
GrokBot 3-Tier Memory Primer (read-only, $0 local).

Builds a bounded primer to paste at GrokBot session start so working context
does not get lost-in-the-middle:

  Tier 1 Working Memory   : active source-edit leases, in-progress journals,
                            git dirty-path count.
  Tier 2 Episodic Memory  : latest brief-registry entries + most recent
                            GrokBot sessions from sessions_index.json.
  Tier 3 Semantic / Core  : Project Root, primary surface, key operating
                            rules, GrokBot tone (`한 줄:`, `말로: 「…」`).

Usage:
  python -B scripts/grokbot_memory_primer.py
      [--format markdown|text|json] [--max-chars 2500] [--copy] [--quiet]

`--copy` pipes the primer to PowerShell Set-Clipboard (Windows). Clipboard
failure is non-fatal: the primer is still printed to stdout.
"""
import argparse
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone, timedelta

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
LEASE_GLOB = os.path.join(ROOT, "__patch_drop__", "source-edit-locks", "*.lock", "lease.json")
JOURNAL_GLOB = os.path.join(ROOT, "data", "agent-handoff", "codex-autonomy", "*", "journal.json")
BRIEFS_JSONL = os.path.join(ROOT, "data", "agent-handoff", "brief-registry", "briefs.jsonl")
SESSIONS_INDEX = os.path.join(ROOT, "data", "agent-handoff", "grokbot", "sessions_index.json")

KST = timezone(timedelta(hours=9))
DEFAULT_MAX_CHARS = 2500

# --- secret masking (defense in depth: sources are titles/topics only, but
# paste-target text still gets a cheap scrub before leaving the tool) ---
_KV_SECRET = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd|authorization|bearer)"
    r"(\s*[:=]\s*|\s+)['\"]?[^\s'\"]{6,}['\"]?")
_TOKEN_SECRET = re.compile(
    r"\b(sk-[A-Za-z0-9_-]{8,}|xox[baprs]-[A-Za-z0-9-]{8,}|ghp_[A-Za-z0-9]{8,}|"
    r"glpat-[A-Za-z0-9_-]{8,}|AKIA[0-9A-Z]{16})\b")


def mask_secrets(text):
    """Return text with secret-shaped values replaced by `***` (key kept)."""
    if not text:
        return text
    text = _KV_SECRET.sub(lambda m: m.group(1) + m.group(2) + "***", text)
    return _TOKEN_SECRET.sub("***", text)


def _clip(text, n):
    text = mask_secrets(str(text or "").replace("\n", " ").replace("|", "/").strip())
    return text if len(text) <= n else text[: max(0, n - 1)].rstrip() + "~"


def _brief_summary(row):
    """Human-ish one-liner: prefer summaryKo; drop HTML comments and @skill lines."""
    raw = str(row.get("summaryKo") or "").strip()
    if not raw or raw.startswith("(") and "미열람" in raw:
        raw = str(row.get("topic") or "")
    raw = re.sub(r"<!--.*?-->", " ", raw)
    parts = [p.strip() for p in re.split(r"[\n\r]+", raw)
             if p.strip() and not p.strip().startswith(("@", "<!--", "#"))]
    return _clip(" ".join(parts) or str(row.get("topic") or ""), 60)


def _iso_to_dt(value):
    """Return aware time, UTC when representable; legacy naive ISO means UTC."""
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        try:
            return moment.astimezone(timezone.utc)
        except OverflowError:
            # Valid boundary offsets remain comparable without materializing UTC.
            return moment
    except Exception:
        return None


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return json.load(f)
    except Exception:
        return None


# ---------------- Tier 1: working memory ----------------

def collect_active_leases(now=None):
    """Active (not expired) source-edit leases: topic + target count only."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    leases = []
    for path in glob.glob(LEASE_GLOB):
        data = _read_json(path) or {}
        topic = data.get("topic") or os.path.basename(os.path.dirname(path)).replace(".lock", "")
        exp = _iso_to_dt(data.get("expiresAtUtc") or data.get("expiresAt"))
        # Unknown expiry stays conservatively active; the primer grants no release.
        status = "expired" if (exp and exp < now) else "active"
        leases.append({
            "topic": topic,
            "status": status,
            "targets": len(data.get("targetPaths") or []),
            "expiresAtUtc": data.get("expiresAtUtc") or "",
        })
    leases.sort(key=lambda x: (x["status"] != "active", x["topic"]))
    return leases


def _safe_mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def collect_active_journals(max_scan=96, root=ROOT):
    """In-progress work journals: taskId + agent + short purpose (bounded mtime scan)."""
    pattern = os.path.join(root, "data", "agent-handoff", "codex-autonomy", "*", "journal.json")
    candidates = glob.glob(pattern)
    if isinstance(max_scan, int) and max_scan > 0 and len(candidates) > max_scan:
        candidates.sort(key=_safe_mtime, reverse=True)
        candidates = candidates[:max_scan]
    journals = []
    for path in candidates:
        data = _read_json(path) or {}
        if data.get("status") != "in_progress":
            continue
        journals.append({
            "taskId": data.get("taskId") or os.path.basename(os.path.dirname(path)),
            "agent": data.get("agent") or "",
            "purpose": _clip(data.get("purpose") or "", 60),
            "updatedAtUtc": data.get("updatedAtUtc") or "",
        })
    journals.sort(key=lambda x: x["updatedAtUtc"], reverse=True)
    return journals


def git_dirty_count(root=ROOT, skip_git=False):
    """Count of `git status --porcelain` paths; None when skipped or git is unavailable."""
    if skip_git:
        return None
    try:
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        out = subprocess.run(
            ["git", "--no-optional-locks", "-C", root, "status", "--porcelain"],
            capture_output=True, text=True, timeout=15, env=env)
        if out.returncode != 0:
            return None
        return sum(1 for line in out.stdout.splitlines() if line.strip())
    except Exception:
        return None


def tier1_working(now=None, *, skip_git=False, root=ROOT):
    return {
        "leases": collect_active_leases(now=now),
        "journals": collect_active_journals(root=root),
        "gitDirty": git_dirty_count(root=root, skip_git=skip_git),
    }


# ---------------- Tier 2: episodic memory ----------------

_WORD_TOKEN_RE = re.compile(r"[^\W_]{2,48}", re.UNICODE)
_SAFE_TASK_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$")
_AUTO_COMMIT_RE = re.compile(r"^AUTO:committed=([0-9a-fA-F]{7,64})(?:\s|$)")
_AUTO_EXP_RE = re.compile(r"^AUTO:experience\s+committed=([0-9a-fA-F]{7,64})\b", re.IGNORECASE)
_EXP_FIELD_RE = re.compile(
    r"^[ \t]*(?:[-*+][ \t]+)?(pattern|failed-approach|pitfall|follow-up|followup|acceptance):[ \t]*(.+)$",
    re.IGNORECASE,
)


def _norm_rel_paths(scope=None, paths=None):
    merged = []
    for src in (scope, paths):
        if not src:
            continue
        items = [src] if isinstance(src, str) else list(src)
        for item in items:
            if not isinstance(item, str):
                continue
            for part in item.split(","):
                clean_p = part.strip().replace("\\", "/")
                while clean_p.startswith("./"):
                    clean_p = clean_p[2:]
                clean_p = clean_p.strip("/")
                if clean_p and clean_p not in merged:
                    merged.append(clean_p)
    return merged


def _query_terms(query=None):
    if not query:
        return []
    seen = []
    for tok in _WORD_TOKEN_RE.findall(str(query).casefold()):
        if tok not in seen:
            seen.append(tok)
    return seen[:16]


def _has_selector(task_id=None, scope=None, paths=None, query=None):
    return bool(str(task_id or "").strip() or _norm_rel_paths(scope, paths) or _query_terms(query))


def _path_overlap(a, b):
    ac, bc = a.casefold().strip("/"), b.casefold().strip("/")
    return bool(ac and bc and (ac == bc or ac.startswith(bc + "/") or bc.startswith(ac + "/")))


def _score_candidate(*, item_task_id="", item_paths=(), text="", when_key="",
                     task_id=None, target_paths=(), terms=()):
    tid_q = str(task_id or "").strip().casefold()
    tid_item = str(item_task_id or "").strip().casefold()
    norm_item_paths = _norm_rel_paths(None, item_paths)
    hay = " ".join([tid_item, *(p.casefold() for p in norm_item_paths),
                    str(text or "").casefold().replace("\\", "/")])

    if tid_q:
        if tid_item and tid_item == tid_q:
            task_hit = 2
        elif tid_q in hay or (tid_item and tid_item in tid_q):
            task_hit = 1
        else:
            task_hit = 0
    else:
        task_hit = 0

    path_hits = 0
    for tp in target_paths:
        tpc = tp.casefold()
        if any(_path_overlap(ip, tp) for ip in norm_item_paths) or tpc in hay:
            path_hits += 1

    hay_words = set(_WORD_TOKEN_RE.findall(hay))
    term_hits = sum(1 for t in terms if t in hay_words or t in hay)

    if task_hit == 0 and path_hits == 0 and term_hits == 0:
        return None
    return (task_hit, path_hits, term_hits, str(when_key or ""))


_INACTIVE_BRIEF_STATUSES = frozenset({"SUPERSEDED", "REVOKED", "DROPPED", "CANCELLED", "OBSOLETE", "EXPIRED"})


def _is_inactive_brief(row):
    if not isinstance(row, dict):
        return True
    status = str(row.get("status") or "").strip().upper()
    if status in _INACTIVE_BRIEF_STATUSES or row.get("superseded") is True or row.get("revoked") is True:
        return True
    summary = str(row.get("summaryKo") or "").strip().upper()
    return summary.startswith(("[SUPERSEDED", "[REVOKED", "[DROPPED"))


def recent_briefs(limit=3, path=BRIEFS_JSONL, *, task_id=None, scope=None, paths=None, query=None):
    rows = []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                    if not _is_inactive_brief(parsed):
                        rows.append(parsed)
                except Exception:
                    continue
    except Exception:
        return []
    limit_n = max(0, int(limit))
    if limit_n == 0:
        return []
    if not _has_selector(task_id, scope, paths, query):
        rows.sort(key=lambda r: r.get("atKst") or "", reverse=True)
        selected = rows[:limit_n]
    else:
        t_paths = _norm_rel_paths(scope, paths)
        terms = _query_terms(query)
        scored = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            r_paths = [r.get("repoPath") or "", *(r.get("paths") or []), *(r.get("targetPaths") or [])]
            blob = " ".join(str(r.get(k) or "") for k in ("topic", "summaryKo", "agent", "repoPath", "downloadsPath"))
            sc = _score_candidate(
                item_task_id=r.get("taskId") or r.get("id") or "",
                item_paths=r_paths,
                text=blob,
                when_key=r.get("atKst") or "",
                task_id=task_id,
                target_paths=t_paths,
                terms=terms,
            )
            if sc is not None:
                scored.append((sc, r))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        selected = [r for _, r in scored[:limit_n]]
    return [{
        "atKst": r.get("atKst") or "",
        "agent": r.get("agent") or "",
        "topic": r.get("topic") or "",
        "summary": _brief_summary(r),
    } for r in selected]


def recent_sessions(limit=3, path=SESSIONS_INDEX, *, task_id=None, scope=None, paths=None, query=None):
    data = _read_json(path) or {}
    sessions = [s for s in (data.get("sessions") or []) if isinstance(s, dict)]
    limit_n = max(0, int(limit))
    if limit_n == 0:
        return []
    if not _has_selector(task_id, scope, paths, query):
        sessions.sort(key=lambda s: s.get("updated_at") or s.get("created_at") or "", reverse=True)
        selected = sessions[:limit_n]
    else:
        t_paths = _norm_rel_paths(scope, paths)
        terms = _query_terms(query)
        scored = []
        for s in sessions:
            when_key = s.get("updated_at") or s.get("created_at") or ""
            blob = " ".join(str(s.get(k) or "") for k in (
                "id", "title", "summary", "last_turn_summary", "first_prompt", "last_user_prompt", "head_branch"
            ))
            sc = _score_candidate(
                item_task_id=s.get("id") or "",
                item_paths=s.get("paths") or (),
                text=blob,
                when_key=when_key,
                task_id=task_id,
                target_paths=t_paths,
                terms=terms,
            )
            if sc is not None:
                scored.append((sc, s))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        selected = [s for _, s in scored[:limit_n]]
    return [{
        "id": (s.get("id") or "")[:12],
        "title": _clip(s.get("title") or s.get("summary") or "untitled", 48),
        "updated": (s.get("updated_at") or "")[:16].replace("T", " "),
        "model": s.get("model") or "",
    } for s in selected]


_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_MAX_FINGERPRINT_BYTES = 2 * 1024 * 1024


def _file_sha256_bounded(path):
    try:
        st = os.lstat(path)
        if not os.path.isfile(path) or os.path.islink(path) or st.st_size > _MAX_FINGERPRINT_BYTES:
            return None
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read(_MAX_FINGERPRINT_BYTES + 1)).hexdigest().lower()
    except OSError:
        return None


def _extract_sha_mapping(obj, fields):
    pinned = {}
    if not isinstance(obj, dict):
        return pinned
    for field in fields:
        mapping = obj.get(field)
        if isinstance(mapping, dict):
            for k, v in mapping.items():
                sha_v = v.get("sha256") if isinstance(v, dict) else v
                if isinstance(k, str) and isinstance(sha_v, str) and _SHA256_HEX_RE.fullmatch(sha_v.strip()):
                    norm_k = _norm_rel_paths(None, [k])
                    if norm_k:
                        pinned[norm_k[0]] = sha_v.strip().lower()
    return pinned


def _valid_commit_token(raw):
    val = str(raw or "").strip().lower()
    return val if val and re.fullmatch(r"[0-9a-f]{7,64}", val) else ""


def _collect_postimage_sources(task_dir_path, doc):
    """Return ordered list of independent (pins, explicit_commit, allow_default_latest) records.

    Never mix `commit` metadata from one document with `postimages` from another document.
    """
    sources = []
    doc_pins = _extract_sha_mapping(doc, ("postimageSha256", "fileSha256", "fileHashes"))
    doc_commit = _valid_commit_token(doc.get("postimageCommit") or doc.get("latestCommit"))
    if doc_pins:
        sources.append((doc_pins, doc_commit, not bool(doc_commit)))
    try:
        ckpts = glob.glob(os.path.join(task_dir_path, "*", "checkpoint.json"))
        ckpts.sort(key=_safe_mtime, reverse=True)
        for idx, cp in enumerate(ckpts[:4]):
            cdoc = _read_json(cp)
            if not isinstance(cdoc, dict):
                continue
            cp_pins = _extract_sha_mapping(cdoc, ("postimages", "after", "postimageSha256"))
            if not cp_pins:
                continue
            cp_commit = _valid_commit_token(cdoc.get("commit") or cdoc.get("commitSha"))
            # Only the newest checkpoint (idx == 0) may fall back to default_latest_key when untagged
            sources.append((cp_pins, cp_commit, idx == 0 and not bool(cp_commit)))
    except OSError:
        pass
    return sources


def _evaluate_commit_freshness(live_hashes, missing_any, unverified_any, j_paths, pinned):
    """Compare live file bytes against a specific commit's pinned SHA-256 digests."""
    if not j_paths:
        return "unscoped"
    if missing_any:
        return "missing_target"
    if unverified_any or not pinned:
        return "unverified_fingerprint"
    for rel_p, expected_sha in pinned.items():
        if rel_p in live_hashes and live_hashes[rel_p] != expected_sha:
            return "drifted"
    if all(rel_p in pinned and live_hashes.get(rel_p) == pinned[rel_p] for rel_p in j_paths):
        return "current"
    return "unverified_fingerprint"


def recent_commit_experiences(limit=3, root=ROOT, *, task_id=None, scope=None, paths=None, query=None, max_scan=64):
    """Read AUTO:committed and AUTO:experience records from local work_journal (0 subprocesses)."""
    limit_n = max(0, int(limit))
    if limit_n == 0:
        return []
    autonomy_base = os.path.join(root, "data", "agent-handoff", "codex-autonomy")
    ordered_files = []
    seen_files = set()
    tid_clean = str(task_id or "").strip()
    if tid_clean and _SAFE_TASK_RE.fullmatch(tid_clean):
        direct = os.path.join(autonomy_base, tid_clean, "journal.json")
        if os.path.isfile(direct):
            ordered_files.append(direct)
            seen_files.add(os.path.normcase(os.path.abspath(direct)))
    all_j = glob.glob(os.path.join(autonomy_base, "*", "journal.json"))
    all_j.sort(key=_safe_mtime, reverse=True)
    for jf in all_j:
        norm_jf = os.path.normcase(os.path.abspath(jf))
        if norm_jf in seen_files:
            continue
        ordered_files.append(jf)
        seen_files.add(norm_jf)
        if len(ordered_files) >= max(1, int(max_scan)):
            break

    merged = {}
    order_keys = []
    for jf in ordered_files:
        doc = _read_json(jf)
        if not isinstance(doc, dict):
            continue
        j_tid = str(doc.get("taskId") or os.path.basename(os.path.dirname(jf)))
        j_paths = _norm_rel_paths(None, doc.get("plannedScope") or [])
        j_updated = str(doc.get("updatedAtUtc") or "")
        live_hashes = {}
        missing_any = False
        unverified_any = False
        for rel_p in j_paths:
            full_p = os.path.join(root, *rel_p.split("/"))
            if not os.path.isfile(full_p) or os.path.islink(full_p):
                missing_any = True
                break
            h = _file_sha256_bounded(full_p)
            if h is None:
                unverified_any = True
            else:
                live_hashes[rel_p] = h

        journal_keys = []
        committed_keys = []
        event_pinned_by_key = {}
        for ev in doc.get("events") or ():
            if not isinstance(ev, dict):
                continue
            raw_txt = str(ev.get("text") or "").strip()
            ev_pins = _extract_sha_mapping(ev, ("postimageSha256", "fileSha256", "fileHashes"))
            ev_commits = [str(c).strip().lower() for c in (ev.get("commits") or ()) if isinstance(c, str) and c.strip()]
            if not raw_txt or raw_txt.startswith("AUTO:deferred="):
                for c_sha in ev_commits:
                    event_pinned_by_key.setdefault((j_tid, c_sha), {}).update(ev_pins)
                continue
            m_com = _AUTO_COMMIT_RE.match(raw_txt)
            m_exp = _AUTO_EXP_RE.match(raw_txt)
            if not m_com and not m_exp:
                for c_sha in ev_commits:
                    event_pinned_by_key.setdefault((j_tid, c_sha), {}).update(ev_pins)
                continue
            sha = (m_com.group(1) if m_com else m_exp.group(1)).lower()
            key = (j_tid, sha)
            if ev_pins:
                event_pinned_by_key.setdefault(key, {}).update(ev_pins)
            if key not in journal_keys:
                journal_keys.append(key)
            # ONLY actual AUTO:committed=<sha> events advance the latest commit pointer;
            # a late AUTO:experience note for an earlier commit must NEVER steal latest_committed_key.
            if m_com:
                if key in committed_keys:
                    committed_keys.remove(key)
                committed_keys.append(key)
            if key not in merged:
                merged[key] = {
                    "taskId": j_tid,
                    "commit": sha[:12],
                    "pattern": "",
                    "failedApproach": "",
                    "followUp": "",
                    "acceptanceClaim": "",
                    "paths": j_paths[:4],
                    "scopeState": "unverified_fingerprint" if j_paths else "unscoped",
                    "updatedAtUtc": str(ev.get("at") or j_updated),
                }
                order_keys.append(key)
            rec = merged[key]
            if m_com and ev.get("at") and str(ev.get("at")) > rec["updatedAtUtc"]:
                rec["updatedAtUtc"] = str(ev.get("at"))
            if m_exp:
                for line in raw_txt.splitlines()[1:]:
                    fm = _EXP_FIELD_RE.match(line)
                    if not fm:
                        continue
                    kind_k = fm.group(1).casefold()
                    val = _clip(fm.group(2), 90)
                    if kind_k == "pattern" and not rec["pattern"]:
                        rec["pattern"] = val
                    elif kind_k in ("failed-approach", "pitfall") and not rec["failedApproach"]:
                        rec["failedApproach"] = val
                    elif kind_k in ("follow-up", "followup") and not rec["followUp"]:
                        rec["followUp"] = val
                    elif kind_k == "acceptance" and not rec["acceptanceClaim"]:
                        rec["acceptanceClaim"] = val

        # Evaluate per-commit freshness without cross-source metadata bleed:
        # Each postimage source binds ONLY using its own explicit commit (if present) or default_latest_key.
        if committed_keys:
            default_latest_key = committed_keys[-1]
        elif len(journal_keys) == 1:
            default_latest_key = journal_keys[0]
        else:
            default_latest_key = None

        resolved_pins_by_key = {k: dict(event_pinned_by_key.get(k) or {}) for k in journal_keys}
        for src_pins, src_commit, allow_default in _collect_postimage_sources(os.path.dirname(jf), doc):
            target_key = None
            if src_commit:
                matches = [k for k in journal_keys if k[1].startswith(src_commit) or src_commit.startswith(k[1])]
                if len(matches) == 1:
                    target_key = matches[0]
            elif allow_default:
                target_key = default_latest_key
            if target_key is not None and target_key in resolved_pins_by_key:
                for pk, pv in src_pins.items():
                    resolved_pins_by_key[target_key].setdefault(pk, pv)

        for key in journal_keys:
            merged[key]["scopeState"] = _evaluate_commit_freshness(
                live_hashes, missing_any, unverified_any, j_paths, resolved_pins_by_key[key]
            )

    candidates = [merged[k] for k in order_keys]
    if not _has_selector(task_id, scope, paths, query):
        candidates.sort(key=lambda r: r.get("updatedAtUtc") or "", reverse=True)
        return candidates[:limit_n]

    t_paths = _norm_rel_paths(scope, paths)
    terms = _query_terms(query)
    scored = []
    for rec in candidates:
        blob = " ".join([
            rec["taskId"], rec["commit"], rec["pattern"], rec["failedApproach"],
            rec["followUp"], rec["acceptanceClaim"],
        ])
        sc = _score_candidate(
            item_task_id=rec["taskId"],
            item_paths=rec["paths"],
            text=blob,
            when_key=rec["updatedAtUtc"],
            task_id=task_id,
            target_paths=t_paths,
            terms=terms,
        )
        if sc is not None:
            scored.append((sc, rec))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [r for _, r in scored[:limit_n]]


def _historical_catalog_experiences(*, task_id=None, scope=None, paths=None, query=None, root=ROOT):
    if not _has_selector(task_id, scope, paths, query):
        return []
    try:
        try:
            from dev_knowledge_catalog import recall_candidates
        except ModuleNotFoundError:
            from scripts.dev_knowledge_catalog import recall_candidates
    except Exception:
        return []
    ask = " ".join(part.strip() for part in (query or "", task_id or "") if part and str(part).strip())
    t_paths = _norm_rel_paths(scope, paths)
    try:
        return recall_candidates(root, ask=ask, targets=t_paths, limit=2, max_bytes=1200)
    except Exception:
        return []


def tier2_episodic(*, task_id=None, scope=None, paths=None, query=None, root=ROOT):
    exps = list(recent_commit_experiences(
        root=root, task_id=task_id, scope=scope, paths=paths, query=query
    ))
    seen_ids = {r.get("taskId") for r in exps if r.get("taskId")}
    for cand in _historical_catalog_experiences(
        task_id=task_id, scope=scope, paths=paths, query=query, root=root
    ):
        tid = cand.get("taskId")
        if tid and tid not in seen_ids:
            seen_ids.add(tid)
            exps.append(cand)
    return {
        "briefs": recent_briefs(task_id=task_id, scope=scope, paths=paths, query=query),
        "sessions": recent_sessions(task_id=task_id, scope=scope, paths=paths, query=query),
        "experience": exps,
    }


# ---------------- Tier 3: semantic / core rules ----------------

def tier3_semantic():
    return {
        "projectRoot": ROOT,
        "primarySurface": "/chat (local http://127.0.0.1:18180/chat, public https://abandonwareai.kro.kr/chat)",
        "rules": [
            "secrets = env names only; never print values",
            "no push/pull/commit/add -A; conditional local git via agent_git_vibe_commit.py",
            "other agents' leases/journals/staging = hands off",
            "verification target = main /chat; interview page is debug-only",
            "reversible local = Self-Ask AUTO; irreversible = ASK_ONCE once",
        ],
        "tone": [
            "첫 줄 결론(예/아니오/판정/추천), 서두·반복 질문 금지",
            "답 끝에 `한 줄:` 요약; 지시서엔 `말로: 「…」` 한 줄",
            "한국어 쉬운 존댓말, 답은 2~3덩어리",
        ],
    }


# Native-model selection comes from the current project policy and user's turn.
_NATIVE_MODEL_POLICY = (
    "docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#carbon-primary-commander-correction"
)
_NATIVE_MODEL = re.compile(
    r"\b(?:gemini[ -]+4[ -]+(?:neon|argon|carbon|hydrogen)|"
    r"neon(?![-_ .:/]?(?:postgres(?:ql)?|db|database|sql)\b)|argon|carbon|hydrogen)\b|(?:네온|아르곤|카본|하이드로젠)",
    re.IGNORECASE,
)
_NON_MODEL_TERMS = re.compile(
    r"\b(?:Neon[-_\s]+Postgres(?:ql)?|Postgres(?:ql)?\s*\(Neon\)|"
    r"neon[-_](?:db|database|sql|serverless|pool|branch|driver|storage)|"
    r"carbon[ -]+(?:fiber|fibre|steel|dioxide|emissions|footprint)|"
    r"hydrogen[ -]+(?:fuel|energy|electrolysis|storage|pipeline|project))\b", re.I,
)
_NATIVE_CONTEXT = re.compile(
    r"\b(?:commander|planner|orchestrator|fallback|excluded|forbidden)\b|"
    r"(?:지휘|승격|폴백|오케스트레이터|플래너|제외|금지)", re.IGNORECASE,
)
_NATIVE_SCOPE = re.compile(
    r"\b(?:antigravity|agy|gemini|model|extra[ -]high)\b|(?:안티그래비티|제미나이|모델|엑스트라 하이)", re.I,
)
_NATIVE_CHOICE = re.compile(
    r"\b(?:escalate|select|prefer|recommend|default|promote|primary|switch|use|exclude|forbid)\b|"
    r"(?:선택|전환|추천|주력|기본|우선|사용|제외|금지)", re.I,
)
_SHORT_NATIVE_ROLE = re.compile(
    r"(?:neon|argon|carbon|hydrogen)\s+(?:is\s+)?(?:primary|default|fallback|excluded|forbidden)[.!]?|"
    r"(?:exclude|forbid)\s+(?:gemini[-_ ]?4[-_ ]?)?(?:neon|argon|carbon|hydrogen)[.!]?|"
    r"(?:네온|아르곤|카본|하이드로젠)\s*(?:주력|기본|폴백|제외|금지|(?:으?로)\s*(?:자동\s*)?전환)[.!]?", re.I,
)
_DIRECT_NATIVE_CHOICE = re.compile(
    r"(?:use|switch to|default to|select|prefer|choose|run|promote|escalate to)\s+"
    r"(?:the\s+)?(?:gemini[ -]+4[ -]+)?(?:neon|argon|carbon|hydrogen)\b"
    r"(?:\s+for\s+(?:architecture|coding|development|debugging|implementation|planning|"
    r"review|testing|verification)\b[^.!?]*)?\s*[.!?]?|"
    r"(?:네온|아르곤|카본|하이드로젠)\s*(?:을|를)\s*(?:선택|사용|추천)(?:한다|하세요)?[.!?]?",
    re.I,
)
_RECALLED_TEXT_FIELDS = (
    "topic", "summary", "title", "model", "pattern", "failedApproach", "followUp", "acceptanceClaim",
)


def native_model_policy_ref(root) -> str:
    """Return the repository-local authority for the automatic recall boundary."""
    path = _NATIVE_MODEL_POLICY.split("#", 1)[0]
    return _NATIVE_MODEL_POLICY if os.path.isfile(os.path.join(root, path)) else ""


def recalled_native_model_policy(*parts) -> bool:
    """Identify recalled model-selection advice, preserving database and domain terms."""
    text = _NON_MODEL_TERMS.sub("", " ".join(str(part or "") for part in parts))
    return any(
        _NATIVE_MODEL.search(sentence) and (
            _NATIVE_CONTEXT.search(sentence)
            or (_NATIVE_SCOPE.search(sentence) and _NATIVE_CHOICE.search(sentence))
            or _SHORT_NATIVE_ROLE.fullmatch(sentence.strip())
            or _DIRECT_NATIVE_CHOICE.fullmatch(sentence.strip())
        )
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", text)
    )


def _native_policy_episode(row):
    return recalled_native_model_policy(*(row.get(field) for field in _RECALLED_TEXT_FIELDS))


# ---------------- assembly ----------------

def _fmt_md(data):
    t1, t2, t3 = data["t1"], data["t2"], data["t3"]
    leases_a = [l for l in t1["leases"] if l["status"] == "active"]
    lease_txt = ", ".join(f"{_clip(l['topic'], 28)}({l['targets']})" for l in leases_a[:4]) or "none"
    dirty = t1["gitDirty"]
    task_hdr = f" task={data['taskId']}" if data.get("taskId") else ""
    t2_mode = "scoped" if data.get("scoped") else "latest"
    lines = [
        f"[GROKBOT-MEMORY-PRIMER] {data['generatedAtKst']} (<= {data['maxChars']} chars{task_hdr})",
        "",
        "## T1 Working",
        f"- leases active={len(leases_a)}: {lease_txt}",
        f"- journals in_progress={len(t1['journals'])}"
        + (f" (newest: {_clip(t1['journals'][0]['taskId'], 36)})" if t1["journals"] else ""),
        f"- git dirty paths: {dirty if dirty is not None else 'not_observed'}",
        "",
        f"## T2 Episodic ({t2_mode})",
    ]
    exps = t2.get("experience") or []
    briefs = t2.get("briefs") or []
    sessions = t2.get("sessions") or []
    for ex in exps:
        parts = [p for p in (
            f"pattern={ex['pattern']}" if ex.get("pattern") else "",
            f"pitfall={ex['failedApproach']}" if ex.get("failedApproach") else "",
            f"next={ex['followUp']}" if ex.get("followUp") else "",
        ) if p]
        detail = "; ".join(parts) or "committed"
        lines.append(f"- exp {_clip(ex.get('taskId'), 28)}@{ex.get('commit', '')}: {detail}")
    for b in briefs:
        lines.append(f"- brief {(b['atKst'] or '')[:16]} {b['agent']}/{_clip(b['topic'], 24)}: {b['summary']}")
    for s in sessions:
        lines.append(f"- session {s['updated']}: {s['title']} ({s['id']})")
    if data.get("scoped") and not (exps or briefs or sessions):
        lines.append("- scopeMatches=0 (query full index via scripts/grok_memory_recall.py)")
    if data.get("omittedNote"):
        lines.append(f"- omitted: {data['omittedNote']}")
    lines += [
        "",
        "## T3 Core Rules",
        f"- root: {t3['projectRoot']}",
        f"- primary surface: {t3['primarySurface']}",
    ]
    lines += [f"- {r}" for r in t3["rules"]]
    lines += ["- tone: " + " / ".join(t3["tone"])]
    lines += ["", "recall: scripts/grok_memory_recall.py | journal: scripts/work_journal.py | recipes: scripts/grokbot_skill_catalog.py match <kw>"]
    return "\n".join(lines)


def _fmt_text(data):
    return re.sub(r"^#+\s*", "", _fmt_md(data), flags=re.M)


def _compact_authority_text(data, fmt, max_chars, orig_counts):
    """Meaning-preserving compact render when full T1+T2+T3 exceeds max_chars."""
    if max_chars <= 0:
        return ""
    t1, t2, t3 = data["t1"], data["t2"], data["t3"]
    leases_a = [l for l in t1["leases"] if l["status"] == "active"]
    lease_short = ", ".join(f"{_clip(l['topic'], 18)}({l['targets']})" for l in leases_a[:2]) or "none"
    dirty = t1["gitDirty"] if t1["gitDirty"] is not None else "n/a"
    task_tag = f" task={_clip(data['taskId'], 24)}" if data.get("taskId") else ""
    h_prefix = "## " if fmt == "markdown" else ""

    total_orig = sum(orig_counts.values())
    zero_scoped = bool(data.get("scoped") and total_orig == 0)
    if zero_scoped:
        t2_status_line = "T2(scoped): scopeMatches=0 -> scripts/grok_memory_recall.py & scripts/work_journal.py"
    else:
        t2_status_line = (
            f"Omitted: briefs={orig_counts.get('briefs', 0)}, sessions={orig_counts.get('sessions', 0)}, "
            f"exp={orig_counts.get('experience', 0)} -> scripts/grok_memory_recall.py & scripts/work_journal.py"
        )

    core_lines = [
        f"[GROKBOT-MEMORY-PRIMER] {data['generatedAtKst']} (<={max_chars}c{task_tag})",
        f"{h_prefix}T1: leases active={len(leases_a)} ({lease_short}); journals in_progress={len(t1['journals'])}; dirty={dirty}",
        f"{h_prefix}T3 Guards: secrets=env-only; no push/pull/commit/add -A (agent_git_vibe_commit.py); other-leases=hands-off; surface=/chat",
        t2_status_line,
    ]
    if data.get("antigravity"):
        core_lines.append(f"Native model policy: {_NATIVE_MODEL_POLICY}")
    out = "\n".join(core_lines)
    if len(out) <= max_chars:
        exps = t2.get("experience") or []
        extras = [f"Root: {t3['projectRoot']}"]
        if exps:
            ex0 = exps[0]
            extras.append(
                f"T2 Exp({_clip(ex0.get('taskId'), 20)}, {ex0.get('scopeState', 'unverified')}): "
                f"pitfall={_clip(ex0.get('failedApproach') or 'none', 32)} | "
                f"next={_clip(ex0.get('followUp') or ex0.get('pattern') or 'verify', 32)}"
            )
        for extra in extras:
            cand = out + "\n" + extra
            if len(cand) <= max_chars:
                out = cand
        return out

    # Ultra-small cap: never slice mid-rule or use negative indices; emit explicit omission notice
    scope_zero_tag = " scopeMatches=0;" if zero_scoped else ""
    fallbacks = (
        (f"[PRIMER OMITTED <={max_chars}c]{scope_zero_tag} leases active={len(leases_a)}; "
         "guards: secrets=env-only, no push/pull/commit/add -A (agent_git_vibe_commit.py); lookup: scripts/grok_memory_recall.py"),
        f"[PRIMER OMITTED]{scope_zero_tag} no push/pull/commit/add -A (agent_git_vibe_commit.py); secrets=env-only; see scripts/grok_memory_recall.py",
        f"[PRIMER OMITTED]{scope_zero_tag} see scripts/grok_memory_recall.py & work_journal.py",
        "[OMITTED: see work_journal]",
        "…",
    )
    for fb in fallbacks:
        if len(fb) <= max_chars:
            return fb
    return "…"[:max_chars]


def build_primer(fmt="markdown", max_chars=DEFAULT_MAX_CHARS, *,
                 task_id=None, scope=None, paths=None, query=None, skip_git=False, antigravity=False):
    """Return a bounded primer; JSON needs >=2 chars and uses structural omission."""
    if fmt == "json" and max_chars < 2:
        raise ValueError("JSON max_chars must be at least 2")
    if fmt != "json" and max_chars <= 0:
        return ""
    scoped = _has_selector(task_id, scope, paths, query)
    t2_raw = tier2_episodic(task_id=task_id, scope=scope, paths=paths, query=query)
    t2_data = {
        "briefs": list(t2_raw.get("briefs") or []),
        "sessions": list(t2_raw.get("sessions") or []),
        "experience": list(t2_raw.get("experience") or []),
    }
    data = {
        "generatedAtKst": datetime.now(KST).strftime("%Y-%m-%d %H:%M KST"),
        "maxChars": max_chars,
        "t1": tier1_working(skip_git=skip_git),
        "t2": t2_data,
        "t3": tier3_semantic(),
    }
    if antigravity:
        data["antigravity"] = True
        data["t3"]["rules"].append(f"Consult current instructions for native models: {_NATIVE_MODEL_POLICY}")
        data["t2"] = {
            category: [row for row in episodes if not _native_policy_episode(row)]
            for category, episodes in t2_data.items()
        }
    if scoped:
        data["scoped"] = True
    if task_id and str(task_id).strip():
        data["taskId"] = _clip(str(task_id).strip(), 48)
    episodic_counts = {key: len(rows) for key, rows in data["t2"].items()}

    def render():
        if fmt == "json":
            return json.dumps(data, ensure_ascii=False, indent=1)
        return _fmt_md(data) if fmt == "markdown" else _fmt_text(data)

    out = render()
    if len(out) <= max_chars:
        return out

    # Pass 1: shrink optional episodic items first while keeping full T1 + T3
    if fmt == "json":
        data["truncated"] = True
    orig_exp = list(data["t2"]["experience"])
    data["t2"]["experience"] = data["t2"]["experience"][:1]
    data["t2"]["sessions"] = data["t2"]["sessions"][:1]
    data["t2"]["briefs"] = [dict(b, summary=_clip(b["summary"], 36)) for b in data["t2"]["briefs"][:2]]
    if fmt != "json":
        om_b = episodic_counts["briefs"] - len(data["t2"]["briefs"])
        om_s = episodic_counts["sessions"] - len(data["t2"]["sessions"])
        om_e = episodic_counts["experience"] - len(data["t2"]["experience"])
        data["omittedNote"] = (
            f"briefs={om_b}, sessions={om_s}, exp={om_e} "
            "(see data/agent-handoff/grokbot/sessions_index.json & scripts/work_journal.py)"
        )
    out = render()
    if len(out) <= max_chars:
        return out

    if fmt == "json":
        # Serialize counts, never cut serialized JSON or expose partial records.
        t1 = data["t1"]
        data["t1"] = {"leases": len(t1["leases"]),
                      "activeLeases": sum(l["status"] == "active" for l in t1["leases"]),
                      "journals": len(t1["journals"]), "gitDirty": t1["gitDirty"]}
        data["t2"] = dict(episodic_counts, omitted=True)
        data["t3"] = {"projectRoot": data["t3"]["projectRoot"], "omitted": True}
        if antigravity:
            data["t3"]["nativeModelPolicy"] = _NATIVE_MODEL_POLICY
        out = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        if len(out) > max_chars:
            out = json.dumps({"maxChars": max_chars, "truncated": True}, separators=(",", ":"))
        if len(out) > max_chars:
            marker = '{"truncated":true}'
            out = marker if len(marker) <= max_chars else "{}"
        return out

    # Pass 2 (Markdown/text): drop optional briefs/sessions, keep 1 experience if present + full T1/T3
    data["t2"]["briefs"] = []
    data["t2"]["sessions"] = []
    data["t2"]["experience"] = orig_exp[:1]
    data["omittedNote"] = (
        f"briefs={episodic_counts['briefs']}, sessions={episodic_counts['sessions']}, "
        f"exp={max(0, episodic_counts['experience'] - len(data['t2']['experience']))} "
        "(lookup: scripts/grok_memory_recall.py & scripts/work_journal.py)"
    )
    out = render()
    if len(out) <= max_chars:
        return out

    # Pass 3: compact meaning-preserving authority card (no tail slicing of T3 guards)
    data["t2"]["experience"] = orig_exp[:1]
    return _compact_authority_text(data, fmt, max_chars, episodic_counts)


def copy_to_clipboard(text):
    """Set-Clipboard via PowerShell; returns True on success. A temp file is
    used because `$input` is stripped when piped through `powershell -Command`."""
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix="grokbot-primer-", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-Content -Raw -Encoding UTF8 -LiteralPath "
             f"'{tmp}' | Set-Clipboard"],
            capture_output=True, text=True, timeout=10)
        return proc.returncode == 0
    except Exception:
        return False
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="GrokBot 3-Tier Memory Primer")
    parser.add_argument("--format", choices=("markdown", "text", "json"), default="markdown")
    parser.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    parser.add_argument("--task-id", default=None, help="prioritize matching work_journal/brief/session taskId")
    parser.add_argument("--scope", action="append", default=None, help="repo-relative scope path(s) to prioritize")
    parser.add_argument("--path", action="append", default=None, help="repo-relative file path(s) to prioritize")
    parser.add_argument("--query", default=None, help="goal/topic keywords to prioritize")
    parser.add_argument("--skip-git", action="store_true", help="skip git status dirty count probe")
    parser.add_argument("--antigravity", action="store_true", help="exclude native-model episodes from active development context")
    parser.add_argument("--copy", action="store_true", help="also copy to clipboard (Set-Clipboard)")
    parser.add_argument("--quiet", action="store_true", help="suppress stdout print (useful with --copy)")
    args = parser.parse_args(argv)

    out = build_primer(
        fmt=args.format,
        max_chars=args.max_chars,
        task_id=args.task_id,
        scope=args.scope,
        paths=args.path,
        query=args.query,
        skip_git=args.skip_git,
        antigravity=args.antigravity,
    )
    copied = None
    if args.copy:
        copied = copy_to_clipboard(out)
        print(f"[primer] clipboard copy: {'ok' if copied else 'FAILED (console output only)'}",
              file=sys.stderr)
    if not args.quiet:
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
