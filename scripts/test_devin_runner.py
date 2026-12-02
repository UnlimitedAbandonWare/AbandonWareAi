#!/usr/bin/env python3
"""test_devin_runner.py — Unit tests for scripts/devin_runner.py."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

from scripts import devin_runner


def _dry_submit(captured):
    """Fake _submit_dispatch that records the spawned command list."""
    def fake(cmd, *args, **kwargs):
        captured["cmd"] = list(cmd)
        proc = subprocess.CompletedProcess(cmd, 0, stdout='{"ok": true, "dryRun": true}', stderr="")
        return proc, {"ok": True, "dryRun": True}, "", 0
    return fake


class TestDevinRunner(unittest.TestCase):
    def test_concurrent_again_publishes_different_complete_briefs(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            brief = Path(temp_dir) / "PASTE_DEVIN_parallel.txt"
            brief.write_text(f"# {brief.stem}\n상태: DONE\nGoal: fixture\n", encoding="utf-8")
            rendezvous = threading.Barrier(2)
            path_exists = Path.exists

            def collision_window(path):
                exists = path_exists(path)
                if path.name == "PASTE_DEVIN_parallel_R2.txt" and not exists:
                    rendezvous.wait(timeout=5)
                return exists

            proc = mock.Mock(returncode=0)
            receipt = {"runDir": temp_dir, "started": True}
            with mock.patch.object(Path, "exists", collision_window), \
                 mock.patch.object(devin_runner, "cmd_preflight", return_value=0), \
                 mock.patch.object(devin_runner, "cmd_reap", return_value=0), \
                 mock.patch.object(devin_runner, "check_channel_dedup", return_value="prior DONE"), \
                 mock.patch.object(devin_runner, "_submit_dispatch", return_value=(proc, receipt, "", 0)), \
                 ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: devin_runner.main([
                    "auto", str(brief), "--again", "--no-wait",
                ]), range(2)))
            self.assertEqual(results, [0, 0])
            revisions = sorted(brief.parent.glob("PASTE_DEVIN_parallel_R*.txt"))
            self.assertEqual([p.stem for p in revisions], [brief.stem + "_R2", brief.stem + "_R3"])
            for path in revisions:
                self.assertEqual(path.read_text(encoding="utf-8"),
                                 f"DISPATCH GATE: Devin Sub\n# {path.stem}\n상태: SUB-MANAGED\nGoal: fixture\n")
            self.assertIn("상태: DONE", brief.read_text(encoding="utf-8"))

    def test_again_does_not_publish_after_preflight_rejection_or_for_dry_run(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            brief = Path(temp_dir) / "PASTE_DEVIN_guarded.txt"
            brief.write_text("상태: DONE\n", encoding="utf-8")
            proc = mock.Mock(returncode=0)
            with mock.patch.object(devin_runner, "cmd_preflight", side_effect=[3, 0]), \
                 mock.patch.object(devin_runner, "cmd_reap", return_value=0) as reap, \
                 mock.patch.object(devin_runner, "check_channel_dedup", return_value="prior DONE"), \
                 mock.patch.object(devin_runner, "_submit_dispatch", return_value=(proc, {"dryRun": True}, "", 0)) as submit:
                self.assertEqual(devin_runner.main(["auto", str(brief), "--again"]), 3)
                submit.assert_not_called()
                reap.reset_mock()
                self.assertEqual(devin_runner.main(["auto", str(brief), "--again", "--dry-run"]), 0)
                reap.assert_not_called()
                argv = submit.call_args.args[0]
                self.assertEqual(argv[argv.index("-Brief") + 1], str(brief))
                self.assertIn("-DryRun", argv)
            self.assertEqual(list(brief.parent.glob("PASTE_DEVIN_guarded_R*.txt")), [])

    def test_result_distinguishes_pending_unverified_and_accepted(self):
        run_id = "brief-" + "a" * 24
        for state, terminal, accepted, expected in (
            ("PENDING", False, False, 8),
            ("NEEDS_CONFIRM", True, False, 1),
            ("DONE", True, True, 0),
        ):
            with self.subTest(state=state):
                row = dict(run_id=run_id, state=state, terminal=terminal, returned=terminal,
                           accepted=accepted, acceptanceStatus="PASS" if accepted else "UNKNOWN",
                           result_dir="fixture/result", modelSeen="fixture-model" if terminal else "")
                proc = mock.Mock(returncode=0, stdout=json.dumps({"ok": True, "runs": [row]}))
                output = io.StringIO()
                with mock.patch.object(devin_runner.subprocess, "run", return_value=proc) as read, \
                     contextlib.redirect_stdout(output):
                    self.assertEqual(devin_runner.main(["result", run_id]), expected)
                self.assertEqual(read.call_args.args[0][-3:], ["status", "--run-id", run_id])
                self.assertEqual(json.loads(output.getvalue())["state"], state)
                self.assertEqual(json.loads(output.getvalue())["accepted"], accepted)

    def test_wait_budget_limits_the_result_subprocess(self):
        run_id = "brief-" + "a" * 24
        row = dict(run_id=run_id, state="RUNNING", terminal=False, acceptanceStatus="PASS")
        proc = mock.Mock(returncode=0, stdout=json.dumps({"ok": True, "runs": [row]}))
        output = io.StringIO()
        with mock.patch.object(devin_runner.subprocess, "run", return_value=proc) as read, \
             mock.patch.object(devin_runner.time, "monotonic", side_effect=[1.0, 2.0]), \
             contextlib.redirect_stdout(output):
            self.assertEqual(devin_runner.main(["result", run_id, "--wait", "1"]), 8)
        self.assertEqual(read.call_args.kwargs["timeout"], 1)
        self.assertEqual(json.loads(output.getvalue())["acceptanceStatus"], "UNKNOWN")

    def test_result_refuses_a_receipt_for_a_different_run(self):
        requested_id, foreign_id = ("brief-" + char * 24 for char in ("a", "b"))
        row = dict(run_id=foreign_id, state="DONE", terminal=True, returned=True, accepted=True)
        proc = mock.Mock(returncode=0, stdout=json.dumps({"ok": True, "runs": [row]}))
        output = io.StringIO()
        with mock.patch.object(devin_runner.subprocess, "run", return_value=proc), contextlib.redirect_stdout(output):
            self.assertEqual(devin_runner.main(["result", requested_id]), 1)
        self.assertFalse(json.loads(output.getvalue())["accepted"])

    def test_dispatch_wait_follows_the_returned_sub_id(self):
        run_id = "brief-" + "a" * 24
        with tempfile.TemporaryDirectory() as temp_dir:
            brief = Path(temp_dir) / "PASTE_DEVIN_wait.txt"
            brief.touch()
            dispatcher = Path(temp_dir) / "devin_dispatch.ps1"
            dispatcher.touch()
            proc = mock.Mock(returncode=0)
            receipt = {"queued": True, "started": False, "subRunId": run_id}
            with mock.patch.object(devin_runner, "DEFAULT_DISPATCH_PS1", dispatcher), \
                 mock.patch.object(devin_runner, "cmd_preflight", return_value=0), \
                 mock.patch.object(devin_runner, "_submit_dispatch", return_value=(proc, receipt, "", 0)) as submit, \
                 mock.patch.object(devin_runner, "cmd_result", create=True, return_value=1) as result:
                self.assertEqual(devin_runner.main(["dispatch", str(brief), "--wait", "10"]), 1)
            submit.assert_called_once()
            self.assertEqual((result.call_args.args[0].run_id, result.call_args.args[0].wait), (run_id, 10))

    def test_default_dispatch_and_agy_auto_inherit_cli_permission(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            brief = Path(temp_dir) / "PASTE_DEVIN_permissions.txt"
            brief.write_text("Access: read-only", encoding="utf-8")
            dispatcher = Path(temp_dir) / "devin_dispatch.ps1"
            dispatcher.touch()
            proc = mock.Mock(stdout="", stderr="", returncode=0)
            receipt = {"runDir": str(brief.parent), "dryRun": True}
            with mock.patch.multiple(
                devin_runner, DEFAULT_DISPATCH_PS1=dispatcher, cmd_reap=mock.DEFAULT,
                cmd_preflight=mock.DEFAULT, wait_for_capacity=mock.DEFAULT,
                wait_for_singleton=mock.DEFAULT, check_channel_dedup=mock.DEFAULT,
                _submit_dispatch=mock.DEFAULT,
            ) as fakes:
                fakes["cmd_reap"].return_value = 0
                fakes["cmd_preflight"].return_value = 0
                fakes["wait_for_capacity"].return_value = (True, {})
                fakes["wait_for_singleton"].return_value = (True, {"state": "free"})
                fakes["check_channel_dedup"].return_value = None
                submit = fakes["_submit_dispatch"]
                submit.return_value = (proc, receipt, "", 0)
                for action in ("dispatch", "auto"):
                    with self.subTest(action=action):
                        self.assertEqual(devin_runner.main([action, str(brief), "--dry-run"]), 0)
                        self.assertNotIn("-Mode", submit.call_args.args[0])
                for mode in ("inherit", "auto", "smart"):
                    with self.subTest(mode=mode):
                        self.assertEqual(devin_runner.main([
                            "dispatch", str(brief), "--dry-run", "--mode", mode
                        ]), 0)
                        argv = submit.call_args.args[0]
                        if mode == "smart":
                            self.assertEqual(argv[argv.index("-Mode") + 1], "smart")
                        else:
                            self.assertNotIn("-Mode", argv)

    def test_extract_brief_files(self):
        text = """
# PASTE_DEVIN_sample_20261109
## 수정 허용:
- scripts/devin_runner.py
- .agents/skills/demo1-agy-devin-runner/SKILL.md
        """
        files = devin_runner.extract_brief_files(text)
        self.assertIn("scripts/devin_runner.py", files)
        self.assertIn(".agents/skills/demo1-agy-devin-runner/SKILL.md", files)

    def test_concurrency_config(self):
        max_c, min_ram = devin_runner.get_concurrency_config()
        self.assertGreaterEqual(max_c, 1)
        self.assertGreaterEqual(min_ram, 1)

    def test_concurrency_config_applies_dispatch_hard_cap_dynamically(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = Path(temp_dir) / "dispatch.config.json"
            cases = (
                (99, 20, None, 20),
                (7, 20, None, 7),
                (20, 12, None, 12),
                (7, 20, "99", 20),
            )
            for max_concurrent, hard_cap, env_cap, expected in cases:
                with self.subTest(max_concurrent=max_concurrent, hard_cap=hard_cap, env_cap=env_cap):
                    config.write_text(json.dumps({
                        "maxConcurrent": max_concurrent,
                        "hardCapAbsolute": hard_cap,
                        "minFreeRamGB": 4,
                    }), encoding="utf-8")
                    env = {} if env_cap is None else {"DEVIN_MAX_CONCURRENT": env_cap}
                    with mock.patch.object(devin_runner, "DEFAULT_CONFIG", config), \
                         mock.patch.dict(os.environ, env, clear=True):
                        self.assertEqual(devin_runner.get_concurrency_config(), (expected, 4))

    def test_dispatch_and_auto_use_the_policy_managed_model(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            brief = Path(temp_dir) / "PASTE_DEVIN_policy_model.txt"
            brief.write_text("probe brief", encoding="utf-8")
            fake_ps1 = Path(temp_dir) / "devin_dispatch.ps1"
            fake_ps1.write_text("# stub", encoding="utf-8")
            for model in ("swe-2-1-max", "swe-2-max", "swe-2-flash-max"):
                with self.subTest(action="dispatch", model=model):
                    captured = {}
                    with mock.patch.object(devin_runner, "managed_model_id", return_value=model), \
                         mock.patch.object(devin_runner, "DEFAULT_DISPATCH_PS1", fake_ps1), \
                         mock.patch.object(devin_runner, "_submit_dispatch", _dry_submit(captured)):
                        self.assertEqual(devin_runner.main(["dispatch", str(brief), "--force", "--dry-run"]), 0)
                    cmd = captured["cmd"]
                    self.assertEqual(cmd[cmd.index("-Model") + 1], model)
                with self.subTest(action="auto", model=model):
                    captured = {}
                    with mock.patch.object(devin_runner, "managed_model_id", return_value=model), \
                         mock.patch.object(devin_runner, "resolve_brief", return_value=brief), \
                         mock.patch.object(devin_runner, "cmd_preflight", return_value=0), \
                         mock.patch.object(devin_runner, "_submit_dispatch", _dry_submit(captured)), \
                         mock.patch.object(devin_runner, "check_channel_dedup", return_value=None):
                        self.assertEqual(devin_runner.main(["auto", str(brief), "--dry-run"]), 0)
                    cmd = captured["cmd"]
                    self.assertEqual(cmd[cmd.index("-Model") + 1], model)

    def test_submit_dispatch_falls_back_to_policy_model_without_a_model_flag(self):
        command = ["powershell", "-File", str(devin_runner.DEFAULT_DISPATCH_PS1),
                   "-Brief", "fixture.txt", "-Mode", "smart", "-DryRun"]
        receipt = dict(ok=True, started=True, runDir="fixture", subRunId="sub-fixture")
        proc = subprocess.CompletedProcess([], 0, json.dumps(receipt), "")
        with mock.patch.object(devin_runner, "managed_model_id", return_value="swe-2-1-max"), \
             mock.patch.object(devin_runner, "_run_dispatch_capture", return_value=proc) as run:
            devin_runner._submit_dispatch(command)
        argv = run.call_args.args[0]
        self.assertEqual(argv[argv.index("--model") + 1], "swe-2-1-max")

    def test_model_token_guard_uses_policy_model_and_preserves_explicit_pin_argument(self):
        with mock.patch.object(devin_runner, "managed_model_id", return_value="swe-2-1-max"):
            self.assertEqual([], devin_runner.model_token_guard("--model swe-2-1-max always"))
            findings = devin_runner.model_token_guard("--model foreign-model always")
        self.assertTrue(any("foreign-model" in finding for finding in findings), findings)
        self.assertEqual([], devin_runner.model_token_guard(
            "--model swe-2-max always", pinned_model="swe-2-max"))
        self.assertEqual([], devin_runner.model_token_guard(
            "--model swe-2-flash-max always", pinned_model="swe-2-flash-max"))

    def test_get_free_ram_gb(self):
        ram = devin_runner.get_free_ram_gb()
        self.assertGreater(ram, 0.0)

    def test_is_pid_alive_invalid(self):
        self.assertFalse(devin_runner.is_pid_alive(None))
        self.assertFalse(devin_runner.is_pid_alive(-1))
        self.assertFalse(devin_runner.is_pid_alive(99999999))

    def test_preflight_missing_file(self):
        args = argparse.Namespace(brief="non_existent_brief_file.txt", again=False)
        rc = devin_runner.cmd_preflight(args)
        self.assertEqual(rc, 1)

    def test_resolve_brief_non_existent(self):
        res = devin_runner.resolve_brief("non_existent_keyword_xyz_12345")
        self.assertIsNone(res)

    def test_auto_help(self):
        # Ensure auto action is registered and callable
        parser = argparse.ArgumentParser()
        # Simple verification that resolve_brief returns a Path when valid
        dummy_brief = Path(tempfile.gettempdir()) / "PASTE_DEVIN_test_dummy.txt"
        dummy_brief.write_text("dummy", encoding="utf-8")
        resolved = devin_runner.resolve_brief(str(dummy_brief))
        self.assertEqual(resolved, dummy_brief.resolve())
        dummy_brief.unlink(missing_ok=True)


def _write_lock(dir_path: Path, name: str, pid, age_min=None, files=None) -> Path:
    lk = {"pid": pid, "brief": "peer_brief.txt", "files": files or []}
    if age_min is not None:
        lk["startedAt"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=age_min)).isoformat()
    p = dir_path / name
    p.write_text(json.dumps(lk), encoding="utf-8")
    return p


class TestConflictResilience(unittest.TestCase):
    """Unit tests for parallel-session conflict recovery (backoff, stale reap, waits)."""

    def test_backoff_delays_cap_and_growth(self):
        hi = devin_runner.backoff_delays(6, base=0.5, cap=8.0, jitter=0.5, rand=lambda a, b: b)
        self.assertEqual(hi, [0.75, 1.5, 3.0, 6.0, 8.0, 8.0])  # capped, never exceeds cap
        lo = devin_runner.backoff_delays(4, base=0.5, cap=8.0, jitter=0.5, rand=lambda a, b: a)
        self.assertEqual(lo, [0.25, 0.5, 1.0, 2.0])
        self.assertEqual(devin_runner.backoff_delays(0), [])

    def test_backoff_delays_jitter_bounds(self):
        for i, d in enumerate(devin_runner.backoff_delays(5, base=1.0, cap=100.0, jitter=0.5)):
            ceiling = 1.0 * (2.0 ** i)
            self.assertGreaterEqual(d, ceiling * 0.5 - 0.001)
            self.assertLessEqual(d, ceiling * 1.5 + 0.001)

    def test_classify_lock_live_fresh_stale(self):
        live = lambda pid: pid == 1111
        self.assertEqual(devin_runner.classify_lock({"pid": 1111}, alive_check=live), "live")
        dead_fresh = {"pid": 2222, "startedAt": dt.datetime.now(dt.timezone.utc).isoformat()}
        self.assertEqual(devin_runner.classify_lock(dead_fresh, alive_check=live), "fresh")
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=30)).isoformat()
        self.assertEqual(devin_runner.classify_lock({"pid": 2222, "startedAt": old}, alive_check=live), "stale")
        self.assertEqual(devin_runner.classify_lock({"pid": 2222}, alive_check=live), "stale")

    def test_dispatch_reservation_stays_held_after_parent_exit(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "reservation.json"
            row = {"receiptContract": "run_verified_command.v2", "generation": "fixture",
                   "pid": 2222, "runnerCompletion": {"status": "interrupted",
                                                     "processExit": {"confirmed": True}}}
            path.write_text(json.dumps(row), encoding="utf-8")
            self.assertEqual(devin_runner.classify_lock(row, alive_check=lambda pid: False), "held")
            with mock.patch.object(devin_runner, "DEFAULT_LOCKS_DIR", path.parent), \
                 mock.patch.object(devin_runner, "is_pid_alive", return_value=False), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(devin_runner.cmd_reap(argparse.Namespace(force=True)), 0)
            self.assertTrue(path.is_file())
            self.assertEqual(devin_runner.classify_lock({"runnerCompletion": row["runnerCompletion"]},
                                                        alive_check=lambda pid: False), "held")

    def test_singleton_gate_free_and_reaped(self):
        with tempfile.TemporaryDirectory() as td:
            locks = Path(td)
            ok, info = devin_runner.singleton_gate(locks)
            self.assertTrue(ok)
            self.assertEqual(info["state"], "free")

            _write_lock(locks, "_dispatch.singleton.lock", pid=99999999)
            ok, info = devin_runner.singleton_gate(locks, alive_check=lambda p: False)
            self.assertTrue(ok)
            self.assertEqual(info["state"], "reaped")
            self.assertFalse((locks / "_dispatch.singleton.lock").exists())

    def test_singleton_gate_held_and_locked(self):
        with tempfile.TemporaryDirectory() as td:
            locks = Path(td)
            _write_lock(locks, "_dispatch.singleton.lock", pid=os.getpid())
            ok, info = devin_runner.singleton_gate(locks)  # own pid is alive
            self.assertFalse(ok)
            self.assertEqual(info["state"], "held")

            with mock.patch.object(Path, "read_text", side_effect=PermissionError("sharing violation")):
                ok, info = devin_runner.singleton_gate(locks)
            self.assertFalse(ok)
            self.assertEqual(info["state"], "held_locked")

    def test_wait_for_singleton_eventual_free(self):
        with tempfile.TemporaryDirectory() as td:
            locks = Path(td)
            lf = _write_lock(locks, "_dispatch.singleton.lock", pid=os.getpid())
            calls = {"n": 0}

            def fake_sleep(_d):
                calls["n"] += 1
                if calls["n"] >= 2:
                    lf.unlink(missing_ok=True)

            ok, info = devin_runner.wait_for_singleton(60.0, locks_dir=locks, sleep_fn=fake_sleep)
            self.assertTrue(ok)
            self.assertGreaterEqual(info["attempts"], 1)

            # Exhaustion: live holder, zero budget -> immediate fail with diagnostics
            _write_lock(locks, "_dispatch.singleton.lock", pid=os.getpid())
            ok, info = devin_runner.wait_for_singleton(0.0, locks_dir=locks)
            self.assertFalse(ok)
            self.assertEqual(info["state"], "held")
            self.assertEqual(info["attempts"], 0)

    def test_wait_for_capacity_blocked_then_free(self):
        busy = [{"pid": 4242, "_lock_file": "x.json"}]
        snaps = [[dict(busy[0])], [dict(busy[0])], []]
        with mock.patch.object(devin_runner, "get_concurrency_config", return_value=(1, 4)), \
             mock.patch.object(devin_runner, "get_free_ram_gb", return_value=16.0), \
             mock.patch.object(devin_runner, "get_active_locks", side_effect=snaps):
            ok, info = devin_runner.wait_for_capacity(30.0, alive_check=lambda p: True, sleep_fn=lambda s: None)
        self.assertTrue(ok)
        self.assertEqual(info["attempts"], 2)
        self.assertEqual(info["reason"], "ok")

    def test_wait_for_capacity_immediate_fail_reasons(self):
        busy = [{"pid": 4242, "_lock_file": "x.json"}]
        with mock.patch.object(devin_runner, "get_concurrency_config", return_value=(1, 4)), \
             mock.patch.object(devin_runner, "get_free_ram_gb", return_value=16.0), \
             mock.patch.object(devin_runner, "get_active_locks", return_value=busy):
            ok, info = devin_runner.wait_for_capacity(0.0, alive_check=lambda p: True)
        self.assertFalse(ok)
        self.assertEqual(info["reason"], "slots_full")

        with mock.patch.object(devin_runner, "get_concurrency_config", return_value=(20, 99)), \
             mock.patch.object(devin_runner, "get_free_ram_gb", return_value=2.0), \
             mock.patch.object(devin_runner, "get_active_locks", return_value=[]):
            ok, info = devin_runner.wait_for_capacity(0.0, alive_check=lambda p: True)
        self.assertFalse(ok)
        self.assertEqual(info["reason"], "low_ram")

    def test_preflight_leaves_stale_overlap_lock_for_dispatcher(self):
        with tempfile.TemporaryDirectory() as td:
            locks = Path(td) / "locks"
            locks.mkdir()
            stale = _write_lock(locks, "peer.lock.json", pid=99999999, age_min=60.0,
                                files=["scripts/x_pcr_lock.py"])
            brief = Path(td) / "PASTE_DEVIN_pcr_test_20990101.txt"
            brief.write_text("수정 허용: scripts/x_pcr_lock.py\n", encoding="utf-8")
            buf = io.StringIO()
            with mock.patch.object(devin_runner, "DEFAULT_LOCKS_DIR", locks), \
                 contextlib.redirect_stdout(buf):
                rc = devin_runner.cmd_preflight(argparse.Namespace(brief=str(brief), again=False))
            out = buf.getvalue()
            self.assertNotIn("BLOCKED_OVERLAP", out)
            self.assertIn("[DISPATCHER RECONCILIATION]", out)
            self.assertTrue(stale.exists())

    def test_preflight_live_overlap_still_blocks(self):
        with tempfile.TemporaryDirectory() as td:
            locks = Path(td) / "locks"
            locks.mkdir()
            live = _write_lock(locks, "peer.lock.json", pid=os.getpid(), age_min=1.0,
                               files=["scripts/x_pcr_live.py"])
            brief = Path(td) / "PASTE_DEVIN_pcr_live_20990101.txt"
            brief.write_text("수정 허용: scripts/x_pcr_live.py\n", encoding="utf-8")
            buf = io.StringIO()
            with mock.patch.object(devin_runner, "DEFAULT_LOCKS_DIR", locks), \
                 contextlib.redirect_stdout(buf):
                rc = devin_runner.cmd_preflight(argparse.Namespace(brief=str(brief), again=False))
            out = buf.getvalue()
            self.assertEqual(rc, 3)
            self.assertIn("BLOCKED_OVERLAP", out)
            self.assertTrue(live.exists())  # live lock must not be reaped

    def test_status_still_runs(self):
        args = argparse.Namespace(json=True)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = devin_runner.cmd_status(args)
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertIn("freeSlots", data)
        self.assertIn("activeRuns", data)


class TestStatusReapAlignment(unittest.TestCase):
    """status and reap share classify_lock: the dead-lock warning count equals
    what reap archives, and dispatcher-held locks are reported, never silently
    skipped. All fixtures live in a temp locks dir (never the real dispatch dir)."""

    def _lock(self, locks: Path, name: str, **fields) -> Path:
        lk = {"pid": 99999999, "brief": "PASTE_DEVIN_fixture.txt", "files": []}
        lk.update(fields)
        p = locks / name
        p.write_text(json.dumps(lk), encoding="utf-8")
        return p

    @staticmethod
    def _aged(minutes: float) -> str:
        return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes)).isoformat()

    def _status_json(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = devin_runner.cmd_status(argparse.Namespace(json=True))
        return rc, json.loads(buf.getvalue())

    def test_status_and_reap_share_classification_with_held_singleton(self):
        with tempfile.TemporaryDirectory() as td:
            locks = Path(td)
            stale = self._lock(locks, "stale.lock.json", startedAt=self._aged(60))
            held = self._lock(locks, "held.lock.json", startedAt=self._aged(90),
                              receiptContract="run_verified_command.v2")
            live = self._lock(locks, "live.lock.json", startedAt=self._aged(60),
                              pid=os.getpid())
            fresh = self._lock(locks, "fresh.lock.json", startedAt=self._aged(1))
            with mock.patch.object(devin_runner, "DEFAULT_LOCKS_DIR", locks), \
                 mock.patch.object(devin_runner, "singleton_gate",
                                   return_value=(False, {"state": "held_locked"})):
                rc, data = self._status_json()
                self.assertEqual(rc, 0)
                self.assertEqual((data["activeRuns"], data["deadLocks"], data["heldLocks"]), (2, 1, 1))
                self.assertEqual([d["lock"] for d in data["stale"]], ["stale.lock.json"])

                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = devin_runner.cmd_reap(argparse.Namespace(force=True, dead_held=False))
            out = buf.getvalue()
            self.assertEqual(rc, 0)
            self.assertIn("state=held_locked", out)  # live dispatcher still reported
            self.assertNotIn("No dead locks found", out)
            self.assertIn("dispatcher-held", out)
            self.assertFalse(stale.exists())  # archived, matching the status count
            self.assertTrue(list(locks.glob("_stale_*/stale.lock.json")))
            for surviving in (held, live, fresh):
                self.assertTrue(surviving.exists(), surviving.name)

    def test_reap_terminal_young_lock_is_reaped(self):
        # Terminal receipt younger than the 5m grace is verified dead: status
        # counted it as a dead lock but old reap skipped it on age. Now aligned.
        with tempfile.TemporaryDirectory() as td:
            locks = Path(td)
            done = self._lock(locks, "done.lock.json", startedAt=self._aged(2),
                              runnerCompletion={"status": "passed",
                                                "processExit": {"confirmed": True}})
            with mock.patch.object(devin_runner, "DEFAULT_LOCKS_DIR", locks):
                rc, data = self._status_json()
                self.assertEqual((rc, data["deadLocks"]), (0, 1))
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = devin_runner.cmd_reap(argparse.Namespace(force=True, dead_held=False))
            self.assertEqual(rc, 0)
            self.assertFalse(done.exists())
            self.assertTrue(list(locks.glob("_stale_*/done.lock.json")))

    def test_reap_reports_held_skips_instead_of_false_clean(self):
        with tempfile.TemporaryDirectory() as td:
            locks = Path(td)
            for i in range(2):
                self._lock(locks, f"held{i}.lock.json", startedAt=self._aged(90),
                           receiptContract="run_verified_command.v2")
            with mock.patch.object(devin_runner, "DEFAULT_LOCKS_DIR", locks):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = devin_runner.cmd_reap(argparse.Namespace(force=True, dead_held=False))
            out = buf.getvalue()
            self.assertEqual(rc, 0)
            self.assertIn("2 dispatcher-held lock(s) skipped", out)
            self.assertNotIn("All locks belong to live processes", out)
            self.assertEqual(len(list(locks.glob("held*.lock.json"))), 2)

    def test_dead_held_flag_promotes_verified_dead_reservations(self):
        with tempfile.TemporaryDirectory() as td:
            locks = Path(td)
            old_held = self._lock(locks, "old-held.lock.json", startedAt=self._aged(120),
                                  receiptContract="run_verified_command.v2")
            young_held = self._lock(locks, "young-held.lock.json", startedAt=self._aged(30),
                                    receiptContract="run_verified_command.v2")
            with mock.patch.object(devin_runner, "DEFAULT_LOCKS_DIR", locks):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = devin_runner.cmd_reap(argparse.Namespace(force=True, dead_held=True))
            out = buf.getvalue()
            self.assertEqual(rc, 0)
            self.assertFalse(old_held.exists())
            self.assertTrue(list(locks.glob("_stale_*/old-held.lock.json")))
            self.assertTrue(young_held.exists())  # inside launch grace: still fenced
            self.assertIn("1 dispatcher-held lock(s) stay", out)


class TestHiddenSubprocesses(unittest.TestCase):
    """Spawns must stay hidden (CREATE_NO_WINDOW) and dispatch runs must
    capture stdout/stderr/exitCode plus an error trace via run_headless_traced."""

    @staticmethod
    def _assert_no_window(kwargs):
        if os.name == "nt":
            return kwargs.get("creationflags", 0) & 0x08000000  # CREATE_NO_WINDOW
        return True

    def test_read_sub_results_hidden_kwargs(self):
        run_id = "brief-" + "a" * 24
        row = dict(run_id=run_id, state="DONE", terminal=True, returned=True,
                   accepted=True, acceptanceStatus="PASS")
        proc = mock.Mock(returncode=0, stdout=json.dumps({"ok": True, "runs": [row]}))
        with mock.patch.object(devin_runner.subprocess, "run", return_value=proc) as sp:
            views = devin_runner.read_sub_results([run_id], 5)
        self.assertTrue(views[0]["accepted"])
        self.assertTrue(self._assert_no_window(sp.call_args.kwargs),
                        "sub status subprocess must carry CREATE_NO_WINDOW")

    def test_submit_dispatch_uses_traced_capture(self):
        fake_owp = mock.Mock()
        fake_owp.run_headless_traced.return_value = {
            "exitCode": 0,
            "stdout": json.dumps({"ok": True, "dryRun": True}),
            "stderr": "",
            "tracePath": "trace.ndjson",
        }
        cmd = ["powershell", "-NoProfile", "-File", "x.ps1",
               "-Brief", "b.txt", "-Mode", "inherit", "-Model", "swe-2-max", "-DryRun"]
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(devin_runner, "DEFAULT_RUNS_DIR", Path(td)), \
             mock.patch.object(devin_runner, "_owp", fake_owp):
            proc, parsed, reason, attempts = devin_runner._submit_dispatch(cmd, 0.0)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(parsed["ok"])
        self.assertEqual(attempts, 0)
        call = fake_owp.run_headless_traced.call_args
        self.assertFalse(call.kwargs.get("alert_on_error", True))
        sub_cmd = call.args[0]
        # "-Brief" rewrites the spawn to the devin_sub submit-brief command.
        self.assertIn("submit-brief", sub_cmd)
        self.assertIn("--dry-run", sub_cmd)

    def test_submit_dispatch_spawn_error_maps_to_failed_rc(self):
        fake_owp = mock.Mock()
        fake_owp.run_headless_traced.return_value = {
            "exitCode": None, "stdout": "", "stderr": "",
            "errorMessage": "spawn_error", "failureSignature": "spawn_error"}
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(devin_runner, "DEFAULT_RUNS_DIR", Path(td)), \
             mock.patch.object(devin_runner, "_owp", fake_owp):
            proc, parsed, reason, attempts = devin_runner._submit_dispatch(["x"], 0.0)
        self.assertIsNone(parsed)
        self.assertEqual(proc.returncode, 1)  # None exitCode maps to a failure rc
        self.assertEqual(reason, "dispatcher-process-failed")

    def test_submit_dispatch_traced_failure_never_respawns(self):
        fake_owp = mock.Mock()
        fake_owp.run_headless_traced.side_effect = OSError("log dir unwritable")
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(devin_runner, "DEFAULT_RUNS_DIR", Path(td)), \
             mock.patch.object(devin_runner, "_owp", fake_owp):
            proc, parsed, reason, attempts = devin_runner._submit_dispatch(["x"], 0.0)
        self.assertIsNone(parsed)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(fake_owp.run_headless_traced.call_count, 1)  # no re-run

    def test_submit_dispatch_without_owp_stays_hidden(self):
        proc = mock.Mock(returncode=0,
                         stdout=json.dumps({"ok": True, "dryRun": True}), stderr="")
        with mock.patch.object(devin_runner, "_owp", None), \
             mock.patch.object(devin_runner.subprocess, "run", return_value=proc) as sp:
            out, parsed, reason, attempts = devin_runner._submit_dispatch(["x"], 0.0)
        self.assertTrue(parsed["ok"])
        self.assertTrue(self._assert_no_window(sp.call_args.kwargs),
                        "fallback subprocess.run must carry CREATE_NO_WINDOW")


if __name__ == "__main__":
    unittest.main()
