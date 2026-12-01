"""Small CLI/path adapters; existing tools retain ownership and locking."""
import argparse
import json
import math
from pathlib import Path
import re
import sys
import time
import uuid

REPO = Path(__file__).resolve().parents[2]
if str(REPO / 'scripts') not in sys.path:
    sys.path.append(str(REPO / 'scripts'))
from agent_scope_lease import canon, overlap, ScopeError
from coop_verify import exclusive_lock, CoopError


def identifier(value):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}', str(value)):
        raise ValueError('invalid-identifier')
    return value


def target(value):
    try:
        result = canon(value)
    except ScopeError:
        raise ValueError('invalid-target') from None
    if any(p.startswith('.env') or p in ('.secrets', '.git') for p in result.split('/')):
        raise ValueError('protected-target')
    return result


def local(root, name):
    path = root / name
    # Includes Windows junctions; a queue/config must stay in its chosen root.
    for component in (path, *path.parents):
        if component == root:
            break
        if component.is_symlink() or (component.exists() and
                getattr(component.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError('linked-path')
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('path-outside-root')
    return path


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True) + '\n', encoding='utf-8')
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def config(root):
    p = local(root, 'configs/orch.yaml')
    # JSON is a YAML 1.2 subset; no new runtime dependency is required.
    return read(p) if p.exists() else {'owners': [], 'idleSeconds': 900, 'observationMaxAge': 60}


def lease_blocks(root, paths, task=None):
    from lease_conflict_autoflow import scan_report
    report = scan_report(root, paths, my_task=task)
    if not report.get('sessionStatusObserved'):
        raise ValueError('lease-observation-unavailable')
    return report['blockedTargets']


class Parser(argparse.ArgumentParser):
    def error(self, message):
        emit({'status': 'FAIL', 'reason': 'invalid-arguments'}, '명령 인자를 확인하세요.')
        raise SystemExit(1)


def parser(description):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    p = Parser(description=description)
    p.add_argument('--root', type=Path, default=REPO)
    p.add_argument('--json', action='store_true', help='JSON 한 줄만 출력')
    return p


def emit(data, summary='', json_only=False):
    print(json.dumps(data, ensure_ascii=False, sort_keys=True))
    if summary and not json_only:
        print(summary)
    return {'PASS': 0, 'FAIL': 1, 'WARN': 2}.get(data.get('status'), 0)


def entry(main):
    try:
        return main()
    except (ValueError, OSError, KeyError, TypeError, CoopError) as exc:
        # No exception contents: malformed local inputs may contain private data.
        return emit({'status': 'FAIL', 'reason': 'invalid-or-unavailable-input',
                     'errorClass': type(exc).__name__}, '입력·경로·현재 소유 증거를 확인하세요.')
