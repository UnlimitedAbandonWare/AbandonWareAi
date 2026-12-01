"""Canonical obligation preservation through the real handoff CLI."""
import json
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).with_name('resume_card.py')


class CanonicalObligationsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.task = 'obligations-task'
        self.state = self.root/'data/agent-handoff/codex-autonomy'/self.task/'state.md'
        self.state.parent.mkdir(parents=True)
        self.doc = {'schemaVersion':'awx.task-continuity.v1','taskId':self.task,
                    'revision':2,'instructionRef':'user:current-obligations','observedAt':'2026-10-24T06:00:00Z',
                    'goal':'CURRENT_GOAL','nonGoals':[],'taskStatus':'active','supersedes':'user:previous',
                    'remaining':[],'blockers':[],'nextAction':'VERIFY_REMAINING_WORK',
                    'accessFailures':[],'preferenceEvents':[],'deliverables':[]}

    def run_card(self, extra=(), ref='user:current-obligations', revision=2):
        self.state.write_text('continuity: '+json.dumps(self.doc)+'\n',encoding='utf-8')
        out=self.root/'RESUME.md'
        cmd=[sys.executable,'-X','utf8','-B',str(SCRIPT),'--task',self.task,'--root',str(self.root),
             '--latest-instruction-ref',ref,'--expected-revision',str(revision),'--check','-o',str(out)]
        for text in extra: cmd.extend(['--extra',text])
        p=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8')
        return p,out.read_text(encoding='utf-8') if out.exists() else ''

    def test_current_goal_tail_survives_within_capacity(self):
        self.doc['goal']='context '*18+'GOAL_TAIL_REQUIRED'
        p,card=self.run_card()
        self.assertEqual(0,p.returncode,p.stderr)
        self.assertIn('GOAL_TAIL_REQUIRED',card)

    def test_fourth_blocker_survives_within_capacity(self):
        self.doc['blockers']=['blocked-one','blocked-two','blocked-three','FOURTH_BLOCKER_REQUIRED']
        p,card=self.run_card()
        self.assertEqual(0,p.returncode,p.stderr)
        self.assertIn('FOURTH_BLOCKER_REQUIRED',card)

    def test_blocker_tail_survives_within_capacity(self):
        self.doc['blockers']=['pending '*15+'BLOCKER_TAIL_REQUIRED']
        p,card=self.run_card()
        self.assertEqual(0,p.returncode,p.stderr)
        self.assertIn('BLOCKER_TAIL_REQUIRED',card)

    def test_fourth_remaining_survives_within_capacity(self):
        self.doc['remaining']=['step-one','step-two','step-three','FOURTH_REMAINING_REQUIRED']
        p,card=self.run_card()
        self.assertEqual(0,p.returncode,p.stderr)
        self.assertIn('FOURTH_REMAINING_REQUIRED',card)

    def test_mandatory_only_line_overflow_is_explicit_failure(self):
        self.doc['blockers']=[f'blocker-{i}' for i in range(39)]+['LAST_BLOCKER_MUST_NOT_DISAPPEAR']
        p,card=self.run_card()
        self.assertEqual(2,p.returncode,p.stdout+p.stderr)
        self.assertIn('LAST_BLOCKER_MUST_NOT_DISAPPEAR',card)
        self.assertIn('explicit failure',card)

    def test_mandatory_only_byte_overflow_is_explicit_failure(self):
        self.doc['blockers']=['가'*1100+'BYTE_OVERFLOW_END_REQUIRED']
        p,card=self.run_card()
        self.assertEqual(2,p.returncode,p.stdout+p.stderr)
        self.assertIn('BYTE_OVERFLOW_END_REQUIRED',card)
        self.assertIn('explicit failure',card)

    def test_optional_filler_can_drop_without_losing_canonical_goal(self):
        self.doc['blockers']=['CURRENT_BLOCKER_REQUIRED']
        p,card=self.run_card([f'background-{i}-'+'x'*70 for i in range(60)])
        self.assertEqual(0,p.returncode,p.stderr)
        self.assertIn('CURRENT_GOAL',card)
        self.assertIn('CURRENT_BLOCKER_REQUIRED',card)
        self.assertLessEqual(len(card.splitlines()),40)
        self.assertLessEqual(len(card.encode('utf-8')),3072)

    def test_consumer_reads_exact_current_contract_from_card_pointer(self):
        self.doc['blockers']=['CONSUMER_PENDING_PROOF']
        p,card=self.run_card()
        self.assertEqual(0,p.returncode,p.stderr)
        pointer=re.search(r'^- continuity state: (.+)$',card,re.M)
        self.assertIsNotNone(pointer,'handoff must point to the existing contract consumed by doctor')
        sys.path.insert(0,str(SCRIPT.parents[2]/'scripts'))
        import checkpoint_doctor as doctor
        state=self.root/pointer.group(1)
        report=doctor.check_continuity(state,expected_task='obligations-task',
                                       latest_ref='user:current-obligations',expected_revision=2)
        self.assertTrue(report['allowed'])
        pending=doctor.check_continuity(state,latest_ref='user:current-obligations',
                                       expected_revision=2,complete=True,environment='fixture')
        self.assertIn('task-work-incomplete',pending['errors'])

    def test_current_non_goals_survive_without_manual_extra(self):
        self.doc['nonGoals']=['CURRENT_SCOPE_NO_PRODUCT_SERVER_SETTINGS_CHANGE',
                              'CURRENT_SCOPE_NO_PRIVATE_ACCOUNT_ACCESS']
        p,card=self.run_card()
        self.assertEqual(0,p.returncode,p.stderr)
        for condition in self.doc['nonGoals']:
            self.assertIn('- non-goal: '+condition,card)

    def test_fourth_long_non_goal_survives_within_capacity(self):
        self.doc['nonGoals']=['scope-one','scope-two','scope-three',
                              'current condition '*12+'FOURTH_SCOPE_TAIL_REQUIRED']
        p,card=self.run_card()
        self.assertEqual(0,p.returncode,p.stderr)
        self.assertIn(self.doc['nonGoals'][3],card)

    def test_stale_or_other_task_contract_cannot_supply_non_goals(self):
        self.doc['nonGoals']=['OBSOLETE_OR_OTHER_TASK_RESTRICTION']
        for task,ref,revision in ((self.task,'user:obsolete',2),
                                  (self.task,'user:current-obligations',1),
                                  ('another-task','user:current-obligations',2)):
            with self.subTest(task=task,ref=ref,revision=revision):
                self.doc.update(taskId=task,instructionRef=ref,revision=revision)
                p,card=self.run_card()
                self.assertEqual(0,p.returncode,p.stderr)
                self.assertIn('UNVERIFIED',card)
                self.assertNotIn('OBSOLETE_OR_OTHER_TASK_RESTRICTION',card)
                self.assertNotIn('- non-goal:',card)

    def test_new_instruction_removes_old_non_goal_without_restoring_it(self):
        self.doc['nonGoals']=['REMOVED_SCOPE_RESTRICTION']
        p,first=self.run_card()
        self.assertEqual(0,p.returncode,p.stderr)
        self.assertIn('- non-goal: REMOVED_SCOPE_RESTRICTION',first)
        self.doc.update(revision=3,instructionRef='user:scope-reconciled',
                        supersedes='user:current-obligations',nonGoals=[],
                        nextAction='CURRENT_LOCAL_NEXT_STEP')
        p,current=self.run_card(ref='user:scope-reconciled',revision=3)
        self.assertEqual(0,p.returncode,p.stderr)
        self.assertIn('revision=3',current)
        self.assertIn('CURRENT_LOCAL_NEXT_STEP',current)
        self.assertNotIn('REMOVED_SCOPE_RESTRICTION',current)
        self.assertNotIn('- non-goal:',current)

    def test_optional_filler_cannot_displace_current_non_goals(self):
        self.doc['nonGoals']=['CURRENT_SCOPE_REQUIRED']
        p,card=self.run_card([f'background-{i}-'+'x'*70 for i in range(60)])
        self.assertEqual(0,p.returncode,p.stderr)
        self.assertIn('- non-goal: CURRENT_SCOPE_REQUIRED',card)
        self.assertLessEqual(len(card.splitlines()),40)
        self.assertLessEqual(len(card.encode('utf-8')),3072)

    def test_non_goal_line_overflow_fails_without_dropping_conditions(self):
        self.doc['nonGoals']=[f'condition-{i}' for i in range(39)]+['LAST_NON_GOAL_REQUIRED']
        p,card=self.run_card()
        self.assertEqual(2,p.returncode,p.stdout+p.stderr)
        self.assertIn('LAST_NON_GOAL_REQUIRED',card)
        self.assertIn('explicit failure',card)

    def test_non_goal_byte_overflow_fails_without_truncation(self):
        self.doc['nonGoals']=['\uac00'*1100+'NON_GOAL_BYTE_TAIL_REQUIRED']
        p,card=self.run_card()
        self.assertEqual(2,p.returncode,p.stdout+p.stderr)
        self.assertIn('NON_GOAL_BYTE_TAIL_REQUIRED',card)
        self.assertIn('explicit failure',card)


if __name__ == '__main__':
    unittest.main()
