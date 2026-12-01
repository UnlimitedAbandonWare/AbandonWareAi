"""Real CLI fixtures for scoped user status; no sessions, network or runtime."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


SCRIPT = Path(__file__).with_name('resume_card.py')


class CurrentUserStatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.task = 'current-task'
        (self.root / 'docs').mkdir()
        (self.root / 'docs/PROJECT_STATUS.md').write_text(
            'Status: COMPLETED_OLD_REVISION\nNext: RUN_CANCELLED_OLD_LANE\n', encoding='utf-8')
        self.state = self.root / 'data/agent-handoff/codex-autonomy/current-task/state.md'
        self.state.parent.mkdir(parents=True)
        self.doc = {
            'schemaVersion': 'awx.task-continuity.v1', 'taskId': self.task,
            'revision': 2, 'instructionRef': 'user:current-cancellation',
            'observedAt': '2026-10-24T03:00:00Z', 'goal': 'current user goal',
            'nonGoals': ['old cancelled lane'], 'taskStatus': 'cancelled',
            'supersedes': 'user:old-start', 'remaining': ['live proof not run'],
            'blockers': ['fixture pending'], 'nextAction': 'REMAIN_STOPPED_CURRENT_TASK',
            'accessFailures': [], 'preferenceEvents': [], 'deliverables': []}

    def save(self, doc=None, suffix=''):
        self.state.write_text('continuity: ' + json.dumps(doc or self.doc) + '\n' + suffix, encoding='utf-8')

    def run_card(self, ref='user:current-cancellation', revision=2, evidence=True):
        out = self.root / 'RESUME.md'
        cmd = [sys.executable, '-X', 'utf8', '-B', str(SCRIPT), '--task', self.task,
               '--root', str(self.root), '--check', '-o', str(out)]
        if evidence:
            cmd += ['--latest-instruction-ref', ref, '--expected-revision', str(revision)]
        p = subprocess.run(cmd, text=True, capture_output=True, encoding='utf-8')
        self.assertEqual(0, p.returncode, p.stderr)
        return out.read_text(encoding='utf-8')

    def assert_unknown(self, card):
        self.assertIn('UNVERIFIED', card)
        self.assertNotIn('COMPLETED_OLD_REVISION', card)
        self.assertNotIn('RUN_CANCELLED_OLD_LANE', card)

    def test_current_user_cancellation_wins_over_old_completed(self):
        self.save()
        card = self.run_card()
        self.assertIn('- 프로젝트 상태: cancelled', card)
        self.assertIn('REMAIN_STOPPED_CURRENT_TASK', card)
        self.assertIn('task=current-task revision=2', card)
        self.assertNotIn('COMPLETED_OLD_REVISION', card)
        self.assertNotIn('RUN_CANCELLED_OLD_LANE', card)

    def test_last_bot_prose_does_not_override_bound_user_status(self):
        self.save(suffix='Status: COMPLETED_BOT_NOTE\nNext: RESUME_BOT_LANE\n')
        card = self.run_card()
        self.assertIn('- 프로젝트 상태: cancelled', card)
        self.assertNotIn('COMPLETED_BOT_NOTE', card)
        self.assertNotIn('RESUME_BOT_LANE', card)

    def test_started_active_is_not_promoted_to_completed(self):
        self.doc['taskStatus'] = 'active'
        self.doc['nextAction'] = 'VERIFY_STARTED_WORK'
        self.save()
        card = self.run_card()
        self.assertIn('- 프로젝트 상태: active', card)
        self.assertIn('VERIFY_STARTED_WORK', card)
        self.assertNotIn('COMPLETED_OLD_REVISION', card)

    def test_same_task_new_user_revision_can_change_status(self):
        old = copy.deepcopy(self.doc)
        old.update(revision=1, instructionRef='user:old-start', supersedes=None,
                   taskStatus='completed', nextAction='OLD_COMPLETED_NEXT')
        self.save(old)
        first = self.run_card(ref='user:old-start', revision=1)
        self.assertIn('- 프로젝트 상태: completed', first)
        self.save()
        second = self.run_card()
        self.assertIn('- 프로젝트 상태: cancelled', second)
        self.assertNotIn('OLD_COMPLETED_NEXT', second)

    def test_other_task_completed_cannot_supply_current_status(self):
        self.doc.update(taskId='different-task', taskStatus='completed')
        self.save()
        self.assert_unknown(self.run_card())

    def test_stale_user_ref_cannot_inherit_completed(self):
        self.doc.update(instructionRef='user:old-start', taskStatus='completed')
        self.save()
        self.assert_unknown(self.run_card())

    def test_wrong_revision_cannot_inherit_completed(self):
        self.doc.update(revision=1, taskStatus='completed')
        self.save()
        self.assert_unknown(self.run_card())

    def test_bot_reference_is_not_user_authority_even_when_equal(self):
        self.doc.update(instructionRef='bot:last-message', taskStatus='completed')
        self.save()
        self.assert_unknown(self.run_card(ref='bot:last-message'))

    def test_missing_caller_evidence_does_not_guess_prior_completed(self):
        self.doc['taskStatus'] = 'completed'
        self.save()
        self.assert_unknown(self.run_card(evidence=False))

    def test_legacy_unscoped_status_is_unknown(self):
        self.assert_unknown(self.run_card(evidence=False))

    def test_duplicate_contracts_are_ambiguous_not_latest_authority(self):
        self.save(suffix='continuity: ' + json.dumps(self.doc) + '\n')
        self.assert_unknown(self.run_card())

    def test_invalid_contract_does_not_fall_back_to_old_completed(self):
        self.state.write_text('continuity: invalid-json\n', encoding='utf-8')
        self.assert_unknown(self.run_card())


class AuxiliaryBatteryTest(unittest.TestCase):
    """--battery-pack digest: <=40 lines, <1s, offline only, tmpdir writes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        fd = self.root / 'data/agent-handoff/devin-wave1-fixture/FOR_DOT.md'
        fd.parent.mkdir(parents=True)
        fd.write_text('# FOR_DOT fixture\nfirst line READY-1\n', encoding='utf-8')
        jd = self.root / 'data/agent-handoff/codex-autonomy/t9'
        jd.mkdir(parents=True)
        (jd / 'journal.json').write_text(
            json.dumps({'last': 'note-9', 'events': []}), encoding='utf-8')

    def run_battery(self, *extra):
        cmd = [sys.executable, '-X', 'utf8', '-B', str(SCRIPT),
               '--battery-pack', '--root', str(self.root)] + list(extra)
        return subprocess.run(cmd, text=True, capture_output=True, encoding='utf-8')

    def test_battery_pack_line_cap_and_fast(self):
        t0 = time.perf_counter()
        p = self.run_battery()
        elapsed = time.perf_counter() - t0
        self.assertEqual(0, p.returncode, p.stderr)
        self.assertLessEqual(len(p.stdout.splitlines()), 40)
        self.assertLess(elapsed, 10.0)  # subprocess sanity bound
        self.assertIn('AUX BATTERY', p.stdout)
        self.assertIn('dot_tool_pick.py', p.stdout)
        self.assertIn('devin-wave1-fixture', p.stdout)

    def test_battery_pack_generation_under_one_second(self):
        sys.path.insert(0, str(SCRIPT.parent))
        try:
            import resume_card
            t0 = time.perf_counter()
            card = resume_card.build_battery_card(self.root)
            self.assertLess(time.perf_counter() - t0, 1.0)
            self.assertLessEqual(len(card.splitlines()), 40)
        finally:
            sys.path.remove(str(SCRIPT.parent))

    def test_battery_pack_no_network_or_secret_reads(self):
        import socket
        sys.path.insert(0, str(SCRIPT.parent))
        try:
            import resume_card
            seen = []
            orig_read = resume_card._read
            resume_card._read = lambda p: seen.append(str(p)) or orig_read(p)
            orig_socket = socket.socket
            socket.socket = lambda *a, **k: (_ for _ in ()).throw(
                AssertionError('network call in battery mode'))
            try:
                card = resume_card.build_battery_card(self.root)
            finally:
                socket.socket = orig_socket
                resume_card._read = orig_read
            self.assertIn('AUX BATTERY', card)
            for path in seen:
                low = path.lower()
                for bad in ('.env', '.secrets', 'auth.json'):
                    self.assertNotIn(bad, low, path)
        finally:
            sys.path.remove(str(SCRIPT.parent))

    def test_battery_out_writes_tmp_file(self):
        out = self.root / 'AUX_OUT.md'
        p = self.run_battery('--battery-out', str(out))
        self.assertEqual(0, p.returncode, p.stderr)
        text = out.read_text(encoding='utf-8')
        self.assertLessEqual(len(text.splitlines()), 40)
        self.assertIn('Right-Talent-Right-Tool', text)
        self.assertIn('wrote', p.stdout)

    def test_write_battery_default_out_is_aux_battery_auto(self):
        # [WHY 2026-10-25] --write-battery must target the machine digest
        # AUX_BATTERY_AUTO.md, never the hand-curated SUBMEMORY file.
        p = self.run_battery('--write-battery')
        self.assertEqual(0, p.returncode, p.stderr)
        auto = self.root / 'data/agent-handoff/AUX_BATTERY_AUTO.md'
        sub = self.root / 'data/agent-handoff/AUX_BATTERY_SUBMEMORY.md'
        self.assertTrue(auto.exists())
        self.assertFalse(sub.exists())
        self.assertIn('AUX BATTERY', auto.read_text(encoding='utf-8'))
        self.assertIn('AUX_BATTERY_AUTO.md', p.stdout)

    def test_battery_out_protected_submemory_refused_without_force(self):
        sub = self.root / 'data/agent-handoff/AUX_BATTERY_SUBMEMORY.md'
        sub.write_text('HAND-CURATED-SENTINEL\n', encoding='utf-8')
        p = self.run_battery('--battery-out',
                             'data/agent-handoff/AUX_BATTERY_SUBMEMORY.md')
        self.assertNotEqual(0, p.returncode)
        self.assertEqual('HAND-CURATED-SENTINEL\n',
                         sub.read_text(encoding='utf-8'))

    def test_battery_out_protected_dot_memory_pack_refused_without_force(self):
        dot = self.root / 'data/agent-handoff/DOT_MEMORY_PACK.md'
        dot.write_text('DOT-SENTINEL\n', encoding='utf-8')
        p = self.run_battery('--battery-out', str(dot))
        self.assertNotEqual(0, p.returncode)
        self.assertEqual('DOT-SENTINEL\n', dot.read_text(encoding='utf-8'))

    def test_battery_out_protected_with_force_writes(self):
        sub = self.root / 'data/agent-handoff/AUX_BATTERY_SUBMEMORY.md'
        p = self.run_battery('--battery-out',
                             'data/agent-handoff/AUX_BATTERY_SUBMEMORY.md',
                             '--force')
        self.assertEqual(0, p.returncode, p.stderr)
        self.assertIn('AUX BATTERY', sub.read_text(encoding='utf-8'))
        self.assertIn('AUX_BATTERY_SUBMEMORY.md', p.stdout)

    def test_battery_mode_does_not_require_task(self):
        p = subprocess.run(
            [sys.executable, '-X', 'utf8', '-B', str(SCRIPT),
             '--battery-pack', '--root', str(self.root)],
            text=True, capture_output=True, encoding='utf-8')
        self.assertEqual(0, p.returncode, p.stderr)

    def test_card_mode_still_requires_task(self):
        p = subprocess.run(
            [sys.executable, '-X', 'utf8', '-B', str(SCRIPT),
             '--root', str(self.root)],
            text=True, capture_output=True, encoding='utf-8')
        self.assertEqual(2, p.returncode)
        self.assertIn('--task', p.stderr)


if __name__ == '__main__':
    unittest.main()
