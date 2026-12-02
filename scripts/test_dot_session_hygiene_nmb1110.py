#!/usr/bin/env python3
"""test_dot_session_hygiene_nmb1110.py — 결함 은폐(swallowed failure) 탐지 테스트.

nmb-d01-dot-session-hygiene: 삼킨 예외가 stderr `[NMB]` 한 줄과
scan() 결과의 warnings 필드로 위로 보이는지 단언한다.
실행: python -B -m pytest scripts/test_dot_session_hygiene_nmb1110.py -q
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "dot_session_hygiene.py"

spec = importlib.util.spec_from_file_location("dot_session_hygiene", SCRIPT)
dsh = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = dsh
spec.loader.exec_module(dsh)


@pytest.fixture()
def roots(tmp_path, monkeypatch):
    dirs = {}
    for key, name in [
        ("DOT_HYGIENE_SESSIONS_ROOT", "sessions"),
        ("DOT_HYGIENE_CODEX_DOCS", "docs"),
        ("DOT_HYGIENE_DOWNLOADS", "downloads"),
        ("DOT_HYGIENE_AGENT_PROMPTS", "prompts"),
        ("DOT_HYGIENE_SKILLS_ROOT", "skills"),
        ("DOT_HYGIENE_SCRIPTS_ROOT", "scripts"),
        ("DOT_HYGIENE_HANDOFF_ROOT", "handoff"),
    ]:
        d = tmp_path / name
        d.mkdir()
        monkeypatch.setenv(key, str(d))
        dirs[name] = d
    return dirs


def test_bad_threshold_env_warns(roots, monkeypatch, capsys):
    """B: 잘못된 DOT_HYGIENE_NEAR_MB 값이 조용히 기본값으로 떨어지면 안 된다."""
    monkeypatch.setenv("DOT_HYGIENE_NEAR_MB", "bogus")
    res = dsh.scan(1.0)
    warnings = res.get("warnings", [])
    assert any("near_threshold" in w for w in warnings), \
        "invalid DOT_HYGIENE_NEAR_MB silently fell back to default"
    assert "[NMB]" in capsys.readouterr().err


def test_unreadable_rollout_warns(roots, monkeypatch, capsys):
    """B: rollout 파일 읽기 실패가 창 안 파일을 조용히 건너뛰면 안 된다."""
    sess = roots["sessions"] / "2026" / "11" / "10"
    sess.mkdir(parents=True)
    (sess / "rollout-x.jsonl").write_bytes(b'{"x":1}\n' + b"y" * 2048)
    real_open = Path.open

    def boom(self, *a, **k):
        if self.name.startswith("rollout-"):
            raise OSError("simulated read failure")
        return real_open(self, *a, **k)

    monkeypatch.setattr(Path, "open", boom)
    res = dsh.scan(1.0)
    warnings = res.get("warnings", [])
    assert any("read_rollout_head" in w or "scan_bare_auto" in w
               for w in warnings), "unreadable rollout was skipped silently"


def test_corrupt_journal_warns(roots, monkeypatch, capsys):
    """B: 파손된 journal.json 이 조용히 건너뛰어지면 STALE 판정이 은폐된다."""
    sk = roots["skills"] / "demo1-z-assist-20200101"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text(
        "---\nname: z\nretire_after: 2099-01-01\n---\n", encoding="utf-8")
    jdir = roots["handoff"] / "x" / "j1"
    jdir.mkdir(parents=True)
    (jdir / "journal.json").write_text("{not json", encoding="utf-8")
    res = dsh.scan(1.0)
    warnings = res.get("warnings", [])
    assert any("_ledger_closed" in w for w in warnings), \
        "corrupt journal.json was skipped silently"
