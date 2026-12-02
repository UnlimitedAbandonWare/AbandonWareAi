#!/usr/bin/env python3
"""_archive_stale_bak.py - move-not-delete archiver for stale .bak files and
inactive source trees (demo-1 fleet8 w6).

Why: glob-filtered agent searches (`rg -g '*.bak*'`) surface 38+ stale backup
copies that bloat context and produce false hits. Deleting them removes any
rollback path, so they are MOVED into `<root>/.archive/` preserving their
repo-relative paths, with a JSONL manifest for 100% restoration.

.archive/ is a leading-dot directory: default `rg`/`rg --files` traversals skip
hidden dirs, so archived files stop appearing in searches even though they are
still gitignored by the repo-level `*.bak*` rules.

Usage:
  python -B scripts/_archive_stale_bak.py            # plan only (== --dry-run)
  python -B scripts/_archive_stale_bak.py --dry-run  # plan only, exit 0
  python -B scripts/_archive_stale_bak.py --apply    # perform the moves
  python -B scripts/_archive_stale_bak.py --list     # print candidates only
  python -B scripts/_archive_stale_bak.py --rollback [MANIFEST.jsonl]
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHIVE_DIRNAME = '.archive'
STALE_RE = re.compile(r'\.(bak|orig)([-_.].*)?$', re.I)

# Inactive/reference source trees named by the brief / runtime boundary map.
# java_clean currently holds only .gitkeep; its content already lives under
# app/quarantine/java_clean_legacy (gitignored, invisible to plain rg).
INACTIVE_DIRS = [
    'app/src/main/java_clean',
]

# Advisory-only: already quarantined / inactive but intentionally NOT moved.
ADVISORY_DIRS = [
    'app/quarantine/java_clean_legacy',  # gitignored, rg-invisible, tracked
    'project/src/main/java',             # declared inactive/reference in AGENTS.md
]

# Never move anything under these relative dir prefixes (evidence trees,
# generated output, secrets, VCS). Hidden dirs are excluded separately.
DENY_DIR_PREFIXES = (
    'data/',            # agent evidence/ledger tree, not source
    'bin/',             # Eclipse output mirror (regenerable)
    'build/', 'out/', 'target/',
    'scratch/', 'candidate-artifacts/',
    'run/', 'logs/', 'backups/',
    'legacy-quarantine/', '__archive__/', ARCHIVE_DIRNAME + '/',
    'node_modules/', '__pycache__/', '.gradle/', '.next/',
    'gradle-user-home/', 'var/rag-launcher/',
    '_patch_artifacts/', 'docs/agent/',
)
# Basenames that must never be archived regardless of location.
DENY_BASENAMES = {'.env', 'auth.json', 'shared.env'}
DENY_SUBSTR = ('.secrets/', 'config/secrets/', '.env.')


def _rel(path):
    return os.path.relpath(path, ROOT).replace('\\', '/')


def _is_hidden_relpath(rel):
    return any(part.startswith('.') for part in rel.split('/'))


def _denied(rel):
    low = rel.lower() + '/'
    if any(low.startswith(p) for p in DENY_DIR_PREFIXES):
        return True
    base = rel.rsplit('/', 1)[-1]
    if base in DENY_BASENAMES:
        return True
    if any(s in low for s in DENY_SUBSTR):
        return True
    return False


def rg_visible_candidates():
    """Files reachable by rg traversal and whitelisted by -g '*.bak*'.

    Mirrors what agents actually hit with glob filters. Returns None when rg
    is unavailable so the caller can fall back to a filesystem walk.
    """
    try:
        out = subprocess.run(
            ['rg', '--files', '-g', '*.bak*', '-g', '*.orig*'],
            cwd=ROOT, capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode not in (0, 1):
        return None
    hits = [ln.strip().replace('\\', '/') for ln in out.stdout.splitlines()]
    return sorted({h for h in hits if STALE_RE.search(h.rsplit('/', 1)[-1])})


def walk_candidates():
    """Filesystem fallback approximating the same set: skip hidden dirs and
    pruned trees, keep .bak/.orig basenames outside denied prefixes."""
    hits = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [
            d for d in dirnames
            if not d.startswith('.') and not _denied(_rel(dirpath) + '/' + d)
        ]
        rel_dir = _rel(dirpath)
        if rel_dir != '.' and _denied(rel_dir):
            dirnames[:] = []
            continue
        for name in filenames:
            if not STALE_RE.search(name):
                continue
            rel = (rel_dir + '/' + name).lstrip('./')
            if not _is_hidden_relpath(rel) and not _denied(rel):
                hits.append(rel)
    return sorted(set(hits))


def sha256(path, limit=8 * 1024 * 1024):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        h.update(fh.read(limit))
    return h.hexdigest()


def build_plan():
    cands = rg_visible_candidates()
    source = 'rg -g whitelist'
    if cands is None:
        cands = walk_candidates()
        source = 'filesystem walk fallback'
    plan = []
    for rel in cands:
        src = os.path.join(ROOT, *rel.split('/'))
        if not os.path.isfile(src):
            continue
        plan.append({
            'src': rel,
            'dst': ARCHIVE_DIRNAME + '/' + rel,
            'size': os.path.getsize(src),
            'kind': 'stale-bak',
        })
    for d in INACTIVE_DIRS:
        absd = os.path.join(ROOT, *d.split('/'))
        if os.path.isdir(absd):
            entries = os.listdir(absd)
            plan.append({
                'src': d,
                'dst': ARCHIVE_DIRNAME + '/' + d,
                'size': 0,
                'kind': 'inactive-dir',
                'entries': len(entries),
                'note': 'contains only %s' % entries if len(entries) <= 3 else '',
            })
    return plan, source


def write_archive_meta(plan, ts):
    adir = os.path.join(ROOT, ARCHIVE_DIRNAME)
    os.makedirs(adir, exist_ok=True)
    with open(os.path.join(adir, '.gitignore'), 'w', encoding='utf-8') as fh:
        fh.write('*\n.*\n')
    with open(os.path.join(adir, '.ignore'), 'w', encoding='utf-8') as fh:
        fh.write('*\n')
    mpath = os.path.join(adir, 'MANIFEST-%s.jsonl' % ts)
    with open(mpath, 'w', encoding='utf-8', newline='\n') as fh:
        for e in plan:
            fh.write(json.dumps(e, ensure_ascii=False) + '\n')
    return mpath


def apply(plan, ts):
    moved, skipped = [], []
    for e in plan:
        src = os.path.join(ROOT, *e['src'].split('/'))
        dst = os.path.join(ROOT, *e['dst'].split('/'))
        if not os.path.exists(src):
            skipped.append((e['src'], 'src missing'))
            continue
        if os.path.exists(dst):
            skipped.append((e['src'], 'dst exists'))
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if e['kind'] == 'stale-bak':
            e['sha256'] = sha256(src)
        shutil.move(src, dst)
        moved.append(e)
    mpath = write_archive_meta(moved, ts)
    return moved, skipped, mpath


def rollback(mpath):
    if mpath is None:
        adir = os.path.join(ROOT, ARCHIVE_DIRNAME)
        mans = sorted(
            f for f in os.listdir(adir)
            if f.startswith('MANIFEST-') and f.endswith('.jsonl')
        )
        if not mans:
            print('rollback: no MANIFEST-*.jsonl found', file=sys.stderr)
            return 2
        mpath = os.path.join(adir, mans[-1])
    restored = skipped = 0
    with open(mpath, encoding='utf-8') as fh:
        for line in fh:
            e = json.loads(line)
            dst = os.path.join(ROOT, *e['dst'].split('/'))
            src = os.path.join(ROOT, *e['src'].split('/'))
            if not os.path.exists(dst) or os.path.exists(src):
                skipped += 1
                continue
            os.makedirs(os.path.dirname(src), exist_ok=True)
            shutil.move(dst, src)
            restored += 1
    print('rollback: restored=%d skipped=%d manifest=%s' % (restored, skipped, mpath))
    return 0


def main(argv):
    ap = argparse.ArgumentParser(description='move-not-delete archiver for stale .bak/.orig files and inactive source dirs')
    ap.add_argument('--dry-run', action='store_true', help='plan only (default)')
    ap.add_argument('--apply', action='store_true', help='perform the moves')
    ap.add_argument('--list', action='store_true', help='print candidates only')
    ap.add_argument('--rollback', nargs='?', const='', metavar='MANIFEST.jsonl',
                    help='restore from manifest (latest if path omitted)')
    a = ap.parse_args(argv)

    if a.rollback is not None:
        return rollback(a.rollback or None)

    plan, source = build_plan()
    ts = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    files = [e for e in plan if e['kind'] == 'stale-bak']
    dirs = [e for e in plan if e['kind'] == 'inactive-dir']
    total = sum(e['size'] for e in files)

    if a.list:
        for e in plan:
            print(e['src'])
        return 0

    mode = 'APPLY' if a.apply else 'DRY-RUN'
    print('[%s] archive plan (discovery=%s)' % (mode, source))
    print('  stale .bak/.orig files : %d (%.1f KiB)' % (len(files), total / 1024.0))
    print('  inactive dirs          : %d' % len(dirs))
    for e in dirs:
        print('    dir %s -> %s  entries=%s %s' % (e['src'], e['dst'], e.get('entries'), e.get('note', '')))
    for e in files:
        print('    %s -> %s (%d B)' % (e['src'], e['dst'], e['size']))
    for d in ADVISORY_DIRS:
        absd = os.path.join(ROOT, *d.split('/'))
        if os.path.isdir(absd):
            n = sum(len(fs) for _, _, fs in os.walk(absd))
            print('  advisory (not moved, already quarantined/inactive): %s  files=%d' % (d, n))
    if not a.apply:
        print('[%s] no changes made. Re-run with --apply to move into %s/' % (mode, ARCHIVE_DIRNAME))
        print('PASS')
        return 0
    moved, skipped, mpath = apply(plan, ts)
    print('moved=%d skipped=%d manifest=%s' % (len(moved), len(skipped), _rel(mpath)))
    for s, why in skipped:
        print('  SKIP %s (%s)' % (s, why))
    print('PASS')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
