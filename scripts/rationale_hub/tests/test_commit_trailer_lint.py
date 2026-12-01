# -*- coding: utf-8 -*-
"""pytest -q scripts/rationale_hub/tests/test_commit_trailer_lint.py

CLI-contract tests for commit_trailer_lint.py: a non-blocking lint that checks
a --message-file for the rationale trailers (이유:/Why:, Agent:, Brief:) before
agent_git_vibe_commit.py consumes it.  exit 0 = OK, 1 = WARN/ERROR; stdout is
exactly one JSON line; the linter itself never calls git and never blocks.
"""
import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

HUB = Path(__file__).resolve().parents[1]
LINT = HUB / "commit_trailer_lint.py"


def run_lint(path):
    r = subprocess.run(
        [sys.executable, "-B", str(LINT), str(path)],
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    out = r.stdout.strip()
    assert "\n" not in out, "stdout must be exactly one JSON line"
    return r.returncode, json.loads(out), r.stdout


def write_msg(tmp_path, text, name="COMMIT_EDITMSG"):
    p = tmp_path / name
    p.write_bytes(text.encode("utf-8"))
    return p


GOOD = "린터 규칙을 고친다\n\n이유: 린터가 이유 트레일러를 못 읽어 커밋이 누락됐다\n\nAgent: devin\nBrief: rat-d05\n"


def test_ok_korean_reason(tmp_path):
    rc, res, _ = run_lint(write_msg(tmp_path, GOOD))
    assert rc == 0 and res["verdict"] == "OK" and res["exit"] == 0
    assert res["problems"] == []


def test_ok_english_why_trailer(tmp_path):
    msg = "fix lint regex\n\nWhy: the trailer parser skipped lowercase why\nAgent: codex\nBrief: rat-d05\n"
    rc, res, _ = run_lint(write_msg(tmp_path, msg))
    assert rc == 0 and res["verdict"] == "OK"


def test_missing_reason_warns(tmp_path):
    msg = "fix lint regex\n\nAgent: devin\nBrief: rat-d05\n"
    rc, res, _ = run_lint(write_msg(tmp_path, msg))
    assert rc == 1 and res["verdict"] == "WARN" and "why-missing" in res["problems"]


def test_short_reason_warns(tmp_path):
    msg = "fix lint regex\n\n이유: 짧음\nAgent: devin\nBrief: rat-d05\n"
    rc, res, _ = run_lint(write_msg(tmp_path, msg))
    assert rc == 1 and "why-short" in res["problems"]


def test_reason_repeating_subject_warns(tmp_path):
    msg = "fix lint regex\n\n이유: fix lint regex\nAgent: devin\nBrief: rat-d05\n"
    rc, res, _ = run_lint(write_msg(tmp_path, msg))
    assert rc == 1 and "why-repeats-subject" in res["problems"]


def test_inferred_reason_repeating_subject_warns(tmp_path):
    msg = "fix lint regex\n\nWhy: (추정) fix lint regex\nAgent: devin\nBrief: rat-d05\n"
    rc, res, _ = run_lint(write_msg(tmp_path, msg))
    assert rc == 1 and "why-repeats-subject" in res["problems"]


def test_missing_agent_warns(tmp_path):
    msg = "fix lint regex\n\n이유: 트레일러 규칙이 누락돼 수동 커밋이 새어 나갔다\nBrief: rat-d05\n"
    rc, res, _ = run_lint(write_msg(tmp_path, msg))
    assert rc == 1 and "agent-missing" in res["problems"]


def test_missing_brief_warns(tmp_path):
    msg = "fix lint regex\n\n이유: 트레일러 규칙이 누락돼 수동 커밋이 새어 나갔다\nAgent: devin\n"
    rc, res, _ = run_lint(write_msg(tmp_path, msg))
    assert rc == 1 and "brief-missing" in res["problems"]


def test_secret_is_error_and_never_echoed(tmp_path):
    key = "AKIAIOSFODNN7EXAMPLE"
    msg = f"add creds\n\n이유: 테스트 자격 증명을 붙여넣었다 {key}\nAgent: devin\nBrief: rat-d05\n"
    rc, res, raw = run_lint(write_msg(tmp_path, msg))
    assert rc == 1 and res["verdict"] == "ERROR"
    assert any(p.startswith("secret:") for p in res["problems"])
    assert key not in raw, "raw secret must never appear in the JSON output"


def test_empty_file_warns(tmp_path):
    rc, res, _ = run_lint(write_msg(tmp_path, ""))
    assert rc == 1 and res["verdict"] == "WARN"
    assert {"why-missing", "agent-missing", "brief-missing"} <= set(res["problems"])


def test_crlf_message_ok(tmp_path):
    msg = GOOD.replace("\n", "\r\n")
    rc, res, _ = run_lint(write_msg(tmp_path, msg))
    assert rc == 0 and res["verdict"] == "OK"


def test_mixed_korean_english_ok(tmp_path):
    msg = "린터 regex 수정\n\nWhy: trailer parser skipped 한글 reason lines\nAgent: devin\nBrief: rat-d05\n"
    rc, res, _ = run_lint(write_msg(tmp_path, msg))
    assert rc == 0 and res["verdict"] == "OK"


def test_missing_file_errors(tmp_path):
    rc, res, _ = run_lint(tmp_path / "does-not-exist.txt")
    assert rc == 1 and res["verdict"] == "ERROR" and "file-missing" in res["problems"]


def test_lint_text_pure_function():
    sys.path.insert(0, str(HUB))
    sys.modules.pop("commit_trailer_lint", None)
    mod = importlib.import_module("commit_trailer_lint")
    res = mod.lint_text(GOOD, sha12="x")
    assert res["verdict"] == "OK" and res["checks"]["why"]["len"] >= 10
    res = mod.lint_text("subj only\n", sha12="x")
    assert res["verdict"] == "WARN" and "why-missing" in res["problems"]
