#!/usr/bin/env python3
"""Read-only board for today's parallel Codex/Devin briefs (2026-10-11 push).
usage (in src): python C:\\Users\\nninn\\grokbot-tools\\codex-push\\push_board.py [--json] [--health]
--health: run codex-health snapshot (C:\\Users\\nninn\\grokbot-tools\\codex-health\\codex_health.ps1)
Shows per brief: ledger exists, STATUS head, last journal mtime, live leases touching its files, DUPLICATE hints."""
import json, os, sys, time, glob
import subprocess
from pathlib import Path
LEDGERS = {
 'A self-improve': 'codex-self-improve-20261011',
 'search-naver-brave': 'codex-search-naver-brave-focus-20261011',
 'E1 embed-path-guard': 'codex-embed-path-guard-20261011',
 'E2 embed-bakeoff': 'codex-embed-bakeoff-20261011',
 'E3 embed-query-cache': 'codex-embed-query-cache-20261011',
 'Q1 quality-gate': 'codex-quality-gate-20261011',
 'Q2 graphrag-rerank': 'codex-graphrag-rerank-20261011',
 'Q3 git-tools': 'codex-git-tools-unify-20261011',
 'D embed-api-first': 'devin-embed-api-first-rule-20261011',
 'D codex-context-slim': 'devin-codex-context-slim-20261011',
}
def head(p, n=3):
    try: return ' | '.join(l.strip() for l in open(p, encoding='utf-8', errors='replace').read().splitlines() if l.strip())[:220]
    except OSError: return '-'

def read_verdict(root):
    """Project the stored verdict only; never execute collection or promote claims."""
    path = root / 'var' / 'selfimprove' / 'verdict.json'
    if not path.exists():
        return {'status': 'NOT_RUN', 'reason': 'selfimprove-not-collected'}
    try:
        for parent in (path, path.parent, path.parent.parent):
            if parent.is_symlink() or getattr(parent.stat(), 'st_file_attributes', 0) & 0x400:
                raise ValueError('linked-snapshot')
        if path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError('oversized-snapshot')
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        if not isinstance(data, dict) or not isinstance(data.get('sessions'), list):
            raise ValueError('invalid-snapshot')
        states = {'PASS', 'FAIL', 'NOT_RUN', 'DEFERRED'}
        criteria = {'A1', 'A2', 'A3', 'A4', 'A5'}
        counts = {}
        for criterion, values in data.get('acceptance', {}).items():
            if criterion in criteria and isinstance(values, dict):
                counts[criterion] = {state: count for state, count in values.items()
                                    if state in states and type(count) is int and count >= 0}
        per_session = {}
        for row in data['sessions']:
            if isinstance(row, dict) and isinstance(row.get('session'), str):
                values = row.get('acceptance', {})
                if isinstance(values, dict):
                    per_session[row['session']] = {key: value for key, value in values.items()
                                                  if key in criteria and isinstance(value, str) and value in states}
        def count(name):
            value = data.get(name, 0)
            return value if type(value) is int and value >= 0 else 0
        return {'status': 'PARTIAL' if data.get('partial') or count('unreadable') else 'OBSERVED',
                'snapshot': 'stored-verdict-not-live-revalidation',
                'snapshot_mtime_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(path.stat().st_mtime)),
                'session_count': count('session_count'), 'contradictions': count('contradictions'),
                'acceptance': counts, 'per_session': per_session}
    except (OSError, ValueError, TypeError, AttributeError):
        return {'status': 'WARN', 'reason': 'selfimprove-snapshot-unavailable'}

def main():
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass
    if '--help' in sys.argv:
        print(__doc__)
        print('Orchestration: current checkout scripts/orch/board.py is read-only; failures remain WARN.')
        return
    if '--health' in sys.argv:
        ps1 = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'codex-health', 'codex_health.ps1')
        sys.exit(subprocess.call(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ps1]))
    base = os.path.join('data', 'agent-handoff'); now = time.time(); rows = []
    verdict = read_verdict(Path.cwd())
    per_session = verdict.pop('per_session', {})
    locks = glob.glob(os.path.join('__patch_drop__', 'source-edit-locks', '*'))
    for name, led in LEDGERS.items():
        d = os.path.join(base, led); ex = os.path.isdir(d)
        mt = max((os.path.getmtime(f) for f in glob.glob(os.path.join(d, '*'))), default=0) if ex else 0
        st = head(os.path.join(d, 'STATUS.md')) if ex else '-'
        state = 'NOT_STARTED' if not ex else ('ACTIVE' if now - mt < 1200 else ('DONE?' if 'DONE' in st else 'IDLE>20m'))
        rows.append({'brief': name, 'state': state, 'idle_min': round((now - mt) / 60) if mt else None, 'status': st,
                     'verdict': per_session.get('data/agent-handoff/' + led, {})})
    sys.path.insert(0, str(Path.cwd()))
    from scripts.friction_kit.friction_replay import observe_stalls, publish_stalls, KST
    from datetime import datetime
    sessions = Path.home() / '.codex/sessions' / datetime.now(KST).strftime('%Y/%m/%d')
    stalls = observe_stalls(sessions, now)
    publish_stalls(Path.cwd(), stalls)
    out = {'leases_live': len(locks), 'rows': rows, 'selfimprove': verdict, 'session_stalls': stalls}
    orch_cli = Path.cwd() / 'scripts' / 'orch' / 'board.py'
    out['orch'] = {'status': 'WARN', 'reason': 'orch-not-installed'}
    if orch_cli.is_file():
        try:
            probe = subprocess.run([sys.executable, '-B', str(orch_cli), '--json'],
                                   cwd=Path.cwd(), capture_output=True, text=True,
                                   encoding='utf-8', errors='replace', timeout=45)
            out['orch'] = json.loads(probe.stdout) if probe.returncode == 0 else {
                'status': 'WARN', 'reason': 'orch-observation-failed', 'exit': probe.returncode}
        except (OSError, ValueError, subprocess.TimeoutExpired):
            out['orch'] = {'status': 'WARN', 'reason': 'orch-observation-unavailable'}
    if '--json' in sys.argv: print(json.dumps(out, ensure_ascii=False)); return
    print(f'live lease files: {len(locks)}')
    for stall in stalls:
        print(f"{stall['state']} session={stall['session']} idle={stall['idleMinutes']}m")
    for r in rows:
        machine = ','.join(f'{k}:{v}' for k, v in sorted(r['verdict'].items())) or 'NOT_RUN'
        print(f"{r['state']:<12} {r['brief']:<22} idle={r['idle_min']}m verdict={machine}  {r['status'][:120]}")
    print(f"selfimprove: {verdict['status']} contradictions={verdict.get('contradictions', 0)} (stored snapshot)")
    orch = out['orch']
    print(f"orchestrator: {orch['status']} sessions={len(orch.get('sessions', []))} "
          f"waiting={len(orch.get('waitingTargets', []))} restart={orch.get('restartWindow', {}).get('allowed', False)}")
    print('IDLE>20m = 확인 필요(멈춤/HOLD 가능). 겹침 상세: python scripts\\lease_conflict_autoflow.py scan')
if __name__ == '__main__': main()
