"""Build a read-only GPT Pro evidence digest from saved, allowlisted artifacts."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import stat
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __package__:
    from . import log_redact
else:
    import log_redact


KST = timezone(timedelta(hours=9))
JOURNALS = "data/agent-handoff/codex-autonomy"
LEASES = "var/agent-scope-leases"
POINTER = "var/debug/chat-session-traces/export/latest.json"
PRIVATE = re.compile(
    r"\b(?:user|assistant|system|developer|raw|private)[ _-]+"
    r"(?:prompt|query|message|response|text|input|output)s?\b|"
    r"\b(?:prompt|query|messages|transcript|chat[ _-]?history|role)[\"']?\s*[:=]", re.I)
PRIVATE_FILE = re.compile(
    r"(?:^|[._-])(?:prompts?|conversations?|transcripts?|messages?|rollouts?|chat-history)"
    r"(?:$|[._-])", re.I)
FAILURE = re.compile(
    r"\b(?:[\w.]*Exception|ERROR|FATAL|FAILED|FAILURE|TIMEOUT|TIMED OUT|"
    r"DENIED|BLOCKED|RATE_LIMIT(?:ED)?|HTTP\s+[45]\d\d)\b", re.I)
LIVE_URL = re.compile(r"https?://(?:localhost|127\.0\.0\.1|\[::1\]):18180/chat/?", re.I)
PASS = {"pass", "passed", "ok", "success", "verified", "verified_live"}
FAIL = {"fail", "failed", "error", "hold", "blocked", "partial", "not_run", "skipped"}
FLEET_COUNTS = set(("total requested registered ready submitting pending dispatching "
                    "running terminal done failed accepted failedVerdict repaired "
                    "unrepairedFailures satisfied skipped released blocked4xx solFallbackTotal "
                    "solFallbackPassed solFallbackFailed solFallbackActive").split())
MAX_DOCUMENT = 4 * 1024 * 1024
LOG_TAIL = 256 * 1024
LOG_FILES = 12


def _allowed(part):
    name = part.casefold().rstrip(" .")
    return (name not in {".secrets", "auth.json", "providers.json"}
            and not name.startswith((".env", "credentials"))
            and not name.endswith((".pem", ".key"))
            and ":" not in name and not PRIVATE_FILE.search(name))


def _stat(path):
    try:
        for item in (*reversed(path.parents), path):
            if item.name and not _allowed(item.name):
                return None
            info = item.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
                return None
        if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            return None
        return info
    except OSError:
        return None


_BUILD_PRUNE = frozenset({
    "classes", "generated", "tmp", "kotlin", "resources", "libs", "reports", "caches",
})


def _child_stat(path):
    if not _allowed(path.name):
        return None
    try:
        info = path.lstat()
    except OSError:
        return None
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
        return None
    if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
        return None
    return info


def _files(root, folder, pattern, depth=None):
    base = root / folder
    info = _stat(base)
    if info is None or not stat.S_ISDIR(info.st_mode):
        return
    prune_build = folder == "build"
    for directory, dirs, files in os.walk(base, followlinks=False):
        directory = Path(directory)
        level = len(directory.relative_to(base).parts)
        dirs[:] = sorted(
            name for name in dirs
            if (depth is None or level < depth)
            and not (prune_build and name in _BUILD_PRUNE)
            and _child_stat(directory / name) is not None
        )
        for name in sorted(files):
            if fnmatch.fnmatchcase(name, pattern):
                path = directory / name
                info = _child_stat(path)
                if info is not None and stat.S_ISREG(info.st_mode):
                    yield path, info


def _read(path, tail=False, info=None):
    info = _stat(path) if info is None else info
    if info is None or not stat.S_ISREG(info.st_mode):
        return ""
    try:
        with path.open("rb") as stream:
            if tail and info.st_size > LOG_TAIL:
                stream.seek(info.st_size - LOG_TAIL)
                stream.readline(LOG_TAIL)
            raw = stream.read(LOG_TAIL if tail else MAX_DOCUMENT + 1)
        return raw.decode("utf-8-sig") if len(raw) <= MAX_DOCUMENT else ""
    except (OSError, UnicodeError):
        return ""


def _object(raw):
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _time(value, default_zone=timezone.utc):
    if not isinstance(value, str) or not value:
        return None
    try:
        stamp = datetime.fromisoformat(value.removesuffix("Z") + ("+00:00" if value.endswith("Z") else ""))
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=default_zone)
    except ValueError:
        return None


class _Sanitizer:
    def __init__(self, scan):
        self.scan = scan
        self.dropped = 0

    def line(self, source, value):
        if type(value) not in (str, int, bool):
            return None
        raw = str(value).strip()
        if not raw or len(raw.splitlines()) != 1 or PRIVATE.search(raw):
            return None
        clean, _ = log_redact.redact_text(raw)
        if self.scan(source, clean):
            self.dropped += 1
            return None
        return clean[:240]

    def fields(self, source, document, keys):
        return {key: clean for key in keys
                if (clean := self.line(source, document.get(key))) is not None}

    def excerpt(self, source, value):
        values = value if isinstance(value, list) else [value]
        lines = [line for item in values if isinstance(item, str) for line in item.splitlines()]
        if any(PRIVATE.search(line) for line in lines):
            return []
        return [clean for line in lines[:12] if (clean := self.line(source, line))]


def _statuses(doc):
    return {value.casefold() for key in ("status", "verdict", "overallStatus")
            if isinstance((value := doc.get(key)), str)}


def _live(doc):
    if (_statuses(doc) & FAIL or doc.get("ok") is False
            or type(doc.get("exitCode")) is int and doc["exitCode"] != 0):
        return False
    checks = doc.get("checks") or doc.get("results")
    rows = [doc] + (checks if isinstance(checks, list) else [])
    for row in rows:
        if not isinstance(row, dict) or _statuses(row) & FAIL or row.get("ok") is False:
            continue
        passed = bool(_statuses(row) & PASS) or row.get("ok") is True or row.get("pass") is True
        status = row.get("httpStatus", row.get("statusCode"))
        if type(status) is int:
            passed = 200 <= status < 300
        if passed and any(LIVE_URL.fullmatch(str(row.get(key, "")))
                          for key in ("url", "endpoint", "target", "chatUrl")):
            return True
        if passed and row.get("port", doc.get("port")) in (18180, "18180") and row.get("path") == "/chat":
            return True
    return False


def _trace_pointer(root, clean):
    doc = _object(_read(root / POINTER))
    metadata = clean.fields(POINTER, doc, ("schema", "exportedAtUtc"))
    qform = doc.get("queryForm")
    if isinstance(qform, str) and re.fullmatch(r"[a-z0-9-]{1,32}", qform):
        metadata.update(clean.fields(POINTER, doc, ("queryForm",)))
    digest = doc.get("queryHash")
    if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{12}", digest):
        metadata.update(clean.fields(POINTER, doc, ("queryHash",)))
        export_id = hashlib.sha256(digest.encode("ascii")).hexdigest()[:16]
        metadata["exportDir"] = f"var/debug/chat-session-traces/export/export-{export_id}"
    count = doc.get("recordCount")
    if type(count) is int and count >= 0:
        metadata["recordCount"] = count
    return metadata


def _log_signature(line):
    if line.lstrip().startswith(("{", "[")):
        doc = _object(line)
        kind = doc.get("kind")
        if isinstance(kind, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{2,60}", kind.strip()):
            return kind.strip()
        line = " ".join(str(doc.get(key, "")) for key in
                        ("level", "severity", "status", "kind", "errorType", "exceptionClass"))
        status = doc.get("httpStatus", doc.get("statusCode"))
        if type(status) is int:
            line += f" HTTP {status}"
    match = FAILURE.search(line)
    return match.group().upper() if match else ""


def _logs(root, clean):
    choices = [(path, info) for path, info in _files(root, "logs", "*")
               if path.suffix.casefold() in {".log", ".txt", ".out", ".err", ".jsonl", ".ndjson"}
               and not path.name.casefold().startswith("trace.")]
    total, signatures = 0, Counter()
    recent = sorted(choices, key=lambda item: (-item[1].st_mtime_ns, item[0].as_posix()))
    for path, info in recent[:LOG_FILES]:
        source = path.relative_to(root).as_posix()
        for line in _read(path, tail=True, info=info).splitlines():
            is_json = line.lstrip().startswith(("{", "["))
            if not is_json and PRIVATE.search(line):
                continue
            signature = clean.line(source, _log_signature(line))
            if signature:
                total += 1
                signatures[signature] += 1
    return {"filesSampled": min(len(choices), LOG_FILES), "matchingLines": total,
            "signatures": dict(sorted(signatures.items(), key=lambda row: (-row[1], row[0]))[:20])}


def _current(root, clean):
    result = {"launchers": [], "verifyReceipts": [], "tracePointer": _trace_pointer(root, clean),
              "logs": _logs(root, clean)}
    for label, folder, pattern, depth in (
        ("launchers", "var/rag-launcher", "result.json", 1),
        ("verifyReceipts", "var/debug", "dev-*-verify.json", 0),
    ):
        for path, info in _files(root, folder, pattern, depth):
            if label == "launchers" and path.parent == root / folder:
                continue
            source = path.relative_to(root).as_posix()
            doc = _object(_read(path, info=info))
            row = {"source": clean.line(source, source), "status": "recorded" if doc else "unavailable"}
            row.update(clean.fields(source, doc, ("status", "stage", "verdict", "overallStatus", "exitCode")))
            if label == "launchers":
                row["firstErrorExcerpt"] = clean.excerpt(source, doc.get("firstErrorExcerpt"))
            else:
                row["checks"] = dict(sorted(Counter(
                    clean.line(source, check.get("status")) or "unknown"
                    for check in (doc.get("checks") or doc.get("results") or [])
                    if isinstance(check, dict)).items())) if isinstance(
                        doc.get("checks") or doc.get("results"), (list, tuple)) else {}
                row["live"] = _live(doc)
            result[label].append(row)
    return result


def _junit(root, clean):
    history, units = defaultdict(lambda: defaultdict(set)), []
    for path, info in _files(root, "build", "TEST-*.xml"):
        if "test-results" not in path.relative_to(root).parts[:-1]:
            continue
        source = path.relative_to(root).as_posix()
        raw = _read(path, info=info)
        if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", raw, re.I):
            continue
        try:
            tree = ET.fromstring(raw)
        except ET.ParseError:
            continue
        executed = 0
        for suite in tree.iter("testsuite"):
            when = _time(suite.get("timestamp")) or datetime.fromtimestamp(info.st_mtime, timezone.utc)
            for case in suite.findall("testcase"):
                if case.find("skipped") is not None:
                    continue
                executed += 1
                name = (case.get("classname") or suite.get("name") or path.stem) + "." + case.get("name", "?")
                red = case.find("failure") is not None or case.find("error") is not None
                history[name][when].add(red)
        if executed and (safe_source := clean.line(source, source)):
            units.append(safe_source)
    issues = {"redToGreen": [], "unrecoveredRed": []}
    for name, runs in sorted(history.items()):
        if any(True in states for states in runs.values()):
            if label := clean.line("junit-test-name.txt", name):
                key = "unrecoveredRed" if True in runs[max(runs)] else "redToGreen"
                issues[key].append(label)
    return issues, units


def _journals(root, clean):
    counts, active = Counter(), []
    for path, info in _files(root, JOURNALS, "journal.json", 1):
        source = path.relative_to(root).as_posix()
        doc = _object(_read(path, info=info))
        status, outcome = doc.get("status"), doc.get("result")
        phase = outcome if status == "closed" else status
        counts[phase if phase in ("verified", "in_progress", "hold", "partial", "blocked")
               and (phase != "verified" or status == "closed") else "other"] += 1
        if status == "in_progress":
            active.append((source, doc.get("plannedScope")))
    return dict(sorted(counts.items())), active


def _scope(root, clean, active, now):
    records = []
    observed = _stat(root / LEASES)
    for path, info in _files(root, LEASES, "*.json", 1):
        if path.parent != root / LEASES and path.name != "lease.json":
            continue
        doc = _object(_read(path, info=info))
        expiry = doc.get("expiresAtUtc") or doc.get("expiresAt")
        end = _time(expiry)
        if (doc.get("active") is False or _statuses(doc) & FAIL
                or doc.get("status") in ("expired", "inactive", "released", "closed")):
            continue
        if (end is not None and now is not None and end > now
                or end is None and not expiry and (doc.get("active") is True or doc.get("status") == "active")):
            records.append((path.relative_to(root).as_posix(),
                            doc.get("targetPaths") or doc.get("targets") or []))
    source = LEASES if observed is not None and (now is not None or records) else "active_journals"
    if source == "active_journals":
        records = active
    targets = set()
    for origin, paths in records:
        for item in paths if isinstance(paths, list) else []:
            name = item.get("path") if isinstance(item, dict) else item
            if not isinstance(name, str):
                continue
            parts = name.replace("\\", "/").split("/")
            if all(part and part not in (".", "..") and _allowed(part) for part in parts):
                if safe := clean.line(origin, "/".join(parts)):
                    targets.add(safe)
    return {"source": source, "activeCount": len(records), "targets": sorted(targets)}


def _fleets(root, clean):
    for path, info in _files(root, "data/agent-handoff/devin-fleet", "*.fleet-progress.json", 0):
        source = path.relative_to(root).as_posix()
        doc = _object(_read(path, info=info))
        saved = doc.get("detailedCounts") or doc.get("counts")
        counts = {k: saved[k] for k in sorted(FLEET_COUNTS) if isinstance(saved, dict)
                  and type(saved.get(k)) is int and saved[k] >= 0}
        jobs = doc.get("jobs")
        if not counts and isinstance(jobs, dict):
            counts = Counter(total=0)
            for job in jobs.values():
                if isinstance(job, dict):
                    counts["total"] += 1
                    state = job.get("state") or job.get("stage")
                    if isinstance(state, str) and state.casefold() in FLEET_COUNTS:
                        counts[state.casefold()] += 1
        yield {"source": clean.line(source, source), "counts": dict(sorted(counts.items()))}


def _uaw(root, clean):
    raw = _read(root / "UAW.txt")
    section = re.search(r"^\[uaw:changes-and-open\][^\n]*\n(.*?)(?=^\[uaw:|\Z)", raw, re.M | re.S)
    return clean.excerpt("UAW.txt", section.group(1)) if section else []


def _markdown(meta):
    def summaries(rows):
        return [f"- {json.dumps(row, ensure_ascii=False, sort_keys=True)}" for row in rows] or ["- No records observed."]

    current, issues, checks, handoff = (meta[key] for key in ("current", "issues", "verification", "handoff"))
    lines = ["# GPT Pro Evidence Digest", "",
             f"Included files: {meta['includedCount']} · Changed files: {meta['changedCount']}",
             "", "## Sanitized Current Errors & Traces", "",
             *summaries(current["launchers"] + current["verifyReceipts"]),
             *summaries([{"tracePointer": current["tracePointer"]}, {"logs": current["logs"]}]),
             "", "## Resolved vs Unresolved Issues", "",
             *summaries([{"RED→GREEN": issues["tests"]["redToGreen"]},
                         {"Unrecovered RED": issues["tests"]["unrecoveredRed"]},
                         {"journals": issues["journalCounts"]}]),
             "", "### UAW open items", "", *[f"- {line}" for line in issues["uawOpen"]],
             "", "## Verification Boundary", "", "| Boundary | Saved evidence |", "| --- | --- |"]
    for label in ("VERIFIED_LIVE", "UNIT_ONLY", "NOT_RUN"):
        evidence = "<br>".join(item.replace("|", "&#124;") for item in checks[label]) or "—"
        lines.append(f"| {label} | {evidence} |")
    lines += ["", "## Agent Handoff & Remaining Work", "",
              *summaries([{"scope": handoff["scope"]}, *handoff["fleets"]])]
    return "\n".join(lines) + "\n"


def build_evidence_digest(root: Path, included: list[str], changed: list[str], scan_fn,
                          *, kst_now: str = "", deterministic: bool = False) -> tuple[str, dict]:
    """Return Markdown and sanitized metadata; scan_fn takes (relative path, line)."""
    root = Path(os.path.abspath(root))
    clean = _Sanitizer(scan_fn)
    stamp = _time(kst_now, KST)
    if stamp is None and not deterministic:
        stamp = datetime.fromtimestamp(__import__("time").time(), KST)
    current = _current(root, clean)
    tests, units = _junit(root, clean)
    journals, active = _journals(root, clean)
    live = [row["source"] for row in current["verifyReceipts"] if row["live"] and row["source"]]
    missing = (["18180 /chat PASS not evidenced"] if not live else []) + (
        ["No executed JUnit cases observed"] if not units else [])
    meta = {"kstNow": stamp.astimezone(KST).isoformat() if stamp else "",
            "includedCount": len(included), "changedCount": len(changed), "current": current,
            "issues": {"tests": tests, "journalCounts": journals, "uawOpen": _uaw(root, clean)},
            "verification": {"VERIFIED_LIVE": live, "UNIT_ONLY": units, "NOT_RUN": missing},
            "handoff": {"scope": _scope(root, clean, active, stamp), "fleets": list(_fleets(root, clean))}}
    meta["scannerDroppedLines"] = clean.dropped
    return _markdown(meta), meta
