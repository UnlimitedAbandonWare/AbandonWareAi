import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZIP_STORED, ZipFile

import chat_patch_verify_cycle as cycle
import chat_static_release as static
import vibe_chat_autorefresh as auto


def digest(data):
    return hashlib.sha256(data).hexdigest()


class StaticReleaseTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.path = 'main/resources/static/css/chat-workspace.css'
        self.entry = 'BOOT-INF/classes/static/css/chat-workspace.css'
        self.meta = 'BOOT-INF/classes/git.properties'
        self.source = self.root / self.path
        self.source.parent.mkdir(parents=True)
        self.before = b'body { color: blue; }'
        self.after = b'body { color: green; }'
        self.source.write_bytes(self.after)
        source_jar = self.root / 'base.jar'
        with ZipFile(source_jar, 'w') as jar:
            jar.writestr(self.entry, self.before)
            jar.writestr(self.meta, b'awx.build.id=old-build\ngit.commit.id=base\n')
            jar.writestr('BOOT-INF/classes/templates/chat-ui.html', '<link href="/css/chat-workspace.css?v=1" rel="stylesheet">')
            jar.writestr('BOOT-INF/classes/unverified-deletion.txt', b'preserve')
            jar.writestr('BOOT-INF/lib/sandbox.jar', b'nested', compress_type=ZIP_STORED)
        base_sha = digest(source_jar.read_bytes())
        runtime = self.root / 'run/g2-runtime'
        release = runtime / 'releases' / ('boot-' + base_sha[:20])
        release.mkdir(parents=True)
        source_jar.rename(release / 'app.jar')
        self.base = release / 'app.jar'
        self.selection = runtime / 'current.json'
        self.selection.write_text(json.dumps({
            'inputKind': 'verified-boot-jar', 'id': release.name, 'release': str(release),
            'promotionProof': {'browserVerify': {'verdict': 'PASS', 'jarSha256': base_sha}}}), encoding='utf-8')
        self.intent = {'path': self.path, 'before': digest(self.before),
                       'after': digest(self.after), 'baseJarSha256': base_sha}

    def test_only_stylesheet_and_build_stamp_change(self):
        jar = self.root / 'candidate.jar'
        proof = static.prepare(self.root, jar, self.intent, 'static-fixture')
        with ZipFile(self.base) as before, ZipFile(jar) as after:
            self.assertEqual(before.namelist(), after.namelist())
            self.assertEqual([name for name in before.namelist() if before.read(name) != after.read(name)],
                             [self.entry, self.meta])
            self.assertEqual(after.read(self.entry), self.after)
            self.assertEqual(after.getinfo('BOOT-INF/lib/sandbox.jar').compress_type, ZIP_STORED)
        self.assertEqual(proof['sha256'], digest(jar.read_bytes()))
        self.assertEqual(set(proof['changedEntries']), {self.entry, self.meta})

    def test_source_and_live_base_preimages_are_both_required(self):
        for changed in ({'before': '0' * 64}, {'after': '1' * 64}, {'baseJarSha256': '2' * 64}):
            with self.subTest(changed=changed), self.assertRaises(static.StaticReleaseError):
                static.prepare(self.root, self.root / 'candidate.jar', {**self.intent, **changed}, 'static-fixture')

    def test_network_css_and_scope_widening_are_rejected(self):
        self.source.write_bytes(b'body { background: url(https://example.invalid/pixel); }')
        with self.assertRaises(static.StaticReleaseError):
            static.prepare(self.root, self.root / 'candidate.jar',
                           {**self.intent, 'after': digest(self.source.read_bytes())}, 'static-fixture')
        with self.assertRaises(static.StaticReleaseError):
            static.prepare(self.root, self.root / 'candidate.jar',
                           {**self.intent, 'path': 'main/resources/application.properties'}, 'static-fixture')

    def test_scope_keeps_unknown_and_runtime_writers_fenced(self):
        ctx = {'cfg': {'static_overlay': self.intent}}
        for path in (self.path, 'main/resources/static/css', 'run/g2-runtime', 'scripts/chat_static_release.py'):
            self.assertTrue(cycle.conflicting_writer(ctx, {'paths': [path]}))
        self.assertTrue(cycle.conflicting_writer(ctx, {'paths': []}))
        self.assertFalse(cycle.conflicting_writer(ctx, {'paths': ['main/java/Active.java', 'src/test/java/Other.java']}))
        self.assertTrue(cycle.conflicting_writer({}, {'paths': ['main/java/Active.java']}))

    def test_selective_ticket_resolution_cannot_acknowledge_advisory_or_cross_file_tickets(self):
        approved = {self.path: self.intent['after']}
        ctx = {'cfg': {'root': self.root, 'static_overlay': self.intent}, 'verify_tickets': [
            {'id': 'exact', 'postimages': approved,
             'completion': {'claimGeneration': 1, 'claimAcquiredAt': '2026-12-02T12:00:00+00:00',
                            'runId': 'fixture-run', 'taskId': None}},
            {'id': 'outside', 'postimages': {'main/resources/static/js/chat.js': 'a' * 64}},
            {'id': 'joint', 'postimages': {**approved, 'main/resources/static/js/chat.js': 'a' * 64}},
            {'id': 'advisory'},
        ]}
        self.assertEqual(cycle.matching_verify_tickets(ctx), ['exact'])

    def test_commit_recovery_requires_exact_scoped_public_browser_report(self):
        snapshot = {self.path: self.intent['after']}
        signature = auto.snapshot_digest(snapshot)
        pending = {'snapshot': snapshot, 'sourceSha256': signature, 'staticOverlay': self.intent}
        sha = self.intent['baseJarSha256']
        build = {'packagedDigestsSha256': signature, 'sha256': sha, 'buildId': 'fixture',
                 'staticOverlay': self.intent}
        browser = {'verdict': 'PASS', 'buildId': 'fixture', 'jarSha256': sha}
        path = self.root / 'var/chat-browser-verify/report.json'
        path.parent.mkdir(parents=True)
        detail = {'verdict': 'PASS', 'heartbeat': {'match': True}, 'freshness': {'probed': [{
            'path': '/css/chat-workspace.css', 'result': 'FRESH', 'httpStatus': 200,
            'sha256': self.intent['after'], 'expected': self.intent['after']}]}}
        with patch.object(auto, 'runtime_status', return_value={'main': {
            'release': self.base.parent.name, 'alive': True, 'ready': True}}):
            self.assertFalse(auto.verified_attempt_release(self.root, 'main', pending, build, browser, {}))
            browser['report'] = str(path)
            self.assertFalse(auto.verified_attempt_release(self.root, 'main', pending, build, browser, {}))
            path.write_text(json.dumps(detail), encoding='utf-8')
            self.assertTrue(auto.verified_attempt_release(self.root, 'main', pending, build, browser, {}))

    def test_native_browser_requires_scoped_resource_even_if_browser_summary_passes(self):
        manager_file = Path(__file__).resolve().parents[1] / 'run/g2-runtime/manage.py'
        spec = importlib.util.spec_from_file_location('static_test_manager', manager_file)
        manager = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(manager)
        cycle.save_json(self.base.parent / 'manifest.json', {'kind': manager.BOOT_KIND})

        def browser_process(argv, **kwargs):
            report = Path(argv[argv.index('--out') + 1])
            cycle.save_json(report, {'verdict': 'PASS', 'heartbeat': {'match': True},
                                     'freshness': {'probed': []}})
            return subprocess.CompletedProcess(argv, 0, stdout='{"verdict":"PASS"}')

        with patch.multiple(manager, ROOT=self.root, BASE=self.root / 'run/g2-runtime',
                            fetch=lambda *_: (200, b'{"awx":{"buildId":"old-build"}}')), \
             patch.object(manager.subprocess, 'run', side_effect=browser_process):
            with self.assertRaisesRegex(RuntimeError, 'static-overlay-public-browser-proof-missing'):
                manager.run_browser_verify({'role': 'main', 'port': 18180}, self.base.parent, static_style=self.intent)
