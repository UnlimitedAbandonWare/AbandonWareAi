#!/usr/bin/env python3
"""End-to-end Git-Ship-Main menu Option 1, scale, safety, and launcher tests.

All repositories and remotes used here are disposable fixtures under unittest
TemporaryDirectory roots.  The only intentionally mocked boundary in the
manual-menu test is the GitHub target review: the scan still runs locally, but
the fixed production GitHub owner/repo check is replaced by the test-controlled
bare remote because network access to the production repository is out of scope.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import agent_scope_lease as scope_lease  # noqa: E402
import central_exec_coordinator as coordinator  # noqa: E402
import git_conditional_push as conditional_push  # noqa: E402
import git_publish_review as publish_review  # noqa: E402
import git_safe_publish_candidate as candidate  # noqa: E402
import git_ship_concurrency as concurrency  # noqa: E402
import git_ship_easy as easy  # noqa: E402
import git_ship_main as ship_main  # noqa: E402
import git_ship_main_merge as main_merge  # noqa: E402
import git_ship_report as report  # noqa: E402
import git_ship_reviewed_main as reviewed_main  # noqa: E402
import git_ship_scope as scope  # noqa: E402
import test_git_ship_main as base_suite  # noqa: E402

SOURCE_BRANCH = base_suite.SOURCE_BRANCH
MAIN_BAT = base_suite.MAIN_BAT
FAKE_OPENAI_KEY = "sk-" + "Z" * 28


class _FixtureBase(base_suite.GitShipMainE2ETest):
    pass


for _inherited in {name for name in dir(base_suite.GitShipMainE2ETest) if name.startswith("test_")}:
    setattr(_FixtureBase, _inherited, None)


class GitShipMainOneClickMenuE2ETest(_FixtureBase):
    def establish_initial_main(self) -> str:
        self.run_main(expected=0, approve_initial=True)
        return self.remote_sha("main")

    def refresh_origin_main(self) -> None:
        self.git(self.repo, "fetch", "--no-tags", "origin", "refs/heads/main:refs/remotes/origin/main")

    def remote_files(self, branch="main") -> set[str]:
        return set(self.git(self.remote, "ls-tree", "-r", "--name-only", f"refs/heads/{branch}").splitlines())

    def assert_remote_commit_and_tree(self, oid: str) -> None:
        self.assertEqual(oid, self.remote_sha("main"))
        self.assertEqual(self.git(self.remote, "rev-parse", f"{oid}^{{tree}}"), self.remote_tree("main"))
        receipt = self.main_receipt()
        self.assertEqual((oid, self.remote_tree("main")), (
            receipt["verification"]["remoteCommitSha"], receipt["verification"]["remoteTreeSha"]))

    def run_interactive_menu(self, answers: list[str]) -> tuple[str, list[str]]:
        remaining = iter(answers)
        prompts = []

        def fake_input(prompt=""):
            prompts.append(prompt)
            try:
                return next(remaining)
            except StopIteration as exc:
                raise EOFError("menu answer exhausted") from exc

        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch("builtins.input", side_effect=fake_input), \
                mock.patch.dict(os.environ, {"AWX_SHIP_ALLOW_LOCAL_REMOTE": "1"}), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            reviewed_main.interactive_menu(self.repo)
        return stdout.getvalue() + stderr.getvalue(), prompts

    def write_foreign_lease(self, topic: str, paths: list[str]) -> None:
        expiry = datetime.now(timezone.utc) + timedelta(hours=1)
        doc = {
            "schemaVersion": "awx.source_edit_session.lease.v1",
            "topic": topic,
            "ownerId": "foreign-fixture",
            "expiresAtUtc": expiry.isoformat(),
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "targetCount": len(paths),
            "targetPaths": paths,
        }
        folder = self.repo / "__patch_drop__/source-edit-locks" / f"{topic}.lock"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "lease.json").write_text(json.dumps(doc), encoding="utf-8")

    def write_scope_claim(self, task: str, topic: str, path: str) -> None:
        doc = {
            "schemaVersion": scope_lease.CLAIM_SCHEMA,
            "taskId": task,
            "topic": topic,
            "agent": "foreign-fixture",
            "ownerId": "foreign-fixture",
            "targets": [{"path": path}],
            "claimedAtUtc": datetime.now(timezone.utc).isoformat(),
            "released": False,
        }
        target = self.repo / scope_lease.BASE / task / f"scope-claim-{topic}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(doc), encoding="utf-8")

    def add_coordinator_claim(self, path: str) -> None:
        store = coordinator.Store(self.repo / "var/central-coord")
        with store.mutex():
            doc = store.load()
            entry = coordinator._entry("foreign-coordinator", os.getpid(), 600, coordinator.utc_now())
            entry["paths"] = [path]
            doc["claims"].append(entry)
            store.save(doc)

    def local_remote_tip(self, root) -> str:
        result = candidate.run_git(root, "ls-remote", "--refs", reviewed_main.REMOTE, reviewed_main.REF)
        if result.returncode:
            raise reviewed_main.GitError("remote-read-failed")
        fields = result.stdout.decode("ascii").split()
        if len(fields) != 2 or fields[1] != reviewed_main.REF:
            raise reviewed_main.GitError("remote-main-not-observed")
        return fields[0]

    def scanned_local_review(self, root, base, oid, intended_ref, entries) -> dict:
        allow_entries = publish_review.load_allow(root)
        tree = publish_review.scan_tree(root, oid, allow_entries)
        history = publish_review.scan_history(root, base, oid, allow_entries)
        clean = tree.get("ok") is True and history.get("ok") is True
        allowed_count = len(tree.get("allowed", [])) + len(history.get("allowed", []))
        return {
            "exitCode": 0 if clean else 1,
            "verdict": "CLEAN" if clean else "FINDINGS",
            "treeFindingCount": len(tree.get("findings", [])),
            "historyFindingCount": len(history.get("findings", [])),
            "inheritedTreeFindingCount": len(tree.get("findings", [])),
            "remoteTargetVerified": True,
            "allowedFindingCount": allowed_count,
            "newAllowedFindingCount": allowed_count,
        }

    @contextlib.contextmanager
    def local_publication_boundary(self):
        with mock.patch.object(reviewed_main, "remote_tip", side_effect=self.local_remote_tip), \
                mock.patch.object(reviewed_main.candidate, "verify_review", side_effect=self.scanned_local_review):
            yield

    def reasons(self, receipt: dict, path: str) -> str:
        values = receipt.get("holds", {}).get(path, [])
        if isinstance(values, str):
            values = [values]
        return " ".join(map(str, values))

    def advance_source_remote(self, path: str, content: str) -> str:
        other = self.base / "source-projection-writer"
        self.git(self.base, "clone", "--branch", SOURCE_BRANCH, self.remote, other)
        self.configure(other)
        self.write(path, content, repo=other)
        oid = self.commit_all(other, "remote source fixture change", path)
        self.git(other, "push", "origin", SOURCE_BRANCH)
        return oid

    def test_menu_option1_auto_upload_remote_commit_tree_and_return(self):
        self.establish_initial_main()
        self.write("docs/option1_menu.md", "Option 1 menu end-to-end upload\n")

        rendered, prompts = self.run_interactive_menu(["1", "0"])

        self.assertIn("1. 대부분 자동 선택 -> 커밋 -> main 푸시", rendered)
        self.assertGreaterEqual(rendered.count("1. 대부분 자동 선택 -> 커밋 -> main 푸시"), 2)
        self.assertGreaterEqual(prompts.count("Select: "), 2)
        self.assertIn("[8/8] 모든 단계 처리 완료", rendered)
        self.assertIn("docs/option1_menu.md", self.remote_files())
        self.assert_remote_commit_and_tree(self.remote_sha("main"))

    def test_option1_sixty_nested_files(self):
        self.establish_initial_main()
        paths = []
        for index in range(60):
            path = f"main/java/scale60/group{index % 6}/Scale{index}.java"
            paths.append(path)
            self.write(path, f"class Scale{index} {{ int value = {index}; }}\n")

        self.run_main(expected=0)

        files = self.remote_files()
        self.assertTrue(set(paths).issubset(files))
        receipt = self.main_receipt()
        self.assertEqual(60, receipt["shipped"])
        self.assertEqual({"backend-core": 60}, receipt["domainCounts"])
        self.assert_remote_commit_and_tree(self.remote_sha("main"))

    def test_option1_1500_files_ignored_dirs_and_batching(self):
        self.establish_initial_main()
        scale_paths = []
        for index in range(1505):
            path = f"main/java/scale1500/n{index % 37}/sub{index % 11}/Scale{index}.java"
            scale_paths.append(path)
            self.write(path, f"class Scale{index} {{ int value = {index}; }}\n")
        for index in range(150):
            self.write(f"scripts/ignored_scale_{index}/probe.py", f"VALUE = {index}\n")
        exclude = self.repo / ".git/info/exclude"
        with exclude.open("a", encoding="utf-8") as handle:
            handle.write("\nscripts/ignored_scale_*/\n")

        ignored_batch_calls = []
        real_ignored_batches = scope._ignored_dir_batches

        def record_ignored_batches(dirs):
            batches = [list(batch) for batch in real_ignored_batches(list(dirs))]
            ignored_batch_calls.extend(batches)
            return iter(batches)

        cat_readers = []
        real_cat_batch = publish_review.CatFileBatch

        class CountingCatFileBatch(real_cat_batch):
            def __init__(self, root):
                super().__init__(root)
                self.reads = 0
                cat_readers.append(self)

            def read(self, oid, max_keep=None):
                self.reads += 1
                return super().read(oid, max_keep)

        with mock.patch.object(scope, "_ignored_dir_batches", side_effect=record_ignored_batches), \
                mock.patch.object(publish_review, "CatFileBatch", CountingCatFileBatch):
            self.run_main(expected=0)

        files = self.remote_files()
        self.assertTrue(set(scale_paths).issubset(files))
        self.assertGreaterEqual(sum(len(call) for call in ignored_batch_calls), 150)
        self.assertGreaterEqual(len(ignored_batch_calls), 2)
        self.assertGreaterEqual(sum(reader.reads for reader in cat_readers), 1505)
        self.assertGreaterEqual(len(list(candidate.tree_path_batches(sorted(scale_paths)))), 21)
        entries = candidate.tree_entries(self.repo, self.remote_sha("main"), sorted(scale_paths))
        self.assertEqual(len(scale_paths), len(entries))
        self.assertTrue(all(entries[path][1] == "blob" for path in scale_paths))
        leaks = scope.check_ignored_core_leaks(self.g, self.repo)
        self.assertGreaterEqual(leaks["untrackedIgnoredCoreCount"], 150)
        self.assert_remote_commit_and_tree(self.remote_sha("main"))

    def test_option1_repeat_idempotent_and_subsequent_edits(self):
        self.establish_initial_main()
        self.write("docs/repeatable.md", "first upload\n")
        self.run_main(expected=0)
        first_main = self.remote_sha("main")
        first_source = self.remote_sha(SOURCE_BRANCH)
        first_head = self.git(self.repo, "rev-parse", "HEAD")
        first_counts = (self.git(self.repo, "rev-list", "--count", "HEAD"),
                        self.git(self.remote, "rev-list", "--count", "refs/heads/main"))

        self.run_main(expected=0)
        self.assertEqual((first_main, first_source, first_head, first_counts), (
            self.remote_sha("main"), self.remote_sha(SOURCE_BRANCH), self.git(self.repo, "rev-parse", "HEAD"),
            (self.git(self.repo, "rev-list", "--count", "HEAD"),
             self.git(self.remote, "rev-list", "--count", "refs/heads/main"))))
        self.assertEqual("noop", self.main_receipt()["status"])

        self.write("docs/repeatable.md", "first upload\nsubsequent edit\n")
        self.write("docs/repeatable_second.md", "picked up on the next run\n")
        self.run_main(expected=0)
        second_main = self.remote_sha("main")
        self.assertNotEqual(first_main, second_main)
        self.assertIn("subsequent edit", self.git(self.remote, "show", f"{second_main}:docs/repeatable.md"))
        self.assertIn("docs/repeatable_second.md", self.remote_files())

        self.run_main(expected=0)
        self.assertEqual((second_main, "noop"), (self.remote_sha("main"), self.main_receipt()["status"]))
        self.assertEqual(second_main, self.remote_sha("main"))

    def test_clean_projection_publish_state_sourcehead_local_ahead(self):
        self.establish_initial_main()
        self.write("docs/projection_direct_seed.md", "direct seed before projection\n")
        seed_out = []
        seed_rc = easy.one_click_ship_flow(self.g, self.repo, out=seed_out.append, allow_local_remote=True)
        self.assertEqual(0, seed_rc, "\n".join(seed_out))
        seed_receipt = json.loads((self.repo / report.LAST_SHIP_JSON).read_text(encoding="utf-8"))
        self.assertEqual("direct-fast-forward", seed_receipt["pushMode"])
        remote_path = "docs/projection_remote_seed.md"
        remote_content = "remote projection seed\n"
        self.advance_source_remote(remote_path, remote_content)
        self.write(remote_path, remote_content)
        self.write("scripts/projection_seed.py", "PROJECTED = 1\n")
        easy_out = []
        rc = easy.one_click_ship_flow(self.g, self.repo, out=easy_out.append, allow_local_remote=True)
        self.assertEqual(0, rc, "\n".join(easy_out))
        easy_receipt = json.loads((self.repo / report.LAST_SHIP_JSON).read_text(encoding="utf-8"))
        self.assertEqual("clean-projection", easy_receipt["pushMode"])
        first_state = conditional_push._load_state(self.repo, SOURCE_BRANCH)
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD"), first_state["sourceHead"])
        self.assertEqual(self.remote_sha(SOURCE_BRANCH), first_state["publishedOid"])
        self.assertNotEqual(first_state["sourceHead"], first_state["publishedOid"])

        self.write("docs/post_projection.md", "local descendant after a clean projection\n")
        local_head = self.commit_all(self.repo, "feat: post projection local descendant", "docs/post_projection.md")
        self.run_main(expected=0)

        second_state = conditional_push._load_state(self.repo, SOURCE_BRANCH)
        self.assertEqual(local_head, self.git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(local_head, second_state["sourceHead"])
        self.assertEqual(self.remote_sha(SOURCE_BRANCH), second_state["publishedOid"])
        self.assertNotEqual(local_head, self.remote_sha(SOURCE_BRANCH))
        self.assertIn("docs/post_projection.md", self.remote_files())
        self.assert_remote_commit_and_tree(self.remote_sha("main"))

    def test_partial_holds_ship_safe_files(self):
        self.establish_initial_main()
        bulk = [f"main/java/partialbulk/Dead{index}.java" for index in range(16)]
        legacy = "main/java/LegacyCoupled.java"
        replacement = "main/java/legacyreplacement.java"
        for path in [*bulk, legacy]:
            self.write(path, f"// baseline for {path}\n")
        self.commit_all(self.repo, "feat: baseline files later held or quarantined", *bulk, legacy)
        legacy_blob = self.git(self.repo, "rev-parse", f"HEAD:{legacy}")
        for path in [*bulk, legacy]:
            (self.repo / path).unlink()

        leased = "scripts/leased_partial.py"
        scope_claimed = "scripts/scope_claimed_partial.py"
        coord_claimed = "scripts/coord_claimed_partial.py"
        staged = "scripts/staged_partial.py"
        secret = "scripts/secret_partial.py"
        oversize = "scripts/oversize_partial.py"
        ignored = "scripts/ignored_core_leak.py"
        safe = "docs/partial_safe.md"
        for path, text in (
            (leased, "LEASED = True\n"), (scope_claimed, "SCOPE_CLAIMED = True\n"),
            (coord_claimed, "COORD_CLAIMED = True\n"), (staged, "STAGED = True\n"),
            (replacement, "class LegacyReplacement {}\n"), (safe, "safe partial ship content\n"),
        ):
            self.write(path, text)
        self.write(secret, f'API_KEY = "{FAKE_OPENAI_KEY}"\n')
        self.write(oversize, b"x" * (2 * 1024 * 1024 + 1))
        self.write(ignored, "IGNORED_CORE = True\n")
        self.write("configs/git-legacy-removals.json", json.dumps({"entries": [{
            "path": legacy, "preimageBlobOid": legacy_blob, "reason": "verified zero callers fixture",
            "replacement": replacement, "verifiedZeroCallers": True,
        }]}, indent=2) + "\n")
        with (self.repo / ".git/info/exclude").open("a", encoding="utf-8") as handle:
            handle.write("\nscripts/ignored_core_leak.py\n")
        self.git(self.repo, "add", "--", staged)
        self.write_foreign_lease("foreign-partial", [leased, replacement])
        self.write_scope_claim("foreign-task", "scope-partial", scope_claimed)
        self.add_coordinator_claim(coord_claimed)

        ownership = concurrency.load_unified_ownership(self.repo, allow_writer_fence=True)
        self.assertTrue({leased, replacement}.issubset(set(ownership["foreignLeasePaths"])), ownership)
        self.assertIn(scope_claimed, ownership["foreignScopeClaimPaths"])
        self.assertIn(coord_claimed, ownership["foreignCoordinatorClaimPaths"])
        leaks_before = scope.check_ignored_core_leaks(self.g, self.repo)
        self.assertIn(ignored, [row["path"] for row in leaks_before["leaks"]])

        self.run_main(expected=0)

        receipt = self.main_receipt()
        files = self.remote_files()
        self.assertTrue(receipt["partialShip"])
        self.assertIn(safe, files)
        for path in (leased, scope_claimed, coord_claimed, staged, secret, oversize, replacement, ignored):
            self.assertNotIn(path, files)
        for path in bulk:
            self.assertIn(path, files)
        self.assertIn(legacy, files)
        self.assertIn("foreign-lease", self.reasons(receipt, leased))
        self.assertIn("foreign-lease", self.reasons(receipt, scope_claimed))
        self.assertIn("coordinator-claim", self.reasons(receipt, coord_claimed))
        self.assertIn("staged-or-unmerged", self.reasons(receipt, staged))
        self.assertIn("[redacted]", self.reasons(receipt, secret))
        self.assertNotIn(FAKE_OPENAI_KEY, json.dumps(receipt, ensure_ascii=False))
        self.assertIn("quarantined:bulk-delete-wave", self.reasons(receipt, bulk[0]))
        self.assertIn("dependency-group-held", self.reasons(receipt, legacy))
        excluded = {
            (item.get("path") if isinstance(item, dict) else item[0]):
            (item.get("reason") if isinstance(item, dict) else item[1])
            for item in receipt["excluded"]
        }
        self.assertEqual("oversize-blob", excluded.get(oversize), receipt["excluded"])
        for path in (leased, scope_claimed, coord_claimed, staged, secret, bulk[0], legacy):
            self.assertIn(path, receipt["remainingChanges"])

    def test_push_failures_and_verify_mismatches_fail_closed(self):
        self.establish_initial_main()
        self.write("docs/fail_closed.md", "must never appear when push verification fails closed\n")
        self.commit_all(self.repo, "feat: fail closed fixture", "docs/fail_closed.md")
        with mock.patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.repo, "push", "origin", SOURCE_BRANCH)
        main_before = self.remote_sha("main")
        hook = self.repo / ".githooks/pre-push"
        original_hook = hook.read_bytes()
        hook.write_bytes(b"#!/bin/sh\nexit 1\n")

        self.run_main(expected=easy.git_ship.EXIT_ERROR, skip_source_sync=True)
        self.assertEqual(main_before, self.remote_sha("main"))
        hook.write_bytes(original_hook)

        original_run = self.g.run
        for message, expected in (
            ("remote: HTTP 401 Unauthorized", easy.git_ship.EXIT_POLICY),
            ("remote: HTTP 403 Forbidden", easy.git_ship.EXIT_POLICY),
            ("remote: HTTP 429 Too Many Requests - rate limit exceeded", easy.git_ship.EXIT_POLICY),
            ("error: failed to push some refs (non-fast-forward)", easy.git_ship.EXIT_ERROR),
        ):
            with self.subTest(message=message):
                calls = []

                def failing_push(args, timeout=180, input_text=None, _message=message, _calls=calls):
                    if "push" in args and any(str(arg).endswith(":refs/heads/main") for arg in args):
                        _calls.append(args)
                        return 1, "", _message
                    return original_run(args, timeout=timeout, input_text=input_text)

                with mock.patch.object(self.g, "run", side_effect=failing_push):
                    self.run_main(expected=expected, skip_source_sync=True)
                self.assertEqual(1, len(calls))
                self.assertEqual(main_before, self.remote_sha("main"))

        self.run_main(expected=0, skip_source_sync=True)
        published = self.remote_sha("main")
        published_tree = self.remote_tree("main")
        self.assertNotEqual(main_before, published)
        with self.assertRaises(easy.git_ship.ShipError) as wrong_commit:
            main_merge._verify_remote_commit_and_tree(
                self.g, self.repo, "origin", str(self.remote), True, "main", "0" * 40, published_tree)
        self.assertEqual(easy.git_ship.EXIT_VERIFY, wrong_commit.exception.code)
        self.assertIn("remote-postimage-mismatch", wrong_commit.exception.message)
        with self.assertRaises(easy.git_ship.ShipError) as wrong_tree:
            main_merge._verify_remote_commit_and_tree(
                self.g, self.repo, "origin", str(self.remote), True, "main", published, "0" * 40)
        self.assertEqual(easy.git_ship.EXIT_VERIFY, wrong_tree.exception.code)
        self.assertIn("remote-tree-mismatch", wrong_tree.exception.message)

        resume_path = self.repo / ship_main.RESUME_STATE_JSON
        resume = json.loads(resume_path.read_text(encoding="utf-8"))
        resume.update(state="RETRYABLE", lastCompletedStep="push")
        resume["candidate"] = {"candidateOid": published, "candidateTree": "0" * 40,
                               "parents": [], "resolvedConflicts": [], "checks": []}
        resume["remoteReflected"] = {"reflected": False, "targetBranch": "main",
                                     "observedRemoteSha": None, "verifiedTree": False}
        resume_path.write_text(json.dumps(resume, indent=2) + "\n", encoding="utf-8")
        remote_before_resume = self.remote_sha("main")
        self.run_main(expected=easy.git_ship.EXIT_VERIFY, skip_source_sync=True)
        self.assertIn("checkpoint-candidate-tree-mismatch", self.main_receipt()["error"])
        self.assertEqual(remote_before_resume, self.remote_sha("main"))

    def test_menu_options_2_through_7_and_zero(self):
        self.establish_initial_main()
        self.refresh_origin_main()
        self.write("docs/menu_direct_candidate.md", "manual reviewed candidate\n")
        with self.local_publication_boundary():
            prepare_out = io.StringIO()
            args = argparse.Namespace(prepare="menudirect", take=["docs/menu_direct_candidate.md"],
                                      base=None, selection_holds={})
            with contextlib.redirect_stdout(prepare_out):
                base, oid = reviewed_main.prepare(self.repo, args)
            self.assertEqual(self.remote_sha("main"), base)
            self.write("docs/menu_option2.md", "prepared through menu option 2 but intentionally unpublished\n")
            answers = [
                "2", "menu2e2e", "",
                "3", "",
                "4", oid, "", f"PUBLISH {oid}",
                "5", "",
                "6",
                "7",
                "0",
            ]
            rendered, _prompts = self.run_interactive_menu(answers)

        self.assertIn("Prepared candidate", rendered)
        self.assertIn("Cached origin/main", rendered)
        self.assertIn(f"Published and remote SHA verified {oid}", rendered)
        self.assertIn("Main auto-ship resume state", rendered)
        self.assertIn("Local observations", rendered)
        self.assertIn("Live GitHub main", rendered)
        self.assertEqual(oid, self.remote_sha("main"))
        self.assertIn("docs/menu_direct_candidate.md", self.remote_files())
        self.assertNotIn("docs/menu_option2.md", self.remote_files())

    @unittest.skipUnless(os.name == "nt", "requires Windows cmd.exe")
    def test_real_batch_piped_option1_and_inherited_errorlevel(self):
        self.establish_initial_main()
        shutil.copyfile(MAIN_BAT, self.repo / MAIN_BAT.name)
        self.write("scripts/git_ship_reviewed_main.py",
                   f"import sys\nsys.path.insert(0, {str(SCRIPTS)!r})\n"
                   "from git_ship_reviewed_main import main\nraise SystemExit(main())\n")
        with (self.repo / ".git/info/exclude").open("a", encoding="utf-8") as handle:
            handle.write(f"\n/{MAIN_BAT.name}\n/scripts/git_ship_reviewed_main.py\n")
        self.write("docs/batch_menu.md", "real batch piped menu upload\n")

        pysite = self.base / "pysite"
        pysite.mkdir()
        (pysite / "sitecustomize.py").write_text(
            "import sys\n"
            "class _InputProxy:\n"
            "    def __init__(self, inner): self._inner = inner\n"
            "    def __getattr__(self, name): return getattr(self._inner, name)\n"
            "    def isatty(self): return True\n"
            "sys.stdin = _InputProxy(sys.stdin)\n",
            encoding="utf-8")
        set17 = self.base / "set-errorlevel-17.bat"
        set17.write_text("@echo off\r\nexit /b 17\r\n", encoding="ascii")
        probe = self.base / "run-menu-probe.bat"
        probe.write_text(
            "@echo off\r\n"
            f"call \"{set17}\"\r\n"
            f"call \"{self.repo / MAIN_BAT.name}\"\r\n"
            "echo BATCH_RC=%ERRORLEVEL%\r\n"
            "exit /b %ERRORLEVEL%\r\n",
            encoding="ascii")
        env = {**os.environ, "AWX_SHIP_ALLOW_LOCAL_REMOTE": "1", "AWX_RAG_NO_PAUSE": "1",
               "PYTHONPATH": str(pysite) + os.pathsep + os.environ.get("PYTHONPATH", "")}
        env.pop("AWX_NONINTERACTIVE", None)

        proc = subprocess.run(["cmd.exe", "/d", "/c", str(probe)], cwd=self.repo, env=env,
                              input="1\n0\n", capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=180)
        rendered = proc.stdout + proc.stderr
        self.assertEqual(0, proc.returncode, rendered)
        self.assertIn("BATCH_RC=0", rendered)
        self.assertIn("1. 대부분 자동 선택 -> 커밋 -> main 푸시", rendered)
        self.assertIn("[8/8] 모든 단계 처리 완료", rendered)
        self.assertIn("docs/batch_menu.md", self.remote_files())
        self.assertNotIn(MAIN_BAT.name, self.remote_files())
        self.assertNotIn("scripts/git_ship_reviewed_main.py", self.remote_files())
        self.assert_remote_commit_and_tree(self.remote_sha("main"))


if __name__ == "__main__":
    unittest.main()
