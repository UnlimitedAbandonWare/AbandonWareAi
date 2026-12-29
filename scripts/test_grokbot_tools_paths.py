"""Offline checks for the two consumers of historical Devin paths."""
import _winapi
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

import uaw_autolearn_boot as boot
import vibe_chat_autorefresh as refresh


class ToolMigrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.old = self.base / 'legacy'
        self.new = self.base / 'canonical'
        self.new.mkdir()
        self.link(self.old, self.new)
        self.enterContext(mock.patch.object(refresh, 'DEVIN_TOOLS', self.old))
        self.enterContext(mock.patch.object(boot, 'TOOLS', self.old))
        if hasattr(refresh, 'tools_paths'):
            self.enterContext(mock.patch.multiple(refresh.tools_paths, LEGACY=self.old, CANONICAL=self.new))

    def link(self, link, target):
        _winapi.CreateJunction(str(target), str(link))
        self.addCleanup(link.rmdir)

    def test_acceptance_uses_only_direct_alias(self):
        run = self.new / 'devin-sub/runs/fixture'
        run.mkdir(parents=True)
        data = dict(id='fixture', access='edit', state='DONE', accepted=True, acceptanceStatus='PASS',
                    startedAt='2025-01-02T00:00:00Z', endedAt='2025-01-02T00:01:00Z',
                    allowedPaths=['main/java/Fixture.java'])
        (run / 'sub-run.json').write_text(json.dumps(data), encoding='utf-8')
        self.assertIsNotNone(refresh.devin_accepted_scope('fixture', time.time()))
        moved = self.base / 'other'
        run.rename(moved)
        self.link(run, moved)
        with self.assertRaises(RuntimeError):
            refresh.devin_accepted_scope('fixture', time.time())

    def test_physical_receipt_in_legacy_archive(self):
        base = self.old / 'devin-dispatch/runs'
        original = self.new / 'devin-dispatch/runs/job'
        archive = original.parent / '_archive/codexsub/job'
        archive.mkdir(parents=True)
        (archive / 'meta.json').write_text(json.dumps({'runDir': str(base / 'job')}), encoding='utf-8')
        self.assertEqual(boot.devin_handle(original, base), archive)
        self.assertEqual(boot.devin_handle(base / 'job', base), archive)
        self.assertIsNone(boot.devin_handle(original.parent / 'bad' / '..' / 'job', base))
        self.assertIsNone(boot.devin_handle(self.base / 'wrong/job', base))
        self.link(original, archive)
        self.assertIsNone(boot.devin_handle(original, base))

    def test_verified_component_switch_rejects_wrong_target(self):
        self.old.rmdir()
        self.old.mkdir()
        for unit in ('devin-dispatch', 'auto-route', 'devin-sub'):
            old, new = self.old / unit, self.new / unit
            new.mkdir()
            self.link(old, new)
            self.assertEqual(refresh.tools_paths.checked(old / 'runs/job'), new / 'runs/job')
            self.assertEqual(refresh.tools_paths.logical(new / 'runs/job'), old / 'runs/job')
            self.link(new / 'nested', self.base)
            self.assertIsNone(refresh.tools_paths.checked(old / 'nested'))
        self.link(self.old / 'unrelated', self.new / 'devin-sub')
        self.assertIsNone(refresh.tools_paths.checked(self.old / 'unrelated/runs/job'))

    def test_pinned_working_directory_allows_only_exact_runs_target(self):
        self.old.rmdir()
        self.old.mkdir()
        for unit in ('devin-sub', 'devin-dispatch'):
            old = self.old / unit / 'runs'
            new = self.new / unit / 'runs'
            old.parent.mkdir()
            new.mkdir(parents=True)
            self.addCleanup(old.parent.rmdir)
            self.link(old, new)
            self.assertEqual(refresh.tools_paths.checked(old / 'job'), new / 'job')
            self.assertEqual(refresh.tools_paths.logical(new / 'job'), old / 'job')
            self.link(old.parent / 'wrong', new)
            self.assertIsNone(refresh.tools_paths.checked(old.parent / 'wrong' / 'job'))
            self.link(new / 'nested', self.base)
            self.assertIsNone(refresh.tools_paths.checked(old / 'nested'))
