import importlib.util
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'post_boot_runtime_state.py'
BOOT = 1795771844.0
PREBOOT = BOOT - 3600.0
POSTBOOT = BOOT + 600.0


def load_module():
    spec = importlib.util.spec_from_file_location('post_boot_runtime_state_test', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def write_json(path, value, encoding='utf-8'):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', encoding=encoding, newline='\n') as handle:
        json.dump(value, handle, indent=2)


def set_mtime(path, ts):
    os.utime(path, (ts, ts))


def proc(pid, state='exited', create_time=None, name='java.exe', exe='', cmdline=''):
    return {
        'pid': int(pid),
        'state': state,
        'create_time': create_time,
        'name': name,
        'exe': exe,
        'cmdline': cmdline,
        'command_hash': None,
        'error': None,
    }


class TestPostBoot19RuntimeState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.mod = load_module()
        self.paths = self.mod.RuntimePaths(
            root=self.base,
            grok_active_sessions=self.base / 'grok-home' / 'active_sessions.json',
            g2_runtime=self.base / 'run' / 'g2-runtime',
            hermes_pid=self.base / 'hermes' / 'gateway.pid',
            ollama_pid=self.base / 'ollama' / 'ollama.pid',
            sweep_dir=self.base / 'var' / 'autostart-sweep',
            archive_root=self.base / 'archive',
            receipt=self.base / 'receipt.json',
        )
        self.paths.g2_runtime.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    def target_map(self, result):
        return {row['id']: row for row in result['targets']}

    def write_operation_lock(self, ts=PREBOOT):
        lock = self.paths.g2_runtime / 'operation.lock'
        lock.write_bytes(b'0')
        set_mtime(lock, ts)
        return lock

    def test_dead_preboot_g2_state_archived_only_in_apply_and_byte_lock_preserved(self):
        lock = self.write_operation_lock()
        before_lock_stat = lock.stat()
        candidate = self.paths.g2_runtime / 'candidate.json'
        transaction = self.paths.g2_runtime / 'transaction.json'
        manage = self.paths.g2_runtime / 'manage.py'
        write_json(candidate, {'pid': 101, 'created': iso(PREBOOT), 'role': 'candidate'})
        write_json(transaction, {'pid': 102, 'phase': 'complete', 'time': iso(PREBOOT)})
        manage.write_text('sentinel-manage-py-never-touch', encoding='utf-8')
        for path in (candidate, transaction):
            set_mtime(path, PREBOOT)

        def fake_probe(pid):
            return proc(pid, state='exited')

        dry = self.mod.run_audit(self.paths, apply=False, boot_time=BOOT, probe_pid=fake_probe)
        self.assertTrue(candidate.exists())
        self.assertTrue(transaction.exists())
        self.assertFalse(self.paths.archive_root.exists())
        dry_map = self.target_map(dry)
        self.assertEqual('would-archive', dry_map['g2-candidate']['action'])
        self.assertEqual('would-archive', dry_map['g2-transaction']['action'])
        self.assertEqual('keep', dry_map['g2-operation-lock']['action'])
        self.assertEqual('coordination-lock-preserved', dry_map['g2-operation-lock']['reason'])

        before_lock_bytes = lock.read_bytes()
        result = self.mod.run_audit(self.paths, apply=True, boot_time=BOOT, probe_pid=fake_probe)
        result_map = self.target_map(result)
        self.assertFalse(candidate.exists(), 'proven dead preboot candidate state should be archived away')
        self.assertFalse(transaction.exists(), 'terminal dead preboot transaction state should be archived away')
        self.assertTrue(lock.exists(), 'operation.lock must remain intact')
        self.assertEqual(b'0', before_lock_bytes)
        self.assertEqual(b'0', lock.read_bytes())
        self.assertEqual('archived', result_map['g2-candidate']['action'])
        self.assertEqual('archived', result_map['g2-transaction']['action'])
        self.assertEqual('keep', result_map['g2-operation-lock']['action'])
        self.assertFalse(result_map['g2-operation-lock']['mutated'])
        self.assertEqual(before_lock_stat.st_ino, lock.stat().st_ino)
        self.assertEqual(before_lock_stat.st_mtime_ns, lock.stat().st_mtime_ns)
        self.assertTrue(list(self.paths.archive_root.rglob('*candidate.json*')))
        self.assertTrue(list(self.paths.archive_root.rglob('*transaction.json*')))
        self.assertEqual('sentinel-manage-py-never-touch', manage.read_text(encoding='utf-8'))
        self.assertTrue(self.paths.receipt.is_file())

    def test_postboot_dead_pid_is_not_mutated_even_when_process_is_dead(self):
        self.write_operation_lock()
        candidate = self.paths.g2_runtime / 'candidate.json'
        write_json(candidate, {'pid': 101, 'created': iso(POSTBOOT), 'role': 'candidate'})
        set_mtime(candidate, POSTBOOT)

        result = self.mod.run_audit(
            self.paths,
            apply=True,
            boot_time=BOOT,
            probe_pid=lambda pid: proc(pid, state='exited'),
        )

        self.assertTrue(candidate.exists())
        row = self.target_map(result)['g2-candidate']
        self.assertEqual('keep', row['action'])
        self.assertIn('boot-boundary-unproven', row['reason'])

    def test_nonterminal_transaction_recovery_state_is_never_quarantined(self):
        self.write_operation_lock()
        transaction = self.paths.g2_runtime / 'transaction.json'
        write_json(transaction, {'pid': 102, 'phase': 'shutdown-pending', 'time': iso(PREBOOT)})
        set_mtime(transaction, PREBOOT)

        result = self.mod.run_audit(
            self.paths,
            apply=True,
            boot_time=BOOT,
            probe_pid=lambda pid: proc(pid, state='exited'),
        )

        self.assertTrue(transaction.exists())
        row = self.target_map(result)['g2-transaction']
        self.assertEqual('keep', row['action'])
        self.assertEqual('recovery-state-preserved', row['status'])

    def test_active_sessions_prunes_only_proven_preboot_dead_entries_and_redacts_receipt(self):
        sessions = self.paths.grok_active_sessions
        write_json(sessions, [
            {'pid': 101, 'startedAt': iso(PREBOOT), 'token': 'SECRET_TOKEN_VALUE'},
            {'pid': 102, 'startedAt': iso(POSTBOOT), 'token': 'SECRET_TOKEN_VALUE'},
            {'pid': 103, 'startedAt': iso(POSTBOOT), 'token': 'SECRET_TOKEN_VALUE'},
        ])
        set_mtime(sessions, POSTBOOT)

        def fake_probe(pid):
            if int(pid) == 103:
                return proc(pid, state='alive', create_time=POSTBOOT + 10, cmdline='grok.exe')
            return proc(pid, state='exited')

        result = self.mod.run_audit(self.paths, apply=True, boot_time=BOOT, probe_pid=fake_probe)

        remaining = json.loads(sessions.read_text(encoding='utf-8'))
        self.assertEqual([102, 103], [row['pid'] for row in remaining])
        row = self.target_map(result)['grok-active-sessions']
        self.assertEqual('rewritten', row['action'])
        receipt_text = self.paths.receipt.read_text(encoding='utf-8')
        self.assertNotIn('SECRET_TOKEN_VALUE', receipt_text)

    def test_corrupt_preboot_active_sessions_is_archived_then_repaired_to_empty_list(self):
        sessions = self.paths.grok_active_sessions
        sessions.parent.mkdir(parents=True, exist_ok=True)
        sessions.write_bytes(b'\x00\x00not-json')
        set_mtime(sessions, PREBOOT)

        result = self.mod.run_audit(self.paths, apply=True, boot_time=BOOT, probe_pid=lambda pid: proc(pid))

        self.assertEqual([], json.loads(sessions.read_text(encoding='utf-8')))
        row = self.target_map(result)['grok-active-sessions']
        self.assertEqual('repaired', row['action'])
        self.assertTrue(list(self.paths.archive_root.rglob('*active_sessions.json*')))

    def test_ollama_nul_pid_file_is_quarantined_only_in_apply(self):
        pid_file = self.paths.ollama_pid
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_bytes(b'\x00' * 5)
        set_mtime(pid_file, PREBOOT)

        dry = self.mod.run_audit(self.paths, apply=False, boot_time=BOOT, probe_pid=lambda pid: proc(pid))
        self.assertTrue(pid_file.exists())
        self.assertEqual('would-quarantine', self.target_map(dry)['ollama-pid']['action'])

        result = self.mod.run_audit(self.paths, apply=True, boot_time=BOOT, probe_pid=lambda pid: proc(pid))
        self.assertFalse(pid_file.exists())
        self.assertEqual('quarantined', self.target_map(result)['ollama-pid']['action'])
        self.assertTrue(list(self.paths.archive_root.rglob('*ollama.pid*')))

    def test_preboot_hermes_pid_alive_after_boot_is_proven_reused_and_removed(self):
        pid_file = self.paths.hermes_pid
        write_json(pid_file, {
            'pid': 555,
            'kind': 'hermes-gateway',
            'argv': ['pythonw.exe', '-m', 'hermes_cli.main', 'gateway', 'run'],
            'start_time': iso(PREBOOT),
        })
        set_mtime(pid_file, PREBOOT)

        result = self.mod.run_audit(
            self.paths,
            apply=True,
            boot_time=BOOT,
            probe_pid=lambda pid: proc(pid, state='alive', create_time=POSTBOOT, name='python.exe', cmdline='python unrelated.py'),
        )

        self.assertFalse(pid_file.exists())
        row = self.target_map(result)['hermes-gateway-pid']
        self.assertEqual('archived', row['action'])
        self.assertEqual('stale-pid-reused', row['status'])
        self.assertIn('pid-cannot-survive-boot', row['pidProof'])

    def test_operation_lock_held_is_never_repaired(self):
        lock = self.write_operation_lock()
        before = lock.stat().st_mtime
        with mock.patch.object(self.mod.ByteLock, 'acquire', return_value=False):
            result = self.mod.run_audit(
                self.paths,
                apply=True,
                boot_time=BOOT,
                probe_pid=lambda pid: proc(pid),
            )
        row = self.target_map(result)['g2-operation-lock']
        self.assertEqual('held', row['status'])
        self.assertEqual('keep', row['action'])
        self.assertEqual(before, lock.stat().st_mtime)

    def test_autostart_sweep_bom_json_canonicalized_and_unparseable_json_quarantined(self):
        sweep = self.paths.sweep_dir
        sweep.mkdir(parents=True, exist_ok=True)
        # The latest preboot report must be archived. Historical files still get BOM repair.
        latest = sweep / 'last-sweep.json'
        good = sweep / 'history.json'
        good.write_bytes(b'\xef\xbb\xbf' + json.dumps([{'Component': 'x', 'Status': 'OK'}]).encode('utf-8'))
        broken = sweep / 'broken.json'
        broken.write_bytes(b'{not-json')
        original = good.read_bytes()
        latest.write_bytes(original)
        for path in (good, broken, latest):
            set_mtime(path, PREBOOT)

        result = self.mod.run_audit(self.paths, apply=True, boot_time=BOOT, probe_pid=lambda pid: proc(pid))

        self.assertFalse(good.read_bytes().startswith(b'\xef\xbb\xbf'))
        self.assertEqual([{'Component': 'x', 'Status': 'OK'}], json.loads(good.read_text(encoding='utf-8')))
        self.assertFalse(broken.exists())
        rows = self.target_map(result)
        self.assertEqual('repaired', rows['autostart-sweep:history.json']['action'])
        archived = rows['autostart-sweep:last-sweep.json']
        self.assertEqual('archived', archived['action'])
        self.assertFalse(latest.exists())
        self.assertEqual(original, Path(archived['archivePath']).read_bytes())
        self.assertEqual('quarantined', rows['autostart-sweep:broken.json']['action'])

    def test_receipt_uses_schema_and_never_contains_process_command_lines(self):
        self.write_operation_lock()
        pid_file = self.paths.hermes_pid
        write_json(pid_file, {'pid': 555, 'kind': 'hermes-gateway', 'start_time': iso(POSTBOOT)})
        set_mtime(pid_file, POSTBOOT)
        secret_cmd = 'python hermes_cli.main gateway run --token=COMMANDLINE_SECRET'

        result = self.mod.run_audit(
            self.paths,
            apply=True,
            boot_time=BOOT,
            probe_pid=lambda pid: proc(pid, state='alive', create_time=POSTBOOT, name='python.exe', cmdline=secret_cmd),
        )

        self.assertEqual('awx.post-boot-runtime-state/v1', result['schema'])
        receipt_text = self.paths.receipt.read_text(encoding='utf-8')
        self.assertNotIn('COMMANDLINE_SECRET', receipt_text)
        self.assertNotIn('cmdline', receipt_text.lower())

    def test_unknown_boot_time_never_classifies_current_files_as_preboot_or_quarantines(self):
        pid_file = self.paths.ollama_pid
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_bytes(b'\x00' * 5)

        with mock.patch.object(self.mod, 'system_boot_time', return_value=None):
            result = self.mod.run_audit(self.paths, apply=True, boot_time=None, probe_pid=lambda pid: proc(pid))

        self.assertIsNone(result['bootTime'])
        self.assertTrue(pid_file.exists(), 'current/corrupt files must not be quarantined when boot time is unknown')
        row = self.target_map(result)['ollama-pid']
        self.assertFalse(row['preboot'])
        self.assertEqual('boot-time-unknown', row['bootProof'])
        self.assertEqual('keep', row['action'])


if __name__ == '__main__':
    unittest.main()
