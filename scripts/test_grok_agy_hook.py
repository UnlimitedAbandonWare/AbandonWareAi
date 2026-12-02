#!/usr/bin/env python3
"""test_grok_agy_hook.py — Unit tests for scripts/grok_agy_hook.py."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "grok_agy_hook.py"


def run_hook(event, env_extra=None, cwd=None, raw=None):
    env = dict(os.environ)
    for key in ("AWX_AGY_WORKER_ORIGIN", "GROK_AGY_STOP_GATE", "GROK_HOOK_EVENT",
                "GROK_AGY_HOOK_LEDGER_DIR", "GROK_AGY_HOOK_DEVIN_SUB",
                "GROK_AGY_HOOK_HANDOFF_DIR", "GROK_AGY_HOOK_CONTEXT_JSON"):
        env.pop(key, None)
    env.update(env_extra or {})
    payload = raw if raw is not None else json.dumps(event)
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT)],
        input=payload, capture_output=True, text=True,
        cwd=cwd or str(ROOT), env=env, timeout=30,
    )


class GrokAgyHookTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.temp_dir, ignore_errors=True))
        self.ledger = self.temp_dir / "ledger"
        self.devin_sub = self.temp_dir / "devin-sub"
        self.devin_sub.mkdir(parents=True)
        self.handoff = self.temp_dir / "handoff"
        (self.handoff / "devin-fleet").mkdir(parents=True)
        (self.handoff / "grok-agy-context").mkdir(parents=True)
        self.env = {
            "GROK_AGY_HOOK_LEDGER_DIR": str(self.ledger),
            "GROK_AGY_HOOK_DEVIN_SUB": str(self.devin_sub),
            "GROK_AGY_HOOK_HANDOFF_DIR": str(self.handoff),
        }

    def add_batch(self, name="batch-1", status="DONE", synthesized=False, age_s=0):
        folder = self.devin_sub / name
        folder.mkdir(parents=True, exist_ok=True)
        result = folder / "result.json"
        result.write_text(json.dumps({"status": status, "summary": "x"}), encoding="utf-8")
        if synthesized:
            (folder / "synthesis.json").write_text("{}", encoding="utf-8")
        if age_s:
            old = time.time() - age_s
            os.utime(result, (old, old))
        return folder

    def add_context_pack(self, age_s=0, schema="awx.agy-to-grok-bridge.v1"):
        generated = datetime.fromtimestamp(time.time() - age_s, timezone.utc).isoformat()
        path = self.handoff / "grok-agy-context" / "latest.json"
        path.write_text(json.dumps({
            "schemaVersion": schema,
            "generatedAtUtc": generated,
            "counts": {"ingestedSummaries": 0},
        }), encoding="utf-8")
        return path

    def add_fleet(self, name="agy-test", jobs=None, folder=None, extra=None):
        fleet_dir = Path(folder) if folder else self.handoff / "devin-fleet"
        fleet_dir.mkdir(parents=True, exist_ok=True)
        plan = fleet_dir / f"{name}.plan.json"
        plan.write_text("{}", encoding="utf-8")
        doc = {
            "schema": "devin-fleet-progress/v1",
            "plan": str(plan.resolve()),
            "executionOwner": "agy",
            "jobs": jobs if jobs is not None else {
                "worker-a": {"stage": "ACTIVE", "state": "RUNNING", "run_id": "run-a"},
            },
        }
        doc.update(extra or {})
        path = fleet_dir / f"{name}.fleet-progress.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        return path

    def add_continuity_fleet(self, task_status="active", instruction_ref="user:test-continuity"):
        folder = self.handoff / "codex-autonomy" / "task-context"
        folder.mkdir(parents=True, exist_ok=True)
        doc = {
            "schemaVersion": "awx.task-continuity.v1",
            "taskId": folder.name,
            "revision": 1,
            "instructionRef": instruction_ref,
            "observedAt": datetime.now(timezone.utc).isoformat(),
            "goal": "Verify fleet continuity annotations",
            "nonGoals": [],
            "taskStatus": task_status,
            "supersedes": None,
            "deliverables": [],
            "remaining": [],
            "blockers": [],
            "nextAction": "Observe existing run IDs",
            "accessFailures": [],
            "preferenceEvents": [],
        }
        (folder / "state.md").write_text("continuity: " + json.dumps(doc), encoding="utf-8")
        return self.add_fleet(
            name="bound-test", folder=folder,
            extra={"instructionRef": instruction_ref},
        )

    def ledger_lines(self):
        path = self.ledger / "events.jsonl"
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_skip_when_worker_origin_devin(self):
        env = dict(self.env, AWX_AGY_WORKER_ORIGIN="devin")
        proc = run_hook({"hook_event_name": "SessionStart", "sessionId": "s1"}, env_extra=env)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")
        self.assertEqual(self.ledger_lines(), [])

    def test_skip_when_cwd_is_grok_telegram(self):
        proc = run_hook(
            {"hook_event_name": "SessionStart", "sessionId": "s1",
             "cwd": "C:/work/grok-telegram/session"},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")
        self.assertEqual(self.ledger_lines(), [])

    def test_session_start_emits_system_message(self):
        proc = run_hook(
            {"hook_event_name": "SessionStart", "sessionId": "abc-123", "cwd": str(ROOT)},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        reply = json.loads(proc.stdout)
        self.assertIsInstance(reply.get("systemMessage"), str)
        self.assertIn("agy-hooks", reply["systemMessage"])
        self.assertEqual(self.ledger_lines()[0]["event"], "SessionStart")

    def test_session_start_snake_case_event_name(self):
        proc = run_hook(
            {"hookEventName": "session_start", "sessionId": "abc-123", "cwd": str(ROOT)},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("systemMessage", json.loads(proc.stdout))

    def test_user_prompt_submit_empty_stdout_but_logged(self):
        proc = run_hook(
            {"hook_event_name": "UserPromptSubmit", "sessionId": "s1",
             "promptId": "p1", "cwd": str(ROOT)},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        events = self.ledger_lines()
        self.assertEqual(events[-1]["event"], "UserPromptSubmit")
        self.assertEqual(events[-1]["prompt"], "p1")

    def test_pre_tool_use_silent_allow(self):
        proc = run_hook(
            {"hook_event_name": "PreToolUse", "toolName": "run_terminal_command",
             "toolInput": {"command": "dir"}, "cwd": str(ROOT)},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(self.ledger_lines()[-1]["tool"], "run_terminal_command")

    def test_post_tool_use_silent_without_pending(self):
        proc = run_hook(
            {"hook_event_name": "PostToolUse", "toolName": "read_file", "cwd": str(ROOT)},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_post_tool_use_context_once_per_batch(self):
        self.add_batch("batch-1")
        event = {"hook_event_name": "PostToolUse", "toolName": "read_file", "cwd": str(ROOT)}
        first = run_hook(event, env_extra=self.env)
        self.assertEqual(first.returncode, 0)
        reply = json.loads(first.stdout)
        context = reply["hookSpecificOutput"]["additionalContext"]
        self.assertIn("batch-1", context)
        second = run_hook(event, env_extra=self.env)
        self.assertEqual(second.returncode, 0)
        self.assertEqual(second.stdout, "")

    def test_post_tool_use_silent_when_synthesized(self):
        self.add_batch("batch-1", synthesized=True)
        proc = run_hook(
            {"hook_event_name": "PostToolUse", "toolName": "read_file", "cwd": str(ROOT)},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_post_tool_use_ignores_stale_result(self):
        self.add_batch("batch-old", age_s=8 * 24 * 3600)
        proc = run_hook(
            {"hook_event_name": "PostToolUse", "toolName": "read_file", "cwd": str(ROOT)},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_stop_allows_when_gate_off(self):
        self.add_batch("batch-1")
        proc = run_hook(
            {"hook_event_name": "Stop", "reason": "end_turn", "stopHookActive": False,
             "cwd": str(ROOT)},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_stop_blocks_pending_when_gate_on(self):
        self.add_batch("batch-1")
        proc = run_hook(
            {"hook_event_name": "Stop", "reason": "end_turn", "stopHookActive": False,
             "cwd": str(ROOT)},
            env_extra=dict(self.env, GROK_AGY_STOP_GATE="1"))
        self.assertEqual(proc.returncode, 0)
        reply = json.loads(proc.stdout)
        self.assertEqual(reply["decision"], "block")
        self.assertIn("batch-1", reply["reason"])

    def test_stop_allows_continuation_fire(self):
        self.add_batch("batch-1")
        proc = run_hook(
            {"hook_event_name": "Stop", "reason": "end_turn", "stopHookActive": True,
             "cwd": str(ROOT)},
            env_extra=dict(self.env, GROK_AGY_STOP_GATE="1"))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_stop_ignores_session_end_fire(self):
        self.add_batch("batch-1")
        proc = run_hook(
            {"hook_event_name": "Stop", "reason": "channel_closed", "cwd": str(ROOT)},
            env_extra=dict(self.env, GROK_AGY_STOP_GATE="1"))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_stop_ignores_subagent(self):
        self.add_batch("batch-1")
        proc = run_hook(
            {"hook_event_name": "Stop", "reason": "end_turn", "stopHookActive": False,
             "subagentType": "explore", "cwd": str(ROOT)},
            env_extra=dict(self.env, GROK_AGY_STOP_GATE="1"))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_stop_gate_on_allows_when_nothing_pending(self):
        proc = run_hook(
            {"hook_event_name": "Stop", "reason": "end_turn", "stopHookActive": False,
             "cwd": str(ROOT)},
            env_extra=dict(self.env, GROK_AGY_STOP_GATE="1"))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_session_start_includes_context_pack_age_and_fleet_counts(self):
        self.add_context_pack(age_s=120)
        self.add_fleet()
        proc = run_hook(
            {"hook_event_name": "SessionStart", "sessionId": "fleet-banner", "cwd": str(ROOT)},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        message = json.loads(proc.stdout)["systemMessage"]
        self.assertIn("context_pack=", message)
        self.assertNotIn("context_pack=missing", message)
        self.assertIn("fleet_active=1", message)
        self.assertIn("agy-test.fleet-progress.json", message)
        self.assertIn("run=1", message)
        self.assertIn("acc=0/1", message)

    def test_session_start_marks_missing_context_pack_and_empty_fleet(self):
        proc = run_hook(
            {"hook_event_name": "SessionStart", "sessionId": "missing-context", "cwd": str(ROOT)},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        message = json.loads(proc.stdout)["systemMessage"]
        self.assertIn("context_pack=missing", message)
        self.assertIn("fleet_active=0", message)

    def test_post_tool_use_fleet_signature_once_then_count_change(self):
        manifest = self.add_fleet()
        event = {"hook_event_name": "PostToolUse", "toolName": "read_file", "cwd": str(ROOT)}
        first = run_hook(event, env_extra=self.env)
        self.assertEqual(first.returncode, 0)
        context = json.loads(first.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("fleet state transition", context)
        self.assertIn("agy-test.fleet-progress.json", context)
        second = run_hook(event, env_extra=self.env)
        self.assertEqual(second.returncode, 0)
        self.assertEqual(second.stdout, "")
        doc = json.loads(manifest.read_text(encoding="utf-8"))
        doc["jobs"]["worker-a"]["state"] = "PENDING"
        manifest.write_text(json.dumps(doc), encoding="utf-8")
        third = run_hook(event, env_extra=self.env)
        self.assertEqual(third.returncode, 0)
        changed = json.loads(third.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("pend=1", changed)

    def test_post_tool_use_continuity_annotation_for_bound_manifest(self):
        self.add_continuity_fleet()
        proc = run_hook(
            {"hook_event_name": "PostToolUse", "toolName": "read_file", "cwd": str(ROOT)},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("bound-test.fleet-progress.json", context)
        self.assertIn("cont=bound:active:r1", context)

    def test_post_tool_use_ignores_invalid_fleet_manifest(self):
        manifest = self.add_fleet()
        manifest.write_text(json.dumps({"schema": "other", "jobs": {}}), encoding="utf-8")
        proc = run_hook(
            {"hook_event_name": "PostToolUse", "toolName": "read_file", "cwd": str(ROOT)},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_stop_blocks_active_fleet_once_when_gate_on(self):
        self.add_fleet()
        event = {"hook_event_name": "Stop", "reason": "end_turn", "stopHookActive": False,
                 "cwd": str(ROOT)}
        env = dict(self.env, GROK_AGY_STOP_GATE="1")
        first = run_hook(event, env_extra=env)
        self.assertEqual(first.returncode, 0)
        reply = json.loads(first.stdout)
        self.assertEqual(reply["decision"], "block")
        self.assertIn("agy-test.fleet-progress.json", reply["reason"])
        self.assertIn("run=1", reply["reason"])
        second = run_hook(event, env_extra=env)
        self.assertEqual(second.returncode, 0)
        self.assertEqual(second.stdout, "")

    def test_stop_allows_auth_blocked_fleet(self):
        self.add_fleet(jobs={
            "worker-a": {"stage": "FAIL", "state": "FAILED", "reason": "429 rate_limited"},
        })
        proc = run_hook(
            {"hook_event_name": "Stop", "reason": "end_turn", "stopHookActive": False,
             "cwd": str(ROOT)},
            env_extra=dict(self.env, GROK_AGY_STOP_GATE="1"))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_stop_allows_paused_continuity_fleet(self):
        self.add_continuity_fleet(task_status="paused")
        proc = run_hook(
            {"hook_event_name": "Stop", "reason": "end_turn", "stopHookActive": False,
             "cwd": str(ROOT)},
            env_extra=dict(self.env, GROK_AGY_STOP_GATE="1"))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_project_hook_config_wires_all_lifecycle_events(self):
        config = json.loads((ROOT / ".grok" / "hooks" / "agy-workflow-hooks.json").read_text(encoding="utf-8"))
        for event in ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop"):
            groups = config["hooks"][event]
            commands = [hook for group in groups for hook in group.get("hooks", [])]
            self.assertTrue(any(
                hook.get("type") == "command"
                and hook.get("command") == "python -B scripts/grok_agy_hook.py"
                and hook.get("timeout") == 15
                for hook in commands
            ), event)

    def test_post_tool_use_backlog_is_one_digest_not_fold_each(self):
        # NOTIFIED_CAP + 1 in grok_agy_hook.py. Above the cap, id rotation must not re-alert.
        for i in range(501):
            self.add_batch(f"batch-{i:04d}")
        event = {"hook_event_name": "PostToolUse", "toolName": "read_file", "cwd": str(ROOT)}
        first = run_hook(event, env_extra=self.env)
        self.assertEqual(first.returncode, 0)
        context = json.loads(first.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("synth_backlog=501 deferred", context)
        self.assertNotIn("Fold each", context)
        self.assertIn("not acceptance", context)
        second = run_hook(event, env_extra=self.env)
        self.assertEqual(second.returncode, 0)
        self.assertEqual(second.stdout, "")
        state = json.loads((self.ledger / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["backlog_checkpoint"]["count"], 501)
        self.assertIn("synthesis", state["backlog_checkpoint"]["resume"])

    def test_stop_allows_oversized_backlog_and_checkpoints(self):
        for i in range(13):
            self.add_batch(f"stop-{i:02d}")
        proc = run_hook(
            {"hook_event_name": "Stop", "reason": "end_turn", "stopHookActive": False,
             "cwd": str(ROOT)},
            env_extra=dict(self.env, GROK_AGY_STOP_GATE="1"))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        state = json.loads((self.ledger / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["backlog_checkpoint"]["count"], 13)

    def test_stop_large_backlog_still_blocks_once_for_running_fleet(self):
        for i in range(13):
            self.add_batch(f"mix-{i:02d}")
        self.add_fleet()
        event = {"hook_event_name": "Stop", "reason": "end_turn", "stopHookActive": False,
                 "cwd": str(ROOT)}
        env = dict(self.env, GROK_AGY_STOP_GATE="1")
        first = run_hook(event, env_extra=env)
        self.assertEqual(first.returncode, 0)
        reply = json.loads(first.stdout)
        self.assertEqual(reply["decision"], "block")
        self.assertIn("run=1", reply["reason"])
        second = run_hook(event, env_extra=env)
        self.assertEqual(second.returncode, 0)
        self.assertEqual(second.stdout, "")

    def test_session_start_marks_deferred_backlog(self):
        for i in range(25):
            self.add_batch(f"sess-{i:02d}")
        proc = run_hook(
            {"hook_event_name": "SessionStart", "sessionId": "backlog-sess", "cwd": str(ROOT)},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        message = json.loads(proc.stdout)["systemMessage"]
        self.assertIn("pending_devin_synthesis=25:deferred", message)

    def test_fleet_pending_registration_is_not_execution(self):
        self.add_fleet(jobs={
            "worker-a": {"stage": "READY", "state": "PENDING", "run_id": "run-a"},
        })
        proc = run_hook(
            {"hook_event_name": "PostToolUse", "toolName": "read_file", "cwd": str(ROOT)},
            env_extra=self.env)
        self.assertEqual(proc.returncode, 0)
        context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("reg=1", context)
        self.assertIn("run=0", context)
        self.assertIn("not execution", context)

    def test_malformed_stdin_fails_open(self):
        proc = run_hook({}, env_extra=self.env, raw="{not json")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")

    def test_empty_stdin_fails_open(self):
        proc = run_hook({}, env_extra=self.env, raw="")
        self.assertEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
