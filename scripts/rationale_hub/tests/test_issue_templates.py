# -*- coding: utf-8 -*-
"""Tests for issue_templates - GitHub issue/comment body renderers (pure functions).

Covers: daily issue / hourly comment / per-record issue shapes, the 60,000-char
auto-truncation, redaction of secret-pattern values, Korean text, empty inputs.
No network, no gh: renderers must never call rat_core.gh_authenticated or git.
"""
import inspect
import sys

import pytest


@pytest.fixture()
def tpl(hub_env):
    """issue_templates bound to the isolated hub_env rat_core."""
    sys.modules.pop("issue_templates", None)
    import issue_templates
    return issue_templates


def _snap(**over):
    s = {
        "schema": "awx.rationale.v1.hourly",
        "ts": "2026-11-10T11:48:24+09:00",
        "hour": "20261110-11",
        "git": {"branch": "main", "head": "85ed3430", "commits_1h": 0, "commits_24h": 4,
                "with_why_24h": 2, "why_missing_pct_24h": 50.0, "with_note_24h": 4,
                "note_coverage_pct_24h": 100.0, "notes_total": 200,
                "index_lock": {"present": True, "age_h": 12.4, "size": 0}, "ledger_branch": True},
        "backups": {"backups_total": 178, "backups_1h": 8, "backups_24h": 63, "indexed": 180,
                    "why_explicit": 3, "why_config_note": 56, "why_tag_only": 119,
                    "why_missing_all": 2, "why_missing_pct_all": 1.1,
                    "why_missing_24h": 0, "why_missing_pct_24h": 0.0},
        "devin": {"runs_total": 1113, "runs_1h": 22, "runs_24h": 298, "running_now": 9,
                  "exit_codes_24h": {"0": 62, "124": 123}, "verdicts_24h": {"DONE": 32},
                  "failed_24h": 125, "timeout_24h": 123, "timeout_pct_of_finished_24h": 65.8,
                  "avg_minutes_24h": 19.5, "ok_pct_24h": 33.2},
        "codex": {"runs_24h": 85, "runs_1h": 16, "finished_24h": 71, "failed_24h": 0,
                  "avg_minutes_24h": 12.2, "in_tokens_24h": 103308216, "out_tokens_24h": 1786152,
                  "models": {"gpt-6.1-sol": 82}},
        "queues": {"devin_md_open": 413, "devin_cap": 40},
        "live": {"codex_exec": 6, "devin_headless": 21, "free_ram_gb": 20.3},
        "records": {"total": 380, "unsynced": 3, "issues": {"pending": 2, "sent": 0}},
        "tasks": [{"name": "RulecheckAutoLaunch", "state": "Ready", "distinct_runs_seen": 3,
                   "failed_runs_seen": 1, "fail_pct": 33.3, "last_run": "2026-11-10T11:42:42+09:00",
                   "last_result": 1, "last_ok": "", "last_fail": "2026-11-10T11:42:42+09:00", "next": ""}],
        "gh": {"authenticated": False, "reason": "gh_not_logged_in"},
    }
    s.update(over)
    return s


def _rec(**over):
    r = {"schema": "awx.rationale.v1", "id": "RAT-20261110-114000-abc12345",
         "ts": "2026-11-10T11:40:00+09:00", "kind": "commit", "why": "테스트 이유",
         "what": "커밋 주제", "files": ["a.py"], "backup_path": "",
         "agent": "pytest-agent", "session": "pytest", "brief": "",
         "commit": "85ed3430abcd", "inferred": False,
         "why_source": "commit-message", "synced": False}
    r.update(over)
    return r


# ---------------------------------------------------------------- daily issue
def test_daily_issue_returns_title_body_labels(tpl, hub_env):
    core = hub_env[0]
    title, body, labels = tpl.render_daily_issue(_snap(), records=[])
    assert "2026-11-10" in title
    assert labels == list(core.LABELS)
    assert "| 영역 | 지표 | 1h | 24h |" in body
    assert "### 체크리스트" in body
    assert "최근 레코드" in body


def test_daily_empty_snapshot_is_safe(tpl):
    title, body, labels = tpl.render_daily_issue({}, records=[])
    assert isinstance(title, str) and title
    assert "| 영역 | 지표 | 1h | 24h |" in body
    assert "관측된 이상 없음" in body


def test_daily_checklist_flags(tpl):
    title, body, labels = tpl.render_daily_issue(_snap(), records=[])
    assert "index.lock" in body
    assert "gh 미인증" in body
    assert "TIMEOUT" in body
    assert "커밋 이유 누락" in body
    assert "tag-only" in body


def test_daily_recent_records_listed_and_capped(tpl):
    recs = [_rec(id=f"RAT-{i:04d}") for i in range(15)]
    title, body, labels = tpl.render_daily_issue(_snap(), records=recs)
    assert "`RAT-0014`" in body and "`RAT-0005`" in body
    assert "`RAT-0004`" not in body  # only the last 10 shown
    assert "_(이유 미기록)_" not in body  # fixture why is set


def test_daily_lazy_loads_records_from_store(tpl, hub_env):
    core, store = hub_env[0], hub_env[3]
    core.write_record("edit", "레이지 로드 확인용 이유", what="x", files=["z.py"])
    title, body, labels = tpl.render_daily_issue(_snap())  # records=None -> load_records(10)
    assert "레이지 로드 확인용 이유" in body


def test_why_summary_truncated_to_120(tpl):
    rec = _rec(why="가" * 500)
    title, body, labels = tpl.render_daily_issue(_snap(), records=[rec])
    assert body.count("가") <= 200
    assert "…" in body


def test_korean_text_not_escaped(tpl):
    title, body, labels = tpl.render_daily_issue(_snap(), records=[_rec(why="한글 이유입니다")])
    assert "한글 이유입니다" in body
    assert "\\u" not in body


# ---------------------------------------------------------------- secrets
def test_secret_patterns_redacted_everywhere(tpl, hub_env):
    core = hub_env[0]
    akia = "AKIA" + "A" * 16
    sk = "sk-" + "b" * 30
    rec = _rec(why=f"키는 {akia} 이고 {sk} 입니다", what=f"what {sk}")
    title, body, labels = tpl.render_daily_issue(_snap(), records=[rec])
    assert akia not in body and sk not in body
    assert "[REDACTED:" in body
    assert core.scan_clean(body)
    t2, b2, _ = tpl.render_record_issue(rec)
    assert sk not in b2 and sk not in t2
    assert core.scan_clean(b2) and core.scan_clean(t2)


# ---------------------------------------------------------------- truncation
def test_record_issue_body_capped_at_60000(tpl):
    rec = _rec(what="x" * 100_000, why="y" * 100_000)
    title, body, labels = tpl.render_record_issue(rec)
    assert len(body) <= tpl.BODY_MAX
    assert body.endswith("…(절단)")


def test_truncate_helper(tpl):
    long = "z" * 70_000
    out = tpl.truncate(long)
    assert len(out) <= tpl.BODY_MAX
    assert out.endswith("…(절단)")
    assert tpl.truncate("짧은") == "짧은"


# ---------------------------------------------------------------- hourly comment
def test_hourly_comment_shape(tpl):
    recs = [_rec(id="RAT-H1"), _rec(id="RAT-H2", kind="backup", backup_path="x.bak")]
    body = tpl.render_hourly_comment(_snap(), recs)
    assert "20261110-11" in body
    assert "새 레코드 2건" in body
    assert "`RAT-H1`" in body and "`RAT-H2`" in body
    assert "| 영역 | 지표 | 1h | 24h |" in body
    assert isinstance(body, str)


def test_hourly_comment_no_records(tpl):
    body = tpl.render_hourly_comment(_snap(), [])
    assert "새 레코드 0건" in body
    assert "_(없음)_" in body


# ---------------------------------------------------------------- record issue
def test_record_issue_backup_gets_backup_label(tpl):
    rec = _rec(kind="backup", backup_path="a.py.bak-x-20261110", what="pre-edit backup of a.py")
    title, body, labels = tpl.render_record_issue(rec)
    assert "backup" in labels
    assert "a.py.bak-x-20261110" in body
    assert "pre-edit backup of a.py" in title


def test_record_issue_commit_labels(tpl, hub_env):
    core = hub_env[0]
    title, body, labels = tpl.render_record_issue(_rec())
    assert "backup" not in labels
    assert set(labels) <= set(core.LABELS)
    assert "85ed3430abcd" in body
    assert "ledger sync 상태 확인" in body


# ---------------------------------------------------------------- purity
def test_renderers_never_call_gh_or_git(tpl, hub_env, monkeypatch):
    core = hub_env[0]
    monkeypatch.setattr(core, "gh_authenticated",
                        lambda: (_ for _ in ()).throw(AssertionError("gh called")))
    monkeypatch.setattr(core, "git",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("git called")))
    tpl.render_daily_issue(_snap(), records=[_rec()])
    tpl.render_hourly_comment(_snap(), [_rec()])
    tpl.render_record_issue(_rec())
    src = inspect.getsource(tpl)
    assert "import subprocess" not in src
    assert "import requests" not in src and "import urllib" not in src
