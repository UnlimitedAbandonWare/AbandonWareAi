"""Six acceptance scenarios using disposable repos and a local bare remote."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from git_auto_commit_policy import gate, git_text, tool_json
from test_git_auto_commit_orchestrator import FAIL, configure_fixture, invoke, make_repo, require_git, seed, write

BRANCH = "codex/test-cycle"
REF = "refs/heads/" + BRANCH
REMOTE_REF = "refs/remotes/origin/" + BRANCH


def install_foreign_lease(repo, target):
    now = datetime.now(timezone.utc)
    topic = "foreign-fixture"
    write(repo, f"__patch_drop__/source-edit-locks/{topic}.lock/lease.json", json.dumps({
        "schemaVersion": "awx.source_edit_session.lease.v1", "leaseId": "f" * 32,
        "taskIdHash": hashlib.sha256(topic.encode()).hexdigest(), "ownerHash": "a" * 64,
        "ownerProcessId": 0, "ownerProcessStartedAtUtc": "", "startedAtUtc": now.isoformat(),
        "topic": topic, "role": "desktop", "ownerId": topic, "root": str(repo),
        "expiresAtUtc": (now + timedelta(hours=1)).isoformat(), "mutationAllowed": True,
        "operation": "worktree-edit", "targetPaths": [target], "coordinationMode": "target-scoped",
    }))


class Matrix(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = make_repo(self.root / "repo", BRANCH)

    def commit(self, *paths, **kwargs):
        code, result = invoke(self.repo, *paths, **kwargs)
        self.assertEqual((code, result["outcome"]), (0, "committed"), result)
        return result["committed"]

    def test_01_valid_change_with_focused_test_and_active_hook(self):
        path = "scripts/feature.py"
        write(self.repo, path, "VALUE = 7\n")
        write(self.repo, "scripts/test_feature.py", "from feature import VALUE\nassert VALUE == 7\n")
        sha = self.commit(path, "scripts/test_feature.py", verify=None, more=("--auto-verify",))
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), sha)
        self.assertEqual((self.repo / ".git/hook-evidence").read_text(encoding="ascii").splitlines(), ["ran"])
        body = git_text(self.repo, "log", "-1", "--format=%B")
        for marker in ("Reason:", "Verify:", "Constraint:", "Task-Id: fixture-auto"):
            self.assertIn(marker, body)

    def test_02_unchanged_file_creates_no_empty_commit(self):
        path = "scripts/noop.py"
        write(self.repo, path, "value = 1\n")
        sha = seed(self.repo, [path])
        code, receipt = invoke(self.repo, path)
        self.assertEqual((code, receipt["outcome"], receipt["committed"]), (0, "noop", None))
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), sha)

    def test_03_failed_verification_preserves_head(self):
        path = "scripts/failure.py"
        write(self.repo, path, "value = 1\n")
        sha = seed(self.repo, [path])
        write(self.repo, path, "value = 2\n")
        code, receipt = invoke(self.repo, path, verify=FAIL)
        self.assertEqual((code, receipt["deferred"], receipt["committed"]), (2, "verification-failed", None))
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), sha)

    def test_04_foreign_staging_lease_and_two_concurrent_commits(self):
        staged, leased, left, right = (f"scripts/{name}.py" for name in ("staged", "leased", "left", "right"))
        write(self.repo, staged, "value = 0\n")
        sha = seed(self.repo, [staged])
        write(self.repo, staged, "value = 1\n")
        require_git(self.repo, "add", "--", staged)
        staged_before = require_git(self.repo, "ls-files", "--stage", "-z", "--", staged)
        staged_blob = require_git(self.repo, "show", f":{staged}")
        write(self.repo, staged, "value = 2\n")
        for path in (leased, left, right):
            write(self.repo, path, "value = 1\n")
        install_foreign_lease(self.repo, leased)
        code, triage = tool_json(self.repo, "git_backlog_triage.py", ["--repo", str(self.repo), "--json"])
        self.assertEqual((code, triage["deferredForeignLease"]), (0, 1))
        self.assertTrue(all(leased not in unit["paths"] for unit in triage["safeUnits"]))
        code, receipt = invoke(self.repo, leased)
        self.assertEqual((code, receipt["deferred"]), (2, "foreign-lease-or-claim"))
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(self.commit, left, task="fixture-left")
            second = executor.submit(self.commit, right, task="fixture-right")
            commits = {first.result(), second.result()}
        self.assertEqual(len(commits), 2)
        self.assertEqual(set(git_text(self.repo, "rev-list", f"{sha}..HEAD").splitlines()), commits)
        self.assertEqual(require_git(self.repo, "ls-files", "--stage", "-z", "--", staged), staged_before)
        self.assertEqual(require_git(self.repo, "show", f":{staged}"), staged_blob)
        self.assertEqual((self.repo / staged).read_text(encoding="utf-8"), "value = 2\n")

    def test_05_divergent_local_bare_origin_and_main_refusal(self):
        base_path = "scripts/base.py"
        write(self.repo, base_path, "value = 1\n")
        base = seed(self.repo, [base_path])
        peer = self.root / "peer"
        require_git(self.root, "clone", "--no-local", str(self.repo), str(peer))
        configure_fixture(peer)
        require_git(peer, "remote", "remove", "origin")
        self.assertEqual(git_text(peer, "rev-parse", "HEAD"), base)
        write(peer, "scripts/peer.py", "value = 2\n")
        remote = seed(peer, ["scripts/peer.py"])
        bare = self.root / "origin.git"
        require_git(self.root, "clone", "--bare", "--no-local", str(peer), str(bare))
        write(self.repo, "scripts/local.py", "value = 3\n")
        local = self.commit("scripts/local.py")
        ref_before = require_git(self.repo, "ls-remote", str(bare), REF)
        self.assertEqual(ref_before.split(b"\t")[0].decode(), remote)
        bundle = self.root / "local-fixture.bundle"
        require_git(bare, "bundle", "create", str(bundle), REF)
        require_git(self.repo, "bundle", "unbundle", str(bundle))
        require_git(self.repo, "update-ref", REMOTE_REF, remote)
        # The real publisher validates a GitHub target. The offline tracking
        # ref comes from the actual local bare origin above, with no network.
        require_git(self.repo, "remote", "add", "origin", gate.INTENDED_REMOTE_URL)
        require_git(self.repo, "config", "--local", "publish.allowTarget", "github.com/UnlimitedAbandonWare/AbandonWareAi")
        require_git(self.repo, "config", "--local", "publish.allowRef", REF)
        code, receipt = tool_json(self.repo, "git_conditional_push.py", ["--repo", str(self.repo), "--offline-check", "--json"])
        self.assertEqual((code, receipt["deferred"], receipt["head"], receipt["remoteOid"]),
                         (2, "remote-conflict", local, remote))
        self.assertEqual(require_git(self.repo, "ls-remote", str(bare), REF), ref_before)
        main = make_repo(self.root / "main", "main")
        code, receipt = tool_json(main, "git_conditional_push.py", ["--repo", str(main), "--offline-check", "--json"])
        self.assertEqual((code, receipt["deferred"]), (2, "protected-branch"))

    def test_06_secret_blob_and_temp_file_are_blocked(self):
        token = "gh" + "p_" + "X" * 24
        write(self.repo, "scripts/contains_token.py", f"VALUE = '{token}'\n")
        write(self.repo, "tests/_tmp_offline/temp.py", "value = 1\n")
        for path, reason in (("scripts/contains_token.py", "secret-scan-blocked"),
                             ("tests/_tmp_offline/temp.py", "forbidden-or-temp-path"),
                             (".env", "forbidden-or-temp-path")):
            code, result = invoke(self.repo, path)
            self.assertEqual((code, result["deferred"]), (2, reason))
            self.assertNotIn(token, json.dumps(result))
        self.assertFalse(git_text(self.repo, "rev-parse", "--verify", "HEAD"))


if __name__ == "__main__":
    unittest.main()
