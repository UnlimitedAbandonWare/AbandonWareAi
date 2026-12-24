import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import git_conditional_push as publication

HEAD = "a" * 40
BASE = "b" * 40
REF = "refs/heads/codex/sample"
TARGET = "github.com/example/sample"


class PushTest(unittest.TestCase):
    def test_projection_message_uses_terminal_trailers_only(self):
        source = "a" * 40
        body = f"Summary\r\n\r\nSource-Commit: {source}\r\n\r\nOrdinary body."
        self.assertEqual(publication._projection_message(body, "", source),
                         body + f"\r\n\r\nSource-Commit: {source}\r\n")
        labels = "Reason: keep parsing\nVerify: checked\nConstraint: local\n"
        body = "Summary\n\n" + labels
        expected = body + f"\nSource-Commit: {source}\n"
        self.assertEqual(publication._projection_message(body, labels, source), expected)
        self.assertEqual(publication._projection_message(expected, f"Source-Commit: {source}\n", source),
                         expected)
        with self.assertRaisesRegex(publication.CycleError, "projection-source-trailer-conflict"):
            publication._projection_message(expected, f"Source-Commit: {'b' * 40}\n", source)

    def prepare(self, branch="codex/sample", allow_ref=REF):
        def git_text(_repo, *args):
            return {("branch", "--show-current"): branch,
                    ("config", "--local", "--get", "publish.allowTarget"): TARGET,
                    ("config", "--local", "--get", "publish.allowRef"): allow_ref,
                    ("rev-parse", "--verify", "HEAD"): HEAD,
                    ("symbolic-ref", "--quiet", "HEAD"): REF,
                    ("rev-parse", "--verify", REF): HEAD}.get(args, "")

        self.text = self.enterContext(patch.object(publication, "git_text", side_effect=git_text))
        self.enterContext(patch.object(publication, "exact_root", return_value=True))
        self.enterContext(patch.object(publication, "targets_match", return_value=True))
        self.enterContext(patch.object(publication, "hooks_active", return_value=True))
        self.git = self.enterContext(patch.object(publication, "git", return_value=SimpleNamespace(returncode=0)))
        self.remote = self.enterContext(patch.object(publication, "remote_oid", return_value=BASE))
        self.review = self.enterContext(patch.object(publication, "tool_json", return_value=(0, {
            "verdict": "CLEAN", "candidateOid": HEAD, "reasons": []})))

    def run_plan(self, *, apply=False, offline=True):
        receipt = {}
        publication.push(Path("."), SimpleNamespace(apply=apply, offline_check=offline), receipt)
        return receipt

    def test_ref_mismatch_and_protected(self):
        self.prepare(allow_ref="refs/heads/someone-else")
        with self.assertRaisesRegex(publication.CycleError, "branch-not-approved"):
            self.run_plan()
        self.text.side_effect = None
        for branch in ("main", "master", ""):
            self.text.return_value = branch
            with self.assertRaisesRegex(publication.CycleError, "protected-branch"):
                self.run_plan()
        self.remote.assert_not_called()

    def test_dry_run_noop_divergence_and_blocked_review(self):
        self.prepare()
        self.assertEqual(self.run_plan()["outcome"], "plan")
        self.remote.return_value = HEAD
        self.assertEqual(self.run_plan()["outcome"], "noop")
        self.remote.return_value = BASE
        self.git.return_value = SimpleNamespace(returncode=1)
        with self.assertRaisesRegex(publication.CycleError, "remote-conflict"):
            self.run_plan()
        self.git.return_value = SimpleNamespace(returncode=0)
        self.review.return_value = (1, {"verdict": "BLOCKED", "reasons": ["tree-secret:masked"]})
        with self.assertRaisesRegex(publication.CycleError, "publish-review-blocked"):
            self.run_plan()

    def test_apply_contract_with_mocked_transport_only(self):
        self.prepare()
        with patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "0"}):
            with self.assertRaisesRegex(publication.CycleError, "approval-required"):
                self.run_plan(apply=True, offline=False)
        self.remote.assert_not_called()
        with patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            with self.assertRaisesRegex(publication.CycleError, "approval-required"):
                self.run_plan(apply=True, offline=True)
            self.remote.side_effect = [BASE, BASE, HEAD]
            result = self.run_plan(apply=True, offline=False)
        self.assertEqual(result["outcome"], "pushed")
        self.assertEqual(result["statusClass"], "published_verified")
        mutation = self.git.call_args.args
        self.assertEqual(mutation[-2:], ("origin", f"{REF}:{REF}"))
        self.assertFalse(any("force" in str(arg) for arg in mutation))

    def test_remote_oid_retries_transient_only_and_classifies_auth_or_missing(self):
        with patch.object(publication.time, "sleep") as sleeper:
            with patch.object(publication, "git", side_effect=[
                SimpleNamespace(returncode=128, stdout=b"", stderr=b"fatal: unable to access: timed out"),
                SimpleNamespace(returncode=128, stdout=b"", stderr=b"fatal: connection reset by peer"),
                SimpleNamespace(returncode=0, stdout=f"{BASE}\t{REF}\n".encode(), stderr=b""),
            ]) as git_mock:
                self.assertEqual(publication.remote_oid(Path("."), "codex/sample", False), BASE)
            self.assertEqual(git_mock.call_count, 3)
            self.assertEqual(sleeper.call_count, 2)

        with patch.object(publication.time, "sleep") as sleeper:
            with patch.object(publication, "git", return_value=SimpleNamespace(
                returncode=128, stdout=b"", stderr=b"remote: HTTP 403 authentication failed"
            )):
                with self.assertRaisesRegex(publication.CycleError, "remote-auth-or-permission"):
                    publication.remote_oid(Path("."), "codex/sample", False)
            sleeper.assert_not_called()

        with patch.object(publication, "git", return_value=SimpleNamespace(returncode=0, stdout=b"", stderr=b"")):
            with self.assertRaisesRegex(publication.CycleError, "remote-branch-missing"):
                publication.remote_oid(Path("."), "codex/sample", False)

    def test_verify_remote_api_failure_marks_incomplete(self):
        self.prepare()
        with patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.remote.side_effect = [BASE, BASE, HEAD]
            with patch.object(publication, "verify_github_api", return_value={
                "ok": False, "reason": "github-api-unavailable"
            }):
                receipt = {}
                with self.assertRaisesRegex(publication.CycleError, "remote-verify-incomplete"):
                    publication.push(Path("."), SimpleNamespace(
                        apply=True, offline_check=False, verify_remote_api=True,
                        allow_clean_projection=False, verify_path=[]), receipt)
                self.assertEqual(receipt["statusClass"], "pushed_verify_incomplete")
                self.assertEqual(receipt["publishedOid"], HEAD)

    def test_verify_github_api_handles_ref_cdn_lag_and_retries(self):
        tree_sha = "c" * 40
        blob_sha = "d" * 40
        responses = [
            {"sha": HEAD, "commit": {"tree": {"sha": tree_sha}}},
            {"object": {"sha": BASE}},
            {"object": {"sha": HEAD}},
            {"sha": blob_sha},
        ]
        with patch.object(publication, "_github_get_json", side_effect=responses) as get_mock, \
                patch.object(publication.time, "sleep") as sleeper, \
                patch.object(publication, "git_text", side_effect=[tree_sha, blob_sha]):
            res = publication.verify_github_api(
                Path("."), TARGET, "codex/sample", HEAD, ["scripts/sample.py"])
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["remoteBranchSha"], HEAD)
        self.assertEqual(sleeper.call_count, 1)
        self.assertEqual(get_mock.call_count, 4)

    def test_absorbed_remote_ff_projects_1to1_without_losing_remote_commit(self):
        import subprocess
        import tempfile

        def rgit(repo, *args):
            return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            remote = root / "remote.git"
            subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
            work = root / "work"
            work.mkdir()
            rgit(work, "init", "-b", "codex/sample")
            rgit(work, "config", "user.name", "Test")
            rgit(work, "config", "user.email", "test@example.com")
            (work / "a.txt").write_text("v1\n", encoding="utf-8")
            (work / "r.txt").write_text("base\n", encoding="utf-8")
            rgit(work, "add", "a.txt", "r.txt")
            rgit(work, "commit", "-m", "init")
            src_head = rgit(work, "rev-parse", "HEAD")

            # Remote advances one fast-forward commit r1 touching only r.txt
            pub = root / "pub"
            subprocess.run(["git", "clone", str(work), str(pub)], check=True, capture_output=True)
            rgit(pub, "config", "user.name", "RemoteBot")
            rgit(pub, "config", "user.email", "bot@example.com")
            prev_pub = rgit(pub, "rev-parse", "HEAD")
            (pub / "r.txt").write_text("remote-v2\n", encoding="utf-8")
            rgit(pub, "add", "r.txt")
            rgit(pub, "commit", "-m", "remote advance")
            rgit(pub, "push", str(remote), "HEAD:refs/heads/codex/sample")
            new_base = rgit(pub, "rev-parse", "HEAD")
            rgit(work, "fetch", str(remote), new_base)

            # Local makes two commits: one touching a.txt, one syncing r.txt
            (work / "a.txt").write_text("v2\n", encoding="utf-8")
            rgit(work, "add", "a.txt")
            rgit(work, "commit", "-m", "local code change", "-m",
                 "Task-Id: local-fixture\nAgent: fixture\nPattern: first\nPattern: second")
            source = rgit(work, "rev-parse", "HEAD")
            (work / "r.txt").write_text("remote-v2\n", encoding="utf-8")
            rgit(work, "add", "r.txt")
            rgit(work, "commit", "-m", "sync r.txt")
            local_head = rgit(work, "rev-parse", "HEAD")
            local_tree = rgit(work, "rev-parse", "HEAD^{tree}")

            self.assertTrue(publication._remote_ff_absorbed(work, prev_pub, new_base, local_head))
            rgit(work, "config", "trailer.task-id.cmd", "echo unexpected > unexpected-trailer.txt")
            state = {"publishedOid": prev_pub, "sourceHead": src_head}
            receipt = {}
            with patch.object(publication, "_save_state"):
                cand = publication._create_or_reuse_projection(
                    work, "codex/sample", new_base, local_head, local_tree, state, receipt
                )
            self.assertEqual(receipt["projectionMode"], "commit-chain-1to1")
            self.assertEqual(receipt["projectedCommitCount"], 1)
            self.assertEqual(rgit(work, "rev-parse", f"{cand}^{{tree}}"), local_tree)
            self.assertEqual(rgit(work, "rev-parse", f"{cand}^"), new_base)
            self.assertEqual(rgit(work, "show", "-s", "--format=%(trailers:only,unfold)", cand),
                             "\n".join(("Task-Id: local-fixture", "Agent: fixture", "Pattern: first",
                                        "Pattern: second", f"Source-Commit: {source}")))
            self.assertFalse((work / "unexpected-trailer.txt").exists())

    def test_verify_github_api_403_ratelimit_falls_back_without_retry(self):
        import hashlib
        import io
        import urllib.error

        tree_sha = "c" * 40
        sample_bytes = b"print('ok')\n"
        blob_sha = hashlib.sha1(f"blob {len(sample_bytes)}\0".encode() + sample_bytes).hexdigest()
        err = urllib.error.HTTPError(
            "https://api.github.com/...", 403, "rate limit exceeded",
            hdrs={"X-RateLimit-Remaining": "0"}, fp=io.BytesIO(b"rate limit exceeded"),
        )
        with patch.object(publication, "_github_get_json", side_effect=err) as get_json, \
                patch.object(publication.time, "sleep") as sleeper, \
                patch.object(publication, "remote_oid", return_value=HEAD), \
                patch.object(publication, "_github_get_bytes", side_effect=[
                    f"From {HEAD} Mon Sep 17 00:00:00 2001\n".encode(),
                    sample_bytes,
                ]), \
                patch.object(publication, "git_text", side_effect=[tree_sha, blob_sha]):
            res = publication.verify_github_api(
                Path("."), TARGET, "codex/sample", HEAD, ["scripts/sample.py"])
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["verificationMethod"], "github-raw-and-ls-remote-rate-limit-fallback")
        self.assertEqual(get_json.call_count, 1)
        sleeper.assert_not_called()

    def test_verify_github_api_retries_commit_and_contents_cdn_lag_never_401_403_429(self):
        import io
        import urllib.error

        tree_sha = "c" * 40
        blob_sha = "d" * 40
        not_found = lambda u: urllib.error.HTTPError(u, 404, "Not Found", hdrs={}, fp=io.BytesIO(b"not found"))
        responses = [
            not_found("https://api.github.com/commits"),
            {"sha": HEAD, "commit": {"tree": {"sha": tree_sha}}},
            {"object": {"sha": HEAD}},
            not_found("https://api.github.com/contents"),
            {"sha": blob_sha},
        ]
        with patch.object(publication, "_github_get_json", side_effect=responses) as get_json, \
                patch.object(publication.time, "sleep") as sleeper, \
                patch.object(publication, "git_text", side_effect=[tree_sha, blob_sha]):
            res = publication.verify_github_api(
                Path("."), TARGET, "codex/sample", HEAD, ["scripts/sample.py"])
        self.assertTrue(res["ok"], res)
        self.assertEqual(sleeper.call_count, 2)
        self.assertEqual(get_json.call_count, 5)

        for code in (401, 403, 429):
            with self.subTest(code=code):
                err = urllib.error.HTTPError(
                    "https://api.github.com/...", code, f"HTTP {code}", hdrs={}, fp=io.BytesIO(b"denied"))
                with patch.object(publication, "_github_get_json", side_effect=err) as no_retry_mock, \
                        patch.object(publication.time, "sleep") as sleeper, \
                        patch.object(publication, "git_text", return_value=tree_sha):
                    fail_res = publication.verify_github_api(
                        Path("."), TARGET, "codex/sample", HEAD, ["scripts/sample.py"])
                self.assertFalse(fail_res["ok"])
                self.assertEqual(fail_res["reason"], f"github-api-http-{code}")
                self.assertEqual(no_retry_mock.call_count, 1)
                sleeper.assert_not_called()


if __name__ == "__main__":
    unittest.main()
