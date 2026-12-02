# -*- coding: utf-8 -*-
"""g2_drift_detector.py - read-only source<->build<->runtime drift detector for demo-1.

Checks, against the live 18180 runtime:
  1. cp000 = first classpath entry (copied main classes dir) of the release named in
     run/g2-runtime/main.json.
  2. For every top-level .class in cp000 (name without '$'), map to
     main/java/<pkg>/<Name>.java and flag:
       MISSING_SOURCE  - .class present but .java absent
       SOURCE_NEWER    - .java mtime > .class mtime + 60 s
       ORPHAN_SOURCE   - .java present but matching top-level .class absent (optional)
  3. Compare cp000 vs build/desktop-meta-display/classes/java/main by sha256:
     changed / only-in-cp000 / only-in-build.
  4. Summary counts + top-50 items + ok bool.

Stdlib only. Read-only: writes nothing except an optional --out JSON file;
default prints JSON to stdout. Skips unreadable dirs. Exit 0 always unless crash.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN_JSON = os.path.join(ROOT, 'run', 'g2-runtime', 'main.json')
MAIN_JAVA = os.path.join(ROOT, 'main', 'java')
BUILD_CLASSES = os.path.join(ROOT, 'build', 'desktop-meta-display', 'classes', 'java', 'main')
GRACE_SEC = 60
TOP = 50
CHUNK = 1 << 20

KST = dt.timezone(dt.timedelta(hours=9))


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for blk in iter(lambda: f.read(CHUNK), b''):
            h.update(blk)
    return h.hexdigest()


def walk_files(base, errors, tag):
    """Yield (relpath, fullpath) for regular files under base; skip unreadable dirs."""
    if not os.path.isdir(base):
        errors.append('%s: not a directory: %s' % (tag, base))
        return
    stack = [base]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError as e:
            errors.append('%s: unreadable dir %s: %s' % (tag, cur, e))
            continue
        for ent in entries:
            try:
                if ent.is_dir(follow_symlinks=False):
                    stack.append(ent.path)
                elif ent.is_file(follow_symlinks=False):
                    yield os.path.relpath(ent.path, base), ent.path
            except OSError as e:
                errors.append('%s: stat failed %s: %s' % (tag, ent.path, e))


def norm_rel(rel):
    return rel.replace(os.sep, '/')


def mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def main():
    ap = argparse.ArgumentParser(description='demo-1 g2 source/build/runtime drift detector (read-only)')
    ap.add_argument('--out', help='write JSON result to this path instead of stdout')
    ap.add_argument('--main-json', default=MAIN_JSON)
    ap.add_argument('--main-java', default=MAIN_JAVA)
    ap.add_argument('--build-classes', default=BUILD_CLASSES)
    ap.add_argument('--grace-sec', type=int, default=GRACE_SEC)
    ap.add_argument('--expect-missing', nargs='*', default=[],
                    help='dotted class names expected in MISSING_SOURCE; reported per name')
    args = ap.parse_args()

    t0 = time.time()
    errors = []
    items = {k: [] for k in ('missingSource', 'sourceNewer', 'orphanSource',
                             'changed', 'onlyInCp000', 'onlyInBuild')}
    counts = {}

    # -- 1. resolve live runtime cp000 --------------------------------------
    release_path = None
    release_id = None
    cp000 = None
    try:
        with open(args.main_json, encoding='utf-8') as f:
            mj = json.load(f)
        release_path = mj.get('release')
        if release_path:
            release_id = os.path.basename(release_path.rstrip('\\/'))
            cp000 = os.path.join(release_path, 'cp000')
        else:
            errors.append('main.json: no "release" key')
    except Exception as e:
        errors.append('main.json read failed %s: %s' % (args.main_json, e))

    # -- 2. top-level .class in cp000 vs main/java ---------------------------
    cp_toplevel = {}   # rel '.class' path (posix) -> full path
    cp_class_mtimes = {}
    inner_skipped = 0
    if cp000 and os.path.isdir(cp000):
        for rel, full in walk_files(cp000, errors, 'cp000'):
            rel = norm_rel(rel)
            if not rel.endswith('.class'):
                continue
            base = os.path.basename(rel)
            if '$' in base:
                inner_skipped += 1
                continue
            cp_toplevel[rel] = full
    elif cp000:
        errors.append('cp000: not a directory: %s' % cp000)

    main_java = args.main_java
    src_index = set()  # rel '.java' paths (posix) present under main/java
    for rel, _full in walk_files(main_java, errors, 'mainJava'):
        rel = norm_rel(rel)
        if rel.endswith('.java'):
            src_index.add(rel)

    for rel_class, full_class in sorted(cp_toplevel.items()):
        rel_java = rel_class[:-len('.class')] + '.java'
        src_full = os.path.join(main_java, rel_java.replace('/', os.sep))
        entry = {'class': rel_class[:-len('.class')].replace('/', '.'),
                 'classPath': 'cp000/' + rel_class,
                 'expectSource': 'main/java/' + rel_java}
        if rel_java not in src_index:
            entry['classMtime'] = mtime(full_class)
            items['missingSource'].append(entry)
        else:
            cm = mtime(full_class)
            sm = mtime(src_full)
            if cm is not None and sm is not None and sm > cm + args.grace_sec:
                entry['classMtime'] = cm
                entry['sourceMtime'] = sm
                entry['deltaSec'] = round(sm - cm, 1)
                items['sourceNewer'].append(entry)

    # optional ORPHAN_SOURCE: .java with no matching top-level .class
    for rel_java in sorted(src_index):
        if rel_java[:-len('.java')] + '.class' not in cp_toplevel:
            items['orphanSource'].append({'source': 'main/java/' + rel_java,
                                          'expectClass': 'cp000/' + rel_java[:-len('.java')] + '.class'})

    counts['cp000TopLevelClasses'] = len(cp_toplevel)
    counts['cp000InnerClassesSkipped'] = inner_skipped
    counts['mainJavaSources'] = len(src_index)
    counts['missingSource'] = len(items['missingSource'])
    counts['sourceNewer'] = len(items['sourceNewer'])
    counts['orphanSource'] = len(items['orphanSource'])

    # -- 3. cp000 vs build classes dir by sha256 -----------------------------
    cp_files = {}
    if cp000 and os.path.isdir(cp000):
        for rel, full in walk_files(cp000, errors, 'cp000sha'):
            cp_files[norm_rel(rel)] = full
    build_files = {}
    for rel, full in walk_files(args.build_classes, errors, 'buildClasses'):
        build_files[norm_rel(rel)] = full

    same = 0
    for rel in sorted(set(cp_files) | set(build_files)):
        in_cp = rel in cp_files
        in_b = rel in build_files
        if in_cp and in_b:
            try:
                if sha256(cp_files[rel]) == sha256(build_files[rel]):
                    same += 1
                else:
                    items['changed'].append({'file': rel,
                                             'cp000Mtime': mtime(cp_files[rel]),
                                             'buildMtime': mtime(build_files[rel])})
            except OSError as e:
                errors.append('hash failed %s: %s' % (rel, e))
        elif in_cp:
            items['onlyInCp000'].append({'file': rel, 'cp000Mtime': mtime(cp_files[rel])})
        else:
            items['onlyInBuild'].append({'file': rel, 'buildMtime': mtime(build_files[rel])})

    counts['cp000Files'] = len(cp_files)
    counts['buildFiles'] = len(build_files)
    counts['cp000VsBuild'] = {'same': same,
                              'changed': len(items['changed']),
                              'onlyInCp000': len(items['onlyInCp000']),
                              'onlyInBuild': len(items['onlyInBuild'])}

    # expected-missing spot check (acceptance evidence)
    missing_names = {e['class'] for e in items['missingSource']}
    expect_missing = {name: (name in missing_names) for name in args.expect_missing}

    # -- 4. summary ----------------------------------------------------------
    drift_total = (counts['missingSource'] + counts['sourceNewer']
                   + counts['cp000VsBuild']['changed']
                   + counts['cp000VsBuild']['onlyInCp000']
                   + counts['cp000VsBuild']['onlyInBuild'])
    result = {
        'schema': 1,
        'tool': 'g2_drift_detector',
        'generatedAt': dt.datetime.now(KST).isoformat(timespec='seconds'),
        'root': ROOT,
        'release': {'id': release_id, 'path': release_path, 'cp000': cp000},
        'paths': {'mainJava': main_java, 'buildClasses': args.build_classes,
                  'mainJson': args.main_json},
        'graceSec': args.grace_sec,
        'counts': counts,
        'driftTotal': drift_total,
        'items': {k: v[:TOP] for k, v in items.items()},
        'truncated': {k: max(0, len(v) - TOP) for k, v in items.items()},
        'expectMissing': expect_missing,
        'errors': errors,
        'ok': drift_total == 0 and not errors,
        'runtimeSec': round(time.time() - t0, 3),
    }

    out = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        out_dir = os.path.dirname(os.path.abspath(args.out))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(args.out, 'w', encoding='utf-8', newline='\n') as f:
            f.write(out + '\n')
        print('wrote %s (%.1f KB)' % (args.out, len(out) / 1024.0))
    else:
        sys.stdout.write(out + '\n')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as e:  # crash only -> nonzero
        sys.stderr.write('g2_drift_detector crash: %r\n' % e)
        sys.exit(1)
