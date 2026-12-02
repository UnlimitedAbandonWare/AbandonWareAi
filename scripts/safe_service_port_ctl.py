#!/usr/bin/env python3
"""Inspect, verify and stop ONLY the demo-1 service on a managed port.

Managed ports: 18180-18182 (main), 18190-18192 (dev), 19950 (candidate).
A listener is "owned" only when the live process itself proves it belongs to
this repo -- a port number or a process name is never proof:
  * java launcher whose CommandLine shows LmsApplication and a path under this
    root (or run\\g2-runtime), or a -jar located under this root; or
  * an @argfile inside this root with the same service evidence; argfiles under
    run\\g2-runtime\\runs\\<id> must also declare --awx.runtime.run-id=<id>,
    bind the inspected port, and match the process creation time; or
  * an awx.chat_ui_owned_runtime.v1 manifest under var/rag-launcher whose
    listener identity (pid+name+creationDate+commandHash+runId) matches the
    live process and declares the inspected port.
Foreign listeners are refused with exit 3 and are never signaled. stop-owned
re-verifies pid+creationDate+commandHash inside the exclusive
var/central-coord/port-authority.lock before every signal; graceful taskkill
first, taskkill /F only after the grace period.
Exit codes: 0 ok | 1 error | 2 usage | 3 refused | 4 timeout/lock-busy
"""
from __future__ import annotations
import argparse, contextlib, hashlib, json, os, re, subprocess, sys, time
from datetime import datetime
from pathlib import Path

SCHEMA = 'awx.safe-port-ctl.v1'
REPO_ROOT = Path(__file__).resolve().parents[1]
ROOT_NORM = str(REPO_ROOT.resolve()).replace('/', '\\').rstrip('\\').lower() + '\\'
RUNTIME_NEEDLE = 'run\\g2-runtime'
RUNS_DIR = REPO_ROOT / 'run' / 'g2-runtime' / 'runs'
MANAGED_PORTS = frozenset({18180, 18181, 18182, 18190, 18191, 18192, 19950})
JAVA_NAMES = frozenset({'java', 'java.exe', 'javaw', 'javaw.exe'})
ARGFILE_RE = re.compile(r'@(?:"([^"]+)"|(\S+))')
JAR_RE = re.compile(r'-jar[\s"\']+(?:"([^"]+)"|\'([^\']+)\'|([^\s"\']+))')
DECLARED_PORT_RE = re.compile(r'--(?:server|management\.server|netty)\.port=["\']?(\d+)')
RUN_ID_RE = re.compile(r'--awx\.runtime\.run-id=([^\s"]+)')
RUN_DIR_RE = re.compile(r'^[a-z]+-(\d{8})-(\d{6})-[0-9a-f]+$')
MANIFEST_SCHEMA = 'awx.chat_ui_owned_runtime.v1'
MAX_ARGFILE_BYTES = 512 * 1024
RUN_DIR_TIME_TOLERANCE_S = 900
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_REFUSED, EXIT_TIMEOUT = 0, 1, 2, 3, 4


class LockBusy(Exception):
    """var/central-coord/port-authority.lock could not be acquired in time."""

def _norm(text): return (text or '').replace('/', '\\').lower()

def _ps_json(code):
    r = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', code],
                       capture_output=True, encoding='utf-8', errors='replace',
                       creationflags=CREATE_NO_WINDOW)
    if r.returncode: return None
    out = (r.stdout or '').strip()
    return json.loads(out) if out else None


def list_listeners(port):
    port = int(port)
    try:
        # Filter after enumeration so a port with no matches yields a successful empty array.
        result = _ps_json("ConvertTo-Json -Compress -InputObject @(Get-NetTCPConnection -ErrorAction Stop "
                          "| Where-Object { $_.State -eq 'Listen' -and $_.LocalPort -eq %d } "
                          "| Select-Object -ExpandProperty OwningProcess -Unique)" % port)
        if result is not None:
            items = result if isinstance(result, list) else [result]
            return sorted({int(pid) for pid in items if pid})
    except (OSError, subprocess.SubprocessError, TypeError, ValueError):
        pass
    return _netstat_listeners(port)


def _netstat_listeners(port):
    pids = set()
    local_suffix = ':' + str(port)
    # Windows netstat treats IPv4 and IPv6 as separate protocol filters.
    for protocol in ('tcp', 'tcpv6'):
        try:
            result = subprocess.run(['netstat', '-ano', '-p', protocol], capture_output=True,
                                    encoding='utf-8', errors='replace', timeout=5,
                                    creationflags=CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError('listener_lookup_unavailable') from exc
        if result.returncode:
            raise RuntimeError('listener_lookup_unavailable')
        for line in (result.stdout or '').splitlines():
            fields = line.split()
            if (len(fields) == 5 and fields[0].upper() == 'TCP'
                    and fields[1].endswith(local_suffix) and fields[3].upper() == 'LISTENING'):
                try:
                    pids.add(int(fields[4]))
                except ValueError:
                    continue
    return sorted(pids)


def get_process(pid):
    p = _ps_json("Get-CimInstance Win32_Process -Filter 'ProcessId=%d' | Select-Object "
                 "ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine,"
                 "@{n='created';e={$_.CreationDate.ToUniversalTime().ToString('o')}} "
                 "| ConvertTo-Json -Compress" % int(pid))
    if not p or not p.get('ProcessId'): return None
    cmd = p.get('CommandLine') or ''
    return {'pid': int(p['ProcessId']), 'ppid': int(p.get('ParentProcessId') or 0),
            'name': p.get('Name') or '', 'exe': p.get('ExecutablePath') or '',
            'commandLine': cmd, 'created': p.get('created') or '',
            'commandHash': hashlib.sha256(cmd.encode('utf-8')).hexdigest() if cmd else ''}


def stop_pid(pid, force):
    cmd = ['taskkill', '/PID', str(int(pid))] + (['/F'] if force else [])
    r = subprocess.run(cmd, capture_output=True, encoding='utf-8', errors='replace',
                       creationflags=CREATE_NO_WINDOW)
    return r.returncode, (r.stdout or '') + (r.stderr or '')


@contextlib.contextmanager
def acquire_lock(wait_seconds):
    import msvcrt
    path = REPO_ROOT / 'var' / 'central-coord' / 'port-authority.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, 'a+b')
    locked = False
    try:
        if f.tell() == 0: f.write(b'0'); f.flush()
        f.seek(0)
        deadline = time.monotonic() + max(0.0, wait_seconds)
        while not locked:
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1); locked = True
            except OSError:
                if time.monotonic() >= deadline: raise LockBusy('port-authority.lock')
                time.sleep(0.25)
        yield str(path)
    finally:
        if locked:
            f.seek(0)
            try: msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError: pass
        f.close()


def _inside_root(path):
    try:
        rp = Path(os.path.normcase(str(Path(path).resolve())))
        root = Path(os.path.normcase(str(REPO_ROOT.resolve())))
        return rp if rp.is_relative_to(root) else None
    except (OSError, ValueError):
        return None


def _load_argfile(path):
    try:
        if not path.is_file() or path.stat().st_size > MAX_ARGFILE_BYTES: return None
        return path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None


def _run_dirs():
    try:
        base = RUNS_DIR.resolve()
        return [d.name for d in base.iterdir() if d.is_dir() and RUN_DIR_RE.match(d.name)]
    except OSError:
        return []


def _argfile_candidates(token):
    t = (token or '').strip().strip('"')
    if not t: return []
    p = Path(t)
    if p.is_absolute():
        rp = _inside_root(p)
        return [rp] if rp else []
    out = []
    for base in (REPO_ROOT, Path(os.getcwd())):
        rp = _inside_root(base / t)
        if rp and rp.is_file() and rp not in out: out.append(rp)
    if out: return out
    # run/g2-runtime spawns dev/candidate with cwd=runs/<id>/work, so a relative
    # @token (e.g. @../java.args) resolves against each run dir's work folder.
    for name in _run_dirs():
        rp = _inside_root((RUNS_DIR / name / 'work' / t).resolve())
        if rp and rp.is_file() and rp not in out: out.append(rp)
    return out


def _run_dir_name(path):
    try:
        rel = Path(path).resolve().relative_to(RUNS_DIR.resolve())
        return rel.parts[0] if len(rel.parts) > 1 else None
    except (OSError, ValueError):
        return None


def _jar_in_root(text):
    for m in JAR_RE.finditer(text or ''):
        raw = (m.group(1) or m.group(2) or m.group(3) or '').strip().strip('"\'')
        if not raw: continue
        cand = Path(raw)
        if not cand.is_absolute(): cand = REPO_ROOT / cand
        if _inside_root(cand): return True
    return False


def _same_instant(a, b, tolerance_s=1.0):
    if not a or not b: return False
    try:
        da = datetime.fromisoformat(str(a).replace('Z', '+00:00'))
        db = datetime.fromisoformat(str(b).replace('Z', '+00:00'))
        return abs((da - db).total_seconds()) <= tolerance_s
    except ValueError:
        return str(a) == str(b)


def _run_dir_time_ok(run_name, created_iso):
    m = RUN_DIR_RE.match(run_name or '')
    if not m or not created_iso: return False
    try:
        dir_local = datetime.strptime(m.group(1) + m.group(2), '%Y%m%d%H%M%S')
        proc_local = datetime.fromisoformat(
            str(created_iso).replace('Z', '+00:00')).astimezone().replace(tzinfo=None)
        return abs((dir_local - proc_local).total_seconds()) <= RUN_DIR_TIME_TOLERANCE_S
    except ValueError:
        return False


def _argfile_owned(cand, text, proc, port):
    n = _norm(text)
    if 'lmsapplication' not in n and not _jar_in_root(text): return False
    if ROOT_NORM not in n and RUNTIME_NEEDLE not in n: return False
    run = _run_dir_name(cand)
    if run:
        m = RUN_ID_RE.search(text)
        declared = {int(x) for x in DECLARED_PORT_RE.findall(text)}
        if (not m or m.group(1) != run or port not in declared
                or not _run_dir_time_ok(run, proc.get('created'))):
            return False
    return True


def _manifest_proves(m, proc, port, root_hash):
    if m.get('schemaVersion') != MANIFEST_SCHEMA or m.get('rootHash') != root_hash: return False
    run_id = m.get('runId') or ''
    if not run_id or m.get('runIdHash') != hashlib.sha256(run_id.encode()).hexdigest(): return False
    lis = m.get('listener') or {}
    if (int(lis.get('processId') or 0) != proc['pid']
            or (lis.get('processName') or '').lower() != (proc.get('name') or '').lower()
            or (lis.get('commandHash') or '') != (proc.get('commandHash') or '')
            or not _same_instant(lis.get('creationDate'), proc.get('created'))
            or run_id not in (proc.get('commandLine') or '')):
        return False
    declared = set()
    for v in (m.get('ports') or {}).values():
        try: declared.add(int(v))
        except (TypeError, ValueError): pass
    return port in declared


def _manifest_owned(proc, port):
    base = REPO_ROOT / 'var' / 'rag-launcher'
    if not base.is_dir(): return None
    root_hash = hashlib.sha256(
        str(REPO_ROOT.resolve()).strip().rstrip('\\/').lower().encode('utf-8')).hexdigest()
    try:
        files = sorted(base.glob('*/spring-owned.json'),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    for f in files:
        try:
            m = json.loads(f.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        if isinstance(m, dict) and _manifest_proves(m, proc, port, root_hash):
            return _short(f)
    return None


def _short(path):
    try:
        return str(Path(path).resolve().relative_to(REPO_ROOT.resolve()))
    except (OSError, ValueError):
        return str(path)


def evaluate_ownership(proc, port):
    ev = []
    name, exe = (proc.get('name') or '').lower(), (proc.get('exe') or '').lower()
    if name not in JAVA_NAMES and not any(exe.endswith('\\' + j) for j in JAVA_NAMES):
        return {'owned': False, 'evidence': ['not-a-java-launcher']}
    cmd, ncmd = proc.get('commandLine') or '', _norm(proc.get('commandLine'))
    if 'lmsapplication' in ncmd or _jar_in_root(cmd):
        if ROOT_NORM in ncmd or RUNTIME_NEEDLE in ncmd:
            return {'owned': True, 'evidence': ['commandline-service-under-root']}
        ev.append('commandline-service-without-root-marker')
    argfiles = []
    for m in ARGFILE_RE.finditer(cmd):
        for cand in _argfile_candidates(m.group(1) or m.group(2)):
            text = _load_argfile(cand)
            if text is None: continue
            argfiles.append(str(cand))
            if _argfile_owned(cand, text, proc, port):
                ev.append('argfile:' + _short(cand))
                return {'owned': True, 'evidence': ev, 'argfiles': argfiles}
    mf = _manifest_owned(proc, port)
    if mf:
        ev.append('manifest:' + mf)
        return {'owned': True, 'evidence': ev, 'argfiles': argfiles}
    return {'owned': False, 'evidence': ev or ['no-service-evidence'], 'argfiles': argfiles}


def inspect_port(port):
    pids, procs = list_listeners(port), []
    for pid in pids:
        p = get_process(pid)
        if p is None:
            procs.append({'pid': pid, 'missing': True, 'owned': False,
                          'evidence': ['process-query-failed']})
            continue
        p.update(evaluate_ownership(p, port))
        procs.append(p)
    owned = bool(procs) and all(x.get('owned') for x in procs)
    verdict = 'free' if not pids else ('owned' if owned else 'foreign')
    return {'schema': SCHEMA, 'port': port, 'listeners': pids, 'processes': procs,
            'owned': owned, 'verdict': verdict}


def _identity(proc):
    return (proc['pid'], proc.get('created') or '', proc.get('commandHash') or '')


def _port_lease_allows(report, owner, allow_leased_port, lease_dir):
    port = report['port']
    try:
        from agent_port_lease import lookup_port_owner

        lease = lookup_port_owner(port, store_dir=lease_dir)
    except Exception:
        lease = None
    lease_owner = lease.get('owner') if lease else None
    matches = bool(owner) and owner == lease_owner
    if lease is not None and not matches:
        report.update(verdict='refused-port-lease', reason='foreign_port_lease_owner',
                      leaseOwner=lease_owner)
        return False
    if port not in MANAGED_PORTS and not (allow_leased_port and matches):
        report.update(verdict='refused-port-lease', reason='active_port_lease_required')
        return False
    return True


def _stop_one(pid, ident, grace, before_signal):
    actions = []
    for force in (False, True):
        cur = get_process(pid)
        if cur is None:
            actions.append({'pid': pid, 'result': 'already-exited'}); return 'stopped', actions
        if _identity(cur) != ident:
            actions.append({'pid': pid, 'result': 'identity-changed-refused'}); return 'refused', actions
        if not before_signal():
            return 'refused', actions
        rc, out = stop_pid(pid, force)
        actions.append({'pid': pid, 'signal': 'taskkill' + (' /F' if force else ''), 'rc': rc})
        o = (out or '').lower()
        if rc != 0 and not force and ('force' in o or 'terminated' in o or 'denied' in o): continue
        deadline = time.monotonic() + grace
        while time.monotonic() < deadline:
            if get_process(pid) is None:
                actions.append({'pid': pid, 'result': 'exited'}); return 'stopped', actions
            time.sleep(0.5)
        if force: return 'timeout', actions
    return 'timeout', actions


def stop_owned(port, dry_run, grace, lock_wait, *, owner=None, allow_leased_port=False,
               lease_dir=None):
    rep = {'schema': SCHEMA, 'command': 'stop-owned', 'port': port, 'dryRun': dry_run, 'actions': []}
    def lease_allows():
        return _port_lease_allows(rep, owner, allow_leased_port, lease_dir)

    if not lease_allows():
        return rep, EXIT_REFUSED
    insp = inspect_port(port)
    rep['inspect'] = insp
    if not insp['listeners'] and port in MANAGED_PORTS:
        rep['verdict'] = 'already-free'; return rep, EXIT_OK
    if not insp['owned']:
        rep['verdict'] = 'refused-foreign'; return rep, EXIT_REFUSED
    snap = {p['pid']: _identity(p) for p in insp['processes']}
    rep['targets'] = sorted(snap)
    if dry_run and port in MANAGED_PORTS:
        rep['verdict'] = 'dry-run-verified-owned'; return rep, EXIT_OK
    try:
        with acquire_lock(lock_wait) as lock_path:
            rep['lock'] = lock_path
            if not lease_allows():
                return rep, EXIT_REFUSED
            live = inspect_port(port)
            if sorted(live['listeners']) != sorted(snap) or any(
                    p['pid'] not in snap or _identity(p) != snap[p['pid']]
                    for p in live['processes']):
                rep.update(verdict='refused-identity-changed', inspect=live)
                return rep, EXIT_REFUSED
            if not live['owned']:
                rep.update(verdict='refused-foreign', inspect=live)
                return rep, EXIT_REFUSED
            if dry_run:
                rep.update(verdict='dry-run-verified-owned', inspect=live)
                return rep, EXIT_OK
            status = 'stopped'
            for pid, ident in snap.items():
                status, acts = _stop_one(pid, ident, grace, lease_allows)
                rep['actions'].extend(acts)
                if status != 'stopped': break
            if rep.get('verdict') == 'refused-port-lease':
                return rep, EXIT_REFUSED
            final = inspect_port(port)
            rep['inspect'] = final
            if status == 'stopped' and not final['listeners']:
                rep['verdict'] = 'stopped'; return rep, EXIT_OK
            rep['verdict'] = 'refused-identity-changed' if status == 'refused' else 'stop-incomplete'
            return rep, EXIT_REFUSED if status == 'refused' else EXIT_TIMEOUT
    except LockBusy:
        rep['verdict'] = 'lock-busy'
        return rep, EXIT_TIMEOUT


def wait_free(port, timeout, poll):
    start = time.monotonic()
    deadline = start + max(0.0, timeout)
    while True:
        pids = list_listeners(port)
        rep = {'schema': SCHEMA, 'command': 'wait-free', 'port': port,
               'waitedSeconds': round(time.monotonic() - start, 3)}
        if not pids:
            rep.update(free=True, verdict='free'); return rep, EXIT_OK
        if time.monotonic() >= deadline:
            rep.update(free=False, verdict='timeout', listeners=pids); return rep, EXIT_TIMEOUT
        time.sleep(min(max(0.05, poll), max(0.05, deadline - time.monotonic())))


def _port_number(value):
    try:
        p = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError('port must be an integer')
    if not 1 <= p <= 65535:
        raise argparse.ArgumentTypeError('port must be between 1 and 65535')
    return p


def build_parser():
    ap = argparse.ArgumentParser(prog='safe_service_port_ctl.py',
                                 description='Inspect/verify/stop only the demo-1 service on a managed port.')
    sub = ap.add_subparsers(dest='command', required=True)

    def base(name, helptext):
        s = sub.add_parser(name, help=helptext)
        s.add_argument('--port', type=_port_number, required=True)
        s.add_argument('--json', action='store_true', help='print a JSON report')
        return s

    inspect = base('inspect', 'report listeners and ownership verdict')
    s = base('stop-owned', 'gracefully stop only the verified owned listener')
    s.add_argument('--dry-run', action='store_true')
    s.add_argument('--grace', type=float, default=15.0,
                   help='seconds to wait after each signal before escalating')
    s.add_argument('--lock-wait', type=float, default=10.0,
                   help='seconds to wait for var/central-coord/port-authority.lock')
    for command in (inspect, s):
        command.add_argument('--owner', help='active port lease owner')
        command.add_argument('--allow-leased-port', action='store_true',
                             help='allow a dynamic port leased by --owner')
        command.add_argument('--lease-dir', type=Path, help='override the port lease store')
    s = base('wait-free', 'wait until no listener remains on the port')
    s.add_argument('--timeout', type=float, default=30.0)
    s.add_argument('--poll', type=float, default=0.5)
    return ap


def _without_command_line(value):
    if isinstance(value, dict):
        return {key: _without_command_line(item) for key, item in value.items()
                if key != 'commandLine'}
    if isinstance(value, list):
        return [_without_command_line(item) for item in value]
    return value


def _emit(report, as_json):
    if as_json:
        print(json.dumps(_without_command_line(report), ensure_ascii=False, indent=2))
        return
    print('%s port=%s verdict=%s exit=%s' % (report.get('command'), report.get('port'),
                                             report.get('verdict'), report.get('exit')))
    for p in (report.get('inspect') or report).get('processes') or []:
        print('  pid=%s owned=%s created=%s evidence=%s' % (
            p.get('pid'), p.get('owned'), p.get('created'), ','.join(p.get('evidence') or [])))
    for a in report.get('actions') or []:
        print('  action %s' % a)


def _inspect_leased_port(args):
    report = {'schema': SCHEMA, 'command': 'inspect', 'port': args.port}
    try:
        with acquire_lock(10.0):
            if not _port_lease_allows(report, args.owner, args.allow_leased_port, args.lease_dir):
                return report, EXIT_REFUSED
            report.update(inspect_port(args.port))
            return report, EXIT_OK if report['owned'] else EXIT_REFUSED
    except LockBusy:
        report['verdict'] = 'lock-busy'
        return report, EXIT_TIMEOUT


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, ValueError):
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.port not in MANAGED_PORTS and not getattr(args, 'allow_leased_port', False):
        parser.error('port %d is not a managed demo-1 service port' % args.port)
    try:
        if args.command == 'inspect' and args.port not in MANAGED_PORTS:
            rep, code = _inspect_leased_port(args)
        elif args.command == 'inspect':
            rep = inspect_port(args.port)
            rep['command'] = 'inspect'
            code = EXIT_REFUSED if rep['verdict'] == 'foreign' else EXIT_OK
        elif args.command == 'stop-owned':
            rep, code = stop_owned(args.port, args.dry_run, args.grace, args.lock_wait,
                                   owner=args.owner, allow_leased_port=args.allow_leased_port,
                                   lease_dir=args.lease_dir)
        else:
            rep, code = wait_free(args.port, args.timeout, args.poll)
    except Exception as e:
        rep = {'schema': SCHEMA, 'command': args.command, 'port': args.port,
               'verdict': 'error', 'error': repr(e)}
        code = EXIT_ERROR
    rep['exit'] = code
    _emit(rep, args.json)
    return code


if __name__ == '__main__':
    sys.exit(main())
