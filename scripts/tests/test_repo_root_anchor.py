import unittest
import os
import tempfile
from scripts.repo_root_anchor import resolve_repo_root, CANONICAL_DEFAULT

class TestRepoRootAnchor(unittest.TestCase):
    def test_canonical_root_from_current(self):
        root = resolve_repo_root()
        self.assertTrue(os.path.exists(os.path.join(root, "AGENTS.md")))

    def test_from_temp_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = resolve_repo_root(tmp)
            # Should resolve back to canonical default
            self.assertEqual(os.path.normpath(root), os.path.normpath(CANONICAL_DEFAULT))

if __name__ == "__main__":
    unittest.main()
