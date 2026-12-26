from datetime import datetime, timezone
import importlib.util
from io import BytesIO
import json
import os
from pathlib import Path
from subprocess import CompletedProcess, CREATE_NEW_PROCESS_GROUP, CREATE_NO_WINDOW, \
    DETACHED_PROCESS, run
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
# [WHY 2026-11-26] `python -B -m unittest scripts.test_...` puts the repo root,
# not scripts/, on sys.path; sibling modules (test_vibe_chat_main does
# `from test_vibe_chat_refresh import manager`) need the script dir first.
sys.path.insert(0, str(Path(__file__).resolve().parent))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


manager = load('vibe_refresh_manager', 'run/g2-runtime/manage.py')
wrapper = load('vibe_refresh_wrapper', 'scripts/vibe_chat_refresh.py')


class RuntimeRefreshTest(unittest.TestCase):
    def test_stop_dev_preserves_selected_release_and_rejects_foreign_sibling(self):
        recorded = {'role': 'dev', 'port': 18190, 'pid': 321, 'release': 'boot-dev'}
        with TemporaryDirectory() as tmp, patch.object(manager, 'BASE', Path(tmp)), \
                patch.object(manager, 'same', return_value=True), \
                patch.object(manager, 'process'), patch.object(manager, 'stop') as stop, \
                patch.object(manager, 'dev_port_owners') as ports:
            state = Path(tmp) / 'dev.json'
            manager.save(state, recorded)
            ports.return_value = {18190: [321], 18191: [999], 18192: []}
            with self.assertRaisesRegex(RuntimeError, 'dev-port-18191-foreign-owned'):
                manager.stop_dev()
            stop.assert_not_called()
            ports.side_effect = [{18190: [321], 18191: [321], 18192: []}, {}]
            self.assertTrue(manager.stop_dev()['stopped'])
            stop.assert_called_once_with(recorded)
            self.assertEqual(manager.read(state), recorded)

    def test_state_flush_failure_preserves_previous_checkpoint(self):
        with TemporaryDirectory() as temp:
            state = Path(temp) / 'state.json'
            wrapper.save(state, {'value': 'previous'})
            with patch.object(wrapper.os, 'fsync', side_effect=OSError('staging failed')), \
                    patch.object(wrapper.os, 'replace', wraps=wrapper.os.replace) as replace:
                with self.assertRaisesRegex(OSError, 'staging failed'):
                    wrapper.save(state, {'value': 'candidate'})
                replace.assert_not_called()
            self.assertEqual(wrapper.read(state), {'value': 'previous'})
            self.assertEqual(list(state.parent.iterdir()), [state])

    def test_boot_hash_mismatch_stops_before_staging(self):
        with TemporaryDirectory() as temp, patch.object(manager, 'ROOT', Path(temp)), \
                patch.object(manager, 'BASE', Path(temp) / 'runtime'):
            jar = Path(temp) / 'build.jar'
            jar.write_bytes(b'modified after verification')
            with self.assertRaisesRegex(RuntimeError, 'boot-jar-hash-mismatch'):
                manager.stage_boot_jar(jar, '0' * 64)
            self.assertFalse(manager.BASE.exists())

    def test_packaging_timestamp_is_ignored_but_changed_chat_assets_are_not(self):
        with TemporaryDirectory() as temp:
            jars = [Path(temp) / f'{index}.jar' for index in range(3)]
            for index, jar in enumerate(jars):
                with ZipFile(jar, 'w') as archive:
                    archive.writestr('BOOT-INF/classes/git.properties',
                                     f'awx.build.id=run-{index}\ngit.build.time={index}\ngit.commit.id=a\n')
                    archive.writestr('BOOT-INF/classes/static/chat.js', f'content {index // 2}')
                    archive.writestr('META-INF/build-info.properties', f'build.time={index}\nbuild.version=x\n')
                    inner = BytesIO()
                    with ZipFile(inner, 'w') as app:
                        app.writestr(ZipInfo('META-INF/MANIFEST.MF', (2026, 11, index + 1, 0, 0, 0)), 'same')
                    archive.writestr('BOOT-INF/lib/app-0.0.1-SNAPSHOT.jar', inner.getvalue())
            self.assertEqual(manager.boot_content(jars[0]), manager.boot_content(jars[1]))
            self.assertNotEqual(manager.boot_content(jars[0]), manager.boot_content(jars[2]))

    def test_dev_retains_healthy_process_only_for_exact_verified_archive(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            previous = base / 'old'
            previous.mkdir()
            old_archive = previous / 'app.jar'
            new_archive = base / 'new.jar'
            for index, jar in enumerate((old_archive, new_archive)):
                with ZipFile(jar, 'w') as archive:
                    archive.writestr('BOOT-INF/classes/git.properties',
                                     f'awx.build.id=run-{index}\ngit.commit.id=a\n')
                    archive.writestr('BOOT-INF/classes/static/chat.js', 'same')
            old_hash = manager.digest(old_archive)
            new_hash = manager.digest(new_archive)
            self.assertNotEqual(old_hash, new_hash)
            self.assertEqual(manager.boot_content(old_archive), manager.boot_content(new_archive))

            old = {'pid': 1, 'release': str(previous), 'ready': True}
            new = {'pid': 2, 'checks': {'aggregateHealth': {'http': 200, 'status': 'UP'}}}
            destination = base / 'new'
            for source, expected in ((old_archive, old_hash), (new_archive, new_hash)):
                with self.subTest(source=source.name), patch.object(manager, 'BASE', base), \
                        patch.object(manager, 'checked_boot_jar', return_value=source), \
                        patch.object(manager, 'verify_release', return_value={
                            'kind': manager.BOOT_KIND, 'jarSha256': old_hash}), \
                        patch.object(manager, 'process'), patch.object(manager, 'same', return_value=True), \
                        patch.object(manager, 'stage_boot_jar', return_value=destination) as stage, \
                        patch.object(manager, 'candidate') as candidate, patch.object(manager, 'stop') as stop, \
                        patch.object(manager, 'start', return_value=new.copy()) as start, \
                        patch.object(manager, 'ready', return_value=new):
                    manager.save(base / 'dev.json', old)
                    result = manager.refresh_dev(str(source), expected, manager.now())

                    if expected == old_hash:
                        self.assertEqual(result['pid'], old['pid'])
                        stage.assert_not_called()
                        candidate.assert_not_called()
                        start.assert_not_called()
                        stop.assert_not_called()
                    else:
                        self.assertEqual(result['pid'], new['pid'])
                        stage.assert_called_once_with(source, expected)
                        candidate.assert_called_once_with(destination, local_refresh=True)
                        start.assert_called_once_with('dev', destination)
                        stop.assert_called_once_with(old)
                        self.assertEqual(manager.read(base / 'dev.json')['pid'], new['pid'])

    def test_candidate_failure_keeps_old_dev_process(self):
        with TemporaryDirectory() as temp, patch.object(manager, 'BASE', Path(temp)), \
                patch.object(manager, 'checked_boot_jar', return_value=Path(temp) / 'new.jar'), \
                patch.object(manager, 'stage_boot_jar', return_value=Path(temp) / 'new'), \
                patch.object(manager, 'process', return_value=object()), \
                patch.object(manager, 'same', return_value=True), \
                patch.object(manager, 'candidate', side_effect=RuntimeError('candidate-failed')), \
                patch.object(manager, 'stop') as stop:
            manager.save(Path(temp) / 'dev.json', {'pid': 1, 'release': None})
            with self.assertRaisesRegex(RuntimeError, 'candidate-failed'):
                manager.refresh_dev('new.jar', 'hash', manager.now())
            stop.assert_not_called()

    def test_cutover_failure_restores_owned_previous_release(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            previous = base / 'old'
            target = base / 'new'
            old = {'pid': 1, 'release': str(previous), 'ready': True}
            bad = {'pid': 2}
            restored = {'pid': 3}
            manager.save(base / 'dev.json', old)
            with patch.multiple(manager, BASE=base), \
                    patch.object(manager, 'checked_boot_jar', return_value=base / 'new.jar'), \
                    patch.object(manager, 'stage_boot_jar', return_value=target), \
                    patch.object(manager, 'verify_release', return_value={}), \
                    patch.object(manager, 'process', return_value=object()), \
                    patch.object(manager, 'same', side_effect=(True, False)), \
                    patch.object(manager, 'candidate'), \
                    patch.object(manager, 'start', side_effect=(bad, restored)) as start, \
                    patch.object(manager, 'ready', side_effect=(RuntimeError('runtime-start-timeout'), restored)), \
                    patch.object(manager, 'stop') as stop:
                with self.assertRaisesRegex(RuntimeError, 'runtime-start-timeout'):
                    manager.refresh_dev('new.jar', 'hash', manager.now())
                self.assertEqual([('dev', target), ('dev', previous)], [call.args for call in start.call_args_list])
                self.assertEqual([(old,), (bad,)], [call.args for call in stop.call_args_list])
                self.assertEqual(manager.read(base / 'last-dev-refresh.json')['pid'], 3)

    def test_ensure_dev_recovers_verified_boot_release_and_scopes_port_holds(self):
        with TemporaryDirectory() as temp, patch.multiple(manager, BASE=Path(temp)):
            base = Path(temp)
            release = base / 'releases' / 'boot-verified'
            release.mkdir(parents=True)
            verified_at = '2026-11-01T00:00:00+00:00'
            recorded = {'pid': 40852, 'created': 'created', 'exe': 'java', 'commandHash': 'hash',
                        'role': 'dev', 'port': 18190, 'release': str(release), 'ready': True,
                        'vibeVerifiedAt': verified_at, 'run': str(base / 'old-run')}
            manager.save(base / 'dev.json', recorded)
            up = {'http': 200, 'status': 'UP'}
            boot_manifest = {'kind': manager.BOOT_KIND, 'exe': 'java', 'vm': [],
                             'profiles': 'local,meta-display'}

            with patch.object(manager, 'verified_dev_selection', return_value=(recorded, release, verified_at)) as selection, \
                    patch.object(manager, 'verify_release', return_value=boot_manifest), \
                    patch.object(manager, 'listeners', return_value=[]), \
                    patch.object(manager.subprocess, 'run', side_effect=RuntimeError('capture-launch')):
                with self.assertRaisesRegex(RuntimeError, 'capture-launch'):
                    manager.start('dev')
                selection.assert_called_once_with()
                args_file = next((base / 'runs').glob('dev-*/java.args'))
                args = args_file.read_text(encoding='utf-8')
                self.assertIn('"-jar"', args)
                self.assertIn(str(release / 'app.jar').replace('\\', '/'), args)
                self.assertNotIn('"-cp"', args)

            recovered = {**recorded, 'pid': 9876, 'checks': {'aggregateHealth': up}}
            with patch.object(manager, 'verify_release', return_value={'kind': manager.BOOT_KIND}), \
                    patch.object(manager, 'process', return_value=None), \
                    patch.object(manager, 'same', return_value=False), \
                    patch.object(manager, 'listeners', return_value=[]), \
                    patch.object(manager, 'start', return_value=recovered.copy()) as start, \
                    patch.object(manager, 'ready', return_value=recovered.copy()), \
                    patch.object(manager, 'stop') as stop:
                result = manager.ensure_dev()
                self.assertTrue(result['recovered'])
                self.assertEqual(start.call_args.args, ('dev', release))
                stop.assert_not_called()
                self.assertEqual(manager.read(base / 'dev.json')['vibeVerifiedAt'], verified_at)

            manager.save(base / 'dev.json', recorded)
            healthy = {**recorded, 'checks': {'aggregateHealth': up}}
            with patch.object(manager, 'verify_release', return_value={'kind': manager.BOOT_KIND}), \
                    patch.object(manager, 'process', return_value={'pid': recorded['pid']}), \
                    patch.object(manager, 'same', return_value=True), \
                    patch.object(manager, 'listeners', side_effect=lambda port: [recorded['pid']]), \
                    patch.object(manager, 'ready', return_value=healthy), \
                    patch.object(manager, 'start') as start, \
                    patch.object(manager, 'stop') as stop:
                result = manager.ensure_dev()
                self.assertTrue(result['running'])
                self.assertEqual(result['pid'], recorded['pid'])
                start.assert_not_called()
                stop.assert_not_called()

            manager.save(base / 'dev.json', recorded)
            with patch.object(manager, 'verify_release', return_value={'kind': manager.BOOT_KIND}), \
                    patch.object(manager, 'process', return_value=None), \
                    patch.object(manager, 'same', return_value=False), \
                    patch.object(manager, 'listeners', side_effect=lambda port: [4444] if port == 18191 else []), \
                    patch.object(manager, 'start') as start, \
                    patch.object(manager, 'stop') as stop:
                with self.assertRaisesRegex(RuntimeError, 'dev-port-18191-foreign-owned'):
                    manager.ensure_dev()
                start.assert_not_called()
                stop.assert_not_called()


class RefreshHookTest(unittest.TestCase):
    SESSION = '11111111-1111-1111-1111-111111111111'
    TURN = '22222222-2222-2222-2222-222222222222'

    def test_malformed_hook_event_does_not_block_prompt_or_continue_turn(self):
        for action in ('begin', 'stop'):
            with self.subTest(action=action):
                result = run([sys.executable, '-B', str(ROOT / 'scripts/vibe_chat_refresh.py'), action],
                             input=b'{invalid', capture_output=True)
                self.assertEqual(result.returncode, 0)
                self.assertIn('JSONDecodeError', json.loads(result.stdout)['systemMessage'])

    def test_stop_ignores_unverified_wrong_turn_and_replay(self):
        with TemporaryDirectory() as temp, patch.object(wrapper, 'STATE', Path(temp)), \
                patch.object(wrapper.subprocess, 'Popen') as launch:
            event = {'cwd': str(ROOT), 'session_id': self.SESSION, 'turn_id': self.TURN,
                     'stop_hook_active': False}
            guidance = wrapper.begin(event)['hookSpecificOutput']['additionalContext']
            self.assertIn('build --on-stop', guidance)
            wrapper.stop(event)
            launch.assert_not_called()
            directory = Path(temp) / self.SESSION
            pending = directory / (self.TURN + '.new.pending.json')
            wrapper.save(pending, {'startedAt': '2026-11-24T12:00:00+00:00'})
            wrapper.save(directory / (self.TURN + '.old.pending.json'),
                         {'startedAt': '2026-11-24T11:00:00+00:00'})
            wrapper.stop(dict(event, turn_id=self.SESSION))
            wrapper.stop(dict(event, stop_hook_active=True))
            launch.assert_not_called()
            wrapper.stop(event)
            wrapper.stop(event)
            launch.assert_called_once()
            self.assertFalse(pending.exists())
            self.assertEqual(wrapper.read(directory / (self.TURN + '.claimed.json'))['startedAt'],
                             '2026-11-24T12:00:00+00:00')

    def test_refresh_build_owns_cache_and_reads_actual_output_root(self):
        with TemporaryDirectory() as temp, patch.object(wrapper, 'STATE', Path(temp) / 'state'), \
                patch.object(wrapper, 'ROOT', Path(temp)), patch.object(wrapper, 'apply') as apply:
            paths = set()
            def build_fixture(argv, **kwargs):
                host = next(s.split('=', 1)[1] for s in argv if s.startswith('-Pawx.buildHostId='))
                self.assertIn('--project-cache-dir', argv)
                cache = Path(argv[argv.index('--project-cache-dir') + 1])
                self.assertEqual(cache, wrapper.STATE / host / 'gradle-project-cache')
                self.assertNotIn(cache, paths)
                paths.add(cache)
                base = os.environ.get('AWX_BUILD_ROOT_DIR', '').strip()
                output = Path(temp) / 'build' / host
                if base:
                    self.assertIn('-Pawx.buildRootDir=' + str(Path(temp) / base), argv)
                    output = Path(temp) / base / host / 'root'
                else:
                    self.assertIn('-Pawx.buildRootDir=', argv)
                xml = output / 'test-results/test/TEST-example.xml'
                xml.parent.mkdir(parents=True)
                xml.write_text('<testsuite name="example" tests="1" failures="0" errors="0"/>')
                jar = output / 'libs/example.jar'
                jar.parent.mkdir()
                jar.write_bytes(b'fixture')
                return CompletedProcess(argv, 0)

            with patch.object(wrapper.subprocess, 'run', side_effect=build_fixture):
                for base in ('', 'custom builds', 'custom builds'):
                    with patch.dict(os.environ, AWX_BUILD_ROOT_DIR=base):
                        wrapper.build(['example'], False)
                        receipt = wrapper.read(apply.call_args.args[0])
                        self.assertEqual(receipt['tests'], 1)
                        self.assertTrue(Path(receipt['jar']).is_file())
            self.assertEqual(len(paths), 3)

    def test_unsafe_cmd_root_and_empty_selector_fail_before_gradle(self):
        with TemporaryDirectory() as temp, patch.object(wrapper, 'STATE', Path(temp)), \
                patch.object(wrapper.subprocess, 'run') as run:
            with self.assertRaisesRegex(RuntimeError, 'invalid-test-selector'):
                wrapper.build([], False)
            with patch.dict(os.environ, AWX_BUILD_ROOT_DIR='unsafe&root'):
                with self.assertRaisesRegex(RuntimeError, 'invalid-build-root'):
                    wrapper.build(['example'], False)
            run.assert_not_called()

    def test_failed_gradle_never_applies_or_queues(self):
        with TemporaryDirectory() as temp, patch.object(wrapper, 'STATE', Path(temp)), \
                patch.object(wrapper.subprocess, 'run', return_value=CompletedProcess([], 1)), \
                patch.object(wrapper, 'apply') as apply:
            with self.assertRaisesRegex(RuntimeError, 'focused-build-failed'):
                wrapper.build(wrapper.TESTS, False)
            self.assertFalse(list(Path(temp).rglob('*.pending.json')))
            apply.assert_not_called()

    def test_ordinary_stop_starts_one_detached_automatic_wake(self):
        with TemporaryDirectory() as temp, patch.object(wrapper, 'STATE', Path(temp)), \
                patch.object(wrapper.subprocess, 'Popen') as launch:
            event = {'cwd': str(ROOT), 'session_id': self.SESSION, 'turn_id': self.TURN,
                     'stop_hook_active': False}
            wrapper.save(Path(temp) / 'automatic/state.json', {'target': 'main'})
            wrapper.begin(event)
            wrapper.stop(dict(event, stop_hook_active=True))
            launch.assert_not_called()
            wrapper.stop(event)
            wrapper.stop(event)
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0][-3:], ['wake', self.SESSION, self.TURN])
            self.assertTrue(launch.call_args.kwargs['creationflags'] & DETACHED_PROCESS)

    def test_failed_latest_build_cannot_queue_an_older_main_release(self):
        with TemporaryDirectory() as temp, patch.object(wrapper, 'STATE', Path(temp)), \
                patch.object(wrapper, 'current_turn', return_value=(self.SESSION, self.TURN)), \
                patch.object(wrapper.subprocess, 'run', return_value=CompletedProcess([], 1)), \
                patch.object(wrapper.subprocess, 'Popen') as launch:
            event = {'cwd': str(ROOT), 'session_id': self.SESSION, 'turn_id': self.TURN,
                     'stop_hook_active': False}
            wrapper.begin(event)
            turn_dir = Path(temp) / self.SESSION
            older = turn_dir / (self.TURN + '.restart-verify-vibe-chat-000000000001.pending.json')
            wrapper.save(older, {'target': 'main', 'startedAt': '2026-11-24T12:00:00+00:00'})
            request = turn_dir / (self.TURN + '.request.json')
            old_request = {'buildId': 'restart-verify-vibe-chat-000000000001', 'target': 'main'}
            wrapper.save(request, old_request)
            with self.assertRaisesRegex(RuntimeError, 'invalid-test-selector'):
                wrapper.build(('invalid-selector!',), True, target='main')
            wrapper.stop(event)
            launch.assert_not_called()
            wrapper.save(request, old_request)
            with self.assertRaisesRegex(RuntimeError, 'focused-build-failed'):
                wrapper.build(wrapper.TESTS, True, target='main')
            wrapper.stop(event)
            launch.assert_not_called()

    def test_apply_prepares_main_without_promoting_through_the_stop_hook(self):
        with TemporaryDirectory() as temp, patch.object(wrapper, 'STATE', Path(temp)), \
                patch.object(wrapper.subprocess, 'run') as run_mock, \
                patch.object(wrapper, 'alert_terminal_failure') as alert:
            build_id = 'restart-verify-vibe-chat-000000000001'
            receipt = Path(temp) / build_id / 'build.json'
            now = datetime.now(timezone.utc).isoformat()
            build = {'buildId': build_id, 'jar': 'chat.jar', 'sha256': 'a' * 64, 'tests': 10,
                     'startedAt': now, 'verifiedAt': now}
            run_mock.return_value = CompletedProcess([], 0, stdout='{"pid":12}')
            wrapper.save(receipt, build)
            self.assertEqual(wrapper.apply(receipt)['target'], 'dev')
            self.assertIn('refresh-dev', run_mock.call_args.args[0])
            wrapper.save(receipt, {**build, 'target': 'main'})
            run_mock.return_value = CompletedProcess([], 0, stdout=json.dumps({
                'mode': 'prepare-only', 'verdict': 'PASS', 'rollout': None,
                'preparedCandidate': {'jarSha256': 'b' * 64},
            }))
            outcome = wrapper.apply(receipt)
            self.assertEqual(outcome['target'], 'main')
            self.assertEqual(outcome['mode'], 'prepare-only')
            self.assertIsNone(outcome['runtime']['rollout'])
            command = run_mock.call_args.args[0]
            self.assertTrue(command[2].endswith('chat_patch_verify_cycle.py'))
            self.assertIn('--target', command)
            self.assertIn('main', command)
            self.assertIn('--prepare-only', command)
            self.assertNotIn('promote', command)
            cache = Path(command[command.index('--project-cache-dir') + 1])
            self.assertEqual(cache.parent, receipt.parent)
            self.assertTrue(cache.name.startswith('prepare-cache-'))
            wrapper.save(receipt, {**build, 'target': 'main', 'tests': 0})
            run_mock.reset_mock()
            with self.assertRaisesRegex(RuntimeError, 'focused-tests-unverified'):
                wrapper.apply(receipt)
            run_mock.assert_not_called()
            wrapper.save(receipt, {**build, 'target': 'typo'})
            run_mock.reset_mock()
            with self.assertRaisesRegex(RuntimeError, 'invalid-refresh-target'):
                wrapper.apply(receipt)
            run_mock.assert_not_called()
            self.assertEqual([c.args[0] for c in alert.call_args_list],
                             ['focused-tests-unverified', 'invalid-refresh-target'])

    def test_main_stop_claim_must_match_latest_canonical_build(self):
        with TemporaryDirectory() as temp, patch.object(wrapper, 'STATE', Path(temp)), \
                patch.object(wrapper.subprocess, 'Popen') as launch, \
                patch.object(wrapper.subprocess, 'run') as run_mock:
            build_id = 'restart-verify-vibe-chat-000000000001'
            directory = Path(temp) / self.SESSION
            now = datetime.now(timezone.utc).isoformat()
            build = {'target': 'main', 'buildId': build_id, 'jar': 'chat.jar', 'sha256': 'a' * 64,
                     'tests': 10, 'startedAt': now, 'verifiedAt': now}
            canonical = Path(temp) / build_id / 'build.json'
            wrapper.save(canonical, build)
            request = directory / (self.TURN + '.request.json')
            wrapper.save(request, {'target': 'main', 'buildId': build_id})
            wrapper.save(Path(temp) / 'automatic/state.json', {'target': 'main'})
            wrapper.save(directory / (self.TURN + '.' + build_id + '.pending.json'), build)
            event = {'cwd': str(ROOT), 'session_id': self.SESSION, 'turn_id': self.TURN,
                     'stop_hook_active': False}
            wrapper.begin(event)
            wrapper.stop(event)
            wrapper.stop(event)
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0][-2], 'apply')
            claim = Path(launch.call_args.args[0][-1])
            wrapper.save(request, {'target': 'dev', 'buildId': 'restart-verify-vibe-chat-000000000002'})
            with self.assertRaisesRegex(RuntimeError, 'queued-main-build-superseded'):
                wrapper.apply(claim)
            wrapper.save(request, {'target': 'main', 'buildId': build_id})
            wrapper.save(claim, {**build, 'sha256': 'b' * 64})
            with self.assertRaisesRegex(RuntimeError, 'main-build-receipt-mismatch'):
                wrapper.apply(claim)
            run_mock.assert_not_called()
            wrapper.save(claim, build)
            run_mock.return_value = CompletedProcess([], 0, stdout='{"pid":12}')
            with self.assertRaisesRegex(RuntimeError, 'prepared-candidate-proof-missing'):
                wrapper.apply(claim)
            run_mock.return_value = CompletedProcess([], 0, stdout=json.dumps({
                'mode': 'prepare-only', 'verdict': 'PASS', 'rollout': None,
                'preparedCandidate': {'jarSha256': 'b' * 64},
            }))
            report = wrapper.apply(claim)
            self.assertEqual(report['target'], 'main')
            self.assertEqual(report['requestedBuildSha256'], build['sha256'])
            self.assertNotIn('sha256', report)
            self.assertTrue(run_mock.call_args.args[0][2].endswith('chat_patch_verify_cycle.py'))


class DetachedRefreshLaunchTest(unittest.TestCase):
    SESSION = '11111111-1111-1111-1111-111111111111'
    TURN = '22222222-2222-2222-2222-222222222222'

    def trace_rows(self, temp):
        path = Path(temp) / 'logs' / 'launch.ndjson'
        return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]

    def test_launch_detached_hides_console_logs_streams_and_writes_ndjson(self):
        with TemporaryDirectory() as temp, patch.object(wrapper, 'STATE', Path(temp)), \
                patch.object(wrapper.subprocess, 'Popen') as launch:
            launch.return_value.pid = 4242
            process = wrapper.launch_detached(
                'vibe_chat_refresh.py', 'apply', 'claimed.json',
                trace={'buildId': 'restart-verify-vibe-chat-abcdef123456', 'target': 'main'})
            self.assertIs(process, launch.return_value)
            kwargs = launch.call_args.kwargs
            flags = kwargs['creationflags']
            self.assertTrue(flags & DETACHED_PROCESS)
            self.assertTrue(flags & CREATE_NEW_PROCESS_GROUP)
            self.assertTrue(flags & CREATE_NO_WINDOW)
            self.assertEqual(kwargs['env']['PYTHONIOENCODING'], 'utf-8')
            logs = Path(temp) / 'logs'
            self.assertEqual(Path(kwargs['stdout'].name).parent, logs)
            self.assertTrue(kwargs['stdout'].name.endswith('.stdout.log'))
            self.assertEqual(Path(kwargs['stderr'].name).parent, logs)
            self.assertTrue(kwargs['stderr'].name.endswith('.stderr.log'))
            rows = self.trace_rows(temp)
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row['traceId'], kwargs['env']['AWX_REFRESH_TRACE_ID'])
            self.assertEqual(row['buildId'], 'restart-verify-vibe-chat-abcdef123456')
            self.assertEqual(row['target'], 'main')
            self.assertIsNone(row['exitCode'])
            self.assertIsNone(row['errorMessage'])
            self.assertIsInstance(row['durationMs'], int)
            self.assertTrue(row['spawned'])
            self.assertEqual(row['pid'], 4242)

    def test_launch_detached_spawn_failure_is_traced_and_raised(self):
        with TemporaryDirectory() as temp, patch.object(wrapper, 'STATE', Path(temp)), \
                patch.object(wrapper.subprocess, 'Popen', side_effect=OSError('spawn-denied')):
            with self.assertRaises(OSError):
                wrapper.launch_detached('vibe_chat_refresh.py', 'apply', 'x')
            rows = self.trace_rows(temp)
            self.assertEqual(len(rows), 1)
            self.assertIn('OSError', rows[0]['errorMessage'])
            self.assertIn('spawn-denied', rows[0]['errorMessage'])
            self.assertFalse(rows[0]['spawned'])
            self.assertIsNone(rows[0]['exitCode'])
            self.assertIsInstance(rows[0]['durationMs'], int)

    def test_terminal_alert_is_nonblocking_and_suppressible(self):
        fake = SimpleNamespace(spawn_signal_window=Mock())
        with patch.object(wrapper, '_owp', fake), \
                patch.dict(os.environ, {'AWX_SUPPRESS_UI_ALERTS': '1'}):
            wrapper.alert_terminal_failure('refresh-failed')
            fake.spawn_signal_window.assert_not_called()
        fake.spawn_signal_window.reset_mock()
        with patch.object(wrapper, '_owp', fake), \
                patch.dict(os.environ, {'AWX_SUPPRESS_UI_ALERTS': '0'}):
            wrapper.alert_terminal_failure('refresh-failed', target='dev', build_id='b1')
            fake.spawn_signal_window.assert_called_once()
        with patch.object(wrapper, '_owp', None), \
                patch.dict(os.environ, {'AWX_SUPPRESS_UI_ALERTS': '0'}):
            wrapper.alert_terminal_failure('refresh-failed')

    def test_apply_failure_alerts_and_traces_success_does_not_alert(self):
        with TemporaryDirectory() as temp, patch.object(wrapper, 'STATE', Path(temp)), \
                patch.object(wrapper.subprocess, 'run') as run_mock, \
                patch.object(wrapper, 'alert_terminal_failure') as alert:
            build_id = 'restart-verify-vibe-chat-000000000001'
            receipt = Path(temp) / build_id / 'build.json'
            now = datetime.now(timezone.utc).isoformat()
            build = {'buildId': build_id, 'jar': 'chat.jar', 'sha256': 'a' * 64,
                     'tests': 10, 'startedAt': now, 'verifiedAt': now}
            wrapper.save(receipt, build)
            run_mock.return_value = CompletedProcess([], 3, stdout='{"reason":"refresh-denied"}')
            with self.assertRaisesRegex(RuntimeError, 'refresh-denied'):
                wrapper.apply(receipt)
            alert.assert_called_once()
            alert.reset_mock()
            run_mock.return_value = CompletedProcess([], 0, stdout='{"pid":12}')
            self.assertEqual(wrapper.apply(receipt)['status'], 'PASS')
            alert.assert_not_called()
            rows = self.trace_rows(temp)
            self.assertEqual([row['phase'] for row in rows], ['apply', 'apply'])
            self.assertEqual(rows[0]['exitCode'], 3)
            self.assertEqual(rows[0]['errorMessage'], 'refresh-denied')
            self.assertEqual(rows[0]['buildId'], build_id)
            self.assertEqual(rows[1]['exitCode'], 0)
            self.assertIsNone(rows[1]['errorMessage'])

    def test_refresh_launch_failure_writes_fail_result_and_alerts(self):
        with TemporaryDirectory() as temp, patch.object(wrapper, 'STATE', Path(temp)), \
                patch.object(wrapper.subprocess, 'Popen', side_effect=OSError('spawn-denied')), \
                patch.object(wrapper, 'alert_terminal_failure') as alert:
            event = {'cwd': str(ROOT), 'session_id': self.SESSION, 'turn_id': self.TURN,
                     'stop_hook_active': False}
            wrapper.begin(event)
            directory = Path(temp) / self.SESSION
            build_id = 'restart-verify-vibe-chat-000000000001'
            wrapper.save(directory / (self.TURN + '.request.json'),
                         {'buildId': build_id, 'target': 'dev'})
            wrapper.save(directory / (self.TURN + '.' + build_id + '.pending.json'),
                         {'target': 'dev', 'buildId': build_id, 'startedAt': 'x'})
            with self.assertRaises(OSError):
                wrapper.stop(event)
            self.assertEqual(wrapper.read(directory / (self.TURN + '.claimed.result.json')),
                             {'status': 'FAIL', 'reason': 'refresh-launch-failed'})
            alert.assert_called_once()

    def test_child_cwd_and_relevant_prompt_gating(self):
        with TemporaryDirectory() as temp, patch.object(wrapper, 'STATE', Path(temp)):
            child_ev = {'cwd': str(ROOT / 'scripts'), 'session_id': self.SESSION,
                        'turn_id': self.TURN, 'prompt': 'hello'}
            first = wrapper.begin(child_ev)
            self.assertIn('hookSpecificOutput', first)
            self.assertIsNone(wrapper.event_ids({'cwd': str(ROOT.parent), 'session_id': self.SESSION, 'turn_id': self.TURN}))
            second = wrapper.begin({'cwd': str(ROOT / 'scripts'), 'session_id': self.SESSION,
                                    'turn_id': self.TURN, 'prompt': 'unrelated question'})
            self.assertEqual(second, {})
            rel = wrapper.begin({'cwd': str(ROOT / 'scripts'), 'session_id': self.SESSION,
                                 'turn_id': self.TURN, 'prompt': 'please deploy /chat patch'})
            self.assertIn('hookSpecificOutput', rel)


if __name__ == '__main__':
    unittest.main()
