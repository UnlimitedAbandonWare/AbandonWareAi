"""Synthetic run receipts for the read-only Codex outcome analyzer."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "codex_run_outcomes.py"
SPEC = importlib.util.spec_from_file_location("codex_run_outcomes", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
outcomes = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(outcomes)


def _write_run(root, name, *, meta, args, exit_code, message, event_times):
    run = root / name
    run.mkdir()
    for filename, value in (("meta.json", meta), ("codex_args.json", args)):
        (run / filename).write_text(json.dumps(value), encoding="utf-8")
    (run / "last_message.md").write_text(message, encoding="utf-8")
    (run / "events.jsonl").write_text(
        "".join(
            json.dumps({"timestamp": stamp, "type": "synthetic"}) + "\n"
            for stamp in event_times
        ),
        encoding="utf-8",
    )
    if exit_code is not None:
        (run / "exit_code.txt").write_text(f"{exit_code}\n", encoding="utf-8")


@pytest.fixture
def runs_root(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    _write_run(
        root,
        "normal",
        meta={
            "startedAt": "2026-11-12T10:00:00Z",
            "finishedAt": "2026-11-12T10:12:30Z",
        },
        args=["exec", "--sandbox", "workspace-write"],
        exit_code=0,
        message="RESULT: PASS - synthetic run\nLOOP_STATE: DONE - checks passed\n",
        event_times=["2026-11-12T09:59:00Z", "2026-11-12T10:20:00Z"],
    )
    _write_run(
        root,
        "partial",
        meta={
            "started_at": "2026-11-12T11:00:00+09:00",
            "finished_at": "2026-11-12T11:03:45+09:00",
        },
        args=["exec", "-s", "read-only"],
        exit_code=0,
        message=(
            "RESULT: PARTIAL - synthetic run\n"
            "LOOP_STATE: CONTINUE - next milestone\n"
        ),
        event_times=["2026-11-12T02:00:00Z", "2026-11-12T02:03:45Z"],
    )
    _write_run(
        root,
        "missing-exit",
        meta={},
        args=["exec", "--sandbox=workspace-write"],
        exit_code=None,
        message=(
            "No completion receipt was written.\n"
            "LOOP_STATE: CONTINUE - receipt missing\n"
        ),
        event_times=["2026-11-12T12:00:00Z", "2026-11-12T12:02:00Z"],
    )
    return root


def test_normal_pass_uses_metadata_times(runs_root):
    run = outcomes.analyze_run(runs_root / "normal")

    assert run["result"] == "PASS"
    assert run["exit_code"] == 0
    assert run["loop_state"] == "DONE"
    assert run["sandbox"] == "workspace-write"
    assert run["duration_minutes"] == 12.5
    assert run["started_at"] == "2026-11-12T10:00:00+00:00"
    assert run["ended_at"] == "2026-11-12T10:12:30+00:00"
    assert run["start_source"] == "meta.json:startedAt"
    assert run["end_source"] == "meta.json:finishedAt"
    assert run["first_event_at"] == "2026-11-12T09:59:00+00:00"
    assert run["last_event_at"] == "2026-11-12T10:20:00+00:00"
    assert run["issues"] == []


def test_read_only_partial_normalizes_timezone(runs_root):
    run = outcomes.analyze_run(runs_root / "partial")

    assert run["result"] == "PARTIAL"
    assert run["exit_code"] == 0
    assert run["loop_state"] == "CONTINUE"
    assert run["sandbox"] == "read-only"
    assert run["sandbox_source"] == "codex_args.json:args"
    assert run["duration_minutes"] == 3.75
    assert run["started_at"] == "2026-11-12T02:00:00+00:00"
    assert run["ended_at"] == "2026-11-12T02:03:45+00:00"
    assert run["issues"] == []


def test_missing_exit_remains_unknown_with_event_time_fallback(runs_root):
    run = outcomes.analyze_run(runs_root / "missing-exit")

    assert run["exit_code"] is None
    assert run["result"] is None
    assert run["loop_state"] == "CONTINUE"
    assert run["sandbox"] == "workspace-write"
    assert run["duration_minutes"] == 2.0
    assert run["started_at"] == "2026-11-12T12:00:00+00:00"
    assert run["ended_at"] == "2026-11-12T12:02:00+00:00"
    assert run["start_source"] == "events.jsonl:first_timestamp"
    assert run["end_source"] == "events.jsonl:last_timestamp"
    assert "exit_code.txt:missing_or_unreadable" in run["issues"]


def test_summary_keeps_partial_and_unknown_outcomes_distinct(runs_root):
    runs = outcomes.collect_runs(runs_root, limit=3)
    summary = outcomes.summarize(runs)

    assert {run["run"] for run in runs} == {"normal", "partial", "missing-exit"}
    assert summary["run_count"] == 3
    assert summary["duration_count"] == 3
    assert summary["average_minutes"] == pytest.approx(6.083333)
    assert summary["max_minutes"] == 12.5
    assert summary["read_only_count"] == 1
    assert summary["read_only_percent"] == pytest.approx(33.333333)
    assert summary["partial_count"] == 1
    assert summary["partial_percent"] == pytest.approx(33.333333)
    assert summary["missing_exit_code_count"] == 1
    assert summary["unknown_result_count"] == 1
    assert summary["unknown_sandbox_count"] == 0


def test_cli_writes_reports_without_changing_run_receipts(runs_root):
    before = {path: path.read_bytes() for path in runs_root.rglob("*") if path.is_file()}
    markdown = runs_root.parent / "outcomes.md"
    completed = subprocess.run(
        [
            sys.executable, "-B", str(SCRIPT), "--root", str(runs_root),
            "--limit", "3", "--json", "--md", str(markdown),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    assert report["limit"] == 3
    assert report["summary"]["run_count"] == 3
    assert {run["run"] for run in report["runs"]} == {"normal", "partial", "missing-exit"}
    rendered = markdown.read_text(encoding="utf-8")
    for value in ("normal", "partial", "missing-exit", "PASS", "PARTIAL", "read-only"):
        assert value in rendered
    assert before == {
        path: path.read_bytes() for path in runs_root.rglob("*") if path.is_file()
    }
