"""Windowless Task Scheduler adapter for the existing Caddy and chat owners."""

import argparse
from datetime import datetime, timezone
import json
import msvcrt
import os
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / 'var' / 'desktop-vibe-startup'
RUNTIME = ROOT / 'run' / 'g2-runtime'
LIMIT = 2
STARTUP_PROXY_WAIT_SECONDS = 30
POST_BOOT_PROXY_GRACE_WINDOW_SECONDS = 120
PROXY_GRACE_OBSERVATIONS = {'VACANT', 'UNKNOWN', 'OCCUPIED_UNVERIFIED'}
DOTNET_UNIX_EPOCH_TICKS = 621355968000000000
SITE = 'abandonwareai.kro.kr'
MAIN_TASK = 'AWX-G2-Main-Recovery'
MAIN_PORTS = (18180, 18181, 18182)
MAIN_WAKE_STATE = 'main-wake.json'
OK = {'TLS_READY', 'RUNNING', 'RECOVERED', 'RECOVERED_LOCAL_ONLY', 'WAIT'}
CLEAN_RECEIPT_STATUSES = OK | {'ALREADY_IN_PROGRESS'}
AUTH_REASONS = {
    'http-access-boundary-401', 'http-access-boundary-403',
    'http-access-boundary-429', 'http-access-boundary-requires-review',
}
RECOVERY_REASONS = {
    'application-start-failed', 'runtime-start-timeout', 'runtime-exited-during-start',
    'no-verified-current-release', 'uncommitted-running-release-unproven',
    'pending-shutdown-recovery-ownership-unproven', 'process-identity-changed',
    'main-launch-ownership-unproven',
    'runtime-surface-failed', 'public-owner-status-failed', 'public-owner-schema-failed',
    'port-occupied-main', 'main-listener-ownership-unproven',
    'served-asset-hash-mismatch', 'java-launch-failed', 'URLError', 'PermissionError',
}


def boot_marker():
    result = run_child([
        str(windows_shell()), '-NoProfile', '-NonInteractive', '-Command',
        '(Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime().Ticks',
    ], 10)
    marker = result.stdout.strip()
    if result.returncode or not marker.isascii() or not marker.isdecimal():
        raise ValueError('boot-marker-unavailable')
    return int(marker)


def listener(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=1):
            return 'LISTENING'
    except ConnectionRefusedError:
        return 'VACANT'
    except OSError:
        return 'UNKNOWN'


def vacant_in_listener_table(ports):
    requested = ','.join(str(port) for port in ports)
    command = ("$ErrorActionPreference='Stop'; "
               "$listeners=@(Get-NetTCPConnection -State Listen | Where-Object "
               f"{{ $_.LocalPort -in @({requested}) }}); "
               '($listeners.Count -eq 0) | ConvertTo-Json -Compress')
    try:
        result = run_child([str(windows_shell()), '-NoProfile', '-NonInteractive', '-Command', command], 12)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and result.stdout.strip() == 'true'


def proxy_status():
    try:
        peer = socket.create_connection(('127.0.0.1', 443), timeout=2)
    except ConnectionRefusedError:
        return 'VACANT'
    except OSError:
        return 'VACANT' if vacant_in_listener_table((443,)) else 'UNKNOWN'
    with peer:
        try:
            with ssl.create_default_context().wrap_socket(peer, server_hostname=SITE):
                return 'TLS_READY'
        except OSError:
            return 'OCCUPIED_UNVERIFIED'


def observe(mode):
    if mode == 'main' and (RUNTIME / 'access-boundary.json').is_file():
        return 'ROLLBACK_LOCAL' if local_rollback_pending() else 'AUTH_HOLD'
    proxy = proxy_status()
    if mode == 'proxy':
        return proxy
    if proxy != 'TLS_READY':
        return 'PROXY_WAIT'
    if (RUNTIME / 'pending-main-launch.json').is_file():
        return 'LAUNCH_PENDING'
    main = listener(18180)
    if main == 'UNKNOWN' and vacant_in_listener_table((18180, 18181, 18182)):
        return 'VACANT'
    if main == 'VACANT':
        for port in (18181, 18182):
            adjacent = listener(port)
            if adjacent == 'LISTENING':
                return 'WAIT'
            if adjacent == 'UNKNOWN':
                return 'VACANT' if vacant_in_listener_table((18180, 18181, 18182)) else 'WAIT'
    return main


def local_rollback_pending():
    try:
        transaction = json.loads((RUNTIME / 'transaction.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return (isinstance(transaction, dict) and transaction.get('startupOnly') is True
            and transaction.get('phase') in ('rollback-stopping', 'rollback-draining', 'restoring-previous'))


def committed_main_recorded():
    try:
        current = json.loads((RUNTIME / 'current.json').read_text(encoding='utf-8'))
        observed = json.loads((RUNTIME / 'main.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    if not isinstance(current, dict) or not isinstance(observed, dict):
        return False
    old_pid, running_pid = current.get('pid'), observed.get('pid')
    # A replacement can already be listening while public health is unavailable.
    # The manager rechecks its live identity before touching any process.
    return (
        type(old_pid) is int and old_pid > 0 and type(running_pid) is int and running_pid > 0
        and 'release' in current and 'release' in observed and current['release'] == observed['release']
        and (old_pid == running_pid or all(observed.get(key) for key in ('created', 'exe', 'commandHash')))
    )


def run_child(command, timeout):
    with tempfile.TemporaryFile() as capture:
        completed = subprocess.run(
            command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=capture,
            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=timeout,
        )
        capture.seek(0)
        stdout = capture.read().decode('utf-8', errors='replace')
        stdout = stdout.replace('\r\n', '\n').replace('\r', '\n')
    return subprocess.CompletedProcess(command, completed.returncode, stdout, None)


def windows_shell():
    return Path(os.environ['SystemRoot']) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'


def boot_age_seconds(marker):
    boot_unix_time = (marker - DOTNET_UNIX_EPOCH_TICKS) / 10_000_000
    return max(0.0, time.time() - boot_unix_time)


def post_boot_proxy_grace_active(marker):
    return boot_age_seconds(marker) <= POST_BOOT_PROXY_GRACE_WINDOW_SECONDS


def proxy_grace_wait_applies(mode, observation, last_status, marker):
    if last_status is not None:
        return False
    if observation == 'PROXY_WAIT':
        return True
    return mode == 'proxy' and observation in PROXY_GRACE_OBSERVATIONS and post_boot_proxy_grace_active(marker)


def main_ports_confirmed_vacant():
    states = [listener(port) for port in MAIN_PORTS]
    if 'LISTENING' in states:
        return False
    if all(state == 'VACANT' for state in states):
        return True
    return vacant_in_listener_table(MAIN_PORTS)


def expected_main_task_actions():
    worker = ROOT / 'scripts' / 'desktop_vibe_recovery.py'
    manager = RUNTIME / 'manage.py'
    return (f'-B "{worker}" main', f'-B "{manager}" ensure')


def owned_main_task(metadata):
    if not isinstance(metadata, dict):
        return False
    if (metadata.get('currentUserSid') != metadata.get('userSid')
            or metadata.get('logonType') != 'Interactive'
            or metadata.get('runLevel') != 'Limited'
            or metadata.get('multipleInstances') != 'IgnoreNew'
            or metadata.get('enabled') is not True
            or metadata.get('actionCount') != 1):
        return False
    keys = ('currentUserSid', 'userSid', 'execute', 'arguments', 'workingDirectory')
    if not all(isinstance(metadata.get(key), str) and metadata.get(key) for key in keys):
        return False
    if Path(metadata['execute']).name.lower() not in ('python.exe', 'pythonw.exe'):
        return False
    working_directory = os.path.normcase(os.path.normpath(metadata['workingDirectory']))
    if working_directory != os.path.normcase(os.path.normpath(str(ROOT))):
        return False
    return metadata['arguments'] in expected_main_task_actions()


def main_task_metadata():
    command = (
        "$ErrorActionPreference='Stop'; "
        f"$task=Get-ScheduledTask -TaskPath '\\' -TaskName '{MAIN_TASK}'; "
        "$principal=$task.Principal; "
        "$userId=[string]$principal.UserId; "
        "if ($userId -notlike 'S-1-*') { "
        "$userId=[Security.Principal.NTAccount]::new($userId).Translate([Security.Principal.SecurityIdentifier]).Value }; "
        "$actions=@($task.Actions); "
        "$execute=''; $arguments=''; $workingDirectory=''; "
        "if ($actions.Count -eq 1) { "
        "$execute=[string]$actions[0].Execute; $arguments=[string]$actions[0].Arguments; "
        "$workingDirectory=[string]$actions[0].WorkingDirectory }; "
        "$payload=[ordered]@{"
        "currentUserSid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value; "
        "userSid=$userId; logonType=[string]$principal.LogonType; runLevel=[string]$principal.RunLevel; "
        "multipleInstances=[string]$task.Settings.MultipleInstances; enabled=[bool]$task.Settings.Enabled; "
        "actionCount=$actions.Count; execute=$execute; arguments=$arguments; workingDirectory=$workingDirectory}; "
        "$payload | ConvertTo-Json -Compress"
    )
    try:
        result = run_child([str(windows_shell()), '-NoProfile', '-NonInteractive', '-Command', command], 15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    try:
        metadata = json.loads(result.stdout)
    except ValueError:
        return None
    return metadata if isinstance(metadata, dict) else None


def start_main_task():
    command = (
        "$ErrorActionPreference='Stop'; "
        f"Start-ScheduledTask -TaskPath '\\' -TaskName '{MAIN_TASK}' | Out-Null; "
        "'START_REQUESTED'"
    )
    result = run_child([str(windows_shell()), '-NoProfile', '-NonInteractive', '-Command', command], 20)
    return result.returncode == 0 and result.stdout.strip() == 'START_REQUESTED'


def wake_main_once(state_dir, marker):
    wake_path = state_dir / MAIN_WAKE_STATE
    try:
        _, prior_status = last_state(wake_path, marker)
    except (OSError, ValueError):
        return False
    if prior_status is not None:
        return False
    if (RUNTIME / 'access-boundary.json').is_file() or (RUNTIME / 'pending-main-launch.json').is_file():
        return False
    if proxy_status() != 'TLS_READY' or not main_ports_confirmed_vacant():
        return False
    if not owned_main_task(main_task_metadata()):
        return False
    try:
        save(wake_path, 'main-wake', marker, 0, 'REQUESTED')
    except OSError:
        return False
    try:
        started = start_main_task()
    except (OSError, subprocess.TimeoutExpired):
        started = False
    try:
        save(wake_path, 'main-wake', marker, 0, 'WAKE_REQUESTED' if started else 'WAKE_FAILED')
    except OSError:
        pass
    return started


def main_outcome(result):
    try:
        reply = json.loads(result.stdout)
    except ValueError:
        return 'FAIL', 'manager-receipt-invalid'
    if not isinstance(reply, dict):
        return 'FAIL', 'manager-receipt-invalid'
    if result.returncode == 0:
        if reply.get('recovered') is True and reply.get('startupOnly') is True:
            return 'RECOVERED_LOCAL_ONLY', 'http-access-boundary-requires-review'
        for key, status in (
            ('running', 'RUNNING'), ('waitingForShutdown', 'WAIT'), ('recovered', 'RECOVERED')
        ):
            if reply.get(key) is True:
                return status, None
        return 'FAIL', 'manager-receipt-invalid'
    reason = reply.get('reason')
    if not isinstance(reason, str):
        return 'FAIL', 'manager-failed'
    if reason in AUTH_REASONS:
        return 'BLOCKED', reason
    if reason in ('another-runtime-operation-active', 'main-launch-receipt-pending'):
        return 'WAIT', reason
    return 'FAIL', reason if reason in RECOVERY_REASONS else 'manager-failed'


def launch(mode):
    try:
        if mode == 'main':
            python = Path(os.environ['LOCALAPPDATA']) / 'hermes' / 'hermes-agent' / 'venv' / 'Scripts' / 'python.exe'
            return main_outcome(run_child([str(python), '-B', str(RUNTIME / 'manage.py'), 'ensure'], 600))
        original = Path(os.environ['LOCALAPPDATA']) / 'AbandonWareAI' / 'startup' / 'Start-Demo1ExistingService.ps1'
        result = run_child([
            str(windows_shell()), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', str(original), '-ProxyOnly',
        ], 90)
        if result.returncode or proxy_status() != 'TLS_READY':
            return 'FAIL', 'proxy-launch-unconfirmed'
        return 'RECOVERED', None
    except subprocess.TimeoutExpired:
        return 'FAIL', 'child-timeout'
    except (OSError, KeyError):
        return 'FAIL', 'child-unavailable'


def save(path, mode, marker, attempts, status, reason=None):
    receipt = {
        'mode': mode, 'bootMarker': marker, 'attempts': attempts, 'status': status,
        'recordedAtUtc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
    }
    if reason:
        receipt['reason'] = reason
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        json.dump(receipt, stream)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
    return receipt


def last_state(path, marker):
    if not path.is_file():
        return 0, None
    previous = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(previous, dict):
        raise ValueError('state-shape')
    boot = previous.get('bootMarker')
    attempts = previous.get('attempts')
    if type(boot) is not int or type(attempts) is not int or not 0 <= attempts <= LIMIT:
        raise ValueError('state-shape')
    if marker != boot:
        return 0, None
    return attempts, previous.get('status')


def advance(mode, path):
    marker = boot_marker()
    attempts, last_status = last_state(path, marker)
    observation = observe(mode)
    if proxy_grace_wait_applies(mode, observation, last_status, marker):
        deadline = time.monotonic() + STARTUP_PROXY_WAIT_SECONDS
        while proxy_grace_wait_applies(mode, observation, last_status, marker):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(2, remaining))
            observation = observe(mode)
    if observation == 'AUTH_HOLD' or (last_status == 'BLOCKED' and observation != 'ROLLBACK_LOCAL'):
        return save(path, mode, marker, attempts, 'BLOCKED', 'http-access-boundary-requires-review')
    if observation == 'PROXY_WAIT':
        return save(path, mode, marker, attempts, 'WAIT', 'proxy-tls-not-ready')
    if observation == 'TLS_READY':
        if mode == 'proxy' and last_status != 'TLS_READY':
            wake_main_once(path.parent, marker)
        return save(path, mode, marker, 0, 'TLS_READY')
    if observation in {'WAIT', 'UNKNOWN', 'OCCUPIED_UNVERIFIED'}:
        return save(path, mode, marker, attempts, observation)
    validating_live_main = mode == 'main' and observation == 'LISTENING' and committed_main_recorded()
    if not validating_live_main and attempts == LIMIT:
        return save(path, mode, marker, attempts, 'RETRY_LIMIT')
    # Keep the old budget while verifying an occupied, recorded production runtime.
    # Reserve real recovery attempts before dispatch so an interruption still counts.
    reserved = attempts if validating_live_main else attempts + 1
    save(path, mode, marker, reserved, 'STARTED')
    if mode == 'proxy' and observe(mode) == 'TLS_READY':
        if last_status != 'TLS_READY':
            wake_main_once(path.parent, marker)
        return save(path, mode, marker, 0, 'TLS_READY')
    status, reason = launch(mode)
    if mode == 'proxy' and status == 'RECOVERED':
        wake_main_once(path.parent, marker)
    if status == 'WAIT':
        used = attempts
    elif status in OK:
        used = 0
    else:
        used = reserved
    return save(path, mode, marker, used, status, reason)


def already_in_progress_receipt(mode):
    return {
        'mode': mode,
        'status': 'ALREADY_IN_PROGRESS',
        'reason': 'lock-contention',
        'recordedAtUtc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
    }


def tick(mode, state_dir=STATE):
    state_dir.mkdir(parents=True, exist_ok=True)
    with (state_dir / f'{mode}.lock').open('a+b') as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return already_in_progress_receipt(mode)
        try:
            return advance(mode, state_dir / f'{mode}.json')
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('main', 'proxy'))
    mode = parser.parse_args().mode
    try:
        receipt = tick(mode)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        # Keep the unreadable receipt intact. Task Scheduler surfaces this code.
        return 3
    return 0 if receipt['status'] in CLEAN_RECEIPT_STATUSES else 2


if __name__ == '__main__':
    raise SystemExit(main())
