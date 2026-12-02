"""Native Windows junction/hardlink checks in task-owned synthetic directories."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.test_codex_work_checkpoint import CP, decision


@unittest.skipUnless(os.name == 'nt', 'native Windows check')
class WindowsLinkCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='checkpoint-links-'))
        self.docs = self.root / 'docs'
        self.docs.mkdir()
        self.target = self.root / 'target'
        self.target.mkdir()
        self.data = self.target / 'fixture.txt'
        self.data.write_bytes(b'synthetic protected preimage\n')
        self.before = hashlib.sha256(self.data.read_bytes()).hexdigest()
        self.junction = self.docs / 'linked'
        self.hardlink = self.docs / 'hardlinked.txt'
        self.run = 'data/agent-handoff/codex-autonomy/link-probe'
        self.addCleanup(self.cleanup)

    def cleanup(self):
        # Never recurse through a junction or remove anything outside this root.
        if self.junction.exists():
            self.junction.rmdir()
        if self.hardlink.exists():
            self.hardlink.unlink()
        self.data.unlink()
        self.target.rmdir()
        self.docs.rmdir()
        self.root.rmdir()

    def test_junction_parent_rejected_before_checkpoint_backup(self):
        quote = lambda path: "'" + str(path).replace("'", "''") + "'"
        command = 'New-Item -ItemType Junction -Path ' + quote(self.junction) + ' -Target ' + quote(self.target) + ' -ErrorAction Stop | Out-Null'
        result = subprocess.run(['powershell', '-NoProfile', '-Command', command],
                                capture_output=True, timeout=15)
        self.assertEqual(0, result.returncode, 'synthetic junction creation failed')
        with self.assertRaisesRegex(CP.CheckpointError, 'reparse-traversal'):
            CP.begin(self.root, self.run, ['docs/linked/fixture.txt'], decision())
        self.assertFalse((self.root / self.run).exists())
        self.assertEqual(self.before, hashlib.sha256(self.data.read_bytes()).hexdigest())

    def test_hardlink_rejected_before_checkpoint_backup(self):
        os.link(self.data, self.hardlink)
        with self.assertRaisesRegex(CP.CheckpointError, 'hardlink-target'):
            CP.begin(self.root, self.run, ['docs/hardlinked.txt'], decision())
        self.assertFalse((self.root / self.run).exists())
        self.assertEqual(self.before, hashlib.sha256(self.data.read_bytes()).hexdigest())


if __name__ == '__main__':
    unittest.main()
