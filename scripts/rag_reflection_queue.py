#!/usr/bin/env python3
"""Persist coalesced RAG edit batches with atomic, exclusive state transitions."""

import argparse
import errno
import json
import os
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

# Keep script and module entry points compatible with the policy's sibling imports.
if __package__ and str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from rag_restart_policy import ESCALATION, MAX_ATTEMPTS, MAX_WAIT_SEC, ROOT, retry_exhausted, utc

SCHEMA = 'awx.rag_reflection_queue.v1'
DEBOUNCE_SEC = 15
MAX_DELAY_SEC = 90
WAITING = ('PENDING', 'BLOCKED')
REJUDGMENT_REQUIRED = 'REJUDGMENT_REQUIRED'

if os.name == 'nt':
    import msvcrt
else:
    import fcntl


@contextmanager
def queue_lock(path):
    # Keep a stable inode. The OS drops the lock if its owner exits.
    with path.open('a+b') as lock:
        deadline = time.monotonic() + 5
        while True:
            try:
                if os.name == 'nt':
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError('reflection-queue-lock-busy') from exc
                time.sleep(0.025)
        yield


def atomic_save(path, data):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix=path.name + '.', delete=False) as stream:
            tmp = Path(stream.name)
            json.dump(data, stream, ensure_ascii=True, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


class ReflectionQueue:
    def __init__(self, state_root=ROOT, *, target='main', debounce_sec=DEBOUNCE_SEC,
                 max_delay_sec=MAX_DELAY_SEC, max_wait_sec=MAX_WAIT_SEC, max_attempts=MAX_ATTEMPTS):
        self.directory = Path(state_root) / 'var/rag-launcher'
        self.path = self.directory / 'reflection-queue.json'
        self.lock = self.directory / 'reflection-queue.lock'
        self.target = target
        self.debounce_sec = debounce_sec
        self.max_delay_sec = min(max_delay_sec, MAX_DELAY_SEC)
        self.max_wait_sec = max_wait_sec
        self.max_attempts = max_attempts

    def status(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            return {'schemaVersion': SCHEMA, 'batches': []}
        if not isinstance(data, dict) or data.get('schemaVersion') != SCHEMA \
                or not isinstance(data.get('batches'), list):
            raise ValueError('reflection-queue-invalid')
        for batch in data['batches']:
            if batch['status'] == ESCALATION:
                batch['status'] = REJUDGMENT_REQUIRED
        return data

    def _update(self, change):
        self.directory.mkdir(parents=True, exist_ok=True)
        with queue_lock(self.lock):
            data = self.status()
            batch = change(data['batches'])
            if batch is not None:
                # The scanner consumes the head waiting per target. The active
                # reservation lives in batches and must not count as a second edit.
                heads = {}
                for row in data['batches']:
                    if row['status'] in WAITING:
                        heads.setdefault(row['target'], {'batchId': row['batchId'],
                                                         'target': row['target'], 'state': row['status']})
                data['queue'] = list(heads.values())
                atomic_save(self.path, data)
            return batch

    def _first_open(self, batches):
        return next((row for row in batches if row['target'] == self.target
                     and row['status'] != 'COMPLETED'), None)

    def peek(self):
        batch = self._first_open(self.status()['batches'])
        if batch is not None and batch['status'] == REJUDGMENT_REQUIRED:
            # The existing orchestrator uses peek() to dispatch on the policy code.
            return {**batch, 'status': ESCALATION}
        return batch

    @staticmethod
    def _path_fingerprints(batch):
        if 'pathFingerprints' in batch:
            return batch['pathFingerprints']
        if batch['eventCount'] == 1:
            return dict.fromkeys(batch['coalescedPaths'], batch['fingerprint'])
        return {}

    def enqueue(self, paths, agent_id, reason, fingerprint=None, now=None):
        paths = list(dict.fromkeys(paths))
        if not paths:
            raise ValueError('reflection-paths-required')
        stamp = utc(now).isoformat()

        def change(batches):
            batch = next((row for row in reversed(batches) if row['target'] == self.target
                          and row['status'] in WAITING and not row.get('reflectionPending')), None)
            outstanding = paths
            reserved = self._first_open(batches)
            if fingerprint is not None and reserved is not None and (
                    reserved['status'] == 'IN_PROGRESS'
                    or reserved['status'] in WAITING and reserved.get('reflectionPending')):
                reserved_fingerprints = self._path_fingerprints(reserved)
                waiting_paths = set(batch['coalescedPaths']) if batch else set()
                outstanding = [path for path in paths if path in waiting_paths
                               or reserved_fingerprints.get(path) != fingerprint]
                if not outstanding:
                    return reserved
            if batch is None:
                batch = {'batchId': uuid.uuid4().hex, 'target': self.target, 'status': 'PENDING',
                         'firstEnqueuedAtUtc': stamp, 'lastEnqueuedAtUtc': stamp,
                         'coalescedPaths': [], 'contributingAgents': [], 'eventCount': 0,
                         'firstBlockedAtUtc': None, 'attemptCount': 0, 'escalated': False,
                         'reasons': [], 'fingerprint': None}
                batches.append(batch)
            for key, items in (('contributingAgents', [agent_id]), ('reasons', [reason])):
                batch[key] = list(dict.fromkeys(batch[key] + items))
            versions = self._path_fingerprints(batch)
            if fingerprint is not None and all(versions.get(path) == fingerprint for path in outstanding):
                return batch
            versions.update(dict.fromkeys(outstanding, fingerprint))
            batch['pathFingerprints'] = versions
            batch['coalescedPaths'] = list(dict.fromkeys(batch['coalescedPaths'] + outstanding))
            batch['eventCount'] += 1
            if utc(stamp) >= utc(batch['lastEnqueuedAtUtc']):
                batch.update(lastEnqueuedAtUtc=stamp, fingerprint=fingerprint)
            return batch

        return self._update(change)

    def check_window(self, batch=None, now=None):
        batch = self.peek() if batch is None else batch
        reason = 'NO_PENDING_BATCH'
        if batch is not None and batch['status'] in WAITING:
            current = utc(now)
            if batch.get('reflectionPending'):
                reason = 'REFLECTION_VERIFICATION_PENDING'
            elif (current - utc(batch['firstEnqueuedAtUtc'])).total_seconds() >= self.max_delay_sec:
                reason = 'MAX_COALESCE_DELAY_REACHED'
            elif (current - utc(batch['lastEnqueuedAtUtc'])).total_seconds() >= self.debounce_sec:
                reason = 'DEBOUNCE_ELAPSED'
            else:
                reason = 'DEBOUNCING'
        return {'windowReady': reason not in ('NO_PENDING_BATCH', 'DEBOUNCING'), 'reason': reason}

    def mark_in_progress(self, batch_id, now=None, *, enforce_window=False):
        def change(batches):
            if any(row['status'] == 'IN_PROGRESS' for row in batches):
                return None
            batch = self._first_open(batches)
            if batch is None or batch['batchId'] != batch_id or batch['status'] not in WAITING:
                return None
            if enforce_window and not self.check_window(batch, now)['windowReady']:
                return None
            batch.update(status='IN_PROGRESS', startedAtUtc=utc(now).isoformat())
            return batch

        return self._update(change)

    def _merge_waiting_successor(self, batches, batch):
        # An edit arriving during a failed attempt still belongs to the next build.
        if batch.get('reflectionPending'):
            return
        for row in list(batches):
            if row is batch or row['target'] != self.target or row['status'] != 'PENDING':
                continue
            versions = self._path_fingerprints(batch)
            successor_versions = self._path_fingerprints(row)
            versions.update((path, successor_versions.get(path)) for path in row['coalescedPaths'])
            batch['pathFingerprints'] = versions
            if utc(row['lastEnqueuedAtUtc']) >= utc(batch['lastEnqueuedAtUtc']):
                batch.update(lastEnqueuedAtUtc=row['lastEnqueuedAtUtc'], fingerprint=row['fingerprint'])
            for key in ('coalescedPaths', 'contributingAgents', 'reasons'):
                batch[key] = list(dict.fromkeys(batch[key] + row[key]))
            batch['eventCount'] += row['eventCount']
            batches.remove(row)

    def mark_blocked(self, batch_id, blocker_state, blocker_reasons, now=None, *,
                     count_attempt=True, terminal=False, reflection_pending=None):
        def change(batches):
            batch = self._first_open(batches)
            if batch is None or batch['batchId'] != batch_id or batch['status'] not in (*WAITING, 'IN_PROGRESS'):
                return None
            if count_attempt:
                batch['firstBlockedAtUtc'] = batch['firstBlockedAtUtc'] or utc(now).isoformat()
                batch['attemptCount'] += 1
            escalated = not terminal and count_attempt and retry_exhausted(
                batch['attemptCount'], batch['firstBlockedAtUtc'], now,
                self.max_wait_sec, self.max_attempts)
            batch.update(status=REJUDGMENT_REQUIRED if escalated else 'HALTED' if terminal else 'BLOCKED',
                         blockerState=blocker_state, blockerReasons=list(blocker_reasons),
                         escalated=escalated, escalationCode=ESCALATION if escalated else None)
            if reflection_pending is not None:
                batch['reflectionPending'] = reflection_pending
            if batch['status'] == 'BLOCKED':
                self._merge_waiting_successor(batches, batch)
            return batch

        return self._update(change)

    def mark_completed(self, batch_id, now=None, *, result=None):
        def change(batches):
            batch = self._first_open(batches)
            if batch is None or batch['batchId'] != batch_id or batch['status'] != 'IN_PROGRESS':
                return None
            batch.update(status='COMPLETED', completedAtUtc=utc(now).isoformat(), result=result)
            batch.pop('reflectionPending', None)
            return batch

        return self._update(change)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('enqueue', 'status', 'peek', 'mark-in-progress',
                                           'mark-blocked', 'mark-completed', 'check-window'))
    parser.add_argument('--target', choices=('main', 'dev'), default='main')
    parser.add_argument('--state-root', type=Path, default=ROOT)
    parser.add_argument('--paths', nargs='+')
    parser.add_argument('--agent-id', default='local')
    parser.add_argument('--reason', action='append')
    parser.add_argument('--fingerprint')
    parser.add_argument('--batch-id')
    parser.add_argument('--blocker-state')
    parser.add_argument('--debounce-sec', type=int, default=DEBOUNCE_SEC)
    parser.add_argument('--max-delay-sec', type=int, default=MAX_DELAY_SEC)
    parser.add_argument('--max-wait-sec', type=int, default=MAX_WAIT_SEC)
    parser.add_argument('--max-attempts', type=int, default=MAX_ATTEMPTS)
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    if args.command.startswith('mark-') and not args.batch_id:
        parser.error('--batch-id is required')
    if args.command == 'mark-blocked' and not args.blocker_state:
        parser.error('--blocker-state is required')
    if args.command == 'enqueue' and not args.paths:
        parser.error('--paths is required')
    queue = ReflectionQueue(args.state_root, target=args.target, debounce_sec=args.debounce_sec,
                            max_delay_sec=args.max_delay_sec, max_wait_sec=args.max_wait_sec,
                            max_attempts=args.max_attempts)
    commands = {
        'status': queue.status, 'peek': queue.peek, 'check-window': queue.check_window,
        'enqueue': lambda: queue.enqueue(args.paths, args.agent_id, (args.reason or ['edit'])[0],
                                         args.fingerprint),
        'mark-in-progress': lambda: queue.mark_in_progress(args.batch_id),
        'mark-blocked': lambda: queue.mark_blocked(args.batch_id, args.blocker_state, args.reason or []),
        'mark-completed': lambda: queue.mark_completed(args.batch_id),
    }
    try:
        result = commands[args.command]()
    except (OSError, ValueError) as exc:
        print(json.dumps({'schemaVersion': SCHEMA, 'status': 'ERROR', 'reason': type(exc).__name__}))
        return 2
    print(json.dumps(result, indent=None if args.json else 2))
    return 0 if result is not None or args.command == 'peek' else 1


if __name__ == '__main__':
    raise SystemExit(main())
