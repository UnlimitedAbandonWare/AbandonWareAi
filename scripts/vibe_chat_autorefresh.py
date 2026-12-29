"""Apply completed Codex source edits through the managed chat refresh."""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import uuid
from zipfile import BadZipFile

import vibe_chat_refresh as refresh
import grokbot_tools_paths as tools_paths
import chat_patch_verify_cycle as cycle
import central_exec_coordinator as coordinator
import lease_conflict_autoflow as lease_flow
import chat_static_release as static
from rag_lifecycle_concurrency import is_manual_stop_active


STATE = refresh.STATE / 'automatic' / 'state.json'
DEV_STATE = STATE.with_name('state-dev.json')
SESSIONS = Path.home() / '.codex' / 'sessions'
DEVIN_TOOLS = Path.home() / 'grokbot-tools'
TREES = ('main/java', 'main/resources')
BUILD_FILES = ('build.gradle.kts', 'settings.gradle.kts', 'gradle.properties',
               'gradle/libs.versions.toml', 'app/build.gradle.kts')
TAIL_BYTES = 8 * 1024 * 1024
MAX_TURN_LINE_BYTES = TAIL_BYTES
TURN_LOOKBACK_BYTES = 64 * 1024 * 1024
WAKE_WAIT_SECONDS = 10
SCHEDULED_TASK = r'\AWX-Chat-Source-Refresh'
TERMINAL_FAILURES = {'FAIL', 'INTERRUPTED_SNAPSHOT_RETRY_EXHAUSTED', 'PINNED_FAILED', 'SELECTIVE_FAIL'}
STATIC_DEFERRED = {'active-writer', 'expired-source-lease', 'authority-denied:port-auth-held',
                   'pinned-incumbent-recovery-required', 'foreign-pid', 'runtime-recovery-pending',
                   'manual-stop-active', 'design-ticket-changed', 'requested-tickets-unmatched',
                   'design-template-source-changed', 'static-overlay-source-changed'}
PRIVATE_NAMES = {'.secrets', 'auth.json', 'credentials.json', 'apikey.txt', 'openssl', 'opnessl'}


class SourceChanged(RuntimeError):
    pass


def packaged_path(path):
    path = path.replace('\\', '/').removeprefix('./').strip('/').lower()
    return (any(source == path or source.startswith(path + '/') for source in (*TREES, *BUILD_FILES))
            or any(path.startswith(tree + '/') for tree in TREES))


def protected_name(name):
    name = name.lower()
    return name.startswith('.env') or name in PRIVATE_NAMES or name.endswith(('.pem', '.key', '.p12', '.pfx', '.jks'))


def scoped_postimages(root, paths):
    images = {}
    for path in paths:
        if path not in BUILD_FILES and not any(path.startswith(tree + '/') for tree in TREES):
            continue
        if any(ignored(part) for part in path.split('/')):
            continue
        absolute = root / path
        for parent in (*reversed(absolute.parents), absolute):
            if parent.is_relative_to(root) and (parent.exists() or parent.is_symlink()):
                assert_plain(parent)
        if absolute.is_dir():
            continue
        if absolute.is_file():
            images[path] = cycle.sha256_file(absolute)
        elif not absolute.exists():
            images[path] = None
    return images


def ignored(name):
    name = name.lower()
    if protected_name(name):
        raise RuntimeError('protected-source-path-present')
    return name.startswith('.') or '.bak-' in name or name.endswith(('.bak', '.tmp', '.swp'))


def assert_plain(path):
    details = path.lstat()
    if stat.S_ISLNK(details.st_mode) or getattr(details, 'st_file_attributes', 0) & 0x400:
        raise RuntimeError('source-reparse-point')
    return details


def source_snapshot(root):
    sources = {}

    def record(path):
        before = assert_plain(path)
        if not stat.S_ISREG(before.st_mode):
            raise RuntimeError('source-not-regular-file')
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        after = assert_plain(path)
        if (before.st_mtime_ns, before.st_size, before.st_ino) != (after.st_mtime_ns, after.st_size, after.st_ino):
            raise SourceChanged('source-changed-during-snapshot')
        sources[path.relative_to(root).as_posix()] = (digest, after.st_mtime_ns)

    def fail_walk(error):
        raise error

    for tree in TREES:
        directory = root / tree
        if directory.exists():
            assert_plain(directory.parent)
            assert_plain(directory)
            for folder, dirs, files in os.walk(directory, onerror=fail_walk):
                dirs[:] = [name for name in dirs if not ignored(name)]
                for name in dirs:
                    assert_plain(Path(folder) / name)
                for name in files:
                    if not ignored(name):
                        record(Path(folder) / name)
    for name in BUILD_FILES:
        path = root / name
        if path.exists():
            assert_plain(path.parent)
            record(path)
    return sources


def turn_lines(stream, start, end):
    """Stream whole JSONL records within a fixed window, dropping clipped lines."""
    stream.seek(max(0, start - 1))
    partial = start > 0 and stream.read(1) != b'\n'
    remaining = end - start
    while remaining > 0:
        line = stream.readline(min(remaining, MAX_TURN_LINE_BYTES))
        if not line:
            break
        remaining -= len(line)
        if remaining and not line.endswith(b'\n'):
            # An oversized record may hide an abort. Do not infer a missing start.
            yield None
        if not partial and (not remaining or line.endswith(b'\n')):
            yield line
        partial = not line.endswith(b'\n')


def turns_in_file(path, root, cutoff, exact_turn=None, *, recover_start=False):
    contexts, starts, completions, aborted = set(), {}, {}, set()

    def observe(line, missing=None):
        if not any(marker in line for marker in (b'"turn_context"', b'"task_started"', b'"task_complete"', b'"turn_aborted"')):
            return
        try:
            row = json.loads(line)
            payload = row['payload']
            turn = payload['turn_id']
            if not isinstance(turn, str) or not refresh.ID.fullmatch(turn) or payload.get('root_turn_id') != turn:
                return
            if (exact_turn is not None and turn != exact_turn) or (missing is not None and turn not in missing):
                return
            if row['type'] == 'turn_context':
                if Path(payload['cwd']) == root:
                    contexts.add(turn)
                elif recover_start:
                    aborted.add(turn)
            if row['type'] == 'event_msg':
                event = payload.get('type')
                if event == 'task_started':
                    at = timestamp(row['timestamp'])
                    if recover_start and turn in starts and starts[turn] != at:
                        aborted.add(turn)
                    starts[turn] = at
                elif event == 'task_complete':
                    if recover_start and not line.endswith(b'\n'):
                        return  # A writer has not committed this JSONL record yet.
                    if recover_start and turn in completions:
                        aborted.add(turn)
                    elif missing is None:
                        completions[turn] = timestamp(row['timestamp'])
                elif event == 'turn_aborted':
                    aborted.add(turn)
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
            return

    with path.open('rb') as stream:
        size = os.fstat(stream.fileno()).st_size
        split = max(0, size - TAIL_BYTES)
        # Include the entire record crossing the split in the earlier window.
        if split:
            stream.seek(split - 1)
            if stream.read(1) != b'\n' or not recover_start:
                split += len(stream.readline(size - split))
        for line in turn_lines(stream, split, size):
            if line is not None:
                observe(line)
        if split and recover_start:
            missing = {turn for turn, end in completions.items() if end >= cutoff and turn not in aborted
                       and (turn not in contexts or turn not in starts)}
            if missing:
                # Only the recent tail can supply a completion. One bounded pass
                # recovers its own context/start and any abort, never an older turn.
                for line in turn_lines(stream, max(0, size - TURN_LOOKBACK_BYTES), split):
                    if line is None:
                        aborted.update(missing)
                        break
                    observe(line, missing)
                if os.fstat(stream.fileno()).st_size != size:
                    aborted.update(missing)
    return [(starts[turn], end) for turn, end in completions.items()
            if turn in contexts and turn in starts and turn not in aborted and starts[turn] <= end and end >= cutoff]


def timestamp(value):
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError('missing-timestamp-timezone')
    return instant.timestamp()


def epoch(value):
    text = str(value or '').strip()
    try:
        return timestamp(text[:-3].strip().replace(' ', 'T') + '+09:00' if text.endswith('KST') else text)
    except ValueError:
        return float(value) if isinstance(value, (int, float)) else None


def pathset(value):
    out = {'/'.join(p for p in str(x or '').replace('\\', '/').split('/') if p not in ('', '.')).lower()
           for x in value or []}
    return {p for p in out if p and '..' not in p.split('/')} or None


def completed_turns(root, cutoff, thread_hashes, *, recover_start=False):
    turns = {}
    if not thread_hashes:
        return turns
    # Resumed threads append to the file under their original creation date.
    for path in SESSIONS.glob('*/*/*/rollout-*.jsonl'):
        thread = path.stem[-36:]
        if not refresh.ID.fullmatch(thread):
            continue
        key = hashlib.sha256(thread.encode()).hexdigest()
        if key in thread_hashes:
            try:
                if path.is_symlink() or path.stat().st_mtime < cutoff or not path.resolve().is_relative_to(SESSIONS.resolve()):
                    continue
                turns.setdefault(key, []).extend(turns_in_file(path, root, cutoff, recover_start=recover_start))
            except OSError:
                # Compression or rotation can remove this rollout during the scan.
                continue
    return turns


def released_leases(root, cutoff):
    for path in (root / '__patch_drop__/source-edit-events').glob('*.jsonl'):
        try:
            records = b'' if path.is_symlink() or path.stat().st_mtime < cutoff else path.read_bytes()[:65537]
            rows = {row['event']: row for row in map(json.loads, records.splitlines())
                    if row.get('leaseId') == path.stem}
            acquire, release = rows['acquire'], rows['release']
            if (not release.get('reason') and len(records) <= 64 * 1024
                    and cutoff <= timestamp(acquire['atUtc']) <= timestamp(release['atUtc'])):
                yield acquire, release
        except (AttributeError, KeyError, TypeError, ValueError, OSError):
            continue


def lease_images(root, cutoff, *, worker_spans=None, wanted=()):
    for acquire, release in released_leases(root, cutoff):
        if 'codexRuntime' not in acquire and 'codexRuntime' not in release:
            if worker_spans is not None:
                task = acquire.get('taskIdHash')
                targets = release.get('targetPaths')
                if (not isinstance(task, str) or not task or task != release.get('taskIdHash')
                        or not isinstance(targets, list) or not all(isinstance(p, str) for p in targets)):
                    continue
                paths = pathset(targets)
                if paths and any(name == p or name.startswith(p + '/') for p in paths for name in wanted):
                    span = (timestamp(acquire['atUtc']), timestamp(release['atUtc']), paths)
                    worker_spans.setdefault(task, []).append(span)
            continue
        try:
            before, after = acquire['codexRuntime'], release['codexRuntime']
            if before['threadHash'] == after['threadHash']:
                yield before['threadHash'], timestamp(acquire['atUtc']), timestamp(release['atUtc']), \
                    before['images'], after['images']
        except (AttributeError, KeyError, TypeError, ValueError):
            continue


def source_ready_path(root, target, thread):
    return root / 'var/chat-vibe-refresh/automatic/source-ready' / target / (thread + '.json')


def read_source_ready(root, target, thread):
    if target not in ('main', 'dev') or not re.fullmatch(r'[0-9a-f]{64}', thread):
        return {}
    path = source_ready_path(root, target, thread)
    try:
        if path.resolve() == path and path.stat().st_size <= 12 * 1024:
            record = refresh.read(path)
            if isinstance(record, dict) and record.get('threadHash') == thread and record.get('target') == target:
                return record
    except (OSError, ValueError):
        pass
    return {}


def publish_source_ready(root, session, turn, target, postimages):
    """Record the bound Desktop checkpoint before its runtime acceptance."""
    if (target not in ('main', 'dev')
            or not all(isinstance(value, str) and refresh.ID.fullmatch(value) for value in (session, turn))):
        return
    images = {path.lower(): digest for path, digest in postimages.items() if packaged_path(path)}
    if not images:
        return
    thread = hashlib.sha256(session.encode()).hexdigest()
    path = source_ready_path(root, target, thread)
    record = {'threadHash': thread, 'turnHash': hashlib.sha256(turn.encode()).hexdigest(),
              'target': target, 'postimages': images}
    prior = read_source_ready(root, target, thread)
    if all(prior.get(key) == value for key, value in record.items()):
        return
    if path.resolve() != path:
        return
    try:
        refresh.save(path, {**record, 'readyAtEpoch': time.time()})
    except OSError:
        # The regular completed-turn route remains available if this write fails.
        return


def wake_after_turn(root, state_path, session, turn, wait_seconds=WAKE_WAIT_SECONDS):
    cutoff = max(refresh.read(state_path)['installedAt'], int(time.time()) - 3 * 24 * 3600)
    sessions_root = SESSIONS.resolve()
    matches = [path for path in SESSIONS.glob(f'*/*/*/rollout-*-{session}.jsonl')
               if not path.is_symlink() and path.resolve().is_relative_to(sessions_root)]
    if len(matches) != 1:
        return {'status': 'TURN_ROLLOUT_UNAVAILABLE'}
    # Stop returns before Codex appends task_complete. Observe the exact turn
    # without acquiring the scheduler's tick lock or trusting the hook alone.
    deadline = time.monotonic() + wait_seconds
    while not (completed := turns_in_file(matches[0], root, cutoff, exact_turn=turn)):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {'status': 'TURN_NOT_COMPLETED'}
        time.sleep(min(0.25, remaining))

    start, end = completed[0]
    thread = hashlib.sha256(session.encode()).hexdigest()
    has_edit = any(owner == thread and start <= acquired <= released <= end
                   and any(packaged_path(name) and after[name] != before[name] for name in before.keys() & after.keys())
                   for owner, acquired, released, before, after in lease_images(root, max(cutoff, start)))
    if not has_edit:
        return {'status': 'NO_QUALIFYING_EDIT'}

    command = ['schtasks.exe', '/Run', '/TN', SCHEDULED_TASK]
    result = subprocess.run(command, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
    return {'status': 'SCHEDULED' if result.returncode == 0 else 'WAKE_FAILED', 'exitCode': result.returncode}


def completed_changes(root, changed, current, cutoff, now, covered=()):
    remaining = changed - set(covered)
    return verified_source_changes(root, remaining, current, cutoff, now) == remaining


def verified_source_changes(root, changed, current, cutoff, now, target='main'):
    if not changed:
        return set()
    # Share one observation within this tick only. A later tick must see new releases.
    worker_spans = {}
    wanted = {name.lower() for name in changed}
    leases = []
    for thread, acquired, released, before, after in lease_images(
            root, cutoff, worker_spans=worker_spans, wanted=wanted):
        if not isinstance(thread, str) or not isinstance(before, dict) or not isinstance(after, dict):
            continue
        matches = {name for name in changed if (key := name.lower()) in before and key in after
                   and before[key] != after[key] == current.get(name)}
        if matches:
            leases.append((thread, acquired, released, matches))
    owners = {entry[0] for entry in leases}
    turns = completed_turns(root, cutoff, owners, recover_start=target == 'dev') if owners else {}
    approved = {thread: read_source_ready(root, target, thread) for thread in owners}
    covered = set()
    for thread, acquired, released, matches in leases:
        completed = any(start <= acquired <= released <= end <= now for start, end in turns.get(thread, ()))
        record = approved[thread]
        at, images = record.get('readyAtEpoch'), record.get('postimages')
        ready = (isinstance(at, (int, float)) and isinstance(images, dict)
                 and cutoff <= acquired <= released <= at <= now)
        if completed:
            covered.update(matches)
        elif ready:
            covered.update(name for name in matches if name.lower() in images
                           and images[name.lower()] == current.get(name))
    if covered != changed:
        covered.update(worker_journal_coverage(root, changed - covered, current, cutoff, now, worker_spans))
    return covered


def cached_source_completion(root, state, state_path, changed, current, cutoff, now):
    previous = state.get('completedImages', {})
    pairs = {name: [state['baseline'].get(name), current.get(name)] for name in sorted(changed)}
    retained = {name for name, pair in pairs.items() if previous.get(name) == pair}
    outstanding = changed - retained
    if outstanding:
        retained.update(verified_source_changes(root, outstanding, current, cutoff, now,
                                                target=state['target']))
    updated = {name: pair for name, pair in pairs.items() if name in retained}
    if updated != previous:
        state['completedImages'] = updated
        refresh.save(state_path, state)
    return retained


def devin_accepted_scope(task_id, now):
    runs = tools_paths.checked(DEVIN_TOOLS / 'devin-sub' / 'runs')
    if runs is None or not task_id or Path(task_id).name != task_id or task_id in ('.', '..'):
        raise RuntimeError('source-reparse-point')
    folder = runs / task_id
    for parent in (runs.parent.parent, runs.parent, runs, folder):
        assert_plain(parent)
    path = folder / 'sub-run.json'
    assert_plain(path)
    run = refresh.read(path)
    start, end = epoch(run.get('startedAt')), epoch(run.get('endedAt'))
    if (run.get('id') == task_id and run.get('access') == 'edit' and run.get('state') == 'DONE'
            and run.get('accepted') is True and run.get('acceptanceStatus') == 'PASS'
            and start is not None and end is not None and start <= end <= now):
        paths = run.get('allowedPaths')
        if isinstance(paths, list) and (scope := pathset(paths)):
            return start, end, scope
    return None


def worker_journal_coverage(root, changed, current, cutoff, now, spans):
    """Require the guarded edit, closed journal and current bytes to match."""
    if not spans:
        return set()

    import work_journal
    covered = set()
    lookup = {name.lower(): name for name in changed}
    base = root / 'data/agent-handoff/codex-autonomy'
    for journal_path in base.glob('*/journal.json'):
        task_id = journal_path.parent.name
        bindings = spans.get(hashlib.sha256(task_id.encode()).hexdigest())
        if not bindings:
            continue
        try:
            assert_plain(journal_path.parent)
            assert_plain(journal_path)
            journal = refresh.read(journal_path)
            agent = str(journal.get('agent', '')).strip().lower()
            ended = timestamp(journal['endedAtUtc'])
            if (agent not in ('agy', 'antigravity', 'antigravity-desktop', 'devin')
                    or journal.get('status') != 'closed' or journal.get('result') != 'verified'
                    or ended > now):
                continue
            worker_start, worker_end, worker_scope = cutoff, now, None
            if agent == 'devin':
                accepted = devin_accepted_scope(task_id, now)
                if accepted is None:
                    continue
                worker_start, worker_end, worker_scope = accepted
            proof = work_journal.handoff(root, task_id, write=False)['sourceCloseEvidence']
            if proof.get('status') != 'PASS':
                continue
            for file in proof['files']:
                key = file['path'].lower()
                name = lookup.get(key)
                if (not name or (worker_scope is not None and not any(
                            key == path or key.startswith(path + '/') for path in worker_scope))
                        or file.get('verificationStatus') != 'PASS' or not file.get('postimageRecorded')
                        or not file.get('startTimeRecorded')
                        or file['preimageSha256'] == file['postimageSha256']
                        or file['postimageSha256'] != current.get(name)):
                    continue
                recorded = timestamp(file['recordedAtUtc'])
                if any(worker_start <= acquired <= recorded <= released <= min(ended, worker_end) and any(
                        key == path or key.startswith(path + '/') for path in paths)
                       for acquired, released, paths in bindings):
                    covered.add(name)
        except (AttributeError, OSError, RuntimeError, KeyError, ValueError, TypeError, work_journal.ck.CheckpointError):
            continue
    return covered


def source_lease_status(root):
    command = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
               str(root / '__patch_drop__/source_edit_session.ps1'), '-Action', 'status',
               '-Root', str(root), '-Json']
    result = subprocess.run(command, cwd=root, capture_output=True, encoding='utf-8',
                            timeout=30, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
                            env={key: value for key, value in os.environ.items() if key.casefold() != 'psmodulepath'})
    return json.loads(result.stdout)['sourceLeases']


def lease_target_classes(row, context=None):
    targets = row.get('targetPaths')
    if not isinstance(targets, list) or not targets:
        return {'unknownScope'}
    build_inputs = {path.lower() for path in cycle.BUILD_INPUT_FILES}
    overlapping = [target for target in targets
                   if not isinstance(target, str)
                   or cycle.conflicting_writer(context or {}, {'paths': [target]})]
    classes = set()
    for target in overlapping:
        text = str(target).replace('\\', '/').lower().removeprefix('./').strip('/')
        if not text:
            classes.add('unknownScope')
        elif any(text == tree or text.startswith(tree + '/') for tree in TREES):
            classes.add('applicationSource')
        elif text in {'src/test', 'src/chatuittest'} or text.startswith(('src/test/', 'src/chatuittest/')):
            classes.add('testSource')
        elif text in build_inputs or text.startswith('gradle/'):
            classes.add('buildInput')
        elif text in {'start-rag.bat', 'close-rag.bat', 'forcerestart-rag.bat'} or text.startswith(
                ('run/g2-runtime/', '__patch_drop__/', 'scripts/')):
            classes.add('runtimeOrTooling')
        else:
            classes.add('other')
    return classes or {'unknownScope'}


def lease_blocker_summary(rows, context=None):
    now = lease_flow.utcnow()
    classes = {}
    for row in rows:
        for name in lease_target_classes(row, context=context):
            classes[name] = classes.get(name, 0) + 1
    owner_states = [str(row.get('ownerState') or 'unknown').lower() for row in rows]
    return {'overlappingLeases': len(rows),
            'overlappingTargetClasses': dict(sorted(classes.items())),
            'counts': {'dead': sum(state == 'dead' for state in owner_states),
                       'unknown': sum(state not in {'alive', 'dead'} for state in owner_states),
                       'liveHeartbeat': sum(lease_flow.heartbeat_live(row, now) for row in rows)}}


def lease_scan_unavailable_summary():
    return {'overlappingLeases': None, 'overlappingTargetClasses': {},
            'counts': {'dead': None, 'unknown': None, 'liveHeartbeat': None},
            'scan': 'unavailable'}


def lease_blocks(root, changed, recover=False, context=None, summary=None):
    def blockers():
        return [row for row in source_lease_status(root) if cycle.conflicting_writer(
            context or {}, {'paths': row.get('targetPaths')})]

    def publish(value):
        if summary is not None:
            summary.clear()
            summary.update(value)

    try:
        rows = blockers()
        dead = [row['leaseId'] for row in rows if row.get('leaseId') and row.get('targetPaths')
                and row.get('ownerState') == 'dead' and row.get('status') in ('active', 'expired')]
        unbound = [row['leaseId'] for row in rows if row.get('leaseId') and row.get('targetPaths')
                   and row.get('status') == 'expired' and row.get('ownerState') == 'unknown'
                   and row.get('ownerProcessId') == 0 and row.get('heartbeatState') != 'invalid'
                   and (expiry := epoch(row.get('expiresAtUtc'))) is not None
                   and time.time() - expiry >= lease_flow.DEFAULT_STALE_GRACE_SECONDS]
        if recover and dead:
            reclaim_for_rollout(root, dead, require_dead=True)
        if recover and unbound:
            # The lease registry re-verifies owner, expiry and heartbeat under its native lock.
            reclaim_for_rollout(root, unbound)
        if recover and (dead or unbound):
            rows = blockers()
        publish(lease_blocker_summary(rows, context=context))
        return bool(rows)
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError):
        publish(lease_scan_unavailable_summary())
        return True


def reclaim_for_rollout(root, lease_ids, require_dead=False):
    wanted = set(lease_ids)
    report = lease_flow.scan_report(root, cycle.full_fence_paths())
    if report['sessionStatusObserved'] and not (wanted <= {row['leaseId'] for row in report['overlappingLeases']}):
        try:
            extra = [p for row in source_lease_status(root) if row.get('leaseId') in wanted
                     for p in (row.get('targetPaths') or ()) if isinstance(p, str)]
        except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError):
            extra = []
        if extra:
            report = lease_flow.scan_report(root, list(dict.fromkeys((*cycle.full_fence_paths(), *extra))))
    if not report['sessionStatusObserved']:
        raise RuntimeError('lease-owner-status-unavailable')
    rows = [row for row in report['overlappingLeases']
            if row['leaseId'] in lease_ids]
    eligible = [row for row in rows if not require_dead or row['ownerState'] == 'dead']
    recovered, _ = lease_flow.reclaim_leases(
        root, report, eligible, grace_seconds=lease_flow.DEFAULT_STALE_GRACE_SECONDS,
        include_orphan=False, execute=True, now=lease_flow.utcnow())
    return sorted({row['leaseId'] for row in rows} - {row['leaseId'] for row in recovered})


def digests(snapshot):
    return {name: row[0] for name, row in snapshot.items()}


def task_wait_reason(state):
    """Name why a managed refresh is still waiting.

    Returns 'SCHEDULED_TASK_PENDING' while the scheduled-task completion
    signal is absent ('completedAt' empty), 'PUBLIC_MATCH' when the observed
    public sha equals the candidate sha, and 'PUBLIC_BEHIND' when they
    differ. A missing public sha cannot equal a candidate, so it reports
    'PUBLIC_BEHIND'. Pure classifier: never touches the scheduler, a build,
    or a port."""
    if not state.get('completedAt'):
        return 'SCHEDULED_TASK_PENDING'
    public = str(state.get('publicSha256') or '').strip().lower()
    candidate = str(state.get('candidateSha256') or '').strip().lower()
    return 'PUBLIC_MATCH' if public and public == candidate else 'PUBLIC_BEHIND'


def initialize(root, state_path, target, now, check_writers=False):
    if state_path.exists():
        if refresh.read(state_path)['target'] != target:
            raise RuntimeError('auto-refresh-target-already-selected')
        return {'status': 'ALREADY_INITIALIZED', 'target': target}
    if check_writers and lease_blocks(root, set()):
        raise RuntimeError('source-baseline-has-active-writer')
    baseline = digests(source_snapshot(root))
    if check_writers and lease_blocks(root, set()):
        raise RuntimeError('source-baseline-has-active-writer')
    if not baseline:
        raise RuntimeError('source-baseline-empty')
    refresh.save(state_path, {'target': target, 'installedAt': now, 'baseline': baseline})
    return {'status': 'INITIALIZED', 'target': target, 'files': len(baseline)}


def dev_state_path(state_path):
    return state_path.with_name(state_path.stem + '-dev' + state_path.suffix)


def initialize_independent_dev(root, state_path, now, check_writers=False):
    if state_path.exists() and refresh.read(state_path).get('target') == 'dev':
        return {'status': 'ALREADY_INITIALIZED', 'target': 'dev'}
    return initialize(root, dev_state_path(state_path), 'dev', now, check_writers=check_writers)


def tick_record_path(state_path, base):
    return state_path.with_name(base + state_path.stem.removeprefix('state') + state_path.suffix)


def recorded_tick(root, state_path, now, browser_verify_flag=None):
    try:
        result = tick(root, state_path, now, browser_verify_flag=browser_verify_flag)
    except SourceChanged:
        result = {'status': 'SOURCE_CHANGED_DURING_SNAPSHOT'}
    except (KeyError, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        result = {'status': 'FAIL', 'reason': type(error).__name__}
    result['checkedAtEpoch'] = int(time.time())
    result['deploymentPath'] = 'central-cycle'
    refresh.save(tick_record_path(state_path, 'last-tick'), result)
    if result['status'] in TERMINAL_FAILURES | {'PASS', 'BROWSER_VERIFY_FAILED', 'PINNED_PROMOTED',
                                              'PINNED_BROWSER_PASS', 'PINNED_BROWSER_PARTIAL',
                                              'SELECTIVE_PASS', 'SELECTIVE_FAIL'}:
        refresh.save(tick_record_path(state_path, 'last-completed'), result)
    return result


def tick_state_paths(state_path):
    dev = dev_state_path(state_path)
    paths = [state_path] if state_path.exists() or not dev.exists() else []
    if dev.exists():
        paths.append(dev)
    return paths


def tick_entrypoint(root, state_path, now, browser_verify_flag=None):
    return [recorded_tick(root, path, now, browser_verify_flag=browser_verify_flag)
            for path in tick_state_paths(state_path)]


def scheduled_dev_state(state_path):
    for path in (dev_state_path(state_path), state_path):
        if path.is_file() and refresh.read(path).get('target') == 'dev':
            return path
    return None


def scheduled_dev_tick(root, state_path, now, browser_verify_flag=None):
    dev = scheduled_dev_state(state_path)
    if dev is None:
        return {'status': 'DEV_BASELINE_UNAVAILABLE', 'target': 'dev', 'checkedAtEpoch': int(now)}
    return recorded_tick(root, dev, now, browser_verify_flag=browser_verify_flag)


def combined_tick_result(results):
    if len(results) == 1:
        return results[0]
    return {'status': 'MULTI_TARGET', 'results': results,
            'checkedAtEpoch': max(row.get('checkedAtEpoch') or 0 for row in results)}


def synchronized_from_cycle(root, target, current, *, changed=None, baseline=None, adopted=None):
    """Find a coordinator PASS for this snapshot and the currently selected runtime."""
    signature = snapshot_digest(current)
    cycles = root / 'var' / 'chat-vibe-refresh' / 'cycles'
    if not cycles.is_dir():
        return None
    selection = cycle.read_json(root / 'run/g2-runtime/current.json') if target == 'main' else {}
    for path in sorted(cycles.glob('*/receipt.json'),
                       key=lambda p: p.stat().st_mtime, reverse=True)[:25]:
        try:
            doc = refresh.read(path)
        except (OSError, ValueError):
            continue
        if (target == 'main' and changed and baseline is not None and adopted is not None and doc.get('staticOverlay')
                and doc.get('schema') == cycle.SCHEMA and doc.get('verdict') == 'PASS'
                and doc.get('target') == target and doc.get('mode') == 'full' and doc.get('cycleId') == path.parent.name):
            intent = doc['staticOverlay']
            try:
                static.validate_intent(intent)
                images = static.postimages(intent)
                pending = {'id': doc['cycleId'], 'snapshot': images, 'staticOverlay': intent,
                           'sourceSha256': snapshot_digest(images)}
                if (images.keys() & changed and any(baseline.get(name) != sha for name, sha in images.items())
                        and verified_attempt(root, target, pending, doc, path)):
                    adopted.update(images)
                    return doc['cycleId']
            except (OSError, ValueError, RuntimeError):
                continue
        if (doc.get('verdict') == 'PASS' and doc.get('mode') == 'full'
                and doc.get('target') == target
                and (doc.get('build') or {}).get('packagedDigestsSha256') == signature):
            build, proof, rollout = (doc.get(key) or {} for key in ('build', 'browser', 'rollout'))
            if target == 'main':
                if (not proof.get('buildId') or selection.get('pid') != rollout.get('pid')):
                    continue
            pending = {'snapshot': current, 'sourceSha256': signature}
            if verified_attempt_release(root, target, pending, build, proof, rollout):
                return doc.get('cycleId') or path.parent.name
    return None


def ticket_coverage(queue, changed, current, _completed=False):
    current = {name.lower(): value for name, value in current.items()}
    covered, tickets = set(), []
    for ticket in queue:
        if ticket.get('state') != 'pending':
            continue
        images = ticket.get('postimages')
        if (isinstance(images, dict) and images and coordinator.has_completed_edit_binding(ticket)
                and all(current.get(path) == value for path, value in images.items())):
            covered.update(name for name in changed if name.lower() in images)
            tickets.append(ticket['id'])
    return covered, tickets


def target_ticket_coverage(target, queue, changed, current, _completed=False):
    covered, tickets = ticket_coverage(queue, changed, current)
    return covered, tickets if target == 'main' else []


def deploy(root, target, signature, tickets, attempt_id, static_overlay=None):
    argv = ['--target', target, '--root', str(root), '--skip-build-if-unchanged',
            '--expected-packaged-sha', signature, '--gradle-timeout', '1500',
            '--cycle-id', attempt_id]
    argv.extend(arg for ticket in tickets for arg in ('--ticket', ticket))
    cfg = cycle.build_config(cycle.build_parser().parse_args(argv))
    # An empty selection is deliberate. Unbound tickets cannot qualify this snapshot.
    cfg['tickets'] = tickets
    if static_overlay:
        cfg.update(role='coordinator', static_overlay=static_overlay,
                   expected_incumbent_sha256=static_overlay['baseJarSha256'])
    return cycle.run_cycle(cfg)


def incumbent_identity(root):
    entry = cycle.read_json(root / 'run/g2-runtime/main.json')
    return [entry.get('pid'), entry.get('created')]


def main_port_available(root):
    command = [cycle.PY, '-B', str(root / 'run/g2-runtime/manage.py'), 'main-preflight']
    result = cycle.run_proc(command, 45, root)
    evidence = cycle.json_body(result['stdout'])
    return (result['exit'] == 0 and not evidence.get('recoveryPending')
            and (evidence.get('verdict') == 'free'
                 or (evidence.get('verdict') == 'owned' and evidence.get('selectionMatches') is True)))


def selected_release(root, target):
    selection = 'current.json' if target == 'main' else 'dev.json'
    return cycle.read_json(root / 'run/g2-runtime' / selection).get('release')


def runtime_status(root):
    command = [cycle.PY, '-B', str(root / 'run/g2-runtime/manage.py'), 'status']
    result = cycle.run_proc(command, 45, root)
    return cycle.json_body(result['stdout']) if result['exit'] == 0 else None


def snapshot_digest(snapshot):
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


def restarted_main_matches(root, selection, build, browser):
    committed = (selection.get('promotionProof') or {}).get('browserVerify') or {}
    build_id, jar_sha = browser.get('buildId'), browser.get('jarSha256')
    if (not build.get('startedAt') or build['startedAt'] != selection.get('vibeBuildStartedAt')
            or committed.get('verdict') != 'PASS' or committed.get('buildId') != build_id
            or committed.get('jarSha256') != jar_sha):
        return False
    command = [cycle.PY, '-B', str(root / 'run/g2-runtime/manage.py'), 'attest-main']
    result = cycle.run_proc(command, 45, root)
    proof = cycle.json_body(result['stdout'])
    return (result['exit'] == 0 and proof.get('pid') == selection.get('pid')
            and proof.get('release') == selection.get('id')
            and proof.get('jarSha256') == jar_sha and proof.get('buildId') == build_id)


def verified_attempt_release(root, target, pending, build, browser, rollout):
    snapshot = pending.get('snapshot')
    if not isinstance(snapshot, dict) or snapshot_digest(snapshot) != pending['sourceSha256']:
        return False
    if build.get('packagedDigestsSha256') != pending['sourceSha256'] or browser.get('verdict') != 'PASS':
        return False
    # A scoped JS/class candidate never establishes a full checkout baseline.
    if 'scopedChatJs' in build or 'classOverlay' in build:
        return False
    intent = pending.get('staticOverlay')
    if intent != build.get('staticOverlay'):
        return False
    if intent:
        try:
            static.validate_intent(intent)
            report = Path(browser.get('report') or '')
            if (snapshot != static.postimages(intent) or browser.get('jarSha256') != build.get('sha256')
                    or browser.get('buildId') != build.get('buildId')
                    or not report.is_absolute() or report.resolve(strict=True) != report
                    or not report.is_relative_to(root / 'var/chat-browser-verify')
                    or not static.asset_proven(cycle.read_json(static.plain(root, report)), intent)):
                return False
        except (OSError, ValueError, RuntimeError):
            return False
    jar_sha = (browser.get('jarSha256') if target == 'main' else build.get('sha256')) or ''
    if len(jar_sha) != 64 or (jar_sha != build.get('sha256') and rollout.get('artifactMatch') != 'equivalent-content'):
        return False
    status = (runtime_status(root) or {}).get(target) or {}
    current = selected_release(root, target)
    release = 'boot-' + jar_sha[:20]
    return (bool(current) and Path(current).name == release and status.get('release') == release
            and status.get('alive') is True and status.get('ready') is True)


def verified_attempt(root, target, pending, saved, receipt_path=None):
    if receipt_path is not None:
        try:
            receipt_matches = Path(saved.get('receiptPath') or '').resolve() == receipt_path.resolve()
        except (OSError, RuntimeError, ValueError):
            receipt_matches = False
        if not receipt_matches:
            return False
    authority = saved.get('authority') if isinstance(saved.get('authority'), dict) else {}
    if (authority.get('worker') != pending.get('id') or authority.get('held') is not True
            or authority.get('released') is not True):
        return False
    rows = saved.get('steps') if isinstance(saved.get('steps'), list) else []
    steps = {row.get('name') for row in rows if isinstance(row, dict) and row.get('status') == 'PASS'}
    if not {'build', 'rollout', 'health', 'browser'}.issubset(steps):
        return False
    build, browser, rollout = (saved.get(key) if isinstance(saved.get(key), dict) else {}
                               for key in ('build', 'browser', 'rollout'))
    if target == 'main':
        jar_sha = browser.get('jarSha256') or ''
        selection = cycle.read_json(root / 'run/g2-runtime/current.json')
        if (not browser.get('buildId') or len(jar_sha) != 64
                or selection.get('id') != 'boot-' + jar_sha[:20]):
            return False
        if (selection.get('pid') != rollout.get('pid')
                and not restarted_main_matches(root, selection, build, browser)):
            return False
    return verified_attempt_release(root, target, pending, build, browser, rollout)


def committed_main_attempt(root, pending, attempt_dir):
    runtime = root / 'run/g2-runtime'
    build = cycle.read_json(attempt_dir / 'build.json')
    selection = cycle.read_json(runtime / 'current.json')
    if not build.get('startedAt') or build['startedAt'] != selection.get('vibeBuildStartedAt'):
        return False
    proof = selection.get('promotionProof') or {}
    if proof:
        return verified_attempt_release(root, 'main', pending, build, proof.get('browserVerify') or {}, proof)
    manager = cycle.read_json(runtime / 'last-result.json')
    result = manager.get('result') or {}
    if (manager.get('action') != 'promote' or manager.get('status') != 'PASS'
            or result.get('promoted') is not True or result.get('pid') != selection.get('pid')
            or result.get('release') != selection.get('id')):
        return False
    return verified_attempt_release(root, 'main', pending, build, result.get('browserVerify') or {}, result)


def interrupted_receipt_terminal_failure(saved):
    steps = saved.get('steps') if isinstance(saved.get('steps'), list) else []
    for row in steps:
        if not isinstance(row, dict) or row.get('status') != 'FAIL':
            continue
        if row.get('name') == 'cycle' and row.get('reason') == 'cycle-interrupted':
            continue
        reason = row.get('reason') or str(row.get('name') or 'central-step') + '-failed'
        return {**saved, 'classification': reason}
    return None


def interrupted_attempt(root, target, pending):
    attempt_id = pending.get('id', '') if isinstance(pending, dict) else ''
    if (not isinstance(attempt_id, str) or not attempt_id.startswith('refresh-')
            or not refresh.ID.fullmatch(attempt_id.removeprefix('refresh-'))):
        return 'WAITING_FOR_CYCLE_RECOVERY', None
    path = root / 'var/chat-vibe-refresh/cycles' / attempt_id / 'receipt.json'
    saved = cycle.read_json(path)
    readable = isinstance(saved, dict) and bool(saved)
    damaged = path.exists() and not readable
    if readable and (saved.get('schema'), saved.get('cycleId'), saved.get('target'),
                     saved.get('mode'), saved.get('expectedPackagedSha'), saved.get('staticOverlay')) != (
                         cycle.SCHEMA, attempt_id, target, 'full', pending.get('sourceSha256'),
                         pending.get('staticOverlay')):
        return 'WAITING_FOR_CYCLE_RECOVERY', None
    if not readable:
        saved = {}
    if saved.get('verdict') in ('FAIL', 'PARTIAL') and saved.get('classification') != 'cycle-interrupted':
        return None, saved
    if saved.get('verdict') == 'FAIL' and saved.get('classification') == 'cycle-interrupted':
        terminal = interrupted_receipt_terminal_failure(saved)
        if terminal is not None:
            return None, terminal
    if saved.get('verdict') == 'PASS' and verified_attempt(root, target, pending, saved, path):
        return None, saved
    if saved and (saved.get('verdict') != 'FAIL' or saved.get('classification') != 'cycle-interrupted'):
        return 'WAITING_FOR_CYCLE_RECOVERY', None
    if target == 'main' and committed_main_attempt(root, pending, path.parent):
        return None, {'verdict': 'PASS', 'recoveredRuntimeCommit': True}
    if damaged:
        return 'WAITING_FOR_CYCLE_RECOVERY', None
    # The managed operation lock and selection fence a child that survived the worker.
    idle = main_port_available(root) if target == 'main' else runtime_status(root) is not None
    if not idle or selected_release(root, target) != pending.get('release'):
        return 'WAITING_FOR_CYCLE_RECOVERY', None
    return None, None


def queue_audited(state_path, task, sha, manifest, incumbent, not_before, model, lease_ids, ticket=None):
    moment = datetime.fromisoformat(not_before)
    if (not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', task)
            or not all(re.fullmatch(r'[0-9a-f]{64}', value) for value in (sha, manifest, incumbent))
            or (ticket is not None and not coordinator.ID_RE.fullmatch(ticket))
            or sha == incumbent or moment.utcoffset() is None
            or not re.fullmatch(r'chatgpt-oauth:[A-Za-z0-9._-]{1,96}', model)
            or len(lease_ids) > lease_flow.MAX_TARGETS
            or len(set(lease_ids)) != len(lease_ids)
            or any(not re.fullmatch(r'[0-9a-f]{32}', value) for value in lease_ids)):
        raise ValueError('invalid-pinned-release')
    state = refresh.read(state_path)
    existing = state.get('pinnedRelease')
    if state['target'] != 'main' or state.get('pendingAttempt') or (
            existing and existing['phase'] != 'passed'):
        raise RuntimeError('main-release-intent-already-active')
    pin = {'phase': 'queued', 'task': task, 'sha256': sha, 'manifestSha256': manifest,
           'incumbentSha256': incumbent,
           'notBeforeEpoch': moment.timestamp(), 'model': model, 'leaseIds': sorted(lease_ids)}
    if ticket is not None:
        pin['ticket'] = ticket
    state['pinnedRelease'] = pin
    refresh.save(state_path, state)
    return {'status': 'PINNED_QUEUED', **pin}


def disarm_audited(state_path, candidate):
    state = refresh.read(state_path)
    pin = state.get('pinnedRelease')
    if not pin or pin['task'] != candidate or pin['phase'] not in ('queued', 'failed'):
        raise RuntimeError('no-matching-clearable-release-intent')
    del state['pinnedRelease']
    refresh.save(state_path, state)
    return {'status': 'PINNED_DISARMED', 'task': candidate}


def pinned_config(root, pin, cycle_id):
    args = ['--root', str(root), '--target', 'main', '--role', 'coordinator',
            '--audited-candidate', pin['task'], '--expected-jar-sha256', pin['sha256'],
            '--expected-manifest-sha256', pin['manifestSha256'],
            '--expected-incumbent-sha256', pin['incumbentSha256'],
            '--trace-live-model', pin['model'], '--cycle-id', cycle_id]
    if 'ticket' in pin:
        args.extend(['--ticket', pin['ticket']])
    return cycle.build_config(cycle.validated_args(cycle.build_parser(), args))


def pinned_preflight(cfg):
    runtime = cfg['root'] / 'run/g2-runtime'
    if (runtime / 'access-boundary.json').exists():
        return 'access-boundary'
    sha = cfg['expected_incumbent_sha256']
    selected = refresh.read(runtime / 'current.json')
    expected = runtime / 'releases' / ('boot-' + sha[:20])
    if (selected.get('inputKind') != 'verified-boot-jar'
            or Path(selected.get('release', '')).resolve() != expected
            or cycle.sha256_file(expected / 'app.jar') != sha):
        return 'unexpected-incumbent-archive'
    context = {'cfg': cfg, 'steps': [], 'classification': None}
    try:
        build = cycle.audited_candidate(context, 'preflight')
    except cycle.CycleAbort:
        return 'audited-candidate-evidence-invalid'
    if cycle.sha256_file(Path(build['jar']).with_name('manifest.json')) != cfg['expected_manifest_sha256']:
        return 'unexpected-candidate-manifest'
    return None


def pinned_regression(root, pin, output):
    policy = [cycle.PY, '-B', root / 'scripts/test_model_policy.py']
    budget = cycle.run_proc([*policy, 'budget', '--run', pin['cycleId']], 20, root)
    verdict = cycle.run_proc([*policy, 'resolve', '--purpose', 'regression',
                              '--base', 'https://abandonwareai.kro.kr', '--run', pin['cycleId']], 30, root)
    if (budget['exit'] or verdict['exit'] or cycle.json_body(budget['stdout']).get('remaining', 0) < 17
            or cycle.json_body(verdict['stdout']).get('selected') != pin['model']):
        return 'MODEL_POLICY_HOLD'
    cycle.run_proc(['node', root / 'scripts/chat_public_browser_verify.mjs', '--pinned-regression',
                    pin['buildId'], pin['model'], pin['cycleId'], output], 2100, root)
    return None


def pinned_browser_tick(root, state_path, state, result):
    pin = state['pinnedRelease']
    output = root / 'var/chat-browser-verify' / pin['cycleId'] / 'regression.json'
    result = {**result, 'cycleId': pin['cycleId'], 'browserReceipt': str(output)}
    if pin['phase'] == 'browser-ready':
        pin['phase'] = 'browser-started'
        refresh.save(state_path, state)
        if reason := pinned_regression(root, pin, output):
            pin.update(phase='passed', browserOutcome=reason)
            refresh.save(state_path, state)
            return {**result, 'status': 'PINNED_BROWSER_PARTIAL', 'reason': reason}
    if not output.is_file():
        return {**result, 'status': 'PINNED_WAITING_FOR_BROWSER_RECEIPT'}
    receipt = refresh.read(output)
    if (receipt.get('schema') != 'awx.chat-pinned-regression.v1' or receipt.get('cycle') != pin['cycleId']
            or receipt.get('build') != pin['buildId'] or receipt.get('model') != pin['model']
            or receipt.get('status') == 'STARTED'):
        return {**result, 'status': 'PINNED_WAITING_FOR_BROWSER_RECEIPT'}
    counts = {'cases': len(receipt.get('cases', [])), 'passed': 0, 'generations': 0}
    for row in receipt.get('cases', []):
        counts['passed'] += row.get('status') == 'PASS'
        counts['generations'] += sum(bool(row.get(arm, {}).get('attempted')) for arm in ('sync', 'sse'))
    passed = receipt.get('status') == 'PASS' and counts == {'cases': 7, 'passed': 7, 'generations': 14}
    pin.update(phase='passed', browserOutcome=receipt.get('status'), browserCounts=counts)
    refresh.save(state_path, state)
    for row in receipt.get('cases', []):
        for arm in ('sync', 'sse'):
            observation = row.get(arm, {})
            if observation.get('attempted'):
                cycle.run_proc([cycle.PY, '-B', root / 'scripts/test_model_policy.py', 'record',
                                '--agent', 'chat-pinned-verifier', '--purpose', 'regression',
                                '--run', pin['cycleId'], '--model', pin['model'],
                                '--code', str(observation.get('http', 'error'))], 10, root)
    return {**result, 'status': 'PINNED_BROWSER_PASS' if passed else 'PINNED_BROWSER_PARTIAL',
            'reason': pin['browserOutcome'], **counts}


def pinned_tick(root, state_path, state, now):
    pin = state['pinnedRelease']
    result = {'target': 'main', 'task': pin['task'], 'jarSha256': pin['sha256']}
    if pin['phase'] == 'failed':
        return {**result, 'status': 'PINNED_FAILED', 'reason': pin['reason'], 'cycleId': pin.get('cycleId')}
    if pin['phase'] in ('browser-ready', 'browser-started'):
        return pinned_browser_tick(root, state_path, state, result)
    if now < pin['notBeforeEpoch']:
        return {**result, 'status': 'PINNED_NOT_BEFORE', 'notBeforeEpoch': pin['notBeforeEpoch']}
    if pin['phase'] == 'queued':
        cfg = pinned_config(root, pin, 'pinned-' + uuid.uuid4().hex)
        if reason := pinned_preflight(cfg):
            pin.update(phase='failed', reason=reason)
            refresh.save(state_path, state)
            return {**result, 'status': 'PINNED_FAILED', 'reason': reason}
        if pin['leaseIds'] and (remaining := reclaim_for_rollout(root, pin['leaseIds'])):
            return {**result, 'status': 'PINNED_WAITING_FOR_LEASES', 'remainingLeaseIds': remaining}
        pin['phase'] = 'started'
        pin['cycleId'] = cfg['cycle_id']
        refresh.save(state_path, state)
        cycle.run_cycle(cfg)
    receipt_path = root / 'var/chat-vibe-refresh/cycles' / pin['cycleId'] / 'receipt.json'
    result['cycleId'] = pin['cycleId']
    if not receipt_path.is_file():
        return {**result, 'status': 'PINNED_WAITING_FOR_RECEIPT'}
    result['receipt'] = str(receipt_path)
    saved = refresh.read(receipt_path)
    if (saved.get('schema') != cycle.SCHEMA or saved.get('cycleId') != pin['cycleId']
            or saved.get('target') != 'main'):
        return {**result, 'status': 'PINNED_WAITING_FOR_RECEIPT'}
    proof = saved.get('browser') or {}
    build = saved.get('build') or {}
    rollout = saved.get('rollout') or {}
    classification = saved.get('classification')
    resolved = saved.get('verifyQueueResolved') or {}
    ticket_pass = ('ticket' not in pin or (resolved.get('verdict') == 'verified'
                   and resolved.get('resolvedIds') == [pin['ticket']]))
    if (ticket_pass and saved.get('verdict') == 'PASS' and proof.get('verdict') == 'PASS'
            and build.get('sha256') == proof.get('jarSha256') == pin['sha256']
            and build.get('handoff') == pin['task'] and build.get('buildId')
            and build['buildId'] == proof.get('buildId')
            and rollout.get('release') == 'boot-' + pin['sha256'][:20]
            and rollout.get('artifactMatch') == 'same-jar'):
        pin.update(phase='browser-ready', buildId=build['buildId'])
        outcome = 'PINNED_PROMOTED'
    elif (saved.get('verdict') == 'FAIL' and saved.get('rollout') is None
            and classification in ('active-writer', 'authority-denied:port-auth-held')
            and any(step['name'] in ('writer-check', 'authority') and step['status'] == 'FAIL'
                    and step.get('reason') == classification for step in saved['steps'])
            and not any(step['name'] in ('rollout', 'candidate', 'browser', 'health')
                        for step in saved['steps'])):
        outcome = ('PINNED_WAITING_FOR_LEASES' if classification == 'active-writer'
                   else 'PINNED_WAITING_FOR_AUTHORITY')
        pin['phase'] = 'queued'
        pin.pop('cycleId')
    elif (saved.get('verdict') == 'FAIL' and saved.get('rollout') is None
            and classification == 'manual-stop-active'
            and any(step['name'] == 'rollout' and step['status'] == 'FAIL'
                    and step.get('reason') == classification for step in saved['steps'])):
        pin['phase'] = 'queued'
        pin.pop('cycleId')
        outcome = 'WAITING_FOR_MANUAL_START'
    else:
        pin['phase'] = 'failed'
        pin['reason'] = saved.get('classification') or 'unverified-rollout'
        result['reason'] = pin['reason']
        outcome = 'PINNED_FAILED'
    refresh.save(state_path, state)
    return {**result, 'status': outcome}


def retain_source_completion_while_pinned(root, state_path, state, now):
    try:
        baseline = state['baseline']
        cutoff = max(state['installedAt'], int(now) - 3 * 24 * 3600)
        current = digests(source_snapshot(root))
        changed = {name for name in current.keys() | baseline.keys() if current.get(name) != baseline.get(name)}
        cached_source_completion(root, state, state_path, changed, current, cutoff, now)
    except (KeyError, OSError, ValueError, RuntimeError):
        return False
    return True


def static_intent(root, state, current, changed, eligible, control, exact, *, blocked=None):
    if control['portAuth'] or (root / 'run/g2-runtime/access-boundary.json').exists():
        return None
    paths = sorted(name for name in changed & (eligible | exact.keys()) if static.STYLESHEET.fullmatch(name)
                   and state['baseline'].get(name) and current.get(name))
    if not paths or not (incumbent := static.incumbent(root)):
        return None
    failures = state.get('staticFailures', {})
    for name in paths:
        intent = {'path': name, 'before': state['baseline'][name], 'after': current[name],
                  'baseJarSha256': incumbent[0]}
        ticket = exact.get(name)
        if ticket is not None:
            try:
                intent = static.ticket_intent(root, ticket, incumbent[0])
            except (OSError, ValueError, RuntimeError, BadZipFile) as error:
                if blocked is not None:
                    blocked.update(status='WAITING_FOR_DESIGN_EVIDENCE',
                                   reason=str(error) if isinstance(error, static.StaticReleaseError)
                                   else 'static-overlay-incumbent-unavailable')
                continue
        prior = failures.get(name, {})
        if prior.get('intent') == intent and prior.get('reason') not in STATIC_DEFERRED:
            if blocked is not None:
                blocked.update(status='FAILED_SNAPSHOT', reason=prior.get('reason'))
            continue
        context = {'cfg': {'static_overlay': intent}}
        if (not any(cycle.conflicting_writer(context, claim) for claim in control['claims'])
                and not lease_blocks(root, set(static.postimages(intent)), context=context)):
            return intent, [ticket['id']] if ticket is not None else []
    return None


def style_tickets(queue, current):
    """Select complete, unambiguous overlays and reserve ticket members from journal fallback."""
    candidates, reserved, required, paired_styles = [], set(), set(), set()
    paths, ids = Counter(), Counter()
    for ticket in queue:
        if ticket.get('state') != 'pending':
            continue
        ticket_id = ticket.get('id')
        if isinstance(ticket_id, str):
            ids[ticket_id] += 1
        if not coordinator.has_completed_edit_binding(ticket):
            continue
        images = ticket.get('postimages')
        images = images if isinstance(images, dict) else {}
        scope = set(images)
        declared = ticket.get('paths')
        if isinstance(declared, list):
            scope.update(name for name in declared if isinstance(name, str))
        names = scope - {static.INTRO}
        styles = {name for name in names if isinstance(name, str) and static.STYLESHEET.fullmatch(name)}
        reserved.update(styles)
        if len(styles) != 1 or names != styles:
            continue
        name, = styles
        if static.INTRO in scope:
            required.update(scope)
            if name not in images or current.get(name) == images[name]:
                paired_styles.add(name)
        if (not isinstance(ticket_id, str) or not coordinator.ID_RE.fullmatch(ticket_id)
                or scope != images.keys()
                or ('paths' in ticket and ticket['paths'] != sorted(images))
                or not all(isinstance(sha, str) and static.SHA.fullmatch(sha) and current.get(name) == sha
                           for name, sha in images.items())):
            continue
        candidates.append((name, ticket))
        paths.update(images.keys())
    exact = {}
    for name, ticket in candidates:
        images = ticket['postimages']
        if (ids[ticket['id']] == 1 and all(paths[path] == 1 for path in images)
                and (static.INTRO in images or name not in paired_styles)):
            exact[name] = ticket
        else:
            required.update(images)
    return exact, reserved, required


def failed_pair_paths(state, current):
    paths = set()
    for failure in state.get('staticFailures', {}).values():
        intent = failure.get('intent', {})
        if 'introSha256' in intent:
            images = static.postimages(intent)
            if all(current.get(name) == sha for name, sha in images.items()):
                paths.update(images)
    return paths


def start_static(root, state_path, state, intent, tickets, retried=False):
    snapshot = static.postimages(intent)
    signature = snapshot_digest(snapshot)
    attempt_id = 'refresh-' + str(uuid.uuid4())
    release = selected_release(root, 'main')
    state['pendingAttempt'] = {'id': attempt_id, 'sourceSha256': signature, 'snapshot': snapshot,
                               'release': release, 'retried': retried, 'staticOverlay': intent,
                               'staticTickets': tickets}
    refresh.save(state_path, state)
    outcome = deploy(root, 'main', signature, tickets, attempt_id, static_overlay=intent)
    return {'status': 'SELECTIVE_CYCLE_FINISHED', 'target': 'main', 'cycleId': attempt_id,
            'path': intent['path'], 'cycleReceipt': outcome.get('receiptPath'),
            'cycleVerdict': outcome.get('verdict'), 'reason': outcome.get('classification')}


def adopt_static(state, snapshot, current, journal_coverage):
    state['baseline'].update(snapshot)
    completed = state.setdefault('completedImages', {})
    for name, after in snapshot.items():
        state.get('staticFailures', {}).pop(name, None)
        completed.pop(name, None)
        if name in journal_coverage and current.get(name) != after:
            completed[name] = [after, current.get(name)]


def filter_recovered_static_tickets(state_path, state, queue):
    recovered = state.get('recoveredStaticTickets', {})
    if not recovered:
        return queue, 0
    held, remaining = {}, []
    for ticket in queue:
        ticket_id = ticket.get('id')
        record = recovered.get(ticket_id)
        if (record and ticket.get('state') == 'pending' and ticket.get('postimages') == record['snapshot']
                and coordinator.has_completed_edit_binding(ticket)):
            held[ticket_id] = record
        else:
            remaining.append(ticket)
    if held != recovered:
        state['recoveredStaticTickets'] = held
        refresh.save(state_path, state)
    return remaining, len(queue) - len(remaining)


def finish_static(root, state_path, state, pending, current, journal_coverage, outcome):
    intent = pending['staticOverlay']
    static.validate_intent(intent)
    name, snapshot = intent['path'], static.postimages(intent)
    if pending.get('snapshot') != snapshot or pending.get('sourceSha256') != snapshot_digest(snapshot):
        raise ValueError('invalid-static-pending-snapshot')
    report = {'target': 'main', 'cycleId': pending['id'], 'path': name,
              'cycleReceipt': (outcome or {}).get('receiptPath')}
    state.pop('pendingAttempt')
    if outcome and outcome['verdict'] == 'PASS':
        adopt_static(state, snapshot, current, journal_coverage)
        if outcome.get('recoveredRuntimeCommit'):
            # The live commit is proven, but only the coordinator can resolve its ticket.
            for ticket_id in pending.get('staticTickets', []):
                state.setdefault('recoveredStaticTickets', {})[ticket_id] = {
                    'cycleId': pending['id'], 'snapshot': snapshot}
        refresh.save(state_path, state)
        return {**report, 'status': 'SELECTIVE_PASS',
                'recoveredRuntimeCommit': outcome.get('recoveredRuntimeCommit', False)}
    reason = (outcome or {}).get('classification') or 'selective-cycle-interrupted'
    if reason in STATIC_DEFERRED or any(current.get(path) != sha for path, sha in snapshot.items()):
        refresh.save(state_path, state)
        return {**report, 'status': 'SELECTIVE_DEFERRED', 'reason': reason}
    if reason in ('operation-busy', 'selective-cycle-interrupted') and not pending.get('retried'):
        control = coordinator.read_status(coordinator.Store(root / 'var/central-coord'))
        exact, reserved, _ = style_tickets(control['verifyQueue'], current)
        tickets = pending.get('staticTickets', [])
        if static_intent(root, state, current, set(snapshot), journal_coverage - reserved,
                         control, exact) == (intent, tickets):
            return start_static(root, state_path, state, intent, retried=True, tickets=tickets)
        refresh.save(state_path, state)
        return {**report, 'status': 'SELECTIVE_DEFERRED', 'reason': reason}
    state.setdefault('staticFailures', {})[name] = {'intent': intent, 'reason': reason,
                                                     'cycleId': pending['id']}
    refresh.save(state_path, state)
    return {**report, 'status': 'SELECTIVE_FAIL', 'reason': reason}


def tick(root, state_path, now, browser_verify_flag=None):
    state = refresh.read(state_path)
    if state['target'] == 'main' and is_manual_stop_active(root):
        return {'status': 'WAITING_FOR_MANUAL_START', 'target': 'main'}
    if state['target'] == 'main' and state.get('pinnedRelease', {}).get('phase') not in (None, 'passed', 'failed'):
        retained = retain_source_completion_while_pinned(root, state_path, state, now)
        result = pinned_tick(root, state_path, state, now)
        if not retained:
            result['sourceCompletionCache'] = 'UNAVAILABLE'
        return result
    verify = state.get('browserVerify', False) if browser_verify_flag is None else browser_verify_flag
    target = state['target']
    snapshot = source_snapshot(root)
    current, baseline = digests(snapshot), state['baseline']
    signature = snapshot_digest(current)
    changed = {name for name in current.keys() | baseline.keys() if current.get(name) != baseline.get(name)}
    cutoff = max(state['installedAt'], int(now) - 3 * 24 * 3600)
    pending = state.get('pendingAttempt')
    proof_paths = changed
    previous_snapshot = pending.get('snapshot') if isinstance(pending, dict) else None
    if isinstance(previous_snapshot, dict) and snapshot_digest(previous_snapshot) == pending.get('sourceSha256'):
        paths = previous_snapshot.keys() if pending.get('staticOverlay') else current.keys() | previous_snapshot.keys()
        proof_paths = changed | {name for name in paths
                                 if current.get(name) != previous_snapshot.get(name)}
    journal_coverage = cached_source_completion(root, state, state_path, proof_paths, current, cutoff, now)
    outcome = None
    if pending:
        waiting, outcome = interrupted_attempt(root, target, pending)
        if waiting:
            return {'status': waiting, 'target': target,
                    'cycleId': pending.get('id') if isinstance(pending, dict) else None}
        if pending.get('staticOverlay'):
            return finish_static(root, state_path, state, pending, current, journal_coverage, outcome)
        if outcome and outcome['verdict'] == 'PASS':
            adopted = pending['snapshot']
            retained = {name: [adopted.get(name), current.get(name)] for name in journal_coverage
                        if adopted.get(name) != current.get(name)}
            state.update(baseline=adopted, lastAttempt=None, busyRetry=None, completedImages=retained)
            state.pop('pendingAttempt')
            refresh.save(state_path, {**state, 'browserVerify': True} if verify else state)
            status = 'SYNCHRONIZED_FROM_RUNTIME_COMMIT' if outcome.get('recoveredRuntimeCommit') else 'SYNCHRONIZED_FROM_CYCLE'
            return {'status': status, 'target': target, 'cycleId': pending['id']}
        if pending['sourceSha256'] != signature:
            state.pop('pendingAttempt')
            refresh.save(state_path, state)
            pending, outcome = None, None
    control = coordinator.read_status(coordinator.Store(root / 'var/central-coord'))
    queue = control['verifyQueue']
    recovery_holds = 0
    if target == 'main':
        queue, recovery_holds = filter_recovered_static_tickets(state_path, state, queue)
    covered, tickets = target_ticket_coverage(target, queue, changed, current)
    remaining = changed - covered - journal_coverage
    queued = {'target': target, 'sourceSha256': signature, 'changedFiles': len(changed),
              'verifiedFiles': len(changed) - len(remaining), 'matchingQueueTickets': len(tickets)}
    verify_pending = control['counts']['verifyPending'] - recovery_holds if target == 'main' else 0
    if not changed and not tickets and not pending:
        if verify_pending:
            return {'status': 'WAITING_FOR_TICKET_COMPLETION_EVIDENCE', 'target': target}
        if recovery_holds:
            return {'status': 'WAITING_FOR_STATIC_TICKET_RESOLUTION', 'target': target,
                    'heldTickets': recovery_holds}
        return {'status': 'NO_CHANGE', 'target': target}
    adopted = {}
    synced_cycle = synchronized_from_cycle(root, target, current, changed=changed, baseline=baseline, adopted=adopted)
    if adopted:
        adopt_static(state, adopted, current, journal_coverage)
        refresh.save(state_path, state)
        return {'status': 'SYNCHRONIZED_FROM_CYCLE', 'target': target,
                'cycleId': synced_cycle, 'changedFiles': len(adopted)}
    source_claims = any(cycle.conflicting_writer({}, claim) for claim in control['claims'])
    if changed and synced_cycle and not tickets and not verify_pending and not source_claims \
            and not control['portAuth'] and not lease_blocks(root, {name.lower() for name in changed}):
        state.update(baseline=current, lastAttempt=None, busyRetry=None, completedImages={})
        state.pop('pendingAttempt', None)
        refresh.save(state_path, {**state, 'browserVerify': True} if verify else state)
        return {'status': 'SYNCHRONIZED_FROM_CYCLE', 'target': target,
                'cycleId': synced_cycle, 'changedFiles': len(changed)}
    lease_summary = {}
    lease_blocked = lease_blocks(root, {name.lower() for name in changed}, recover=True,
                                 summary=lease_summary)
    source_blocked = source_claims or lease_blocked
    style_only = len(changed) == 1 and static.STYLESHEET.fullmatch(next(iter(changed)))
    design_required = False
    if target == 'main' and not pending:
        exact, reserved, required = style_tickets(queue, current)
        failed_paths = failed_pair_paths(state, current)
        design_required = bool(changed & (required | failed_paths))
        if design_required or style_only or source_blocked or remaining or signature == state.get('lastAttempt'):
            blocked = {}
            selection = static_intent(root, state, current, changed, journal_coverage - reserved - failed_paths,
                                      control, exact, blocked=blocked)
            if selection:
                intent, static_ids = selection
                return start_static(root, state_path, state, intent, tickets=static_ids)
            if (design_required or style_only) and blocked:
                return {**queued, **blocked}
    if source_blocked:
        return {**queued, 'status': 'WAITING_FOR_SOURCE_LEASE', 'blockerSummary': lease_summary}
    if control['portAuth']:
        return {**queued, 'status': 'WAITING_FOR_PORT_AUTHORITY'}
    if design_required:
        return {**queued, 'status': 'WAITING_FOR_DESIGN_EVIDENCE', 'reason': 'static-overlay-ticket-unavailable'}
    if remaining:
        return {**queued, 'status': 'WAITING_FOR_CODEX_COMPLETION', 'pendingFiles': len(remaining)}
    boundary = 'access-boundary.json' if target == 'main' else 'local-access-boundary.json'
    if (root / 'run/g2-runtime' / boundary).exists():
        return {'status': 'ACCESS_BOUNDARY', 'target': target}
    if (not pending and state.get('busyRetry') == signature and not state.get('lastAttempt')
            and runtime_status(root) is None):
        return {'status': 'WAITING_FOR_RUNTIME_LOCK', 'target': target, 'sourceSha256': signature}
    waiting_on_incumbent = state.get('blockedIncumbent')
    incumbent_changed = waiting_on_incumbent and waiting_on_incumbent != incumbent_identity(root)
    if signature == state.get('lastAttempt') and not incumbent_changed:
        if not state.get('blockedPortOwner'):
            return {'status': 'FAILED_SNAPSHOT', 'target': target, 'sourceSha256': signature}
        if not main_port_available(root):
            return {'status': 'WAITING_FOR_RUNTIME_OWNER', 'target': target, 'sourceSha256': signature}

    report = {'target': target, 'sourceSha256': signature, 'changedFiles': len(changed)}
    retry = False
    if pending and outcome is None:
        if pending.get('retried'):
            return {**report, 'status': 'INTERRUPTED_SNAPSHOT_RETRY_EXHAUSTED', 'cycleId': pending['id']}
        retry = True
    if outcome is None:
        attempt_id = 'refresh-' + str(uuid.uuid4())
        state['pendingAttempt'] = {'id': attempt_id, 'sourceSha256': signature,
                                   'snapshot': current, 'release': selected_release(root, target), 'retried': retry}
        state.pop('lastAttempt', None)
        refresh.save(state_path, state)
        outcome = deploy(root, target, signature, tickets, attempt_id)
    state.pop('pendingAttempt', None)
    state['lastAttempt'] = signature
    state.pop('blockedIncumbent', None)
    state.pop('blockedPortOwner', None)
    report['cycleReceipt'] = outcome.get('receiptPath')
    if outcome.get('verdict') != 'PASS':
        reason = outcome.get('classification') or 'central-deployment-incomplete'
        if reason == 'graceful-shutdown-unavailable':
            state['blockedIncumbent'] = incumbent_identity(root)
            refresh.save(state_path, state)
        if target == 'main' and reason in ('foreign-pid', 'runtime-recovery-pending'):
            state['blockedPortOwner'] = True
            refresh.save(state_path, state)
        if reason == 'manual-stop-active':
            state['lastAttempt'] = None
            refresh.save(state_path, state)
            return {**report, 'status': 'WAITING_FOR_MANUAL_START', 'reason': reason}
        if reason in ('active-writer', 'source-changed-before-build', 'source-changed-during-build',
                      'authority-denied:port-auth-held'):
            state['lastAttempt'] = None
            refresh.save(state_path, state)
            status = 'WAITING_FOR_SOURCE_LEASE' if reason == 'active-writer' else 'DEPLOYMENT_DEFERRED'
            return {**report, 'status': status, 'reason': reason}
        if reason == 'operation-busy' and state.get('busyRetry') != signature:
            state['busyRetry'] = signature
            state.pop('lastAttempt')
            refresh.save(state_path, state)
            return {**report, 'status': 'WAITING_FOR_RUNTIME_LOCK'}
        refresh.save(state_path, state)
        return {**report, 'status': 'FAIL', 'reason': reason}
    state.update(baseline=current, lastAttempt=None, busyRetry=None, completedImages={})
    refresh.save(state_path, {**state, 'browserVerify': True} if verify else state)
    if verify:
        report['browserVerify'] = outcome.get('browser')
    return {**report, 'status': 'PASS', 'build': outcome.get('build'), 'runtime': outcome.get('rollout')}


@contextmanager
def tick_lock(path):
    import msvcrt
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as stream:
        if not stream.tell():
            stream.write(b'0')
            stream.flush()
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest='action', required=True)
    init = actions.add_parser('initialize')
    init.add_argument('--target', choices=('dev', 'main'), required=True)
    actions.add_parser('initialize-dev',
                       help='initialize the optional independent local 18190 dev baseline')
    actions.add_parser('tick', help='refresh the DEV baseline only').add_argument('--with-browser-verify', action='store_true',
                                            help='include the central browser proof summary in the worker receipt')
    pin = actions.add_parser('queue-audited', help='resume one pinned main JAR through the existing tick')
    for option in ('candidate', 'sha256', 'manifest-sha256', 'incumbent-sha256', 'not-before', 'model'):
        pin.add_argument('--' + option, required=True)
    pin.add_argument('--ticket', help='one completed Java ticket bound to this candidate')
    pin.add_argument('--reclaim-lease', action='append', default=[])
    actions.add_parser('disarm-audited').add_argument('--candidate', required=True)
    wake = actions.add_parser('wake')
    wake.add_argument('session')
    wake.add_argument('turn')
    args = cli.parse_args()
    if args.action == 'wake':
        if not all(refresh.ID.fullmatch(value) for value in (args.session, args.turn)):
            cli.error('invalid-wake-turn')
        marker = refresh.STATE / args.session / (args.turn + '.wake.json')
        try:
            dev = scheduled_dev_state(STATE)
            result = (wake_after_turn(refresh.ROOT, dev, args.session, args.turn) if dev else
                      {'status': 'DEV_BASELINE_UNAVAILABLE', 'target': 'dev'})
        except (KeyError, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            result = {'status': 'WAKE_FAILED', 'reason': type(error).__name__}
        refresh.save(marker, {**result, 'checkedAtEpoch': time.time()})
        print(json.dumps(result))
        return int(result['status'] == 'WAKE_FAILED')
    with tick_lock(STATE.with_name('tick.lock')) as acquired:
        if not acquired:
            return 0
        if args.action == 'initialize':
            result = initialize(refresh.ROOT, STATE, args.target, time.time(), check_writers=True)
        elif args.action == 'initialize-dev':
            result = initialize_independent_dev(refresh.ROOT, STATE, time.time(), check_writers=True)
        elif args.action == 'queue-audited':
            result = queue_audited(STATE, args.candidate, args.sha256, args.manifest_sha256,
                                   args.incumbent_sha256, args.not_before, args.model, args.reclaim_lease, args.ticket)
        elif args.action == 'disarm-audited':
            result = disarm_audited(STATE, args.candidate)
        else:
            result = scheduled_dev_tick(refresh.ROOT, STATE, time.time(),
                                        browser_verify_flag=args.with_browser_verify or None)
    # Publish after releasing tick.lock. A windowed venv can have an actual
    # console whose selection pauses writes indefinitely. Keep CLI/piped JSON.
    if sys.stdout is not None and not (
            args.action == 'tick' and Path(sys.executable).name.lower() == 'pythonw.exe' and sys.stdout.isatty()):
        print(json.dumps(result))
    if args.action == 'tick':
        return int(result['status'] in TERMINAL_FAILURES or result['status'] == 'DEV_BASELINE_UNAVAILABLE')
    return int(result['status'] == 'FAIL')


if __name__ == '__main__':
    raise SystemExit(main())
