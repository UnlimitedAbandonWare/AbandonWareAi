"""End-to-end one-click shipping against disposable local Git repositories."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock


SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import git_ship_easy as easy
import git_ship_env
import git_ship_concurrency as concurrency
import git_ship_report as report
import git_ship_sync as sync
import agent_scope_lease as scope_lease
import central_exec_coordinator as coordinator


BATCH = SCRIPTS.parent / "Git-Ship-Easy.bat"
BRANCH = "ship/e2e"
REF = f"refs/heads/{BRANCH}"
GIT = git_ship_env.resolve_git_exe(os.environ.get("AWX_GIT_EXE") or None)


class OneClickE2E(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory(prefix="git-ship-e2e-"))
        self.base = Path(temp)
        self.repo = self.base / "work tree"
        self.remote = self.base / "remote.git"
        self.out = []
        self.env = {name: value for name, value in git_ship_env.safe_git_env().items()
                    if not name.upper().startswith(("GIT_", "AWX_SHIP_", "AWX_PUBLISH_"))}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_ALLOW_PROTOCOL="file", GIT_TERMINAL_PROMPT="0",
                        GIT_OPTIONAL_LOCKS="0", AWX_GIT_EXE=GIT, AWX_NONINTERACTIVE="1")
        self.enterContext(mock.patch.dict(os.environ, self.env, clear=True))
        self.git(self.base, "init", "--bare", self.remote)
        self.git(self.base, "init", "-b", BRANCH, self.repo)
        self.configure(self.repo)
        self.git(self.repo, "remote", "add", "origin", self.remote)
        self.write(".gitignore", "var/\nscripts/ignored.py\n")
        self.hook("pre-commit", "exit 0")
        self.hook("pre-push", '[ "$AWX_PUBLISH_APPROVED" = 1 ]')
        self.git(self.repo, "config", "core.hooksPath", ".githooks")
        self.write("main/java/Example.java", "class Example {}\n")
        self.write("main/resources/static/old.js", "const obsolete = true;\n")
        self.write("scripts/eol.py", "x = 1\ny = 2\n")
        self.write("scripts/foreign.py", "x = 0\n")
        self.commit(self.repo, "fixture baseline", ".")
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.repo, "push", "origin", BRANCH)
        self.before = self.head()
        self.g = easy.git_ship.Git(str(self.repo), GIT)

    def git(self, cwd, *args):
        proc = subprocess.run(
            [GIT, "--no-optional-locks", "-C", str(cwd), *map(str, args)],
            env=os.environ.copy(), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=45,
        )
        if proc.returncode:
            self.fail(f"Git {args[0]} exited {proc.returncode}: {report.redact_text(proc.stderr, self.base)}")
        return proc.stdout.strip()

    def configure(self, repo):
        for key, value in {"user.name": "Ship Fixture", "user.email": "ship@example.invalid",
                           "core.autocrlf": "false", "commit.gpgSign": "false"}.items():
            self.git(repo, "config", key, value)

    def write(self, path, data, repo=None):
        path = (repo or self.repo) / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
        return path

    def hook(self, name, script):
        self.write(f".githooks/{name}", f"#!/bin/sh\n{script}\n").chmod(0o755)

    def commit(self, repo, message, *paths):
        self.git(repo, "add", "--", *paths)
        self.git(repo, "commit", "-m", message)
        return self.git(repo, "rev-parse", "HEAD")

    def head(self):
        return self.git(self.repo, "rev-parse", "HEAD")

    def remote_head(self):
        return self.git(self.remote, "rev-parse", REF)

    def index(self):
        return (self.repo / ".git/index").read_bytes()

    def run_ship(self, expected=0, **kwargs):
        self.out.clear()
        kwargs.setdefault("allow_local_remote", True)
        rc = easy.one_click_ship_flow(self.g, self.repo, out=self.out.append, **kwargs)
        rendered = "\n".join(self.out)
        self.assertEqual(expected, rc, rendered)
        self.assertEqual(list("12345678"), re.findall(r"^([1-8])\. ", rendered, re.M))
        return rendered

    def receipt(self):
        receipt = json.loads((self.repo / report.LAST_SHIP_JSON).read_text(encoding="utf-8"))
        self.assertTrue(set(report.LEGACY_KEYS) <= receipt.keys())
        return receipt

    def check_published_tree(self, local, published):
        self.assertEqual(self.remote_head(), published)
        self.assertEqual(self.git(self.repo, "rev-parse", f"{local}^{{tree}}"),
                         self.git(self.remote, "rev-parse", f"{published}^{{tree}}"))

    def advance_remote(self, name, content):
        other = self.base / f"writer-{Path(name).stem}"
        self.git(self.base, "clone", "--branch", BRANCH, self.remote, other)
        self.configure(other)
        self.write(name, content, repo=other)
        oid = self.commit(other, "remote fixture change", name)
        self.git(other, "push", "origin", BRANCH)
        return oid

    def coordinator_claim(self, path):
        store = coordinator.Store(self.repo / "var/central-coord")
        with store.mutex():
            doc = store.load()
            claim = coordinator._entry("fixture", os.getpid(), 120, coordinator.utc_now())
            doc["claims"].append({**claim, "paths": [path]})
            store.save(doc)

    def test_full_ship_and_idempotent_second_run(self):
        self.write("main/java/Example.java", "class Example { int x; }\n")
        self.write("docs/ship.md", "Shipping guide\n")
        self.write("scripts/ignored.py", "hidden = True\n")
        (self.repo / "main/resources/static/old.js").unlink()
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "fixture-original"}):
            self.run_ship()
            self.assertEqual("fixture-original", os.environ["AWX_PUBLISH_APPROVED"])
        sha = self.head()
        self.assertNotEqual(self.before, sha)
        self.check_published_tree(sha, sha)
        self.assertCountEqual(self.git(self.repo, "diff-tree", "--no-commit-id", "--name-status", "-r", sha).splitlines(),
                              ["M\tmain/java/Example.java", "A\tdocs/ship.md", "D\tmain/resources/static/old.js"])
        message = self.git(self.repo, "show", "-s", "--format=%B", sha)
        self.assertTrue(message.startswith("refactor(mixed): restructure "))
        for field in ("Reason:", "Verify:", "Constraint:"):
            self.assertIn(field, message)
        receipt = self.receipt()
        self.assertEqual((sha, sha, sha), tuple(receipt[k] for k in ("commitSha", "localSha", "remoteSha")))
        self.assertEqual({"backend-core": 1, "docs-skills": 1, "web-ui": 1}, receipt["domainCounts"])
        self.assertEqual(["scripts/ignored.py"], receipt["ignoredCoreLeaks"])
        self.assertEqual((3, True, True, "direct-fast-forward", 1), tuple(receipt[k] for k in
                         ("shipped", "pushed", "verified", "pushMode", "pushAttempts")))
        self.assertEqual(("verified-remote", "verified-remote"), tuple(receipt[k] for k in
                         ("outcome", "publicationStatus")))
        self.assertNotIn(str(self.base), json.dumps(receipt))
        self.run_ship()
        self.assertEqual(self.head(), sha)
        receipt = self.receipt()
        self.assertEqual(("noop", "noop", 0, False, True, None), tuple(receipt[k] for k in
                         ("status", "pushMode", "shipped", "pushed", "verified", "commitSha")))
        self.assertEqual(("noop", "verified-remote"), tuple(receipt[k] for k in
                         ("outcome", "publicationStatus")))

    def test_scope_holds_foreign_staging_claims_crlf_and_bulk_deletions(self):
        bulk = [f"main/java/bulk/File{i}.java" for i in range(16)]
        for path in bulk:
            self.write(path, "// tracked fixture\n")
        self.commit(self.repo, "bulk baseline", *bulk)
        for path in bulk:
            (self.repo / path).unlink()
        self.write("scripts/foreign.py", "x = 5\n")
        self.git(self.repo, "add", "scripts/foreign.py")
        foreign = self.git(self.repo, "ls-files", "--stage", "scripts/foreign.py")
        self.write("scripts/eol.py", b"x = 1\r\ny = 2\r\n")
        coord_path, lease_path = "scripts/coord.py", "scripts/lease.py"
        for path in (coord_path, lease_path, "docs/stable.md"):
            self.write(path, "fixture content\n")
        self.coordinator_claim(coord_path)
        claim_path = f"{scope_lease.BASE}/other/scope-claim-fixture.json"
        self.write(claim_path, json.dumps({
            "schemaVersion": scope_lease.CLAIM_SCHEMA, "taskId": "other", "topic": "other",
            "agent": "fixture", "targets": [{"path": lease_path}],
        }))
        self.run_ship()
        self.assertEqual(foreign, self.git(self.repo, "ls-files", "--stage", "scripts/foreign.py"))
        self.assertEqual("scripts/foreign.py", self.git(self.repo, "diff", "--cached", "--name-only"))
        self.assertEqual("docs/stable.md", self.git(self.repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"))
        receipt = self.receipt()
        self.assertEqual(("partial-ship", "verified-remote", True), tuple(receipt[k] for k in
                         ("outcome", "publicationStatus", "partialShip")))
        self.assertEqual(set(bulk + [coord_path, lease_path, "scripts/eol.py", "scripts/foreign.py"]),
                         set(receipt["remainingChanges"]))
        for path, reason in ((coord_path, "coordinator-claim"), (lease_path, "foreign-lease"),
                             ("scripts/eol.py", "crlf-only"), ("scripts/foreign.py", "staged-or-unmerged")):
            self.assertIn(reason, receipt["holds"][path])
        exclusions = {entry["path"]: entry["reason"] for entry in receipt["excluded"]}
        self.assertIn(claim_path, exclusions)
        exclusions.pop(claim_path)
        self.assertEqual(dict.fromkeys(bulk, "quarantined:bulk-delete-wave"), exclusions)
        self.assertTrue(all(not (self.repo / path).exists() for path in bulk))

    def test_blocked_only_outcome_when_every_candidate_is_deferred(self):
        self.write("scripts/foreign.py", "x = 5\n")
        self.git(self.repo, "add", "scripts/foreign.py")
        self.run_ship()
        receipt = self.receipt()
        self.assertEqual(("blocked-only", "verified-remote", "noop", 0), tuple(receipt[k] for k in
                         ("outcome", "publicationStatus", "status", "shipped")))
        self.assertEqual((None, False, True), tuple(receipt[k] for k in
                         ("commitSha", "pushed", "verified")))
        self.assertEqual(["staged-or-unmerged"], receipt["holds"]["scripts/foreign.py"])
        self.assertEqual(["scripts/foreign.py"], receipt["remainingChanges"])

    def test_toctou_drift_defers_only_changed_path(self):
        drift, stable = "scripts/drift.py", "scripts/stable.py"
        self.write(drift, "x = 1\n")
        self.write(stable, "x = 2\n")

        def scan_then_edit(*args, **kwargs):
            result = concurrency.scan_in_isolated_index(*args, **kwargs)
            self.write(drift, "x = 3\n")
            return result

        self.run_ship(scan_fn=scan_then_edit)
        receipt = self.receipt()
        self.assertEqual([drift], receipt["remainingChanges"])
        self.assertIn("toctou-changed", receipt["holds"][drift])
        self.assertEqual(stable, self.git(self.repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"))
        self.assertEqual(b"x = 3\n", (self.repo / drift).read_bytes())

    def test_path_staged_after_scan_stays_in_foreign_index(self):
        foreign, stable = "scripts/late_stage.py", "docs/stable.md"
        self.write(foreign, "x = 42\n")
        self.write(stable, "stable change\n")

        def scan_then_stage(*args, **kwargs):
            result = concurrency.scan_in_isolated_index(*args, **kwargs)
            self.git(self.repo, "add", "--", foreign)
            return result

        self.run_ship(scan_fn=scan_then_stage)
        self.assertEqual(foreign, self.git(self.repo, "diff", "--cached", "--name-only"))
        self.assertEqual("x = 42", self.git(self.repo, "show", f":{foreign}"))
        self.assertEqual(stable, self.git(self.repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"))
        self.assertEqual(["staged-or-unmerged"], self.receipt()["holds"][foreign])

    def test_coordinator_claim_acquired_after_scan_defers_candidate(self):
        claimed, stable = "scripts/new_claim.py", "docs/stable.md"
        self.write(claimed, "x = 42\n")
        self.write(stable, "stable change\n")

        def scan_then_claim(*args, **kwargs):
            result = concurrency.scan_in_isolated_index(*args, **kwargs)
            self.coordinator_claim(claimed)
            return result

        self.run_ship(scan_fn=scan_then_claim)
        self.assertEqual(stable, self.git(self.repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"))
        self.assertEqual(["coordinator-claim"], self.receipt()["holds"][claimed])

    def test_operation_started_after_scan_stops_before_commit(self):
        self.write("docs/race.md", "keep work\n")
        index = self.index()

        def scan_then_start_merge(*args, **kwargs):
            result = concurrency.scan_in_isolated_index(*args, **kwargs)
            self.write(".git/MERGE_HEAD", self.before + "\n")
            return result

        rendered = self.run_ship(easy.git_ship.EXIT_POLICY, scan_fn=scan_then_start_merge)
        self.assertIn("MERGE_IN_PROGRESS", rendered)
        self.assertEqual((self.before, self.before, index), (self.head(), self.remote_head(), self.index()))

    def test_two_clean_projections_and_noop_after_projection(self):
        self.write("docs/seed.md", "direct seed\n")
        self.run_ship()
        self.assertEqual("direct-fast-forward", self.receipt()["pushMode"])
        for round_no in (1, 2):
            path = f"docs/remote-{round_no}.md"
            contents = f"remote round {round_no}\n"
            remote_base = self.advance_remote(path, contents)
            self.write(path, contents)
            self.write(f"scripts/project-{round_no}.py", f"x = {round_no}\n")
            self.run_ship()
            receipt = self.receipt()
            self.assertEqual("clean-projection", receipt["pushMode"])
            self.assertTrue(receipt["localHeadPreserved"])
            self.assertEqual("commit-chain-1to1", receipt["projection"].get("projectionMode"))
            self.assertEqual(("verified-remote", "verified-remote"), tuple(receipt[k] for k in
                             ("outcome", "publicationStatus")))
            local, published = self.head(), self.remote_head()
            self.assertNotEqual(local, published)
            self.assertEqual(local, receipt["localSha"])
            self.assertEqual(published, receipt["remoteSha"])
            self.assertEqual(remote_base, self.git(self.remote, "rev-parse", f"{published}^"))
            self.check_published_tree(local, published)
            self.run_ship()
            noop_receipt = self.receipt()
            self.assertEqual((local, published, "noop"), (self.head(), self.remote_head(), noop_receipt["status"]))
            self.assertEqual(("already-published-candidate", "verified-remote"), tuple(noop_receipt[k] for k in
                             ("outcome", "publicationStatus")))
            self.assertNotEqual(noop_receipt["localSha"], noop_receipt["remoteSha"])

    def test_auth_preflight_stops_once_and_redacts_401_403_429(self):
        self.git(self.repo, "remote", "set-url", "origin", "https://github.com/UnlimitedAbandonWare/AbandonWareAi.git")
        index = self.index()
        sentinel = "fixture-value-must-be-redacted"
        for code, status in ((401, "AUTH_REQUIRED"), (403, "AUTH_REQUIRED"), (429, "RATE_LIMITED")):
            with self.subTest(code=code):
                auth = mock.Mock(return_value={"ok": False, "status": status, "http_status": code,
                                               "reason": f"token={sentinel}", "remediation": "인증 설정 점검"})
                own = mock.Mock(side_effect=AssertionError("ownership must not run after auth failure"))
                rendered = self.run_ship(easy.git_ship.EXIT_POLICY, auth_check_fn=auth, ownership_fn=own)
                auth.assert_called_once()
                own.assert_not_called()
                receipt = self.receipt()
                self.assertEqual(("auth", status, code), (receipt["failedStep"], receipt["authStatus"], receipt["authHttpStatus"]))
                self.assertIn("인증 설정 점검", rendered)
                self.assertFalse(sentinel in rendered or sentinel in json.dumps(receipt))
                self.assertEqual(self.before, self.head())
                self.assertEqual(index, self.index())
                self.assertFalse((self.repo / concurrency.SHIP_LOCK_REL).exists())

    def test_transient_push_retries_existing_unpushed_head(self):
        path = "docs/pending.md"
        self.write(path, "pending local commit\n")
        pending = self.commit(self.repo, "local pending", path)
        run = self.g.run
        failures = iter(["connection timed out", "connection reset by peer"])
        pushes, sleeps = [], []

        def transport(args, **kwargs):
            if args[0] == "push":
                pushes.append(args)
                error = next(failures, None)
                if error:
                    return 128, "", error
            return run(args, **kwargs)

        def sync_without_delay(*args, **kwargs):
            return sync.sync_and_push(*args, **kwargs, sleep_fn=sleeps.append)

        self.g.run = transport
        self.run_ship(sync_fn=sync_without_delay)
        receipt = self.receipt()
        self.check_published_tree(pending, pending)
        self.assertEqual((3, [1, 2], 3), (len(pushes), sleeps, receipt["pushAttempts"]))
        self.assertEqual((None, True, True), (receipt["commitSha"], receipt["pushed"], receipt["verified"]))
        self.assertNotIn("AWX_PUBLISH_APPROVED", os.environ)

    def test_actual_remote_divergence_preserves_local_commit_and_worktree(self):
        remote = self.advance_remote("docs/other.md", "remote work\n")
        local_path = self.write("docs/local.md", "local work\n")
        self.run_ship(easy.git_ship.EXIT_ERROR)
        receipt = self.receipt()
        self.assertEqual(("push", "conflict", 0, True), tuple(receipt[k] for k in
                         ("failedStep", "status", "pushAttempts", "localHeadPreserved")))
        self.assertEqual(("local-commit-only", "local-commit-only", False, False), tuple(receipt[k] for k in
                         ("outcome", "publicationStatus", "pushed", "verified")))
        self.assertEqual(self.head(), receipt["commitSha"])
        self.assertEqual(remote, self.remote_head())
        self.assertEqual(b"local work\n", local_path.read_bytes())
        self.assertTrue(receipt["nextActions"])

    def test_real_secret_excluded_while_clean_work_ships(self):
        # Generated scanner-shaped fixture. Never emit its bytes in a failed assertion.
        fixture = "sk-" + "QZ" * 16
        secret_rel = "scripts/비공개 설정.py"
        secret_path = self.write(secret_rel, f'API_KEY = "{fixture}"\n')
        self.write("docs/clean.md", "clean work\n")
        rendered = self.run_ship()
        receipt = self.receipt()
        self.assertFalse(fixture in rendered or fixture in json.dumps(receipt))
        self.assertTrue(secret_path.read_bytes() == f'API_KEY = "{fixture}"\n'.encode())
        self.assertEqual("docs/clean.md", self.git(self.repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"))
        self.assertEqual([{"path": secret_rel, "reason": "secret-scan:openai"}], receipt["excluded"])
        self.assertIn(secret_rel, receipt["holds"])

    def test_precommit_guard_only_finding_excluded_while_clean_work_ships(self):
        guard_fixture = "sk-" + "secret" + "1234567890abcd"
        guard_rel = "scripts/guard_only.py"
        guard_path = self.write(guard_rel, f'TEST_TOKEN = "{guard_fixture}"\n')
        self.write("docs/clean.md", "clean work\n")
        guard_script = str(Path(__file__).resolve().parent / "git_staged_guard.py").replace("\\", "/")
        py_exe = sys.executable.replace("\\", "/")
        self.hook("pre-commit", f'"{py_exe}" -B "{guard_script}" --root .')
        rendered = self.run_ship()
        receipt = self.receipt()
        self.assertFalse(guard_fixture in rendered or guard_fixture in json.dumps(receipt))
        self.assertEqual(guard_path.read_bytes(), f'TEST_TOKEN = "{guard_fixture}"\n'.encode())
        self.assertEqual("docs/clean.md", self.git(self.repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"))
        self.assertIn({"path": guard_rel, "reason": "pre-commit-guard:provider-key"}, receipt["excluded"])
        self.assertIn(guard_rel, receipt["holds"])

    def test_hook_failure_preserves_exact_index_and_redacts_error(self):
        sentinel = "fixture-hook-value"
        self.hook("pre-commit", f"echo 'token={sentinel}' >&2\nexit 1")
        self.write("scripts/foreign.py", "x = 7\n")
        self.git(self.repo, "add", "scripts/foreign.py")
        selected = self.write("docs/rejected.md", "keep work\n")
        index = self.index()
        rendered = self.run_ship(easy.git_ship.EXIT_HOOK)
        receipt = self.receipt()
        self.assertEqual("commit", receipt["failedStep"])
        self.assertIn("commit-failed", receipt["error"])
        self.assertFalse(sentinel in rendered or sentinel in json.dumps(receipt))
        self.assertEqual((self.before, self.before, index, b"keep work\n"),
                         (self.head(), self.remote_head(), self.index(), selected.read_bytes()))
        self.assertFalse((self.repo / ".git/index.lock").exists())

    def test_active_shared_ship_lock_blocks_concurrent_run(self):
        self.write("docs/locked.md", "wait for other owner\n")
        index = self.index()
        lock_type = concurrency.ShipLock
        with lock_type(self.repo):
            with mock.patch.object(concurrency, "ShipLock", side_effect=lambda root, timeout_s: lock_type(root, 0.05)) as acquire:
                rendered = self.run_ship(easy.git_ship.EXIT_LOCK)
            acquire.assert_called_once_with(self.repo, timeout_s=30.0)
            receipt = self.receipt()
            self.assertEqual("lock", receipt["failedStep"])
            self.assertEqual("same_process_duplicate", receipt["lockFailure"]["category"])
            self.assertEqual((False, self.before, self.before),
                             tuple(receipt[key] for key in ("scopeInspected", "localSha", "remoteSha")))
            self.assertIn("5. 도메인별 파일 수: 미확인", rendered)
            self.assertNotIn("[5/8]", rendered)
        self.assertEqual((self.before, self.before, index), (self.head(), self.remote_head(), self.index()))
        self.run_ship()
        self.assertNotEqual(self.before, self.head())

    def test_permission_denied_reports_uninspected_scope_and_exact_lock_path(self):
        (self.repo / concurrency.DAILY_LOCK_REL).mkdir(parents=True)
        rendered = self.run_ship(easy.git_ship.EXIT_LOCK)
        self.assertIn("접근 권한 오류", rendered)
        self.assertIn(concurrency.DAILY_LOCK_REL, rendered)
        failure = self.receipt()["lockFailure"]
        self.assertEqual(("permission_denied", concurrency.DAILY_LOCK_REL, 0.0),
                         tuple(failure[key] for key in ("category", "lockPath", "waitedSeconds")))
        self.assertIsNone(concurrency.inspect_lock_state(self.repo, concurrency.SHIP_LOCK_REL)["category"])

    def test_orphan_recovery_is_reported_and_receipt_written_under_lock(self):
        rel = concurrency.SHIP_LOCK_REL
        dead_pid = 999_999
        acquired_at = "2026-12-01T01:02:03Z"
        self.write(rel, json.dumps({"pid": dead_pid, "pidStart": 42, "stage": "push",
                                    "acquiredAtUtc": acquired_at, "releasedAtUtc": None}))
        pid_state = concurrency._pid_state
        write_receipt = report.write_ship_receipt

        def inspect_before_write(root, summary, **kwargs):
            for lock_rel in concurrency.LOCK_PATHS:
                diag = concurrency.inspect_lock_state(root, lock_rel)
                self.assertEqual(("same_process_duplicate", "report"), (diag["category"], diag["ownerStage"]))
            return write_receipt(root, summary, **kwargs)

        with mock.patch.object(concurrency, "_pid_state",
                               side_effect=lambda pid: ("exited", None) if pid == dead_pid else pid_state(pid)), \
                mock.patch.object(report, "write_ship_receipt", side_effect=inspect_before_write) as write:
            rendered = self.run_ship()
        write.assert_called_once()
        self.assertIn("[복구] 비정상 종료된 이전 잠금 기록", rendered)
        self.assertEqual([{"lockPath": rel, "deadPid": dead_pid, "deadPidStart": 42,
                           "acquiredAtUtc": acquired_at, "previousStage": "push"}],
                         self.receipt()["recoveredOrphanLocks"])
        self.assertEqual("released", concurrency.inspect_lock_state(self.repo, rel)["ownerStage"])

    def test_ship_waits_for_a_lock_only_owner_then_pushes_and_next_run_noops(self):
        self.write("docs/after-wait.md", "ship after another writer releases the lock\n")
        ready, release = (self.base / name for name in ("lock-ready", "lock-release"))
        script = (
            "from pathlib import Path\nimport sys, time\n"
            f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
            "from git_ship_concurrency import ShipLock\n"
            "root, ready, release = map(Path, sys.argv[1:])\n"
            "with ShipLock(root).configure(stage='fixture-lock-only'):\n"
            "    ready.touch()\n"
            "    deadline = time.monotonic() + 25\n"
            "    while not release.exists() and time.monotonic() < deadline: time.sleep(0.025)\n"
        )
        child = subprocess.Popen([sys.executable, "-B", "-c", script, str(self.repo), str(ready), str(release)],
                                 stdin=subprocess.DEVNULL)
        timer = None

        def capture(line):
            nonlocal timer
            self.out.append(line)
            if line.startswith("[대기]") and timer is None:
                timer = threading.Timer(1.15, release.touch)
                timer.start()

        try:
            deadline = time.monotonic() + 12
            while not ready.exists() and time.monotonic() < deadline and child.poll() is None:
                time.sleep(0.03)
            self.assertTrue(ready.exists())
            with mock.patch.dict(os.environ, {"AWX_SHIP_LOCK_SLICE_S": "0.35", "AWX_SHIP_LOCK_MAX_WAIT_S": "15"}):
                code = easy.one_click_ship_flow(self.g, self.repo, out=capture, allow_local_remote=True)
            rendered = "\n".join(self.out)
            self.assertEqual(0, code, rendered)
            self.assertIn("단계: fixture-lock-only", rendered)
            self.assertIn("[3/8] 앞선 작업 종료 확인 및 잠금 획득 완료", rendered)
        finally:
            if timer is not None:
                timer.join(timeout=5)
            release.touch(exist_ok=True)
            child.wait(timeout=30)

        receipt = self.receipt()
        sha = self.head()
        self.assertEqual(("pushed", sha, sha), (receipt["status"], receipt["commitSha"], receipt["remoteSha"]))
        self.check_published_tree(sha, sha)
        self.run_ship()
        self.assertEqual(("noop", sha), (self.receipt()["status"], self.head()))

    def test_parallel_one_click_waits_across_slices_then_noops_without_duplicate_commit(self):
        self.run_ship()
        prior = (self.repo / report.LAST_SHIP_JSON).read_bytes()
        self.write("docs/concurrent.md", "one commit across both runs\n")
        self.hook("pre-commit", 'touch var/commit-waiting\n'
                  'for i in $(seq 1 60); do\n'
                  '  [ ! -f var/release-commit ] || exit 0\n'
                  '  sleep 0.5\n'
                  'done\nexit 1')
        command = [sys.executable, "-B", str(SCRIPTS / "git_ship_easy.py"), "--one-click", "--root", str(self.repo)]
        env = {**os.environ, "AWX_SHIP_ALLOW_LOCAL_REMOTE": "1", "PYTHONIOENCODING": "utf-8",
               "AWX_SHIP_LOCK_SLICE_S": "0.35", "AWX_SHIP_LOCK_MAX_WAIT_S": "12"}
        ready, release = (self.repo / "var" / name for name in ("commit-waiting", "release-commit"))
        first_log, second_log = (self.base / name for name in ("first.txt", "second.txt"))
        children = []

        def launch(log):
            with log.open("wb") as handle:
                child = subprocess.Popen(command, cwd=self.repo, env=env, stdin=subprocess.DEVNULL,
                                         stdout=handle, stderr=subprocess.STDOUT)
            children.append(child)
            return child

        def read(log):
            return log.read_text(encoding="utf-8", errors="replace")

        def wait_until(condition, child, log):
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and child.poll() is None:
                if condition():
                    return
                time.sleep(0.04)
            self.fail(read(log))

        try:
            first = launch(first_log)
            wait_until(ready.exists, first, first_log)
            held = concurrency.inspect_locks(self.repo)
            self.assertEqual("active_owner", held["category"])
            timeout_env = {**env, "AWX_SHIP_LOCK_MAX_WAIT_S": "0.25"}
            blocked = subprocess.run(command, cwd=self.repo, env=timeout_env, stdin=subprocess.DEVNULL,
                                     capture_output=True, encoding="utf-8", timeout=15)
            self.assertEqual(easy.git_ship.EXIT_LOCK, blocked.returncode, blocked.stdout)
            self.assertIn("활성 작업 대기 초과", blocked.stdout)
            self.assertEqual(prior, (self.repo / report.LAST_SHIP_JSON).read_bytes())
            failed = json.loads((self.repo / report.LAST_FAILED_ATTEMPT_JSON).read_bytes())
            self.assertEqual(held["ownerPid"], failed["lockFailure"]["ownerPid"])
            self.assertEqual("commit", failed["lockFailure"]["ownerStage"])
            self.assertEqual(self.before, failed["lastSuccessfulShip"]["remoteSha"])
            self.assertEqual((self.before, self.before), (failed["localSha"], failed["remoteSha"]))
            self.assertFalse(failed["scopeInspected"])

            second = launch(second_log)
            wait_until(lambda: "[대기]" in read(second_log), second, second_log)
            time.sleep(1.15)
            self.assertIsNone(second.poll(), read(second_log))
        finally:
            release.touch(exist_ok=True)
            for child in children:
                child.wait(timeout=45)

        first_text, second_text = read(first_log), read(second_log)
        self.assertEqual((0, 0), (first.returncode, second.returncode), first_text + second_text)
        self.assertIn("원격 일치를 확인했습니다", first_text)
        self.assertIn("push했고", first_text)
        self.assertIn("[3/8] 앞선 작업 종료 확인 및 잠금 획득 완료", second_text)
        self.assertIn("변경 없음", second_text)
        self.assertEqual("1", self.git(self.repo, "rev-list", "--count", f"{self.before}..HEAD"))
        self.check_published_tree(self.head(), self.head())
        self.assertEqual(("noop", self.head()), (self.receipt()["status"], self.receipt()["localSha"]))

    def test_file_url_plan_does_not_write_index_locks_receipt_or_refs(self):
        self.git(self.repo, "remote", "set-url", "origin", self.remote.as_uri())
        self.write("docs/planned.md", "plan this\n")
        index = self.index()
        git_files = {p.relative_to(self.repo) for p in (self.repo / ".git").rglob("*") if p.is_file()}
        self.run_ship(plan_only=True)
        self.assertEqual((self.before, self.before, index), (self.head(), self.remote_head(), self.index()))
        self.assertEqual(git_files, {p.relative_to(self.repo) for p in (self.repo / ".git").rglob("*") if p.is_file()})
        self.assertFalse((self.repo / "var").exists())

    def test_local_opt_in_preserves_protected_branch_hook_and_operation_checks(self):
        self.git(self.repo, "branch", "-m", "main")
        self.git(self.repo, "config", "--unset", "core.hooksPath")
        self.write(".git/CHERRY_PICK_HEAD", self.before + "\n")
        index = self.index()
        rendered = self.run_ship(easy.git_ship.EXIT_POLICY)
        for issue in ("PROTECTED_BRANCH", "HOOKS_INACTIVE", "CHERRY_PICK_IN_PROGRESS"):
            self.assertIn(issue, rendered)
        self.assertEqual("env", self.receipt()["failedStep"])
        self.assertEqual((self.before, self.before, index), (self.head(), self.remote_head(), self.index()))

    def test_github_verify_failure_reports_existing_push_and_restores_approval(self):
        self.git(self.repo, "remote", "set-url", "origin", "https://github.com/UnlimitedAbandonWare/AbandonWareAi.git")
        auth = mock.Mock(return_value={"ok": True, "status": "OK", "http_status": 200})
        self.write("docs/verify.md", "fixture verification\n")

        def sync_incomplete(g, root, branch, **kwargs):
            self.assertEqual((self.repo, BRANCH), (root, branch))
            self.assertTrue(kwargs["verify_api"])
            self.assertEqual("1", os.environ["AWX_PUBLISH_APPROVED"])
            local = kwargs["head"]
            return {"ok": False, "status": "verify-incomplete", "reason": "remote-verify-incomplete",
                    "localHeadPreserved": True, "publishedOid": local, "remoteAfter": local,
                    "pushMode": "direct-fast-forward", "pushAttempts": 1}

        with mock.patch.object(sync, "_ls_remote_sha", return_value=self.before), \
                mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "fixture-before"}):
            self.run_ship(easy.git_ship.EXIT_VERIFY, auth_check_fn=auth, sync_fn=sync_incomplete)
            self.assertEqual("fixture-before", os.environ["AWX_PUBLISH_APPROVED"])
        receipt = self.receipt()
        self.assertEqual(("verify", True, False, self.head(), self.head()), tuple(receipt[k] for k in
                         ("failedStep", "pushed", "verified", "commitSha", "remoteSha")))
        self.assertEqual(("unverified-remote", "unverified-remote"), tuple(receipt[k] for k in
                         ("outcome", "publicationStatus")))
        self.assertTrue(receipt["branchUrl"].endswith(f"/tree/{BRANCH}"))

    def test_receipt_write_failure_reports_outcome_after_verified_push(self):
        self.write("docs/receipt-write.md", "receipt write failure fixture\n")
        with mock.patch.object(report, "write_ship_receipt",
                               side_effect=OSError("fixture receipt write failure")) as write:
            rendered = self.run_ship(easy.git_ship.EXIT_ERROR)
        write.assert_called_once()
        self.assertIn("보고서 저장 실패 - 반영 상태: verified-remote", rendered)
        self.assertIn("[결과] receipt-write-failed · 게시: verified-remote", rendered)
        self.assertNotEqual(self.before, self.head())
        self.check_published_tree(self.head(), self.head())
        self.assertFalse((self.repo / report.LAST_SHIP_JSON).exists())

    @unittest.skipUnless(os.name == "nt", "requires Windows cmd.exe")
    def test_real_batch_explicit_plan_only(self):
        self.write("docs/batch.md", "batch plan fixture\n")
        index = self.index()
        proc = subprocess.run(
            ["cmd.exe", "/d", "/c", str(BATCH), "--one-click", "--plan-only", "--root", str(self.repo)],
            cwd=self.base, env={**os.environ, "AWX_SHIP_ALLOW_LOCAL_REMOTE": "1"},
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=45,
        )
        rendered = report.redact_text(proc.stdout + proc.stderr, self.base)
        self.assertEqual(0, proc.returncode, rendered)
        self.assertIn("최종 반영 보고", rendered)
        self.assertEqual(list("12345678"), re.findall(r"^([1-8])\. ", rendered, re.M))
        self.assertEqual((self.before, self.before, index), (self.head(), self.remote_head(), self.index()))
        self.assertFalse((self.repo / "var").exists())

    @unittest.skipUnless(os.name == "nt", "requires Windows cmd.exe")
    def test_batch_no_arguments_selects_one_click_only_for_direct_launch(self):
        shutil.copyfile(BATCH, self.repo / BATCH.name)
        module_dir = repr(str(SCRIPTS))
        self.write("scripts/git_ship_easy.py", f"import sys\nsys.path.insert(0, {module_dir})\n"
                   "from git_ship_easy import main\nraise SystemExit(main())\n")
        self.write(".git/info/exclude", f"/{BATCH.name}\n/scripts/git_ship_easy.py\n")
        self.write("docs/direct.md", "direct launcher change\n")
        env = {**os.environ, "AWX_SHIP_ALLOW_LOCAL_REMOTE": "1", "AWX_RAG_NO_PAUSE": "1"}
        for flag, expected in (("1", 2), ("", 0), ("0", 0)):
            with self.subTest(flag=flag):
                proc = subprocess.run(["cmd.exe", "/d", "/c", BATCH.name], cwd=self.repo,
                                      env={**env, "AWX_NONINTERACTIVE": flag}, stdin=subprocess.DEVNULL,
                                      capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45)
                self.assertEqual(expected, proc.returncode, report.redact_text(proc.stdout + proc.stderr, self.base))
                self.assertEqual(bool(not expected), "최종 반영 보고" in proc.stdout)
                self.assertEqual(expected == 0, "[Git-Ship-Easy] Starting automatic GitHub sync..." in proc.stdout)
        self.assertNotEqual(self.before, self.head())
        self.assertEqual(self.head(), self.remote_head())
        self.assertEqual("noop", self.receipt()["status"])

    def test_prelock_auth_no_retry_short_wait_rechecks_env_and_broken_pipe_persists(self):
        self.write("docs/sol2_fixes.md", "sol2 coverage\n")
        self.run_ship()
        prior = (self.repo / report.LAST_SHIP_JSON).read_bytes()
        prior_success = (self.repo / report.LAST_SUCCESS_JSON).read_bytes()

        with mock.patch.object(sync, "_ls_remote_sha",
                               side_effect=sync.SyncFailure("push-failed", "remote-unreachable", error="rate-limit exceeded")) as ls_remote:
            self.run_ship(easy.git_ship.EXIT_ERROR)
        ls_remote.assert_called_once()
        self.assertEqual(prior_success, (self.repo / report.LAST_SUCCESS_JSON).read_bytes())
        self.assertEqual(self.head(), self.receipt()["lastSuccessfulShip"]["commitSha"])

        (self.repo / report.LAST_SHIP_JSON).write_bytes(prior)
        with mock.patch.object(sync, "_ls_remote_sha", side_effect=sync.SyncFailure("auth", "auth-error-403")), \
                mock.patch.object(concurrency, "inspect_locks",
                                  side_effect=OSError("simulated lock inspect IO error")):
            self.run_ship(easy.git_ship.EXIT_ERROR)
        self.assertEqual(prior, (self.repo / report.LAST_SHIP_JSON).read_bytes())

        self.write("docs/short_wait.md", "short contention\n")
        env_calls = []
        orig_env = easy._one_click_env
        fake_lock = mock.MagicMock()
        fake_lock.recovered_orphans = []
        fake_lock.waited_s = 0.1
        fake_lock.__enter__.return_value = fake_lock
        fake_lock.__exit__.return_value = False

        def count_env(*args, **kwargs):
            env_calls.append(True)
            return orig_env(*args, **kwargs)

        def broken_out(_text):
            raise BrokenPipeError("console pipe closed")

        with mock.patch.object(concurrency, "ShipLock", return_value=fake_lock), \
                mock.patch.object(easy, "_one_click_env", side_effect=count_env):
            rc = easy.one_click_ship_flow(self.g, self.repo, out=broken_out, allow_local_remote=True)
        self.assertEqual(0, rc)
        self.assertEqual(2, len(env_calls))
        self.assertEqual(self.head(), self.receipt()["commitSha"])


if __name__ == "__main__":
    unittest.main()
