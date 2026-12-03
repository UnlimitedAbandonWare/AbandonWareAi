#!/usr/bin/env python3
"""End-to-end and unit tests for Git-Ship-Main.bat, Git-Ship-Easy.bat, and git_ship_main."""
from __future__ import annotations

import hashlib, json, os, re, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import agent_scope_lease as scope_lease, central_exec_coordinator as coordinator  # noqa: E402
import git_ship_concurrency as concurrency, git_ship_easy as easy, git_ship_env  # noqa: E402
import git_ship_main as ship_main, git_ship_main_merge as main_merge, git_ship_report as report  # noqa: E402

EASY_BAT = SCRIPTS.parent / "Git-Ship-Easy.bat"
EASY_BAT_BASELINE_SHA256 = "7141ffe396d0c6980cb307ab18386217eeb816fd73012ce4d12f105c89b3c199"
MAIN_BAT = SCRIPTS.parent / "Git-Ship-Main.bat"
SOURCE_BRANCH = "codex/owned-runtime-browser-restart"
GIT = git_ship_env.resolve_git_exe(os.environ.get("AWX_GIT_EXE") or None)
FAKE_OPENAI_KEY = "sk-" + "Z" * 28


class GitShipMainE2ETest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory(prefix="git-ship-main-e2e-"))
        self.base = Path(temp)
        self.repo = self.base / "checkout"
        self.remote = self.base / "remote.git"
        self.out: list[str] = []
        base_env = {name: val for name, val in git_ship_env.safe_git_env().items()
                    if not name.upper().startswith(("GIT_", "AWX_SHIP_", "AWX_PUBLISH_", "AWX_APPROVE_"))}
        base_env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file",
                        GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", AWX_GIT_EXE=GIT, AWX_NONINTERACTIVE="1")
        self.enterContext(mock.patch.dict(os.environ, base_env, clear=True))
        self.git(self.base, "init", "--bare", "-b", "main", self.remote)
        self._seed_unrelated_main_and_dev()
        self.g = easy._OneClickGit(str(self.repo), GIT)

    def git(self, cwd, *args):
        proc = subprocess.run(
            [GIT, "--no-optional-locks", "-C", str(cwd), *map(str, args)],
            env=os.environ.copy(), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=45,
        )
        if proc.returncode:
            self.fail(f"git {args[0]} exited {proc.returncode}: {proc.stderr or proc.stdout}")
        return proc.stdout.strip()

    def configure(self, repo: Path):
        for k, v in {"user.name": "Portfolio User",
                     "user.email": "105685783+UnlimitedAbandonWare@users.noreply.github.com",
                     "core.autocrlf": "false", "commit.gpgSign": "false"}.items():
            self.git(repo, "config", k, v)

    def write(self, rel: str, content: str | bytes, repo: Path | None = None) -> Path:
        target = (repo or self.repo) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
        return target

    def hook(self, name: str, body: str, repo: Path | None = None):
        path = self.write(f".githooks/{name}", f"#!/bin/sh\n{body}\n", repo=repo)
        path.chmod(0o755)

    def commit_all(self, repo: Path, msg: str, *paths: str) -> str:
        self.git(repo, "add", "--", *paths)
        self.git(repo, "commit", "-m", msg)
        return self.git(repo, "rev-parse", "HEAD")

    def index_sha(self) -> str:
        return hashlib.sha256((self.repo / ".git/index").read_bytes()).hexdigest()

    def _seed_unrelated_main_and_dev(self):
        seed = self.base / "seed-main"
        self.git(self.base, "init", "-b", "main", seed)
        self.configure(seed)
        self.git(seed, "remote", "add", "origin", self.remote)
        self.write(".gitignore", "var/\n", repo=seed)
        self.write("README.md", "# Dynamic RAG\n\nBase intro.\n\nDetails.\n", repo=seed)
        self.write(".github/workflows/ci.yml", "name: CI\non: [push]\n", repo=seed)
        self.write("src/test/java/LegacyDeadTest.java", "class LegacyDeadTest {}\n", repo=seed)
        self.write("scripts/guard_mod.py", "def alpha():\n    return 1\n", repo=seed)
        snap = self.commit_all(seed, "chore: clean demo-1 source snapshot", ".")
        self.snapshot_sha = snap
        self.write("README.md", "# Dynamic RAG\n\n**Portfolio** [link](portfolio/README.md)\n\nBase intro.\n\nDetails.\n", repo=seed)
        self.write("portfolio/README.md", "# Engineering Portfolio\n", repo=seed)
        self.write("portfolio/가이드.md", "# 한국어 포트폴리오 안내\n", repo=seed)
        self.write("portfolio/RECOVERY.md", "# Recovery Guide\n", repo=seed)
        self.write(".gitignore", "var/\n/uploads/chat/\n", repo=seed)
        self.write(".github/workflows/ci.yml", "name: CI\non: [push, pull_request]\n", repo=seed)
        self.write("src/test/java/LegacyDeadTest.java", "class LegacyDeadTest { int fix = 1; }\n", repo=seed)
        self.main_initial = self.commit_all(seed, "Publish reviewed portfolio and CI", ".")
        self.git(seed, "push", "origin", "main")

        self.git(self.base, "init", "-b", SOURCE_BRANCH, self.repo)
        self.configure(self.repo)
        self.git(self.repo, "remote", "add", "origin", self.remote)
        self.write(".gitignore", "var/\n/uploads/chat/\n/scratch/\n")
        self.write("README.md", "# Dynamic RAG\n\nBase intro.\n\nDetails.\n- Brave Search API enabled.\n")
        self.write(".github/workflows/ci.yml", "name: CI\non: [push]\n")
        self.write("src/test/java/LegacyDeadTest.java", "class LegacyDeadTest {}\n")
        self.write("scripts/guard_mod.py", "def alpha():\n    return 1\n\ndef beta():\n    return 2\n")
        self.write("main/java/App.java", "class App {}\n")
        self.write("scripts/foreign.py", "x = 0\n")
        self.write("configs/git-branch-context.json", json.dumps({
            "workBranch": SOURCE_BRANCH, "remote": "origin",
            "snapshotBranch": "main", "snapshotSha": snap[:12],
        }))
        self.hook("pre-commit", "exit 0")
        self.hook("pre-push", '[ "$AWX_PUBLISH_APPROVED" = 1 ]')
        self.git(self.repo, "config", "core.hooksPath", ".githooks")
        self.commit_all(self.repo, "Initial dev baseline", ".")
        (self.repo / "src/test/java/LegacyDeadTest.java").unlink()
        self.git(self.repo, "add", "-u", "src/test/java/LegacyDeadTest.java")
        self.git(self.repo, "commit", "-m", "Remove verified dead legacy code batch")
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.repo, "push", "-u", "origin", SOURCE_BRANCH)
        self.dev_initial = self.git(self.repo, "rev-parse", "HEAD")

    def remote_sha(self, branch: str) -> str:
        return self.git(self.remote, "rev-parse", f"refs/heads/{branch}")

    def remote_tree(self, branch: str) -> str:
        return self.git(self.remote, "rev-parse", f"refs/heads/{branch}^{{tree}}")

    def run_main(self, expected: int = 0, **kwargs) -> str:
        self.out.clear()
        kwargs.setdefault("allow_local_remote", True)
        kwargs.setdefault("run_candidate_tests", False)
        rc = ship_main.one_click_main_flow(self.g, self.repo, out=self.out.append, **kwargs)
        rendered = "\n".join(self.out)
        self.assertEqual(expected, rc, rendered)
        self.assertEqual(list("12345678"), re.findall(r"^([1-8])\. ", rendered, re.M))
        return rendered

    def main_receipt(self) -> dict:
        return json.loads((self.repo / report.MAIN_LAST_SHIP_JSON).read_text(encoding="utf-8"))

    def test_initial_integration_gate_history_preservation_and_curated_assets(self):
        self.write("docs/unapproved_pending.md", "must not sync before approval\n")
        head_0, idx_0 = self.git(self.repo, "rev-parse", "HEAD"), self.index_sha()
        self.run_main(expected=easy.git_ship.EXIT_POLICY)
        self.assertEqual((self.main_initial, self.dev_initial), (self.remote_sha("main"), self.remote_sha(SOURCE_BRANCH)))
        self.assertEqual((head_0, idx_0), (self.git(self.repo, "rev-parse", "HEAD"), self.index_sha()))
        self.assertEqual("initial-approval", self.main_receipt()["failedStep"])

        self.run_main(expected=0, interactive=True, input_fn=lambda _p: "n")
        self.assertEqual((self.main_initial, self.dev_initial), (self.remote_sha("main"), self.remote_sha(SOURCE_BRANCH)))
        self.assertEqual((head_0, idx_0), (self.git(self.repo, "rev-parse", "HEAD"), self.index_sha()))
        (self.repo / "docs/unapproved_pending.md").unlink()

        with self.assertRaises(easy.git_ship.ShipError) as bad_snap:
            main_merge.compare_main_and_source(self.g, self.repo, self.main_initial, self.dev_initial, SOURCE_BRANCH, "deadbeef1234")
        self.assertIn("configured-snapshot-base-unavailable", bad_snap.exception.message)

        cmp_info = main_merge.compare_main_and_source(self.g, self.repo, self.main_initial, self.dev_initial, SOURCE_BRANCH, self.snapshot_sha[:12])
        self.assertIn("portfolio/가이드.md", main_merge.build_isolated_candidate(self.g, self.repo, cmp_info, run_tests=False)["curatedPreserved"])
        cmp_missing = {**cmp_info, "curatedMainPaths": [*cmp_info["curatedMainPaths"], "portfolio/MISSING.md"]}
        with self.assertRaises(easy.git_ship.ShipError) as lost_curated:
            main_merge.build_isolated_candidate(self.g, self.repo, cmp_missing, run_tests=False)
        self.assertIn("curated-main-assets-lost", lost_curated.exception.message)

        rendered = self.run_main(expected=0, interactive=True, input_fn=lambda _p: "main")
        self.assertIn("최초 main 브랜치 이력 보존 통합 미리보기", rendered)
        new_main = self.remote_sha("main")
        self.assertEqual([self.main_initial, self.dev_initial], self.git(self.remote, "show", "-s", "--format=%P", new_main).split())
        self.assertIn("# Engineering Portfolio", self.git(self.remote, "show", f"{new_main}:portfolio/README.md"))
        self.assertIn("pull_request", self.git(self.remote, "show", f"{new_main}:.github/workflows/ci.yml"))
        readme = self.git(self.remote, "show", f"{new_main}:README.md")
        self.assertTrue("portfolio/README.md" in readme and "Brave Search API enabled." in readme)
        ls_tree = self.git(self.remote, "ls-tree", "-r", "--name-only", new_main).splitlines()
        self.assertNotIn("src/test/java/LegacyDeadTest.java", ls_tree)
        rec = self.main_receipt()
        self.assertEqual(new_main, rec["verification"]["remoteCommitSha"])
        self.assertEqual(self.remote_tree("main"), rec["verification"]["remoteTreeSha"])

    def _seed_foreign_claims_and_staging(self) -> str:
        self.write("scripts/foreign.py", "x = 99\n")
        self.git(self.repo, "add", "scripts/foreign.py")
        self.write("scripts/claimed.py", "claimed = True\n")
        store = coordinator.Store(self.repo / "var/central-coord")
        with store.mutex():
            doc = store.load()
            doc["claims"].append({**coordinator._entry("other-worker", os.getpid(), 120, coordinator.utc_now()),
                                  "paths": ["scripts/claimed.py"]})
            store.save(doc)
        self.write("scripts/leased.py", "leased = True\n")
        self.write(f"{scope_lease.BASE}/other/scope-claim-fixture.json", json.dumps({
            "schemaVersion": scope_lease.CLAIM_SCHEMA, "taskId": "other",
            "topic": "other", "agent": "other", "targets": [{"path": "scripts/leased.py"}],
        }))
        return self.git(self.repo, "ls-files", "--stage", "scripts/foreign.py")

    def test_subsequent_sync_foreign_staging_leases_separate_receipts_and_prelock_guard(self):
        self.run_main(expected=0, approve_initial=True)
        first_main = self.remote_sha("main")
        self.write("docs/guide.md", "Easy only first\n")
        self.assertEqual(0, easy.one_click_ship_flow(self.g, self.repo, out=[].append, allow_local_remote=True))
        self.assertEqual(first_main, self.remote_sha("main"))
        self._seed_foreign_claims_and_staging()
        head_before_committed, index_before_committed = self.git(self.repo, "rev-parse", "HEAD"), self.index_sha()
        self.run_main(expected=0)
        self.assertEqual(head_before_committed, self.git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(index_before_committed, self.index_sha())
        self.assertIn("docs/guide.md", self.git(self.remote, "ls-tree", "-r", "--name-only", self.remote_sha("main")).splitlines())

    def test_live_source_sync_noop_separate_receipts_and_prelock_guard(self):
        self.run_main(expected=0, approve_initial=True)
        self.write("docs/guide.md", "Easy only first\n")
        self.assertEqual(0, easy.one_click_ship_flow(self.g, self.repo, out=[].append, allow_local_remote=True))
        easy_ship_bytes = (self.repo / report.LAST_SHIP_JSON).read_bytes()
        staged_before = self._seed_foreign_claims_and_staging()
        bulk = [f"main/java/bulk/Dead{i}.java" for i in range(16)]
        for p in bulk:
            self.write(p, "// bulk\n")
        self.commit_all(self.repo, "seed bulk", *bulk)
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.repo, "push", "origin", SOURCE_BRANCH)
        for p in bulk:
            (self.repo / p).unlink()
        self.write("scripts/ita.py", "ita = 1\n")
        self.git(self.repo, "add", "-N", "scripts/ita.py")
        self.git(self.repo, "add", "scripts/foreign.py")
        non_ready_pre = ship_main._non_ready_index_digest(self.g, self.repo, {"main/java/FeatureNext.java"})
        self.write("main/java/FeatureNext.java", "class FeatureNext {}\n")
        self.run_main(expected=0)
        self.assertEqual(SOURCE_BRANCH, self.git(self.repo, "rev-parse", "--abbrev-ref", "HEAD"))
        self.assertEqual(non_ready_pre, ship_main._non_ready_index_digest(self.g, self.repo, {"main/java/FeatureNext.java"}))
        self.assertEqual(staged_before, self.git(self.repo, "ls-files", "--stage", "scripts/foreign.py"))
        main_files = self.git(self.remote, "ls-tree", "-r", "--name-only", self.remote_sha("main")).splitlines()
        self.assertTrue("main/java/FeatureNext.java" in main_files and "scripts/ita.py" not in main_files)
        self.assertTrue("scripts/claimed.py" not in main_files and "scripts/leased.py" not in main_files)

        easy_after_sync = (self.repo / report.LAST_SHIP_JSON).read_bytes()
        main_success_bytes = (self.repo / report.MAIN_LAST_SUCCESS_JSON).read_bytes()
        self.run_main(expected=0)
        self.assertEqual("noop", self.main_receipt()["status"])
        self.assertEqual(easy_after_sync, (self.repo / report.LAST_SHIP_JSON).read_bytes())
        self.assertEqual(main_success_bytes, (self.repo / report.MAIN_LAST_SUCCESS_JSON).read_bytes())
        self.assertNotEqual(easy_ship_bytes, (self.repo / report.MAIN_LAST_SHIP_JSON).read_bytes())

        saved_ship = (self.repo / report.MAIN_LAST_SHIP_JSON).read_bytes()
        with mock.patch.object(concurrency, "inspect_locks", return_value={"category": "active_owner"}):
            self.run_main(expected=easy.git_ship.EXIT_POLICY,
                          env_check_fn=lambda *_a, **_k: {"ok": False, "issues": [{"code": "HOOKS_MISSING", "remediation": "fix"}]})
        self.assertEqual(saved_ship, (self.repo / report.MAIN_LAST_SHIP_JSON).read_bytes())
        self.assertTrue((self.repo / report.MAIN_LAST_FAILED_ATTEMPT_JSON).is_file())

    def test_concurrent_lock_orphan_recovery_and_exception_drift_guard(self):
        self.run_main(expected=0, approve_initial=True)
        lock_file = self.repo / concurrency.SHIP_LOCK_REL
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        lock_file.write_bytes(b"stale")
        concurrency.owner_sidecar_path(lock_file).write_text(json.dumps(
            {"pid": 99999999, "pidStart": 12345, "hostHash": concurrency._machine_host_hash(),
             "stage": "push", "acquiredAtUtc": "2026-12-01T00:00:00Z"}), encoding="utf-8")
        self.write("docs/orphan_ok.md", "after orphan lock\n")
        self.assertIn("[복구]", self.run_main(expected=0))
        self.run_main(expected=easy.git_ship.EXIT_POLICY, source_branch="other/branch")
        self.assertIn("primary-branch-mismatch", self.main_receipt()["error"])
        own_calls = 0
        def drift_on_final_own(r):
            nonlocal own_calls
            own_calls += 1
            if own_calls >= 2:
                (self.repo / ".git/index").write_bytes(b"corrupt")
            return concurrency.load_unified_ownership(r)
        def drift_on_emit(line: str):
            self.out.append(line)
            if line.startswith("[7/8]"):
                (self.repo / ".git/index").write_bytes(b"corrupt")
        self.write("docs/drift_check.md", "drift during final ownership or emit\n")
        self.commit_all(self.repo, "drift check", "docs/drift_check.md")
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.repo, "push", "origin", SOURCE_BRANCH)
        main_pre_drift, orig_index = self.remote_sha("main"), (self.repo / ".git/index").read_bytes()
        for kwargs in ({"ownership_fn": drift_on_final_own}, {"out": drift_on_emit}):
            own_calls = 0
            (self.repo / ".git/index").write_bytes(orig_index)
            try:
                with mock.patch.object(main_merge, "push_and_verify_main") as m_push:
                    rc = ship_main.one_click_main_flow(self.g, self.repo, allow_local_remote=True,
                                                       run_candidate_tests=False, skip_source_sync=True, **kwargs)
                    self.assertEqual((easy.git_ship.EXIT_ERROR, 0), (rc, m_push.call_count))
                self.assertEqual(("worktree-preserve", main_pre_drift), (self.main_receipt()["failedStep"], self.remote_sha("main")))
            finally:
                (self.repo / ".git/index").write_bytes(orig_index)
        self.run_main(expected=0, skip_source_sync=True)

    def test_concurrent_easy_and_main_lock_wait(self):
        self.run_main(expected=0, approve_initial=True)
        self.write("docs/concurrent_sync.md", "concurrent easy -> main\n")
        self.hook("pre-commit", 'touch var/easy-holding\nfor i in $(seq 1 60); do [ ! -f var/release-easy ] || exit 0; sleep 0.2; done\nexit 1')
        env = {**os.environ, "AWX_SHIP_ALLOW_LOCAL_REMOTE": "1", "PYTHONIOENCODING": "utf-8",
               "AWX_SHIP_LOCK_SLICE_S": "0.3", "AWX_SHIP_LOCK_MAX_WAIT_S": "15"}
        easy_log, main_log = self.base / "easy.log", self.base / "main.log"
        holding, release = self.repo / "var/easy-holding", self.repo / "var/release-easy"
        with easy_log.open("wb") as eh, main_log.open("wb") as mh:
            p_easy = subprocess.Popen(
                [sys.executable, "-B", str(SCRIPTS / "git_ship_easy.py"), "--one-click", "--root", str(self.repo)],
                cwd=self.repo, env=env, stdin=subprocess.DEVNULL, stdout=eh, stderr=subprocess.STDOUT,
            )
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and not holding.exists():
                time.sleep(0.05)
            p_main = subprocess.Popen(
                [sys.executable, "-B", str(SCRIPTS / "git_ship_main.py"),
                 "--one-click", "--skip-source-sync", "--skip-candidate-tests", "--root", str(self.repo)],
                cwd=self.repo, env=env, stdin=subprocess.DEVNULL, stdout=mh, stderr=subprocess.STDOUT,
            )
            while time.monotonic() < deadline and "[대기]" not in main_log.read_text(encoding="utf-8", errors="replace"):
                time.sleep(0.05)
            release.touch()
            p_easy.wait(timeout=30)
            p_main.wait(timeout=30)
        self.assertEqual((0, 0), (p_easy.returncode, p_main.returncode))
        self.assertIn("docs/concurrent_sync.md",
                      self.git(self.remote, "ls-tree", "-r", "--name-only", self.remote_sha("main")).splitlines())

    def test_secrets_per_area_mass_delete_conflict_401_403_429_pr_and_tree_verify(self):
        self.run_main(expected=0, approve_initial=True)
        prior_main = self.remote_sha("main")

        self.write("scripts/leak.py", f'API_KEY = "{FAKE_OPENAI_KEY}"\n')
        rendered = self.run_main(expected=easy.git_ship.EXIT_SECRET)
        self.assertNotIn(FAKE_OPENAI_KEY, rendered + (self.repo / report.MAIN_LAST_SHIP_JSON).read_text(encoding="utf-8"))
        (self.repo / "scripts/leak.py").unlink()

        other = self.base / "other-main-writer"
        self.git(self.base, "clone", "--branch", "main", self.remote, other)
        self.configure(other)
        self.write("main/java/App.java", "class App { int mainEdit = 1; }\n", repo=other)
        self.commit_all(other, "direct main edit", "main/java/App.java")
        self.git(other, "push", "origin", "main")
        self.write("main/java/App.java", "class App { int devEdit = 2; }\n")
        self.commit_all(self.repo, "conflicting dev edit", "main/java/App.java")
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.repo, "push", "origin", SOURCE_BRANCH)
        self.assertIn("merge-conflict", self.run_main(expected=easy.git_ship.EXIT_POLICY, skip_source_sync=True))
        self.git(self.repo, "reset", "--hard", "HEAD~1")
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.remote, "update-ref", f"refs/heads/{SOURCE_BRANCH}", self.git(self.repo, "rev-parse", "HEAD"))
            self.git(self.remote, "update-ref", "refs/heads/main", prior_main)

        del_files = [f"legacy/old_{i}.txt" for i in range(16)] + [f"docs/drop/file_{i}.md" for i in range(15)]
        for p in del_files:
            self.write(p, "keep me\n")
        self.commit_all(self.repo, "add docs/drop and legacy", *del_files)
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.repo, "push", "origin", SOURCE_BRANCH)
        self.run_main(expected=0, skip_source_sync=True)
        for p in del_files[:16]:
            (self.repo / p).unlink()
        self.git(self.repo, "add", "-u", "legacy")
        self.git(self.repo, "commit", "-m", "remove verified dead legacy files")
        for p in del_files[16:]:
            (self.repo / p).unlink()
        self.git(self.repo, "add", "-u", "docs/drop")
        self.git(self.repo, "commit", "-m", "accidental wipe of 15 docs/drop files")
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.repo, "push", "origin", SOURCE_BRANCH)
        self.assertIn("quarantined-bulk-delete-wave", self.run_main(expected=easy.git_ship.EXIT_POLICY, skip_source_sync=True))
        self.git(self.repo, "reset", "--hard", "HEAD~2")
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.remote, "update-ref", f"refs/heads/{SOURCE_BRANCH}", self.git(self.repo, "rev-parse", "HEAD"))

        self.write("docs/pr_fallback.md", "protected branch test\n")
        self.commit_all(self.repo, "add pr_fallback", "docs/pr_fallback.md")
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.repo, "push", "origin", SOURCE_BRANCH)

    def test_401_403_429_no_retry_pr_fallback_and_remote_tree_verify(self):
        self.run_main(expected=0, approve_initial=True)
        self.write("docs/pr_fallback.md", "protected branch test\n")
        self.commit_all(self.repo, "add pr_fallback", "docs/pr_fallback.md")
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.repo, "push", "origin", SOURCE_BRANCH)
        orig_run = self.g.run
        for stop_err in ("remote: HTTP 401 Unauthorized", "remote: HTTP 403 Forbidden (GH006 protected branch)",
                         "remote: HTTP 429 Too Many Requests - rate limit exceeded"):
            calls = []
            def fake_stop(args, timeout=180, input_text=None, _msg=stop_err, _c=calls):
                if "push" in args:
                    _c.append(args)
                    return (1, "", _msg)
                return orig_run(args, timeout=timeout, input_text=input_text)
            with mock.patch.object(self.g, "run", side_effect=fake_stop):
                self.run_main(expected=easy.git_ship.EXIT_POLICY, skip_source_sync=True)
            self.assertEqual(1, len(calls), stop_err)
        orig_try_out = self.g.try_out
        with mock.patch.object(self.g, "try_out", side_effect=lambda a, **k: "0" * 40
                               if any(str(x).endswith("^{tree}") for x in a) else orig_try_out(a, **k)):
            self.run_main(expected=easy.git_ship.EXIT_VERIFY, skip_source_sync=True)
        self.git(self.remote, "update-ref", "refs/heads/main", self.git(self.remote, "rev-parse", "refs/heads/main^1"))
        with mock.patch.object(main_merge.conditional_push, "verify_github_api",
                               return_value={"ok": True, "remoteCommitSha": "a" * 40, "remoteTreeSha": "b" * 40}), \
                mock.patch.object(main_merge.git_ship_sync, "_ls_remote_sha", return_value="a" * 40), \
                self.assertRaises(easy.git_ship.ShipError) as ver_err:
            main_merge._verify_remote_commit_and_tree(
                self.g, self.repo, "origin", "https://github.com/org/repo.git", False, "main", "a" * 40, "c" * 40)
        self.assertEqual(easy.git_ship.EXIT_VERIFY, ver_err.exception.code)
        push_calls = []
        def fake_protected(args, timeout=180, input_text=None):
            if "push" in args and any(str(a).endswith(":refs/heads/main") for a in args):
                push_calls.append(args)
                return (1, "", "remote: error: GH006: Protected branch update failed for refs/heads/main.")
            return orig_run(args, timeout=timeout, input_text=input_text)
        with mock.patch.object(self.g, "run", side_effect=fake_protected):
            self.run_main(expected=0, skip_source_sync=True)
        self.assertEqual(1, len(push_calls))
        rec = self.main_receipt()
        self.assertEqual(("pr-branch-pushed", rec["commitSha"], self.remote_tree(rec["branch"])),
                         (rec["status"], self.remote_sha(rec["branch"]), rec["verification"]["remoteTreeSha"]))

    def test_main_easy_selection_shared_holds_filter_ready_paths(self):
        ready_safe = {"path": "docs/safe.md", "action": "ready"}
        ready_held = {"path": "docs/held.md", "action": "ready"}
        scope = {"ready": [ready_safe, ready_held]}
        own = {"foreignLeasePaths": ["docs/held.md"], "foreignScopeClaimPaths": [],
               "foreignCoordinatorClaimPaths": []}
        summary = {"holds": {}, "remainingChanges": []}
        selection = {"paths": ["docs/safe.md"],
                     "holds": {"docs/held.md": ["에이전트 작업 중(lease)"]},
                     "excluded": [({"path": "docs/held.md"}, "에이전트 작업 중(lease)")]}
        with mock.patch.object(ship_main.git_ship_easy, "build_auto_ship_selection", return_value=selection) as build_selection:
            narrowed = ship_main._apply_easy_selection(self.g, self.repo, own, scope, summary)
        build_selection.assert_called_once()
        args, kwargs = build_selection.call_args
        self.assertEqual((self.g, self.repo), args[:2])
        self.assertEqual({"docs/held.md"}, set(args[2]))
        self.assertIs(summary["holds"], kwargs["post_scan_holds"])
        self.assertEqual([ready_safe], narrowed["ready"])
        self.assertEqual(["에이전트 작업 중(lease)"], summary["holds"]["docs/held.md"])
        self.assertIn("docs/held.md", summary["remainingChanges"])

    def test_main_cli_one_click_allows_github_remote_without_legacy_refusal(self):
        self.git(self.repo, "remote", "set-url", "origin",
                 "https://github.com/unlimitedabandonware/abandonwareai.git")
        sentinel = object()
        with (mock.patch.object(ship_main.git_ship_easy, "resolve_git_exe", return_value=GIT),
              mock.patch.object(ship_main.git_ship_easy, "_OneClickGit", return_value=sentinel) as factory,
              mock.patch.object(ship_main, "one_click_main_flow", return_value=0) as flow):
            rc = ship_main.main(["--one-click", "--root", str(self.repo), "--non-interactive"])
        self.assertEqual(0, rc)
        root = os.path.abspath(str(self.repo))
        factory.assert_called_once_with(root, GIT)
        flow.assert_called_once()
        args, kwargs = flow.call_args
        self.assertIs(sentinel, args[0])
        self.assertEqual(root, args[1])
        self.assertFalse(kwargs["approve_initial"])
        self.assertFalse(kwargs["plan_only"])
        self.assertEqual("origin", kwargs["remote"])

    @unittest.skipUnless(os.name == "nt", "requires Windows cmd.exe")
    def test_easy_and_main_batch_launchers_and_plan_only_zero_mutation(self):
        self.assertTrue(EASY_BAT.is_file() and MAIN_BAT.is_file())

        def bat_hashes():
            return (hashlib.sha256(EASY_BAT.read_bytes()).hexdigest(),
                    hashlib.sha256(MAIN_BAT.read_bytes()).hexdigest())

        easy_hash_before, main_hash_before = bat_hashes()
        self.assertEqual(EASY_BAT_BASELINE_SHA256, easy_hash_before)
        self.git(self.repo, "fetch", "--no-tags", "origin", "refs/heads/main")
        env = {**os.environ, "AWX_SHIP_ALLOW_LOCAL_REMOTE": "1", "AWX_RAG_NO_PAUSE": "1"}
        git_files_before = {p.relative_to(self.repo) for p in (self.repo / ".git").rglob("*") if p.is_file()}
        index_before = (self.repo / ".git/index").read_bytes()

        def run_cmd(bat_args, extra_env=None):
            return subprocess.run(["cmd.exe", "/d", "/c", *bat_args], cwd=self.base, env={**env, **(extra_env or {})},
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45)

        proc_easy = run_cmd([str(EASY_BAT), "--one-click", "--plan-only", "--root", str(self.repo)])
        self.assertEqual((0, self.main_initial), (proc_easy.returncode, self.remote_sha("main")), proc_easy.stdout)
        self.assertIn(SOURCE_BRANCH, proc_easy.stdout)
        self.assertEqual((easy_hash_before, main_hash_before), bat_hashes())

        proc_plan = run_cmd([str(MAIN_BAT), "--plan-only", "--root", str(self.repo)])
        self.assertEqual(0, proc_plan.returncode, proc_plan.stdout + proc_plan.stderr)
        self.assertEqual((easy_hash_before, main_hash_before), bat_hashes())
        self.assertEqual(index_before, (self.repo / ".git/index").read_bytes())
        self.assertEqual(git_files_before, {p.relative_to(self.repo) for p in (self.repo / ".git").rglob("*") if p.is_file()})
        self.assertFalse((self.repo / "var").exists())

        self.run_main(expected=0, approve_initial=True)
        shutil.copyfile(MAIN_BAT, self.repo / MAIN_BAT.name)
        self.write("scripts/git_ship_reviewed_main.py",
                   f"import sys\nsys.path.insert(0, {repr(str(SCRIPTS))})\nfrom git_ship_reviewed_main import main\nraise SystemExit(main())\n")
        self.write(".git/info/exclude", f"/{MAIN_BAT.name}\n/scripts/git_ship_reviewed_main.py\n")
        self.write("docs/doubleclick.md", "from Explorer double click\n")
        remote_before = self.remote_sha("main")
        self.assertEqual(0, run_cmd([str(self.repo / MAIN_BAT.name)], {"AWX_NONINTERACTIVE": "1"}).returncode)
        proc_dc = run_cmd([str(self.repo / MAIN_BAT.name)], {"AWX_NONINTERACTIVE": ""})
        self.assertEqual(0, proc_dc.returncode, proc_dc.stdout + proc_dc.stderr)
        self.assertIn("docs/doubleclick.md", proc_dc.stdout)
        self.assertEqual(remote_before, self.remote_sha("main"))
        self.assertNotIn("docs/doubleclick.md", self.git(self.remote, "ls-tree", "-r", "--name-only", remote_before).splitlines())

    @unittest.skipUnless(os.name == "nt", "requires Windows cmd.exe")
    def test_main_batch_clears_inherited_errorlevel(self):
        lines = MAIN_BAT.read_text(encoding="utf-8", errors="replace").splitlines()
        self.assertEqual('set "ERRORLEVEL="', lines[1])
        env = {**os.environ, "ERRORLEVEL": "17", "AWX_RAG_NO_PAUSE": "1", "AWX_NONINTERACTIVE": "1"}
        proc = subprocess.run(["cmd.exe", "/d", "/c", str(MAIN_BAT), "--help"], cwd=self.base, env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=45)
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
        self.assertIn("git_ship_reviewed_main.py", proc.stdout)

    def test_known_remote_parent_transient_retry_and_sanitized_check_env(self):
        wt_probe = self.base / "wt-probe"
        self.write("scripts/test_git_guard_fast.py",
                   "import os, sys\nassert 'OPENAI_API_KEY' not in os.environ and 'GITHUB_TOKEN' not in os.environ\nsys.exit(0)\n",
                   repo=wt_probe)
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": FAKE_OPENAI_KEY, "GITHUB_TOKEN": "ghp_secret123456"}):
            checks = main_merge.run_candidate_checks(wt_probe)
        self.assertEqual([{"name": "test_git_guard_fast", "ok": True, "rc": 0}], checks)

        review_py = SCRIPTS / "git_publish_review.py"
        main_merge.ensure_commits_present(self.g, "origin", [("main", self.main_initial)])
        cmp_info = main_merge.compare_main_and_source(
            self.g, self.repo, self.main_initial, self.dev_initial, SOURCE_BRANCH, self.snapshot_sha[:12],
        )
        cand = main_merge.build_isolated_candidate(self.g, self.repo, cmp_info, run_tests=False)
        stdin_line = f"{cand['candidateOid']} {cand['candidateOid']} refs/heads/main {self.main_initial}\n"
        env = {**os.environ, "AWX_PUBLISH_APPROVED": "1", "PYTHONPATH": str(SCRIPTS)}

        unverified = subprocess.run(
            [sys.executable, "-B", str(review_py), "--root", str(self.repo), "--hook-stdin",
             "--remote", "origin", "--allow-ref", "refs/heads/main", "--known-remote-parent", "a" * 40, "--json"],
            input=stdin_line, env=env, capture_output=True, text=True, timeout=30,
        )
        self.assertNotEqual(0, unverified.returncode)
        self.assertIn("known-remote-parent-not-merge-parent", unverified.stdout)

        target = main_merge.publish_review.parse_target(str(self.remote))
        verified = subprocess.run(
            [sys.executable, "-B", str(review_py), "--root", str(self.repo), "--hook-stdin",
             "--remote", "origin", "--allow-target", f"{target['host']}/{target['owner']}/{target['repo']}",
             "--allow-ref", "refs/heads/main", "--known-remote-parent", self.dev_initial, "--json"],
            input=stdin_line, env=env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(0, verified.returncode, verified.stdout + verified.stderr)
        self.assertEqual("CLEAN", json.loads(verified.stdout)["verdict"])

        orig_run, transient_seen = self.g.run, []
        def transient_once(args, timeout=180, input_text=None):
            if "push" in args and any(str(a).endswith(":refs/heads/main") for a in args) and not transient_seen:
                transient_seen.append(True)
                return (1, "", "fatal: unable to access remote: connection timed out")
            return orig_run(args, timeout=timeout, input_text=input_text)
        with mock.patch.object(self.g, "run", side_effect=transient_once), mock.patch.object(main_merge.time, "sleep"):
            self.run_main(expected=0, approve_initial=True, skip_source_sync=True)
        self.assertEqual(2, self.main_receipt()["pushAttempts"])


if __name__ == "__main__":
    from test_git_ship_main_locks import GitShipMainLockDecouplingTest  # noqa: F401
    unittest.main()
