"""Cooperative plans only: source_edit_session remains the write authority."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

REPO = next((p for p in Path(__file__).resolve().parents if (p / 'scripts/agent_scope_lease.py').is_file()), Path(__file__).resolve().parents[3])
sys.path.insert(0, str(REPO))

AGENTS = ('codex', 'devin', 'grok', 'clean', 'agy', 'carbon', 'sol')
OPEN = {'PLANNING', 'ACTIVE', 'WAITING'}
STATES = OPEN | {'DONE', 'ABANDONED'}
SCHEMA = 'demo1.session-intent.v1'
STALE_SECONDS = 30 * 60
HOT_PATHS = {
    'ChatWorkflow.java': 'main/java/com/example/lms/service/ChatWorkflow.java',
    'LangChainConfig.java': 'main/java/com/example/lms/config/LangChainConfig.java',
    'HybridWebSearchProvider.java': 'main/java/com/example/lms/search/provider/HybridWebSearchProvider.java',
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def no_links(path):
    for item in (path, *path.parents):
        if item.is_symlink() or (item.exists() and getattr(item.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError('reparse-path-refused')
        if item.is_file() and item.stat().st_nlink > 1:
            raise ValueError('hardlink-path-refused')


def safe_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,100}', value):
        raise ValueError('invalid-session-id')
    return value


def path_pattern(value):
    if not isinstance(value, str):
        raise ValueError('invalid-path')
    value = value.replace('\\', '/').rstrip('/')
    parts = value.split('/')
    if not value or value.startswith('/') or any(p in ('', '.', '..') or p.endswith(('.', ' ')) for p in parts) or re.search(r'[:<>"|\x00-\x1f]', value):
        raise ValueError('path-outside-root')
    if any(p.casefold() in ('.git', '.secrets') or p.casefold().startswith('.env') or p.casefold().endswith(('.pem', '.key', '.pfx', '.p12', '.jks')) for p in parts):
        raise ValueError('secret-path-refused')
    return value


def paths(values):
    return list(dict.fromkeys(path_pattern(value) for value in values))


def matches(pattern, candidate):
    # ** may consume zero directories (fnmatch alone misses this case).
    variants = {pattern}
    while any('/**/' in p for p in variants):
        reduced = {p.replace('/**/', '/', 1) for p in variants if '/**/' in p}
        if reduced <= variants:
            break
        variants |= reduced
    return any(fnmatch.fnmatchcase(candidate, p) for p in variants)


def covers(declared, target):
    declared, target = path_pattern(declared).casefold(), path_pattern(target).casefold()
    if declared == target:
        return True
    if not re.search(r'[*?\[]', declared):
        return target.startswith(declared + '/')
    return not re.search(r'[*?\[]', target) and matches(declared, target)


def overlaps(left, right):
    """Conservative glob intersection, with directory prefix reservations."""
    left, right = path_pattern(left).casefold(), path_pattern(right).casefold()
    if matches(left, right) or matches(right, left):
        return True
    wildcard = re.compile(r'[*?\[]')
    if not wildcard.search(left) and (right.startswith(left + '/') or left == right):
        return True
    if not wildcard.search(right) and left.startswith(right + '/'):
        return True
    # Wildcard patterns cannot be exhaustively enumerated. Shared literal
    # directory prefixes are a potential conflict, never an edit grant.
    if wildcard.search(left) and wildcard.search(right):
        prefix_left = wildcard.split(left, 1)[0].rsplit('/', 1)[0]
        prefix_right = wildcard.split(right, 1)[0].rsplit('/', 1)[0]
        return prefix_left == prefix_right or prefix_left.startswith(prefix_right + '/') or prefix_right.startswith(prefix_left + '/')
    return False


def atomic_write(path, text):
    no_links(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix='.' + path.name + '-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(handle, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def save(path, row):
    atomic_write(path, json.dumps(row, ensure_ascii=False, indent=2) + '\n')


@contextmanager
def registry_lock(directory):
    """OS-released byte lock for read/modify/board publication; no lease role."""
    no_links(directory)
    directory.mkdir(parents=True, exist_ok=True)
    lock_path = directory / '.board.lock'
    no_links(lock_path)
    with lock_path.open('a+b') as stream:
        if stream.tell() == 0:
            stream.write(b'0')
            stream.flush()
        deadline = time.monotonic() + 10
        while True:
            try:
                stream.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise ValueError('registry-busy')
                time.sleep(0.05)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == 'nt':
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def stale(row):
    stamp = datetime.fromisoformat(row['heartbeat_at'])
    if stamp.tzinfo is None:
        raise ValueError('timezone-required')
    return row['status'] in OPEN and (datetime.now(timezone.utc) - stamp).total_seconds() >= STALE_SECONDS


def load_rows(directory):
    result = []
    if directory.exists():
        no_links(directory)
        for path in sorted(directory.glob('*.json')):
            no_links(path)
            row = json.loads(path.read_text(encoding='utf-8-sig'))
            if row.get('schema') != SCHEMA or row.get('status') not in STATES:
                raise ValueError('invalid-registry-record')
            validate_row(row)
            if path.name != f"{row['agent']}-{row['session_id']}.json":
                raise ValueError('record-identity-mismatch')
            row['stale'] = stale(row)
            result.append(row)
    return result


def validate_row(row):
    if row.get('agent') not in AGENTS:
        raise ValueError('invalid-agent')
    safe_id(row.get('session_id'))
    row['files_write'] = paths(row.get('files_write', []))
    row['files_read_heavy'] = paths(row.get('files_read_heavy', []))
    row['outputs'] = paths(row.get('outputs', []))
    for pattern in row['files_write'] + row['files_read_heavy'] + row['outputs']:
        path_pattern(pattern)
    row['topics'] = list(dict.fromkeys(safe_id(item) for item in row.get('topics', [])))
    if type(row.get('needs_restart')) is not bool:
        raise ValueError('restart-boolean-required')
    goal = row.get('goal', '')
    if not isinstance(goal, str) or not goal or len(goal) > 400 or '\n' in goal or re.search(r'(?i)(?:api[_-]?key|password|secret|authorization)\s*[:=]', goal):
        raise ValueError('invalid-or-sensitive-goal')
    stamp = datetime.fromisoformat(row['started_at'])
    if stamp.tzinfo is None:
        raise ValueError('timezone-required')


def findings_for(mine, rows):
    findings = []
    for peer in rows:
        if (peer['agent'], peer['session_id']) == (mine['agent'], mine['session_id']) or peer['status'] not in OPEN or peer['stale']:
            continue
        early, late = sorted((mine, peer), key=lambda r: (r['started_at'], r['agent'], r['session_id']))
        shared = [p for p in mine['files_write'] if any(overlaps(p, q) for q in peer['files_write'])]
        base = {'peer': peer['session_id'], 'peer_agent': peer['agent'], 'priority': early['session_id'], 'later': late['session_id'], 'mine_later': late is mine}
        if shared:
            findings.append(dict(base, kind='CONFLICT', files=shared))
        topics = sorted(set(mine['topics']) & set(peer['topics']))
        if topics:
            findings.append(dict(base, kind='DUPLICATE', topics=topics, outputs=early['outputs']))
        if mine['needs_restart'] and peer['needs_restart']:
            findings.append(dict(base, kind='BATCH'))
    return findings


def board(directory, rows):
    def cell(value):
        return str(value).replace('|', '\\|').replace('\n', ' ').replace('\r', ' ')
    # Closed and stale peers never affect conflict scoring. The full ledger
    # is still included in the published board and archive.
    open_rows = [r for r in rows if r['status'] in OPEN and not r['stale']]
    rows = sorted(rows, key=lambda row: (-sum(f['kind'] == 'CONFLICT' for f in findings_for(row, open_rows)), row['started_at'], row['session_id']))
    closed_rows = [r for r in rows if r not in open_rows]
    # Keep open rows plus at most the newest 15 closed/stale rows on BOARD.md to prevent context bloat;
    # full historical closed/stale entries remain archived in BOARD_ARCHIVE.md.
    closed_sorted = sorted(closed_rows, key=lambda r: (r.get('heartbeat_at') or r['started_at'], r['session_id']))
    recent_closed = closed_sorted[-15:]
    archived_rows = closed_sorted[:-15]
    visible_rows = [r for r in rows if r in open_rows or r in recent_closed]
    header = ['# Session Intent Board', '', 'Generated; plans only. Existing source leases remain authoritative.', '', '| Session | Agent | Status | Risk | Goal | Write paths | Outputs |', '|---|---|---|---|---|---|---|']
    def render_row(row):
        kinds = sorted({f['kind'] for f in findings_for(row, open_rows)}) if row['status'] in OPEN and not row['stale'] else []
        values = [row['session_id'], row['agent'], 'STALE' if row['stale'] else row['status'], ','.join(kinds) or '-', row['goal'], ', '.join(row['files_write']), ', '.join(row['outputs'])]
        return '| ' + ' | '.join(cell(v) for v in values) + ' |'
    lines = header + [render_row(r) for r in visible_rows]
    if archived_rows:
        lines += ['', f"> Archived historical closed/stale rows: {len(archived_rows)} (see data/agent-intents/BOARD_ARCHIVE.md)."]
        arch_lines = ['# Session Intent Board Archive', '', f"> Closed/stale historical intents ({len(archived_rows)} rows)", '', '| Session | Agent | Status | Risk | Goal | Write paths | Outputs |', '|---|---|---|---|---|---|---|'] + [render_row(r) for r in archived_rows]
        atomic_write(directory / 'BOARD_ARCHIVE.md', '\n'.join(arch_lines) + '\n')
    atomic_write(directory / 'BOARD.md', '\n'.join(lines) + '\n')


def read_input(path):
    path = Path(path).absolute()
    no_links(path)
    path = path.resolve(strict=True)
    if path.stat().st_size > 1024 * 1024 or any(p.casefold() in ('.secrets', '.git') or p.casefold().startswith('.env') for p in path.parts) or path.suffix.lower() not in ('.txt', '.md', '.json'):
        raise ValueError('input-path-refused')
    return path, path.read_text(encoding='utf-8-sig')


def brief_paths(text, *, undeclared=None):
    selected, in_allowed, declared = [], False, False
    for line in text.splitlines():
        allowed = bool(re.search(r'수정\s*허용|변경\s*허용|files_write|allowed_write_paths|FILES_TOUCHED|쓰기\s*(?:범위|대상)', line, re.I))
        if allowed:
            in_allowed = True
            declared = True
        elif re.match(r'\s*(?:#{1,6}\s|[-*]\s[^`]*(?:금지|보호|비용|규칙)|W\d+\.)', line):
            in_allowed = False
        if not in_allowed:
            continue
        # Strip inline CLI invocation fragments (quoted or nested, e.g. `python -B "scripts/orch/intent/intent.py"`)
        # before scraping explicit allowlisted file paths.
        scan_line = re.sub(
            r'\b(?:python3?|py|powershell|pwsh)\s+(?:-[A-Za-z0-9_-]+(?:\s+["\']?(?![A-Za-z_][\w.-]*[/\\])[A-Za-z0-9_.-]+["\']?)?\s+)*["\']?(?:[A-Za-z0-9_.-]+[/\\])*[A-Za-z_][\w.-]*\.(?:py|ps1)["\']?',
            ' ',
            line,
            flags=re.I,
        )
        scan_line = re.sub(
            r'-File\s+["\']?(?:[A-Za-z0-9_.-]+[/\\])*[A-Za-z_][\w.-]*\.ps1["\']?',
            ' ',
            scan_line,
            flags=re.I,
        )
        # Resolve explicit bare names only; prose references are not write scopes.
        for name in re.findall(r'(?<![\w/\\.-])([A-Za-z_][\w.-]*\.(?:java|py|ps1))\b', scan_line):
            candidate = HOT_PATHS.get(name)
            if candidate is None and (REPO / 'scripts' / name).is_file():
                candidate = 'scripts/' + name
            if candidate:
                selected.append(candidate)
        for match in re.finditer(r'(?:[A-Za-z]:[\\/])?(?:\.?[A-Za-z_][A-Za-z0-9_.-]*[\\/])+[A-Za-z0-9_.*?\[\]\\/-]*|\b(?:AGENTS\.md|GEMINI\.md|push_board\.py)\b', scan_line):
            value = match.group().rstrip('\\/')
            try:
                value = path_pattern(value)
                first = value.split('/')[0]
                if first in ('scripts', 'configs', 'tools', 'docs', 'main', 'src', 'data', 'var', 'static', '__patch_drop__', '.agents', '.codex', '.grok', '.devin', '.windsurf') or value in ('AGENTS.md', 'GEMINI.md') or (REPO / value).is_file():
                    selected.append(value)
            except ValueError:
                continue
        if allowed and re.match(r'\s*[-*]\s', line):
            in_allowed = False  # Inline allowlist does not absorb subsequent prose.
    if not declared and undeclared is not None:
        return undeclared
    selected = list(dict.fromkeys(selected))
    try:
        from scripts.orch.plan import allowed_paths
        # Feed only the already bounded explicit allowlist. C's extractor
        # normalizes directory paths; root rule pointers need supplementation.
        parsed = set(allowed_paths('- 수정 허용: ' + ', '.join(selected)))
        directory_scopes = [p for p in selected if p.lower() in parsed]
        pointers = [p for p in selected if p.lower() not in parsed]
        return directory_scopes + pointers
    except ImportError:
        return selected  # Minimal interface while C is still being created.


def report_row(text):
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.S)
        if not match:
            raise ValueError('report-intent-block-required')
        payload = json.loads(match.group(1))
    if not isinstance(payload, dict):
        raise ValueError('report-object-required')
    return payload.get('intent', payload)


def brief_goal(text):
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if re.match(r'^##\s+0[.]\s*한\s*줄\s*목표\s*$', line):
            for value in lines[index + 1:]:
                if value.strip():
                    return value.strip() if not value.lstrip().startswith('#') else ''
    return next((line[2:].strip() for line in lines if line.startswith('# ')), '')


def central_claim_conflicts(root, row):
    from scripts import central_exec_coordinator as coord

    store = coord.Store(root / 'var/central-coord')
    try:
        no_links(store.state_path)
        no_links(store.lock_path)
        with store.mutex(read_only=True):
            claims = store.load()['claims']
        if not isinstance(claims, list):
            raise ValueError('invalid-claims')
        checked_at = coord.utc_now()
        for claim in claims:
            owner = claim.get('taskId') or claim['worker']
            if row['session_id'] in (owner, claim['worker']) or not coord._owner_live(claim, checked_at):
                continue
            targets = paths(claim['paths'])
            shared = [p for p in row['files_write'] if any(overlaps(p, q) for q in targets)]
            if shared:
                yield {'kind': 'CONFLICT', 'peer': owner, 'priority': owner,
                       'later': row['session_id'], 'mine_later': True,
                       'files': shared, 'source': 'central-coord'}
    except (coord.CoordError, OSError, ValueError, TypeError, KeyError, AttributeError):
        raise ValueError('central-claim-inventory-unavailable') from None


def launch_conflicts(root, row, rows):
    # Time alone cannot prove a dispatched process has ended. Keep its
    # reservation until the dispatch finally path records done/abandoned.
    reserved = {(r['agent'], r['session_id']) for r in rows
                if r['status'] in OPEN and r.get('launch_reserved') and not r.get('queued_behind')}
    candidates = [dict(r, stale=False) if (r['agent'], r['session_id']) in reserved else r for r in rows]
    admitted = reserved | {(r['agent'], r['session_id']) for r in rows if r['status'] == 'ACTIVE' and not r['stale']}
    findings = []
    for finding in findings_for(row, candidates):
        if finding['kind'] != 'CONFLICT':
            continue
        peer = finding['peer']
        if (finding['peer_agent'], peer) in admitted:
            finding.update(priority=peer, later=row['session_id'], mine_later=True)
        if finding['mine_later']:
            findings.append(finding)
    locks = root / '__patch_drop__/source-edit-locks'
    no_links(locks)
    for directory in sorted(locks.glob('*.lock')):
        path = directory / 'lease.json'
        no_links(path)
        try:
            lease = json.loads(path.read_text(encoding='utf-8-sig'))
            owner = lease.get('taskId') or lease.get('ownerId') or directory.stem
            if owner == row['session_id']:
                continue
            targets = []
            for value in lease['targetPaths']:
                value = value.replace('\\', '/')
                prefix = root.as_posix().rstrip('/') + '/'
                if value.casefold().startswith(prefix.casefold()):
                    value = value[len(prefix):]
                targets.append(path_pattern(value))
            shared = [p for p in row['files_write'] if any(overlaps(p, q) for q in targets)]
        except (ValueError, OSError, KeyError, TypeError, AttributeError):
            raise ValueError('lease-inventory-unavailable') from None
        # Unknown/expired owner reservations still block; only native recovery
        # may release them. This gate never deletes or acquires source leases.
        if shared:
            findings.append({'kind': 'CONFLICT', 'peer': owner, 'priority': owner,
                             'later': row['session_id'], 'mine_later': True,
                             'files': shared, 'source': 'lease'})
    if row['files_write']:
        findings.extend(central_claim_conflicts(root, row))
    eta = {r['session_id']: r.get('eta') or r['started_at'] for r in rows}
    return sorted(findings, key=lambda f: (eta.get(f['peer'], '9999'), f['peer']))


def declare_row(args):
    source = {}
    if args.from_report:
        _, text = read_input(args.from_report)
        source = report_row(text)
    brief, extracted, title = None, [], ''
    if args.brief:
        path, text = read_input(args.brief)
        brief = {'file': path.name, 'sha12': hashlib.sha256(path.read_bytes()).hexdigest()[:12]}
        extracted = brief_paths(text)
        title = brief_goal(text)
    stamp = now()
    identity = args.session_id or source.get('session_id') or (f"{Path(args.brief).stem}-{os.getpid()}"[-100:] if brief else None)
    goal = args.goal or source.get('goal') or title or (f"Implement {brief['file']}" if brief else '')
    if title and re.search(r'(?i)read(?:ing)?\s+(?:the\s+)?goal|intake|목표.*읽기', goal):
        goal = title
    row = {'schema': SCHEMA, 'agent': args.agent or source.get('agent', 'codex'), 'session_id': identity, 'brief': brief, 'goal': goal, 'files_write': list(source.get('files_write', [])) + extracted + args.write, 'files_read_heavy': list(source.get('files_read_heavy', [])) + args.read_heavy, 'topics': list(source.get('topics', [])) + args.topic, 'needs_restart': args.needs_restart or source.get('needs_restart', False), 'started_at': stamp, 'heartbeat_at': stamp, 'eta': args.eta or source.get('eta'), 'status': args.status, 'outputs': [], 'events': [], 'stale': False}
    validate_row(row)
    return row


def select_row(rows, args):
    candidates = [row for row in rows if row['session_id'] == args.session_id and (not args.agent or row['agent'] == args.agent)]
    if len(candidates) != 1:
        raise ValueError('session-not-found-or-ambiguous')
    return candidates[0]


def coordination(root, row, findings):
    """Persist idempotent pending tickets if C's command is not yet present."""
    result = []
    for finding in findings:
        if not finding['mine_later']:
            continue
        action = {'CONFLICT': 'queue', 'DUPLICATE': 'know', 'BATCH': 'restart_window'}[finding['kind']]
        key = hashlib.sha256(json.dumps([row['agent'], row['session_id'], finding], sort_keys=True).encode()).hexdigest()[:20]
        path = root / 'data/agent-queue/session-intents' / (key + '.json')
        payload = {'schema': 'demo1.intent-coordination-request.v1', 'action': action, 'status': 'PENDING', 'session_id': row['session_id'], 'finding': finding, 'created_at': now()}
        no_links(path)
        if not path.exists():
            save(path, payload)
        receipt = {'action': action, 'ticket': path.relative_to(root).as_posix(), 'status': 'PENDING'}
        try:
            from scripts.orch import queue, know, restart_window
            owner = f"{row['agent']}-{row['session_id']}"[:100]
            if action == 'queue':
                ticket_id = 'intent-' + key
                # C's queue uses concrete prefix reservations, not globs.
                targets = [re.split(r'[*?\[]', p, maxsplit=1)[0].rsplit('/', 1)[0] if re.search(r'[*?\[]', p) else p for p in finding['files']]
                if not all(targets):
                    raise ValueError('queue-concrete-prefix-required')
                ticket = next((t for t in queue.tickets(root) if t['id'] == ticket_id), None)
                if ticket is None:
                    ticket = queue.add(root, ticket_id, owner, targets, [])
                receipt.update(status='QUEUED', queue_id=ticket['id'])
            elif action == 'know':
                maps = [m for topic in finding['topics'] for m in know.lookup(root, topic)]
                current = [m for m in maps if m['current'] and (not finding['outputs'] or m['path'] in finding['outputs'])]
                receipt.update(status='REUSE' if current else 'EVIDENCE_NEEDED', maps=list({m['path']: m for m in current}.values()))
            else:
                request = restart_window.request(root, owner)
                receipt.update(status='REQUESTED', pending=request['pending'])
        except ImportError:
            receipt['reason'] = 'orch-interface-unavailable'
        except (ValueError, OSError, KeyError) as error:
            receipt.update(status='EVIDENCE_NEEDED', reason='orch-integration-not-completed')
        result.append(receipt)
    return result


def execute(args):
    root = Path(args.root).absolute()
    no_links(root)
    root = root.resolve(strict=True)
    directory = root / 'data/agent-intents'
    no_links(directory)
    declared = declare_row(args) if args.command == 'declare' else None
    if declared is not None and args.dry_run:
        if args.launch_gate:
            hits = launch_conflicts(root, declared, load_rows(directory))
            return {'status': 'WARN' if hits else 'PASS', 'dry_run': True, 'intent': declared,
                    'findings': hits, 'verdict': 'QUEUED_BEHIND ' + hits[0]['peer'] if hits else 'GO'}, 3 if hits else 0
        return {'status': 'PASS', 'dry_run': True, 'intent': declared, 'findings': findings_for(declared, load_rows(directory))}, 0
    with registry_lock(directory):
        rows = load_rows(directory)
        result, code = {'status': 'PASS'}, 0
        if args.command == 'declare':
            row = declared
            path = directory / f"{row['agent']}-{row['session_id']}.json"
            if path.exists():
                existing = select_row(rows, args)
                if not args.resume or not args.launch_gate or existing['status'] != 'WAITING':
                    raise ValueError('session-already-declared')
                if any(existing[key] != row[key] for key in ('brief','goal','files_write','topics')):
                    raise ValueError('resume-plan-mismatch')
                row = existing
                row.update(status='ACTIVE', heartbeat_at=now(), stale=False)
                row.pop('queued_behind', None)
            else:
                row['started_at'] = row['heartbeat_at'] = now()
            if args.launch_gate:
                hits = launch_conflicts(root, row, rows)
                if hits:
                    row.update(status='WAITING', queued_behind=hits[0]['peer'])
                    row.pop('launch_reserved', None)
                else:
                    row['launch_reserved'] = True
                result.update(verdict='QUEUED_BEHIND ' + hits[0]['peer'] if hits else 'GO',
                              findings=hits, actions=coordination(root, row, hits))
                code = 3 if hits else 0
            save(path, row)
            rows = [r for r in rows if (r['agent'],r['session_id']) != (row['agent'],row['session_id'])] + [row]
            result['intent'] = row
        elif args.command in ('heartbeat', 'done', 'check', 'lease-sync'):
            row = select_row(rows, args)
            if args.command == 'check':
                findings = findings_for(row, rows) if row['status'] in OPEN and not row['stale'] else []
                deferred = list(dict.fromkeys(p for finding in findings if finding['kind'] == 'CONFLICT' and finding['mine_later'] for p in finding['files']))
                result.update(findings=findings, deferred_files=deferred, proceed_files=[p for p in row['files_write'] if p not in deferred], actions=[] if args.dry_run else coordination(root, row, findings))
                code = 2 if findings else 0
            elif args.command == 'lease-sync':
                if row['status'] not in OPEN:
                    raise ValueError('session-already-closed')
                _, text = read_input(args.manifest)
                manifest = json.loads(text)
                targets = paths(t['path'] for t in manifest['targets'])
                added = [p for p in targets if not any(covers(q, p) for q in row['files_write'])]
                row['files_write'].extend(added)
                if added:
                    row['events'].append({'kind': 'SCOPE_EXPAND', 'at': now(), 'files': added})
                result.update(added=added, warning='SCOPE_EXPAND' if added else None)
                code = 2 if added else 0
                save(directory / f"{row['agent']}-{row['session_id']}.json", row)
            else:
                if row['status'] not in OPEN:
                    raise ValueError('session-already-closed')
                row.update(heartbeat_at=now(), stale=False)
                if args.command == 'done':
                    row.update(status=args.status, outputs=paths(args.output))
                elif args.status:
                    row['status'] = args.status
                save(directory / f"{row['agent']}-{row['session_id']}.json", row)
                result['intent'] = row
        elif args.command == 'gc':
            result['stale_sessions'] = [row['session_id'] for row in rows if row['stale']]
            for row in rows:
                save(directory / f"{row['agent']}-{row['session_id']}.json", row)
            code = 2 if result['stale_sessions'] else 0
        elif args.command == 'board':
            result['sessions'] = len(rows)
        if args.command != 'check' or not args.dry_run:
            board(directory, rows)
        result.update(status='WARN' if code in (2, 3) else 'PASS', command=args.command, board='data/agent-intents/BOARD.md')
        return result, code


class IntentParser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps({'status': 'FAIL', 'reason': 'invalid-arguments'}))
        print('intent: FAIL')
        raise SystemExit(1)


def parser():
    cli = IntentParser(description=__doc__)
    cli.add_argument('--root', default=str(REPO))
    commands = cli.add_subparsers(dest='command', required=True)
    p = commands.add_parser('declare', help='Declare one plan; explicit allowlist only')
    p.add_argument('--agent', choices=AGENTS)
    p.add_argument('--session-id')
    p.add_argument('--brief')
    p.add_argument('--from-report')
    p.add_argument('--goal')
    p.add_argument('--write', action='append', default=[])
    p.add_argument('--read-heavy', action='append', default=[])
    p.add_argument('--topic', action='append', default=[])
    p.add_argument('--needs-restart', action='store_true')
    p.add_argument('--eta')
    p.add_argument('--status', choices=sorted(OPEN), default='ACTIVE')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--launch-gate', action='store_true', help='Serialize launch admission against plans and native leases; overlap exits 3')
    p.add_argument('--resume', action='store_true', help='Retry the identical WAITING launch plan; never relaunch ACTIVE')
    for command in ('check', 'heartbeat', 'done', 'lease-sync'):
        p = commands.add_parser(command)
        p.add_argument('--agent', choices=AGENTS)
        p.add_argument('--session-id', required=True)
        if command == 'check':
            p.add_argument('--dry-run', action='store_true')
        elif command == 'heartbeat':
            p.add_argument('--status', choices=sorted(OPEN))
        elif command == 'done':
            p.add_argument('--status', choices=('DONE', 'ABANDONED'), default='DONE')
            p.add_argument('--output', action='append', default=[])
        else:
            p.add_argument('--manifest', required=True)
    commands.add_parser('board', help='Publish BOARD.md in risk order')
    commands.add_parser('gc', help='Mark stale plans; never delete declarations')
    return cli


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    args = parser().parse_args(argv)
    try:
        result, code = execute(args)
    except (ValueError, OSError, KeyError, TypeError) as error:
        reason = str(error) if type(error) is ValueError and re.fullmatch('[a-z-]+', str(error)) else 'invalid-input-or-registry'
        result, code = {'status': 'FAIL', 'reason': reason, 'command': args.command}, 1
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    print(f"intent {args.command}: {result['status']}")
    return code


if __name__ == '__main__':
    raise SystemExit(main())
