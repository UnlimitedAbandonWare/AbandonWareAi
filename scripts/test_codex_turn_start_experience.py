"""Exercise scoped Git experience recall without reading Git history."""
import io
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import codex_turn_start_cli as cli


@pytest.fixture(autouse=True)
def isolate_startup_checks(monkeypatch):
    for name in ("preflight", "scope_lease", "cockpit", "memsync", "checkpoint", "model_stamina"):
        monkeypatch.setattr(cli, f"check_{name}", lambda *args, **_kwargs: {"status": "ok"})


@pytest.mark.parametrize(("flags", "ask", "targets"), [
    (["--ask", "prior fix"], "prior fix", []),
    (["--target", "a.py, b.py", "--target", "c.py"], None, ["a.py", "b.py", "c.py"]),
])
def test_scoped_recall_in_json_and_codemode(monkeypatch, capsys, flags, ask, targets):
    digest = {"matches": [{"commitSha": "a" * 40, "lesson": "한글"}]}
    recall = Mock(return_value=digest)
    load = Mock(return_value=SimpleNamespace(recall=recall))
    monkeypatch.setattr(cli, "_mod", load)
    assert cli.main(["--json", *flags]) == 0
    report = json.loads(capsys.readouterr().out)
    load.assert_called_once_with("git_experience_recall")
    recall.assert_called_once_with(cli._SCRIPT_DIR.parent, ask=ask, targets=targets, limit=3, max_bytes=900)
    assert report["gitExperience"] == digest
    output = cli.render_for_codemode(report)
    assert "\nexp=" in output
    assert "a" * 40 in output
    assert len((output.replace("\n", "\r\n") + "\r\n").encode("utf-8")) <= cli.CODEMODE_MAX_BYTES


def test_no_scope_skips_optional_import(monkeypatch):
    load = Mock()
    monkeypatch.setattr(cli, "_mod", load)
    report = cli.collect_report(cli.build_parser().parse_args([]))
    load.assert_not_called()
    assert "gitExperience" not in report


@pytest.mark.parametrize("ask, targets", [
    ("좋은 아침", []),
    ("커밋 메시지 문안만 써줘", ["src/tool.py"]),
])
def test_unrelated_question_and_draft_do_not_query_history(monkeypatch, ask, targets):
    from scripts.git_experience_recall import startup_recall_needed

    recall = Mock()
    monkeypatch.setattr(cli, "_mod", lambda name: SimpleNamespace(
        startup_recall_needed=startup_recall_needed, recall=recall))
    assert cli.check_git_experience(cli._SCRIPT_DIR.parent, ask, targets) is None
    recall.assert_not_called()


@pytest.mark.parametrize("mode", ["missing", "import-error", "recall-error", "over-budget", "invalid"])
def test_unavailable_or_invalid_recall_is_omitted(monkeypatch, mode):
    recall = Mock(return_value={"matches": ["한" * 300]})
    load = Mock(return_value=SimpleNamespace(recall=recall))
    if mode == "missing":
        load.return_value = None
    elif mode == "import-error":
        load.side_effect = ImportError("unavailable")
    elif mode == "recall-error":
        recall.side_effect = OSError("unavailable")
    elif mode == "invalid":
        recall.return_value = {"matches": object()}
    monkeypatch.setattr(cli, "_mod", load)
    report = cli.collect_report(cli.build_parser().parse_args(["--ask", "previous fix"]))
    assert "gitExperience" not in report
    assert "\nexp=" not in cli.render_for_codemode(report)


def test_codemode_keeps_existing_lines_if_exp_would_exceed_byte_cap(monkeypatch):
    args = cli.build_parser().parse_args([])
    report = cli.collect_report(args)
    base = cli.render_for_codemode(report)
    monkeypatch.setattr(cli, "CODEMODE_MAX_BYTES", len(base.encode("utf-8")) + 10)
    report["gitExperience"] = {"matches": ["한글"]}
    assert cli.render_for_codemode(report) == base
    assert cli.HOOK_CONTEXT_MAX_BYTES == 1100


def test_codemode_stdout_counts_internal_and_trailing_crlf(monkeypatch):
    report = cli.collect_report(cli.build_parser().parse_args([]))
    base = cli.render_for_codemode(report)
    room = cli.CODEMODE_MAX_BYTES - 2 - len((base + "\nwarns=한").encode("utf-8"))
    report["warnChecks"] = ["한" + "x" * room]
    monkeypatch.setattr(cli, "collect_report", lambda args: report)

    raw = io.BytesIO()
    with io.TextIOWrapper(raw, encoding="utf-8", newline="\r\n") as stdout:
        with monkeypatch.context() as patch:
            patch.setattr(cli.sys, "stdout", stdout)
            assert cli.main(["--for-codemode"]) == 0
        stdout.flush()
        output = raw.getvalue()

    assert output == (base.replace("\n", "\r\n") + "\r\n").encode("utf-8")
    assert len(output) <= cli.CODEMODE_MAX_BYTES
