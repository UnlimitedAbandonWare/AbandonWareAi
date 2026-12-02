"""Add/select/complete structured sidecars; legacy Markdown remains intact."""
from pathlib import Path
import sys
import time
sys.path[0] = str(Path(__file__).resolve().parents[2])
from scripts.orch.common import (entry, emit, exclusive_lock, identifier, lease_blocks,
                                 local, overlap, parser, read, target, write)


def directory(root):
    return local(root, 'data/agent-queue')


def ticket_path(root, ticket_id):
    return local(root, 'data/agent-queue/orch-ticket-' + identifier(ticket_id) + '.json')


def tickets(root):
    files = sorted(directory(root).glob('orch-ticket-*.json'))
    if len(files) > 10000:
        raise ValueError('ticket-limit')
    rows = []
    for p in files:
        local(root, p.relative_to(root).as_posix())
        row = read(p)
        if row.get('schemaVersion') != 'awx.orch.ticket.v1':
            raise ValueError('ticket-schema')
        identifier(row['id']); identifier(row['owner'])
        row['targets'] = [target(t) for t in row['targets']]
        if row['state'] not in ('OPEN', 'DONE'):
            raise ValueError('ticket-state')
        rows.append(row)
    return rows


def add(root, ticket_id, owner, targets, dependencies):
    identifier(ticket_id); identifier(owner)
    targets = sorted(set(target(t) for t in targets))
    deps = sorted(set(identifier(d) for d in dependencies))
    if not targets or ticket_id in deps:
        raise ValueError('ticket-scope-or-cycle')
    with exclusive_lock(directory(root), '.orch-queue.lock', 'queue-busy'):
        existing = {t['id'] for t in tickets(root)}
        path = ticket_path(root, ticket_id)
        md = path.with_suffix('.md')
        if ticket_id in existing or md.exists() or not set(deps) <= existing:
            raise ValueError('duplicate-ticket-or-unknown-dependency')
        row = {'schemaVersion': 'awx.orch.ticket.v1', 'id': ticket_id, 'owner': owner,
               'targets': targets, 'dependencies': deps, 'state': 'OPEN', 'createdAt': time.time()}
        write(path, row)
        md.write_text('# Orchestration ticket ' + ticket_id + '\n\nJSON sidecar is authoritative.\n', encoding='utf-8')
        return row


def select(rows, owner, blocked):
    complete = {t['id'] for t in rows if t['state'] == 'DONE'}
    for t in sorted(rows, key=lambda t: (t['createdAt'], t['id'])):
        if (t['state'] == 'OPEN' and t['owner'] == owner
                and set(t['dependencies']) <= complete
                and not any(overlap(p, b) for p in t['targets'] for b in blocked)):
            return t
    return None


def done(root, ticket_id, owner):
    with exclusive_lock(directory(root), '.orch-queue.lock', 'queue-busy'):
        path = ticket_path(root, ticket_id); row = read(path)
        if row['owner'] != identifier(owner):
            raise ValueError('ticket-owner-mismatch')
        row.update(state='DONE', completedAt=time.time())
        write(path, row)
        return row


def main():
    p = parser(__doc__); sub = p.add_subparsers(dest='action', required=True)
    addp = sub.add_parser('add'); addp.add_argument('--id', required=True); addp.add_argument('--owner', required=True)
    addp.add_argument('--target', action='append', required=True); addp.add_argument('--depends', action='append', default=[])
    nextp = sub.add_parser('next'); nextp.add_argument('--owner', required=True); nextp.add_argument('--task')
    donep = sub.add_parser('done'); donep.add_argument('--id', required=True); donep.add_argument('--owner', required=True)
    sub.add_parser('list'); args = p.parse_args(); root = args.root.resolve()
    if args.action == 'add':
        result = {'status': 'PASS', 'ticket': add(root, args.id, args.owner, args.target, args.depends)}
    elif args.action == 'done':
        result = {'status': 'PASS', 'ticket': done(root, args.id, args.owner)}
    else:
        rows = tickets(root)
        if args.action == 'list':
            result = {'status': 'PASS', 'tickets': rows}
        else:
            paths = sorted({p for t in rows if t['state'] == 'OPEN' for p in t['targets']})
            blocked = lease_blocks(root, paths, args.task) if paths else []
            selected = select(rows, args.owner, blocked)
            result = {'status': 'PASS' if selected else 'WARN', 'ticket': selected,
                      'advisoryOnly': True, 'requiresLease': True, 'blocked': blocked}
    return emit(result, '큐 선택은 작업 제안입니다. 편집 전에 기존 lease를 획득하세요.', args.json)


if __name__ == '__main__':
    sys.exit(entry(main))
