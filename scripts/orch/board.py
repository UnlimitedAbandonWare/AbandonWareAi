"""Read-only orchestration data for the existing push board."""
from pathlib import Path
import sys
import time
sys.path[0] = str(Path(__file__).resolve().parents[2])
from scripts.orch.common import config, entry, emit, lease_blocks, local, parser, read
from scripts.orch.queue import select, tickets
from scripts.orch.restart_window import evaluate, requests


def snapshot(root):
    rows = tickets(root); paths = sorted({p for t in rows if t['state'] == 'OPEN' for p in t['targets']})
    blocked = lease_blocks(root, paths) if paths else []
    restarts = requests(root)['requests']
    sessions = []
    for path in sorted(local(root, 'data/agent-handoff/codex-autonomy').glob('*/journal.json')):
        local(root, path.relative_to(root).as_posix())
        j = read(path)
        if j.get('status') == 'in_progress':
            sessions.append({'task': j['taskId'], 'agent': j['agent'], 'scope': j['plannedScope']})
    return {'status': 'PASS', 'sessions': sessions, 'owners': config(root)['owners'],
            'waitingTargets': blocked,
            'restartWindow': evaluate(root, time.time(), sum(r['state'] == 'PENDING' for r in restarts)),
            'restartRequests': [{'owner': r['owner'], 'state': r['state']} for r in restarts],
            'next': {o: (select(rows, o, blocked) or {}).get('id') for o in sorted({t['owner'] for t in rows})},
            'readOnly': True}


def main():
    args = parser(__doc__).parse_args(); result = snapshot(args.root.resolve())
    return emit(result, f"세션 {len(result['sessions'])}개 · 대기 대상 {len(result['waitingTargets'])}개", args.json)


if __name__ == '__main__':
    sys.exit(entry(main))
