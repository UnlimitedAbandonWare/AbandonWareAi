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
PATH_IN_ASK = re.compile(
    r"(?<![\w:/])(?:[\w.-]+/)+[\w.-]+\.(?:py|ps1|java|js|ts|json|ya?ml|md)\b", re.I,
)
HISTORY_REQUEST = re.compile(
    r"commit\s+(?:history|log)|커밋(?:의)?\s*(?:이력|로그)|커밋한\s*(?:내용|변경)", re.I,
)
DRAFT_REQUEST = re.compile(
    r"커밋\s*(?:메시지|문구)\s*(?:문안)?(?:만|을|를)?\s*(?:써|작성|초안|제안)"
    r"|\b(?:draft|write|suggest)\s+(?:a\s+)?(?:git\s+)?commit\s+message\b", re.I,
)
RECALL_REQUEST = re.compile(
    r"\b(?:prior|previous|past)\s+(?:fix|patch|decision|commit|check)s?\b"
    r"|\b(?:experience recall|pitfall check|[a-f\d]{40})\b"
    r"|(?:그때|지난번에|저번에|전에)\s*(?:왜[^\n]{0,50}(?:뺐|고쳤|바꿨|수정)|패치했던|어디까지\s*(?:검증)?했)"
    r"|지금도[^\n]{0,50}(?:수정|패치)[^\n]{0,24}살아\s*있"
    r"|(?:수정|패치)\s*지금도\s*살아\s*있"
    r"|(?:지난|이전|과거)\s*(?:변경|수정|패치)(?:에서|의|\s+)[^\n?.!]{0,24}"
    r"(?:(?:검사|검증|테스트)[^\n?.!]{0,16}(?:남았|남아)|남은\s*(?:검사|검증|테스트))", re.I,
)


def startup_recall_needed(ask, targets):
    question = ask or ""
    return not DRAFT_REQUEST.search(question) and bool(
        targets or HISTORY_REQUEST.search(question) or RECALL_REQUEST.search(question)
    )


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


def _reports(values):
    reports = []
    for value in values or []:
        try:
            reports.append(inspect_git.clean_experience_value("Report-Ref", value))
        except ValueError:
            continue
    return list(dict.fromkeys(reports))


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
    refs = [term for term in terms if inspect_git.EXPERIENCE_SHA.fullmatch(term)]
    if refs:
        for ref in refs[:3]:
            yield from inspect_git.commit_experience(root, revision=ref, limit=1)
    elif paths or not terms:
        yield from inspect_git.commit_experience(root, paths=paths, limit=depth)
    else:
        # Git uses extended regular expressions for this filter. Tokens come
        # from WORDS and are still escaped before being passed to Git.
        pattern = "|".join(re.escape(word) for word in terms)
        yield from inspect_git.commit_experience(root, grep=pattern, limit=depth)


def _verified_evidence(trailers, journal=None) -> bool:
    if isinstance(journal, dict) and str(journal.get("result") or "").casefold() in VERIFIED_RESULTS:
        return True
    return any(VERIFIED_PAT.search(str(value)) and not UNVERIFIED_PAT.search(str(value))
               for value in trailers.get("Acceptance", []))


def _metric_deltas(values):
    for value in values:
        try:
            metric = inspect_git.clean_experience_value("Metric-Delta", value)
        except ValueError:
            continue
        # The Git reader may have clipped the value at its UTF-8 byte cap.
        cap = inspect_git.EXPERIENCE_VALUE_BYTES
        if len(value.encode("utf-8", "replace")) <= cap - 4 and _clean(metric, cap) == metric:
            yield metric


def _git_row(commit):
    notes = []
    trailers = commit["trailers"]
    for key in ("Failed-Approach", "Decision", "Pattern", "Follow-Up", "Acceptance", "Report-Ref"):
        notes.extend(f"{key}: {value}" for value in trailers.get(key, []))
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
    for field, key in (("decision", "Decision"), ("followUp", "Follow-Up"),
                       ("acceptance", "Acceptance")):
        value = _clean(" | ".join(trailers.get(key, [])), 180)
        if value:
            row[field] = value
    reports = _reports(trailers.get("Report-Ref"))
    if reports:
        row["reports"] = reports
    link_status = commit.get("taskLinkStatus")
    bound = link_status in (None, "direct-matched", "projection-matched")
    if bound:
        metrics = list(dict.fromkeys(_metric_deltas(trailers.get("Metric-Delta", ()))))
        if metrics:
            row["metricDeltas"] = metrics
    if _verified_evidence(trailers, commit.get("journal") if bound else None):
        row["verificationScope"] = "historical-report" if bound else "unconfirmed-claim"
        if bound:
            row["verified"] = True
    if commit.get("taskId"):
        key = "taskId" if bound else "taskIdCandidate"
        row[key] = _clean(commit["taskId"], 120)
    for field in ("taskLinkStatus", "taskIdCandidate", "sourceCommit", "sourceHead"):
        if commit.get(field):
            row[field] = _clean(commit[field], 120)
    if commit.get("taskLinkStatus") == "projection-matched" and commit.get("sourceCommit"):
        row["commit"] = row["sourceCommit"]
    if commit.get("pathFreshness"):
        row["pathFreshness"] = commit["pathFreshness"]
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


def _journal_rows(root, depth, commits, targets, terms):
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
        row = {"source": "journal", "ref": _clean(doc.get("taskId"), 120),
               "summary": _clean(doc.get("purpose")), "paths": list(dict.fromkeys(paths)),
               "sourceFreshness": "unknown"}
        if not _sidecar_match(row, notes, linked_refs, targets, terms):
            continue
        linked, row["sourceFreshness"] = _linked_freshness(root, linked_refs, commits)
        if str(doc.get("result") or "").casefold() in VERIFIED_RESULTS:
            row["verified"] = True
            row["verificationScope"] = "historical-report"
        if linked:
            row["commit"] = linked
        if row["ref"] and (row["summary"] or notes):
            yield row, notes, doc.get("updatedAtUtc")


def _memsync_rows(root, depth, commits, targets, terms):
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
            refs = _commit_refs(entry.get("commits"))
            row = {"source": "memsync", "ref": ref, "summary": summary,
                   "sourceFreshness": "unknown", "paths": _paths(entry.get("files"))}
            count += 1
            if not _sidecar_match(row, [], refs, targets, terms):
                if count >= depth:
                    break
                continue
            linked, row["sourceFreshness"] = _linked_freshness(root, refs, commits)
            if linked:
                row["commit"] = linked
            yield row, [], entry.get("ts")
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


def _query_catalog(root, ask, targets, limit):
    cat_file = Path(root) / "docs/kb/historical-dev-knowledge-catalog.json"
    if not cat_file.is_file() or not ((ask and ask.strip()) or targets):
        return {"status": "ok", "entries": []}
    try:
        try:
            import dev_knowledge_catalog as dkc
        except ImportError:
            from scripts import dev_knowledge_catalog as dkc
        return dkc.query_catalog(
            root,
            ask=ask or "",
            targets=targets or [],
            limit=max(3, min(8, int(limit))),
            max_bytes=2400,
            include_obsolete=False,
        )
    except (ImportError, OSError, ValueError, RecursionError):
        return {"status": "unavailable"}


def catalog_sufficient(res):
    """Use a source-backed match when its scope and identity are unambiguous."""
    entries = res.get("entries") or []
    if res.get("status") != "ok" or not entries:
        return False
    top = entries[0]
    if top.get("sourceFreshness") not in ("current", "doc-only"):
        return False
    if top.get("validityClass") in {"NEEDS_VERIFICATION", "OBSOLETE"}:
        return False
    exact = top.get("identifierMatch") == "exact"
    tied = len(entries) > 1 and top.get("score") == entries[1].get("score")
    return bool((exact or top.get("score", 0) >= 35) and not tied
                and (top.get("reports") or top.get("commits") or top.get("sourceBindings")))


def _catalog_rows(res, targets):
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
            "sourceFreshness": "unknown",
            "pitfall": warn_text,
            "_catalogWarning": w.get("validityClass") == "CONFLICT_OR_OBSOLETE",
        }, [f"Failed-Approach: {warn_text}"], None
    for entry in res.get("entries") or []:
        eid = str(entry.get("id") or "")
        if not eid or eid.startswith("CDR-"):
            continue
        raw_fresh = str(entry.get("sourceFreshness") or "unknown")
        fresh = raw_fresh
        if fresh not in FRESHNESS_ORDER:
            fresh = "unknown"
        reports = _reports(entry.get("reports"))
        bindings = [b for b in (entry.get("sourceBindings") or []) if isinstance(b, dict)]
        paths = _paths([b.get("path") for b in bindings])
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
        follow_up = _clean(entry.get("revalidateWhen"), 160)
        if follow_up:
            notes.append(f"Follow-Up: {follow_up}")
        row = {
            "source": "knowledge-catalog",
            "ref": _clean(eid, 80),
            "summary": _clean(f"{entry.get('title', '')} — {entry.get('summary', '')}", 240),
            "paths": paths,
            "sourceFreshness": fresh,
        }
        if entry.get("identifierMatch") == "exact":
            row["identifierMatch"] = "exact"
        decision = _clean(entry.get("rationale") or entry.get("decision"), 180)
        if decision:
            row["decision"] = decision
            notes.append(f"Decision: {decision}")
        if reports:
            row["reports"] = reports
        symbols = list(dict.fromkeys(s for b in bindings if (s := _clean(b.get("symbol"), 120))))
        if symbols:
            row["symbols"] = symbols
        if follow_up:
            row["followUp"] = follow_up
        if entry.get("reliabilityTier") in {"commit-verified", "test-verified", "artifact-verified"}:
            row["verificationScope"] = entry["reliabilityTier"]
        if pitfall:
            row["pitfall"] = pitfall
        if reuse:
            row["reuse"] = reuse
        commits = list(dict.fromkeys(_commit_refs(entry.get("commits"))))
        row["_catalogDecisionMatch"] = bool(entry.get("score", 0) >= 35
                                            and (reports or commits) and (decision or reuse or follow_up))
        if len(commits) == 1:
            row["commit"] = commits[0]
        elif commits:
            row["commits"] = commits
        at_raw = str(entry.get("lastVerifiedAt") or entry.get("period") or "")
        if len(at_raw) == 7:
            at_raw = f"{at_raw}-01T00:00:00+00:00"
        elif len(at_raw) == 10:
            at_raw = f"{at_raw}T00:00:00+00:00"
        yield row, notes, at_raw


def _overlap(a: str, b: str) -> bool:
    a, b = a.casefold().rstrip("/"), b.casefold().rstrip("/")
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _sha_matches(terms, refs):
    return any(ref == term or (len(term) < 40 and ref.startswith(term))
               for ref in refs for term in terms)


def _sidecar_match(row, notes, refs, targets, terms):
    hashes = [word for word in terms if inspect_git.EXPERIENCE_SHA.fullmatch(word)]
    if hashes:
        # A stored prefix is still a candidate. Linked resolution below must
        # find the full queried hash before the row can rank.
        return _sha_matches(hashes, refs) or _sha_matches(refs, hashes)
    if not targets and not terms:
        return True
    if any(_overlap(path, target) for path in row["paths"] for target in targets):
        return True
    content = " ".join([row["ref"], row["summary"], *notes]).casefold().replace("\\", "/")
    return bool(set(terms).intersection(WORDS.findall(content))
                or any(target.casefold() in content for target in targets))


def _rank(row, notes, at, targets, terms):
    paths = row["paths"]
    refs = [row["ref"], row.get("commit") or "", row.get("taskId") or "", *(row.get("commits") or [])]
    evidence_text = " ".join([*refs, row["summary"], *notes, *(row.get("metricDeltas") or []),
                              *(row.get("reports") or []), *(row.get("symbols") or [])]).casefold()
    content = " ".join([evidence_text, *(path.casefold() for path in paths)]).replace("\\", "/")
    matches = [path for path in paths if any(_overlap(path, target) for target in targets)]
    path_hits = sum(any(_overlap(path, target) for path in matches)
                    or bool(re.search(r"(?<![\w./-])" + re.escape(target.casefold())
                                      + r"(?![\w.-])", content)) for target in targets)
    keyword_hits = len(set(terms).intersection(WORDS.findall(content)))
    topic_match = bool(set(terms).intersection(WORDS.findall(evidence_text)))
    warning_match = row.pop("_catalogWarning", False) and bool(topic_match or path_hits)
    scoped_match = bool(path_hits and topic_match)
    scoped_decision = row.pop("_catalogDecisionMatch", False) and scoped_match
    sha_terms = {term for term in terms if inspect_git.EXPERIENCE_SHA.fullmatch(term)}
    sha_hit = _sha_matches(sha_terms, refs)
    if sha_terms and not sha_hit:
        return None
    exact = int(sha_hit or row.get("identifierMatch") == "exact")
    if not exact and row.get("source") == "decision-rationale" and not (path_hits > 0 or keyword_hits >= 2):
        return None
    if not exact and row.get("source") != "knowledge-catalog" and (targets or terms) and not (path_hits or keyword_hits):
        return None
    row["paths"] = list(dict.fromkeys([*matches, *paths]))[:4]
    path_freshness = row.pop("pathFreshness", {})
    states = [path_freshness.get(path, "unknown") for path in matches]
    if targets and path_freshness:
        row["targetFreshness"] = min(states, key=FRESHNESS_ORDER.get, default="unknown")
    def note_score(note):
        hits = len(set(terms).intersection(WORDS.findall(note.casefold())))
        key = note.partition(":")[0].strip().casefold()
        priority = {"failed-approach": 4, "decision": 3, "follow-up": 3,
                    "report-ref": 2, "acceptance": 2, "pattern": 1}.get(key, 0)
        return priority, hits
    notes.sort(key=note_score, reverse=True)
    if notes:
        details = _clean(" | ".join(notes), 480)
        for metric in row.get("metricDeltas", ()):
            extended = f"{details} | Metric-Delta: {metric}"
            if _byte_count(extended) > 480:
                break
            details = extended
        row["details"] = details
    verified_boost = int(bool(row.get("verified")) and row["sourceFreshness"] not in STALE_FRESHNESS)
    if row.get("source") == "knowledge-catalog":
        keyword_hits = max(keyword_hits, 2)
    return (exact, warning_match, scoped_match, FRESHNESS_ORDER[row["sourceFreshness"]],
            path_hits, scoped_decision, keyword_hits,
            verified_boost, _time(at))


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
            group = candidate.pop("relatedEvidence", None)
            if group:
                candidate["omittedEvidenceCount"] = len(group)
        if _byte_count(_json(result)) > max_bytes:
            # Preserve source, scope and next check ahead of duplicated explanatory text.
            candidate.pop("details", None)
        if _byte_count(_json(result)) > max_bytes and candidate.get("followUp"):
            candidate.pop("reuse", None)
        if _byte_count(_json(result)) > max_bytes:
            summary = candidate.pop("summary")
            candidate["summary"] = ""
            room = max_bytes - _byte_count(_json(result))
            if room < 0 and candidate.pop("metricDeltas", None):
                room = max_bytes - _byte_count(_json(result))
            if room < 0:
                entries.pop()
                continue
            candidate["summary"] = summary.encode("utf-8")[:room].decode("utf-8", "ignore")
            while _byte_count(_json(result)) > max_bytes:
                candidate["summary"] = candidate["summary"][:-1]
    omitted = len(rows) - len(entries)
    if omitted:
        result["omittedCount"] = omitted
        if _byte_count(_json(result)) > max_bytes:
            result.pop("omittedCount")
    if len(entries) == len(rows) and all(a == b for a, b in zip(entries, rows)):
        result["truncated"] = False
        if _byte_count(_json(result)) > max_bytes:
            result["truncated"] = True
    return result


def _canonical_root_key(row) -> str:
    commit = (row.get("commit") or (row["ref"] if row.get("source") == "git" else "") or "").strip().lower()
    if len(commit) in (40, 64) and inspect_git.EXPERIENCE_SHA.fullmatch(commit):
        return f"commit:{commit}"
    return f"{row.get('source', 'unknown')}:{row.get('ref', '')}"


def _decision_key(row):
    decision = " ".join(str(row.get("decision") or "").split()).casefold()
    if not decision:
        return None
    return (decision, tuple(sorted(row.get("paths") or [])), tuple(sorted(row.get("symbols") or [])))


def _dedupe_ranked_by_root(ranked):
    source_priority = {"decision-rationale": 5, "knowledge-catalog": 4, "git": 3, "journal": 2, "memsync": 1}

    def preference(score, row):
        # Source priority breaks ties within one freshness tier. Never transfer another row's rank.
        freshness = FRESHNESS_ORDER[row["sourceFreshness"]]
        return freshness, bool(row.get("verified")), source_priority.get(row.get("source"), 0), score

    grouped = {}
    order_keys = []
    members = {}
    for score, row in ranked:
        key = _canonical_root_key(row)
        members.setdefault(key, []).append((score, row))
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
        related = {}
        for other_score, other in members[key]:
            decision = _decision_key(other)
            if decision is None or decision == _decision_key(row):
                continue
            prior = related.get(decision)
            if prior is None or preference(other_score, other) > preference(*prior):
                related[decision] = other_score, other
        if related:
            row["relatedEvidence"] = [other for _, other in related.values()]
        collapsed = len(members[key]) - 1 - len(related)
        if collapsed > 0:
            row["dedupCollapsedCount"] = collapsed
        deduped.append((score, row))
    deduped.sort(key=lambda item: item[0], reverse=True)
    return deduped


def _drift_lookup_paths(cat, targets):
    entries = cat.get("entries") or []
    if cat.get("status") != "ok" or not entries or not targets:
        return []
    top = entries[0]
    if top.get("sourceFreshness") not in {"drifted", "deleted"}:
        return []
    if top.get("identifierMatch") != "exact" and top.get("score", 0) < 35:
        return []
    if len(entries) > 1 and top.get("score") == entries[1].get("score"):
        return []
    bindings = [b.get("path") for b in top.get("sourceBindings") or [] if isinstance(b, dict)]
    changed = [*(top.get("driftedPaths") or []), *(top.get("deletedPaths") or [])]
    scope = _paths([*bindings, *changed])
    if not all(any(_overlap(path, target) for path in scope) for target in targets):
        return []
    # An unchanged anchor may depend on a drifted binding from the same decision.
    return (_paths(changed) or [path for path in scope
                                if any(_overlap(path, target) for target in targets)])[:4]


def _latest_path_touch(root, paths, max_bytes):
    """Return Git's latest commit affecting the requested pathspecs as a follow-up lead."""
    try:
        proc = inspect_git.run_git(root, [
            "--no-replace-objects", "--no-lazy-fetch", "--literal-pathspecs", "log",
            "--no-ext-diff", "--no-textconv", "--no-show-signature", "--no-notes",
            "--no-decorate", "-1", "--format=%H", "--", *paths,
        ], timeout=5)
    except (inspect_git.Denied, OSError):
        return _fit_rows([], ["git"], 1, max_bytes)
    sha = proc.stdout.decode("ascii", "replace").strip()
    if proc.returncode or (sha and (len(sha) not in (40, 64) or not inspect_git.EXPERIENCE_SHA.fullmatch(sha))):
        return _fit_rows([], ["git"], 1, max_bytes)
    rows = [{
        "source": "git-path-tip", "ref": sha, "paths": paths, "sourceFreshness": "unknown",
        "summary": "Latest Git touch in the evidence paths shown. Compare the source before reusing checks.",
    }] if sha else []
    return _fit_rows(rows, [], 1, max_bytes)


def recall(root, *, ask='', targets=None, limit=5, max_bytes=1500, include_stale=True,
           dedupe_provenance=False, catalog_result=None, force_git=False,
           scope_revalidation=False) -> dict:
    """Return ranked evidence rows using the UTF-8 size of the JSON representation."""
    if type(limit) is not int or not 0 <= limit <= 100:
        raise ValueError("limit must be 0..100")
    if type(max_bytes) is not int or max_bytes < 2:
        raise ValueError("max_bytes must be at least 2")
    if not limit:
        return _fit_rows([], [], limit, max_bytes)
    root = Path(root).resolve()
    targets = inspect_git.normalize_paths([targets] if isinstance(targets, str) else list(targets or []))
    query = _clean(ask, 512)
    if not targets:
        targets = _paths(PATH_IN_ASK.findall(query)[:4])
    terms = list(dict.fromkeys(word for word in WORDS.findall(query.casefold())
                               if 3 <= len(word) <= 64 and word != "redacted"))[:12]
    depth = min(40, max(12, limit * 4))
    commits, unavailable = {}, []
    cat = catalog_result if catalog_result is not None else _query_catalog(root, query, targets, limit)
    sources = [("knowledge-catalog", _catalog_rows(cat, targets))]
    if cat.get("status") != "ok":
        unavailable.append("knowledge-catalog")
    hashes = [word for word in terms if inspect_git.EXPERIENCE_SHA.fullmatch(word)]
    if scope_revalidation and catalog_result is not None and not hashes and not HISTORY_REQUEST.search(query):
        # The caller already keeps the catalog evidence. This response only
        # supplements a matched drifted entry with one bounded Git lookup.
        lookup_paths = _drift_lookup_paths(cat, targets)
        if lookup_paths:
            return _latest_path_touch(root, lookup_paths, max_bytes)
    exact_catalog_miss = bool(hashes) and not any(
        _sha_matches(hashes, _commit_refs(entry.get("commits"))) for entry in cat.get("entries") or []
    )
    if force_git or HISTORY_REQUEST.search(query) or exact_catalog_miss or not catalog_sufficient(cat):
        try:
            for commit in _git_rows(root, targets, terms, depth):
                commits.setdefault(commit["sha"], commit)
        except (inspect_git.Denied, OSError):
            unavailable.append("git")
        sources.extend((
            ("decision-rationale", _decision_rows(root)),
            ("journal", _journal_rows(root, depth, commits, targets, terms)),
            ("memsync", _memsync_rows(root, depth, commits, targets, terms)),
        ))
    candidates = [_git_row(commit) for commit in commits.values()]
    for source, read in sources:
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
    for metric in reversed(row.get("metricDeltas", ())):
        details = details.removesuffix(f" | Metric-Delta: {metric}")
    parsed_pitfalls, parsed_reuse = _detail_signals(details)
    pitfalls = [row["pitfall"]] if row.get("pitfall") else parsed_pitfalls
    reuse = [row["reuse"]] if row.get("reuse") else parsed_reuse
    decision, follow_up = row.get("decision"), row.get("followUp")
    signals = (("decision", decision), ("next", follow_up),
               ("pitfall", pitfalls[0] if pitfalls else None),
               ("reuse", reuse[0] if reuse and not follow_up else None))
    parts = [f"{key}={value}" for key, value in signals if value]
    if parts:
        return "; ".join(filter(None, [*parts, row["summary"]]))
    return " | ".join(filter(None, (row["summary"], details)))


def format_compact_digest(result, max_bytes=250) -> str:
    """Format a source and freshness label on every line, even when clipped."""
    lines = []
    for row in result.get("entries", []):
        fresh = row["sourceFreshness"] not in STALE_FRESHNESS
        verified = ":reported" if fresh and row.get("verificationScope") == "historical-report" else ""
        if not verified and fresh and row.get("verified"):
            verified = ":verified"
        lead = f"[{row['source']}:{row['sourceFreshness']}{verified}]"
        ref = row["ref"][:12] if row["source"] == "git" else row["ref"]
        text = _compact_row_text(row)
        remaining = max_bytes - _byte_count("\n".join(lines)) - bool(lines)
        if remaining < _byte_count(lead):
            break
        raw = f"{lead} {ref} {text}".rstrip().encode("utf-8")
        for metric in row.get("metricDeltas", ()):
            extended = raw + f" | Metric-Delta: {metric}".encode("utf-8")
            if len(extended) <= remaining:
                raw = extended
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
