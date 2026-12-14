"""Regression tests for the session probe's local process and receipt evidence."""
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

import pytest

from scripts import env_session_ensure as ensure


@pytest.fixture
def tools_root(monkeypatch):
    with TemporaryDirectory() as directory, monkeypatch.context() as patch:
        patch.setenv("AWX_TOOLS_ROOT", directory)
        patch.delenv("DEVIN_SUB_ROOT", raising=False)
        patch.setattr(ensure, "recovery_catalog", None)
        yield Path(directory)


def write_receipt(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def current_ticker():
    return {
        "pid": os.getpid(),
        "startedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def install_ticker(sub_root):
    sub_root.mkdir(parents=True, exist_ok=True)
    (sub_root / "devin_sub.py").touch()
    return sub_root / "tick-runtime.json"


class TickerHealthTests(unittest.TestCase):
    def test_eye_respects_clean_idle_busy_queue_and_pid_reuse(self):
        from scripts.orch.eye import state_classifier as eye

        def check():
            info = eye._read_devin_sub_summary(self.tools / "other")
            actions = eye._build_directives({}, [], info, {})
            return info, {a["action"] for a in actions}

        with patch.dict(os.environ, {"DEVIN_SUB_ROOT": str(self.sub)}):
            self.write_index()
            idle, actions = check()
            self.assertFalse(idle["tickerAlive"])
            self.assertNotIn("CHECK_DEVIN_SUB_TICKER", actions)
            self.write_run("PENDING")
            self.assertIn("CHECK_DEVIN_SUB_TICKER", check()[1])
            write_receipt(self.runtime, {**current_ticker(), "startTicks": 123})
            with patch.object(ensure, "_pid_alive_fast", side_effect=[True, False]) as probe:
                stale, actions = check()
                probe.assert_called_with(os.getpid(), expected_start_ticks=123)
                self.assertFalse(stale["tickerAlive"])
                self.assertIn("CHECK_DEVIN_SUB_TICKER", actions)
            with patch.object(ensure, "_pid_alive_fast", return_value=True):
                live, actions = check()
                self.assertTrue(live["tickerAlive"])
                self.assertEqual(live["tickerPid"], os.getpid())
                self.assertNotIn("CHECK_DEVIN_SUB_TICKER", actions)

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.tools = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {"AWX_TOOLS_ROOT": str(self.tools)}))
        os.environ.pop("DEVIN_SUB_ROOT", None)
        self.sub = self.tools / "devin-sub"
        self.runtime = install_ticker(self.sub)
        self.watch = install_dispatcher(self.tools) / "last-watch.json"
        write_receipt(self.watch, {"actions": []})
        self.runs = self.sub / "runs"
        self.runs.mkdir()

    def write_index(self, ids=()):
        write_receipt(self.sub / "active_index.json", {
            "version": 5, "ids": list(ids), "sig": self.runs.stat().st_mtime_ns,
        })

    def write_run(self, state, *, verifies=()):
        record = self.runs / "fixture-run" / "sub-run.json"
        write_receipt(record, {"id": "fixture-run", "state": state, "verifies": list(verifies)})
        self.write_index(["fixture-run"])
        return record

    def test_idle_clean_exit_is_healthy(self):
        self.write_index()
        row = ensure._check_devin_sub_receipt()
        self.assertEqual(row["status"], "healthy")
        self.assertEqual(row["detail"], "ticker-idle-clean")
        self.assertFalse(row["tickerProcessLive"])
        self.assertFalse(row["busyRunsPresent"])
        self.assertTrue(row["tickerOrchestrationPositive"])
        self.assertEqual(row["orchestrationSource"], "last-watch-json")

    def test_live_runtime_pid_is_healthy(self):
        pid = os.getpid()
        ticker = current_ticker()
        if os.name == "nt":
            ticker["pidStart"] = ensure._pid_start_ticks_fast(pid)
            self.assertIsNotNone(ticker["pidStart"])
        self.write_run("RUNNING")
        write_receipt(self.runtime, ticker)
        row = ensure._check_devin_sub_receipt()
        self.assertEqual(row["status"], "healthy")
        self.assertEqual(row["detail"], f"tickRuntimePid={pid};alive=true")

    def test_unindexed_small_queue_is_checked(self):
        self.assertEqual(ensure._check_devin_sub_receipt()["detail"], "ticker-idle-clean")
        self.write_run("PENDING")
        (self.sub / "active_index.json").unlink()
        row = ensure._check_devin_sub_receipt()
        self.assertEqual(row["status"], "down")
        self.assertTrue(row["busyRunsPresent"])

    def test_missing_runtime_with_busy_work_is_down(self):
        for state in ("RUNNING", "DISPATCHING", "PENDING"):
            with self.subTest(state=state):
                self.write_run(state)
                row = ensure._check_devin_sub_receipt()
                self.assertEqual(row["status"], "down")
                self.assertTrue(row["busyRunsPresent"])

    def test_dead_runtime_pid_with_busy_work_is_down(self):
        self.write_run("PENDING")
        write_receipt(self.runtime, {"pid": 12345})
        with patch.object(ensure, "_pid_alive_fast", return_value=False):
            row = ensure._check_devin_sub_receipt()
        self.assertEqual(row["status"], "down")
        self.assertEqual(row["detail"], "tickRuntimePid=12345;alive=false")

    def test_missing_ticker_script_is_down_even_with_live_pid(self):
        self.write_index()
        (self.sub / "devin_sub.py").unlink()
        for have_runtime in (False, True):
            with self.subTest(have_runtime=have_runtime):
                if have_runtime:
                    write_receipt(self.runtime, current_ticker())
                row = ensure._check_devin_sub_receipt()
                self.assertEqual(row["status"], "down")
                self.assertEqual(row["detail"], "devin-sub-script-missing")

    def test_idle_requires_positive_orchestration_and_current_index(self):
        self.write_index()
        for payload in ({"unrelated": True}, {"actions": []}):
            with self.subTest(payload=payload):
                write_receipt(self.watch, payload)
                if "actions" in payload:
                    stale = time.time() - ensure.LATEST_RECEIPT_MAX_AGE_SEC - 1
                    os.utime(self.watch, (stale, stale))
                self.assertEqual(ensure._check_devin_sub_receipt()["status"], "down")
        write_receipt(self.watch, {"actions": []})
        (self.runs / "unindexed-run").mkdir()
        self.assertEqual(ensure._check_devin_sub_receipt()["status"], "down")

    def test_idle_watch_must_be_within_post_boot_freshness_window(self):
        self.write_index()
        now = time.time()
        for age in (14 * 60, 16 * 60, -6 * 60):
            with self.subTest(watch_age_seconds=age):
                stamp = now - age
                os.utime(self.watch, (stamp, stamp))
                row = ensure._check_devin_sub_receipt()
                expected = "ticker-idle-clean" if age == 14 * 60 else "ticker-orchestration-unverified"
                self.assertEqual(row["detail"], expected)

    def test_active_replica_and_verifier_prevent_idle(self):
        record = self.write_run("DONE")
        write_receipt(record.with_suffix(".json.replica"), {
            "id": "fixture-run", "state": "DONE", "storageRevision": 1,
            "verifies": [{"state": "RUNNING"}],
        })
        row = ensure._check_devin_sub_receipt()
        self.assertEqual(row["status"], "down")
        self.assertTrue(row["busyRunsPresent"])

    def test_missing_config_or_malformed_runtime_cannot_prove_idle(self):
        self.write_index()
        (self.watch.parent / "dispatch.config.json").unlink()
        self.assertEqual(ensure._check_devin_sub_receipt()["detail"], "dispatcher-config-missing")
        install_dispatcher(self.tools)
        self.runtime.write_text("{", encoding="utf-8")
        self.assertEqual(ensure._check_devin_sub_receipt()["detail"], "tick-runtime-unreadable")


@pytest.mark.skipif(os.name != "nt", reason="Win32 process handle semantics")
def test_exited_process_with_retained_handle_is_down():
    with subprocess.Popen(
        [sys.executable, "-B", "-c", "import sys; sys.exit(259)"],
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as child:
        # Popen retains its handle until it is destroyed, even after wait().
        assert child.wait(timeout=10) == 259
        assert ensure._pid_alive_fast(child.pid) is False
        assert ensure._pid_start_ticks_fast(child.pid) is None


@pytest.mark.skipif(os.name != "nt", reason="Win32 FILETIME identity")
def test_live_pid_requires_matching_creation_ticks():
    pid = os.getpid()
    start = ensure._pid_start_ticks_fast(pid)
    assert start is not None
    assert ensure._pid_alive_fast(pid, expected_start_ticks=str(start)) is True
    assert ensure._pid_alive_fast(pid, expected_start_ticks=start + 1) is False
    assert ensure._pid_alive_fast(pid, expected_start_ticks=float(start)) is False


@pytest.mark.skipif(os.name != "nt", reason="Win32 creation time comparison")
def test_ticker_rejects_pid_reuse_in_legacy_kst_receipt(tools_root):
    path = install_ticker(tools_root / "devin-sub")
    write_receipt(path, {"pid": os.getpid(), "startedAt": "2000-01-01 00:00:00 KST"})

    row = ensure._check_devin_sub_receipt()
    assert row["status"] == "down"
    assert "pidReused=true" in row["detail"]


@pytest.mark.skipif(os.name != "nt", reason="Win32 FILETIME identity")
@pytest.mark.parametrize("field", ["pidStart", "startTicks"])
def test_ticker_compares_exact_creation_identity(tools_root, field):
    path = install_ticker(tools_root / "devin-sub")
    start = ensure._pid_start_ticks_fast(os.getpid())
    assert start is not None
    write_receipt(path, {**current_ticker(), field: start})
    assert ensure._check_devin_sub_receipt()["status"] == "healthy"

    write_receipt(path, {**current_ticker(), field: start + 1})
    row = ensure._check_devin_sub_receipt()
    assert row["status"] == "down"
    assert "pidReused=true" in row["detail"]


def test_ticker_uses_canonical_default_with_or_without_catalog(tools_root, monkeypatch):
    monkeypatch.delenv("AWX_TOOLS_ROOT")
    monkeypatch.setattr(ensure.Path, "home", lambda: tools_root)
    write_receipt(install_ticker(tools_root / "grokbot-tools" / "devin-sub"), current_ticker())
    assert ensure._check_devin_sub_receipt()["status"] == "healthy"

    catalog = Mock()
    catalog.devin_sub_root.return_value = tools_root / "other"
    monkeypatch.setattr(ensure, "recovery_catalog", catalog)
    assert ensure._check_devin_sub_receipt()["status"] == "healthy"


def test_explicit_ticker_root_wins_over_tools_default(tools_root, monkeypatch):
    write_receipt(install_ticker(tools_root / "devin-sub"), {"pid": "invalid"})
    override = tools_root / "override"
    write_receipt(install_ticker(override), current_ticker())
    monkeypatch.setenv("DEVIN_SUB_ROOT", f" {override} ")

    assert ensure._check_devin_sub_receipt()["status"] == "healthy"


def dispatcher_rows(root, now):
    specs = (
        ensure.FastServiceSpec("devin-dispatcher", "core-devin"),
        ensure.FastServiceSpec("devin-sub-ticker", "devin-sub-ticker"),
    )
    return ensure._evaluate_services(root, specs, 0.1, now)


def install_dispatcher(tools_root):
    dispatch = tools_root / "devin-dispatch"
    write_receipt(dispatch / "dispatch.config.json", {})
    (dispatch / "devin_dispatch.ps1").touch()
    return dispatch


def test_live_ticker_supersedes_cached_dispatcher_failure(tools_root, monkeypatch):
    install_dispatcher(tools_root)
    write_receipt(install_ticker(tools_root / "devin-sub"), current_ticker())
    write_receipt(tools_root / "var" / "post-boot-recovery" / "latest.json", {
        "stages": [{"name": "health", "detail": {"statuses": {"devin-dispatcher": "down"}}}],
    })
    probe = Mock(wraps=ensure._check_devin_sub_receipt)
    monkeypatch.setattr(ensure, "_check_devin_sub_receipt", probe)

    dispatcher, ticker = dispatcher_rows(tools_root, time.time())
    assert dispatcher["status"] == ticker["status"] == "healthy"
    assert "dispatcherConfig=ok" in dispatcher["detail"]
    probe.assert_called_once_with()


def test_fresh_dispatch_watch_is_independent_of_ticker(tools_root):
    watch = install_dispatcher(tools_root) / "last-watch.json"
    write_receipt(watch, {"actions": []})

    dispatcher, ticker = dispatcher_rows(tools_root, time.time())
    assert dispatcher["status"] == "healthy"
    assert dispatcher["detail"] == "dispatcher-watch-fresh"
    assert ticker["status"] == "down"


@pytest.mark.parametrize("watch_payload", [{"actions": []}, {"unrelated": True}])
def test_old_or_unrecognized_dispatch_watch_is_not_health_evidence(tools_root, watch_payload):
    watch = install_dispatcher(tools_root) / "last-watch.json"
    write_receipt(watch, watch_payload)
    now = time.time()
    if "actions" in watch_payload:
        stale = now - ensure.LATEST_RECEIPT_MAX_AGE_SEC - 1
        os.utime(watch, (stale, stale))

    dispatcher, ticker = dispatcher_rows(tools_root, now)
    assert dispatcher["status"] == ticker["status"] == "down"


def test_dispatcher_keeps_fresh_recovery_receipt_fallback(tools_root):
    write_receipt(tools_root / "var" / "post-boot-recovery" / "latest.json", {
        "stages": [{"name": "health", "detail": {"statuses": {"devin-dispatcher": "healthy"}}}],
    })

    dispatcher, ticker = dispatcher_rows(tools_root, time.time())
    assert dispatcher["status"] == "healthy"
    assert dispatcher["detail"] == "latest-health-healthy"
    assert ticker["status"] == "down"


def test_exited_ticker_returns_idle_healthy_when_no_busy_runs(tools_root, monkeypatch):
    sub = tools_root / "devin-sub"
    runtime = install_ticker(sub)
    watch = install_dispatcher(tools_root) / "last-watch.json"
    write_receipt(watch, {"actions": []})
    (sub / "runs").mkdir(parents=True, exist_ok=True)
    write_receipt(runtime, {"pid": 999999})
    monkeypatch.setattr(ensure, "_pid_alive_fast", lambda pid, expected_start_ticks=None: False)
    row = ensure._check_devin_sub_receipt()
    assert row["status"] == "healthy"
    assert row["detail"] == "ticker-idle-clean"


def test_equal_storage_revision_tie_detects_busy_replica(tools_root, monkeypatch):
    sub = tools_root / "devin-sub"
    runtime = install_ticker(sub)
    runs = sub / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    write_receipt(runtime, {"pid": 999999})
    run_dir = runs / "tie-run-1"
    write_receipt(run_dir / "sub-run.json", {"id": "tie-run-1", "state": "DONE", "storageRevision": 5})
    write_receipt(run_dir / "sub-run.json.replica", {"id": "tie-run-1", "state": "RUNNING", "storageRevision": 5})
    write_receipt(sub / "active_index.json", {"version": 5, "ids": ["tie-run-1"], "sig": runs.stat().st_mtime_ns})
    monkeypatch.setattr(ensure, "_pid_alive_fast", lambda pid, expected_start_ticks=None: False)
    row = ensure._check_devin_sub_receipt()
    assert row["status"] == "down"
    assert row["detail"] == "tickRuntimePid=999999;alive=false"
