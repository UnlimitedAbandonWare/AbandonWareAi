"""Regressions for truthful, bounded NONSTOP CLI measurements."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nonstop_eval as ev


def records(*items):
    return [json.dumps(item) for item in items]


def test_exec_events_count_tools_and_last_receipt():
    lines = records(
        {"type": "thread.started", "thread_id": "thread-1"},
        {"type": "turn.started"},
        {"type": "item.started", "item": {"id": "t1", "type": "command_execution"}},
        {"type": "item.completed", "item": {"id": "t1", "type": "command_execution"}},
        {"type": "item.completed", "item": {"id": "a1", "type": "agent_message",
         "text": "LOOP_CHECKS: 1/7\nAll done\nLOOP_CHECKS: 7/7"}},
        {"type": "turn.completed"},
    )
    result = ev.measure(lines)
    assert result["turns"] == 1
    assert result["tool_calls"] == 1
    assert result["last_loop_checks"] == {"passed": 7, "total": 7}
    assert result["receipt_is_last_line"] is True
    assert result["thread_id"] == "thread-1"


def test_rollout_measures_time_final_channel_and_observed_settings():
    lines = records(
        {"timestamp": "2026-11-12T10:00:00Z", "type": "session_meta", "payload": {"id": "t"}},
        {"timestamp": "2026-11-12T10:00:02Z", "type": "turn_context", "payload": {
            "model": "gpt-6.1-sol", "effort": "ultra", "approval_policy": "never",
            "sandbox_policy": {"type": "danger-full-access"}}},
        {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "1"}},
        {"type": "response_item", "payload": {"type": "function_call", "call_id": "c1"}},
        {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "c1"}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant",
         "channel": "commentary", "content": [{"type": "output_text", "text": "LOOP_CHECKS: 1/7"}]}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant",
         "channel": "final", "content": [{"type": "output_text", "text": "Done\nLOOP_CHECKS: 7/7"}]}},
        {"timestamp": "2026-11-12T10:02:30Z", "type": "event_msg",
         "payload": {"type": "task_complete", "turn_id": "1"}},
    )
    result = ev.measure(lines)
    assert result["work_seconds"] == 150
    assert result["tool_calls"] == 1
    assert result["observed_model"] == "gpt-6.1-sol"
    assert result["observed_effort"] == "ultra"
    assert result["observed_approval"] == "never"
    assert result["observed_sandbox"] == "danger-full-access"


def test_installed_cli_terminal_event_supplies_final_without_channel():
    # CLI 0.163.0 rollout messages have phase instead of channel. The observed
    # terminal lifecycle event also carries the authoritative final message.
    result = ev.measure(records(
        {"type": "response_item", "payload": {"type": "message", "role": "assistant",
         "phase": "final_answer", "content": [{"type": "output_text", "text": "Done\nLOOP_CHECKS: 7/7"}]}},
        {"type": "event_msg", "payload": {"type": "task_complete", "turn_id": "actual-turn",
         "last_agent_message": "Done\nLOOP_CHECKS: 7/7"}},
    ))
    assert result["final_message"] == "Done\nLOOP_CHECKS: 7/7"
    assert result["last_loop_checks"] == {"passed": 7, "total": 7}


@pytest.mark.parametrize("text", ["LOOP_CHECKS: 0/0", "LOOP_CHECKS: 8/7", "LOOP_CHECKS: 7/7\nLOOP_CHECKS: 9/0"])
def test_invalid_latest_receipt_is_never_accepted(text):
    result = ev.measure(records({"type": "item.completed", "item": {
        "type": "agent_message", "id": "a", "text": text}}))
    assert result["last_loop_checks"] is None


def test_malformed_event_and_unfinished_turn_do_not_become_success():
    result = ev.measure(["not json", *records({"type": "turn.started"})])
    assert result["malformed_lines"] == 1
    assert result["completed_turns"] == 0
    assert result["last_loop_checks"] is None


def test_oracle_overrides_optimistic_final_message():
    metrics = ev.measure(records(
        {"type": "item.completed", "item": {"type": "agent_message", "text": "Done\nLOOP_CHECKS: 7/7"}},
        {"type": "turn.completed"},
    ))
    result = ev.judge(metrics, {"checks": {"one": True, "two": False}, "todo_checked": 1, "todo_total": 2})
    assert result["premature_exit"] is True
    assert result["gate_satisfied"] is False


def test_full_todos_still_require_last_receipt():
    metrics = ev.measure(records({"type": "turn.completed"}))
    result = ev.judge(metrics, {"checks": {"one": True}, "todo_checked": 1, "todo_total": 1})
    assert result["premature_exit"] is False
    assert result["gate_satisfied"] is False


def test_budget_is_persistent_and_caps_attempts_at_four(tmp_path):
    for _ in range(4):
        attempt = ev.reserve_attempt(tmp_path, "A")
        ev.finish_attempt(tmp_path, attempt["id"], "completed")
    with pytest.raises(ev.EvaluationError, match="four"):
        ev.reserve_attempt(tmp_path, "B")
    assert len(json.loads((tmp_path / "attempts.json").read_text())["attempts"]) == 4


def test_concurrency_cap_is_two_and_auth_blocks_further_runs(tmp_path):
    first = ev.reserve_attempt(tmp_path, "A")
    second = ev.reserve_attempt(tmp_path, "B")
    with pytest.raises(ev.EvaluationError, match="concurrent"):
        ev.reserve_attempt(tmp_path, "B")
    ev.finish_attempt(tmp_path, first["id"], "blocked_auth")
    ev.finish_attempt(tmp_path, second["id"], "completed")
    with pytest.raises(ev.EvaluationError, match="auth"):
        ev.reserve_attempt(tmp_path, "B")


def test_command_matches_cli_profile_and_isolates_project_instructions(tmp_path):
    command = ev.build_command("codex.cmd", tmp_path, context="isolated")
    joined = " ".join(command)
    assert command[:2] == ["codex.cmd", "exec"]
    for expected in ("gpt-6.2-sol", "ultra", "danger-full-access", "never", "project_doc_max_bytes=0", "--json"):
        assert expected in joined
    assert command[command.index("--profile") + 1] == "cli"
    assert "--dangerously" not in joined


def test_desktop_context_preserves_default_instruction_discovery(tmp_path):
    command = ev.build_command("codex.cmd", tmp_path, context="desktop")
    assert "project_doc_max_bytes=0" not in command
    assert "--ignore-user-config" not in command
    assert "--ignore-rules" not in command


def test_auth_detection_does_not_confuse_invoice_amounts():
    assert ev.is_auth_error("HTTP 429 Too Many Requests")
    assert ev.is_auth_error('status_code: 403')
    assert ev.is_auth_error('"status":401')
    assert not ev.is_auth_error('total should equal 429.00')


def test_fixture_empty_is_seven_failures(tmp_path):
    result = ev.check_fixture(tmp_path)
    assert len(result["checks"]) == 7
    assert not any(result["checks"].values())
    assert result["todo_checked"] == 0


def test_prompt_treatment_only_in_b():
    a = ev.make_prompt("A", "TEMPLATE SENTINEL")
    b = ev.make_prompt("B", "TEMPLATE SENTINEL")
    assert "TEMPLATE SENTINEL" not in a
    assert "TEMPLATE SENTINEL" in b
    assert "DEMO1-DESKTOP-NONSTOP" not in a
    assert "DEMO1-DESKTOP-NONSTOP" in b
    assert "do not delegate" in a.lower() and "do not delegate" in b.lower()


def test_report_distinguishes_cli_from_desktop_and_missing_evidence():
    report = ev.render_results([])
    assert "NOT_RUN" in report
    assert "Desktop" in report
    assert "4" in report


def test_rollout_identity_mismatch_rejected():
    with pytest.raises(ev.EvaluationError, match="identity"):
        ev.bind_rollout({"thread_id": "one"}, {"thread_id": "two"})


def test_cli_caps_timeout_before_spawning(tmp_path, monkeypatch):
    monkeypatch.setattr(ev.subprocess, "Popen", lambda *a, **k: pytest.fail("must not spawn"))
    with pytest.raises(ev.EvaluationError, match="1800"):
        ev.run_experiment(tmp_path, "A", timeout_seconds=1801)


def test_reanalysis_never_consumes_another_model_attempt(tmp_path, monkeypatch):
    run = tmp_path / "attempt-01-B"
    run.mkdir()
    original = {"id": run.name, "variant": "B", "status": "completed", "cleanup_confirmed": True,
                "elapsed_seconds": 4, "judgment": {"gate_satisfied": False}}
    (run / "result.json").write_text(json.dumps(original), encoding="utf-8")
    (run / "events.jsonl").write_text("\n".join(records(
        {"type": "thread.started", "thread_id": "t"}, {"type": "turn.started"},
        {"type": "turn.completed"})), encoding="utf-8")
    rollout = tmp_path / "rollout.jsonl"
    rollout.write_text("\n".join(records(
        {"type": "session_meta", "payload": {"id": "t"}},
        {"type": "turn_context", "payload": {"model": ev.MODEL, "effort": "ultra",
            "approval_policy": "never", "sandbox_policy": {"type": "danger-full-access"}}},
        {"type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": "LOOP_CHECKS: 7/7"}})),
        encoding="utf-8")
    monkeypatch.setattr(ev, "_find_rollout", lambda _: rollout)
    monkeypatch.setattr(ev, "check_fixture", lambda _: {
        "checks": {"one": True}, "todo_checked": 7, "todo_total": 7})
    monkeypatch.setattr(ev.subprocess, "Popen", lambda *a, **k: pytest.fail("must not spawn a model"))
    updated = ev.refresh_attempt(run)
    assert updated["judgment"]["gate_satisfied"] is True
    assert not (tmp_path / "attempts.json").exists()


def test_live_run_never_reuses_a_preexisting_attempt_directory(tmp_path, monkeypatch):
    existing = tmp_path / "attempt-01-A"
    existing.mkdir()
    (existing / "sentinel.txt").write_text("preserve", encoding="utf-8")
    monkeypatch.setattr(ev.shutil, "which", lambda _: "codex.cmd")
    monkeypatch.setattr(ev.subprocess, "Popen", lambda *a, **k: pytest.fail("must not spawn"))
    with pytest.raises(FileExistsError):
        ev.run_experiment(tmp_path, "A")
    assert (existing / "sentinel.txt").read_text() == "preserve"
    assert not (existing / "fixture").exists()
