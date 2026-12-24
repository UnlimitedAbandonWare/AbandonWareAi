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
    assert line.startswith("[git:current:reported]")
    assert result["entries"][0]["verificationScope"] == "historical-report"
    assert "pitfall=reread every skill" in line
    assert "reuse=reuse fresh pack" in line


def test_stale_rows_do_not_advertise_verified_signals(tmp_path, git_rows):
    row = git_row("a", freshness="drifted")
    row["trailers"] = {
        "Failed-Approach": ["reread every skill"],
        "Pattern": ["reuse fresh pack"],
        "Decision": ["Keep the previous parser boundary"],
        "Follow-Up": ["Recheck the prior test fixture"],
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
    assert "Keep the previous parser boundary" not in line
    assert "Recheck the prior test fixture" not in line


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


def test_catalog_bound_answer_uses_no_git_history(tmp_path, monkeypatch):
    catalog = {"status": "ok", "entries": [{
        "id": "HK-TASK-ONE", "title": "Why the trailer repair was needed",
        "summary": "Git reads the final trailer block",
        "sourceFreshness": "current", "validityClass": "IMMEDIATE_REUSE",
        "identifierMatch": "exact", "score": 75, "reports": ["docs/fixture.md"],
        "commits": ["a" * 40], "revalidateWhen": "Git parser changes",
    }]}
    monkeypatch.setattr(experience.inspect_git, "commit_experience",
                        lambda *a, **k: pytest.fail("catalog answer must not scan Git"))
    result = experience.recall(tmp_path, ask="HK-TASK-ONE", catalog_result=catalog)
    assert result["entries"][0]["ref"] == "HK-TASK-ONE"
    assert result["entries"][0]["commit"] == "a" * 40
    assert result["entries"][0]["followUp"] == "Git parser changes"


def test_bound_commit_lookup_does_not_search_subject_for_sha(tmp_path, monkeypatch):
    row = git_row("a")
    calls = []

    def lookup(root, **kwargs):
        calls.append(kwargs)
        return [row]

    monkeypatch.setattr(experience.inspect_git, "commit_experience", lookup)
    result = experience.recall(tmp_path, ask=f"커밋 {'a' * 40} 내용")
    assert result["entries"][0]["ref"] == "a" * 40
    assert calls == [{"revision": "a" * 40, "limit": 1}]


@pytest.mark.parametrize("status", (
    "legacy-candidate", "projection-unconfirmed", "conflicting-trailers",
    "snapshot-source-head", "direct-journal-unconfirmed",
))
def test_unconfirmed_link_does_not_verify_a_trailer_claim(status):
    commit = dict(git_row("a"), taskLinkStatus=status, taskId="TASK-1",
                  trailers={"Acceptance": ["PASS"]}, journal={"result": "verified"})
    row, _, _ = experience._git_row(commit)
    assert row.get("verified") is not True
    assert row.get("taskId") is None
    assert row.get("verificationScope") == "unconfirmed-claim"


@pytest.mark.parametrize("ask", (
    "저번에 왜 고쳤고 어디까지 검증했지?", "저번에 바꾼 parser 수정 지금도 살아 있어?",
    "지난 변경에서 어떤 검사만 남았지?", "이전 패치의 남은 테스트를 알려줘",
))
def test_startup_recognizes_previous_edit_checks(ask):
    assert experience.startup_recall_needed(ask, [])


@pytest.mark.parametrize("ask", (
    "이번 변경에서 어떤 검사만 남았지?", "지난 일정에서 어떤 검사만 남았지?",
))
def test_startup_leaves_current_or_unrelated_remaining_checks_alone(ask):
    assert not experience.startup_recall_needed(ask, [])


def test_scope_revalidation_selects_changed_dependencies_of_a_matched_anchor():
    cat = {"status": "ok", "entries": [{
        "score": 77, "sourceFreshness": "drifted",
        "sourceBindings": [{"path": "src/parser.py"}],
        "driftedPaths": ["src/parser_options.py"],
    }]}
    assert experience._drift_lookup_paths(cat, ["src/parser.py"]) == ["src/parser_options.py"]
    assert experience._drift_lookup_paths(cat, ["other/parser.py"]) == []
    cat["entries"].append({**cat["entries"][0], "driftedPaths": ["src/another_dependency.py"]})
    assert experience._drift_lookup_paths(cat, ["src/parser.py"]) == []


def test_scoped_catalog_decision_precedes_incidental_text_matches(tmp_path, git_rows):
    git_rows.extend([
        git_row("a", summary="Update parser presentation", path="docs/presentation.md"),
        git_row("b", summary="Repair parser error", freshness="drifted"),
    ])
    cat = {"status": "ok", "entries": [{
        "id": "TASK-1", "title": "Parser error quarantine", "sourceFreshness": "drifted",
        "sourceBindings": [{"path": "src/retriever.py"}], "score": 67,
        "reports": ["docs/parser_proof.md"], "reuseGuidance": "Recheck options before reuse",
    }]}
    result = experience.recall(tmp_path, ask="parser error quarantine", targets=["src/retriever.py"],
                               catalog_result=cat, force_git=True)
    assert result["entries"][0]["ref"] == "TASK-1"
    assert result["entries"][0]["sourceFreshness"] == "drifted"
    assert not result["entries"][0].get("verified")


def test_git_preserves_decision_rejected_attempt_and_next_check(tmp_path, git_rows):
    row = git_row("a")
    row["trailers"] = {
        "Decision": ["Keep the final trailer block together"],
        "Failed-Approach": ["Separate block loses Task-Id"],
        "Report-Ref": ["docs/proof.md"],
        "Follow-Up": ["Recheck source and projection blobs"],
        "Acceptance": ["Fixture passed"], "Metric-Delta": ["4/4 Git 2.53 fixture"],
    }
    git_rows.append(row)
    result = experience.recall(tmp_path, targets="src/retriever.py")["entries"][0]
    assert result["decision"] == row["trailers"]["Decision"][0]
    assert result["reports"] == ["docs/proof.md"]
    assert result["followUp"] == row["trailers"]["Follow-Up"][0]
    assert result["pitfall"] == row["trailers"]["Failed-Approach"][0]
    assert result["verificationScope"] == "historical-report"
    assert "Metric-Delta: 4/4 Git 2.53 fixture" in result["details"]


@pytest.mark.parametrize("budget", [900, 650])
def test_bounded_git_recall_preserves_complete_reported_metric(tmp_path, git_rows, budget):
    metric = "7/8 to 8/8 on the same Korean fixture, on Git 2.53 before cache warm-up"
    commit = dict(git_row("a"), taskLinkStatus="projection-matched", sourceCommit="b" * 40)
    commit["trailers"] = {
        "Failed-Approach": ["x" * 280, "y" * 280],
        "Decision": ["Keep the inspected parser scope"],
        "Follow-Up": ["Recheck the cold cache fixture"],
        "Metric-Delta": [metric],
    }
    git_rows.append(commit)
    result = experience.recall(tmp_path, targets=["src/retriever.py"], max_bytes=budget)
    [row] = result["entries"]
    encoded = json.dumps(result, ensure_ascii=False)
    assert len(encoded.encode("utf-8")) <= budget
    assert row["ref"] == commit["sha"]
    assert row["sourceCommit"] == commit["sourceCommit"]
    assert row["decision"] == commit["trailers"]["Decision"][0]
    assert row["followUp"] == commit["trailers"]["Follow-Up"][0]
    compact = experience.format_compact_digest(result, 900)
    if budget == 900:
        assert row["metricDeltas"] == [metric]
        assert metric in compact
        smaller = experience.format_compact_digest(result, len(compact.encode("utf-8")) - 8)
        assert "7/8 to 8/8" not in smaller
    else:
        assert "metricDeltas" not in row
        assert "7/8 to 8/8" not in encoded


def test_compact_prioritizes_decision_pitfall_and_follow_up_before_summary(tmp_path, git_rows):
    decision = "Keep parser checks in the caller"
    pitfall = "Moving the checks skipped empty input"
    follow_up = "Re-run the empty-input fixture"
    metric = "7/8 to 8/8 on the same Korean fixture"
    summary = "Long explanation of the patch details " * 10
    commit = git_row("a", summary=summary)
    commit["trailers"] = {
        "Decision": [decision], "Failed-Approach": [pitfall],
        "Follow-Up": [follow_up], "Pattern": ["Repeat when callers change"], "Metric-Delta": [metric],
    }
    git_rows.append(commit)
    result = experience.recall(tmp_path, targets=["src/retriever.py"], max_bytes=1500)
    for budget in (180, 900):
        line = experience.format_compact_digest(result, budget)
        assert len(line.encode("utf-8")) <= budget
        assert decision in line and pitfall in line
        assert line.count(follow_up) == 1
        assert line.index(follow_up) < line.index("Long explanation")
        if budget == 900:
            assert metric in line
        else:
            assert "7/8 to 8/8" not in line


def test_git_recall_omits_unconfirmed_or_potentially_clipped_metrics(git_rows):
    metric = "7/8 to 8/8 on the same fixture"
    unconfirmed = dict(git_row("a"), taskLinkStatus="projection-unconfirmed",
                       trailers={"Metric-Delta": [metric]})
    clipped = dict(git_row("b"), taskLinkStatus="projection-matched",
                   trailers={"Metric-Delta": [metric.ljust(320, "X")]})
    for commit in (unconfirmed, clipped):
        row, notes, _ = experience._git_row(commit)
        assert "metricDeltas" not in row
        assert not any(metric in note for note in notes)


def test_target_freshness_is_scoped_separately_from_commit(tmp_path, git_rows):
    row = git_row("a", freshness="drifted")
    row["changedFiles"].append("src/other.py")
    row["pathFreshness"] = {"src/retriever.py": "current", "src/other.py": "drifted"}
    git_rows.append(row)
    [evidence] = experience.recall(tmp_path, targets=["src/retriever.py"])["entries"]
    assert evidence["sourceFreshness"] == "drifted"
    assert evidence["targetFreshness"] == "current"
    assert not evidence.get("verified")


