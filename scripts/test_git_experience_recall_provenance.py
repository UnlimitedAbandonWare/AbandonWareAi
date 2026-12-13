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
