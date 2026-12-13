"""Serialize RAG runtime operations for BAT, users, and automation."""

import argparse
import contextlib
import hashlib
import importlib.util
import json
import ntpath
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from post_boot_restart_guard import redact_text

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = 'awx.rag_bat_bridge.v1'
SERVICE = 'rag-backend-18180'
SERVICES = {'main': SERVICE, 'dev': 'rag-backend-18190'}
PORTS = {'main': 18180, 'dev': 18190}
LOCKS = ('var/rag-launcher/lifecycle.lock', 'run/g2-runtime/operation.lock',
         'var/central-coord/state.lock', 'var/central-coord/port-authority.lock')
AGENT_MARKERS = ('DEVIN', 'AGENT_SESSION', 'AWX_AGENT_WORKER', 'CI', 'CONTINUOUS_INTEGRATION',
                 'CODEX', 'CODEX_SESSION', 'CODEX_THREAD_ID', 'ANTIGRAVITY', 'AGY_SESSION',
                 'AWX_NONINTERACTIVE', 'NONINTERACTIVE')
AGENT_LABELS = ('agent', 'devin', 'codex', 'antigravity', 'agy', 'ci')


class Refused(RuntimeError):
    """A safe, public decision code."""


class LockBusy(TimeoutError):
    pass


@dataclass(frozen=True)
class Build:
    fingerprint: str | None
    release_id: str | None


def now():
    return datetime.now(timezone.utc).isoformat()


def read_json(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return {}
    if not isinstance(value, dict):
        raise Refused('STATE_INVALID')
    return value


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        with temporary.open('x', encoding='utf-8') as stream:
            json.dump(value, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextlib.contextmanager
def file_lock(path, timeout):
    """Use the same first-byte lock as the runtime manager and coordinator."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as handle:
        if handle.tell() == 0:
            handle.write(b'\0')
            handle.flush()
        if os.name == 'nt':
            import msvcrt

            def lock_byte(unlock=False):
                handle.seek(0)
                mode = msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK
                msvcrt.locking(handle.fileno(), mode, 1)
        else:
            import fcntl

            def lock_byte(unlock=False):
                mode = fcntl.LOCK_UN if unlock else fcntl.LOCK_EX | fcntl.LOCK_NB
                fcntl.flock(handle.fileno(), mode)

        deadline = time.monotonic() + timeout
        while True:
            try:
                lock_byte()
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise LockBusy(path.name) from None
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))
        try:
            yield
        finally:
            lock_byte(unlock=True)


def matches_process(record, live):
    if not live or not all(live.get(key) for key in ('created', 'ExecutablePath', 'CommandLine')):
        return False
    return (type(record.get('pid')) is int and record['pid'] > 4
            and record['pid'] == live.get('ProcessId')
            and record.get('created') == live['created']
            and record.get('exe') == live['ExecutablePath']
            and record.get('commandHash') == hashlib.sha256(live['CommandLine'].encode()).hexdigest()
            and ntpath.basename(live['ExecutablePath']).lower() in ('java.exe', 'javaw.exe'))


def identify_rag_main_process(record, live, listeners, repo_root, *, port=18180,
                              target='main', arg_hash=None):
    """Require an exact launcher identity and sole ownership of the target port."""
    if (not matches_process(record, live) or set(listeners) != {record['pid']}
            or record.get('port') != port or record.get('role') != target):
        return False
    command = live['CommandLine']
    if re.search(r'GradleDaemon|com\.intellij\.idea\.Main|org\.eclipse\.equinox', command, re.I):
        return False
    argfile = record.get('argfile')
    if argfile:
        # The manager attests the app, role, and ports in this exact argument file.
        # Compare only the digest and path. Its contents can contain private flags.
        base = Path(repo_root).resolve() / 'run/g2-runtime/runs'
        path = Path(argfile).resolve()
        if (path.name != 'java.args' or path.parent.parent != base
                or not path.parent.name.startswith(target + '-')
                or not arg_hash or arg_hash != record.get('argHash')):
            return False
        tokens = re.findall(r'"@([^"]+)"|@"([^"]+)"|@([^\s"]+)', command)
        cwd = Path(record.get('cwd') or repo_root).resolve()
        return cwd.is_relative_to(Path(repo_root).resolve()) and any(
            (cwd / next(value for value in token if value)).resolve() == path for token in tokens)
    root_marker = ntpath.normcase(str(Path(repo_root).resolve())).rstrip('\\') + '\\'
    normalized = ntpath.normcase(command)
    application = re.search(r'\bcom\.example\.lms\.LmsApplication\b', command, re.I)
    jar = re.search(r'-jar\s+(?:"([^"]+)"|(\S+))', command, re.I)
    if jar:
        artifact = ntpath.normcase(jar[1] or jar[2])
        application = application or (artifact.startswith(root_marker)
                                      and re.fullmatch(r'(?:demo-1[^\\]*|app)\.jar',
                                                       ntpath.basename(artifact)))
    return bool(root_marker in normalized and application
                and re.search(rf'(?:--|-D)server\.port={port}(?!\d)', command))


def quiet(command, timeout, *, env=None):
    return subprocess.run(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=timeout)


class Runtime:
    """Delegate to the runtime manager without re-entering its CLI lock."""

    def __init__(self, request):
        self.request = request
        self.base = request.repo_root / 'run/g2-runtime'
        spec = importlib.util.spec_from_file_location('rag_runtime_manager', self.base / 'manage.py')
        self.manager = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.manager)
        self.legacy = (request.stack_launcher and request.target == 'main'
                       and not (self.base / 'current.json').is_file())

    @property
    def target(self):
        return self.request.target

    @property
    def port(self):
        return self.request.port

    def owners(self):
        from safe_service_port_ctl import _netstat_listeners

        return [_netstat_listeners(port) for port in range(self.port, self.port + 3)]

    def check_authority(self):
        from agent_port_lease import list_port_owners
        from central_exec_coordinator import Store, _owner_live, utc_now

        authority = Store(self.request.repo_root / 'var/central-coord').load().get('portAuth')
        if (authority and _owner_live(authority, utc_now())
                and not self.manager.coordinator_is_ancestor(authority.get('pid'))):
            raise Refused('FOREIGN_PORT_AUTHORITY')
        if any(lease['port'] in range(self.port, self.port + 3) for lease in list_port_owners()):
            raise Refused('FOREIGN_PORT_LEASE')
        boundary = 'access-boundary.json' if self.target == 'main' else 'local-access-boundary.json'
        if ((self.request.command != 'stop' and (self.base / boundary).is_file()) or (self.target == 'main'
                and ((self.base / self.manager.MAIN_LAUNCH_INTENT).exists()
                     or read_json(self.base / 'transaction.json').get('phase') in
                     ('shutdown-pending', 'verified-candidate', *self.manager.ROLLBACK_PHASES)))):
            raise Refused('RUNTIME_REQUIRES_RECONCILIATION')

    def current(self, owners=None):
        if owners is None:
            owners = self.owners()
        record = read_json(self.base / f'{self.target}.json')
        if not any(owners):
            if record.get('pid') and self.alive(record):
                raise Refused('RUNTIME_STARTING_OR_DRAINING')
            return None
        if self.legacy and not record:
            return self.legacy_current(owners)
        pid = record.get('pid')
        if (not pid or owners[0] != [pid] or owners[1] != [pid] or owners[2] not in ([], [pid])):
            raise Refused('PORT_OWNER_UNVERIFIED')
        live = self.manager.process(pid)
        argfile = record.get('argfile')
        arg_hash = None
        if argfile:
            path = Path(argfile).resolve()
            runs = (self.base / 'runs').resolve()
            if path.is_relative_to(runs) and path.name == 'java.args' and path.is_file():
                arg_hash = self.manager.digest(path)
        if not identify_rag_main_process(record, live, owners[0], self.request.repo_root,
                                         port=self.port, target=self.target, arg_hash=arg_hash):
            raise Refused('PORT_OWNER_UNVERIFIED')
        return record

    def status(self):
        owners = self.owners()
        result = {'listenerPids': owners[0], 'pid': None,
                  'ownership': 'UNVERIFIED' if any(owners) else 'PORTS_FREE'}
        try:
            record = self.current(owners)
        except (OSError, RuntimeError):
            return result
        if record:
            result.update(pid=record['pid'], ownership='VERIFIED')
        return result

    def legacy_current(self, owners):
        if len(owners[0]) != 1 or owners[1] != owners[0] or owners[2] not in ([], owners[0]):
            raise Refused('PORT_OWNER_UNVERIFIED')
        pid = owners[0][0]
        if type(pid) is not int or pid <= 4:
            raise Refused('PORT_OWNER_UNVERIFIED')
        script = str(self.request.repo_root / 'scripts/start_rag_stack.ps1').replace("'", "''")
        # Reuse the launcher's manifest and candidate checks without taking its mutex.
        ps = (f"$ErrorActionPreference='Stop'; . '{script}'; "
              "$peers=@(Get-RagSpringCandidates | Where-Object { $_.metaDisplay -and $_.role -eq 'dev' }); "
              f"if ($peers.Count -ne 1 -or $peers[0].processId -ne {pid}) {{exit 2}}; "
              f"$m=Find-RagRuntimeManifest -ProcessId {pid}; "
              "$v=Test-AwxOwnedRuntimeIdentity -Manifest $m -Root $script:RagRoot; "
              f"if (-not $v.ok -or $v.listenerPid -ne {pid}) {{exit 2}}; exit 0")
        if quiet(['powershell.exe', '-NoProfile', '-Command', ps], 20).returncode:
            raise Refused('PORT_OWNER_UNVERIFIED')
        live = self.manager.process(pid)
        if not live:
            raise Refused('PORT_OWNER_UNVERIFIED')
        record = self.manager.identity(live)
        if not matches_process(record, live):
            raise Refused('PORT_OWNER_UNVERIFIED')
        return record

    def build(self, release_id=None):
        if self.legacy:
            return Build(None, None)
        if release_id is None:
            if self.target == 'dev':
                _, release, _ = self.manager.verified_dev_selection()
            else:
                selected = read_json(self.base / 'current.json')
                release = Path(selected['release']) if selected.get('release') else None
                if release is None:
                    raise Refused('STALE_BUILD')
        else:
            if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}', release_id):
                raise Refused('STALE_BUILD')
            release = self.base / 'releases' / release_id
        path = release.resolve()
        if path.parent != (self.base / 'releases').resolve() or path.name != release.name:
            raise Refused('STALE_BUILD')
        manifest = self.manager.verify_release(path)
        fingerprint = manifest.get('jarSha256') or manifest.get('fullHash')
        if not fingerprint or not re.fullmatch(r'[0-9a-f]{64}', fingerprint):
            raise Refused('STALE_BUILD')
        return Build(fingerprint, path.name)

    def validate_launch_args(self):
        if self.legacy:
            switches = ('-devwatch', '-headless', '-nogpu', '-preload', '-userrequestedrestart')
            value_options = ('-ollamaport', '-timeoutseconds')
        else:
            switches = ('-headless', '-nogpu')
            value_options = ()
        values = iter(self.request.stack_args)
        for value in values:
            name, _, setting = value.lower().partition(':')
            if name in switches and setting in ('', '$true', '$false'):
                continue
            if name in value_options and (setting or next(values, '')).isdigit():
                continue
            raise Refused('UNSAFE_STACK_ARGUMENTS')

    def alive(self, record):
        return matches_process(record, self.manager.process(record['pid']))

    def signal(self, record, *, force):
        if not self.alive(record):
            return
        if not force:
            try:
                self.manager.private_console(record, signal=True)
                return
            except (RuntimeError, subprocess.TimeoutExpired):
                pass
        # Repeat the full identity check in the process performing the signal.
        script = (
            "$ErrorActionPreference='Stop'; "
            f"$proc=Get-Process -Id {record['pid']} -ErrorAction SilentlyContinue; "
            "if (-not $proc) {exit 0}; $null=$proc.Handle; "
            f"$p=Get-CimInstance Win32_Process -Filter 'ProcessId={record['pid']}'; "
            "$h=[Security.Cryptography.SHA256]::Create(); "
            "if (-not $p -or -not $p.CommandLine) {exit 0}; "
            "$hash=[BitConverter]::ToString($h.ComputeHash("
            "[Text.Encoding]::UTF8.GetBytes($p.CommandLine))).Replace('-','').ToLowerInvariant(); "
            f"if ($hash -ne '{record['commandHash']}' -or $p.CreationDate.ToUniversalTime()."
            f"ToString('o') -ne '{record['created']}' -or $p.Name -notin @('java.exe','javaw.exe')) "
            "{exit 2}; "
        )
        if force:
            script += "$proc.Kill()"
        else:
            script += "$null=$proc.CloseMainWindow()"
        if quiet(['powershell.exe', '-NoProfile', '-Command', script], 10).returncode:
            raise Refused('STOP_SIGNAL_REFUSED')

    def wait_exit(self, record, seconds):
        return wait_until(lambda: not self.alive(record), seconds)

    def wait_ports(self, seconds):
        return wait_until(lambda: not any(self.owners()), seconds)

    def stack(self, name, *args, timeout):
        command = ['powershell.exe', '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                   '-File', str(self.request.repo_root / f'scripts/{name}_rag_stack.ps1'), *args]
        return quiet(command, timeout).returncode == 0

    def stop_legacy(self):
        return self.stack('stop', '-MetaDisplay', '-GraceSeconds', '20', timeout=120)

    def start(self, build):
        if self.legacy:
            if not self.stack('start', '-MetaDisplay', '-DevWatch', '-NoReapConflicts',
                              *self.request.stack_args, timeout=1850):
                raise Refused('STACK_START_FAILED')
            return self.current()
        return self.manager.start(self.target, self.base / 'releases' / build.release_id)

    def ready(self, record):
        if not record or not self.alive(record):
            return False
        if self.legacy:
            return self.health()
        verified = self.manager.ready(record, local_refresh=self.target == 'dev')
        return (self.current() is not None
                and verified['checks']['aggregateHealth'] == {'http': 200, 'status': 'UP'})

    def health(self):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), self.manager.NoChatRedirect())
        with opener.open(f'http://127.0.0.1:{self.port + 1}/actuator/health', timeout=5) as response:
            return response.status == 200 and json.load(response).get('status') == 'UP'

    def commit(self, record, build):
        if self.legacy:
            return
        if self.target == 'dev':
            record['vibeVerifiedAt'] = now()
            self.manager.save(self.base / 'dev.json', record)
            return
        current = read_json(self.base / 'current.json')
        if current.get('id') != build.release_id:
            release = self.base / 'releases' / build.release_id
            last_good = read_json(last_good_path(self.request.state_root, self.target))
            current = {'id': build.release_id, 'release': str(release),
                       'promoted': last_good['verifiedAtUtc'], 'recovery': 'previous-release'}
            if read_json(release / 'manifest.json').get('kind') == self.manager.BOOT_KIND:
                current['inputKind'] = self.manager.BOOT_KIND
        current.update(pid=record['pid'], recovered=now())
        self.manager.save(self.base / 'current.json', current)


def wait_until(check, seconds):
    deadline = time.monotonic() + seconds
    while True:
        if check():
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(remaining, 0.2))


def manual_stop_path(root, target='main'):
    name = 'manual-stop.json' if target == 'main' else 'dev-manual-stop.json'
    return root / f'var/rag-launcher/{name}'


def manual_guard(root, target='main'):
    state = read_json(root / 'var/post-boot-restart-guard/state.json')
    row = state.get('services', {}).get(SERVICES.get(target, SERVICE), {})
    return row.get('status') == 'HOLD_MANUAL_STOP' or bool(row.get('manualStop'))


def update_manual(path, active, caller, reason, pid, sync):
    current = read_json(path)
    value = {'schema': 'awx.rag_manual_stop.v1', 'active': active,
             'stoppedAtUtc': now() if active else current.get('stoppedAtUtc'),
             'caller': caller, 'reason': reason,
             'pidAtStop': pid if active else current.get('pidAtStop'),
             'clearedAtUtc': None if active else now()}
    write_json(path, value)
    try:
        return 'SYNCED' if sync is not None and sync(active, reason) is not False else (
            'SKIPPED_SANDBOX' if sync is None else 'SYNC_FAILED')
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return 'SYNC_FAILED'


def stop_runtime(runtime, record):
    if record and getattr(runtime, 'legacy', False):
        if not runtime.stop_legacy():
            raise Refused('STOP_FAILED')
    elif record:
        runtime.signal(record, force=False)
        if not runtime.wait_exit(record, 20):
            runtime.wait_ports(0)
            runtime.signal(record, force=True)
            if not runtime.wait_exit(record, 5):
                raise Refused('STOP_TIMEOUT')
    if not runtime.wait_ports(5):
        raise Refused('PORT_NOT_RELEASED')


def previous_build(runtime, path, incumbent):
    row = read_json(path)
    release_id = row.get('releaseId')
    expected = row.get('buildFingerprint')
    verified_at = row.get('verifiedAtUtc')
    if not row and incumbent and incumbent.get('ready') is True and incumbent.get('release'):
        release_id = Path(incumbent['release']).name
        verified_at = incumbent.get('verified')
    if not (release_id and verified_at and (expected or not row)):
        return None
    try:
        if datetime.fromisoformat(verified_at).tzinfo is None:
            return None
        build = runtime.build(release_id)
    except (OSError, ValueError, RuntimeError):
        return None
    if not build.fingerprint or (expected and build.fingerprint != expected):
        return None
    if not row:
        remember_build(path, build, verified_at)
    return build


def start_runtime(runtime, build, last_good, previous, result, phase):
    started = None
    try:
        phase('STARTING')
        started = runtime.start(build)
        phase('VERIFYING_READINESS')
        if not runtime.ready(started):
            raise Refused('START_NOT_READY')
        runtime.commit(started, build)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        result['startFailure'] = str(error) if isinstance(error, Refused) else type(error).__name__
        code = getattr(error, 'code', None)
        if code in (401, 403, 429) or str(error).startswith('http-access-boundary-'):
            return 'START_FAILED_ACCESS_BOUNDARY'
        try:
            # Only the launch receipt can authorize cleanup of a process.
            if started is None and runtime.current() is not None:
                return 'START_FAILED_CLEANUP_UNVERIFIED'
            stop_runtime(runtime, started)
            if previous is None:
                return 'START_FAILED'
            phase('ROLLING_BACK')
            restored = runtime.start(previous)
            if not runtime.ready(restored):
                return 'ROLLBACK_FAILED'
            runtime.commit(restored, previous)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            return 'ROLLBACK_FAILED' if previous else 'START_FAILED_CLEANUP_UNVERIFIED'
        result.update(rollbackApplied=True, pid=restored['pid'], releaseId=previous.release_id)
        return 'START_FAILED_ROLLBACK'
    result.update(pid=started['pid'], releaseId=build.release_id)
    remember_build(last_good, build)
    return 'STARTED'


def run_locked(request, runtime_for_request, result, sync, phase):
    root = request.state_root
    target = request.target
    manual = manual_stop_path(root, target)
    action = request.command
    result['manualStopActive'] = read_json(manual).get('active') is True or manual_guard(root, target)
    active = result['manualStopActive']
    manual_request = request.manual or (request.caller == 'user' and not request.no_manual)
    if (action in ('start', 'restart', 'reflect') and active and not manual_request
            and request.caller != 'user' and not request.force_override_manual_stop):
        raise Refused('MANUAL_STOP_ACTIVE')
    reason = redact_text(request.reason or action, limit=240)

    def set_manual(value, pid=None):
        result['guardSync'] = update_manual(manual, value, request.caller, reason, pid, sync)
        result['manualStopActive'] = value or (
            result['guardSync'] != 'SYNCED' and manual_guard(root, target))

    if action == 'clear-manual-stop':
        set_manual(False)
        return 'MANUAL_STOP_CLEARED'
    if action == 'manual-stop':
        try:
            record = runtime_for_request().current()
        except (RuntimeError, OSError):
            record = None
        set_manual(True, record['pid'] if record else None)
        return 'MANUAL_STOP_SET'

    runtime = runtime_for_request()
    check_authority = getattr(runtime, 'check_authority', None)
    if check_authority is not None:
        check_authority()
    try:
        record = runtime.current()
    except (RuntimeError, OSError):
        if action == 'stop' and manual_request:
            set_manual(True)
        raise
    if action == 'stop':
        if manual_request:
            set_manual(True, record['pid'] if record else None)
        phase('STOPPING')
        stop_runtime(runtime, record)
        return 'STOPPED'

    try:
        build = runtime.build()
    except (OSError, RuntimeError, ValueError):
        raise Refused('STALE_BUILD') from None
    result['buildFingerprint'] = build.fingerprint
    if request.build_fingerprint is not None and request.build_fingerprint != build.fingerprint:
        raise Refused('STALE_BUILD')
    validate_launch_args = getattr(runtime, 'validate_launch_args', None)
    if validate_launch_args is not None:
        validate_launch_args()
    if active and (request.manual or request.caller == 'user'):
        set_manual(False)
    last_good = last_good_path(root, request.target)
    if record and action != 'restart':
        release_id = record.get('releaseId') or (Path(record['release']).name if record.get('release') else None)
        if build.release_id != release_id:
            raise Refused('RUNNING_BUILD_DIFFERS')
        if not runtime.ready(record):
            raise Refused('NOT_READY')
        remember_build(last_good, build)
        result.update(pid=record['pid'], releaseId=release_id)
        return 'ALREADY_READY'

    previous = previous_build(runtime, last_good, record)
    if action == 'restart':
        phase('STOPPING')
        stop_runtime(runtime, record)
    elif not runtime.wait_ports(0):
        raise Refused('PORT_NOT_RELEASED')
    return start_runtime(runtime, build, last_good, previous, result, phase)


def last_good_path(root, target):
    suffix = '' if target == 'main' else '-dev'
    return root / f'var/rag-launcher/last-good-build{suffix}.json'


def remember_build(path, build, verified_at=None):
    if build.fingerprint and build.release_id:
        write_json(path, {'buildFingerprint': build.fingerprint,
                          'releaseId': build.release_id, 'verifiedAtUtc': verified_at or now()})


def execute(request, *, runtime=None, lock=file_lock, guard_sync=None, audit=None):
    root = request.state_root
    live_root = request.repo_root == ROOT and root == ROOT
    result = {'schema': SCHEMA, 'target': request.target, 'caller': request.caller,
              'command': request.command, 'port': request.port, 'ok': False, 'blocked': False,
              'decision': 'ERROR', 'rollbackApplied': False, 'manualStopActive': False,
              'dryRun': request.dry_run}
    run_id = uuid.uuid4().hex[:12]

    def runtime_for_request():
        nonlocal runtime
        if runtime is None:
            if not live_root:
                raise Refused('SANDBOX_RUNTIME_UNAVAILABLE')
            runtime = Runtime(request)
        return runtime

    def phase(decision, *, end=False):
        if audit is not None and not request.dry_run and request.command != 'status':
            try:
                audit(dict(result, decision=decision, runId=run_id, phase='end' if end else 'begin'))
            except (OSError, RuntimeError, subprocess.SubprocessError):
                pass

    marker = root / 'var/rag-launcher/active-restart.json'
    restarting = request.command == 'restart'
    try:
        manual = read_json(manual_stop_path(root, request.target))
        result['manualStopActive'] = manual.get('active') is True or manual_guard(root, request.target)
        if request.dry_run:
            result.update(ok=True, decision='DRY_RUN')
        elif request.command == 'status':
            recorded = read_json(root / f'run/g2-runtime/{request.target}.json')
            active = read_json(marker)
            if runtime is None and live_root:
                result.update(runtime_for_request().status())
            else:
                live = runtime.current() if runtime is not None else None
                result.update(pid=live['pid'] if live else None,
                              ownership='VERIFIED' if live else 'NOT_OBSERVED')
            result.update(ok=True, decision='STATUS', recordedPid=recorded.get('pid'),
                          recordedReady=recorded.get('ready') is True,
                          restartRecorded=bool(active))
        else:
            if live_root and request.port != PORTS[request.target]:
                raise Refused('TARGET_PORT_MISMATCH')
            if live_root and guard_sync is None:
                guard_sync = lambda active, reason: sync_guard(active, reason, request.target)
            if live_root and audit is None:
                audit = append_audit
            phase('REQUESTED')
            with contextlib.ExitStack() as locks:
                # A restart never queues behind another restart holding the first lock.
                locks.enter_context(lock(root / LOCKS[0], 0 if restarting else request.lock_timeout))
                if restarting:
                    write_json(marker, {'pid': os.getpid(), 'target': request.target,
                                        'port': request.port, 'startedAtUtc': now()})
                    locks.callback(marker.unlink, missing_ok=True)
                for relative in LOCKS[1:]:
                    try:
                        locks.enter_context(lock(root / relative, request.lock_timeout))
                    except PermissionError:
                        if live_root or relative != LOCKS[1]:
                            raise
                        fallback = root / 'var/rag-launcher/operation.lock'
                        locks.enter_context(lock(fallback, request.lock_timeout))
                result['decision'] = run_locked(request, runtime_for_request, result, guard_sync, phase)
                result['ok'] = not result['decision'].startswith(('START_FAILED', 'ROLLBACK_FAILED'))
    except LockBusy as error:
        concurrent = error.args[0] == 'lifecycle.lock' and restarting and marker.is_file()
        result.update(blocked=True, decision='RESTART_IN_PROGRESS' if concurrent else 'LOCK_BUSY')
    except Refused as error:
        result.update(blocked=True, decision=str(error))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        result.update(ok=False, decision='OPERATION_FAILED', errorType=type(error).__name__)
    phase(result['decision'], end=True)
    return result


def sync_guard(active, reason, target='main'):
    action = 'manual-stop' if active else 'clear-manual-stop'
    command = [sys.executable, '-B', str(ROOT / 'scripts/post_boot_restart_guard.py'),
               action, '--service', SERVICES.get(target, SERVICE), '--reason=' + reason, '--json']
    return quiet(command, 15).returncode == 0


def append_audit(row):
    command = [sys.executable, '-B', str(ROOT / 'scripts/bat_run_ledger.py'), 'append',
               '--bat', 'rag_bat_controller_bridge.py', '--phase', row['phase'],
               '--runkey', row['runId'], '--lifecycle-mode', row['command'],
               '--reason-code', row['decision'], '--rollback-applied', str(int(row['rollbackApplied'])),
               '--manual-stop-active', str(int(row['manualStopActive']))]
    if row.get('buildFingerprint'):
        command += ['--build-fingerprint', row['buildFingerprint']]
    if row['phase'] == 'end':
        command += ['--exit', str(0 if row['ok'] else 2)]
    quiet(command, 5, env=dict(os.environ, AWX_CALLER=row['caller']))


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('status', 'manual-stop', 'clear-manual-stop',
                                            'start', 'stop', 'restart', 'reflect'))
    parser.add_argument('--target', choices=PORTS, default='main')
    parser.add_argument('--caller', choices=('user', 'agent', 'bat', 'orchestrator'))
    manual = parser.add_mutually_exclusive_group()
    manual.add_argument('--manual', action='store_true')
    manual.add_argument('--no-manual', action='store_true')
    parser.add_argument('--force-override-manual-stop', action='store_true')
    parser.add_argument('--reason')
    parser.add_argument('--build-fingerprint')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--state-root', type=Path)
    parser.add_argument('--repo-root', type=Path, default=ROOT)
    parser.add_argument('--port', type=int)
    parser.add_argument('--lock-timeout', type=float, default=2)
    parser.add_argument('--stack-launcher', action='store_true', help=argparse.SUPPRESS)
    if '--' in argv:
        index = argv.index('--')
        argv, stack_args = argv[:index], argv[index + 1:]
    else:
        stack_args = []
    request = parser.parse_args(argv)
    if stack_args and not request.stack_launcher:
        parser.error('extra arguments require the BAT stack launcher')
    if request.stack_launcher and os.environ.get('AWX_RAG_FORCE_OVERRIDE_MANUAL_STOP') == '1':
        request.force_override_manual_stop = True
    request.stack_args = stack_args
    request.repo_root = request.repo_root.resolve()
    request.state_root = (request.state_root or request.repo_root).resolve()
    request.port = PORTS[request.target] if request.port is None else request.port
    if not 1 <= request.port <= 65533 or not 0 <= request.lock_timeout <= 60:
        parser.error('expected port 1–65533 and lock timeout 0–60')
    if request.caller is None:
        caller = os.environ.get('AWX_CALLER', '').lower() if request.stack_launcher else ''
        if caller in AGENT_LABELS:
            request.caller = 'agent'
        elif caller == 'orchestrator':
            request.caller = 'orchestrator'
        elif caller in ('user', 'bat'):
            request.caller = 'user'
        elif request.stack_launcher and any(os.environ.get(name) for name in AGENT_MARKERS):
            request.caller = 'agent'
        else:
            request.caller = 'user'
    return request


def main(argv=None):
    request = parse_args(sys.argv[1:] if argv is None else argv)
    result = execute(request)
    if request.json:
        print(json.dumps(result))
    else:
        print(f"[RAG BRIDGE] {result['target']} {result['command']} {result['decision']}")
    return 0 if result['ok'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
