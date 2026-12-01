#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""agy_to_grok_bridge.py - Antigravity-side context bridge for Grok CLI.

Purpose (w17-agy-to-grok-memory-bridge, extended by w16-bidirectional-bridge):
  Reverse direction of scripts/grok_to_agy_memory_bridge.py. Grok CLI needs a
  small, sanitized snapshot of the Antigravity-side shared state instead of
  raw handoff files. This script:

    - reads the live-state snapshot (grokbot-tools copy first, repo fallback),
      data/agent-handoff/DOT_MEMORY_PACK.md, docs/PROJECT_STATUS.md, bounded
      incomplete devin-fleet state, metadata-only AGY conversation rows, and
      the newest top-level data/agent-handoff/*.md headers,
    - redacts secret/token/bearer material strictly (same rule family as
      scripts/memsync.py) and bounds every section,
    - writes a bounded context pack to
      data/agent-handoff/grok-agy-context/latest.md + latest.json
      (--out-dir overrides for tests),
    - records Grok CLI summaries back into grok-summaries.jsonl so the
      Antigravity side can see what Grok did with the pack,
    - accepts schema-valid structured Grok->AGY returns into
      return-handoff.jsonl and regenerates RETURN_HANDOFF.md.

  It never reads ~/.grok/auth.json, .env*, *secret* or credential files, and
  refuses any user-supplied path that names one. Conversation access is
  metadata-only through SQLite read-only mode; prompts, responses, brain file
  contents, Codex DOT_OUTBOX.md, and Codex state files are never read or written.

Subcommands:
  export-context [--out-dir D] [--live-state P] [--memory-pack P]
                 [--project-status P] [--handoff-dir D] [--handoffs N]
                 [--fleet-dir D] [--fleet-glob PATTERN] [--conversation-db P]
                 [--max-conversations N] [--no-live-refresh]
                 [--max-lines N] [--max-source-chars N] [--json]
  status         [--out-dir D] [--json]
  ingest-summary (--text T | --file P) [--kind K] [--session S]
                 [--out-dir D] [--json]
  ingest-return  (--file P | --json-text T) [--out-dir D] [--json]
  self-test      [--json]          (offline checks only; temp dirs; no live reads)

Exit codes: 0 ok, 1 error/denied. Stdlib only. UTF-8 safe.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

KST = dt.timezone(dt.timedelta(hours=9))
REPO_ROOT = Path(__file__).resolve().parents[1]
HANDOFF_DIR = REPO_ROOT / "data" / "agent-handoff"
DEFAULT_OUT_DIR = HANDOFF_DIR / "grok-agy-context"
LIVE_STATE_EXTERNAL = Path(r"C:\Users\nninn\grokbot-tools\live-state\LIVE_STATE.md")
LIVE_STATE_REFRESH_SCRIPT = Path(r"C:\Users\nninn\grokbot-tools\live-state\Get-LiveState.ps1")
LIVE_STATE_REPO = HANDOFF_DIR / "LIVE_STATE.md"
DEFAULT_MEMORY_PACK = HANDOFF_DIR / "DOT_MEMORY_PACK.md"
DEFAULT_PROJECT_STATUS = REPO_ROOT / "docs" / "PROJECT_STATUS.md"
DEFAULT_FLEET_DIR = HANDOFF_DIR / "devin-fleet"
DEFAULT_CONVERSATION_DB = Path(
    r"C:\Users\nninn\.gemini\antigravity\conversation_summaries.db"
)
PACK_MD = "latest.md"
PACK_JSON = "latest.json"
SUMMARIES_JSONL = "grok-summaries.jsonl"
RETURN_JSONL = "return-handoff.jsonl"
RETURN_MD = "RETURN_HANDOFF.md"
SCHEMA = "awx.agy-to-grok-bridge.v1"
CONTINUITY_SCHEMA = "awx.agy-grok-continuity-pack.v1"
RETURN_SCHEMA = "awx.grok-agy-return-handoff.v1"
DEFAULT_FLEET_GLOBS = ("*.fleet-progress.json", "manifest-*.json")
MAX_FLEET_FILE_BYTES = 524288
MAX_FLEET_SCAN_FILES = 64
MAX_MARKDOWN_BYTES = 65536
MAX_JSON_BYTES = 131072

# Same spirit as grok_fanout_bridge.DENY_RE: never accept secret material.
DENY_RE = re.compile(
    r"(^|[\\/])(\.env[^\\/]*|\.secrets|auth\.json|\.git)([\\/]|$)"
    r"|secret|token|credential|\.pem$|\.key$",
    re.I,
)

# Redaction rule family identical to scripts/memsync.py (proven in place).
SECRET_RE = re.compile(
    r"(?i)(authorization\s*[:=]\s*\S+(?:\s+\S+)?|bearer\s+[A-Za-z0-9._\-]{8,}"
    r"|\b(?:sk|pk|rk|xai|ghp|gho|github_pat|AKIA)[-_][A-Za-z0-9_\-]{12,}"
    r"|\b[\w\-]*(?:api[_-]?key|secret|token|password|passwd)\b\s*[:=]\s*\S+"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)
JSON_KEY = re.compile(r'("(?:[^"\\]|\\.)*")\s*:\s*')
SECRET_KEY = re.compile(
    r"(?:apikeys?|secrets?|tokens?|passwords?|passwds?|authorizations?|cookies?|privatekeys?|credentials?)$"
)
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
HEX12_RE = re.compile(r"^[0-9a-f]{12}$")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
LINES_RE = re.compile(r"^[0-9]+(?:-[0-9]+)?$")
KST_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})? KST$")
RETURN_STATUSES = {"DONE", "PARTIAL", "BLOCKED", "NOT_RUN"}
EVIDENCE_TYPES = {"file", "command", "artifact"}
ARTIFACT_KINDS = {"report", "patch", "screenshot", "json", "log", "other"}


class SourceDenied(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def now_kst() -> str:
    return dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")


def now_kst_seconds() -> str:
    return dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")


def now_utc() -> str:
    return (
        dt.datetime.now(dt.timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def utc_compact() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def decode_bytes(b: bytes) -> str:
    if b.startswith((b"\xff\xfe", b"\xfe\xff")):
        return b.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "cp949"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            pass
    return b.decode("utf-8", errors="replace")


def rd(path: Path) -> str:
    try:
        return decode_bytes(Path(path).read_bytes())
    except OSError:
        return ""


def redact_count(s: str) -> Tuple[str, int]:
    """Scrub credential assignments and sensitive JSON values at any depth.

    Returns (clean_text, applied_redactions). Same approach as
    scripts/memsync.py:redact plus a hit counter for pack diagnostics.
    """
    s = s or ""
    parts: List[str] = []
    end = 0
    n = 0
    decoder = json.JSONDecoder()
    for match in JSON_KEY.finditer(s):
        if match.start() < end:
            continue
        try:
            key = json.loads(match.group(1))
        except ValueError:
            continue
        if not SECRET_KEY.search(re.sub(r"[\s_.-]+", "", key).casefold()):
            continue
        try:
            _, value_end = decoder.raw_decode(s, match.end())
        except (ValueError, RecursionError):
            # A sensitive key with a malformed value has no safe closing boundary.
            value_end = len(s)
        parts.extend((s[end:match.end()], '"[REDACTED]"'))
        n += 1
        end = value_end
    parts.append(s[end:])
    text, k = SECRET_RE.subn("[REDACTED]", "".join(parts))
    return text, n + k


def redact(s: str) -> str:
    return redact_count(s)[0]


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def clip(s: str, n: int = 160) -> str:
    s = norm(s)
    return s if len(s) <= n else s[: n - 1] + "…"


def clean_text(value: Any, max_chars: int = 240) -> Tuple[str, int]:
    """Normalize, redact, and clip one free-text value."""
    clean, n = redact_count("" if value is None else str(value))
    return clip(clean, max_chars), n


def md_cell(value: Any) -> str:
    return str(value if value is not None else "").replace("|", "\\|")


def _write_text_atomic(path: Path, text: str) -> None:
    """Temp file + os.replace so readers never see a half-written pack."""
    directory = str(path.parent) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".agy2grok-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, str(path))
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _denied_path_text(value: Any) -> bool:
    return bool(DENY_RE.search(str(value).replace("/", "\\")))


def _check_source_path(raw: Optional[str], name: str) -> Optional[Path]:
    """Resolve an optional user-supplied source path; deny secret-looking paths."""
    if raw is None:
        return None
    if not raw.strip():
        raise SourceDenied("empty_path:%s" % name)
    cand = Path(raw.strip())
    try:
        resolved = cand.resolve()
    except OSError:
        resolved = Path(os.path.abspath(str(cand)))
    if _denied_path_text(resolved):
        raise SourceDenied("path_denied:%s" % name)
    return resolved


def resolve_out_dir(out_dir: Optional[str]) -> Path:
    """Resolve an output directory and reject secret-looking output locations."""
    raw = out_dir or os.environ.get("AGY2GROK_OUT_DIR") or str(DEFAULT_OUT_DIR)
    custom = _check_source_path(raw, "out-dir")
    if custom is None:
        raise SourceDenied("empty_path:out-dir")
    return custom


def resolve_live_state(override: Optional[str]) -> Tuple[Path, str]:
    """Pick the live-state source: explicit override > grokbot-tools > repo copy."""
    custom = _check_source_path(override, "live-state")
    if custom is not None:
        return custom, "override"
    env = os.environ.get("AGY2GROK_LIVE_STATE")
    if env:
        envp = _check_source_path(env, "live-state-env")
        if envp is not None:
            return envp, "env"
    if LIVE_STATE_EXTERNAL.is_file():
        return LIVE_STATE_EXTERNAL, "external"
    return LIVE_STATE_REPO, "repo-fallback"


def resolve_memory_pack(override: Optional[str]) -> Path:
    custom = _check_source_path(override, "memory-pack")
    if custom is not None:
        return custom
    env = os.environ.get("AGY2GROK_MEMORY_PACK")
    if env:
        envp = _check_source_path(env, "memory-pack-env")
        if envp is not None:
            return envp
    return DEFAULT_MEMORY_PACK


def resolve_project_status(override: Optional[str]) -> Path:
    custom = _check_source_path(override, "project-status")
    if custom is not None:
        return custom
    env = os.environ.get("AGY2GROK_PROJECT_STATUS")
    if env:
        envp = _check_source_path(env, "project-status-env")
        if envp is not None:
            return envp
    return DEFAULT_PROJECT_STATUS


def resolve_handoff_dir(override: Optional[str]) -> Path:
    custom = _check_source_path(override, "handoff-dir")
    if custom is not None:
        return custom
    env = os.environ.get("AGY2GROK_HANDOFF_DIR")
    if env:
        envp = _check_source_path(env, "handoff-dir-env")
        if envp is not None:
            return envp
    return HANDOFF_DIR


def resolve_fleet_dir(override: Optional[str]) -> Path:
    custom = _check_source_path(override, "fleet-dir")
    if custom is not None:
        return custom
    env = os.environ.get("AGY2GROK_FLEET_DIR")
    if env:
        envp = _check_source_path(env, "fleet-dir-env")
        if envp is not None:
            return envp
    return DEFAULT_FLEET_DIR


def resolve_conversation_db(override: Optional[str]) -> Path:
    custom = _check_source_path(override, "conversation-db")
    if custom is not None:
        return custom
    env = os.environ.get("AGY2GROK_CONVERSATION_DB")
    if env:
        envp = _check_source_path(env, "conversation-db-env")
        if envp is not None:
            return envp
    return DEFAULT_CONVERSATION_DB


def validate_fleet_globs(values: Optional[List[str]]) -> List[str]:
    if not values:
        return list(DEFAULT_FLEET_GLOBS)
    out: List[str] = []
    for value in values:
        pat = (value or "").strip()
        if not pat:
            raise SourceDenied("empty_path:fleet-glob")
        normalized = pat.replace("/", "\\")
        if (
            _denied_path_text(pat)
            or ".." in normalized.split("\\")
            or re.match(r"^[A-Za-z]:[\\/]", pat)
            or pat.startswith(("/", "\\"))
        ):
            raise SourceDenied("path_denied:fleet-glob")
        out.append(pat)
    return out


def _mtime_utc(path: Path) -> Optional[str]:
    try:
        if not path.exists():
            return None
        return (
            dt.datetime.fromtimestamp(path.stat().st_mtime, dt.timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z")
        )
    except OSError:
        return None


def _mtime_age_minutes(path: Path) -> Optional[float]:
    try:
        if not path.is_file():
            return None
        return round((dt.datetime.now().timestamp() - path.stat().st_mtime) / 60.0, 1)
    except OSError:
        return None


def _source_entry(name: str, path: Path, text: str, redactions: int) -> Dict[str, Any]:
    entry: Dict[str, Any] = {
        "name": name,
        "path": str(path),
        "exists": path.is_file(),
        "chars": len(text),
        "redactions": redactions,
        "sha256_12": hashlib.sha256(text.encode("utf-8")).hexdigest()[:12] if text else None,
    }
    entry["mtimeUtc"] = _mtime_utc(path)
    return entry


def _bound_text_lines(text: str, max_lines: int) -> Tuple[str, bool]:
    if max_lines <= 0:
        return text, False
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return text, False
    return "\n".join(lines[:max_lines]) + "\n", True


def read_source(
    name: str, path: Path, max_chars: int, max_lines: int = 0
) -> Tuple[str, Dict[str, Any]]:
    """Read + redact + bound one source. Missing sources yield ("", entry)."""
    raw = rd(path)
    clean, n = redact_count(raw)
    truncated = False
    clean, line_truncated = _bound_text_lines(clean, max_lines)
    truncated = truncated or line_truncated
    if max_chars > 0 and len(clean) > max_chars:
        cut = clean[:max_chars]
        # Prefer a line boundary over a mid-line cut whenever one is available.
        if "\n" in cut:
            cut = cut[: cut.rfind("\n") + 1]
        clean = cut
        truncated = True
    entry = _source_entry(name, path, clean, n)
    entry["truncated"] = truncated
    return clean, entry


def collect_handoff_headers(
    handoff_dir: Path, limit: int = 8, header_lines: int = 6, line_clip: int = 160
) -> List[Dict[str, Any]]:
    """Newest top-level *.md headers in the handoff dir (sanitized excerpts)."""
    items: List[Dict[str, Any]] = []
    try:
        files = [
            f
            for f in Path(handoff_dir).glob("*.md")
            if f.is_file() and not DENY_RE.search(str(f))
        ]
    except OSError:
        return items

    def _mtime(f: Path) -> float:
        try:
            return f.stat().st_mtime
        except OSError:
            return 0.0

    files.sort(key=_mtime, reverse=True)
    for f in files[: max(0, limit)]:
        text = rd(f)
        lines = [l for l in text.splitlines() if l.strip()][: max(1, header_lines)]
        excerpt_raw = "\n".join(clip(l, line_clip) for l in lines)
        excerpt, n = redact_count(excerpt_raw)
        items.append(
            {
                "name": f.name,
                "path": str(f),
                "mtimeUtc": (
                    dt.datetime.fromtimestamp(_mtime(f), dt.timezone.utc)
                    .isoformat(timespec="seconds")
                    .replace("+00:00", "Z")
                    if _mtime(f)
                    else None
                ),
                "excerpt": excerpt,
                "redactions": n,
            }
        )
    return items


def count_ingested(out_dir: Path) -> int:
    f = Path(out_dir) / SUMMARIES_JSONL
    if not f.is_file():
        return 0
    return sum(1 for l in rd(f).splitlines() if l.strip())


def repo_display_path(path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(REPO_ROOT).as_posix()
    except (OSError, ValueError):
        return str(path)


def sanitize_repoish_path(value: Any, max_chars: int = 300) -> Tuple[Optional[str], int]:
    """Return a bounded non-secret path, repo-relative when possible.

    Secret-looking paths are omitted (None). Absolute paths outside the repo are
    represented only as [external-path]; their user-home or drive details are not
    copied into the pack.
    """
    text, n = clean_text(value, max_chars)
    if not text:
        return None, n
    p = text.replace("\\", "/")
    if _denied_path_text(p):
        return None, n
    is_drive_abs = bool(re.match(r"^[A-Za-z]:/", p))
    if is_drive_abs or p.startswith("/"):
        try:
            rel = Path(text).resolve().relative_to(REPO_ROOT).as_posix()
            if _denied_path_text(rel):
                return None, n
            return rel, n
        except (OSError, ValueError):
            return "[external-path]", n
    parts = [part for part in p.split("/") if part]
    if not parts or any(part == ".." for part in parts):
        return None, n
    return "/".join(parts), n


def validate_repo_relative_path(value: Any) -> Tuple[Optional[str], int]:
    """Validate an evidence/artifact path as repo-relative and non-secret."""
    text, n = clean_text(value, 300)
    if not text:
        return None, n
    p = text.replace("\\", "/")
    if (
        re.match(r"^[A-Za-z]:/", p)
        or p.startswith(("/", "//"))
        or not p.strip()
        or any(part in ("", "..") for part in p.split("/"))
        or _denied_path_text(p)
    ):
        return None, n
    return p, n


def _load_json_bounded(path: Path, max_bytes: int = MAX_FLEET_FILE_BYTES) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    try:
        size = path.stat().st_size
    except OSError:
        return None, "stat-failed"
    if size > max_bytes:
        return None, "too-large"
    try:
        data = json.loads(decode_bytes(path.read_bytes()))
    except (OSError, ValueError) as exc:
        return None, "parse-error:%s" % type(exc).__name__
    if not isinstance(data, dict):
        return None, "not-object"
    return data, None


def _fleet_anchor(fleet_id: str, job: str, run_id: Optional[str], allowed_paths: List[str]) -> str:
    output = ",".join(allowed_paths) if allowed_paths else "read-only-or-no-output-path"
    return "fleet=%s job=%s run_id=%s output=%s" % (
        fleet_id,
        job,
        run_id or "not-started",
        output,
    )


def _summarize_progress_jobs(
    data: Dict[str, Any], fleet_id: str, file_path: Path
) -> Tuple[List[Dict[str, Any]], Dict[str, int], int, int]:
    jobs_obj = data.get("jobs")
    jobs = jobs_obj.items() if isinstance(jobs_obj, dict) else []
    state_counts: Dict[str, int] = {}
    incomplete: List[Dict[str, Any]] = []
    redactions = 0
    total = 0

    def clean(value: Any, max_chars: int = 240) -> str:
        nonlocal redactions
        text, n = clean_text(value, max_chars)
        redactions += n
        return text

    for job_name_raw, job in jobs:
        if not isinstance(job, dict):
            continue
        total += 1
        job_name = clean(job_name_raw, 160)
        state = clean(job.get("state") or "UNKNOWN", 40)
        stage = clean(job.get("stage") or "UNKNOWN", 40)
        key = "%s/%s" % (state, stage)
        state_counts[key] = state_counts.get(key, 0) + 1
        released = bool(job.get("released"))
        if not (state == "DONE" and stage == "PASS" and released):
            allowed: List[str] = []
            raw_allowed = job.get("allowed_paths")
            if raw_allowed is None:
                raw_allowed = job.get("allowedPaths")
            if isinstance(raw_allowed, list):
                for item in raw_allowed[:12]:
                    sp, n = sanitize_repoish_path(item)
                    redactions += n
                    if sp:
                        allowed.append(sp)
            result_hash = clean(job.get("resultSha256") or "", 80)
            result_hash_12 = result_hash[:12].lower() if result_hash else None
            run_id = clean(job.get("run_id") or job.get("runId") or "", 120) or None
            summary = {
                "fleetId": fleet_id,
                "job": job_name,
                "state": state,
                "stage": stage,
                "runId": run_id,
                "started": bool(job.get("started")),
                "released": released,
                "claimStatus": clean(job.get("claimStatus") or "", 80) or None,
                "allowedPaths": allowed,
                "resultDir": sanitize_repoish_path(job.get("resultDir") or "")[0]
                if job.get("resultDir")
                else None,
                "resultSha256_12": result_hash_12,
                "resumeAnchor": clean(
                    _fleet_anchor(fleet_id, job_name, run_id, allowed), 500
                ),
                "evidence": repo_display_path(file_path),
            }
            incomplete.append(summary)
    return incomplete, state_counts, total, redactions


def _summarize_orchestrate_workers(
    data: Dict[str, Any], fleet_id: str, file_path: Path
) -> Tuple[List[Dict[str, Any]], Dict[str, int], int, int]:
    workers_obj = data.get("workers")
    workers = workers_obj if isinstance(workers_obj, list) else []
    state_counts: Dict[str, int] = {}
    incomplete: List[Dict[str, Any]] = []
    redactions = 0
    total = 0

    def clean(value: Any, max_chars: int = 240) -> str:
        nonlocal redactions
        text, n = clean_text(value, max_chars)
        redactions += n
        return text

    for worker in workers:
        if not isinstance(worker, dict):
            continue
        total += 1
        worker_name = clean(worker.get("worker") or worker.get("job") or "unknown", 160)
        state = clean(worker.get("state") or "UNKNOWN", 40)
        acceptance = clean(worker.get("acceptanceStatus") or "UNKNOWN", 40)
        key = "%s/%s" % (state, acceptance)
        state_counts[key] = state_counts.get(key, 0) + 1
        terminal_complete = (
            worker.get("terminal") is True
            and state == "DONE"
            and worker.get("accepted") is True
            and acceptance == "PASS"
        )
        if not terminal_complete:
            allowed: List[str] = []
            raw_allowed = worker.get("allowed_paths")
            if raw_allowed is None:
                raw_allowed = worker.get("allowedPaths")
            if isinstance(raw_allowed, list):
                for item in raw_allowed[:12]:
                    sp, n = sanitize_repoish_path(item)
                    redactions += n
                    if sp:
                        allowed.append(sp)
            result_hash = clean(worker.get("resultSha256") or "", 80)
            result_hash_12 = result_hash[:12].lower() if result_hash else None
            run_id = clean(worker.get("run_id") or worker.get("runId") or "", 120) or None
            title = clean(worker.get("title") or "", 180) or None
            summary = {
                "fleetId": fleet_id,
                "job": worker_name,
                "worker": worker_name,
                "title": title,
                "state": state,
                "stage": None,
                "acceptanceStatus": acceptance,
                "runId": run_id,
                "started": bool(worker.get("delegated") or worker.get("run_id")),
                "released": bool(worker.get("released")),
                "claimStatus": clean(worker.get("claimStatus") or "", 80) or None,
                "allowedPaths": allowed,
                "resultDir": sanitize_repoish_path(worker.get("resultDir") or "")[0]
                if worker.get("resultDir")
                else None,
                "resultSha256_12": result_hash_12,
                "resumeAnchor": clean(
                    _fleet_anchor(fleet_id, worker_name, run_id, allowed), 500
                ),
                "evidence": repo_display_path(file_path),
            }
            incomplete.append(summary)
    return incomplete, state_counts, total, redactions


def collect_fleet_resume(
    fleet_dir: Path,
    patterns: Optional[List[str]] = None,
    max_fleets: int = 8,
    max_incomplete_jobs_per_fleet: int = 12,
) -> Dict[str, Any]:
    """Collect bounded sanitized incomplete fleet jobs without mutating fleet state."""
    patterns = patterns or list(DEFAULT_FLEET_GLOBS)
    result: Dict[str, Any] = {
        "fleets": [],
        "totalIncompleteJobs": 0,
        "truncated": False,
        "redactions": 0,
        "scannedFiles": 0,
        "skippedFiles": [],
        "directory": str(fleet_dir),
        "exists": Path(fleet_dir).is_dir(),
    }
    if not Path(fleet_dir).is_dir():
        return result

    seen = set()
    files: List[Path] = []
    for pattern in patterns:
        try:
            matches = list(Path(fleet_dir).glob(pattern))
        except (OSError, ValueError):
            continue
        for f in matches:
            try:
                key = str(f.resolve())
            except OSError:
                key = str(f)
            if key not in seen and f.is_file() and not _denied_path_text(f):
                seen.add(key)
                files.append(f)

    def _mtime(f: Path) -> float:
        try:
            return f.stat().st_mtime
        except OSError:
            return 0.0

    files.sort(key=_mtime, reverse=True)
    if len(files) > MAX_FLEET_SCAN_FILES:
        result["truncated"] = True
    for f in files[:MAX_FLEET_SCAN_FILES]:
        result["scannedFiles"] += 1
        data, err = _load_json_bounded(f)
        if err or data is None:
            result["skippedFiles"].append({"path": repo_display_path(f), "reason": err or "parse-error"})
            continue
        schema = str(data.get("schema") or data.get("schemaVersion") or "")
        if schema == "devin-fleet-progress/v1":
            fleet_id = f.name[: -len(".fleet-progress.json")] if f.name.endswith(".fleet-progress.json") else f.stem
            jobs, counts, total, red = _summarize_progress_jobs(data, fleet_id, f)
            kind = "fleet-progress"
        elif schema == "devin-fleet-orchestrate/v1":
            fleet_id = str(data.get("fleetId") or f.stem.replace("manifest-", ""))
            jobs, counts, total, red = _summarize_orchestrate_workers(data, fleet_id, f)
            kind = "orchestrate-manifest"
        else:
            result["skippedFiles"].append({"path": repo_display_path(f), "reason": "schema-not-fleet"})
            continue
        result["redactions"] += red
        result["totalIncompleteJobs"] += len(jobs)
        if not jobs:
            continue
        if len(result["fleets"]) >= max(0, max_fleets):
            result["truncated"] = True
            continue
        fleet_truncated = False
        if len(jobs) > max(0, max_incomplete_jobs_per_fleet):
            jobs = jobs[: max(0, max_incomplete_jobs_per_fleet)]
            fleet_truncated = True
            result["truncated"] = True
        result["fleets"].append(
            {
                "fleetId": fleet_id,
                "kind": kind,
                "file": repo_display_path(f),
                "schema": schema,
                "mtimeUtc": _mtime_utc(f),
                "stateCounts": counts,
                "totalJobs": total,
                "incompleteJobCount": len(jobs) if not fleet_truncated else len(jobs),
                "includedIncompleteJobs": len(jobs),
                "truncatedJobs": fleet_truncated,
                "incompleteJobs": jobs,
                "redactions": red,
            }
        )
    return result


def _parse_workspaces(raw: Any) -> List[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw if x is not None]
    if raw is None:
        return []
    text = str(raw).strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return [str(x) for x in parsed if x is not None]
    except ValueError:
        pass
    parts = re.split(r"[\r\n;]+", text)
    return [p.strip() for p in parts if p.strip()]


def normalize_workspace_uri(uri: Any) -> Tuple[str, int]:
    text, n = clean_text(uri, 240)
    if not text:
        return "", n
    u = unquote(text)
    if u.lower().startswith("file://"):
        u = u[7:]
    if re.match(r"^/[A-Za-z]:/", u):
        u = u[1:]
    return u, n


def is_demo1_workspace(path: str) -> bool:
    normalized = path.replace("\\", "/").casefold()
    return "abandonware/demo-1" in normalized


def _sqlite_time_value(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        seconds = float(value)
        if seconds > 1e12:
            seconds = seconds / 1000.0
        try:
            return (
                dt.datetime.fromtimestamp(seconds, dt.timezone.utc)
                .isoformat(timespec="seconds")
                .replace("+00:00", "Z")
            )
        except (OSError, OverflowError, ValueError):
            return str(value)
    text, _ = clean_text(value, 100)
    return text or None


def collect_agy_conversations(
    db_path: Path, max_rows: int = 8, title_max_chars: int = 120, workspace_max_count: int = 4
) -> Dict[str, Any]:
    """Read metadata-only AGY conversation rows through SQLite mode=ro.

    The query intentionally selects only conversation_id, title,
    last_modified_time, and workspace_uris. No prompt, response, brain file, or
    credential-bearing table/column is opened.
    """
    result: Dict[str, Any] = {
        "rows": [],
        "queryShape": "SELECT conversation_id,title,last_modified_time,workspace_uris FROM conversation_summaries ORDER BY last_modified_time DESC LIMIT 25 (mode=ro)",
        "omitted": "raw prompts/responses/brain contents",
        "truncated": False,
        "redactions": 0,
        "db": {"path": str(db_path), "exists": Path(db_path).is_file()},
        "error": None,
    }
    if not Path(db_path).is_file():
        result["error"] = "missing"
        return result
    try:
        uri = Path(db_path).resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        try:
            cur = conn.execute(
                "SELECT conversation_id, title, last_modified_time, workspace_uris "
                "FROM conversation_summaries ORDER BY last_modified_time DESC LIMIT 25"
            )
            raw_rows = cur.fetchall()
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        detail, n = clean_text("%s:%s" % (type(exc).__name__, exc), 160)
        result["redactions"] += n
        result["error"] = detail or type(exc).__name__
        return result

    matching: List[Dict[str, Any]] = []
    redactions = 0
    for conversation_id, title, modified, workspaces_raw in raw_rows:
        cid, n = clean_text(conversation_id, 80)
        redactions += n
        if not cid:
            continue
        workspaces: List[str] = []
        for raw_ws in _parse_workspaces(workspaces_raw):
            ws, n = normalize_workspace_uri(raw_ws)
            redactions += n
            if ws and ws not in workspaces:
                workspaces.append(ws)
        demo_workspaces = [w for w in workspaces if is_demo1_workspace(w)]
        if not demo_workspaces:
            continue
        clean_title, n = clean_text(title or "(untitled)", title_max_chars)
        redactions += n
        brain_dir = Path(db_path).parent / "brain" / cid
        brain_present = False
        brain_mtime = None
        try:
            brain_present = brain_dir.is_dir()
            if brain_present:
                brain_mtime = (
                    dt.datetime.fromtimestamp(brain_dir.stat().st_mtime, dt.timezone.utc)
                    .isoformat(timespec="seconds")
                    .replace("+00:00", "Z")
                )
        except OSError:
            brain_present = False
        activity = "demo1-candidate"
        try:
            if brain_present and dt.datetime.now().timestamp() - brain_dir.stat().st_mtime < 172800:
                activity = "active-recent-demo1-candidate"
        except OSError:
            pass
        row = {
            "conversationId": cid,
            "title": clean_title,
            "lastModifiedTimeUtc": _sqlite_time_value(modified),
            "normalizedWorkspaces": demo_workspaces[: max(0, workspace_max_count)],
            "brainDirPresent": brain_present,
            "brainDirLastWriteUtc": brain_mtime,
            "activityAssessment": activity,
            "resumeAnchor": clip(
                "Antigravity conversation %s; workspace %s; brainDirPresent=%s"
                % (cid, demo_workspaces[0] if demo_workspaces else "unknown", brain_present),
                300,
            ),
            "evidence": "sqlite readonly metadata select; brain directory stat metadata only",
        }
        matching.append(row)
    if len(matching) > max(0, max_rows):
        result["truncated"] = True
    result["rows"] = matching[: max(0, max_rows)]
    result["redactions"] += redactions
    return result


def refresh_live_state_if_stale(
    live_path: Path, live_origin: str, no_live_refresh: bool = False
) -> Dict[str, Any]:
    """Optionally run the existing bounded read-only live-state refresher.

    Fixture/override mode never spawns PowerShell. The subprocess result is
    reduced to a reason enum; stdout/stderr are not copied into the pack.
    """
    age = _mtime_age_minutes(live_path)
    if age is not None and age <= 30:
        return {
            "liveStateAgeMinutes": age,
            "liveStateFresh": True,
            "refreshAttempted": False,
            "refreshResult": "not-needed",
        }
    if no_live_refresh or live_origin in ("override", "env"):
        return {
            "liveStateAgeMinutes": age,
            "liveStateFresh": False,
            "refreshAttempted": False,
            "refreshResult": "disabled-fixture",
        }
    if os.name != "nt" or not LIVE_STATE_REFRESH_SCRIPT.is_file():
        return {
            "liveStateAgeMinutes": age,
            "liveStateFresh": False,
            "refreshAttempted": False,
            "refreshResult": "failed-soft",
        }
    try:
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(LIVE_STATE_REFRESH_SCRIPT),
            ],
            capture_output=True,
            timeout=20,
        )
        refreshed = completed.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        refreshed = False
    age_after = _mtime_age_minutes(live_path)
    return {
        "liveStateAgeMinutes": age_after,
        "liveStateFresh": age_after is not None and age_after <= 30,
        "refreshAttempted": True,
        "refreshResult": "refreshed" if refreshed else "failed-soft",
    }


def _continuity_payload(
    gen_utc: str,
    freshness: Dict[str, Any],
    project_entry: Dict[str, Any],
    fleet_resume: Dict[str, Any],
    agy_conversations: Dict[str, Any],
) -> Dict[str, Any]:
    core = {
        "schemaVersion": CONTINUITY_SCHEMA,
        "generatedAtUtc": gen_utc,
        "freshness": freshness,
        "projectStatus": project_entry,
        "fleetResume": fleet_resume,
        "agyConversations": agy_conversations,
        "returnContract": {
            "schema": RETURN_SCHEMA,
            "markdown": RETURN_MD,
            "jsonl": RETURN_JSONL,
            "authoritative": "jsonl",
        },
    }
    canonical = json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    hash12 = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
    core["exportId"] = "agy2grok-%s-%s" % (utc_compact(), hash12)
    core["packSha256_12"] = hash12
    return core


def build_pack(
    live_text: str,
    live_entry: Dict[str, Any],
    live_origin: str,
    pack_text: str,
    pack_entry: Dict[str, Any],
    headers: List[Dict[str, Any]],
    out_dir: Path,
    max_lines: int,
    project_text: str = "",
    project_entry: Optional[Dict[str, Any]] = None,
    fleet_resume: Optional[Dict[str, Any]] = None,
    agy_conversations: Optional[Dict[str, Any]] = None,
    freshness: Optional[Dict[str, Any]] = None,
) -> Tuple[str, Dict[str, Any]]:
    """Assemble the bounded markdown pack and its JSON sidecar."""
    gen_kst = now_kst()
    gen_utc = now_utc()
    project_entry = project_entry or {
        "name": "project-status",
        "path": str(DEFAULT_PROJECT_STATUS),
        "exists": False,
        "chars": 0,
        "redactions": 0,
        "sha256_12": None,
        "mtimeUtc": None,
        "truncated": False,
    }
    fleet_resume = fleet_resume or {
        "fleets": [],
        "totalIncompleteJobs": 0,
        "truncated": False,
        "redactions": 0,
    }
    agy_conversations = agy_conversations or {
        "rows": [],
        "queryShape": "readonly metadata query",
        "omitted": "raw prompts/responses/brain contents",
        "truncated": False,
        "redactions": 0,
    }
    freshness = freshness or {
        "liveStateAgeMinutes": None,
        "liveStateFresh": False,
        "refreshAttempted": False,
        "refreshResult": "disabled-fixture",
    }
    continuity = _continuity_payload(
        gen_utc, freshness, project_entry, fleet_resume, agy_conversations
    )
    total_redactions = (
        live_entry.get("redactions", 0)
        + pack_entry.get("redactions", 0)
        + project_entry.get("redactions", 0)
        + fleet_resume.get("redactions", 0)
        + agy_conversations.get("redactions", 0)
        + sum(h.get("redactions", 0) for h in headers)
    )
    lines: List[str] = [
        "# AGY -> Grok context pack (auto-generated, sanitized)",
        "> Generated: %s by `scripts/agy_to_grok_bridge.py export-context`" % gen_kst,
        "> Schema: %s | Do not add secrets; this pack is already sanitized." % SCHEMA,
        "> Export: %s | packSha256_12=%s" % (continuity["exportId"], continuity["packSha256_12"]),
        "> live-state=%s (%s) | memory-pack=%s | project-status=%s | handoff headers=%d | redactions=%d"
        % (
            live_entry.get("path"),
            live_origin,
            pack_entry.get("path"),
            project_entry.get("path"),
            len(headers),
            total_redactions,
        ),
        "",
        "## 0. Pack metadata, freshness, and boundary",
        "- continuitySchema: %s" % CONTINUITY_SCHEMA,
        "- liveStateFresh: %s | ageMinutes: %s | refresh: %s"
        % (
            freshness.get("liveStateFresh"),
            freshness.get("liveStateAgeMinutes"),
            freshness.get("refreshResult"),
        ),
        "- Boundary: metadata-only; no prompts, responses, brain contents, .env, auth, token, secret, credential, Codex DOT_OUTBOX, or Codex state content.",
        "- Return instructions: use `%s` and submit with `python -B scripts/agy_to_grok_bridge.py ingest-return --file <return.json> --json`." % RETURN_SCHEMA,
        "",
        "## 1. LIVE_STATE current operating mechanics (sanitized)",
    ]
    if live_text.strip():
        lines.extend(live_text.splitlines())
    else:
        lines.append("(live-state source missing or empty: %s)" % live_entry.get("path"))
    lines.extend(["", "## 2. DOT_MEMORY_PACK standing memory (sanitized)"])
    if pack_text.strip():
        lines.extend(pack_text.splitlines())
    else:
        lines.append("(memory-pack source missing or empty: %s)" % pack_entry.get("path"))
    lines.extend(["", "## 3. PROJECT_STATUS roles and product priorities (sanitized)"])
    if project_text.strip():
        lines.extend(project_text.splitlines())
    else:
        lines.append("(project-status source missing or empty: %s)" % project_entry.get("path"))

    lines.extend(["", "## 4. Incomplete devin-fleet resume board (structured; exact anchors)"])
    fleets = fleet_resume.get("fleets") or []
    if fleets:
        lines.append("| fleet | job | state | stage/acceptance | runId | resumeAnchor |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for fleet in fleets:
            for job in fleet.get("incompleteJobs", []):
                lines.append(
                    "| %s | %s | %s | %s | %s | %s |"
                    % (
                        md_cell(fleet.get("fleetId")),
                        md_cell(job.get("job")),
                        md_cell(job.get("state")),
                        md_cell(job.get("stage") or job.get("acceptanceStatus")),
                        md_cell(job.get("runId") or "not-started"),
                        md_cell(job.get("resumeAnchor")),
                    )
                )
        lines.append(
            "- totalIncompleteJobs=%s | fleets=%d | truncated=%s"
            % (
                fleet_resume.get("totalIncompleteJobs", 0),
                len(fleets),
                fleet_resume.get("truncated", False),
            )
        )
    else:
        lines.append("(no incomplete schema-valid devin-fleet jobs found in bounded scan)")

    lines.extend(["", "## 5. AGY conversation return anchors (metadata only)"])
    rows = agy_conversations.get("rows") or []
    if rows:
        lines.append("| conversationId | title | lastModifiedTimeUtc | activity | workspaces |")
        lines.append("| --- | --- | --- | --- | --- |")
        for row in rows:
            lines.append(
                "| %s | %s | %s | %s | %s |"
                % (
                    md_cell(row.get("conversationId")),
                    md_cell(row.get("title")),
                    md_cell(row.get("lastModifiedTimeUtc")),
                    md_cell(row.get("activityAssessment")),
                    md_cell("; ".join(row.get("normalizedWorkspaces") or [])),
                )
            )
    else:
        lines.append("(no demo-1 AGY conversation metadata rows available; error=%s)" % agy_conversations.get("error"))

    lines.extend(
        [
            "",
            "## 6. Grok->AGY return instructions and schema summary",
            "- Authoritative ledger: `%s`; human view `%s` is regenerated and direct edits are not authoritative." % (RETURN_JSONL, RETURN_MD),
            "- Required top-level keys: schemaVersion, returnId, createdAtUtc, createdAtKst, agent, status, summary, packRef, taskRef, workDone, remaining, blockers, nextAction, evidence, artifacts, codexBoundary, redactions.",
            "- status DONE requires at least one evidence item or artifact; BLOCKED requires a blocker and nextAction; corrections are new entries with supersedesReturnId.",
            "- Set codexBoundary dotOutboxMutated=false, codexFilesMutated=false, secretsRead=false. Evidence/artifact paths must be repo-relative and non-secret.",
            "- Reference this pack as packRef.exportId `%s` and packRef.packSha256_12 `%s`." % (continuity["exportId"], continuity["packSha256_12"]),
            "",
            "## 7. Recent handoff headers (historical context only)",
        ]
    )
    if headers:
        for h in headers:
            lines.append("### %s (%s)" % (h["name"], h.get("mtimeUtc") or "mtime ?"))
            lines.append(h["excerpt"])
            lines.append("")
    else:
        lines.append("(no handoff headers found)")

    truncated = bool(fleet_resume.get("truncated") or agy_conversations.get("truncated"))
    if max_lines > 0 and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines.append("… (pack truncated at --max-lines %d)" % max_lines)
        truncated = True
    md = "\n".join(lines) + "\n"
    if len(md.encode("utf-8")) > MAX_MARKDOWN_BYTES:
        raw = md.encode("utf-8")[:MAX_MARKDOWN_BYTES]
        md = decode_bytes(raw)
        if "\n" in md:
            md = md[: md.rfind("\n") + 1]
        md += "… (pack truncated at markdown byte budget)\n"
        truncated = True

    payload: Dict[str, Any] = {
        "schemaVersion": SCHEMA,
        "generatedAtUtc": gen_utc,
        "generatedAtKst": gen_kst,
        "outDir": str(out_dir),
        "liveStateOrigin": live_origin,
        "exportId": continuity["exportId"],
        "packSha256_12": continuity["packSha256_12"],
        "continuityPack": continuity,
        "sources": [live_entry, pack_entry, project_entry],
        "handoffHeaders": [
            {"name": h["name"], "mtimeUtc": h.get("mtimeUtc"), "redactions": h.get("redactions", 0)}
            for h in headers
        ],
        "counts": {
            "liveStateLines": len(live_text.splitlines()) if live_text else 0,
            "memoryPackLines": len(pack_text.splitlines()) if pack_text else 0,
            "projectStatusLines": len(project_text.splitlines()) if project_text else 0,
            "handoffFiles": len(headers),
            "fleetCount": len(fleets),
            "totalIncompleteJobs": fleet_resume.get("totalIncompleteJobs", 0),
            "agyConversationRows": len(rows),
            "redactions": total_redactions,
            "packLines": len(md.splitlines()),
            "truncated": truncated,
            "ingestedSummaries": count_ingested(out_dir),
        },
        "packMarkdown": PACK_MD,
        "summariesLog": SUMMARIES_JSONL,
        "returnJsonl": RETURN_JSONL,
        "returnMarkdown": RETURN_MD,
    }
    payload["counts"]["jsonBytes"] = len(
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
    )
    if payload["counts"]["jsonBytes"] > MAX_JSON_BYTES:
        payload["counts"]["jsonByteBudgetExceeded"] = True
        payload["counts"]["truncated"] = True
    return md, payload


def export_context(
    out_dir: Optional[str] = None,
    live_state: Optional[str] = None,
    memory_pack: Optional[str] = None,
    handoff_dir: Optional[str] = None,
    handoffs: int = 8,
    max_lines: int = 320,
    max_source_chars: int = 6000,
    project_status: Optional[str] = None,
    fleet_dir: Optional[str] = None,
    fleet_glob: Optional[List[str]] = None,
    conversation_db: Optional[str] = None,
    max_conversations: int = 8,
    no_live_refresh: bool = False,
) -> Dict[str, Any]:
    """Build and atomically write latest.md + latest.json. Returns the payload."""
    out = resolve_out_dir(out_dir)
    live_path, live_origin = resolve_live_state(live_state)
    pack_path = resolve_memory_pack(memory_pack)
    project_path = resolve_project_status(project_status)
    hdir = resolve_handoff_dir(handoff_dir)
    fdir = resolve_fleet_dir(fleet_dir)
    cdb = resolve_conversation_db(conversation_db)
    globs = validate_fleet_globs(fleet_glob)
    freshness = refresh_live_state_if_stale(live_path, live_origin, no_live_refresh)
    live_text, live_entry = read_source("live-state", live_path, max_source_chars, 120)
    pack_text, pack_entry = read_source("memory-pack", pack_path, max_source_chars, 90)
    project_text, project_entry = read_source("project-status", project_path, 8000, 80)
    headers = collect_handoff_headers(hdir, limit=handoffs)
    fleet_resume = collect_fleet_resume(fdir, patterns=globs)
    conversations = collect_agy_conversations(cdb, max_rows=max_conversations)
    md, payload = build_pack(
        live_text,
        live_entry,
        live_origin,
        pack_text,
        pack_entry,
        headers,
        out,
        max_lines,
        project_text=project_text,
        project_entry=project_entry,
        fleet_resume=fleet_resume,
        agy_conversations=conversations,
        freshness=freshness,
    )
    _write_text_atomic(out / PACK_MD, md)
    _write_text_atomic(out / PACK_JSON, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    payload["ok"] = True
    payload["files"] = [str(out / PACK_MD), str(out / PACK_JSON)]
    return payload


def canonical_task_key(task_ref: Any) -> str:
    if not isinstance(task_ref, dict):
        return ""
    keys = ["fleetId", "job", "runId", "agyConversationId", "resumeAnchor"]
    return json.dumps({k: task_ref.get(k) or "" for k in keys}, sort_keys=True, ensure_ascii=False)


def read_return_ledger(out_dir: Path) -> Tuple[List[Dict[str, Any]], int]:
    """Read valid return entries; corrupt lines are preserved but ignored."""
    path = Path(out_dir) / RETURN_JSONL
    entries: List[Dict[str, Any]] = []
    corrupt = 0
    if not path.is_file():
        return entries, corrupt
    for line in rd(path).splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            corrupt += 1
            continue
        if isinstance(obj, dict) and obj.get("schemaVersion") == RETURN_SCHEMA:
            entries.append(obj)
        else:
            corrupt += 1
    return entries, corrupt


def latest_returns_by_task(entries: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    latest: Dict[str, Dict[str, Any]] = {}
    for entry in entries:
        key = canonical_task_key(entry.get("taskRef")) or "(no-task-ref)"
        old = latest.get(key)
        marker = (str(entry.get("createdAtUtc") or ""), str(entry.get("returnId") or ""))
        if old is None or marker >= (str(old.get("createdAtUtc") or ""), str(old.get("returnId") or "")):
            latest[key] = entry
    return latest


def write_return_markdown(out_dir: Path, entries: List[Dict[str, Any]], corrupt_count: int = 0) -> Path:
    latest = latest_returns_by_task(entries)
    rows = sorted(
        latest.values(),
        key=lambda e: str(e.get("createdAtUtc") or ""),
        reverse=True,
    )
    lines = [
        "# RETURN_HANDOFF (auto-generated from return-handoff.jsonl)",
        "> schema %s | authoritative source: return-handoff.jsonl | direct edits are not authoritative" % RETURN_SCHEMA,
        "> regenerated: %s | validEntries=%d | corruptLinesIgnored=%d" % (now_kst(), len(entries), corrupt_count),
        "",
        "## Latest per task",
    ]
    if rows:
        for e in rows:
            tr = e.get("taskRef") if isinstance(e.get("taskRef"), dict) else {}
            anchor = tr.get("resumeAnchor") or tr.get("job") or "(no taskRef)"
            evidence_count = len(e.get("evidence") or []) + len(e.get("artifacts") or [])
            lines.append(
                "- %s %s | %s | %s | %s | evidence count %d"
                % (
                    e.get("status"),
                    anchor,
                    e.get("returnId"),
                    e.get("createdAtKst"),
                    e.get("nextAction"),
                    evidence_count,
                )
            )
    else:
        lines.append("- (no valid returns)")
    lines.extend(["", "## Needs AGY decision"])
    pending = [e for e in rows if e.get("status") in ("BLOCKED", "PARTIAL", "NOT_RUN")]
    if pending:
        for e in pending:
            blockers = "; ".join(str(x) for x in (e.get("blockers") or [])) or "-"
            lines.append(
                "- %s %s | blockers: %s | nextAction: %s"
                % (e.get("status"), e.get("returnId"), blockers, e.get("nextAction"))
            )
    else:
        lines.append("- (none)")
    lines.extend(["", "## Completed with evidence"])
    done = [e for e in rows if e.get("status") == "DONE"]
    if done:
        for e in done:
            evidence_bits: List[str] = []
            for item in (e.get("evidence") or [])[:4]:
                if isinstance(item, dict):
                    bit = str(item.get("path") or item.get("type") or "evidence")
                    if item.get("exitCode") is not None:
                        bit += " exit=%s" % item.get("exitCode")
                    evidence_bits.append(bit)
            for item in (e.get("artifacts") or [])[:4]:
                if isinstance(item, dict):
                    bit = str(item.get("path") or "artifact")
                    if item.get("sha256"):
                        bit += " sha256=" + str(item.get("sha256"))[:12]
                    evidence_bits.append(bit)
            lines.append("- DONE %s | %s" % (e.get("returnId"), "; ".join(evidence_bits) or "evidence present"))
    else:
        lines.append("- (none)")
    path = Path(out_dir) / RETURN_MD
    _write_text_atomic(path, "\n".join(lines) + "\n")
    return path


def status_data(out_dir: Optional[str] = None) -> Dict[str, Any]:
    out = resolve_out_dir(out_dir)
    pj = out / PACK_JSON
    data: Dict[str, Any] = {}
    if pj.is_file():
        try:
            data = json.loads(rd(pj))
        except ValueError:
            data = {}
    present = bool(data)
    age_min = None
    gen = data.get("generatedAtUtc")
    if gen:
        try:
            age_min = round(
                (
                    dt.datetime.now(dt.timezone.utc)
                    - dt.datetime.fromisoformat(str(gen).replace("Z", "+00:00"))
                ).total_seconds()
                / 60.0,
                1,
            )
        except (ValueError, OverflowError):
            age_min = None
    continuity = data.get("continuityPack") if isinstance(data.get("continuityPack"), dict) else {}
    fleet_resume = continuity.get("fleetResume") if isinstance(continuity.get("fleetResume"), dict) else {}
    conversations = continuity.get("agyConversations") if isinstance(continuity.get("agyConversations"), dict) else {}
    entries, corrupt = read_return_ledger(out)
    latest = latest_returns_by_task(entries)
    pending = sum(1 for e in latest.values() if e.get("status") in ("PARTIAL", "BLOCKED", "NOT_RUN"))
    last = entries[-1] if entries else None
    return {
        "ok": True,
        "command": "status",
        "present": present,
        "outDir": str(out),
        "packJson": str(pj),
        "packMd": str(out / PACK_MD),
        "generatedAtUtc": data.get("generatedAtUtc"),
        "generatedAtKst": data.get("generatedAtKst"),
        "ageMinutes": age_min,
        "schemaVersion": data.get("schemaVersion"),
        "exportId": data.get("exportId"),
        "packSha256_12": data.get("packSha256_12"),
        "counts": data.get("counts"),
        "sources": [s.get("path") for s in data.get("sources", []) if isinstance(s, dict)],
        "ingestedSummaries": count_ingested(out),
        "continuityFreshness": continuity.get("freshness"),
        "fleetResumeTotals": {
            "fleets": len(fleet_resume.get("fleets") or []),
            "totalIncompleteJobs": fleet_resume.get("totalIncompleteJobs", 0),
            "truncated": fleet_resume.get("truncated", False),
        },
        "agyConversationRows": len(conversations.get("rows") or []),
        "lastReturn": {
            "returnId": last.get("returnId"),
            "status": last.get("status"),
            "createdAtUtc": last.get("createdAtUtc"),
            "taskRef": last.get("taskRef"),
        }
        if last
        else None,
        "pendingReturnCount": pending,
        "returnLedgerCorruptLines": corrupt,
    }


def ingest_summary(
    text: Optional[str] = None,
    file: Optional[str] = None,
    kind: str = "SUMMARY",
    session: Optional[str] = None,
    out_dir: Optional[str] = None,
    max_chars: int = 1000,
) -> Dict[str, Any]:
    """Record a sanitized Grok CLI summary line into grok-summaries.jsonl."""
    raw = text if text is not None else ""
    src = "arg"
    if text is None and file:
        fp = _check_source_path(file, "file")
        if fp is None or not fp.is_file():
            raise SourceDenied("file_not_found:file")
        raw = rd(fp)
        src = str(fp)
    clean, n = redact_count(raw)
    clean = clip(clean, max_chars)
    if not clean:
        raise SourceDenied("empty_summary")
    kind_up = (kind or "SUMMARY").upper()
    if not TAG.fullmatch(kind_up):
        raise SourceDenied("kind_invalid")
    session = clip(session, 64) if session else None
    rec_id = hashlib.sha1(
        json.dumps(("grok", kind_up, session, clean)).encode("utf-8")
    ).hexdigest()[:16]
    out = resolve_out_dir(out_dir)
    log = out / SUMMARIES_JSONL
    existing: set = set()
    if log.is_file():
        for line in rd(log).splitlines():
            if not line.strip():
                continue
            try:
                e = json.loads(line)
                if isinstance(e, dict) and e.get("id"):
                    existing.add(e["id"])
            except ValueError:
                continue
    record = {
        "id": rec_id,
        "ts": now_kst(),
        "agent": "grok",
        "kind": kind_up,
        "text": clean,
        "src": src,
        "redactions": n,
    }
    if session:
        record["session"] = session
    deduped = rec_id in existing
    if not deduped:
        os.makedirs(str(out), exist_ok=True)
        with open(str(log), "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {
        "ok": True,
        "command": "ingest-summary",
        "deduped": deduped,
        "record": record,
        "summariesLog": str(log),
        "ingestedSummaries": count_ingested(out),
    }


def _require_list_of_strings(
    value: Any, name: str, max_items: int, max_chars: int, redactions: List[int]
) -> List[str]:
    if not isinstance(value, list):
        raise SourceDenied("%s_not_list" % name)
    out: List[str] = []
    for item in value[:max_items]:
        if not isinstance(item, str):
            raise SourceDenied("%s_item_not_string" % name)
        text, n = clean_text(item, max_chars)
        redactions[0] += n
        if text:
            out.append(text)
    return out


def _valid_iso_utc(value: str) -> bool:
    try:
        dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return True
    except (TypeError, ValueError):
        return False


def _sanitize_evidence_list(
    value: Any, redactions: List[int], max_items: int = 24
) -> List[Dict[str, Any]]:
    if not isinstance(value, list):
        raise SourceDenied("evidence_not_list")
    out: List[Dict[str, Any]] = []
    for raw in value[:max_items]:
        if not isinstance(raw, dict):
            raise SourceDenied("evidence_item_not_object")
        etype, n = clean_text(raw.get("type"), 20)
        redactions[0] += n
        if etype not in EVIDENCE_TYPES:
            raise SourceDenied("evidence_type_invalid")
        item: Dict[str, Any] = {"type": etype}
        path_text, n = clean_text(raw.get("path"), 300)
        redactions[0] += n
        if not path_text:
            raise SourceDenied("evidence_path_required")
        if etype in ("file", "artifact"):
            safe, pn = validate_repo_relative_path(path_text)
            redactions[0] += pn
            if safe is None:
                raise SourceDenied("evidence_path_denied")
            item["path"] = safe
        else:
            item["path"] = path_text
        if raw.get("lines") is not None:
            lines, n = clean_text(raw.get("lines"), 30)
            redactions[0] += n
            if not LINES_RE.fullmatch(lines):
                raise SourceDenied("evidence_lines_invalid")
            item["lines"] = lines
        if raw.get("sha256") is not None:
            sha, n = clean_text(raw.get("sha256"), 80)
            redactions[0] += n
            if not HEX64_RE.fullmatch(sha):
                raise SourceDenied("evidence_sha256_invalid")
            item["sha256"] = sha.lower()
        if raw.get("exitCode") is not None:
            if not isinstance(raw.get("exitCode"), int):
                raise SourceDenied("evidence_exitcode_invalid")
            item["exitCode"] = raw.get("exitCode")
        if raw.get("note") is not None:
            note, n = clean_text(raw.get("note"), 160)
            redactions[0] += n
            if note:
                item["note"] = note
        out.append(item)
    return out


def _sanitize_artifacts_list(
    value: Any, redactions: List[int], max_items: int = 24
) -> List[Dict[str, Any]]:
    if not isinstance(value, list):
        raise SourceDenied("artifacts_not_list")
    out: List[Dict[str, Any]] = []
    for raw in value[:max_items]:
        if not isinstance(raw, dict):
            raise SourceDenied("artifact_item_not_object")
        path, n = validate_repo_relative_path(raw.get("path"))
        redactions[0] += n
        if path is None:
            raise SourceDenied("artifact_path_denied")
        kind, n = clean_text(raw.get("kind") or "other", 30)
        redactions[0] += n
        if kind not in ARTIFACT_KINDS:
            raise SourceDenied("artifact_kind_invalid")
        item: Dict[str, Any] = {"path": path, "kind": kind}
        if raw.get("sha256") is not None:
            sha, n = clean_text(raw.get("sha256"), 80)
            redactions[0] += n
            if not HEX64_RE.fullmatch(sha):
                raise SourceDenied("artifact_sha256_invalid")
            item["sha256"] = sha.lower()
        out.append(item)
    return out


def sanitize_return_record(raw_obj: Any) -> Dict[str, Any]:
    """Validate, redact, and bound one structured Grok->AGY return object."""
    if not isinstance(raw_obj, dict):
        raise SourceDenied("return_not_object")
    required = [
        "schemaVersion",
        "returnId",
        "createdAtUtc",
        "createdAtKst",
        "agent",
        "status",
        "summary",
        "packRef",
        "taskRef",
        "workDone",
        "remaining",
        "blockers",
        "nextAction",
        "evidence",
        "artifacts",
        "codexBoundary",
        "redactions",
    ]
    missing = [k for k in required if k not in raw_obj]
    if missing:
        raise SourceDenied("missing_required:%s" % ",".join(missing))
    redactions = [0]

    def clean(value: Any, max_chars: int) -> str:
        text, n = clean_text(value, max_chars)
        redactions[0] += n
        return text

    schema = clean(raw_obj.get("schemaVersion"), 100)
    if schema != RETURN_SCHEMA:
        raise SourceDenied("schemaVersion_invalid")
    return_id = clean(raw_obj.get("returnId"), 80)
    if not TAG.fullmatch(return_id):
        raise SourceDenied("returnId_invalid")
    created_utc = clean(raw_obj.get("createdAtUtc"), 80)
    if not _valid_iso_utc(created_utc):
        raise SourceDenied("createdAtUtc_invalid")
    created_kst = clean(raw_obj.get("createdAtKst"), 80)
    if not KST_RE.fullmatch(created_kst):
        raise SourceDenied("createdAtKst_invalid")
    agent = clean(raw_obj.get("agent"), 20)
    if agent != "grok":
        raise SourceDenied("agent_invalid")
    status = clean(raw_obj.get("status"), 20).upper()
    if status not in RETURN_STATUSES:
        raise SourceDenied("status_invalid")
    summary = clean(raw_obj.get("summary"), 500)
    if not summary:
        raise SourceDenied("summary_required")

    pack_ref_raw = raw_obj.get("packRef")
    if not isinstance(pack_ref_raw, dict):
        raise SourceDenied("packRef_not_object")
    pack_ref = {
        "exportId": clean(pack_ref_raw.get("exportId"), 160),
        "packSha256_12": clean(pack_ref_raw.get("packSha256_12"), 20).lower(),
    }
    if not pack_ref["exportId"]:
        raise SourceDenied("packRef_exportId_required")
    if not HEX12_RE.fullmatch(pack_ref["packSha256_12"]):
        raise SourceDenied("packRef_sha_invalid")
    if pack_ref_raw.get("generatedAtUtc") is not None:
        generated = clean(pack_ref_raw.get("generatedAtUtc"), 80)
        if not _valid_iso_utc(generated):
            raise SourceDenied("packRef_generatedAtUtc_invalid")
        pack_ref["generatedAtUtc"] = generated

    task_ref_raw = raw_obj.get("taskRef")
    if not isinstance(task_ref_raw, dict):
        raise SourceDenied("taskRef_not_object")
    task_ref: Dict[str, Any] = {}
    for key in ("fleetId", "job", "runId", "agyConversationId"):
        if task_ref_raw.get(key) is not None:
            value = clean(task_ref_raw.get(key), 160)
            if value:
                task_ref[key] = value
    if task_ref_raw.get("resumeAnchor") is not None:
        anchor = clean(task_ref_raw.get("resumeAnchor"), 500)
        if anchor:
            task_ref["resumeAnchor"] = anchor
    if any(task_ref.get(k) for k in ("fleetId", "job")) and not task_ref.get("resumeAnchor"):
        raise SourceDenied("taskRef_resumeAnchor_required")

    work_done = _require_list_of_strings(raw_obj.get("workDone"), "workDone", 12, 240, redactions)
    remaining = _require_list_of_strings(raw_obj.get("remaining"), "remaining", 12, 240, redactions)
    blockers = _require_list_of_strings(raw_obj.get("blockers"), "blockers", 8, 240, redactions)
    next_action = clean(raw_obj.get("nextAction"), 300)
    if not next_action:
        raise SourceDenied("nextAction_required")
    evidence = _sanitize_evidence_list(raw_obj.get("evidence"), redactions)
    artifacts = _sanitize_artifacts_list(raw_obj.get("artifacts"), redactions)

    boundary_raw = raw_obj.get("codexBoundary")
    if not isinstance(boundary_raw, dict):
        raise SourceDenied("codexBoundary_not_object")
    boundary: Dict[str, bool] = {}
    for key in ("dotOutboxMutated", "codexFilesMutated", "secretsRead"):
        if not isinstance(boundary_raw.get(key), bool):
            raise SourceDenied("codexBoundary_%s_invalid" % key)
        boundary[key] = boundary_raw[key]
        if boundary[key]:
            raise SourceDenied("codexBoundary_violation")

    if status == "DONE" and not evidence and not artifacts:
        raise SourceDenied("done_requires_evidence_or_artifact")
    if status == "BLOCKED" and (not blockers or not next_action):
        raise SourceDenied("blocked_requires_blocker_and_nextAction")
    if status == "NOT_RUN" and not (summary or blockers):
        raise SourceDenied("not_run_requires_reason")

    if not isinstance(raw_obj.get("redactions"), int) or raw_obj.get("redactions") < 0:
        raise SourceDenied("redactions_invalid")

    record: Dict[str, Any] = {
        "schemaVersion": RETURN_SCHEMA,
        "returnId": return_id,
        "createdAtUtc": created_utc,
        "createdAtKst": created_kst,
        "agent": "grok",
        "status": status,
        "summary": summary,
        "packRef": pack_ref,
        "taskRef": task_ref,
        "workDone": work_done,
        "remaining": remaining,
        "blockers": blockers,
        "nextAction": next_action,
        "evidence": evidence,
        "artifacts": artifacts,
        "codexBoundary": boundary,
        "redactions": redactions[0],
    }

    for key in ("grokSession", "parentReturnId", "supersedesReturnId"):
        if raw_obj.get(key) is not None:
            value = clean(raw_obj.get(key), 120)
            if value:
                record[key] = value
    if raw_obj.get("revision") is not None:
        if not isinstance(raw_obj.get("revision"), int) or raw_obj.get("revision") < 1:
            raise SourceDenied("revision_invalid")
        record["revision"] = raw_obj.get("revision")
    for key in ("decisions", "risks"):
        if raw_obj.get(key) is not None:
            record[key] = _require_list_of_strings(raw_obj.get(key), key, 12, 240, redactions)
    if raw_obj.get("confidence") is not None:
        conf = raw_obj.get("confidence")
        if isinstance(conf, (int, float)) and not isinstance(conf, bool):
            record["confidence"] = conf
        else:
            value = clean(conf, 40)
            if value:
                record["confidence"] = value
    if raw_obj.get("elapsedSeconds") is not None:
        elapsed = raw_obj.get("elapsedSeconds")
        if not isinstance(elapsed, (int, float)) or isinstance(elapsed, bool) or elapsed < 0:
            raise SourceDenied("elapsedSeconds_invalid")
        record["elapsedSeconds"] = elapsed
    record["redactions"] = redactions[0]
    return record


def enforce_revision_monotonic(record: Dict[str, Any], existing: List[Dict[str, Any]]) -> None:
    revision = record.get("revision")
    if revision is None:
        return
    key = canonical_task_key(record.get("taskRef"))
    max_revision = 0
    for entry in existing:
        if canonical_task_key(entry.get("taskRef")) == key:
            old = entry.get("revision")
            if isinstance(old, int):
                max_revision = max(max_revision, old)
    if revision <= max_revision:
        raise SourceDenied("revision_not_monotonic")


def append_jsonl_fsync(path: Path, record: Dict[str, Any]) -> None:
    os.makedirs(str(path.parent), exist_ok=True)
    line = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
    with open(str(path), "ab") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


def ingest_return(
    file: Optional[str] = None,
    json_text: Optional[str] = None,
    out_dir: Optional[str] = None,
    max_chars: int = 65536,
) -> Dict[str, Any]:
    """Validate and append one structured Grok->AGY return handoff."""
    if (file is None) == (json_text is None):
        raise SourceDenied("return_input_required")
    raw = json_text if json_text is not None else ""
    src = "json-text"
    if file is not None:
        fp = _check_source_path(file, "file")
        if fp is None or not fp.is_file():
            raise SourceDenied("file_not_found:file")
        raw = rd(fp)
        src = str(fp)
    if len(raw) > max_chars:
        raise SourceDenied("return_input_too_large")
    try:
        obj = json.loads(raw)
    except ValueError:
        raise SourceDenied("return_json_invalid")
    record = sanitize_return_record(obj)
    out = resolve_out_dir(out_dir)
    entries, corrupt = read_return_ledger(out)
    deduped = any(e.get("returnId") == record["returnId"] for e in entries)
    ledger_path = out / RETURN_JSONL
    markdown_path = out / RETURN_MD
    if not deduped:
        enforce_revision_monotonic(record, entries)
        append_jsonl_fsync(ledger_path, record)
        entries.append(record)
        markdown_path = write_return_markdown(out, entries, corrupt)
    payload: Dict[str, Any] = {
        "ok": True,
        "command": "ingest-return",
        "deduped": deduped,
        "returnId": record["returnId"],
        "status": record["status"],
        "source": src,
        "record": record,
        "returnJsonl": str(ledger_path),
        "returnMarkdown": str(markdown_path),
        "validReturnCount": len(entries),
        "corruptLinesIgnored": corrupt,
    }
    if corrupt:
        payload["ledgerWarning"] = "corrupt-lines:%d" % corrupt
    return payload


# ------------------------------------------------------------------ emit
def emit(payload: Dict[str, Any], lines: List[str], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        for line in lines:
            print(line)


def fail(reason: str, as_json: bool, extra: Optional[Dict[str, Any]] = None) -> int:
    payload = {"ok": False, "reason": reason}
    if extra:
        payload.update(extra)
    emit(payload, ["FAILED reason=%s" % reason], as_json)
    return 1


# ------------------------------------------------------------------ commands
def cmd_export_context(args: argparse.Namespace) -> int:
    try:
        payload = export_context(
            out_dir=args.out_dir,
            live_state=args.live_state,
            memory_pack=args.memory_pack,
            handoff_dir=args.handoff_dir,
            handoffs=args.handoffs,
            max_lines=args.max_lines,
            max_source_chars=args.max_source_chars,
            project_status=args.project_status,
            fleet_dir=args.fleet_dir,
            fleet_glob=args.fleet_glob,
            conversation_db=args.conversation_db,
            max_conversations=args.max_conversations,
            no_live_refresh=args.no_live_refresh,
        )
    except SourceDenied as exc:
        return fail(exc.reason, args.json)
    except OSError as exc:
        return fail("export_error:%s" % exc, args.json)
    c = payload["counts"]
    lines = [
        "[agy_to_grok] export-context -> %s" % payload["files"][0],
        "  live-state=%s (%s) pack=%s headers=%d redactions=%d packLines=%d truncated=%s"
        % (
            payload["sources"][0]["path"],
            payload["liveStateOrigin"],
            payload["sources"][1]["path"],
            c["handoffFiles"],
            c["redactions"],
            c["packLines"],
            c["truncated"],
        ),
        "  project-status=%s fleets=%d incompleteJobs=%s conversations=%d exportId=%s"
        % (
            payload["sources"][2]["path"],
            c["fleetCount"],
            c["totalIncompleteJobs"],
            c["agyConversationRows"],
            payload["exportId"],
        ),
        "  json=%s" % payload["files"][1],
    ]
    emit(payload, lines, args.json)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    data = status_data(args.out_dir)
    if data["present"]:
        lines = [
            "[agy_to_grok] pack present: %s" % data["packMd"],
            "  generated=%s ageMin=%s counts=%s ingestedSummaries=%d"
            % (
                data.get("generatedAtKst"),
                data.get("ageMinutes"),
                json.dumps(data.get("counts") or {}, ensure_ascii=False),
                data.get("ingestedSummaries", 0),
            ),
            "  exportId=%s incompleteJobs=%s conversationRows=%d pendingReturns=%d"
            % (
                data.get("exportId"),
                (data.get("fleetResumeTotals") or {}).get("totalIncompleteJobs"),
                data.get("agyConversationRows", 0),
                data.get("pendingReturnCount", 0),
            ),
        ]
    else:
        lines = [
            "[agy_to_grok] no context pack in %s (run export-context)" % data["outDir"]
        ]
    emit(data, lines, args.json)
    return 0


def cmd_ingest_summary(args: argparse.Namespace) -> int:
    try:
        payload = ingest_summary(
            text=args.text,
            file=args.file,
            kind=args.kind,
            session=args.session,
            out_dir=args.out_dir,
            max_chars=args.max_chars,
        )
    except SourceDenied as exc:
        return fail(exc.reason, args.json)
    except OSError as exc:
        return fail("ingest_error:%s" % exc, args.json)
    r = payload["record"]
    lines = [
        "[agy_to_grok] ingest-summary id=%s kind=%s deduped=%s -> %s"
        % (r["id"], r["kind"], payload["deduped"], payload["summariesLog"]),
        "  text=%s" % r["text"],
    ]
    emit(payload, lines, args.json)
    return 0


def cmd_ingest_return(args: argparse.Namespace) -> int:
    try:
        payload = ingest_return(
            file=args.file,
            json_text=args.json_text,
            out_dir=args.out_dir,
            max_chars=args.max_chars,
        )
    except SourceDenied as exc:
        return fail(exc.reason, args.json)
    except OSError as exc:
        return fail("ingest_return_error:%s" % exc, args.json)
    lines = [
        "[agy_to_grok] ingest-return id=%s status=%s deduped=%s -> %s"
        % (payload["returnId"], payload["status"], payload["deduped"], payload["returnJsonl"]),
        "  markdown=%s corruptIgnored=%d" % (payload["returnMarkdown"], payload["corruptLinesIgnored"]),
    ]
    emit(payload, lines, args.json)
    return 0


# ------------------------------------------------------------------ self-test
def _compile_check(path: Path) -> Tuple[bool, str]:
    try:
        compile(path.read_text(encoding="utf-8"), str(path), "exec")
        return True, "compiles"
    except (OSError, SyntaxError) as exc:
        return False, "%s: %s" % (type(exc).__name__, exc)


def make_valid_return(export_id: str = "agy2grok-20261129T000000Z-ab12cd34ef56") -> Dict[str, Any]:
    return {
        "schemaVersion": RETURN_SCHEMA,
        "returnId": "rh-20261129T000000Z-selftest01",
        "createdAtUtc": "2026-11-29T00:00:00Z",
        "createdAtKst": "2026-11-29 09:00:00 KST",
        "agent": "grok",
        "status": "PARTIAL",
        "summary": "Self-test structured return.",
        "packRef": {
            "exportId": export_id,
            "packSha256_12": "ab12cd34ef56",
            "generatedAtUtc": "2026-11-29T00:00:00Z",
        },
        "taskRef": {
            "fleetId": "fixture-fleet",
            "job": "w16-selftest",
            "runId": "fixture-run",
            "resumeAnchor": "fleet=fixture-fleet job=w16-selftest run_id=fixture-run output=data/agent-handoff/agy-to-grok-20261129/reports/w16_bidirectional_bridge.json",
        },
        "workDone": ["Validated fixture pack"],
        "remaining": ["No remaining fixture work"],
        "blockers": [],
        "nextAction": "Inspect the generated RETURN_HANDOFF.md fixture.",
        "evidence": [
            {
                "type": "file",
                "path": "data/agent-handoff/agy-to-grok-20261129/reports/w16_bidirectional_bridge.json",
                "note": "fixture evidence",
            }
        ],
        "artifacts": [],
        "codexBoundary": {
            "dotOutboxMutated": False,
            "codexFilesMutated": False,
            "secretsRead": False,
        },
        "redactions": 0,
    }


def self_test_report() -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    ok, detail = _compile_check(Path(__file__).resolve())
    add("self_compiles", ok, detail)

    sample = (
        "Authorization: Bearer abcdef1234567890\n"
        'api_key = "sk-' + "synthetic" + "1234567890abc" + '"\n'
        '{"accessToken": "s3cr3tval123", "note": "ok"}\n'
        "-----BEGIN " + "PRIVATE KEY-----\n"
        "keep: this normal line\n"
    )
    clean, n = redact_count(sample)
    add(
        "redact_scrubs_secrets",
        "abcdef1234567890" not in clean
        and "sk-synthetic" not in clean
        and "s3cr3t" not in clean
        and "PRIVATE KEY" not in clean
        and "keep: this normal line" in clean
        and n >= 4,
        "redactions=%d" % n,
    )
    add(
        "deny_list_blocks_secrets",
        bool(DENY_RE.search("x\\.env"))
        and bool(DENY_RE.search("a/auth.json"))
        and bool(DENY_RE.search("k\\secret.pem"))
        and bool(DENY_RE.search("t\\token.txt"))
        and bool(DENY_RE.search(".secrets/keys")),
        "DENY_RE",
    )
    add(
        "deny_list_allows_sources",
        not DENY_RE.search("data/agent-handoff/LIVE_STATE.md")
        and not DENY_RE.search("data/agent-handoff/DOT_MEMORY_PACK.md")
        and not DENY_RE.search("docs/PROJECT_STATUS.md"),
        "fixed sources",
    )

    try:
        parser = build_parser()
        names = set()
        for act in parser._actions:  # noqa: SLF001
            if isinstance(act, argparse._SubParsersAction):  # noqa: SLF001
                names = set(act.choices.keys())
        add(
            "subcommands_present",
            {"export-context", "status", "ingest-summary", "ingest-return", "self-test"}.issubset(names),
            ",".join(sorted(names)),
        )
    except Exception as exc:
        add("subcommands_present", False, "%s: %s" % (type(exc).__name__, exc))

    tmp = tempfile.mkdtemp(prefix="agy2grok-selftest-")
    try:
        hdir = Path(tmp) / "handoff"
        hdir.mkdir(parents=True, exist_ok=True)
        live = Path(tmp) / "LIVE_STATE.md"
        live.write_text(
            "# LIVE_STATE\n- Generated: 2026-11-25 21:00 KST\n"
            "- token = " + "sk-" + "fixture1234567890abc" + "\n- normal fact\n",
            encoding="utf-8",
        )
        pack = Path(tmp) / "DOT_MEMORY_PACK.md"
        pack.write_text("# PACK\n## TIER 1\n- principle A\n", encoding="utf-8")
        project = Path(tmp) / "PROJECT_STATUS.md"
        project.write_text(
            "# PROJECT STATUS\n- /chat remains P0\n- note token=fixture12345678\n",
            encoding="utf-8",
        )
        (hdir / "RECENT.md").write_text(
            "# handoff\n[2026-11-25 20:00 KST] agy -> grok | DONE | t | a | b\n",
            encoding="utf-8",
        )
        fleet_dir = Path(tmp) / "devin-fleet"
        fleet_dir.mkdir(parents=True, exist_ok=True)
        (fleet_dir / "fixture.fleet-progress.json").write_text(
            json.dumps(
                {
                    "schema": "devin-fleet-progress/v1",
                    "jobs": {
                        "w16-fixture": {
                            "state": "RUNNING",
                            "stage": "ACTIVE",
                            "run_id": "fixture-run",
                            "started": True,
                            "released": False,
                            "allowed_paths": ["data/agent-handoff/agy-to-grok-20261129/reports/w16_bidirectional_bridge.json"],
                        },
                        "done-job": {
                            "state": "DONE",
                            "stage": "PASS",
                            "released": True,
                            "allowed_paths": [],
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        (fleet_dir / "manifest-fixture.json").write_text(
            json.dumps(
                {
                    "schema": "devin-fleet-orchestrate/v1",
                    "fleetId": "fixture-orch",
                    "workers": [
                        {
                            "worker": "w16-orch",
                            "title": "Reconcile token=fixture12345678",
                            "state": "NEEDS_CONFIRM",
                            "terminal": False,
                            "accepted": False,
                            "released": False,
                            "acceptanceStatus": "PASS",
                            "run_id": "fixture-orch-run",
                            "allowed_paths": ["data/agent-handoff/agy-to-grok-20261129/reports/w16_bidirectional_bridge.json"],
                        },
                        {
                            "worker": "done-worker",
                            "state": "DONE",
                            "terminal": True,
                            "accepted": True,
                            "released": True,
                            "acceptanceStatus": "PASS",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        db = Path(tmp) / "conversation_summaries.db"
        conn = sqlite3.connect(str(db))
        conn.execute(
            "CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT, last_modified_time TEXT, workspace_uris TEXT, prompt_text TEXT)"
        )
        conn.execute(
            "INSERT INTO conversation_summaries VALUES (?,?,?,?,?)",
            (
                "fixture-conversation",
                "Fixture title Bearer fixture123456789",
                "2026-11-29T00:00:00Z",
                json.dumps(["file:///c%3A/AbandonWare/demo-1/demo-1/src"]),
                "raw prompt fixture must never be exported",
            ),
        )
        conn.execute(
            "INSERT INTO conversation_summaries VALUES (?,?,?,?,?)",
            (
                "other-conversation",
                "Other workspace",
                "2026-11-28T00:00:00Z",
                json.dumps(["file:///tmp/other"]),
                "raw prompt other",
            ),
        )
        conn.commit()
        conn.close()
        (Path(tmp) / "brain" / "fixture-conversation").mkdir(parents=True, exist_ok=True)

        out_dir = Path(tmp) / "ctx"
        payload = export_context(
            out_dir=str(out_dir),
            live_state=str(live),
            memory_pack=str(pack),
            handoff_dir=str(hdir),
            project_status=str(project),
            fleet_dir=str(fleet_dir),
            conversation_db=str(db),
            no_live_refresh=True,
        )
        md_text = rd(out_dir / PACK_MD)
        js_text = rd(out_dir / PACK_JSON)
        js = json.loads(js_text)
        continuity = js.get("continuityPack") or {}
        add(
            "export_pack_roundtrip",
            (out_dir / PACK_MD).is_file()
            and (out_dir / PACK_JSON).is_file()
            and js.get("schemaVersion") == SCHEMA
            and continuity.get("schemaVersion") == CONTINUITY_SCHEMA
            and "sk-fixture" not in md_text
            and "fixture12345678" not in md_text
            and "raw prompt fixture" not in md_text
            and "[REDACTED]" in md_text
            and js["counts"]["handoffFiles"] == 1
            and js["counts"]["fleetCount"] == 2
            and js["counts"]["agyConversationRows"] == 1,
            "files=%s" % payload.get("files"),
        )
        add(
            "fleet_resume_incomplete_predicates",
            continuity.get("fleetResume", {}).get("totalIncompleteJobs") == 2
            and any(
                j.get("state") == "NEEDS_CONFIRM" and j.get("acceptanceStatus") == "PASS"
                for f in continuity.get("fleetResume", {}).get("fleets", [])
                for j in f.get("incompleteJobs", [])
            ),
            "total=%s" % continuity.get("fleetResume", {}).get("totalIncompleteJobs"),
        )
        add(
            "conversation_metadata_only",
            continuity.get("agyConversations", {}).get("rows", [])
            and continuity["agyConversations"]["rows"][0].get("conversationId") == "fixture-conversation"
            and "prompt_text" not in json.dumps(continuity.get("agyConversations", {}), ensure_ascii=False)
            and "raw prompt" not in md_text,
            "rows=%d" % len(continuity.get("agyConversations", {}).get("rows", [])),
        )
        st = status_data(str(out_dir))
        add(
            "status_roundtrip",
            st["present"]
            and st["counts"]["handoffFiles"] == 1
            and st.get("fleetResumeTotals", {}).get("totalIncompleteJobs") == 2
            and st.get("agyConversationRows") == 1,
            "present=%s" % st["present"],
        )
        r1 = ingest_summary(
            text="Grok done; used key Bearer fixture123456789", out_dir=str(out_dir)
        )
        r2 = ingest_summary(
            text="Grok done; used key Bearer fixture123456789", out_dir=str(out_dir)
        )
        logged = rd(out_dir / SUMMARIES_JSONL)
        add(
            "ingest_roundtrip",
            r1["ok"]
            and not r1["deduped"]
            and r2["deduped"]
            and len([l for l in logged.splitlines() if l.strip()]) == 1
            and "fixture123456789" not in logged
            and "[REDACTED]" in logged,
            "id=%s" % r1["record"]["id"],
        )
        valid = make_valid_return(payload.get("exportId") or "agy2grok-20261129T000000Z-ab12cd34ef56")
        valid["packRef"]["packSha256_12"] = payload.get("packSha256_12") or "ab12cd34ef56"
        rr1 = ingest_return(json_text=json.dumps(valid), out_dir=str(out_dir))
        rr2 = ingest_return(json_text=json.dumps(valid), out_dir=str(out_dir))
        return_md = rd(out_dir / RETURN_MD)
        return_log = rd(out_dir / RETURN_JSONL)
        add(
            "ingest_return_roundtrip",
            rr1["ok"]
            and not rr1["deduped"]
            and rr2["deduped"]
            and len([l for l in return_log.splitlines() if l.strip()]) == 1
            and "Latest per task" in return_md
            and "fixture-conversation" not in return_log,
            "returnId=%s" % rr1.get("returnId"),
        )
        bad = dict(valid)
        bad["returnId"] = "rh-20261129T000001Z-selftest02"
        bad["status"] = "DONE"
        bad["evidence"] = []
        bad["artifacts"] = []
        try:
            ingest_return(json_text=json.dumps(bad), out_dir=str(out_dir))
            add("ingest_return_rejects_done_without_evidence", False, "no exception")
        except SourceDenied as exc:
            add(
                "ingest_return_rejects_done_without_evidence",
                exc.reason == "done_requires_evidence_or_artifact",
                exc.reason,
            )
        try:
            _check_source_path("secret\\.env", "selftest")
            add("deny_override_rejects_env", False, "no exception")
        except SourceDenied:
            add("deny_override_rejects_env", True, "SourceDenied")
    except Exception as exc:  # pragma: no cover - defensive
        add("roundtrip_exception", False, "%s: %s" % (type(exc).__name__, exc))

    add("self_test_offline", True, "temp sqlite/fixtures only; no subprocess, network, live user-home DB, or live fleet read in self-test")
    return {
        "ok": all(c["ok"] for c in checks),
        "command": "self-test",
        "checks": checks,
        "schema": SCHEMA,
        "continuitySchema": CONTINUITY_SCHEMA,
        "returnSchema": RETURN_SCHEMA,
        "defaults": {
            "outDir": str(DEFAULT_OUT_DIR),
            "liveStateExternal": str(LIVE_STATE_EXTERNAL),
            "liveStateRepo": str(LIVE_STATE_REPO),
            "memoryPack": str(DEFAULT_MEMORY_PACK),
            "projectStatus": str(DEFAULT_PROJECT_STATUS),
            "handoffDir": str(HANDOFF_DIR),
            "fleetDir": str(DEFAULT_FLEET_DIR),
            "conversationDb": str(DEFAULT_CONVERSATION_DB),
        },
    }


def cmd_self_test(args: argparse.Namespace) -> int:
    report = self_test_report()
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print("agy_to_grok_bridge self-test: %s" % ("OK" if report["ok"] else "FAIL"))
        for c in report["checks"]:
            print("  [%s] %s %s" % ("ok" if c["ok"] else "FAIL", c["name"], c["detail"]))
    return 0 if report["ok"] else 1


# ------------------------------------------------------------------ main
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Antigravity -> Grok CLI context bridge (sanitized, bounded).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="subcommand", required=True)

    e = sub.add_parser(
        "export-context", help="Write sanitized latest.md/latest.json context pack"
    )
    e.add_argument("--out-dir", help="Output dir (default data/agent-handoff/grok-agy-context)")
    e.add_argument("--live-state", help="Override live-state path")
    e.add_argument("--memory-pack", help="Override DOT_MEMORY_PACK.md path")
    e.add_argument("--project-status", help="Override docs/PROJECT_STATUS.md path")
    e.add_argument("--handoff-dir", help="Override handoff dir for recent headers")
    e.add_argument("--fleet-dir", help="Override data/agent-handoff/devin-fleet dir")
    e.add_argument(
        "--fleet-glob",
        action="append",
        help="Fleet file glob inside fleet-dir; repeatable (defaults *.fleet-progress.json and manifest-*.json)",
    )
    e.add_argument("--conversation-db", help="Override AGY conversation_summaries.db path (read-only metadata only)")
    e.add_argument("--max-conversations", type=int, default=8, help="Max AGY metadata rows (default 8)")
    e.add_argument("--no-live-refresh", action="store_true", help="Do not invoke the live-state refresher")
    e.add_argument("--handoffs", type=int, default=8, help="Max handoff headers (default 8)")
    e.add_argument("--max-lines", type=int, default=320, help="Max pack lines (default 320)")
    e.add_argument(
        "--max-source-chars", type=int, default=6000, help="Per-source char bound (default 6000)"
    )
    e.add_argument("--json", action="store_true")

    s = sub.add_parser("status", help="Show context-pack status")
    s.add_argument("--out-dir", help="Output dir to inspect")
    s.add_argument("--json", action="store_true")

    i = sub.add_parser("ingest-summary", help="Record a sanitized Grok CLI summary")
    g = i.add_mutually_exclusive_group(required=True)
    g.add_argument("--text", help="Summary text")
    g.add_argument("--file", help="Read summary from file (secret paths denied)")
    i.add_argument("--kind", default="SUMMARY", help="Record kind (default SUMMARY)")
    i.add_argument("--session", help="Optional Grok session tag")
    i.add_argument("--out-dir", help="Output dir (default data/agent-handoff/grok-agy-context)")
    i.add_argument("--max-chars", type=int, default=1000, help="Summary char bound")
    i.add_argument("--json", action="store_true")

    r = sub.add_parser("ingest-return", help="Validate and append a structured Grok->AGY return")
    rg = r.add_mutually_exclusive_group(required=True)
    rg.add_argument("--file", help="Read return object from JSON file (secret paths denied)")
    rg.add_argument("--json-text", help="Return object as JSON text")
    r.add_argument("--out-dir", help="Output dir (default data/agent-handoff/grok-agy-context)")
    r.add_argument("--max-chars", type=int, default=65536, help="Return JSON char bound")
    r.add_argument("--json", action="store_true")

    t = sub.add_parser("self-test", help="Offline self-checks (spawns nothing)")
    t.add_argument("--json", action="store_true")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.subcommand == "export-context":
        return cmd_export_context(args)
    if args.subcommand == "status":
        return cmd_status(args)
    if args.subcommand == "ingest-summary":
        return cmd_ingest_summary(args)
    if args.subcommand == "ingest-return":
        return cmd_ingest_return(args)
    if args.subcommand == "self-test":
        return cmd_self_test(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
