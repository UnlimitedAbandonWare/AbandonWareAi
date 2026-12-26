"""Build a tested chat JAR and refresh the selected managed runtime."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET

if __package__:
    from .demo1_vibe_skill_router import local_environment_intake
else:
    from demo1_vibe_skill_router import local_environment_intake

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / 'var/chat-vibe-refresh'

# Owned Windows process helpers (scripts/owned_windows_process.py): hidden
# subprocess flags and non-blocking signal windows. Fail-soft — refresh keeps
# working when the module is unavailable.
try:
    import owned_windows_process as _owp
except Exception:
    try:
        from scripts import owned_windows_process as _owp
    except Exception:
        _owp = None

TESTS = (
    'com.example.lms.service.ChatWorkflowFinalVerificationReleaseGateTest',
    'com.example.lms.service.FinalVerifierRuntimeContractTest',
)
ID = re.compile(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}')
BUILD_ID = re.compile(r'restart-verify-vibe-chat-[0-9a-f]{12}')


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temp.open('w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def release_gap(candidate_sha, public_sha):
    """Name the gap between the verified candidate hash and the release the
    public surface is observed serving.

    Returns 'MATCH' when the public side carries the candidate hash,
    'PUBLIC_BEHIND' when both sides are observed but differ, and
    'NOT_OBSERVED' when either side is missing or holds no usable hash.
    The public side may be a full hash or a 'boot-<sha-prefix>' release name
    (release names embed the jar sha256 prefix, so a prefix match means the
    candidate is the served release)."""
    candidate = str(candidate_sha or '').strip().lower()
    public = str(public_sha or '').strip().lower()
    if public.startswith('boot-'):
        public = public[5:]
    if not re.fullmatch(r'[0-9a-f]+', candidate) \
            or not re.fullmatch(r'[0-9a-f]+', public):
        return 'NOT_OBSERVED'
    return 'MATCH' if candidate.startswith(public) else 'PUBLIC_BEHIND'


_PROMPT_RELEVANCE_RE = re.compile(
    r"(?i)(?:/chat|\bchat\b|채팅|\bsource\b|소스|\bpatch\b|패치|\bimplement\b|구현|"
    r"\bdeploy\b|배포|\bbuild\b|빌드|\brefresh\b|main[\\/]java|main[\\/]resources)"
)


def _cwd_in_root(cwd, root):
    if not isinstance(cwd, str) or not cwd.strip():
        return False
    try:
        Path(cwd).resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def event_ids(event):
    session, turn = event.get('session_id'), event.get('turn_id')
    cwd = event.get('cwd')
    if not all(isinstance(value, str) and ID.fullmatch(value) for value in (session, turn)):
        return None
    if not _cwd_in_root(cwd, ROOT):
        return None
    return session, turn


def begin(event):
    ids = event_ids(event)
    if ids and not local_environment_intake(str(event.get('prompt') or '')):
        session, turn = ids
        marker = STATE / session / 'turn.json'
        first_turn = not marker.is_file()
        relevant = bool(_PROMPT_RELEVANCE_RE.search(str(event.get('prompt') or '')))
        save(marker, {'turn': turn})
        if not (first_turn or relevant):
            return {}
        scheduled = (STATE / 'automatic' / 'state.json').is_file()
        guidance = ('This workspace refreshes chat automatically after a completed Codex source edit. '
                    'The Windows scheduled worker records the rollout result.' if scheduled else
                    'When you finish source edits that affect /chat, use '
                    'python -B scripts/vibe_chat_refresh.py build --on-stop '
                    'for final verification and automatic loopback refresh. '
                    'Use --main to prepare a public release candidate for approval. '
                    'For read-only and unrelated turns, no refresh is needed.')
        return {'hookSpecificOutput': {
            'hookEventName': 'UserPromptSubmit',
            'additionalContext': guidance,
        }}
    return {}


def current_turn():
    matches = []
    for key in ('CODEX_SESSION_ID', 'CODEX_THREAD_ID'):
        session = os.environ.get(key, '')
        if not ID.fullmatch(session):
            continue
        marker = STATE / session / 'turn.json'
        if marker.is_file():
            turn = read(marker).get('turn', '')
            if isinstance(turn, str) and ID.fullmatch(turn):
                matches.append((session, turn))
    if len(set(matches)) != 1:
        raise RuntimeError('codex-turn-unavailable')
    return matches[0]


def _detached_hidden_kwargs():
    # CREATE_NO_WINDOW keeps the detached child console-free; the owned helper
    # adds the hidden STARTUPINFO when present.
    if _owp is not None:
        try:
            return _owp.headless_popen_kwargs(True)
        except Exception:
            pass
    if os.name == 'nt':
        return {'creationflags':
                getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
                | subprocess.DETACHED_PROCESS
                | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {'start_new_session': True}


def _append_trace(record):
    # One NDJSON row under var/chat-vibe-refresh/logs/launch.ndjson; never raises.
    row = {'schemaVersion': 'awx.chat-refresh-trace.v1',
           'at': datetime.now(timezone.utc).isoformat(),
           'traceId': None, 'buildId': None, 'target': None,
           'exitCode': None, 'errorMessage': None, 'durationMs': None}
    row.update(record)
    try:
        logs = STATE / 'logs'
        logs.mkdir(parents=True, exist_ok=True)
        with (logs / 'launch.ndjson').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(row, ensure_ascii=True) + '\n')
    except OSError:
        pass


def alert_terminal_failure(reason, target=None, build_id=None):
    """Non-blocking alert signal on terminal refresh failure; never raises.

    Skipped under AWX_SUPPRESS_UI_ALERTS=1 (truthy), off Windows, or when the
    owned signal-window helper is unavailable. The NDJSON launch trace rows
    above are the always-on record; this window is notification-only."""
    if os.environ.get('AWX_SUPPRESS_UI_ALERTS', '').strip().lower() \
            in ('1', 'true', 'yes', 'on'):
        return
    if _owp is None:
        return
    try:
        _owp.spawn_signal_window(
            'error', 'chat-refresh-failed',
            ' | '.join(str(part)[:400] for part in (reason, build_id, target) if part),
            log_path=str(STATE / 'logs'), suppress=None)
    except Exception:
        pass


def launch_detached(script, *arguments, trace=None):
    """Spawn a detached refresh/wake child: no console window, per-run logs.

    stdout/stderr land in var/chat-vibe-refresh/logs/<traceId>.{stdout,stderr}.log
    (UTF-8 via PYTHONIOENCODING) instead of being dropped, and one NDJSON row is
    appended to logs/launch.ndjson. OSError still propagates to the caller so
    the caller's own failure contract (wake/refresh markers) is unchanged."""
    trace_id = uuid.uuid4().hex
    logs = STATE / 'logs'
    stdout_log = logs / (trace_id + '.stdout.log')
    stderr_log = logs / (trace_id + '.stderr.log')
    record = {'traceId': trace_id, 'phase': 'launch', 'script': script,
              'arguments': [str(arg) for arg in arguments],
              'stdoutLog': str(stdout_log), 'stderrLog': str(stderr_log),
              'spawned': False, 'pid': None}
    record.update(trace or {})
    env = dict(os.environ, PYTHONIOENCODING='utf-8', AWX_REFRESH_TRACE_ID=trace_id)
    command = [sys.executable, '-B', str(ROOT / 'scripts' / script), *arguments]
    started = time.monotonic()
    out_handle = err_handle = None
    try:
        logs.mkdir(parents=True, exist_ok=True)
        out_handle = stdout_log.open('ab')
        err_handle = stderr_log.open('ab')
    except OSError:
        out_handle = err_handle = subprocess.DEVNULL
    try:
        process = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL,
                                 stdout=out_handle, stderr=err_handle, env=env,
                                 **_detached_hidden_kwargs())
    except OSError as error:
        record['errorMessage'] = '{}: {}'.format(type(error).__name__, str(error)[:300])
        record['durationMs'] = int((time.monotonic() - started) * 1000)
        _append_trace(record)
        raise
    finally:
        for handle in (out_handle, err_handle):
            if handle not in (None, subprocess.DEVNULL):
                try:
                    handle.close()
                except (OSError, AttributeError):
                    pass
    record.update(spawned=True,
                  pid=process.pid if isinstance(getattr(process, 'pid', None), int) else None,
                  durationMs=int((time.monotonic() - started) * 1000))
    _append_trace(record)
    return process


def _trace_apply(result_path, started, receipt, target, exit_code, error):
    _append_trace({'traceId': os.environ.get('AWX_REFRESH_TRACE_ID') or uuid.uuid4().hex,
                   'phase': 'apply', 'buildId': (receipt or {}).get('buildId'),
                   'target': target, 'exitCode': exit_code, 'errorMessage': error,
                   'durationMs': int((time.monotonic() - started) * 1000),
                   'result': result_path.name})


def wake_automatic(directory, session, turn):
    if not (STATE / 'automatic/state.json').is_file():
        return
    marker = directory / (turn + '.wake.json')
    try:
        with marker.open('x', encoding='utf-8') as stream:
            json.dump({'status': 'WAITING_FOR_TURN'}, stream)
    except FileExistsError:
        return
    try:
        state = read(STATE / 'automatic/state.json')
        target = state.get('target') if isinstance(state, dict) else None
    except (OSError, ValueError, TypeError):
        target = None
    try:
        launch_detached('vibe_chat_autorefresh.py', 'wake', session, turn,
                        trace={'target': target, 'turn': turn})
    except OSError:
        save(marker, {'status': 'WAKE_FAILED', 'reason': 'wake-launch-failed'})
        raise


def stop(event):
    ids = event_ids(event)
    if not ids or event.get('stop_hook_active') is not False:
        return
    session, turn = ids
    directory = STATE / session
    marker = directory / 'turn.json'
    if not marker.is_file() or read(marker).get('turn') != turn:
        return
    claimed = directory / (turn + '.claimed.json')
    if claimed.exists():
        return
    request = directory / (turn + '.request.json')
    build_id, target = None, None
    if request.is_file():
        build_request = read(request)
        build_id = build_request['buildId']
        if not BUILD_ID.fullmatch(build_id):
            raise RuntimeError('invalid-queued-build-id')
        pending = directory / (turn + '.' + build_id + '.pending.json')
        if not pending.is_file() or read(pending)['target'] != build_request['target']:
            return
        target = build_request['target']
    else:
        # Already queued receipts from the old workflow were loopback only.
        legacy = ((path, read(path)) for path in directory.glob(turn + '.*.pending.json'))
        pending, receipt = max(((path, receipt) for path, receipt in legacy
                                if 'target' not in receipt),
                               key=lambda item: item[1]['startedAt'], default=(None, None))
        if receipt:
            build_id, target = receipt.get('buildId'), receipt.get('target')
    if pending is None:
        wake_automatic(directory, session, turn)
        return
    try:
        pending.rename(claimed)
    except (FileNotFoundError, FileExistsError):
        return
    try:
        launch_detached('vibe_chat_refresh.py', 'apply', str(claimed),
                        trace={'buildId': build_id, 'target': target, 'turn': turn})
    except OSError:
        save(claimed.with_suffix('.result.json'), {'status': 'FAIL', 'reason': 'refresh-launch-failed'})
        alert_terminal_failure('refresh-launch-failed', target=target, build_id=build_id)
        raise


def build(selectors, queue, target='dev', before_apply=None):
    ids = current_turn() if queue else None
    if target == 'main':
        selectors = tuple(dict.fromkeys((*TESTS, *selectors)))
    build_id = 'restart-verify-vibe-chat-' + uuid.uuid4().hex[:12]
    build_request = {'buildId': build_id, 'target': target}
    if ids:
        session, turn = ids
        turn_dir = STATE / session
        request = turn_dir / (turn + '.request.json')
        save(request, build_request)
    if not selectors or not all(re.fullmatch(r'[a-zA-Z0-9_.$]+', selector) for selector in selectors):
        raise RuntimeError('invalid-test-selector')
    directory = STATE / build_id
    directory.mkdir(parents=True, exist_ok=False)
    log_path = directory / 'gradle.log'
    started = datetime.now(timezone.utc)
    command = ['cmd.exe', '/d', '/c', 'gradlew.bat', '--offline', '--no-daemon', '--max-workers=2',
               '-Pawx.splitBuildOutputs=true', '-Pawx.buildHostId=' + build_id,
               '--project-cache-dir', str(directory / 'gradle-project-cache')]
    # Mirror awxProjectBuildDir in build.gradle.kts for the root project.
    base = os.environ.get('AWX_BUILD_ROOT_DIR', '').strip()
    output = ROOT / 'build' / build_id
    if base:
        build_root = (ROOT / base).resolve()
        if re.search(r'[&|<>^%!"\r\n]', str(build_root)):
            raise RuntimeError('invalid-build-root')
        command.append('-Pawx.buildRootDir=' + str(build_root))
        output = build_root / build_id / 'root'
    else:
        # Pin the default layout even if gradle.properties defines a different root.
        command.append('-Pawx.buildRootDir=')
    command.append(':test')
    for selector in selectors:
        command.extend(('--tests', selector))
    command.append(':bootJar')
    with log_path.open('wb') as log:
        result = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        save(directory / 'build.json', {'status': 'FAIL', 'reason': 'focused-build-failed'})
        raise RuntimeError(f'focused-build-failed ({log_path})')

    suites = [ET.parse(path).getroot() for path in (output / 'test-results/test').glob('TEST-*.xml')]
    executed = sum(int(suite.get('tests', 0)) - int(suite.get('skipped', 0)) for suite in suites)
    if not executed or any(int(s.get('failures', 0)) or int(s.get('errors', 0)) for s in suites):
        raise RuntimeError('focused-tests-unverified')
    if target == 'main':
        verified_suites = {suite.get('name') for suite in suites
                           if int(suite.get('tests', 0)) > int(suite.get('skipped', 0))}
        if not set(TESTS).issubset(verified_suites):
            raise RuntimeError('required-chat-tests-unverified')
    jars = sorted(path for path in (output / 'libs').glob('*.jar') if not path.name.endswith('-plain.jar'))
    if len(jars) != 1:
        raise RuntimeError('boot-jar-ambiguous')
    with jars[0].open('rb') as source:
        sha256 = hashlib.file_digest(source, 'sha256').hexdigest()
    receipt = {**build_request, 'jar': str(jars[0]), 'sha256': sha256, 'tests': executed,
               'startedAt': started.isoformat(), 'verifiedAt': datetime.now(timezone.utc).isoformat()}
    verified = directory / 'build.json'
    save(verified, receipt)
    if ids:
        if read(turn_dir / 'turn.json').get('turn') != turn or read(request) != build_request:
            raise RuntimeError('codex-turn-changed-during-build')
        save(turn_dir / (turn + '.' + build_id + '.pending.json'), receipt)
        return {'status': 'QUEUED_FOR_STOP', 'target': target, 'tests': executed, 'buildReceipt': str(verified)}
    if before_apply is not None:
        before_apply(verified)
    return apply(verified)


def validate_main_receipt(verified, receipt):
    build_id = receipt['buildId']
    if not BUILD_ID.fullmatch(build_id):
        raise RuntimeError('invalid-queued-build-id')
    canonical = STATE / build_id / 'build.json'
    if verified.name.endswith('.claimed.json'):
        turn = verified.name.removesuffix('.claimed.json')
        request = verified.with_name(turn + '.request.json')
        if read(request) != {'buildId': build_id, 'target': 'main'}:
            raise RuntimeError('queued-main-build-superseded')
        if read(canonical) != receipt:
            raise RuntimeError('main-build-receipt-mismatch')
    elif verified != canonical:
        raise RuntimeError('invalid-main-build-receipt-path')


def apply(verified):
    result_path = verified.with_suffix('.result.json')
    started = time.monotonic()
    receipt = None
    target = None
    try:
        receipt = read(verified)
        checked = datetime.fromisoformat(receipt['verifiedAt'])
        age = datetime.now(timezone.utc) - checked
        if not timedelta(0) <= age <= timedelta(hours=2):
            raise RuntimeError('build-receipt-expired')
        target = receipt.get('target', 'dev')
        if target not in ('dev', 'main'):
            raise RuntimeError('invalid-refresh-target')
        if type(receipt['tests']) is not int or receipt['tests'] <= 0:
            raise RuntimeError('focused-tests-unverified')
        if target == 'main':
            validate_main_receipt(verified, receipt)
            argv = [sys.executable, '-B', str(ROOT / 'scripts/chat_patch_verify_cycle.py'),
                    '--target', 'main', '--prepare-only', '--skip-build-if-unchanged',
                    '--project-cache-dir', str(STATE / receipt['buildId'] / ('prepare-cache-' + uuid.uuid4().hex))]
        else:
            argv = [sys.executable, '-B', str(ROOT / 'run/g2-runtime/manage.py'), 'refresh-dev',
                    '--boot-jar', receipt['jar'], '--sha256', receipt['sha256'],
                    '--verified-at', receipt['startedAt']]
        result = subprocess.run(argv, cwd=ROOT, capture_output=True,
                                encoding='utf-8', creationflags=subprocess.CREATE_NO_WINDOW)
        outcome = json.loads(result.stdout)
        if (target == 'main' and result.returncode == 0
                and (outcome.get('mode') != 'prepare-only' or outcome.get('rollout') is not None
                     or not outcome.get('preparedCandidate'))):
            raise RuntimeError('prepared-candidate-proof-missing')
    except (OSError, KeyError, ValueError, TypeError, RuntimeError) as error:
        reason = str(error) if isinstance(error, RuntimeError) else type(error).__name__
        save(result_path, {'status': 'FAIL', 'reason': reason})
        _trace_apply(result_path, started, receipt, target, None, reason)
        alert_terminal_failure(reason, target=target, build_id=(receipt or {}).get('buildId'))
        raise RuntimeError(reason) from error
    report = {'status': 'FAIL' if result.returncode else 'PASS', 'target': target, 'runtime': outcome}
    if target == 'main':
        report.update(mode='prepare-only', requestedBuildSha256=receipt['sha256'],
                      requestedFocusedTests=receipt['tests'])
    else:
        report.update(sha256=receipt['sha256'], tests=receipt['tests'])
    save(result_path, report)
    if result.returncode:
        reason = outcome.get('reason') or outcome.get('classification') or 'managed-refresh-failed'
        _trace_apply(result_path, started, receipt, target, result.returncode, reason)
        alert_terminal_failure(reason, target=target, build_id=receipt['buildId'])
        raise RuntimeError(reason)
    _trace_apply(result_path, started, receipt, target, 0, None)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest='action', required=True)
    check = actions.add_parser('build')
    check.add_argument('--test', action='append', dest='selectors')
    check.add_argument('--on-stop', action='store_true')
    check.add_argument('--main', action='store_true', help='prepare a public /chat candidate for approval')
    for action in ('begin', 'stop'):
        actions.add_parser(action)
    actions.add_parser('apply').add_argument('receipt', type=Path)
    args = cli.parse_args()
    if args.action in ('begin', 'stop'):
        raw = sys.stdin.buffer.read(1024 * 1024 + 1)
        output = {}
        if len(raw) <= 1024 * 1024 and raw.strip():
            event = json.loads(raw)
            if isinstance(event, dict):
                if args.action == 'begin':
                    output = begin(event)
                else:
                    stop(event)
        print(json.dumps(output))
    elif args.action == 'build':
        print(json.dumps(build(args.selectors or TESTS, args.on_stop, target='main' if args.main else 'dev')))
    else:
        verified = args.receipt.resolve(strict=True)
        if verified.parent.parent != STATE.resolve() or not verified.name.endswith('.claimed.json'):
            raise RuntimeError('invalid-build-receipt-path')
        print(json.dumps(apply(verified)))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        reason = str(error) if isinstance(error, RuntimeError) else type(error).__name__
        if len(sys.argv) > 1 and sys.argv[1] in ('begin', 'stop'):
            print(json.dumps({'systemMessage': f'Chat refresh hook failed ({reason}).'}))
        else:
            print(json.dumps({'status': 'FAIL', 'reason': reason}), file=sys.stderr)
            sys.exit(2)
