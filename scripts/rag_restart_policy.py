#!/usr/bin/env python3
"""Decide whether a RAG restart may advance, without mutating runtime state."""

import argparse
import importlib
import inspect
import json
from datetime import datetime, timezone
from pathlib import Path

from central_exec_coordinator import CoordError, canon, overlap

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = 'awx.rag_restart_policy.v1'
ESCALATION = 'ORCHESTRATOR_REJUDGMENT_REQUIRED'
MAX_WAIT_SEC = 900
MAX_ATTEMPTS = 12
STATES = (
    ('MANUAL_STOP_ACTIVE', 'HOLD_MANUAL_STOP', False, ('manualStopActive', 'manualStop')),
    ('START_FAILED_ROLLBACK', 'ROLLBACK_TO_LAST_GOOD_BUILD', False, ('startFailed',)),
    ('BUILD_FAILED', 'KEEP_RUNNING_SERVER_AND_ANALYZE_BUILD', True, ('buildFailed',)),
    ('RESTART_IN_PROGRESS', 'COALESCE_PENDING_EDITS', True, ('restartInProgress', 'restartLockActive')),
    ('EXPIRED_LOCK_RECLAIMABLE', 'RECLAIM_LOCK_AND_RESCAN', True,
     ('expiredLockReclaimable', 'staleLockReclaimable')),
    ('RELATED_WORK_IN_PROGRESS', 'DEFER_AND_WATCH_FOR_SAFE_WINDOW', True,
     ('relatedWorkInProgress', 'activeBuildInProgress', 'activeBuild', 'activeBuilds')),
    ('TRANSIENT_CONFLICT', 'ENQUEUE_REFLECTION_AND_RECHECK', True,
     ('transientConflict', 'inFlightRequests', 'portWait')),
    ('RESTART_READY', 'BUILD_VERIFY_AND_RESTART_NOW', False, ()),
)
ESCALATABLE_STATES = frozenset(row[0] for row in (STATES[2], *STATES[4:7]))
RUNTIME_PATHS = (
    'main/java', 'main/resources', 'run/g2-runtime', 'gradle', 'gradlew.bat',
    'gradle.properties', 'gradle.lockfile', 'app/gradle.lockfile',
    'start-rag.bat', 'close-rag.bat', 'forcerestart-rag.bat',
    'scripts/start_rag_stack.ps1', 'scripts/stop_rag_stack.ps1', 'scripts/dev_reload_watch.ps1',
    'scripts/post_boot_recover.py', 'scripts/git_ship.py', 'scripts/chat_patch_verify_cycle.py',
    'scripts/rag_restart_policy.py', 'scripts/rag_reflection_queue.py',
    'scripts/rag_reflect_orchestrator.py', 'scripts/rag_restart_scanner.py',
    'scripts/rag_bat_controller_bridge.py', 'scripts/rag_reflection_verifier.py',
    'scripts/rag_stale_lock_reclaimer.py', 'scripts/rag_edit_impact_classifier.py',
    'data/train_rag.jsonl',
)


def utc(value=None):
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def retry_exhausted(attempt_count, first_blocked_at, now_utc, max_wait_sec, max_attempts):
    return attempt_count >= max_attempts or (
        first_blocked_at is not None
        and (utc(now_utc) - utc(first_blocked_at)).total_seconds() >= max_wait_sec)


def _flag(value):
    if isinstance(value, dict):
        return value.get('active') is True or value.get('blocking') is True
    return value is True or (isinstance(value, int) and value > 0)


def decide(scan=None, *, target='main', build_failed=False, start_failed=False,
           attempt_count=0, first_blocked_at=None, now_utc=None,
           max_wait_sec=MAX_WAIT_SEC, max_attempts=MAX_ATTEMPTS):
    scan = scan if isinstance(scan, dict) else {}
    reported = scan.get('policyState') or scan.get('state') or scan.get('recommendedState') or scan.get('status')
    if scan.get('reclaimableLocks'):
        scan = {**scan, 'expiredLockReclaimable': True}
    for state, action, retryable, keys in STATES:
        if (state == 'RESTART_READY' or state == reported
                or (state == 'BUILD_FAILED' and build_failed)
                or (state == 'START_FAILED_ROLLBACK' and start_failed)
                or any(_flag(scan.get(key)) for key in keys)):
            break
    reasons = scan.get('blockerReasons') or scan.get('blockingReasons')
    reasons = [reason for reason in reasons if isinstance(reason, str) and reason] \
        if isinstance(reasons, list) else []
    ready = state == 'RESTART_READY'
    escalated = state in ESCALATABLE_STATES and retry_exhausted(
        attempt_count, first_blocked_at, now_utc, max_wait_sec, max_attempts)
    return {'schemaVersion': SCHEMA, 'target': target, 'state': state, 'policyState': state,
            'autoRestartAllowed': ready, 'action': action, 'retryable': retryable and not escalated,
            'preserveRunningServer': state not in ('RESTART_READY', 'START_FAILED_ROLLBACK'),
            'blockerReasons': [] if ready else reasons or [state], 'escalated': escalated,
            'escalationCode': ESCALATION if escalated else None}


RUNTIME_VAR_PATHS = (
    'var/meta-display-db', 'var/central-coord', 'var/chat-vibe-refresh',
    'var/rag-launcher', 'var/agent-port-lease', 'run/g2-runtime',
)
UNRELATED_PREFIXES = (
    'docs', 'data', 'logs', '.agents', '.agent', 'tools',
    'rule-breaker', 'src/test', 'src/chatuittest',
)


def path_impact(path):
    """Classify canonical scope, conservatively treating unknown scope as blocking."""
    if not isinstance(path, str):
        return 'unknown'
    try:
        path = canon(path)
    except CoordError:
        return 'unknown'
    if (any(overlap(path, prefix) for prefix in (*RUNTIME_PATHS, *RUNTIME_VAR_PATHS))
            or path.startswith(('build.gradle', 'settings.gradle', 'app/build.gradle', 'app/settings.gradle'))):
        return 'runtime'
    if (path in ('uaw.txt', 'abandon_x.txt')
            or any(path == prefix or path.startswith(prefix + '/') for prefix in UNRELATED_PREFIXES)
            or (path.startswith('var/') and not any(overlap(path, prefix) for prefix in RUNTIME_VAR_PATHS))
            or (path.startswith('run/') and not overlap(path, 'run/g2-runtime'))
            or (path.endswith('.md') and not path.startswith('main/resources/'))
            or (path.startswith('scripts/') and Path(path).suffix in
                ('.py', '.ps1', '.cmd', '.bat', '.sh', '.js', '.mjs', '.cjs'))):
        return 'unrelated'
    return 'unknown'


def optional_function(module, *names):
    """Resolve a sibling entry point lazily so standalone callers can inject it."""
    try:
        loaded = importlib.import_module(module)
    except ImportError:
        return None
    return next((getattr(loaded, name) for name in names
                 if callable(getattr(loaded, name, None))), None)


def invoke(callback, **context):
    """Pass only the context explicitly accepted by a sibling or injected callback."""
    parameters = inspect.signature(callback).parameters
    if any(param.kind == param.VAR_KEYWORD for param in parameters.values()):
        return callback(**context)
    positional = [context[param.name] for param in parameters.values()
                  if param.kind == param.POSITIONAL_ONLY and param.name in context]
    kwargs = {name: context[name] for name, param in parameters.items()
              if name in context and param.kind in (param.POSITIONAL_OR_KEYWORD, param.KEYWORD_ONLY)}
    return callback(*positional, **kwargs)


def scan_restartability(target='main', state_root=ROOT, changed_paths=None):
    scanner = optional_function('rag_restart_scanner', 'scan_restartability')
    if scanner is None:
        return {'state': 'TRANSIENT_CONFLICT', 'blockerReasons': ['restart-scanner-unavailable']}
    root = Path(state_root)
    return invoke(scanner, target=target, root=root, repo_root=root,
                  state_root=root / 'var', changed_paths=changed_paths)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['decide'])
    parser.add_argument('--target', choices=['main', 'dev'], default='main')
    parser.add_argument('--scan-json', type=Path)
    parser.add_argument('--build-failed', action='store_true')
    parser.add_argument('--start-failed', action='store_true')
    parser.add_argument('--attempt-count', type=int, default=0)
    parser.add_argument('--first-blocked-at')
    parser.add_argument('--max-wait-sec', type=int, default=MAX_WAIT_SEC)
    parser.add_argument('--max-attempts', type=int, default=MAX_ATTEMPTS)
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    try:
        scan = (json.loads(args.scan_json.read_text(encoding='utf-8-sig'))
                if args.scan_json else scan_restartability(args.target))
        if not isinstance(scan, dict):
            raise ValueError('scan must be a JSON object')
        result = decide(scan, target=args.target, build_failed=args.build_failed,
                        start_failed=args.start_failed, attempt_count=args.attempt_count,
                        first_blocked_at=args.first_blocked_at, max_wait_sec=args.max_wait_sec,
                        max_attempts=args.max_attempts)
    except (OSError, ValueError, TypeError) as exc:
        result = {'schemaVersion': SCHEMA, 'status': 'ERROR', 'reason': type(exc).__name__}
        print(json.dumps(result))
        return 2
    print(json.dumps(result) if args.json else f"{result['state']}: {result['action']}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
