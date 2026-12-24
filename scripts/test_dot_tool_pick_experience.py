"""Keep Git experience lookup and authorized commit preparation distinct."""
from pathlib import Path

import pytest

from scripts import dot_tool_pick as picker


@pytest.mark.parametrize(("ask", "intent", "command"), [
    ("experience recall", "git-experience-recall", "git_experience_recall.py"),
    ("커밋한 내용 알려줘", "git-experience-recall", "git_experience_recall.py"),
    ("그때 왜 이 함수를 뺐지", "git-experience-recall", "git_experience_recall.py"),
    ("전에 패치했던 거 보여줘", "git-experience-recall", "git_experience_recall.py"),
    ("지난번에 어디까지 했지", "git-experience-recall", "git_experience_recall.py"),
    ("지금도 그 수정 살아 있나", "git-experience-recall", "git_experience_recall.py"),
    ("저번에 왜 고쳤고 어디까지 검증했지?", "git-experience-recall", "git_experience_recall.py"),
    ("저번에 바꾼 parser 수정 지금도 살아 있어?", "git-experience-recall", "git_experience_recall.py"),
    ("지난 변경에서 어떤 검사만 남았지?", "git-experience-recall", "git_experience_recall.py"),
    ("이전 패치의 남은 테스트를 알려줘", "git-experience-recall", "git_experience_recall.py"),
    ("prior commit lookup", "git-experience-recall", "git_experience_recall.py"),
    ("pitfall check", "git-experience-recall", "git_experience_recall.py"),
    ("비슷한 과거 커밋 교훈 찾아줘", "git-experience-recall", "git_experience_recall.py"),
    ("커밋하지 말고 지난 변경 이력만 확인해줘", "git-experience-recall", "git_experience_recall.py"),
    ("commit history only, do not commit", "git-experience-recall", "git_experience_recall.py"),
    ("Do not commit; inspect commit log.", "git-experience-recall", "git_experience_recall.py"),
    ("커밋하지 말고 과거 커밋 로그만 확인해줘", "git-experience-recall", "git_experience_recall.py"),
    ("review commit history and git auto-commit settings", "git-experience-recall", "git_experience_recall.py"),
    ("Read only: inspect git commit metadata.", "git-experience-recall", "git_experience_recall.py"),
    ("review commit history, then commit owned paths", "conditional-commit", "conditional_local_git.py"),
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


@pytest.mark.parametrize("ask", (
    "이번 변경에서 어떤 검사만 남았지?", "지난 일정에서 어떤 검사만 남았지?",
))
def test_remaining_checks_route_only_with_past_change_context(monkeypatch, ask):
    monkeypatch.setattr(picker, "_uaw_reweight", lambda _root, scored, **_: (scored, None))
    assert picker.pick(picker.DEFAULT_ROOT, ask)["intent"] != "git-experience-recall"


def test_missing_optional_recall_is_disclosed_at_pick(monkeypatch):
    monkeypatch.setattr(picker, "_uaw_reweight", lambda _root, scored, **_: (scored, None))
    result = picker.pick(picker.DEFAULT_ROOT / "__missing_experience_fixture__", "git_experience_recall.py")
    assert result["missingPaths"] == ["scripts/git_experience_recall.py"]
    assert result["preflight"]["reason"] == "primary-missing"
    assert not result["verifiedExisting"]


def test_commit_message_drafting_has_no_tool_routing():
    result = picker.pick(picker.DEFAULT_ROOT, "커밋 메시지 문안만 써줘")
    assert result["executionStatus"] == "NOT_RUN"
    assert not result.get("primaryCommand")


@pytest.mark.parametrize("ask", [
    "Do not git commit", "Do not run git commit.", "Do not perform a git commit.",
    "We must not commit.", "커밋하지 말아줘", "깃 커밋은 하지 마.",
])
def test_commit_denial_does_not_fall_through_to_commit_tool(ask):
    result = picker.pick(picker.DEFAULT_ROOT, ask)
    assert result["executionStatus"] == "NOT_RUN"
    command = result.get("primaryCommand") or ""
    assert "agent_git_vibe_commit.py" not in command
    assert "conditional_local_git.py" not in command


def test_orchestration_router_audit_intent_is_read_only():
    from scripts import demo1_vibe_skill_router as vibe_router

    root = Path(__file__).resolve().parents[1]
    result = vibe_router.resolve(
        vibe_router.load_index(root, vibe_router.DEFAULT_INDEX),
        "design positive reward and tool-router reuse audit",
        root,
    )
    assert result["intent"] == "orchestration-router-audit"
    assert result["primary"] == "session-evidence-analysis"
    assert result["access"] == "read-only"
    assert result["executionStatus"] == "NOT_RUN"


def test_positive_stats_tie_break_only_among_matched_vibe_intents(tmp_path):
    from scripts import demo1_vibe_skill_router as vibe_router

    for skill in ("alpha-skill", "beta-skill", "unmatched-skill"):
        folder = tmp_path / ".agents" / "skills" / skill
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text("---\nname: test\ndescription: test\n---\n", encoding="utf-8")
    index = {
        "intents": [
            {"intent": "alpha", "match": ["samecue"], "primary_skill": "alpha-skill"},
            {"intent": "beta", "match": ["samecue"], "primary_skill": "beta-skill"},
            {"intent": "unmatched", "match": ["othercue"], "primary_skill": "unmatched-skill"},
        ],
        "families": {},
        "fallback": {},
    }
    assert vibe_router.resolve(index, "samecue", tmp_path)["primary"] == "alpha-skill"
    stats = {"skills": {"beta-skill": {"positiveBoost": 9}, "unmatched-skill": {"positiveBoost": 10}}}
    result = vibe_router.resolve(index, "samecue", tmp_path, positive_stats=stats)
    assert result["primary"] == "beta-skill"
    assert result["positiveTieBreak"]["scope"] == "exact-score-tie-only"


def test_session_friction_and_deduped_recall_fallbacks_include_required_flags(monkeypatch):
    monkeypatch.setattr(picker, "_uaw_reweight", lambda _root, scored, **_: (scored, None))
    root = Path(__file__).resolve().parents[1]
    friction = picker.pick(root, "codex_session_friction 마찰 감사")
    assert friction["intent"] == "session-friction-audit"
    assert any("--tool-summary" in cmd and "--incremental" in cmd for cmd in friction["fallbacks"])

    recall_pick = picker.pick(root, "experience recall")
    assert recall_pick["intent"] == "git-experience-recall"
    assert any("--dedupe-provenance" in cmd for cmd in recall_pick["fallbacks"])


def test_codex_memory_handoff_and_conditional_recall_routes(monkeypatch):
    monkeypatch.setattr(picker, "_uaw_reweight", lambda _root, scored, **_: (scored, None))
    root = Path(__file__).resolve().parents[1]

    cond = picker.pick(root, "조건부 기억 검색")
    assert cond["intent"] == "historical-knowledge-recall"
    assert "conditional-recall" in cond["primaryCommand"]

    handoff = picker.pick(root, "Codex Desktop memory handoff and OpenAI ecosystem synergy")
    assert handoff["intent"] == "codex-memory-handoff"
    assert (handoff.get("skill") or {}).get("name") == "demo1-swe21-sol-orchestrator"
    assert "conditional-recall" in handoff["primaryCommand"]
    assert any("orchestra_paste.py" in cmd for cmd in handoff["fallbacks"])

