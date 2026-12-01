from pathlib import Path
import tempfile
import unittest

import git_auto_commit_policy as policy


class PolicyTest(unittest.TestCase):
    def test_path_classes(self):
        cases = {
            "scripts/helpers.py": "source", "main/java/TestApp.java": "source",
            ".agents/skills/sample/SKILL.md": "docs_skill", "docs/guide.md": "docs_skill",
            "scripts/test_run.ps1": "test", "src/test/java/Example.java": "test",
            "UsersnninnAppDataLocalTemp01/file.py": "temp_junk", "tests/_tmp_offline/file.py": "temp_junk",
            "var/check.py": "temp_junk", "run/check.py": "temp_junk", "build/output": "temp_junk",
            "scripts/.bak-v1/config.py": "temp_junk", "scripts/tool.py.bak.1": "temp_junk",
            "proc-toolkit/re-got/confirm/confirm-live-001/output": "temp_junk",
            ".env.example": "forbidden", "a/.secrets/file.md": "forbidden", "a/auth.json": "forbidden",
            "a/example.pem": "forbidden", "a/example.key": "forbidden", "db/archive.mv.db": "forbidden",
            "../outside.py": "forbidden", "D:/bar.py": "forbidden", "dir/NUL.txt": "forbidden",
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(policy.classify_path(path), expected)
        self.assertFalse(policy.selectable("main/java/TestApp.java"))
        self.assertFalse(policy.selectable(".githooks/pre-commit"))

    def test_cohesive_chunks_and_caps(self):
        paths = ["scripts/zeta.py", "scripts/test_zeta.py", "scripts/test_zeta_optional.py"]
        records = [{"path": path} for path in paths]
        records += [{"path": f"docs/set/file{n:02}.md", "deleted": True} for n in range(25)]
        records += [{"path": f"docs/set/new{n:02}.md"} for n in range(60)]
        units = policy.chunk_commit_units(records)
        self.assertIn(set(paths), [set(unit["paths"]) for unit in units])
        self.assertEqual(sum(len(unit["paths"]) for unit in units), len(records))
        self.assertTrue(all(len(unit["paths"]) <= 40 and unit["deletions"] <= 15 for unit in units))

    def test_inferred_commands_and_unicode_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "scripts").mkdir()
            for path in ("test_alpha.py", "test_alpha_edge.py", "test_alpha.ps1", "test_beta.py"):
                (repo / "scripts" / path).touch()
            commands = policy.infer_verify_commands(repo, ["scripts/alpha.py", "scripts/run_alpha.ps1",
                                                       "docs/agents-rules/NOTE.md", ".agents/skills/x/SKILL.md"])
            self.assertEqual(len(commands), 5)
            self.assertTrue(any("test_alpha_edge.py" in command for command in commands))
            self.assertFalse(any("test_beta" in command for command in commands))
        message = policy.format_commit_message("변경", "목적", "검증", "범위")
        self.assertEqual(message.encode("utf-8").decode("utf-8"), "변경\n\nReason: 목적\nVerify: 검증\nConstraint: 범위\n")
        with self.assertRaises(ValueError):
            policy.format_commit_message("Invalid\nOther", "reason", "verify", "constraint")


if __name__ == "__main__":
    unittest.main()
