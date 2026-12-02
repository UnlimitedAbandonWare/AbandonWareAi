"""Batch restart requests only after a freshly observed 15-minute quiet window."""
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
sys.path[0] = str(Path(__file__).resolve().parents[2])
from scripts.orch.common import config, entry, emit, exclusive_lock, identifier, local, parser, read, write

KINDS = ('source', 'compile', 'test', 'human')


def store(root):
    return local(root, 'data/agent-queue/orch-restarts.json')


def requests(root):
    path = store(root)
    data = read(path) if path.exists() else {'schemaVersion': 'awx.orch.restarts.v1', 'requests': []}
    if data.get('schemaVersion') != 'awx.orch.restarts.v1' or not isinstance(data.get('requests'), list):
        raise ValueError('restart-schema')
    return data


def evaluate(root, now, pending):
    reasons = []
    if not pending:
        reasons.append('no-pending-requests')
    if local(root, 'var/live-test/active.json').exists():
        reasons.append('live-test-marker-present')
    p = local(root, 'data/agent-queue/orch-activity.json')
    cfg = config(root); idle = max(900, float(cfg.get('idleSeconds', 900)))
    freshness = min(60, float(cfg.get('observationMaxAge', 60)))
    if not math.isfinite(idle) or not 0 < freshness <= 60:
        raise ValueError('invalid-quiet-config')
    try:
        activity = read(p)
        valid = (activity.get('schemaVersion') == 'awx.orch.activity.v1'
                 and isinstance(activity.get('last'), dict) and set(activity['last']) == set(KINDS)
                 and isinstance(activity.get('busy'), list) and activity.get('observer'))
        times = [float(activity['observedAt'])] + [float(activity['last'][k]) for k in KINDS]
        if not valid or not all(math.isfinite(t) and 0 <= t <= now for t in times):
            raise ValueError('activity-invalid')
        if now - times[0] > freshness:
            reasons.append('activity-observation-stale')
        if now - max(times[1:]) < idle:
            reasons.append('idle-window')
        if activity['busy']:
            reasons.append('activity-busy')
    except (ValueError, OSError, KeyError, TypeError):
        reasons.append('activity-evidence-needed')
    # Existing cooperative writer evidence also vetoes a purported quiet window.
    state = local(root, 'data/agent-handoff/coop-verify/state.json')
    if state.exists():
        try:
            coop = read(state)
            writers = coop.get('writers', {})
            rows = writers.values() if isinstance(writers, dict) else writers
            if any(not w.get('endedAtUtc') for w in rows):
                reasons.append('writer-active')
            from coop_verify import runner_alive, DEFAULTS
            if runner_alive(coop, datetime.now(timezone.utc), DEFAULTS):
                reasons.append('verification-active')
        except (ValueError, OSError, TypeError, AttributeError):
            reasons.append('writer-evidence-needed')
    if local(root, 'data/agent-handoff/coop-verify/.verify.lock').exists():
        reasons.append('verification-lock-present')
    return {'status': 'PASS' if not reasons else 'WARN', 'allowed': not reasons,
            'reasons': reasons, 'pending': pending, 'minimumIdleSeconds': idle}


def classify_ready(code, data):
    focus = (data.get('focus') or {}).get('verdicts') or []
    if code == 0 and data.get('verdict') == 'READY':
        return {'status': 'PASS', 'reason': 'ready'}
    if 'DEFAULT_SHADOWED_BY_PROFILE' in focus:
        return {'status': 'WARN', 'reason': 'focus-profile-shadow'}
    return {'status': 'FAIL', 'reason': 'ready-probe-failed'}


def request(root, owner):
    identifier(owner)
    with exclusive_lock(store(root).parent, '.orch-restart.lock', 'restart-busy'):
        data = requests(root)
        if not any(r['owner'] == owner and r['state'] == 'PENDING' for r in data['requests']):
            data['requests'].append({'owner': owner, 'state': 'PENDING', 'at': time.time()})
            write(store(root), data)
    return {'status': 'PASS', 'pending': sum(r['state'] == 'PENDING' for r in data['requests'])}


def run(root):
    with exclusive_lock(store(root).parent, '.orch-restart.lock', 'restart-busy'):
        data = requests(root); pending = [r for r in data['requests'] if r['state'] == 'PENDING']
        guard = evaluate(root, time.time(), len(pending))
        if not guard['allowed']:
            return guard
        # RUNNING is persisted before invoking BAT. A crashed runner is never retried implicitly.
        for row in pending:
            row.update(state='RUNNING', startedAt=time.time())
        write(store(root), data)
        result = {'status': 'FAIL', 'reason': 'restart-not-completed', 'restartCount': 0}
        try:
            # Recheck at the last boundary; the canonical launcher also enforces its live-test fence.
            guard = evaluate(root, time.time(), len(pending))
            if not guard['allowed']:
                result = guard
            else:
                env = dict(os.environ, AWX_RAG_NO_PAUSE='1', AWX_AGENT_WORKER='1')
                boot = subprocess.run(['cmd.exe', '/d', '/c', str(local(root, 'Start-RAG.bat'))],
                                      cwd=root, env=env, capture_output=True, timeout=300)
                result = {'status': 'FAIL', 'reason': 'launcher-failed', 'restartCount': 1,
                          'launcherExit': boot.returncode}
                if boot.returncode == 0:
                    probe = subprocess.run([sys.executable, '-B', str(local(root, 'scripts/model_default_probe.py')),
                                            '--ready', '--json'], cwd=root, capture_output=True,
                                           text=True, encoding='utf-8', errors='replace', timeout=90)
                    # The existing probe emits one indented JSON object then human summary lines.
                    start = probe.stdout.find('{')
                    ready, _ = json.JSONDecoder().raw_decode(probe.stdout[start:]) if start >= 0 else ({}, 0)
                    result = dict(classify_ready(probe.returncode, ready), restartCount=1,
                                  launcherExit=0, probeExit=probe.returncode)
                    with urllib.request.urlopen('http://127.0.0.1:18180/chat', timeout=10) as response:
                        result['chatHttp'] = response.status
                    if result['chatHttp'] != 200:
                        result.update(status='FAIL', reason='chat-http-failed')
        except (OSError, ValueError, subprocess.TimeoutExpired):
            result.update(status='FAIL', reason='restart-or-probe-unavailable')
        finally:
            for row in pending:
                row.update(state={'PASS': 'VERIFIED', 'WARN': 'WARNING'}.get(result['status'], 'FAILED'),
                           endedAt=time.time(), result=result)
            write(store(root), data)
        return result


def main():
    p = parser(__doc__); sub = p.add_subparsers(dest='action', required=True)
    req = sub.add_parser('request'); req.add_argument('--owner', required=True)
    sub.add_parser('status'); sub.add_parser('run')
    obs = sub.add_parser('activity', help='Record explicit observer evidence, never infer human inactivity')
    obs.add_argument('--observer', required=True)
    for kind in KINDS:
        obs.add_argument('--' + kind + '-at', required=True, type=float, help='Last activity Unix seconds')
    obs.add_argument('--busy', action='append', choices=KINDS, default=[])
    args = p.parse_args(); root = args.root.resolve()
    if args.action == 'activity':
        data = {'schemaVersion': 'awx.orch.activity.v1', 'observer': identifier(args.observer),
                'observedAt': time.time(), 'last': {k: getattr(args, k + '_at') for k in KINDS}, 'busy': args.busy}
        if not all(math.isfinite(t) and 0 <= t <= data['observedAt'] for t in data['last'].values()):
            raise ValueError('invalid-activity-time')
        write(local(root, 'data/agent-queue/orch-activity.json'), data)
        result = {'status': 'PASS', 'recorded': True}
    elif args.action == 'request':
        result = request(root, args.owner)
    elif args.action == 'run':
        result = run(root)
    else:
        result = evaluate(root, time.time(), sum(r['state'] == 'PENDING' for r in requests(root)['requests']))
    return emit(result, '재시작은 요청·15분 무활동·현재 관찰·live-test 부재가 모두 필요합니다.', args.json)


if __name__ == '__main__':
    sys.exit(entry(main))
