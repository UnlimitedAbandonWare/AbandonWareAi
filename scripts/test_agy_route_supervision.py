"""Exercise Antigravity supervision through real CLI processes and a fake router."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from scripts import agy_devin, agy_fanout


CLI = Path(__file__).with_name('agy_devin.py')
LIVE_ROUTER = Path.home() / 'grokbot-tools' / 'auto-route' / 'auto_route.py'
ROUTER = '''
import json, os, sys
from pathlib import Path
job = Path(os.environ['AWX_AUTO_ROUTE_STATE'])
rid = 'synthetic-route-01'
command = sys.argv[1]
phase = {'route_id': rid, 'phase': 'DEVIN', 'state': 'RUNNING', 'final': None}
if command == 'route':
    with (job / 'submissions.txt').open('a') as stream:
        stream.write('1\\n')
    if (job.parent.parent / 'no-receipt').exists():
        print(json.dumps({'ok': False, 'state': 'DELIVERY_UNKNOWN'}))
        sys.exit(6)
    (job / 'accepted').touch()
    print(json.dumps(dict(phase, ok=True, dispatched=True)))
elif len(sys.argv) == 2:
    recorded = job.parent / 'ledger-phase'
    if recorded.exists():
        phase['phase'] = recorded.read_text()
    print(json.dumps({'ok': True, 'recent': [dict(phase, id=rid)] if (job / 'accepted').exists() else []}))
else:
    assert sys.argv[2] == rid
    signal = job.parent / 'signal'
    if signal.exists():
        state = signal.read_text()
        if state == 'BLOCKED_AUTH':
            phase.update(phase='END', state=state, final='BLOCKED')
        elif state == 'UNCONFIRMED':
            sys.exit(6)
        elif state == 'CAPACITY':
            phase.update(phase='ESCALATE_PENDING', state='HOLD')
        elif state == 'FALSE_PASS':
            print(json.dumps(dict(phase, phase='CODEX', final='PASS', ok=False)))
            sys.exit(0)
        elif state == 'ALIAS_FAIL':
            phase.update(phase='END', state='REVIEW_REQUIRED', final='FAIL')
        elif state == 'PASS':
            phase.update(phase='END', state='DONE', final='PASS')
        else:
            phase.update(phase='CODEX', state='RUNNING')
    print(json.dumps(dict(phase, ok=True)))
'''


class Supervision(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.router = self.root / 'fake_router.py'
        self.router.write_text(ROUTER, encoding='utf-8')
        self.brief = self.root / 'brief.md'
        self.brief.write_text('Review synthetic fixture.\nAcceptance: inspect fixture evidence.', encoding='utf-8')
        self.env = dict(os.environ, AWX_AGY_SUPERVISION_ROOT=str(self.root / 'jobs'),
                        AWX_AGY_ROUTE_SCRIPT=str(self.router))

    def cli(self, *args):
        out = subprocess.run([sys.executable, '-B', str(CLI), 'route-supervision', *args],
                             env=self.env, capture_output=True, timeout=15)
        self.assertTrue(out.stdout, out.stderr.decode('utf-8', 'replace'))
        return out.returncode, json.loads(out.stdout)

    def start(self, seconds='15'):
        return self.cli('start', '--brief', str(self.brief), '--lane', 'devin', '--access', 'read-only',
                        '--seconds', seconds)

    def test_reverse_worker_cannot_reserve_or_detach_new_work(self):
        with patch.dict(os.environ, {"AWX_AGY_WORKER_ORIGIN": "devin"}), \
                patch.object(agy_fanout, "reserve_request") as reserve, \
                patch.object(agy_devin, "create_brief") as create, \
                patch.object(agy_devin, "_start_supervision", return_value=(0, {})) as launch:
            reserve.return_value = {"job": "synthetic"}
            fanout_args = SimpleNamespace(text="Synthetic task", files="", only="A",
                                          verify_sec=20, sol_sandbox="read-only", dry_run=False)
            direct_args = SimpleNamespace(brief=None, topic="synthetic", goal="Inspect test",
                                          files=[], steps=None, dry_run=False, wait=False, force=False)
            with patch.object(agy_devin, "run_devin_runner_auto", return_value=2):
                self.assertNotEqual(agy_fanout.cmd_launch(fanout_args), 0)
                self.assertNotEqual(agy_devin.cmd_launch(direct_args), 0)
                self.assertNotEqual(agy_devin._cmd_route_supervision(SimpleNamespace(route_action="start")), 0)
            reserve.assert_not_called()
            create.assert_not_called()
            launch.assert_not_called()

    def wait_for(self, job, predicate):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            code, out = self.cli('status', job)
            self.assertEqual(code, 0, out)
            if predicate(out):
                return out
            time.sleep(.15)
        self.fail(f'supervisor state not reached: {out}')

    def signal(self, job, value):
        (self.root / 'jobs' / job / 'signal').write_text(value, encoding='utf-8')

    def test_detaches_and_continues_same_route_across_stages(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            starts = list(pool.map(lambda _: self.start(), range(2)))
        submitted = next(out for code, out in starts if code == 0 and out.get('supervisorLaunch') == 'REQUESTED')
        job, rid = submitted['jobId'], submitted['routeId']
        self.assertEqual({out['jobId'] for _, out in starts}, {job})
        self.assertEqual(self.start()[1]['jobId'], job)
        self.signal(job, 'VERIFY')
        first = self.wait_for(job, lambda out: out.get('phase') == 'CODEX')
        self.signal(job, 'PASS')
        last = self.wait_for(job, lambda out: out.get('state') == 'REVIEW_REQUIRED')
        self.assertEqual((first['routeId'], last['routeId'], last['routerFinal']), (rid, rid, 'PASS'))
        self.assertEqual((self.root / 'jobs' / job / 'router' / 'submissions.txt').read_text().splitlines(), ['1'])

    def test_budget_does_not_cancel_and_resume_does_not_resubmit(self):
        code, submitted = self.start('1')
        self.assertEqual(code, 0, submitted)
        job = submitted['jobId']
        self.wait_for(job, lambda out: out['state'] == 'BUDGET')
        self.signal(job, 'BLOCKED_AUTH')
        self.assertEqual(self.cli('resume', job, '--seconds', '12')[0], 0)
        last = self.wait_for(job, lambda out: out['state'] == 'BLOCKED_AUTH')
        self.assertEqual(last['routeId'], submitted['routeId'])
        self.assertNotEqual(self.cli('resume', job)[0], 0)
        self.assertEqual((self.root / 'jobs' / job / 'router' / 'submissions.txt').read_text().splitlines(), ['1'])

    def test_uncertain_delivery_is_not_redispatched_or_supervised(self):
        # Mark the isolated dispatcher before submitting the same identity twice.
        (self.root / 'jobs').mkdir()
        (self.root / 'jobs' / 'no-receipt').touch()
        code, first = self.start()
        self.assertNotEqual(code, 0)
        self.assertEqual(first['state'], 'DELIVERY_UNKNOWN')
        self.assertEqual(self.start()[1]['jobId'], first['jobId'])
        self.assertNotEqual(self.cli('resume', first['jobId'])[0], 0)
        self.assertEqual((self.root / 'jobs' / first['jobId'] / 'router' / 'submissions.txt').read_text().splitlines(), ['1'])

    def test_interrupted_poll_requires_a_recorded_safe_transition(self):
        code, first = self.start()
        self.assertEqual(code, 0, first)
        job = first['jobId']
        self.signal(job, 'UNCONFIRMED')
        self.wait_for(job, lambda view: view['state'] == 'POLL_UNCONFIRMED')
        self.assertNotEqual(self.cli('resume', job)[0], 0)
        (self.root / 'jobs' / job / 'ledger-phase').write_text('CODEX', encoding='utf-8')
        self.signal(job, 'PASS')
        self.assertEqual(self.cli('resume', job, '--seconds', '12')[0], 0)
        final = self.wait_for(job, lambda view: view['state'] == 'REVIEW_REQUIRED')
        self.assertEqual(final['routeId'], first['routeId'])
        self.assertEqual((self.root / 'jobs' / job / 'router' / 'submissions.txt').read_text().splitlines(), ['1'])

    def test_edit_followup_does_not_retry_with_uncertain_scope(self):
        code, first = self.cli('start', '--brief', str(self.brief), '--lane', 'devin', '--access', 'edit',
                               '--allow', 'scripts/synthetic_fixture.py', '--seconds', '15')
        self.assertEqual(code, 0, first)
        job = first['jobId']
        self.signal(job, 'CAPACITY')
        self.wait_for(job, lambda view: view['state'] == 'FOLLOWUP_SCOPE_UNCONFIRMED')
        self.assertNotEqual(self.cli('resume', job)[0], 0)

    def test_pre_submission_crash_does_not_strand_the_brief(self):
        identity = json.dumps(['devin', 'read-only', [], self.brief.read_text(encoding='utf-8')]).encode('utf-8')
        job = hashlib.sha256(identity).hexdigest()[:24]
        (self.root / 'jobs' / job / 'router').mkdir(parents=True)
        code, first = self.start()
        self.assertEqual((code, first['jobId']), (0, job))
        self.signal(job, 'FALSE_PASS')
        final = self.wait_for(job, lambda view: view['state'] == 'POLL_UNCONFIRMED')
        self.assertNotEqual(final.get('routerFinal'), 'PASS')
        self.assertEqual((self.root / 'jobs' / job / 'router' / 'submissions.txt').read_text().splitlines(), ['1'])

    def test_router_failure_cannot_claim_local_review_state(self):
        code, first = self.start()
        self.assertEqual(code, 0, first)
        self.signal(first['jobId'], 'ALIAS_FAIL')
        last = self.wait_for(first['jobId'], lambda view: view.get('phase') == 'END')
        self.assertEqual((last['state'], last['routerFinal']), ('FAIL', 'FAIL'))

    def test_existing_router_verifies_through_its_own_acceptance_receipt(self):
        # The real router is read-only here; its existing dispatcher doubles intercept every launch.
        state_tmp = tempfile.TemporaryDirectory(prefix='agy-proof-', dir=CLI.parents[1] / 'var')
        self.addCleanup(state_tmp.cleanup)
        jobs = Path(state_tmp.name)
        scenario = self.root / 'scenario.json'
        proc_snapshot = self.root / 'procs.json'
        dispatcher_receipt = self.root / 'dispatcher.json'
        proc_snapshot.write_text('{"procs": [], "freeGB": 32, "cpu": 5}', encoding='utf-8')
        scenario.write_text('{}', encoding='utf-8')
        self.env.update(AWX_AGY_SUPERVISION_ROOT=str(jobs), AWX_AGY_ROUTE_SCRIPT=str(LIVE_ROUTER),
                        AWX_AUTO_ROUTE_MOCK=str(LIVE_ROUTER.parent / 'tests' / 'mock_dispatcher.py'),
                        AWX_AUTO_ROUTE_TEST_PROCS=str(proc_snapshot), AWX_MOCK_SCENARIO=str(scenario),
                        AWX_MOCK_BASE=str(self.root), AWX_MOCK_RECORD=str(dispatcher_receipt))
        for key in ('AWX_AUTO_ROUTE_DEPTH', 'DEVIN_SUB_DEPTH', 'AWX_AUTO_ROUTE_DISABLE'):
            self.env.pop(key, None)
        self.brief.write_text('Fix scripts/synthetic_fixture.py. docs/example.md is reference only.\n'
                              'Acceptance: verify the fixture.', encoding='utf-8')
        code, out = self.cli('start', '--brief', str(self.brief), '--lane', 'devin', '--access', 'edit',
                             '--allow', 'scripts/synthetic_fixture.py', '--seconds', '15')
        self.assertEqual(code, 0, out)
        devin_args = json.loads(dispatcher_receipt.read_text(encoding='utf-8'))['argv']
        self.assertEqual([devin_args[i + 1] for i, arg in enumerate(devin_args) if arg == '--allow'],
                         ['scripts/synthetic_fixture.py'])
        staged = scenario.with_suffix('.next')
        staged.write_text(json.dumps({'devin_state': 'DONE', 'result_md': 'RESULT: PARTIAL - checks pending',
                                      'result_json': {'status': 'PARTIAL', 'acceptance': [{'status': 'NOT_RUN'}]},
                                      'codex_exit': '0', 'codex_msg': 'RESULT: PASS - synthetic fixture',
                                      'codex_acceptance': 'pass', 'codex_receipt': 'valid'}), encoding='utf-8')
        staged.replace(scenario)
        final = self.wait_for(out['jobId'], lambda view: view['state'] == 'REVIEW_REQUIRED')
        self.assertEqual((final['routeId'], final['phase'], final['routerFinal']), (out['routeId'], 'END', 'PASS'))
        codex_args = json.loads(Path(str(dispatcher_receipt) + '.codex').read_text(encoding='utf-8'))['argv']
        self.assertEqual(codex_args[codex_args.index('-Sandbox') + 1], 'read-only')
        ledger = json.loads((jobs / out['jobId'] / 'router' / 'ledger.json').read_text(encoding='utf-8'))
        self.assertEqual([row['codex_acceptance_status'] for row in ledger.values()], ['PASS'])


if __name__ == '__main__':
    unittest.main()
