import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / 'scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import startup_manifest

SCHEMA_PATH = ROOT / 'data' / 'agent-handoff' / 'post-boot-20261127' / 'staged_configs' / 'startup.schema.json'


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as handle:
        json.dump(payload, handle, indent=2)


def service(service_id, tier='tier1_critical', phase='services', **overrides):
    row = {'id': service_id, 'tier': tier}
    if phase is not None:
        row['phase'] = phase
    row.update(overrides)
    return row


class TestPostBoot01Manifest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.config_dir = self.base / 'configs'
        self.dropin_dir = self.config_dir / 'startup.d'
        self.dropin_dir.mkdir(parents=True)

    def write_master(self, services, **overrides):
        payload = {
            'schema': startup_manifest.MANIFEST_SCHEMA,
            'version': 'test',
            'services': services,
        }
        payload.update(overrides)
        write_json(self.config_dir / 'startup.json', payload)
        return payload

    def write_dropin(self, name, payload):
        path = self.dropin_dir / name
        write_json(path, payload)
        return path

    def errors(self):
        return startup_manifest.validate_manifest(self.config_dir)

    def assert_has_error(self, needle):
        errors = self.errors()
        self.assertTrue(any(needle in error for error in errors), errors)

    def assert_load_fails(self, needle):
        with self.assertRaises(startup_manifest.StartupManifestError) as raised:
            startup_manifest.load_manifest(self.config_dir)
        self.assertTrue(any(needle in error for error in raised.exception.errors), raised.exception.errors)

    def test_schema_file_is_valid_json_and_covers_required_contract(self):
        schema = json.loads(SCHEMA_PATH.read_text(encoding='utf-8'))
        self.assertIn('2020-12', schema['$schema'])
        defs = schema['$defs']
        self.assertEqual(list(startup_manifest.TIERS), defs['tier']['enum'])
        self.assertEqual(list(startup_manifest.PHASES), defs['phase']['enum'])
        phase_prefix = schema['$defs']['masterManifest']['properties']['phases']['prefixItems']
        self.assertEqual(list(startup_manifest.PHASES), [row['const'] for row in phase_prefix])
        retry = defs['retry']['properties']
        self.assertEqual(1, retry['maxAttempts']['minimum'])
        self.assertEqual(10, retry['maxAttempts']['maximum'])
        self.assertEqual(60, retry['initialDelaySeconds']['maximum'])
        self.assertEqual(300, retry['maxDelaySeconds']['maximum'])
        self.assertEqual(5, retry['backoffMultiplier']['maximum'])
        conditions = defs['conditions']
        self.assertFalse(conditions['additionalProperties'])
        self.assertEqual({'requiresNetwork', 'requiresAuth', 'windowless'}, set(conditions['properties']))
        self.assertIn('masterManifest', defs)
        self.assertIn('dropInManifest', defs)

    def test_loads_master_and_dropins_in_deterministic_phase_dependency_order(self):
        self.write_master([
            service('net-check', phase='network_auth'),
            service('oauth', phase='network_auth', dependsOn=['net-check']),
            service(
                'rag-main',
                phase='services',
                dependsOn=['oauth'],
                ports=[18180, {'port': 18181, 'role': 'actuator'}],
                retry={'maxAttempts': 4, 'initialDelaySeconds': 2, 'maxDelaySeconds': 20, 'backoffMultiplier': 2.5, 'jitter': True},
                conditions={'requiresNetwork': True, 'requiresAuth': False, 'windowless': True},
                command=['pythonw.exe', '-B', 'scripts/post_boot_recover.py'],
            ),
        ])
        self.write_dropin('10-bridges.json', {
            'schema': startup_manifest.DROPIN_SCHEMA,
            'services': [service('telegram-bridge', tier='tier2_high', phase='bridges', dependsOn=['rag-main'])],
        })
        self.write_dropin('02-env.json', service('env-probe', phase='env'))

        manifest = startup_manifest.load_manifest(self.config_dir)

        self.assertEqual(['env-probe', 'net-check', 'oauth', 'rag-main', 'telegram-bridge'], list(manifest.execution_order))
        self.assertEqual(['env-probe', 'net-check', 'oauth', 'rag-main', 'telegram-bridge'], [row.id for row in manifest.ordered_services()])
        self.assertEqual(3, len(manifest.sources))
        self.assertTrue(manifest.sources[0].endswith('startup.json'))
        self.assertTrue(manifest.sources[1].endswith('02-env.json'))
        self.assertTrue(manifest.sources[2].endswith('10-bridges.json'))
        rag = manifest.service_map['rag-main']
        self.assertEqual((18180, 18181), tuple(port.port for port in rag.ports))
        self.assertEqual('actuator', rag.ports[1].role)
        self.assertEqual(4, rag.retry.max_attempts)
        self.assertEqual(2.0, rag.retry.initial_delay_seconds)
        self.assertEqual(20.0, rag.retry.max_delay_seconds)
        self.assertEqual(2.5, rag.retry.backoff_multiplier)
        self.assertTrue(rag.retry.jitter)
        self.assertTrue(rag.conditions.requires_network)
        self.assertFalse(rag.conditions.requires_auth)
        self.assertTrue(rag.conditions.windowless)
        self.assertTrue(manifest.service_map['env-probe'].conditions.windowless)

    def test_project_root_is_accepted_as_config_location(self):
        self.write_master([service('rag-main')])
        manifest = startup_manifest.load_manifest(self.base)
        self.assertEqual(['rag-main'], list(manifest.execution_order))

    def test_rejects_invalid_tier(self):
        self.write_master([service('bad-tier', tier='tier9_ultra')])
        self.assert_load_fails('tier must be one of')

    def test_rejects_invalid_phase(self):
        self.write_master([service('bad-phase', phase='boot')])
        self.assert_load_fails('phase must be one of')

    def test_rejects_noncanonical_phase_order(self):
        self.write_master(
            [service('rag-main')],
            phases=['services', 'env', 'network_auth', 'locks_ports', 'boot_id', 'bridges', 'health', 'resume'],
        )
        self.assert_load_fails('phases must exactly match canonical phase order')

    def test_rejects_unknown_dependency(self):
        self.write_master([service('rag-main', dependsOn=['missing-service'])])
        self.assert_load_fails("depends on unknown service 'missing-service'")

    def test_rejects_dependency_cycle(self):
        self.write_master([
            service('cycle-a', dependsOn=['cycle-b']),
            service('cycle-b', dependsOn=['cycle-a']),
        ])
        self.assert_load_fails('dependency cycle detected involving active services')

    def test_rejects_dependency_in_later_phase(self):
        self.write_master([
            service('rag-main', phase='services', dependsOn=['bridge-ready']),
            service('bridge-ready', phase='bridges'),
        ])
        self.assert_load_fails('depends on bridge-ready in later phase')

    def test_rejects_duplicate_service_id_across_master_and_dropin(self):
        self.write_master([service('duplicate')])
        self.write_dropin('duplicate.json', service('duplicate', phase='env'))
        self.assert_load_fails("duplicate service id 'duplicate'")

    def test_rejects_active_numeric_port_conflict(self):
        self.write_master([
            service('rag-main', ports=[18180]),
            service('other-service', ports=[{'port': 18180, 'protocol': 'tcp'}]),
        ])
        self.assert_load_fails('port 18180 ownership conflict')

    def test_rejects_duplicate_port_inside_one_service(self):
        self.write_master([service('rag-main', ports=[18180, {'port': 18180}])])
        self.assert_load_fails('declares port 18180 more than once')

    def test_excluded_service_without_phase_can_document_conflicting_legacy_port(self):
        self.write_master([
            service('legacy-duplicate', tier='excluded', phase=None, ports=[18180]),
            service('rag-main', ports=[18180]),
        ])
        manifest = startup_manifest.load_manifest(self.config_dir)
        self.assertEqual(['rag-main'], list(manifest.execution_order))
        self.assertFalse(manifest.service_map['legacy-duplicate'].active)

    def test_rejects_unknown_dependency_even_on_excluded_service(self):
        self.write_master([
            service('legacy-duplicate', tier='excluded', phase=None, dependsOn=['not-loaded']),
            service('rag-main'),
        ])
        self.assert_load_fails("depends on unknown service 'not-loaded'")

    def test_rejects_active_service_missing_phase(self):
        self.write_master([service('missing-phase', phase=None)])
        self.assert_load_fails('active services require a valid phase')

    def test_rejects_dependency_on_inactive_service(self):
        self.write_master([
            service('rag-main', dependsOn=['disabled-helper']),
            service('disabled-helper', enabled=False),
        ])
        self.assert_load_fails("depends on inactive service 'disabled-helper'")

    def test_retry_policy_bounds_are_enforced(self):
        cases = [
            ({'maxAttempts': 0}, 'retry.maxAttempts'),
            ({'maxAttempts': 11}, 'retry.maxAttempts'),
            ({'initialDelaySeconds': 61}, 'retry.initialDelaySeconds'),
            ({'maxDelaySeconds': 301}, 'retry.maxDelaySeconds'),
            ({'backoffMultiplier': 0.5}, 'retry.backoffMultiplier'),
            ({'backoffMultiplier': 5.1}, 'retry.backoffMultiplier'),
            ({'initialDelaySeconds': 10, 'maxDelaySeconds': 5}, 'greater than or equal'),
            ({'jitter': 'yes'}, 'retry.jitter'),
            ({'unknown': 1}, 'retry has unknown keys'),
        ]
        for retry, needle in cases:
            with self.subTest(retry=retry):
                self.write_master([service('retry-probe', retry=retry)])
                self.assert_has_error(needle)

    def test_condition_flags_must_be_known_booleans(self):
        cases = [
            ({'requiresNetwork': 'yes'}, 'requiresNetwork must be a boolean'),
            ({'requiresAuth': 1}, 'requiresAuth must be a boolean'),
            ({'windowless': 'true'}, 'windowless must be a boolean'),
            ({'requiresGpu': True}, 'conditions has unknown keys'),
        ]
        for conditions, needle in cases:
            with self.subTest(conditions=conditions):
                self.write_master([service('condition-probe', conditions=conditions)])
                self.assert_has_error(needle)

    def test_rejects_invalid_port_shape_and_range(self):
        cases = [
            ({'ports': [0]}, 'integer from 1 through 65535'),
            ({'ports': [65536]}, 'integer from 1 through 65535'),
            ({'ports': [{'port': 18180, 'protocol': 'icmp'}]}, 'protocol must be tcp or udp'),
            ({'ports': [{'port': 18180, 'required': 'yes'}]}, 'required must be a boolean'),
            ({'ports': '18180'}, 'ports must be an array'),
        ]
        for override, needle in cases:
            with self.subTest(override=override):
                self.write_master([service('port-probe', **override)])
                self.assert_has_error(needle)

    def test_malformed_dropin_reports_file_and_json_location(self):
        self.write_master([])
        bad = self.dropin_dir / 'bad.json'
        bad.write_text('{not json', encoding='utf-8')
        self.assert_has_error('bad.json: invalid JSON at line 1')

    def test_missing_master_manifest_is_an_error(self):
        (self.config_dir / 'startup.json').unlink(missing_ok=True)
        self.assert_has_error('required manifest file is missing')

    def test_master_services_key_is_required_even_when_dropins_exist(self):
        write_json(self.config_dir / 'startup.json', {
            'schema': startup_manifest.MANIFEST_SCHEMA,
            'version': 'test',
        })
        self.write_dropin('rag.json', service('rag-main'))
        self.assert_has_error('services is required')

    def test_dropin_services_document_must_be_non_empty_and_correctly_marked(self):
        self.write_master([])
        self.write_dropin('empty.json', {'schema': startup_manifest.DROPIN_SCHEMA, 'services': []})
        self.assert_has_error('services must be a non-empty array')

        self.write_dropin('wrong-schema.json', {'schema': 'wrong', 'services': [service('x')]})
        self.assert_has_error("schema must be 'post-boot-startup-dropin/v1'")

    def test_cli_prints_machine_readable_success_and_failure(self):
        self.write_master([service('rag-main')])
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            rc = startup_manifest.main(['--config-dir', str(self.config_dir), '--compact'])
        self.assertEqual(0, rc)
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload['ok'])
        self.assertEqual(['rag-main'], payload['executionOrder'])

        self.write_master([service('bad', tier='bad')])
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            rc = startup_manifest.main(['--config-dir', str(self.config_dir), '--compact'])
        self.assertEqual(2, rc)
        payload = json.loads(stdout.getvalue())
        self.assertFalse(payload['ok'])
        self.assertTrue(any('tier must be one of' in error for error in payload['errors']))


if __name__ == '__main__':
    unittest.main()
