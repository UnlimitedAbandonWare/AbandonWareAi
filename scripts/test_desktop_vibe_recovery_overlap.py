import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import desktop_vibe_recovery as recovery


def current_boot_marker():
    return recovery.DOTNET_UNIX_EPOCH_TICKS + int(time.time() * 10_000_000)


class DesktopVibeRecoveryOverlapTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state_dir = Path(self.temp.name)

    def hold_lock(self, lock_path):
        sentinel = self.state_dir / 'lock-holder-ready'
        child_code = (
            'import msvcrt,time,pathlib;'
            f"stream=open({str(lock_path)!r},'a+b');"
            'stream.seek(0);'
            'msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1);'
            f"pathlib.Path({str(sentinel)!r}).write_text('locked',encoding='utf-8');"
            'time.sleep(30)'
        )
        child = subprocess.Popen(
            [sys.executable, '-B', '-c', child_code],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )

        def stop_child():
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)

        self.addCleanup(stop_child)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not sentinel.exists() and child.poll() is None:
            time.sleep(0.02)
        if not sentinel.exists():
            self.fail('lock holder did not acquire the byte-range lock')
        return child

    def test_lock_contention_returns_already_in_progress_without_entering_advance(self):
        holder = self.hold_lock(self.state_dir / 'proxy.lock')
        with patch.object(recovery, 'advance') as advance, patch.object(recovery, 'boot_marker') as boot:
            started = time.monotonic()
            receipt = recovery.tick('proxy', self.state_dir)
            elapsed = time.monotonic() - started
        self.assertEqual(receipt['status'], 'ALREADY_IN_PROGRESS')
        self.assertEqual(receipt['mode'], 'proxy')
        self.assertEqual(receipt['reason'], 'lock-contention')
        self.assertIn('recordedAtUtc', receipt)
        self.assertLess(elapsed, 2)
        advance.assert_not_called()
        boot.assert_not_called()
        self.assertFalse((self.state_dir / 'proxy.json').exists())

        holder.terminate()
        holder.wait(timeout=5)
        with patch.object(recovery, 'advance', return_value={'status': 'TLS_READY'}):
            deadline = time.monotonic() + 2
            while True:
                status = recovery.tick('proxy', self.state_dir)['status']
                if status == 'TLS_READY' or time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
        self.assertEqual(status, 'TLS_READY')

    @patch.object(recovery, 'tick', return_value={'status': 'ALREADY_IN_PROGRESS'})
    def test_already_in_progress_is_clean_exit_zero(self, tick):
        with patch.object(sys, 'argv', ['desktop_vibe_recovery.py', 'proxy']):
            self.assertEqual(recovery.main(), 0)
        tick.assert_called_once_with('proxy')

    def test_post_boot_proxy_grace_observes_tls_without_launching(self):
        marker = current_boot_marker()
        with (patch.object(recovery, 'boot_marker', return_value=marker),
              patch.object(recovery, 'observe', side_effect=['VACANT', 'VACANT', 'TLS_READY']) as observe,
              patch.object(recovery, 'launch') as launch,
              patch.object(recovery.time, 'sleep') as sleep,
              patch.object(recovery, 'wake_main_once', return_value=False)):
            receipt = recovery.tick('proxy', self.state_dir)
        self.assertEqual((receipt['status'], receipt['attempts']), ('TLS_READY', 0))
        launch.assert_not_called()
        sleep.assert_called()
        self.assertEqual(observe.call_count, 3)

    def test_post_boot_unverified_proxy_is_graced_without_replacement(self):
        marker = current_boot_marker()
        with (patch.object(recovery, 'boot_marker', return_value=marker),
              patch.object(recovery, 'observe', side_effect=['OCCUPIED_UNVERIFIED', 'TLS_READY']),
              patch.object(recovery, 'launch') as launch,
              patch.object(recovery.time, 'sleep') as sleep,
              patch.object(recovery, 'wake_main_once', return_value=False)):
            receipt = recovery.tick('proxy', self.state_dir)
        self.assertEqual(receipt['status'], 'TLS_READY')
        launch.assert_not_called()
        sleep.assert_called_once_with(2)

    def test_post_boot_proxy_grace_is_bounded_before_recovery_launch(self):
        marker = current_boot_marker()
        clock = {'now': 0.0}

        def monotonic():
            return clock['now']

        def sleep(seconds):
            clock['now'] += seconds

        with (patch.object(recovery, 'boot_marker', return_value=marker),
              patch.object(recovery, 'observe', return_value='VACANT'),
              patch.object(recovery, 'launch', return_value=('RECOVERED', None)) as launch,
              patch.object(recovery.time, 'monotonic', side_effect=monotonic),
              patch.object(recovery.time, 'sleep', side_effect=sleep) as sleep_mock,
              patch.object(recovery, 'wake_main_once', return_value=False)):
            receipt = recovery.tick('proxy', self.state_dir)
        self.assertEqual(receipt['status'], 'RECOVERED')
        launch.assert_called_once_with('proxy')
        self.assertLessEqual(sleep_mock.call_count, 15)
        self.assertGreater(sleep_mock.call_count, 0)
        self.assertTrue(all(0 < call.args[0] <= 2 for call in sleep_mock.call_args_list))

    def test_proxy_outage_after_grace_window_launches_without_sleeping(self):
        with (patch.object(recovery, 'boot_marker', return_value=1000),
              patch.object(recovery, 'observe', return_value='VACANT'),
              patch.object(recovery, 'launch', return_value=('RECOVERED', None)) as launch,
              patch.object(recovery.time, 'sleep') as sleep,
              patch.object(recovery, 'wake_main_once', return_value=False)):
            receipt = recovery.tick('proxy', self.state_dir)
        self.assertEqual(receipt['status'], 'RECOVERED')
        launch.assert_called_once_with('proxy')
        sleep.assert_not_called()

    def test_run_child_stdout_capture_is_decoupled_from_grandchildren(self):
        release = self.state_dir / 'release-grandchild'
        grandchild = (
            'import pathlib,time;'
            f"release=pathlib.Path({str(release)!r});"
            'deadline=time.monotonic()+5;'
            'while time.monotonic()<deadline and not release.exists(): time.sleep(0.05)'
        )
        parent = (
            'import subprocess,sys;'
            f"subprocess.Popen([sys.executable,'-B','-c',{grandchild!r}],stdout=sys.stdout,stderr=subprocess.DEVNULL);"
            "print('parent-done',flush=True)"
        )
        started = time.monotonic()
        result = recovery.run_child([sys.executable, '-B', '-c', parent], 8)
        elapsed = time.monotonic() - started
        release.write_text('release', encoding='utf-8')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, 'parent-done\n')
        self.assertLess(elapsed, 3)

    def test_recovery_contains_no_process_kill_primitive(self):
        source = Path(recovery.__file__).read_text(encoding='utf-8').lower()
        for forbidden in ('stop-process', 'taskkill', 'terminateprocess'):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)


if __name__ == '__main__':
    unittest.main()
