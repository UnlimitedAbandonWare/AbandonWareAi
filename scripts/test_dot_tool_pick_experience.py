"""Keep Git experience lookup and authorized commit preparation distinct."""
from pathlib import Path

import pytest

from scripts import dot_tool_pick as picker


@pytest.mark.parametrize(("ask", "intent", "command"), [
    ("experience recall", "git-experience-recall", "git_experience_recall.py"),
    ("prior commit lookup", "git-experience-recall", "git_experience_recall.py"),
    ("pitfall check", "git-experience-recall", "git_experience_recall.py"),
    ("codex_git_inspect.py commit-experience", "commit-experience", "codex_git_inspect.py commit-experience"),
    ("git commit with experience trailers", "git-experience-trailers", "agent_git_vibe_commit.py"),
])
def test_experience_routes_are_specific(monkeypatch, ask, intent, command):
    monkeypatch.setattr(picker, "_uaw_reweight", lambda _root, scored, **_: (scored, None))
    result = picker.pick(Path(__file__).resolve().parents[1], ask)
    assert result["intent"] == intent
    assert command in result["primaryCommand"]
    assert result["executionStatus"] == "NOT_RUN"
    if intent == "git-experience-trailers":
        assert "--message-file" in result["primaryCommand"]
        assert "--dry-run" in result["primaryCommand"]


def test_missing_optional_recall_is_disclosed_at_pick(monkeypatch):
    monkeypatch.setattr(picker, "_uaw_reweight", lambda _root, scored, **_: (scored, None))
    result = picker.pick(picker.DEFAULT_ROOT / "__missing_experience_fixture__", "git_experience_recall.py")
    assert result["missingPaths"] == ["scripts/git_experience_recall.py"]
    assert result["preflight"]["reason"] == "primary-missing"
    assert not result["verifiedExisting"]
