"""Host-local AWX paths; importing this module has no startup side effects."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath, PurePosixPath
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid

try:
    from scripts.awx_shared_state import Conflict, plain_path
except ModuleNotFoundError:
    from awx_shared_state import Conflict, plain_path


def host_facts(root, system=None, environ=None):
    system = system or platform.system()
    env = os.environ if environ is None else environ
    text = str(root).replace('\\','/')
    role = 'notebook' if text.lower().startswith('y:/') else ('desktop' if system=='Windows' else 'macbook' if system=='Darwin' else 'posix')
    if system=='Windows':
        home = PureWindowsPath(env.get('USERPROFILE',str(Path.home())))
        base = PureWindowsPath(env.get('LOCALAPPDATA',str(home/'AppData/Local')))/'AWX'
    else:
        home = PurePosixPath(env.get('HOME',str(Path.home())))
        base = home/'Library/Application Support/AWX' if system=='Darwin' else PurePosixPath(env.get('XDG_STATE_HOME',str(home/'.local/state')))/'AWX'
    identity = hashlib.sha256((system+'|'+socket.gethostname()).encode()).hexdigest()[:12]
    return {'system':system,'role':role,'hostId':role+'-'+identity,'stateBase':str(base),
            'shell':'ps1' if system=='Windows' else 'sh','python':sys.executable}


def local_state_root(root: Path, override=None):
    root = plain_path(root)  # Preserve canonical Y: spelling; never resolve it to UNC.
    facts = host_facts(root)
    key = hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()[:16]
    base = Path(override) if override else Path(facts['stateBase'])/'workspaces'/key/facts['hostId']
    base = plain_path(base)
    if base == root or root in base.parents:
        raise Conflict('host-state-inside-source')
    text = str(base).replace('\\','/').lower()
    if text.startswith(('//','y:/','/volumes/','/mnt/','/media/')):
        raise Conflict('host-state-on-shared-storage')
    if os.name=='nt':
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(str(base.anchor))==4:
            raise Conflict('host-state-on-network-drive')
    return base


def child_environment(root: Path, state: Path):
    env = os.environ.copy()
    try:
        from scripts.awx_project_secrets import runtime_environment, environment, enabled, catalog, manual_values_active
        from scripts.awx_device_bus import REGISTRY_SAMPLE_SIZE, registry_status
    except ModuleNotFoundError:
        from awx_project_secrets import runtime_environment, environment, enabled, catalog, manual_values_active
        from awx_device_bus import REGISTRY_SAMPLE_SIZE, registry_status
    if enabled(root) and not manual_values_active(root):
        names = {n for ns in catalog(root)['providers'].values() for n in ns}
        env.update(environment(names))  # Newly launched children see current User values.
    env = runtime_environment(root, env)
    local_state_root(root,env.get('CODEX_HOME') or Path.home()/'.codex')
    capability_context = None
    capability_cache = state/'capability-context.json'
    capability_ttl = _bounded_seconds('AWX_CAPABILITY_CONTEXT_TTL', 120.0, 0.0, 3600.0)
    if capability_ttl > 0:
        try:
            if time.time() - capability_cache.stat().st_mtime < capability_ttl:
                capability_context = capability_cache.read_text(encoding='utf-8')
        except OSError:
            pass
    if capability_context is None:
        capability_context = json.dumps(registry_status(root, recent_limit=REGISTRY_SAMPLE_SIZE), ensure_ascii=True)
        if capability_ttl > 0:
            try:
                capability_cache.parent.mkdir(parents=True, exist_ok=True)
                stage = capability_cache.with_name(
                    'capability-context.tmp.{}.{}'.format(os.getpid(), uuid.uuid4().hex))
                try:
                    stage.write_text(capability_context, encoding='utf-8')
                    os.replace(stage, capability_cache)
                finally:
                    try:
                        if stage.exists():
                            stage.unlink()
                    except OSError:
                        pass
            except OSError:
                pass
    env.update({'PYTHONDONTWRITEBYTECODE':'1','AWX_SPLIT_BUILD_OUTPUTS':'1',
                'AWX_BUILD_HOST_ID':host_facts(root)['hostId'],
                'GRADLE_USER_HOME':str(state/'gradle-user'),
                'AWX_LOCAL_STATE_ROOT':str(state),
                'AWX_SOURCE_ROOT':str(root),
                'AWX_CAPABILITY_REGISTRY_ROOT':str(root/'data/device-resources/registry'),
                'AWX_CAPABILITY_CONTEXT':capability_context,
                'RUNTIME_TOOLKIT_EVIDENCE_PATH':str(state/'toolkit-current.json'),
                'AWX_PROJECT_CACHE_DIR':str(state/'gradle-project')})
    return env


def runtime_command(root: Path, runtime: str, state: Path):
    if runtime=='gradle':
        return [str(root/('gradlew.bat' if os.name=='nt' else 'gradlew')),
                '--project-dir',str(root),'--project-cache-dir',str(state/'gradle-project'),
                '-Pawx.splitBuildOutputs=true','-Pawx.buildHostId='+host_facts(root)['hostId']]
    if runtime=='control-tower':
        return [sys.executable,str(root/'scripts/awx_mcp_stdio_server.py')]
    if runtime=='control-tower-embed':
        return []  # Served in-process by main(); no nested child command.
    if runtime=='toolkit':
        return [sys.executable,'-B',str(root/'scripts/awx_mcp_toolbox.py'),'runtime']
    if runtime=='glm':
        java = os.environ.get('AWX_JAVA') or (str(Path(os.environ['JAVA_HOME'])/'bin'/('java.exe' if os.name=='nt' else 'java')) if os.environ.get('JAVA_HOME') else shutil.which('java'))
        jar = os.environ.get('AWX_GLM_JAR')
        if not java or not Path(java).is_file():raise Conflict('java-runtime-missing')
        if not jar:
            candidates=list((state/'artifacts').glob('glm-agent-mcp*.jar'))
            if len(candidates)!=1:raise Conflict('local-glm-jar-evidence-needed')
            jar=str(candidates[0])
        jar_path=plain_path(Path(jar))
        local_state_root(root,jar_path.parent)
        if not jar_path.is_file():raise Conflict('glm-jar-missing')
        return [java,'-jar',str(jar_path),'--transport=stdio']
    raise Conflict('unknown-runtime')


def _bounded_seconds(name, default, lower, upper):
    try:
        value = float(os.environ.get(name, '') or default)
    except ValueError:
        return default
    return min(max(value, lower), upper)


CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)


def _child_creationflags(os_name=None):
    """Windows runtime children never flash a console window.

    CREATE_NO_WINDOW alone (never DETACHED_PROCESS) keeps inherited
    stdin/stdout/stderr pipes connected, so stdio MCP framing survives.
    Popen rejects a nonzero flag off Windows, so other platforms get 0.
    """
    return CREATE_NO_WINDOW if (os_name or os.name) == 'nt' else 0


def _iso_utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _record_runtime_trace(state, **fields):
    """Append one secret-free JSON line to <state>/runtime-trace.jsonl.

    Only pid/childPid/runtime/startedAt/exitCode/errorMessage/durationMs style
    fields land here; the command line and environment never do. Pure
    observability: any OSError is swallowed so tracing can never break stdio
    MCP framing or keep a runtime from exiting.
    """
    if state is None:
        return None
    try:
        path = Path(state) / 'runtime-trace.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'a', encoding='utf-8') as stream:
            stream.write(json.dumps({'service': 'awx-stdio-host', **fields},
                                    ensure_ascii=True, separators=(',', ':')) + '\n')
        return path
    except OSError:
        return None


def stdio_supervision():
    return {'failSoftSeconds': _bounded_seconds('AWX_STDIO_FAILSOFT_SECONDS', 30.0, 1.0, 600.0),
            'heartbeatSeconds': _bounded_seconds('AWX_STDIO_HEARTBEAT_SECONDS', 10.0, 1.0, 300.0),
            'eofGraceSeconds': _bounded_seconds('AWX_STDIO_EOF_GRACE_SECONDS', 30.0, 1.0, 600.0),
            'enabled': os.environ.get('AWX_STDIO_SUPERVISE', '1').strip().lower() not in ('0', 'false', 'off')}


_WIN_SHIM_IMAGES = frozenset({'python.exe', 'pythonw.exe', 'cmd.exe', 'powershell.exe',
                              'pwsh.exe', 'conhost.exe', 'bash.exe', 'sh.exe'})


def _proc_ppid(pid):
    """Linux-only parent lookup via /proc; None when unavailable."""
    try:
        with open('/proc/%d/stat' % pid, 'rb') as stream:
            return int(stream.read().rsplit(b')', 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return None


def _posix_alive_fn():
    try:
        ppid = os.getppid()
    except OSError:
        return lambda: True
    gppid = _proc_ppid(ppid)  # A surviving shim parent reparents on its own parent's death.

    def alive():
        try:
            if os.getppid() != ppid:
                return False
        except OSError:
            return True
        return gppid is None or _proc_ppid(ppid) == gppid
    return alive


def _win_alive_fn():
    """Alive while every shim-chain ancestor plus the client image exists.

    A venv/shim python.exe survives its own parent, so checking only the
    immediate parent leaves grandchildren orphaned. We hold a SYNCHRONIZE
    handle for each python/shell ancestor plus the first real client image;
    WaitForSingleObject is PID-reuse safe, and restarts above the client
    (e.g. explorer.exe) cannot fire a false positive.
    """
    import ctypes
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    kernel.WaitForSingleObject.restype = w.DWORD
    kernel.CloseHandle.argtypes = [w.HANDLE]

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [('dwSize', w.DWORD), ('cntUsage', w.DWORD), ('th32ProcessID', w.DWORD),
                    ('th32DefaultHeapID', ctypes.c_void_p), ('th32ModuleID', w.DWORD),
                    ('cntThreads', w.DWORD), ('th32ParentProcessID', w.DWORD),
                    ('pcPriClassBase', ctypes.c_long), ('dwFlags', w.DWORD),
                    ('szExeFile', ctypes.c_wchar * 260)]

    kernel.Process32FirstW.argtypes = [w.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel.Process32FirstW.restype = w.BOOL
    kernel.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel.Process32NextW.restype = w.BOOL
    snapshot = kernel.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        return lambda: True
    parents = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        if kernel.Process32FirstW(snapshot, ctypes.byref(entry)):
            while True:
                parents[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
                entry = PROCESSENTRY32W()
                entry.dwSize = ctypes.sizeof(entry)
                if not kernel.Process32NextW(snapshot, ctypes.byref(entry)):
                    break
    finally:
        kernel.CloseHandle(snapshot)

    node, seen, chain = os.getpid(), {os.getpid()}, []
    for _ in range(32):
        row = parents.get(node)
        if row is None:
            break
        parent, _child_image = row
        if parent == 0 or parent == node or parent in seen:
            break
        seen.add(parent)
        image = parents.get(parent, (0, ''))[1]
        chain.append((parent, image))
        node = parent
        if image.lower() not in _WIN_SHIM_IMAGES:
            break

    handles, missing = [], False
    for pid, _image in chain:
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if handle:
            handles.append(handle)
        elif ctypes.get_last_error() == 87:
            missing = True
    if missing:
        for handle in handles:
            kernel.CloseHandle(handle)
        return lambda: False
    if not handles:
        return lambda: True
    return lambda: all(kernel.WaitForSingleObject(h, 0) == 0x00000102 for h in handles)


def _parent_alive_fn():
    """Liveness probe for the spawning chain; PID-reuse safe on Windows."""
    return _win_alive_fn() if os.name == 'nt' else _posix_alive_fn()


def _start_parent_watch(on_orphan):
    """Daemon guard firing on_orphan(reason) once the spawning chain is broken.

    An MCP client may die while a sibling keeps our stdin pipe open, so EOF
    alone cannot prove abandonment. Opt out with AWX_PARENT_WATCH=0; poll with
    AWX_PARENT_WATCH_SECONDS (default 30, bounded 1..600).
    """
    if os.environ.get('AWX_PARENT_WATCH', '1').strip().lower() in ('0', 'false', 'off'):
        return None
    stop = threading.Event()
    alive = _parent_alive_fn()
    poll = _bounded_seconds('AWX_PARENT_WATCH_SECONDS', 30.0, 1.0, 600.0)

    def watch():
        if not alive():
            on_orphan('parent_missing_at_start')
            return
        while not stop.wait(poll):
            if not alive():
                on_orphan('parent_exited')
                return

    threading.Thread(target=watch, name='awx-parent-watch', daemon=True).start()
    return stop


def _host_event(errout, err_lock, event, **fields):
    raw = json.dumps({'service': 'awx-stdio-host', 'event': event, **fields},
                     ensure_ascii=True, separators=(',', ':')).encode('utf-8') + b'\n'
    with err_lock:
        _emit(errout, raw)


def _emit(stream, raw):
    try:
        stream.write(raw)
    except TypeError:
        stream.write(raw.decode('utf-8', 'replace'))
    stream.flush()


def _line(stream):
    raw = stream.readline()
    return raw.encode('utf-8') if isinstance(raw, str) else raw


def supervise_stdio(command, *, cwd=None, env=None, fail_soft=30.0, heartbeat=10.0,
                    eof_grace=30.0, orphaned=None, state=None, runtime=''):
    """Run a stdio runtime behind a fail-soft circuit breaker.

    Client and server lines stream through unchanged; the wrapper only reads
    them. A per-execution clock starts on the server's handler_entered
    lifecycle event (single worker executes one tools/call at a time). Work
    still running at fail_soft seconds is cancelled through the server's own
    notifications/cancelled contract and the client receives one terminal
    request_timeout reply instead of a hung pipe. Heartbeat events on stderr
    report liveness without touching protocol stdout. The run also ends
    cleanly when the client is unrecoverably gone: parent death (orphaned
    event), a broken client-facing stdout, or a worker that ignores stdin
    EOF past eof_grace seconds.
    """
    trace_started_at, trace_started_mono, trace_error = _iso_utc(time.time()), time.monotonic(), None
    process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               creationflags=_child_creationflags())
    incoming = getattr(sys.stdin, 'buffer', sys.stdin)
    try:
        incoming_fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        incoming_fd = None
    outgoing = getattr(sys.stdout, 'buffer', sys.stdout)
    errout = getattr(sys.stderr, 'buffer', sys.stderr)
    client_eof, done, link_dead = threading.Event(), threading.Event(), threading.Event()
    lock, out_lock, in_lock, err_lock = threading.RLock(), threading.Lock(), threading.Lock(), threading.Lock()
    inflight, executing = {}, [None]
    _host_event(errout, err_lock, 'supervisor_started', failSoftSeconds=fail_soft, heartbeatSeconds=heartbeat)

    def track_dispatch(raw):
        try:
            request = json.loads(raw.decode('utf-8', 'replace'))
        except (ValueError, UnicodeError):
            return
        if not isinstance(request, dict):
            return
        if request.get('method') == 'notifications/cancelled':
            params = request.get('params')
            if isinstance(params, dict) and 'requestId' in params:
                key = (type(params['requestId']), params['requestId'])
                with lock:
                    inflight.pop(key, None)
            return
        if request.get('method') != 'tools/call' or 'id' not in request:
            return
        key = (type(request['id']), request['id'])
        with lock:
            inflight.setdefault(key, {'id': request['id'], 'dispatched': time.monotonic(), 'started': None, 'finished': False})
            while len(inflight) > 256:
                inflight.pop(next(iter(inflight)))

    def track_reply(raw):
        try:
            reply = json.loads(raw.decode('utf-8', 'replace'))
        except (ValueError, UnicodeError):
            return
        if not isinstance(reply, dict) or 'id' not in reply or ('result' not in reply and 'error' not in reply):
            return
        key = (type(reply['id']), reply['id'])
        with lock:
            inflight.pop(key, None)
            if executing[0] == key:
                executing[0] = None

    def track_event(raw):
        try:
            event = json.loads(raw.decode('utf-8', 'replace'))
        except (ValueError, UnicodeError):
            return
        if not isinstance(event, dict) or event.get('service') != 'awx-stdio':
            return
        with lock:
            if event.get('event') == 'handler_entered' and executing[0] is None:
                for key, entry in inflight.items():
                    if entry['started'] is None:
                        entry['started'] = time.monotonic()
                        executing[0] = key
                        break
            elif event.get('event') == 'request_finished' and event.get('workerStarted'):
                key = executing[0]
                executing[0] = None
                if key is None or key not in inflight:
                    key = next((k for k, e in inflight.items() if e['started'] is not None and not e['finished']), None)
                # Cancelled work emits no reply; keep the entry for the
                # breaker's synthetic terminal response. Replies pop it.
                if key in inflight:
                    inflight[key]['finished'] = True

    def pump_in():
        # Raw os.read: a blocking buffered readline on sys.stdin at interpreter
        # shutdown is a fatal _enter_buffered_busy error; this thread can
        # outlive the child when the client keeps the pipe open.
        pending = b''

        def read_client():
            if incoming_fd is not None:
                return os.read(incoming_fd, 8192)
            return _line(incoming)
        try:
            for chunk in iter(read_client, b''):
                pending += chunk
                *lines, pending = pending.split(b'\n')
                for raw in lines:
                    track_dispatch(raw)
                try:
                    with in_lock:
                        process.stdin.write(chunk)
                        process.stdin.flush()
                except (BrokenPipeError, OSError, ValueError):
                    break
        finally:
            if pending:
                track_dispatch(pending)
            client_eof.set()
            try:
                with in_lock:
                    process.stdin.close()
            except (OSError, ValueError):
                pass

    def pump_out():
        for raw in iter(lambda: _line(process.stdout), b''):
            track_reply(raw)
            try:
                with out_lock:
                    _emit(outgoing, raw)
            except (BrokenPipeError, OSError, ValueError):
                # Our protocol stdout is dead: no reader remains for worker
                # replies, so the run is over even if stdin looks open.
                link_dead.set()
                break

    def pump_err():
        for raw in iter(lambda: _line(process.stderr), b''):
            try:
                with err_lock:
                    _emit(errout, raw)
            except (OSError, ValueError):
                pass
            track_event(raw)

    def beat():
        while not done.wait(heartbeat):
            with lock:
                pending = sum(1 for e in inflight.values() if e['started'] is None)
                busy = executing[0] is not None
            _host_event(errout, err_lock, 'heartbeat', activeRequests=pending + (1 if busy else 0),
                        executing=busy, workerAlive=process.poll() is None)

    def breaker(key, entry):
        _host_event(errout, err_lock, 'fail_soft_timeout', requestIdType=type(entry['id']).__name__,
                    elapsedMs=int((time.monotonic() - entry['started']) * 1000))
        notice = json.dumps({'jsonrpc': '2.0', 'method': 'notifications/cancelled',
                             'params': {'requestId': entry['id']}}, separators=(',', ':')).encode() + b'\n'
        try:
            with in_lock:
                process.stdin.write(notice)
                process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass
        deadline = time.monotonic() + .25
        while time.monotonic() < deadline:
            with lock:
                current = inflight.get(key)
                if current is None or current['finished']:
                    break
            time.sleep(.02)
        with lock:
            current = inflight.pop(key, None)
            if current is None:
                return
            if executing[0] == key:
                executing[0] = None
        if client_eof.is_set():
            return
        reply = json.dumps({'jsonrpc': '2.0', 'id': entry['id'],
                            'error': {'code': -32001, 'message': 'request_timeout'}},
                           separators=(',', ':')).encode() + b'\n'
        try:
            with out_lock:
                _emit(outgoing, reply)
        except (BrokenPipeError, OSError, ValueError):
            pass

    pumps = [threading.Thread(target=target, daemon=True) for target in (pump_in, pump_out, pump_err)]
    for pump in pumps:
        pump.start()
    threading.Thread(target=beat, daemon=True).start()
    orphan_terminated, eof_deadline = False, None
    try:
        while process.poll() is None:
            if orphaned is not None and orphaned.is_set():
                orphan_terminated = True
                trace_error = 'parent_exited'
                _host_event(errout, err_lock, 'orphan_detected', reason='parent_exited')
                break
            if link_dead.is_set():
                orphan_terminated = True
                trace_error = 'stdout_broken'
                _host_event(errout, err_lock, 'orphan_detected', reason='stdout_broken')
                break
            now = time.monotonic()
            if client_eof.is_set():
                # EOF already closed the worker's stdin; bound the wait so a
                # worker that cannot exit still frees this supervisor.
                if eof_deadline is None:
                    eof_deadline = now + eof_grace
                elif now >= eof_deadline:
                    orphan_terminated = True
                    trace_error = 'client_eof_grace_expired'
                    _host_event(errout, err_lock, 'orphan_detected', reason='client_eof_grace_expired')
                    break
            with lock:
                if executing[0] is not None and executing[0] not in inflight:
                    executing[0] = None
                key = executing[0]
                entry = inflight.get(key) if key is not None else None
                stale = [k for k, e in inflight.items() if (e['started'] is None and now - e['dispatched'] > 600)
                         or (e['finished'] and now - e['dispatched'] > 60)]
                for k in stale:
                    inflight.pop(k, None)
            if entry is not None and entry['started'] is not None and now - entry['started'] >= fail_soft:
                breaker(key, entry)
            time.sleep(.05)
    finally:
        done.set()
        for pump in pumps:
            pump.join(timeout=3)
        if process.poll() is None:
            try:
                process.kill()
                process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                pass
        _host_event(errout, err_lock, 'supervisor_exit', activeRequests=len(inflight), workerAlive=process.poll() is None)
        _record_runtime_trace(state if state is not None else cwd, pid=os.getpid(), childPid=process.pid,
                              runtime=runtime, startedAt=trace_started_at, exitCode=process.poll(),
                              errorMessage=trace_error,
                              durationMs=int((time.monotonic() - trace_started_mono) * 1000))
        try:
            with in_lock:
                process.stdin.close()
        except (OSError, ValueError):
            pass
        for stream in (process.stdout, process.stderr):
            try:
                stream.close()
            except (OSError, ValueError):
                pass
    if orphan_terminated:
        return 0
    return process.returncode if process.returncode is not None else 1


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['status','run'])
    parser.add_argument('--root',default=str(Path(__file__).absolute().parents[1]))
    parser.add_argument('--runtime',choices=['control-tower','control-tower-embed','glm','gradle','toolkit'],default='control-tower')
    parser.add_argument('--state-root')
    args, extra=parser.parse_known_args()
    if extra and args.runtime!='gradle':parser.error('extra arguments only allowed for gradle')
    try:
        root=plain_path(Path(args.root)); state=local_state_root(root,args.state_root)
        if args.action=='status':
            print(json.dumps({'ok':True,**host_facts(root),'stateRoot':str(state),'sourceRootHash':hashlib.sha256(str(root).encode()).hexdigest(),'externalHostProof':'not_observed'}));return 0
        env=child_environment(root,state)
        command=runtime_command(root,args.runtime,state)+extra
        state.mkdir(parents=True,exist_ok=True)
        if args.runtime=='control-tower-embed':
            # Opt-in single-process serve: keeps host env/conflict setup but
            # skips the supervisor interpreter; the session's own parent-watch
            # and owned-worker timeouts still bound work.
            os.environ.update(env)
            os.chdir(state)
            scripts_dir=str(root/'scripts')
            if scripts_dir not in sys.path:
                sys.path.insert(0,scripts_dir)
            from awx_mcp_stdio_server import main as server_main
            return server_main()
        orphaned = threading.Event()
        orphan_reason = []
        watch_stop = _start_parent_watch(lambda reason: (orphan_reason.append(reason), orphaned.set()))
        try:
            if args.runtime=='control-tower':
                limits=stdio_supervision()
                if limits['enabled']:
                    return supervise_stdio(command,cwd=state,env=env,
                                           fail_soft=limits['failSoftSeconds'],heartbeat=limits['heartbeatSeconds'],
                                           eof_grace=limits['eofGraceSeconds'],orphaned=orphaned,
                                           state=state,runtime=args.runtime)
            trace_started_at,trace_started_mono,trace_error=_iso_utc(time.time()),time.monotonic(),None
            popen_stdio={}
            if os.name=='nt' and args.runtime in ('control-tower','glm'):
                for stream_name in ('stdin','stdout','stderr'):
                    stream=getattr(sys,stream_name,None)
                    if stream is not None:
                        try:
                            stream.fileno()
                            popen_stdio[stream_name]=stream
                        except (OSError,ValueError,AttributeError):
                            pass
            process=subprocess.Popen(command,cwd=state,env=env,creationflags=_child_creationflags(),**popen_stdio)
            try:
                while process.poll() is None:
                    if orphaned.is_set():
                        trace_error=orphan_reason[0] if orphan_reason else 'parent_exited'
                        print(json.dumps({'service':'awx-stdio-host','event':'orphan_detected',
                                          'reason':trace_error},
                                         separators=(',',':')),file=sys.stderr,flush=True)
                        try:
                            process.kill()
                            process.wait(timeout=3)
                        except (OSError, subprocess.TimeoutExpired):
                            pass
                        return 0
                    time.sleep(.2)
                return process.returncode
            finally:
                _record_runtime_trace(state,pid=os.getpid(),childPid=process.pid,runtime=args.runtime,
                                      startedAt=trace_started_at,exitCode=process.poll(),
                                      errorMessage=trace_error,
                                      durationMs=int((time.monotonic()-trace_started_mono)*1000))
        finally:
            if watch_stop is not None:
                watch_stop.set()
    except (Conflict,OSError) as error:
        print(json.dumps({'ok':False,'reason':str(error) if isinstance(error,Conflict) else 'runtime-os-error'}),file=sys.stderr)
        return 2


if __name__=='__main__':raise SystemExit(main())
