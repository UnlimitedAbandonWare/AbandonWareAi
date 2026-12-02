"""Named Git entry point regressions; subprocesses mocked, no real-tree writes."""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import git_ship_easy as easy
from scripts import git_tools_cli as cli


class NamedCommandCase(unittest.TestCase):
    def invoke(self, argv, responses=(), gh="gh.exe"):
        out, err = io.StringIO(), io.StringIO()
        completed = [subprocess.CompletedProcess([], code, body, error)
                     for code, body, error in responses]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch("builtins.input", side_effect=AssertionError("prompted")), \
                mock.patch("subprocess.run", side_effect=completed) as run, \
                mock.patch("shutil.which", return_value=gh):
            code = easy.main(argv)
        return code, json.loads(out.getvalue()), err.getvalue(), run.call_args_list

    def test_named_status_does_not_prompt(self):
        code, report, summary, calls = self.invoke(
            ["status"], [(0, '{"ok":true,"branch":"topic"}', "")])
        self.assertEqual(code, 0)
        self.assertEqual(report["command"], "status")
        self.assertEqual(report["data"]["branch"], "topic")
        self.assertIn("status: OK", summary)
        self.assertIn("git_ship.py", calls[0].args[0][2])

    def test_common_options_before_and_after_command(self):
        for argv in (["--root", "C:/", "--git-exe", "git-custom", "status"],
                     ["status", "--root", "C:/", "--git-exe", "git-custom"]):
            with self.subTest(argv=argv):
                _, _, _, calls = self.invoke(argv, [(0, '{"ok":true}', "")])
                self.assertIn("git-custom", calls[0].args[0])
                self.assertEqual(Path(calls[0].kwargs["cwd"]), Path("C:/"))

    def test_legacy_flags_cannot_redirect_named_commands(self):
        for flag in ("--auto", "--plan-only"):
            code, data, _, calls = self.invoke([flag, "status"])
            self.assertEqual(code, 2)
            self.assertEqual(data["reasonCode"], "legacy-flags-with-named-command")
            self.assertFalse(calls)

    def test_all_subcommands_help_without_prompt_or_execution(self):
        with mock.patch("subprocess.run") as run, \
                mock.patch("builtins.input", side_effect=AssertionError("prompted")):
            for name in ("status", "snapshot", "guard", "doctor", "explain",
                         "commit-window", "ship", "pr", "ci"):
                with self.subTest(command=name), contextlib.redirect_stdout(io.StringIO()):
                    with self.assertRaises(SystemExit) as raised:
                        easy.main([name, "--help"])
                    self.assertEqual(raised.exception.code, 0)
            run.assert_not_called()

    def test_invalid_or_remote_mutating_commands_are_rejected(self):
        for argv in (["push"], ["pr", "create"], ["pr", "merge"],
                     ["ci", "rerun"], ["ship", "--push"], ["snapshot", "restore"],
                     ["commit-window", "open"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    easy.main(argv)
                self.assertEqual(raised.exception.code, 2)

    def test_local_owners_and_multiline_or_summary_json(self):
        cases = [(["doctor", "--owned-path", "a.py"], "git_doctor.py",
                  '{\n"decision":"CLEAR"\n}'),
                 (["snapshot"], "agent_git_snapshot.py", '{"outcome":"listed"}'),
                 (["explain", "scan.json"], "git_guard_explain.py", 'summary\n{"counts":{}}'),
                 (["commit-window"], "git_commit_window.py", '{"active":false}')]
        for argv, owner, body in cases:
            with self.subTest(command=argv):
                code, data, _, calls = self.invoke(argv, [(0, body, "")])
                self.assertEqual(code, 0)
                self.assertTrue(data["ok"])
                self.assertTrue(calls[0].args[0][2].endswith(owner))
                self.assertEqual(calls[0].kwargs["stdin"], subprocess.DEVNULL)
                self.assertEqual(calls[0].kwargs["env"]["GIT_OPTIONAL_LOCKS"], "0")

    def test_owner_errors_are_not_success_and_stderr_is_not_exposed(self):
        for exit_code, body in ((2, '{"ok":false,"reason":"scan-failed"}'),
                                (0, 'bad json'), (-1, '{"ok":false}')):
            with self.subTest(exit_code=exit_code):
                code, report, summary, _ = self.invoke(["status"], [(exit_code, body, "private-value")])
                self.assertNotEqual(code, 0)
                self.assertFalse(report["ok"])
                self.assertNotIn("private-value", json.dumps(report) + summary)

    def test_guard_combines_real_staged_secret_gate_and_optional_lock(self):
        code, report, _, calls = self.invoke(["guard"],
            [(0, '{"ok":true,"findings":[]}', ""), (0, '{"unprotected":[]}', "")])
        self.assertEqual(code, 0)
        self.assertEqual(set(report["data"]), {"stagedAndSecret", "optionalLock"})
        self.assertTrue(calls[0].args[0][2].endswith("git_staged_guard.py"))
        self.assertTrue(calls[1].args[0][2].endswith("git_optional_lock_scan.py"))

    def test_guard_failure_unavailable_and_static_findings_all_block(self):
        for staged, optional in (({"ok": False}, {"unprotected": []}),
                                 ({"ok": None}, {"unprotected": []}),
                                 ({"ok": True}, {"unprotected": [{"line": 1}]}),
                                 ({"ok": True}, {})):
            with self.subTest(staged=staged, optional=optional):
                code, report, _, _ = self.invoke(["guard"],
                    [(0, json.dumps(staged), ""), (0, json.dumps(optional), "")])
                self.assertNotEqual(code, 0)
                self.assertFalse(report["ok"])

    def test_snapshot_take_requires_explicit_owned_scope(self):
        for argv in (["snapshot", "take"], ["snapshot", "take", "--task-id", "t", "--agent", "codex"],
                     ["snapshot", "diff"]):
            code, report, _, calls = self.invoke(argv)
            self.assertEqual(code, 2)
            self.assertEqual(report["reasonCode"], "snapshot-owned-scope-required")
            self.assertFalse(calls)

    def test_snapshot_take_delegates_owned_metadata(self):
        code, _, _, calls = self.invoke(["snapshot", "take", "--task-id", "task", "--agent", "codex",
             "--path", "a.py", "--stage", "post"], [(0, '{"outcome":"taken"}', "")])
        self.assertEqual(code, 0)
        for value in ("--task-id", "task", "--agent", "codex", "--path", "a.py", "post"):
            self.assertIn(value, calls[0].args[0])

    def test_ship_is_owned_path_local_plan_and_uses_sole_commit_owner(self):
        for apply in (False, True):
            argv = ["ship", "--path", "a.py", "--message-file", "message.txt", "--task-id", "task"]
            if apply:
                argv.append("--apply")
            code, _, _, calls = self.invoke(argv, [(0, '{"outcome":"plan"}', "")])
            self.assertEqual(code, 0)
            command = calls[0].args[0]
            self.assertTrue(command[2].endswith("agent_git_vibe_commit.py"))
            self.assertEqual("--dry-run" in command, not apply)
            self.assertNotIn("push", command)
            self.assertIn("--path", command)

    def test_commit_window_plan_keeps_owner_default_when_not_supplied(self):
        code, _, _, calls = self.invoke(["commit-window", "plan"],
                                       [(0, '{"status":"ok"}', "")])
        self.assertEqual(code, 0)
        self.assertNotIn("--quiet-minutes", calls[0].args[0])
        self.assertIn("--git", calls[0].args[0])

    def test_commit_window_plan_preserves_git_and_quiet_options(self):
        code, _, _, calls = self.invoke(["commit-window", "plan", "--quiet-minutes", "30", "--git-exe", "custom-git"],
                                       [(0, '{"status":"ok"}', "")])
        self.assertEqual(code, 0)
        command = calls[0].args[0]
        self.assertEqual(command[-4:], ["--quiet-minutes", "30", "--git", "custom-git"])


class GitHubCase(unittest.TestCase):
    invoke = NamedCommandCase.invoke

    def test_view_rejects_list_only_filters_before_calls(self):
        for family, filters in (("ci", ["--commit", "a" * 40]),
                                ("ci", ["--branch", "topic"]),
                                ("ci", ["--limit", "10"]),
                                ("pr", ["--state", "merged"])):
            code, report, _, calls = self.invoke([family, "view", "12", "--repo", "owner/repo", *filters],
                [(0, "", ""), (0, '{"number":12,"databaseId":12,"headSha":"different","headBranch":"other"}', "")])
            self.assertEqual(code, 2)
            self.assertEqual(report["reasonCode"], "view-list-filters-forbidden")
            self.assertFalse(calls)

    def test_empty_or_unidentified_gh_rows_are_not_evidence(self):
        for family in ("pr", "ci"):
            for action in ("list", "view"):
                for row in ({}, {"number": 0, "databaseId": 0}, {"title": "synthetic"}):
                    argv = [family, action] + (["12"] if action == "view" else []) + ["--repo", "owner/repo"]
                    body = json.dumps([row] if action == "list" else row)
                    code, report, _, _ = self.invoke(argv, [(0, "", ""), (0, body, "")])
                    self.assertEqual(code, 2)
                    self.assertEqual(report["reasonCode"], "github-output-unreadable")
    def test_missing_gh_makes_zero_calls(self):
        code, report, _, calls = self.invoke(["pr", "--repo", "owner/repo"], gh=None)
        self.assertEqual(code, 3)
        self.assertEqual(report["status"], "GH_NOT_INSTALLED")
        self.assertFalse(calls)

    def test_not_logged_in_makes_no_data_request_and_hides_auth_output(self):
        code, report, summary, calls = self.invoke(["ci", "--repo", "owner/repo"],
            [(1, "private-value", "You are not logged into any GitHub hosts. gh auth login")])
        self.assertEqual(code, 3)
        self.assertEqual(report["status"], "NEEDS_LOGIN")
        self.assertEqual(report["nextCommand"], "gh auth login")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].args[0][1:], ["auth", "status", "--active", "--hostname", "github.com"])
        self.assertNotIn("--json", calls[0].args[0])
        self.assertNotIn("private-value", json.dumps(report) + summary)

    def test_four_readonly_gh_routes_filter_fields(self):
        for family in ("pr", "ci"):
            for action in ("list", "view"):
                argv = [family, action] + (["12"] if action == "view" else []) + ["--repo", "owner/repo"]
                row = {"number": 12, "databaseId": 12, "title": "synthetic", "token": "private-value", "body": "private-value"}
                body = json.dumps([row] if action == "list" else row)
                code, report, summary, calls = self.invoke(argv, [(0, "", ""), (0, body, "")])
                self.assertEqual(code, 0)
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[1].args[0][1:3], ["pr" if family == "pr" else "run", action])
                self.assertIn("github.com/owner/repo", calls[1].args[0])
                self.assertNotIn("private-value", json.dumps(report) + summary)
                self.assertEqual(calls[1].kwargs["timeout"], 30)
                self.assertEqual(calls[1].kwargs["env"]["GH_PROMPT_DISABLED"], "1")

    def test_ci_commit_filter_does_not_assume_default_branch(self):
        sha = "a" * 40
        code, _, _, calls = self.invoke(["ci", "--repo", "owner/repo", "--commit", sha, "--branch", "topic"],
                                       [(0, "", ""), (0, "[]", "")])
        self.assertEqual(code, 0)
        self.assertIn(sha, calls[1].args[0])
        self.assertIn("topic", calls[1].args[0])
        self.assertNotIn("main", calls[1].args[0])

    def test_origin_formats_are_resolved_without_fetch(self):
        for origin in ("https://github.com/owner/repo.git", "git@github.com:owner/repo.git", "ssh://git@github.com/owner/repo"):
            code, _, _, calls = self.invoke(["pr"], [(0, origin, ""), (0, "", ""), (0, "[]", "")])
            self.assertEqual(code, 0)
            self.assertIn("--no-optional-locks", calls[0].args[0])
            self.assertEqual(calls[0].args[0][-3:], ["config", "--get", "remote.origin.url"])
            self.assertIn("github.com/owner/repo", calls[2].args[0])

    def test_credential_remote_and_invalid_repo_are_not_exposed(self):
        for origin in ("https://private-value@github.com/owner/repo", "https://gitlab.com/owner/repo", ""):
            code, report, summary, calls = self.invoke(["pr"], [(0, origin, "")])
            self.assertEqual(code, 2)
            self.assertEqual(report["reasonCode"], "github-origin-or-repo-required")
            self.assertEqual(len(calls), 1)
            self.assertNotIn("private-value", json.dumps(report) + summary)

    def test_401_403_429_and_network_failures_never_retry(self):
        for error, state in (("HTTP 401", "NEEDS_LOGIN"), ("HTTP 403", "FORBIDDEN"),
                             ("HTTP 429", "RATE_LIMITED"), ("connection refused", "UNAVAILABLE")):
            for auth in (False, True):
                responses = [(1, "", error)] if auth else [(0, "", ""), (1, "", error)]
                code, report, _, calls = self.invoke(["pr", "--repo", "owner/repo"], responses)
                self.assertEqual(code, 3)
                self.assertEqual(report["status"], state)
                self.assertEqual(len(calls), 1 if auth else 2)

    def test_invalid_gh_json_shapes_are_not_success(self):
        for body in ("invalid", "{}", '["private-value"]', "null"):
            code, report, _, _ = self.invoke(["pr", "--repo", "owner/repo"], [(0, "", ""), (0, body, "")])
            self.assertEqual(code, 2)
            self.assertEqual(report["reasonCode"], "github-output-unreadable")

    def test_invalid_id_or_filter_makes_no_calls(self):
        for argv in (["pr", "view", "--repo", "owner/repo"],
                     ["pr", "list", "3", "--repo", "owner/repo"],
                     ["ci", "--repo", "owner/repo", "--commit", "short"]):
            code, report, _, calls = self.invoke(argv)
            self.assertEqual(code, 2)
            self.assertFalse(calls)

    def test_limits_are_bounded_before_any_execution(self):
        for limit in ("0", "101", "-1"):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    easy.main(["pr", "--limit", limit])
                self.assertEqual(raised.exception.code, 2)

    def test_timeout_and_missing_process_are_not_login_or_pass(self):
        for error, state in ((subprocess.TimeoutExpired("gh", 30), "UNAVAILABLE"),
                             (FileNotFoundError("private-value"), "UNAVAILABLE")):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                    mock.patch("shutil.which", return_value="gh"), \
                    mock.patch("subprocess.run", side_effect=error):
                code = easy.main(["pr", "--repo", "owner/repo"])
            self.assertEqual(code, 3)
            self.assertEqual(json.loads(out.getvalue())["status"], state)
            self.assertNotIn("private-value", out.getvalue() + err.getvalue())


if __name__ == "__main__":
    unittest.main()
