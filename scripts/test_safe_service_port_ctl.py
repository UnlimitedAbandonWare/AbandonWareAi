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

    def test_caddy_image_is_always_refused_by_ownership_and_stop_pid(self):
        caddy = fake_proc(pid=888, name='caddy.exe',
                          cmd=r'C:\tools\caddy.exe run --config Caddyfile')
        caddy['exe'] = r'C:\tools\caddy.exe'
        ev = CTL.evaluate_ownership(caddy, 18180)
        self.assertFalse(ev['owned'])
        self.assertTrue(ev.get('protected'))
        with mock.patch.object(CTL, 'get_process', return_value=caddy), \
                mock.patch.object(CTL.subprocess, 'run') as run:
            rc, msg = CTL.stop_pid(888, True)
        self.assertEqual(rc, 3)
        self.assertEqual(msg, 'protected-image-refused')
        run.assert_not_called()

    def test_stop_owned_refuses_unproven_identity_without_created_or_hash(self):
        cases = []
        p_no_created = fake_proc(cmd=CP_CMD, created='')
        cases.append(('missing-created', p_no_created))
        p_no_hash = fake_proc()
        p_no_hash['commandHash'] = ''
        cases.append(('missing-hash', p_no_hash))
        arg_path = CTL.REPO_ROOT / ARGFILE_REL
        for label, proc in cases:
            with self.subTest(case=label), \
                    mock.patch.object(CTL, 'list_listeners', side_effect=[[4242], [4242]]), \
                    mock.patch.object(CTL, 'get_process', return_value=proc), \
                    mock.patch.object(CTL, '_argfile_candidates', return_value=[arg_path]), \
                    mock.patch.object(CTL, '_load_argfile', return_value=ARGFILE_TEXT), \
                    mock.patch.object(CTL, '_manifest_owned', return_value=None), \
                    mock.patch.object(CTL, 'acquire_lock',
                                      side_effect=lambda w: contextlib.nullcontext('L')), \
                    mock.patch.object(CTL, 'stop_pid') as sp:
                code, out = run_cli(['stop-owned', '--port', '18180', '--json'])
            self.assertEqual(code, 3)
            self.assertEqual(json.loads(out)['verdict'], 'refused-identity-unproven')
            sp.assert_not_called()

    def test_stop_pid_real_windows_tree_kills_child_and_grandchild_only(self):
        import os, subprocess, sys, time
        if os.name != 'nt':
            self.skipTest('Windows process tree test')
        root_code = (
            'import subprocess, sys, time, json\n'
            'gc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])\n'
            'print(gc.pid, flush=True)\n'
            'time.sleep(60)\n'
        )
        parent_code = (
            'import subprocess, sys, time\n'
            f'ch = subprocess.Popen([sys.executable, "-u", "-c", {root_code!r}], stdout=subprocess.PIPE, text=True)\n'
            'gc_pid = int(ch.stdout.readline().strip())\n'
            'print(f"{ch.pid},{gc_pid}", flush=True)\n'
            'time.sleep(60)\n'
        )
        root_proc = subprocess.Popen([sys.executable, '-u', '-c', parent_code], stdout=subprocess.PIPE, text=True)
        sibling = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        child_pid = grandchild_pid = None
        try:
            child_pid, grandchild_pid = [int(x) for x in root_proc.stdout.readline().strip().split(',')]
            rc, _ = CTL.stop_pid(root_proc.pid, True)
            self.assertEqual(rc, 0)
            root_proc.wait(timeout=5)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if CTL._win32_start_ticks(child_pid) is None and CTL._win32_start_ticks(grandchild_pid) is None:
                    break
                time.sleep(0.1)
            self.assertIsNone(CTL.get_process(child_pid))
            self.assertIsNone(CTL.get_process(grandchild_pid))
            self.assertIsNone(sibling.poll())
        finally:
            for p in (root_proc, sibling):
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=5)
            if child_pid and CTL.get_process(child_pid):
                CTL.stop_pid(child_pid, True)
            if grandchild_pid and CTL.get_process(grandchild_pid):
                CTL.stop_pid(grandchild_pid, True)

    def test_stop_pid_never_uses_unfiltered_tree_kill_flag_or_unverified_force_fallback(self):
        proc = fake_proc(pid=4242)
        seen_cmds = []

        def fake_run(cmd, **_):
            seen_cmds.append(list(cmd))
            return mock.Mock(returncode=0, stdout='ok', stderr='')

        with mock.patch.object(CTL, 'get_process', return_value=proc), \
                mock.patch.object(CTL, '_capture_descendants', return_value=[]), \
                mock.patch.object(CTL, '_win32_start_ticks', return_value=CTL._iso_to_filetime_ticks(CREATED)), \
                mock.patch.object(CTL, '_terminate_verified_pid', return_value=(3, 'identity-unproven')), \
                mock.patch.object(CTL.subprocess, 'run', side_effect=fake_run):
            rc_grace, _ = CTL.stop_pid(4242, False)
            rc_force, msg_force = CTL.stop_pid(4242, True)
        self.assertEqual((rc_grace, rc_force, msg_force), (0, 3, 'identity-unproven'))
        self.assertEqual(seen_cmds, [['taskkill', '/PID', '4242']])

    def test_descendant_cleanup_requires_exact_win32_start_ticks_and_skips_protected_images(self):
        import os, subprocess, sys
        if os.name != 'nt':
            self.skipTest('Windows FILETIME check test')
        victim = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        try:
            real_ticks = CTL._win32_start_ticks(victim.pid)
            self.assertIsNotNone(real_ticks)
            res = CTL._terminate_verified_descendants([
                {'pid': victim.pid, 'startTicks': real_ticks + 5, 'name': 'python.exe'},
                {'pid': victim.pid, 'startTicks': real_ticks, 'name': 'Caddy.EXE'},
            ], force=True)
            self.assertEqual(res, [
                {'pid': victim.pid, 'result': 'protected-image-skipped'},
                {'pid': victim.pid, 'result': 'pid-reused-skipped'},
            ])
            self.assertIsNone(victim.poll())
        finally:
            if victim.poll() is None:
                victim.kill()
                victim.wait(timeout=5)

    def test_pin_prevents_pid_reuse_and_refuses_foreign_rebind_during_grace(self):
        import os, subprocess, sys
        if os.name != 'nt':
            self.skipTest('Windows handle pinning test')
        victim = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        try:
            proc = CTL.get_process(victim.pid)
            self.assertIsNotNone(proc)
            pin_h, pin_state, pin_ticks = CTL._open_verified_pin(victim.pid, proc['created'], tolerance_ticks=100)
            self.assertIsNotNone(pin_h)
            self.assertEqual(pin_state, 'pinned')
            self.assertFalse(CTL._wait_handle_exited(pin_h, 0))
            try:
                # While handle is open, even if victim terminates, handle observes exit accurately
                victim.kill()
                victim.wait(timeout=5)
                self.assertTrue(CTL._wait_handle_exited(pin_h, 1000))
                # _open_verified_pin on dead PID returns already-exited cleanly
                _, dead_state, _ = CTL._open_verified_pin(victim.pid, proc['created'], tolerance_ticks=100)
                self.assertEqual(dead_state, 'already-exited')
            finally:
                CTL._close_handle(pin_h)

            # Foreign listener appearing on port refuses signaling
            alive = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
            try:
                ap = CTL.get_process(alive.pid)
                ident = CTL._identity(ap)
                with mock.patch.object(CTL, 'list_listeners', return_value=[alive.pid + 100000]):
                    status, acts = CTL._stop_one(alive.pid, ident, grace=0.2, before_signal=lambda: True, port=19950)
                self.assertEqual(status, 'refused')
                self.assertTrue(any(a.get('result') == 'foreign-listener-refused' for a in acts))
                self.assertFalse(any('signal' in a for a in acts))
                self.assertIsNone(alive.poll())
            finally:
                if alive.poll() is None:
                    alive.kill()
                    alive.wait(timeout=5)
        finally:
            if victim.poll() is None:
                victim.kill()
                victim.wait(timeout=5)

    def test_stop_one_already_exited_pin_fails_closed_on_descendant_timeout(self):
        import os
        ident = ('java.exe', CREATED, 'hash:demo')
        child = [{'pid': 99991, 'startTicks': 12345, 'name': 'node.exe'}]
        with mock.patch.object(os, 'name', 'nt'), \
                mock.patch.object(CTL, '_capture_descendants', return_value=child), \
                mock.patch.object(CTL, '_open_verified_pin', return_value=(None, 'already-exited', None)), \
                mock.patch.object(CTL, '_terminate_verified_descendants',
                                  return_value=[{'pid': 99991, 'result': 'timeout'}]):
            status, actions = CTL._stop_one(4242, ident, grace=0.1, before_signal=lambda: True)
        self.assertEqual(status, 'timeout')
        self.assertEqual(actions, [
            {'pid': 99991, 'childResult': 'timeout'},
            {'pid': 4242, 'result': 'already-exited'},
        ])

    def test_stop_pid_force_fails_closed_on_descendant_timeout(self):
        import os
        proc = fake_proc(pid=4242)
        child = [{'pid': 99992, 'startTicks': 12345, 'name': 'node.exe'}]
        with mock.patch.object(os, 'name', 'nt'), \
                mock.patch.object(CTL, 'get_process', return_value=proc), \
                mock.patch.object(CTL, '_capture_descendants', return_value=child), \
                mock.patch.object(CTL, '_terminate_verified_pid', return_value=(0, 'terminated')), \
                mock.patch.object(CTL, '_terminate_verified_descendants',
                                  return_value=[{'pid': 99992, 'result': 'timeout'}]):
            rc, msg = CTL.stop_pid(4242, True)
        self.assertEqual((rc, msg), (4, 'descendant-terminate-timeout'))

    def test_stop_owned_retry_after_root_exit_and_descendant_timeout_fails_then_cleans_up(self):
        from tempfile import TemporaryDirectory
        proc = fake_proc()
        child = {'pid': 99993, 'startTicks': 12345, 'name': 'node.exe'}
        listeners_seq = [[4242], [4242], [], [], [], [], []]
        proc_seq = [proc, proc, None, None, None, None]
        term_seq = [
            [{'pid': 99993, 'result': 'timeout'}],
            [{'pid': 99993, 'result': 'timeout'}],
            [{'pid': 99993, 'result': 'terminated'}],
        ]
        try:
            with TemporaryDirectory() as tmp:
                repo = Path(tmp)
                with mock.patch.object(CTL, 'REPO_ROOT', repo), \
                        mock.patch.object(CTL, 'list_listeners', side_effect=lambda port: listeners_seq.pop(0) if listeners_seq else []), \
                        mock.patch.object(CTL, 'get_process', side_effect=lambda pid: proc_seq.pop(0) if proc_seq else None), \
                        mock.patch.object(CTL, 'evaluate_ownership', return_value={'owned': True, 'evidence': ['unit']}), \
                        mock.patch.object(CTL, 'acquire_lock', side_effect=lambda w: contextlib.nullcontext('L')), \
                        mock.patch.object(CTL, '_capture_descendants', return_value=[child]), \
                        mock.patch.object(CTL, '_stop_one', wraps=CTL._stop_one), \
                        mock.patch.object(CTL, 'stop_pid', return_value=(0, 'ok')), \
                        mock.patch.object(CTL, '_terminate_verified_descendants',
                                          side_effect=lambda ds, force=True: term_seq.pop(0)):
                    c1, out1 = run_cli(['stop-owned', '--port', '18180', '--json'])
                    d1 = json.loads(out1)
                    self.assertEqual((c1, d1['verdict']), (4, 'stop-incomplete'))
                    self.assertEqual(d1['pendingDescendants'], [child])
                    self.assertTrue((repo / 'var' / 'central-coord' / 'pending-descendants-18180.json').is_file())

                    c_dry, out_dry = run_cli(['stop-owned', '--port', '18180', '--dry-run', '--json'])
                    self.assertEqual((c_dry, json.loads(out_dry)['verdict']), (0, 'dry-run-pending-descendants'))

                    c2, out2 = run_cli(['stop-owned', '--port', '18180', '--json'])
                    d2 = json.loads(out2)
                    self.assertEqual((c2, d2['verdict']), (4, 'stop-incomplete'))
                    self.assertEqual(d2['pendingDescendants'], [child])

                    c3, out3 = run_cli(['stop-owned', '--port', '18180', '--json'])
                    d3 = json.loads(out3)
                    self.assertEqual((c3, d3['verdict']), (0, 'stopped'))
                    self.assertFalse((repo / 'var' / 'central-coord' / 'pending-descendants-18180.json').exists())

                    c4, out4 = run_cli(['stop-owned', '--port', '18180', '--json'])
                    self.assertEqual((c4, json.loads(out4)['verdict']), (0, 'already-free'))
        finally:
            CTL._PENDING_DESCENDANTS.clear()

    def test_stop_owned_retry_preserves_pending_in_memory_when_disk_readonly(self):
        from tempfile import TemporaryDirectory
        proc = fake_proc()
        child = {'pid': 99994, 'startTicks': 54321, 'name': 'node.exe'}
        listeners_seq = [[4242], [4242], [], [], []]
        proc_seq = [proc, proc, None, None]
        term_seq = [
            [{'pid': 99994, 'result': 'still-running'}],
            [{'pid': 99994, 'result': 'terminated'}],
        ]
        try:
            with TemporaryDirectory() as tmp:
                repo = Path(tmp)
                with mock.patch.object(CTL, 'REPO_ROOT', repo), \
                        mock.patch.object(CTL, 'list_listeners', side_effect=lambda port: listeners_seq.pop(0) if listeners_seq else []), \
                        mock.patch.object(CTL, 'get_process', side_effect=lambda pid: proc_seq.pop(0) if proc_seq else None), \
                        mock.patch.object(CTL, 'evaluate_ownership', return_value={'owned': True, 'evidence': ['unit']}), \
                        mock.patch.object(CTL, 'acquire_lock', side_effect=lambda w: contextlib.nullcontext('L')), \
                        mock.patch.object(CTL, '_capture_descendants', return_value=[child]), \
                        mock.patch.object(CTL, 'stop_pid', return_value=(0, 'ok')), \
                        mock.patch.object(Path, 'write_text', side_effect=PermissionError('read-only')), \
                        mock.patch.object(CTL, '_terminate_verified_descendants',
                                          side_effect=lambda ds, force=True: term_seq.pop(0)):
                    c1, out1 = run_cli(['stop-owned', '--port', '18190', '--json'])
                    self.assertEqual((c1, json.loads(out1)['verdict']), (4, 'stop-incomplete'))
                    c2, out2 = run_cli(['stop-owned', '--port', '18190', '--json'])
                    self.assertEqual((c2, json.loads(out2)['verdict']), (0, 'stopped'))
                    c3, out3 = run_cli(['stop-owned', '--port', '18190', '--json'])
                    self.assertEqual((c3, json.loads(out3)['verdict']), (0, 'already-free'))
        finally:
            CTL._PENDING_DESCENDANTS.clear()

    def test_descendant_and_pid_terminate_refuse_when_win32_image_lookup_fails(self):
        import ctypes, os
        if os.name != 'nt':
            self.skipTest('Windows FILETIME check test')
        fake_k = mock.Mock()
        fake_k.OpenProcess.return_value = 123
        fake_k.QueryFullProcessImageNameW.return_value = 0
        fake_k.WaitForSingleObject.return_value = 1
        fake_k.CloseHandle.return_value = 1
        with mock.patch.object(ctypes, 'WinDLL', return_value=fake_k):
            res = CTL._terminate_verified_descendants(
                [{'pid': 77777, 'startTicks': 12345, 'name': 'node.exe'}],
                force=True,
            )
            rc, msg = CTL._terminate_verified_pid(77777, expected_ticks=12345)
        self.assertEqual(res, [{'pid': 77777, 'result': 'identity-unproven'}])
        self.assertEqual((rc, msg), (3, 'identity-unproven'))
        fake_k.TerminateProcess.assert_not_called()

    def test_stop_owned_retains_identity_unproven_descendant_until_cleaned(self):
        from tempfile import TemporaryDirectory
        proc = fake_proc()
        child = {'pid': 99995, 'startTicks': 77777, 'name': 'node.exe'}
        listeners_seq = [[4242], [4242], [], []]
        proc_seq = [proc, proc, None]
        term_seq = [
            [{'pid': 99995, 'result': 'identity-unproven'}],
            [{'pid': 99995, 'result': 'terminated'}],
        ]
        try:
            with TemporaryDirectory() as tmp:
                repo = Path(tmp)
                with mock.patch.object(CTL, 'REPO_ROOT', repo), \
                        mock.patch.object(CTL, 'list_listeners', side_effect=lambda port: listeners_seq.pop(0) if listeners_seq else []), \
                        mock.patch.object(CTL, 'get_process', side_effect=lambda pid: proc_seq.pop(0) if proc_seq else None), \
                        mock.patch.object(CTL, 'evaluate_ownership', return_value={'owned': True, 'evidence': ['unit']}), \
                        mock.patch.object(CTL, 'acquire_lock', side_effect=lambda w: contextlib.nullcontext('L')), \
                        mock.patch.object(CTL, '_capture_descendants', return_value=[child]), \
                        mock.patch.object(CTL, 'stop_pid', return_value=(0, 'ok')), \
                        mock.patch.object(CTL, '_terminate_verified_descendants',
                                          side_effect=lambda ds, force=True: term_seq.pop(0)):
                    c1, out1 = run_cli(['stop-owned', '--port', '18190', '--json'])
                    d1 = json.loads(out1)
                    self.assertEqual((c1, d1['verdict']), (4, 'stop-incomplete'))
                    self.assertEqual(d1['pendingDescendants'], [child])

                    c2, out2 = run_cli(['stop-owned', '--port', '18190', '--json'])
                    d2 = json.loads(out2)
                    self.assertEqual((c2, d2['verdict']), (0, 'stopped'))
                    self.assertNotIn('pendingDescendants', d2)
        finally:
            CTL._PENDING_DESCENDANTS.clear()

    def test_openprocess_access_denied_fails_closed_while_err87_is_already_exited(self):
        import ctypes, os
        if os.name != 'nt':
            self.skipTest('Windows OpenProcess error code test')
        child = [{'pid': 77779, 'startTicks': 12345, 'name': 'node.exe'}]

        def run_with_err(err_code):
            fake_k = mock.Mock()
            fake_k.OpenProcess.return_value = 0
            fake_k.GetLastError.return_value = err_code
            with mock.patch.object(ctypes, 'WinDLL', return_value=fake_k):
                ctypes.set_last_error(0)
                return CTL._terminate_verified_descendants(child, force=True)

        self.assertEqual(run_with_err(5), [{'pid': 77779, 'result': 'identity-unproven'}])
        self.assertEqual(run_with_err(87), [{'pid': 77779, 'result': 'already-exited'}])


if __name__ == '__main__':
    unittest.main()
