"""Stale scope-claim janitor for data/agent-handoff/codex-autonomy.

Reads ``<root>/<task-dir>/scope-claim-*.json`` (one level by default, matching
the brief glob ``codex-autonomy/*/scope-claim-*.json``; ``--recursive`` opts
into deeper scans) and classifies every claim:

  released        claim JSON has released == true           -> skip
  already_closed  a sibling ``<file>.closed`` marker exists  -> skip
  fresh           held but younger than ``--age-days``       -> skip
  owner_alive     held + stale + owner token seen live       -> skip
  unparseable     JSON/field problems                        -> skip
  candidate       held + stale + no live owner evidence      -> stale

"held" maps the brief's "status in_progress/WAITING" onto the real schema:
claim files have no ``status`` field; a claim is held while ``released`` is
not true (false/missing) or an explicit ``status`` says in_progress/WAITING.

Owner liveness evidence (any hit keeps the claim alive):
  * live process command lines (Win32_Process via PowerShell) containing the
    claim's taskId / ownerId / agent / leaseName
  * ``~/.codex/sessions/*.jsonl`` files modified within ``--session-hours``
    containing the same tokens (lines that are this tool's own audit/meta
    report output are stripped first — see AUDIT_CONTEXT_MARKERS)
  * ``--live-tokens-file`` JSON array of extra live tokens (test seam)

Default is --dry-run: nothing is written. ``--apply`` writes a sibling
``<claim>.closed`` JSON marker next to each candidate and never deletes or
rewrites the original claim file.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

HELD_STATUSES = {"in_progress", "waiting"}
OWNER_TOKEN_FIELDS = ("taskId", "ownerId", "agent", "leaseName")
SESSION_TEXT_LIMIT = 32 * 1024 * 1024
SESSION_FILE_LIMIT = 40
PROCESS_SCAN_TIMEOUT = 30

# Lines carrying this janitor's own audit/meta-report output (dry-run tables,
# JSON summaries, .closed markers, VERDICT reports) name claim tokens but are
# not evidence the owner is alive; a live_blob line containing one is audit
# context and must not count as an owner_alive hit.
AUDIT_CONTEXT_MARKERS = (
    "scope_claim_janitor",
    "stale-held-no-live-owner",
    "closedMarkersWritten",
    "closed_markers_written",
    "scope-claim-",
    ".closed",
    '"ageDays":',
    " ageDays=",
    "owner_alive",
    "already_closed",
    "unparseable",
    "VERDICT:",
)


def drop_audit_context_lines(blob):
    """Strip janitor audit/meta-report lines from a liveness blob."""
    return "\n".join(
        line
        for line in blob.splitlines()
        if not any(marker in line for marker in AUDIT_CONTEXT_MARKERS)
    )


def _utcnow():
    return datetime.now(timezone.utc)


def _parse_ts(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        ts = datetime.fromisoformat(text)
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts


def iter_claim_files(root, recursive=False):
    """Yield scope-claim JSON paths; tolerate deep/long-path errors."""
    root = Path(root)
    if not root.is_dir():
        return
    if recursive:
        for dirpath, _dirnames, filenames in os.walk(
            root, onerror=lambda _err: None
        ):
            for name in filenames:
                if name.startswith("scope-claim-") and name.endswith(".json"):
                    yield Path(dirpath) / name
    else:
        try:
            children = sorted(root.iterdir())
        except OSError:
            return
        for child in children:
            if not child.is_dir():
                continue
            try:
                for entry in sorted(child.iterdir()):
                    if entry.name.startswith("scope-claim-") and entry.name.endswith(
                        ".json"
                    ):
                        yield entry
            except OSError:
                continue


def load_claim(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def is_held(claim):
    status = claim.get("status")
    if isinstance(status, str) and status.strip().lower() in HELD_STATUSES:
        return True
    return claim.get("released") is not True


def claim_age_ts(claim, path):
    ts = _parse_ts(claim.get("claimedAtUtc"))
    if ts is not None:
        return ts, "claimedAtUtc"
    try:
        return (
            datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc),
            "mtime-fallback",
        )
    except OSError:
        return None, "unreadable"


def owner_tokens(claim):
    tokens = []
    for field in OWNER_TOKEN_FIELDS:
        value = claim.get(field)
        if isinstance(value, str) and len(value) >= 6:
            tokens.append(value)
    return tokens


def closed_marker_path(claim_path):
    return claim_path.with_name(claim_path.name + ".closed")


def collect_process_blob():
    """One joined blob of live process command lines; empty on failure."""
    cmd = [
        "powershell",
        "-NoProfile",
        "-Command",
        "(Get-CimInstance Win32_Process | Select-Object -ExpandProperty CommandLine) -join \"`n\"",
    ]
    try:
        out = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=PROCESS_SCAN_TIMEOUT,
            errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.stdout or ""


def collect_session_blob(session_dir, hours):
    """Text of recently-written session jsonl files (bounded)."""
    if hours <= 0:
        return ""
    base = Path(session_dir).expanduser()
    if not base.is_dir():
        return ""
    cutoff = _utcnow() - timedelta(hours=hours)
    recent = []
    for dirpath, _dirnames, filenames in os.walk(base, onerror=lambda _e: None):
        for name in filenames:
            if not name.endswith(".jsonl"):
                continue
            path = Path(dirpath) / name
            try:
                st = path.stat()
            except OSError:
                continue
            if datetime.fromtimestamp(st.st_mtime, tz=timezone.utc) >= cutoff:
                recent.append((st.st_mtime, st.st_size, path))
    recent.sort(reverse=True)
    chunks = []
    for _mtime, size, path in recent[:SESSION_FILE_LIMIT]:
        try:
            with path.open("rb") as fh:
                if size > SESSION_TEXT_LIMIT:
                    fh.seek(-SESSION_TEXT_LIMIT, os.SEEK_END)
                chunks.append(fh.read().decode("utf-8", errors="replace"))
        except OSError:
            continue
    return "\n".join(chunks)


def classify_claims(root, age_days, live_blob, live_tokens, now=None, recursive=False):
    now = now or _utcnow()
    cutoff = now - timedelta(days=age_days)
    live_token_set = {t for t in live_tokens if t}
    if live_blob:
        live_blob = drop_audit_context_lines(live_blob)
    buckets = {
        "released": [],
        "already_closed": [],
        "fresh": [],
        "owner_alive": [],
        "unparseable": [],
        "candidate": [],
    }
    for path in iter_claim_files(root, recursive=recursive):
        rel = str(path)
        claim = load_claim(path)
        if claim is None:
            buckets["unparseable"].append({"path": rel, "reason": "json-load-failed"})
            continue
        if closed_marker_path(path).exists():
            buckets["already_closed"].append({"path": rel})
            continue
        if not is_held(claim):
            buckets["released"].append({"path": rel})
            continue
        ts, ts_source = claim_age_ts(claim, path)
        if ts is None:
            buckets["unparseable"].append({"path": rel, "reason": "no-age"})
            continue
        age_days_actual = (now - ts).total_seconds() / 86400.0
        if ts > cutoff:
            buckets["fresh"].append({"path": rel, "ageDays": round(age_days_actual, 2)})
            continue
        tokens = owner_tokens(claim)
        alive_hit = next(
            (t for t in tokens if t in live_token_set or (live_blob and t in live_blob)),
            None,
        )
        entry = {
            "path": rel,
            "taskId": claim.get("taskId"),
            "ownerId": claim.get("ownerId"),
            "agent": claim.get("agent"),
            "ageDays": round(age_days_actual, 2),
            "ageSource": ts_source,
        }
        if alive_hit:
            entry["liveToken"] = alive_hit
            buckets["owner_alive"].append(entry)
        else:
            buckets["candidate"].append(entry)
    return buckets


def write_closed_marker(claim_path, entry, now=None):
    """Create sibling ``<file>.closed`` marker; never modify/remove original."""
    marker = closed_marker_path(claim_path)
    if marker.exists():
        return False
    payload = {
        "closedBy": "scope_claim_janitor.py",
        "closedAtUtc": (now or _utcnow()).isoformat(),
        "reason": "stale-held-no-live-owner",
        "claimFile": claim_path.name,
        "taskId": entry.get("taskId"),
        "ownerId": entry.get("ownerId"),
        "ageDays": entry.get("ageDays"),
    }
    marker.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return True


def build_live_blob(args):
    parts = []
    if not args.no_process_scan:
        parts.append(collect_process_blob())
    if not args.no_session_scan:
        parts.append(
            collect_session_blob(args.session_dir, args.session_hours)
        )
    return "\n".join(p for p in parts if p)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        default="data/agent-handoff/codex-autonomy",
        help="base dir containing per-task claim dirs",
    )
    parser.add_argument("--age-days", type=float, default=3.0)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write <claim>.closed markers (default is dry-run)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report only; this is the default behaviour",
    )
    parser.add_argument("--recursive", action="store_true")
    parser.add_argument("--samples", type=int, default=10)
    parser.add_argument("--json", action="store_true", help="final line = JSON summary")
    parser.add_argument("--no-process-scan", action="store_true")
    parser.add_argument("--no-session-scan", action="store_true")
    parser.add_argument(
        "--session-dir",
        default=str(Path.home() / ".codex" / "sessions"),
    )
    parser.add_argument("--session-hours", type=float, default=24.0)
    parser.add_argument(
        "--live-tokens-file",
        default=None,
        help="JSON array of extra tokens treated as live owners",
    )
    args = parser.parse_args(argv)

    live_tokens = []
    if args.live_tokens_file:
        try:
            live_tokens = json.loads(
                Path(args.live_tokens_file).read_text(encoding="utf-8-sig")
            )
        except (OSError, ValueError):
            live_tokens = []
    live_blob = build_live_blob(args)
    buckets = classify_claims(
        args.root,
        args.age_days,
        live_blob,
        live_tokens,
        recursive=args.recursive,
    )
    candidates = buckets["candidate"]

    applied = 0
    if args.apply:
        for entry in candidates:
            if write_closed_marker(Path(entry["path"]), entry):
                applied += 1

    mode = "apply" if args.apply else "dry-run"
    print(f"mode={mode} root={args.root} ageDays>={args.age_days}")
    for name in ("released", "already_closed", "fresh", "owner_alive", "unparseable"):
        print(f"{name}: {len(buckets[name])}")
    print(f"candidate: {len(candidates)}")
    if args.apply:
        print(f"closed_markers_written: {applied}")
    for entry in candidates[: args.samples]:
        print(
            "sample: {path} taskId={taskId} ageDays={ageDays} src={ageSource}".format(
                **entry
            )
        )
    summary = {
        "mode": mode,
        "root": str(args.root),
        "ageDays": args.age_days,
        "counts": {k: len(v) for k, v in buckets.items()},
        "closedMarkersWritten": applied,
        "samples": candidates[: args.samples],
    }
    if args.json:
        print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
