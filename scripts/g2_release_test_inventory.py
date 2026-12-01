"""Read-only G2 default-test selection audit; never executes package scripts.

This complements the existing release-integrity validator. PASS describes test
selection only, not test execution, build provenance, deployment or an EHPK.
The supported command is deliberately limited to node --test plus explicit
src/test glob arguments. Other commands stay UNKNOWN rather than being guessed.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat


class InventoryError(ValueError):
    pass


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ordinary(path: Path) -> None:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise InventoryError('reparse-path')


def read_bound(path: Path, maximum: int) -> bytes:
    ordinary(path)
    with path.open('rb') as stream:
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise InventoryError('input-too-large')
    return data


def audit(app: Path) -> dict:
    # Check ancestors before resolving so a reparse root cannot disappear.
    app = Path(os.path.abspath(app))
    for ancestor in (*reversed(app.parents), app):
        ordinary(ancestor)
    package_bytes = read_bound(app / 'package.json', 131072)
    package = json.loads(package_bytes.decode('utf-8-sig'))
    script = package.get('scripts', {}).get('test')
    if not isinstance(script, str):
        raise InventoryError('default-test-command-missing')
    argv = shlex.split(script, posix=True)
    if len(argv) < 3 or argv[:2] != ['node', '--test']:
        raise InventoryError('unsupported-test-command')
    patterns = argv[2:]
    for pattern in patterns:
        if not re.fullmatch(r'(?:src|test)/[A-Za-z0-9_.*?/-]+\.test\.(?:cjs|mjs|js)', pattern):
            raise InventoryError('unsupported-test-pattern')
        if any(part in ('', '.', '..') or part.startswith('.') for part in pattern.split('/')):
            raise InventoryError('unsupported-test-pattern')

    files = []
    visited = 0
    def walk_error(error):
        raise error
    for directory in ('src', 'test'):
        base = app / directory
        if not base.exists():
            continue
        ordinary(base)
        for current, dirs, names in os.walk(base, followlinks=False, onerror=walk_error):
            visited += 1
            if visited > 4096:
                raise InventoryError('inventory-too-large')
            dirs[:] = sorted(name for name in dirs if name not in ('node_modules', '.git'))
            for name in dirs:
                ordinary(Path(current) / name)
                if name.startswith('.'):
                    raise InventoryError('unsupported-hidden-test-directory')
            for name in sorted(names):
                if not name.lower().endswith(('.test.cjs', '.test.mjs', '.test.js')):
                    continue
                path = Path(current) / name
                data = read_bound(path, 8388608)
                files.append({'path': path.relative_to(app).as_posix(),
                              'sha256': digest(data), 'bytes': len(data)})
                if len(files) > 1024:
                    raise InventoryError('inventory-too-large')
    files.sort(key=lambda row: row['path'])
    selected = {path.relative_to(app).as_posix()
                for pattern in patterns for path in app.glob(pattern) if path.is_file()}
    discovered = {row['path'] for row in files}
    if not selected <= discovered:
        raise InventoryError('selected-file-outside-inventory')
    omitted = sorted(discovered - selected)
    core = {'schema': 'g2.release-test-selection.v1',
            'packageSha256': digest(package_bytes),
            'testCommandSha256': digest(script.encode('utf-8')),
            'patterns': patterns, 'files': files,
            'selected': sorted(selected), 'omitted': omitted}
    identity = digest(json.dumps(core, sort_keys=True, separators=(',', ':')).encode('utf-8'))
    status = 'FAIL' if omitted or not discovered else 'PASS'
    return {**core, 'inventorySha256': identity, 'status': status,
            'reason': 'omitted-tests' if omitted else ('no-tests' if not discovered else 'complete-selection'),
            'testExecution': 'NOT_RUN', 'build': 'NOT_RUN', 'publicDeployment': 'NOT_RUN',
            'packageInterior': 'NOT_RUN', 'physicalDisplay': 'NOT_RUN'}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = audit(args.app)
    except (OSError, ValueError, TypeError, AttributeError):
        # No paths, script contents, exception text or private URLs in errors.
        result = {'schema': 'g2.release-test-selection.v1', 'status': 'UNKNOWN',
                  'reason': 'unsupported-or-unavailable-input', 'testExecution': 'NOT_RUN'}
    result['checkedAtUtc'] = datetime.now(timezone.utc).isoformat()
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return {'PASS': 0, 'FAIL': 1, 'UNKNOWN': 2}[result['status']]


if __name__ == '__main__':
    raise SystemExit(main())
