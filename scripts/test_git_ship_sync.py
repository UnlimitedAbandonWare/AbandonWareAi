import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
import urllib.request
from unittest.mock import patch

import git_conditional_push as conditional_push
import git_ship
import git_ship_sync


def plain_git(*args, cwd=None, check=True):
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"})
    proc = subprocess.run(
        ["git", "--no-optional-locks", *[str(a) for a in args]],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )
    if check and proc.returncode:
        raise AssertionError(f"git {' '.join(map(str, args))} failed: {proc.stderr or proc.stdout}")
    return proc


def repo_git(repo, *args, check=True):
    return plain_git("-C", str(repo), *args, check=check)


def commit_file(repo, rel, text, message):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    repo_git(repo, "add", "--", rel)
    repo_git(repo, "commit", "-m", message)
    return repo_git(repo, "rev-parse", "HEAD").stdout.strip()


def remote_sha(remote, branch):
    proc = plain_git("ls-remote", str(remote), f"refs/heads/{branch}")
    for line in proc.stdout.splitlines():
        cols = line.split()
        if len(cols) == 2 and cols[1] == f"refs/heads/{branch}":
            return cols[0]
    return None


class InterceptedGit:
    """Delegate all reads to the real temp repo while intercepting push transport."""

    def __init__(self, work, failures):
        self.inner = git_ship.Git(str(work))
        self.failures = list(failures)
        self.push_calls = 0
        self.commands = []

    def run(self, args, timeout=git_ship.GIT_TIMEOUT, input_text=None):
        args = list(args)
        self.commands.append(args)
        if args and args[0] == "push":
            self.push_calls += 1
            if self.push_calls <= len(self.failures):
                return (128, "", self.failures[self.push_calls - 1])
        return self.inner.run(args, timeout=timeout, input_text=input_text)


class GitShipSyncTest(unittest.TestCase):
    def setUp(self):
        # Unit tests must never perform live HTTP; Git transport below is always a temp local path.
        self.urlopen_patch = patch.object(
            urllib.request, "urlopen", side_effect=AssertionError("live network forbidden")
        )
        self.urlopen_patch.start()
        self.addCleanup(self.urlopen_patch.stop)

    def make_pair(self, branch="ship/sync"):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        remote = base / "remote.git"
        work = base / "work"
        work.mkdir()
        plain_git("init", "--bare", str(remote))
        plain_git("init", "-b", branch, cwd=work)
        repo_git(work, "config", "user.name", "Test User")
        repo_git(work, "config", "user.email", "test@example.com")
        repo_git(work, "remote", "add", "origin", str(remote))
        return SimpleNamespace(base=base, remote=remote, work=work, branch=branch)

    def clone_remote(self, pair):
        other = pair.base / "other"
        plain_git("clone", "--branch", pair.branch, str(pair.remote), str(other))
        repo_git(other, "config", "user.name", "Remote Bot")
        repo_git(other, "config", "user.email", "bot@example.com")
        return other

    def sync(self, pair, runner=None, **kwargs):
        runner = runner or git_ship.Git(str(pair.work))
        kwargs.setdefault("verify_api", False)
        kwargs.setdefault("sleep_fn", lambda _seconds: None)
        return git_ship_sync.sync_and_push(runner, pair.work, pair.branch, **kwargs)

    def publish_initial(self, pair):
        head = commit_file(pair.work, "app.py", "print('v1')\n", "initial")
        repo_git(pair.work, "push", "-u", "origin", pair.branch)
        return head

    def install_pre_push_hook(self, pair, script):
        hook = pair.work / ".githooks" / "pre-push"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_bytes(script.encode("utf-8"))
        hook.chmod(0o755)
        repo_git(pair.work, "config", "core.hooksPath", ".githooks")
        return hook

    def test_already_synced_noop(self):
        pair = self.make_pair()
        head = self.publish_initial(pair)
        result = self.sync(pair, verify_api=False)
        self.assertEqual("noop", result["status"], result)
        self.assertEqual(0, result["pushAttempts"])
        self.assertEqual(head, result["publishedOid"])
        self.assertEqual(head, remote_sha(pair.remote, pair.branch))
        self.assertTrue(result["localHeadPreserved"])

        incomplete = self.sync(pair, verify_api=True)
        self.assertFalse(incomplete["ok"])
        self.assertEqual("verify-incomplete", incomplete["status"])
        self.assertEqual("remote-verify-incomplete", incomplete["reason"])

    def test_direct_fast_forward_push(self):
        pair = self.make_pair()
        self.publish_initial(pair)
        head = commit_file(pair.work, "app.py", "print('v2')\n", "local advance")
        result = self.sync(pair)
        self.assertEqual("pushed", result["status"], result)
        self.assertEqual("direct-fast-forward", result["pushMode"])
        self.assertEqual(head, result["candidateOid"])
        self.assertEqual(1, result["pushAttempts"])
        self.assertEqual(head, remote_sha(pair.remote, pair.branch))
        self.assertTrue(result["localHeadPreserved"])

    def test_publish_review_expected_remote_oid_and_minimal_hook_untouched(self):
        review = (Path(__file__).resolve().parent / "git_publish_review.py").as_posix()
        python = Path(sys.executable).resolve().as_posix()
        for hook_kind in ("publish-review", "minimal"):
            with self.subTest(hook_kind=hook_kind):
                pair = self.make_pair(branch=f"ship/cas-{hook_kind}")
                base = self.publish_initial(pair)
                if hook_kind == "publish-review":
                    script = (
                        "#!/bin/sh\n"
                        "line=$(cat)\n"
                        "set -- $line\n"
                        "expected=$(git config --get publish.expectedRemoteOid)\n"
                        "if [ \"$4\" != \"$expected\" ]; then\n"
                        "  echo push-expected-remote-oid-mismatch >&2\n"
                        "  exit 1\n"
                        "fi\n"
                        "export AWX_PUBLISH_APPROVED=1\n"
                        f"printf '%s\\n' \"$line\" | {shlex.quote(python)} -B {shlex.quote(review)}"
                        f" --root . --hook-stdin --allow-ref refs/heads/{pair.branch} --json >/dev/null\n"
                    )
                else:
                    script = "#!/bin/sh\nexit 0\n"
                hook = self.install_pre_push_hook(pair, script)
                hook_before = hook.read_bytes()
                head = commit_file(pair.work, "app.py", f"print('{hook_kind}')\n", f"{hook_kind} advance")
                runner = InterceptedGit(pair.work, [])
                result = self.sync(pair, runner=runner)
                self.assertEqual("pushed", result["status"], result)
                self.assertEqual(head, result["candidateOid"])
                self.assertEqual(head, remote_sha(pair.remote, pair.branch))
                self.assertEqual(hook_before, hook.read_bytes())
                push_cmd = next(
                    cmd for cmd in runner.commands
                    if cmd and (cmd[0] == "push" or (len(cmd) > 2 and cmd[0] == "-c" and cmd[2] == "push"))
                )
                if hook_kind == "publish-review":
                    self.assertEqual(["-c", f"publish.expectedRemoteOid={base}"], push_cmd[:2])
                    self.assertEqual("push", push_cmd[2])
                else:
                    self.assertEqual("push", push_cmd[0])
                    self.assertFalse(any("publish.expectedRemoteOid" in arg for arg in push_cmd))

    def test_clean_projection_bridge_preserves_local_head_and_remote_content(self):
        pair = self.make_pair(branch="ship/projection")
        work = pair.work
        (work / "r.txt").write_text("base\n", encoding="utf-8")
        repo_git(work, "add", "r.txt")
        repo_git(work, "commit", "-m", "initial")
        src_head = repo_git(work, "rev-parse", "HEAD").stdout.strip()
        prev_pub = src_head
        repo_git(work, "push", "-u", "origin", pair.branch)

        other = self.clone_remote(pair)
        commit_file(other, "r.txt", "remote-v2\n", "remote advance")
        repo_git(other, "push", "origin", pair.branch)
        remote_base = repo_git(other, "rev-parse", "HEAD").stdout.strip()

        commit_file(work, "app.py", "print('local')\n", "local code change")
        local_head = commit_file(work, "r.txt", "remote-v2\n", "sync remote content")
        local_tree = repo_git(work, "rev-parse", "HEAD^{tree}").stdout.strip()
        state_path = work / "var" / "git-autocommit" / "publish-state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({
            "schemaVersion": "awx.git-publish-state.v1",
            "branches": {pair.branch: {"publishedOid": prev_pub, "sourceHead": src_head}},
        }), encoding="utf-8")

        result = self.sync(pair)
        self.assertEqual("pushed", result["status"], result)
        self.assertEqual("clean-projection", result["pushMode"])
        self.assertEqual("commit-chain-1to1", result["projection"].get("projectionMode"))
        candidate = result["candidateOid"]
        self.assertNotEqual(local_head, candidate)
        self.assertEqual(candidate, remote_sha(pair.remote, pair.branch))
        self.assertEqual(remote_base, repo_git(work, "rev-parse", f"{candidate}^").stdout.strip())
        self.assertEqual(local_tree, repo_git(work, "rev-parse", f"{candidate}^{{tree}}").stdout.strip())
        self.assertEqual(local_head, repo_git(work, "rev-parse", "HEAD").stdout.strip())
        self.assertTrue(result["localHeadPreserved"])

    def test_transient_retry_backoff_then_success(self):
        pair = self.make_pair()
        self.publish_initial(pair)
        head = commit_file(pair.work, "app.py", "print('retry')\n", "retry advance")
        runner = InterceptedGit(pair.work, [
            "fatal: unable to access remote: connection timed out",
            "fatal: connection reset by peer",
        ])
        sleeps = []
        result = self.sync(pair, runner=runner, max_retries=3, sleep_fn=sleeps.append)
        self.assertEqual("pushed", result["status"], result)
        self.assertEqual(3, result["pushAttempts"])
        self.assertEqual(3, runner.push_calls)
        self.assertEqual([1, 2], sleeps)
        self.assertEqual(head, remote_sha(pair.remote, pair.branch))

    def test_zero_retry_on_401_403_429(self):
        for code in (401, 403, 429):
            with self.subTest(code=code):
                pair = self.make_pair()
                self.publish_initial(pair)
                local_head = commit_file(pair.work, "app.py", f"print('{code}')\n", f"advance {code}")
                runner = InterceptedGit(pair.work, [f"fatal: unable to access remote: HTTP {code}"])
                sleeps = []
                result = self.sync(pair, runner=runner, sleep_fn=sleeps.append)
                self.assertEqual("auth-error", result["status"], result)
                self.assertEqual(1, result["pushAttempts"])
                self.assertEqual(1, runner.push_calls)
                self.assertEqual([], sleeps)
                self.assertEqual(local_head, repo_git(pair.work, "rev-parse", "HEAD").stdout.strip())
                self.assertNotEqual(local_head, remote_sha(pair.remote, pair.branch))

    def test_zero_retry_on_push_conflict_rejection(self):
        pair = self.make_pair()
        self.publish_initial(pair)
        commit_file(pair.work, "app.py", "print('race')\n", "local race")
        runner = InterceptedGit(pair.work, ["rejected non-fast-forward (fetch first)"])
        sleeps = []
        result = self.sync(pair, runner=runner, sleep_fn=sleeps.append)
        self.assertEqual("conflict", result["status"], result)
        self.assertEqual(1, result["pushAttempts"])
        self.assertEqual([], sleeps)
        self.assertIn("steps", result)
        self.assertTrue(any("force-push" in step for step in result["steps"]))
        self.assertTrue(result["localHeadPreserved"])

    def test_real_divergence_returns_conflict_and_preserves_local_commits(self):
        pair = self.make_pair(branch="ship/conflict")
        self.publish_initial(pair)
        other = self.clone_remote(pair)
        remote_head = commit_file(other, "remote-only.txt", "remote\n", "remote divergence")
        repo_git(other, "push", "origin", pair.branch)
        local_head = commit_file(pair.work, "local-only.txt", "local\n", "local divergence")

        result = self.sync(pair)
        self.assertEqual("conflict", result["status"], result)
        self.assertEqual("remote-diverged-not-absorbed", result["reason"])
        self.assertEqual(0, result["pushAttempts"])
        self.assertEqual(remote_head, remote_sha(pair.remote, pair.branch))
        self.assertEqual(local_head, repo_git(pair.work, "rev-parse", "HEAD").stdout.strip())
        self.assertTrue(result["localHeadPreserved"])
        self.assertTrue(any("disposable integration branch" in step for step in result["steps"]))

    def test_post_push_github_sha_tree_blob_verification(self):
        pair = self.make_pair(branch="ship/verify")
        self.publish_initial(pair)
        head = commit_file(pair.work, "app.py", "print('verified')\n", "verified change")
        tree = repo_git(pair.work, "rev-parse", "HEAD^{tree}").stdout.strip()
        blob = repo_git(pair.work, "rev-parse", "HEAD:app.py").stdout.strip()
        urls = []

        def fake_get_json(url):
            urls.append(url)
            if f"/commits/{head}" in url:
                return {"sha": head, "commit": {"tree": {"sha": tree}}}
            if "/git/ref/heads/" in url:
                return {"object": {"sha": head}}
            if "/contents/" in url:
                return {"sha": blob}
            raise AssertionError(f"unexpected GitHub API URL: {url}")

        with patch.object(
            git_ship_sync, "_verification_target", return_value=("github.com/example/sample", None)
        ), patch.object(conditional_push, "_github_get_json", side_effect=fake_get_json):
            result = self.sync(pair, verify_api=True)

        self.assertEqual("pushed", result["status"], result)
        verification = result["verification"]
        self.assertTrue(verification["ok"], verification)
        self.assertEqual(head, verification["remoteBranchSha"])
        self.assertEqual(tree, verification["remoteTreeSha"])
        self.assertEqual(blob, verification["pathChecks"][0]["remoteBlob"])
        self.assertTrue(verification["pathChecks"][0]["ok"])
        self.assertGreaterEqual(len(urls), 3)

    def test_transient_retry_refuses_deleted_or_moved_remote_branch(self):
        pair = self.make_pair(branch="ship/retry-drift")
        self.publish_initial(pair)
        commit_file(pair.work, "app.py", "print('retry-drift')\n", "advance local")
        runner = InterceptedGit(pair.work, ["fatal: connection timed out"])

        def delete_remote_branch(_seconds):
            plain_git("--git-dir", str(pair.remote), "branch", "-D", pair.branch)

        result = self.sync(pair, runner=runner, max_retries=3, sleep_fn=delete_remote_branch)
        self.assertFalse(result["ok"])
        self.assertEqual("conflict", result["status"])
        self.assertEqual("remote-changed-during-retry", result["reason"])
        self.assertEqual(1, runner.push_calls)
        self.assertIsNone(remote_sha(pair.remote, pair.branch))

    def test_direct_fast_forward_seeds_projection_state_for_later_divergence(self):
        pair = self.make_pair(branch="ship/direct-seed")
        self.publish_initial(pair)
        direct_head = commit_file(pair.work, "app.py", "print('direct')\n", "direct advance")
        first = self.sync(pair)
        self.assertEqual("pushed", first["status"])
        self.assertEqual("direct-fast-forward", first["pushMode"])

        other = self.clone_remote(pair)
        commit_file(other, "remote.txt", "from-other\n", "other commit")
        repo_git(other, "push", "origin", pair.branch)

        commit_file(pair.work, "remote.txt", "from-other\n", "absorb remote file")
        local_head = commit_file(pair.work, "app.py", "print('projected')\n", "local advance")
        second = self.sync(pair)
        self.assertEqual("pushed", second["status"], second)
        self.assertEqual("clean-projection", second["pushMode"])
        self.assertEqual("commit-chain-1to1", second["projection"].get("projectionMode"))
        self.assertEqual(local_head, repo_git(pair.work, "rev-parse", "HEAD").stdout.strip())

    def test_mismatched_fetch_and_push_urls_and_local_head_drift(self):
        pair = self.make_pair(branch="ship/mismatch")
        self.publish_initial(pair)
        other_remote = pair.base / "other-remote.git"
        plain_git("init", "--bare", str(other_remote))
        repo_git(pair.work, "remote", "set-url", "--push", "origin", str(other_remote))
        commit_file(pair.work, "app.py", "print('mismatch')\n", "local advance")
        bad = self.sync(pair)
        self.assertFalse(bad["ok"])
        self.assertEqual("error", bad["status"])
        self.assertEqual("remote-url-mismatch", bad["reason"])

        pair_port = self.make_pair(branch="ship/port-mismatch")
        self.publish_initial(pair_port)
        repo_git(pair_port.work, "remote", "set-url", "origin", "ssh://git@github.com:22/UnlimitedAbandonWare/AbandonWareAi.git")
        repo_git(pair_port.work, "remote", "set-url", "--push", "origin", "ssh://git@github.com:2222/UnlimitedAbandonWare/AbandonWareAi.git")
        port_bad = self.sync(pair_port)
        self.assertFalse(port_bad["ok"])
        self.assertEqual("remote-url-mismatch", port_bad["reason"])

        zero_pairs = (
            (
                "https://github.com/UnlimitedAbandonWare/AbandonWareAi.git",
                "https://github.com:0/UnlimitedAbandonWare/AbandonWareAi.git",
            ),
            (
                "ssh://git@github.com/UnlimitedAbandonWare/AbandonWareAi.git",
                "ssh://git@github.com:0/UnlimitedAbandonWare/AbandonWareAi.git",
            ),
        )
        for fetch_url, push_url in zero_pairs:
            with self.subTest(fetch_url=fetch_url, push_url=push_url):
                repo_git(pair_port.work, "remote", "set-url", "origin", fetch_url)
                repo_git(pair_port.work, "remote", "set-url", "--push", "origin", push_url)
                zero_bad = self.sync(pair_port)
                self.assertFalse(zero_bad["ok"])
                self.assertEqual("remote-url-mismatch", zero_bad["reason"])

        pair2 = self.make_pair(branch="ship/head-drift")
        self.publish_initial(pair2)
        head_calls = [0]

        def head_drift_git(_g, _root, args, **_kw):
            if args[:2] == ["check-ref-format", f"refs/heads/{pair2.branch}"]:
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            if args[:2] == ["rev-parse", "--show-toplevel"]:
                return SimpleNamespace(returncode=0, stdout=str(pair2.work), stderr="")
            if args[:2] == ["rev-parse", "--verify"] and args[2] == "HEAD":
                head_calls[0] += 1
                oid = "1" * 40 if head_calls[0] == 1 else "3" * 40
                return SimpleNamespace(returncode=0, stdout=oid, stderr="")
            if args[:2] == ["rev-parse", "--verify"] and args[2].endswith("^{commit}"):
                return SimpleNamespace(returncode=0, stdout="1" * 40, stderr="")
            if args[:2] == ["rev-parse", "--verify"] and args[2].endswith("^{tree}"):
                return SimpleNamespace(returncode=0, stdout="2" * 40, stderr="")
            if args[:2] == ["remote", "get-url"]:
                return SimpleNamespace(returncode=0, stdout=str(pair2.remote), stderr="")
            if args and args[0] == "ls-remote":
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            if args and args[0] == "push":
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            return SimpleNamespace(returncode=1, stdout="", stderr="unexpected")

        with patch.object(git_ship_sync, "_run_git", side_effect=head_drift_git):
            drifted = self.sync(pair2)
        self.assertFalse(drifted["ok"])
        self.assertFalse(drifted["localHeadPreserved"])
        self.assertEqual("local-head-drifted", drifted["reason"])


if __name__ == "__main__":
    unittest.main()
