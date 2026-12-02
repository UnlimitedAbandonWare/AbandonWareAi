#!/usr/bin/env python3
"""Coalesce RAG edits and gate lifecycle changes on build and reflection evidence."""

import argparse
import hashlib
import json
import subprocess
import uuid
from pathlib import Path

from rag_reflection_queue import DEBOUNCE_SEC, MAX_DELAY_SEC, ReflectionQueue
from rag_restart_policy import (
    ESCALATABLE_STATES, ESCALATION, MAX_ATTEMPTS, MAX_WAIT_SEC, ROOT, STATES,
    decide, invoke, optional_function, path_impact, scan_restartability, utc,
)

SCHEMA = 'awx.rag_reflect_orchestrator.v1'
STAGES = ('SOURCE_EDITED', 'CHANGE_IMPACT_CLASSIFIED', 'PRE_STOP_BUILD_AND_TEST',
          'SERVER_REFLECTION', 'REFLECTION_VERIFICATION')


def _result(target):
    return {'schemaVersion': SCHEMA, 'target': target, 'stage': 'NO_RESTART_REQUIRED',
            'reflectionRequired': False, 'policyState': None, 'reflectionMode': None,
            'blockerReasons': [], 'stages': {stage: 'NOT_RUN' for stage in STAGES}}


def _call(fn, **context):
    if fn is None:
        return {'callbackError': 'callback-unavailable'}
    try:
        value = invoke(fn, **context)
    except Exception as exc:
        return {'callbackError': type(exc).__name__}
    if isinstance(value, bool):
        return {'ok': value}
    if not isinstance(value, dict):
        return {'callbackError': 'invalid-callback-result'}
    return value


def _reasons(doc, default):
    reasons = doc.get('blockerReasons')
    if isinstance(reasons, list) and reasons:
        return reasons
    return [doc.get('reason') or doc.get('callbackError') or default]


def _manual_stop(root):
    markers = (
        ('var/rag-launcher/manual-stop.json', lambda doc: doc.get('active') is True),
        ('var/post-boot-restart-guard/state.json',
         lambda doc: (doc.get('services') or {}).get('rag-backend-18180', {}).get('status')
         == 'HOLD_MANUAL_STOP'),
    )
    unreadable = False
    for name, held in markers:
        try:
            if held(json.loads((root / name).read_text(encoding='utf-8-sig'))):
                return {'state': 'MANUAL_STOP_ACTIVE', 'blockerReasons': [name]}
        except FileNotFoundError:
            continue
        except (OSError, ValueError, AttributeError, TypeError):
            unreadable = True
    if unreadable:
        return {'state': 'TRANSIENT_CONFLICT', 'blockerReasons': ['manual-stop-state-unreadable']}
    return {}


def _runtime_paths(fn, paths, common):
    local = [path for path in paths if path_impact(path) != 'unrelated']
    if fn is None:
        return local
    result = _call(fn, paths=paths, changed_paths=paths, **common)
    rows = result.get('paths')
    if isinstance(rows, list) and all(isinstance(row, dict) for row in rows):
        return [path for path in paths if path_impact(path) == 'runtime' or any(
            row.get('path') == path and row.get('blocking') is True
            and (row.get('reason') != 'unknown-fail-closed' or path_impact(path) == 'unknown')
            for row in rows)]
    for key in ('serverAffectingPaths', 'restartPaths', 'affectedPaths'):
        selected = result.get(key)
        if isinstance(selected, list) and all(path in paths for path in selected):
            # A sibling may know more path types, but required runtime inputs
            # are always retained.
            return list(dict.fromkeys([path for path in local if path_impact(path) == 'runtime']
                                      + selected))
    if result.get('reflectionRequired') is False or result.get('serverAffecting') is False:
        return [path for path in local if path_impact(path) == 'runtime']
    return paths if result.get('reflectionRequired') is True or result.get('serverAffecting') is True else local


def _build(root, target):
    from chat_patch_verify_cycle import GATE_TESTS, gradlew_argv, parse_test_xml, source_fingerprints

    if not (root / 'gradlew.bat').is_file():
        return {'ok': False, 'reason': 'pre-stop-build-unavailable'}
    build_id = 'rag-reflect-' + uuid.uuid4().hex
    before = source_fingerprints(root)
    command = gradlew_argv({'cycle_id': build_id, 'selectors': GATE_TESTS})
    completed = subprocess.run(command, cwd=root, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=900, check=False)
    if completed.returncode:
        return {'ok': False, 'reason': f'pre-stop-gradle-exit-{completed.returncode}'}
    output = root / 'build' / build_id
    executed, failures, names = parse_test_xml(output / 'test-results/test')
    jars = [jar for jar in (output / 'libs').glob('*.jar') if not jar.name.endswith('-plain.jar')]
    if not executed or failures or not set(GATE_TESTS).issubset(names) or len(jars) != 1:
        return {'ok': False, 'reason': 'pre-stop-build-evidence-incomplete'}
    if not all(before) or source_fingerprints(root) != before:
        return {'ok': False, 'reason': 'source-changed-during-pre-stop-build'}
    with jars[0].open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'ok': True, 'fingerprint': digest, 'jar': str(jars[0]), 'sha256': digest,
            'sourceFingerprints': list(before), 'buildId': build_id, 'target': target}


def _passed(doc):
    return 'callbackError' not in doc and (
        doc.get('ok') is True or doc.get('success') is True or doc.get('status') == 'PASS')


def _reclaim(root):
    reclaimed = False
    reasons = []
    sibling = optional_function('rag_stale_lock_reclaimer', 'reclaim_all')
    if sibling is not None:
        result = sibling(root, apply=True)
        reclaimed = (result.get('summary') or {}).get('reclaimed', 0) > 0
    else:
        reasons.append('stale-lock-reclaimer-unavailable')
    coord_dir = root / 'var/central-coord'
    if (coord_dir / 'state.json').is_file():
        import central_exec_coordinator as coord
        fleet_dir = root / 'data/agent-handoff/devin-fleet'
        coord_res = coord.inspect_and_reap_stale(
            coord.Store(coord_dir),
            verify_runs=fleet_dir.is_dir(),
            fleet_dir=fleet_dir if fleet_dir.is_dir() else None,
            dry_run=False,
        )
        if int(coord_res.get('reapedCount') or 0) > 0:
            reclaimed = True
    out = {'reclaimed': reclaimed}
    if reasons and not reclaimed:
        out['reason'] = ','.join(reasons)
    return out


def _bridge(root, target, build, fingerprint):
    # Use the same locked transaction as the BAT entry points. Select the
    # tested boot jar inside that lock without changing the committed pointer.
    from rag_bat_controller_bridge import Refused, Runtime, execute, parse_args, previous_build

    if root != ROOT or not build.get('jar'):
        return {'stopAttempted': False, 'reason': 'verified-local-build-unavailable'}
    request = parse_args(['restart', '--target', target, '--caller', 'orchestrator',
                          '--no-manual', '--build-fingerprint', fingerprint,
                          '--repo-root', str(root), '--state-root', str(root)])

    class CandidateRuntime(Runtime):
        preparation_failure = None

        def build(self, release_id=None):
            if release_id is not None:
                return super().build(release_id)
            from chat_patch_verify_cycle import source_fingerprints

            if build.get('sourceFingerprints') != list(source_fingerprints(root)):
                raise Refused('STALE_BUILD')
            suffix = '' if target == 'main' else '-dev'
            last_good = root / f'var/rag-launcher/last-good-build{suffix}.json'
            try:
                incumbent = self.current()
            except (RuntimeError, OSError):
                incumbent = None
            if previous_build(self, last_good, incumbent) is None:
                self.preparation_failure = 'LAST_GOOD_BUILD_UNAVAILABLE'
                raise Refused('LAST_GOOD_BUILD_UNAVAILABLE')
            candidate = self.manager.stage_boot_jar(build['jar'], fingerprint)
            return super().build(candidate.name)

    runtime = CandidateRuntime(request)
    result = execute(request, runtime=runtime)
    if result.get('decision') == 'STALE_BUILD' and runtime.preparation_failure:
        result['decision'] = runtime.preparation_failure
    return result


class _Reflection:
    def __init__(self, queue, clock, common, callbacks, result):
        self.queue = queue
        self.clock = clock
        self.common = common
        self.callbacks = callbacks
        self.result = result

    def _policy(self, scan, batch):
        return decide(scan, target=self.queue.target, attempt_count=batch['attemptCount'],
                      first_blocked_at=batch['firstBlockedAtUtc'], now_utc=self.clock(),
                      max_wait_sec=self.queue.max_wait_sec, max_attempts=self.queue.max_attempts)

    def _scan(self, context):
        scan = _call(self.callbacks['scan'], **context)
        known = {state for state, *_ in STATES}
        fields = {key for _, _, _, keys in STATES for key in keys}
        if (any(scan.get(key) in known for key in ('state', 'policyState', 'recommendedState', 'status')
                if isinstance(scan.get(key), str)) or fields.intersection(scan)):
            return scan
        return {'state': 'TRANSIENT_CONFLICT', 'blockerReasons': _reasons(scan, 'restart-scan-ambiguous')}

    def _block(self, batch, decision, stage='PENDING_SERVER_REFLECTION', *, pending=None,
               terminal=False, server_kept=None):
        state = decision['state']
        retryable = decision['retryable']
        persisted = self.queue.mark_blocked(
            batch['batchId'], state, decision['blockerReasons'], now=self.clock(),
            count_attempt=state in ESCALATABLE_STATES, terminal=terminal, reflection_pending=pending)
        if persisted is None:
            raise RuntimeError('reflection-batch-ownership-lost')
        stage = ESCALATION if persisted['escalated'] else stage
        self.result.update(stage=stage, policyState=state, blockerReasons=decision['blockerReasons'],
                           retryable=retryable and not persisted['escalated'] and not terminal,
                           escalated=persisted['escalated'], escalationCode=persisted['escalationCode'],
                           attemptCount=persisted['attemptCount'],
                           firstBlockedAtUtc=persisted['firstBlockedAtUtc'])
        if server_kept is not None:
            self.result['serverKeptRunning'] = server_kept
        return self.result

    def _failure(self, batch, state, reasons, stage='PENDING_SERVER_REFLECTION', **kwargs):
        return self._block(batch, self._policy({'state': state, 'blockerReasons': reasons}, batch),
                           stage, **kwargs)

    def _verify(self, context, runtime, mode):
        proof = _call(self.callbacks['verify'], **context, restart=runtime, runtime=runtime,
                      receipt=runtime, reflection_mode=mode, mode=mode, pid=runtime.get('pid'))
        fingerprint = proof.get('fingerprintMatch') is True or proof.get('fingerprintMatched') is True
        feature = proof.get('featureProbePassed') is True or proof.get('featureProbeMatch') is True
        return fingerprint and feature and proof.get('verified') is not False, proof

    def _complete(self, batch, mode):
        self.result['stages'].update(SERVER_REFLECTION='PASS', REFLECTION_VERIFICATION='PASS')
        self.result.update(stage='SERVICE_REFLECTION_VERIFIED', policyState='RESTART_READY',
                           reflectionMode=mode, blockerReasons=[], retryable=False)
        if self.queue.mark_completed(batch['batchId'], self.clock(), result=self.result) is None:
            raise RuntimeError('reflection-batch-ownership-lost')
        return self.result

    def _post_restart(self, batch, context, runtime):
        self.result['reflectionMode'] = 'BAT_RESTART'
        self.result['stages']['SERVER_REFLECTION'] = 'PASS'
        verified, proof = self._verify(context, runtime, 'BAT_RESTART')
        if verified and (runtime.get('ready') is not False or proof.get('ready') is True):
            return self._complete(batch, 'BAT_RESTART')
        self.result['stages']['REFLECTION_VERIFICATION'] = 'PENDING'
        build_pending = {
            key: str(context['build'][key]) for key in
            ('fingerprint', 'sha256', 'buildId', 'jar', 'probeUrl', 'expectedSubstring', 'expectedJsonField')
            if context['build'].get(key)
        }
        for probe_key in ('featureProbe', 'feature_probe'):
            if isinstance(context['build'].get(probe_key), dict) and context['build'][probe_key]:
                build_pending[probe_key] = dict(context['build'][probe_key])
        pending = {
            'build': build_pending,
            'runtime': {key: runtime[key] for key in
                        ('pid', 'ready', 'releaseId', 'buildFingerprint') if key in runtime},
        }
        return self._failure(batch, 'TRANSIENT_CONFLICT', _reasons(proof, 'reflection-evidence-incomplete'),
                             'SERVER_RESTARTED', pending=pending)

    def _actuate(self, batch, context):
        if self.callbacks['verify'] is None or not context['fingerprint']:
            return self._failure(batch, 'TRANSIENT_CONFLICT', ['reflection-verifier-or-fingerprint-unavailable'],
                                 server_kept=True)
        hot = self.callbacks['hot']
        if hot is not None:
            runtime = _call(hot, **context)
            if _passed(runtime) and self._verify(context, runtime, 'HOT_RELOAD')[0]:
                return self._complete(batch, 'HOT_RELOAD_VERIFIED')
        # Re-read the manual latch immediately before handing off lifecycle control.
        if manual := _manual_stop(self.common['root']):
            return self._block(batch, self._policy(manual, batch), server_kept=True)
        if self.callbacks['bridge'] is None:
            return self._failure(batch, 'TRANSIENT_CONFLICT', ['bat-restart-bridge-unavailable'],
                                 server_kept=True)
        runtime = _call(self.callbacks['bridge'], **context, wait_ready=True, rollback_on_failure=True,
                        readiness_timeout_sec=180)
        native = runtime.get('decision')
        if native:
            runtime = {**runtime, 'reason': native, 'started': native == 'STARTED',
                       'ready': native == 'STARTED', 'state': native,
                       'stopAttempted': False if native in (
                           'RESTART_IN_PROGRESS', 'LOCK_BUSY', 'MANUAL_STOP_ACTIVE', 'STALE_BUILD',
                           'FOREIGN_PORT_AUTHORITY', 'FOREIGN_PORT_LEASE', 'PORT_OWNER_UNVERIFIED',
                           'RUNTIME_STARTING_OR_DRAINING', 'RUNTIME_REQUIRES_RECONCILIATION',
                           'LAST_GOOD_BUILD_UNAVAILABLE',
                       ) else None}
        if runtime.get('startFailed') is True or (
                runtime.get('policyState') or runtime.get('state')) in (
                    'START_FAILED', 'START_FAILED_ACCESS_BOUNDARY', 'START_FAILED_ROLLBACK', 'ROLLBACK_FAILED'):
            self.result['rollbackApplied'] = runtime.get('rollbackApplied') is True
            self.result['stages']['SERVER_REFLECTION'] = 'FAIL'
            return self._failure(batch, 'START_FAILED_ROLLBACK', _reasons(runtime, 'bat-start-failed'),
                                 'START_FAILED_ROLLBACK', terminal=True)
        if runtime.get('started') is True or runtime.get('restarted') is True:
            return self._post_restart(batch, context, runtime)
        if runtime.get('stopAttempted') is False or runtime.get('state') == 'MANUAL_STOP_ACTIVE':
            decision = self._policy(runtime, batch) if runtime.get('state') in (
                'MANUAL_STOP_ACTIVE', 'RESTART_IN_PROGRESS') else \
                self._policy({'state': 'TRANSIENT_CONFLICT',
                              'blockerReasons': _reasons(runtime, 'bat-restart-deferred')}, batch)
            return self._block(batch, decision, server_kept=True)
        return self._failure(batch, 'TRANSIENT_CONFLICT', _reasons(runtime, 'bat-restart-outcome-unverified'),
                             terminal=True)

    def process(self, batch):
        paths = batch['coalescedPaths']
        context = {**self.common, 'paths': paths, 'changed_paths': paths, 'batch': batch}
        if manual := _manual_stop(self.common['root']):
            return self._block(batch, self._policy(manual, batch), server_kept=True)
        if pending := batch.get('reflectionPending'):
            build = pending['build']
            self.result['stages']['PRE_STOP_BUILD_AND_TEST'] = 'PASS'
            context.update(build=build, build_result=build, fingerprint=build.get('fingerprint'),
                           expected_fingerprint=build.get('fingerprint'),
                           build_fingerprint=build.get('fingerprint'),
                           jar=build.get('jar'), jar_path=build.get('jar'), boot_jar=build.get('jar'))
            return self._post_restart(batch, context, pending['runtime'])
        build = _call(self.callbacks['build'], **context)
        if not _passed(build):
            self.result['stages']['PRE_STOP_BUILD_AND_TEST'] = 'FAIL'
            if manual := _manual_stop(self.common['root']):
                return self._block(batch, self._policy(manual, batch), server_kept=True)
            return self._failure(batch, 'BUILD_FAILED', _reasons(build, 'pre-stop-build-failed'),
                                 'BUILD_FAILED', server_kept=True)
        self.result['stages']['PRE_STOP_BUILD_AND_TEST'] = 'PASS'
        fingerprint = build.get('fingerprint') or build.get('sha256')
        build = {**build, 'fingerprint': fingerprint}
        context.update(build=build, build_result=build, fingerprint=fingerprint,
                       expected_fingerprint=fingerprint, build_fingerprint=fingerprint,
                       jar=build.get('jar'), jar_path=build.get('jar'), boot_jar=build.get('jar'))
        scan = _manual_stop(self.common['root']) or self._scan(context)
        decision = self._policy(scan, batch)
        if decision['state'] == 'EXPIRED_LOCK_RECLAIMABLE' and decision['retryable']:
            reclaimed = _call(self.callbacks['reclaim'], **context, scan=scan, scan_result=scan)
            if reclaimed.get('reclaimed') is True or _passed(reclaimed):
                scan = _manual_stop(self.common['root']) or self._scan(context)
                decision = self._policy(scan, batch)
            else:
                decision['blockerReasons'] += _reasons(reclaimed, 'stale-lock-reclaim-unconfirmed')
        if not decision['autoRestartAllowed']:
            stage = 'BUILD_FAILED' if decision['state'] == 'BUILD_FAILED' else 'PENDING_SERVER_REFLECTION'
            return self._block(batch, decision, stage,
                               terminal=decision['state'] == 'START_FAILED_ROLLBACK', server_kept=True)
        return self._actuate(batch, {**context, 'scan': scan, 'scan_result': scan})


def orchestrate_reflection(paths=(), *, target='main', state_root=ROOT, dry_run=False,
                           hot_reload_check=False, agent_id='local', reason='source-edited',
                           debounce_sec=DEBOUNCE_SEC, max_delay_sec=MAX_DELAY_SEC,
                           max_wait_sec=MAX_WAIT_SEC, max_attempts=MAX_ATTEMPTS,
                           scanner_fn=None, impact_fn=None, build_fn=None, reclaim_fn=None,
                           hot_reload_fn=None, bridge_fn=None, verify_fn=None, clock_fn=utc):
    root = Path(state_root).resolve()
    queue = ReflectionQueue(root, target=target, debounce_sec=debounce_sec, max_delay_sec=max_delay_sec,
                            max_wait_sec=max_wait_sec, max_attempts=max_attempts)
    common = {'target': target, 'root': root, 'state_root': root}
    result = _result(target)
    supplied = list(dict.fromkeys(map(str, paths)))
    if supplied:
        impact = impact_fn or optional_function('rag_edit_impact_classifier', 'classify_paths', 'build_report')
        runtime_paths = _runtime_paths(impact, supplied, common)
        result['stages'].update(SOURCE_EDITED='PASS', CHANGE_IMPACT_CLASSIFIED='PASS')
        if not runtime_paths:
            return result
        result.update(reflectionRequired=True, stage='PENDING_SERVER_REFLECTION')
        if dry_run:
            return {**result, 'dryRun': True, 'coalescedPaths': runtime_paths}
        queue.enqueue(runtime_paths, agent_id, reason, now=clock_fn())
    batch = queue.peek()
    if batch is None:
        return result
    result.update(reflectionRequired=True, stage='PENDING_SERVER_REFLECTION', batchId=batch['batchId'])
    result['stages'].update(SOURCE_EDITED='PASS', CHANGE_IMPACT_CLASSIFIED='PASS')
    if dry_run:
        return {**result, 'dryRun': True, 'queueStatus': batch['status']}
    if batch['status'] in (ESCALATION, 'HALTED'):
        return {**result, 'stage': ESCALATION if batch['escalated'] else batch['blockerState'],
                'policyState': batch['blockerState'], 'blockerReasons': batch['blockerReasons'],
                'retryable': False, 'escalated': batch['escalated'], 'attemptCount': batch['attemptCount'],
                'escalationCode': batch.get('escalationCode'), 'firstBlockedAtUtc': batch['firstBlockedAtUtc']}
    if batch['status'] == 'IN_PROGRESS':
        elapsed = (utc(clock_fn()) - utc(batch['startedAtUtc'])).total_seconds()
        timed_out = elapsed >= max_wait_sec
        return {**result, 'stage': ESCALATION if timed_out else result['stage'],
                'policyState': 'RESTART_IN_PROGRESS', 'blockerReasons': ['reflection-batch-in-progress'],
                'retryable': not timed_out, 'escalated': timed_out,
                'escalationCode': ESCALATION if timed_out else None}
    window = queue.check_window(batch, clock_fn())
    if not window['windowReady']:
        return {**result, 'window': window}
    batch = queue.mark_in_progress(batch['batchId'], clock_fn(), enforce_window=True)
    if batch is None:
        return {**result, 'blockerReasons': ['reflection-batch-changed-or-busy']}
    callbacks = {
        'scan': scanner_fn or scan_restartability, 'build': build_fn or _build,
        'reclaim': reclaim_fn or _reclaim,
        'hot': hot_reload_fn,
        'bridge': bridge_fn or (_bridge if optional_function('rag_bat_controller_bridge', 'execute') else None),
        'verify': verify_fn or optional_function('rag_reflection_verifier', 'verify_reflection', 'verify'),
    }
    if hot_reload_check and callbacks['hot'] is None:
        callbacks['hot'] = optional_function('rag_reflection_verifier', 'check_hot_reload', 'verify_hot_reload')
    flow = _Reflection(queue, clock_fn, common, callbacks, result)
    try:
        return flow.process(batch)
    except Exception as exc:
        # A crash at an unknown lifecycle boundary requires human rejudgment.
        return flow._failure(batch, 'TRANSIENT_CONFLICT', [type(exc).__name__], terminal=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('run', 'status', 'resume'))
    parser.add_argument('--target', choices=('main', 'dev'), default='main')
    parser.add_argument('--paths', nargs='+', default=())
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--hot-reload-check', action='store_true')
    parser.add_argument('--state-root', type=Path, default=ROOT)
    parser.add_argument('--agent-id', default='local')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.command == 'status':
            queue = ReflectionQueue(args.state_root, target=args.target)
            batches = [batch for batch in queue.status()['batches'] if batch['target'] == args.target]
            result = {**_result(args.target), 'status': 'OK', 'batches': batches}
            pending = next((batch for batch in batches if batch['status'] != 'COMPLETED'), None)
            if pending:
                result.update(stage='PENDING_SERVER_REFLECTION', reflectionRequired=True,
                              policyState=pending.get('blockerState'), queueStatus=pending['status'])
            elif batches and batches[-1].get('result'):
                result.update(batches[-1]['result'])
        else:
            if args.command == 'run' and not args.paths:
                parser.error('--paths is required for run')
            result = orchestrate_reflection(args.paths, target=args.target, state_root=args.state_root,
                                            dry_run=args.dry_run, hot_reload_check=args.hot_reload_check,
                                            agent_id=args.agent_id)
    except (OSError, ValueError, RuntimeError) as exc:
        result = {**_result(args.target), 'status': 'ERROR', 'reason': type(exc).__name__}
        print(json.dumps(result))
        return 2
    print(json.dumps(result, indent=None if args.json else 2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
