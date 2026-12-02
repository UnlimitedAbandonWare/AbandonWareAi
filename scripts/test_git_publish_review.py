"""Fixture-repo tests for scripts/git_publish_review.py — disposable repos.

Validates: candidate-tree scan, outgoing-history scan, effective push-target
matching, pre-push stdin ref evaluation, ancestry checks. Secret fixture
values are synthentic strings shaped like keys; assertions check that they
are never echoed to stdout.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import git_publish_review as gpr  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "scripts" / "git_publish_review.py"
OLD_TOOL = ROOT / "var" / "gitopt-20261101" / "backup" / "git_publish_review.py"
GOOD_TARGET = "github.com/UnlimitedAbandonWare/AbandonWareAi"
GOOD_URL = "https://github.com/UnlimitedAbandonWare/AbandonWareAi.git"
FAKE_AWS_KEY = "AKIA" + "IOSFODNN7EXAMPLE"  # doc-shaped fixture; split so the literal is not itself a matchable secret
FAKE_AWS_KEY_2 = "AKIA" + "IOSFODNN7EXAMPLF"  # second doc-shaped fixture value


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, timeout=60)


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", str(path)], check=True,
                   capture_output=True, timeout=60)
    git(path, "config", "user.email", "fixture@test")
    git(path, "config", "user.name", "fixture")
    git(path, "config", "commit.gpgsign", "false")
    (path / "ok.txt").write_text("clean\n", encoding="utf-8")
    git(path, "add", "ok.txt")
    assert git(path, "commit", "-m", "init").returncode == 0
    return path


def head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def run_review(repo: Path, *extra: str, stdin: str = "",
               env_extra: dict | None = None, tool: Path = TOOL) -> dict:
    env = dict(os.environ)
    env.pop("AWX_PUBLISH_APPROVED", None)
    if env_extra:
        env.update(env_extra)
    env["PYTHONPATH"] = (str(ROOT / "scripts") + os.pathsep +
                         env.get("PYTHONPATH", ""))
    proc = subprocess.run(
        [sys.executable, "-B", str(tool), "--root", str(repo),
         "--json", *extra],
        input=stdin, capture_output=True, text=True, timeout=180, env=env)
    return {"code": proc.returncode,
            "data": json.loads(proc.stdout) if proc.stdout.strip() else {},
            "stdout": proc.stdout, "stderr": proc.stderr}


@unittest.skipUnless(shutil.which("git"), "git not on PATH")
class PublishReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="git-publish-review-"))
        self.repo = init_repo(self.tmp / "repo")
        self.base = head(self.repo)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def commit_file(self, name: str, text: str, msg: str = "add"):
        (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / name).write_text(text, encoding="utf-8")
        git(self.repo, "add", name)
        assert git(self.repo, "commit", "-m", msg).returncode == 0

    def test_clean_candidate_and_target_is_clean(self):
        git(self.repo, "remote", "add", "origin", GOOD_URL)
        res = run_review(self.repo, "--base", self.base, "--remote", "origin",
                         "--allow-target", GOOD_TARGET)
        self.assertEqual(res["code"], 0, res["stderr"])
        self.assertEqual(res["data"]["verdict"], "CLEAN")
        self.assertEqual(res["data"]["historyScan"]["commitCount"], 0)

    def test_secret_in_candidate_tree_blocks_without_echo(self):
        self.commit_file("conf.txt", f"key={FAKE_AWS_KEY}\n")
        res = run_review(self.repo, "--base", self.base)
        self.assertEqual(res["code"], 1)
        self.assertEqual(res["data"]["verdict"], "BLOCKED")
        self.assertIn("tree-secret-or-path-finding", res["data"]["reasons"])
        self.assertNotIn(FAKE_AWS_KEY, res["stdout"] + res["stderr"])

    def test_path_rule_allowance_cannot_skip_private_path_gate(self):
        path = 'main/resources/models/fixture.py'
        self.commit_file(path, 'safe = True\n')
        allow = self.repo / 'configs/git-guard-allow.json'
        allow.parent.mkdir(parents=True, exist_ok=True)
        allow.write_text(json.dumps({'entries': [{
            'path': path, 'rule': 'private-or-generated-path',
            'oid': git(self.repo, 'rev-parse', 'HEAD:' + path).stdout.strip(),
            'reason': 'must not suppress the private path gate'}]}), encoding='utf-8')
        result = run_review(self.repo, '--base', self.base)
        self.assertEqual(result['code'], 1)
        self.assertTrue(result['data']['treeScan']['findings'])

    def test_secret_removed_in_tip_still_found_in_history(self):
        self.commit_file("gone.txt", f"{FAKE_AWS_KEY}\n")
        (self.repo / "gone.txt").unlink()
        git(self.repo, "add", "-A")
        assert git(self.repo, "commit", "-m", "remove").returncode == 0
        res = run_review(self.repo, "--base", self.base)
        self.assertEqual(res["code"], 1)
        self.assertIn("history-secret-or-truncated", res["data"]["reasons"])
        self.assertTrue(res["data"]["treeScan"]["ok"],
                        "tip tree itself is clean — history must be the finding")

    def test_secret_in_tracked_file_or_merge_still_found_after_removal(self):
        for merge in (False, True):
            with self.subTest(merge=merge):
                base = head(self.repo)
                if merge:
                    self.assertEqual(git(self.repo, "branch", "side").returncode, 0)
                    self.commit_file("first.txt", "first parent\n")
                    first = head(self.repo)
                    self.assertEqual(git(self.repo, "switch", "side").returncode, 0)
                    self.commit_file("second.txt", "other parent\n")
                    self.assertEqual(git(self.repo, "merge", "--no-ff", "--no-commit",
                                         first).returncode, 0)
                self.commit_file("ok.txt", f"{FAKE_AWS_KEY}\n", "introduce fixture")
                self.commit_file("ok.txt", "clean\n", "remove fixture")

                result = run_review(self.repo, "--base", base)
                self.assertEqual(result["code"], 1)
                self.assertTrue(result["data"]["treeScan"]["ok"])
                self.assertIn("history-secret-or-truncated", result["data"]["reasons"])
                self.assertEqual(len(result["data"]["historyScan"]["findings"]), 1)
                self.assertNotIn(FAKE_AWS_KEY, result["stdout"] + result["stderr"])

    def test_wrong_push_target_blocked(self):
        git(self.repo, "remote", "add", "origin", GOOD_URL)
        res = run_review(self.repo, "--base", self.base, "--remote", "origin",
                         "--allow-target", "github.com/SomeoneElse/OtherRepo")
        self.assertEqual(res["code"], 1)
        self.assertTrue(any(r.startswith("push-target-mismatch")
                            for r in res["data"]["reasons"]))

    def test_url_with_embedded_credentials_blocked(self):
        git(self.repo, "remote", "add", "origin",
            "https://user:secret@github.com/UnlimitedAbandonWare/AbandonWareAi.git")
        res = run_review(self.repo, "--base", self.base, "--remote", "origin",
                         "--allow-target", GOOD_TARGET)
        self.assertEqual(res["code"], 1)
        self.assertIn("url-has-credentials", res["data"]["reasons"])
        self.assertNotIn("secret", res["stdout"])

    def test_unknown_base_oid_marks_unknown_not_pass(self):
        res = run_review(self.repo, "--base", "1" * 40)
        self.assertEqual(res["code"], 3)
        self.assertEqual(res["data"]["verdict"], "UNKNOWN")
        self.assertIn("history-not-verifiable", res["data"]["reasons"])

    def test_hook_stdin_multi_ref_blocked(self):
        mine = head(self.repo)
        stdin = (f"refs/heads/a {mine} refs/heads/a {self.base}\n"
                 f"refs/heads/b {mine} refs/heads/b {self.base}\n")
        res = run_review(self.repo, "--hook-stdin", "--base", self.base,
                         stdin=stdin)
        self.assertEqual(res["code"], 1)
        self.assertIn("multi-ref-push", res["data"]["reasons"])

    def test_hook_stdin_branch_delete_blocked(self):
        stdin = f"refs/heads/old {'0'*40} refs/heads/old {self.base}\n"
        res = run_review(self.repo, "--hook-stdin", "--base", self.base,
                         stdin=stdin)
        self.assertEqual(res["code"], 1)
        self.assertIn("push-delete", res["data"]["reasons"])

    def test_hook_stdin_non_fast_forward_blocked(self):
        other = self.tmp / "other"
        subprocess.run(["git", "init", str(other)], check=True,
                       capture_output=True)
        git(other, "config", "user.email", "o@t")
        git(other, "config", "user.name", "o")
        git(other, "config", "commit.gpgsign", "false")
        (other / "x.txt").write_text("diverged\n")
        git(other, "add", "x.txt")
        git(other, "commit", "-m", "foreign")
        foreign_tip = head(other)
        mine = head(self.repo)
        # foreign_tip exists in our object store after fetch-less transport:
        git(self.repo, "fetch", str(other), "HEAD")
        stdin = f"refs/heads/main {mine} refs/heads/main {foreign_tip}\n"
        res = run_review(self.repo, "--hook-stdin", "--base", self.base,
                         stdin=stdin,
                         env_extra={"AWX_PUBLISH_APPROVED": "yes"})
        self.assertEqual(res["code"], 1)
        self.assertIn("non-fast-forward", res["data"]["reasons"])

    def test_hook_stdin_clean_fast_forward_needs_approval_env(self):
        mine = head(self.repo)
        stdin = f"refs/heads/main {mine} refs/heads/main {self.base}\n"
        res = run_review(self.repo, "--hook-stdin", "--base", self.base,
                         stdin=stdin)
        self.assertEqual(res["code"], 1)
        self.assertIn("approval-env-absent", res["data"]["reasons"])
        res2 = run_review(self.repo, "--hook-stdin", "--base", self.base,
                          stdin=stdin,
                          env_extra={"AWX_PUBLISH_APPROVED": "yes"})
        self.assertNotIn("approval-env-absent", res2["data"]["reasons"])

    def test_context_root_checks_full_history_and_parent_at_transport(self):
        import git_shared_context as context

        git(self.repo, "remote", "add", "origin", GOOD_URL)
        manifest = {"sourceSha": self.base, "validatorSha": self.base,
                    "branch": context.WORK_BRANCH, "state": "published"}
        for name in context.GENERATED_FILES:
            (self.repo / name).write_text(
                json.dumps(manifest) if name == "CHECKPOINT.json" else "{}", encoding="utf-8")
            git(self.repo, "add", name)
        git(self.repo, "rm", "--cached", "ok.txt")
        tree = git(self.repo, "write-tree").stdout.strip()
        root = git(self.repo, "commit-tree", tree, "-m", "context root").stdout.strip()
        ref = f"refs/heads/ai-context/{context.WORK_BRANCH}"

        def review(candidate, remote_oid, expected, target_ref=ref, approval="1", seed_sha=self.base):
            return run_review(self.repo, "--hook-stdin", "--remote", "origin",
                              "--allow-target", GOOD_TARGET, "--allow-ref", target_ref,
                              "--expect-context-parent", expected,
                              stdin=f"{candidate} {candidate} {target_ref} {remote_oid}\n",
                              env_extra={"AWX_PUBLISH_APPROVED": approval,
                                         "AWX_CONTEXT_SEED_SHA": seed_sha, "GITHUB_ACTIONS": "true"})

        accepted = review(root, gpr.ZERO_OID, gpr.ZERO_OID)
        self.assertEqual(accepted["code"], 0, accepted)
        self.assertEqual(accepted["data"]["historyScan"]["commitCount"], 1)
        self.assertGreater(accepted["data"]["historyScan"]["scannedBlobCount"], 0)
        child = git(self.repo, "commit-tree", tree, "-p", root, "-m", "context advance").stdout.strip()
        self.assertEqual(review(child, root, root)["code"], 0)
        self.assertIn("context-parent-changed",
                      review(child, gpr.ZERO_OID, root)["data"]["reasons"])
        self.assertIn("context-parent-mismatch",
                      review(child, gpr.ZERO_OID, gpr.ZERO_OID)["data"]["reasons"])
        self.assertIn("context-new-ref-outside-generated-scope",
                      review(self.base, gpr.ZERO_OID, gpr.ZERO_OID)["data"]["reasons"])
        self.assertNotEqual(review(root, gpr.ZERO_OID, gpr.ZERO_OID, "refs/heads/ordinary")["code"], 0)
        self.assertNotEqual(review(root, gpr.ZERO_OID, gpr.ZERO_OID, approval="0")["code"], 0)
        self.assertIn("context-seed-approval-mismatch",
                      review(root, gpr.ZERO_OID, gpr.ZERO_OID, seed_sha="")["data"]["reasons"])

    def test_remote_oid_not_in_object_store_is_unknown(self):
        mine = head(self.repo)
        stdin = f"refs/heads/main {mine} refs/heads/main {'9'*40}\n"
        res = run_review(self.repo, "--hook-stdin", "--base", self.base,
                         stdin=stdin,
                         env_extra={"AWX_PUBLISH_APPROVED": "yes"})
        self.assertIn("remote-oid-unknown", res["data"]["reasons"])

    def test_scan_tree_spawn_count_constant_per_blob(self):
        for i in range(6):
            self.commit_file(f"f{i}.txt", f"clean {i}\n")
        tip = head(self.repo)
        real_run, real_popen = gpr.subprocess.run, gpr.subprocess.Popen
        with mock.patch.object(gpr.subprocess, "run",
                               wraps=real_run), \
             mock.patch.object(gpr.subprocess, "Popen",
                               wraps=real_popen) as m_popen:
            scan = gpr.scan_tree(self.repo, tip)
        total = m_popen.call_count  # every spawn goes through Popen
        self.assertLessEqual(
            total, 3,
            f"blob reads must share one cat-file --batch; got {total} spawns")
        self.assertTrue(scan["ok"])
        self.assertEqual(scan["scannedBlobCount"], scan["fileCount"])

    def test_scan_history_spawn_count_constant_per_blob(self):
        for i in range(5):
            self.commit_file(f"h{i}.txt", f"clean {i}\n", msg=f"add h{i}")
        tip = head(self.repo)
        real_run, real_popen = gpr.subprocess.run, gpr.subprocess.Popen
        with mock.patch.object(gpr.subprocess, "run",
                               wraps=real_run), \
             mock.patch.object(gpr.subprocess, "Popen",
                               wraps=real_popen) as m_popen:
            scan = gpr.scan_history(self.repo, self.base, tip)
        total = m_popen.call_count  # every spawn goes through Popen
        # rev-list + diff-tree per commit (5) + one batch reader = 7;
        # never scales with blob count.
        self.assertLessEqual(
            total, 7,
            f"history blob reads must share one cat-file --batch; got {total}")
        self.assertTrue(scan["ok"])
        self.assertEqual(scan["scannedBlobCount"], 5)

    @unittest.skipUnless(OLD_TOOL.exists(), "pre-change backup copy missing")
    def test_findings_identical_to_per_blob_spawn_path(self):
        self.commit_file("conf.txt", f"key={FAKE_AWS_KEY}\n")
        for i in range(5):
            self.commit_file(f"extra{i}.txt", f"pad {i}\n")
        args = ("--base", self.base)
        old = run_review(self.repo, *args, tool=OLD_TOOL)
        new = run_review(self.repo, *args)
        self.assertEqual(new["code"], 1)
        self.assertEqual(old["data"]["verdict"], new["data"]["verdict"])
        self.assertEqual(old["data"]["reasons"], new["data"]["reasons"])
        for scope in ("treeScan", "historyScan"):
            for key in ("findings", "allowed", "scannedBlobCount"):
                self.assertEqual(old["data"][scope][key],
                                 new["data"][scope][key],
                                 f"{scope}.{key} diverged from old path")
        self.assertNotIn(FAKE_AWS_KEY, new["stdout"] + new["stderr"])

    def _disjoint_findings_fixture(self):
        """Two disjoint secret findings: one only in outgoing history
        (removed before tip), one only in the candidate tree."""
        hist_path, tree_path = "fixtures/history_note.txt", "fixtures/tree_note.txt"
        self.commit_file(tree_path, f"{FAKE_AWS_KEY_2}\n", "add inherited fixture")
        self.base = head(self.repo)
        self.commit_file(hist_path, f"{FAKE_AWS_KEY}\n", "add history fixture")
        hist_commit = head(self.repo)
        self.assertEqual(git(self.repo, "rm", "--", hist_path).returncode, 0)
        self.assertEqual(git(self.repo, "commit", "-m", "drop history fixture").returncode, 0)
        return {"hist": hist_path, "tree": tree_path,
                "hist_oid": git(self.repo, "rev-parse",
                                f"{hist_commit}:{hist_path}").stdout.strip(),
                "tree_oid": git(self.repo, "rev-parse",
                                f"HEAD:{tree_path}").stdout.strip()}

    @staticmethod
    def _path_hit(rows, path):
        wanted = hashlib.sha256(path.encode()).hexdigest()
        return any(row["pathHash"] == wanted for row in rows)

    def _allow_doc_for(self, data, fix):
        """Entries whose 'rule' strings come from an observed CLI run, never a
        fixture guess."""
        entries = []
        for scope, path, oid in (("treeScan", fix["tree"], fix["tree_oid"]),
                                 ("historyScan", fix["hist"], fix["hist_oid"])):
            rule = next((f["rule"] for f in data[scope]["findings"]
                         if f["pathHash"] ==
                         hashlib.sha256(path.encode()).hexdigest()), None)
            assert rule, f"probe run lacks {scope} finding for {path}"
            entries.append({"path": path, "rule": rule, "oid": oid,
                            "reason": "fixture approval"})
        return {"entries": entries}

    def test_allowlist_exact_pin_covers_both_scopes(self):
        fix = self._disjoint_findings_fixture()
        probe = run_review(self.repo, "--base", self.base)
        self.assertEqual(probe["code"], 1)  # unapproved CLI still blocks both
        allow_file = self.tmp / "approved-allowlist.json"
        allow_file.write_text(
            json.dumps(self._allow_doc_for(probe["data"], fix)),
            encoding="utf-8")
        sha = hashlib.sha256(allow_file.read_bytes()).hexdigest()
        res = run_review(self.repo, "--base", self.base,
                         "--allowlist-file", str(allow_file),
                         "--allowlist-sha256", sha)
        self.assertEqual(res["code"], 0, res["stderr"])
        self.assertEqual(res["data"]["verdict"], "CLEAN")
        self.assertTrue(self._path_hit(res["data"]["treeScan"]["allowed"],
                                       fix["tree"]))
        self.assertTrue(self._path_hit(res["data"]["historyScan"]["allowed"],
                                       fix["hist"]))
        self.assertIn(sha, res["stdout"])
        self.assertNotIn(FAKE_AWS_KEY, res["stdout"] + res["stderr"])
        self.assertNotIn(FAKE_AWS_KEY_2, res["stdout"] + res["stderr"])

    def test_allowlist_invalid_pin_or_file_is_unknown(self):
        fix = self._disjoint_findings_fixture()
        probe = run_review(self.repo, "--base", self.base)
        allow_file = self.tmp / "approved-allowlist.json"
        allow_file.write_text(
            json.dumps(self._allow_doc_for(probe["data"], fix)),
            encoding="utf-8")
        malformed = self.tmp / "malformed-allow.json"
        malformed.write_text("{not json", encoding="utf-8")
        cases = {"sha-mismatch": (str(allow_file), "0" * 64),
                 "malformed-json": (str(malformed), hashlib.sha256(
                     malformed.read_bytes()).hexdigest()),
                 "missing-file": (str(self.tmp / "no-such-allow.json"),
                                  "0" * 64)}
        for name, (path, sha) in cases.items():
            with self.subTest(case=name):
                res = run_review(self.repo, "--base", self.base,
                                 "--allowlist-file", path,
                                 "--allowlist-sha256", sha)
                self.assertEqual(res["code"], 3, res["stderr"])
                self.assertEqual(res["data"].get("verdict"), "UNKNOWN",
                                 res["stdout"])

    def test_allowlist_flags_are_an_all_or_nothing_pair(self):
        allow_file = self.tmp / "approved-allowlist.json"
        allow_file.write_text('{"entries": []}', encoding="utf-8")
        sha = hashlib.sha256(allow_file.read_bytes()).hexdigest()
        for extra in (("--allowlist-file", str(allow_file)),
                      ("--allowlist-sha256", sha), ("--allowlist-sha256", "")):
            with self.subTest(flags=extra[0]):
                res = run_review(self.repo, "--base", self.base, *extra)
                self.assertNotEqual(res["code"], 0)
                self.assertNotEqual(res["data"].get("verdict"), "CLEAN")

    def test_hook_rejects_explicit_allowlist(self):
        res = run_review(self.repo, "--hook-stdin", "--allowlist-file", "",
                         "--allowlist-sha256", "")
        self.assertEqual(res["data"]["verdict"], "UNKNOWN")
        self.assertIn("allowlist-override-in-hook-mode", res["data"]["reasons"])

    def test_chat_upload_blocks_in_tree_and_after_deletion(self):
        path = "uploads/chat/synthetic-conversation.md"
        body = "harmless synthetic conversation\n"
        self.commit_file(path, body, "add synthetic upload")
        before = run_review(self.repo, "--base", self.base)
        self.assertEqual(before["code"], 1)
        rule = {"pathHash": hashlib.sha256(path.encode()).hexdigest(),
                "rule": "private-chat-upload-path"}
        self.assertIn(rule, before["data"]["treeScan"]["findings"])
        self.assertEqual(git(self.repo, "rm", "--", path).returncode, 0)
        self.assertEqual(git(self.repo, "commit", "-m", "remove upload").returncode, 0)
        after = run_review(self.repo, "--base", self.base)
        self.assertEqual(after["code"], 1)
        self.assertTrue(after["data"]["treeScan"]["ok"])
        self.assertIn(rule, after["data"]["historyScan"]["findings"])
        self.assertEqual(after["data"]["historyScan"]["scannedBlobCount"], 0)
        self.assertNotIn(path, after["stdout"] + after["stderr"])
        self.assertNotIn(body.strip(), after["stdout"] + after["stderr"])

    def test_private_chat_gitlink_blocks_as_inherited_and_outgoing_path(self):
        paths = ("uploads/chat", "src/uploads/chat/module")
        for path in paths:
            self.assertEqual(git(self.repo, "update-index", "--add", "--cacheinfo",
                                 f"160000,{self.base},{path}").returncode, 0)
        self.assertEqual(git(self.repo, "commit", "-m", "add gitlink").returncode, 0)
        inherited_base = head(self.repo)
        self.commit_file("public.txt", "public\n", "add public file")
        inherited = run_review(self.repo, "--base", inherited_base)
        self.assertEqual(inherited["code"], 1)
        rules = [{"pathHash": hashlib.sha256(path.encode()).hexdigest(),
                  "rule": "private-chat-upload-path"} for path in paths]
        self.assertCountEqual(rules, inherited["data"]["treeScan"]["findings"])
        self.assertTrue(inherited["data"]["historyScan"]["ok"])

        self.assertEqual(git(self.repo, "update-index", "--force-remove", "--",
                             *paths).returncode, 0)
        self.assertEqual(git(self.repo, "commit", "-m", "remove gitlink").returncode, 0)
        outgoing = run_review(self.repo, "--base", self.base)
        self.assertEqual(outgoing["code"], 1)
        self.assertTrue(outgoing["data"]["treeScan"]["ok"])
        self.assertCountEqual(rules, outgoing["data"]["historyScan"]["findings"])

    def test_mid_run_policy_swap_cannot_clear_both_scopes(self):
        """Regression: the default allowlist policy is loaded once per review.
        Policy v1 clears only the tree finding; v2 clears only the history
        finding. If the file changes between what used to be two separate
        loads, one CLI review must not be able to grant both scopes. The swap
        fires after the tree scan, so under the old two-load code both
        findings are suppressed (CLEAN); under a single snapshot one of the
        disjoint findings always survives."""
        fix = self._disjoint_findings_fixture()
        probe = run_review(self.repo, "--base", self.base)
        self.assertEqual(probe["code"], 1)
        doc = self._allow_doc_for(probe["data"], fix)
        tree_entry = next(e for e in doc["entries"] if e["path"] == fix["tree"])
        hist_entry = next(e for e in doc["entries"] if e["path"] == fix["hist"])
        allow = self.repo / "configs" / "git-guard-allow.json"
        allow.parent.mkdir(parents=True, exist_ok=True)
        allow.write_text(json.dumps({"entries": [tree_entry]}),
                         encoding="utf-8")
        v2 = json.dumps({"entries": [hist_entry]})
        real_scan_tree = gpr.scan_tree

        def swap_after_tree_scan(*a, **kw):
            out = real_scan_tree(*a, **kw)
            allow.write_text(v2, encoding="utf-8")  # policy changes mid-review
            return out

        argv = ["git_publish_review.py", "--root", str(self.repo),
                "--base", self.base, "--json"]
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", argv), \
             mock.patch.object(gpr, "scan_tree", swap_after_tree_scan), \
             contextlib.redirect_stdout(buf):
            code = gpr.main()
        data = json.loads(buf.getvalue())
        self.assertEqual(
            code, 1,
            f"two policies in one review granted both findings: {data}")
        self.assertEqual(data["verdict"], "BLOCKED")
        self.assertTrue(
            self._path_hit(data["treeScan"]["findings"], fix["tree"]) or
            self._path_hit(data["historyScan"]["findings"], fix["hist"]),
            "a single policy snapshot cannot suppress both disjoint findings")
        self.assertNotIn(FAKE_AWS_KEY, buf.getvalue())
        self.assertNotIn(FAKE_AWS_KEY_2, buf.getvalue())


if __name__ == "__main__":
    unittest.main()
