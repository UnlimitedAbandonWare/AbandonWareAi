"""Plan allowed write scopes before acquiring existing source leases."""
from pathlib import Path
import re
import sys
sys.path[0] = str(Path(__file__).resolve().parents[2])
from scripts.orch.common import config, entry, emit, identifier, overlap, parser, read, target


def pattern(value):
    value = value.strip().replace('\\', '/').rstrip('.').rstrip('/').lower()
    prefix = re.split(r'[*?\[]', value, 1)[0].rstrip('/')
    if not prefix:
        raise ValueError('unbounded-scope')
    target(prefix)
    if '..' in value.split('/'):
        raise ValueError('invalid-pattern')
    return value


def intersects(a, b):
    # Wildcard intersection is conservatively bounded by its fixed prefix.
    # This may add an advisory conflict, but never grants a write lease.
    normalized = [pattern(p) for p in (a, b)]
    prefixes = [re.split(r'[*?\[]', p, 1)[0] for p in normalized]
    if overlap(*(p.rstrip('/') for p in prefixes)):
        return True
    return (any(re.search(r'[*?\[]', p) for p in normalized)
            and (prefixes[0].startswith(prefixes[1]) or prefixes[1].startswith(prefixes[0])))


def allowed_paths(text):
    lines = text.splitlines(); selected = []; active = False
    for line in lines:
        if re.match(r'^\s*(?:#{1,6}\s*|[-*]\s*)?(?:수정 허용|수정 가능|허용 파일|Allowed.*(?:files|scope))', line, re.I):
            active = True
        elif active and (line.startswith('## ') or re.search(r'변경 금지|수정 금지|보호 대상', line)):
            active = False
        if active:
            selected.extend(re.findall(r'(?:scripts|configs|docs|tools|data|src|main|static)[/\\][A-Za-z0-9_.*/\\?-]+', line))
    return list(dict.fromkeys(pattern(p) for p in selected))


def build_plan(sessions, owners):
    rows = []; seen = set()
    for item in sessions:
        name = identifier(item['id'])
        if name in seen or not item.get('paths'):
            raise ValueError('duplicate-or-unidentified-scope')
        seen.add(name)
        paths = list(dict.fromkeys(pattern(p) for p in item['paths']))
        minutes = float(item.get('minutes', 60))
        if not 0 < minutes < 100000:
            raise ValueError('invalid-estimate')
        assignments = []
        for path in paths:
            matches = [o for o in owners if intersects(path, o['glob'])]
            matches.sort(key=lambda o: len(re.split(r'[*?\[]', o['glob'], 1)[0]), reverse=True)
            assignments.append({'path': path, 'owner': matches[0]['owner'] if matches else None})
        rows.append({'id': name, 'paths': paths, 'minutes': minutes, 'assignments': assignments})
    ordered = sorted(rows, key=lambda s: (s['minutes'], s['id']))
    rank = {s['id']: i for i, s in enumerate(ordered)}
    conflicts = []
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            paths = sorted({x for x in a['paths'] for y in b['paths'] if intersects(x, y)})
            if paths:
                first, later = sorted((a['id'], b['id']), key=rank.get)
                conflicts.append({'sessions': [a['id'], b['id']], 'paths': paths,
                                  'first': first, 'after': later,
                                  'fallback': 'Run non-overlapping targets; queue remaining targets with dependency.'})
    return {'status': 'PASS', 'sessions': rows, 'order': [s['id'] for s in ordered],
            'conflicts': conflicts, 'advisoryOnly': True}


def main():
    p = parser(__doc__)
    p.add_argument('--input', type=Path, help='JSON array: id, paths, optional minutes')
    p.add_argument('--brief', action='append', type=Path, default=[], help='Read only the allowed-scope section')
    args = p.parse_args()
    sessions = read(args.input) if args.input else []
    sessions += [{'id': b.stem, 'paths': allowed_paths(b.read_text(encoding='utf-8-sig'))}
                 for b in args.brief]
    if not sessions:
        raise ValueError('sessions-required')
    result = build_plan(sessions, config(args.root.resolve())['owners'])
    return emit(result, f"세션 {len(sessions)}개 · 겹침 {len(result['conflicts'])}쌍; lease는 별도로 확인하세요.", args.json)


if __name__ == '__main__':
    sys.exit(entry(main))
