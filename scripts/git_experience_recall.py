#!/usr/bin/env python3
"""Rank local Git, work-journal and memsync experience within a UTF-8 budget."""
from __future__ import annotations

import argparse
import contextlib
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_git_inspect as inspect_git  # noqa: E402
from codex_parallel_lib import recent_journals  # noqa: E402
from codex_work_checkpoint import no_links  # noqa: E402
from memsync import redact  # noqa: E402
from work_journal import COMMIT_REF  # noqa: E402

MEMSYNC_JOURNAL = Path("data/agent-handoff/shared-memory/journal.jsonl")
MEMSYNC_TAIL_BYTES = 256 * 1024
JOURNAL_COMMIT = re.compile(r"\AAUTO:committed=([0-9a-f]{7,64})(?:\s|\Z)", re.IGNORECASE)
FRESHNESS_ORDER = {"current": 3, "doc-only": 2, "unknown": 2, "drifted": 1, "deleted": 0}
VERIFIED_RESULTS = {"verified"}
VERIFIED_PAT = re.compile(r"\b(?:verified|pass(?:ed)?|green)\b", re.IGNORECASE)
UNVERIFIED_PAT = re.compile(
    r"\b(?:unverified|(?:not|never)[-_ ]+(?:verified|pass(?:ed)?|green)|fail(?:ed)?|not_run|partial)\b",
    re.IGNORECASE,
)
STALE_FRESHNESS = {"drifted", "deleted"}
WORDS = re.compile(r"[^\W_]+", re.UNICODE)


def _clean(value, size=240) -> str:
    if not isinstance(value, str):
        return ""
    if not inspect_git.experience_secret(value):
        value = redact(value)
    return inspect_git.experience_text(value, size)


def _paths(values) -> list[str]:
    if not isinstance(values, list):
        return []
    result = []
    for value in values:
        if not isinstance(value, str) or inspect_git.experience_secret(value):
            continue
        try:
            result.extend(inspect_git.normalize_paths([value]))
        except inspect_git.Denied:
            continue
    return list(dict.fromkeys(result))


def _time(value) -> float:
    if not isinstance(value, str):
        return 0
    if value.endswith(" KST"):
        value = value[:-4] + "+09:00"
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (date if date.tzinfo else date.replace(tzinfo=timezone.utc)).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0


def _git_rows(root, paths, terms, depth):
    if paths or not terms:
        yield from inspect_git.commit_experience(root, paths=paths, limit=depth)
    if terms:
        # Git uses extended regular expressions for this filter. Tokens come
        # from WORDS and are still escaped before being passed to Git.
        pattern = "|".join(re.escape(word) for word in terms)
        yield from inspect_git.commit_experience(root, grep=pattern, limit=depth)


def _verified_evidence(trailers, journal=None) -> bool:
    if isinstance(journal, dict) and str(journal.get("result") or "").casefold() in VERIFIED_RESULTS:
        return True
    return any(VERIFIED_PAT.search(str(value)) and not UNVERIFIED_PAT.search(str(value))
               for value in trailers.get("Acceptance", []))


def _git_row(commit):
    notes = []
    for key in ("Failed-Approach", "Pattern", "Follow-Up", "Acceptance"):
        notes.extend(f"{key}: {value}" for value in commit["trailers"].get(key, []))
    notes.extend(f"{key}: {value}" for key, value in commit["labels"].items() if value)
    row = {"source": "git", "ref": commit["sha"], "summary": _clean(commit["subject"]),
           "sourceFreshness": commit["sourceFreshness"], "paths": commit["changedFiles"]}
    pitfall = _clean(" | ".join(commit["trailers"].get("Failed-Approach", [])), 180)
    reuse = _clean(" | ".join([*commit["trailers"].get("Pattern", []),
                               *commit["trailers"].get("Follow-Up", [])]), 180)
    if pitfall:
        row["pitfall"] = pitfall
    if reuse:
        row["reuse"] = reuse
    if _verified_evidence(commit["trailers"], commit.get("journal")):
        row["verified"] = True
    if commit.get("taskId"):
        row["taskId"] = commit["taskId"]
    return row, notes, commit["authorDate"]


def _commit_refs(values):
    if isinstance(values, list):
        return [value.lower() for value in values
                if isinstance(value, str) and inspect_git.EXPERIENCE_SHA.fullmatch(value)]
    return []


def _linked_freshness(root, refs, commits):
    linked, freshness = None, "unknown"
    for ref in dict.fromkeys(refs):
        if ref not in commits:
            try:
                rows = inspect_git.commit_experience(root, revision=ref, limit=1)
                commit = next((row for row in rows if row["sha"].startswith(ref)), None)
            except (inspect_git.Denied, OSError):
                commit = None
            commits[ref] = commit
        commit = commits[ref]
        if linked is None:
            linked = ref
        if commit:
            source = commit["sourceFreshness"]
            if freshness == "unknown" or FRESHNESS_ORDER[source] < FRESHNESS_ORDER[freshness]:
                linked, freshness = commit["sha"], source
            if freshness == "deleted":
                break
    return linked, freshness


def _journal_rows(root, depth, commits):
    no_links(root / "data/agent-handoff/codex-autonomy")
    diagnostics = {}
    with contextlib.redirect_stderr(io.StringIO()):
        docs = list(recent_journals(root, depth, recent_directory_limit=64,
                                    diagnostics=diagnostics))
    for doc in docs:
        events = doc.get("events")
        events = [event for event in events if isinstance(event, dict)] if isinstance(events, list) else []
        notes = []
        paths = _paths(doc.get("plannedScope"))
        linked_refs = []
        for event in reversed(events):
            text = event.get("text")
            link = JOURNAL_COMMIT.match(text) if isinstance(text, str) else None
            if link:
                linked_refs.append(link[1].lower())
            linked_refs.extend(_commit_refs(event.get("commits")))
            refs = event.get("refs")
            if isinstance(refs, list):
                linked_refs.extend(match[1].lower() for ref in refs if isinstance(ref, str)
                                   and (match := COMMIT_REF.fullmatch(ref)))
            if len(notes) < 4 and not link:
                clean = _clean(text, 480)
                if clean:
                    notes.append(clean)
                    paths.extend(_paths(event.get("refs")))
        linked, freshness = _linked_freshness(root, linked_refs, commits)
        row = {"source": "journal", "ref": _clean(doc.get("taskId"), 120),
               "summary": _clean(doc.get("purpose")), "paths": list(dict.fromkeys(paths)),
               "sourceFreshness": freshness}
        if str(doc.get("result") or "").casefold() in VERIFIED_RESULTS:
            row["verified"] = True
        if linked:
            row["commit"] = linked
        if row["ref"] and (row["summary"] or notes):
            yield row, notes, doc.get("updatedAtUtc")


def _memsync_rows(root, depth, commits):
    path = root / MEMSYNC_JOURNAL
    if not path.exists():
        return
    no_links(path)
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        start = max(0, size - MEMSYNC_TAIL_BYTES)
        # Preserve the first complete row if the window begins at a boundary.
        stream.seek(max(0, start - 1))
        partial = start and stream.read(1) != b"\n"
        data = stream.read(size - start)
    count = 0
    for raw in reversed(data.splitlines()[1 if partial else 0:]):
        try:
            entry = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if not isinstance(entry, dict) or entry.get("kind") in ("ACK", "SESSION"):
            continue
        ref = _clean(entry.get("id"), 80)
        summary = _clean(entry.get("text"), 480)
        if ref and summary:
            linked, freshness = _linked_freshness(root, _commit_refs(entry.get("commits")), commits)
            row = {"source": "memsync", "ref": ref, "summary": summary,
                   "sourceFreshness": freshness, "paths": _paths(entry.get("files"))}
            if linked:
                row["commit"] = linked
            yield row, [], entry.get("ts")
            count += 1
            if count >= depth:
                break


def _decision_rows(root):
    try:
        try:
            from orch.know import list_rationales
        except ImportError:
            from scripts.orch.know import list_rationales
        entries = list_rationales(root, verify_sources=True)
    except Exception:
        return
    for entry in entries:
        notes = []
        if entry.get("validConditions"):
            notes.append(f"valid-when:{entry['validConditions']}")
        if entry.get("revalidateWhen"):
            notes.append(f"revalidate-when:{entry['revalidateWhen']}")
        notes.append(f"topic:{entry['topic']} {' '.join(entry.get('aliases') or [])}")
        yield ({
            "source": "decision-rationale",
            "ref": _clean(entry["id"], 64),
            "summary": _clean(entry["summary"], 280),
            "paths": list(entry["sources"].keys()),
            "sourceFreshness": "current",
            "verified": True,
        }, [_clean(n, 240) for n in notes if n], entry.get("verifiedAt"))


def _catalog_rows(root, ask, targets, limit):
    cat_file = Path(root) / "docs/kb/historical-dev-knowledge-catalog.json"
    if not cat_file.is_file() or not ((ask and ask.strip()) or targets):
        return
    try:
        try:
            import dev_knowledge_catalog as dkc
        except ImportError:
            from scripts import dev_knowledge_catalog as dkc
        res = dkc.query_catalog(
            root,
            ask=ask or "",
            targets=targets or [],
            limit=max(3, min(8, int(limit))),
            max_bytes=2400,
            include_obsolete=False,
        )
    except Exception:
        return
    if res.get("status") != "ok":
        return
    for w in res.get("warnings") or []:
        wid = str(w.get("id") or "")
        if not wid:
            continue
        warn_text = _clean(w.get("warning") or "", 180)
        yield {
            "source": "knowledge-catalog",
            "ref": _clean(wid, 80),
            "summary": _clean(f"[{w.get('validityClass')}] {warn_text}", 240),
            "paths": list(targets[:2]) if targets else [],
            "sourceFreshness": "current",
            "verified": True,
            "pitfall": warn_text,
        }, [f"Failed-Approach: {warn_text}"], "2026-12-13T00:00:00+00:00"
    for entry in res.get("entries") or []:
        eid = str(entry.get("id") or "")
        if not eid or eid.startswith("CDR-"):
            continue
        raw_fresh = str(entry.get("sourceFreshness") or "unknown")
        fresh = "current" if raw_fresh in ("current", "doc-only") else raw_fresh
        if fresh not in FRESHNESS_ORDER:
            fresh = "unknown"
        paths = _paths(list(entry.get("reports") or []))
        if not paths and targets:
            paths = list(targets[:2])
        notes = []
        vcls = str(entry.get("validityClass") or "")
        if vcls == "FAILURE_LESSON_PRESERVE":
            pitfall = _clean(entry.get("summary") or "", 180)
            reuse = _clean(entry.get("reuseGuidance") or "", 180)
            if pitfall:
                notes.append(f"Failed-Approach: {pitfall}")
        else:
            pitfall = ""
            reuse = _clean(entry.get("reuseGuidance") or "", 180)
        if reuse:
            notes.append(f"Pattern: {reuse}")
        if entry.get("revalidateWhen"):
            notes.append(f"Follow-Up: {_clean(entry['revalidateWhen'], 160)}")
        row = {
            "source": "knowledge-catalog",
            "ref": _clean(eid, 80),
            "summary": _clean(f"{entry.get('title', '')} — {entry.get('summary', '')}", 240),
            "paths": paths,
            "sourceFreshness": fresh,
            "verified": entry.get("reliabilityTier") in {"commit-verified", "test-verified", "artifact-verified"},
        }
        if pitfall:
            row["pitfall"] = pitfall
        if reuse:
            row["reuse"] = reuse
        commits = entry.get("commits") or []
        if commits and isinstance(commits[0], str) and inspect_git.EXPERIENCE_SHA.fullmatch(commits[0]):
            row["commit"] = commits[0].lower()
        at_raw = str(entry.get("lastVerifiedAt") or entry.get("period") or "2026-12-01")
        if len(at_raw) == 7:
            at_raw = f"{at_raw}-01T00:00:00+00:00"
        elif len(at_raw) == 10:
            at_raw = f"{at_raw}T00:00:00+00:00"
        yield row, notes, at_raw


def _overlap(a: str, b: str) -> bool:
    a, b = a.casefold().rstrip("/"), b.casefold().rstrip("/")
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _rank(row, notes, at, targets, terms):
    paths = row["paths"]
    content = " ".join([row["ref"], row["summary"], *notes, *paths]).casefold().replace("\\", "/")
    matches = [path for path in paths if any(_overlap(path, target) for target in targets)]
    path_hits = sum(any(_overlap(path, target) for path in matches)
                    or bool(re.search(r"(?<![\w./-])" + re.escape(target.casefold())
                                      + r"(?![\w.-])", content)) for target in targets)
    keyword_hits = len(set(terms).intersection(WORDS.findall(content)))
    if row.get("source") == "decision-rationale" and not (path_hits > 0 or keyword_hits >= 2):
        return None
    if row.get("source") != "knowledge-catalog" and (targets or terms) and not (path_hits or keyword_hits):
        return None
    row["paths"] = list(dict.fromkeys([*matches, *paths]))[:4]
    def note_score(note):
        hits = len(set(terms).intersection(WORDS.findall(note.casefold())))
        key = note.partition(":")[0].strip().casefold()
        priority = {"failed-approach": 3, "pattern": 2, "follow-up": 2,
                    "acceptance": 1}.get(key, 0)
        return priority, hits
    notes.sort(key=note_score, reverse=True)
    if notes:
        row["details"] = _clean(" | ".join(notes), 480)
    verified_boost = int(bool(row.get("verified")) and row["sourceFreshness"] not in STALE_FRESHNESS)
    if row.get("source") == "knowledge-catalog":
        keyword_hits = max(keyword_hits, 2)
    return (FRESHNESS_ORDER[row["sourceFreshness"]], path_hits, keyword_hits, verified_boost, _time(at))


def _json(result) -> str:
    return json.dumps(result, ensure_ascii=False)


def _byte_count(value: str) -> int:
    return len(value.encode("utf-8"))


def _fit_rows(rows, unavailable, limit, max_bytes):
    result = {"entries": [], "truncated": True}
    if unavailable:
        result["unavailable"] = unavailable
    if _byte_count(_json(result)) > max_bytes:
        result.pop("unavailable", None)
    if _byte_count(_json(result)) > max_bytes:
        return {"entries": []} if max_bytes >= len('{"entries": []}') else {}
    entries = result["entries"]
    for row in rows[:limit]:
        candidate = dict(row)
        entries.append(candidate)
        if _byte_count(_json(result)) > max_bytes:
            candidate.pop("details", None)
        if _byte_count(_json(result)) > max_bytes:
            candidate.pop("paths", None)
        if _byte_count(_json(result)) > max_bytes:
            summary = candidate.pop("summary")
            candidate["summary"] = ""
            room = max_bytes - _byte_count(_json(result))
            if room < 0:
                entries.pop()
                continue
            candidate["summary"] = summary.encode("utf-8")[:room].decode("utf-8", "ignore")
            while _byte_count(_json(result)) > max_bytes:
                candidate["summary"] = candidate["summary"][:-1]
    if len(entries) == len(rows) and all(a == b for a, b in zip(entries, rows)):
        result["truncated"] = False
        if _byte_count(_json(result)) > max_bytes:
            result["truncated"] = True
    return result


def _canonical_root_key(row) -> str:
    commit = (row.get("commit") or (row["ref"] if row.get("source") == "git" else "") or "").strip().lower()
    if commit:
        return f"commit:{commit}"
    return f"{row.get('source', 'unknown')}:{row.get('ref', '')}"


def _dedupe_ranked_by_root(ranked):
    source_priority = {"decision-rationale": 5, "knowledge-catalog": 4, "git": 3, "journal": 2, "memsync": 1}

    def preference(score, row):
        # Source priority breaks ties within one freshness tier. Never transfer another row's rank.
        freshness = FRESHNESS_ORDER[row["sourceFreshness"]]
        return freshness, bool(row.get("verified")), source_priority.get(row.get("source"), 0), score

    grouped = {}
    order_keys = []
    counts = {}
    for score, row in ranked:
        key = _canonical_root_key(row)
        counts[key] = counts.get(key, 0) + 1
        if key not in grouped:
            grouped[key] = (score, dict(row))
            order_keys.append(key)
            continue
        prev_score, prev_row = grouped[key]
        if preference(score, row) > preference(prev_score, prev_row):
            grouped[key] = (score, dict(row))
    deduped = []
    for key in order_keys:
        score, row = grouped[key]
        collapsed = counts[key] - 1
        if collapsed > 0:
            row["dedupCollapsedCount"] = collapsed
        deduped.append((score, row))
    deduped.sort(key=lambda item: item[0], reverse=True)
    return deduped


def recall(root, *, ask='', targets=None, limit=5, max_bytes=1500, include_stale=True,
           dedupe_provenance=False) -> dict:
    """Return ranked evidence rows using the UTF-8 size of the JSON representation."""
    if type(limit) is not int or not 0 <= limit <= 100:
        raise ValueError("limit must be 0..100")
    if type(max_bytes) is not int or max_bytes < 2:
        raise ValueError("max_bytes must be at least 2")
    if not limit:
        return _fit_rows([], [], limit, max_bytes)
    root = Path(root).resolve()
    targets = inspect_git.normalize_paths([targets] if isinstance(targets, str) else list(targets or []))
    terms = list(dict.fromkeys(word for word in WORDS.findall(_clean(ask, 512).casefold())
                               if 3 <= len(word) <= 48 and word != "redacted"))[:12]
    depth = min(40, max(12, limit * 4))
    commits, unavailable = {}, []
    try:
        for commit in _git_rows(root, targets, terms, depth):
            commits.setdefault(commit["sha"], commit)
    except (inspect_git.Denied, OSError):
        unavailable.append("git")
    candidates = [_git_row(commit) for commit in commits.values()]
    for source, read in (("decision-rationale", _decision_rows(root)),
                         ("knowledge-catalog", _catalog_rows(root, ask, targets, limit)),
                         ("journal", _journal_rows(root, depth, commits)),
                         ("memsync", _memsync_rows(root, depth, commits))):
        try:
            candidates.extend(read)
        except (OSError, ValueError, RecursionError):
            unavailable.append(source)
    ranked = []
    for row, notes, at in candidates:
        if not include_stale and row["sourceFreshness"] in {"drifted", "deleted"}:
            continue
        score = _rank(row, notes, at, targets, terms)
        if score is not None:
            ranked.append((score, row))
    ranked.sort(key=lambda item: item[0], reverse=True)
    if dedupe_provenance:
        ranked = _dedupe_ranked_by_root(ranked)
    return _fit_rows([row for _, row in ranked], unavailable, limit, max_bytes)


def _detail_signals(details):
    pitfalls, reuse = [], []
    for part in re.split(r"\s+\|\s+", details or ""):
        key, sep, value = part.partition(":")
        if not sep or not value.strip():
            continue
        key = key.strip().casefold()
        if key == "failed-approach":
            pitfalls.append(value.strip())
        elif key in {"pattern", "follow-up"}:
            reuse.append(value.strip())
    return pitfalls, reuse


def _compact_row_text(row) -> str:
    if row["sourceFreshness"] in STALE_FRESHNESS:
        return row["summary"]
    details = row.get("details") or ""
    parsed_pitfalls, parsed_reuse = _detail_signals(details)
    pitfalls = [row["pitfall"]] if row.get("pitfall") else parsed_pitfalls
    reuse = [row["reuse"]] if row.get("reuse") else parsed_reuse
    if pitfalls or reuse:
        parts = [row["summary"]]
        if pitfalls:
            parts.append("pitfall=" + pitfalls[0])
        if reuse:
            parts.append("reuse=" + reuse[0])
        return "; ".join(filter(None, parts))
    return " | ".join(filter(None, (row["summary"], details)))


def format_compact_digest(result, max_bytes=250) -> str:
    """Format a source and freshness label on every line, even when clipped."""
    lines = []
    for row in result.get("entries", []):
        fresh = row["sourceFreshness"] not in STALE_FRESHNESS
        verified = ":verified" if fresh and row.get("verified") else ""
        lead = f"[{row['source']}:{row['sourceFreshness']}{verified}]"
        ref = row["ref"][:12] if row["source"] == "git" else row["ref"]
        text = _compact_row_text(row)
        remaining = max_bytes - _byte_count("\n".join(lines)) - bool(lines)
        if remaining < _byte_count(lead):
            break
        raw = f"{lead} {ref} {text}".rstrip().encode("utf-8")
        lines.append(raw[:remaining].decode("utf-8", "ignore").rstrip())
    return "\n".join(lines)


def main(argv=None) -> int:
    inspect_git._utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=Path(__file__).resolve().parents[1], type=Path)
    parser.add_argument("--ask", default="")
    parser.add_argument("--target", action="append")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--max-bytes", type=int, help="UTF-8 budget (JSON 1500, compact 250)")
    parser.add_argument("--dedupe-provenance", action="store_true",
                        help="collapse git/journal/memsync rows sharing one canonical commit")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--json", action="store_true", help="emit JSON (default)")
    modes.add_argument("--compact", action="store_true", help="emit a short text digest")
    args = parser.parse_args(argv)
    try:
        size = args.max_bytes if args.max_bytes is not None else 250 if args.compact else 1500
        result = recall(args.root, ask=args.ask, targets=args.target, limit=args.limit,
                        max_bytes=max(1500, size) if args.compact else size,
                        dedupe_provenance=args.dedupe_provenance)
        if size < 2:
            raise ValueError("max_bytes must be at least 2")
    except (inspect_git.Denied, ValueError) as exc:
        parser.error(str(exc))
    print(format_compact_digest(result, size) if args.compact else _json(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
