from pathlib import Path
import tempfile
import unittest

from git_auto_commit_policy import gate, run
from test_git_auto_commit_orchestrator import require_git


class GitignoreTest(unittest.TestCase):
    def test_tail_is_anchored_and_preserves_sibling_source(self):
        expected = ["/UsersnninnAppDataLocalTemp*/", "/tests/_tmp_offline/", "/var/git-autocommit/",
                    "/proc-toolkit/re-got/confirm/confirm-live-*/"]
        actual = Path(__file__).resolve().parents[1] / ".gitignore"
        self.assertEqual(actual.read_text(encoding="utf-8").splitlines()[-4:], expected)
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            require_git(repo, "init")
            (repo / ".gitignore").write_text("\n".join(expected) + "\n", encoding="utf-8")
            command = [gate.git_exe(), "--no-optional-locks", "check-ignore", "--"]
            for path in ("UsersnninnAppDataLocalTemp-one/a.py", "tests/_tmp_offline/A.java",
                         "var/git-autocommit/log.json", "proc-toolkit/re-got/confirm/confirm-live-run/a.ps1"):
                self.assertEqual(run([*command, path], repo).returncode, 0)
            for path in ("main/java/Real.java", "scripts/real.py", "docs/real.md", "scripts/real.ps1",
                         "proc-toolkit/re-got/confirm/real.py", "tests/_tmp_offline_helper.py"):
                self.assertEqual(run([*command, path], repo).returncode, 1)


if __name__ == "__main__":
    unittest.main()
