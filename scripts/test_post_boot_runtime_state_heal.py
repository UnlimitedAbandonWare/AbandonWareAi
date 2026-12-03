"""Focused regressions for boot-state proof, archiving, and drop-in scope."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from scripts import post_boot_runtime_state as healer


BOOT = 1_790_000_000
PREBOOT = BOOT - 3600
POSTBOOT = BOOT + 600
ROOT = Path(__file__).resolve().parents[1]


class RuntimeStateHealTests(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(scratch)
        self.paths = healer.RuntimePaths(
            root, root / 'active_sessions.json', root / 'g2-runtime',
            root / 'gateway.pid', root / 'ollama.pid', root / 'sweep',
            root / 'archive', root / 'receipt.json',
        )
        self.paths.g2_runtime.mkdir()
        self.lock = self.paths.g2_runtime / 'operation.lock'
        self.write(self.lock, b'0legacy')

    def write(self, path, value, mtime=PREBOOT):
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        path.write_bytes(raw)
        os.utime(path, (mtime, mtime))
        return raw

    def audit(self, states=None, apply=False):
        def probe(pid):
            return (states or {}).get(pid, {'state': 'exited'})

        result = healer.run_audit(self.paths, apply=apply, boot_time=BOOT, probe_pid=probe)
        return {row['id']: row for row in result['targets']}

    def test_grok_prunes_only_proven_owners_and_archives_original_bytes(self):
        sessions = self.paths.grok_active_sessions
        stale_dead = {'pid': 10, 'startedAt': PREBOOT, 'label': 'private-session-payload'}
        stale_reused = {'pid': 11, 'startedAt': PREBOOT}
        live = {'pid': 12, 'created': POSTBOOT, 'startedAt': POSTBOOT}
        uncertain = {'pid': 13, 'startedAt': PREBOOT}
        postboot_dead = {'pid': 14, 'startedAt': POSTBOOT}
        entries = [stale_dead, stale_reused, live, uncertain, postboot_dead]
        before = self.write(sessions, {'sessions': entries, 'version': 1}, POSTBOOT)
        states = {
            11: {'state': 'alive', 'create_time': POSTBOOT},
            12: {'state': 'alive', 'create_time': POSTBOOT},
            13: {'state': 'alive'},
        }

        dry = self.audit(states)['grok-active-sessions']
        self.assertEqual('would-rewrite', dry['action'])
        self.assertEqual(2, dry['staleEntryCount'])
        self.assertEqual(before, sessions.read_bytes())
        self.assertFalse(self.paths.archive_root.exists())
        self.assertFalse(self.paths.receipt.exists())

        row = self.audit(states, apply=True)['grok-active-sessions']
        self.assertEqual('rewritten', row['action'])
        self.assertEqual(before, Path(row['archivePath']).read_bytes())
        self.assertEqual({'sessions': [live, uncertain, postboot_dead], 'version': 1},
                         json.loads(sessions.read_bytes()))
        self.assertNotIn('private-session-payload', self.paths.receipt.read_text())

    def test_file_age_cannot_override_a_live_process_identity(self):
        pid_file = self.paths.hermes_pid
        before = self.write(pid_file, {'pid': 12, 'commandHash': 'matching-hash'})
        row = self.audit(
            {12: {'state': 'alive', 'create_time': POSTBOOT, 'command_hash': 'matching-hash'}},
            apply=True,
        )['hermes-gateway-pid']
        self.assertEqual(('keep', 'pid-live'), (row['action'], row['reason']))
        self.assertEqual(before, pid_file.read_bytes())

    def test_g2_archives_dead_state_with_owned_lock_and_preserves_lock_file(self):
        candidate = self.paths.g2_runtime / 'candidate.json'
        transaction = self.paths.g2_runtime / 'transaction.json'
        candidate_before = self.write(candidate, {'pid': 21, 'created': PREBOOT})
        transaction_before = self.write(transaction, {'pid': 22, 'phase': 'complete', 'time': PREBOOT})
        lock_before = self.lock.read_bytes()

        with healer.ByteLock(self.lock) as lock:
            self.assertIsNotNone(lock.handle)
            rows = self.audit(apply=True)
        for target in ('g2-candidate', 'g2-transaction', 'g2-operation-lock'):
            self.assertEqual('keep', rows[target]['action'])
        self.assertEqual(candidate_before, candidate.read_bytes())
        self.assertEqual(transaction_before, transaction.read_bytes())
        self.assertEqual(lock_before, self.lock.read_bytes())

        rows = self.audit(apply=True)
        for target, path, before in (
            ('g2-candidate', candidate, candidate_before),
            ('g2-transaction', transaction, transaction_before),
        ):
            self.assertEqual('archived', rows[target]['action'])
            self.assertEqual(before, Path(rows[target]['archivePath']).read_bytes())
            self.assertFalse(path.exists())
        self.assertEqual('repaired', rows['g2-operation-lock']['action'])
        self.assertEqual(lock_before, Path(rows['g2-operation-lock']['archivePath']).read_bytes())
        self.assertEqual(b'0', self.lock.read_bytes())

    def test_unproven_transaction_recovery_is_preserved(self):
        transaction = self.paths.g2_runtime / 'transaction.json'
        for data in (b'{"phase":', {'pid': 22, 'phase': 'shutdown-pending'}, {'pid': 22}):
            with self.subTest(data=data):
                before = self.write(transaction, data)
                row = self.audit(apply=True)['g2-transaction']
                self.assertEqual('keep', row['action'])
                self.assertEqual(before, transaction.read_bytes())
                self.assertNotIn('archivePath', row)

    def test_limit_is_not_evidence_of_invalid_json(self):
        candidate = self.paths.g2_runtime / 'candidate.json'
        before = self.write(candidate, {'pid': 21, 'payload': 'x' * 100})
        with mock.patch.object(healer, 'MAX_JSON_BYTES', 64):
            row = self.audit(apply=True)['g2-candidate']
        self.assertEqual(('keep', 'json-too-large'), (row['action'], row['reason']))
        self.assertEqual(before, candidate.read_bytes())

        before = self.write(candidate, b'{"pid":21,"value":' + b'[' * 2000 + b']' * 2000 + b'}')
        row = self.audit(apply=True)['g2-candidate']
        self.assertEqual(('keep', 'json-parser-limit'), (row['action'], row['reason']))
        self.assertEqual(before, candidate.read_bytes())

    def test_archive_copy_must_match_audited_bytes_before_pid_file_removal(self):
        pid_file = self.paths.ollama_pid
        before = self.write(pid_file, b'1234')

        def changed_copy(_source, destination):
            destination.write_bytes(b'5678')

        with mock.patch.object(healer.shutil, 'copyfile', side_effect=changed_copy):
            row = self.audit(apply=True)['ollama-pid']
        self.assertEqual(('keep', 'mutation-error'), (row['action'], row['status']))
        self.assertEqual(before, pid_file.read_bytes())
        self.assertNotIn('archivePath', row)

    def test_malformed_pid_or_timestamp_does_not_abort_audit(self):
        sessions = self.paths.grok_active_sessions
        before = self.write(sessions, [
            {'pid': True, 'startedAt': PREBOOT},
            {'pid': 1.25, 'startedAt': PREBOOT},
            {'pid': 17, 'startedAt': 1e300},
        ], POSTBOOT)
        row = self.audit(apply=True)['grok-active-sessions']
        self.assertEqual('keep', row['action'])
        self.assertEqual(before, sessions.read_bytes())

    def test_dropins_document_owner_probes_and_exclude_antigravity(self):
        def load(name):
            return json.loads((ROOT / 'configs' / 'post-boot.d' / name).read_text(encoding='utf-8'))

        helpers, hubs = load('desktop-helpers.json'), load('hubs.json')
        for descriptor, group in ((helpers, 'services'), (hubs, 'hubs')):
            protection = descriptor['accountProtection']
            self.assertIn('Antigravity', protection['excluded'])
            self.assertNotIn('antigravity', json.dumps(descriptor[group]).lower())
            self.assertTrue(all('readinessProbeHint' in item for item in descriptor[group]))
        self.assertTrue(all(not item['dependsOn'] for item in helpers['services']))
        self.assertEqual(
            {'MemHub': [], 'MemHubWaveRunner': ['MemHub'], 'GrokBot-RationaleHub': []},
            {item['name']: item['dependsOn'] for item in hubs['hubs']},
        )


if __name__ == '__main__':
    unittest.main()
