"""Contract checks for the two-asset main prepare-only path. No live ports."""
import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import chat_patch_verify_cycle as cycle
import chat_scoped_js as js
from chat_static_release import META, TEMPLATE, sha, verify_delta, write_archive


class ScopedJsTests(unittest.TestCase):
    def test_no_direct_rollout_or_test_override(self):
        args = ['--target', 'main', '--scoped-chat-js', 'a' * 64]
        with contextlib.redirect_stderr(io.StringIO()):
            for extra in ([], ['--prepare-only', '--test', 'A'], ['--prepare-only', '--skip-build-if-unchanged']):
                with self.assertRaises(SystemExit):
                    cycle.validated_args(cycle.build_parser(), args + extra)
        cfg = cycle.build_config(cycle.validated_args(cycle.build_parser(), args + ['--prepare-only']))
        self.assertIsNotNone(cycle.candidate_role_rejection(cfg, 'worker'))
        self.assertTrue(cfg['prepare_only'])

    def test_conflicts_are_scoped_only_after_validation(self):
        ctx = {'cfg': {'scoped_chat_js': 'a' * 64}}
        java = {'paths': ['main/java/com/example/lms/service/ChatWorkflow.java']}
        self.assertTrue(cycle.conflicting_writer(ctx, java))
        ctx['js_scope'] = {'inputs': dict.fromkeys(js.SOURCES), 'bundle': 'var/chat-vibe-refresh/js/test'}
        self.assertFalse(cycle.conflicting_writer(ctx, java))
        for path in (*js.SOURCES, 'main/resources', 'scripts/chat_scoped_js.py',
                     'run/g2-runtime/manage.py', 'var/chat-vibe-refresh/js/test/chat.js'):
            self.assertTrue(cycle.conflicting_writer(ctx, {'paths': [path]}), path)
        self.assertTrue(cycle.conflicting_writer(ctx, {}))

    def test_freshness_requires_both_actual_digests(self):
        expected = {name: '1' * 64 for name in js.NAMES}
        rows = [dict(path='/js/' + n, result='FRESH', httpStatus=200, expected=v, sha256=v)
                for n, v in expected.items()]
        report = dict(verdict='PASS', heartbeat={'match': True}, freshness={'fresh': True, 'probed': rows})
        self.assertTrue(js.browser_ok(report, expected))
        rows[0]['result'] = 'NO_EXPECTATION'
        self.assertFalse(js.browser_ok(report, expected))
        rows[0]['result'] = 'FRESH'
        rows[1]['sha256'] = '0' * 64
        self.assertFalse(js.browser_ok(report, expected))

    def test_archive_delta_and_source_scope(self):
        with TemporaryDirectory() as d:
            base, out = Path(d) / 'old.jar', Path(d) / 'new.jar'
            bodies = {n: n.encode() for n in js.NAMES}
            build_id = 'home-perf-20261217-' + sha(b''.join(bodies.values()))[:12]
            with ZipFile(base, 'w') as z:
                z.writestr(META, b'awx.build.id=old\ngit.commit.id=' + b'a' * 40 + b'\n')
                z.writestr(TEMPLATE, ''.join(f'<script src="/js/{n}"></script>' for n in js.NAMES))
                for n in js.NAMES:
                    z.writestr(js.ENTRY + n, b'old')
                z.writestr('App.class', b'constant')
            with ZipFile(base) as z:
                delta = js.replacements(z, bodies, 'b' * 64, 'c' * 40, build_id)
                self.assertEqual(set(delta), {META, *(js.ENTRY + n for n in js.NAMES)})
                write_archive(z, out, delta)
                verify_delta(z, out, delta)
                write_archive(z, out, {**delta, 'App.class': b'changed'})
                with self.assertRaises(ValueError):
                    verify_delta(z, out, delta)
                with self.assertRaises(ValueError):
                    js.replacements(z, {**bodies, '../bad': b''}, 'b' * 64, 'c' * 40, build_id)

    def test_no_arbitrary_bundle_paths(self):
        for value in ('', '.', '../other', 'a'*63, 'A'*64, 'a'*64 + '/extra'):
            with self.assertRaises(ValueError):
                js.validate(Path.cwd(), value, cycle.GATE_TESTS)

    def test_no_empty_or_failed_tests(self):
        for doc in ({}, {'verdict': 'PASS', 'testsRun': 0}, {'verdict': 'FAIL', 'testsRun': 1}):
            with self.assertRaises(ValueError):
                js.java_gate(doc, '', cycle.GATE_TESTS, 'a' * 64)


if __name__ == '__main__':
    unittest.main()
