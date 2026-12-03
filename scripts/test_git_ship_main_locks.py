#!/usr/bin/env python3
"""Lock-decoupling, active-coordinator, partial-ship, and race reproduction tests for Git-Ship-Main."""
from __future__ import annotations

import json, os, subprocess, sys, threading, time, unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import central_exec_coordinator as coordinator  # noqa: E402
import git_ship_concurrency as concurrency, git_ship_easy as easy  # noqa: E402
import git_ship_main as ship_main, git_ship_main_merge as main_merge, git_ship_main_source as main_source  # noqa: E402
import test_git_ship_main as base_suite  # noqa: E402

SOURCE_BRANCH = base_suite.SOURCE_BRANCH
_BASE_TEST_NAMES = {name for name in dir(base_suite.GitShipMainE2ETest) if name.startswith("test_")}


class _FixtureBase(base_suite.GitShipMainE2ETest):
    pass


for _inherited in _BASE_TEST_NAMES:
    setattr(_FixtureBase, _inherited, None)


class GitShipMainLockDecouplingTest(_FixtureBase):
    def _activate_live_coordinator_writer_fence(self, worker: str = "chat-patch-verify-main") -> None:
        store = coordinator.Store(self.repo / "var/central-coord")
        with store.mutex():
            doc = store.load()
            entry = coordinator._entry(worker, os.getpid(), 3000, coordinator.utc_now())
            entry["fenceWriters"] = True
            doc["portAuth"] = entry
            store.save(doc)

    def _add_active_devin_claim(self, rel_path: str, worker: str = "devin-swe21-w04") -> None:
        store = coordinator.Store(self.repo / "var/central-coord")
        with store.mutex():
            doc = store.load()
            entry = coordinator._entry(worker, os.getpid(), 600, coordinator.utc_now())
            entry["paths"] = [rel_path]
            doc["claims"].append(entry)
            store.save(doc)

    def test_active_coordinator_writer_fence_and_devin_claim_partial_ship_zero_wait(self):
        self._activate_live_coordinator_writer_fence()
        self.run_main(expected=easy.git_ship.EXIT_POLICY,
                      env_check_fn=lambda *_a, **_k: {"ok": False, "issues": [{"code": "HOOKS_MISSING", "remediation": "fix"}]})
        early_rec = self.main_receipt()
        self.assertEqual(("env", self.dev_initial, self.main_initial),
                         (early_rec["failedStep"], early_rec["localSha"], early_rec["remoteSha"]))

        started = time.monotonic()
        unapproved = self.run_main(expected=easy.git_ship.EXIT_POLICY)
        self.assertLess(time.monotonic() - started, 8.0)
        self.assertNotIn("[대기] 코디네이터", unapproved)
        gate_rec = self.main_receipt()
        self.assertEqual(("initial-approval", True, self.dev_initial, gate_rec["candidateOid"], self.main_initial),
                         (gate_rec["failedStep"], gate_rec["scopeInspected"], gate_rec["sourceSha"], gate_rec["localSha"], gate_rec["remoteSha"]))

        self._add_active_devin_claim("main/java/DevinWip.java")
        self.write("main/java/DevinWip.java", "class DevinWip { /* editing */ }\n")
        self.write("docs/unclaimed_ready.md", "ready while coordinator + devin run\n")

        t0 = time.monotonic()
        rendered = self.run_main(expected=0, approve_initial=True)
        self.assertLess(time.monotonic() - t0, 15.0)
        self.assertEqual((0, 1), (rendered.count("[대기] 코디네이터"), rendered.count("코디네이터 작업(PID")))
        self.assertIn("부분 반영 완료", rendered)
        self.assertIn("main/java/DevinWip.java", rendered)

        new_main = self.remote_sha("main")
        main_files = self.git(self.remote, "ls-tree", "-r", "--name-only", new_main).splitlines()
        self.assertTrue("docs/unclaimed_ready.md" in main_files and "main/java/DevinWip.java" not in main_files)
        self.assertEqual("class DevinWip { /* editing */ }\n", (self.repo / "main/java/DevinWip.java").read_text("utf-8"))
        rec = self.main_receipt()
        self.assertTrue(rec["partialShip"] and rec["pushed"] and rec["verified"])
        self.assertEqual((new_main, self.remote_tree("main")),
                         (rec["verification"]["remoteCommitSha"], rec["verification"]["remoteTreeSha"]))

    def test_busy_ship_lock_and_index_lock_still_ship_confirmed_snapshots(self):
        self.run_main(expected=0, approve_initial=True)
        self.write("docs/local_only_while_ship_locked.md", "local commit only when ship.lock held\n")
        local_only_sha = self.commit_all(self.repo, "feat: local commit ahead of synced origin", "docs/local_only_while_ship_locked.md")
        self.write("docs/wip_while_locked.md", "dirty worktree file while ship.lock held\n")

        holder_code = (
            "import sys, time; sys.path.insert(0, sys.argv[1]); import git_ship_concurrency as c; "
            "l = c.ShipLock(sys.argv[2], timeout_s=5.0); l.__enter__(); open(sys.argv[3], 'w').write('1'); "
            "[time.sleep(0.05) for _ in range(200) if not __import__('os').path.exists(sys.argv[4])]; "
            "l.__exit__(None, None, None)"
        )
        ready_flag, stop_flag = self.base / "holder.ready", self.base / "holder.stop"
        holder = subprocess.Popen([sys.executable, "-B", "-c", holder_code, str(SCRIPTS), str(self.repo),
                                   str(ready_flag), str(stop_flag)], env=os.environ.copy())
        try:
            while not ready_flag.exists():
                time.sleep(0.05)
            with mock.patch.dict(os.environ, {"AWX_MAIN_SOURCE_LOCK_PROBE_S": "0.25"}):
                rendered = self.run_main(expected=0)
            self.assertIn("부분 반영 완료", rendered)
            self.assertIn("docs/wip_while_locked.md", self.main_receipt()["remainingChanges"])
            main_files = self.git(self.remote, "ls-tree", "-r", "--name-only", self.remote_sha("main")).splitlines()
            self.assertTrue("docs/local_only_while_ship_locked.md" in main_files and "docs/wip_while_locked.md" not in main_files)
            self.assertEqual(local_only_sha, self.remote_sha(SOURCE_BRANCH))
        finally:
            stop_flag.write_text("1", encoding="utf-8")
            holder.wait(timeout=10)

        self.write("docs/local_committed_only.md", "committed locally before index.lock\n")
        local_commit = self.commit_all(self.repo, "feat: local committed snapshot", "docs/local_committed_only.md")
        idx_lock = self.repo / ".git/index.lock"
        idx_lock.write_bytes(b"busy-index")
        try:
            t_idx = time.monotonic()
            rendered_idx = self.run_main(expected=0)
            self.assertLess(time.monotonic() - t_idx, 12.0)
            self.assertIn("부분 반영 완료", rendered_idx)
            main_files_2 = self.git(self.remote, "ls-tree", "-r", "--name-only", self.remote_sha("main")).splitlines()
            self.assertTrue("docs/local_committed_only.md" in main_files_2 and "docs/wip_while_locked.md" not in main_files_2)
            self.assertEqual(local_commit, self.remote_sha(SOURCE_BRANCH))
        finally:
            idx_lock.unlink(missing_ok=True)

    def test_persisted_initial_approval_write_once_and_unlocked_prompt_allows_easy(self):
        prompts, save_calls = [], []
        orig_save = main_source.save_initial_approval
        with mock.patch.object(main_source, "save_initial_approval",
                               side_effect=lambda *a, **k: (save_calls.append(1), orig_save(*a, **k))[1]):
            with mock.patch.object(main_merge, "push_and_verify_main",
                                   side_effect=easy.git_ship.ShipError(easy.git_ship.EXIT_ERROR, "simulated-network-drop")):
                self.run_main(expected=easy.git_ship.EXIT_ERROR, interactive=True,
                              input_fn=lambda p: (prompts.append(p), "main")[1])
            self.assertEqual((1, 1), (len(prompts), len(save_calls)))
            self.run_main(expected=0, interactive=False, input_fn=lambda p: (prompts.append(p), "n")[1])
            self.assertEqual((1, 1), (len(prompts), len(save_calls)))
            self.git(self.remote, "update-ref", "refs/heads/main", self.main_initial)
            (self.repo / ship_main.INITIAL_APPROVAL_JSON).unlink(missing_ok=True)
            with mock.patch.dict(os.environ, {"AWX_APPROVE_INITIAL_MAIN": "1"}):
                self.run_main(expected=0, interactive=False)
            self.assertEqual(2, len(save_calls))
            self.assertTrue((self.repo / ship_main.INITIAL_APPROVAL_JSON).is_file())
            with mock.patch.object(main_merge.tempfile, "mkdtemp", side_effect=FileNotFoundError("ro-sandbox")):
                self.run_main(expected=0, plan_only=True)

        self.git(self.remote, "update-ref", "refs/heads/main", self.main_initial)
        (self.repo / ship_main.INITIAL_APPROVAL_JSON).unlink(missing_ok=True)
        prompt_entered, release_prompt, easy_rc = threading.Event(), threading.Event(), []

        def slow_input(_prompt: str) -> str:
            prompt_entered.set()
            release_prompt.wait(timeout=15.0)
            return "n"

        t_main = threading.Thread(target=lambda: ship_main.one_click_main_flow(
            self.g, self.repo, interactive=True, input_fn=slow_input, out=[].append,
            allow_local_remote=True, run_candidate_tests=False))
        t_main.start()
        self.assertTrue(prompt_entered.wait(timeout=15.0))
        self.write("docs/easy_while_prompt_open.md", "ship.lock must be free during prompt\n")
        easy_rc.append(easy.one_click_ship_flow(self.g, self.repo, out=[].append, allow_local_remote=True))
        release_prompt.set()
        t_main.join(timeout=15.0)
        self.assertEqual([0], easy_rc)

    def test_orphan_main_lock_lockfree_rebuild_and_cas_hook(self):
        self.run_main(expected=0, approve_initial=True)
        main_lock_file = self.repo / concurrency.MAIN_LOCK_REL
        main_lock_file.parent.mkdir(parents=True, exist_ok=True)
        main_lock_file.write_bytes(b"stale")
        concurrency.owner_sidecar_path(main_lock_file).write_text(json.dumps({
            "pid": 99999998, "pidStart": 12345, "hostHash": concurrency._machine_host_hash(),
            "stage": "main-push", "acquiredAtUtc": "2026-12-01T00:00:00Z",
        }), encoding="utf-8")
        self.write("docs/main_orphan_recover.md", "recover main.lock\n")
        self.assertIn("var/git-ship-main/main.lock", self.run_main(expected=0))

        other = self.base / "other-main-nonconflict"
        self.git(self.base, "clone", "--branch", "main", self.remote, other)
        self.configure(other)
        self.write("docs/dev_side.md", "dev change\n")
        self.commit_all(self.repo, "feat: dev change", "docs/dev_side.md")
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.repo, "push", "origin", SOURCE_BRANCH)

        orig_build, lock_states = ship_main._build_verified_candidate, []

        def check_lock_free_during_candidate(*args, **kwargs):
            lock_states.append(concurrency.inspect_lock_state(self.repo, concurrency.MAIN_LOCK_REL)["category"])
            cand = orig_build(*args, **kwargs)
            if len(lock_states) == 1:
                self.write("docs/main_hotfix.md", "concurrent non-conflicting main commit\n", repo=other)
                self.commit_all(other, "docs: hotfix on main", "docs/main_hotfix.md")
                self.git(other, "push", "origin", "main")
            return cand

        with mock.patch.object(ship_main, "_build_verified_candidate", side_effect=check_lock_free_during_candidate):
            self.run_main(expected=0, skip_source_sync=True)
        self.assertEqual([None, None], lock_states)
        merged_files = self.git(self.remote, "ls-tree", "-r", "--name-only", self.remote_sha("main")).splitlines()
        self.assertTrue("docs/dev_side.md" in merged_files and "docs/main_hotfix.md" in merged_files)

        cas_proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "git_publish_review.py"), "--root", str(self.repo), "--hook-stdin",
             "--remote", "origin", "--allow-ref", "refs/heads/main", "--expected-remote-oid", "b" * 40, "--json"],
            input=f"{self.remote_sha('main')} {self.remote_sha('main')} refs/heads/main {'a' * 40}\n",
            env={**os.environ, "AWX_PUBLISH_APPROVED": "1"}, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(0, cas_proc.returncode)
        self.assertIn("push-expected-remote-oid-mismatch", cas_proc.stdout)

    def test_duplicate_main_lock_serialization_and_noop_after_push(self):
        self.run_main(expected=0, approve_initial=True)
        self.write("docs/dup_run.md", "duplicate Git-Ship-Main run\n")
        self.commit_all(self.repo, "feat: dup run", "docs/dup_run.md")
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.repo, "push", "origin", SOURCE_BRANCH)

        holder_code = (
            "import sys, time; sys.path.insert(0, sys.argv[1]); import git_ship_concurrency as c; "
            "l = c.ShipLock(sys.argv[2], timeout_s=5.0, lock_paths=(c.MAIN_LOCK_REL,)); l.__enter__(); "
            "open(sys.argv[3], 'w').write('1'); "
            "[time.sleep(0.05) for _ in range(200) if not __import__('os').path.exists(sys.argv[4])]; "
            "l.__exit__(None, None, None)"
        )
        r_flag, s_flag = self.base / "mlock.ready", self.base / "mlock.stop"
        p_hold = subprocess.Popen([sys.executable, "-B", "-c", holder_code, str(SCRIPTS), str(self.repo),
                                   str(r_flag), str(s_flag)], env=os.environ.copy())
        log_b = self.base / "dup_b.log"
        try:
            while not r_flag.exists():
                time.sleep(0.05)
            env_b = {**os.environ, "AWX_SHIP_ALLOW_LOCAL_REMOTE": "1", "PYTHONIOENCODING": "utf-8"}
            with log_b.open("wb") as bh:
                p_b = subprocess.Popen(
                    [sys.executable, "-B", str(SCRIPTS / "git_ship_main.py"), "--one-click",
                     "--skip-source-sync", "--skip-candidate-tests", "--root", str(self.repo)],
                    cwd=self.repo, env=env_b, stdin=subprocess.DEVNULL, stdout=bh, stderr=subprocess.STDOUT)
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline and "[대기]" not in log_b.read_text("utf-8", errors="replace"):
                    time.sleep(0.05)
                s_flag.write_text("1", encoding="utf-8")
                p_hold.wait(timeout=10)
                p_b.wait(timeout=30)
            self.assertEqual((0, 1), (p_b.returncode, log_b.read_text("utf-8", errors="replace").count("[대기]")))
        finally:
            s_flag.write_text("1", encoding="utf-8")
            p_hold.wait(timeout=10)

        main_after_b = self.remote_sha("main")
        self.run_main(expected=0, skip_source_sync=True)
        self.assertEqual((main_after_b, "noop"), (self.remote_sha("main"), self.main_receipt()["status"]))

    def test_verify_failure_after_push_records_observed_remote_sha_and_flags(self):
        self.run_main(expected=0, approve_initial=True)
        self.write("docs/verify_fail.md", "pushed before verify error\n")
        self.commit_all(self.repo, "feat: verify fail check", "docs/verify_fail.md")
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.repo, "push", "origin", SOURCE_BRANCH)
        before_main, orig_ls = self.remote_sha("main"), main_merge.git_ship_sync._ls_remote_sha

        def fake_ls(g, root, remote, branch):
            sha = orig_ls(g, root, remote, branch)
            return ("f" * 40) if branch == "main" and sha != before_main else sha

        with mock.patch.object(main_merge.git_ship_sync, "_ls_remote_sha", side_effect=fake_ls):
            self.run_main(expected=easy.git_ship.EXIT_VERIFY, skip_source_sync=True)
        rec = self.main_receipt()
        self.assertEqual(("verify", True, False, self.remote_sha("main"), "f" * 40),
                         (rec["failedStep"], rec["pushed"], rec["verified"], rec["commitSha"], rec["remoteSha"]))


if __name__ == "__main__":
    unittest.main()
