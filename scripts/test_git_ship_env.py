"""Unit tests for scripts.git_ship_env (d17)."""

from __future__ import annotations

import io
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from urllib.error import HTTPError, URLError

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import git_ship_env as mod  # noqa: E402


def _cp(rc: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(["git"], rc, stdout=stdout, stderr=stderr)


class _FakeHttpResponse:
    def __init__(self, status: int, content_type: str, body: bytes):
        self.status = status
        self._body = body
        self.headers = mock.Mock()
        self.headers.get_content_type.return_value = content_type

    def read(self, n: int = -1) -> bytes:
        return self._body[:n] if n >= 0 else self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class ResolveAndEnvTests(unittest.TestCase):
    def test_resolve_git_exe_explicit(self):
        self.assertEqual(mod.resolve_git_exe("C:/custom/git.exe"), "C:/custom/git.exe")
        self.assertEqual(mod.resolve_git_exe(Path("C:/custom/git.exe")), os.fspath(Path("C:/custom/git.exe")))

    def test_resolve_git_exe_invalid_explicit_is_preserved_without_fallback(self):
        with mock.patch.object(mod.Path, "is_file", return_value=False), mock.patch.object(
            mod.shutil, "which", return_value="C:/fallback/git.exe"
        ) as which:
            self.assertEqual(mod.resolve_git_exe("C:/missing/git.exe"), "C:/missing/git.exe")
            which.assert_not_called()

    def test_resolve_git_exe_windows_preferred_fallback(self):
        with mock.patch.object(mod.Path, "is_file", autospec=True) as is_file, mock.patch.object(
            mod.shutil, "which", return_value="C:/fallback/git.exe"
        ):
            is_file.side_effect = [False, True]
            self.assertEqual(mod.resolve_git_exe(), r"F:\git\cmd\git.exe")

    def test_resolve_git_exe_path_fallback(self):
        with mock.patch.object(mod.Path, "is_file", return_value=False), mock.patch.object(
            mod.shutil, "which", return_value="/usr/bin/git"
        ):
            self.assertEqual(mod.resolve_git_exe(), "/usr/bin/git")

    def test_safe_git_env_strips_overrides_and_sets_noninteractive(self):
        base = {
            "PATH": "C:\\Windows\\System32",
            "GIT_DIR": "bad",
            "GIT_INDEX_FILE": "bad_idx",
            "GIT_ASKPASS": "bad_ask",
            "GIT_SSL_NO_VERIFY": "1",
            "GIT_TRACE": "1",
            "GIT_TRACE_PACKET": "1",
            "GCM_TRACE": "1",
            "GIT_CONFIG_KEY_0": "x",
            "GIT_CONFIG_VALUE_0": "y",
            "SYSTEMROOT": "C:\\Windows",
            "COMSPEC": "C:\\Windows\\System32\\cmd.exe",
        }
        env = mod.safe_git_env(base)
        for bad in (
            "GIT_DIR",
            "GIT_INDEX_FILE",
            "GIT_ASKPASS",
            "GIT_SSL_NO_VERIFY",
            "GIT_TRACE",
            "GIT_TRACE_PACKET",
            "GCM_TRACE",
            "GIT_CONFIG_KEY_0",
            "GIT_CONFIG_VALUE_0",
        ):
            self.assertNotIn(bad, env)
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["GIT_OPTIONAL_LOCKS"], "0")
        self.assertEqual(env["GCM_INTERACTIVE"], "Never")
        if os.name == "nt":
            self.assertIn("SYSTEMROOT", env)
            self.assertIn("COMSPEC", env)

    def test_sanitize_error_redacts_secrets_urls_ansi_and_repo(self):
        secret_sample = (
            "\x1b[31mError\x1b[0m at C:\\AbandonWare\\repo "
            "https://user:secret@github.com/org/repo.git "
            "Authorization: Bearer abcDEF123456.xyz "
            "Basic QWxhZGRpbjpvcGVuIHNlc2FtZQ== "
            "token=" + "ghp_" + "1234567890abcdef1234567890abcdef1234 "
            "api_key=\"" + "github_pat_" + "1234567890abcdef\" "
            + ("a" * 40)
        )
        cleaned = mod.sanitize_error(secret_sample, root=r"C:\AbandonWare\repo")
        self.assertNotIn("\x1b[", cleaned)
        self.assertNotIn("C:\\AbandonWare\\repo", cleaned)
        self.assertNotIn("secret", cleaned)
        self.assertNotIn("ghp_", cleaned)
        self.assertNotIn("github_pat_", cleaned)
        self.assertNotIn("QWxhZGRpbjpvcGVuIHNlc2FtZQ==", cleaned)
        self.assertNotIn("a" * 40, cleaned)
        self.assertIn("<repo>", cleaned)
        self.assertIn("<url>", cleaned)
        self.assertIn("<redacted>", cleaned)


class CheckEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        hooks = self.root / ".githooks"
        hooks.mkdir()
        for name in ("pre-commit", "pre-push"):
            p = hooks / name
            p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            if os.name != "nt":
                p.chmod(0o755)
        self.git_dir = self.root / ".git"
        self.git_dir.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _mock_git(self, overrides=None):
        overrides = overrides or {}
        valid_url = "https://github.com/UnlimitedAbandonWare/AbandonWareAi.git\n"

        def fake_git(_exe, _root, *args, **_kw):
            key = " ".join(args)
            if args and args[0] == "rev-parse" and "--show-toplevel" in args:
                return overrides.get("toplevel", _cp(0, str(self.root) + "\n"))
            if args and args[0] == "rev-parse" and "--path-format=absolute" in args:
                if "MERGE_HEAD" in args:
                    if "revparse_paths" in overrides:
                        return overrides["revparse_paths"]
                    paths = [str(self.git_dir / name) for name in mod._OPERATION_PATHS]
                    return _cp(0, "\n".join(paths) + "\n")
                if "hooks/pre-commit" in args:
                    if "hook_paths" in overrides:
                        return overrides["hook_paths"]
                    return _cp(0, f"{self.root / '.githooks' / 'pre-commit'}\n{self.root / '.githooks' / 'pre-push'}\n")
            if args[:2] == ("symbolic-ref", "--quiet"):
                return overrides.get("symbolic-ref", _cp(0, "refs/heads/codex/owned-runtime-browser-restart\n"))
            if key == "config --get-all core.hooksPath":
                return overrides.get("hooksPath", _cp(0, ".githooks\n"))
            if key == "remote get-url --all -- origin":
                return overrides.get("fetch_url", _cp(0, valid_url))
            if key == "remote get-url --push --all -- origin":
                return overrides.get("push_url", _cp(0, valid_url))
            return _cp(1, "", f"unexpected git call: {key}")

        return fake_git

    def test_environment_ok(self):
        with mock.patch.object(mod, "_git", side_effect=self._mock_git()):
            res = mod.check_environment(self.root, git_exe="git")
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["branch"], "codex/owned-runtime-browser-restart")
        self.assertEqual(res["issues"], [])

    def test_not_repo_root(self):
        with mock.patch.object(
            mod, "_git", side_effect=self._mock_git({"toplevel": _cp(0, str(self.root.parent) + "\n")})
        ):
            res = mod.check_environment(self.root, git_exe="git")
        self.assertFalse(res["ok"])
        self.assertEqual([i["code"] for i in res["issues"]], ["NOT_REPO_ROOT"])

    def test_detached_head_and_protected_branches(self):
        with mock.patch.object(
            mod, "_git", side_effect=self._mock_git({"symbolic-ref": _cp(1, "", "not a symbolic ref")})
        ):
            res = mod.check_environment(self.root, git_exe="git")
        self.assertIn("DETACHED_HEAD", [i["code"] for i in res["issues"]])

        for protected in ("main", "master"):
            with mock.patch.object(
                mod, "_git", side_effect=self._mock_git({"symbolic-ref": _cp(0, f"refs/heads/{protected}\n")})
            ):
                res = mod.check_environment(self.root, git_exe="git")
            self.assertIn("PROTECTED_BRANCH", [i["code"] for i in res["issues"]])

    def test_in_progress_operations(self):
        for fname, code in (
            ("MERGE_HEAD", "MERGE_IN_PROGRESS"),
            ("REBASE_HEAD", "REBASE_IN_PROGRESS"),
            ("CHERRY_PICK_HEAD", "CHERRY_PICK_IN_PROGRESS"),
        ):
            marker = self.git_dir / fname
            marker.write_text("deadbeef\n", encoding="utf-8")
            try:
                with mock.patch.object(mod, "_git", side_effect=self._mock_git()):
                    res = mod.check_environment(self.root, git_exe="git")
                self.assertIn(code, [i["code"] for i in res["issues"]])
            finally:
                marker.unlink(missing_ok=True)

    def test_hooks_validation_missing_or_wrong_or_symlink(self):
        with mock.patch.object(mod, "_git", side_effect=self._mock_git({"hooksPath": _cp(1, "")})):
            res = mod.check_environment(self.root, git_exe="git")
        self.assertIn("HOOKS_INACTIVE", [i["code"] for i in res["issues"]])

        with mock.patch.object(mod, "_git", side_effect=self._mock_git({"hooksPath": _cp(0, ".git/hooks\n")})):
            res = mod.check_environment(self.root, git_exe="git")
        self.assertIn("HOOKS_INACTIVE", [i["code"] for i in res["issues"]])

        with mock.patch.object(mod, "_git", side_effect=self._mock_git({"hooksPath": _cp(0, " .githooks\n")})):
            res = mod.check_environment(self.root, git_exe="git")
        self.assertIn("HOOKS_INACTIVE", [i["code"] for i in res["issues"]])

        bad_hook_paths = _cp(0, f"{self.root / '.githooks' / 'pre-commit'}\n{self.git_dir / 'hooks' / 'pre-push'}\n")
        with mock.patch.object(mod, "_git", side_effect=self._mock_git({"hook_paths": bad_hook_paths})):
            res = mod.check_environment(self.root, git_exe="git")
        self.assertIn("HOOKS_INACTIVE", [i["code"] for i in res["issues"]])

        pre_commit = self.root / ".githooks" / "pre-commit"
        pre_commit_text = pre_commit.read_text(encoding="utf-8")
        pre_commit.unlink()
        try:
            with mock.patch.object(mod, "_git", side_effect=self._mock_git()):
                res = mod.check_environment(self.root, git_exe="git")
            self.assertIn("HOOKS_INACTIVE", [i["code"] for i in res["issues"]])
        finally:
            pre_commit.write_text(pre_commit_text, encoding="utf-8")

        pre_push = self.root / ".githooks" / "pre-push"
        pre_push_text = pre_push.read_text(encoding="utf-8")
        pre_push.unlink()
        try:
            with mock.patch.object(mod, "_git", side_effect=self._mock_git()):
                res = mod.check_environment(self.root, git_exe="git")
            self.assertIn("HOOKS_INACTIVE", [i["code"] for i in res["issues"]])
        finally:
            pre_push.write_text(pre_push_text, encoding="utf-8")

        with mock.patch.object(Path, "is_symlink", return_value=True), mock.patch.object(
            mod, "_git", side_effect=self._mock_git()
        ):
            res = mod.check_environment(self.root, git_exe="git")
        self.assertIn("HOOKS_INACTIVE", [i["code"] for i in res["issues"]])

        hook_file = self.root / ".githooks" / "pre-commit"
        canonical_target = self.root / ".git" / "real-pre-commit"
        canonical_target.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        orig_is_symlink = Path.is_symlink
        orig_resolve = Path.resolve

        def fake_is_symlink(path_obj):
            return path_obj == hook_file or orig_is_symlink(path_obj)

        def fake_resolve(path_obj, *a, **kw):
            return canonical_target if path_obj == hook_file else orig_resolve(path_obj, *a, **kw)

        canonical_paths = _cp(0, f"{canonical_target}\n{self.root / '.githooks' / 'pre-push'}\n")
        with mock.patch.object(Path, "is_symlink", autospec=True, side_effect=fake_is_symlink), \
                mock.patch.object(Path, "resolve", autospec=True, side_effect=fake_resolve), \
                mock.patch.object(mod, "_git", side_effect=self._mock_git({"hook_paths": canonical_paths})):
            res = mod.check_environment(self.root, git_exe="git")
        self.assertIn("HOOKS_INACTIVE", [i["code"] for i in res["issues"]])

    def test_remote_url_validation_and_sol2_whitespace_regressions(self):
        valid = "https://github.com/UnlimitedAbandonWare/AbandonWareAi"
        bad_cases = [
            ("fetch_url", _cp(0, "https://github.com/other/repo.git\n")),
            ("push_url", _cp(0, "https://github.com/other/repo.git\n")),
            ("push_url", _cp(0, f"{valid}\n{valid}.git\n")),
            ("push_url", _cp(0, f" {valid} \n")),
            ("fetch_url", _cp(0, f" {valid}\n")),
            ("push_url", _cp(0, f"{valid}\n   \n")),
            ("push_url", _cp(0, f"{valid}\n\n")),
        ]
        for field, proc in bad_cases:
            with self.subTest(field=field, out=proc.stdout), mock.patch.object(
                mod, "_git", side_effect=self._mock_git({field: proc})
            ):
                res = mod.check_environment(self.root, git_exe="git")
                self.assertFalse(res["ok"])
                self.assertIn("WRONG_REMOTE", [i["code"] for i in res["issues"]])

    def test_missing_git_executable_returns_git_unavailable(self):
        with mock.patch.object(mod, "_git", side_effect=FileNotFoundError("no git")):
            res = mod.check_environment(self.root, git_exe="missing-git")
        self.assertFalse(res["ok"])
        self.assertEqual([i["code"] for i in res["issues"]], ["GIT_UNAVAILABLE"])


class CheckGitHubAuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()

    def tearDown(self):
        self.tmp.cleanup()

    def _base_git(self, url: str, cred_proc=None):
        def fake_git(_exe, _root, *args, **_kw):
            if args and args[0] == "rev-parse" and "--show-toplevel" in args:
                return _cp(0, str(self.root) + "\n")
            if args and args[0] == "remote" and args[1] == "get-url":
                return _cp(0, url + "\n")
            if "credential" in args and "fill" in args:
                return cred_proc or _cp(0, "username=x-access-token\npassword=ghp_dummy\n")
            return _cp(1, "", "unexpected git call")

        return fake_git

    def test_https_200_valid_and_invalid_advertisement(self):
        https_url = "https://github.com/UnlimitedAbandonWare/AbandonWareAi.git"
        valid_resp = _FakeHttpResponse(200, "application/x-git-receive-pack-advertisement", mod._HTTPS_ADVERTISEMENT)
        opener = mock.Mock()
        opener.open.return_value = valid_resp
        with mock.patch.object(mod, "_git", side_effect=self._base_git(https_url)), mock.patch.object(
            mod, "build_opener", return_value=opener
        ):
            res = mod.check_github_auth(self.root, git_exe="git")
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["http_status"], 200)
        self.assertEqual(opener.open.call_count, 1)

        bad_resp = _FakeHttpResponse(200, "text/html", b"<html>login</html>")
        opener.open.return_value = bad_resp
        with mock.patch.object(mod, "_git", side_effect=self._base_git(https_url)), mock.patch.object(
            mod, "build_opener", return_value=opener
        ):
            res = mod.check_github_auth(self.root, git_exe="git")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "CHECK_FAILED")
        self.assertEqual(res["reason"], "invalid-git-advertisement")

    def test_https_http_status_classifications_zero_retry(self):
        https_url = "https://github.com/UnlimitedAbandonWare/AbandonWareAi.git"
        cases = [
            (401, "AUTH_REQUIRED", "github-denied"),
            (403, "AUTH_REQUIRED", "github-denied"),
            (404, "AUTH_REQUIRED", "github-denied"),
            (429, "RATE_LIMITED", "rate-limit"),
            (408, "NETWORK_TRANSIENT", "github-unavailable"),
            (502, "NETWORK_TRANSIENT", "github-unavailable"),
            (503, "NETWORK_TRANSIENT", "github-unavailable"),
            (504, "NETWORK_TRANSIENT", "github-unavailable"),
            (302, "CHECK_FAILED", "unexpected-http-status"),
        ]
        for code, expected_status, expected_reason in cases:
            opener = mock.Mock()
            err = HTTPError(https_url, code, "err", {}, io.BytesIO(b""))
            opener.open.side_effect = err
            try:
                with self.subTest(code=code), mock.patch.object(
                    mod, "_git", side_effect=self._base_git(https_url)
                ), mock.patch.object(mod, "build_opener", return_value=opener):
                    res = mod.check_github_auth(self.root, git_exe="git")
                self.assertEqual(res["status"], expected_status)
                self.assertEqual(res["reason"], expected_reason)
                self.assertEqual(res["http_status"], code)
                self.assertEqual(opener.open.call_count, 1)
            finally:
                err.close()

    def test_missing_credentials_and_tls_and_timeout(self):
        https_url = "https://github.com/UnlimitedAbandonWare/AbandonWareAi.git"
        with mock.patch.object(
            mod, "_git", side_effect=self._base_git(https_url, cred_proc=_cp(0, "username=\npassword=\n"))
        ):
            res = mod.check_github_auth(self.root, git_exe="git")
        self.assertEqual(res["status"], "AUTH_REQUIRED")
        self.assertEqual(res["reason"], "credential-missing")

        opener = mock.Mock()
        opener.open.side_effect = URLError(ssl.SSLCertVerificationError("bad cert"))
        with mock.patch.object(mod, "_git", side_effect=self._base_git(https_url)), mock.patch.object(
            mod, "build_opener", return_value=opener
        ):
            res = mod.check_github_auth(self.root, git_exe="git")
        self.assertEqual(res["status"], "CHECK_FAILED")
        self.assertEqual(res["reason"], "tls-verification-failed")

        opener.open.side_effect = TimeoutError("timed out")
        with mock.patch.object(mod, "_git", side_effect=self._base_git(https_url)), mock.patch.object(
            mod, "build_opener", return_value=opener
        ):
            res = mod.check_github_auth(self.root, git_exe="git")
        self.assertEqual(res["status"], "NETWORK_TRANSIENT")
        self.assertEqual(res["reason"], "timeout")

    def test_ssh_probe_cases(self):
        ssh_url = "git@github.com:UnlimitedAbandonWare/AbandonWareAi.git"
        with mock.patch.object(mod, "_git", side_effect=self._base_git(ssh_url)), mock.patch.object(
            mod, "_run", return_value=_cp(0, "00aa" + ("a" * 40) + " refs/heads/main\n")
        ):
            res = mod.check_github_auth(self.root, git_exe="git")
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "OK")

        for stderr, expected in (
            ("Permission denied (publickey).", "AUTH_REQUIRED"),
            ("HTTP 429 too many requests", "RATE_LIMITED"),
            ("ssh: Could not resolve hostname github.com", "NETWORK_TRANSIENT"),
        ):
            with mock.patch.object(mod, "_git", side_effect=self._base_git(ssh_url)), mock.patch.object(
                mod, "_run", return_value=_cp(1, "", stderr)
            ):
                res = mod.check_github_auth(self.root, git_exe="git")
            self.assertEqual(res["status"], expected)

        with mock.patch.object(mod, "_git", side_effect=self._base_git(ssh_url)), mock.patch.object(
            mod, "_run", return_value=_cp(0, "unexpected banner")
        ):
            res = mod.check_github_auth(self.root, git_exe="git")
        self.assertEqual(res["status"], "CHECK_FAILED")
        self.assertEqual(res["reason"], "invalid-git-advertisement")


if __name__ == "__main__":
    unittest.main()
