"""Focused Windows fixtures for the daily documentation maintenance entry point."""

import base64
from datetime import date
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import doc_maintenance as maintenance


@unittest.skipUnless(os.name == "nt", "Windows scheduled workflow")
class MaintenanceTest(unittest.TestCase):
    def setUp(self):
        base = maintenance.ROOT / maintenance.STATE
        base.parent.mkdir(parents=True, exist_ok=True)
        self.root = base.parent / ("fixture-" + uuid4().hex)
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.state = self.root / "state"
        self.state.mkdir()
        self.settings = maintenance.config(maintenance.ROOT)
        self.tracked = set()
        self.leased = set()
        # Exercise the built-in default without loading the host's dispatcher policy.
        host_home = patch.object(maintenance.Path, "home", return_value=self.root)
        host_home.start()
        self.addCleanup(host_home.stop)
        tracked = patch.object(maintenance, "tracked_paths", side_effect=lambda root: self.tracked)
        leases = patch.object(maintenance, "lease_conflicts",
                             side_effect=lambda root, paths: set(paths) & self.leased)
        tracked.start()
        leases.start()
        self.addCleanup(tracked.stop)
        self.addCleanup(leases.stop)
        ownership = patch.object(maintenance, "target_lease", return_value=nullcontext(), create=True)
        ownership.start()
        self.addCleanup(ownership.stop)

    def file(self, relative, body=b"sample backup\r\n", age=90):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        timestamp = time.time() - age * 86400
        os.utime(path, (timestamp, timestamp))
        return path

    def plan(self):
        return maintenance.plan(self.root, self.settings)

    def managed_admission(self, **updates):
        admission = {
            "ok": True,
            "reason": "free_verified",
            "requestedModel": "swe-2-1-max",
            "isFree": True,
            "costTier": "Free",
            "cloudSession": False,
            "paidFallbackBlocked": True,
            "requiresPolicyRecheck": False,
        }
        admission.update(updates)
        return admission

    def write_managed_policy(self, admission=None, module_body=None, cooldown=None):
        dispatcher = self.root / "grokbot-tools" / "devin-dispatch"
        dispatcher.mkdir(parents=True, exist_ok=True)
        if module_body is None:
            admission = self.managed_admission() if admission is None else admission
            module_body = (
                "ALLOWED_MANAGED_MODELS = ('swe-2-1-max', 'swe-2-max', 'swe-2-flash-max')\n"
                "def load_managed_policy():\n"
                "    return {'model': 'swe-2-1-max'}\n"
                "def check_model_admission(model, write_alert=False):\n"
                f"    return {admission!r}\n"
            )
        (dispatcher / "swe21_policy.py").write_text(module_body, encoding="utf-8")
        if cooldown is None:
            cooldown = {
                "scopeVersion": 1,
                "account": {"active": False},
                "models": {"swe-2-1-max": {"active": False}},
                "recovery": {"probePending": False},
                "stateUnconfirmed": False,
                "authHold": False,
            }
        if cooldown is not False:
            (dispatcher / "ratelimit-cooldown.json").write_text(json.dumps(cooldown), encoding="utf-8")
        return dispatcher

    def test_dry_plan_protects_references_tracking_leases_instructions_and_links(self):
        eligible = "docs/kb/eligible.md.bak"
        loop = "backups/loop-20261001-120000-docs-abc/meeting.preimage.md"
        protected = [
            "docs/kb/tracked.md.bak", "docs/kb/linked.md.bak", "docs/kb/leased.md.bak",
            "docs/kb/mentioned.md.bak", "docs/kb/also-mentioned.md.bak", "docs/kb/AGENTS.md.bak",
            "docs/kb/auth.json.md.bak", "docs/kb/live.md", "docs/kb/current.md.bak",
            "docs/kb/sub/extra.md.bak", "backups/other/extra.md.bak",
            "backups/loop-20261001-120000-docs-abc/source.preimage.py",
        ]
        self.file(eligible)
        self.file(loop)
        for relative in protected:
            if relative != "docs/kb/linked.md.bak":
                self.file(relative, age=1 if "current" in relative else 90)
        os.link(self.file("fixture.bin"), self.root / "docs/kb/linked.md.bak")
        self.file(".agents/skills/fixture/SKILL.md", b"Use also-mentioned.md.bak.")
        self.file("docs/AGENTS.md", "See MENTIONED.MD.BAK".encode("utf-16"))
        self.tracked.add("docs/kb/tracked.md.bak")
        self.leased.add("docs/kb/leased.md.bak")
        self.assertEqual({row["original"] for row in self.plan()}, {eligible, loop})
        self.assertTrue(all((self.root / relative).exists() for relative in protected + [eligible, loop]))
        self.assertEqual(list(self.state.iterdir()), [])

    def test_count_byte_and_age_limits(self):
        self.settings.update(maximumFilesPerRun=1, maximumBytesPerRun=7)
        self.file("docs/kb/oversize.md.bak", b"12345678", age=99)
        self.file("docs/kb/first.md.bak", b"12345", age=91)
        self.file("docs/kb/second.md.bak", b"12", age=90)
        self.file("docs/kb/fresh.md.bak", b"123", age=1)
        self.assertEqual([row["original"] for row in self.plan()], ["docs/kb/first.md.bak"])

    def test_excluded_old_files_do_not_starve_the_next_candidate(self):
        self.settings.update(maximumFilesPerRun=1)
        self.file("docs/kb/oldest.md.bak", age=100)
        self.file("docs/kb/older.md.bak", age=99)
        self.file("docs/kb/next.md.bak", age=98)
        self.file("docs/kb/active.md", b"Keep oldest.md.bak")
        self.leased.add("docs/kb/older.md.bak")
        self.assertEqual([row["original"] for row in self.plan()], ["docs/kb/next.md.bak"])

    def test_quarantine_manifest_and_idempotent_byte_exact_restore(self):
        relative = "docs/kb/recover.md.bak"
        payload = b"exact\r\nbytes\x00\n"
        source = self.file(relative, payload)
        entries = self.plan()
        run_id = maintenance.quarantine(self.root, self.state, entries)
        run = self.state / "quarantine" / run_id
        manifest = json.loads((run / "manifest.json").read_bytes())
        self.assertEqual(manifest["entries"], entries)
        archived = run / "files" / relative
        self.assertFalse(source.exists())
        self.assertEqual(archived.read_bytes(), payload)
        self.assertEqual(maintenance.sha256_file(archived), entries[0]["sha256"])
        self.assertEqual(maintenance.restore(self.root, self.state, run_id), 1)
        self.assertEqual(source.read_bytes(), payload)
        self.assertEqual(maintenance.restore(self.root, self.state, run_id), 0)

    def test_restore_refuses_collision_tamper_and_traversal(self):
        relative = "docs/kb/recover.md.bak"
        source = self.file(relative)
        run_id = maintenance.quarantine(self.root, self.state, self.plan())
        run = self.state / "quarantine" / run_id
        archived = run / "files" / relative
        source.write_bytes(b"new owner")
        with self.assertRaisesRegex(maintenance.Blocked, "destination-in-use"):
            maintenance.restore(self.root, self.state, run_id)
        self.assertEqual(source.read_bytes(), b"new owner")
        source.unlink()
        archived.write_bytes(b"tampered")
        with self.assertRaisesRegex(maintenance.Blocked, "restore-integrity-failure"):
            maintenance.restore(self.root, self.state, run_id)
        self.assertFalse(source.exists())
        self.assertTrue(archived.exists())
        with self.assertRaisesRegex(maintenance.Blocked, "invalid-run-id"):
            maintenance.restore(self.root, self.state, "../elsewhere")
        manifest_path = run / "manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest["entries"][0]["original"] = "docs/kb/../outside.md.bak"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(maintenance.Blocked, "invalid-manifest-path"):
            maintenance.restore(self.root, self.state, run_id)

    def test_interrupted_apply_has_a_restorable_manifest(self):
        first = self.file("docs/kb/first.md.bak", age=100)
        second = self.file("docs/kb/second.md.bak")
        entries = self.plan()
        self.leased.add("docs/kb/second.md.bak")
        with self.assertRaisesRegex(maintenance.Blocked, "candidate-changed-after-plan"):
            maintenance.quarantine(self.root, self.state, entries)
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        run_id = next((self.state / "quarantine").iterdir()).name
        self.assertEqual(maintenance.restore(self.root, self.state, run_id), 1)
        self.assertTrue(first.exists())

    def test_reference_appearing_after_plan_prevents_archive(self):
        source = self.file("docs/kb/keep.md.bak")
        entries = self.plan()
        self.file("docs/kb/use.md", b"Use keep.md.bak.")
        with self.assertRaisesRegex(maintenance.Blocked, "candidate-changed-after-plan"):
            maintenance.quarantine(self.root, self.state, entries)
        self.assertTrue(source.exists())

    def test_overlap_lock(self):
        with maintenance.run_lock(self.state):
            with self.assertRaisesRegex(maintenance.Blocked, "already-running"):
                with maintenance.run_lock(self.state):
                    self.fail("second owner acquired overlap lock")
        with maintenance.run_lock(self.state):
            pass

    def test_parent_replaced_by_junction_before_move_is_rejected(self):
        import _winapi
        source = self.file("docs/kb/keep.md.bak")
        entries = self.plan()
        outside = self.root / "outside"
        outside.mkdir()
        other = outside / source.name
        other.write_bytes(source.read_bytes())
        displaced = self.root / "displaced"
        original_matches = maintenance.matches
        swapped = []

        def race(path, entry, check_mtime=False):
            result = original_matches(path, entry, check_mtime)
            if path == source and check_mtime and not swapped:
                source.parent.rename(displaced)
                _winapi.CreateJunction(str(outside), str(source.parent))
                swapped.append(True)
            return result

        try:
            with patch.object(maintenance, "matches", side_effect=race):
                with self.assertRaises((maintenance.Blocked, OSError)):
                    maintenance.quarantine(self.root, self.state, entries)
            self.assertTrue(other.exists(), "redirected file was moved")
            self.assertTrue((displaced / source.name).exists())
        finally:
            if swapped:
                os.rmdir(source.parent)
                displaced.rename(source.parent)

    def test_partial_apply_receipt_contains_restorable_archive_id(self):
        first = self.file("docs/kb/first.md.bak", age=100)
        self.file("docs/kb/second.md.bak")
        entries = self.plan()
        self.leased.add("docs/kb/second.md.bak")
        with patch.object(maintenance, "ROOT", self.root), patch.object(maintenance, "STATE", "state"), \
             patch.object(maintenance, "config", return_value=self.settings), \
             patch.object(maintenance, "plan", return_value=entries), \
             patch.object(maintenance.sys, "argv", ["doc_maintenance.py", "--apply", "--offline"]):
            self.assertEqual(maintenance.main(), 1)
        receipt = json.loads((self.state / "last-run.json").read_bytes())
        self.assertIsNotNone(receipt.get("archiveId"))
        self.assertEqual(receipt["count"], 1)
        self.assertEqual(maintenance.restore(self.root, self.state, receipt["archiveId"]), 1)
        self.assertTrue(first.exists())

    def test_archive_directory_creation_cannot_follow_swapped_parent(self):
        import _winapi
        self.file("docs/kb/recover.md.bak")
        entries = self.plan()
        outside = self.root / "outside"
        outside.mkdir()
        displaced = self.root / "displaced-run"
        attempted, swapped = [], []
        real_mkdir = Path.mkdir
        real_create = maintenance.native_files._nt_create

        def inject():
            if attempted:
                return
            attempted.append(True)
            run = next((self.state / "quarantine").iterdir())
            try:
                run.rename(displaced)
            except PermissionError:
                return
            _winapi.CreateJunction(str(outside), str(run))
            swapped.append(run)

        def mkdir(path, *args, **kwargs):
            if "files" in path.parts and path.name == "kb":
                inject()
            return real_mkdir(path, *args, **kwargs)

        def create(parent, name, *args, **kwargs):
            if name == "files":
                inject()
            return real_create(parent, name, *args, **kwargs)

        try:
            with patch.object(Path, "mkdir", new=mkdir), \
                 patch.object(maintenance.native_files, "_nt_create", side_effect=create):
                try:
                    maintenance.quarantine(self.root, self.state, entries)
                except (maintenance.Blocked, OSError):
                    pass
            self.assertTrue(attempted)
            self.assertEqual(list(outside.iterdir()), [], "directory creation escaped to junction target")
        finally:
            if swapped:
                os.rmdir(swapped[0])
                displaced.rename(swapped[0])

    def test_completed_move_is_recorded_when_lease_release_fails(self):
        @contextmanager
        def failing_release(*args):
            yield
            raise maintenance.Blocked("owned-lease-release-unconfirmed")

        source = self.file("docs/kb/recover.md.bak")
        with patch.object(maintenance, "target_lease", side_effect=failing_release):
            with self.assertRaisesRegex(maintenance.Blocked, "release-unconfirmed"):
                maintenance.quarantine(self.root, self.state, self.plan())
        receipt = json.loads((self.state / "last-run.json").read_bytes())
        self.assertEqual(receipt["count"], 1)
        self.assertFalse(source.exists())
        self.assertEqual(maintenance.restore(self.root, self.state, receipt["archiveId"]), 1)

    def test_empty_run_reports_python_executor_and_noop(self):
        with patch.object(maintenance, "ROOT", self.root), patch.object(maintenance, "STATE", "state"), \
             patch.object(maintenance, "config", return_value=self.settings), \
             patch.object(maintenance, "plan", return_value=[]), \
             patch.object(maintenance.sys, "argv", ["doc_maintenance.py", "--apply"]):
            self.assertEqual(maintenance.main(), 0)
        receipt = json.loads((self.state / "last-run.json").read_bytes())
        self.assertEqual(receipt.get("executor"), "python")
        self.assertEqual(receipt["status"], "noop")
        self.assertEqual(receipt["route"], "python-local-no-candidates")


    def test_managed_policy_denials_fail_closed_and_latch_without_bridge_call(self):
        bridge = self.root / "fake_devin.py"
        bridge.write_bytes(b"")
        admissions = [
            self.managed_admission(ok=False, reason="free_window_expired_recheck_required"),
            self.managed_admission(costTier="Paid", isFree=False),
            self.managed_admission(cloudSession=True),
            self.managed_admission(requestedModel="swe-2-1-lightning"),
            self.managed_admission(requiresPolicyRecheck=True),
        ]
        for admission in admissions:
            with self.subTest(reason=admission["reason"], model=admission["requestedModel"]):
                self.write_managed_policy(admission=admission, cooldown=False)
                state = self.state / uuid4().hex
                state.mkdir()
                attempted = []

                def fake(args, **kwargs):
                    attempted.append(args)
                    return subprocess.CompletedProcess(args, 0, b"{}", b"")

                route = maintenance.devin_route(state, self.settings, offline=False,
                                                today=date(2026, 11, 29), bridge=bridge, invoke=fake)
                self.assertEqual(route, "python-local-free-window-blocked")
                self.assertEqual(maintenance.devin_route(state, self.settings, offline=False,
                                                         today=date(2026, 11, 30), bridge=bridge, invoke=fake),
                                 "python-local-review-paused")
                self.assertEqual(attempted, [])

    def test_policy_probe_error_has_no_default_model_fallback(self):
        bridge = self.root / "fake_devin.py"
        bridge.write_bytes(b"")
        self.write_managed_policy(module_body="raise RuntimeError('broken policy fixture')\n")
        attempted = []

        def fake(args, **kwargs):
            attempted.append(args)
            return subprocess.CompletedProcess(args, 0, b"{}", b"")

        route = maintenance.devin_route(self.state, self.settings, offline=False,
                                        today=date(2026, 11, 29), bridge=bridge, invoke=fake)
        self.assertEqual(route, "python-local-free-window-blocked")
        self.assertEqual(maintenance.devin_route(self.state, self.settings, offline=False,
                                                 today=date(2026, 11, 30), bridge=bridge, invoke=fake),
                         "python-local-review-paused")
        self.assertEqual(attempted, [])
        latch = json.loads((self.state / "devin-review-state.json").read_bytes())
        self.assertEqual(latch["route"], "python-local-free-window-blocked")

    def test_active_cooldown_is_transient_and_never_invokes_bridge(self):
        bridge = self.root / "fake_devin.py"
        bridge.write_bytes(b"")
        active = {
            "scopeVersion": 1,
            "account": {"active": True, "cooldownUntilUtc": "2999-01-01T00:00:00+00:00"},
            "models": {"swe-2-1-max": {"active": False}},
            "recovery": {"probePending": False},
            "stateUnconfirmed": False,
            "authHold": False,
        }
        dispatcher = self.write_managed_policy(
            module_body="raise RuntimeError('policy must not load during cooldown')\n",
            cooldown=active)
        attempted = []

        def fake(args, **kwargs):
            attempted.append(args)
            return subprocess.CompletedProcess(args, 0,
                b'{"status":"response_verified","modelId":"swe-2-1-max","generationRequests":1,'
                b'"catalogCostTier":"Free","cloudAllowed":false}', b"")

        for _ in range(2):
            self.assertEqual(maintenance.devin_route(self.state, self.settings, offline=False,
                                                     today=date(2026, 11, 29), bridge=bridge, invoke=fake),
                             "python-local-rate-limit-cooldown")
        self.assertEqual(attempted, [])
        self.assertFalse((self.state / "devin-review-state.json").exists())
        recovered = {
            "scopeVersion": 1,
            "account": {
                "active": False,
                "cooldownUntilUtc": "2000-01-01T00:00:00+00:00",
                "recoveredUntilUtc": "2000-01-01T00:00:00+00:00",
            },
            "models": {"swe-2-1-max": {"active": False}},
            "recovery": {"probePending": False},
            "stateUnconfirmed": False,
            "authHold": False,
        }
        (dispatcher / "ratelimit-cooldown.json").write_text(json.dumps(recovered), encoding="utf-8")
        self.write_managed_policy(cooldown=False)
        self.assertEqual(maintenance.devin_route(self.state, self.settings, offline=False,
                                                 today=date(2026, 11, 29), bridge=bridge, invoke=fake),
                         "free-devin-reviewed-python-local")
        self.assertEqual(len(attempted), 1)

    def test_missing_or_corrupt_rate_limit_state_fails_closed_in_managed_mode(self):
        bridge = self.root / "fake_devin.py"
        bridge.write_bytes(b"")
        for mode in ("missing", "corrupt"):
            with self.subTest(mode=mode):
                dispatcher = self.write_managed_policy(cooldown=False)
                if mode == "corrupt":
                    (dispatcher / "ratelimit-cooldown.json").write_text("not json", encoding="utf-8")
                state = self.state / uuid4().hex
                state.mkdir()
                attempted = []

                def fake(args, **kwargs):
                    attempted.append(args)
                    return subprocess.CompletedProcess(args, 0, b"{}", b"")

                self.assertEqual(maintenance.devin_route(state, self.settings, offline=False,
                                                         today=date(2026, 11, 29), bridge=bridge, invoke=fake),
                                 "python-local-rate-limit-unverified")
                self.assertEqual(maintenance.devin_route(state, self.settings, offline=False,
                                                         today=date(2026, 11, 30), bridge=bridge, invoke=fake),
                                 "python-local-review-paused")
                self.assertEqual(attempted, [])

    def test_cutoff_offline_missing_bridge_and_no_repeated_auth_error(self):
        before = date(2026, 11, 30)
        cutoff = self.settings["devinCutoffKst"]
        bridge = self.root / "fake_devin.py"
        attempted = []

        def fake(args, **kwargs):
            attempted.append(args)
            return subprocess.CompletedProcess(args, 1, b'{"reason":"authentication_required"}', b"")

        def route(today=before, offline=False):
            return maintenance.devin_route(self.state, self.settings, offline=offline,
                                           today=today, bridge=bridge, invoke=fake)

        self.assertEqual(route(), "python-local-missing-bridge")
        bridge.write_bytes(b"")
        self.assertEqual(route(today=cutoff), "python-local-cutoff")
        self.assertEqual(route(offline=True), "python-local-offline")
        self.assertEqual(len(attempted), 0)
        self.assertEqual(route(), "python-local-review-failed")
        self.assertEqual(route(today=date(2026, 11, 29)), "python-local-review-paused")
        self.assertEqual(len(attempted), 1)
        self.assertEqual(attempted[0][attempted[0].index("--model") + 1], "swe-2-1-max")
        self.assertIn("--run-id", attempted[0])
        packet = json.loads((self.state / "public-devin-review.json").read_bytes())
        self.assertEqual(packet, maintenance.PACKET)

    def test_verified_review_is_limited_to_one_request_per_day(self):
        bridge = self.root / "fake_devin.py"
        bridge.write_bytes(b"")
        attempted = []

        def fake(args, **kwargs):
            attempted.append(args)
            return subprocess.CompletedProcess(args, 0,
                b'{"status":"response_verified","modelId":"swe-2-1-max","generationRequests":1,'
                b'"catalogCostTier":"Free","cloudAllowed":false}', b"")

        def route(day):
            return maintenance.devin_route(self.state, self.settings, offline=False,
                                           today=day, bridge=bridge, invoke=fake)

        self.assertEqual(route(date(2026, 11, 29)), "free-devin-reviewed-python-local")
        self.assertEqual(route(date(2026, 11, 29)), "python-local-reviewed-today")
        self.assertEqual(route(date(2026, 11, 30)), "free-devin-reviewed-python-local")
        self.assertEqual(len(attempted), 2)

    def test_403_429_and_paid_receipts_latch_without_alternate_provider(self):
        bridge = self.root / "fake_devin.py"
        bridge.write_bytes(b"")
        for code, body, first_route in [
            (1, b'{"reason":"403"}', "python-local-review-failed"),
            (1, None, "python-local-review-failed"),
            (1, b'{"reason":"429"}', "python-local-rate-limit-cooldown"),
            (1, b'{"status":"evidence_needed","reason":"exact_swe2_model_evidence_needed",'
                b'"generationRequests":0}', "python-local-free-window-blocked"),
            (0, b'{"status":"response_verified","modelId":"swe-2-1-max","generationRequests":1,'
                b'"catalogCostTier":"Paid","cloudAllowed":false}', "python-local-free-window-blocked"),
            (0, b'{"status":"response_verified","modelId":"swe-2-1-max","generationRequests":2,'
                b'"catalogCostTier":"Free","cloudAllowed":false}', "python-local-review-failed"),
            (0, b'{"status":"response_verified","modelId":"swe-2-1-max","generationRequests":true,'
                b'"catalogCostTier":"Free","cloudAllowed":false}', "python-local-review-failed"),
        ]:
            with self.subTest(body=body):
                state = self.state / uuid4().hex
                state.mkdir()
                with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                    [], code, body, b""
                )) as invoke:
                    route = maintenance.devin_route
                    self.assertEqual(route(state, self.settings, offline=False, bridge=bridge,
                                           today=date(2026, 11, 29), invoke=invoke),
                                     first_route)
                    self.assertEqual(route(state, self.settings, offline=False, bridge=bridge,
                                           today=date(2026, 11, 30), invoke=invoke),
                                     "python-local-review-paused")
                    self.assertEqual(invoke.call_count, 1)

    def test_scheduler_duplicate_guard_and_enabled_readback_with_fixture(self):
        script = r"""
$ErrorActionPreference = 'Stop'
$global:fixtureTask = $null
$global:registered = 0
function Get-TimeZone { @{Id='Korea Standard Time'} }
function Get-ScheduledTask {
    param($TaskName, $TaskPath, $ErrorAction)
    if ($env:DOC_MAINTENANCE_FIXTURE -eq 'duplicate') {
        [pscustomobject]@{TaskName='Existing DocLoop'; TaskPath='\'; Actions=@()}
    } elseif ($global:fixtureTask) { $global:fixtureTask }
}
function New-ScheduledTaskAction {
    param($Execute, $Argument, $WorkingDirectory)
    [pscustomobject]@{Execute=$Execute; Arguments=$Argument; WorkingDirectory=$WorkingDirectory}
}
function New-ScheduledTaskTrigger {
    param([switch]$Daily, $At)
    [pscustomobject]@{CimClass=@{CimClassName='MSFT_TaskDailyTrigger'}; DaysInterval=1;
                     Enabled=$true; StartBoundary=''}
}
function New-ScheduledTaskPrincipal {
    param($UserId, $LogonType, $RunLevel)
    [pscustomobject]@{UserId=$UserId; LogonType=$LogonType; RunLevel=$RunLevel}
}
function New-ScheduledTaskSettingsSet {
    param([switch]$StartWhenAvailable, $MultipleInstances, $ExecutionTimeLimit,
          [switch]$AllowStartIfOnBatteries, [switch]$DontStopIfGoingOnBatteries)
    if (-not $StartWhenAvailable -or $MultipleInstances -ne 'IgnoreNew' -or
        $ExecutionTimeLimit.TotalMinutes -ne 10 -or -not $AllowStartIfOnBatteries) {
        throw 'settings mismatch'
    }
    [pscustomobject]@{}
}
function Register-ScheduledTask {
    param($TaskName, $TaskPath, $Action, $Trigger, $Principal, $Settings, $Description, $ErrorAction)
    if ($global:fixtureTask) { throw 'duplicate registration' }
    $global:registered++
    if ($env:DOC_MAINTENANCE_FIXTURE -eq 'short') { $Principal.UserId = ($Principal.UserId -split '\\')[-1] }
    if ($env:DOC_MAINTENANCE_FIXTURE -eq 'foreign') { $Principal.UserId = 'S-1-5-18' }
    $global:fixtureTask = [pscustomobject]@{TaskName=$TaskName; TaskPath=$TaskPath;
        Actions=@($Action); Triggers=@($Trigger); Principal=$Principal; State='Ready'}
}
function Get-ScheduledTaskInfo {
    param($InputObject)
    $next = (Get-Date).Date.AddDays(1).AddHours(4)
    [pscustomobject]@{NextRunTime=$next; LastTaskResult=0}
}
& ./scripts/doc_maintenance_schedule.ps1 -Action Register -PythonPath $env:DOC_MAINTENANCE_TEST_PYTHON
if ($env:DOC_MAINTENANCE_FIXTURE -eq 'foreign') {
    if ($LASTEXITCODE -ne 1 -or $global:registered -ne 1) { exit 13 }
    exit 0
}
if ($env:DOC_MAINTENANCE_FIXTURE -eq 'duplicate') {
    if ($LASTEXITCODE -ne 1 -or $global:registered -ne 0) { exit 11 }
    exit 0
}
& ./scripts/doc_maintenance_schedule.ps1 -Action Register -PythonPath $env:DOC_MAINTENANCE_TEST_PYTHON
if ($global:registered -ne 1) { exit 12 }
"""
        shell = shutil.which("powershell.exe")
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        for mode in ("ready", "short", "duplicate", "foreign"):
            with self.subTest(mode=mode):
                env = dict(os.environ, DOC_MAINTENANCE_FIXTURE=mode,
                           DOC_MAINTENANCE_TEST_PYTHON=os.path.abspath(os.sys.executable))
                result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                                         "Bypass", "-EncodedCommand", encoded], env=env, cwd=maintenance.ROOT,
                                        capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                if mode == "duplicate":
                    self.assertIn("Existing document/archive scheduler candidate count=1", result.stderr)
                elif mode == "foreign":
                    self.assertIn("Task creation readback did not match", result.stderr)
                else:
                    self.assertEqual(len(result.stdout.splitlines()), 2, result.stderr)
                    for row in result.stdout.splitlines():
                        receipt = json.loads(row)
                        self.assertEqual(receipt["State"], "Ready")
                        self.assertEqual(receipt["TimeZone"], "Asia/Seoul")
                        self.assertTrue(receipt["NextRun"].endswith("T04:00:00+09:00"))

    def test_hardlinked_root_reference_is_read_while_hardlinked_candidate_stays_excluded(self):
        protected_by_hardlinked_ref = "docs/kb/keep-via-mcp.md.bak"
        eligible = "docs/kb/eligible-after-mcp.md.bak"
        hardlinked_candidate = "docs/kb/hardlinked-candidate.md.bak"
        self.file(protected_by_hardlinked_ref)
        self.file(eligible)
        alias_src = self.file("outside-alias.json", b'{"note": "keep-via-mcp.md.bak"}', age=10)
        os.link(alias_src, self.root / ".mcp.json")
        cand_src = self.file("candidate-origin.bin", b"hardlinked backup", age=95)
        os.link(cand_src, self.root / hardlinked_candidate)

        planned = self.plan()
        self.assertEqual([row["original"] for row in planned], [eligible])

    def test_pause_switch_blocks_plan_and_apply_but_allows_restore(self):
        relative = "docs/kb/recover-under-pause.md.bak"
        payload = b"pause-safe-restore\n"
        source = self.file(relative, payload)
        run_id = maintenance.quarantine(self.root, self.state, self.plan())
        self.assertFalse(source.exists())

        pause_marker = self.state / "PAUSE"
        pause_marker.write_text("paused for drill\n", encoding="utf-8")
        self.file("docs/kb/second-under-pause.md.bak", payload)
        entries = self.plan()
        with self.assertRaisesRegex(maintenance.Blocked, "operator-paused"):
            maintenance.quarantine(self.root, self.state, entries)

        # Restore remains operational even while PAUSE marker is active
        self.assertEqual(maintenance.restore(self.root, self.state, run_id), 1)
        self.assertEqual(source.read_bytes(), payload)



class LeaseAdapterTest(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows shared lease helper")
    def test_real_target_lease_blocks_competitor_and_releases(self):
        base = maintenance.ROOT / "var/doc-maintenance-parent-20261113"
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as folder:
            state = Path(folder)
            source = state / "lease-fixture.txt"
            source.write_bytes(b"synthetic target")
            relative = source.relative_to(maintenance.ROOT).as_posix()
            with maintenance.target_lease(maintenance.ROOT, state, [relative]):
                with self.assertRaisesRegex(maintenance.Blocked, "target-lease-not-acquired"):
                    with maintenance.target_lease(maintenance.ROOT, state, [relative]):
                        self.fail("competing lease admitted")
            with maintenance.target_lease(maintenance.ROOT, state, [relative]):
                pass

    def test_journal_only_conflict_fails_closed(self):
        def coordinator(args, **kwargs):
            checked = "--path" in args
            reply = {"allowed": not checked, "advisories": [{"kind": "journal-overlap"}] if checked else [],
                     "leaseConflict": {"allowed": True, "conflictingPaths": [], "reason": "none"}}
            return subprocess.CompletedProcess(args, 7 if checked else 0, json.dumps(reply).encode(), b"")

        with patch.object(maintenance.subprocess, "run", side_effect=coordinator):
            with self.assertRaises(maintenance.Blocked):
                maintenance.lease_conflicts(maintenance.ROOT, ["docs/kb/claimed.md.bak"])


if __name__ == "__main__":
    unittest.main()
