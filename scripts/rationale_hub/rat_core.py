#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rat_core - shared helpers of the rationale hub (awx.rationale.v1).

Purpose: every backup / commit / edit leaves a structured WHY record (JSON + MD), a git note
(refs/notes/rationale) and, when `gh` is authenticated, a GitHub issue/comment.  Until `gh` is
logged in, issue payloads wait in var/rationale-hub/issues/pending (never lost, never sent).

Safety: records are redacted by SECRET_PATTERNS before they touch disk; the ledger branch is
written with git plumbing + a temporary index (no working tree / real index / hook side effects);
nothing here pushes, force-pushes, rewrites history or runs `git add -A`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

SCHEMA = "awx.rationale.v1"
KST = timezone(timedelta(hours=9))
NOTES_REF = "refs/notes/rationale"
LEDGER_BRANCH = "rationale/ledger"
LABELS = ("rationale", "backup", "agent-trace")
HUB_PORT = int(os.environ.get("RAT_HUB_PORT", "18310"))
DEFAULT_REPO_SLUG = "UnlimitedAbandonWare/AbandonWareAi"

HERE = Path(__file__).resolve().parent


def repo_root() -> Path:
    env = os.environ.get("RAT_ROOT")
    if env:
        return Path(env).resolve()
    return HERE.parent.parent


ROOT = repo_root()
STORE = Path(os.environ.get("RAT_STORE") or (ROOT / "var" / "rationale-hub"))

SECRET_PATTERNS = (
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(?:github_pat_|ghp_|gho_)[A-Za-z0-9_]{20,}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("provider-key", re.compile(r"(?<![A-Za-z0-9_-])(?:sk-|gsk_|pcsk_|AIza)[A-Za-z0-9_-]{20,}")),
    ("supabase-key", re.compile(r"(?<![A-Za-z0-9_-])(?:sb_secret_|sb_publishable_|sbp_)[A-Za-z0-9_-]{10,}")),
    ("private-key", re.compile(r"-----BEGIN ((?:RSA |EC |OPENSSH )?PRIVATE KEY)-----[\s\S]*?(?:-----END \1-----|$)")),
    ("bearer", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{24,}")),
    ("sensitive-assignment", re.compile(
        r"(?i)(?:api[-_]?key|client[-_]?secret|owner[-_]?token|password|authorization|token)[ \t]*[:=][ \t]*['\"]?"
        r"(?!\$\{|dummy\b|test\b|changeme\b)[A-Za-z0-9_./+=:-]{24,}")),
)


# ---------------------------------------------------------------- time / ids
def now_kst() -> datetime:
    return datetime.now(KST)


def iso(dt: datetime | None = None) -> str:
    return (dt or now_kst()).isoformat(timespec="seconds")


def new_id(prefix: str = "RAT") -> str:
    return f"{prefix}-{now_kst().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"


def sha12_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:12]


def sha12_file(p: Path) -> str | None:
    try:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()[:12]
    except OSError:
        return None


# ---------------------------------------------------------------- redaction
def redact(text: str) -> tuple[str, list[str]]:
    """Return (clean_text, kinds_found). Values are never kept, only `[REDACTED:<kind>]`."""
    kinds: list[str] = []
    out = text or ""
    for kind, rx in SECRET_PATTERNS:
        if rx.search(out):
            kinds.append(kind)
            out = rx.sub(f"[REDACTED:{kind}]", out)
    return out, kinds


def redact_obj(obj):
    flags: list[str] = []

    def walk(v):
        if isinstance(v, str):
            c, k = redact(v)
            flags.extend(k)
            return c
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, tuple):
            return tuple(walk(x) for x in v)
        if isinstance(v, dict):
            return {walk(k): walk(x) for k, x in v.items()}
        return v

    return walk(obj), sorted(set(flags))


def scan_clean(text: str) -> bool:
    return not any(rx.search(text) for _, rx in SECRET_PATTERNS)


# ---------------------------------------------------------------- store
def store_dirs() -> dict[str, Path]:
    d = {n: STORE / n for n in ("records", "md", "issues/pending", "issues/sent", "hourly", "state", "logs")}
    for p in d.values():
        p.mkdir(parents=True, exist_ok=True)
    return d


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def append_jsonl(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n")


def read_jsonl(path: Path, limit: int | None = None) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            rows.append(json.loads(ln))
        except ValueError:
            continue
    return rows[-limit:] if limit else rows


def agent_identity() -> tuple[str, str]:
    agent = (os.environ.get("RAT_AGENT") or os.environ.get("AWX_AGENT_HOST") or os.environ.get("AGENT_NAME") or "").strip()
    session = (os.environ.get("RAT_SESSION") or os.environ.get("DEVIN_SESSION_ID") or os.environ.get("CODEX_THREAD_ID")
               or os.environ.get("AWX_SESSION_ID") or "").strip()
    return (agent or "unknown", session or "")


def render_md(rec: dict) -> str:
    L = [f"# {rec['id']} - {rec['kind']}", ""]
    L.append(f"- 시각(KST): {rec['ts']}")
    L.append(f"- 에이전트/세션: {rec.get('agent') or 'unknown'} / {rec.get('session') or '-'}")
    if rec.get("brief"):
        L.append(f"- 지시서: {rec['brief']}")
    if rec.get("commit"):
        L.append(f"- 커밋: {rec['commit']}")
    if rec.get("backup_path"):
        L.append(f"- 백업본: `{rec['backup_path']}` (sha12 {rec.get('sha_backup') or '-'})")
    if rec.get("files"):
        L.append("- 대상 파일: " + ", ".join(f"`{f}`" for f in rec["files"][:20]))
    L.append(f"- 이유 출처: {rec.get('why_source')}{' (추정)' if rec.get('inferred') else ''}")
    L += ["", "## WHY (왜 이렇게 했나)", rec.get("why") or "_(이유 미기록)_", ""]
    if rec.get("what"):
        L += ["## WHAT", rec["what"], ""]
    if rec.get("redacted"):
        L.append(f"> secret redaction applied: {', '.join(rec['redacted'])}")
    return "\n".join(L) + "\n"


def write_record(kind: str, why: str, *, what: str = "", files=None, backup_path: str = "", sha_before: str | None = None,
                 sha_after: str | None = None, sha_backup: str | None = None, agent: str = "", session: str = "",
                 brief: str = "", commit: str = "", inferred: bool = False, why_source: str = "explicit",
                 rec_id: str = "", extra: dict | None = None, ts: str = "") -> dict:
    """Persist a record; a fixed ID permits only an inferred-to-confirmed promotion."""
    d = store_dirs()
    ag, se = agent_identity()
    rec = {
        "schema": SCHEMA, "id": rec_id or new_id(), "ts": ts or iso(), "kind": kind,
        "why": (why or "").strip(), "what": (what or "").strip(), "files": list(files or []),
        "backup_path": backup_path, "sha_before": sha_before, "sha_after": sha_after, "sha_backup": sha_backup,
        "agent": agent or ag, "session": session or se, "brief": brief, "commit": commit,
        "inferred": bool(inferred), "why_source": why_source if (why or "").strip() else "none",
        "host": os.environ.get("COMPUTERNAME", ""), "synced": False,
    }
    if extra:
        rec["extra"] = extra
    rec, flags = redact_obj(rec)
    rec["redacted"] = flags
    jp = d["records"] / f"{rec['id']}.json"
    if jp.exists() and rec_id:
        previous = json.loads(jp.read_text(encoding="utf-8"))
        if not (previous.get("inferred") and not rec["inferred"] and rec["why"] and rec["why_source"] != "none"):
            return previous
        # Confirmation adds evidence to the same historical event, then queues it for re-sync.
        rec = {**previous, **{k: v for k, v in rec.items() if v is not None and v != "" and v != []}}
        rec.update(ts=previous["ts"], kind=previous["kind"])
        rec.pop("ledger_commit", None)
        rec, inherited_flags = redact_obj(rec)
        rec["redacted"] = sorted(set(previous.get("redacted", []) + flags + inherited_flags))
    atomic_write(jp, json.dumps(rec, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    atomic_write(d["md"] / f"{rec['id']}.md", render_md(rec))
    append_jsonl(STORE / "ledger.jsonl", {k: rec[k] for k in ("id", "ts", "kind", "agent", "why_source", "inferred", "commit", "backup_path")})
    return rec


@lru_cache(maxsize=2048)
def _read_record_cached(path: Path, mtime_ns: int, size: int, ctime_ns: int, inode: int) -> dict:
    """Cache parsing by file identity; callers receive copies so sync cannot mutate the cache."""
    return json.loads(path.read_text(encoding="utf-8"))


def load_records(limit: int | None = None, kind: str | None = None) -> list[dict]:
    """Load current records, reusing parsed JSON only while its stat signature is unchanged."""
    d = STORE / "records"
    if not d.exists():
        return []
    files = sorted(d.glob("RAT-*.json"))
    recs = []
    for f in files:
        try:
            st = f.stat()
            r = deepcopy(_read_record_cached(f.resolve(), st.st_mtime_ns, st.st_size, st.st_ctime_ns, st.st_ino))
        except (OSError, ValueError):
            continue
        if kind and r.get("kind") != kind:
            continue
        recs.append(r)
    recs.sort(key=lambda r: r.get("ts", ""))
    return recs[-limit:] if limit else recs


# ---------------------------------------------------------------- git helpers
def find_git() -> str:
    for c in (os.environ.get("RAT_GIT"), r"F:\git\cmd\git.exe", "git"):
        if c:
            return c
    return "git"


def git(*args, cwd: Path | None = None, env: dict | None = None, inp: bytes | None = None, check: bool = False, timeout: int = 60):
    e = os.environ.copy()
    e["GIT_OPTIONAL_LOCKS"] = "0"
    if env:
        e.update(env)
    r = subprocess.run([find_git(), *args], cwd=str(cwd or ROOT), capture_output=True, env=e, input=inp, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args[:3])} rc={r.returncode}: {r.stderr.decode('utf-8', 'replace')[:200]}")
    return r


def git_out(*args, **kw) -> str:
    return git(*args, **kw).stdout.decode("utf-8", "replace").strip()


WHY_RX = re.compile(r"(?im)^(?:이유|why|rationale)\s*[:：]\s*(.+)$")
TRAILER_RX = re.compile(r"(?im)^(Why|Backup|Agent|Session|Brief|Rationale-Id)\s*:\s*(.+)$")


def parse_commit_message(msg: str) -> dict:
    out: dict = {"why": None, "trailers": {}}
    for m in TRAILER_RX.finditer(msg):
        out["trailers"][m.group(1).title()] = m.group(2).strip()
    m = WHY_RX.search(msg)
    if out["trailers"].get("Why"):
        out["why"] = out["trailers"]["Why"]
    elif m:
        out["why"] = m.group(1).strip()
    return out


def compose_message(subject: str, why: str, *, agent: str = "", session: str = "", brief: str = "", backup: str = "",
                    verify: str = "", constraint: str = "", rec_id: str = "") -> str:
    ag, se = agent_identity()
    body = [subject.strip(), "", f"이유: {why.strip()}"]
    if verify:
        body.append(f"검증: {verify.strip()}")
    if constraint:
        body.append(f"제약: {constraint.strip()}")
    body += ["", f"Why: {why.strip()}"]
    if backup:
        body.append(f"Backup: {backup}")
    body.append(f"Agent: {agent or ag}")
    if session or se:
        body.append(f"Session: {session or se}")
    if brief:
        body.append(f"Brief: {brief}")
    if rec_id:
        body.append(f"Rationale-Id: {rec_id}")
    text, _ = redact("\n".join(body) + "\n")
    return text


def commit_files(sha: str) -> list[str]:
    out = git("diff-tree", "--no-commit-id", "--name-only", "-z", "-r", "--root", sha).stdout.decode("utf-8", "replace")
    return [x for x in out.split("\0") if x][:200]


def add_note(sha: str, payload: dict) -> bool:
    text, _ = redact_obj(payload)
    txt = json.dumps(text, ensure_ascii=False, sort_keys=True)
    ident = {"GIT_AUTHOR_NAME": "rationale-hub", "GIT_AUTHOR_EMAIL": "rationale-hub@localhost",
             "GIT_COMMITTER_NAME": "rationale-hub", "GIT_COMMITTER_EMAIL": "rationale-hub@localhost"}
    r = git("notes", "--ref", NOTES_REF, "add", "-f", "-m", txt, sha, env=ident)
    return r.returncode == 0


def has_note(sha: str) -> bool:
    return git("notes", "--ref", NOTES_REF, "show", sha).returncode == 0


def record_commit(sha: str = "HEAD", *, infer: bool = False) -> dict | None:
    """Create the record + note for a commit.  infer=True marks reasons derived from the subject (backfill)."""
    full = git_out("rev-parse", sha)
    if not full:
        return None
    msg = git_out("log", "-1", "--format=%B", full)
    subj = git_out("log", "-1", "--format=%s", full)
    ts = git_out("log", "-1", "--format=%cI", full)
    author = git_out("log", "-1", "--format=%an", full)
    parsed = parse_commit_message(msg)
    why, src, inferred = parsed["why"], "commit-message", False
    if not why:
        if infer:
            why, src, inferred = f"(추정) {subj}", "commit-subject", True
        else:
            why, src = "", "none"
    tr = parsed["trailers"]
    files = commit_files(full)
    rec = write_record(
        "commit", why or "", what=subj, files=files, commit=full[:12], agent=tr.get("Agent", "") or "",
        session=tr.get("Session", ""), brief=tr.get("Brief", ""), backup_path=tr.get("Backup", ""),
        inferred=inferred, why_source=src, rec_id=f"RAT-C{full[:12]}", ts=ts or "",
        extra={"author": author, "files_total": len(files), "reason_missing": not bool(parsed["why"])},
    )
    add_note(full, {"schema": SCHEMA, "id": rec["id"], "why": rec["why"], "inferred": rec["inferred"],
                    "agent": rec["agent"], "backup": rec["backup_path"], "brief": rec["brief"]})
    return rec


# ---------------------------------------------------------------- backups
BAK_RX = re.compile(r"^(?P<orig>.+?)[._](?:bak|BAK)(?P<tag>[-_.].*)?$|^(?P<orig2>.+?)\.(?P<tag2>[0-9a-z-]+)\.bak$")
BAK_ANY = re.compile(r"(?i)\.bak|\.orig$|\.bak_")


def parse_backup_name(name: str) -> dict:
    m = re.match(r"^(?P<orig>.+?)\.(?:bak|BAK)(?P<tag>[-_.].*)?$", name) or re.match(r"^(?P<orig>.+?)\.bak_(?P<tag>.+)$", name)
    if m:
        return {"orig": m.group("orig"), "tag": (m.group("tag") or "").lstrip("-_.")}
    m = re.match(r"^(?P<orig>.+?)\.(?P<tag>[0-9][0-9a-z-]*)\.bak$", name)
    if m:
        return {"orig": m.group("orig"), "tag": m.group("tag")}
    m = re.match(r"^(?P<orig>.+?)\.(?:pre|stale|broken|final|staged)[-_.](?P<tag>.+)$", name)
    if m:
        return {"orig": m.group("orig"), "tag": name.split(".")[-1]}
    return {"orig": name, "tag": ""}


def tag_words(tag: str) -> list[str]:
    parts = re.split(r"[-_.]", tag)
    return [p for p in parts if p and not re.fullmatch(r"\d{4,8}|\d{4}", p) and len(p) >= 3]


def load_config_notes(config_paths: list[Path]) -> dict[str, str]:
    notes: dict[str, str] = {}
    for p in config_paths:
        try:
            j = json.loads(p.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        for k, v in j.items():
            if k.startswith("_note") and isinstance(v, str):
                notes[k] = v
    return notes


def infer_why_for_backup(name: str, notes: dict[str, str]) -> tuple[str, str]:
    """(why, source) from config `_note_*` text that mentions the backup tag; else the filename tag alone."""
    info = parse_backup_name(name)
    words = tag_words(info["tag"])
    best = ("", "none")
    for w in words:
        wl = w.lower()
        for k, v in notes.items():
            if wl in k.lower() or wl in v.lower():
                return (v.strip()[:600], "config-note:" + k)
    if info["tag"]:
        best = (f"백업 태그 '{info['tag']}' (원본 {info['orig']}) - 상세 이유 미기록, 태그로만 추정", "filename-tag")
    return best


def index_backups(dirs: list[Path], notes: dict[str, str], *, max_files: int = 5000, depth: int = 1) -> dict:
    """Walk `dirs` (non-recursive by default) and create a record for every backup that has none yet."""
    d = store_dirs()
    idx_path = STORE / "backups_index.json"
    idx = json.loads(idx_path.read_text(encoding="utf-8")) if idx_path.exists() else {}
    created = skipped = 0
    seen = 0
    for base in dirs:
        if not base.exists():
            continue
        it = base.rglob("*") if depth > 1 else base.iterdir()
        for p in it:
            if seen >= max_files:
                break
            try:
                if not p.is_file() or not BAK_ANY.search(p.name):
                    continue
            except OSError:
                continue
            seen += 1
            key = str(p).lower()
            if key in idx:
                skipped += 1
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            why, src = infer_why_for_backup(p.name, notes)
            info = parse_backup_name(p.name)
            ts = datetime.fromtimestamp(st.st_mtime, KST).isoformat(timespec="seconds")
            rec = write_record(
                "backup", why, what=f"backup of {info['orig']} (tag {info['tag'] or '-'})", files=[str(p.parent / info["orig"])],
                backup_path=str(p), sha_backup=sha12_file(p) if st.st_size < 20_000_000 else None,
                inferred=True, why_source=src, ts=ts, agent="unknown",
                rec_id="RAT-B" + hashlib.sha256(key.encode()).hexdigest()[:12],
                extra={"size": st.st_size, "orig": info["orig"], "tag": info["tag"]},
            )
            idx[key] = {"id": rec["id"], "why_source": src, "size": st.st_size}
            created += 1
    atomic_write(idx_path, json.dumps(idx, ensure_ascii=False, indent=0))
    total = len(idx)
    explicit = sum(1 for v in idx.values() if v["why_source"].startswith("config-note"))
    tag_only = sum(1 for v in idx.values() if v["why_source"] == "filename-tag")
    none = sum(1 for v in idx.values() if v["why_source"] == "none")
    return {"created": created, "skipped": skipped, "total_indexed": total, "why_config_note": explicit,
            "why_tag_only": tag_only, "why_none": none}


MAX_BAK_PER_FILE = int(os.environ.get("RAT_MAX_BAK_PER_FILE", "2"))
# [WHY 2026-11-11] 동일 내용 백업의 무제한 누적 방지: 같은 sha12를 가진 기존 bak이
# 이 나이보다 오래됐으면 새 파일을 만들지 않고 재사용한다. 수 초 내 연속 백업(편집
# 버스트)은 never-overwrite 계약 보존을 위해 재사용 후보에서 제외한다.
BAK_DEDUP_MIN_AGE_S = float(os.environ.get("RAT_BAK_DEDUP_MIN_AGE_S", "30"))
BAK_DEDUP_SCAN_LIMIT = 16


def _mtime_ns(p: Path) -> int:
    try:
        return p.stat().st_mtime_ns
    except OSError:
        return 0


def _bak_family(path: Path) -> list[Path]:
    """`<name>.bak*` backups of `path`, newest first by (mtime_ns, name)."""
    fam = [p for p in path.parent.glob(path.name + ".bak*") if p.is_file()]
    fam.sort(key=lambda p: (_mtime_ns(p), p.name), reverse=True)
    return fam


def make_backup(path: Path, why: str, *, tag: str = "", agent: str = "", session: str = "", brief: str = "") -> dict:
    """Copy `path` -> `<path>.bak-<tag>-<ts>` (never overwrites) and write the WHY record.

    Identical content is not re-duplicated: an existing `<name>.bak*` older than
    BAK_DEDUP_MIN_AGE_S holding the same bytes is reused (record extra.reused=True,
    backup_path points at that file). At most MAX_BAK_PER_FILE backups are kept per
    file; the oldest beyond the cap are pruned after each new backup.
    """
    if not path.is_file():
        raise FileNotFoundError(str(path))
    data = path.read_bytes()
    sha = sha12_bytes(data)
    now = time.time()
    for p in _bak_family(path)[:BAK_DEDUP_SCAN_LIMIT]:
        try:
            st = p.stat()
        except OSError:
            continue
        if st.st_size != len(data) or now - st.st_mtime < BAK_DEDUP_MIN_AGE_S:
            continue
        if sha12_file(p) == sha:
            return write_record("backup", why, what=f"pre-edit backup of {path.name} (reused identical)",
                                files=[str(path)], backup_path=str(p), sha_before=sha, sha_backup=sha,
                                agent=agent, session=session, brief=brief,
                                why_source="explicit" if why.strip() else "none",
                                extra={"reused": True, "reused_path": str(p)})
    ts = now_kst().strftime("%Y%m%d-%H%M%S")
    bak = path.with_name(f"{path.name}.bak-{tag + '-' if tag else ''}{ts}")
    n = 1
    while bak.exists():
        bak = path.with_name(f"{path.name}.bak-{tag + '-' if tag else ''}{ts}-{n}")
        n += 1
    bak.write_bytes(data)
    pruned = 0
    for old in _bak_family(path)[MAX_BAK_PER_FILE:]:
        try:
            old.unlink()
            pruned += 1
        except OSError:
            pass
    rec = write_record("backup", why, what=f"pre-edit backup of {path.name}", files=[str(path)], backup_path=str(bak),
                       sha_before=sha, sha_backup=sha, agent=agent, session=session, brief=brief,
                       why_source="explicit" if why.strip() else "none",
                       extra={"pruned_baks": pruned} if pruned else None)
    idx_path = STORE / "backups_index.json"
    idx = json.loads(idx_path.read_text(encoding="utf-8")) if idx_path.exists() else {}
    idx[str(bak).lower()] = {"id": rec["id"], "why_source": rec["why_source"], "size": len(data)}
    atomic_write(idx_path, json.dumps(idx, ensure_ascii=False, indent=0))
    return rec


# ---------------------------------------------------------------- ledger branch (plumbing only)
def ledger_sync(max_records: int = 2000) -> dict:
    """Commit unsynced records to refs/heads/rationale/ledger using a temp index. Local only, no push."""
    recs = [r for r in load_records() if not r.get("synced")]
    if not recs:
        return {"synced": 0, "branch": LEDGER_BRANCH, "commit": None}
    recs = recs[:max_records]
    for r in recs:
        blob = json.dumps(r, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        if not scan_clean(blob) or not scan_clean(render_md(r)):
            return {"synced": 0, "error": "secret_guard_block", "record": r["id"]}
    ref = f"refs/heads/{LEDGER_BRANCH}"
    tmp_index = STORE.resolve() / "state" / f"ledger-index-{os.getpid()}-{uuid.uuid4().hex}"
    tmp_index.parent.mkdir(parents=True, exist_ok=True)
    env = {"GIT_INDEX_FILE": str(tmp_index)}
    try:
        for attempt in range(2):
            # A failed CAS must rebuild from the winner's tree, retaining its records.
            parent = git_out("rev-parse", "--verify", "-q", ref)
            tmp_index.unlink(missing_ok=True)
            git("read-tree", parent or "--empty", env=env, check=True)
            for r in recs:
                ym = r["ts"][:7]
                for sub, content, ext in (("records", json.dumps(r, ensure_ascii=False, indent=2, sort_keys=True) + "\n", "json"),
                                          ("md", render_md(r), "md")):
                    h = git("hash-object", "-w", "--stdin", inp=content.encode("utf-8"), check=True).stdout.decode().strip()
                    git("update-index", "--add", "--cacheinfo", f"100644,{h},{sub}/{ym}/{r['id']}.{ext}", env=env, check=True)
            tree = git_out("write-tree", env=env)
            ag = ",".join(sorted({r.get("agent") or "unknown" for r in recs}))
            msg = (f"rationale: {len(recs)} record(s) [{ag}]\n\n이유: 백업/커밋/수정 이유를 별도 원장 브랜치에 보존 (로컬 전용, push 없음)\n"
                   f"Why: preserve WHY records of backups/commits/edits\nAgent: rationale-hub\nRationale-Id: ledger-{now_kst().strftime('%Y%m%d-%H%M')}\n")
            cenv = {"GIT_AUTHOR_NAME": "rationale-hub", "GIT_AUTHOR_EMAIL": "rationale-hub@localhost",
                    "GIT_COMMITTER_NAME": "rationale-hub", "GIT_COMMITTER_EMAIL": "rationale-hub@localhost"}
            args = ["commit-tree", tree, "-m", msg] + (["-p", parent] if parent else [])
            commit = git_out(*args, env=cenv)
            upd = git("update-ref", ref, commit, parent or ("0" * 40))
            if not upd.returncode:
                break
        else:
            return {"synced": 0, "error": "ref_race", "detail": upd.stderr.decode("utf-8", "replace")[:160]}
        for r in recs:
            r["synced"] = True
            r["ledger_commit"] = commit[:12]
            atomic_write(STORE / "records" / f"{r['id']}.json", json.dumps(r, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        return {"synced": len(recs), "branch": LEDGER_BRANCH, "commit": commit[:12]}
    finally:
        try:
            tmp_index.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- issues (queue -> gh)
def gh_authenticated() -> tuple[bool, str]:
    try:
        r = subprocess.run(["gh", "auth", "status"], capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"gh_unavailable:{type(e).__name__}"
    return (r.returncode == 0, "ok" if r.returncode == 0 else "gh_not_logged_in")


def enqueue_issue(title: str, body: str, labels=LABELS, *, kind: str = "issue", key: str = "", record: str = "") -> dict:
    d = store_dirs()
    iid = new_id("ISS")
    body, f1 = redact(body)
    title, f2 = redact(title)
    item = {"schema": SCHEMA, "id": iid, "kind": kind, "key": key, "title": title[:200], "body": body, "labels": list(labels),
            "record": record, "created": iso(), "redacted": sorted(set(f1 + f2)), "repo": DEFAULT_REPO_SLUG}
    item, metadata_flags = redact_obj(item)
    item["redacted"] = sorted(set(f1 + f2 + metadata_flags))
    atomic_write(d["issues/pending"] / f"{iid}.json", json.dumps(item, ensure_ascii=False, indent=2) + "\n")
    return item


def issue_counts() -> dict:
    d = store_dirs()
    return {"pending": len(list(d["issues/pending"].glob("*.json"))), "sent": len(list(d["issues/sent"].glob("*.json")))}


def flush_issues(limit: int = 20) -> dict:
    ok, why = gh_authenticated()
    c = issue_counts()
    if not ok:
        return {"flushed": 0, "reason": why, **c}
    d = store_dirs()
    idx_p = STORE / "issues" / "index.json"
    idx = json.loads(idx_p.read_text(encoding="utf-8")) if idx_p.exists() else {}
    sent = 0
    results = []
    for f in sorted(d["issues/pending"].glob("*.json"))[:limit]:
        it = json.loads(f.read_text(encoding="utf-8"))
        repo = it.get("repo") or DEFAULT_REPO_SLUG
        for lb in it["labels"]:
            subprocess.run(["gh", "label", "create", lb, "-R", repo, "--force"], capture_output=True, timeout=30)
        bodyf = STORE / "state" / f"{it['id']}.body.md"
        atomic_write(bodyf, it["body"])
        if it["kind"] == "comment" and it.get("key") in idx:
            r = subprocess.run(["gh", "issue", "comment", str(idx[it["key"]]["number"]), "-R", repo, "--body-file", str(bodyf)],
                               capture_output=True, timeout=60)
        else:
            cmd = ["gh", "issue", "create", "-R", repo, "--title", it["title"], "--body-file", str(bodyf)]
            for lb in it["labels"]:
                cmd += ["--label", lb]
            r = subprocess.run(cmd, capture_output=True, timeout=60)
        out = r.stdout.decode("utf-8", "replace").strip()
        if r.returncode == 0:
            m = re.search(r"/issues/(\d+)", out)
            if it["kind"] != "comment" and it.get("key") and m:
                idx[it["key"]] = {"number": int(m.group(1)), "url": out}
            it["url"] = out
            it["sent"] = iso()
            atomic_write(d["issues/sent"] / f.name, json.dumps(it, ensure_ascii=False, indent=2) + "\n")
            f.unlink()
            sent += 1
            results.append(out)
        else:
            results.append("ERR " + r.stderr.decode("utf-8", "replace")[:160])
        bodyf.unlink(missing_ok=True)
    atomic_write(idx_p, json.dumps(idx, ensure_ascii=False, indent=2))
    return {"flushed": sent, "results": results, **issue_counts()}
