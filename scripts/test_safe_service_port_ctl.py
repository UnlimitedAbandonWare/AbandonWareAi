"""Unit tests for safe_service_port_ctl.py.

Every Win32_Process / Get-NetTCPConnection probe is mocked: no test ever
touches a live port or a real process.
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).with_name('safe_service_port_ctl.py')
SPEC = importlib.util.spec_from_file_location('safe_service_port_ctl', SCRIPT)
CTL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CTL)

CREATED = '2026-11-25T06:54:04.0000000+00:00'
RUN_NAME = 'main-' + datetime.fromisoformat(
    CREATED).astimezone().strftime('%Y%m%d-%H%M%S') + '-ab12cd'
ARGFILE_REL = 'run/g2-runtime/runs/%s/java.args' % RUN_NAME
ROOT = str(CTL.REPO_ROOT).replace('\\', '/')
ARGFILE_TEXT = '\n'.join([
    '"-jar"',
    '"%s/run/g2-runtime/releases/boot-edb17bb6c1b196814291/app.jar"' % ROOT,
    '"--server.port=18180"',
    '"--management.server.port=18181"',
    '"--netty.port=18182"',
    '"--awx.runtime.role=main"',
    '"--awx.runtime.run-id=%s"' % RUN_NAME,
    '"--spring.profiles.active=local,meta-display"',
])
CP_CMD = (r'C:\jdk\jdk-17.0.13\bin\java.exe -cp '
          r'C:\AbandonWare\demo-1\demo-1\src\build\classes;'
          r'C:\AbandonWare\demo-1\demo-1\src\build\libs\x.jar '
          r'com.example.lms.LmsApplication --server.port=18180')


def fake_proc(pid=4242, cmd=None, name='java.exe', created=CREATED):
    if cmd is None:
        cmd = r'C:\jdk\jdk-17.0.13\bin\java.exe @' + ARGFILE_REL
    return {'pid': pid, 'ppid': 1, 'name': name,
            'exe': r'C:\jdk\jdk-17.0.13\bin\java.exe',
            'commandLine': cmd, 'created': created,
            'commandHash': hashlib.sha256(cmd.encode('utf-8')).hexdigest()}


def run_cli(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = CTL.main(argv)
    return code, buf.getvalue()


class InspectTests(unittest.TestCase):

    def _patch(self, listeners, proc, argfile_text=ARGFILE_TEXT):
        arg_path = CTL.REPO_ROOT / ARGFILE_REL
        return [
            mock.patch.object(CTL, 'list_listeners', return_value=list(listeners)),
            mock.patch.object(CTL, 'get_process', return_value=proc),
            mock.patch.object(CTL, '_argfile_candidates', return_value=[arg_path]),
            mock.patch.object(CTL, '_load_argfile', return_value=argfile_text),
            mock.patch.object(CTL, '_manifest_owned', return_value=None),
        ]

    def test_inspect_owned_argfile_exit0(self):
        proc = fake_proc()
        for p in self._patch([4242], proc):
            p.start()
        self.addCleanup(mock.patch.stopall)
        code, out = run_cli(['inspect', '--port', '18180', '--json'])
        rep = json.loads(out)
        self.assertEqual(code, 0)
        self.assertTrue(rep['owned'])
        self.assertEqual(rep['verdict'], 'owned')
        self.assertEqual(rep['processes'][0]['pid'], 4242)
        self.assertTrue(rep['processes'][0]['owned'])

    def test_inspect_free_port_exit0(self):
        for p in self._patch([], None):
            p.start()
        self.addCleanup(mock.patch.stopall)
        code, out = run_cli(['inspect', '--port', '18180', '--json'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['verdict'], 'free')

    def test_inspect_foreign_exit3(self):
        proc = fake_proc(pid=99, name='notepad.exe',
                         cmd=r'C:\Windows\System32\notepad.exe')
        proc['exe'] = r'C:\Windows\System32\notepad.exe'
        for p in self._patch([99], proc, None):
            p.start()
        self.addCleanup(mock.patch.stopall)
        code, out = run_cli(['inspect', '--port', '18180', '--json'])
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out)['verdict'], 'foreign')

    def test_inspect_multiple_pids_all_owned_required(self):
        owned = fake_proc(pid=1)
        foreign = fake_proc(pid=2, name='python.exe',
                            cmd=r'C:\Python\python.exe server.py')
        foreign['exe'] = r'C:\Python\python.exe'
        procs = {1: owned, 2: foreign}
        patches = [
            mock.patch.object(CTL, 'list_listeners', return_value=[1, 2]),
            mock.patch.object(CTL, 'get_process', side_effect=lambda pid: procs[pid]),
            mock.patch.object(CTL, '_manifest_owned', return_value=None),
        ]
        for p in patches:
            p.start()
        self.addCleanup(mock.patch.stopall)
        code, out = run_cli(['inspect', '--port', '18180', '--json'])
        self.assertEqual(code, 3)
        self.assertFalse(json.loads(out)['owned'])


class OwnershipEvalTests(unittest.TestCase):

    def setUp(self):
        self.patches = [mock.patch.object(CTL, '_manifest_owned', return_value=None)]
        for p in self.patches:
            p.start()
        self.addCleanup(mock.patch.stopall)

    def test_cp_commandline_owned(self):
        proc = fake_proc(cmd=CP_CMD)
        self.assertTrue(CTL.evaluate_ownership(proc, 18180)['owned'])

    def test_jar_commandline_owned(self):
        cmd = (r'C:\jdk\bin\java.exe -jar '
               r'C:\AbandonWare\demo-1\demo-1\src\run\g2-runtime\releases\boot-x\app.jar')
        self.assertTrue(CTL.evaluate_ownership(fake_proc(cmd=cmd), 18180)['owned'])

    def test_commandline_service_but_no_root_refused(self):
        cmd = 'java -cp /tmp/x com.example.lms.LmsApplication --server.port=18180'
        self.assertFalse(CTL.evaluate_ownership(fake_proc(cmd=cmd), 18180)['owned'])

    def test_argfile_outside_root_refused(self):
        proc = fake_proc(cmd=r'java @C:\Windows\Temp\x.args')
        self.assertFalse(CTL.evaluate_ownership(proc, 18180)['owned'])

    def test_argfile_missing_service_marker_refused(self):
        proc = fake_proc()
        arg_path = CTL.REPO_ROOT / ARGFILE_REL
        bad = '"-jar"\n"C:/somewhere/else/app.jar"\n"--server.port=18180"\n'
        with mock.patch.object(CTL, '_argfile_candidates', return_value=[arg_path]), \
                mock.patch.object(CTL, '_load_argfile', return_value=bad):
            self.assertFalse(CTL.evaluate_ownership(proc, 18180)['owned'])

    def test_argfile_run_id_mismatch_refused(self):
        proc = fake_proc()
        arg_path = CTL.REPO_ROOT / ARGFILE_REL
        bad = ARGFILE_TEXT.replace(RUN_NAME, 'main-19990101-000000-zzzzzz')
        with mock.patch.object(CTL, '_argfile_candidates', return_value=[arg_path]), \
                mock.patch.object(CTL, '_load_argfile', return_value=bad):
            self.assertFalse(CTL.evaluate_ownership(proc, 18180)['owned'])

    def test_argfile_undeclared_port_refused(self):
        proc = fake_proc()
        arg_path = CTL.REPO_ROOT / ARGFILE_REL
        with mock.patch.object(CTL, '_argfile_candidates', return_value=[arg_path]), \
                mock.patch.object(CTL, '_load_argfile', return_value=ARGFILE_TEXT):
            self.assertFalse(CTL.evaluate_ownership(proc, 18190)['owned'])

    def test_manifest_owned(self):
        run_id = 'awx-chat-runtime-deadbeef'
        cmd = 'java.exe --awx.runtime.run-id=' + run_id
        proc = fake_proc(cmd=cmd)
        manifest = {
            'schemaVersion': 'awx.chat_ui_owned_runtime.v1',
            'rootHash': hashlib.sha256(
                str(CTL.REPO_ROOT.resolve()).strip().rstrip('\\/').lower().encode()
            ).hexdigest(),
            'runId': run_id,
            'runIdHash': hashlib.sha256(run_id.encode()).hexdigest(),
            'listener': {'processId': proc['pid'], 'processName': 'java.exe',
                         'creationDate': CREATED,
                         'commandHash': proc['commandHash']},
            'ports': {'server': 18180, 'management': 18181, 'netty': 18182},
        }
        with mock.patch.object(CTL, '_manifest_owned', wraps=lambda p, port:
                               'x' if CTL._manifest_proves(manifest, p, port,
                                                           manifest['rootHash']) else None):
            self.assertTrue(CTL.evaluate_ownership(proc, 18180)['owned'])

    def test_manifest_wrong_port_refused(self):
        run_id = 'awx-chat-runtime-deadbeef'
        proc = fake_proc(cmd='java.exe --awx.runtime.run-id=' + run_id)
        self.assertFalse(CTL._manifest_proves(
            {'schemaVersion': 'awx.chat_ui_owned_runtime.v1',
             'rootHash': 'h', 'runId': run_id,
             'runIdHash': hashlib.sha256(run_id.encode()).hexdigest(),
             'listener': {'processId': proc['pid'], 'processName': 'java.exe',
                          'creationDate': CREATED,
                          'commandHash': proc['commandHash']},
             'ports': {'server': 18180}}, proc, 18190, 'h'))


class StopOwnedTests(unittest.TestCase):

    def _owned_env(self, listeners=(4242,), proc=None, argfile_text=ARGFILE_TEXT):
        proc = proc or fake_proc()
        arg_path = CTL.REPO_ROOT / ARGFILE_REL
        patches = [
            mock.patch.object(CTL, 'list_listeners',
                              side_effect=[[4242], [4242], []]),
            mock.patch.object(CTL, 'get_process', return_value=proc),
            mock.patch.object(CTL, '_argfile_candidates', return_value=[arg_path]),
            mock.patch.object(CTL, '_load_argfile', return_value=argfile_text),
            mock.patch.object(CTL, '_manifest_owned', return_value=None),
            mock.patch.object(CTL, 'acquire_lock',
                              side_effect=lambda w: contextlib.nullcontext('L')),
        ]
        for p in patches:
            p.start()
        self.addCleanup(mock.patch.stopall)
        return proc

    def test_stop_owned_dry_run_no_signal(self):
        self._owned_env()
        with mock.patch.object(CTL, 'stop_pid') as sp:
            code, out = run_cli(['stop-owned', '--port', '18180',
                                 '--dry-run', '--json'])
        self.assertEqual(code, 0)
        self.assertIn('dry-run', json.loads(out)['verdict'])
        sp.assert_not_called()

    def test_stop_owned_foreign_refused(self):
        proc = fake_proc(pid=99, name='notepad.exe',
                         cmd=r'C:\Windows\System32\notepad.exe')
        self._owned_env(proc=proc)
        with mock.patch.object(CTL, 'stop_pid') as sp:
            code, out = run_cli(['stop-owned', '--port', '18180', '--json'])
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out)['verdict'], 'refused-foreign')
        sp.assert_not_called()

    def test_stop_owned_graceful_success(self):
        proc = self._owned_env()
        calls = []

        def fake_get(pid):
            return proc if not calls else None
        with mock.patch.object(CTL, 'get_process', side_effect=fake_get), \
                mock.patch.object(CTL, 'stop_pid',
                                  side_effect=lambda pid, force: calls.append(
                                      (pid, force)) or (0, 'ok')):
            code, out = run_cli(['stop-owned', '--port', '18180', '--json'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['verdict'], 'stopped')
        self.assertEqual(calls, [(4242, False)])

    def test_stop_owned_force_escalation(self):
        proc = self._owned_env()
        calls = []

        def fake_get(pid):
            return None if len(calls) >= 2 else proc
        with mock.patch.object(CTL, 'get_process', side_effect=fake_get), \
                mock.patch.object(CTL, 'stop_pid',
                                  side_effect=lambda pid, force: calls.append(force)
                                  or (1, 'can only be terminated forcefully')
                                  if not force else calls.append(force) or (0, 'ok')), \
                mock.patch.object(CTL.time, 'sleep', lambda s: None):
            code, out = run_cli(['stop-owned', '--port', '18180',
                                 '--grace', '0.2', '--json'])
        self.assertEqual(code, 0)
        self.assertEqual(calls, [False, True])

    def test_stop_owned_identity_changed_refused(self):
        proc = fake_proc()
        changed = dict(proc, created='2026-11-25T07:00:00.0000000+00:00')
        seq = [proc, changed]
        with mock.patch.object(CTL, 'list_listeners', return_value=[4242]), \
                mock.patch.object(CTL, 'get_process', side_effect=lambda pid: seq.pop(0) if seq else changed), \
                mock.patch.object(CTL, '_argfile_candidates',
                                  return_value=[CTL.REPO_ROOT / ARGFILE_REL]), \
                mock.patch.object(CTL, '_load_argfile', return_value=ARGFILE_TEXT), \
                mock.patch.object(CTL, '_manifest_owned', return_value=None), \
                mock.patch.object(CTL, 'acquire_lock',
                                  side_effect=lambda w: contextlib.nullcontext('L')), \
                mock.patch.object(CTL, 'stop_pid') as sp:
            code, out = run_cli(['stop-owned', '--port', '18180', '--json'])
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out)['verdict'], 'refused-identity-changed')
        sp.assert_not_called()

    def test_stop_owned_lock_busy(self):
        self._owned_env()
        with mock.patch.object(CTL, 'acquire_lock',
                               side_effect=lambda w: (_ for _ in ()).throw(CTL.LockBusy('x'))), \
                mock.patch.object(CTL, 'stop_pid') as sp:
            code, out = run_cli(['stop-owned', '--port', '18180', '--json'])
        self.assertEqual(code, 4)
        self.assertEqual(json.loads(out)['verdict'], 'lock-busy')
        sp.assert_not_called()


class WaitFreeTests(unittest.TestCase):

    def test_wait_free_immediately_free(self):
        with mock.patch.object(CTL, 'list_listeners', return_value=[]):
            code, out = run_cli(['wait-free', '--port', '18180',
                                 '--timeout', '5', '--json'])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)['free'])

    def test_wait_free_timeout(self):
        with mock.patch.object(CTL, 'list_listeners', return_value=[4242]), \
                mock.patch.object(CTL.time, 'sleep', lambda s: None):
            code, out = run_cli(['wait-free', '--port', '18180',
                                 '--timeout', '0', '--json'])
        self.assertEqual(code, 4)
        self.assertFalse(json.loads(out)['free'])

    def test_wait_free_becomes_free(self):
        with mock.patch.object(CTL, 'list_listeners',
                               side_effect=[[4242], [4242], []]), \
                mock.patch.object(CTL.time, 'sleep', lambda s: None):
            code, out = run_cli(['wait-free', '--port', '18180',
                                 '--timeout', '5', '--json'])
        self.assertEqual(code, 0)


class CliEdgeTests(unittest.TestCase):

    def test_port_out_of_scope_usage_error(self):
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            with self.assertRaises(SystemExit) as cm:
                CTL.main(['inspect', '--port', '8080'])
        self.assertEqual(cm.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
