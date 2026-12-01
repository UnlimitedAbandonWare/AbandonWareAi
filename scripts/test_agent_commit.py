"""Fixture tests for agent_commit.py. The live repo is not mutated."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from functools import partial
from pathlib import Path

# Windows may hold a finished fixture directory briefly; functional assertions still fail normally.
FixtureDirectory = partial(tempfile.TemporaryDirectory, ignore_cleanup_errors=True)
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "scripts" / "agent_commit.py"
sys.path.insert(0, str(ROOT / "scripts"))
import conditional_local_git as gate  # noqa: E402

GIT = gate.git_exe()
MESSAGE = "Reason: agent fixture\nVerify: synthetic tests\nConstraint: local only\n"


def run_tool(*args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in __import__("os").environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        [sys.executable, "-B", str(TOOL), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, check=False,
    )


def payload(proc: subprocess.CompletedProcess[str]) -> dict:
    return json.loads(proc.stdout)


def git(repo: Path, *args: str) -> None:
    subprocess.run([GIT, "-C", str(repo), *args], check=True, capture_output=True)


def git_out(repo: Path, *args: str) -> str:
    return subprocess.check_output([GIT, "-C", str(repo), *args]).decode().strip()


def make_repo(root: Path) -> Path:
    repo = root / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "--local", "user.name", "Agent Commit Test")
    git(repo, "config", "--local", "user.email", "agent-commit@example.com")
    git(repo, "config", "--local", "demo1.gittest", "fixture")
    git(repo, "config", "--local", "commit.gpgsign", "false")
    git(repo, "config", "--local", "gc.auto", "0")
    git(repo, "config", "--local", "maintenance.auto", "false")
    git(repo, "config", "--local", "core.fsmonitor", "false")
    return repo


def message_file(root: Path, body: str = MESSAGE) -> Path:
    path = root / "message.txt"
    path.write_text(body, encoding="utf-8")
    return path


def head_count(repo: Path) -> int:
    proc = subprocess.run([GIT, "-C", str(repo), "rev-list", "--count", "HEAD"],
                        capture_output=True, text=True)
    return int(proc.stdout.strip()) if proc.returncode == 0 else 0


class AgentCommitTests(unittest.TestCase):
    def test_paths_file_bom_rejected(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            (repo / "a.txt").write_text("a\n", encoding="utf-8")
            paths = root / "paths.txt"
            paths.write_bytes(b"\xef\xbb\xbfa.txt\n")
            proc = run_tool("--repo", str(repo), "--paths-file", str(paths),
                            "--message-file", str(message_file(root)))
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(payload(proc)["reason"], "paths-file-bom")

    def test_paths_file_variants_union_dedupe(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            for name in ("a.txt", "b.txt", "c.txt", "d.txt"):
                (repo / name).write_text(name + "\n", encoding="utf-8")
            paths = root / "paths.txt"
            paths.write_bytes(b"a.txt\r\nb.txt\n# comment\r\n\nc.txt\n")
            proc = run_tool("--repo", str(repo), "--paths-file", str(paths),
                            "--path", "d.txt", "--path", "a.txt",
                            "--message-file", str(message_file(root)))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            out = payload(proc)
            self.assertEqual(out["outcome"], "plan")  # --dry-run is default
            self.assertEqual(out["pathsFileCount"], 3)
            self.assertEqual(out["candidatePaths"], ["a.txt", "b.txt", "c.txt", "d.txt"])

    def test_paths_file_nul_separated(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            for name in ("a.txt", "b.txt"):
                (repo / name).write_text(name + "\n", encoding="utf-8")
            paths = root / "paths.txt"
            paths.write_bytes(b"a.txt\0b.txt\0")
            proc = run_tool("--repo", str(repo), "--paths-file", str(paths),
                            "--message-file", str(message_file(root)))
            out = payload(proc)
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(out["candidatePaths"], ["a.txt", "b.txt"])

    def test_exclusion_table(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            rels = ["scratch/a.txt", "w6f257/x.txt", "_rescue/y.txt", "backups/z.txt",
                    "a.bak", "b.bak-1", "c.bak_2", "d.bak.3", "__pycache__/m.py", "ok.txt"]
            for rel in rels:
                p = repo / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("x\n", encoding="utf-8")
            args = ["--repo", str(repo), "--message-file", str(message_file(root))]
            for rel in rels:
                args += ["--path", rel]
            proc = run_tool(*args)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            out = payload(proc)
            rules = {e["path"]: e["rule"] for e in out["excludedPaths"]}
            self.assertEqual(rules["scratch/a.txt"], "scratch-path")
            self.assertEqual(rules["w6f257/x.txt"], "w6f257-path")
            self.assertEqual(rules["_rescue/y.txt"], "rescue-path")
            self.assertEqual(rules["backups/z.txt"], "backups-path")
            for leaf in ("a.bak", "b.bak-1", "c.bak_2", "d.bak.3"):
                self.assertEqual(rules[leaf], "bak-leaf")
            self.assertEqual(rules["__pycache__/m.py"], "pycache-path")
            self.assertEqual(out["candidatePaths"], ["ok.txt"])

    def test_excluded_only_paths_defers(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            (repo / "scratch").mkdir()
            (repo / "scratch" / "a.txt").write_text("x\n", encoding="utf-8")
            proc = run_tool("--repo", str(repo), "--path", "scratch/a.txt",
                            "--message-file", str(message_file(root)), "--apply")
            self.assertEqual(proc.returncode, 4)
            self.assertEqual(payload(proc)["reason"], "no-eligible-paths")
            self.assertEqual(head_count(repo), 0)

    def test_oversized_and_boundary(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            (repo / "big.bin").write_bytes(b"a" * 5_000_001)
            (repo / "fits.bin").write_bytes(b"a" * 4_900_000)
            proc = run_tool("--repo", str(repo), "--path", "big.bin", "--path", "fits.bin",
                            "--message-file", str(message_file(root)))
            out = payload(proc)
            self.assertEqual(proc.returncode, 0, proc.stdout)
            rules = {e["path"]: e["rule"] for e in out["excludedPaths"]}
            self.assertEqual(rules["big.bin"], "oversized-candidate")
            self.assertEqual(out["candidatePaths"], ["fits.bin"])

    def test_binary_excluded_report_image_carveout(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            (repo / "bin.dat").write_bytes(b"\x00\x01\x02binary")
            img = repo / "docs" / "reports"
            img.mkdir(parents=True)
            (img / "shot.png").write_bytes(b"\x89PNG\x00" + b"\x00" * 4096)
            proc = run_tool("--repo", str(repo), "--path", "bin.dat",
                            "--path", "docs/reports/shot.png",
                            "--message-file", str(message_file(root)))
            out = payload(proc)
            self.assertEqual(proc.returncode, 0, proc.stdout)
            rules = {e["path"]: e["rule"] for e in out["excludedPaths"]}
            self.assertEqual(rules["bin.dat"], "binary-candidate")
            self.assertEqual(out["candidatePaths"], ["docs/reports/shot.png"])

    def test_forbidden_and_guard_path_rules(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            (repo / ".env").write_text("x=1\n", encoding="utf-8")
            (repo / "var").mkdir()
            (repo / "var" / "run.txt").write_text("x\n", encoding="utf-8")
            (repo / "ok.txt").write_text("x\n", encoding="utf-8")
            proc = run_tool("--repo", str(repo), "--path", ".env",
                            "--path", "var/run.txt", "--path", "ok.txt",
                            "--message-file", str(message_file(root)))
            out = payload(proc)
            rules = {e["path"]: e["rule"] for e in out["excludedPaths"]}
            self.assertEqual(rules[".env"], "forbidden-path")
            self.assertEqual(rules["var/run.txt"], "runtime-data-path")
            self.assertEqual(out["candidatePaths"], ["ok.txt"])

    def test_dry_run_is_default_no_commit(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            (repo / "a.txt").write_text("a\n", encoding="utf-8")
            proc = run_tool("--repo", str(repo), "--path", "a.txt",
                            "--message-file", str(message_file(root)))
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(payload(proc)["outcome"], "plan")
            self.assertEqual(head_count(repo), 0)

    def test_apply_commits_selected_foreign_staged_preserved(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            (repo / "foreign.txt").write_text("foreign\n", encoding="utf-8")
            (repo / "owned.txt").write_text("owned\n", encoding="utf-8")
            git(repo, "add", "--", "foreign.txt")  # staged by someone else
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message_file(root)), "--apply")
            out = payload(proc)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(out["outcome"], "committed")
            self.assertTrue(out["foreignStagingPreserved"])
            staged = git_out(repo, "diff", "--cached", "--name-only")
            self.assertEqual(staged, "foreign.txt")  # foreign entry still staged
            tree = git_out(repo, "ls-tree", "-r", "--name-only", "HEAD")
            self.assertEqual(tree, "owned.txt")

    def test_guard_findings_drop_only_flagged_own_paths(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            (repo / "foreign.txt").write_text("foreign\n", encoding="utf-8")
            git(repo, "add", "--", "foreign.txt")
            (repo / "secret.txt").write_text("key = AKIA" + "A" * 16 + "\n", encoding="utf-8")
            (repo / "clean.txt").write_text("clean\n", encoding="utf-8")
            proc = run_tool("--repo", str(repo), "--path", "secret.txt", "--path", "clean.txt",
                            "--message-file", str(message_file(root)), "--apply")
            out = payload(proc)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(out["outcome"], "committed")
            flagged = {e["path"]: e["rule"] for e in out["excludedPaths"]}
            self.assertIn("secret.txt", flagged)
            self.assertIn("aws-access-key", flagged["secret.txt"])
            self.assertNotIn("AKIA", proc.stdout)  # rule only, never values
            self.assertEqual(git_out(repo, "diff", "--cached", "--name-only"), "foreign.txt")
            self.assertEqual(git_out(repo, "ls-tree", "-r", "--name-only", "HEAD"), "clean.txt")

    def test_user_commit_window_defers(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            (repo / "a.txt").write_text("a\n", encoding="utf-8")
            (repo / "var").mkdir()
            (repo / "var" / "git-commit-window.flag").write_text(
                json.dumps({"openedAt": "2099-01-01T00:00:00Z", "ttlMinutes": 6000, "by": "test"}),
                encoding="utf-8")
            for extra in ([], ["--apply"]):
                proc = run_tool("--repo", str(repo), "--path", "a.txt",
                                "--message-file", str(message_file(root)), *extra)
                self.assertEqual(proc.returncode, 4)
                self.assertEqual(payload(proc)["reason"], "user-commit-window-open")
            self.assertEqual(head_count(repo), 0)

    def test_push_arg_rejected(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            proc = run_tool("--repo", str(repo), "--path", "a.txt",
                            "--message-file", str(message_file(root)), "--push")
            self.assertEqual(proc.returncode, 2)

    def test_message_labels_required(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            (repo / "a.txt").write_text("a\n", encoding="utf-8")
            proc = run_tool("--repo", str(repo), "--path", "a.txt",
                            "--message-file", str(message_file(root, "no labels\n")), "--apply")
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(payload(proc)["reason"],
                             "message-missing-reason-verify-constraint")
            self.assertEqual(head_count(repo), 0)

    def test_deletion_candidate_allowed(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            (repo / "gone.txt").write_text("g\n", encoding="utf-8")
            git(repo, "add", "--", "gone.txt")
            git(repo, "commit", "-m", "baseline")
            (repo / "gone.txt").unlink()
            proc = run_tool("--repo", str(repo), "--path", "gone.txt",
                            "--message-file", str(message_file(root)), "--apply")
            out = payload(proc)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(out["outcome"], "committed")
            self.assertEqual(git_out(repo, "ls-tree", "-r", "--name-only", "HEAD"), "")

    def test_no_paths_given(self):
        with FixtureDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            proc = run_tool("--repo", str(repo), "--message-file", str(message_file(root)))
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(payload(proc)["reason"], "no-paths")


if __name__ == "__main__":
    unittest.main()
