#!/usr/bin/env python3
"""Sandbox tests for scripts/git_ship_concurrency.py.

Runs in temporary git repositories only: no network access and never the real
repo .git directory. Run: python -B scripts/test_git_ship_concurrency.py -v
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

spec = importlib.util.spec_from_file_location(
    "git_ship_concurrency", SCRIPTS / "git_ship_concurrency.py")
gsc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gsc)

import agent_scope_lease as scope  # noqa: E402

GIT = os.environ.get("AWX_GIT_EXE") or shutil.which("git")
FIXTURE_GIT_CONFIG = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}


def git(repo, *args, check=True):
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(FIXTURE_GIT_CONFIG)
    proc = subprocess.run(
        [GIT, "--no-optional-locks", "-C", str(repo)] + [str(a) for a in args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    if check and proc.returncode != 0:
        raise AssertionError(f"git {' '.join(map(str, args))} -> {proc.returncode}: {proc.stderr}")
    return proc


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def lock_marker(pid: int, start: int, token: str = "fixture") -> bytes:
    return gsc.LOCK_PREFIX + f"{int(pid)}:{int(start)}:{token}\n".encode("ascii")


@unittest.skipUnless(GIT, "git executable required")
class TempRepoCase(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="gitship-concurrency-")
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        config = mock.patch.dict(gsc.SAFE_ENV, FIXTURE_GIT_CONFIG)
        config.start()
        self.addCleanup(config.stop)
        git(self.repo, "init", "-b", "main", "--template=")
        (self.repo / ".git" / "hooks").mkdir(exist_ok=True)
        git(self.repo, "config", "user.email", "sandbox@example.invalid")
        git(self.repo, "config", "user.name", "sandbox")
        git(self.repo, "config", "commit.gpgsign", "false")
        git(self.repo, "config", "core.autocrlf", "false")
        self.write("base.txt", "base\n")
        git(self.repo, "add", "base.txt")
        git(self.repo, "commit", "-m", "initial")
        self.g = SimpleNamespace(exe=GIT)

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def hash_rel(self, rel):
        path = self.repo / rel
        return sha256_file(path) if path.is_file() else None

    def preimages(self, *paths):
        return {path: self.hash_rel(path) for path in paths}

    def head(self):
        return git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def stage_row(self, rel):
        return git(self.repo, "ls-files", "--stage", "--", rel).stdout.strip()

    def cached_names(self):
        out = git(self.repo, "diff", "--cached", "--name-only").stdout
        return [line for line in out.splitlines() if line]

    def index_bytes(self):
        index = self.repo / ".git" / "index"
        return index.read_bytes() if index.is_file() else None

    def commit_tracked_fixture(self):
        self.write("target.txt", "target base\n")
        self.write("foreign.txt", "foreign base\n")
        git(self.repo, "add", "target.txt", "foreign.txt")
        git(self.repo, "commit", "-m", "tracked fixture")


class ShipLockTests(TempRepoCase):
    def test_live_owner_blocks_second_instance_and_release_recovers(self):
        first = gsc.ShipLock(self.repo, timeout_s=0.2)
        first.acquire()
        try:
            self.assertTrue(first.acquired)
            second = gsc.ShipLock(self.repo, timeout_s=0.1)
            with mock.patch.object(gsc.time, "sleep") as sleep, self.assertRaises(gsc.ShipLockTimeout) as blocked:
                second.acquire()
            sleep.assert_not_called()
            self.assertEqual("same_process_duplicate", blocked.exception.category)
            self.assertEqual(gsc.SHIP_LOCK_REL, blocked.exception.lock_path)
            self.assertEqual(os.getpid(), blocked.exception.diagnostics["ownerPid"])
            self.assertEqual("same_process_duplicate", gsc.inspect_locks(self.repo)["category"])
            self.assertFalse(second.acquired)
        finally:
            first.release()

        owner = json.loads((self.repo / gsc.SHIP_LOCK_REL).read_text(encoding="utf-8"))
        self.assertEqual(owner["pid"], os.getpid())
        with gsc.ShipLock(self.repo, timeout_s=0.5) as third:
            self.assertTrue(third.acquired)
        self.assertFalse(third.acquired)

    def test_live_child_shiplock_blocks_and_dead_child_releases_os_lock(self):
        ready = self.tmp / "child-lock-ready"
        done = self.tmp / "child-lock-exit"
        module_path = SCRIPTS / "git_ship_concurrency.py"
        child_code = (
            "import importlib.util\n"
            "from pathlib import Path\n"
            "import os, time\n"
            f"spec = importlib.util.spec_from_file_location('gsc', {str(module_path)!r})\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            f"lock = mod.ShipLock({str(self.repo)!r}, timeout_s=2.0)\n"
            "lock.configure(stage='fixture-active').acquire()\n"
            f"Path({str(ready)!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
            f"done = Path({str(done)!r})\n"
            "deadline = time.monotonic() + 20\n"
            "while not done.exists() and time.monotonic() < deadline: time.sleep(0.03)\n"
            "os._exit(0)\n"
        )
        error_log = self.tmp / "child-lock-error.log"
        with error_log.open("w", encoding="utf-8") as errout:
            proc = subprocess.Popen(
                [sys.executable, "-B", "-c", child_code],
                stdout=subprocess.DEVNULL, stderr=errout)
        try:
            deadline = time.monotonic() + 10
            while not ready.is_file() and time.monotonic() < deadline and proc.poll() is None:
                time.sleep(0.03)
            if not ready.is_file():
                done.touch()
                proc.wait(timeout=10)
                detail = error_log.read_text(encoding="utf-8", errors="replace")
                self.fail(f"child ShipLock did not become ready: {detail}")

            owner_pid = int(ready.read_text(encoding="utf-8"))
            events = []
            contender = gsc.ShipLock(self.repo, timeout_s=0.15).configure(
                on_wait=events.append, wait_report_interval_s=0.03)
            sidecar = gsc.owner_sidecar_path(self.repo / gsc.SHIP_LOCK_REL)
            owner = json.loads(sidecar.read_bytes())
            daily_owner = json.loads(gsc.owner_sidecar_path(self.repo / gsc.DAILY_LOCK_REL).read_bytes())
            expected = ("active_owner", owner_pid, "fixture-active", owner["acquiredAtUtc"])
            inspected = gsc.inspect_locks(self.repo)
            self.assertEqual(expected, tuple(inspected[key]
                                            for key in ("category", "ownerPid", "ownerStage", "ownerAcquiredAtUtc")))
            with self.assertRaises(gsc.ShipLockTimeout) as blocked:
                contender.acquire()
            self.assertEqual(expected[0], blocked.exception.category)
            self.assertGreaterEqual(len(events), 2)
            self.assertGreater(events[-1]["waitedSeconds"], events[0]["waitedSeconds"])
            self.assertFalse(contender.acquired)

            done.touch()
            self.assertEqual(0, proc.wait(timeout=10))
            with gsc.ShipLock(self.repo, timeout_s=1.0) as after_death:
                self.assertTrue(after_death.acquired)
                self.assertEqual(after_death.recovered_orphans, [
                    {"lockPath": rel, "deadPid": owner_pid, "deadPidStart": row["pidStart"],
                     "acquiredAtUtc": row["acquiredAtUtc"], "previousStage": "fixture-active"}
                    for rel, row in ((gsc.SHIP_LOCK_REL, owner), (gsc.DAILY_LOCK_REL, daily_owner))
                ])
        finally:
            if proc.poll() is None:
                done.touch()
                proc.wait(timeout=10)

    def test_owner_sidecar_tracks_stage_heartbeat_and_release(self):
        lock = gsc.ShipLock(self.repo).configure(stage="scan", mode="fixture", agent="tester", command="check")
        with lock:
            for rel, handle in zip(gsc.LOCK_PATHS, lock.handles):
                self.assertFalse(os.get_inheritable(handle.fileno()))
                if os.name == "nt":
                    import msvcrt
                    self.assertFalse(os.get_handle_inheritable(msvcrt.get_osfhandle(handle.fileno())))
                path = gsc.owner_sidecar_path(self.repo / rel)
                acquired = json.loads(path.read_bytes())
                self.assertEqual(("scan", "fixture", "tester", "check", None), tuple(
                    acquired[key] for key in ("stage", "mode", "agent", "command", "releasedAtUtc")))
            lock.update_stage("push")
            pushing = json.loads(path.read_bytes())
            self.assertEqual(("push", acquired["acquiredAtUtc"]), (pushing["stage"], pushing["acquiredAtUtc"]))
            self.assertGreater(pushing["heartbeatAtUtc"], acquired["heartbeatAtUtc"])
        for rel in gsc.LOCK_PATHS:
            released = json.loads(gsc.owner_sidecar_path(self.repo / rel).read_bytes())
            self.assertEqual(("released", released["heartbeatAtUtc"]), (released["stage"], released["releasedAtUtc"]))
            self.assertGreaterEqual(released["releasedAtUtc"], pushing["heartbeatAtUtc"])
            self.assertIsNone(gsc.inspect_lock_state(self.repo, rel)["category"])

    @unittest.skipUnless(os.name == "nt", "requires Windows handle inheritance")
    def test_abrupt_owner_exit_releases_locks_with_inheritance_enabled_for_child(self):
        ready = self.tmp / "grandchild-ready"
        release = self.tmp / "grandchild-release"
        finished = self.tmp / "grandchild-finished"
        grandchild = (
            "from pathlib import Path\nimport os, sys, time\n"
            "ready, release, finished = map(Path, sys.argv[1:])\n"
            "ready.write_text(str(os.getpid()))\n"
            "deadline = time.monotonic() + 20\n"
            "while not release.exists() and time.monotonic() < deadline: time.sleep(.03)\n"
            "finished.touch()\n"
        )
        owner = (
            "import os, subprocess, sys\n"
            f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
            "import git_ship_concurrency as gsc\n"
            f"lock = gsc.ShipLock({str(self.repo)!r}).acquire()\n"
            "subprocess.Popen([sys.executable, '-B', '-c', sys.argv[1], *sys.argv[2:]], close_fds=False)\n"
            "os._exit(0)\n"
        )
        try:
            proc = subprocess.run([sys.executable, "-B", "-c", owner, grandchild, str(ready),
                                   str(release), str(finished)], timeout=15, check=True,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            deadline = time.monotonic() + 10
            while not ready.exists() and time.monotonic() < deadline:
                time.sleep(0.03)
            pid = int(ready.read_text())
            self.assertEqual("alive", gsc._pid_state(pid)[0])
            with gsc.ShipLock(self.repo, timeout_s=0.5) as after_exit:
                self.assertEqual(list(gsc.LOCK_PATHS), [r["lockPath"] for r in after_exit.recovered_orphans])
            self.assertEqual(0, proc.returncode)
        finally:
            release.touch()
            deadline = time.monotonic() + 10
            while not finished.exists() and time.monotonic() < deadline:
                time.sleep(0.03)

    def test_permission_failures_are_not_retried(self):
        denied = PermissionError("access")
        denied.winerror = 5
        directory = self.repo / gsc.SHIP_LOCK_REL
        directory.mkdir(parents=True)
        for exc in (denied, IsADirectoryError("directory"), PermissionError("acl")):
            with self.subTest(exc=exc), mock.patch.object(gsc, "_open_lock_file", side_effect=exc) as opened, \
                    mock.patch.object(gsc.time, "sleep") as sleep:
                self.assertEqual("permission_denied", gsc.inspect_lock_state(self.repo, gsc.SHIP_LOCK_REL)["category"])
                with self.assertRaises(gsc.GitConcurrencyError) as blocked:
                    gsc.ShipLock(self.repo, timeout_s=30).acquire()
                self.assertEqual("ship-lock-permission-denied", blocked.exception.reason)
                self.assertEqual("permission_denied", blocked.exception.details["diagnostics"]["category"])
                self.assertEqual(gsc.SHIP_LOCK_REL, blocked.exception.details["lockPath"])
                self.assertEqual(2, opened.call_count)
                sleep.assert_not_called()

    def test_dead_owner_with_continuous_sharing_violation_has_short_deadline(self):
        rel = gsc.SHIP_LOCK_REL
        self.write(rel + ".owner.json", json.dumps({"pid": 42, "pidStart": 100, "stage": "commit"}))
        contended = PermissionError("sharing")
        contended.winerror = 32
        for state, category, elapsed in ((("exited", None), "lingering_child_handle", 4.0),
                                         (("alive", 101), "lingering_child_handle", 4.0),
                                         (("unknown", None), "sharing_violation", 12.0)):
            now = [0.0]
            clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
            with self.subTest(state=state), mock.patch.object(gsc, "_pid_state", return_value=state), \
                    mock.patch.object(gsc, "time", clock), mock.patch.object(gsc, "_open_lock_file", side_effect=contended):
                with self.assertRaises(gsc.ShipLockTimeout) as blocked:
                    gsc.ShipLock(self.repo, timeout_s=12).acquire()
                self.assertEqual((rel, category), (blocked.exception.lock_path, blocked.exception.category))
                self.assertEqual(elapsed, blocked.exception.diagnostics["waitedSeconds"])

    def test_orphan_classifier_requires_proof_and_reads_legacy_lock(self):
        rel = gsc.SHIP_LOCK_REL
        owner = {"pid": os.getpid() + 1, "pidStart": 123, "stage": "push", "acquiredAtUtc": "fixture"}
        for state, released, orphan in ((("alive", 123), None, False), (("unknown", None), None, False),
                                        (("exited", None), "released", False), (("alive", 124), None, True)):
            with self.subTest(state=state, released=released):
                self.write(rel, json.dumps({**owner, "releasedAtUtc": released}))
                gsc.owner_sidecar_path(self.repo / rel).unlink(missing_ok=True)
                with mock.patch.object(gsc, "_pid_state", return_value=state):
                    self.assertEqual("orphan_lock" if orphan else None, gsc.inspect_locks(self.repo)["category"])
                    with gsc.ShipLock(self.repo) as lock:
                        self.assertEqual(orphan, bool(lock.recovered_orphans))
                        if orphan:
                            self.assertEqual("push", lock.recovered_orphans[0]["previousStage"])

    def test_reentrant_acquire_eio_and_missing_lock_orphan_safety(self):
        import errno
        rel = gsc.SHIP_LOCK_REL
        sidecar = gsc.owner_sidecar_path(self.repo / rel)
        self.write(rel + ".owner.json", json.dumps({"pid": os.getpid() + 1, "pidStart": 123, "stage": "scan"}))
        (self.repo / rel).unlink(missing_ok=True)
        with mock.patch.object(gsc, "_pid_state", return_value=("exited", None)):
            self.assertIsNone(gsc.inspect_lock_state(self.repo, rel)["category"])

        self.write(rel, json.dumps({"pid": os.getpid() + 1, "pidStart": 123, "stage": "legacy"}))
        self.write(rel + ".owner.json", "{corrupt")
        with mock.patch.object(gsc, "_pid_state", return_value=("exited", None)):
            self.assertIsNone(gsc.inspect_lock_state(self.repo, rel)["category"])
        sidecar.unlink(missing_ok=True)

        with mock.patch.object(gsc, "_lock_one_byte", side_effect=OSError(errno.EIO, "io failure")):
            with self.assertRaises(OSError) as io_err:
                gsc.inspect_lock_state(self.repo, rel)
            self.assertEqual(errno.EIO, io_err.exception.errno)

        with gsc.ShipLock(self.repo) as lock:
            with self.assertRaises(gsc.ShipLockTimeout) as nested:
                with lock:
                    pass
            self.assertEqual("same_process_duplicate", nested.exception.category)
            self.assertEqual(2, len(lock.handles))
            lock._acquiring = True
            try:
                with self.assertRaises(gsc.ShipLockTimeout) as reentrant:
                    lock.acquire()
                self.assertEqual("same_process_duplicate", reentrant.exception.category)
                self.assertEqual(2, len(lock.handles))
                key = (gsc._lock_root_key(self.repo), gsc.DAILY_LOCK_REL)
                self.assertEqual(os.getpid(), gsc._PROCESS_ACTIVE_LOCKS.get(key))
            finally:
                lock._acquiring = False

    def test_live_index_lock_survives_but_dead_pid_lock_is_reaped(self):
        lock = self.repo / ".git" / "index.lock"
        replacement = lock_marker(os.getpid(), gsc._current_process_start() or 0, "replacement")

        live = lock_marker(os.getpid(), gsc._current_process_start() or 0, "live")
        lock.write_bytes(live)
        self.assertFalse(gsc._acquire_index_lock(lock, replacement, None, 0, 0))
        self.assertEqual(lock.read_bytes(), live)

        with subprocess.Popen(
            [sys.executable, "-c", "pass"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ) as child:
            try:
                self.assertEqual(child.wait(timeout=10), 0)
            except subprocess.TimeoutExpired:
                child.kill()
                raise
        dead = lock_marker(child.pid, 0, "dead")
        lock.write_bytes(dead)
        self.assertTrue(gsc._acquire_index_lock(lock, replacement, None, 0, 0))
        self.assertEqual(lock.read_bytes(), replacement)
        lock.unlink()


class OwnershipSeparationTests(TempRepoCase):
    def test_live_coordinator_fence_exposes_owner_and_polls_until_clear(self):
        import central_exec_coordinator as coord
        auth = {**coord._entry("fixture-writer", os.getpid(), 60, coord.utc_now()), "fenceWriters": True}
        store = coord.Store(self.repo / "var" / "central-coord")
        with store.mutex():
            state = store.load()
            state["portAuth"] = auth
            store.save(state)
        with mock.patch.dict(os.environ, {"AWX_SCOPE_FAST_STATUS": "1"}):
            fenced = gsc.load_unified_ownership(self.repo)
        self.assertFalse(fenced["ok"])
        self.assertTrue(fenced["writerFence"])
        self.assertEqual("coordinator-writer-fence", fenced["state"])
        self.assertEqual({"pid": os.getpid(), "worker": "fixture-writer",
                          "pidStart": auth["pidStart"], "hostHash": auth["hostHash"],
                          "acquiredAtUtc": auth["acquiredAt"], "expiresAtUtc": auth["expiresAt"]},
                         fenced["fenceOwner"])
        available = {"ok": True}
        probe = mock.Mock(side_effect=[fenced, fenced, available])
        on_wait = mock.Mock()
        with mock.patch.object(gsc.time, "sleep") as sleep:
            self.assertIs(available, gsc.wait_for_ownership(self.repo, probe, poll_s=0.25, on_wait=on_wait))
        self.assertEqual([mock.call(fenced)] * 2, on_wait.call_args_list)
        self.assertEqual([mock.call(0.25)] * 2, sleep.call_args_list)
        self.assertEqual([mock.call(self.repo)] * 3, probe.call_args_list)

    def test_ownership_wait_skips_nonlive_or_unrelated_fences_and_honors_deadline(self):
        local_host = gsc._machine_host_hash()
        fence = {"ok": False, "state": "coordinator-writer-fence",
                 "fenceOwner": {"pid": 42, "hostHash": local_host, "pidStart": 100}}
        for own, state, timeout in ((fence, "exited", 30), (fence, "unknown", 30), (fence, "alive", 0),
                                    ({**fence, "fenceOwner": None}, "alive", 30),
                                    ({**fence, "state": "other-failure"}, "alive", 30),
                                    ({**fence, "fenceOwner": {"pid": 42}}, "alive", 30),
                                    ({**fence, "fenceOwner": {"pid": 42, "hostHash": local_host}}, "alive", 30),
                                    ({**fence, "fenceOwner": {"pid": 42, "hostHash": "foreign-host", "pidStart": 100}}, "alive", 30),
                                    ({**fence, "fenceOwner": {"pid": 42, "hostHash": local_host, "pidStart": 999}}, "alive", 30)):
            with self.subTest(own=own, state=state), mock.patch.object(gsc, "_pid_state", return_value=(state, 100)), \
                    mock.patch.object(gsc.time, "sleep") as sleep:
                probe = mock.Mock(return_value=own)
                self.assertIs(own, gsc.wait_for_ownership(self.repo, probe, timeout_s=timeout))
                probe.assert_called_once_with(self.repo)
                sleep.assert_not_called()
        probe = mock.Mock(return_value=fence)
        on_wait = mock.Mock()
        with mock.patch.object(gsc, "_pid_state", return_value=("alive", 100)), \
                mock.patch.object(gsc.time, "monotonic", side_effect=[0, 0, 0.5]), \
                mock.patch.object(gsc.time, "sleep") as sleep:
            self.assertIs(fence, gsc.wait_for_ownership(self.repo, probe, timeout_s=0.5, poll_s=2, on_wait=on_wait))
        sleep.assert_called_once_with(0.5)
        on_wait.assert_called_once_with(fence)
        self.assertEqual(2, probe.call_count)

    def write_lease(self, task_id, topic, agent, targets):
        lease_id = hashlib.sha256(topic.encode("utf-8")).hexdigest()[:32]
        lease = {
            "schemaVersion": "awx.source_edit_session.lease.v1",
            "leaseId": lease_id,
            "taskIdHash": hashlib.sha256(task_id.encode("utf-8")).hexdigest(),
            "ownerId": f"{agent}-owner",
            "role": "desktop",
            "expiresAtUtc": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            "targetPaths": targets,
        }
        self.write(f"__patch_drop__/source-edit-locks/{topic}.lock/lease.json", json.dumps(lease))
        return lease_id

    def write_claim(self, task_id, topic, agent, targets, lease_id=None):
        claim = {
            "schemaVersion": scope.CLAIM_SCHEMA,
            "taskId": task_id,
            "agent": agent,
            "ownerId": f"{agent}-owner",
            "topic": topic,
            "targets": [{"path": path, "sha256": None} for path in targets],
            "reservePaths": [],
            "features": [],
            "regions": [],
            "released": False,
            "claimedAtUtc": datetime.now(timezone.utc).isoformat(),
        }
        if lease_id is not None:
            claim["leaseId"] = lease_id
        self.write(scope.claim_ref(task_id, topic), json.dumps(claim))

    def central_claim(self, claim_id, worker, paths, task_id=None):
        now = datetime.now(timezone.utc)
        row = {
            "id": claim_id,
            "worker": worker,
            "paths": paths,
            "generation": 1,
            "acquiredAt": now.isoformat(),
            "expiresAt": (now + timedelta(minutes=5)).isoformat(),
        }
        if task_id:
            row["taskId"] = task_id
        return row

    def test_active_lease_scope_claim_and_coordinator_claim_stay_separate(self):
        task_id = "task-mine"
        agent = "devin"
        self.write_lease("foreign-task", "foreign-lease", "other-agent", ["lease-only.txt"])
        own_lease = self.write_lease(task_id, "own-topic", agent, ["owned-lease.txt"])
        self.write_claim("foreign-task", "scope-foreign", "other-agent", ["scope-only.txt"])
        self.write_claim(task_id, "own-topic", agent, ["owned-lease.txt"], lease_id=own_lease)

        central = {
            "schemaVersion": "awx.central-exec-coordinator.v1",
            "claims": [
                self.central_claim("coord-foreign", "other-agent", ["coord-only.txt"]),
                self.central_claim("coord-own", agent, ["coord-owned.txt"], task_id=task_id),
            ],
            "verifyQueue": [],
            "portAuth": None,
        }
        self.write("var/central-coord/state.json", json.dumps(central))

        with mock.patch.dict(os.environ, {"AWX_SCOPE_FAST_STATUS": "1"}):
            view = gsc.load_unified_ownership(self.repo, task_id=task_id, agent=agent)

        self.assertTrue(view["ok"], view)
        self.assertEqual(view["leaseCounts"]["active"], 2)
        self.assertEqual(view["foreignLeasePaths"], ["lease-only.txt"])
        self.assertEqual(view["foreignScopeClaimPaths"], ["scope-only.txt"])
        self.assertEqual(view["foreignCoordinatorClaimPaths"], ["coord-only.txt"])
        self.assertEqual(view["ownedLeaseTopics"], ["own-topic"])
        self.assertNotIn("owned-lease.txt", view["blockedPaths"])
        self.assertNotIn("coord-owned.txt", view["blockedPaths"])
        self.assertEqual(view["blockedPaths"], ["coord-only.txt", "lease-only.txt", "scope-only.txt"])


class IsolatedIndexTests(TempRepoCase):
    def test_fixture_git_ignores_ambient_repository_and_index(self):
        ambient_git = self.tmp / "ambient.git"
        ambient_index = self.tmp / "ambient-index"
        self.write("selected.txt", "selected worktree\n")
        with mock.patch.dict(os.environ, {
            "GIT_DIR": str(ambient_git),
            "GIT_WORK_TREE": str(self.tmp),
            "GIT_INDEX_FILE": str(ambient_index),
        }):
            git(self.repo, "add", "selected.txt")
        self.assertEqual(self.cached_names(), ["selected.txt"])
        self.assertFalse(ambient_git.exists())
        self.assertFalse(ambient_index.exists())

    def test_scan_uses_private_index_and_does_not_pollute_shared_index(self):
        self.write("foreign.txt", "foreign staged\n")
        git(self.repo, "add", "foreign.txt")
        foreign_before = self.stage_row("foreign.txt")
        index_before = self.index_bytes()
        self.write("selected.txt", "selected worktree\n")

        result = gsc.scan_in_isolated_index(self.g, self.repo, ["selected.txt"])

        self.assertTrue(result["ok"], result)
        self.assertTrue(result["isolatedIndex"])
        self.assertIs(result["sharedIndexTouched"], False)
        self.assertEqual(result["stagedPaths"], ["selected.txt"])
        self.assertEqual(self.index_bytes(), index_before)
        self.assertEqual(self.stage_row("foreign.txt"), foreign_before)
        missing = git(self.repo, "ls-files", "--error-unmatch", "selected.txt", check=False)
        self.assertNotEqual(missing.returncode, 0)
        self.assertFalse((self.repo / ".git" / "index.lock").exists())

    def test_isolated_staged_guard_fails_closed_on_missing_bad_exit_null_finding_and_surrogate(self):
        import git_ship as ship
        index_file = self.tmp / "unused-index"
        path = "docs/clean.md"
        path_hash = hashlib.sha256(path.encode("utf-8")).hexdigest()

        with self.assertRaises(gsc.GitConcurrencyError) as err_enc:
            gsc._run_isolated_staged_guard(self.g, self.repo, index_file, ["docs/\udcff.md"])
        self.assertEqual("isolated-guard-path-unencodable", err_enc.exception.reason)

        with mock.patch.object(ship, "GUARD_SCRIPT", self.tmp / "missing_guard.py"):
            with self.assertRaises(gsc.GitConcurrencyError) as err_missing:
                gsc._run_isolated_staged_guard(self.g, self.repo, index_file, [path])
            self.assertEqual("isolated-guard-missing", err_missing.exception.reason)

        schema = "awx.git-staged-scan.v1"
        hit = {"pathHash": path_hash, "rule": "provider-key"}
        bad_cases = (
            (1, '{"ok": true}', "isolated-guard-failed"),
            (2, json.dumps({"schema": schema, "ok": False, "findings": [hit], "reason": "spoof"}), "isolated-guard-failed"),
            (0, json.dumps({"schema": schema, "ok": False, "findings": []}), "isolated-guard-output-unreadable"),
            (0, json.dumps({"schema": schema, "ok": True, "findings": None}), "isolated-guard-output-unreadable"),
            (0, json.dumps({"schema": schema, "ok": True}), "isolated-guard-output-unreadable"),
            (0, json.dumps({"schema": "wrong", "ok": True, "findings": []}), "isolated-guard-output-unreadable"),
            (0, json.dumps({"ok": True, "findings": []}), "isolated-guard-output-unreadable"),
            (1, json.dumps({"schema": schema, "ok": False, "findings": [None]}), "isolated-guard-output-unreadable"),
            (1, json.dumps({"schema": schema, "findings": [hit]}), "isolated-guard-output-unreadable"),
            (1, json.dumps({"schema": schema, "ok": "false", "findings": [hit]}), "isolated-guard-output-unreadable"),
            (1, json.dumps({"schema": schema, "ok": False, "findings": [{"pathHash": "", "rule": "x"}]}), "isolated-guard-path-unresolved"),
            (1, json.dumps({"schema": schema, "ok": False, "findings": [{"pathHash": 12, "rule": "x"}]}), "isolated-guard-path-unresolved"),
            (1, json.dumps({"schema": schema, "ok": False, "findings": [{"pathHash": "0" * 64, "rule": "x"}]}), "isolated-guard-path-unresolved"),
            (1, json.dumps({"schema": schema, "ok": False, "findings": [{"pathHash": path_hash, "rule": " "}]}), "isolated-guard-output-unreadable"),
            (1, json.dumps({"schema": schema, "ok": False, "findings": [{"pathHash": path_hash, "rule": 12}]}), "isolated-guard-output-unreadable"),
            (1, json.dumps({"schema": schema, "ok": False, "findings": [{"pathHash": path_hash, "rule": {"v": 1}}]}), "isolated-guard-output-unreadable"),
        )
        for rc, out_text, expected_reason in bad_cases:
            with self.subTest(rc=rc, out=out_text):
                fake_proc = SimpleNamespace(returncode=rc, stdout=out_text, stderr="")
                with mock.patch.object(gsc.subprocess, "run", return_value=fake_proc):
                    with self.assertRaises(gsc.GitConcurrencyError) as err:
                        gsc._run_isolated_staged_guard(self.g, self.repo, index_file, [path])
                    self.assertEqual(expected_reason, err.exception.reason)

        self.write("docs/clean.md", "clean work\n")
        fake_bad = SimpleNamespace(returncode=1, stdout=json.dumps({"schema": schema, "ok": False, "findings": [None]}), stderr="")
        real_run = gsc.subprocess.run

        def only_guard_bad(cmd, *args, **kwargs):
            if any("git_staged_guard" in str(part) for part in cmd):
                return fake_bad
            return real_run(cmd, *args, **kwargs)

        with mock.patch.object(gsc.subprocess, "run", side_effect=only_guard_bad):
            wrapped = gsc.scan_in_isolated_index(self.g, self.repo, [path])
        self.assertFalse(wrapped["ok"])
        self.assertEqual("isolated-guard-output-unreadable", wrapped["reason"])


class SafeCommitTests(TempRepoCase):
    def test_foreign_staging_preserved_on_commit_success(self):
        self.commit_tracked_fixture()
        self.write("foreign.txt", "foreign staged v2\n")
        git(self.repo, "add", "foreign.txt")
        foreign_before = self.stage_row("foreign.txt")
        self.write("target.txt", "target committed v2\n")
        pre = self.preimages("target.txt")
        before_head = self.head()

        result = gsc.safe_commit_paths(
            self.g, self.repo, ["target.txt"], pre, "commit target", wait_s=0.01)

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["outcome"], "committed")
        self.assertTrue(result["foreignStagingPreserved"])
        self.assertNotEqual(self.head(), before_head)
        self.assertEqual(self.stage_row("foreign.txt"), foreign_before)
        self.assertEqual(self.cached_names(), ["foreign.txt"])
        self.assertEqual(git(self.repo, "show", "HEAD:foreign.txt").stdout, "foreign base\n")
        committed = git(self.repo, "show", "HEAD:target.txt").stdout
        self.assertEqual(committed, "target committed v2\n")

    def test_foreign_staging_preserved_on_hook_failure(self):
        self.commit_tracked_fixture()
        hooks = self.repo / ".git" / "hooks"
        hook = hooks / "pre-commit"
        hook.write_bytes(b"#!/bin/sh\necho fixture hook failure >&2\nexit 1\n")
        hook.chmod(0o755)

        self.write("foreign.txt", "foreign staged hook\n")
        git(self.repo, "add", "foreign.txt")
        foreign_before = self.stage_row("foreign.txt")
        index_before = self.index_bytes()
        self.write("target.txt", "target must not commit\n")
        pre = self.preimages("target.txt")
        before_head = self.head()

        result = gsc.safe_commit_paths(
            self.g, self.repo, ["target.txt"], pre, "must fail", wait_s=0.01)

        self.assertFalse(result["ok"], result)
        self.assertEqual(result["deferred"], "commit-failed", result)
        self.assertIn("fixture hook failure", result.get("detail", ""))
        self.assertIsNone(result["committed"])
        self.assertEqual(self.head(), before_head)
        self.assertEqual(self.index_bytes(), index_before)
        self.assertEqual(self.stage_row("foreign.txt"), foreign_before)
        self.assertEqual(self.cached_names(), ["foreign.txt"])
        self.assertFalse((self.repo / ".git" / "index.lock").exists())

    def test_toctou_mid_commit_deferral_leaves_head_and_shared_index_untouched(self):
        self.commit_tracked_fixture()
        self.write("target.txt", "target stable\n")
        pre = self.preimages("target.txt")
        before_head = self.head()
        index_before = self.index_bytes()
        prepare_candidate = gsc._prepare_candidate

        def stage_then_change(g, root, index_file, old_head, paths):
            entries = prepare_candidate(g, root, index_file, old_head, paths)
            self.assertIn(b"target.txt", entries)
            self.write("target.txt", "target drifted mid-commit\n")
            return entries

        with mock.patch.object(gsc, "_prepare_candidate", side_effect=stage_then_change) as stage:
            result = gsc.safe_commit_paths(
                self.g, self.repo, ["target.txt"], pre, "must defer", wait_s=0.01)

        stage.assert_called_once()
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["outcome"], "deferred")
        self.assertEqual(result["deferred"], "toctou-changed")
        self.assertEqual(result["deferredPaths"], ["target.txt"])
        self.assertEqual(self.head(), before_head)
        self.assertEqual(self.index_bytes(), index_before)
        self.assertEqual(self.cached_names(), [])
        self.assertFalse((self.repo / ".git" / "index.lock").exists())

    def test_untracked_modified_and_deleted_paths_commit_together(self):
        self.write("mod.txt", "original\n")
        self.write("del.txt", "delete me\n")
        git(self.repo, "add", "mod.txt", "del.txt")
        git(self.repo, "commit", "-m", "fixture")

        self.write("mod.txt", "modified\n")
        self.write("new.txt", "new file\n")
        (self.repo / "del.txt").unlink()
        paths = ["new.txt", "mod.txt", "del.txt"]
        pre = self.preimages(*paths)
        before_head = self.head()

        result = gsc.safe_commit_paths(
            self.g, self.repo, paths, pre, "mixed path commit", wait_s=0.01)

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(set(result["committedPaths"]), set(paths))
        self.assertNotEqual(self.head(), before_head)
        changes = {}
        for line in git(self.repo, "diff-tree", "--no-commit-id", "--name-status", "-r", "HEAD").stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                changes[parts[1]] = parts[0]
        self.assertEqual(changes, {"del.txt": "D", "mod.txt": "M", "new.txt": "A"})
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout, "")

    def test_post_commit_replace_failure_cleans_lock_and_records_sha(self):
        self.commit_tracked_fixture()
        self.write("target.txt", "target commit replace fail\n")
        pre = self.preimages("target.txt")
        before_head = self.head()
        index_before = self.index_bytes()

        def fail_replace(src, dst):
            if Path(dst) == self.repo / ".git" / "index":
                raise PermissionError("simulated shared index lock")
            return os.replace(src, dst)

        with mock.patch.object(gsc.os, "replace", side_effect=fail_replace):
            result = gsc.safe_commit_paths(
                self.g, self.repo, ["target.txt"], pre, "replace fails", wait_s=0.01)

        after_head = self.head()
        self.assertFalse(result["ok"], result)
        self.assertNotEqual(after_head, before_head)
        self.assertEqual(result["committed"], after_head)
        self.assertEqual(result["commit"], after_head)
        self.assertEqual(result["sha"], after_head)
        self.assertEqual(result["outcome"], "commit-recorded-needs-reconciliation")
        self.assertEqual(result["deferred"], "index-publication-failed")
        self.assertEqual(self.index_bytes(), index_before)
        self.assertFalse((self.repo / ".git" / "index.lock").exists())

    def test_partial_lock_write_failure_unlinks_lock_and_records_sha(self):
        self.commit_tracked_fixture()
        self.write("target.txt", "partial lock write\n")
        pre = self.preimages("target.txt")
        before_head = self.head()
        index_before = self.index_bytes()
        orig_open = Path.open

        class FailingLockWriter:
            def __init__(self, inner):
                self._inner = inner

            def write(self, data):
                self._inner.write(data[:4])
                self._inner.flush()
                raise OSError("simulated disk full during lock publication")

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return self._inner.__exit__(exc_type, exc, tb)

        def broken_open(path_obj, mode="r", *a, **kw):
            handle = orig_open(path_obj, mode, *a, **kw)
            if path_obj == self.repo / ".git" / "index.lock" and mode == "wb":
                return FailingLockWriter(handle)
            return handle

        with mock.patch.object(Path, "open", autospec=True, side_effect=broken_open):
            result = gsc.safe_commit_paths(
                self.g, self.repo, ["target.txt"], pre, "partial lock fail", wait_s=0.01)

        after_head = self.head()
        self.assertFalse(result["ok"], result)
        self.assertNotEqual(after_head, before_head)
        self.assertEqual(result["committed"], after_head)
        self.assertEqual(result["outcome"], "commit-recorded-needs-reconciliation")
        self.assertEqual(result["deferred"], "index-publication-failed")
        self.assertEqual(self.index_bytes(), index_before)
        self.assertFalse((self.repo / ".git" / "index.lock").exists())

    def test_tempdir_cleanup_error_after_publication_keeps_committed_ok(self):
        self.commit_tracked_fixture()
        self.write("target.txt", "cleanup fail after publish\n")
        pre = self.preimages("target.txt")
        orig_tempdir = gsc.tempfile.TemporaryDirectory

        class StickyTempDir:
            def __init__(self, *a, **kw):
                self._inner = orig_tempdir(*a, **kw)
                self.name = self._inner.name

            def __enter__(self):
                return self._inner.__enter__()

            def __exit__(self, exc_type, exc, tb):
                self._inner.__exit__(exc_type, exc, tb)
                if exc_type is None:
                    raise PermissionError("simulated temp dir cleanup lock")
                return False

        with mock.patch.object(gsc.tempfile, "TemporaryDirectory", StickyTempDir):
            result = gsc.safe_commit_paths(
                self.g, self.repo, ["target.txt"], pre, "temp cleanup error", wait_s=0.01)

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(result["committed"], self.head())
        self.assertIsNone(result["deferred"])

    def test_pre_lock_git_dir_failures_return_clean_deferred_dict(self):
        self.commit_tracked_fixture()
        self.write("a.txt", "changed\n")
        pre = self.preimages("a.txt")
        for exc in (
            gsc.GitConcurrencyError("git-dir-unavailable"),
            OSError("io"),
            ValueError("bad"),
        ):
            with self.subTest(exc=type(exc).__name__):
                with mock.patch.object(gsc, "_git_dir", side_effect=exc):
                    result = gsc.safe_commit_paths(
                        self.g,
                        self.repo,
                        ["a.txt"],
                        pre,
                        "test pre-lock failure",
                    )
                self.assertFalse(result["ok"], result)
                self.assertIsNone(result["committed"])
                self.assertIn("outcome", result)
                self.assertIn("deferred", result)


if __name__ == "__main__":
    unittest.main()
