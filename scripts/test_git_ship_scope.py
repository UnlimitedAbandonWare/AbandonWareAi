from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import git_ship
import git_ship_scope as scope


def clean_git_env():
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith("GIT_")}
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"})
    return env


def git(repo: Path, *args, check=True):
    proc = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(repo), *[str(arg) for arg in args]],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=clean_git_env(),
        timeout=30,
        check=False,
    )
    if check and proc.returncode:
        raise AssertionError(f"git {' '.join(map(str, args))} -> {proc.returncode}: {proc.stderr or proc.stdout}")
    return proc


def init_git(repo: Path):
    proc = subprocess.run(
        ["git", "--no-optional-locks", "init", "-b", "main", str(repo)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=clean_git_env(),
        timeout=30,
        check=False,
    )
    if proc.returncode:
        raise AssertionError(f"git init -> {proc.returncode}: {proc.stderr or proc.stdout}")


def write(repo: Path, rel: str, text: str):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")


def write_bytes(repo: Path, rel: str, body: bytes):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


def commit(repo: Path, paths, message="fixture"):
    git(repo, "add", "--", *paths)
    git(repo, "commit", "-m", message)


class GitShipScopeTest(unittest.TestCase):
    def make_repo(self) -> Path:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name) / "repo"
        repo.mkdir()
        init_git(repo)
        git(repo, "config", "user.name", "Scope Test")
        git(repo, "config", "user.email", "scope@example.invalid")
        git(repo, "config", "core.autocrlf", "false")
        self.assertNotEqual(Path.cwd().resolve(), repo.resolve())
        return repo

    def collect(self, repo: Path, **kwargs):
        return scope.collect_and_classify(git_ship.Git(str(repo)), repo, **kwargs)

    @staticmethod
    def by_path(report):
        return {row["path"]: row for row in report["entries"]}

    def test_classify_domain_covers_exactly_eight_core_domains(self):
        cases = {
            "main/java/com/example/lms/service/ChatService.java": "backend-core",
            "main/java/com/example/lms/service/rag/RagService.java": "rag-llm",
            "main/java/com/example/lms/meta/DisplayBridge.java": "meta-display",
            "main/resources/static/chat/app.js": "web-ui",
            "scripts/git_ship.py": "scripts-ops",
            "scripts/test_git_ship.py": "test-harness",
            "docs/agents-rules/RULE.md": "docs-skills",
            "build.gradle": "build-config",
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(expected, scope.classify_domain(path))
        self.assertEqual(8, len(scope.CORE_DOMAINS))
        self.assertEqual(set(scope.CORE_DOMAINS), set(cases.values()))
        self.assertEqual(scope.DOMAIN_OTHER, scope.classify_domain("uploads/chat/example.md"))

    def test_crlf_only_modification_is_separated_from_real_change(self):
        repo = self.make_repo()
        write_bytes(repo, "scripts/eol.py", b"value = 1\n")
        write_bytes(repo, "scripts/real.py", b"value = 1\n")
        commit(repo, ["scripts/eol.py", "scripts/real.py"])

        write_bytes(repo, "scripts/eol.py", b"value = 1\r\n")
        write_bytes(repo, "scripts/real.py", b"value = 1\nextra = 2\n")
        report = self.collect(repo)
        rows = self.by_path(report)

        self.assertIn("scripts/eol.py", report["crlfOnly"])
        self.assertEqual("deferred", rows["scripts/eol.py"]["action"])
        self.assertEqual("crlf-only", rows["scripts/eol.py"]["reason"])
        self.assertEqual("ready", rows["scripts/real.py"]["action"])
        self.assertEqual(1, report["counts"]["ready"])

    def test_oversize_secret_runtime_and_junk_are_excluded(self):
        repo = self.make_repo()
        big = repo / "scripts" / "big.py"
        big.parent.mkdir(parents=True)
        with big.open("wb") as stream:
            stream.truncate(2 * 1024 * 1024 + 1)
        write(repo, "scripts/auth.json", "{}\n")
        write(repo, "data/runtime.txt", "runtime\n")
        write(repo, "scripts/__pycache__/cache.pyc", "cache")
        write(repo, "scripts/ok.py", "ok = True\n")

        report = self.collect(repo)
        rows = self.by_path(report)

        self.assertEqual("oversize-blob", rows["scripts/big.py"]["reason"])
        self.assertEqual("secret-path", rows["scripts/auth.json"]["reason"])
        self.assertEqual("runtime-path", rows["data/runtime.txt"]["reason"])
        self.assertEqual("junk-path", rows["scripts/__pycache__/cache.pyc"]["reason"])
        self.assertEqual("python-cache", rows["scripts/__pycache__/cache.pyc"]["detail"])
        self.assertEqual("ready", rows["scripts/ok.py"]["action"])
        self.assertEqual(4, report["counts"]["excluded"])

    def test_crlf_scan_skips_excluded_tracked_modifications(self):
        repo = self.make_repo()
        eligible = "scripts/eol.py"
        secret = "scripts/auth.json"
        runtime = "data/runtime.txt"
        oversize = "scripts/big.py"
        paths = [eligible, secret, runtime, oversize]
        for path in paths:
            write_bytes(repo, path, b"fixture\n")
        commit(repo, paths)

        for path in (eligible, secret, runtime):
            write_bytes(repo, path, b"fixture\r\n")
        write_bytes(repo, oversize, b"x" * (2 * 1024 * 1024 + 1))

        with patch.object(scope.backlog, "_crlf_only_paths",
                          wraps=scope.backlog._crlf_only_paths) as scanner:
            report = self.collect(repo)

        scanner.assert_called_once()
        self.assertEqual([eligible], [row["path"] for row in scanner.call_args.args[1]])
        self.assertEqual([eligible], report["crlfOnly"])
        self.assertEqual({secret, runtime, oversize}, {row["path"] for row in report["excluded"]})

    def make_deletion_report(self, area_counts):
        repo = self.make_repo()
        paths = []
        for area_name, count in area_counts.items():
            for index in range(count):
                rel = f"docs/{area_name}/file{index:02}.md"
                write(repo, rel, f"{area_name} {index}\n")
                paths.append(rel)
        commit(repo, paths)
        for rel in paths:
            (repo / rel).unlink()
        return self.collect(repo), paths

    def test_area_bulk_wave_quarantines_even_single_deletions(self):
        report, paths = self.make_deletion_report({"bulk": 16, "single": 1})
        rows = self.by_path(report)

        self.assertTrue(report["bulkDelete"]["active"])
        self.assertTrue(report["bulkDelete"]["areaWave"])
        self.assertFalse(report["bulkDelete"]["totalWave"])
        self.assertEqual(16, report["bulkDelete"]["areas"]["docs/bulk"])
        self.assertEqual(17, report["bulkDelete"]["total"])
        self.assertEqual(17, report["counts"]["quarantined"])
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual("quarantined", rows[path]["action"])
                self.assertEqual("bulk-delete-wave", rows[path]["reason"])

    def test_total_wave_quarantines_but_small_deletions_remain_ready(self):
        small_report, small_paths = self.make_deletion_report({"small": 15})
        small_rows = self.by_path(small_report)
        self.assertFalse(small_report["bulkDelete"]["active"])
        for path in small_paths:
            self.assertEqual("ready", small_rows[path]["action"])

        wave_report, wave_paths = self.make_deletion_report({"aa": 11, "bb": 11, "cc": 11})
        wave_rows = self.by_path(wave_report)
        self.assertTrue(wave_report["bulkDelete"]["active"])
        self.assertFalse(wave_report["bulkDelete"]["areaWave"])
        self.assertTrue(wave_report["bulkDelete"]["totalWave"])
        self.assertEqual(33, wave_report["bulkDelete"]["total"])
        self.assertEqual(33, wave_report["counts"]["quarantined"])
        for path in wave_paths:
            self.assertEqual("quarantined", wave_rows[path]["action"])

    def test_ignored_core_leak_warning(self):
        repo = self.make_repo()
        write(repo, ".gitignore", "scripts/ignored.py\n")
        write(repo, "scripts/ignored.py", "hidden = True\n")

        leaks = scope.check_ignored_core_leaks(git_ship.Git(str(repo)), repo)

        self.assertFalse(leaks["ok"])
        self.assertEqual("ignored-core-leak", leaks["warning"])
        self.assertEqual(1, leaks["count"])
        self.assertEqual("scripts/ignored.py", leaks["leaks"][0]["path"])
        self.assertEqual("scripts-ops", leaks["leaks"][0]["domain"])

    def test_ignored_directory_subtree_is_expanded_and_warned(self):
        repo = self.make_repo()
        write(repo, ".gitignore",
              "scripts/hidden_dir/\ntests/\ndisplay/\nsimulator/\nagent-prompts/\n")
        expected = [
            "agent-prompts/foo/guide.md",
            "display/widget.py",
            "scripts/hidden_dir/tool.py",
            "simulator/runner.py",
            "tests/test_sample.py",
        ]
        for rel in expected:
            write(repo, rel, "x = 1\n")

        leaks = scope.check_ignored_core_leaks(git_ship.Git(str(repo)), repo)

        self.assertFalse(leaks["ok"])
        self.assertEqual("ignored-core-leak", leaks["warning"])
        found = [item["path"] for item in leaks["leaks"]]
        for rel in expected:
            self.assertIn(rel, found)

        with patch.object(scope, "_run_git", side_effect=[
            scope.SimpleNamespace(returncode=0, stdout="scripts/hidden_dir/\0", stderr=""),
            scope.SimpleNamespace(returncode=0, stdout="", stderr=""),
            scope.SimpleNamespace(returncode=1, stdout="", stderr="ls-files expand failed"),
        ]):
            failed = scope.check_ignored_core_leaks(git_ship.Git(str(repo)), repo)
        self.assertIsNone(failed["ok"])
        self.assertEqual("ignored-scan-failed", failed["reason"])
        self.assertEqual("ignored-scan-failed", failed["warning"])

    def test_lease_and_coordinator_scopes_are_deferred(self):
        repo = self.make_repo()
        for rel in ("scripts/leased.py", "scripts/claimed.py", "scripts/free.py"):
            write(repo, rel, "value = True\n")

        report = self.collect(repo, lease_paths={"scripts/leased.py"},
                              coord_paths={"scripts/claimed.py"})
        rows = self.by_path(report)

        self.assertEqual("foreign-lease", rows["scripts/leased.py"]["reason"])
        self.assertEqual("coordinator-claim", rows["scripts/claimed.py"]["reason"])
        self.assertEqual("ready", rows["scripts/free.py"]["action"])

    def test_linked_dependency_groups_hold_transitively(self):
        repo = self.make_repo()
        for rel in ("scripts/a.py", "scripts/b.py", "scripts/c.py", "scripts/d.py"):
            write(repo, rel, "value = True\n")

        report = self.collect(
            repo,
            lease_paths={"scripts/a.py"},
            dependency_groups=[
                ("scripts/a.py", "scripts/b.py"),
                ("scripts/b.py", "scripts/c.py"),
            ],
        )
        rows = self.by_path(report)

        self.assertEqual("foreign-lease", rows["scripts/a.py"]["reason"])
        for path in ("scripts/b.py", "scripts/c.py"):
            with self.subTest(path=path):
                self.assertEqual("deferred", rows[path]["action"])
                self.assertEqual("dependency-group-held", rows[path]["reason"])
        self.assertEqual("ready", rows["scripts/d.py"]["action"])
        self.assertEqual("core-change", rows["scripts/d.py"]["reason"])
        self.assertEqual({"scripts/a.py", "scripts/b.py", "scripts/c.py"},
                         {row["path"] for row in report["deferred"]})
        self.assertEqual(3, report["counts"]["deferred"])
        self.assertEqual(1, report["counts"]["ready"])

    def test_semantic_commit_message_generation(self):
        paths = ["scripts/git_ship_scope.py", "scripts/git_ship.py"]
        statuses = {path: " M" for path in paths}
        domains = {path: "scripts-ops" for path in paths}

        message = scope.generate_commit_message(paths, statuses, domains)
        subject, separator, body = message.partition("\n\n")

        self.assertEqual("chore(scripts-ops): update operations scripts", subject)
        self.assertEqual("\n\n", separator)
        self.assertIn("Reason: preserve scoped update in scripts-ops (2 files)", body)
        self.assertIn("Verify: not run by message generator", body)
        self.assertIn("Constraint: domain-scope=scripts-ops; files=2/40; deletions=0/15", body)

        deletion = scope.generate_commit_message(
            ["docs/old.md"], {"docs/old.md": " D"}, {"docs/old.md": "docs-skills"})
        self.assertTrue(deletion.startswith("docs(docs-skills): remove old\n"), deletion)
        self.assertIn("deletions=1/15", deletion)


if __name__ == "__main__":
    unittest.main()
