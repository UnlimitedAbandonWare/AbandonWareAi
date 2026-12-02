import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / 'scripts' / 'post_boot_agy_queue.py'


def load_module():
    spec = importlib.util.spec_from_file_location('post_boot_agy_queue_candidate', MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


agy_mod = load_module()


def brief_name(number, part=1):
    guid = '00000000-0000-0000-0000-%012x' % number
    return 'PASTE_DEVIN_agydesk-%s-0-%02d.txt' % (guid, part)


def brief_text(name, request, queue=610, turn='0' * 64):
    return (
        '# %s\n'
        '- 상태: QUEUED #%d\n'
        'owner: agy\n'
        '출처: Antigravity 사용자 입력 자동 트리거 | conv abc step 0 | batch fixture\n'
        '- Project Root: C:\\AbandonWare\\demo-1\\demo-1\\src\n'
        'Turn reference: %s\n'
        'ledger: data\\agent-handoff\\agy-auto\\fixture\\01\\\n'
        '\n'
        '## 0. 한 줄 목표\n'
        'fixture goal\n'
        '\n'
        '## 사용자 요청 원문 (섹션 1/1)\n'
        '%s\n'
        '\n'
        '## 작업 단계\n'
        'D1: inspect only.\n'
    ) % (name[:-4], queue, turn, request)


class TestPostBoot14AgyQueue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.inbox = self.base / 'Downloads'
        self.runs = self.base / 'runs'
        self.archive = self.base / 'archive'
        self.cutover = self.base / 'cutover'
        self.intake = self.base / 'agy-desktop-intake.json'
        for directory in (self.inbox, self.runs, self.archive, self.cutover):
            directory.mkdir(parents=True, exist_ok=True)
        self.write_intake({})

    def tearDown(self):
        self.tmp.cleanup()

    def write_intake(self, brief_rows):
        ledger = {
            'v': 1,
            'bootstrapped_at': 'fixture',
            'seq': len(brief_rows),
            'convs': {},
            'pending': {},
            'decisions': {},
            'hashes': {},
            'briefs': brief_rows,
        }
        self.intake.write_text(json.dumps(ledger, ensure_ascii=False), encoding='utf-8')

    def write_brief(self, number, request, part=1, text=None):
        name = brief_name(number, part)
        path = self.inbox / name
        path.write_text(text if text is not None else brief_text(name, request, queue=610 + number, turn='%064x' % number), encoding='utf-8')
        return path

    def make_run(self, brief_path, verdict=None, exit_code=None, archived=False):
        parent = self.runs / '_archive' / 'agydesk' if archived else self.runs
        parent.mkdir(parents=True, exist_ok=True)
        directory = parent / ('20261127-200000_%s_abcdef12' % brief_path.stem)
        directory.mkdir()
        if verdict is not None:
            (directory / 'verdict.txt').write_text(verdict, encoding='utf-8')
        if exit_code is not None:
            (directory / 'exit_code.txt').write_text(str(exit_code), encoding='ascii')
        return directory

    def audit(self):
        return agy_mod.audit_queue(self.inbox, self.intake, self.runs)

    def rows_by_name(self, audit):
        return {row['name']: row for row in audit['files']}

    def test_audit_classifies_terminal_duplicates_running_and_unique_rows(self):
        terminal = self.write_brief(1, 'Request alpha')
        duplicate_one = self.write_brief(2, 'Request alpha')
        duplicate_two = self.write_brief(3, 'Request alpha')
        unique = self.write_brief(4, 'Request beta')
        running = self.write_brief(5, 'Request gamma')
        stop_unconfirmed = self.write_brief(6, 'Request delta')
        expired_unique = self.write_brief(7, 'Request epsilon')
        self.write_intake({
            terminal.name: {'published': True, 'final': 'ran', 'write': []},
            duplicate_one.name: {'published': True, 'write': []},
            duplicate_two.name: {'published': True, 'write': []},
            unique.name: {'published': True, 'write': []},
            running.name: {'published': True, 'write': []},
            stop_unconfirmed.name: {'published': True, 'write': []},
            expired_unique.name: {'published': True, 'final': 'expired-never-started', 'write': []},
        })
        self.make_run(terminal, verdict='DONE', exit_code=0)
        self.make_run(running)
        self.make_run(stop_unconfirmed, verdict='DONE_STOP_UNCONFIRMED')

        audit = self.audit()
        rows = self.rows_by_name(audit)

        self.assertEqual('archive', rows[terminal.name]['action'])
        self.assertEqual('executed-terminal', rows[terminal.name]['reason'])
        self.assertEqual('archive', rows[duplicate_one.name]['action'])
        self.assertEqual('duplicate-of-executed', rows[duplicate_one.name]['reason'])
        self.assertEqual(terminal.name, rows[duplicate_one.name]['duplicateOf'])
        self.assertEqual('archive', rows[duplicate_two.name]['action'])
        self.assertEqual('keep', rows[unique.name]['action'])
        self.assertEqual('unique-unexecuted', rows[unique.name]['reason'])
        self.assertEqual('keep', rows[running.name]['action'])
        self.assertEqual('execution-in-progress', rows[running.name]['reason'])
        self.assertEqual('review', rows[stop_unconfirmed.name]['action'])
        self.assertFalse(rows[stop_unconfirmed.name]['archiveCandidate'])
        self.assertEqual('keep', rows[expired_unique.name]['action'])
        self.assertEqual('unique-unexecuted-expired-preserved', rows[expired_unique.name]['reason'])
        self.assertFalse(rows[expired_unique.name]['archiveCandidate'])
        self.assertEqual(7, audit['counts']['total'])
        self.assertEqual(3, audit['counts']['archiveCandidates'])
        self.assertEqual(2, audit['counts']['duplicates'])
        self.assertEqual(1, audit['counts']['expiredNeverStarted'])
        self.assertEqual(7, audit['intake']['trackedInbox'])

    def test_archive_dry_run_apply_and_restore_round_trip_preserves_bytes(self):
        executed = self.write_brief(11, 'Archive me')
        unique = self.write_brief(12, 'Keep me')
        original_bytes = executed.read_bytes()
        self.write_intake({
            executed.name: {'published': True, 'final': 'ran', 'write': []},
            unique.name: {'published': True, 'write': []},
        })
        self.make_run(executed, verdict='DONE', exit_code=0)
        audit = self.audit()

        dry = agy_mod.archive_queue_files(audit, archive_dir=self.archive, dry_run=True)
        self.assertTrue(dry['dryRun'])
        self.assertFalse(dry['mutated'])
        self.assertEqual(1, dry['plannedCount'])
        self.assertTrue(executed.exists(), 'dry-run must not move the source')
        self.assertFalse((self.archive / agy_mod.MANIFEST_NAME).exists(), 'dry-run must not write a manifest')

        applied = agy_mod.archive_queue_files(audit, archive_dir=self.archive, dry_run=False)
        self.assertTrue(applied['mutated'])
        self.assertEqual(1, applied['archivedCount'])
        self.assertFalse(executed.exists(), 'archive apply removes the source only after the copy is verified')
        self.assertTrue(unique.exists(), 'unique unexecuted requests stay in the inbox')
        archived_copy = self.archive / executed.name
        self.assertEqual(original_bytes, archived_copy.read_bytes())
        manifest_path = self.archive / agy_mod.MANIFEST_NAME
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        self.assertEqual(agy_mod.MANIFEST_SCHEMA, manifest['schemaVersion'])
        self.assertEqual(str(self.inbox), manifest['inboxPath'])
        self.assertEqual(1, len(manifest['entries']))
        self.assertEqual(agy_mod.sha256_bytes(original_bytes), manifest['entries'][0]['sha256'])

        restore_dry = agy_mod.restore_archived_files(manifest_path=manifest_path, dry_run=True, inbox=self.inbox)
        self.assertEqual(1, restore_dry['plannedCount'])
        self.assertFalse(executed.exists(), 'restore dry-run must not recreate the source')
        self.assertTrue(archived_copy.exists(), 'restore dry-run must not remove the archive copy')

        restored = agy_mod.restore_archived_files(manifest_path=manifest_path, dry_run=False, inbox=self.inbox)
        self.assertTrue(restored['mutated'])
        self.assertEqual(1, restored['restoredCount'])
        self.assertEqual(original_bytes, executed.read_bytes())
        self.assertFalse(archived_copy.exists(), 'restore moves the verified archive copy back')
        manifest_after = json.loads(manifest_path.read_text(encoding='utf-8'))
        self.assertTrue(manifest_after['entries'][0]['restored'])

    def test_restore_refuses_manifest_destination_outside_inbox(self):
        outside_target = self.base / 'outside' / brief_name(21)
        archive_copy = self.archive / brief_name(21)
        payload = b'archived bytes'
        archive_copy.write_bytes(payload)
        manifest = {
            'schemaVersion': agy_mod.MANIFEST_SCHEMA,
            'inboxPath': str(self.inbox),
            'entries': [{
                'id': 'fixture',
                'originalName': brief_name(21),
                'originalPath': str(outside_target),
                'archivePath': str(archive_copy),
                'archiveName': archive_copy.name,
                'sha256': agy_mod.sha256_bytes(payload),
                'restored': False,
            }],
        }
        manifest_path = self.archive / agy_mod.MANIFEST_NAME
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')

        result = agy_mod.restore_archived_files(manifest_path=manifest_path, inbox=self.inbox)
        self.assertEqual(0, result['restoredCount'])
        self.assertEqual(1, result['skippedCount'])
        self.assertIn('destination-outside-inbox', result['skipped'][0]['reason'])
        self.assertFalse(outside_target.exists())
        self.assertTrue(archive_copy.exists(), 'a refused restore must not consume the archive copy')

    def write_retirement_receipts(self, started='2026-11-27T20:00:00+09:00', window_end='2026-11-23T09:15:00+09:00'):
        doc = {
            'schemaVersion': 1,
            'startedAtKst': started,
            'slot': '2026-11-27T20:00+09:00',
            'source': 'windows-task',
            'mode': '--windows',
            'workerSha256': 'a' * 64,
            'resultSha256': 'b' * 64,
            'guideSha256': 'c' * 64,
            'candidateCount': 3,
            'agentChecks': [True, True],
            'displayChecks': [True],
            'g2SourceChecks': [True],
        }
        weekly = {
            'schemaVersion': 1,
            'windowStartKst': '2026-11-16T09:15:00+09:00',
            'windowEndKst': window_end,
            'scope': 'retained local auto-route entries by original route time',
            'routes': {
                'codexRoute': {'records': 2, 'passWithReceipt': 1, 'nonterminalLedgerStatus': 0, 'otherStatus': 1},
                'devinRoute': {'records': 3, 'passWithReceipt': 2, 'nonterminalLedgerStatus': 0, 'otherStatus': 1},
            },
            'documentation': {'source': 'windows-task', 'slot': '2026-11-23T08:30+09:00', 'candidateCount': 2},
        }
        (self.cutover / 'scheduled-receipt.json').write_text(json.dumps(doc), encoding='utf-8')
        (self.cutover / 'weekly-usage-2026-11-23.json').write_text(json.dumps(weekly), encoding='utf-8')

    def task_runner(self, argv):
        name = argv[argv.index('/TN') + 1]
        state = 'Disabled' if name == agy_mod.RETIRED_TASK else 'Enabled'
        stdout = (
            'TaskName:                             \\%s\n'
            'Status:                               Ready\n'
            'Last Result:                          0\n'
            'Scheduled Task State:                 %s\n'
        ) % (name, state)
        return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr='')

    def test_retirement_readiness_validates_replacement_receipts_and_tasks(self):
        self.write_retirement_receipts()
        now = datetime(2026, 11, 27, 20, 30, tzinfo=agy_mod.KST)
        readiness = agy_mod.verify_retirement_readiness(self.cutover, now=now, task_runner=self.task_runner)
        self.assertTrue(readiness['ready'], readiness['reasons'])
        self.assertTrue(readiness['alreadyRetired'])
        self.assertTrue(readiness['receipts']['documentation']['valid'])
        self.assertTrue(readiness['receipts']['weeklyUsage']['valid'])
        self.assertEqual([], readiness['reasons'])

        self.write_retirement_receipts(started='2026-11-27T16:00:00+09:00')
        stale = agy_mod.verify_retirement_readiness(self.cutover, now=now, task_runner=self.task_runner)
        self.assertFalse(stale['ready'])
        self.assertIn('documentation-receipt-unverified', stale['reasons'])
        self.assertIn('stale-or-future', stale['receipts']['documentation']['reasons'])

    def test_request_fingerprint_ignores_queue_metadata_but_not_request_text(self):
        name_a = brief_name(31)
        name_b = brief_name(32)
        first = brief_text(name_a, 'Same user request', queue=610, turn='a' * 64)
        second = brief_text(name_b, 'Same user request', queue=899, turn='b' * 64)
        different = brief_text(name_b, 'Different user request', queue=899, turn='b' * 64)
        independent = first + 'D1: 독립 검증 담당. 구현하지 말고 반례를 찾는다.\n'
        self.assertEqual(agy_mod.request_fingerprint(first), agy_mod.request_fingerprint(second))
        self.assertNotEqual(agy_mod.request_fingerprint(first), agy_mod.request_fingerprint(different))
        self.assertNotEqual(agy_mod.request_fingerprint(first), agy_mod.request_fingerprint(independent))

    def test_cli_audit_outputs_json_without_echoing_request_text(self):
        brief = self.write_brief(41, 'DO_NOT_ECHO_THIS_REQUEST')
        self.write_intake({brief.name: {'published': True, 'write': []}})
        cmd = [
            sys.executable, '-B', str(MODULE_PATH),
            '--audit', '--no-task-query', '--compact',
            '--inbox', str(self.inbox),
            '--intake', str(self.intake),
            '--runs-dir', str(self.runs),
            '--cutover-dir', str(self.cutover),
        ]
        completed = subprocess.run(cmd, capture_output=True, text=True, timeout=30, cwd=str(ROOT))
        self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
        payload = json.loads(completed.stdout)
        self.assertEqual('audit', payload['mode'])
        self.assertEqual(1, payload['queue']['counts']['total'])
        self.assertEqual('keep', payload['queue']['files'][0]['action'])
        self.assertNotIn('DO_NOT_ECHO_THIS_REQUEST', completed.stdout)


if __name__ == '__main__':
    unittest.main()
