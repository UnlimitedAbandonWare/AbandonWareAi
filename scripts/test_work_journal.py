"""Exercise journal error/help behaviour against a temporary root only."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).with_name("work_journal.py")
SPEC = importlib.util.spec_from_file_location("work_journal", SCRIPT) if SCRIPT.exists() else None
WJ = importlib.util.module_from_spec(SPEC) if SPEC else None
if SPEC:
    SPEC.loader.exec_module(WJ)


class WorkJournalTest(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(WJ, "work journal helper is not implemented")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.journal = WJ.open_journal(
            self.root, "test-task-00000000", "test-agent", "synthetic purpose", [])

    def test_interrupted_close_never_forwards_branch_transition_or_daily_queue(self):
        for result in ("partial", "blocked"):
            for daily in (True, False):
                task = f"checkpoint-{result}-{int(daily)}"
                WJ.open_journal(self.root, task, "test-agent", "checkpoint", [])
                with patch.object(WJ, "record_auto_commit", return_value={}) as commit:
                    WJ.close_journal(self.root, task, result, "paused", touch_status=False,
                                     auto_commit=True, transition="verified_feature_complete",
                                     queue_daily=daily, checkpoint_on_defer=True)
                commit.assert_called_once()
                self.assertEqual(commit.call_args.kwargs["transition"], "interruption_checkpoint")
                self.assertFalse(commit.call_args.args[3])

    def test_risk_options_cannot_be_lost_to_daily_queue(self):
        for transition in ("interruption_checkpoint", "pre_high_risk_backup", "verified_perf_gain"):
            with self.assertRaisesRegex(WJ.ck.CheckpointError, "risk-transition-daily-queue-incompatible"):
                WJ.close_journal(self.root, "test-task-00000000", "verified", "tested", touch_status=False,
                                 auto_commit=True, queue_daily=True, transition=transition)
            self.assertEqual(WJ.load(self.root, "test-task-00000000")[1]["status"], "in_progress")

    def test_classic_path_cannot_ignore_risk_backup_hold(self):
        advisory = {"command": ["python", "-B", "scripts/git_auto_commit_orchestrator.py"],
                    "risk": {"holdReason": "high-risk-pre-backup-required"}}
        with patch("git_auto_commit_policy.tool_json") as helper:
            journal = WJ.record_auto_commit(self.root, "test-task-00000000", advisory, True, False, None)
        helper.assert_not_called()
        self.assertEqual(journal["autoCommit"]["deferred"], "high-risk-pre-backup-required")

    def test_invalid_note_kind_lists_allowed_values(self):
        with self.assertRaises(Exception) as caught:
            WJ.add_note(self.root, "test-task-00000000", "applied", "text", [])
        message = str(caught.exception)
        self.assertIn("invalid-event-kind", message)
        for allowed in ("change", "verify", "plan"):
            self.assertIn(allowed, message)

    def test_invalid_close_result_lists_allowed_values(self):
        with self.assertRaises(Exception) as caught:
            WJ.close_journal(self.root, "test-task-00000000", "done", "summary")
        message = str(caught.exception)
        self.assertIn("invalid-close-result", message)
        for allowed in ("verified", "partial", "blocked"):
            self.assertIn(allowed, message)

    def test_valid_note_kind_still_accepted(self):
        journal = WJ.add_note(self.root, "test-task-00000000", "change", "applied", [])
        self.assertEqual("change", journal["events"][-1]["kind"])

    def test_close_with_allowed_result(self):
        journal = WJ.close_journal(self.root, "test-task-00000000", "partial", "wrapped")
        self.assertEqual("partial", journal["result"])
        self.assertEqual("closed", journal["status"])

    def journal_path(self, task_id="test-task-00000000"):
        return self.root / WJ.BASE / task_id / "journal.json"

    def test_missing_journal_reports_journal_missing(self):
        with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-missing"):
            WJ.load(self.root, "missing-task-000000", locked=False)

    def test_oversize_journal_reports_journal_oversize(self):
        self.journal_path().write_bytes(b" " * (257 * 1024))
        with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-oversize"):
            WJ.load(self.root, "test-task-00000000", locked=False)

    def test_unparseable_journal_reports_journal_unparseable(self):
        self.journal_path().write_bytes(b'\xef\xbb\xbf{"schemaVersion": "\xff\xfe broken')
        with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-unparseable"):
            WJ.load(self.root, "test-task-00000000", locked=False)

    def test_utf8_bom_journal_still_loads(self):
        path = self.journal_path()
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
        _, journal = WJ.load(self.root, "test-task-00000000", locked=False)
        self.assertEqual("in_progress", journal["status"])

    def test_non_ascii_text_roundtrips_utf8(self):
        journal = WJ.add_note(self.root, "test-task-00000000", "change",
                              "한글 본문 + emoji \U0001f600", [])
        self.assertEqual("한글 본문 + emoji \U0001f600", journal["events"][-1]["text"])

    def test_unlocked_load_creates_no_lock_file(self):
        lock = self.journal_path().parent / "journal.lock"
        lock.unlink()
        _, journal = WJ.load(self.root, "test-task-00000000", locked=False)
        self.assertEqual("in_progress", journal["status"])
        self.assertFalse(lock.exists())

    def test_note_on_closed_journal_carries_state_detail(self):
        WJ.close_journal(self.root, "test-task-00000000", "partial", "wrapped",
                         touch_status=False)
        with self.assertRaises(WJ.ck.CheckpointError) as caught:
            WJ.add_note(self.root, "test-task-00000000", "change", "late", [])
        self.assertEqual("journal-closed", str(caught.exception))
        self.assertEqual("closed", caught.exception.detail["journalStatus"])
        self.assertEqual("partial", caught.exception.detail["journalResult"])

    def test_close_on_closed_journal_carries_result_detail(self):
        WJ.close_journal(self.root, "test-task-00000000", "verified", "wrapped",
                         touch_status=False)
        with self.assertRaises(WJ.ck.CheckpointError) as caught:
            WJ.close_journal(self.root, "test-task-00000000", "verified", "retry",
                             touch_status=False)
        self.assertEqual("journal-already-closed", str(caught.exception))
        self.assertEqual("verified", caught.exception.detail["journalResult"])


class WorkJournalEvidenceTest(unittest.TestCase):
    task_id = "test-task-00000000"
    target = "docs/journal-fixture.md"

    def setUp(self):
        WorkJournalTest.setUp(self)

    def cycle(self, name="cycle-1", after=b"tested image\n", exit_code=0, finish=True, targets=None,
              goal_id=None):
        targets = targets or [self.target]
        path = self.root / self.target
        for target in targets:
            fixture = self.root / target
            fixture.parent.mkdir(parents=True, exist_ok=True)
            if not fixture.exists():
                fixture.write_bytes(b"base image\n")
        decision = {"goalId": goal_id or self.task_id, "reasonCode": "synthetic-journal-regression",
                    "risk": {key: 0 for key in WJ.ck.FACTORS},
                    "gates": {key: False for key in WJ.ck.GATES}}
        relative = WJ.BASE + "/" + self.task_id + "/" + name
        WJ.ck.begin(self.root, relative, targets, decision)
        if not finish:
            return self.root / relative
        if after is None:
            path.unlink()
        else:
            path.write_bytes(after)
        WJ.ck.seal(self.root, relative)
        assertion = "True" if exit_code == 0 else "False"
        command = [sys.executable, "-B", "-c",
                   "import unittest\nclass Synthetic(unittest.TestCase):\n"
                   " def test_fixture(self): self.assertTrue(" + assertion + ")\n"
                   "unittest.main()\n"]
        checked = subprocess.run(command, cwd=self.root, capture_output=True, text=True)
        self.assertEqual(exit_code, checked.returncode)
        WJ.ck.finish(self.root, relative, checked.returncode, "synthetic-unittest",
                     checked.stdout + checked.stderr)
        return self.root / relative

    def packet(self):
        return WJ.handoff(self.root, self.task_id, write=False)

    def row(self):
        return self.packet()["sourceCloseEvidence"]["files"][0]

    def close(self, **kwargs):
        return WJ.close_journal(self.root, self.task_id, "verified", "synthetic finalization",
                                touch_status=False, check_evidence=True, **kwargs)

    def journal_bytes(self):
        return (self.root / WJ.BASE / self.task_id / "journal.json").read_bytes()

    def scoped(self):
        head = patch("agy_dot_relay.fast_git_anchor", return_value=("fixture", "a" * 40))
        head.start()
        self.addCleanup(head.stop)
        directory, journal = WJ.load(self.root, self.task_id)
        journal["desktopConversation"] = "11111111-2222-4333-8444-555555555555"
        journal["plannedScope"] = [self.target, "docs/next.md"]
        WJ.save(directory, journal)
        (self.root / "docs").mkdir(exist_ok=True)
        (self.root / "docs/next.md").write_text("next", encoding="utf-8")
        return directory

    def step(self, name, state, path, *, owner="agy", after=(), cycle=None, run=None):
        WJ.add_note(self.root, self.task_id, "plan", "perform " + name, [path],
                    step=name, state=state, owner=owner, after=list(after), cycle=cycle, run_id=run)

    def test_partial_scope_cannot_close_even_with_pass(self):
        self.scoped()
        self.cycle()
        with patch.object(WJ.subprocess, "run", side_effect=AssertionError("scope first")):
            with self.assertRaisesRegex(WJ.ck.CheckpointError, "incomplete-scope"):
                self.close()

    def test_copied_checkpoint_cannot_close_or_supply_handoff_proof(self):
        receipt = self.cycle() / "checkpoint.json"
        self.assertEqual("PASS", self.packet()["sourceCloseEvidence"]["status"])
        state = json.loads(receipt.read_bytes())
        state["run"] = WJ.BASE + "/another-task/cycle-1"
        WJ.ck.write_json(receipt, state)
        evidence = self.packet()["sourceCloseEvidence"]
        self.assertEqual("HOLD", evidence["status"])
        self.assertEqual([], evidence["files"])
        with patch.object(WJ.subprocess, "run", side_effect=AssertionError("identity first")):
            with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-close-evidence-HOLD"):
                self.close()

    def test_empty_steady_relay_skips_scan_without_suppressing_recovery(self):
        import agy_dot_relay as relay
        import agy_fleet_hook as hook
        event = {"dotRelayStore": str(self.root)}
        kwargs = dict(stem="", conv_id="", is_post_compaction=False, context_shortage=False)
        with patch.object(relay, "resolve_trusted_task_binding", return_value=None) as lookup:
            hook._compose_dot_relay_pre_step(self.root, event, **kwargs)
            lookup.assert_not_called()
            for fields in ({"contextPressure": "high"}, {"contextPressure": "CONTAMINATED"},
                           {"contextPressure": "SHORTAGE"}, {"isSessionSwitch": True}):
                hook._compose_dot_relay_pre_step(self.root, {**event, **fields}, **kwargs)
            for flag in ("is_post_compaction", "context_shortage"):
                hook._compose_dot_relay_pre_step(self.root, event, **{**kwargs, flag: True})
            (self.root / "ledger.json").write_text("{}", encoding="utf-8")
            hook._compose_dot_relay_pre_step(self.root, event, **kwargs)
            self.assertEqual(7, lookup.call_count)

    def test_legacy_relay_cannot_promote_failed_or_ambiguous_notes(self):
        import agy_dot_relay as relay
        for value in ("tests FAIL", "NOT VERIFIED", "no outcome", "partial PASS", "verification ERROR, build PASS",
                      "PASS " + "x"*160 + " NOT_RUN", "NOT PASSED"):
            WJ.add_note(self.root, self.task_id, "verify", "tests ERROR=0 PASS", [])
            self.assertTrue(relay._read_journal_continuity(self.root, self.task_id)["verifiedReceipts"])
            WJ.add_note(self.root, self.task_id, "verify", value, [])
            self.assertEqual([], relay._read_journal_continuity(self.root, self.task_id)["verifiedReceipts"])

    def test_desktop_resume_preserves_ids_and_invalidates_only_affected_steps(self):
        self.scoped()
        self.cycle()
        WJ.add_note(self.root, self.task_id, "plan",
                    "INTENT: preserve ordering\nCONSTRAINT: local only\nPITFALL: rebuild loses state\nFOLLOWUP: verify B",
                    [], commit="abcdef1")
        self.step("a", "DONE", self.target, cycle="cycle-1")
        self.step("b", "PENDING", "docs/next.md", after=["a"])
        plan = WJ.resume_plan(self.root, self.task_id)
        self.assertEqual(["a"], plan["reuse"])
        self.assertEqual(["b"], plan["ready"])
        self.assertEqual("preserve ordering", plan["intent"])
        self.assertEqual(["local only"], plan["constraints"])
        self.assertEqual("rebuild loses state", plan["avoid"])
        self.assertEqual("abcdef1", plan["latestCommit"])
        self.step("b", "ACTIVE", "docs/next.md", owner="devin", run="original-01", after=["a"])
        (self.root / self.target).write_bytes(b"changed by Codex")
        plan = WJ.resume_plan(self.root, self.task_id)
        self.assertEqual([], plan["reuse"])
        self.assertEqual([], plan["ready"])
        self.assertEqual("RECONCILE", plan["steps"]["a"]["action"])
        self.assertEqual("PRESERVE_RUN", plan["steps"]["b"]["action"])
        self.assertEqual("original-01", plan["steps"]["b"]["runId"])
        self.assertEqual(b"changed by Codex", (self.root / self.target).read_bytes())

    def test_interrupt_before_stop_and_previous_generation_is_advisory(self):
        folder = self.scoped()
        self.step("draft", "PENDING", "docs/next.md")
        with patch.object(WJ.os, "replace", wraps=WJ.os.replace) as replace:
            original = replace._mock_wraps
            def fail_last(src, dest):
                if Path(dest).name == "journal.json":
                    raise OSError("interrupted")
                original(src, dest)
            replace.side_effect = fail_last
            with self.assertRaises(OSError):
                self.step("draft", "ACTIVE", "docs/next.md", run="run-1")
        self.assertEqual(["draft"], WJ.resume_plan(self.root, self.task_id)["ready"])
        self.step("draft", "ACTIVE", "docs/next.md", run="run-1")
        (folder / "journal.json").write_bytes(b"{")
        plan = WJ.resume_plan(self.root, self.task_id)
        self.assertEqual("PREVIOUS_REVIEW_ONLY", plan["basis"])
        self.assertIn("draft", plan["steps"])
        self.assertEqual([], plan["ready"])
        self.assertEqual([], plan["reuse"])
        self.assertEqual(b"{", (folder / "journal.json").read_bytes())

    def test_pending_overlap_missing_dependency_and_unproven_pass(self):
        self.scoped()
        self.cycle()
        self.step("live", "ACTIVE", self.target, run="job-1", owner="sol")
        self.step("overlap", "PENDING", self.target)
        self.step("blocked", "PENDING", "docs/next.md", after=["missing"])
        self.step("next", "PENDING", "docs/next.md")
        self.step("parallel", "PENDING", "docs/next.md")
        self.step("lost", "INTERRUPTED", self.target, run="agy-01")
        self.assertEqual(["next"], WJ.resume_plan(self.root, self.task_id)["ready"])
        with self.assertRaises(WJ.ck.CheckpointError):
            self.step("invented", "DONE", self.target)
        with self.assertRaises(WJ.ck.CheckpointError):
            self.step("live", "ACTIVE", self.target, run="another-id", owner="devin")
        (self.root / "docs/next.md").write_bytes(b"foreign")
        self.assertEqual([], WJ.resume_plan(self.root, self.task_id)["ready"])

    def test_hook_quota_state_recovery_and_cockpit(self):
        import agy_dot_relay as relay
        import agy_fleet_mcp_core as core
        self.scoped()
        self.step("edit", "PENDING", "docs/next.md")
        event = {"taskId": self.task_id, "conversationId": "11111111-2222-4333-8444-555555555555",
                 "workspacePaths": [str(self.root)]}
        for reason, expected in (("network_error", "NETWORK"), ("execution_error", "EXECUTION"),
                                 ("401", "AUTH"), ("403", "ACCESS"), ("429", "RATE_LIMIT")):
            self.assertEqual(expected, relay.desktop_failure({"terminationReason": reason}))
        self.assertIsNone(relay.desktop_failure({"lastUserInput": "HTTP 429", "terminationReason": "model_stop"}))
        self.assertIsNone(relay.desktop_cycle(self.root, event))
        self.assertIsNone(relay.desktop_cycle(self.root, dict(event, terminationReason="429"), stop=True))
        plan = WJ.resume_plan(self.root, self.task_id)
        self.assertEqual("RATE_LIMIT", plan["interruption"]["kind"])
        self.assertEqual([], plan["ready"])
        self.assertIsNone(relay.desktop_cycle(self.root, event))
        notice = relay.desktop_cycle(self.root, dict(event, isSessionSwitch=True))
        self.assertIn("RATE_LIMIT", notice)
        self.assertLessEqual(len(notice.encode()), 1199)
        pkt = core.dispatch_continuity_selector("resume:" + self.task_id, self.root)
        self.assertTrue(pkt["ok"])
        self.assertLessEqual(len(json.dumps(pkt, ensure_ascii=False).encode()), 1360)
        self.assertFalse(core.dispatch_continuity_selector("resume:../other", self.root)["ok"])

    def test_desktop_scope_run_and_dependency_pins(self):
        self.scoped()
        self.cycle()
        self.step("a", "DONE", self.target, cycle="cycle-1")
        self.cycle("cycle-b", targets=["docs/next.md"])
        self.step("b", "DONE", "docs/next.md", cycle="cycle-b", after=["a"])
        self.assertEqual(["a", "b"], WJ.resume_plan(self.root, self.task_id)["reuse"])
        self.cycle("cycle-2")
        self.step("a", "DONE", self.target, cycle="cycle-2")
        self.assertEqual(["a"], WJ.resume_plan(self.root, self.task_id)["reuse"])
        self.step("live", "ACTIVE", self.target, run="original")
        with self.assertRaisesRegex(WJ.ck.CheckpointError, "preserve-existing-scope"):
            self.step("live", "ACTIVE", "docs/next.md", run="original")
        folder = self.cycle("foreign")
        receipt = folder / "checkpoint.json"
        state = json.loads(receipt.read_bytes())
        state["run"] = "another-task/foreign"
        WJ.ck.write_json(receipt, state)
        with self.assertRaisesRegex(WJ.ck.CheckpointError, "step-checkpoint-not-current"):
            self.step("copy", "DONE", self.target, cycle="foreign")
        with patch("agy_dot_relay.fast_git_anchor", return_value=("other", "b" * 40)):
            self.assertFalse(WJ.resume_plan(self.root, self.task_id)["reuse"])

    def test_denial_text_does_not_hide_structured_pre_stop(self):
        import agy_fleet_hook as hook
        self.scoped()
        self.cycle()
        self.step("edit", "PENDING", "docs/next.md")
        self.step("check", "PENDING", self.target, owner="codex")
        event = {"taskId": self.task_id, "conversationId": "11111111-2222-4333-8444-555555555555",
                 "workspacePaths": [str(self.root)], "invocationNum": 0, "lastUserInput": "HTTP 429"}
        before = self.journal_bytes()
        with patch.object(hook, "register_demo1_conversation_mark"), \
                patch.object(hook, "_try_checkpoint_reanchor") as anchor:
            warning = hook.managed_pre(self.root, event)
            self.assertIn("Do not replay", warning["injectSteps"][0]["ephemeralMessage"])
            self.assertEqual(before, self.journal_bytes())
            stopped = dict(event, terminationReason="RATE_LIMITED")
            self.assertEqual(warning, hook.managed_pre(self.root, stopped))
            plan = WJ.resume_plan(self.root, self.task_id)
            self.assertEqual("RATE_LIMIT", plan["interruption"].get("kind"))
            self.assertFalse(plan["interruption"]["replay"])
            self.assertEqual(["check"], plan["ready"])
            recorded = self.journal_bytes()
            hook._try_dot_relay_stop_checkpoint(self.root, stopped)
            self.assertEqual(recorded, self.journal_bytes())
            anchor.assert_not_called()

    def test_cli_dedup_preserves_new_stop_but_suppresses_repeat(self):
        import io
        import agy_fleet_hook as hook
        self.scoped()
        self.step("edit", "PENDING", "docs/next.md")
        event = {"taskId": self.task_id, "conversationId": "11111111-2222-4333-8444-555555555555",
                 "workspacePaths": [str(self.root)], "invocationNum": 0, "lastUserInput": "HTTP 429"}

        def invoke(payload):
            stdin = io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode()))
            with stdin, patch.object(sys, "stdin", stdin), patch.object(sys, "stdout", io.StringIO()) as out:
                self.assertEqual(0, hook.main(["--managed-pre"]))
                return json.loads(out.getvalue())

        with patch.object(hook, "ROOT", self.root), patch.object(hook, "register_demo1_conversation_mark"):
            self.assertIn("injectSteps", invoke(event))
            self.assertFalse(WJ.resume_plan(self.root, self.task_id)["interruption"])
            event["terminationReason"] = "RATE_LIMITED"
            invoke(event)
            plan = WJ.resume_plan(self.root, self.task_id)
            self.assertEqual("RATE_LIMIT", plan["interruption"].get("kind"))
            self.assertEqual([], plan["ready"])
            before = self.journal_bytes()
            self.assertEqual({}, invoke(event))
            self.assertEqual(before, self.journal_bytes())

    def test_stop_records_structured_status_only_without_publishing(self):
        import agy_fleet_hook as hook
        self.scoped()
        self.step("edit", "PENDING", "docs/next.md")
        event = {"taskId": self.task_id, "conversationId": "11111111-2222-4333-8444-555555555555",
                 "workspacePaths": [str(self.root)], "lastUserInput": "HTTP 429"}
        before = self.journal_bytes()
        with patch("agy_dot_relay.refresh_outbound_checkpoint_fast") as publish:
            for invalid in (event, dict(event, statusCode=403, workspacePaths=[str(self.root.parent)]),
                            dict(event, statusCode=403, lastUserInput="[no-auto] HTTP 429")):
                self.assertIsNone(hook._try_dot_relay_stop_checkpoint(self.root, invalid))
                self.assertEqual(before, self.journal_bytes())
            self.assertIsNone(hook._try_dot_relay_stop_checkpoint(self.root, dict(event, statusCode=403)))
            publish.assert_not_called()
        plan = WJ.resume_plan(self.root, self.task_id)
        self.assertEqual("ACCESS", plan["interruption"].get("kind"))
        self.assertEqual([], plan["ready"])

    def test_desktop_denial_binding_freshness_and_independent_work(self):
        from datetime import datetime, timedelta, timezone
        import agy_fleet_hook as hook
        import agy_fleet_mcp as mcp
        import agy_dot_relay as relay
        self.scoped()
        self.cycle()
        self.step("edit", "PENDING", "docs/next.md")
        self.step("check", "PENDING", self.target, owner="codex")
        event = {"taskId": self.task_id, "conversationId": "11111111-2222-4333-8444-555555555555",
                 "workspacePaths": [str(self.root)], "invocationNum": 3, "lastUserInput": "Continue fixture"}
        before = self.journal_bytes()
        for ev in (dict(event, conversationId="22222222-2222-4333-8444-555555555555"),
                   dict(event, workspacePaths=[str(self.root.parent)])):
            relay.desktop_cycle(self.root, dict(ev, statusCode=401), stop=True)
            self.assertIsNone(relay.resolve_trusted_task_binding(self.root, ev))
        self.assertEqual(before, self.journal_bytes())
        with patch.object(hook, "register_demo1_conversation_mark"), patch.object(hook, "_try_checkpoint_reanchor") as anchor:
            self.assertEqual({}, hook.managed_pre(self.root, dict(event, reasonCode="RATE_LIMITED")))
            anchor.assert_not_called()
        stopped = self.journal_bytes()
        relay.desktop_cycle(self.root, dict(event, terminationReason="network_error"), stop=True)
        self.assertEqual(stopped, self.journal_bytes())
        self.assertEqual(["check"], WJ.resume_plan(self.root, self.task_id)["ready"])
        now = datetime.now(timezone.utc)
        obs = {"source": "official-usage", "observedAtUtc": now.isoformat(),
               "validUntilUtc": (now + timedelta(minutes=1)).isoformat(),
               "carbonAvailable": True, "fiveHourRemainingPct": 70, "weeklyRemainingPct": 60}
        for invalid in (dict(obs, validUntilUtc=(now - timedelta(minutes=1)).isoformat()),
                        dict(obs, observedAtUtc=(now - timedelta(minutes=1)).isoformat()),
                        dict(obs, source="local-receipt"), dict(obs, fiveHourRemainingPct=0)):
            self.assertIsNone(relay.desktop_cycle(self.root, event, observation=invalid))
        self.assertIn("FRESH_USAGE_RECHECK_HANDOFF", relay.desktop_cycle(self.root, event, observation=obs))
        with patch.object(mcp, "ROOT", self.root), patch.object(mcp, "_refresh_modules"):
            packet = mcp.agy_turn_cockpit(focus="resume:" + self.task_id)
            self.assertEqual(["check"], packet["card"]["ready"])
            with patch("scripts.orch.mutual_vision.dispatch_mutual_vision_selector", return_value={"ok": True}) as selector:
                mcp.agy_turn_cockpit(focus="alloc:recommend", target_paths=self.target)
                self.assertEqual(self.target, selector.call_args.kwargs["target_paths"])
        self.assertEqual(stopped, self.journal_bytes())

    def test_desktop_ack_rechecks_source_and_usage(self):
        import agy_dot_relay as relay
        from datetime import datetime, timedelta, timezone
        self.scoped()
        self.cycle()
        self.step("edit", "PENDING", self.target)
        ev = {"taskId": self.task_id, "conversationId": "11111111-2222-4333-8444-555555555555",
              "workspacePaths": [str(self.root)], "terminationReason": "QUOTA_EXHAUSTED"}
        relay.desktop_cycle(self.root, ev, stop=True)
        self.assertEqual([], WJ.resume_plan(self.root, self.task_id)["ready"])
        now = datetime.now(timezone.utc)
        obs = {"source": "official-picker", "observedAtUtc": now.isoformat(),
               "validUntilUtc": (now + timedelta(minutes=3)).isoformat(), "carbonAvailable": True,
               "fiveHourRemainingPct": 50, "weeklyRemainingPct": 65}
        path = self.root / "data/agent-handoff/agy-campaigns" / self.task_id / "campaign.json"
        path.parent.mkdir(parents=True)
        hashes = WJ._desktop_source(self.root, [self.target, "docs/next.md"])["files"]
        snap = {"postimageSha256": hashes, "localCommit": "a"*40, "openPatchUnits": [],
                "directiveRevision": 1, "intentSha256": "c"*64}
        ack = {"from": "codex", "to": "agy", "id": "synthetic", "campaignId": self.task_id,
               "status": "AWAITING_ACK", "acknowledgedBy": "agy", "receiverRef": "fixture",
               "acknowledgedAtUtc": now.isoformat(), "receivingObservation": obs, "snapshot": {"source": snap}}
        doc = {"schema": "awx.agy-continuous-campaign.v1", "executionOwner": "agy",
               "campaignId": self.task_id, "baselineHashes": hashes, "intentSha256": "c"*64,
               "commandHandoff": ack, "directiveRevision": 1, "patchTransactions": {}}
        WJ.ck.write_json(path, doc)
        self.assertEqual([], WJ.resume_plan(self.root, self.task_id)["ready"])
        ack["status"] = "ACKNOWLEDGED"
        WJ.ck.write_json(path, doc)
        self.assertEqual(["edit"], WJ.resume_plan(self.root, self.task_id)["ready"])
        (self.root / "docs/next.md").write_bytes(b"foreign change after ACK")
        self.assertEqual([], WJ.resume_plan(self.root, self.task_id)["ready"])

    def test_prepared_is_unresolved_and_not_run(self):
        self.cycle(finish=False)
        packet = self.packet()
        self.assertEqual("prepared", packet["unresolved"][0]["status"])
        self.assertEqual("NOT_RUN", packet["sourceCloseEvidence"]["status"])
        row = self.row()
        self.assertTrue(row["sourceBindingMatches"])
        self.assertFalse(row["postimageRecorded"])
        with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-close-evidence-NOT_RUN"):
            self.close()

    def test_verified_later_drift_preserves_old_evidence_and_foreign_bytes(self):
        run = self.cycle()
        before = {name: (run / name).read_bytes() for name in ("checkpoint.json", "manifest.json")}
        journal = self.journal_bytes()
        foreign = b"foreign later image\n"
        (self.root / self.target).write_bytes(foreign)
        row = self.row()
        self.assertEqual("verified", row["cycleStatus"])
        self.assertEqual("INVALIDATED", row["verificationStatus"])
        self.assertFalse(row["sourceBindingMatches"])
        with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-close-evidence-INVALIDATED"):
            self.close()
        self.assertEqual(journal, self.journal_bytes())
        self.assertEqual(foreign, (self.root / self.target).read_bytes())
        for name, content in before.items():
            self.assertEqual(content, (run / name).read_bytes())
        self.assertFalse((run.parent / "handoff.json").exists())

    def test_missing_completed_postimage_does_not_mean_deleted(self):
        run = self.cycle(after=None)
        state = json.loads((run / "checkpoint.json").read_bytes())
        del state["postimages"][self.target]
        WJ.ck.write_json(run / "checkpoint.json", state)
        row = self.row()
        self.assertFalse(row["postimageRecorded"])
        self.assertFalse(row["sourceBindingMatches"])
        self.assertNotEqual("PASS", row["verificationStatus"])
        with self.assertRaises(WJ.ck.CheckpointError):
            self.close()

    def test_explicit_null_deleted_postimage_passes_actual_guard(self):
        run = self.cycle(after=None)
        before = (run / "checkpoint.json").read_bytes()
        row = self.row()
        self.assertTrue(row["postimageRecorded"])
        self.assertIsNone(row["postimageSha256"])
        self.assertTrue(row["sourceBindingMatches"])
        self.assertEqual("PASS", row["verificationStatus"])
        result = self.close()
        self.assertEqual("closed", result["status"])
        self.assertEqual("verified", result["result"])
        self.assertEqual(before, (run / "checkpoint.json").read_bytes())

    def test_deleted_postimage_resurrection_is_invalidated(self):
        self.cycle(after=None)
        (self.root / self.target).write_bytes(b"foreign resurrection\n")
        self.assertEqual("INVALIDATED", self.row()["verificationStatus"])
        with self.assertRaises(WJ.ck.CheckpointError):
            self.close()

    def test_unchanged_verified_strict_close_and_idempotent_preserve_bytes(self):
        run = self.cycle()
        checkpoint = (run / "checkpoint.json").read_bytes()
        first = self.close(idempotent=True)
        journal = self.journal_bytes()
        second = self.close(idempotent=True)
        self.assertEqual("closed", first["status"])
        self.assertEqual("verified", second["result"])
        self.assertTrue(second["alreadyClosed"])
        self.assertEqual(journal, self.journal_bytes())
        self.assertEqual(checkpoint, (run / "checkpoint.json").read_bytes())
        self.assertFalse((run.parent / "handoff.json").exists())
        with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-close-result-mismatch"):
            WJ.close_journal(self.root, self.task_id, "partial", "changed", touch_status=False,
                             idempotent=True)
        self.assertEqual(journal, self.journal_bytes())

    def test_goal_id_can_differ_from_journal_task_id(self):
        run = self.cycle(goal_id="independent-goal-00000000")
        before = {name: (run / name).read_bytes() for name in ("checkpoint.json", "manifest.json")}
        row = self.row()
        self.assertTrue(row["manifestBindingMatches"])
        self.assertTrue(row["sourceBindingMatches"])
        self.assertEqual("PASS", row["verificationStatus"])
        result = self.close()
        self.assertEqual("closed", result["status"])
        self.assertEqual("verified", result["result"])
        for name, content in before.items():
            self.assertEqual(content, (run / name).read_bytes())
        self.assertFalse((run.parent / "handoff.json").exists())

    def test_strict_idempotent_retry_rechecks_current_source(self):
        self.cycle()
        self.close(idempotent=True)
        journal = self.journal_bytes()
        (self.root / self.target).write_bytes(b"foreign after close\n")
        with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-close-evidence-INVALIDATED"):
            self.close(idempotent=True)
        self.assertEqual(journal, self.journal_bytes())

    def test_guard_rejection_keeps_journal_and_current_source(self):
        self.cycle()
        WJ.open_journal(self.root, "foreign-task-00000000", "other-agent", "synthetic overlap",
                        [self.target])
        journal = self.journal_bytes()
        source = (self.root / self.target).read_bytes()
        with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-close-guard-rejected"):
            self.close()
        self.assertEqual(journal, self.journal_bytes())
        self.assertEqual(source, (self.root / self.target).read_bytes())

    def test_close_guard_subprocess_is_hidden_and_failure_trace_is_bounded(self):
        self.cycle()
        kwargs_seen = {}
        fake = subprocess.CompletedProcess([], 5, stdout="{}", stderr="guard detail " * 200)
        def capture(command, **kwargs):
            kwargs_seen.update(kwargs)
            return fake
        with patch.object(WJ.subprocess, "run", side_effect=capture):
            with self.assertRaises(WJ.ck.CheckpointError) as caught:
                self.close()
        self.assertEqual("journal-close-guard-rejected", str(caught.exception))
        self.assertEqual(kwargs_seen.get("creationflags"),
                         getattr(WJ.subprocess, "CREATE_NO_WINDOW", None))
        guard = caught.exception.detail["guard"]
        self.assertEqual(5, guard["exitCode"])
        self.assertIn("guard detail", guard["stderrTail"])
        self.assertLessEqual(len(guard["stderrTail"]), 400)

    def test_close_guard_spawn_failure_carries_error_type(self):
        self.cycle()
        with patch.object(WJ.subprocess, "run", side_effect=OSError("spawn")):
            with self.assertRaises(WJ.ck.CheckpointError) as caught:
                self.close()
        self.assertEqual("journal-close-guard-unavailable", str(caught.exception))
        self.assertEqual("OSError", caught.exception.detail["guard"]["error"])

    def test_current_hash_rechecked_after_actual_guard(self):
        self.cycle()
        journal = self.journal_bytes()
        real_run = WJ.subprocess.run
        calls = []
        def drift_after_guard(command, **kwargs):
            checked = real_run(command, **kwargs)
            calls.append(checked.returncode)
            (self.root / self.target).write_bytes(b"foreign during final guard\n")
            return checked
        with patch.object(WJ.subprocess, "run", side_effect=drift_after_guard):
            with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-close-evidence-changed"):
                self.close()
        self.assertEqual([0], calls)
        self.assertEqual(journal, self.journal_bytes())
        self.assertEqual(b"foreign during final guard\n", (self.root / self.target).read_bytes())

    def test_receipt_rechecked_after_actual_guard_even_when_source_unchanged(self):
        run = self.cycle()
        journal = self.journal_bytes()
        source = (self.root / self.target).read_bytes()
        real_run = WJ.subprocess.run
        calls = []
        def receipt_changed_after_guard(command, **kwargs):
            checked = real_run(command, **kwargs)
            calls.append(checked.returncode)
            state = json.loads((run / "checkpoint.json").read_bytes())
            state["commandId"] = "changed-after-guard"
            WJ.ck.save(run, state)
            return checked
        with patch.object(WJ.subprocess, "run", side_effect=receipt_changed_after_guard):
            with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-close-evidence-changed"):
                self.close()
        self.assertEqual([0], calls)
        self.assertEqual(journal, self.journal_bytes())
        self.assertEqual(source, (self.root / self.target).read_bytes())

    def test_latest_path_selection_uses_checkpoint_time_not_cycle_name(self):
        old = self.cycle(name="z-old", after=b"older verified\n")
        old_bytes = (old / "checkpoint.json").read_bytes()
        new = self.cycle(name="a-new", after=b"latest verified\n")
        row = self.row()
        self.assertEqual("a-new", row["cycle"])
        self.assertEqual("PASS", row["verificationStatus"])
        self.close()
        self.assertEqual(old_bytes, (old / "checkpoint.json").read_bytes())
        self.assertEqual("verified", json.loads((new / "checkpoint.json").read_bytes())["status"])

    def test_latest_prepared_cannot_inherit_old_pass(self):
        self.cycle(name="z-old")
        self.cycle(name="a-new", finish=False)
        row = self.row()
        self.assertEqual("a-new", row["cycle"])
        self.assertEqual("NOT_RUN", row["verificationStatus"])
        self.assertTrue(row["sourceBindingMatches"])
        with self.assertRaises(WJ.ck.CheckpointError):
            self.close()

    def test_latest_per_path_retains_other_older_verified_file(self):
        other = "docs/other-fixture.md"
        old = self.cycle(name="z-old", targets=[self.target, other])
        previous = (old / "checkpoint.json").read_bytes()
        self.cycle(name="a-new", after=b"newer tested image\n")
        rows = {row["path"]: row for row in self.packet()["sourceCloseEvidence"]["files"]}
        self.assertEqual("a-new", rows[self.target]["cycle"])
        self.assertEqual("z-old", rows[other]["cycle"])
        self.assertEqual({"PASS"}, {row["verificationStatus"] for row in rows.values()})
        self.close()
        self.assertEqual(previous, (old / "checkpoint.json").read_bytes())

    def test_pending_cycle_does_not_hide_current_invalidation(self):
        self.cycle(finish=False)
        (self.root / self.target).write_bytes(b"unsealed current change\n")
        packet = self.packet()
        self.assertEqual("prepared", packet["unresolved"][0]["status"])
        self.assertEqual("INVALIDATED", packet["sourceCloseEvidence"]["status"])

    def test_failed_and_held_cycles_do_not_promote_to_verified(self):
        run = self.cycle(exit_code=1)
        self.assertEqual("FAIL", self.row()["verificationStatus"])
        with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-close-evidence-FAIL"):
            self.close()
        state = json.loads((run / "checkpoint.json").read_bytes())
        state["status"] = "hold"
        state["firstBlockingRule"] = "synthetic-hold"
        WJ.ck.write_json(run / "checkpoint.json", state)
        self.assertEqual("HOLD", self.row()["verificationStatus"])
        with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-close-evidence-HOLD"):
            self.close()

    def test_no_execution_evidence_stays_not_run(self):
        run = self.cycle()
        state = json.loads((run / "checkpoint.json").read_bytes())
        del state["verificationExitCode"]
        WJ.ck.write_json(run / "checkpoint.json", state)
        self.assertEqual("NOT_RUN", self.row()["verificationStatus"])
        with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-close-evidence-NOT_RUN"):
            self.close()

    def test_default_close_remains_report_only_and_non_idempotent(self):
        result = WJ.close_journal(self.root, self.task_id, "verified", "legacy report",
                                  touch_status=False)
        self.assertEqual("verified", result["result"])
        with self.assertRaisesRegex(WJ.ck.CheckpointError, "journal-already-closed"):
            WJ.close_journal(self.root, self.task_id, "verified", "legacy retry", touch_status=False)


class WorkJournalCliStartupTest(unittest.TestCase):
    """pytk-D01: import stays light and read-only actions accept --json."""

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace")

    def test_import_does_not_load_heavy_modules(self):
        code = (
            "import importlib.util, sys\n"
            "spec = importlib.util.spec_from_file_location('wj_probe', r'{}')\n"
            "module = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(module)\n"
            "print(' '.join(sorted(n for n in ('codex_work_checkpoint', 'subprocess', 'argparse')\n"
            "                      if n in sys.modules)))\n".format(SCRIPT))
        probe = subprocess.run([sys.executable, "-B", "-c", code],
                               capture_output=True, text=True)
        self.assertEqual(0, probe.returncode, probe.stderr)
        self.assertEqual("", probe.stdout.strip())

    def test_list_json_flag_outputs_parseable_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / WJ.BASE).mkdir(parents=True)
            result = self.run_cli("list", "--root", tmp, "--json")
        self.assertEqual(0, result.returncode, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual("awx.work_journal.list.v1", payload["schemaVersion"])

    def test_status_json_flag_outputs_parseable_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            WJ.open_journal(root, "cli-task-00000000", "test-agent", "synthetic purpose", [])
            result = self.run_cli("status", "--root", tmp,
                                  "--task", "cli-task-00000000", "--json")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("cli-task-00000000", json.loads(result.stdout)["taskId"])

    def test_compact_default_kept_and_json_flag_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            WJ.open_journal(root, "cli-task-00000000", "test-agent", "synthetic purpose", [])
            compact = self.run_cli("list", "--root", tmp, "--compact", "--active")
            forced = self.run_cli("list", "--root", tmp, "--compact", "--active", "--json")
        self.assertEqual(0, compact.returncode, compact.stderr)
        self.assertIn(" | ", compact.stdout.splitlines()[0])
        with self.assertRaises(ValueError):
            json.loads(compact.stdout)
        self.assertEqual(0, forced.returncode, forced.stderr)
        self.assertEqual("awx.work_journal.list.v1", json.loads(forced.stdout)["schemaVersion"])

    def test_help_exits_zero_and_lists_actions(self):
        result = self.run_cli("--help")
        self.assertEqual(0, result.returncode, result.stderr)
        for action in ("status", "list", "handoff"):
            self.assertIn(action, result.stdout)

    def test_unknown_action_hint_points_to_status(self):
        result = self.run_cli("show")
        self.assertEqual(2, result.returncode)
        self.assertIn("hint", result.stderr)
        self.assertIn("status", result.stderr)

    def test_status_compact_prints_one_summary_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            WJ.open_journal(root, "cli-task-00000000", "test-agent", "synthetic purpose", [])
            compact = self.run_cli("status", "--root", tmp,
                                   "--task", "cli-task-00000000", "--compact")
            forced = self.run_cli("status", "--root", tmp,
                                  "--task", "cli-task-00000000", "--compact", "--json")
        self.assertEqual(0, compact.returncode, compact.stderr)
        lines = compact.stdout.splitlines()
        self.assertEqual(1, len(lines))
        self.assertIn("cli-task-00000000 | in_progress", lines[0])
        with self.assertRaises(ValueError):
            json.loads(compact.stdout)
        self.assertEqual(0, forced.returncode, forced.stderr)
        self.assertEqual("cli-task-00000000", json.loads(forced.stdout)["taskId"])

    def test_status_read_does_not_create_lock_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            WJ.open_journal(root, "cli-task-00000000", "test-agent", "synthetic purpose", [])
            lock = root / WJ.BASE / "cli-task-00000000" / "journal.lock"
            lock.unlink()
            result = self.run_cli("status", "--root", tmp, "--task", "cli-task-00000000")
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertFalse(lock.exists())

    def test_missing_task_error_payload_names_task_and_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / WJ.BASE).mkdir(parents=True)
            result = self.run_cli("status", "--root", tmp, "--task", "missing-task-000000")
        self.assertEqual(2, result.returncode)
        payload = json.loads(result.stdout)
        self.assertEqual("error", payload["status"])
        self.assertEqual("journal-missing", payload["reason"])
        self.assertEqual("status", payload["action"])
        self.assertEqual("missing-task-000000", payload["taskId"])

    def test_close_twice_error_payload_carries_state_detail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            WJ.open_journal(root, "cli-task-00000000", "test-agent", "synthetic purpose", [])
            first = self.run_cli("close", "--root", tmp, "--task", "cli-task-00000000",
                                 "--result", "partial", "--summary", "wrapped",
                                 "--no-status-doc")
            second = self.run_cli("close", "--root", tmp, "--task", "cli-task-00000000",
                                  "--result", "partial", "--summary", "retry",
                                  "--no-status-doc")
        self.assertEqual(0, first.returncode, first.stderr)
        self.assertEqual(2, second.returncode)
        payload = json.loads(second.stdout)
        self.assertEqual("journal-already-closed", payload["reason"])
        self.assertEqual("cli-task-00000000", payload["taskId"])
        self.assertEqual("closed", payload["detail"]["journalStatus"])
        self.assertEqual("partial", payload["detail"]["journalResult"])

    def test_compact_list_handles_non_cp949_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            WJ.open_journal(root, "cli-task-00000000",
                            "한국어-에이전트\U0001f600", "synthetic purpose", [])
            result = self.run_cli("list", "--root", tmp, "--compact", "--active")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("cli-task-00000000", result.stdout)
        self.assertIn("한국어-에이전트\U0001f600", result.stdout)


if __name__ == "__main__":
    unittest.main()
