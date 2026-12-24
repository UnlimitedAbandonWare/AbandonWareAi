"""Same-commit summaries must retain their own freshness and score."""

import pytest

from scripts.git_experience_recall import _dedupe_ranked_by_root


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("freshness", ["drifted", "current"])
def test_representative_cannot_borrow_another_rows_rank(reverse, freshness):
    root = {"commit": "a" * 40, "verified": True}
    git = ((3, 2, 1, 1, 1), dict(root, source="git", sourceFreshness="current"))
    catalog = ((3 if freshness == "current" else 1, 1, 1, 1, 0),
               dict(root, source="knowledge-catalog", sourceFreshness=freshness))
    ranked = [catalog, git] if reverse else [git, catalog]
    score, row = catalog if freshness == "current" else git
    assert _dedupe_ranked_by_root(ranked) == [(score, dict(row, dedupCollapsedCount=1))]
    assert all("dedupCollapsedCount" not in original for _, original in ranked)


def test_same_commit_retains_distinct_patch_evidence_and_own_freshness():
    common = {"commit": "a" * 40, "source": "knowledge-catalog"}
    first = dict(common, ref="first", decision="Keep the Git trailer block",
                 paths=["scripts/git_conditional_push.py"], sourceFreshness="current")
    second = dict(common, ref="second", decision="Retain unfinished journals",
                  paths=["scripts/dev_knowledge_catalog.py"], sourceFreshness="drifted")
    duplicate = dict(second, source="journal", ref="echo")
    [(score, row)] = _dedupe_ranked_by_root([
        ((3, 1), first), ((1, 2), second), ((1, 1), duplicate),
    ])
    assert score == (3, 1)
    assert row["ref"] == "first"
    assert row["relatedEvidence"] == [second]
    assert row["dedupCollapsedCount"] == 1
