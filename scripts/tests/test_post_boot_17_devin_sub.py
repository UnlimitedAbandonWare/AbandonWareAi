import hashlib
import importlib.util
import json
import os
import tempfile
import unittest
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir, os.pardir))
STAGED = os.path.join(ROOT, 'data', 'agent-handoff', 'post-boot-20261127', 'staged_patches', 'w17', 'devin_sub.py')


def load_staged_module():
    spec = importlib.util.spec_from_file_location('devin_sub_w17_candidate', STAGED)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestPostBoot17DevinSub(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = self.tmp.name
        self.mod = load_staged_module()
        self.mod.RUNS = os.path.join(self.base, 'runs')
        self.mod.LEDGER_F = os.path.join(self.base, 'ledger.json')
        self.mod.LOG_F = os.path.join(self.base, 'devin_sub.log')
        self.mod.CONFIG_F = os.path.join(self.base, 'devin_sub.config.json')
        self.mod.ACTIVE_INDEX = os.path.join(self.base, 'active_index.json')
        self.mod.INDEX_LOCK = self.mod.ACTIVE_INDEX + '.lock'
        self.mod.TICK_LOCK = os.path.join(self.base, 'tick.lock')
        self.mod.TICK_PID = os.path.join(self.base, 'tick.pid')
        self.mod.DISPATCH_STATE = os.path.join(self.base, 'dispatch-state.json')
        self.mod.DISPATCH_RUNS = os.path.join(self.base, 'native-runs')
        self.mod.REPO = self.base
        os.makedirs(self.mod.RUNS, exist_ok=True)
        os.makedirs(self.mod.DISPATCH_RUNS, exist_ok=True)
        self.policy_patcher = mock.patch.object(self.mod, '_load_swe21_policy', lambda: None)
        self.policy_patcher.start()

    def tearDown(self):
        self.policy_patcher.stop()
        self.tmp.cleanup()

    def write_json(self, path, obj):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)

    def make_run(self, rid, rec=None, brief_text=None):
        run_dir = os.path.join(self.mod.RUNS, rid)
        os.makedirs(run_dir, exist_ok=True)
        brief = os.path.join(run_dir, 'PASTE_DEVIN_codexsub-%s.txt' % rid)
        with open(brief, 'w', encoding='utf-8', newline='\r\n') as f:
            f.write(brief_text if brief_text is not None else 'post-boot test brief for %s\n' % rid)
        if rec is not None:
            self.write_json(os.path.join(run_dir, 'sub-run.json'), rec)
        return run_dir, brief

    def test_patch_diff_is_well_formed(self):
        patch_path = os.path.join(os.path.dirname(STAGED), 'patch.diff')
        with open(patch_path, encoding='utf-8') as f:
            text = f.read()
        self.assertTrue(text.startswith('--- a/C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py\n'))
        self.assertIn('\n+++ b/data/agent-handoff/post-boot-20261127/staged_patches/w17/devin_sub.py\n', text)
        self.assertIn('\n@@ ', text)
        self.assertIn('POST_BOOT_RECOVERY_STATES', text)
        self.assertIn('reconcile_post_boot_run', text)

    def test_wjson_atomic_for_sub_run_and_ledger(self):
        rid = '20261127-180001-atomic-write-abc123'
        rec = {
            'id': rid,
            'state': 'PENDING',
            'outRel': 'data/agent-handoff/devin-sub/' + rid,
            'acceptance': [],
            'verifies': [],
            'pid': 0,
            'runDir': '',
        }
        events = []
        real_fsync = self.mod.os.fsync
        real_replace = self.mod.os.replace

        def traced_fsync(fd):
            events.append(('fsync', fd))
            return real_fsync(fd)

        def traced_replace(src, dst):
            events.append(('replace', src, dst))
            return real_replace(src, dst)

        with mock.patch.object(self.mod, '_index_track', lambda rec: None), \
                mock.patch.object(self.mod.os, 'fsync', side_effect=traced_fsync), \
                mock.patch.object(self.mod.os, 'replace', side_effect=traced_replace):
            self.mod.save_rec(rec)
            self.mod.wjson(self.mod.LEDGER_F, {'hash-1': rid})

        kinds = [event[0] for event in events]
        self.assertEqual(['fsync', 'replace', 'fsync', 'replace'], kinds)
        with open(self.mod.rec_path(rid), encoding='utf-8') as f:
            self.assertEqual(rid, json.load(f)['id'])
        with open(self.mod.LEDGER_F, encoding='utf-8') as f:
            self.assertEqual({'hash-1': rid}, json.load(f))
        leftovers = []
        for base, _dirs, files in os.walk(self.base):
            leftovers.extend(name for name in files if name.startswith('.wjson-'))
        self.assertEqual([], leftovers)

    def test_nul_sub_run_quarantined_and_tick_reconciles_without_crash(self):
        rid = '20261127-180717-test-nul-abc123'
        run_dir, brief = self.make_run(rid)
        raw = b'\x00' * 2227
        with open(os.path.join(run_dir, 'sub-run.json'), 'wb') as f:
            f.write(raw)

        rec = self.mod.load_rec(rid)

        self.assertIsNotNone(rec)
        self.assertEqual('INTERRUPTED_REBOOT', rec['state'])
        self.assertEqual(2227, rec['quarantinedBytes'])
        self.assertEqual(hashlib.sha256(raw).hexdigest(), rec['quarantinedSha256'])
        qpath = rec.get('quarantinedRaw')
        self.assertTrue(qpath and os.path.isfile(qpath), qpath)
        with open(qpath, 'rb') as f:
            self.assertEqual(raw, f.read())
        with open(os.path.join(run_dir, 'sub-run.json'), 'rb') as f:
            repaired = f.read()
        self.assertNotIn(b'\x00', repaired)
        self.assertEqual(brief, rec.get('brief'))

        outcome = self.mod._tick_mutations(start=False)
        self.assertIn('progress', outcome)
        after = self.mod.load_rec(rid)
        self.assertEqual('NEEDS_CONFIRM', after['state'])
        self.assertEqual('interrupted_reboot_delivery_unproven', after['reason'])
        self.assertEqual('manual_confirmation_required', after['postBootRecovery'])
        status = self.mod.status(rid)
        self.assertTrue(status['ok'])
        self.assertEqual('NEEDS_CONFIRM', status['state'])

    def test_deferred_pre_reboot_resumes_pending_only_when_no_delivery_exists(self):
        rid = '20261127-180721-test-deferred-abc123'
        run_dir, brief = self.make_run(rid)
        rec = {
            'id': rid,
            'state': 'DEFERRED_PRE_REBOOT',
            'reason': '',
            'pid': 0,
            'runDir': '',
            'brief': brief,
            'outRel': 'data/agent-handoff/devin-sub/' + rid,
            'acceptance': ['acceptance'],
            'verifies': [],
            'requestedModel': 'swe-2-1-max',
        }
        self.write_json(os.path.join(run_dir, 'sub-run.json'), rec)

        outcome = self.mod._tick_mutations(start=False)

        self.assertIn('progress', outcome)
        after = self.mod.load_rec(rid)
        self.assertEqual('PENDING', after['state'])
        self.assertEqual('post_boot_resume', after['reason'])
        self.assertEqual('deferred_pending_requeued', after['postBootRecovery'])
        self.assertEqual(0, after['pid'])
        self.assertEqual('', after['runDir'])

    def make_confirmed_dispatch(self, brief, pid):
        with open(brief, 'rb') as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        run_dir = os.path.join(self.mod.DISPATCH_RUNS, '20261127-190000_confirmed_' + digest[:8])
        output_dir = os.path.join(run_dir, 'runner-output')
        os.makedirs(output_dir, exist_ok=True)
        prompt = os.path.join(run_dir, 'PROMPT.txt')
        with open(brief, 'rb') as src, open(prompt, 'wb') as dst:
            dst.write(src.read())
        generation = 'generation-postboot-test'
        model = 'swe-2-1-max'
        entry = {
            'brief': brief,
            'runDir': run_dir,
            'pid': pid,
            'generation': generation,
            'model': model,
            'requestedModel': 'swe-2-1-max',
            'reasoningEffort': 'max',
            'startedAt': '2026-11-27T09:59:00+00:00',
            'billing': {},
        }
        self.write_json(os.path.join(run_dir, 'meta.json'), dict(entry))
        record = {
            'scope': 'devin-dispatch',
            'pid': pid,
            'launchObservation': {'confirmed': True, 'state': 'started', 'pid': pid},
            'commandArgv': ['devin.exe', '--model', model, '--prompt-file', prompt],
        }
        self.write_json(os.path.join(output_dir, 'run.json'), record)
        return digest, {'runs': {digest: entry}}, run_dir, prompt

    def test_interrupted_reboot_adopts_exact_live_dispatch_without_duplicate(self):
        rid = '20261127-180713-test-live-abc123'
        _run_dir, brief = self.make_run(rid)
        pid = 43210
        _digest, dispatch_state, native_dir, prompt = self.make_confirmed_dispatch(brief, pid)
        rec = {'id': rid, 'state': 'INTERRUPTED_REBOOT', 'briefPath': brief}

        with mock.patch.object(self.mod, 'alive', lambda value: int(value or 0) == pid), \
                mock.patch.object(self.mod, 'process_command_line',
                                  lambda value: 'devin.exe --model swe-2-1-max --prompt-file "%s"' % prompt), \
                mock.patch.object(self.mod, 'start_devin', side_effect=AssertionError('must not relaunch')):
            result = self.mod.reconcile_post_boot_run(rec, lambda: dispatch_state)
            live_bound = self.mod.run_pid_alive(result)

        self.assertEqual('RUNNING', result['state'])
        self.assertEqual(pid, result['pid'])
        self.assertEqual(native_dir, result['runDir'])
        self.assertEqual('dispatch_adopted_live', result['postBootRecovery'])
        self.assertTrue(live_bound)

    def test_deferred_with_confirmed_live_dispatch_adopts_instead_of_requeue(self):
        rid = '20261127-180721-test-live-abc123'
        _run_dir, brief = self.make_run(rid)
        pid = 43212
        _digest, dispatch_state, native_dir, prompt = self.make_confirmed_dispatch(brief, pid)
        rec = {
            'id': rid,
            'state': 'DEFERRED_PRE_REBOOT',
            'brief': brief,
            'pid': 0,
            'runDir': '',
            'requestedModel': 'swe-2-1-max',
        }

        with mock.patch.object(self.mod, 'alive', lambda value: int(value or 0) == pid), \
                mock.patch.object(self.mod, 'process_command_line',
                                  lambda value: 'devin.exe --model swe-2-1-max --prompt-file "%s"' % prompt), \
                mock.patch.object(self.mod, 'start_devin', side_effect=AssertionError('must not relaunch')):
            result = self.mod.reconcile_post_boot_run(rec, lambda: dispatch_state)
            live_bound = self.mod.run_pid_alive(result)

        self.assertEqual('RUNNING', result['state'])
        self.assertEqual(pid, result['pid'])
        self.assertEqual(native_dir, result['runDir'])
        self.assertEqual('dispatch_adopted_live', result['postBootRecovery'])
        self.assertTrue(live_bound)

    def test_unconfirmed_dispatch_entry_waits_then_manual_without_requeue(self):
        rid = '20261127-180721-test-unconfirmed-abc123'
        _run_dir, brief = self.make_run(rid)
        with open(brief, 'rb') as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        missing_native = os.path.join(self.mod.DISPATCH_RUNS, 'missing-native-run')
        entry = {
            'brief': brief,
            'runDir': missing_native,
            'pid': 43213,
            'generation': 'generation-unconfirmed-test',
            'model': 'swe-2-1-max',
            'requestedModel': 'swe-2-1-max',
        }
        dispatch_state = {'runs': {digest: entry}}
        rec = {'id': rid, 'state': 'DEFERRED_PRE_REBOOT', 'brief': brief, 'pid': 0, 'runDir': ''}

        first = self.mod.reconcile_post_boot_run(rec, lambda: dispatch_state)
        self.assertEqual('DEFERRED_PRE_REBOOT', first['state'])
        self.assertEqual('delivery_unconfirmed_waiting', first['postBootRecovery'])
        second = self.mod.reconcile_post_boot_run(first, lambda: dispatch_state)
        self.assertEqual('DEFERRED_PRE_REBOOT', second['state'])
        third = self.mod.reconcile_post_boot_run(second, lambda: dispatch_state)
        self.assertEqual('NEEDS_CONFIRM', third['state'])
        self.assertEqual('delivery_unconfirmed_no_requeue', third['postBootRecovery'])
        self.assertNotEqual('PENDING', third['state'])

    def test_recycled_pid_is_not_live_and_never_requeues_interrupted_run(self):
        rid = '20261127-180713-test-reused-abc123'
        _run_dir, brief = self.make_run(rid)
        pid = 43211
        _digest, dispatch_state, _native_dir, prompt = self.make_confirmed_dispatch(brief, pid)
        rec = {'id': rid, 'state': 'INTERRUPTED_REBOOT', 'briefPath': brief}

        with mock.patch.object(self.mod, 'alive', lambda value: int(value or 0) == pid), \
                mock.patch.object(self.mod, 'process_command_line', lambda value: 'python.exe unrelated.py'), \
                mock.patch.object(self.mod, 'start_devin', side_effect=AssertionError('must not relaunch')):
            result = self.mod.reconcile_post_boot_run(rec, lambda: dispatch_state)
            reused_pid_bound = self.mod.run_pid_alive(result)

        self.assertNotEqual('PENDING', result['state'])
        self.assertEqual('dispatch_adopted_pid_not_bound', result['postBootRecovery'])
        self.assertFalse(reused_pid_bound)
        self.assertTrue(os.path.isfile(prompt))


if __name__ == '__main__':
    unittest.main()
