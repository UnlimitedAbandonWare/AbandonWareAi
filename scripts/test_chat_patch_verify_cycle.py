#!/usr/bin/env python3
"""Unit tests for chat_patch_verify_cycle.py.

All subprocess and HTTP surfaces are faked; nothing here touches a live
service port (18180/18181/18182/18190/18191/18192/19950), a real Gradle
build, or the network. Temporary roots stand in for the repo.
"""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
HEAD = 'a' * 40


def load_module():
    spec = importlib.util.spec_from_file_location(
        'chat_patch_verify_cycle', ROOT / 'scripts/chat_patch_verify_cycle.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cycle = load_module()


class FakeRunner:
    """Records argv and replies through a per-test handler."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def __call__(self, argv, timeout, cwd=None):
        argv = [str(a) for a in argv]
        self.calls.append(argv)
        return self.handler(argv)

    def find(self, *needles):
        return [a for a in self.calls
                if all(any(n in part for part in a) for n in needles)]


def result(exit_code=0, stdout='', stderr=''):
    return {'exit': exit_code, 'stdout': stdout, 'stderr': stderr}


def ok(doc):
    return result(0, json.dumps(doc))


def write_jar(path, commit='unknown'):
    path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(path, 'w') as archive:
        archive.writestr('BOOT-INF/classes/git.properties',
                         f'awx.build.id=fixture\ngit.commit.id={commit}\n')
    return cycle.sha256_file(path)


def write_test_xml(directory, tests=2, skipped=0, failures=0, errors=0, selectors=None):
    directory.mkdir(parents=True, exist_ok=True)
    for idx, name in enumerate(cycle.GATE_TESTS if selectors is None else selectors):
        cases = ''.join(
            f'<testcase name="case{case_index}()" classname="{name}">'
            f'{"<skipped/>" if case_index < skipped else ""}</testcase>'
            for case_index in range(tests)
        )
        suite = (f'<testsuite name="{name}" tests="{tests}" skipped="{skipped}" '
                 f'failures="{failures}" errors="{errors}">{cases}</testsuite>')
        (directory / f'TEST-{idx}.xml').write_text(suite, encoding='utf-8')


def make_root(tmp):
    root = Path(tmp)
    for name in cycle.HELPERS:
        (root / 'scripts' / name).parent.mkdir(parents=True, exist_ok=True)
        (root / 'scripts' / name).write_text('', encoding='utf-8')
    (root / 'gradlew.bat').write_text('', encoding='utf-8')
    (root / 'build.gradle.kts').write_text('fixture', encoding='utf-8')
    (root / 'run/g2-runtime').mkdir(parents=True, exist_ok=True)
    (root / 'run/g2-runtime/manage.py').write_text('', encoding='utf-8')
    return root


def make_cfg(tmp, target='dev', verify_only=False, extra=()):
    root = make_root(tmp)
    argv = ['--target', target, '--root', str(root)] + list(extra)
    if verify_only:
        argv += ['--verify-only']
    cfg = cycle.build_config(cycle.build_parser().parse_args(argv))
    cfg['cycle_id'] = 'cycle-test-000001'
    cfg['cycle_dir'] = cfg['state_dir'] / 'cycles' / cfg['cycle_id']
    return cfg


def base_handler(tmp, overrides=None, *, test_selectors=None, jar_commit='unknown'):
    overrides = overrides or {}
    lease = []

    def handler(argv):
        joined = ' '.join(argv)
        for needle, fn in overrides.items():
            if needle in joined:
                return fn(argv)
        if 'head-rev' in argv:
            return ok({'ok': True, 'commit': HEAD})
        if 'gradlew.bat' in joined:
            bid = next(a.split('=', 1)[1] for a in argv
                       if a.startswith('-Pawx.buildHostId='))
            out = Path(tmp) / 'build' / bid
            write_test_xml(out / 'test-results' / 'test', selectors=test_selectors)
            write_jar(out / 'libs' / 'app-1.jar', commit=jar_commit)
            return result(0, 'BUILD SUCCESSFUL')
        if 'check-role' in argv:
            return ok({'status': 'ok', 'allowed': True})
        if 'acquire-port-auth' in argv:
            return ok({'status': 'acquired'})
        if 'release-port-auth' in argv:
            return ok({'status': 'released', 'wasHeld': True})
        if 'enqueue-verify' in argv:
            return ok({'status': 'enqueued', 'ticket': {'id': 'vq-1'}})
        if 'status' in argv and '--compact' in argv:
            return ok({'claims': [], 'verifyQueue': [],
                       'portAuth': {'worker': 'cycle-test-000001'},
                       'counts': {'claims': 0, 'verifyPending': 0}})
        if any(a.endswith('source_edit_session.ps1') for a in argv):
            if 'begin' in argv:
                lease.append({'leaseId': 'deploy-lease', 'status': 'active', 'targetPaths': ['main']})
                return ok({'acquired': True, 'leaseId': 'deploy-lease', 'fingerprint': 'receipt'})
            if 'end' in argv:
                lease.clear()
                return ok({})
            return ok({'sourceLeases': lease})
        if 'safe_service_port_ctl.py' in joined:
            return ok({'verdict': 'owned', 'listeners': [111], 'owned': True})
        if 'main-preflight' in argv:
            return ok({'verdict': 'owned', 'owners': {'18180': [111], '18181': [111], '18182': []}})
        if 'ensure' in argv:
            return ok({'recovered': True, 'pid': 111})
        if 'candidate' in argv:
            return ok({'candidatePassed': True, 'pid': 222})
        if 'promote' in argv:
            return ok({'promoted': True, 'release': 'boot-x', 'pid': 333,
                       'browserVerify': {'verdict': 'PASS', 'jarSha256': argv[argv.index('--sha256') + 1],
                                         'buildId': 'fixture'}})
        if 'refresh-dev' in argv:
            return ok({'devStarted': True, 'release': 'boot-x', 'pid': 333})
        if 'manage.py' in joined and 'status' in argv:
            return ok({'main': {'pid': 333, 'alive': True, 'ready': True},
                       'dev': {'pid': 333, 'alive': True, 'ready': True}})
        if argv[0] == 'node' or 'chat_public_browser_verify' in joined:
            out = Path(argv[argv.index('--out') + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            report = {'navigation': {'httpStatus': 200}}
            if '--expected-build-id' in argv:
                expected = argv[argv.index('--expected-build-id') + 1]
                report['heartbeat'] = {'match': True, 'runtimeRelease': {'buildId': expected}}
            out.write_text(json.dumps(report), encoding='utf-8')
            return ok({'verdict': 'PASS', 'exitCode': 0,
                       'out': str(out)})
        raise AssertionError('unexpected subprocess: ' + joined)

    return handler


def http_up(url, timeout):
    if url.endswith('/health'):
        return 200, '{"status":"UP"}'
    if url.endswith('/info'):
        return 200, '{"build":{"buildId":"boot-x"}}'
    return None, ''


class CycleCliTest(unittest.TestCase):
    def test_external_build_rejects_unverifiable_layout_before_gradle(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / 'desktop'
            with patch.object(cycle, 'DESKTOP_BUILD_BASE', base):
                for name, extra in [('foreign', ('--build-root', str(base.parent / 'foreign-output'))),
                                    ('state', ('--build-root', str(base), '--state-dir', str(base / 'other')))]:
                    root = Path(tmp) / name
                    cfg = make_cfg(root, 'main', extra=('--prepare-only', *extra))
                    runner = FakeRunner(base_handler(root))
                    receipt = cycle.run_cycle(cfg, runner, http_up, env={})
                    self.assertEqual(receipt['classification'], 'unsupported-external-build-layout')
                    self.assertFalse(runner.find('gradlew.bat'))

    def test_external_build_reads_only_the_pinned_root_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / 'external builds'
            with patch.dict(cycle.os.environ, AWX_BUILD_ROOT_DIR=str(base)):
                cfg = make_cfg(tmp, 'main', extra=('--prepare-only',))

            def build(argv):
                prop, = [a for a in argv if a.startswith('-Pawx.buildRootDir=')]
                folder = Path(prop.split('=', 1)[1]) / cfg['cycle_id']
                self.assertTrue(folder.is_relative_to(base))
                self.assertTrue(Path(argv[argv.index('--project-cache-dir') + 1]).is_relative_to(base))
                write_test_xml(folder / 'root/test-results/test')
                write_jar(folder / 'root/libs/app.jar')
                write_jar(folder / 'app/libs/other.jar', commit=HEAD)
                return result()

            runner = FakeRunner(base_handler(tmp, {'gradlew.bat': build}))
            receipt = cycle.run_cycle(cfg, runner, http_up, env={})
            self.assertEqual(receipt['classification'], 'candidate-commit-unproven')
            self.assertFalse(runner.find('manage.py', 'promote'))

    def test_external_build_separates_worktrees_and_rejects_shell_expansion(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / 'outputs'
            with patch.dict(cycle.os.environ, AWX_BUILD_ROOT_DIR=str(base)):
                configs = [make_cfg(Path(tmp) / name) for name in ('one', 'two')]
                self.assertNotEqual(configs[0]['build_root'], configs[1]['build_root'])
                self.assertNotEqual(configs[0]['project_cache_dir'], configs[1]['project_cache_dir'])
            with patch.dict(cycle.os.environ, AWX_BUILD_ROOT_DIR=str(base / '%TEMP%')):
                with self.assertRaises(ValueError):
                    make_cfg(tmp)

    def test_prepare_rejects_archive_without_checkout_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, 'main', extra=('--prepare-only',))
            runner = FakeRunner(base_handler(tmp))
            receipt = cycle.run_cycle(cfg, runner, http_up, env={})
            self.assertEqual(receipt['classification'], 'candidate-commit-unproven')
            self.assertFalse(runner.find('manage.py', 'candidate'))
            self.assertFalse(runner.find('manage.py', 'promote'))

    def test_prepared_promotion_rejects_unhandled_public_auth_flags(self):
        options = ('--target', 'main', '--promote-prepared', 'cycle-test',
                   '--expected-jar-sha256', 'a' * 64, '--expected-incumbent-sha256', 'b' * 64,
                   '--expected-manifest-sha256', 'c' * 64, '--require-operator-auth')
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
            cycle.validated_args(cycle.build_parser(), options)
        self.assertEqual(result.exception.code, 2)

    def test_prepare_then_promote_exact_candidate_without_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, 'main', extra=('--prepare-only',))
            root = Path(tmp)
            incumbent = 'b' * 64

            def candidate(argv):
                jar = Path(argv[argv.index('--boot-jar') + 1])
                sha = cycle.sha256_file(jar)
                staged = root / 'run/g2-runtime/releases' / f'boot-{sha[:20]}'
                staged.mkdir(parents=True)
                (staged / 'app.jar').write_bytes(jar.read_bytes())
                cycle.save_json(staged / 'manifest.json', {'kind': 'verified-boot-jar', 'jarSha256': sha})
                report = cfg['browser_dir'] / 'candidate-fixture.json'
                cycle.save_json(report, {'verdict': 'PASS', 'url': 'http://127.0.0.1:19950/chat',
                    'freshness': {'fresh': True}, 'heartbeat': {'match': True,
                    'runtimeRelease': {'buildId': 'fixture'}}})
                self.assertIn('--browser-verify', argv)
                return ok({'candidatePassed': True, 'pid': 222, 'browserVerify': {
                    'verdict': 'PASS', 'report': str(report), 'jarSha256': sha, 'buildId': 'fixture'}})

            runner = FakeRunner(base_handler(tmp, {' candidate ': candidate,
                'attest-main': lambda _: ok({'jarSha256': incumbent})}, jar_commit=HEAD))
            output = io.StringIO()
            with patch.object(cycle, 'build_config', return_value=cfg), contextlib.redirect_stdout(output):
                code = cycle.main(['--target', 'main', '--prepare-only'], runner, http_up, env={})
            self.assertEqual(code, 0)
            summary = json.loads(output.getvalue())
            prepared = cycle.read_json(Path(summary['receipt']))
            self.assertEqual((prepared['mode'], prepared['verdict']), ('prepare-only', 'PASS'))
            self.assertEqual(summary['mode'], prepared['mode'])
            self.assertFalse(runner.find('manage.py', 'promote'))
            self.assertFalse(runner.find('resolve-verify'))
            self.assertIsNone(prepared['rollout'])
            self.assertIsNone(summary['rollout'])
            proof = prepared['preparedCandidate']
            self.assertEqual(summary['preparedCandidate'], proof)
            args = ('--promote-prepared', prepared['cycleId'], '--expected-jar-sha256', proof['jarSha256'],
                    '--expected-incumbent-sha256', incumbent, '--expected-manifest-sha256', proof['manifestSha256'])
            promotion = make_cfg(tmp, 'main', extra=args)
            promotion['cycle_dir'] = cfg['cycle_dir'].with_name('promotion-test')
            promoter = FakeRunner(base_handler(tmp))
            released = cycle.run_cycle(promotion, promoter, http_up, env={})
            self.assertEqual(released['verdict'], 'PASS')
            self.assertFalse(promoter.find('gradlew.bat'))
            self.assertTrue(promoter.find('manage.py', 'promote', '--require-exact-jar', proof['jarSha256']))

            (cfg['browser_dir'] / 'candidate-fixture.json').write_text('{}', encoding='utf-8')
            tampered = FakeRunner(base_handler(tmp))
            rejected = cycle.run_cycle(promotion, tampered, http_up, env={})
            self.assertEqual(rejected['classification'], 'prepared-candidate-evidence-invalid')
            self.assertFalse(tampered.find('manage.py', 'promote'))

    def test_dry_run_audited_worker_is_blocked_before_queueing(self):
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = cycle.main(['--target', 'main', '--dry-run', '--role', 'worker', '--root', tmp,
                                   '--audited-candidate', 'fixture-task', '--expected-jar-sha256', 'a' * 64], env={})
            self.assertEqual(code, 0)
            steps = {step['name']: step for step in json.loads(buf.getvalue())['steps']}
            self.assertEqual(steps['preflight']['reason'], 'audited-candidate-requires-coordinator')
            for name in ('authority', 'rollout', 'health', 'browser'):
                self.assertFalse(steps[name]['run'], name)
            self.assertIsNone(steps['authority']['action'])

    def test_dry_run_worker_routes_through_coordinator_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            for role_args, environment in ((['--role', 'worker'], {}),
                                           (['--role', 'coordinator'], {'DEVIN_RUN_ID': 'fixture'})):
                with self.subTest(role_args=role_args):
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        code = cycle.main(['--target', 'main', '--dry-run', '--root', tmp, *role_args],
                                          env=environment)
                    self.assertEqual(code, 0)
                    doc = json.loads(buf.getvalue())
                    self.assertEqual(doc['role'], 'worker')
                    steps = {step['name']: step for step in doc['steps']}
                    self.assertEqual(steps['authority']['action'], 'enqueue-verify')
                    self.assertTrue(steps['authority']['run'])
                    for name in ('writer-check', 'port-inspect', 'build', 'candidate', 'rollout', 'health', 'browser'):
                        self.assertFalse(steps[name]['run'], name)
                    self.assertFalse((Path(tmp) / 'var').exists())

    def test_dry_run_prints_valid_plan_without_side_effects(self):
        with tempfile.TemporaryDirectory() as tmp:
            def forbidden(*a):
                raise AssertionError('dry-run must not spawn subprocesses')
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = cycle.main(['--target', 'main', '--dry-run',
                                   '--root', tmp], runner=forbidden,
                                  env={})
            self.assertEqual(code, 0)
            doc = json.loads(buf.getvalue())
            self.assertTrue(doc['dryRun'])
            names = [s['name'] for s in doc['steps']]
            self.assertEqual(names, ['preflight', 'authority', 'writer-check',
                                     'port-inspect', 'build', 'candidate',
                                     'rollout', 'health', 'browser', 'receipt'])
            build = next(step for step in doc['steps'] if step['name'] == 'build')
            self.assertIn(':bootJar', build['command'])
            self.assertFalse((Path(tmp) / 'var').exists())

    def test_dry_run_reflects_live_selector_preflight(self):
        for selector, rejection in (
            ('*ChatWorkflowIdentityReleaseTest', 'invalid-test-selector'),
            ('com.example.lms.service.ChatWorkflowIdentityReleaseTest', None),
        ):
            with self.subTest(selector=selector), tempfile.TemporaryDirectory() as tmp:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    code = cycle.main(['--target', 'main', '--role', 'coordinator',
                                       '--dry-run', '--root', tmp, '--test', selector], env={})
                self.assertEqual(code, 0)
                steps = {step['name']: step for step in json.loads(buf.getvalue())['steps']}
                self.assertEqual(steps['preflight'].get('reason'), rejection)
                for name in ('authority', 'build', 'rollout', 'health', 'browser'):
                    self.assertEqual(steps[name]['run'], rejection is None, name)
                self.assertFalse((Path(tmp) / 'var').exists())

    def test_verify_only_health_and_browser_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, verify_only=True)
            runner = FakeRunner(base_handler(tmp))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={})
            self.assertEqual(receipt['verdict'], 'PASS')
            statuses = {s['name']: s['status'] for s in receipt['steps']}
            self.assertEqual(statuses['build'], 'SKIPPED')
            self.assertEqual(statuses['health'], 'PASS')
            self.assertEqual(statuses['browser'], 'PASS')
            self.assertFalse(runner.find('gradlew.bat'))
            self.assertFalse(runner.find('promote'))
            self.assertTrue((cfg['cycle_dir'] / 'receipt.json').is_file())

    def test_full_cycle_main_acquires_and_releases_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main')
            runner = FakeRunner(base_handler(tmp))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up,
                                      env={'AWX_EXEC_ROLE': 'coordinator'})
            self.assertEqual(receipt['verdict'], 'PASS',
                             receipt['steps'])
            self.assertTrue(runner.find('acquire-port-auth'))
            self.assertTrue(runner.find('release-port-auth'))
            promote = runner.find('manage.py', 'promote')
            self.assertTrue(promote)
            self.assertIn('--build-started-at', promote[0])
            self.assertTrue(runner.find('candidate'))

    def test_interrupted_cycle_persists_failed_receipt_with_expected_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main')
            cfg['expected_packaged_sha'] = 'a' * 64
            with unittest.mock.patch.object(cycle, 'step_authority', side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    cycle.run_cycle(cfg, env={})
            receipt = cycle.read_json(cfg['cycle_dir'] / 'receipt.json')
            self.assertEqual(receipt['verdict'], 'FAIL')
            self.assertEqual(receipt['classification'], 'cycle-interrupted')
            self.assertEqual(receipt['expectedPackagedSha'], 'a' * 64)

    def test_worker_role_enqueues_instead_of_rolling_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main')
            runner = FakeRunner(base_handler(tmp))
            env = {'DEVIN_RUN_ID': 'run-1'}
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env=env)
            self.assertEqual(receipt['verdict'], 'PARTIAL')
            self.assertEqual(receipt['classification'], 'delegated')
            self.assertEqual(receipt['delegatedTicket'], 'vq-1')
            self.assertTrue(runner.find('enqueue-verify'))
            self.assertFalse(runner.find('acquire-port-auth'))
            self.assertFalse(runner.find('promote'))
            statuses = {s['name']: s['status'] for s in receipt['steps']}
            self.assertEqual(statuses['rollout'], 'SKIPPED')

    def test_active_writer_blocks_before_build_and_releases(self):
        with tempfile.TemporaryDirectory() as tmp:
            def blocked(argv):
                if 'status' in argv and '--compact' in argv:
                    return ok({'claims': [{'worker': 'w-other',
                                           'paths': ['main/java']}],
                               'portAuth': {'worker': 'cycle-test-000001'},
                               'counts': {'claims': 1}})
                return base_handler(tmp)(argv)
            cfg = make_cfg(tmp, target='main')
            runner = FakeRunner(blocked)
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up,
                                      env={'AWX_EXEC_ROLE': 'coordinator'})
            self.assertEqual(receipt['verdict'], 'FAIL')
            self.assertEqual(receipt['classification'], 'active-writer')
            self.assertFalse(runner.find('gradlew.bat'))
            self.assertFalse(runner.find('promote'))
            self.assertTrue(runner.find('release-port-auth'))

    def test_full_cycle_writer_fence_matches_consumed_paths(self):
        for path in ('main', 'src/test/resources/fixture.yml', 'scripts/vibe_chat_refresh.py',
                     'run/g2-runtime/manage.py', 'gradle', '../outside'):
            with self.subTest(path=path):
                self.assertTrue(cycle.conflicting_writer({}, {'paths': [path]}))
        self.assertFalse(cycle.conflicting_writer({}, {'paths': ['docs/agents-rules/operator.md']}))
        self.assertTrue(cycle.conflicting_writer({}, {'paths': []}))

    def test_source_writer_receipt_counts_blockers_without_exposing_owner_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main')
            leases = [
                {'status': 'active', 'targetPaths': ['main/java'], 'ownerId': 'private-fixture'},
                {'status': 'expired', 'targetPaths': ['main/resources']},
                {'status': 'corrupt', 'targetPaths': []},
                {'status': 'active', 'targetPaths': ['docs/README.md']},
            ]
            runner = FakeRunner(base_handler(tmp, {'-Action status': lambda _: ok({'sourceLeases': leases})}))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={'AWX_EXEC_ROLE': 'coordinator'})
            failure = next(step for step in receipt['steps'] if step['name'] == 'writer-check')
            self.assertEqual(failure['reason'], 'active-writer')
            self.assertEqual(failure['evidence'], {'layer': 'source-edit-lease', 'blockingCount': 3,
                                                   'activeCount': 1, 'expiredCount': 1})
            self.assertFalse(runner.find('gradlew.bat'))
            self.assertTrue(runner.find('release-port-auth'))

    def test_cooperative_writer_receipt_distinguishes_unknown_owners(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main')
            (Path(tmp) / 'scripts/coop_verify.py').write_text('# fixture', encoding='utf-8')
            writers = {'active': ['writing', 'unrelated'], 'blockedUnknownOwner': ['unproven'], 'all': {
                'writing': {'changedPaths': ['build.gradle.kts']},
                'unrelated': {'changedPaths': ['docs/README.md']},
                'unproven': {'changedPaths': ['main/java']},
            }}
            runner = FakeRunner(base_handler(tmp, {'coop_verify.py': lambda _: ok({'writers': writers})}))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={'AWX_EXEC_ROLE': 'coordinator'})
            failure = next(step for step in receipt['steps'] if step['name'] == 'writer-check')
            self.assertEqual(failure['reason'], 'active-writer')
            self.assertEqual(failure['evidence'], {'layer': 'cooperative-writer', 'blockingCount': 2,
                                                   'unknownOwnerCount': 1})
            self.assertFalse(runner.find('promote'))

    def test_gradle_failure_is_build_failed_and_never_promotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            def broken(argv):
                if 'gradlew.bat' in ' '.join(argv):
                    return result(1, 'FAILURE: Build failed')
                return base_handler(tmp)(argv)
            cfg = make_cfg(tmp, target='main')
            runner = FakeRunner(broken)
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up,
                                      env={'AWX_EXEC_ROLE': 'coordinator'})
            self.assertEqual(receipt['verdict'], 'FAIL')
            self.assertEqual(receipt['classification'], 'build-failed')
            self.assertFalse(runner.find('promote'))
            self.assertTrue(runner.find('release-port-auth'))

    def test_foreign_listener_is_foreign_pid_and_never_promotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            def foreign(argv):
                if 'main-preflight' in argv:
                    return ok({'verdict': 'foreign', 'owners': {'18180': [999]}})
                return base_handler(tmp)(argv)
            cfg = make_cfg(tmp, target='main')
            runner = FakeRunner(foreign)
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up,
                                      env={'AWX_EXEC_ROLE': 'coordinator'})
            self.assertEqual(receipt['verdict'], 'FAIL')
            self.assertEqual(receipt['classification'], 'foreign-pid')
            self.assertFalse(runner.find('gradlew.bat'))
            self.assertFalse(runner.find('candidate'))
            self.assertFalse(runner.find('promote'))

    def test_free_main_recovers_committed_release_after_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            handler = base_handler(tmp)
            runner = FakeRunner(lambda argv: ok({'verdict': 'free'}) if 'main-preflight' in argv else handler(argv))
            receipt = cycle.run_cycle(make_cfg(tmp, target='main'), runner=runner, http=http_up,
                                      env={'AWX_EXEC_ROLE': 'coordinator'})
            self.assertEqual(receipt['verdict'], 'PASS')
            commands = [next(i for i, argv in enumerate(runner.calls) if step in argv)
                        for step in ('candidate', 'ensure', 'promote')]
            self.assertEqual(commands, sorted(commands))

    def test_main_smoke_runs_inside_the_promotion(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = FakeRunner(base_handler(tmp))
            cfg = make_cfg(tmp, target='main', extra=('--with-chat-smoke',))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up,
                                      env={'AWX_EXEC_ROLE': 'coordinator'})
            self.assertEqual(receipt['verdict'], 'PASS')
            self.assertTrue(runner.find('manage.py', 'promote', '--with-chat-smoke'))
            self.assertFalse(runner.find('node'))

    def test_three_answer_live_trace_runs_inside_the_promotion(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = FakeRunner(base_handler(tmp))
            model = 'chatgpt-oauth:test-model'
            cfg = make_cfg(tmp, target='main', extra=('--trace-live-model', model))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up,
                                      env={'AWX_EXEC_ROLE': 'coordinator'})
            self.assertEqual(receipt['verdict'], 'PASS')
            self.assertTrue(runner.find('manage.py', 'promote', '--trace-live-model', model))
            self.assertFalse(runner.find('node'))

    def test_audited_handoff_pins_archive_without_assembling_other_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task = 'trace-handoff'
            source = root/'main/resources/trace.js'
            source.parent.mkdir(parents=True)
            source.write_text('fixed trace', encoding='utf-8')
            jar = root/'fixture.jar'
            sha = write_jar(jar)
            release = root/'run/g2-runtime/releases'/('boot-'+sha[:20])
            release.mkdir(parents=True)
            jar.replace(release/'app.jar')
            cycle.save_json(release/'manifest.json', {'kind': 'verified-boot-jar', 'jarSha256': sha})
            browser = 'var/chat-browser-verify/candidate-proof.json'
            cycle.save_json(root/browser, {'verdict': 'PASS', 'url': 'http://127.0.0.1:19950/chat',
                                            'heartbeat': {'match': True, 'runtimeRelease': {'buildId': 'fixture'}},
                                            'freshness': {'fresh': True}})
            handoff = root/'data/agent-handoff/codex-autonomy'/task
            start = '2026-11-26T00:00:00+00:00'
            cycle.save_json(handoff/'journal.json', {'taskId': task, 'status': 'closed',
                                                    'startedAtUtc': start, 'endedAtUtc': start})
            cycle.save_json(handoff/'source-hashes.json', [{'path': 'main/resources/trace.js',
                                                          'postSha256': cycle.sha256_file(source)}])
            cycle.save_json(handoff/'verification.json', {'task': task, 'sourceHashList': 'source-hashes.json',
                            'release': {'jarSha256': sha, 'buildId': 'fixture', 'candidateReceipt': browser},
                            'checks': {'java': {'total': 3, 'passed': 3}, 'candidateBrowser': 'PASS'}})
            cfg = make_cfg(tmp, target='main', extra=('--audited-candidate', task, '--expected-jar-sha256', sha))
            claim_paths = ['scripts/unrelated-maintenance.py']
            status = lambda _: ok({'claims': [{'worker': 'another-worker', 'paths': claim_paths}],
                                    'verifyQueue': [{'id': 'unrelated-ticket', 'state': 'pending'}],
                                    'portAuth': {'worker': 'cycle-test-000001'}})
            runner = FakeRunner(base_handler(tmp, {'status --compact': status}))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={'AWX_EXEC_ROLE': 'coordinator'})
            self.assertEqual(receipt['verdict'], 'PASS')
            self.assertEqual(receipt['build']['sha256'], sha)
            self.assertNotIn('packagedDigestsSha256', receipt['build'])
            self.assertEqual(receipt['publicReleaseGap'], 'MATCH')
            self.assertFalse(runner.find('gradlew.bat'))
            self.assertFalse(runner.find('resolve-verify'))
            reservations = cycle.read_json(cfg['cycle_dir']/'rollout-targets.json')['reservePaths']
            self.assertIn('run/g2-runtime', reservations)
            self.assertIn(browser, reservations)
            claim_paths[:] = ['run/g2-runtime/manage.py']
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={'AWX_EXEC_ROLE': 'coordinator'})
            self.assertEqual(receipt['classification'], 'active-writer')
            source.write_text('unverified trace', encoding='utf-8')
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={'AWX_EXEC_ROLE': 'coordinator'})
            self.assertEqual(receipt['classification'], 'audited-candidate-evidence-invalid')

    def test_only_explicit_pinned_java_ticket_can_be_promoted(self):
        import contextlib
        import io
        args = ['--target', 'main', '--role', 'coordinator', '--audited-candidate', 'task-a',
                '--expected-jar-sha256', 'a'*64, '--expected-incumbent-sha256', 'b'*64,
                '--ticket', 'selected']
        with contextlib.redirect_stderr(io.StringIO()):
            for invalid in [args + ['--ticket', 'other'], args[:8]+args[-2:], args[:2]+args[4:],
                            args[:-1]+['../escape']]:
                with self.assertRaises(SystemExit):
                    cycle.validated_args(cycle.build_parser(), invalid)
            self.assertEqual(cycle.validated_args(cycle.build_parser(), args).ticket, ['selected'])

    def test_only_exact_completed_java_ticket_and_compiled_input_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = 'main/java/fixture/selected.java'
            source = root / path
            source.parent.mkdir(parents=True)
            source.write_bytes(b'current')
            images = {path: cycle.sha256_file(source)}
            cfg = {'target': 'main', 'root': root, 'tickets': ['selected']}
            build = {'handoff': 'task-a', 'handoffPostimages': images,
                     'classOverlay': {'sourcePaths': [path], 'compiledSources': images}}
            ticket = {'id': 'selected', 'state': 'pending', 'postimages': images, 'paths': [path],
                      'completion': {'claimGeneration': 1, 'claimAcquiredAt': '2026-12-02T12:00:00+00:00',
                                     'runId': 'fixture-run', 'taskId': 'task-a'}}
            doc = {'verifyQueue': [dict(ticket, id='other'), ticket], 'nonBlockingIgnored': 0}
            ctx = {'cfg': cfg, 'audited_build': build}
            with patch.object(cycle, 'writer_check', return_value=doc), patch.object(cycle, 'mark'):
                cycle.step_writer_check(ctx)
                self.assertEqual(cycle.matching_verify_tickets(ctx), ['selected'])
                cfg['tickets'] = None
                cycle.step_writer_check(ctx)
                self.assertEqual(ctx['verify_tickets'], [])
                cfg['tickets'] = ['selected']
            for delta in [dict(postimages=None), dict(paths=[path, 'extra']), dict(completion={}),
                          dict(completion=dict(ticket['completion'], taskId='other'))]:
                ctx['verify_tickets'] = [dict(ticket, **delta)]
                self.assertEqual(cycle.matching_verify_tickets(ctx), [])
            ctx['verify_tickets'] = [ticket]
            for overlay in [None, {'sourcePath': path}, {'sourcePath': 'other'}, {'sourcePaths': [path], 'compiledSources': {path: 'b'*64}}]:
                build['classOverlay'] = overlay
                self.assertEqual(cycle.matching_verify_tickets(ctx), [])
            build['classOverlay'] = {'sourcePaths': [path], 'compiledSources': images}
            source.write_bytes(b'changed')
            self.assertEqual(cycle.matching_verify_tickets(ctx), [])
            source.write_bytes(b'current')
            ctx.update(build=build, worker_id='owner')
            with patch.object(cycle, 'writer_check'), patch.object(cycle, 'need', return_value=False), \
                    patch.object(cycle, 'audited_candidate', return_value=build), \
                    patch('central_exec_coordinator.reserve_rollout_tickets', return_value=False) as reserve, \
                    patch.object(cycle, 'fail', side_effect=cycle.CycleAbort) as fail:
                with self.assertRaises(cycle.CycleAbort):
                    cycle.step_rollout(ctx)
                reserve.assert_called_once()
                self.assertEqual(fail.call_args.args[2], 'audited-ticket-changed')

    def test_pinned_single_java_delta_skips_gradle_and_resolves_only_its_ticket_after_public_proof(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, task = Path(tmp), 'pinned-java'
            source = 'main/java/fixture/Selected.java'
            path = root/source
            path.parent.mkdir(parents=True)
            path.write_bytes(b'compiled input')
            digest = cycle.sha256_file(path)
            handoff = root/'data/agent-handoff/codex-autonomy'/task
            (handoff/'compiled-sources').mkdir(parents=True)
            (handoff/'compiled-sources'/(digest+'.java')).write_bytes(path.read_bytes())
            stamp = '2026-11-26T00:00:00+00:00'
            cycle.save_json(handoff/'journal.json', dict(taskId=task, status='closed', startedAtUtc=stamp, endedAtUtc=stamp))
            cycle.save_json(handoff/'source-hashes.json', [dict(path=source, postSha256=digest)])
            members = {'BOOT-INF/classes/fixture/Selected.class': (b'old', b'new'),
                       'BOOT-INF/classes/git.properties': (b'awx.build.id=base\n', b'awx.build.id=fixture\n')}
            base, candidate = root/'base.jar', root/'new.jar'
            for index, jar in enumerate((base, candidate)):
                with ZipFile(jar, 'w') as archive:
                    for name, pair in members.items():
                        archive.writestr(name, pair[index])
            incumbent, sha = cycle.sha256_file(base), cycle.sha256_file(candidate)
            release = root/'run/g2-runtime/releases'/('boot-'+sha[:20])
            release.mkdir(parents=True)
            candidate.replace(release/'app.jar')
            cycle.save_json(release/'manifest.json', dict(kind='verified-boot-jar', jarSha256=sha))
            browser = 'var/chat-browser-verify/candidate-pin.json'
            cycle.save_json(root/browser, dict(verdict='PASS', url='http://127.0.0.1:19950/chat',
                            heartbeat=dict(match=True, runtimeRelease=dict(buildId='fixture')), freshness=dict(fresh=True)))
            entries = {name: dict(before=cycle.hashlib.sha256(a).hexdigest(), after=cycle.hashlib.sha256(b).hexdigest())
                       for name, (a, b) in members.items()}
            delta = dict(sources=[dict(path=source, compiledSourceSha256=digest)], entries=entries)
            cycle.save_json(handoff/'verification.json', dict(task=task, sourceHashList='source-hashes.json',
                            checks=dict(java=dict(total=3, passed=3), candidateBrowser='PASS'),
                            release=dict(buildId='fixture', jarSha256=sha, candidateReceipt=browser, classOverlayDelta=delta)))
            cfg = make_cfg(tmp, target='main', extra=('--audited-candidate', task, '--expected-jar-sha256', sha,
                           '--expected-incumbent-sha256', incumbent, '--ticket', 'one', '--role', 'coordinator'))
            ticket = dict(id='one', state='pending', paths=[source.lower()], postimages={source.lower(): digest},
                          completion=dict(taskId=task, runId='fixture-run', claimGeneration=1, claimAcquiredAt=stamp))
            claim = dict(worker='other', paths=['main/java/fixture/Other.java'])
            def status(_):
                return ok(dict(claims=[claim], verifyQueue=[ticket, dict(ticket, id='other')],
                               portAuth=dict(worker=cfg['cycle_id'])))
            def resolve(argv):
                self.assertEqual([argv[i+1] for i, v in enumerate(argv) if v == '--ticket'], ['one'])
                return ok(dict(verdict='verified', resolvedIds=['one']))
            overrides = {'status --compact': status, 'resolve-verify': resolve}
            with patch('chat_static_release.incumbent', return_value=(incumbent, base)), \
                    patch('central_exec_coordinator.reserve_rollout_tickets', return_value=True) as reserve:
                runner = FakeRunner(base_handler(tmp, overrides))
                receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={'AWX_EXEC_ROLE': 'coordinator'})
                self.assertEqual(receipt['verdict'], 'PASS', receipt['classification'])
                self.assertEqual(receipt['verifyQueueResolved']['resolvedIds'], ['one'])
                self.assertEqual(reserve.call_args.args[2], [ticket])
                self.assertFalse(runner.find('gradlew.bat'))
                for classification in ('transaction-public-jar-mismatch', 'active-writer'):
                    overrides['promote'] = lambda _: ok(dict(promoted=True, browserVerify=dict(
                        verdict='PASS', buildId='fixture', jarSha256='0'*64)))
                    if classification == 'active-writer':
                        claim['paths'] = [source]
                    runner = FakeRunner(base_handler(tmp, overrides))
                    rejected = cycle.run_cycle(cfg, runner=runner, http=http_up, env={'AWX_EXEC_ROLE': 'coordinator'})
                    self.assertEqual(rejected['classification'], classification)
                    self.assertFalse(runner.find('resolve-verify'))

    def test_exact_java_overlay_scopes_fence_only_after_archive_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = 'main/java/fixture/Selected.java'
            clazz = 'BOOT-INF/classes/fixture/Selected.class'
            meta = 'BOOT-INF/classes/git.properties'
            other = 'BOOT-INF/classes/fixture/Other.class'
            jars = [root/'before.jar', root/'after.jar', root/'foreign.jar']
            for jar, cls, build_id, unowned in zip(jars, [b'before', b'after', b'after'],
                                                   [b'base', b'next', b'next'], [b'keep', b'keep', b'edit']):
                with cycle.ZipFile(jar, 'w') as archive:
                    archive.writestr(clazz, cls)
                    archive.writestr(meta, b'awx.build.id=' + build_id + b'\n')
                    archive.writestr(other, unowned)
            base_sha = cycle.sha256_file(jars[0])
            with patch('chat_static_release.incumbent', return_value=(base_sha, jars[0])):
                changed = cycle.verify_audited_java_overlay(root, jars[1], base_sha, source, 'next')
                self.assertEqual(changed, [clazz, meta])
                with self.assertRaises(ValueError):
                    cycle.verify_audited_java_overlay(root, jars[2], base_sha, source, 'next')
            build = {'handoffPostimages': {source.lower(): 'hash'}, 'handoffReceipt': 'handoff',
                     'candidateReceipt': 'candidate.json', 'classOverlay': {'sourcePath': source}}
            ctx = {'cfg': {}, 'audited_build': build}
            self.assertFalse(cycle.conflicting_writer(ctx, {'paths': ['main/java/fixture/Other.java']}))
            self.assertTrue(cycle.conflicting_writer(ctx, {'paths': [source]}))
            self.assertTrue(cycle.conflicting_writer(ctx, {'paths': []}))
            self.assertTrue(cycle.conflicting_writer(ctx, {'paths': ['run/g2-runtime/manage.py']}))
            del build['classOverlay']
            self.assertTrue(cycle.conflicting_writer(ctx, {'paths': ['main/java/fixture/Other.java']}))

    def test_multiple_java_families_require_exact_archive_and_source_bindings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task = 'date-overlay-handoff'
            sources = ['main/java/fixture/DateSource.java', 'main/java/fixture/DateConsumer.java']
            outer = ['BOOT-INF/classes/' + name.removeprefix('main/java/').removesuffix('.java') + '.class'
                     for name in sources]
            nested = 'BOOT-INF/classes/fixture/DateSource$Date.class'
            unrelated = 'BOOT-INF/classes/fixture/Other.class'
            meta = 'BOOT-INF/classes/git.properties'
            base = dict(zip([*outer, unrelated, meta], [b'old source', b'old consumer', b'unrelated', b'awx.build.id=base\n']))
            updated = {**base, outer[0]: b'new source', outer[1]: b'new consumer',
                       meta: b'awx.build.id=next\n', nested: b'new date class'}

            def archive(path, members):
                with cycle.ZipFile(path, 'w') as jar:
                    for key, value in members.items():
                        jar.writestr(key, value)

            def entry_hash(value):
                return cycle.hashlib.sha256(value).hexdigest() if value is not None else None

            original = root/'incumbent.jar'
            archive(original, base)
            base_sha = cycle.sha256_file(original)
            jar = root/'candidate.jar'
            archive(jar, updated)
            sha = cycle.sha256_file(jar)
            release = root/'run/g2-runtime/releases'/('boot-'+sha[:20])
            release.mkdir(parents=True)
            jar = jar.replace(release/'app.jar')
            cycle.save_json(release/'manifest.json', {'kind': 'verified-boot-jar', 'jarSha256': sha})
            browser = 'var/chat-browser-verify/candidate-dates.json'
            cycle.save_json(root/browser, {'verdict': 'PASS', 'url': 'http://127.0.0.1:19950/chat',
                                          'heartbeat': {'match': True, 'runtimeRelease': {'buildId': 'next'}},
                                          'freshness': {'fresh': True}})
            handoff = root/'data/agent-handoff/codex-autonomy'/task
            snapshots = handoff/'compiled-sources'
            snapshots.mkdir(parents=True)
            postimages, bindings = [], []
            for value, name in enumerate(sources):
                path = root/name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(f'active source {value}', encoding='utf-8')
                postimages.append({'path': name, 'postSha256': cycle.sha256_file(path)})
                compiled = f'compiled source {value}'.encode()
                digest = entry_hash(compiled)
                (snapshots/(digest + '.java')).write_bytes(compiled)
                bindings.append({'path': name, 'compiledSourceSha256': digest})
            cycle.save_json(handoff/'source-hashes.json', postimages)
            start = '2026-11-26T00:00:00+00:00'
            cycle.save_json(handoff/'journal.json', {'taskId': task, 'status': 'closed',
                                                     'startedAtUtc': start, 'endedAtUtc': start})
            entries = {name: {'before': entry_hash(base.get(name)), 'after': entry_hash(updated[name])}
                       for name in [*outer, meta, nested]}
            proof = {'task': task, 'sourceHashList': 'source-hashes.json', 'checks': {
                'java': {'total': 4, 'passed': 4}, 'candidateBrowser': 'PASS'}, 'release': {
                'jarSha256': sha, 'buildId': 'next', 'candidateReceipt': browser,
                'classOverlayDelta': {'sources': bindings, 'entries': entries}}}
            cycle.save_json(handoff/'verification.json', proof)
            cfg = make_cfg(tmp, target='main', extra=('--audited-candidate', task, '--expected-jar-sha256', sha,
                                                    '--expected-incumbent-sha256', base_sha))
            with patch('chat_static_release.incumbent', return_value=(base_sha, original)):
                build = cycle.audited_candidate({'cfg': cfg}, 'preflight')
                self.assertEqual(build['classOverlay']['changedEntries'], sorted(entries))
                ctx = {'cfg': cfg, 'audited_build': build}
                self.assertFalse(cycle.conflicting_writer(ctx, {'paths': ['main/java/fixture/Other.java']}))
                self.assertTrue(cycle.conflicting_writer(ctx, {'paths': sources[1:]}))
                self.assertTrue(cycle.conflicting_writer(ctx, {'paths': ['run/g2-runtime/manage.py']}))
                altered = root/'altered.jar'
                for bad in ({**updated, unrelated: b'one unrelated change'},
                            {**updated, nested: b'incorrect bytes'},
                            {**updated, 'BOOT-INF/classes/fixture/DateSource$Other.class': b'extra'},
                            {name: content for name, content in updated.items() if name != unrelated}):
                    archive(altered, bad)
                    with self.assertRaises(ValueError):
                        cycle.verify_audited_java_archive_delta(root, altered, base_sha, sources, 'next', entries)
                replacement = b'another compiler input'
                replacement_hash = entry_hash(replacement)
                (snapshots/(replacement_hash + '.java')).write_bytes(replacement)
                bindings[0]['compiledSourceSha256'] = replacement_hash
                cycle.save_json(handoff/'verification.json', proof)
                revised = cycle.audited_candidate({'cfg': cfg}, 'preflight')
                self.assertNotEqual(revised['classOverlay'], build['classOverlay'])
                (snapshots/(bindings[0]['compiledSourceSha256'] + '.java')).write_bytes(b'changed snapshot')
                failed = {'cfg': cfg, 'steps': [], 'classification': None}
                with self.assertRaises(cycle.CycleAbort):
                    cycle.audited_candidate(failed, 'preflight')
                self.assertEqual(failed['classification'], 'audited-candidate-evidence-invalid')

    def test_health_503_is_health_degraded_not_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            def down(url, timeout):
                if url.endswith('/health'):
                    return 503, '{"status":"DOWN"}'
                return 200, '{}'
            cfg = make_cfg(tmp, verify_only=True)
            runner = FakeRunner(base_handler(tmp))
            receipt = cycle.run_cycle(cfg, runner=runner, http=down, env={})
            self.assertEqual(receipt['verdict'], 'FAIL')
            self.assertEqual(receipt['classification'], 'health-degraded')
            step = next(s for s in receipt['steps'] if s['name'] == 'health')
            self.assertEqual(step['status'], 'FAIL')

    def test_health_401_is_access_boundary_and_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, verify_only=True)
            runner = FakeRunner(base_handler(tmp))
            receipt = cycle.run_cycle(
                cfg, runner=runner, http=lambda u, t: (401, ''), env={})
            self.assertEqual(receipt['verdict'], 'FAIL')
            self.assertEqual(receipt['classification'], 'access-boundary')
            self.assertFalse([s for s in receipt['steps']
                              if s['name'] == 'browser'])

    def test_missing_browser_helper_is_not_run_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, verify_only=True)
            (cfg['root'] / 'scripts' /
             'chat_public_browser_verify.mjs').unlink()
            runner = FakeRunner(base_handler(tmp))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={})
            self.assertEqual(receipt['verdict'], 'PARTIAL')
            step = next(s for s in receipt['steps'] if s['name'] == 'browser')
            self.assertEqual(step['status'], 'NOT_RUN')
            self.assertEqual(step['reason'], 'script-missing')

    def test_browser_session_options_are_forwarded_to_chat_verifier(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, verify_only=True, extra=[
                '--browser-user-data-dir', 'var/vibe-browser-profiles/chat-op',
                '--browser-channel', 'chrome', '--require-operator-auth'])
            runner = FakeRunner(base_handler(tmp))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={})
            self.assertEqual(receipt['verdict'], 'PASS')
            node = runner.find('chat_public_browser_verify')[0]
            self.assertEqual(node[node.index('--user-data-dir') + 1],
                             'var/vibe-browser-profiles/chat-op')
            self.assertEqual(node[node.index('--browser-channel') + 1], 'chrome')
            self.assertIn('--require-operator-auth', node)
            self.assertNotIn('--browser-user-data-dir', node)

    def test_unfinished_evidence_never_shadows_valid_jar(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main', extra=['--skip-build-if-unchanged'])
            cfg['prepare_only'] = True
            jar = Path(tmp) / 'valid.jar'
            source = (*cycle.source_fingerprints(cfg['root']), HEAD)
            valid = dict(target='main', jar=str(jar), sha256=write_jar(jar, HEAD), tests=5,
                         sourceSha256=source[0], packagedDigestsSha256=source[1],
                         sourceProvenance=dict(headCommit=HEAD, archiveCommit=HEAD, archiveBuildId='fixture'),
                         selectors=list(cfg['selectors']), observedSelectors=list(cfg['selectors']),
                         testIdentitySchema=1, startedAt='2026-01-01T00:00:00+00:00',
                         verifiedAt='2026-01-01T00:00:01+00:00')
            cycles = cfg['state_dir'] / 'cycles'
            path = cycles / 'recent' / 'build.json'
            for bad in (dict(tests=0), dict(tests=True), dict(tests='1'), dict(verifiedAt=None),
                        dict(verifiedAt='invalid'), dict(startedAt='2026-01-01T00:00:00'),
                        dict(verifiedAt='2025-01-01T00:00:00+00:00')):
                with self.subTest(bad=bad):
                    cycle.save_json(path, dict(valid, **bad))
                    self.assertIsNone(cycle.reuse_prior_build({'cfg': cfg}, source))
            exact = cycles / 'exact' / 'build.json'
            cycle.save_json(exact, valid)
            unknown = Path(tmp) / 'unknown.jar'
            cycle.save_json(path, dict(valid, jar=str(unknown), sha256=write_jar(unknown),
                                        sourceProvenance=dict(valid['sourceProvenance'], archiveCommit='unknown')))
            os.utime(exact, (1000, 1000))
            self.assertEqual(cycle.reuse_prior_build({'cfg': cfg}, source)['reusedFrom'], 'exact')

    def test_only_full_build_with_same_verified_selector_set_is_reusable(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main', extra=['--test', 'x.One', '--test', 'x.Two'])
            jar = Path(tmp) / 'full.jar'
            source = (*cycle.source_fingerprints(cfg['root']), HEAD)
            tests = list(cfg['selectors'])
            prior = cfg['state_dir'] / 'cycles' / 'old' / 'build.json'
            valid = dict(target='main', jar=str(jar), sha256=write_jar(jar, HEAD), tests=5,
                         sourceSha256=source[0], packagedDigestsSha256=source[1],
                         sourceProvenance=dict(headCommit=HEAD, archiveCommit=HEAD, archiveBuildId='fixture'),
                         selectors=tests, observedSelectors=tests, testIdentitySchema=1,
                         startedAt='2026-01-01T00:00:00+00:00', verifiedAt='2026-01-01T00:00:01+00:00')
            for change in [dict(scopedChatJs={'pin': 'partial'}), dict(classOverlay=True),
                           dict(staticOverlay={}), dict(observedSelectors=tests[:-1]),
                           dict(selectors=tests[:-1], observedSelectors=tests[:-1]),
                           dict(selectors=tests + tests[:1], observedSelectors=tests + tests[:1])]:
                with self.subTest(change=change):
                    cycle.save_json(prior, dict(valid, **change))
                    self.assertIsNone(cycle.reuse_prior_build({'cfg': cfg}, source))
            reordered = tests[:-2] + tests[-2:][::-1]
            cycle.save_json(prior, dict(valid, selectors=reordered, observedSelectors=reordered))
            self.assertEqual(cycle.reuse_prior_build({'cfg': cfg}, source)['reusedFrom'], 'old')

    def test_skip_build_if_unchanged_reuses_matching_jar(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main',
                           extra=['--skip-build-if-unchanged'])
            jar = Path(tmp) / 'prior.jar'
            sha = write_jar(jar)
            prior = cfg['state_dir'] / 'cycles' / 'cycle-old' / 'build.json'
            cycle.save_json(prior, {'target': 'main', 'jar': str(jar),
                                    'sha256': sha, 'tests': 5,
                                    'sourceSha256': cycle.source_fingerprints(cfg['root'])[0],
                                    'packagedDigestsSha256': cycle.source_fingerprints(cfg['root'])[1],
                                    'sourceProvenance': {'headCommit': HEAD,
                                                         'archiveCommit': 'unknown',
                                                         'archiveBuildId': 'fixture'},
                                    'selectors': list(cfg['selectors']),
                                    'observedSelectors': list(cfg['selectors']),
                                    'testIdentitySchema': 1,
                                    'startedAt': '2026-11-25T00:00:00+00:00',
                                    'verifiedAt': '2026-11-25T00:00:01+00:00'})
            runner = FakeRunner(base_handler(tmp))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up,
                                      env={'AWX_EXEC_ROLE': 'coordinator'})
            self.assertEqual(receipt['verdict'], 'PASS', receipt['steps'])
            self.assertFalse(runner.find('gradlew.bat'))
            build_step = next(s for s in receipt['steps']
                              if s['name'] == 'build')
            self.assertEqual(build_step['reason'], 'reused-unchanged')
            promote = runner.find('manage.py', 'promote')
            self.assertTrue(promote)
            self.assertIn('--build-started-at', promote[0])

    def test_central_build_binds_head_and_packaged_snapshot_when_archive_commit_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main')
            receipt = cycle.run_cycle(cfg, runner=FakeRunner(base_handler(tmp)), http=http_up, env={})
            self.assertEqual(receipt['verdict'], 'PASS')
            build = cycle.read_json(cfg['cycle_dir'] / 'build.json')
            self.assertEqual(build['sourceProvenance'], {
                'headCommit': HEAD, 'archiveBuildId': 'fixture', 'archiveCommit': 'unknown'})
            self.assertEqual(build['packagedDigestsSha256'], cycle.source_fingerprints(cfg['root'])[1])
            self.assertEqual(build['sha256'], cycle.sha256_file(build['jar']))
            self.assertEqual(receipt['build'], build)

    def test_build_requires_each_exact_selector_in_a_non_skipped_case(self):
        name = 'com.example.lms.api.ChatRequestedTest'
        for label, selector, display, observed, skipped, should_pass in (
            ('missing suite', name, None, None, False, False),
            ('wrong method', name + '.exact', 'exactNeighbor()', 'exactNeighbor', False, False),
            ('skipped method', name + '.exact', 'exact()', None, True, False),
            ('display alias', name + '.exact', 'exact()', 'exactNeighbor', False, False),
            ('exact method', name + '.exact', 'Renamed by DisplayName', 'exact', False, True),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as tmp:
                cfg = make_cfg(tmp, target='main', extra=['--test', selector])
                default = base_handler(tmp)

                def run_build(argv):
                    response = default(argv)
                    if display is not None:
                        reports = cfg['build_root'] / cfg['cycle_id'] / 'test-results' / 'test'
                        skipped_xml = '<skipped/>' if skipped else ''
                        (reports / 'TEST-extra.xml').write_text(
                            f'<testsuite name="{name}" tests="1" skipped="{int(skipped)}" failures="0" errors="0">'
                            f'<testcase name="{display}" classname="{name}">{skipped_xml}</testcase></testsuite>',
                            encoding='utf-8')
                        if observed is not None:
                            cycle.save_json(reports / 'awx-observed-tests.json', {'methods': [name + '.' + observed]})
                    return response

                runner = FakeRunner(base_handler(tmp, {'gradlew.bat': run_build}))
                receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={})
                if should_pass:
                    self.assertEqual(receipt['verdict'], 'PASS')
                    self.assertIn(selector, receipt['build']['observedSelectors'])
                else:
                    self.assertEqual(receipt['classification'], 'focused-tests-unverified')
                    self.assertFalse(runner.find('manage.py', 'candidate'))

    def test_matching_legacy_build_without_observed_selectors_is_rebuilt(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main', extra=['--skip-build-if-unchanged'])
            src, pkg = cycle.source_fingerprints(cfg['root'])
            jar = Path(tmp) / 'prior.jar'
            cycle.save_json(cfg['state_dir'] / 'cycles' / 'cycle-old' / 'build.json', {
                'target': 'main', 'startedAt': '2026-11-25T00:00:00+00:00',
                'jar': str(jar), 'sha256': write_jar(jar), 'tests': 5,
                'sourceSha256': src, 'packagedDigestsSha256': pkg,
                'sourceProvenance': {'headCommit': HEAD, 'archiveCommit': 'unknown',
                                     'archiveBuildId': 'fixture'},
                'selectors': list(cfg['selectors'])})
            runner = FakeRunner(base_handler(tmp))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={})
            self.assertEqual(receipt['verdict'], 'PASS')
            self.assertTrue(runner.find('gradlew.bat'))

    def test_changed_head_aborts_before_candidate_or_promotion(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main')
            commits = iter((HEAD, 'b' * 40))
            runner = FakeRunner(base_handler(tmp, {'head-rev': lambda _: ok({
                'ok': True, 'commit': next(commits)})}))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={})
            self.assertEqual(receipt['classification'], 'source-changed-during-build')
            self.assertFalse(runner.find('manage.py', 'candidate'))
            self.assertFalse(runner.find('manage.py', 'promote'))

    def test_known_archive_commit_must_match_observed_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main')
            default = base_handler(tmp)

            def build_other_commit(argv):
                response = default(argv)
                write_jar(cfg['build_root'] / cfg['cycle_id'] / 'libs' / 'app-1.jar', 'b' * 40)
                return response

            runner = FakeRunner(base_handler(tmp, {'gradlew.bat': build_other_commit}))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={})
            self.assertEqual(receipt['classification'], 'archive-source-identity-mismatch')
            self.assertFalse(runner.find('manage.py', 'candidate'))

    def test_legacy_build_without_head_receipt_is_rebuilt(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main', extra=['--skip-build-if-unchanged'])
            src, pkg = cycle.source_fingerprints(cfg['root'])
            jar = Path(tmp) / 'prior.jar'
            cycle.save_json(cfg['state_dir'] / 'cycles' / 'cycle-old' / 'build.json', {
                'target': 'main', 'jar': str(jar), 'sha256': write_jar(jar),
                'sourceSha256': src, 'packagedDigestsSha256': pkg, 'tests': 5,
                'selectors': list(cfg['selectors'])})
            runner = FakeRunner(base_handler(tmp))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={})
            self.assertEqual(receipt['verdict'], 'PASS')
            self.assertTrue(runner.find('gradlew.bat'))

    def test_applied_gradle_script_and_test_resources_affect_full_source_fingerprint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            source, package = cycle.source_fingerprints(root)
            for name in ('gradle/spring-reliability.gradle.kts', 'src/test/resources/fixture.json'):
                file = root / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text('fixture edit', encoding='utf-8')
                updated, same_package = cycle.source_fingerprints(root)
                self.assertNotEqual(updated, source)
                self.assertEqual(same_package, package)
                source = updated

    def test_archive_proof_rejects_file_replaced_after_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = Path(tmp) / 'original.jar'
            replacement = Path(tmp) / 'replacement.jar'
            write_jar(original)
            write_jar(replacement, 'b' * 40)
            real_stat = Path.stat

            def stat_after_replace(path, *args, **kwargs):
                if path == original and replacement.exists():
                    replacement.replace(original)
                return real_stat(path, *args, **kwargs)

            with patch.object(Path, 'stat', stat_after_replace):
                self.assertIsNone(cycle.archive_source_proof(original, HEAD))

    def test_receipt_schema_and_step_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, verify_only=True)
            runner = FakeRunner(base_handler(tmp))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={})
            self.assertEqual(receipt['schema'],
                             'awx.chat-patch-verify-cycle.v1')
            self.assertEqual(receipt['mode'], 'verify-only')
            self.assertEqual(receipt['target'], 'dev')
            on_disk = cycle.read_json(cfg['cycle_dir'] / 'receipt.json')
            self.assertEqual(on_disk['verdict'], 'PASS')

    def test_skip_build_rejects_stale_jar_when_sources_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main',
                           extra=['--skip-build-if-unchanged'])
            src = cfg['root'] / 'main/java/App.java'
            src.parent.mkdir(parents=True)
            src.write_text('class App { int v = 1; }', encoding='utf-8')
            old_sha, _ = cycle.source_fingerprints(cfg['root'])
            jar = Path(tmp) / 'prior.jar'
            sha = write_jar(jar)
            prior = cfg['state_dir'] / 'cycles' / 'cycle-old' / 'build.json'
            cycle.save_json(prior, {'target': 'main', 'jar': str(jar),
                                    'sha256': sha, 'sourceSha256': old_sha,
                                    'tests': 5,
                                    'startedAt': '2026-11-25T00:00:00+00:00'})
            src.write_text('class App { int v = 2; }', encoding='utf-8')
            runner = FakeRunner(base_handler(tmp))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up,
                                      env={'AWX_EXEC_ROLE': 'coordinator'})
            self.assertEqual(receipt['verdict'], 'PASS', receipt['steps'])
            self.assertTrue(runner.find('gradlew.bat'))

    def test_failed_build_keeps_verify_queue_and_emits_failure_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            resolved = []
            def handler(argv):
                if 'status' in argv and '--compact' in argv:
                    return ok({'claims': [], 'verifyQueue': [{'id': 'at-start', 'state': 'pending'}],
                               'portAuth': {'worker': 'cycle-test-000001'}})
                if 'resolve-verify' in argv:
                    resolved.append(argv)
                    return ok({'status': 'resolved', 'resolvedCount': 2})
                if 'gradlew.bat' in ' '.join(argv):
                    return result(1, '', 'boom secret=topsecret99')
                return base_handler(tmp)(argv)
            cfg = make_cfg(tmp, target='main')
            receipt = cycle.run_cycle(cfg, runner=FakeRunner(handler),
                                      http=http_up,
                                      env={'AWX_EXEC_ROLE': 'coordinator'})
            self.assertEqual(receipt['verdict'], 'FAIL')
            self.assertEqual(receipt['classification'], 'build-failed')
            self.assertFalse(resolved)
            fb = Path(receipt['failureBundlePath'])
            self.assertTrue(fb.is_file())
            txt = fb.read_text(encoding='utf-8')
            self.assertNotIn('topsecret99', txt)

    def test_writer_and_source_drift_after_build_hold_before_promotion(self):
        for mode in ('writer', 'source'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                cfg = make_cfg(tmp, target='main')
                base = base_handler(tmp)

                def handler(argv):
                    if 'gradlew.bat' in argv and mode == 'source':
                        cfg['root'].joinpath('build.gradle.kts').write_text('new', encoding='utf-8')
                    if '-Action' in argv and 'begin' in argv and mode == 'writer':
                        return result(7)
                    return base(argv)

                runner = FakeRunner(handler)
                receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={})
                self.assertEqual(receipt['classification'],
                                 'active-writer' if mode == 'writer' else 'source-changed-during-build')
                self.assertFalse(runner.find('manage.py', 'promote'))

    def test_queue_resolution_only_covers_tickets_present_before_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main')
            base = base_handler(tmp)
            source = cfg['root'] / 'main/resources/fixture.txt'
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text('verified', encoding='utf-8')
            path = source.relative_to(cfg['root']).as_posix()
            pending = [{'id': 'at-start', 'state': 'pending',
                        'postimages': {path: cycle.sha256_file(source)},
                        'completion': {'claimGeneration': 1, 'claimAcquiredAt': '2026-12-02T12:00:00+00:00',
                                       'runId': 'fixture-run', 'taskId': None}},
                       {'id': 'stale-at-start', 'state': 'pending', 'postimages': {path: 'a' * 64}}]
            resolved = []

            def handler(argv):
                if 'gradlew.bat' in argv:
                    pending.append({'id': 'during-build', 'state': 'pending'})
                if 'status' in argv and '--compact' in argv:
                    return ok({'claims': [], 'verifyQueue': pending,
                               'portAuth': {'worker': cfg['cycle_id']}})
                if 'resolve-verify' in argv:
                    resolved.extend(argv[i + 1] for i, value in enumerate(argv) if value == '--ticket')
                    return ok({'status': 'resolved', 'resolvedCount': len(resolved)})
                return base(argv)

            receipt = cycle.run_cycle(cfg, runner=FakeRunner(handler), http=http_up, env={})
            self.assertEqual(receipt['verdict'], 'PASS')
            self.assertEqual(resolved, ['at-start'])

    def test_candidate_runtime_lock_is_recoverable_without_promotion(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main')
            base = base_handler(tmp)

            def handler(argv):
                if 'candidate' in argv:
                    return result(1, json.dumps({'reason': 'another-runtime-operation-active'}))
                return base(argv)

            runner = FakeRunner(handler)
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={})
            self.assertEqual(receipt['classification'], 'operation-busy')
            self.assertFalse(runner.find('manage.py', 'promote'))

    def test_dev_cycle_leaves_matching_main_ticket_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='dev')
            source = cfg['root'] / 'main/resources/fixture.txt'
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text('verified', encoding='utf-8')
            path = source.relative_to(cfg['root']).as_posix()
            ticket = {'id': 'main-ticket', 'state': 'pending', 'postimages': {path: cycle.sha256_file(source)},
                      'completion': {'claimGeneration': 1, 'claimAcquiredAt': '2026-12-02T12:00:00+00:00',
                                     'runId': 'fixture-run', 'taskId': None}}
            base = base_handler(tmp)

            def handler(argv):
                if 'status' in argv and '--compact' in argv:
                    return ok({'claims': [], 'verifyQueue': [ticket],
                               'portAuth': {'worker': cfg['cycle_id']}})
                if 'resolve-verify' in argv:
                    return ok({'status': 'resolved', 'resolvedCount': 1})
                return base(argv)

            runner = FakeRunner(handler)
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={})
            self.assertEqual(receipt['verdict'], 'PASS')
            self.assertTrue(runner.find('manage.py', 'refresh-dev'))
            self.assertFalse(runner.find('resolve-verify'))

    def test_expired_source_leases_emit_distinct_reason_and_recovery_hint(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, target='main')
            leases = [
                {'status': 'expired', 'targetPaths': ['main/java'], 'ownerId': 'stale-fixture'},
            ]
            runner = FakeRunner(base_handler(tmp, {'-Action status': lambda _: ok({'sourceLeases': leases})}))
            receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={'AWX_EXEC_ROLE': 'coordinator'})
            failure = next(step for step in receipt['steps'] if step['name'] == 'writer-check')
            self.assertEqual(failure['reason'], 'expired-source-lease')
            self.assertEqual(failure['evidence'], {
                'layer': 'source-edit-lease',
                'blockingCount': 1,
                'activeCount': 0,
                'expiredCount': 1,
                'recoveryHint': 'python -B scripts/agent_scope_lease.py reclaim --dry-run',
            })
            self.assertFalse(runner.find('gradlew.bat'))

    def test_pinned_browser_pass_requires_heartbeat_for_the_exact_build(self):
        for heartbeat in (None, {}, {'match': True}, {'match': True, 'runtimeRelease': {'buildId': 'other'}}):
            with self.subTest(heartbeat=heartbeat), tempfile.TemporaryDirectory() as tmp:
                cfg = make_cfg(tmp)

                def handler(argv):
                    self.assertEqual('expected', argv[argv.index('--expected-build-id') + 1])
                    if heartbeat is not None:
                        cycle.save_json(Path(argv[argv.index('--out') + 1]), {'heartbeat': heartbeat})
                    return ok({'verdict': 'PASS'})

                ctx = {'cfg': cfg, 'missing': [], 'steps': [], 'classification': None,
                       'run': FakeRunner(handler), 'build': {'jar': 'fixture.jar', 'buildId': 'expected'}}
                with self.assertRaises(cycle.CycleAbort):
                    cycle.step_browser(ctx)
                self.assertEqual(ctx['classification'], 'browser-heartbeat-unverified')

    def test_browser_step_rejects_stale_assets_and_heartbeat_mismatch(self):
        cases = (
            ('stale', {'navigation': {'httpStatus': 200}, 'freshness': {'fresh': False}}, 'browser-stale-assets'),
            ('heartbeat', {'navigation': {'httpStatus': 200}, 'freshness': {'fresh': True},
                           'heartbeat': {'match': False}}, 'browser-heartbeat-mismatch'),
        )
        for label, payload, expected_reason in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                cfg = make_cfg(tmp, verify_only=True)
                base = base_handler(tmp)

                def handler(argv):
                    if argv[0] == 'node' or any('chat_public_browser_verify' in str(x) for x in argv):
                        out = Path(argv[argv.index('--out') + 1])
                        out.parent.mkdir(parents=True, exist_ok=True)
                        out.write_text(json.dumps(payload), encoding='utf-8')
                        return ok({'verdict': 'PASS', 'exitCode': 0, 'out': str(out)})
                    return base(argv)

                receipt = cycle.run_cycle(cfg, runner=FakeRunner(handler), http=http_up, env={})
                step = next(s for s in receipt['steps'] if s['name'] == 'browser')
                self.assertEqual(step['status'], 'FAIL')
                self.assertEqual(step['reason'], expected_reason)


class ManagedRollbackTest(unittest.TestCase):
    def test_only_recorded_desktop_cycle_can_stage_external_jar(self):
        import chat_patch_verify_cycle as installed
        root, base = self.dir / 'checkout', self.dir / 'build'
        run = 'cycle-01'
        jar = installed.cycle_build_root(root, base) / run / 'root/libs/app.jar'
        sha = write_jar(jar)
        record = root / 'var/chat-vibe-refresh/cycles' / run / 'build.json'
        now = installed.datetime.now(installed.timezone.utc).isoformat()
        with patch.object(self.manager, 'ROOT', root), patch.object(installed, 'DESKTOP_BUILD_BASE', base):
            with self.assertRaisesRegex(RuntimeError, 'local-workspace'):
                self.manager.checked_boot_jar(jar, sha)
            doc = dict(jar=str(jar), buildId=run, sha256=sha, tests=1, startedAt=now, verifiedAt=now,
                       testIdentitySchema=1, selectors=['test'], observedSelectors=['test'])
            installed.save_json(record, doc)
            self.assertEqual(self.manager.checked_boot_jar(jar, sha), jar)
            for change in ({'buildId': 'cycle-02'}, {'tests': 0}, {'observedSelectors': []},
                           {'sha256': 'f' * 64}, {'jar': str(base / 'elsewhere.jar')}):
                installed.save_json(record, {**doc, **change})
                with self.assertRaisesRegex(RuntimeError, 'local-workspace'):
                    self.manager.checked_boot_jar(jar, sha)
            installed.save_json(record, doc)
            jar.write_bytes(b'changed')
            with self.assertRaisesRegex(RuntimeError, 'hash-mismatch'):
                self.manager.checked_boot_jar(jar, sha)

    def setUp(self):
        spec = importlib.util.spec_from_file_location('manager', ROOT / 'run/g2-runtime/manage.py')
        self.manager = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.manager)
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(self.manager, 'BASE', self.dir))
        self.old = {'pid': 101, 'release': str(self.dir / 'previous'), 'ready': True}
        self.selection = {'pid': 101, 'release': self.old['release']}
        self.next = self.dir / 'next'
        self.manager.save(self.dir / 'main.json', self.old)
        self.manager.save(self.dir / 'current.json', self.selection)
        self.manager.save(self.next / 'manifest.json', {'kind': self.manager.BOOT_KIND})
        self.health = {'http': 200, 'status': 'UP'}
        self.replacement = {'pid': 202, 'release': str(self.next),
                            'checks': {'aggregateHealth': self.health}}
        self.restored = {'pid': 303, 'release': self.old['release']}

    def test_main_preflight_and_graceful_promotion_wait_for_runtime_lock(self):
        promote_args = ['promote', '--boot-jar', 'verified.jar', '--sha256', 'a'*64,
                        '--build-started-at', '2026-11-29T12:00:00+00:00', '--require-graceful']
        for args in (['main-preflight'], promote_args):
            calls = []

            @contextlib.contextmanager
            def lock(wait_seconds=0):
                calls.append(('lock', wait_seconds))
                yield

            with self.subTest(action=args[0]), patch.object(self.manager.sys, 'argv', ['manage.py', *args]), \
                 patch.multiple(self.manager, lock=lock, main_preflight=lambda: {'verdict': 'owned'},
                                promote=lambda *unused: {},
                                require_promote_authority=lambda: calls.append(('authority', None))), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.manager.main()
            self.assertEqual(calls, [('lock', 20)] + ([('authority', None)] if args == promote_args else []))

    def test_public_verification_failure_restores_previous_selection(self):
        process = {101: self.old}

        def stop(proc, graceful=False):
            process.pop(proc['pid'], None)

        def start(role, dest, original=False):
            row = self.replacement if dest == self.next else self.restored
            self.manager.save(self.dir / 'main.json', row)
            process[row['pid']] = row
            return row

        with patch.multiple(self.manager, stage_boot_jar=lambda *_: self.next,
                            verify_release=lambda _: {'kind': self.manager.BOOT_KIND},
                            validate_main_build=lambda *_: None, assert_main_listener=lambda *_: None,
                            private_console=lambda *_: None, candidate=lambda *a, **k: None,
                            boot_content=lambda jar: jar, process=process.get,
                            same=lambda a,b: a == b, stop=stop, start=start,
                            ready=lambda r, **k: r, fetch=lambda *_: (200, b'{"status":"UP"}')), \
             patch.object(self.manager, 'run_browser_verify', side_effect=RuntimeError('browser-verify-failed')):
            with self.assertRaisesRegex(RuntimeError, 'browser-verify-failed'):
                self.manager.promote(boot_jar='verified.jar', expected='fixture',
                                     build_started_at='fixture', browser_verify=True,
                                     require_graceful=True)
        selection = self.manager.read(self.dir / 'current.json')
        self.assertEqual(selection['release'], self.old['release'])
        self.assertEqual(selection['pid'], 303)
        self.assertEqual(self.manager.read(self.dir / 'transaction.json')['phase'], 'rolled-back')
        self.assertNotIn(202, process)

    def test_recovery_waits_for_delayed_shutdown_then_restores_once(self):
        self.manager.save(self.dir / 'transaction.json', {'phase': 'shutdown-pending',
                          'previous': self.old, 'previousSelection': self.selection,
                          'candidate': str(self.next)})
        self.manager.save(self.dir / 'main.json', {**self.old, 'latestStatusCheck': 'fixture'})
        with self.assertRaisesRegex(RuntimeError, 'graceful-shutdown-recovery-pending'):
            self.manager.promote()
        with patch.object(self.manager, 'process', return_value=self.old) as process, \
             patch.object(self.manager, 'same', side_effect=lambda a,b: a == b), \
             patch.object(self.manager, 'verify_release'), \
             patch.object(self.manager, 'start', return_value=self.restored) as start, \
             patch.object(self.manager, 'ready', side_effect=lambda r, **kw: r):
            self.assertTrue(self.manager.ensure()['waitingForShutdown'])
            start.assert_not_called()
            process.return_value = None
            self.assertTrue(self.manager.ensure()['recovered'])
            start.assert_called_once_with('main', Path(self.old['release']), original=False)
        self.assertEqual(self.manager.read(self.dir / 'transaction.json')['phase'], 'rolled-back')


if __name__ == '__main__':
    unittest.main()
