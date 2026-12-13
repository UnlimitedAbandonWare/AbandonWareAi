"""Exercise scoped recall with synthetic Git and memsync evidence."""

import json
import sys

import pytest

from scripts import git_experience_recall as experience


def git_row(digit, *, freshness="current", summary="Repair retrieval",
            path="src/retriever.py", day=1):
    return {"sha": digit * 40, "subject": summary, "sourceFreshness": freshness,
            "changedFiles": [path], "authorDate": f"2026-01-{day:02d}T00:00:00+00:00",
            "trailers": {}, "labels": {}}


@pytest.fixture
def git_rows(monkeypatch):
    rows = []
    monkeypatch.setattr(experience.inspect_git, "commit_experience",
                        lambda root, **filters: iter(rows))
    return rows


def write_memsync(root, text, *, path="src/retriever.py", commits=None):
    journal = root / experience.MEMSYNC_JOURNAL
    journal.parent.mkdir(parents=True)
    entry = {"id": "note-1", "kind": "NOTE", "text": text, "files": [path],
             "ts": "2026-01-02T00:00:00+00:00"}
    if commits is not None:
        entry["commits"] = commits
    journal.write_text(json.dumps(entry, ensure_ascii=False) + "\n", encoding="utf-8")


@pytest.mark.parametrize("include_stale, expected", [
    (True, ["current", "unknown", "drifted", "deleted"]),
    (False, ["current", "unknown"]),
])
def test_recall_ranks_freshness_before_recency(tmp_path, git_rows, include_stale, expected):
    git_rows.extend([
        git_row("d", freshness="deleted", day=4),
        git_row("b", freshness="drifted", day=3),
        git_row("a"),
        git_row("c", summary="Unrelated", path="docs/note.md", day=5),
    ])
    write_memsync(tmp_path, "Prior retrieval workaround")

    result = experience.recall(tmp_path, ask="retrieval", targets=["src/retriever.py"],
                               include_stale=include_stale)

    assert [row["sourceFreshness"] for row in result["entries"]] == expected
    assert [row["source"] for row in result["entries"][:2]] == ["git", "memsync"]
    assert result["truncated"] is False


def test_recall_truncates_json_on_utf8_boundaries(tmp_path, git_rows):
    summary = "한글" * 40
    git_rows.append(git_row("a", summary=summary))
    budget = 190

    result = experience.recall(tmp_path, max_bytes=budget)

    [row] = result["entries"]
    assert row["ref"] == "a" * 40
    assert 0 < len(row["summary"]) < len(summary)
    assert summary.startswith(row["summary"])
    assert result["truncated"] is True
    size = len(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    assert budget - 2 <= size <= budget


def test_compact_digest_clips_multibyte_text_and_keeps_freshness(tmp_path, git_rows):
    git_rows.append(git_row("a", summary="한글" * 20))
    write_memsync(tmp_path, "Fallback retrieval")
    result = experience.recall(tmp_path)
    prefix = f"[git:current] {'a' * 12} "

    assert experience.format_compact_digest(result, len(prefix) + 7) == prefix + "한글"
    lines = experience.format_compact_digest(result).splitlines()
    assert len(lines) == 2
    assert lines[0].startswith(prefix)
    assert lines[1] == "[memsync:unknown] note-1 Fallback retrieval"


@pytest.mark.parametrize("flags, expected", [
    (["--ask", "retrieval", "--json"], "a"),
    (["--target", "src/other.py", "--compact"], "b"),
])
def test_cli_selects_scoped_evidence(tmp_path, git_rows, capsys, flags, expected):
    git_rows.extend([git_row("a"), git_row("b", summary="Repair scheduler", path="src/other.py")])

    assert experience.main(["--root", str(tmp_path), *flags]) == 0

    output = capsys.readouterr()
    assert output.err == ""
    if "--json" in flags:
        [row] = json.loads(output.out)["entries"]
        assert row["ref"] == expected * 40
    else:
        assert output.out.splitlines() == [f"[git:current] {expected * 12} Repair scheduler"]


def test_recall_redacts_secrets_in_json_and_compact_output(tmp_path, git_rows):
    synthetic_secret = "sk-" + "X" * 30
    commit = git_row("a", summary=f"Old retrieval fix {synthetic_secret}")
    commit["trailers"] = {"Pattern": [f"Avoid logging {synthetic_secret}"]}
    git_rows.append(commit)
    write_memsync(tmp_path, f"Retrieval note password={synthetic_secret}")

    result = experience.recall(tmp_path, targets="src/retriever.py")

    git, memsync = result["entries"]
    assert all("[redacted]" in row["summary"].lower() for row in (git, memsync))
    assert "[redacted]" in git["details"].lower()
    assert synthetic_secret not in json.dumps(result)
    compact = experience.format_compact_digest(result)
    assert synthetic_secret not in compact
    assert "[redacted]" in compact.lower()


@pytest.mark.parametrize("text", [
    'password="fixture quoted tail"', "token=fixture-token", "secret='fixture secret tail'",
    "api_key=fixture-api-value", "Cookie: session=fixture-cookie; other=fixture-extra",
    "Authorization: Digest username=fixture-user, response=fixture-auth",
])
def test_clean_redacts_the_original_credential_or_header(text):
    assert experience._clean(f"Prior observation {text}") == "[redacted]"


@pytest.mark.parametrize("event", [
    {"text": "AUTO:committed=" + "D" * 40},
    {"text": "Prior observation", "refs": ["CoMmIt:" + "D" * 12]},
    {"text": "Prior observation", "commits": ["d" * 12]},
])
@pytest.mark.parametrize("freshness", ["drifted", "deleted"])
def test_linked_recall_inherits_freshness_outside_filtered_git_results(tmp_path, monkeypatch, event, freshness):
    current = git_row("a")
    linked = git_row("d", freshness=freshness)
    lookups = []

    def commit_experience(root, **filters):
        revision = filters.get("revision")
        if revision:
            lookups.append(revision)
            return [linked] if linked["sha"].startswith(revision) else []
        return [current]

    monkeypatch.setattr(experience.inspect_git, "commit_experience", commit_experience)
    monkeypatch.setattr(experience, "recent_journals", lambda *args, **kwargs: [{
        "taskId": "journal-1", "purpose": "Prior observation", "events": [event],
        "plannedScope": ["src/retriever.py"],
    }])
    ref = "d" * (40 if event["text"].startswith("AUTO:") else 12)
    write_memsync(tmp_path, "Prior note", commits=[ref, "f" * 40])

    result = experience.recall(tmp_path, targets="src/retriever.py")

    assert {row["source"]: row["sourceFreshness"] for row in result["entries"]} == {
        "git": "current", "journal": freshness, "memsync": freshness,
    }
    journal = next(row for row in result["entries"] if row["source"] == "journal")
    assert journal["commit"] == linked["sha"]
    assert "commit:" + ref not in journal["paths"]
    assert lookups.count(ref) == 1
    fresh = experience.recall(tmp_path, targets="src/retriever.py", include_stale=False)
    assert [row["source"] for row in fresh["entries"]] == ["git"]


def test_memsync_reuses_scanned_commit_freshness_and_does_not_rank_as_unknown(tmp_path, git_rows):
    git_rows.append(git_row("d", freshness="drifted"))
    write_memsync(tmp_path, "Newer retrieval note", commits=["D" * 40])

    result = experience.recall(tmp_path, targets="src/retriever.py", include_stale=False)

    assert result["entries"] == []


def test_unresolved_recent_journal_ref_cannot_hide_an_older_stale_receipt(tmp_path, git_rows, monkeypatch):
    linked = git_row("d", freshness="drifted")
    git_rows.append(linked)
    monkeypatch.setattr(experience, "recent_journals", lambda *args, **kwargs: [{
        "taskId": "journal-1", "purpose": "Prior observation", "events": [
            {"text": f"AUTO:committed={linked['sha']}"},
            {"text": "Later unresolved receipt", "refs": ["commit:" + "f" * 40]},
        ],
    }])

    result = experience.recall(tmp_path)

    journal = next(row for row in result["entries"] if row["source"] == "journal")
    assert journal["commit"] == linked["sha"]
    assert journal["sourceFreshness"] == "drifted"


def test_verified_regression_and_tool_reuse_signals_are_compact(tmp_path, git_rows):
    row = git_row("a")
    row["trailers"] = {
        "Failed-Approach": ["reread every skill"],
        "Pattern": ["reuse fresh pack"],
        "Acceptance": ["verified-by-pytest"],
    }
    row["journal"] = {"result": "verified"}
    git_rows.append(row)

    result = experience.recall(tmp_path, targets="src/retriever.py")
    line = experience.format_compact_digest(result, 250)

    assert result["entries"][0]["verified"] is True
    assert result["entries"][0]["pitfall"] == "reread every skill"
    assert result["entries"][0]["reuse"] == "reuse fresh pack"
    assert line.startswith("[git:current:verified]")
    assert "pitfall=reread every skill" in line
    assert "reuse=reuse fresh pack" in line


def test_stale_rows_do_not_advertise_verified_signals(tmp_path, git_rows):
    row = git_row("a", freshness="drifted")
    row["trailers"] = {
        "Failed-Approach": ["reread every skill"],
        "Pattern": ["reuse fresh pack"],
        "Acceptance": ["verified-by-pytest"],
    }
    row["journal"] = {"result": "verified"}
    git_rows.append(row)

    result = experience.recall(tmp_path, targets="src/retriever.py")
    line = experience.format_compact_digest(result, 250)

    assert line.startswith("[git:drifted]")
    assert "verified" not in line
    assert "pitfall=" not in line
    assert "reuse=" not in line


@pytest.mark.parametrize("acceptance", ["unverified", "not verified", "verification failed", "PARTIAL"])
def test_negative_acceptance_words_do_not_mark_rows_verified(tmp_path, git_rows, acceptance):
    row = git_row("a")
    row["trailers"] = {"Acceptance": [acceptance]}
    git_rows.append(row)

    result = experience.recall(tmp_path, targets="src/retriever.py")

    assert "verified" not in result["entries"][0]
    assert experience.format_compact_digest(result).startswith("[git:current]")


def test_journal_scanner_diagnostic_stderr_does_not_pollute_recall(tmp_path, git_rows, monkeypatch, capsys):
    def noisy_journals(*args, **kwargs):
        print('{"schemaVersion":"awx.codex-diagnostic.v1"}', file=sys.stderr)
        return iter(())

    monkeypatch.setattr(experience, "recent_journals", noisy_journals)
    experience.recall(tmp_path, targets="src/retriever.py")

    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("phrase", ["fixture not passed", "never passed", "not green", "never verified"])
def test_negated_pass_phrases_never_mark_rows_verified(tmp_path, git_rows, phrase):
    row = git_row("a")
    row["trailers"] = {"Acceptance": [phrase]}
    git_rows.append(row)

    result = experience.recall(tmp_path, targets="src/retriever.py")

    assert "verified" not in result["entries"][0]


def test_dedupe_provenance_collapses_same_commit_summaries_and_ranks_verified_first(tmp_path, git_rows, monkeypatch):
    sha_a = "a" * 40
    sha_b = "b" * 40
    verified_row = git_row("a", day=1)
    verified_row["trailers"] = {"Acceptance": ["verified-by-pytest"]}
    unverified_newer = git_row("b", day=2)
    git_rows.extend([verified_row, unverified_newer])
    monkeypatch.setattr(experience, "recent_journals", lambda *args, **kwargs: [{
        "taskId": "jrn-a",
        "purpose": "Repair retrieval journal copy",
        "result": "verified",
        "events": [{"text": f"AUTO:committed={sha_a}"}],
        "plannedScope": ["src/retriever.py"],
        "updatedAtUtc": "2026-01-03T00:00:00+00:00",
    }])
    write_memsync(tmp_path, "Repair retrieval memsync copy", commits=[sha_a])

    deduped = experience.recall(tmp_path, targets="src/retriever.py", dedupe_provenance=True)
    assert [r["ref"] for r in deduped["entries"]] == [sha_a, sha_b]
    assert deduped["entries"][0]["dedupCollapsedCount"] == 2


def test_catalog_federation_preserves_distinct_commitless_entries_and_warnings(tmp_path, git_rows):
    cat_dir = tmp_path / "docs" / "kb"
    cat_dir.mkdir(parents=True)
    (cat_dir / "historical-dev-knowledge-catalog.json").write_text(
        json.dumps({
            "schemaVersion": "awx.dev-knowledge-catalog.v1",
            "entries": [
                {
                    "id": "HK-DOC-ONE",
                    "title": "BM25 defer rationale one",
                    "period": "2026-12",
                    "domain": "retrieval",
                    "validityClass": "IMMEDIATE_REUSE",
                    "reliabilityTier": "test-verified",
                    "wasPreviouslyLoaded": False,
                    "decision": "conditional-off",
                    "summary": "Dense MRR 0.8161 vs RRF 0.6964",
                    "rationale": "Replay check",
                    "reuseGuidance": "Keep dense default",
                    "keywords": ["bm25", "dense", "rrf"],
                    "provenance": {"commits": [], "branches": ["main"], "reports": [], "journals": [], "rationaleLedgerIds": []},
                    "sourceBindings": [],
                    "quantitativeMetrics": [],
                },
                {
                    "id": "HK-DOC-TWO",
                    "title": "BM25 sparse guard two",
                    "period": "2026-12",
                    "domain": "retrieval",
                    "validityClass": "IMMEDIATE_REUSE",
                    "reliabilityTier": "test-verified",
                    "wasPreviouslyLoaded": False,
                    "decision": "adopted",
                    "summary": "Separate BM25 flag scope",
                    "rationale": "Avoid drift",
                    "reuseGuidance": "Check flags",
                    "keywords": ["bm25", "sparse"],
                    "provenance": {"commits": [], "branches": ["main"], "reports": [], "journals": [], "rationaleLedgerIds": []},
                    "sourceBindings": [],
                    "quantitativeMetrics": [],
                },
            ],
        }),
        encoding="utf-8",
    )
    res = experience.recall(tmp_path, ask="bm25", limit=5, max_bytes=1500, dedupe_provenance=True)
    refs = [r["ref"] for r in res["entries"]]
    assert "HK-DOC-ONE" in refs and "HK-DOC-TWO" in refs


