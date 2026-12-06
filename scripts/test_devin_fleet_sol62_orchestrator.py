#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit tests for scripts/devin_fleet_sol62_orchestrator.py.

Covers fleet planning (SOL62_WORKERS spec, brief generation), coordination
handoff (devin_runner dispatch, channel broadcast, fleet loop) and telemetry
guards (CPU/RAM probes and headroom wait). Every subprocess, psutil probe,
Downloads write and channel append is mocked or redirected to a temp dir, so
no live Devin worker is ever spawned.
"""
import io
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    import scripts.devin_fleet_sol62_orchestrator as orch
except ImportError:  # direct-script fallback (scripts/ on sys.path)
    import devin_fleet_sol62_orchestrator as orch

REQUIRED_WORKER_KEYS = {
    "id", "role_key", "title", "description",
    "target_files", "verify_cmd", "plus_suggestion",
}


def fake_psutil(cpu_percent=None, available_bytes=None):
    """Build a minimal stand-in for the psutil module."""
    mod = ModuleType("psutil")
    if cpu_percent is not None:
        mod.cpu_percent = lambda interval=None: cpu_percent
    if available_bytes is not None:
        mod.virtual_memory = lambda: SimpleNamespace(available=available_bytes)
    return mod


def completed(returncode=0, stdout="", stderr=""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


class TelemetryGuardTests(unittest.TestCase):
    """CPU/RAM probe fallbacks and the headroom wait gate."""

    def test_cpu_prefers_psutil(self):
        fake = fake_psutil(cpu_percent=42.5)
        with mock.patch.dict(sys.modules, {"psutil": fake}):
            self.assertEqual(orch.get_current_cpu_percent(sample_sec=0), 42.5)

    def test_cpu_falls_back_to_powershell_when_psutil_missing(self):
        proc = completed(stdout=" 33.3 \n")
        with mock.patch.dict(sys.modules, {"psutil": None}), \
                mock.patch.object(subprocess, "run", return_value=proc) as run:
            self.assertEqual(orch.get_current_cpu_percent(sample_sec=0), 33.3)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[0], "powershell")
        self.assertIn("Win32_Processor", cmd[-1])

    def test_cpu_falls_back_when_psutil_call_raises(self):
        fake = ModuleType("psutil")
        fake.cpu_percent = mock.Mock(side_effect=RuntimeError("probe failed"))
        proc = completed(stdout="12.5\n")
        with mock.patch.dict(sys.modules, {"psutil": fake}), \
                mock.patch.object(subprocess, "run", return_value=proc):
            self.assertEqual(orch.get_current_cpu_percent(sample_sec=0), 12.5)

    def test_cpu_returns_zero_when_all_sources_fail(self):
        with mock.patch.dict(sys.modules, {"psutil": None}), \
                mock.patch.object(subprocess, "run", side_effect=OSError("no shell")):
            self.assertEqual(orch.get_current_cpu_percent(sample_sec=0), 0.0)
        with mock.patch.dict(sys.modules, {"psutil": None}), \
                mock.patch.object(subprocess, "run", return_value=completed(returncode=1)):
            self.assertEqual(orch.get_current_cpu_percent(sample_sec=0), 0.0)
        bad = completed(stdout="not-a-number\n")
        with mock.patch.dict(sys.modules, {"psutil": None}), \
                mock.patch.object(subprocess, "run", return_value=bad):
            self.assertEqual(orch.get_current_cpu_percent(sample_sec=0), 0.0)

    def test_ram_prefers_psutil(self):
        fake = fake_psutil(available_bytes=6 * 1024 ** 3)
        with mock.patch.dict(sys.modules, {"psutil": fake}):
            self.assertEqual(orch.get_free_ram_gb(), 6.0)

    def test_ram_falls_back_to_powershell(self):
        proc = completed(stdout="12.34\n")
        with mock.patch.dict(sys.modules, {"psutil": None}), \
                mock.patch.object(subprocess, "run", return_value=proc) as run:
            self.assertEqual(orch.get_free_ram_gb(), 12.34)
        self.assertIn("FreePhysicalMemory", run.call_args.args[0][-1])

    def test_ram_returns_default_when_all_sources_fail(self):
        with mock.patch.dict(sys.modules, {"psutil": None}), \
                mock.patch.object(subprocess, "run", side_effect=OSError("no shell")):
            self.assertEqual(orch.get_free_ram_gb(), 16.0)
        with mock.patch.dict(sys.modules, {"psutil": None}), \
                mock.patch.object(subprocess, "run", return_value=completed(returncode=2)):
            self.assertEqual(orch.get_free_ram_gb(), 16.0)

    def test_wait_headroom_returns_immediately_when_resources_ok(self):
        with mock.patch.object(orch, "get_current_cpu_percent", return_value=50.0), \
                mock.patch.object(orch, "get_free_ram_gb", return_value=8.0), \
                mock.patch.object(orch.time, "sleep") as slp:
            ok, cpu, ram = orch.wait_for_cpu_headroom(check_interval=0.01)
        self.assertEqual((ok, cpu, ram), (True, 50.0, 8.0))
        slp.assert_not_called()

    def test_wait_headroom_retries_until_threshold_met(self):
        cpu_mock = mock.Mock(side_effect=[95.0, 90.0, 40.0])
        with mock.patch.object(orch, "get_current_cpu_percent", cpu_mock), \
                mock.patch.object(orch, "get_free_ram_gb", return_value=8.0), \
                mock.patch.object(orch.time, "sleep") as slp:
            ok, cpu, ram = orch.wait_for_cpu_headroom(check_interval=0.01, max_wait_sec=30)
        self.assertEqual((ok, cpu, ram), (True, 40.0, 8.0))
        self.assertEqual(slp.call_count, 2)
        self.assertEqual(cpu_mock.call_count, 3)

    def test_wait_headroom_times_out_when_cpu_hot(self):
        with mock.patch.object(orch, "get_current_cpu_percent", return_value=99.0), \
                mock.patch.object(orch, "get_free_ram_gb", return_value=8.0), \
                mock.patch.object(orch.time, "sleep") as slp:
            ok, cpu, ram = orch.wait_for_cpu_headroom(max_wait_sec=0.0, check_interval=0.01)
        self.assertEqual((ok, cpu, ram), (False, 99.0, 8.0))
        slp.assert_not_called()

    def test_wait_headroom_blocks_when_ram_below_min(self):
        with mock.patch.object(orch, "get_current_cpu_percent", return_value=10.0), \
                mock.patch.object(orch, "get_free_ram_gb", return_value=2.0), \
                mock.patch.object(orch.time, "sleep"):
            ok, cpu, ram = orch.wait_for_cpu_headroom(min_ram_gb=4.0, max_wait_sec=0.0)
        self.assertEqual((ok, cpu, ram), (False, 10.0, 2.0))

    def test_wait_headroom_cpu_threshold_is_strict(self):
        """Contract is `cpu < threshold` (line 232): exactly-at-threshold is denied."""
        with mock.patch.object(orch, "get_current_cpu_percent", return_value=87.0) as cpu_m, \
                mock.patch.object(orch, "get_free_ram_gb", return_value=4.0), \
                mock.patch.object(orch.time, "sleep"):
            self.assertEqual(orch.wait_for_cpu_headroom(max_wait_sec=0.0), (False, 87.0, 4.0))
            cpu_m.return_value = 86.99
            self.assertEqual(orch.wait_for_cpu_headroom(max_wait_sec=0.0), (True, 86.99, 4.0))


class PlanningTests(unittest.TestCase):
    """SOL62_WORKERS spec integrity and brief file generation."""

    def test_worker_spec_has_seven_unique_roles_and_required_fields(self):
        workers = orch.SOL62_WORKERS
        self.assertEqual(len(workers), 7)
        self.assertEqual([w["id"] for w in workers], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(len({w["role_key"] for w in workers}), 7)
        for w in workers:
            with self.subTest(role=w["role_key"]):
                self.assertTrue(REQUIRED_WORKER_KEYS <= set(w))
                for key in ("title", "description", "verify_cmd", "plus_suggestion"):
                    self.assertIsInstance(w[key], str)
                    self.assertTrue(w[key].strip())
                self.assertIsInstance(w["target_files"], list)
                self.assertTrue(w["target_files"])
                self.assertTrue(all(isinstance(f, str) and f for f in w["target_files"]))
                self.assertEqual(len(set(w["target_files"])), len(w["target_files"]))

    def test_worker_target_files_are_pairwise_disjoint(self):
        """File-ownership isolation: no target file may be claimed by two workers."""
        seen = {}
        for w in orch.SOL62_WORKERS:
            for f in w["target_files"]:
                self.assertNotIn(f, seen, f"{f} claimed by w{seen.get(f)} and w{w['id']}")
                seen[f] = w["id"]
        total = sum(len(w["target_files"]) for w in orch.SOL62_WORKERS)
        self.assertEqual(len(seen), total)

    def test_generate_brief_content_embeds_full_worker_spec(self):
        w = orch.SOL62_WORKERS[0]
        brief = orch.generate_brief_content(w)
        tag = f"fleet7-sol62-w{w['id']}-{w['role_key']}"
        self.assertIn(f"# PASTE_DEVIN_{tag}", brief)
        self.assertIn(f"data\\agent-handoff\\devin-{tag}\\", brief)
        self.assertIn("managed Free Devin model selected by the dispatcher", brief)
        self.assertNotIn("Model: swe-2-max", brief)
        self.assertIn(orch.STANDARD_SKILL_PRESET.split()[0], brief)
        self.assertIn("[ANTI-STOP]", brief)
        self.assertIn(w["title"], brief)
        self.assertIn(w["description"], brief)
        self.assertIn(w["plus_suggestion"], brief)
        self.assertIn(w["verify_cmd"], brief)
        for f in w["target_files"]:
            self.assertIn(f"- {f}", brief)

    def test_generate_brief_content_is_deterministic_for_all_workers(self):
        for w in orch.SOL62_WORKERS:
            with self.subTest(worker=w["id"]):
                self.assertEqual(orch.generate_brief_content(w), orch.generate_brief_content(w))
                tag = f"fleet7-sol62-w{w['id']}-{w['role_key']}"
                self.assertIn(f"# PASTE_DEVIN_{tag}", orch.generate_brief_content(w))
                self.assertIn(f"[Devin Fleet 7 - Worker {w['id']}]", orch.generate_brief_content(w))

    def test_write_brief_file_creates_downloads_artifact(self):
        w = orch.SOL62_WORKERS[2]
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(orch, "DOWNLOADS_DIR", Path(td)):
                path = orch.write_brief_file(w)
            self.assertEqual(path.parent, Path(td))
            self.assertEqual(
                path.name,
                f"PASTE_DEVIN_fleet7-sol62-w{w['id']}-{w['role_key']}.txt",
            )
            self.assertEqual(path.read_text(encoding="utf-8"), orch.generate_brief_content(w))


class DispatchHandoffTests(unittest.TestCase):
    """devin_runner handoff, output filtering and channel broadcast."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)

    def test_dispatch_dry_run_writes_brief_without_subprocess(self):
        with mock.patch.object(orch, "DOWNLOADS_DIR", self.dir), \
                mock.patch.object(subprocess, "run",
                                  side_effect=AssertionError("subprocess must not run")):
            self.assertTrue(orch.dispatch_worker(orch.SOL62_WORKERS[0], dry_run=True))
        briefs = list(self.dir.glob("PASTE_DEVIN_*.txt"))
        self.assertEqual(len(briefs), 1)
        self.assertIn("fleet7-sol62-w1-governance_rules", briefs[0].name)

    def test_dispatch_missing_runner_fails_closed(self):
        brief = self.dir / "brief.txt"
        brief.write_text("x", encoding="utf-8")
        with mock.patch.object(orch, "DEVIN_RUNNER", self.dir / "absent_runner.py"), \
                mock.patch.object(orch, "write_brief_file", return_value=brief), \
                mock.patch.object(subprocess, "run") as run:
            self.assertFalse(orch.dispatch_worker(orch.SOL62_WORKERS[0]))
        run.assert_not_called()

    def test_dispatch_success_invokes_runner_and_logs_channel(self):
        runner = self.dir / "devin_runner.py"
        runner.write_text("# fake runner", encoding="utf-8")
        brief = self.dir / "PASTE_DEVIN_x.txt"
        stdout = (
            "noise-A\n"
            "Assigned RunDir: C:/runs/abc\n"
            "ASYNC dispatched\n"
            "SUCCESS queued\n"
            "REUSED lease\n"
            "QUEUED item\n"
            "noise-B\n"
        )
        proc = completed(returncode=0, stdout=stdout)
        buf = io.StringIO()
        with mock.patch.object(orch, "DEVIN_RUNNER", runner), \
                mock.patch.object(orch, "write_brief_file", return_value=brief), \
                mock.patch.object(subprocess, "run", return_value=proc) as run, \
                mock.patch.object(orch, "broadcast_channel_log") as bcast, \
                redirect_stdout(buf):
            self.assertTrue(orch.dispatch_worker(orch.SOL62_WORKERS[0]))

        cmd = run.call_args.args[0]
        self.assertEqual(
            cmd,
            [sys.executable, "-B", str(runner), "auto", str(brief), "--no-wait"],
        )
        self.assertTrue(run.call_args.kwargs.get("capture_output"))
        self.assertEqual(run.call_args.kwargs.get("timeout"), 60)

        out = buf.getvalue()
        self.assertIn("Assigned RunDir: C:/runs/abc", out)
        self.assertIn("ASYNC dispatched", out)
        self.assertIn("SUCCESS queued", out)
        self.assertIn("REUSED lease", out)
        self.assertIn("QUEUED item", out)
        self.assertNotIn("noise-A", out)
        self.assertNotIn("noise-B", out)

        bcast.assert_called_once()
        msg = bcast.call_args.args[0]
        self.assertIn("Worker 1", msg)
        self.assertIn("governance_rules", msg)
        self.assertIn("SOL 6.2 migration", msg)

    def test_dispatch_nonzero_exit_reports_failure_without_channel_log(self):
        runner = self.dir / "devin_runner.py"
        runner.write_text("# fake runner", encoding="utf-8")
        brief = self.dir / "brief.txt"
        proc = completed(
            returncode=3,
            stdout="out1\nout2\nout3\nout4\nout5\n",
            stderr="err-details-123",
        )
        buf = io.StringIO()
        with mock.patch.object(orch, "DEVIN_RUNNER", runner), \
                mock.patch.object(orch, "write_brief_file", return_value=brief), \
                mock.patch.object(subprocess, "run", return_value=proc), \
                mock.patch.object(orch, "broadcast_channel_log") as bcast, \
                redirect_stdout(buf):
            self.assertFalse(orch.dispatch_worker(orch.SOL62_WORKERS[0]))
        out = buf.getvalue()
        self.assertIn("exit=3", out)
        self.assertIn("err-details-123", out)
        self.assertIn("out5", out)
        self.assertNotIn("out1", out)  # only last 4 stdout lines are echoed
        bcast.assert_not_called()

    def test_dispatch_timeout_counts_as_background_handoff(self):
        runner = self.dir / "devin_runner.py"
        runner.write_text("# fake runner", encoding="utf-8")
        brief = self.dir / "brief.txt"
        with mock.patch.object(orch, "DEVIN_RUNNER", runner), \
                mock.patch.object(orch, "write_brief_file", return_value=brief), \
                mock.patch.object(
                    subprocess, "run",
                    side_effect=subprocess.TimeoutExpired(cmd="runner", timeout=60),
                ), \
                mock.patch.object(orch, "broadcast_channel_log") as bcast, \
                redirect_stdout(io.StringIO()):
            self.assertTrue(orch.dispatch_worker(orch.SOL62_WORKERS[0]))
        bcast.assert_not_called()

    def test_dispatch_spawn_error_returns_false(self):
        runner = self.dir / "devin_runner.py"
        runner.write_text("# fake runner", encoding="utf-8")
        brief = self.dir / "brief.txt"
        with mock.patch.object(orch, "DEVIN_RUNNER", runner), \
                mock.patch.object(orch, "write_brief_file", return_value=brief), \
                mock.patch.object(subprocess, "run", side_effect=OSError("spawn fail")), \
                mock.patch.object(orch, "broadcast_channel_log") as bcast, \
                redirect_stdout(io.StringIO()):
            self.assertFalse(orch.dispatch_worker(orch.SOL62_WORKERS[0]))
        bcast.assert_not_called()

    def test_broadcast_channel_log_appends_kst_plan_line(self):
        channel = self.dir / "GROK_DOT_CHANNEL.md"
        with mock.patch.object(orch, "CHANNEL_MD", channel):
            orch.broadcast_channel_log("alpha")
            orch.broadcast_channel_log("beta")
        lines = channel.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        pattern = r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2} KST\] agy -> devin \| PLAN \| "
        self.assertRegex(lines[0], pattern + "alpha$")
        self.assertRegex(lines[1], pattern + "beta$")

    def test_broadcast_channel_log_swallows_io_errors(self):
        channel = self.dir / "missing-dir" / "GROK_DOT_CHANNEL.md"
        with mock.patch.object(orch, "CHANNEL_MD", channel):
            self.assertIsNone(orch.broadcast_channel_log("no raise"))
        self.assertFalse(channel.exists())


class FleetOrchestrationTests(unittest.TestCase):
    """orchestrate_fleet worker selection, headroom gate and staggering."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        patcher = mock.patch.object(orch, "CHANNEL_MD", self.dir / "chan.md")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_orchestrate_dispatches_only_requested_workers(self):
        dispatched = []

        def fake_dispatch(worker, dry_run=False):
            dispatched.append((worker["id"], dry_run))
            return True

        with mock.patch.object(
                orch, "wait_for_cpu_headroom", return_value=(True, 12.0, 9.0)
        ) as guard, \
                mock.patch.object(orch, "dispatch_worker", side_effect=fake_dispatch), \
                mock.patch.object(orch, "broadcast_channel_log"), \
                redirect_stdout(io.StringIO()):
            summary = orch.orchestrate_fleet(worker_ids=[2, 4], dry_run=True, stagger_sec=0.0)

        self.assertEqual(summary, {"total": 2, "succeeded": 2, "results": {2: True, 4: True}})
        self.assertEqual(dispatched, [(2, True), (4, True)])
        self.assertEqual(guard.call_count, 2)  # headroom checked once per worker

    def test_orchestrate_skips_worker_when_headroom_denied(self):
        with mock.patch.object(
                orch, "wait_for_cpu_headroom", return_value=(False, 96.0, 1.5)
        ), \
                mock.patch.object(orch, "dispatch_worker") as dsp, \
                mock.patch.object(orch, "broadcast_channel_log"), \
                redirect_stdout(io.StringIO()):
            summary = orch.orchestrate_fleet(worker_ids=[1, 2], stagger_sec=0.0)

        self.assertEqual(summary["results"], {1: False, 2: False})
        self.assertEqual(summary["succeeded"], 0)
        dsp.assert_not_called()

    def test_orchestrate_mixed_results_and_stagger_sleeps(self):
        outcomes = iter([True, False, True])
        with mock.patch.object(
                orch, "wait_for_cpu_headroom", return_value=(True, 5.0, 16.0)
        ), \
                mock.patch.object(
                    orch, "dispatch_worker",
                    side_effect=lambda w, dry_run=False: next(outcomes),
                ), \
                mock.patch.object(orch, "broadcast_channel_log"), \
                mock.patch.object(orch.time, "sleep") as slp, \
                redirect_stdout(io.StringIO()):
            summary = orch.orchestrate_fleet(worker_ids=[1, 2, 3], stagger_sec=99.0)

        self.assertEqual(summary["results"], {1: True, 2: False, 3: True})
        self.assertEqual(summary["succeeded"], 2)
        self.assertEqual(slp.call_count, 2)  # stagger between workers, never after last
        self.assertTrue(all(c.args == (99.0,) for c in slp.call_args_list))

    def test_orchestrate_empty_selection_is_vacuous(self):
        with mock.patch.object(orch, "wait_for_cpu_headroom") as guard, \
                mock.patch.object(orch, "dispatch_worker") as dsp, \
                mock.patch.object(orch, "broadcast_channel_log") as bcast, \
                redirect_stdout(io.StringIO()):
            summary = orch.orchestrate_fleet(worker_ids=[], stagger_sec=0.0)

        self.assertEqual(summary, {"total": 0, "succeeded": 0, "results": {}})
        guard.assert_not_called()
        dsp.assert_not_called()
        bcast.assert_called_once()
        self.assertIn("총 0기", bcast.call_args.args[0])

    def test_orchestrate_all_workers_when_no_filter(self):
        with mock.patch.object(
                orch, "wait_for_cpu_headroom", return_value=(True, 1.0, 32.0)
        ) as guard, \
                mock.patch.object(orch, "dispatch_worker", return_value=True) as dsp, \
                mock.patch.object(orch, "broadcast_channel_log"), \
                mock.patch.object(orch.time, "sleep") as slp, \
                redirect_stdout(io.StringIO()):
            summary = orch.orchestrate_fleet(dry_run=True, stagger_sec=0.01)

        self.assertEqual(dsp.call_count, 7)
        self.assertEqual([c.args[0]["id"] for c in dsp.call_args_list], [1, 2, 3, 4, 5, 6, 7])
        self.assertTrue(all(c.kwargs.get("dry_run") is True for c in dsp.call_args_list))
        self.assertEqual(guard.call_count, 7)
        self.assertEqual(slp.call_count, 6)  # 7 workers -> 6 gaps
        self.assertEqual(summary["total"], 7)
        self.assertEqual(summary["succeeded"], 7)


class CliAndSurfaceTests(unittest.TestCase):
    """main() exit-code contract and module-level path constants."""

    def test_module_surface_constants(self):
        self.assertEqual(orch.REPO_ROOT, Path(orch.__file__).resolve().parents[1])
        self.assertEqual(orch.DEVIN_RUNNER, orch.REPO_ROOT / "scripts" / "devin_runner.py")
        self.assertEqual(orch.CHANNEL_MD.name, "GROK_DOT_CHANNEL.md")
        self.assertEqual(orch.CHANNEL_MD.parent.name, "Downloads")
        self.assertEqual(len(orch.SOL62_WORKERS), 7)

    def test_main_returns_zero_on_full_success_and_forwards_args(self):
        summary = {"total": 2, "succeeded": 2, "results": {1: True, 2: True}}
        argv = ["prog", "--dry-run", "--workers", "1", "2", "--stagger", "0.5"]
        with mock.patch.object(orch, "orchestrate_fleet", return_value=summary) as of, \
                mock.patch.object(sys, "argv", argv):
            self.assertEqual(orch.main(), 0)
        of.assert_called_once_with(worker_ids=[1, 2], dry_run=True, stagger_sec=0.5)

    def test_main_returns_one_on_partial_failure(self):
        summary = {"total": 2, "succeeded": 1, "results": {1: True, 2: False}}
        with mock.patch.object(orch, "orchestrate_fleet", return_value=summary) as of, \
                mock.patch.object(sys, "argv", ["prog"]):
            self.assertEqual(orch.main(), 1)
        of.assert_called_once_with(worker_ids=None, dry_run=False, stagger_sec=2.0)

    def test_main_empty_workers_flag_is_vacuous_success(self):
        summary = {"total": 0, "succeeded": 0, "results": {}}
        with mock.patch.object(orch, "orchestrate_fleet", return_value=summary) as of, \
                mock.patch.object(sys, "argv", ["prog", "--workers"]):
            self.assertEqual(orch.main(), 0)
        of.assert_called_once_with(worker_ids=[], dry_run=False, stagger_sec=2.0)


if __name__ == "__main__":
    unittest.main()
