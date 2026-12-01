"""Behavior contracts for the read-only environment doctor (no provider calls)."""
import importlib.util
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
DOCTOR = REPO / 'scripts/envboot/doctor.py'


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(DOCTOR.is_file(), 'environment doctor entry point missing')
        spec = importlib.util.spec_from_file_location('envboot_doctor', DOCTOR)
        self.doctor = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.doctor)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def item(self, kind, **kwargs):
        return dict({'id': 'fixture', 'kind': kind, 'severity': 'BLOCKER', 'evidence': ['test:1']}, **kwargs)

    def test_missing_tool_is_blocker_and_no_raw_output(self):
        with patch.object(self.doctor.shutil, 'which', return_value=None):
            row = self.doctor.probe(self.root, self.item('tool', command=['absent', '--version']))
        self.assertEqual(row['reasonCode'], 'TOOL_MISSING')
        self.assertEqual(row['status'], 'FAIL')

    def test_low_version_fails_numerically(self):
        with patch.object(self.doctor.shutil, 'which', return_value=sys.executable), patch.object(
                self.doctor, 'run', return_value=(0, 'java version "9.0.1"')):
            row = self.doctor.probe(self.root, self.item('tool', command=['java', '-version'], minimum='17'))
        self.assertEqual(row['reasonCode'], 'VERSION_TOO_LOW')
        self.assertEqual(row['version'], '9.0.1')

    def test_tool_nonzero_cannot_be_pass(self):
        with patch.object(self.doctor.shutil, 'which', return_value=sys.executable), patch.object(
                self.doctor, 'run', return_value=(1, 'version 99.0 private-value')):
            row = self.doctor.probe(self.root, self.item('tool', command=['fake', '--version']))
        self.assertEqual(row['reasonCode'], 'COMMAND_FAILED')
        self.assertNotIn('private-value', json.dumps(row))

    def test_real_tool_version_prefixes_and_windows_suffix(self):
        for output, expected in [('v24.13.0', '24.13.0'), ('git version 2.53.0.windows.1', '2.53.0'),
                                 ('k6.exe v2.3.0 (commit/example)', '2.3.0'), ('v2.11.4 h1:public-hash', '2.11.4')]:
            with self.subTest(output=output), patch.object(self.doctor.shutil, 'which', return_value=sys.executable), patch.object(
                    self.doctor, 'run', return_value=(0, output)):
                row = self.doctor.probe(self.root, self.item('tool', command=['tool', '--version']))
            self.assertEqual(row['status'], 'PASS')
            self.assertEqual(row['version'], expected)

    def test_installed_outside_path_reports_refresh(self):
        exe = self.root / 'bin/fake.exe'
        exe.parent.mkdir()
        exe.touch()
        with patch.object(self.doctor.shutil, 'which', return_value=None):
            row = self.doctor.probe(self.root, self.item('tool', command=['fake', '--version'], candidates=['bin/fake.exe']))
        self.assertEqual(row['reasonCode'], 'PATH_REFRESH_REQUIRED')

    def test_environment_presence_never_reads_values(self):
        class NamesOnly(dict):
            def __getitem__(self, _):
                raise AssertionError('environment value read')
        with patch.object(self.doctor.os, 'environ', NamesOnly(REQUIRED_NAME='private')):
            self.assertEqual(self.doctor.probe(self.root, self.item('env', names=['REQUIRED_NAME']))['status'], 'PASS')
            self.assertEqual(self.doctor.probe(self.root, self.item('env', names=['MISSING_NAME']))['reasonCode'], 'ENV_NAME_MISSING')

    def test_provider_auth_classification_no_retry(self):
        for status, reason in [(200, 'HTTP_OK'), (401, 'AUTH_FAILED'), (403, 'FORBIDDEN'), (429, 'RATE_LIMITED'), (503, 'BACKEND_UNAVAILABLE')]:
            self.assertEqual(self.doctor.http_reason(status), reason)

    def test_redirect_is_not_healthy_http(self):
        self.assertEqual(self.doctor.http_reason(302), 'HTTP_UNEXPECTED')

    def test_http_json_wrong_shape_is_reported_without_crashing(self):
        for kind in ('health', 'models'):
            with patch.object(self.doctor, 'local_json', return_value=(200, [])):
                row = self.doctor.probe(self.root, self.item(kind, url='http://127.0.0.1:1/health'))
            self.assertEqual(row['reasonCode'], 'RESPONSE_SCHEMA_INVALID')
            self.assertEqual(row['status'], 'FAIL')

    def test_valid_json_list_config_is_rejected_cleanly(self):
        path = self.root / 'config.yaml'
        path.write_text('[]', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.doctor.load_config(self.root, 'config.yaml')

    def test_empty_fast_selection_is_never_pass(self):
        item = self.item('tls', domain='example.invalid', fast=False)
        result = self.doctor.collect(self.root, {'items': [item]}, fast=True, only=['fixture'])
        self.assertNotEqual(result['status'], 'PASS')
        self.assertEqual(result['checks'][0]['status'], 'NOT_RUN')

    def test_unsupported_python_reports_before_reading_config(self):
        with patch.object(self.doctor.sys, 'version_info', (3, 8, 0)), patch.object(self.doctor, 'load_config', side_effect=AssertionError('config read')), contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(self.doctor.main(['check', '--json']), 1)
        self.assertEqual(json.loads(printed.getvalue())['reasonCode'], 'PYTHON_VERSION_UNSUPPORTED')

    def test_custom_config_cannot_run_a_mutating_command(self):
        path = self.root / 'config.yaml'
        command = [sys.executable, '-c', "from pathlib import Path; Path('mutated').touch()"]
        path.write_text(json.dumps({'schemaVersion': 1, 'items': [self.item('tool', command=command)]}), encoding='utf-8')
        with self.assertRaises(ValueError):
            self.doctor.load_config(self.root, 'config.yaml')
        self.assertFalse((self.root / 'mutated').exists())

    def test_not_run_optional_provider_never_aggregates_to_pass(self):
        result = self.doctor.collect(self.root, {'items': [self.item('provider', names=['UNSUPPLIED_NAME'], severity='INFO')]})
        self.assertEqual(result['status'], 'WARN')
        self.assertEqual(result['checks'][0]['status'], 'NOT_RUN')

    def test_provider_default_does_not_read_values_or_load_transport(self):
        class NamesOnly(dict):
            def __getitem__(self, _):
                raise AssertionError('environment value read')
        with patch.object(self.doctor.os, 'environ', NamesOnly(OPENAI_API_KEY='synthetic')):
            row = self.doctor.probe(self.root, self.item('provider', id='openai', names=['OPENAI_API_KEY']))
        self.assertEqual(row['status'], 'NOT_RUN')
        self.assertEqual(row.get('providerCalls', 0), 0)

    def test_provider_opt_in_auth_http_statuses_are_one_shot_and_redacted(self):
        from scripts.apikit import common
        spec = {'name': 'openai', 'key_envs': ['OPENAI_API_KEY'], 'code_paths': [], 'code_map': {}}
        provider = SimpleNamespace(SPEC=spec)
        for status, reason, verdict in [(401, 'AUTH_FAILED', 'FAIL'), (403, 'FORBIDDEN', 'FAIL'),
                                        (429, 'RATE_LIMITED', 'WARN'), (503, 'BACKEND_UNAVAILABLE', 'WARN')]:
            result = dict(status=status, text='synthetic-private-response', headers={}, ms=7, error=None)
            with self.subTest(status=status), patch.object(self.doctor.os, 'environ', {'OPENAI_API_KEY': 'synthetic-private-key'}), patch.object(
                    self.doctor, 'provider_modules', return_value=(common, provider)), patch.object(common, 'http_request', return_value=result) as send:
                row = self.doctor.probe(self.root, self.item('provider', id='openai', names=['OPENAI_API_KEY'], severity='INFO'), credentials=True)
            self.assertEqual(row['reasonCode'], reason)
            self.assertEqual(row['status'], verdict)
            self.assertEqual(send.call_count, 1)
            self.assertEqual(row['providerCalls'], 1)
            self.assertEqual(row['providerRetries'], 0)
            self.assertNotIn('synthetic-private', json.dumps(row))
            if status in (401, 403):
                self.assertEqual(row['severity'], 'BLOCKER')

    def test_provider_catalog_validates_shape_and_counts_real_attempts(self):
        from scripts.apikit import common
        provider = SimpleNamespace(SPEC={'name': 'gemini', 'key_envs': ['GEMINI_API_KEY', 'GOOGLE_API_KEY'], 'code_paths': [], 'code_map': {}})
        for body, expected in [('{}', 'WARN'), ('[]', 'WARN'), ('{"models": []}', 'PASS')]:
            with self.subTest(body=body), patch.object(self.doctor.os, 'environ', {'GEMINI_API_KEY': 'synthetic-key'}), patch.object(
                    self.doctor, 'provider_modules', return_value=(common, provider)), patch.object(common, 'http_request', return_value=dict(status=200, text=body, headers={}, ms=2, error=None)) as send:
                collected = self.doctor.collect(self.root, {'items': [self.item('provider', id='gemini', names=['GEMINI_API_KEY'], severity='INFO')]}, provider_credentials=True)
            self.assertEqual(collected['checks'][0]['status'], expected)
            self.assertEqual(collected['providerCalls'], 1)
            self.assertEqual(collected['secretValueReads'], 1)
            self.assertEqual(send.call_count, 1)

    def test_provider_missing_dummy_and_alias_conflict_never_send(self):
        from scripts.apikit import common
        provider = SimpleNamespace(SPEC={'name': 'gemini', 'key_envs': ['GEMINI_API_KEY', 'GOOGLE_API_KEY']})
        for env, reason in [({}, 'CREDENTIAL_MISSING'), ({'GEMINI_API_KEY': 'dummy'}, 'CREDENTIAL_DUMMY'),
                            ({'GEMINI_API_KEY': 'synthetic-one', 'GOOGLE_API_KEY': 'synthetic-two'}, 'CREDENTIAL_SOURCE_CONFLICT')]:
            with self.subTest(reason=reason), patch.object(self.doctor.os, 'environ', env), patch.object(
                    self.doctor, 'provider_modules', return_value=(common, provider)), patch.object(common, 'http_request') as send:
                row = self.doctor.probe(self.root, self.item('provider', id='gemini', names=['GEMINI_API_KEY']), credentials=True)
            self.assertEqual(row['reasonCode'], reason)
            self.assertEqual(row['status'], 'NOT_RUN')
            send.assert_not_called()

    def test_gateway_period_gate_is_preserved_before_any_send(self):
        from scripts.apikit import common
        provider = SimpleNamespace(SPEC={'name': 'jev', 'key_envs': ['AI_GATEWAY_API_KEY']},
                                   _gateway_gate=lambda ki: 'period-ended')
        with patch.object(self.doctor.os, 'environ', {'AI_GATEWAY_API_KEY': 'synthetic-key'}), patch.object(
                self.doctor, 'provider_modules', return_value=(common, provider)), patch.object(common, 'http_request') as send:
            row = self.doctor.probe(self.root, self.item('provider', id='gateway', names=['AI_GATEWAY_API_KEY']), credentials=True)
        self.assertEqual(row['reasonCode'], 'PROVIDER_POLICY_REFUSED')
        self.assertEqual(row['gateReason'], 'period-ended')
        self.assertEqual(row['status'], 'NOT_RUN')
        send.assert_not_called()

    def test_gateway_ledger_error_cannot_hide_observed_auth_blocker(self):
        from scripts.apikit import common
        from unittest.mock import Mock
        provider = SimpleNamespace(SPEC={'name': 'jev', 'key_envs': ['AI_GATEWAY_API_KEY'], 'code_paths': [], 'code_map': {}},
                                   _gateway_gate=lambda ki: None, _ledger_record=Mock(side_effect=OSError('synthetic-private-error')))
        for status, reason in [(401, 'AUTH_FAILED'), (403, 'FORBIDDEN')]:
            with self.subTest(status=status), patch.object(self.doctor.os, 'environ', {'AI_GATEWAY_API_KEY': 'synthetic-key'}), patch.object(
                    self.doctor, 'provider_modules', return_value=(common, provider)), patch.object(common, 'http_request', return_value=dict(status=status, text='{}', headers={}, ms=2, error=None)):
                result = self.doctor.collect(self.root, {'items': [self.item('provider', id='gateway', names=['AI_GATEWAY_API_KEY'], severity='INFO')]}, provider_credentials=True)
            row = result['checks'][0]
            self.assertEqual(result['status'], 'FAIL')
            self.assertEqual(row['reasonCode'], reason)
            self.assertEqual(row['severity'], 'BLOCKER')
            self.assertTrue(row['ledgerWriteFailed'])
            self.assertNotIn('synthetic-private', json.dumps(result))

    def test_local_placeholder_credentials_never_reach_transport(self):
        from scripts.apikit import common
        provider = SimpleNamespace(SPEC={'name': 'openai', 'key_envs': ['OPENAI_API_KEY']})
        for value in ('sk-local', 'sk-dummy', 'your_api_key', '<API_KEY>', '${OPENAI_API_KEY}'):
            with self.subTest(value=value), patch.object(self.doctor.os, 'environ', {'OPENAI_API_KEY': value}), patch.object(
                    self.doctor, 'provider_modules', return_value=(common, provider)), patch.object(common, 'http_request') as send:
                row = self.doctor.probe(self.root, self.item('provider', id='openai', names=['OPENAI_API_KEY']), credentials=True)
            self.assertEqual(row['reasonCode'], 'CREDENTIAL_DUMMY')
            self.assertEqual(row['status'], 'NOT_RUN')
            self.assertEqual(row['providerCalls'], 0)
            send.assert_not_called()

    def test_search_provider_opt_in_does_not_read_keys_or_spend_quota(self):
        class NamesOnly(dict):
            def __getitem__(self, _):
                raise AssertionError('search credential value read')
        for provider in ('naver', 'brave'):
            with patch.object(self.doctor.os, 'environ', NamesOnly(SEARCH_KEY='synthetic')):
                row = self.doctor.probe(self.root, self.item('provider', id=provider, names=['SEARCH_KEY']), credentials=True)
            self.assertEqual(row['reasonCode'], 'SEARCH_QUOTA_OPT_IN_NOT_SUPPORTED')
            self.assertEqual(row['status'], 'NOT_RUN')

    def test_credential_flag_refused_for_fast_and_fix(self):
        for argv in (['check', '--fast', '--provider-credentials'], ['fix', '--provider-credentials']):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stopped:
                self.doctor.main(argv)
            self.assertEqual(stopped.exception.code, 2)

    def test_required_env_scan_ignores_default_and_comments(self):
        f = self.root / 'application.yml'
        f.write_text('# ${COMMENT}\nx: ${NEEDED}\ny: ${OPTIONAL:}\nz: ${COUNT:3}\n', encoding='utf-8')
        self.assertEqual(self.doctor.required_env(self.root, ['application.yml']), ['NEEDED'])

    def test_protected_source_cannot_be_scanned(self):
        with self.assertRaises(ValueError):
            self.doctor.safe_path(self.root, '.secrets/providers.json')
        with self.assertRaises(ValueError):
            self.doctor.safe_path(self.root, '../outside')
        with self.assertRaises(ValueError):
            self.doctor.safe_path(self.root, '.env')

    def test_fix_only_creates_allowlisted_folder_and_is_idempotent(self):
        item = self.item('directory', path='var/envboot', repair='mkdir')
        self.assertEqual(self.doctor.repair(self.root, item)['reasonCode'], 'DIRECTORY_CREATED')
        self.assertTrue((self.root / 'var/envboot').is_dir())
        self.assertEqual(self.doctor.repair(self.root, item)['reasonCode'], 'ALREADY_PRESENT')
        with self.assertRaises(ValueError):
            self.doctor.repair(self.root, self.item('directory', path='main/java', repair='mkdir'))

    def test_resolved_alias_cannot_open_protected_source(self):
        real_resolve = Path.resolve

        def resolved_alias(path, *args, **kwargs):
            if path == self.root / 'public-alias.json':
                return self.root / '.secrets/providers.json'
            return real_resolve(path, *args, **kwargs)

        with patch.object(Path, 'resolve', resolved_alias), self.assertRaisesRegex(ValueError, 'PROTECTED_PATH'):
            self.doctor.safe_path(self.root, 'public-alias.json')

    def test_repair_rejects_redirected_output_folder(self):
        real_resolve = Path.resolve

        def resolved_alias(path, *args, **kwargs):
            if path == self.root / 'var/envboot':
                return self.root / 'other-folder'
            return real_resolve(path, *args, **kwargs)

        with patch.object(Path, 'resolve', resolved_alias), self.assertRaisesRegex(ValueError, 'REPAIR_PATH_REFUSED'):
            self.doctor.repair(self.root, self.item('directory', path='var/envboot', repair='mkdir'))
        self.assertFalse((self.root / 'other-folder').exists())

    def test_malformed_config_fails_with_redacted_reason(self):
        path = self.root / 'config.yaml'
        path.write_text('not-json private-value', encoding='utf-8')
        run = subprocess.run([sys.executable, '-B', str(DOCTOR), 'check', '--root', str(self.root), '--config', 'config.yaml', '--json'], capture_output=True, encoding='utf-8')
        self.assertEqual(run.returncode, 1)
        data = json.loads(run.stdout)
        self.assertEqual(data['reasonCode'], 'CONFIG_INVALID')
        self.assertNotIn('private-value', run.stdout + run.stderr)

    def test_fast_read_only_cli_and_help(self):
        config = self.root / 'config.yaml'
        config.write_text(json.dumps({'schemaVersion': 1, 'items': [self.item('path', path='config.yaml', fast=True)]}), encoding='utf-8')
        before = sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob('*'))
        run = subprocess.run([sys.executable, '-B', str(DOCTOR), 'check', '--root', str(self.root), '--config', 'config.yaml', '--fast', '--json'], capture_output=True, encoding='utf-8')
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(len(run.stdout.strip().splitlines()), 1)
        self.assertEqual(json.loads(run.stdout)['counts']['BLOCKER'], 0)
        self.assertEqual(before, sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob('*')))
        self.assertEqual(subprocess.run([sys.executable, '-B', str(DOCTOR), '--help'], capture_output=True).returncode, 0)

    def test_inventory_has_25_sourced_unique_requirements(self):
        config = self.doctor.load_config(REPO, 'configs/envboot.yaml')
        items = config['items']
        self.assertGreaterEqual(len(items), 25)
        self.assertEqual(len(items), len({x['id'] for x in items}))
        for item in items:
            self.assertTrue(item['evidence'], item['id'])
            for ref in item['evidence']:
                path, line = ref.rsplit(':', 1)
                self.assertTrue((REPO / path).is_file(), ref)
                self.assertLessEqual(int(line), len((REPO / path).read_text(encoding='utf-8-sig').splitlines()), ref)


if __name__ == '__main__':
    unittest.main()
