"""Count current-day orchestration evidence without reading raw session logs."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import sys
sys.path[0] = str(Path(__file__).resolve().parents[2])
from scripts.orch.common import entry, emit, local, parser, read

KST = timezone(timedelta(hours=9))


def on_day(stamp, day):
    try:
        return datetime.fromisoformat(stamp.replace('Z', '+00:00')).astimezone(KST).date().isoformat() == day
    except (ValueError, TypeError, AttributeError):
        return False


def measure(root, day):
    from lease_conflict_autoflow import scan_report
    scan = scan_report(root, [])
    waits = []; conflicts = Counter(); restarts = 0; investigations = Counter(); skipped = 0
    task_hashes = {}
    for path in sorted(local(root, 'data/agent-handoff/codex-autonomy').glob('*/journal.json')):
        try:
            local(root, path.relative_to(root).as_posix()); j = read(path)
            events = [e for e in j['events'] if on_day(e.get('at'), day)]
            if not events and not on_day(j.get('startedAtUtc'), day):
                continue
            wait_events = [e for e in events if e.get('kind') == 'lease_conflict']
            restart_events = sum('restart' in e.get('text', '').lower() or '재시작' in e.get('text', '') for e in events)
            restarts += restart_events
            waits.append({'session': j['taskId'], 'waitEvents': len(wait_events),
                          'waitSeconds': None, 'timingEvidence': 'evidence_needed',
                          'restartMentions': restart_events})
            task_hashes[hashlib.sha256(j['taskId'].encode()).hexdigest()] = waits[-1]
            scopes = j.get('plannedScope', [])
            for scope in scopes:
                if any(t in str(scope).lower() for t in ('map', 'inventory', 'golden', 'wiki')):
                    investigations[str(scope).replace('\\', '/').lower()] += 1
            for e in wait_events:
                for ref in e.get('refs', []):
                    if isinstance(ref, str) and not ref.startswith('data/agent-handoff/'):
                        conflicts[ref] += 1
        except (ValueError, OSError, KeyError, TypeError):
            skipped += 1
    # Persistent event records provide structured waitMs and actual blocked target paths.
    event_files = sorted(local(root, '__patch_drop__/source-edit-events').glob('*.jsonl'))
    wait_ms = 0; timed_count = 0; event_count = 0
    for p in event_files:
        local(root, p.relative_to(root).as_posix())
        if p.stat().st_size > 8 * 1024 * 1024:
            skipped += 1; continue
        import json
        for line in p.read_text(encoding='utf-8-sig').splitlines():
            try:
                e = json.loads(line)
                if not on_day(e.get('atUtc'), day):
                    continue
                event_count += 1
                if e.get('event') in ('conflict', 'wait', 'begin-refused') or 'overlap' in str(e.get('reason', '')):
                    for name in e.get('targetPaths', []):
                        conflicts[name] += 1
                    if isinstance(e.get('waitMs'), (int, float)) and e['waitMs'] > 0:
                        wait_ms += e['waitMs']; timed_count += 1
                        row = task_hashes.get(e.get('taskIdHash'))
                        if row is not None:
                            row['waitSeconds'] = (row['waitSeconds'] or 0) + e['waitMs'] / 1000
                            row['timingEvidence'] = 'conflict-registration-waitMs-only'
            except (ValueError, TypeError, KeyError):
                skipped += 1
    pending_waits = []
    for p in sorted(local(root, 'var/lease-wait').glob('*/pending.json')):
        try:
            local(root, p.relative_to(root).as_posix()); item = read(p)
            if on_day(item.get('recordedAtUtc'), day):
                pending_waits.append({'session': item.get('task'), 'state': item.get('waitState'),
                                      'elapsedSeconds': None, 'status': 'elapsed-not-persisted'})
        except (ValueError, OSError, TypeError):
            skipped += 1
    from scripts.orch.restart_window import requests
    requested = [r for r in requests(root)['requests']
                 if datetime.fromtimestamp(r['at'], KST).date().isoformat() == day]
    return {'status': 'WARN' if skipped else 'PASS', 'dayKst': day, 'sessions': waits,
            'leaseCounts': scan['counts'], 'leaseObserved': scan['sessionStatusObserved'],
            'conflictTop20': [{'path': p, 'observations': n} for p, n in conflicts.most_common(20)],
            'waitTiming': {'measuredSeconds': wait_ms / 1000 if timed_count else None,
                           'samples': timed_count, 'status': 'observed' if timed_count else 'evidence_needed'},
            'restartMentions': restarts, 'restartRequestCount': len(requested),
            'restartRequestCoverage': 'orch-structured-requests-only',
            'restartCountStatus': 'mentions-are-not-executions',
            'repeatedInvestigationScopes': [{'path': p, 'sessions': n} for p, n in investigations.items() if n > 1],
            'pendingWaits': pending_waits, 'eventRecords': event_count,
            'unreadableOrCapped': skipped, 'rawSessionLogsRead': 0}


def main():
    p = parser(__doc__); p.add_argument('--day', default=datetime.now(KST).date().isoformat()); args = p.parse_args()
    datetime.strptime(args.day, '%Y-%m-%d')
    result = measure(args.root.resolve(), args.day)
    return emit(result, f"당일 세션 {len(result['sessions'])}개; 누락된 시간 근거는 evidence_needed입니다.", args.json)


if __name__ == '__main__':
    sys.exit(entry(main))
