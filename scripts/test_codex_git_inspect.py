#!/usr/bin/env python3
"""test_codex_git_inspect.py — tests for codex_git_inspect.py.

Every subprocess case builds a throwaway git repo in a temp dir marked
`git config --local demo1.gittest fixture` (the only non-canonical root the
conditional-local-git gate allows). The real checkout's index/refs are never
touched. Mocked cases patch subprocess.run in-process to prove the tool's
own argv/env contract; no case ever runs a git write on this checkout.

    python -B scripts/test_codex_git_inspect.py
"""
from contextlib import redirect_stdout
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOL = HERE / "codex_git_inspect.py"
sys.path.insert(0, str(HERE))
import codex_git_inspect as cgi  # noqa: E402
import conditional_local_git as gate  # noqa: E402

AUTHOR_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
              "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def git(repo: Path, *args, env_extra=None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    return subprocess.run([gate.git_exe(), "-C", str(repo), *args],
                          capture_output=True, check=False, env=env)


class Fixture:
    """Temp git repo: file.txt, sub/other.txt, non-ASCII tracked file."""

    def __init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="awx-inspect-fixture-"))
        repo = self.dir
        assert git(repo, "init", "-q", "-b", "main").returncode == 0
        assert git(repo, "config", "--local", "demo1.gittest",
                   "fixture").returncode == 0
        (repo / "file.txt").write_text("alpha\nbeta\ngamma\n",
                                       encoding="utf-8")
        (repo / "héllo wörld.txt").write_text("unicode\n", encoding="utf-8")
        sub = repo / "sub"
        sub.mkdir()
        (sub / "other.txt").write_text("one\ntwo\n", encoding="utf-8")
        (repo / "bin.dat").write_bytes(b"\x00\x01\x02\x00bin")
        assert git(repo, "add", "file.txt", "sub/other.txt", "bin.dat",
                   "héllo wörld.txt").returncode == 0
        assert git(repo, "commit", "-qm", "init",
                   env_extra=AUTHOR_ENV).returncode == 0

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class InspectCase(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.fx = Fixture()
        self.repo = self.fx.dir

    def tearDown(self):
        self.fx.cleanup()

    def run_tool(self, *argv, env=None) -> tuple[dict, int, str]:
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOL), "--root", str(self.repo),
             *argv], capture_output=True, check=False, timeout=60, env=env)
        try:
            data = json.loads(proc.stdout.decode("utf-8", "replace"))
        except ValueError:
            self.fail("non-JSON tool output: %r stderr=%r"
                      % (proc.stdout[:400], proc.stderr[:400]))
        return data, proc.returncode, proc.stdout.decode("utf-8", "replace")

    def commit_all(self, message="c2"):
        assert git(self.repo, "add", "-A").returncode == 0
        assert git(self.repo, "commit", "-qm", message,
                   env_extra=AUTHOR_ENV).returncode == 0


class HeadRevTests(InspectCase):
    def test_head_rev_json_commit_and_branch(self):
        data, code, _ = self.run_tool("head-rev", "--json")
        self.assertEqual(0, code, data)
        self.assertTrue(data["ok"])
        expected = git(self.repo, "rev-parse", "HEAD").stdout.decode().strip()
        self.assertEqual(expected, data["commit"])
        self.assertEqual(40, len(data["commit"]))
        self.assertEqual("main", data["branch"])
        self.assertFalse(data["detached"])
        self.assertEqual("awx.codex-git-inspect.v1", data["schemaVersion"])

    def test_head_rev_plain_text_is_the_sha(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOL), "--root", str(self.repo),
             "head-rev"], capture_output=True, check=False, timeout=60)
        self.assertEqual(0, proc.returncode)
        expected = git(self.repo, "rev-parse", "HEAD").stdout.decode().strip()
        self.assertEqual(expected, proc.stdout.decode().strip())


class DiffNamesTests(InspectCase):
    def test_clean_tree_reports_no_files(self):
        data, code, _ = self.run_tool("diff-names", "--json")
        self.assertEqual(0, code, data)
        self.assertEqual([], data["files"])
        self.assertEqual(0, data["count"])

    def test_modified_and_untracked(self):
        (self.repo / "file.txt").write_text("alpha\nCHANGED\n",
                                            encoding="utf-8")
        (self.repo / "new.txt").write_text("new\n", encoding="utf-8")
        data, code, _ = self.run_tool("diff-names", "--json")
        self.assertEqual(0, code, data)
        self.assertEqual(["file.txt"], data["files"])
        data, code, _ = self.run_tool("diff-names", "--untracked", "--json")
        self.assertEqual(0, code, data)
        self.assertEqual(["file.txt", "new.txt"], data["files"])
        self.assertEqual(["file.txt"], data["trackedFiles"])
        self.assertEqual(["new.txt"], data["untrackedFiles"])

    def test_scoped_pathspec_filters(self):
        (self.repo / "file.txt").write_text("x\n", encoding="utf-8")
        (self.repo / "sub" / "other.txt").write_text("y\n",
                                                     encoding="utf-8")
        data, code, _ = self.run_tool("diff-names", "--path", "sub",
                                      "--json")
        self.assertEqual(0, code, data)
        self.assertEqual(["sub/other.txt"], data["files"])

    def test_cached_lists_staged_only(self):
        (self.repo / "file.txt").write_text("x\n", encoding="utf-8")
        (self.repo / "sub" / "other.txt").write_text("y\n",
                                                     encoding="utf-8")
        assert git(self.repo, "add", "file.txt").returncode == 0
        data, code, _ = self.run_tool("diff-names", "--cached", "--json")
        self.assertEqual(0, code, data)
        self.assertEqual(["file.txt"], data["files"])

    def test_non_ascii_name_survives_utf8(self):
        (self.repo / "héllo wörld.txt").write_text("u2\n",
                                                   encoding="utf-8")
        data, code, raw = self.run_tool("diff-names", "--json")
        self.assertEqual(0, code, data)
        self.assertEqual(["héllo wörld.txt"], data["files"])
        self.assertIn("héllo wörld.txt", raw)


class RegisteredWorktreeTests(InspectCase):
    def test_registered_worktree_allows_only_explicit_scoped_inventory(self):
        worktree = self.repo / "linked worktree"
        self.assertEqual(0, git(self.repo, "worktree", "add", "--detach", str(worktree)).returncode)
        self.assertEqual(0, git(self.repo, "config", "--local", "--unset", "demo1.gittest").returncode)
        (worktree / "file.txt").write_text("linked change\n", encoding="utf-8")
        (worktree / "other.txt").write_text("untracked\n", encoding="utf-8")
        (worktree / "sub" / ".env").write_text("fixture\n", encoding="utf-8")
        (worktree / "sub" / "visible.txt").write_text("fixture\n", encoding="utf-8")

        def inventory(root, *flags):
            with mock.patch.object(gate, "CANONICAL", self.repo), redirect_stdout(StringIO()) as out:
                code = cgi.main(["--root", str(root), "diff-names", "--json", *flags])
            return code, json.loads(out.getvalue())

        code, data = inventory(worktree, "--registered-worktree", "--untracked", "--path", "file.txt")
        self.assertEqual(0, code, data)
        self.assertEqual(["file.txt"], data["files"])
        code, data = inventory(worktree, "--registered-worktree", "--untracked", "--path", "sub")
        self.assertEqual(0, code, data)
        self.assertEqual(["sub/visible.txt"], data["files"])
        self.assertEqual("repo-not-allowed", inventory(worktree, "--path", "file.txt")[1]["reason"])
        self.assertEqual("registered-worktree-scope-required", inventory(worktree, "--registered-worktree")[1]["reason"])
        self.assertEqual("repo-not-allowed", inventory(worktree / "sub", "--registered-worktree", "--path", "file.txt")[1]["reason"])
        self.assertEqual("forbidden-path", inventory(worktree, "--registered-worktree", "--path", ".env")[1]["reason"])


class DiffStatTests(InspectCase):
    def test_numstat_counts_and_binary(self):
        (self.repo / "file.txt").write_text("alpha\nonly\n",
                                            encoding="utf-8")
        (self.repo / "bin.dat").write_bytes(b"\x00\x09\x08")
        data, code, _ = self.run_tool("diff-stat", "--json")
        self.assertEqual(0, code, data)
        rows = {e["path"]: e for e in data["files"]}
        self.assertEqual(2, rows["file.txt"]["deleted"])
        self.assertEqual(1, rows["file.txt"]["added"])
        self.assertTrue(rows["bin.dat"]["binary"])
        self.assertIsNone(rows["bin.dat"]["added"])
        self.assertEqual(2, data["totalDeleted"])


class FileHashTests(InspectCase):
    def test_worktree_index_and_head_hashes(self):
        data, code, _ = self.run_tool("file-hash", "file.txt", "--json")
        self.assertEqual(0, code, data)
        blob = (self.repo / "file.txt").read_bytes()
        self.assertEqual(hashlib.sha256(blob).hexdigest(),
                         data["worktreeSha256"])
        self.assertEqual(len(blob), data["sizeBytes"])
        self.assertFalse(data["missing"])
        for key, spec in (("indexSha", ":file.txt"),
                          ("headSha", "HEAD:file.txt")):
            want = git(self.repo, "rev-parse", spec).stdout.decode().strip()
            self.assertEqual(want, data[key])
        self.assertEqual(data["worktreeBlobSha"], data["headSha"])

    def test_untracked_and_missing_paths(self):
        (self.repo / "loose.txt").write_text("l\n", encoding="utf-8")
        data, code, _ = self.run_tool("file-hash", "loose.txt", "--json")
        self.assertEqual(0, code, data)
        self.assertIsNone(data["indexSha"])
        self.assertIsNone(data["headSha"])
        self.assertFalse(data["missing"])
        data, code, _ = self.run_tool("file-hash", "gone.txt", "--json")
        self.assertEqual(0, code, data)
        self.assertTrue(data["missing"])

    def test_forbidden_and_invalid_paths_never_reach_git(self):
        for bad in (".env", ".secrets/key", "auth.json", "sub/auth.json"):
            with self.subTest(bad=bad):
                data, code, _ = self.run_tool("file-hash", bad, "--json")
                self.assertEqual(2, code, data)
                self.assertEqual("forbidden-path", data["reason"])
        for bad in ("../outside", "C:/abs/x", "", ".."):
            with self.subTest(bad=bad):
                data, code, _ = self.run_tool("file-hash", bad, "--json")
                self.assertEqual(2, code, data)
                self.assertEqual("invalid-path", data["reason"])
        # Option-like tokens are rejected by argparse before validation.
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOL), "--root", str(self.repo),
             "file-hash", "-O", "--json"], capture_output=True, timeout=60)
        self.assertEqual(2, proc.returncode)


class ChangedSinceTests(InspectCase):
    def test_entries_against_parent(self):
        (self.repo / "file.txt").write_text("v2\n", encoding="utf-8")
        (self.repo / "sub" / "new2.txt").write_text("n\n",
                                                     encoding="utf-8")
        self.commit_all()
        data, code, _ = self.run_tool("changed-since", "HEAD~1", "--json")
        self.assertEqual(0, code, data)
        rows = {e["path"]: e["code"] for e in data["files"]}
        self.assertEqual({"file.txt": "M", "sub/new2.txt": "A"}, rows)

    def test_rename_maps_from_to(self):
        assert git(self.repo, "mv", "file.txt", "renamed.txt").returncode == 0
        self.commit_all("rename")
        data, code, _ = self.run_tool("changed-since", "HEAD~1", "--json")
        self.assertEqual(0, code, data)
        renamed = [e for e in data["files"] if e["code"] == "R"]
        self.assertEqual(1, len(renamed), data)
        self.assertEqual("file.txt", renamed[0]["from"])
        self.assertEqual("renamed.txt", renamed[0]["path"])

    def test_bad_and_invalid_refs(self):
        data, code, _ = self.run_tool("changed-since",
                                      "nosuch-ref-zzz", "--json")
        self.assertEqual(3, code, data)
        self.assertFalse(data["ok"])
        for bad in ("a b", "..", "", "a@{0}", "v1..v2", "a.lock", "a:b",
                    "a//b", "/abs", "a/", "a.", ".hidden/x"):
            with self.subTest(bad=bad):
                data, code, _ = self.run_tool("changed-since", bad,
                                              "--json")
                self.assertEqual(2, code, data)
                self.assertEqual("invalid-ref", data["reason"])
        # Option-like tokens are rejected by argparse before validation.
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOL), "--root", str(self.repo),
             "changed-since", "-x", "--json"], capture_output=True,
            timeout=60)
        self.assertEqual(2, proc.returncode)


class IndexLockTests(InspectCase):
    def test_index_lock_reports_main_worktree_healthy(self):
        data, code, _ = self.run_tool("index-lock", "--json")
        self.assertEqual(0, code, data)
        self.assertTrue(data["ok"])
        self.assertEqual(1, data["worktreeCount"])
        self.assertEqual(0, data["lockedCount"])
        self.assertTrue(data["healthy"])
        main = data["worktrees"][0]
        self.assertTrue(main["main"])
        self.assertFalse(main["locked"])
        self.assertTrue(str(main["index"]).endswith("index"))

    def test_index_lock_observes_but_never_clears(self):
        data, code, _ = self.run_tool("index-lock", "--json")
        lock = Path(str(data["worktrees"][0]["index"]) + ".lock")
        lock.write_text("synthetic owner", encoding="utf-8")
        try:
            data, code, _ = self.run_tool("index-lock", "--json")
            self.assertEqual(0, code, data)
            self.assertEqual(1, data["lockedCount"])
            self.assertFalse(data["healthy"])
            row = data["worktrees"][0]
            self.assertTrue(row["locked"])
            self.assertIsNotNone(row["lockAgeSeconds"])
            self.assertIsNotNone(row["lockBytes"])
            self.assertTrue(lock.exists())  # read-only: lock preserved
        finally:
            lock.unlink()


class PolicyTests(InspectCase):
    def test_repo_not_allowed(self):
        plain = Path(tempfile.mkdtemp(prefix="awx-inspect-plain-"))
        try:
            proc = subprocess.run(
                [sys.executable, "-B", str(TOOL), "--root", str(plain),
                 "head-rev", "--json"], capture_output=True, timeout=60)
            self.assertEqual(3, proc.returncode)
            data = json.loads(proc.stdout.decode("utf-8", "replace"))
            self.assertIn(data["reason"],
                          ("repo-not-allowed", "not-a-git-repo"))
        finally:
            shutil.rmtree(plain, ignore_errors=True)

    def test_fixture_admission_ignores_ambient_git_directory(self):
        env = dict(os.environ, GIT_DIR=str(self.repo / "unrelated-git-dir"))
        data, code, _ = self.run_tool("head-rev", "--json", env=env)
        self.assertEqual(0, code, data)

    def test_timeout_flag_bounds(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOL), "--root", str(self.repo),
             "--timeout", "0", "head-rev", "--json"],
            capture_output=True, timeout=60)
        self.assertEqual(2, proc.returncode)
        data, code, _ = self.run_tool("--timeout", "5", "head-rev", "--json")
        self.assertEqual(0, code, data)


class MockedRunTests(InspectCase):
    def fake_proc(self, payload=b"ok\n", rc=0):
        return subprocess.CompletedProcess([], rc, payload, b"")

    def test_git_argv_carries_lock_and_fsmon_flags(self):
        with mock.patch.object(cgi, "run_owned_capture",
                        return_value=self.fake_proc()) as run:
            cgi.run_git(self.repo, ["rev-parse", "HEAD"], "git", 10)
        argv = run.call_args.args[0]
        self.assertEqual("git", argv[0])
        self.assertEqual(["-c", "core.fsmonitor=false",
                          "--no-optional-locks", "-C", str(self.repo),
                          "rev-parse", "HEAD"], argv[1:])
        kwargs = run.call_args.kwargs
        self.assertEqual("0", kwargs["env"]["GIT_OPTIONAL_LOCKS"])
        self.assertEqual("0", kwargs["env"]["GIT_TERMINAL_PROMPT"])
        self.assertEqual("1", kwargs["env"]["GIT_LITERAL_PATHSPECS"])
        self.assertEqual(subprocess.DEVNULL, kwargs["stdin"])
        self.assertEqual(10, kwargs["timeout"])

    def test_ambient_git_env_is_stripped(self):
        extra = {"GIT_DIR": "x", "GIT_INDEX_FILE": "y"}
        with mock.patch.object(cgi.os, 'environ', dict(os.environ, **extra)), \
                mock.patch.object(cgi, "run_owned_capture",
                           return_value=self.fake_proc()) as run:
            cgi.run_git(self.repo, ["version"], "git", 10)
        env = run.call_args.kwargs["env"]
        self.assertNotIn("GIT_DIR", env)
        self.assertNotIn("GIT_INDEX_FILE", env)

    def test_timeout_maps_to_exit_124_and_denied(self):
        with mock.patch.object(cgi, "run_owned_capture",
                        side_effect=subprocess.TimeoutExpired("git", 1)):
            proc = cgi.run_git(self.repo, ["version"], "git", 1)
        self.assertEqual(124, proc.returncode)
        with self.assertRaises(cgi.Denied) as raised:
            cgi._check_proc(proc, "version")
        self.assertEqual("git-timeout", raised.exception.reason)
        self.assertEqual(3, raised.exception.code)

    def test_oserror_maps_to_git_not_found(self):
        with mock.patch.object(cgi, "run_owned_capture", side_effect=OSError("no git")):
            proc = cgi.run_git(self.repo, ["version"], "git", 1)
        self.assertEqual(127, proc.returncode)
        with self.assertRaises(cgi.Denied) as raised:
            cgi._check_proc(proc, "version")
        self.assertEqual("git-not-found", raised.exception.reason)

    def test_diff_limit_retains_exact_counts_and_partition(self):
        args = cgi.parse_args(["diff-names", "--untracked", "--limit", "2"])
        results = [self.fake_proc("b 파일\0a 파일\0".encode()),
                   self.fake_proc("b 파일\0c 파일\0".encode())]
        with mock.patch.object(cgi, "run_git", side_effect=results):
            code, payload, lines = cgi.cmd_diff_names(self.repo, args, None)
        self.assertEqual(0, code)
        self.assertEqual(["a 파일", "b 파일"], payload["files"])
        self.assertEqual(payload["files"], payload["trackedFiles"])
        self.assertEqual([], payload["untrackedFiles"])
        self.assertEqual(3, payload["count"])
        self.assertEqual(1, payload["omitted"])
        self.assertIn("truncated=true", lines[0])

    def test_capture_temp_error_distinguished_from_git_not_found(self):
        with mock.patch.object(cgi.os, "name", "nt"), \
             mock.patch.object(cgi.tempfile, "TemporaryFile", side_effect=FileNotFoundError("tmp denied")):
            with self.assertRaises(cgi.Denied) as ctx:
                cgi.run_git(self.repo, ["--version"], "git", 5.0)
            self.assertEqual("git-capture-unavailable", ctx.exception.reason)

    def test_index_lock_marks_missing_worktree_unhealthy(self):
        missing = self.repo.parent / "gone-wt"
        raw = f"worktree {self.repo}\n\nworktree {missing}\n".encode("utf-8")
        res = cgi.subprocess.CompletedProcess(["git"], 0, raw, b"")
        with mock.patch.object(cgi, "run_git", side_effect=[
            res, cgi.subprocess.CompletedProcess(["git"], 0, b".git/index\n", b""),
        ]):
            code, payload, _ = cgi.cmd_index_lock(self.repo, cgi.argparse.Namespace(timeout=5.0), None)
        self.assertEqual(0, code)
        self.assertEqual(1, payload["missingCount"])
        self.assertFalse(payload["healthy"])


if __name__ == "__main__":
    unittest.main()
