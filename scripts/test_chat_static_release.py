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

    def design_fixture(self):
        template = 'main/resources/templates/chat-ui.html'
        self.html = self.root / template
        self.html.parent.mkdir(parents=True)
        body = (b'<link href="/css/chat-workspace.css?v=1" rel="stylesheet">'
                b'<details class="rag-intro__details"><summary>Intro</summary><p>Old</p></details>'
                b'<a href="/portfolio">Link</a>')
        self.content = body.replace(b'Old', b'New')
        self.html.write_bytes(self.content)
        temp = self.root / 'repacked.jar'
        with ZipFile(self.base) as before:
            static.write_archive(before, temp, {static.TEMPLATE: body})
        self.pin = static.digest(temp)
        self.enterContext(patch.object(static, 'incumbent', return_value=(self.pin, temp)))
        self.ticket = {'id': 't1', 'state': 'pending',
                       'postimages': {self.path: digest(self.after), template: digest(self.content)},
                       'completion': {'claimGeneration': 1, 'claimAcquiredAt': '2026-12-02T12:00:00+00:00',
                                      'runId': 'fixture-run', 'taskId': None}}
        return template

    def test_completed_design_ticket_binds_both_inputs_and_protects_unrelated_entries(self):
        template = self.design_fixture()
        intent = static.ticket_intent(self.root, self.ticket, self.pin)
        self.assertEqual(static.postimages(intent), self.ticket['postimages'])
        self.assertEqual(set(static.prepare(self.root, self.root / 'out.jar', intent, 'demo')['changedEntries']),
                         {self.entry, self.meta, static.TEMPLATE})
        ctx = {'cfg': {'static_overlay': intent, 'root': self.root}, 'verify_tickets': [self.ticket]}
        self.assertEqual(cycle.matching_verify_tickets(ctx), ['t1'])
        self.assertTrue(cycle.conflicting_writer(ctx, {'paths': [template]}))
        self.assertFalse(cycle.conflicting_writer(ctx, {'paths': ['main/java/Engine.java']}))
        self.html.write_bytes(b'changed')
        self.assertEqual(cycle.matching_verify_tickets(ctx), [])
        with self.assertRaises(static.StaticReleaseError):
            static.prepare(self.root, self.root / 'out2.jar', intent, 'demo')

    def test_design_rejects_unexpected_library_delta_before_publishing_archive(self):
        self.design_fixture()
        intent = static.ticket_intent(self.root, self.ticket, self.pin)
        output = self.root / 'design.jar'
        write = static.write_archive

        def inject_library_change(before, path, replacements):
            write(before, path, {**replacements, 'BOOT-INF/lib/sandbox.jar': b'unreviewed'})

        with patch.object(static, 'write_archive', side_effect=inject_library_change):
            with self.assertRaisesRegex(static.StaticReleaseError, 'static-overlay-unexpected-archive-delta'):
                static.prepare(self.root, output, intent, 'demo')
        self.assertFalse(output.exists())
        self.assertFalse(output.with_suffix('.tmp').exists())

    def test_design_scope_rejects_active_markup_link_loss_and_mixed_api(self):
        template = self.design_fixture()
        for bad in (b'<script>x</script>', b'<img onerror=x>', b'[[expression]]', b'{{unsafe}}'):
            with self.subTest(bad=bad), self.assertRaises(static.StaticReleaseError):
                static.verify_intro(self.content, self.content.replace(b'New', bad))
        with self.assertRaises(static.StaticReleaseError):
            static.verify_intro(self.content, self.content.replace(b'/portfolio', b'/other'))
        for changes in ({'state': 'resolved'}, {'completion': None},
                        {'paths': [self.path, template, 'main/java/A.java']},
                        {'postimages': {self.path: digest(self.after), 'main/java/A.java': 'f'*64}},
                        {'postimages': {template: digest(self.content)}}):
            with self.subTest(change=changes), self.assertRaises(static.StaticReleaseError):
                static.ticket_intent(self.root, {**self.ticket, **changes}, self.pin)

    def test_preflight_cancels_on_unknown_state_or_pending_transaction(self):
        self.design_fixture()
        runtime = self.selection.parent
        selected = json.loads(self.selection.read_bytes())
        selected['pid'] = 42
        cycle.save_json(self.selection, selected)
        tx = {'phase': 'complete', 'release': selected['release'], 'pid': 42}
        cycle.save_json(runtime/'transaction.json', tx)
        state = self.root/'var/chat-vibe-refresh/automatic/state.json'
        cfg = {'root': self.root, 'design_ticket': 't1', 'expected_incumbent_sha256': self.pin}
        with patch.object(cycle, 'coord', return_value=({'verifyQueue': [self.ticket]}, 0)):
            ctx = {'steps': [], 'cfg': cfg.copy()}
            cycle.bind_design_ticket(ctx)
            self.assertEqual(ctx['cfg']['tickets'], ['t1'])
            self.assertEqual(ctx['cfg']['expected_packaged_sha'], auto.snapshot_digest(self.ticket['postimages']))
            idle = {'target': 'main', 'baseline': {}}
            for doc in ({}, {**idle, 'pendingAttempt': {'id': 'other'}},
                        {**idle, 'pendingAttempt': []}, {**idle, 'pinnedRelease': {'hash': 'unknown'}}):
                cycle.save_json(state, doc)
                with self.assertRaises(cycle.CycleAbort):
                    cycle.bind_design_ticket({'steps': [], 'cfg': cfg.copy(), 'classification': None})
            state.unlink()
            cycle.save_json(runtime/'transaction.json', {**tx, 'phase': 'verified-candidate'})
            with self.assertRaises(cycle.CycleAbort):
                cycle.bind_design_ticket({'steps': [], 'cfg': cfg.copy(), 'classification': None})

    def test_design_ticket_requires_native_main_and_pinned_incumbent(self):
        parser = cycle.build_parser()
        argv = ['--target', 'main', '--role', 'coordinator', '--design-ticket', 't1',
                '--expected-incumbent-sha256', self.intent['baseJarSha256']]
        self.assertEqual(cycle.build_config(cycle.validated_args(parser, argv))['design_ticket'], 't1')
        for extra in (['--verify-only'], ['--store', 'other'], ['--test', 'A'], ['--prepare-only'],
                      ['--target', 'dev'], ['--role', 'worker'], ['--ticket', 'other']):
            with self.subTest(extra=extra), self.assertRaises(SystemExit):
                cycle.validated_args(parser, argv + extra)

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
