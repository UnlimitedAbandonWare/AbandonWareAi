"""Exercise recovery against real temporary files, never the active checkout."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import io
import sys
import subprocess
from unittest.mock import patch
from datetime import datetime, timedelta, timezone


SCRIPT = Path(__file__).with_name("codex_work_checkpoint.py")
SPEC = importlib.util.spec_from_file_location("checkpoint", SCRIPT) if SCRIPT.exists() else None
CP = importlib.util.module_from_spec(SPEC) if SPEC else None
if SPEC:
    SPEC.loader.exec_module(CP)


def decision(**gates):
    return {
        "goalId": "synthetic-recovery-test", "reasonCode": "minimal-verified-fix",
        "risk": dict(recovery=1, blastRadius=1, regression=2, uncertainty=1, cost=0),
        "gates": {key: gates.get(key, False) for key in (
            "bulkDelete", "unrecoverableOverwrite", "credentialChange", "externalRealData",
            "paidBulkCalls", "productionMutation", "permissionChange", "irreversibleLoss")},
    }


class WorkCheckpointTest(unittest.TestCase):
    def test_apply_rechecks_lease_before_atomic_publish(self):
        self.start()
        replacement=self.root/'replacement.txt'; replacement.write_text('new')
        before=self.file.read_bytes()
        with patch.object(CP,'lease_check',side_effect=[None,CP.CheckpointError('lease-changed')]) as check:
            with self.assertRaisesRegex(CP.CheckpointError,'lease-changed'):
                CP.apply(self.root,self.run,'docs/notes.md',replacement)
        self.assertEqual(2,check.call_count)
        self.assertEqual(before,self.file.read_bytes())
        self.assertEqual([],list(self.file.parent.glob('*.apply')))

    def test_apply_hashes_fresh_replacement_bytes_once(self):
        self.start()
        replacement = self.root / "replacement.txt"
        data = b"unique replacement bytes for digest counting\n"
        replacement.write_bytes(data)
        original = CP.digest
        seen = []
        def counted(value):
            if value is data:
                seen.append(value)
            return original(value)
        original_contents = CP.contents
        def fresh(path):
            return data if Path(path) == replacement else original_contents(path)
        with patch.object(CP, "digest", side_effect=counted), patch.object(CP, "contents", side_effect=fresh):
            result = CP.apply(self.root, self.run, "docs/notes.md", replacement)
        self.assertEqual(1, len(seen))
        self.assertEqual(original(data), result["postimageSha256"])

    def test_cli_summary_and_full_modes_keep_evidence_and_exit(self):
        self.start()
        base = ["checkpoint", "status", "--root", str(self.root), "--run", self.run]
        outputs = []
        for option in ([], ["--verbose"], ["--json"]):
            output = io.StringIO()
            with patch.object(sys, "argv", base + option), patch("sys.stdout", output):
                code = CP.main()
            self.assertEqual(0, code)
            outputs.append(json.loads(output.getvalue()))
        summary, verbose, machine = outputs
        self.assertEqual(verbose, machine)
        for key in ("status", "run", "targetCount", "nextAction"):
            self.assertEqual(verbose[key], summary[key])
        self.assertEqual(self.run + "/checkpoint.json", summary["evidenceRef"])
        self.assertNotIn("riskFactors", summary)
        self.assertIn("riskFactors", verbose)

    def test_compact_and_full_preserve_failure_recovery_and_approval(self):
        self.start()
        self.file.write_text('changed');CP.seal(self.root,self.run)
        failed=CP.finish(self.root,self.run,1,'synthetic-failure','failure')
        self.assertEqual('rolled_back',failed['status'])
        evidence=self.root/self.run/'checkpoint.json';before=evidence.read_bytes()
        for state in [failed,dict(failed,status='hold',firstBlockingRule='owner-mismatch',holdScope='target',blockingEvidence='fixture',repositoryWideHold=False)]:
            evidence.write_text(json.dumps(state),encoding='utf-8');expected=evidence.read_bytes();outputs=[]
            for flag in [[],['--verbose'],['--json']]:
                out=io.StringIO()
                with patch.object(sys,'argv',['cp','status','--root',str(self.root),'--run',self.run,*flag]),patch('sys.stdout',out):
                    self.assertEqual(2,CP.main())
                outputs.append(json.loads(out.getvalue()));self.assertEqual(expected,evidence.read_bytes())
            self.assertEqual(outputs[1],outputs[2])
            for key in ['status','verificationExitCode','failureClass','firstBlockingRule','holdScope','blockingEvidence','repositoryWideHold']:
                if key in state:self.assertEqual(state[key],outputs[0][key])
        packet=self.root/'decision.json';packet.write_text(json.dumps(decision(permissionChange=True)))
        outputs=[]
        for flag in [[],['--verbose'],['--json']]:
            out=io.StringIO()
            with patch.object(sys,'argv',['cp','assess','--decision',str(packet),*flag]),patch('sys.stdout',out):self.assertEqual(2,CP.main())
            outputs.append(json.loads(out.getvalue()))
        self.assertEqual(outputs[1],outputs[2]);self.assertEqual('approval_required',outputs[0]['status'])
        self.assertEqual(outputs[1]['approvalReasons'],outputs[0]['approvalReasons'])
        evidence.write_bytes(before)

    def test_seal_unchanged_fast_path_and_quiet_one_line(self):
        # 변경 0건 seal: diff 생성을 건너뛰는 빠른 경로 + --quiet 한 줄 판정.
        self.start()
        out = io.StringIO()
        with patch.object(sys, 'argv', ['cp', 'seal', '--root', str(self.root),
                                        '--run', self.run, '--quiet']), \
                patch('sys.stdout', out):
            self.assertEqual(0, CP.main())
        lines = out.getvalue().strip().splitlines()
        self.assertEqual(1, len(lines))
        row = json.loads(lines[0])
        self.assertEqual('sealed', row['status'])
        self.assertTrue(row['unchanged'])
        self.assertEqual([], row['changedTargets'])
        self.assertNotIn('riskFactors', row)
        self.assertNotIn('postimages', row)
        state = json.loads((self.root / self.run / 'checkpoint.json').read_text())
        self.assertTrue(state['unchanged'])
        self.assertEqual([], state['changedTargets'])
        # 빈 diff 계약 유지 — finish/restore 경로가 change.diff를 기대한다
        self.assertEqual(b'', (self.root / self.run / 'change.diff').read_bytes())
        verified = CP.finish(self.root, self.run, 0, 'unchanged-fast-path')
        self.assertEqual('verified', verified['status'])

    def test_seal_changed_targets_listed_and_diff_written(self):
        self.start()
        self.file.write_bytes(b'changed\n')
        result = CP.seal(self.root, self.run)
        self.assertFalse(result['unchanged'])
        self.assertEqual(['docs/notes.md'], result['changedTargets'])
        diff = (self.root / self.run / 'change.diff').read_text()
        self.assertIn('+changed', diff)

    def test_quiet_keeps_hold_blockers(self):
        # --quiet도 차단 사유는 유지한다 (복구 단서를 숨기지 않는다)
        self.start()
        evidence = self.root / self.run / 'checkpoint.json'
        state = json.loads(evidence.read_text())
        state.update(status='hold', firstBlockingRule='owner-mismatch',
                     holdScope='target', blockingEvidence='fixture',
                     repositoryWideHold=False)
        evidence.write_text(json.dumps(state), encoding='utf-8')
        out = io.StringIO()
        with patch.object(sys, 'argv', ['cp', 'status', '--root', str(self.root),
                                        '--run', self.run, '--quiet']), \
                patch('sys.stdout', out):
            self.assertEqual(2, CP.main())
        row = json.loads(out.getvalue())
        self.assertEqual('hold', row['status'])
        self.assertEqual('owner-mismatch', row['firstBlockingRule'])

    def test_config_bindings_are_references_but_literal_credentials_stay_blocked(self):
        for sentinel in ("ollama", "sk-local"):
            binding = "${llm.api-" + "key:${LLM_API_KEY:" + sentinel + "}}"
            CP.secret_free(binding.encode(), "main/java/Fixture.java")
        binding = "${llm.api-" + "key:${LLM_API_KEY:literal-credential}}"
        with self.assertRaises(CP.CheckpointError):
            CP.secret_free(binding.encode(), "main/java/Fixture.java")
        label = "api" + "-key: "
        for reference in ("${OPENAI_API_KEY}", "${OPENAI_API_KEY:}",
                          "${LLM_API_KEY:ollama}", "${BRAVE_API_KEY:__MISSING__}"):
            CP.secret_free((label + reference).encode(), "main/resources/application-llm.yaml")
        for literal in ("fixture-private-value", "${KEY:fixture-private-value}",
                        "${OPENAI_API_KEY}" + "\n" + label + "fixture-private-value"):
            with self.assertRaises(CP.CheckpointError):
                CP.secret_free((label + literal).encode(), "main/resources/application-llm.yaml")
        with self.assertRaises(CP.CheckpointError):
            CP.secret_free((label + "${LLM_API_KEY:ollama}").encode(), "docs/notes.md")

    def test_quoted_config_binding_is_still_a_reference(self):
        label = "client-" + "secret: "
        CP.secret_free((label + '"${NAVER_CLIENT_SECRET:}"').encode(),
                       "main/resources/application.yml")
        with self.assertRaises(CP.CheckpointError):
            CP.secret_free((label + '"fixture-private-value"').encode(),
                           "main/resources/application.yml")

    def test_python_none_and_bool_kwarg_labels_carry_no_credential(self):
        snippet = "\n".join([
            "shim = SimpleNamespace(token=None, base_url=None)",
            "opts = dict(enabled=True, token=False)",
            "call(password=None)",
        ])
        CP.secret_free(snippet.encode(), "scripts/example.py")
        label = "to" + "ken="
        with self.assertRaises(CP.CheckpointError):
            CP.secret_free((label + "fixture-private-value").encode(), "scripts/example.py")
        with self.assertRaises(CP.CheckpointError):
            CP.secret_free((label + "None_x").encode(), "scripts/example.py")
        with self.assertRaises(CP.CheckpointError):
            CP.secret_free(snippet.encode(), "scripts/example.js")

    def test_python_query_param_empty_quote_binding_is_a_reference(self):
        label = "api" + "_key" + "="
        CP.secret_free(('u = "https://x/account?api_' + 'key=" + val').encode(),
                       "scripts/example.py")
        with self.assertRaises(CP.CheckpointError):
            CP.secret_free((label + '"fixture-private-value"').encode(),
                           "scripts/example.py")
        with self.assertRaises(CP.CheckpointError):
            CP.secret_free((label + '""').encode(), "scripts/example.py")

    def setUp(self):
        self.assertIsNotNone(CP, "checkpoint recovery helper is not implemented")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "docs").mkdir()
        self.file = self.root / "docs/notes.md"
        self.file.write_bytes(b"existing user edits\r\n")
        self.run = "data/agent-handoff/codex-autonomy/test-cycle"

    def start(self, targets=None):
        return CP.begin(self.root, self.run, targets or ["docs/notes.md"], decision())

    def change(self):
        self.start()
        self.file.write_bytes(b"new change\n")
        CP.seal(self.root, self.run)

    def test_failed_verification_restores_exact_dirty_preimage(self):
        self.change()
        result = CP.finish(self.root, self.run, 1, "focused-unit-test", "AssertionError: mismatch")
        self.assertEqual("rolled_back", result["status"])
        self.assertEqual("test_assertion", result["failureClass"])
        self.assertEqual(b"existing user edits\r\n", self.file.read_bytes())
        self.assertNotEqual(0, result["verificationExitCode"])
        diff = (self.root / self.run / "change.diff").read_text()
        self.assertIn("-existing user edits", diff)
        self.assertIn("+new change", diff)

    def test_success_keeps_patch_and_finalizes_checkpoint(self):
        self.change()
        result = CP.finish(self.root, self.run, 0, "focused-unit-test")
        self.assertEqual("verified", result["status"])
        self.assertEqual(b"new change\n", self.file.read_bytes())
        with self.assertRaises(CP.CheckpointError):
            CP.finish(self.root, self.run, 1, "replayed-failure")

    def test_new_task_file_is_removed_on_failed_verification(self):
        self.start(["docs/notes.md", "docs/new.md"])
        self.file.write_bytes(b"changed")
        new = self.root / "docs/new.md"
        new.write_bytes(b"task-owned")
        CP.seal(self.root, self.run)
        result = CP.finish(self.root, self.run, 2, "focused-test")
        self.assertEqual("rolled_back", result["status"])
        self.assertFalse(new.exists())
        self.assertEqual(b"existing user edits\r\n", self.file.read_bytes())

    def test_foreign_postimage_is_preserved_and_rollback_is_held(self):
        self.change()
        self.file.write_bytes(b"concurrent writer")
        result = CP.finish(self.root, self.run, 1, "focused-test")
        self.assertEqual("hold", result["status"])
        self.assertEqual("postimage-drift", result["firstBlockingRule"])
        self.assertFalse(result["repositoryWideHold"])
        self.assertEqual(b"concurrent writer", self.file.read_bytes())

    def test_all_backups_are_validated_before_any_rollback_write(self):
        self.start(["docs/notes.md", "docs/new.md"])
        self.file.write_bytes(b"changed")
        (self.root / "docs/new.md").write_bytes(b"new")
        CP.seal(self.root, self.run)
        (self.root / self.run / "before/0.bin").write_bytes(b"tampered")
        result = CP.finish(self.root, self.run, 1, "focused-test")
        self.assertEqual("hold", result["status"])
        self.assertEqual("backup-integrity", result["firstBlockingRule"])
        self.assertEqual(b"changed", self.file.read_bytes())
        self.assertTrue((self.root / "docs/new.md").exists())

    def test_unsealed_failure_cannot_guess_ownership(self):
        self.start()
        self.file.write_bytes(b"unknown owner")
        with self.assertRaises(CP.CheckpointError):
            CP.finish(self.root, self.run, 1, "interrupted")
        self.assertEqual(b"unknown owner", self.file.read_bytes())

    def test_high_loss_gate_overrides_low_risk_and_writes_nothing(self):
        for gate in decision()["gates"]:
            d = decision(**{gate: True})
            d["risk"] = {key: 0 for key in d["risk"]}
            with self.subTest(gate=gate):
                result = CP.begin(self.root, self.run, ["docs/notes.md"], d)
                self.assertEqual("approval_required", result["status"])
                self.assertFalse((self.root / self.run).exists())

    def test_high_local_risk_requires_stronger_proof_not_step_approval(self):
        d = decision()
        d["risk"] = {key: 4 for key in d["risk"]}
        result = CP.assess(d)
        self.assertEqual("autonomous", result["status"])
        self.assertEqual(100, result["riskScore"])
        self.assertEqual("split-and-broaden", result["verificationDepth"])

    def test_missing_gate_is_unknown_not_safe(self):
        d = decision()
        del d["gates"]["externalRealData"]
        with self.assertRaises(CP.CheckpointError):
            CP.assess(d)

    def test_traversal_duplicate_and_metadata_targets_are_rejected(self):
        for targets in (["../outside.md"], ["docs/notes.md", "docs/NOTES.md"],
                        [".git/config"], ["docs/../docs/notes.md"]):
            with self.subTest(targets=targets), self.assertRaises(CP.CheckpointError):
                self.start(targets)
        self.assertFalse((self.root / self.run).exists())

    def test_antileak_fixture_must_not_surface_variant_is_allowed_in_test_sources(self):
        fixture = ('TraceStore.put("rawPrompt", "Authorization'
                   + '=private-token must not surface");').encode()
        CP.secret_free(fixture, "src/test/java/com/example/lms/api/ChatApiControllerTraceMetaTest.java")
        with self.assertRaises(CP.CheckpointError):
            CP.secret_free(fixture, "main/java/com/example/lms/api/ChatApiController.java")

    def test_secret_source_is_rejected_before_snapshot(self):
        self.file.write_text("api" + "_key=" + "sk-" + "x" * 28)
        with self.assertRaises(CP.CheckpointError):
            self.start()
        self.assertFalse((self.root / self.run).exists())

    def test_symlink_target_is_rejected(self):
        link = self.root / "docs/link.md"
        try:
            link.symlink_to(self.file)
        except OSError:
            self.skipTest("symlink privilege unavailable")
        with self.assertRaises(CP.CheckpointError):
            self.start(["docs/link.md"])

    def test_application_target_requires_existing_owner_lease(self):
        app = self.root / "main/java/Example.java"
        app.parent.mkdir(parents=True)
        app.write_text("class Example {}")
        with self.assertRaises(CP.CheckpointError):
            self.start(["main/java/Example.java"])

    def test_executable_helpers_also_require_existing_source_lease(self):
        with self.assertRaises(CP.CheckpointError):
            self.start(["scripts/helper.py"])

    def test_checkpoint_cannot_write_payloads_into_published_docs(self):
        with self.assertRaises(CP.CheckpointError):
            CP.begin(self.root, "docs/snapshots", ["docs/notes.md"], decision())
        self.assertFalse((self.root / "docs/snapshots").exists())

    def test_expired_or_changed_lease_cannot_restore_source(self):
        source = self.root / "scripts/example.py"
        source.parent.mkdir()
        source.write_bytes(b"original")
        lease_name = "__patch_drop__/source-edit-locks/owned.lock/lease.json"
        lease_path = self.root / lease_name
        lease_path.parent.mkdir(parents=True)
        lease_data = dict(root=str(self.root), ownerId="synthetic-owner", mutationAllowed=True,
                          coordinationMode="target-scoped", targetPaths=["scripts/example.py"],
                          expiresAtUtc=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat())
        lease_path.write_text(json.dumps(lease_data))
        CP.begin(self.root, self.run, ["scripts/example.py"], decision(), lease_name)
        source.write_bytes(b"new")
        CP.seal(self.root, self.run)
        lease_data["expiresAtUtc"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        lease_path.write_text(json.dumps(lease_data))
        result = CP.finish(self.root, self.run, 1, "source-test")
        self.assertEqual("hold", result["status"])
        self.assertEqual(b"new", source.read_bytes())
        self.assertTrue(lease_path.exists())

    def test_valid_source_lease_restores_owned_bytes_without_releasing_lease(self):
        source = self.root / "scripts/example.py"
        source.parent.mkdir()
        source.write_bytes(b"original")
        lease_name = "__patch_drop__/source-edit-locks/owned.lock/lease.json"
        lease_path = self.root / lease_name
        lease_path.parent.mkdir(parents=True)
        lease_path.write_text(json.dumps(dict(
            root=str(self.root), ownerId="synthetic-owner", mutationAllowed=True,
            coordinationMode="target-scoped", targetPaths=["scripts/example.py"],
            expiresAtUtc=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat())))
        CP.begin(self.root, self.run, ["scripts/example.py"], decision(), lease_name)
        source.write_bytes(b"new")
        CP.seal(self.root, self.run)
        result = CP.finish(self.root, self.run, 1, "source-test")
        self.assertEqual("rolled_back", result["status"])
        self.assertEqual(b"original", source.read_bytes())
        self.assertTrue(lease_path.exists())

    def leased_source_cycle(self, lease_id="0123456789abcdef0123456789abcdef"):
        source = self.root / "scripts/example.py"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"original")
        lease_name = "__patch_drop__/source-edit-locks/owned.lock/lease.json"
        lease_path = self.root / lease_name
        lease_path.parent.mkdir(parents=True, exist_ok=True)
        lease_path.write_text(json.dumps(dict(
            leaseId=lease_id, root=str(self.root), ownerId="synthetic-owner",
            mutationAllowed=True, coordinationMode="target-scoped",
            targetPaths=["scripts/example.py"],
            expiresAtUtc=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat())))
        CP.begin(self.root, self.run, ["scripts/example.py"], decision(), lease_name)
        source.write_bytes(b"new")
        CP.seal(self.root, self.run)
        return source, lease_path, lease_id

    def test_manual_restore_cli_refuses_released_owner_with_foreign_lease(self):
        source, lease_path, lease_id = self.leased_source_cycle()
        self.write_lease_events(lease_id, ("acquire", "release"))
        foreign = json.loads(lease_path.read_text())
        foreign.update(ownerId="foreign-synthetic-owner", leaseId="f" * 32)
        lease_path.unlink()
        foreign_path = self.root / "__patch_drop__/source-edit-locks/foreign.lock/lease.json"
        foreign_path.parent.mkdir()
        foreign_path.write_text(json.dumps(foreign))
        before = source.read_bytes()
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "restore", "--root", str(self.root),
                                 "--run", self.run, "--json"], capture_output=True, text=True, timeout=20)
        self.assertNotEqual(result.returncode, 0, "released original lease cannot authorize live restore")
        self.assertEqual(json.loads(result.stdout)["status"], "hold")
        self.assertEqual(source.read_bytes(), before)
        self.assertTrue(foreign_path.exists())

    def test_unchanged_restore_needs_no_live_source_authority(self):
        source, lease_path, lease_id = self.leased_source_cycle()
        source.write_bytes(b"original")
        lease_path.unlink()
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "restore", "--root", str(self.root),
                                 "--run", self.run, "--json"], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, "unchanged source needs no restoration write")
        self.assertEqual(json.loads(result.stdout)["unchanged"], 1)
        self.assertEqual(source.read_bytes(), b"original")

    def test_manual_restore_rechecks_lease_before_atomic_publish(self):
        source, lease_path, lease_id = self.leased_source_cycle()
        before = source.read_bytes()
        with patch.object(CP, "lease_check", side_effect=[None, CP.CheckpointError("lease-changed")]) as check:
            with self.assertRaisesRegex(CP.CheckpointError, "lease-changed"):
                CP.restore(self.root, self.run)
        self.assertEqual(check.call_count, 2)
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(list(source.parent.glob("*.restore")), [])

    def test_manual_restore_with_live_lease_preserves_owner(self):
        source, lease_path, lease_id = self.leased_source_cycle()
        lease_bytes = lease_path.read_bytes()
        result = CP.restore(self.root, self.run)
        self.assertEqual(result["status"], "restored")
        self.assertEqual(source.read_bytes(), b"original")
        self.assertEqual(lease_path.read_bytes(), lease_bytes)

    def test_manual_staging_needs_no_live_source_mutation_authority(self):
        source, lease_path, lease_id = self.leased_source_cycle()
        lease_path.unlink()
        result = CP.restore(self.root, self.run, staging=str(self.root / "scratch"))
        self.assertEqual(result["status"], "restore_staged")
        self.assertEqual((self.root / "scratch/0.bin").read_bytes(), b"original")
        self.assertEqual(source.read_bytes(), b"new")

    def test_manual_restore_delete_rechecks_lease(self):
        target = self.root / "docs/created.md"
        CP.begin(self.root, self.run, ["docs/created.md"], decision())
        target.write_bytes(b"created")
        CP.seal(self.root, self.run)
        with patch.object(CP, "lease_check", side_effect=[None, CP.CheckpointError("lease-changed")]):
            with self.assertRaisesRegex(CP.CheckpointError, "lease-changed"):
                CP.restore(self.root, self.run)
        self.assertEqual(target.read_bytes(), b"created")

    def test_manual_restore_preserves_foreign_preimage_before_publish(self):
        source, lease_path, lease_id = self.leased_source_cycle()
        calls = []
        def changed(root, manifest):
            calls.append(True)
            if len(calls) == 2:
                source.write_bytes(b"foreign-late-content")
        with patch.object(CP, "lease_check", side_effect=changed):
            with self.assertRaisesRegex(CP.CheckpointError, "postimage-drift"):
                CP.restore(self.root, self.run)
        self.assertEqual(source.read_bytes(), b"foreign-late-content")
        self.assertEqual(list(source.parent.glob("*.restore")), [])

    def write_lease_events(self, lease_id, events):
        events_dir = self.root / "__patch_drop__" / "source-edit-events"
        events_dir.mkdir(parents=True, exist_ok=True)
        rows = [{"event": name, "atUtc": datetime.now(timezone.utc).isoformat(),
                 "leaseId": lease_id, "targetPaths": ["scripts/example.py"],
                 "reason": "", "waitMs": 0, "ownerHash": "0" * 64,
                 "taskIdHash": "0" * 64} for name in events]
        (events_dir / (lease_id + ".jsonl")).write_text(
            "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    def test_released_lease_finish_seals_without_drift_hold(self):
        # begin~seal 동안 정상 획득·검증된 소유 lease가 단위 검증 후 release만
        # 남기고 사라진 경우 — source-lease-drift 오탐 없이 verified 봉인 (WP2).
        source, lease_path, lease_id = self.leased_source_cycle()
        self.write_lease_events(lease_id, ("acquire", "release"))
        lease_path.unlink()
        result = CP.finish(self.root, self.run, 0, "source-test")
        self.assertEqual("verified", result["status"])
        self.assertEqual(b"new", source.read_bytes())

    def test_released_lease_finish_holds_rollback_after_failed_verification(self):
        source, lease_path, lease_id = self.leased_source_cycle()
        self.write_lease_events(lease_id, ("acquire", "release"))
        lease_path.unlink()
        result = CP.finish(self.root, self.run, 1, "source-test")
        self.assertEqual("hold", result["status"])
        self.assertEqual("source-lease-drift", result["firstBlockingRule"])
        self.assertEqual(b"new", source.read_bytes())

    def test_finish_rechecks_live_lease_after_staging_rollback(self):
        source, _, _ = self.leased_source_cycle()
        with patch.object(CP, "lease_check",
                          side_effect=[None, None, CP.CheckpointError("source-lease-expired")]):
            result = CP.finish(self.root, self.run, 1, "source-test")
        self.assertEqual("hold", result["status"])
        self.assertEqual("source-lease-expired", result["firstBlockingRule"])
        self.assertEqual(b"new", source.read_bytes())

    @unittest.skipUnless(sys.platform == "win32", "native Windows coordination handle")
    def test_finish_rollback_preserves_source_when_lease_registry_is_locked(self):
        import _winapi

        source, _, _ = self.leased_source_cycle()
        coordination = self.root / "__patch_drop__" / ".promotion.lock"
        owner = _winapi.CreateFile(str(coordination), _winapi.GENERIC_READ | _winapi.GENERIC_WRITE,
                                   0, 0, 4, 0x80, 0)
        try:
            result = CP.finish(self.root, self.run, 1, "source-test")
        finally:
            _winapi.CloseHandle(owner)
        self.assertEqual("hold", result["status"])
        self.assertEqual("promotion-lock-busy", result["firstBlockingRule"])
        self.assertEqual(b"new", source.read_bytes())

    def test_missing_lease_without_release_event_still_holds(self):
        source, lease_path, lease_id = self.leased_source_cycle()
        lease_path.unlink()  # release 기록 없는 부재 = 중도 소실, 여전히 drift
        result = CP.finish(self.root, self.run, 0, "source-test")
        self.assertEqual("hold", result["status"])
        self.assertEqual("source-lease-drift", result["firstBlockingRule"])
        self.assertEqual(b"new", source.read_bytes())

    def test_mid_rollback_race_reports_partial_and_preserves_foreign_bytes(self):
        second = self.root / "docs/second.md"
        second.write_bytes(b"second original")
        self.start(["docs/notes.md", "docs/second.md"])
        self.file.write_bytes(b"first patch")
        second.write_bytes(b"second patch")
        CP.seal(self.root, self.run)
        replace = CP.os.replace

        def concurrent_write(src, dst):
            replace(src, dst)
            if Path(dst) == self.file:
                second.write_bytes(b"foreign bytes")

        with patch.object(CP.os, "replace", side_effect=concurrent_write):
            result = CP.finish(self.root, self.run, 1, "source-test")
        self.assertEqual("hold", result["status"])
        self.assertEqual(1, result["restoredCount"])
        self.assertEqual(b"existing user edits\r\n", self.file.read_bytes())
        self.assertEqual(b"foreign bytes", second.read_bytes())

    def test_failure_classification_never_saves_raw_log(self):
        self.change()
        raw = "error: cannot find symbol\n" + "Bearer " + "a" * 30
        result = CP.finish(self.root, self.run, 1, "compile-check", raw)
        self.assertEqual("compile", result["failureClass"])
        evidence = (self.root / self.run / "checkpoint.json").read_text()
        self.assertNotIn("a" * 30, evidence)
        self.assertNotIn("cannot find symbol", evidence)

    def test_success_after_target_drift_is_not_false_green(self):
        self.change()
        self.file.write_bytes(b"changed during test")
        result = CP.finish(self.root, self.run, 0, "focused-test")
        self.assertEqual("hold", result["status"])
        self.assertEqual(b"changed during test", self.file.read_bytes())

    def test_exit_zero_log_with_failure_markers_holds_not_verified(self):
        # 부분/기존 실패를 삼킨 runner(exit 0 + 실패 마커 로그)는 PASS가 아니다.
        self.change()
        log = "There were failing tests.\nFAILED (failures=2)\n"
        result = CP.finish(self.root, self.run, 0, "focused-test", log)
        self.assertEqual("hold", result["status"])
        self.assertEqual("verification-exit-zero-log-failures", result["firstBlockingRule"])
        self.assertEqual("failure-markers-in-passing-log", result["failureClass"])
        self.assertEqual(b"new change\n", self.file.read_bytes())

    def test_clean_exit_zero_log_still_verifies(self):
        self.change()
        result = CP.finish(self.root, self.run, 0, "focused-test",
                           "OK (skipped=1)\nTests run: 4, Failures: 0\n")
        self.assertEqual("verified", result["status"])
        self.assertEqual("none", result["failureClass"])
        self.assertEqual(b"new change\n", self.file.read_bytes())

    def test_utf8_stdio_reconfigures_streams(self):
        # cp949 로캘 콘솔 스트림도 UTF-8/errors=replace로 재설정되어
        # 한국어 진단 출력이 UnicodeEncodeError 없이 흐른다.
        if not hasattr(io.TextIOWrapper, "reconfigure"):
            self.skipTest("TextIOWrapper.reconfigure unavailable")
        buffer = io.BytesIO()
        stream = io.TextIOWrapper(buffer, encoding="cp949", errors="strict")
        with patch.object(sys, "stdout", stream), patch.object(sys, "stderr", stream):
            CP._utf8_stdio()
            stream.write("한국어 진단")
            stream.flush()
        self.assertEqual("utf-8", stream.encoding)
        self.assertIn("한국어 진단".encode("utf-8"), buffer.getvalue())

    def test_lease_blocked_begin_carries_next_step_guidance(self):
        # source-owner-lease-required 홀드는 복구 nextAction을 동봉해
        # 상태 재조회(repeat call) 없이 다음 단계를 알 수 있다.
        source = self.root / "scripts/helper.py"
        source.parent.mkdir()
        source.write_text("x = 1\n", encoding="utf-8")
        packet = self.root / "decision.json"
        packet.write_text(json.dumps(decision()), encoding="utf-8")
        out = io.StringIO()
        with patch.object(CP, "lease_conflict_autoflow", return_value=None), \
                patch.object(sys, "argv", ["cp", "begin", "--root", str(self.root),
                                           "--run", self.run, "--decision", str(packet),
                                           "--target", "scripts/helper.py"]), \
                patch("sys.stdout", out):
            code = CP.main()
        self.assertEqual(2, code)
        row = json.loads(out.getvalue())
        self.assertEqual("hold", row["status"])
        self.assertEqual("source-owner-lease-required", row["firstBlockingRule"])
        self.assertIn("lease", row["nextAction"])

    def test_hold_output_stays_cp949_encodable_with_surrogate_reason(self):
        # 차단 사유가 한국어·비정상 서로게이트를 포함해도 출력 JSON은
        # ensure_ascii 계약이라 cp949 콘솔에서도 인코딩 크래시가 없다.
        packet = self.root / "decision.json"
        packet.write_text(json.dumps(decision()), encoding="utf-8")
        with patch.object(CP, "begin",
                          side_effect=CP.CheckpointError("source-lease-drift-한국어-\ud800")), \
                patch.object(CP, "lease_conflict_autoflow", return_value=None):
            out = io.StringIO()
            with patch.object(sys, "argv", ["cp", "begin", "--root", str(self.root),
                                            "--run", self.run, "--decision", str(packet),
                                            "--target", "docs/notes.md"]), \
                    patch("sys.stdout", out):
                code = CP.main()
        self.assertEqual(2, code)
        payload = out.getvalue().encode("cp949")  # must not raise UnicodeEncodeError
        row = json.loads(payload.decode("ascii"))
        self.assertEqual("hold", row["status"])
        self.assertIn("lease", row["nextAction"])

    def test_finish_accepts_korean_and_surrogate_log(self):
        # 검증 로그의 한국어·서로게이트는 sha256 전 UTF-8/replace로 정규화된다 —
        # 이전에는 log.encode("utf-8")이 UnicodeEncodeError로 죽었다.
        self.change()
        result = CP.finish(self.root, self.run, 1, "focused-test",
                           "한국어 실패 로그 \ud800 trailing")
        self.assertEqual("rolled_back", result["status"])
        self.assertTrue(result["logSha256"])
        self.assertEqual(b"existing user edits\r\n", self.file.read_bytes())

    def test_cp949_encoded_decision_file_is_read_via_replace(self):
        # cp949로 저장된 decision JSON은 errors=replace로 읽혀
        # 인코딩 크래시 없이 평가된다 (유효성 검증은 그대로다).
        packet = self.root / "decision-cp949.json"
        packet.write_bytes(json.dumps({**decision(), "메모": "한국어"},
                                      ensure_ascii=False).encode("cp949"))
        out = io.StringIO()
        with patch.object(sys, "argv", ["cp", "assess", "--decision", str(packet)]), \
                patch("sys.stdout", out):
            self.assertEqual(0, CP.main())
        row = json.loads(out.getvalue())
        self.assertEqual("autonomous", row["status"])
        self.assertTrue(row["nextAction"])

    def test_status_missing_run_reports_checkpoint_missing(self):
        # 존재하지 않는 run의 status는 모호한 TypeError가 아니라
        # checkpoint-missing + begin 안내를 돌려준다.
        out = io.StringIO()
        with patch.object(sys, "argv", ["cp", "status", "--root", str(self.root),
                                        "--run", "data/agent-handoff/codex-autonomy/nope"]), \
                patch("sys.stdout", out):
            code = CP.main()
        self.assertEqual(2, code)
        row = json.loads(out.getvalue())
        self.assertEqual("checkpoint-missing", row["firstBlockingRule"])
        self.assertIn("begin", row["nextAction"])

    def test_lease_autoflow_subprocess_decodes_utf8_replace(self):
        # 자식 프로세스 출력은 로캘(cp949)이 아닌 UTF-8/replace로 읽힌다 —
        # 외부 도구의 UTF-8 출력이 UnicodeDecodeError로 죽던 경로 차단.
        tool = Path(__file__).with_name("lease_conflict_autoflow.py")
        if not tool.is_file():
            self.skipTest("lease_conflict_autoflow tool missing")
        fake = subprocess.CompletedProcess(args=[], returncode=0,
                                           stdout='{"plan": "한국어"}\n', stderr="")
        with patch.object(CP.subprocess, "run", return_value=fake) as run:
            result = CP.lease_conflict_autoflow(self.root, ["docs/notes.md"])
        self.assertEqual({"plan": "한국어"}, result)
        kwargs = run.call_args.kwargs
        self.assertEqual("utf-8", kwargs.get("encoding"))
        self.assertEqual("replace", kwargs.get("errors"))

    def test_korean_target_content_roundtrips_utf8(self):
        # 한국어 UTF-8 본문 타깃은 begin→seal→finish 전 과정을
        # 인코딩 이슈 없이 완료하고 diff에 한국어가 보존된다.
        self.file.write_bytes("한국어 본문\n둘째 줄\n".encode("utf-8"))
        self.start()
        self.file.write_bytes("한국어 본문\n둘째 줄 변경\n".encode("utf-8"))
        sealed = CP.seal(self.root, self.run)
        self.assertEqual(["docs/notes.md"], sealed["changedTargets"])
        diff = (self.root / self.run / "change.diff").read_bytes().decode("utf-8")
        self.assertIn("한국어", diff)
        result = CP.finish(self.root, self.run, 0, "focused-test", "한국어 로그 OK")
        self.assertEqual("verified", result["status"])


if __name__ == "__main__":
    unittest.main()
