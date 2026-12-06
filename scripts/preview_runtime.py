"""Refresh the private localhost PREVIEW from a verified, exact DEV archive."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / 'var/private-preview'
KST = timezone(timedelta(hours=9), 'KST')
PORT = 25080
CANDIDATE_PORT = 25082
MANAGER_PATH = ROOT / 'run/g2-runtime/manage.py'
JAVA = Path('C:/jdk/jdk-17.0.13/bin/java.exe')
SHA = re.compile(r'[0-9a-f]{64}')
TERMINAL_PROVIDER_REASON = re.compile(r'(?:CHAT|PROVIDER)_HTTP_(?:401|403|429)')
LOGIN_SECRET = 'AWX_PREVIEW_ADMIN_PASSWORD'
PREVIEW_PROVIDER_BINDINGS = (
    'CHATGPT_OAUTH_CREDENTIALS_FILE', 'CHATGPT_OAUTH_MODELS_FILE', 'CHATGPT_OAUTH_ACCOUNT_REF',
    'CHATGPT_OAUTH_OWNER_HASH', 'GPT_SEARCH_BRAVE_API_KEY',
)


class PreviewError(RuntimeError):
    """Only safe, fixed reason codes are reported to the status page."""


def digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def now_text():
    return datetime.now(KST).isoformat()


def schedule_window(now, hours):
    if (not isinstance(hours, list) or not hours or any(type(hour) is not int or not 0 <= hour < 24 for hour in hours)
            or len(set(hours)) != len(hours)):
        raise ValueError('invalid-preview-schedule')
    midnight = now.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    slots = [midnight + timedelta(days=day, hours=hour) for day in (-1, 0, 1) for hour in sorted(hours)]
    return max(slot for slot in slots if slot <= now), min(slot for slot in slots if slot > now)


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig')) if path.is_file() else {}


def write(path, value):
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def dev_pass(receipt, sha):
    steps = {step.get('name'): step.get('status') for step in receipt.get('steps', [])}
    return (receipt.get('target') == 'dev' and receipt.get('mode') == 'full' and receipt.get('verdict') == 'PASS'
            and (receipt.get('build') or {}).get('sha256') == sha
            and all(steps.get(name) == 'PASS' for name in ('build', 'candidate', 'browser')))


def runtime_manager():
    spec = importlib.util.spec_from_file_location('preview_runtime_manager', MANAGER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def dev_release(manager):
    runtime, release, _ = manager.verified_dev_selection()
    if not runtime.get('ready') or not manager.same(manager.process(runtime['pid']), runtime):
        raise PreviewError('DEV_RUNTIME_NOT_VERIFIED')
    manifest = manager.verify_release(release)
    jar = release / 'app.jar'
    sha = manifest['jarSha256']
    receipts = (ROOT / 'var/chat-vibe-refresh/cycles').glob('*/receipt.json')
    for path in sorted(receipts, key=lambda entry: entry.stat().st_mtime, reverse=True)[:50]:
        try:
            receipt = read(path)
        except (OSError, ValueError):
            continue
        if dev_pass(receipt, sha):
            return jar, sha, safe_identifier(receipt.get('cycleId'))
    raise PreviewError('DEV_EXACT_TEST_RECEIPT_UNAVAILABLE')


def safe_identifier(value):
    return value if isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,127}', value) else 'unknown'


def stage(jar, sha, manager):
    if not SHA.fullmatch(sha) or digest(jar) != sha:
        raise PreviewError('ARCHIVE_DIGEST_MISMATCH')
    release = STATE / 'releases' / sha
    release.mkdir(parents=True, exist_ok=True)
    if release.resolve() != release:
        raise PreviewError('RELEASE_PATH_MISMATCH')
    target = release / 'app.jar'
    if not target.exists():
        temporary = release / ('stage-' + uuid.uuid4().hex + '.jar')
        try:
            shutil.copyfile(jar, temporary)
            if digest(temporary) != sha:
                raise PreviewError('SOURCE_CHANGED_DURING_COPY')
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    if digest(target) != sha:
        raise PreviewError('STAGED_DIGEST_MISMATCH')
    with ZipFile(target) as archive:
        required = {'BOOT-INF/classes/com/example/lms/config/PreviewOwnerFilter.class',
                    'BOOT-INF/classes/templates/preview-status.html'}
        if not required.issubset(archive.namelist()):
            raise PreviewError('PREVIEW_OWNER_GATE_MISSING')
        metadata = archive.read('BOOT-INF/classes/git.properties').decode('utf-8')
        commit = re.search(r'^git\.commit\.id(?:\.full)?=([a-f0-9]{40})$', metadata, re.MULTILINE)
    return {'sha256': sha, 'buildId': manager.archived_build_id(target),
            'commit': commit.group(1) if commit else 'unknown'}


def stored_archive(selection):
    sha = selection.get('sha256', '')
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise PreviewError('SELECTION_ARCHIVE_INVALID')
    archive = STATE / 'releases' / sha / 'app.jar'
    if archive.resolve() != archive or not archive.is_file() or digest(archive) != sha:
        raise PreviewError('SELECTION_ARCHIVE_INVALID')
    return archive


def runtime_environment():
    system = ('SYSTEMROOT', 'WINDIR', 'PATH', 'PATHEXT', 'COMSPEC', 'TEMP', 'TMP', 'USERPROFILE',
              'APPDATA', 'LOCALAPPDATA', 'PROGRAMDATA', 'JAVA_HOME')
    env = {key: os.environ[key] for key in system if key in os.environ}
    if not os.environ.get(LOGIN_SECRET):
        raise PreviewError('OWNER_BOOTSTRAP_UNAVAILABLE')
    env['LMS_ADMIN_BOOTSTRAP_PASSWORD'] = os.environ[LOGIN_SECRET]
    env['CHATGPT_OAUTH_REFRESH_ROOT'] = str(ROOT)
    env['APP_CONFIG_IMPORT'] = 'optional:classpath:application-llm.yaml'
    for key in PREVIEW_PROVIDER_BINDINGS:
        if value := os.environ.get('AWX_PREVIEW_' + key):
            env[key] = value
    return env


def spring_arguments(port, directory, env):
    arguments = {
        'awx.runtime.role': 'preview', 'awx.preview.origin': f'http://localhost:{port}',
        'awx.preview.state-dir': directory, 'server.address': '127.0.0.1', 'server.port': port,
        'management.server.address': '127.0.0.1', 'management.server.port': port + 1, 'netty.port': 0,
        'server.forward-headers-strategy': 'none', 'server.ssl.enabled': 'false', 'security.force-https': 'false',
        'server.servlet.session.cookie.name': 'AWXPREVIEWSESSION', 'demo.auth.proto-open': 'false',
        'spring.datasource.url': 'jdbc:h2:file:./db/preview;MODE=MariaDB;DATABASE_TO_UPPER=false',
        'spring.datasource.driver-class-name': 'org.h2.Driver', 'spring.datasource.username': 'sa',
        'spring.datasource.password': '', 'spring.jpa.hibernate.ddl-auto': 'update', 'spring.sql.init.mode': 'never',
        'spring.flyway.enabled': 'false', 'spring.liquibase.enabled': 'false', 'spring.session.store-type': 'none',
        'vector.store': 'memory', 'embedding.provider': 'none', 'pinecone.api.key': '',
        'upstash.vector.enabled': 'false', 'vector.upstash.enabled': 'false', 'vector.upstash.write-enabled': 'false',
        'vectorstore.flush.scheduler.enabled': 'false', 'retrieval.kg.neo4j.enabled': 'false',
        'graphdb.manual-learning.enabled': 'false', 'management.health.neo4j.enabled': 'false',
        'autolearn.enabled': 'false', 'uaw.autolearn.enabled': 'false', 'train_idle.enabled': 'false',
        'awx.learning-ops.collector.enabled': 'false', 'awx.g2.pc-owner.enabled': 'false',
        'dev.reload.watch.enabled': 'false', 'local-llm.enabled': 'false', 'local-llm.autostart': 'false',
        'awx.runtime.no-gpu': 'true', 'lms.debug.prompts.dump': 'false', 'lms.debug.responses.dump': 'false',
        'chatgpt.oauth.own-account-only': 'true',
        'chatgpt.oauth.enabled': str(all(env.get(name) for name in ('CHATGPT_OAUTH_CREDENTIALS_FILE',
            'CHATGPT_OAUTH_MODELS_FILE', 'CHATGPT_OAUTH_ACCOUNT_REF', 'CHATGPT_OAUTH_OWNER_HASH'))).lower(),
        'gpt-search.brave.enabled': str(bool(env.get('GPT_SEARCH_BRAVE_API_KEY'))).lower(),
    }
    return [f'--{key}={value}' for key, value in arguments.items()]


def get(url, timeout=4):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=timeout) as response:
        return response.headers, response.read(96 * 1024)


def ready(port, build_id):
    _, health = get(f'http://127.0.0.1:{port + 1}/actuator/health')
    headers, _ = get(f'http://localhost:{port}/login')
    return json.loads(health).get('status') == 'UP' and headers.get('X-AWX-Preview-Build') == build_id


def launch(selection, port, directory, manager):
    jar = stored_archive(selection)
    if any(manager.listeners(value) for value in (port, port + 1)):
        raise PreviewError('PREVIEW_PORT_ALREADY_OWNED')
    directory.mkdir(parents=True, exist_ok=True)
    work = directory / 'work'
    (work / 'db').mkdir(parents=True, exist_ok=True)
    log_directory = directory / 'logs'
    log_directory.mkdir(exist_ok=True)
    log_id = uuid.uuid4().hex
    env = runtime_environment()
    command = [str(JAVA), '-Xmx2g', '-jar', str(jar), *spring_arguments(port, directory, env)]
    startup = subprocess.STARTUPINFO()
    startup.dwFlags = subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    with (log_directory / (log_id + '.log')).open('xb') as log:
        child = subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=log, startupinfo=startup, creationflags=subprocess.CREATE_NEW_CONSOLE)
    try:
        identity = manager.process(child.pid)
        if not identity or str(jar) not in identity.get('CommandLine', ''):
            raise PreviewError('PREVIEW_PROCESS_IDENTITY_UNKNOWN')
        record = dict(manager.identity(identity), port=port, sha256=selection['sha256'])
        write(directory / 'process.json', record)
        write(log_directory / (log_id + '.json'), {'buildId': selection['buildId'], 'commit': selection.get('commit'),
                                                   'sha256': selection['sha256'], 'startedAt': now_text()})
        deadline = time.monotonic() + 110
        while time.monotonic() < deadline and child.poll() is None:
            try:
                if ready(port, selection['buildId']) and all(manager.listeners(value) == [child.pid]
                                                             for value in (port, port + 1)):
                    return record
            except urllib.error.HTTPError as error:
                if error.code in (401, 403, 429):
                    raise PreviewError(f'PREVIEW_HTTP_{error.code}') from None
            except (OSError, ValueError):
                pass
            time.sleep(2)
        raise PreviewError('PREVIEW_READINESS_FAILED')
    except BaseException:
        child.terminate()
        child.wait(timeout=15)
        raise


def stop(directory, port, manager):
    record = read(directory / 'process.json')
    pid = record.get('pid')
    owns = bool(pid and record.get('port') == port and manager.same(manager.process(pid), record))
    if any(owner != pid or not owns for value in (port, port + 1) for owner in manager.listeners(value)):
        raise PreviewError('PREVIEW_FOREIGN_LISTENER')
    if owns:
        manager.private_console(record, signal=True)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if not manager.same(manager.process(pid), record) and not any(manager.listeners(p) for p in (port, port + 1)):
                return
            time.sleep(0.5)
        raise PreviewError('PREVIEW_PORT_NOT_DRAINED')


def chrome_verify(selection, port, directory, ui_only=False):
    env = runtime_environment()
    if not ui_only and not all(env.get(name) for name in ('CHATGPT_OAUTH_CREDENTIALS_FILE', 'CHATGPT_OAUTH_MODELS_FILE',
                                                         'CHATGPT_OAUTH_ACCOUNT_REF', 'CHATGPT_OAUTH_OWNER_HASH',
                                                         'GPT_SEARCH_BRAVE_API_KEY')):
        raise PreviewError('PREVIEW_LIVE_PROVIDER_BINDING_UNAVAILABLE')
    report = directory / 'browser.json'
    report.unlink(missing_ok=True)
    command = ['node', str(ROOT / 'scripts/preview_browser_verify.mjs'), str(port),
               selection['buildId'], str(report), str(stored_archive(selection))]
    if ui_only:
        command.append('--ui-only')
    result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True,
                            timeout=100, creationflags=subprocess.CREATE_NO_WINDOW)
    witness = read(report)
    if (result.returncode or witness.get('buildId') != selection['buildId']
            or witness.get('status') != ('UI_ONLY_PASS' if ui_only else 'PASS')):
        if TERMINAL_PROVIDER_REASON.fullmatch(witness.get('reason', '')):
            raise PreviewError(witness['reason'])
        raise PreviewError('PREVIEW_CHROME_GATE_FAILED')
    return witness


def require_provider_available():
    if (STATE / 'provider-hold.json').is_file():
        raise PreviewError('PREVIEW_PROVIDER_AUTH_HOLD')


def verify_candidate(selection, manager, ui_only=False):
    if not ui_only:
        require_provider_available()
    candidate = STATE / 'candidates' / (selection['sha256'] + '-' + uuid.uuid4().hex[:10])
    try:
        launch(selection, CANDIDATE_PORT, candidate, manager)
        return chrome_verify(selection, CANDIDATE_PORT, candidate, ui_only=ui_only)
    except PreviewError as error:
        reason = str(error)
        if not ui_only and TERMINAL_PROVIDER_REASON.fullmatch(reason):
            write(STATE / 'provider-hold.json', {'reason': reason, 'observedAt': now_text()})
        raise
    finally:
        stop(candidate, CANDIDATE_PORT, manager)


def restore_database(backup, database):
    replacement = database.with_suffix('.restore.tmp')
    try:
        shutil.copyfile(backup, replacement)
        os.replace(replacement, database)
    finally:
        replacement.unlink(missing_ok=True)


def restore_database_preimage(directory, had_database):
    database = directory / 'work/db/preview.mv.db'
    if database.resolve() != database:
        raise PreviewError('PREVIEW_DATABASE_PATH_INVALID')
    if had_database:
        backup = directory / 'preview-before-cutover.mv.db'
        if not backup.is_file() or backup.resolve() != backup:
            raise PreviewError('PREVIEW_RECOVERY_BACKUP_UNAVAILABLE')
        restore_database(backup, database)
    else:
        database.unlink(missing_ok=True)


def activate(selection, previous, manager, rollback=False):
    witness = verify_candidate(selection, manager, ui_only=rollback)
    if not rollback:
        rag_count = (witness.get('trace') or {}).get('ragCount')
        if type(rag_count) is not int or rag_count < 1:
            raise PreviewError('PREVIEW_RAG_EVIDENCE_UNAVAILABLE')
    current = STATE / 'runtime'
    stop(current, PORT, manager)
    database = current / 'work/db/preview.mv.db'
    backup = current / 'preview-before-cutover.mv.db'
    had_database = database.is_file()
    try:
        if had_database:
            replacement = backup.with_suffix('.tmp')
            shutil.copyfile(database, replacement)
            os.replace(replacement, backup)
        write(STATE / 'pending.json', {'sha256': selection['sha256'], 'hadDatabase': had_database})
        launch(selection, PORT, current, manager)
        chrome_verify(selection, PORT, current, ui_only=True)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        stop(current, PORT, manager)
        if (STATE / 'pending.json').is_file():
            restore_database_preimage(current, had_database)
        if previous:
            launch(previous, PORT, current, manager)
        (STATE / 'pending.json').unlink(missing_ok=True)
        raise


def recover_pending(selection, manager):
    journal = STATE / 'pending.json'
    pending = read(journal)
    if not pending:
        return
    if pending.get('sha256') == selection.get('sha256'):
        journal.unlink()
        return
    current = STATE / 'runtime'
    stop(current, PORT, manager)
    restore_database_preimage(current, pending.get('hadDatabase') is True)
    if selection:
        launch(selection, PORT, current, manager)
    journal.unlink()


@contextmanager
def operation_lock():
    import msvcrt
    with (STATE / 'preview.lock').open('a+b') as handle:
        if not handle.tell():
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise PreviewError('REFRESH_ALREADY_RUNNING') from exc
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def observed_server(role, url, port, pid):
    result = dict(role=role, url=url, port=port, pid=pid, health='UNAVAILABLE', observedAt=now_text())
    try:
        _, raw = get(f'http://127.0.0.1:{port + 1}/actuator/health')
        _, info = get(f'http://127.0.0.1:{port + 1}/actuator/info')
        body = json.loads(info)
        git_commit = ((body.get('git') or {}).get('commit') or {}).get('id')
        if isinstance(git_commit, dict):
            git_commit = git_commit.get('full')
        result.update(health=safe_identifier(json.loads(raw).get('status')),
                      buildId=safe_identifier((body.get('awx') or {}).get('buildId')),
                      commit=safe_identifier(git_commit), buildAt=observed_time((body.get('build') or {}).get('time')))
    except (OSError, ValueError):
        pass
    return result


def observed_time(value):
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.isoformat() if parsed.tzinfo is not None else None
    except ValueError:
        return None


def small_record(path, maximum):
    try:
        if path.resolve() == path and path.is_file() and path.stat().st_size <= maximum:
            value = read(path)
            if isinstance(value, dict):
                return value
    except (OSError, ValueError):
        pass
    return {}


def observed_devin_batch(run_ids):
    root = Path.home() / 'grokbot-tools/devin-sub/runs'
    counts = dict(registered=0, returned=0, accepted=0, alternate=0)
    approved = set(run_id for run_id in run_ids[:20] if isinstance(run_id, str)
                   and re.fullmatch(r'20\d{6}-\d{6}-preview-[a-z0-9-]{1,65}', run_id))
    for run_id in approved:
        record = small_record(root / run_id / 'sub-run.json', 128 * 1024)
        if record.get('id') != run_id:
            continue
        counts['registered'] += 1
        counts['returned'] += record.get('state') in ('NEEDS_CONFIRM', 'RETURNED', 'VERIFYING', 'COMPLETED', 'DONE')
        counts['accepted'] += record.get('accepted') is True and record.get('acceptanceStatus') == 'PASS'
        counts['alternate'] += bool(record.get('fallback'))
    return counts


def work_status():
    work = small_record(STATE / 'work-status.json', 24 * 1024)
    sol = work.get('solReturned')
    entries = work.get('events')
    run_ids = work.get('devinIds')
    events = []
    for item in (entries if isinstance(entries, list) else [])[:12]:
        if not isinstance(item, dict):
            continue
        title, status = item.get('title'), item.get('status')
        if isinstance(title, str) and 0 < len(title) <= 110 and status in ('PASS', 'HOLD', 'FAIL'):
            events.append(dict(title=title, status=status, at=observed_time(item.get('at'))))
    return dict(observedAt=now_text(), workUpdatedAt=observed_time(work.get('updatedAt')),
                solReturned=sol if type(sol) is int and 0 <= sol <= 5 else None,
                devin=observed_devin_batch(run_ids if isinstance(run_ids, list) else []), events=events)


def refresh(action):
    previous_status = read(STATE / 'status.json')
    settings = read(STATE / 'schedule.json')
    current_slot, next_slot = schedule_window(datetime.now(KST), settings.get('hoursKst', list(range(0, 24, 2))))
    runtime = STATE / 'runtime'
    selection = read(STATE / 'current.json')
    request = runtime / 'refresh.request'
    should_refresh = action == 'refresh' or request.exists() or previous_status.get('lastSlot') != current_slot.isoformat()
    result = {**previous_status, 'nextAt': next_slot.isoformat()}
    result.setdefault('result', 'NO_VERIFIED_PREVIEW_RELEASE')
    manager = runtime_manager()
    recovery_blocked = False
    if action != 'status':
        try:
            recover_pending(selection, manager)
            if action != 'rollback' and selection and not runtime_ready(PORT, selection['buildId']):
                stop(runtime, PORT, manager)
                launch(selection, PORT, runtime, manager)
                chrome_verify(selection, PORT, runtime, ui_only=True)
                result['result'] = 'RECOVERED'
        except PreviewError as error:
            recovery_blocked = True
            result['result'] = str(error)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            recovery_blocked = True
            result['result'] = 'PREVIEW_RECOVERY_FAILED'
    if not recovery_blocked and (action in ('rollback', 'refresh') or (action == 'tick' and should_refresh)):
        request.unlink(missing_ok=True)
        result.update(lastSlot=current_slot.isoformat(), checkedAt=now_text())
        try:
            if action == 'rollback':
                replacement = selection.get('previous')
                if not replacement:
                    raise PreviewError('NO_PREVIOUS_VERIFIED_RELEASE')
            else:
                jar, sha, cycle = dev_release(manager)
                replacement = {**stage(jar, sha, manager), 'devCycle': cycle}
            if replacement.get('commit') == 'unknown':
                raise PreviewError('DEV_COMMIT_UNVERIFIED')
            same_release = selection.get('sha256') == replacement['sha256']
            if same_release:
                if not runtime_ready(PORT, replacement['buildId']):
                    stop(runtime, PORT, manager)
                    launch(selection, PORT, runtime, manager)
                    chrome_verify(selection, PORT, runtime, ui_only=True)
                    result['result'] = 'RECOVERED'
                else:
                    result['result'] = 'UNCHANGED'
            else:
                activate(replacement, selection, manager, rollback=action == 'rollback')
                prior = {key: selection[key] for key in ('sha256', 'buildId', 'devCycle', 'commit') if key in selection}
                committed = {**replacement, 'previous': prior, 'appliedAt': now_text()}
                write(STATE / 'current.json', committed)
                selection = committed
                (STATE / 'pending.json').unlink(missing_ok=True)
                result['result'] = 'ROLLED_BACK' if action == 'rollback' else 'APPLIED'
        except PreviewError as error:
            result['result'] = str(error)
        except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError):
            result['result'] = 'PREVIEW_REFRESH_FAILED'
    result.update(appliedAt=selection.get('appliedAt'), previousBuild=(selection.get('previous') or {}).get('buildId'),
                  devCycle=selection.get('devCycle'))
    result['work'] = work_status()
    if action == 'tick':
        names = (LOGIN_SECRET, *('AWX_PREVIEW_' + key for key in PREVIEW_PROVIDER_BINDINGS))
        result['bindingPresence'] = {
            'observedAt': now_text(),
            'present': {name: bool(os.environ.get(name)) for name in names},
        }
    result['servers'] = []
    for role, url, port in (('DEV', 'http://127.0.0.1:18190/chat', 18190),
                            ('PREVIEW', 'http://localhost:25080/chat', PORT),
                            ('MAIN', 'https://abandonwareai.kro.kr/chat', 18180)):
        pids = manager.listeners(port)
        result['servers'].append(observed_server(role, url, port, pids[0] if len(pids) == 1 else None))
    runtime.mkdir(exist_ok=True)
    write(STATE / 'status.json', result)
    write(runtime / 'status.json', result)
    return result


def trace_request(request_id):
    if not re.fullmatch(r'[a-zA-Z0-9_-]{8,128}', request_id or ''):
        raise PreviewError('INVALID_REQUEST_ID')
    log_directory = STATE / 'runtime/logs'
    receipts = sorted(log_directory.glob('*.json'), key=lambda item: item.stat().st_mtime, reverse=True)
    results = []
    exact = rb'(?<![A-Za-z0-9_-])' + re.escape(request_id.encode('ascii')) + rb'(?![A-Za-z0-9_-])'
    for receipt in receipts[:24]:
        log = receipt.with_suffix('.log')
        if not log.is_file() or log.resolve() != log or receipt.resolve() != receipt:
            continue
        with log.open('rb') as stream:
            stream.seek(max(0, log.stat().st_size - 4 * 1024 * 1024))
            sample = stream.read(4 * 1024 * 1024)
        matches = [line for line in sample.splitlines() if re.search(exact, line)]
        if matches:
            witness = read(receipt)
            results.append({'buildId': safe_identifier(witness.get('buildId')), 'commit': safe_identifier(witness.get('commit')),
                            'logMatches': len(matches),
                            'errorMatches': sum(bool(re.search(rb'\b(ERROR|WARN)\b', line)) for line in matches)})
    return {'requestId': request_id, 'role': 'PREVIEW', 'observed': bool(results), 'matches': results}


def runtime_ready(port, build_id):
    try:
        return ready(port, build_id)
    except (OSError, ValueError):
        return False


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('action', choices=('tick', 'refresh', 'rollback', 'status', 'trace', 'verify-local', 'verify-live-local'))
    cli.add_argument('--jar', type=Path)
    cli.add_argument('--sha256')
    cli.add_argument('--request-id')
    args = cli.parse_args()
    STATE.mkdir(parents=True, exist_ok=True)
    if STATE.resolve() != STATE:
        raise PreviewError('PREVIEW_STATE_PATH_INVALID')
    if args.action == 'trace':
        print(json.dumps(trace_request(args.request_id), ensure_ascii=True))
        return 0
    with operation_lock():
        if args.action in ('verify-local', 'verify-live-local'):
            if args.jar is None or not args.sha256 or not args.jar.resolve().is_relative_to(ROOT):
                cli.error('verify-local requires a project artifact and --sha256')
            ui_only = args.action == 'verify-local'
            if not ui_only:
                require_provider_available()
            manager = runtime_manager()
            staged = stage(args.jar.resolve(), args.sha256, manager)
            report = verify_candidate(staged, manager, ui_only=ui_only)
        else:
            report = refresh(args.action)
    print(json.dumps(report, ensure_ascii=True))
    successful = ('APPLIED', 'UNCHANGED', 'ROLLED_BACK', 'RECOVERED')
    return int(args.action in ('refresh', 'rollback') and report.get('result') not in successful)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except PreviewError as error:
        print(json.dumps({'result': str(error)}))
        raise SystemExit(2) from None
