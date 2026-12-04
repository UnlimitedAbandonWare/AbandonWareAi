"""Retain per-file aggregate evidence and compare two bounded report runs."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import time


CACHE_DIR = Path(__file__).resolve().parents[1] / 'var' / 'session-evidence' / 'cache'

if os.name == 'nt':
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class FileBasicInfo(ctypes.Structure):
        _fields_ = [(field, ctypes.c_int64) for field in
                    ('creation', 'access', 'write', 'change')] + [('attributes', wintypes.DWORD)]

    _file_information = ctypes.WinDLL('kernel32', use_last_error=True).GetFileInformationByHandleEx
    _file_information.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    _file_information.restype = wintypes.BOOL


def digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def plain_file_stat(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise OSError
    return info


def _file_metadata(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def file_stamp(path, info):
    metadata = _file_metadata(info)
    if os.name == 'nt':
        # st_ctime is creation time on Windows. FileBasicInfo also exposes
        # filesystem change time, even when a writer restores last-write time.
        with path.open('rb', buffering=0) as stream:
            fd = stream.fileno()
            basic = FileBasicInfo()
            if (_file_metadata(os.fstat(fd)) != metadata or
                    not _file_information(msvcrt.get_osfhandle(fd), 0, ctypes.byref(basic), ctypes.sizeof(basic))):
                raise OSError
            metadata.append(basic.change)
    return metadata


def merge_counts(target, incoming):
    """Merge count trees. A recorded maximum remains a maximum across files."""
    for key, value in incoming.items():
        if isinstance(value, dict):
            merge_counts(target.setdefault(key, {}), value)
        elif key == 'max_wall_seconds':
            target[key] = max(target.get(key, 0), value)
        else:
            target[key] = target.get(key, 0) + value


def tool_outcomes(total, succeeded, failed, neutral=0):
    decided = succeeded + failed
    return {'observed': total, 'succeeded': succeeded, 'failed': failed, 'neutral': neutral,
            'unresolved': total - decided - neutral, 'decided': decided,
            'successRate': round(succeeded / decided, 4) if decided else None,
            'failureRate': round(failed / decided, 4) if decided else None}


def cache_file(directory, identity):
    path = Path(os.path.abspath(directory))
    for part in (*reversed(path.parents), path):
        if not part.exists() and not part.is_symlink():
            part.mkdir(exist_ok=True)
        info = part.lstat()
        if (not stat.S_ISDIR(info.st_mode)
                or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise OSError
    return path / (identity + '.json')


def read_entry(path, stamp):
    try:
        if plain_file_stat(path).st_size > 4 * 1024 * 1024:
            return None
        row = json.loads(path.read_bytes())
        value = row['value']
        if row['stamp'] == stamp and isinstance(value, dict) and digest(value) == row['sha256']:
            return value
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        pass
    return None


def write_entry(path, stamp, value):
    data = {'stamp': stamp, 'value': value, 'sha256': digest(value)}
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.tmp', delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(json.dumps(data, allow_nan=False).encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


class AnalysisCache:
    def __init__(self, directory, source, revision, byte_limit, byte_field='bytes'):
        self.directory = directory
        self.source = source
        self.revision = revision
        self.byte_limit = byte_limit
        self.byte_field = byte_field
        self.started = time.perf_counter()
        self.inputs = []
        self.parsed = self.reused = self.unreadable = self.bytes = self.cache_errors = 0

    def collect(self, path, info, scan):
        path_key = digest(os.path.normcase(os.path.abspath(path)))
        try:
            stamp = file_stamp(path, info)
        except OSError:
            self.inputs.append([path_key, _file_metadata(info)])
            self.unreadable += 1
            return None
        self.inputs.append([path_key, stamp])
        entry = None
        value = None
        if self.directory is not None:
            try:
                identity = digest(['session-cache.v2', self.source, self.revision, self.byte_limit, path_key])
                entry = cache_file(self.directory, identity)
                value = read_entry(entry, stamp)
            except OSError:
                self.cache_errors += 1
        if value is None:
            value = scan(path)
            if value is not None:
                self.bytes += value[self.byte_field]
        else:
            try:
                if file_stamp(path, plain_file_stat(path)) == stamp:
                    self.reused += 1
                    return value
            except OSError:
                pass
            value = None
        try:
            stable = value is not None and file_stamp(path, plain_file_stat(path)) == stamp
        except OSError:
            stable = False
        if not stable:
            self.unreadable += 1
            return None
        self.parsed += 1
        if entry is not None:
            try:
                write_entry(entry, stamp, value)
            except (OSError, ValueError):
                self.cache_errors += 1
        return value

    def report(self):
        return {'source': self.source, 'inputSha256': digest([self.byte_limit, sorted(self.inputs)]),
                'selectedFiles': len(self.inputs), 'parsedFiles': self.parsed, 'reusedFiles': self.reused,
                'unreadableFiles': self.unreadable, 'physicalLogBytesRead': self.bytes,
                'cacheErrors': self.cache_errors, 'elapsedMs': round((time.perf_counter() - self.started) * 1000, 2)}


def compare_reports(before, after):
    fields = ('parsedFiles', 'reusedFiles', 'physicalLogBytesRead', 'elapsedMs')
    def metrics(report):
        return {key: value for key, value in report.items() if key not in ('analysisExecution', 'generatedAtUtc')}

    left, right = (report.get('analysisExecution', {}) for report in (before, after))
    if (not left.get('inputSha256') or not left.get('selectedFiles')
            or any(left.get(f) != right.get(f) for f in ('source', 'inputSha256', 'selectedFiles'))
            or any(row.get('unreadableFiles') != 0 or
                   row.get('parsedFiles', -1) + row.get('reusedFiles', -1) != row['selectedFiles']
                   for row in (left, right))):
        return {'status': 'incomparable', 'reason': 'different-or-incomplete-inputs'}
    if metrics(before) != metrics(after):
        return {'status': 'metrics_changed', 'reason': 'different-aggregate-evidence'}
    return {'status': 'matching', 'source': left['source'], 'selectedFiles': left['selectedFiles'],
            'before': {field: left[field] for field in fields}, 'after': {field: right[field] for field in fields}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    args = parser.parse_args()
    try:
        report = compare_reports(*(json.loads(path.read_text(encoding='utf-8-sig'))
                                   for path in (args.before, args.after)))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        report = {'status': 'incomparable', 'reason': 'invalid-report'}
    print(json.dumps(report))
    return 0 if report['status'] == 'matching' else 2


if __name__ == '__main__':
    raise SystemExit(main())
