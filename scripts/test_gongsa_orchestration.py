"""Offline integration tests for D:\\auto\\공사 distributed workspaces and SOL 6.2 orchestration."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_worktree as wt  # noqa: E402
import agent_scope_lease as scope  # noqa: E402
import devin_fleet_orchestrate as fleet  # noqa: E402
import devin_fleet_progress as progress  # noqa: E402
import devin_fleet_supervisor_helper as sup  # noqa: E402
import devin_orch_router as router  # noqa: E402
import fleet_context_policy as ctx_policy  # noqa: E402


class GongsaWorktreeIntegrationTests(unittest.TestCase):
    """Exercise Korean-path linked worktrees, selective patch apply, and staging safety."""

    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1]
        cls.source_objects = Path(cls._git(source, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "objects"
        cls.base = cls._git(source, "rev-parse", "HEAD")
        leaves = cls._git(source, "ls-tree", "--name-only", "HEAD").splitlines()
        cls.fixture_file = next(name for name in ("README.md", ".gitignore", "build.gradle.kts") if name in leaves)

    @staticmethod
    def _git(repo: Path, *args: str) -> str:
        res = subprocess.run(
            ["git", "-c", "core.quotepath=false", "-C", str(repo), *args],
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        return res.stdout.strip()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="awx-gongsa-")
        self.addCleanup(self.temp.cleanup)
        self.base_dir = Path(self.temp.name).resolve()
        self.repo = self.base_dir / "repo"
        self.repo.mkdir()
        self._git(self.repo, "init", "--quiet")
        (self.repo / ".git/objects/info/alternates").write_text(
            str(self.source_objects).replace("\\", "/") + "\n", encoding="utf-8", newline="\n"
        )
        self._git(self.repo, "update-ref", "refs/heads/main", self.base)
        self._git(self.repo, "symbolic-ref", "HEAD", "refs/heads/main")
        self._git(self.repo, "config", "core.sparseCheckout", "true")
        (self.repo / ".git/info/sparse-checkout").write_text(f"/{self.fixture_file}\n", encoding="utf-8", newline="\n")
        self._git(self.repo, "read-tree", "-mu", "HEAD")
        (self.repo / "__patch_drop__").mkdir()

        self.gongsa_root = self.base_dir / "공사" / "worktrees"
        self.manager = wt.Worktrees(self.repo, root=self.gongsa_root)

    def test_resolve_root_defaults_and_gongsa_pool(self):
        self.assertEqual(wt.resolve_root(pool="gongsa"), wt.GONGSA_ROOT)
        self.assertEqual(wt.resolve_root(pool="default"), wt.DEFAULT_ROOT)

    def test_patch_refuses_overlapping_native_source_lease_before_backup(self):
        created = self.manager.new("devin", "lease")
        candidate = Path(created["path"]) / self.fixture_file
        canonical = self.repo / self.fixture_file
        original = canonical.read_bytes()
        candidate.write_bytes(candidate.read_bytes() + b"\n# isolated change\n")
        exported = self.manager.export_patch("devin", "lease", [self.fixture_file],
                                             self.base_dir / "integration")
        backup = self.base_dir / "backup"
        targets = self.base_dir / "foreign-targets.json"
        targets.write_text(json.dumps({"targets": [{"path": self.fixture_file,
                                       "sha256": hashlib.sha256(original).hexdigest()}]}),
                           encoding="utf-8")
        options = {"topic": "agy-fixture", "owner": "agy-fixture"}
        acquired = scope.run_ps(self.repo, "begin", **options, manifest=targets, want_json=True)
        self.assertEqual(acquired.returncode, 0, acquired.stdout)
        receipt = json.loads(acquired.stdout.splitlines()[-1])
        try:
            with self.assertRaisesRegex(wt.WorktreeError, "canonical-source-lease-blocked"):
                self.manager.apply_patch(exported["manifest"], backup)
            self.assertEqual(original, canonical.read_bytes())
            self.assertFalse(backup.exists())
        finally:
            scope.run_ps(self.repo, "end", **options, fingerprint=receipt["fingerprint"])

    def test_patch_reserves_shared_interface_for_disjoint_files(self):
        created = self.manager.new("devin", "interface")
        candidate = Path(created["path"]) / self.fixture_file
        candidate.write_bytes(candidate.read_bytes() + b"\n# contract consumer change\n")
        exported = self.manager.export_patch("devin", "interface", [self.fixture_file],
                                             self.base_dir / "integration")
        other = self.repo / "other_consumer.py"
        other.write_bytes(b"pass\n")
        manifest = self.base_dir / "other-targets.json"
        interface = "shared_interface.py"
        manifest.write_text(json.dumps({"targets": [{
            "path": other.name, "sha256": hashlib.sha256(other.read_bytes()).hexdigest()
        }], "reservePaths": [interface]}), encoding="utf-8")
        options = {"topic": "agy-interface", "owner": "agy-interface"}
        acquired = scope.run_ps(self.repo, "begin", **options, manifest=manifest, want_json=True)
        self.assertEqual(acquired.returncode, 0, acquired.stdout)
        receipt = json.loads(acquired.stdout.splitlines()[-1])
        try:
            with self.assertRaisesRegex(wt.WorktreeError, "canonical-source-lease-blocked"):
                self.manager.apply_patch(exported["manifest"], self.base_dir / "backup",
                                         reserve_paths=[interface])
        finally:
            scope.run_ps(self.repo, "end", **options, fingerprint=receipt["fingerprint"])

    def test_second_file_drift_rolls_back_first_and_preserves_external_bytes(self):
        created = self.manager.new("devin", "rollback")
        worktree = Path(created["path"])
        first = self.repo / self.fixture_file
        original = first.read_bytes()
        (worktree / self.fixture_file).write_bytes(original + b"\n# first change\n")
        second = "zz_rollback_target.txt"
        (worktree / second).write_bytes(b"worker bytes")
        exported = self.manager.export_patch("devin", "rollback", [self.fixture_file, second],
                                             self.base_dir / "integration")
        copy_file = wt.shutil.copy2

        def concurrent_change(src, dst):
            copied = copy_file(src, dst)
            if Path(src).name == second:
                (self.repo / second).write_bytes(b"external bytes")
            return copied

        with patch.object(wt.shutil, "copy2", side_effect=concurrent_change):
            with self.assertRaisesRegex(wt.WorktreeError, "canonical-preimage-changed:" + second):
                self.manager.apply_patch(exported["manifest"], self.base_dir / "backup")
        self.assertEqual(first.read_bytes(), original)
        self.assertEqual((self.repo / second).read_bytes(), b"external bytes")
        self.assertFalse(self._git(self.repo, "diff", "--cached", "--name-only"))

    def test_release_failure_reports_applied_postimage(self):
        created = self.manager.new("devin", "release")
        candidate = Path(created["path"]) / self.fixture_file
        original = candidate.read_bytes()
        updated = original + b"\n# retained postimage\n"
        candidate.write_bytes(updated)
        exported = self.manager.export_patch("devin", "release", [self.fixture_file],
                                             self.base_dir / "integration")
        run_ps = scope.run_ps

        def lost_release_receipt(repo, action, **kwargs):
            result = run_ps(repo, action, **kwargs)
            if action == "end":
                self.assertEqual(result.returncode, 0)
                result.returncode = 6
            return result

        with patch.object(scope, "run_ps", side_effect=lost_release_receipt):
            result = self.manager.apply_patch(exported["manifest"], self.base_dir / "backup")
        self.assertEqual(result["status"], "APPLIED_LEASE_RELEASE_UNCONFIRMED")
        self.assertFalse(result["sourceLease"]["released"])
        self.assertEqual(result["appliedCount"], 1)
        self.assertEqual(result["files"][0]["canonicalPostimageSha256"],
                         hashlib.sha256(updated).hexdigest())
        self.assertEqual((self.repo / self.fixture_file).read_bytes(), updated)
        backup = self.base_dir / "backup" / self.fixture_file
        self.assertEqual(backup.read_bytes(), original)
        with self.assertRaisesRegex(wt.WorktreeError, "canonical-preimage-changed"):
            self.manager.apply_patch(exported["manifest"], self.base_dir / "backup")
        self.assertEqual((self.repo / self.fixture_file).read_bytes(), updated)
        self.assertEqual(backup.read_bytes(), original)
        self.assertFalse(self._git(self.repo, "diff", "--cached", "--name-only"))

    def test_korean_path_worktree_sync_export_selective_apply_and_preimage_guard(self):
        created = self.manager.new("devin", "w01")
        self.assertEqual(created["status"], "CREATED")
        wt_path = Path(created["path"])
        self.assertIn("공사", str(wt_path))

        status = self.manager.pool_status()
        self.assertEqual(status["byState"].get("ACTIVE"), 1)
        self.assertIn("devin-w01", status["reusableClean"])

        # Clean sync succeeds
        synced = self.manager.sync("devin", "w01")
        self.assertIn(synced["status"], ("SYNCED", "ALREADY_CURRENT"))

        # Out-of-scope edit is rejected by export_patch
        target = wt_path / self.fixture_file
        original_text = target.read_text(encoding="utf-8")
        target.write_text(original_text + "\n# gongsa-isolated-change\n", encoding="utf-8")
        out_dir = self.base_dir / "integration" / "w01"
        with self.assertRaisesRegex(wt.WorktreeError, "scope-drift"):
            self.manager.export_patch("devin", "w01", ["scripts/other.py"], out_dir)

        # Dirty worktree cannot be synced/overwritten
        with self.assertRaisesRegex(wt.WorktreeError, "dirty-worktree"):
            self.manager.sync("devin", "w01")

        # Worker branch ahead of canonical HEAD cannot be reset by sync
        ahead = self.manager.new("devin", "ahead")
        ahead_path = Path(ahead["path"])
        (ahead_path / "ahead.txt").write_text("ahead\n", encoding="utf-8")
        self._git(ahead_path, "add", "--sparse", "ahead.txt")
        self._git(ahead_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "ahead")
        with self.assertRaisesRegex(wt.WorktreeError, "worktree-branch-ahead"):
            self.manager.sync("devin", "ahead")

        # Pre-existing staged change in another file must survive apply_patch
        other_staged = self.repo / "staged-keep.txt"
        other_staged.write_text("keep staged\n", encoding="utf-8")
        self._git(self.repo, "add", "--sparse", "staged-keep.txt")

        # Allowed export succeeds and selective apply preserves canonical staging
        exported = self.manager.export_patch("devin", "w01", [self.fixture_file], out_dir)
        self.assertEqual(exported["status"], "EXPORTED")
        self.assertEqual(exported["changedCount"], 1)

        backup_dir = self.base_dir / "backups" / "w01"
        dry = self.manager.apply_patch(exported["manifest"], backup_dir, dry_run=True)
        self.assertEqual(dry["status"], "DRY_RUN_OK")

        applied = self.manager.apply_patch(exported["manifest"], backup_dir)
        self.assertEqual(applied["status"], "APPLIED")
        self.assertIn("# gongsa-isolated-change", (self.repo / self.fixture_file).read_text(encoding="utf-8"))
        self.assertEqual(self._git(self.repo, "diff", "--cached", "--name-only"), "staged-keep.txt")
        self.assertTrue((backup_dir / self.fixture_file).is_file())

        # Concurrent canonical edit made BEFORE export is still caught by basePreimageSha256
        race_wt = self.manager.new("devin", "race")
        race_path = Path(race_wt["path"])
        (self.repo / self.fixture_file).write_text(original_text + "\n# concurrent-canon-edit\n", encoding="utf-8")
        (race_path / self.fixture_file).write_text(original_text + "\n# worker-edit\n", encoding="utf-8")
        race_out = self.base_dir / "integration" / "race"
        race_exp = self.manager.export_patch("devin", "race", [self.fixture_file], race_out)
        with self.assertRaisesRegex(wt.WorktreeError, "canonical-preimage-changed"):
            self.manager.apply_patch(race_exp["manifest"], backup_dir)


class DynamicOrchestrationAndCompactionTests(unittest.TestCase):
    """Verify dynamic CPU/RAM/IO throttling, wait-vs-fail routing, and edit compaction."""

    def test_dynamic_devin_budget_scales_with_cpu_ram_and_disk_io(self):
        cap = {"effectiveModelCap": 20, "reason": "configured_ceiling"}
        healthy = sup.compute_dynamic_devin_budget(20, cap, {"cpuPercent": 45.0, "freeRamGB": 24.0, "diskBusyPercent": 20.0}, 10)
        self.assertEqual(healthy["effectiveSlots"], 20)
        self.assertFalse(healthy["throttled"])

        soft = sup.compute_dynamic_devin_budget(20, cap, {"cpuPercent": 80.0, "freeRamGB": 32.0, "diskBusyPercent": 20.0}, 10)
        self.assertEqual(soft["effectiveSlots"], 10)
        self.assertTrue(soft["throttled"])
        self.assertEqual(soft["reason"], "cpu_soft_throttle")

        disk_busy = sup.compute_dynamic_devin_budget(20, cap, {"cpuPercent": 50.0, "freeRamGB": 32.0, "diskBusyPercent": 90.0}, 10)
        self.assertEqual(disk_busy["effectiveSlots"], 10)
        self.assertEqual(disk_busy["reason"], "disk_io_throttle")

        recovery_hold = sup.compute_dynamic_devin_budget(
            20, {"effectiveModelCap": 0, "reason": "free_recovery_wait"},
            {"cpuPercent": 45.0, "freeRamGB": 24.0, "diskBusyPercent": 20.0}, 20,
        )
        self.assertEqual((recovery_hold["effectiveSlots"], recovery_hold["reason"]),
                         (0, "free_recovery_wait"))

        hard = sup.compute_dynamic_devin_budget(20, cap, {"cpuPercent": 92.0, "freeRamGB": 32.0, "diskBusyPercent": 20.0}, 5)
        self.assertEqual(hard["effectiveSlots"], 0)
        self.assertEqual(hard["reason"], "cpu_wait")
        self.assertIn("SOL_62_TAKEOVER_P0", hard["recommendedRoleAdjustments"])

        low_ram = sup.compute_dynamic_devin_budget(20, cap, {"cpuPercent": 30.0, "freeRamGB": 2.5, "diskBusyPercent": 10.0}, 0)
        self.assertEqual(low_ram["effectiveSlots"], 0)
        self.assertEqual(low_ram["reason"], "ram_wait")

        unobserved = sup.compute_dynamic_devin_budget(20, cap, {"cpuPercent": None, "freeRamGB": None, "diskBusyPercent": None}, 10)
        self.assertEqual(unobserved["effectiveSlots"], 2)
        self.assertTrue(unobserved["throttled"])
        self.assertEqual(unobserved["reason"], "host_metrics_unobserved")

        partial_cpu_none = sup.compute_dynamic_devin_budget(20, cap, {"cpuPercent": None, "freeRamGB": 20.0, "diskBusyPercent": 10.0}, 10)
        self.assertEqual(partial_cpu_none["effectiveSlots"], 2)
        partial_ram_none = sup.compute_dynamic_devin_budget(20, cap, {"cpuPercent": 20.0, "freeRamGB": None, "diskBusyPercent": 10.0}, 10)
        self.assertEqual(partial_ram_none["effectiveSlots"], 2)
        hard_cpu_ram_none = sup.compute_dynamic_devin_budget(20, cap, {"cpuPercent": 99.0, "freeRamGB": None, "diskBusyPercent": 10.0}, 10)
        self.assertEqual(hard_cpu_ram_none["effectiveSlots"], 0)
        self.assertEqual(hard_cpu_ram_none["reason"], "cpu_wait")

        live_sample = sup.sample_host_resources()
        self.assertIn("diskBusyPercent", live_sample)
        self.assertIsNotNone(live_sample["diskBusyPercent"])

    def test_wait_vs_pollution_vs_rate_limit_classification(self):
        wait_row = router.classify_failure_action(
            {"worker": "w1", "run_id": "r1"},
            {"state": "PENDING", "reason": "cpu_wait"},
        )
        self.assertEqual(wait_row["action"], "WAIT_IN_FLIGHT")
        self.assertFalse(wait_row["retrySafe"])

        polluted = router.classify_failure_action(
            {"worker": "w2", "run_id": "r2"},
            {"state": "RUNNING", "reason": "hot_loop_detected"},
        )
        self.assertEqual(polluted["action"], "COMPACT_AND_RESPAWN")
        self.assertTrue(polluted["preserveRunId"])
        self.assertEqual(polluted["compactLimit"], 1200)

        limited = router.classify_failure_action(
            {"worker": "w3", "run_id": "r3"},
            {"state": "FAILED", "reason": "HTTP 429 hot_loop_detected"},
        )
        self.assertEqual(limited["action"], "HOLD_RATELIMIT_NEEDS_CONFIRM")
        self.assertFalse(limited["retrySafe"])

        structured_limited = router.classify_failure_action(
            {"worker": "w4", "run_id": "r4"},
            {"state": "FAILED", "httpStatus": 429, "reason": "context_pollution"},
        )
        self.assertEqual(structured_limited["action"], "HOLD_RATELIMIT_NEEDS_CONFIRM")
        self.assertFalse(structured_limited["retrySafe"])

    def test_terminal_record_accepts_attested_gongsa_worktree_cwd(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            canon = root / "canon"
            gongsa = root / "공사" / "worktrees"
            wt_cwd = gongsa / "devin-w1"
            run_dir = root / "runs" / "r1"
            (run_dir / "runner-output").mkdir(parents=True)
            wt_cwd.mkdir(parents=True)
            canon.mkdir(parents=True)
            (run_dir / "meta.json").write_text(json.dumps({"runDir": str(run_dir)}), encoding="utf-8")
            (run_dir / "runner-output" / "run.json").write_text(json.dumps({
                "runId": "disp-1",
                "cwd": str(wt_cwd),
                "scope": "devin-dispatch",
                "status": "completed",
                "pid": 1234,
                "ownerRun": {"runId": "disp-1", "tool": "run_verified_command"},
                "processExit": {"pid": 1234, "confirmed": True, "scope": "launched_process"},
            }), encoding="utf-8")
            row = {"terminal": True, "started": True, "devin_run_dir": str(run_dir), "dispatchRunId": "disp-1"}
            self.assertIsNone(ctx_policy.terminal_record(row, canon))
            self.assertEqual(ctx_policy.terminal_record(row, canon, allowed_roots=(gongsa,)), "disp-1")

    def test_workspace_root_plan_attaches_isolation_and_respects_cpu_throttle(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            plan = base / "fleet.plan.json"
            manifest = base / "fleet.fleet-progress.json"
            ws_root = base / "공사" / "worktrees"
            plan.write_text(json.dumps({
                "workspaceRoot": str(ws_root),
                "tasks": [{
                    "worker": "w1",
                    "title": "edit isolated helper",
                    "goal": "edit scripts/foo.py safely inside isolated worktree",
                    "access": "edit",
                    "allowed_paths": ["scripts/foo.py"],
                    "acceptance": ["python -B -m unittest scripts/test_foo.py -> PASS"],
                }],
            }), encoding="utf-8")
            _sig, specs_a, _deps, _seeds = progress.load_plan(plan, fleet, "fc-alpha")
            _sig2, specs_b, _deps2, _seeds2 = progress.load_plan(plan, fleet, "fc-beta")
            self.assertIn("worktreePath=", specs_a[0][1]["context"])
            self.assertIn("devin-fc-alpha-w1", specs_a[0][1]["context"])
            self.assertIn("devin-fc-beta-w1", specs_b[0][1]["context"])
            self.assertIn("canonicalWrites=rejected", specs_a[0][1]["context"])

            dup_plan = base / "dup.plan.json"
            dup_plan.write_text(json.dumps({
                "workspaceRoot": str(ws_root),
                "tasks": [
                    {"worker": "Fixture", "goal": "read first file safely", "access": "read-only", "acceptance": ["PASS"]},
                    {"worker": "fixture", "goal": "read second file safely", "access": "read-only", "acceptance": ["PASS"]},
                ],
            }), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "worker-id-invalid-or-duplicate"):
                progress.load_plan(dup_plan, fleet, "fc-dup")

            args = SimpleNamespace(
                plan=str(plan), manifest=str(manifest), slots=4, admission_slots=None,
                store=str(base / "store"), watch_sec=0, interval=60, max_interval=120,
                auto_finalize=False, agy_intake=False, handoff_only=False, take_handoff=False,
                handoff_ref=None, instruction_ref=None, sol_review=None,
                sol_on_rate_limit=False, auto_sol_fallback=False,
            )
            with patch.object(sup, "sample_host_resources", return_value={"cpuPercent": 91.0, "freeRamGB": 20.0, "diskBusyPercent": 10.0}):
                state = progress.tick(manifest, args, fleet)
            self.assertEqual(state["workspaceRoot"], str(ws_root))
            self.assertEqual(state["hostBudget"]["effectiveSlots"], 0)
            self.assertEqual(state["jobs"]["w1"]["stage"], "READY")
            self.assertTrue(state["budgetYielded"])


class Phase2StabilizationTests(unittest.TestCase):
    """Phase 2 stabilization: 401/403/429 in-flight hold, preset isolation override, guard, lanes, coexistence."""

    def test_running_401_403_429_holds_while_cooldown_wait_stays_in_flight(self):
        r429 = router.classify_failure_action(
            {"worker": "w06", "run_id": "r429"},
            {"state": "RUNNING", "reason": "HTTP 429 rate_limit"},
        )
        self.assertEqual(r429["action"], "HOLD_RATELIMIT_NEEDS_CONFIRM")
        self.assertFalse(r429["retrySafe"])

        r403 = router.classify_failure_action(
            {"worker": "w06b", "run_id": "r403"},
            {"state": "PENDING", "httpStatus": 403, "reason": "forbidden"},
        )
        self.assertEqual(r403["action"], "HOLD_RATELIMIT_NEEDS_CONFIRM")
        self.assertFalse(r403["retrySafe"])

        cooldown = router.classify_failure_action(
            {"worker": "w06c", "run_id": "rcool"},
            {"state": "PENDING", "reason": "model_cooldown_wait"},
        )
        self.assertEqual(cooldown["action"], "WAIT_IN_FLIGHT")
        self.assertFalse(cooldown["retrySafe"])

    def test_attach_isolation_overrides_preset_worktree_and_truncates_oversize(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            ws_root = base / "공사" / "worktrees"
            stale = ws_root / "stale-shared"
            preset = f"Worktree isolation: worktreePath={stale} canonicalRoot={fleet.REPO_ROOT} writableRoot={stale} canonicalWrites=rejected"
            long_ctx = ("x" * 4050) + "\n" + preset
            iso1 = router.resolve_gongsa_worktree("fc_w01", workspace_root=ws_root, canonical_root=fleet.REPO_ROOT)
            updated = router.attach_isolation_context({"worker": "fc_w01", "context": long_ctx}, iso1)
            self.assertLessEqual(len(updated["context"].encode("utf-8")), 4096)
            self.assertIn(f"worktreePath={iso1['worktreePath']} ", updated["context"])
            self.assertNotIn("stale-shared", updated["context"])

            plan = base / "preset.plan.json"
            plan.write_text(json.dumps({
                "workspaceRoot": str(ws_root),
                "tasks": [
                    {
                        "worker": "w1", "title": "first", "access": "edit",
                        "goal": "edit scripts/a.py cleanly", "allowed_paths": ["scripts/a.py"],
                        "context": preset, "acceptance": ["PASS"],
                    },
                    {
                        "worker": "w2", "title": "second", "access": "edit",
                        "goal": "edit scripts/b.py cleanly", "allowed_paths": ["scripts/b.py"],
                        "context": preset, "acceptance": ["PASS"],
                    },
                ],
            }), encoding="utf-8")
            _sig, specs, _deps, _seeds = progress.load_plan(plan, fleet, "fc-p2")
            ctx_map = {name: sp["context"] for name, sp in specs}
            self.assertNotEqual(ctx_map["w1"], ctx_map["w2"])
            self.assertIn("devin-fc-p2-w1", ctx_map["w1"])
            self.assertIn("devin-fc-p2-w2", ctx_map["w2"])
            self.assertNotIn("stale-shared", ctx_map["w1"])

    def test_budget_ramp_up_peer_coexistence_and_auto_reinforce_occupancy(self):
        with tempfile.TemporaryDirectory() as td:
            ar_state = Path(td) / "state.json"
            ar_state.write_text(json.dumps({
                "slots": [
                    {"phase": "RUNNING"},
                    {"phase": "RUNNING"},
                    {"phase": "QUARANTINED"},
                    {"phase": "WAITING"},
                    {"phase": "WAITING"},
                ]
            }), encoding="utf-8")
            occ = sup.read_auto_reinforce_occupancy(ar_state)
            self.assertTrue(occ["available"])
            self.assertEqual(occ["devinOccupied"], 3)

        cap = {"effectiveModelCap": 20, "reason": "configured_ceiling"}
        ramped = sup.compute_dynamic_devin_budget(
            20, cap, {"cpuPercent": 35.0, "freeRamGB": 64.0, "diskBusyPercent": 15.0},
            10, prev_effective_slots=2, ramp_step=2, peer_occupied=7,
        )
        self.assertEqual(ramped["providerHeadroom"], 13)
        self.assertEqual(ramped["effectiveSlots"], 4)
        self.assertIn("GRADUAL_RAMP_UP", ramped["recommendedRoleAdjustments"])
        self.assertIn("SHARED_POOL_COEXISTENCE", ramped["recommendedRoleAdjustments"])

    def test_pre_edit_guard_isolation_blocks_canonical_and_checks_canon_lease(self):
        import os
        import devin_pre_edit_guard as guard

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            canon = root / "canon"
            wt_dir = root / "공사" / "worktrees" / "devin-w1"
            res_dir = canon / "data" / "agent-handoff" / "devin-sub" / "runs" / "r-iso"
            (canon / "scripts").mkdir(parents=True)
            (wt_dir / "scripts").mkdir(parents=True)
            res_dir.mkdir(parents=True)
            (canon / "scripts" / "a.py").write_text("# canon\n", encoding="utf-8")
            (wt_dir / "scripts" / "a.py").write_text("# wt\n", encoding="utf-8")
            (wt_dir / "scripts" / "leased.py").write_text("# leased\n", encoding="utf-8")
            locks_dir = canon / "__patch_drop__" / "source-edit-locks" / "foreign-topic.lock"
            locks_dir.mkdir(parents=True)
            (locks_dir / "lease.json").write_text(json.dumps({
                "leaseId": "foreign-1",
                "topic": "foreign-topic",
                "status": "ACTIVE",
                "expiresAtUtc": "2099-01-01T00:00:00Z",
                "targetPaths": ["scripts/leased.py"],
            }), encoding="utf-8")

            env_patch = {
                "DEVIN_PROJECT_DIR": str(wt_dir),
                "AWX_WRITABLE_ROOT": str(wt_dir),
                "AWX_CANONICAL_ROOT": str(canon),
                "AWX_RESULT_DIR": str(res_dir),
                "AWX_SOURCE_LEASE_TOPIC": "our-topic",
                "AWX_LEASE_ID": "our-lease",
            }
            with patch.dict(os.environ, env_patch, clear=False):
                self.assertEqual(guard.main(["--file-path", "scripts/a.py", "--action", "edit"]), 0)
                self.assertEqual(guard.main(["--file-path", str(res_dir / "result.json"), "--action", "write"]), 0)
                self.assertEqual(guard.main(["--file-path", str(canon / "scripts" / "a.py"), "--action", "edit"]), 2)
                self.assertEqual(guard.main(["--file-path", "scripts/leased.py", "--action", "edit"]), 2)

    def test_agent_worktree_lane_init_creates_dirs_and_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as td:
            lanes = Path(td).resolve() / "lanes"
            res = wt.lane_init("devin", "w01-check_2", lanes_root=lanes)
            self.assertEqual(res["status"], "READY")
            for key in ("tmpDir", "buildDir", "pycacheDir", "logsDir"):
                self.assertTrue(Path(res[key]).is_dir())
            self.assertTrue((Path(res["laneDir"]) / "lane.json").is_file())
            with self.assertRaises(wt.WorktreeError):
                wt.lane_init("devin", "../escape", lanes_root=lanes)

    def test_apply_sol62_fallback_tick_forwards_cpu_percent_fn(self):
        import sol62_fallback_executor as s62

        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            manifest = base / "f.fleet-progress.json"
            plan = base / "f.plan.json"
            plan.write_text("{}", encoding="utf-8")
            state = {"store": str(base / "store"), "solFallbackPolicy": {"enabled": True, "maxConcurrent": 2, "reserveVerifierSlots": 1, "dynamicPool": True}}
            jobs = {"w1": {"worker": "w1", "access": "read-only", "stage": "READY", "blockerReason": "provider_http_429", "accepted": False, "terminal": True}}
            specs = [("w1", {"worker": "w1", "access": "read-only", "priority": 0})]
            deps = {"w1": {}}
            fleet_stub = SimpleNamespace(REPO_ROOT=base, sol_exec_fn=None, sol_verify_fn=None)
            captured = {}

            def fake_plan(cands, **kw):
                captured["cpu"] = kw["cpu_percent_fn"]()
                return {"admitted": [], "deferred": []}

            with patch.object(sup, "sample_host_resources", return_value={"cpuPercent": None, "freeRamGB": 16.0}), \
                 patch.object(s62, "plan_sol62_fallback_schedule", side_effect=fake_plan):
                progress.apply_sol62_fallback_tick(manifest, state, jobs, specs, deps, fleet_stub, 9999999999.0, {"effectiveModelCap": 0}, args=SimpleNamespace())
            self.assertEqual(captured["cpu"], 0.0)

    def test_sol2_findings_slug_collision_underscore_4xx_and_lane_reparse(self):
        # 1) P2-ISOLATION-COLLISION: w_1 vs w-1 normalize distinctly and load_plan detects collision
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            ws_root = base / "공사" / "worktrees"
            iso_a = router.resolve_gongsa_worktree("fc-w_1", workspace_root=ws_root, canonical_root=fleet.REPO_ROOT)
            iso_b = router.resolve_gongsa_worktree("fc-w-1", workspace_root=ws_root, canonical_root=fleet.REPO_ROOT)
            self.assertNotEqual(iso_a["worktreePath"], iso_b["worktreePath"])

            plan = base / "punct.plan.json"
            plan.write_text(json.dumps({
                "workspaceRoot": str(ws_root),
                "tasks": [
                    {"worker": "w_1", "title": "first", "access": "edit", "goal": "edit scripts/a.py cleanly", "allowed_paths": ["scripts/a.py"], "acceptance": ["PASS"]},
                    {"worker": "w-1", "title": "second", "access": "edit", "goal": "edit scripts/b.py cleanly", "allowed_paths": ["scripts/b.py"], "acceptance": ["PASS"]},
                ],
            }), encoding="utf-8")
            _sig, specs, _deps, _seeds = progress.load_plan(plan, fleet, "fc-col")
            wt_paths = [progress.isolated_worktree_attestation(sp) for _n, sp in specs]
            self.assertEqual(len(set(wt_paths)), 2)

            with patch.object(router, "_gongsa_worker_slug", return_value="forced-same"):
                with self.assertRaisesRegex(ValueError, "workspace-isolation-collision"):
                    progress.load_plan(plan, fleet, "fc-col")

        # 2) P2-NO-RETRY-REASON: underscore-delimited provider_http_401/403/429 in RUNNING state
        for code in ("401", "403", "429"):
            row = router.classify_failure_action(
                {"worker": f"w-{code}", "run_id": f"r-{code}"},
                {"state": "RUNNING", "reason": f"provider_http_{code}"},
            )
            self.assertEqual(row["action"], "HOLD_RATELIMIT_NEEDS_CONFIRM")
            self.assertFalse(row["retrySafe"])

        # 3) P2-LANE-CHILD-PATHS: reject non-directory child or reparse point in lane children
        with tempfile.TemporaryDirectory() as td:
            lanes = Path(td).resolve() / "lanes"
            lane_tmp = lanes / "devin" / "w-child" / "tmp"
            lane_tmp.parent.mkdir(parents=True, exist_ok=True)
            lane_tmp.write_text("file-not-dir", encoding="utf-8")
            with self.assertRaisesRegex(wt.WorktreeError, "lane-child-not-directory"):
                wt.lane_init("devin", "w-child", lanes_root=lanes)

            with patch.object(wt, "_is_reparse", side_effect=lambda p: p.name == "build"):
                with self.assertRaisesRegex(wt.WorktreeError, "reparse-path"):
                    wt.lane_init("devin", "w-reparse", lanes_root=lanes)


if __name__ == "__main__":
    unittest.main()
