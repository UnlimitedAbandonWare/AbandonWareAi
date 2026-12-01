"""Exercise Sub registration before the existing native dispatcher boundary."""
import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from scripts import devin_runner, agy_fanout, agy_devin

BRIDGE_PATH = Path.home() / 'grokbot-tools/devin-sub/devin_sub.py'
spec = importlib.util.spec_from_file_location('subfirst_fixture_bridge', BRIDGE_PATH)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class SubFirstTests(unittest.TestCase):
    def setUp(self):
        isolated = tempfile.TemporaryDirectory()
        self.addCleanup(isolated.cleanup)
        patcher = mock.patch.multiple(bridge, TICK_LOCK=os.path.join(isolated.name, 'tick.lock'),
            TICK_PID=os.path.join(isolated.name, 'tick.pid'), LOG_F=os.path.join(isolated.name, 'sub.log'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_runner_submits_original_brief_through_sub_cli(self):
        receipt = dict(ok=True, started=True, runDir='fixture', subRunId='sub-fixture')
        proc = subprocess.CompletedProcess([], 0, json.dumps(receipt), '')
        for legacy_model in ('swe-2-max', 'swe-2-flash-max'):
            with self.subTest(legacy_model=legacy_model):
                command = ['powershell', '-File', str(devin_runner.DEFAULT_DISPATCH_PS1),
                           '-Brief', 'fixture.txt', '-Model', legacy_model, '-Mode', 'smart', '-DryRun']
                with mock.patch.object(devin_runner, '_run_dispatch_capture', return_value=proc) as run:
                    devin_runner._submit_dispatch(command)
                argv = run.call_args.args[0]
                self.assertIn('submit-brief', argv)
                self.assertNotIn('-File', argv)
                self.assertIn('--dry-run', argv)
                self.assertEqual(argv[argv.index('--mode') + 1], 'smart')
                self.assertEqual(argv[argv.index('--model') + 1], legacy_model)

    def test_active_legacy_spec_reuses_same_orchestration_run(self):
        goal = "Read a synthetic model routing fixture."
        acceptance = ["Report the model routing fixture output."]
        initial = "existing-legacy-run"
        old_hash = bridge.spec_hash(goal, [], acceptance, "read-only", "swe-2-max")
        session = "a" * 24
        ledger = {old_hash: initial, f"grok-session:{session}:{old_hash}": initial}
        row = {"id": initial, "state": "RUNNING", "outRel": "var/test"}
        policy = mock.Mock()
        policy.check_free_window.return_value = {"expired": False}
        policy.check_model_admission.return_value = {"ok": True}
        with tempfile.TemporaryDirectory() as ledger_dir, mock.patch.multiple(
            bridge, cfg=lambda: {"model": "swe-2-1-max"},
            _load_swe21_policy=lambda: policy, ledger_get=lambda: ledger,
            ledger_lock=contextlib.nullcontext, load_rec=lambda _: row,
            ensure_ticker=lambda: True, LEDGER_F=str(Path(ledger_dir) / 'ledger.json'),
        ):
            result = bridge.delegate(goal, acceptance, access="read-only", model="auto",
                                     orchestration_session=session)
        self.assertEqual((result["deduped"], result["run_id"]), (True, initial))

    def test_pending_sub_receipt_is_queued_without_fake_native_run(self):
        proc = subprocess.CompletedProcess([], 0, json.dumps(dict(
            ok=True, started=False, queued=True, state='PENDING', subRunId='sub-fixture')), '')
        parsed, reason = devin_runner._dispatch_receipt(proc)
        self.assertIsNotNone(parsed, reason)
        self.assertFalse(parsed['started'])

    def test_fanout_devin_uses_the_same_sub_entrypoint(self):
        argv = agy_fanout.devin_submit_argv(Path('fixture.txt'), True)
        self.assertIn('submit-brief', argv)
        self.assertNotIn(str(agy_fanout.DEVIN_PS1), argv)
        self.assertIn('--dry-run', argv)

    def test_disabled_sub_never_falls_back_to_native_dispatch(self):
        with mock.patch.dict(os.environ, {'DEVIN_SUB_DISABLE': '1'}), \
                mock.patch.object(bridge, 'run_ps1') as native:
            result = bridge.submit_brief('missing.txt')
        self.assertFalse(result['ok'])
        native.assert_not_called()

    def exercise_submission(self, outcome='RUNNING', dry=False):
        """Register a brief, then let the single existing ticker dispatch it exactly once."""
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        base = Path(root.name)
        brief = base / 'PASTE_DEVIN_fixture.txt'
        brief.write_bytes(b'Access: read-only\r\nAcceptance: original contract\r\n')
        before = brief.read_bytes()
        observed = []
        def launch(rec, dry=False):
            saved = bridge.load_rec(rec['id'])
            observed.append((saved, rec['brief'], ticker.called))
            rec.update(state='DRY_OK' if dry else outcome, pid=123 if outcome == 'RUNNING' else 0,
                       runDir='native-fixture' if outcome == 'RUNNING' else '')
            return rec
        with mock.patch.multiple(bridge, RUNS=str(base / 'runs'), REPO=str(base),
                LEDGER_F=str(base / 'ledger.json'),
                TICK_LOCK=str(base / 'tick.lock'), TICK_PID=str(base / 'tick.pid')), \
                mock.patch.dict(os.environ, {'DEVIN_SUB_DISABLE': '0', 'DEVIN_SUB_DEPTH': '0'}), \
                mock.patch.object(bridge, 'cfg', return_value=dict(model='swe-2-max', ownMaxInFlight=999, minFreeRamGB=1)), \
                mock.patch.object(bridge, 'ensure_ticker', return_value={'ok': True}) as ticker, \
                mock.patch.object(bridge, 'start_devin', side_effect=launch) as native:
            result = bridge.submit_brief(str(brief), dry_run=dry)
            registration_native_calls = native.call_count   # 0 live / 1 dry by contract
            ticker.reset_mock()
            duplicate = bridge.submit_brief(str(brief), dry_run=dry)
            self.assertEqual(before, brief.read_bytes())
            if not dry:
                self.assertEqual(0, registration_native_calls)      # registration is intake only
                self.assertEqual('PENDING', result['state'])
                self.assertTrue(result['queued'])
                self.assertFalse(result['started'])
                self.assertEqual(result['subRunId'], duplicate['subRunId'])
                self.assertTrue(duplicate['deduped'])
                self.assertEqual(1, ticker.call_count)              # live queued record re-arms
                bridge.tick(start=True)                             # the single ticker dispatches
                self.assertEqual(1, native.call_count)
                if outcome == 'PENDING':
                    bridge.tick(start=True)                         # deferred: ticker retries
                    self.assertEqual(2, native.call_count)
                elif outcome == 'DELIVERY_UNKNOWN':
                    bridge.tick(start=True)                         # terminal: never replayed
                    self.assertEqual(1, native.call_count)
            after = bridge.load_rec(result['subRunId'])
        return observed, result, after

    def test_durable_registration_and_ticker_precede_dispatch(self):
        observed, result, after = self.exercise_submission()
        saved, path, ticker_called = observed[0]
        self.assertEqual('DISPATCHING', saved['state'])            # durable claim precedes dispatch
        self.assertEqual('queued_dispatch_in_progress', saved['reason'])
        self.assertEqual(os.getpid(), saved['registrationPid'])
        self.assertEqual(saved['brief'], path)
        self.assertEqual(64, len(saved['sourceBriefSha256']))
        self.assertTrue(ticker_called)
        self.assertEqual('PENDING', result['state'])               # registration returned queued
        self.assertFalse(result['started'])
        self.assertEqual('RUNNING', after['state'])                # the ticker completed the handoff

    def test_queued_and_unknown_submission_are_not_redispatched(self):
        for state in ('PENDING', 'DELIVERY_UNKNOWN'):
            with self.subTest(state=state):
                _, result, after = self.exercise_submission(state)
                self.assertFalse(result['started'])
                self.assertEqual('PENDING', result['state'])       # registration is always PENDING
                self.assertEqual(state, after['state'])            # outcome lands via the ticker

    def test_dry_run_does_not_start_ticker_or_save_live_intent(self):
        observed, result, after = self.exercise_submission(dry=True)
        self.assertIsNone(observed[0][0])                          # no live intent precedes a dry call
        self.assertFalse(observed[0][2])
        self.assertTrue(result['dryRun'])
        self.assertEqual('DRY_OK', result['state'])
        self.assertEqual('DRY_OK', after['state'])

    def test_changed_queued_brief_blocks_before_native_launch(self):
        with tempfile.TemporaryDirectory() as folder:
            brief = Path(folder) / 'PASTE_DEVIN_fixture.txt'
            brief.write_text('changed', encoding='utf-8')
            rec = dict(id='fixture', brief=str(brief), sourceBriefSha256='0' * 64,
                       tries=0, state='PENDING')
            with mock.patch.object(bridge, 'run_ps1') as native:
                bridge.start_devin(rec)
        native.assert_not_called()
        self.assertEqual('BLOCKED', rec['state'])
        self.assertEqual('source_brief_changed', rec['reason'])

    def test_waiting_preview_is_not_success(self):
        receipt = bridge.brief_receipt(dict(id='fixture', state='DRY_WAIT', dryRun=True))
        self.assertFalse(receipt['ok'])

    def test_fanout_retains_sub_identity_while_queued(self):
        receipt = dict(ok=True, started=False, queued=True, state='PENDING', subRunId='fixture',
                       sourceBriefSha256='a' * 64)
        lane = dict(kind='devin', dispatchExit=0, dispatchOut=json.dumps(receipt))
        agy_fanout.dispatch_result(lane, False)
        self.assertEqual('PENDING', lane['state'])
        self.assertEqual('fixture', lane['subRunId'])

    def test_fanout_binds_only_exact_sub_record(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source = base / 'PASTE_DEVIN_fixture.txt'
            source.write_text('fixture', encoding='utf-8')
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            record = base / 'sub' / 'fixture' / 'sub-run.json'
            record.parent.mkdir(parents=True)
            run = base / 'native' / 'bound'
            lane = dict(kind='devin', brief=str(source), subRunId='fixture',
                        sourceBriefSha256=digest, state='PENDING')
            row = dict(id='fixture', brief=str(source), sourceBriefSha256=digest,
                       state='RUNNING', runDir=str(run))
            record.write_text(json.dumps(row), encoding='utf-8')
            with mock.patch.object(agy_fanout, 'DEVIN_SUB_RUNS', base / 'sub'), \
                    mock.patch.object(agy_fanout, 'DEVIN_RUNS', base / 'native'), \
                    mock.patch.object(agy_fanout, 'find_devin_run') as fallback:
                self.assertEqual(run, agy_fanout.resolve_run(lane))
                row['id'] = 'wrong'
                record.write_text(json.dumps(row), encoding='utf-8')
                self.assertIsNone(agy_fanout.resolve_run(lane))
                fallback.assert_not_called()

    def test_pending_sub_stays_pending_after_observation_timeout(self):
        lane = dict(lane='A', kind='devin', state='PENDING', subRunId='fixture')
        with mock.patch.object(agy_fanout, 'procs', return_value=[]), \
                mock.patch.object(agy_fanout, 'resolve_run', return_value=None):
            agy_fanout.verify([lane], 0)
        self.assertEqual('PENDING', lane['state'])

    def test_agy_launch_reports_queue_without_claiming_started(self):
        receipt = dict(ok=True, queued=True, started=False, subRunId='fixture')
        output = io.StringIO()
        with mock.patch.object(agy_devin, '_run_outside_job', return_value=(0, json.dumps(receipt))), \
                mock.patch.object(agy_devin, '_verify_devin_started') as verify, \
                contextlib.redirect_stdout(output):
            code = agy_devin._launch_and_confirm(['fixture'], 1)
        self.assertEqual(0, code)
        self.assertIn('QUEUED subRunId=fixture', output.getvalue())
        verify.assert_not_called()

    def test_wait_observes_exact_registered_sub_without_dispatch(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            record = base / 'runs/fixture/sub-run.json'
            record.parent.mkdir(parents=True)
            brief = base / 'PASTE_DEVIN_fixture.txt'
            native = base / 'native/bound'
            row = dict(id='fixture', brief=str(brief), sourceBriefSha256='a' * 64,
                       state='RUNNING', pid=123, runDir=str(native))
            record.write_text(json.dumps(row), encoding='utf-8')
            with mock.patch.object(devin_runner, 'DEFAULT_SUB_CLI', base / 'devin_sub.py'), \
                    mock.patch.object(devin_runner, 'DEFAULT_RUNS_DIR', base / 'native'), \
                    mock.patch.object(devin_runner.subprocess, 'run') as launch:
                result = devin_runner.wait_for_sub_start(dict(subRunId='fixture',
                    sourceBriefSha256='a' * 64), brief, 1)
            self.assertEqual(str(native), result['runDir'])
            self.assertFalse(result['queued'])
            launch.assert_not_called()

    def test_lost_native_receipt_never_adopts_an_unbound_run(self):
        with tempfile.TemporaryDirectory() as folder:
            brief = Path(folder) / 'PASTE_DEVIN_fixture.txt'
            brief.write_bytes(b'fixture')
            rec = dict(id='fixture', state='DISPATCHING', brief=str(brief),
                       sourceBriefSha256=hashlib.sha256(b'fixture').hexdigest())
            with mock.patch.object(bridge, 'run_ps1', return_value=''), \
                    mock.patch.object(bridge.os, 'listdir') as scan:
                bridge.start_devin(rec)
            self.assertEqual('DELIVERY_UNKNOWN', rec['state'])
            scan.assert_not_called()

    def test_auto_shares_one_wait_budget(self):
        with tempfile.TemporaryDirectory() as folder:
            brief = Path(folder) / 'PASTE_DEVIN_fixture.txt'
            brief.write_text('Access: read-only', encoding='utf-8')
            queued = dict(ok=True, queued=True, started=False, subRunId='fixture')
            running = dict(ok=True, queued=False, started=True, runDir=str(Path(folder) / 'native'))
            proc = subprocess.CompletedProcess([], 0, '', '')
            args = argparse.Namespace(brief=str(brief), wait_slot=0, again=False,
                force=False, dry_run=False, no_wait=False, timeout=10, poll=1)
            with mock.patch.multiple(devin_runner, cmd_reap=mock.DEFAULT,
                    cmd_preflight=mock.DEFAULT, wait_for_capacity=mock.DEFAULT,
                    wait_for_singleton=mock.DEFAULT, check_channel_dedup=mock.DEFAULT,
                    _submit_dispatch=mock.DEFAULT, wait_for_sub_start=mock.DEFAULT,
                    _wait_for_run=mock.DEFAULT) as mocks, \
                    mock.patch.object(devin_runner.time, 'monotonic', side_effect=[100, 100, 109]), \
                    contextlib.redirect_stdout(io.StringIO()):
                mocks['cmd_preflight'].return_value = 0
                mocks['wait_for_capacity'].return_value = (True, {})
                mocks['wait_for_singleton'].return_value = (True, {})
                mocks['check_channel_dedup'].return_value = None
                mocks['_submit_dispatch'].return_value = (proc, queued, '', 0)
                mocks['wait_for_sub_start'].return_value = running
                mocks['_wait_for_run'].return_value = dict(status='DONE')
                devin_runner.cmd_auto(args)
                self.assertLessEqual(mocks['_wait_for_run'].call_args.kwargs['timeout_sec'], 1)

    def test_busy_parent_does_not_preempt_sub_registration(self):
        with tempfile.TemporaryDirectory() as folder:
            brief = Path(folder) / 'PASTE_DEVIN_fixture.txt'
            brief.write_text('Access: read-only', encoding='utf-8')
            queued = dict(ok=True, queued=True, started=False, subRunId='fixture')
            proc = subprocess.CompletedProcess([], 0, '', '')
            args = argparse.Namespace(brief=str(brief), wait_slot=1, again=False,
                force=False, dry_run=False, no_wait=True)
            with mock.patch.multiple(devin_runner, cmd_reap=mock.DEFAULT,
                    cmd_preflight=mock.DEFAULT, wait_for_capacity=mock.DEFAULT,
                    wait_for_singleton=mock.DEFAULT, check_channel_dedup=mock.DEFAULT,
                    _submit_dispatch=mock.DEFAULT) as mocks, contextlib.redirect_stdout(io.StringIO()):
                mocks['cmd_preflight'].return_value = 0
                mocks['wait_for_capacity'].return_value = (False, dict(reason='low_ram'))
                mocks['wait_for_singleton'].return_value = (False, dict(state='held'))
                mocks['check_channel_dedup'].return_value = None
                mocks['_submit_dispatch'].return_value = (proc, queued, '', 0)
                self.assertEqual(0, devin_runner.cmd_auto(args))
                mocks['_submit_dispatch'].assert_called_once()
                mocks['wait_for_capacity'].assert_not_called()
                mocks['wait_for_singleton'].assert_not_called()

    def test_registered_model_survives_configuration_drift(self):
        rec = dict(id='fixture', brief='fixture', requestedModel='requested-fixture')
        receipt = dict(ok=True, started=True, pid=123, runDir='native-fixture')
        with mock.patch.object(bridge, 'cfg', return_value=dict(model='changed-fixture')), \
                mock.patch.object(bridge, 'run_ps1', return_value=json.dumps(receipt)) as native:
            bridge.start_devin(rec)
        argv = native.call_args.args[0]
        self.assertEqual('requested-fixture', argv[argv.index('-Model') + 1])
        self.assertEqual('requested-fixture', rec['modelArg'])

    def test_orphaned_registration_is_unknown_without_replay(self):
        for code, expected in ((0, 'DELIVERY_UNKNOWN'), (1, 'DISPATCHING')):
            rec = dict(id='fixture', trackingOnly=True, state='DISPATCHING', registrationPid=123456)
            proc = subprocess.CompletedProcess([], code, 'INFO: No tasks found.', '')
            with mock.patch.object(bridge.subprocess, 'run', return_value=proc):
                bridge.reconcile_brief_intent(rec)
            self.assertEqual(expected, rec['state'])

    def test_queued_original_brief_is_claimed_before_each_native_attempt(self):
        rec = dict(id='fixture', state='PENDING', sourceBriefSha256='a' * 64, verifies=[])
        saved = []
        def launch(row):
            self.assertTrue(saved)
            self.assertEqual('DISPATCHING', saved[-1]['state'])
            self.assertEqual(os.getpid(), saved[-1]['registrationPid'])
            row.update(state='RUNNING')
        with mock.patch.object(bridge, 'cfg', return_value=dict(ownMaxInFlight=999)), \
                mock.patch.object(bridge, 'all_recs', return_value=[rec]), \
                mock.patch.object(bridge, 'load_rec', return_value=rec), \
                mock.patch.object(bridge, 'save_rec', side_effect=lambda row: saved.append(dict(row))), \
                mock.patch.object(bridge, 'start_devin', side_effect=launch):
            bridge.tick(start=True)

    def test_queued_dispatch_exception_is_unknown_and_never_replayed(self):
        rec = dict(id='fixture', state='PENDING', sourceBriefSha256='a' * 64, verifies=[])
        saved = []
        with mock.patch.object(bridge, 'cfg', return_value=dict(ownMaxInFlight=999)), \
                mock.patch.object(bridge, 'all_recs', return_value=[rec]), \
                mock.patch.object(bridge, 'load_rec', return_value=rec), \
                mock.patch.object(bridge, 'save_rec', side_effect=lambda row: saved.append(dict(row))), \
                mock.patch.object(bridge, 'start_devin', side_effect=OSError('private details')) as native:
            bridge.tick(start=True)
            bridge.tick(start=True)
            native.assert_called_once()
        self.assertEqual('DELIVERY_UNKNOWN', saved[-1]['state'])
        self.assertEqual('dispatch_exception:OSError', saved[-1]['reason'])


if __name__ == '__main__':
    unittest.main()
