"""Regression tests for the session probe's local process and receipt evidence."""
from datetime import datetime, timezone
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest.mock import Mock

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
    path = tools_root / "devin-sub" / "tick-runtime.json"
    write_receipt(path, {"pid": os.getpid(), "startedAt": "2000-01-01 00:00:00 KST"})

    row = ensure._check_devin_sub_receipt()
    assert row["status"] == "down"
    assert "pidReused=true" in row["detail"]


@pytest.mark.skipif(os.name != "nt", reason="Win32 FILETIME identity")
@pytest.mark.parametrize("field", ["pidStart", "startTicks"])
def test_ticker_compares_exact_creation_identity(tools_root, field):
    path = tools_root / "devin-sub" / "tick-runtime.json"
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
    write_receipt(tools_root / "grokbot-tools" / "devin-sub" / "tick-runtime.json", current_ticker())
    assert ensure._check_devin_sub_receipt()["status"] == "healthy"

    catalog = Mock()
    catalog.devin_sub_root.return_value = tools_root / "other"
    monkeypatch.setattr(ensure, "recovery_catalog", catalog)
    assert ensure._check_devin_sub_receipt()["status"] == "healthy"


def test_explicit_ticker_root_wins_over_tools_default(tools_root, monkeypatch):
    write_receipt(tools_root / "devin-sub" / "tick-runtime.json", {"pid": "invalid"})
    override = tools_root / "override"
    write_receipt(override / "tick-runtime.json", current_ticker())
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
    write_receipt(tools_root / "devin-sub" / "tick-runtime.json", current_ticker())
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
