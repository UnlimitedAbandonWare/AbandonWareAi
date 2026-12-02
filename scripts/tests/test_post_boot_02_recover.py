import importlib.util
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / 'scripts' / 'post_boot_recover.py'


def load_module():
    spec = importlib.util.spec_from_file_location('post_boot_recover_under_test', MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PBR = load_module()


def completed(argv, code=0, stdout='', stderr=''):
    return subprocess.CompletedProcess(argv, code, stdout=stdout, stderr=stderr)


def spec(name, stage='services', recovery='desktop-proxy', **kwargs):
    values = {
        'name': name,
        'stage': stage,
        'kind': 'tcp',
        'recovery': recovery,
        'ports': (45901,),
    }
    values.update(kwargs)
    return PBR.ServiceSpec(**values)


class PostBootRecoverTest(unittest.TestCase):
    def run_recovery(self, state_dir, specs, probe_hook, runner=None, boot_id=123456789,
                     network=None, auth=None, dry_run=False, root=ROOT, **kwargs):
        return PBR.run_recovery(
            state_dir=state_dir,
            root=root,
            dry_run=dry_run,
            boot_probe=lambda: boot_id,
            runner=runner or (lambda argv, timeout, cwd: completed(argv)),
            network_probe=lambda: network or {'status': 'up', 'reason': 'fixture'},
            auth_probe=lambda: auth or {'status': 'healthy', 'reason': 'fixture'},
            specs=specs,
            probe_hook=probe_hook,
            **kwargs
        )

    def test_dag_order_is_the_required_deterministic_sequence(self):
        self.assertEqual(
            ('boot_id', 'env', 'network_auth', 'locks_ports', 'services', 'bridges', 'health', 'resume'),
            PBR.DAG,
        )

    def test_dry_run_writes_structured_receipt_without_state_or_service_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state'
            alpha = spec('alpha')
            calls = []

            def forbidden_runner(argv, timeout, cwd):
                calls.append(argv)
                raise AssertionError('dry-run must not execute a recovery child')

            def down_probe(item, _context):
                return {'status': 'down', 'detail': 'fixture-down'}

            receipt = self.run_recovery(
                state, [alpha], down_probe, runner=forbidden_runner, dry_run=True,
            )

            self.assertEqual('DRY_RUN', receipt['status'])
            self.assertEqual(list(PBR.DAG), [row['name'] for row in receipt['stages']])
            self.assertEqual('WOULD_RECOVER', receipt['services']['alpha']['status'])
            self.assertEqual('dry-run-no-mutation', receipt['services']['alpha']['action'])
            self.assertEqual([], calls)
            self.assertTrue((state / 'latest.json').is_file())
            written = json.loads((state / 'latest.json').read_text(encoding='utf-8'))
            self.assertEqual(PBR.SCHEMA, written['schemaVersion'])
            self.assertEqual(123456789, written['bootId'])
            self.assertFalse((state / 'boot-state.json').exists(), 'dry-run must not persist retry state')
            self.assertEqual({'latest.json', 'recover.lock'}, {path.name for path in state.iterdir()})

    def test_attach_if_alive_never_invokes_recovery_or_consumes_retry_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state'
            alpha = spec('alpha')
            calls = []

            def forbidden_runner(argv, timeout, cwd):
                calls.append(argv)
                raise AssertionError('healthy service must be attached, not relaunched')

            def healthy_probe(item, _context):
                return {'status': 'healthy', 'detail': 'fixture-healthy'}

            receipt = self.run_recovery(state, [alpha], healthy_probe, runner=forbidden_runner)

            self.assertEqual('DONE', receipt['status'])
            row = receipt['services']['alpha']
            self.assertEqual('ATTACHED', row['status'])
            self.assertEqual('attach-if-alive', row['action'])
            self.assertEqual([], calls)
            if (ROOT / 'scripts' / 'post_boot_restart_guard.py').is_file():
                guard_state = json.loads((Path(state) / 'restart-guard-state.json').read_text(encoding='utf-8'))
                self.assertEqual([], guard_state['services']['alpha']['restartEvents'])
                self.assertEqual('post_boot_restart_guard.py', receipt['retryPolicy']['integration'])
            else:
                store = json.loads((Path(state) / 'boot-state.json').read_text(encoding='utf-8'))
                self.assertEqual([], store['services']['alpha']['attempts'])
                self.assertEqual('internal-boot-state-fallback', receipt['retryPolicy']['integration'])

    def test_network_and_auth_gates_run_before_dependent_service_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state'
            net = spec('needs-network', requires_network=True)
            authd = spec('needs-auth', recovery='desktop-main', requires_auth=True, ports=(45902,))
            calls = []

            def forbidden_runner(argv, timeout, cwd):
                calls.append(argv)
                raise AssertionError('gated service must not start')

            def down_probe(item, _context):
                return {'status': 'down', 'detail': 'fixture-down'}

            receipt = self.run_recovery(
                state, [net, authd], down_probe, runner=forbidden_runner,
                network={'status': 'down', 'reason': 'fixture'},
                auth={'status': 'reauth_required', 'reason': 'fixture'},
            )

            self.assertEqual('GATED_NETWORK', receipt['services']['needs-network']['status'])
            self.assertEqual('GATED_AUTH', receipt['services']['needs-auth']['status'])
            self.assertEqual('condition-gate', receipt['services']['needs-network']['action'])
            self.assertEqual([], calls)

    def test_fatal_hold_isolated_to_failed_service_and_preserved_across_boot(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state'
            alpha = spec('alpha', recovery='desktop-proxy')
            beta = spec('beta', recovery='desktop-main', ports=(45902,))
            healthy = {'alpha': False, 'beta': False}
            calls = []

            def runner(argv, timeout, cwd):
                calls.append(list(argv))
                if 'proxy' in argv:
                    return completed(argv, 2, stderr='HTTP 401 unauthorized')
                if 'main' in argv:
                    healthy['beta'] = True
                    return completed(argv, 0)
                raise AssertionError('unexpected argv %r' % argv)

            def probe(item, _context):
                return {'status': 'healthy' if healthy[item.name] else 'down', 'detail': 'fixture'}

            first = self.run_recovery(state, [alpha, beta], probe, runner=runner, boot_id=1001)

            self.assertEqual('HELD', first['services']['alpha']['status'])
            self.assertEqual('401', first['services']['alpha']['reason'])
            self.assertEqual('RECOVERED', first['services']['beta']['status'])
            self.assertEqual(2, len(calls), 'each distinct canonical recovery lane runs once')

            calls.clear()
            second = self.run_recovery(state, [alpha, beta], probe, runner=runner, boot_id=1001)
            self.assertEqual('HELD', second['services']['alpha']['status'])
            self.assertEqual('ATTACHED', second['services']['beta']['status'])
            self.assertEqual([], calls, 'held fatal service must not be retried in the same boot')

            third = self.run_recovery(state, [alpha, beta], probe, runner=runner, boot_id=2002)
            self.assertEqual('HELD', third['services']['alpha']['status'])
            self.assertEqual([], calls, 'fatal auth hold is preserved across the boot boundary')

    def test_bounded_retry_latches_and_new_boot_resets_only_nonfatal_hold(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state'
            alpha = spec('alpha')
            calls = []

            def runner(argv, timeout, cwd):
                calls.append(list(argv))
                return completed(argv, 2, stderr='ordinary launch failure')

            def down_probe(item, _context):
                return {'status': 'down', 'detail': 'fixture-down'}

            first = self.run_recovery(state, [alpha], down_probe, runner=runner, boot_id=3003)
            second = self.run_recovery(state, [alpha], down_probe, runner=runner, boot_id=3003)
            third = self.run_recovery(state, [alpha], down_probe, runner=runner, boot_id=3003)

            self.assertEqual('FAILED', first['services']['alpha']['status'])
            self.assertEqual('FAILED', second['services']['alpha']['status'])
            self.assertEqual('HELD', third['services']['alpha']['status'])
            self.assertEqual('retry-exhausted', third['services']['alpha']['reason'])
            self.assertEqual(3, len(calls))

            calls.clear()
            fourth = self.run_recovery(state, [alpha], down_probe, runner=runner, boot_id=3003)
            self.assertEqual('HELD', fourth['services']['alpha']['status'])
            self.assertEqual([], calls)

            fifth = self.run_recovery(state, [alpha], down_probe, runner=runner, boot_id=4004)
            self.assertEqual('FAILED', fifth['services']['alpha']['status'])
            self.assertEqual(1, len(calls), 'new boot clears non-fatal retry-exhausted hold')

    def test_boot_state_migration_preserves_fatal_holds_but_clears_attempts(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PBR.RecoveryStore(tmp, 111)
            store.hold('fatal-service', '401', fatal=True)
            store.hold('transient-service', 'retry-exhausted', fatal=False)
            store.record_attempt('transient-service')
            store.save()

            migrated = PBR.RecoveryStore(tmp, 222)

            fatal = migrated.is_held('fatal-service')
            self.assertIsNotNone(fatal)
            self.assertTrue(fatal['fatal'])
            self.assertIsNone(migrated.is_held('transient-service'))
            self.assertEqual([], migrated.attempts('transient-service'))
            self.assertEqual(222, migrated.data['bootId'])

    def test_single_instance_lock_is_enforced_across_processes(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state'
            with PBR.single_instance_lock(state):
                code = (
                    'import sys;'
                    'sys.path.insert(0, r"%s");'
                    'import post_boot_recover as m;'
                    'raise SystemExit(m.main(["--state-dir", r"%s", "--dry-run", "--compact"]))'
                ) % (ROOT / 'scripts', state)
                child = subprocess.run(
                    [sys.executable, '-B', '-c', code],
                    capture_output=True, text=True, timeout=20, cwd=str(ROOT),
                )
            self.assertEqual(3, child.returncode, child.stdout + child.stderr)
            payload = json.loads(child.stdout.strip())
            self.assertEqual('ALREADY_RUNNING', payload['status'])
            self.assertEqual('single-instance-lock-held', payload['reason'])

    def test_hidden_child_creationflag_and_receipt_schema_are_stable(self):
        text = MODULE_PATH.read_text(encoding='utf-8')
        self.assertIn('CREATE_NO_WINDOW', text)
        self.assertIn('desktop_vibe_recovery.py', text)
        self.assertIn('check_and_autostart_services.ps1', text)
        if os.name == 'nt':
            self.assertTrue(PBR.hidden_creationflags() & getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000))
        with tempfile.TemporaryDirectory() as tmp:
            alpha = spec('alpha')
            receipt = self.run_recovery(
                tmp, [alpha], lambda item, context: 'healthy', dry_run=True,
            )
            self.assertEqual(PBR.SCHEMA, receipt['schemaVersion'])
            self.assertIn('retryPolicy', receipt)
            self.assertTrue(receipt['retryPolicy']['bootAware'])
            self.assertTrue(receipt['retryPolicy']['fatalHoldsPreservedAcrossBoot'])
            self.assertIn('resume', [row['name'] for row in receipt['stages']])

    def test_loads_enabled_tier1_and_tier2_dropins_only_and_recovers_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dropin_dir = base / 'configs' / 'startup.d'
            dropin_dir.mkdir(parents=True)
            (dropin_dir / '10-custom.json').write_text(json.dumps({
                'schema': 'post-boot-startup-dropin/v1',
                'services': [
                    {
                        'id': 'custom-tier2-tool',
                        'tier': 'tier2_high',
                        'phase': 'bridges',
                        'enabled': True,
                        'ports': [45955],
                        'command': ['scripts/fake_custom_tool.ps1', '-Daemon'],
                        'conditions': {'requiresNetwork': False, 'requiresAuth': False, 'windowless': True},
                        'retry': {'maxAttempts': 2, 'initialDelaySeconds': 1, 'maxDelaySeconds': 10, 'backoffMultiplier': 2, 'jitter': False},
                    },
                    {
                        'id': 'custom-tier3-ondemand',
                        'tier': 'tier3_on_demand',
                        'phase': 'services',
                        'enabled': True,
                        'ports': [45956],
                        'command': ['scripts/fake_ondemand.ps1'],
                        'conditions': {'requiresNetwork': False, 'requiresAuth': False, 'windowless': True},
                    },
                ],
            }), encoding='utf-8')
            fake_script = base / 'scripts' / 'fake_custom_tool.ps1'
            fake_script.parent.mkdir(parents=True)
            fake_script.write_text('# fixture\n', encoding='utf-8')

            loaded = PBR.load_manifest_dropins(base, PBR.default_specs())
            self.assertEqual(('custom-tier2-tool',), tuple(item.name for item in loaded))
            self.assertEqual('bridges', loaded[0].stage)
            self.assertEqual('dropin-command', loaded[0].recovery)
            argv, timeout, err = PBR.recovery_argv(loaded[0], base)
            self.assertIsNone(err)
            self.assertEqual(120, timeout)
            self.assertIn('-WindowStyle', argv)
            self.assertIn('Hidden', argv)
            self.assertIn(str(fake_script), argv)
            self.assertIn('-Daemon', argv)

    def test_multiple_dropins_launch_independently_and_429_exit0_latches_fatal_hold(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            state = base / 'state'
            dropin_dir = base / 'configs' / 'startup.d'
            dropin_dir.mkdir(parents=True)
            scripts_dir = base / 'scripts'
            scripts_dir.mkdir(parents=True)
            (scripts_dir / 'dropin_one.ps1').write_text('# one\n', encoding='utf-8')
            (scripts_dir / 'dropin_two.ps1').write_text('# two\n', encoding='utf-8')
            (dropin_dir / '20-two.json').write_text(json.dumps({
                'schema': 'post-boot-startup-dropin/v1',
                'services': [
                    {
                        'id': 'dropin-one',
                        'tier': 'tier2_high',
                        'phase': 'services',
                        'enabled': True,
                        'ports': [45961],
                        'command': ['scripts/dropin_one.ps1'],
                        'conditions': {'requiresNetwork': False, 'requiresAuth': False, 'windowless': True},
                    },
                    {
                        'id': 'dropin-two',
                        'tier': 'tier2_high',
                        'phase': 'services',
                        'enabled': True,
                        'ports': [45962],
                        'command': ['scripts/dropin_two.ps1'],
                        'conditions': {'requiresNetwork': False, 'requiresAuth': False, 'windowless': True},
                    },
                ],
            }), encoding='utf-8')
            loaded = PBR.load_manifest_dropins(base, ())
            self.assertEqual(('dropin-one', 'dropin-two'), tuple(item.name for item in loaded))

            calls = []
            healthy = {'dropin-one': False, 'dropin-two': False}

            def runner(argv, timeout, cwd):
                joined = ' '.join(argv)
                calls.append(joined)
                if 'dropin_one.ps1' in joined:
                    healthy['dropin-one'] = True
                    return completed(argv, 0)
                if 'dropin_two.ps1' in joined:
                    return completed(argv, 0, stderr='HTTP 429 rate limited')
                raise AssertionError('unexpected argv %r' % argv)

            def probe(item, _context):
                return {'status': 'healthy' if healthy[item.name] else 'down', 'detail': 'fixture'}

            first = self.run_recovery(state, loaded, probe, runner=runner, boot_id=777, root=base)
            self.assertEqual(2, len(calls))
            self.assertEqual('RECOVERED', first['services']['dropin-one']['status'])
            self.assertEqual('HELD', first['services']['dropin-two']['status'])
            self.assertEqual('fatal-hold', first['services']['dropin-two']['action'])

            calls.clear()
            second = self.run_recovery(state, loaded, probe, runner=runner, boot_id=777, root=base)
            self.assertEqual([], calls)
            self.assertEqual('HELD', second['services']['dropin-two']['status'])

        default_names = {item.name for item in PBR.default_specs()}
        self.assertIn('ollama-embed-11435', default_names)
        self.assertNotIn('ollama-llm-11434', default_names)

    def test_post_boot_dropins_load_before_startup_and_on_demand_requires_targeting(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            post_dir = base / 'configs' / 'post-boot.d'
            startup_dir = base / 'configs' / 'startup.d'
            post_dir.mkdir(parents=True)
            startup_dir.mkdir(parents=True)
            script = base / 'scripts' / 'fixture.ps1'
            script.parent.mkdir(parents=True)
            script.write_text('# fixture\n', encoding='utf-8')

            def service(service_id, tier, port, policy=''):
                return {
                    'id': service_id,
                    'tier': tier,
                    'phase': 'services',
                    'enabled': True,
                    'startPolicy': policy,
                    'ports': [port],
                    'command': ['scripts/fixture.ps1'],
                    'conditions': {'requiresNetwork': False, 'requiresAuth': False, 'windowless': True},
                }

            def write_dropin(directory, name, services):
                (directory / name).write_text(json.dumps({
                    'schema': 'post-boot-startup-dropin/v1',
                    'services': services,
                }), encoding='utf-8')

            write_dropin(post_dir, 'zz-post.json', [service('postboot-first', 'tier2_high', 45971)])
            write_dropin(startup_dir, 'aa-startup.json', [
                service('startup-second', 'tier1_critical', 45972),
                service('ondemand-tier3', 'tier3_on_demand', 45973),
                service('ondemand-policy', 'tier2_high', 45974, policy='on-demand'),
            ])

            loaded = PBR.load_manifest_dropins(base, ())
            self.assertEqual(('postboot-first', 'startup-second'), tuple(item.name for item in loaded))
            targeted = PBR.load_manifest_dropins(
                base, (), selected_services={'ondemand-tier3', 'ondemand-policy'},
            )
            self.assertEqual({'ondemand-tier3', 'ondemand-policy'}, {item.name for item in targeted})

    def test_watchdog_backoff_waits_without_retry_burn_and_manual_stop_is_not_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state'
            alpha = spec('alpha')
            calls = []
            now = datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)

            def clock():
                return now

            def runner(argv, timeout, cwd):
                calls.append(list(argv))
                return completed(argv, 2, stderr='ordinary launch failure')

            def down_probe(item, _context):
                return {'status': 'down', 'detail': 'fixture-down'}

            first = self.run_recovery(
                state, [alpha], down_probe, runner=runner, boot_id=5100,
                watchdog_tick=True, clock=clock,
            )
            self.assertEqual('FAILED', first['services']['alpha']['status'])
            self.assertEqual(1, len(calls))

            second = self.run_recovery(
                state, [alpha], down_probe, runner=runner, boot_id=5100,
                watchdog_tick=True, clock=clock,
            )
            row = second['services']['alpha']
            self.assertEqual('BACKOFF_WAIT', row['status'])
            self.assertEqual('backoff-wait', row['action'])
            self.assertEqual(1, len(calls), 'BACKOFF_WAIT must not consume retry budget')
            self.assertGreaterEqual(row.get('retryAfterSeconds', 0), 1)

            now = now + timedelta(seconds=20)
            third = self.run_recovery(
                state, [alpha], down_probe, runner=runner, boot_id=5100,
                watchdog_tick=True, clock=clock,
            )
            self.assertEqual('FAILED', third['services']['alpha']['status'])
            self.assertEqual(2, len(calls))

        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state'
            alpha = spec('alpha')
            calls = []
            down_probe = lambda item, _context: {'status': 'down', 'detail': 'fixture-down'}
            self.run_recovery(state, [alpha], down_probe, runner=lambda argv, timeout, cwd: completed(argv, 2), boot_id=5200)
            store = PBR.RecoveryStore(state, 5200)
            retry = PBR.create_retry_controller(ROOT, state, 5200, store)
            hold = retry.mark_manual_stop('alpha')
            retry.save()
            self.assertIsInstance(hold, dict)

            receipt = self.run_recovery(
                state, [alpha], down_probe,
                runner=lambda argv, timeout, cwd: calls.append(argv) or completed(argv),
                boot_id=5200, watchdog_tick=True,
            )
            row = receipt['services']['alpha']
            self.assertEqual('MANUAL_STOPPED', row['status'])
            self.assertEqual('manual-stop', row['action'])
            self.assertEqual([], calls)
            retry = PBR.create_retry_controller(ROOT, state, 5200, PBR.RecoveryStore(state, 5200))
            self.assertTrue(retry.clear_manual_stop('alpha'))

    def test_telegram_bridge_http_429_hold_is_fatal_and_never_auto_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            run_dir = base / 'store' / 'run'
            run_dir.mkdir(parents=True)
            (run_dir / 'bridge-hold.json').write_text(json.dumps({
                'reason': 'http_429',
                'kind': 'fatal',
                'utc': '2026-12-02T00:00:00Z',
            }), encoding='utf-8')
            old = os.environ.get('GROK_TELEGRAM_STORE_DIR')
            os.environ['GROK_TELEGRAM_STORE_DIR'] = str(base / 'store')
            try:
                bridge = spec('telegram-fixture', stage='bridges', kind='telegram', recovery='telegram-recovery', ports=())
                calls = []
                receipt = self.run_recovery(
                    base / 'state', [bridge], lambda item, _context: {'status': 'down'},
                    runner=lambda argv, timeout, cwd: calls.append(argv) or completed(argv),
                    boot_id=5300,
                )
                row = receipt['bridges']['telegram-fixture']
                self.assertEqual('HELD', row['status'])
                self.assertEqual('fatal-hold', row['action'])
                self.assertEqual('HOLD_FATAL', row['guardStatus'])
                self.assertEqual('http_429', row['reason'])
                self.assertEqual([], calls, 'http_429 fatal hold must never auto-retry')
            finally:
                if old is None:
                    os.environ.pop('GROK_TELEGRAM_STORE_DIR', None)
                else:
                    os.environ['GROK_TELEGRAM_STORE_DIR'] = old

    def test_devin_sub_ticker_probes_runtime_pid_and_recovers_with_ensure_ticker(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ticker_root = base / 'devin-sub'
            ticker_root.mkdir()
            (ticker_root / 'devin_sub.py').write_text('def ensure_ticker():\n    return 4321\n', encoding='utf-8')
            (ticker_root / 'tick-runtime.json').write_text(json.dumps({'pid': 4321}), encoding='utf-8')
            old = os.environ.get('DEVIN_SUB_ROOT')
            os.environ['DEVIN_SUB_ROOT'] = str(ticker_root)
            try:
                alive = {'value': False}
                calls = []
                ticker = spec(
                    'devin-sub-ticker', stage='bridges', kind='devin-sub-ticker',
                    recovery='devin-sub-ticker', requires_network=True, requires_auth=True, ports=(),
                )

                def runner(argv, timeout, cwd):
                    calls.append((list(argv), str(cwd)))
                    alive['value'] = True
                    return completed(argv, 0, stdout='4321\n')

                receipt = self.run_recovery(
                    base / 'state', [ticker], lambda item, _context: None,
                    runner=runner, boot_id=5400, root=base,
                    pid_probe=lambda pid: alive['value'],
                )
                row = receipt['bridges']['devin-sub-ticker']
                self.assertEqual('RECOVERED', row['status'])
                self.assertEqual(1, len(calls))
                self.assertIn('ensure_ticker()', ' '.join(calls[0][0]))
                self.assertEqual(str(ticker_root), calls[0][1])
            finally:
                if old is None:
                    os.environ.pop('DEVIN_SUB_ROOT', None)
                else:
                    os.environ['DEVIN_SUB_ROOT'] = old

    def test_network_reconnect_is_tracked_and_optional_checkpoints_are_included(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            scripts = base / 'scripts'
            scripts.mkdir()
            (scripts / 'post_boot_checkpoint_resume.py').write_text(
                'def collect_resumable_checkpoints(root):\n'
                '    return [{"id":"cp-1","status":"resumable","resumable":True}]\n',
                encoding='utf-8',
            )
            state = base / 'state'
            alpha = spec('alpha')
            probe = lambda item, _context: {'status': 'healthy'}
            network = {'status': 'down', 'reason': 'fixture-down'}
            self.run_recovery(state, [alpha], probe, boot_id=5500, root=base, network=network)
            stored = json.loads((state / 'boot-state.json').read_text(encoding='utf-8'))
            self.assertEqual('down', stored['lastNetworkStatus'])

            network['status'] = 'up'
            receipt = self.run_recovery(state, [alpha], probe, boot_id=5500, root=base, network=network)
            network_stage = next(row for row in receipt['stages'] if row['name'] == 'network_auth')
            resume_stage = next(row for row in receipt['stages'] if row['name'] == 'resume')
            self.assertEqual('down', network_stage['detail']['previousNetworkStatus'])
            self.assertTrue(network_stage['detail']['networkReconnected'])
            self.assertEqual('up', json.loads((state / 'boot-state.json').read_text(encoding='utf-8'))['lastNetworkStatus'])
            self.assertEqual([{'id': 'cp-1', 'status': 'resumable', 'resumable': True}], resume_stage['detail']['resumableCheckpoints'])

    def test_cli_flags_and_default_ticker_spec_are_present(self):
        text = MODULE_PATH.read_text(encoding='utf-8')
        for flag in ('--watchdog-tick', '--service', '--mark-manual-stop', '--clear-manual-stop'):
            self.assertIn(flag, text)
        self.assertIn('devin-sub-ticker', {item.name for item in PBR.default_specs()})


if __name__ == '__main__':
    unittest.main()
