#!/usr/bin/env python3
"""Boot-aware runtime PID, lock, and JSON state self-healer.

The tool audits post-reboot residue in Grok active sessions, the g2 runtime
state directory, Hermes/Ollama PID files, sweep reports, and the prior receipt.
It is deliberately conservative:

* dry-run is the default; --apply is required for every persistent repair;
* PID state is archived only after death or reuse is proven and the artifact
  is proven to predate the current OS boot;
* g2 runtime JSON is mutated only while operation.lock is proven unheld and
  held by this healer for the mutation window;
* operation.lock is preserved, even when unheld and older than the boot;
* non-terminal g2 transaction recovery state is never quarantined;
* run/g2-runtime/manage.py is never read or written;
* receipts contain paths, hashes, PID numbers, timestamps, and reason codes,
  never command lines or session payload values.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional, Tuple

try:  # pragma: no cover - exercised on the Windows host, optional in tests
    import psutil  # type: ignore
except Exception:  # pragma: no cover
    psutil = None  # type: ignore

SCHEMA = 'awx.post-boot-runtime-state/v1'
TERMINAL_TRANSACTION_PHASES = {'complete', 'rolled-back'}
PID_REUSE_SKEW_S = 120.0
IDENTITY_TOLERANCE_S = 3.0
BOOT_EPSILON_S = 1.0
MAX_JSON_BYTES = 10 * 1024 * 1024
MAX_SWEEP_FILES = 200

_PID_KEYS = {'pid', 'processid'}
_CREATED_KEYS = {'created', 'starttime', 'pidstart', 'processcreated'}
_TIMESTAMP_KEYS = {
    'created', 'createdat', 'started', 'startedat', 'starttime', 'time',
    'updatedat', 'lastseen', 'lastactivityat', 'acquiredat', 'pidstart', 'processcreated',
    'generatedat',
}


class RuntimePaths(NamedTuple):
    root: Path
    grok_active_sessions: Path
    g2_runtime: Path
    hermes_pid: Path
    ollama_pid: Path
    sweep_dir: Path
    archive_root: Path
    receipt: Path


def _norm_key(value: Any) -> str:
    return re.sub(r'[-_]', '', str(value or '')).lower()


def utc_iso(ts: Optional[float] = None) -> str:
    value = time.time() if ts is None else float(ts)
    return dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat()


def parse_time_value(value: Any) -> Optional[float]:
    """Parse epoch seconds/ms, Windows FILETIME ticks, or ISO-8601 to epoch."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if not 1e8 < value <= 10**19:
            return None
        number = float(value)
        if number > 1e17:  # Windows FILETIME ticks since 1601.
            number = (number - 116444736000000000.0) / 10000000.0
        elif number > 1e12:  # Milliseconds since epoch.
            number /= 1000.0
        return number if 0 < number < 253402300799 else None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if re.fullmatch(r'\d{17,19}', text):
        return parse_time_value(int(text))
    if re.fullmatch(r'\d{13}', text):
        return parse_time_value(int(text))
    if re.fullmatch(r'\d{10}(?:\.\d+)?', text):
        return parse_time_value(float(text))
    # Python accepts fractional seconds, but Windows WMI often emits seven
    # digits.  Truncate extra precision before fromisoformat.
    text = re.sub(r'(\.\d{6})\d+(?=Z|[+-]\d\d:?\d\d|$)', r'\1', text)
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    try:
        parsed = dt.datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        epoch = parsed.timestamp()
        return epoch if 0 < epoch < 253402300799 else None
    except (OSError, OverflowError, ValueError):
        return None


def system_boot_time() -> Optional[float]:
    """Return OS boot time as epoch seconds, or None when unknown (fail-closed)."""
    if psutil is not None:
        try:
            return float(psutil.boot_time())
        except Exception:
            pass
    if os.name == 'nt':  # pragma: no cover - psutil normally covers Windows
        try:
            import ctypes
            get_tick_count = ctypes.windll.kernel32.GetTickCount64  # type: ignore[attr-defined]
            get_tick_count.restype = ctypes.c_uint64
            ticks = get_tick_count()
            return time.time() - (float(ticks) / 1000.0)
        except Exception:
            pass
    try:  # pragma: no cover - Linux fallback
        with open('/proc/stat', encoding='utf-8') as handle:
            for line in handle:
                if line.startswith('btime '):
                    return float(line.split()[1])
    except Exception:
        pass
    return None


def probe_pid(pid: int) -> Dict[str, Any]:
    """Inspect a PID with psutil, returning redaction-safe fields plus local cmdline.

    The cmdline value is used only for identity comparisons inside this process;
    receipt serialization never includes it.
    """
    result: Dict[str, Any] = {
        'pid': int(pid), 'state': 'unknown', 'create_time': None,
        'name': '', 'exe': '', 'cmdline': '', 'command_hash': None,
        'error': None,
    }
    if pid <= 0:
        result['error'] = 'invalid-pid'
        return result
    if psutil is None:
        result['error'] = 'psutil-unavailable'
        return result
    try:
        if not psutil.pid_exists(pid):
            result['state'] = 'exited'
            return result
        proc = psutil.Process(pid)
        result['state'] = 'alive'
        try:
            result['create_time'] = float(proc.create_time())
        except Exception as exc:
            result['error'] = type(exc).__name__
        try:
            result['name'] = proc.name() or ''
        except Exception:
            pass
        try:
            result['exe'] = proc.exe() or ''
        except Exception:
            pass
        try:
            cmdline = ' '.join(proc.cmdline() or [])
            result['cmdline'] = cmdline
            result['command_hash'] = hashlib.sha256(cmdline.encode('utf-8', 'replace')).hexdigest()
        except Exception as exc:
            if not result['error']:
                result['error'] = type(exc).__name__
    except Exception as exc:
        name = type(exc).__name__
        if name == 'NoSuchProcess':
            result['state'] = 'exited'
        else:
            result['state'] = 'unknown'
            result['error'] = name
    return result


class ByteLock:
    """Non-blocking one-byte lock compatible with run/g2-runtime/manage.py."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.handle = None

    def acquire(self) -> bool:
        if self.handle is not None:
            return True
        try:
            mutation_path_guard(self.path)
            if not self.path.is_file() or self.path.stat().st_size < 1:
                return False
            self.handle = open(self.path, 'r+b')
            if os.name == 'nt':
                import msvcrt
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:  # pragma: no cover - production host is Windows
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except Exception:
            self.release()
            return False

    def release(self) -> None:
        handle, self.handle = self.handle, None
        if handle is None:
            return
        try:
            if os.name == 'nt':
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:  # pragma: no cover
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            handle.close()
        except Exception:
            pass

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()
        return False


def probe_byte_lock(path: Path) -> Dict[str, Any]:
    path = Path(path)
    if not path.exists():
        return {'state': 'missing', 'path': str(path)}
    if path.is_symlink():
        return {'state': 'unsafe-link', 'path': str(path)}
    try:
        size = path.stat().st_size
    except OSError as exc:
        return {'state': 'unreadable', 'path': str(path), 'error': type(exc).__name__}
    if size < 1:
        return {'state': 'empty-unproven', 'path': str(path), 'size': size}
    lock = ByteLock(path)
    if lock.acquire():
        lock.release()
        return {'state': 'unheld', 'path': str(path), 'size': size}
    return {'state': 'held', 'path': str(path), 'size': size}


def sha256_file(path: Path) -> str:
    mutation_path_guard(path)
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _is_forbidden_manage_py(path: Path) -> bool:
    return path.name.lower() == 'manage.py' and path.parent.name.lower() == 'g2-runtime'


def mutation_path_guard(path: Path) -> None:
    if _is_forbidden_manage_py(path) or _is_forbidden_manage_py(path.resolve()):
        raise RuntimeError('manage-py-access-forbidden')
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise RuntimeError('linked-path-access-forbidden')
    if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
        raise RuntimeError('hardlink-access-forbidden')


def _safe_label(value: str, limit: int = 120) -> str:
    label = re.sub(r'[^A-Za-z0-9_.-]+', '_', value).strip('._') or 'target'
    return label[-limit:]


def _archive_destination(path: Path, archive_root: Path, stamp: str, target_id: str,
                         digest: str) -> Tuple[Path, Path]:
    dest_dir = Path(archive_root) / stamp
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = _safe_label(target_id + '-' + path.name + '-' + digest[:12] + '.bak')
    dest = dest_dir / name
    if dest.exists():
        dest = dest_dir / (_safe_label(target_id + '-' + path.name, 90) + '-' + uuid.uuid4().hex[:8] + '.bak')
    tmp = dest.with_name(dest.name + '.tmp.' + uuid.uuid4().hex)
    return dest, tmp


def archive_file(path: Path, archive_root: Path, stamp: str, target_id: str,
                 expected_sha256: Optional[str] = None) -> Dict[str, str]:
    path = Path(path)
    mutation_path_guard(path)
    digest = expected_sha256 or sha256_file(path)
    dest, tmp = _archive_destination(path, archive_root, stamp, target_id, digest)
    try:
        shutil.copyfile(path, tmp)
        if sha256_file(tmp) != digest:
            raise RuntimeError('file-changed-during-archive')
        os.replace(tmp, dest)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return {'path': str(dest), 'sha256': digest}


def archive_bytes(path: Path, payload: bytes, archive_root: Path, stamp: str,
                  target_id: str) -> Dict[str, str]:
    """Archive the exact bytes used to classify an artifact."""
    path = Path(path)
    mutation_path_guard(path)
    digest = sha256_bytes(payload)
    dest, tmp = _archive_destination(path, archive_root, stamp, target_id, digest)
    try:
        with open(tmp, 'wb') as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, dest)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return {'path': str(dest), 'sha256': digest}


def atomic_write_bytes(path: Path, payload: bytes) -> None:
    mutation_path_guard(path)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp.' + uuid.uuid4().hex)
    try:
        with open(tmp, 'wb') as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def atomic_write_json(path: Path, value: Any) -> None:
    payload = (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    atomic_write_bytes(path, payload)


def quarantine_file(path: Path, archive_root: Path, stamp: str, target_id: str,
                    expected_sha256: Optional[str], *, mtime_ns: Optional[int] = None) -> Dict[str, str]:
    path = Path(path)
    mutation_path_guard(path)
    verify_snapshot(path, expected_sha256, mtime_ns)
    archived = archive_file(path, archive_root, stamp, target_id, expected_sha256)
    verify_snapshot(path, expected_sha256, mtime_ns)
    path.unlink()
    return archived


def verify_snapshot(path: Path, digest: Optional[str], mtime_ns: Optional[int]) -> None:
    if (digest and sha256_file(path) != digest) or (mtime_ns is not None and path.stat().st_mtime_ns != mtime_ns):
        raise RuntimeError('file-changed-since-audit')


def read_json_blob(path: Path) -> Dict[str, Any]:
    path = Path(path)
    mutation_path_guard(path)
    with path.open('rb') as handle:
        snapshot = os.fstat(handle.fileno())
        raw = handle.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        return {'ok': False, 'data': None, 'sha256': None, 'size': snapshot.st_size,
                'mtime': snapshot.st_mtime, 'error': 'json-too-large'}
    result: Dict[str, Any] = {
        'ok': False, 'bom': False, 'corrupt': True, 'data': None, 'raw': raw,
        'sha256': sha256_bytes(raw), 'size': len(raw), 'error': None,
        'nulBytes': raw.count(b'\x00'), 'mtime': snapshot.st_mtime, 'mtimeNs': snapshot.st_mtime_ns,
    }
    try:
        text = raw.decode('utf-8')
        try:
            result['data'] = json.loads(text)
            result['ok'] = True
            result['corrupt'] = False
            return result
        except json.JSONDecodeError as exc:
            first_error = type(exc).__name__
        except (RecursionError, ValueError):
            result['error'] = 'json-parser-limit'
            return result
    except UnicodeDecodeError as exc:
        first_error = type(exc).__name__
    try:
        text_sig = raw.decode('utf-8-sig')
        result['data'] = json.loads(text_sig)
        result['ok'] = True
        result['corrupt'] = False
        result['bom'] = raw.startswith(b'\xef\xbb\xbf')
        return result
    except (UnicodeDecodeError, json.JSONDecodeError):
        result['error'] = first_error
        return result
    except (RecursionError, ValueError):
        result['error'] = 'json-parser-limit'
        return result


def extract_pid(record: Mapping[str, Any]) -> Optional[int]:
    pid = None
    for key, value in record.items():
        if _norm_key(key) not in _PID_KEYS:
            continue
        if isinstance(value, str) and re.fullmatch(r'[0-9]{1,10}', value.strip()):
            value = int(value)
        if type(value) is not int or not 0 < value <= 0xffffffff:
            return None
        if pid is not None and value != pid:
            return None
        pid = value
    return pid


def extract_identity_created(record: Mapping[str, Any]) -> Optional[float]:
    for key, value in record.items():
        if _norm_key(key) in _CREATED_KEYS:
            parsed = parse_time_value(value)
            if parsed is not None:
                return parsed
    return None


def extract_timestamps(record: Mapping[str, Any]) -> List[float]:
    out: List[float] = []
    for key, value in record.items():
        if _norm_key(key) not in _TIMESTAMP_KEYS:
            continue
        parsed = parse_time_value(value)
        if parsed is not None:
            out.append(parsed)
    return out


def file_boot_boundary(path: Path, record: Optional[Mapping[str, Any]], boot_time: Optional[float],
                       *, mtime: Optional[float] = None) -> Tuple[bool, str, Dict[str, Any]]:
    if mtime is None:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return False, 'mtime-unavailable', {}
    times = extract_timestamps(record or {})
    detail: Dict[str, Any] = {'mtime': utc_iso(mtime)}
    if times:
        detail['newestRecordedTime'] = utc_iso(max(times))
    if boot_time is None or boot_time <= 0:
        return False, 'boot-time-unknown', detail
    if any(ts >= boot_time - BOOT_EPSILON_S for ts in times):
        return False, 'postboot-timestamp', detail
    if mtime < boot_time - BOOT_EPSILON_S:
        return True, 'mtime-preboot', detail
    return False, 'mtime-postboot', detail


def entry_boot_boundary(entry: Mapping[str, Any], file_mtime: float, boot_time: Optional[float]) -> Tuple[bool, str]:
    if boot_time is None or boot_time <= 0:
        return False, 'boot-time-unknown'
    times = extract_timestamps(entry)
    if times:
        if any(ts >= boot_time - BOOT_EPSILON_S for ts in times):
            return False, 'entry-postboot-timestamp'
        return True, 'entry-timestamp-preboot'
    if file_mtime < boot_time - BOOT_EPSILON_S:
        return True, 'file-mtime-preboot'
    return False, 'entry-boundary-unproven'


def _low(value: Any) -> str:
    return str(value or '').lower().replace('/', '\\')


def service_signature_match(service_hint: Optional[str], name: str, exe: str, cmdline: str) -> Optional[bool]:
    if not service_hint:
        return None
    lname, lexe, lcmd = _low(name), _low(exe), _low(cmdline)
    if service_hint == 'hermes':
        if not lcmd:
            return None
        return 'hermes_cli' in lcmd and 'gateway' in lcmd
    if service_hint == 'ollama':
        if 'ollama' not in lname and 'ollama' not in lexe:
            return False
        if not lcmd:
            return None
        return 'serve' in lcmd
    if service_hint == 'g2':
        if not lcmd:
            return None
        java = 'java' in lname or 'java' in lexe
        return bool(java and ('g2-runtime' in lcmd or 'lmsapplication' in lcmd or 'com.example.lms' in lcmd))
    return None


def evaluate_pid_record(pid: Optional[int], record: Mapping[str, Any], file_mtime: float,
                        artifact_preboot: bool, service_hint: Optional[str],
                        probe: Callable[[int], Dict[str, Any]],
                        boot_time: Optional[float] = None) -> Dict[str, Any]:
    evidence: Dict[str, Any] = {
        'pid': pid, 'status': 'none', 'processState': 'none', 'proof': [],
        'serviceMatch': None, 'createTime': None,
    }
    if not pid or pid <= 0:
        evidence['proof'].append('pid-missing')
        return evidence
    proc = probe(int(pid)) or {}
    state = str(proc.get('state') or 'unknown')
    create_time = proc.get('create_time')
    evidence['processState'] = state
    if isinstance(create_time, (int, float)) and 0 < create_time < 253402300799:
        evidence['createTime'] = utc_iso(float(create_time))
    else:
        create_time = None
    if state == 'exited':
        evidence['status'] = 'dead'
        evidence['proof'].append('pid-exited')
        return evidence
    if state != 'alive':
        evidence['status'] = 'unknown'
        evidence['proof'].append('pid-state-unproven')
        return evidence

    strong_matches: List[str] = []
    strong_mismatches: List[str] = []
    weak_matches: List[str] = []
    weak_mismatches: List[str] = []
    recorded_created = extract_identity_created(record)
    if recorded_created is not None and isinstance(create_time, (int, float)):
        delta = abs(float(create_time) - recorded_created)
        if delta <= IDENTITY_TOLERANCE_S:
            strong_matches.append('create-time-match')
        else:
            strong_mismatches.append('create-time-mismatch')
    recorded_hash = record.get('commandHash') or record.get('command_hash')
    current_hash = proc.get('command_hash')
    if recorded_hash and current_hash:
        if str(recorded_hash).lower() == str(current_hash).lower():
            strong_matches.append('command-hash-match')
        else:
            weak_mismatches.append('command-hash-mismatch')
    if artifact_preboot:
        if strong_matches and not strong_mismatches:
            evidence.update(status='live', proof=strong_matches)
        elif boot_time is not None and (create_time is None or create_time < boot_time - BOOT_EPSILON_S):
            evidence.update(status='unknown', proof=['pid-creation-vs-boot-unproven'])
        else:
            evidence.update(status='reused', proof=['pid-cannot-survive-boot'])
        return evidence
    recorded_exe = record.get('exe') or record.get('executablePath')
    current_exe = proc.get('exe')
    if recorded_exe and current_exe:
        if _low(recorded_exe) == _low(current_exe):
            weak_matches.append('exe-match')
        else:
            weak_mismatches.append('exe-mismatch')
    signature = service_signature_match(service_hint, str(proc.get('name') or ''),
                                        str(proc.get('exe') or ''), str(proc.get('cmdline') or ''))
    evidence['serviceMatch'] = signature
    if signature is False:
        weak_mismatches.append('service-signature-mismatch')
    elif signature is True:
        weak_matches.append('service-signature-match')

    matches = strong_matches + weak_matches
    if strong_mismatches:
        evidence['status'] = 'reused'
        evidence['proof'].extend(strong_mismatches)
    elif strong_matches:
        # PID + process creation time (or an exact command hash) is the
        # identity proof.  Service signatures are heuristic and must not
        # convict a process whose identity already matches the record.
        evidence['status'] = 'live'
        evidence['proof'].extend(strong_matches)
    elif weak_mismatches:
        evidence['status'] = 'reused'
        evidence['proof'].extend(weak_mismatches)
    elif isinstance(create_time, (int, float)) and float(create_time) > file_mtime + PID_REUSE_SKEW_S and not matches:
        evidence['status'] = 'reused'
        evidence['proof'].append('process-newer-than-pid-file')
    else:
        evidence['status'] = 'live'
        evidence['proof'].extend(matches or ['pid-live'])
    return evidence


def base_row(target_id: str, path: Path, kind: str) -> Dict[str, Any]:
    return {
        'id': target_id,
        'path': str(path),
        'kind': kind,
        'exists': False,
        'status': 'missing',
        'action': 'keep',
        'mutated': False,
        'reason': 'missing',
        'size': None,
        'sha256': None,
        'preboot': None,
        'bootProof': None,
        'pid': None,
        'pidState': None,
        'pidProof': [],
    }


def _file_row_common(row: Dict[str, Any], sha256: Optional[str], size: int) -> None:
    row.update(exists=True, reason='', size=size, sha256=sha256[:16] if sha256 else None)


def _json_read_limited(row: Dict[str, Any], blob: Mapping[str, Any]) -> bool:
    _file_row_common(row, blob['sha256'], blob['size'])
    if blob['error'] in ('json-too-large', 'json-parser-limit'):
        row.update(status='unreadable', reason=blob['error'])
        return True
    return False


def _mark_unprebooted(row: Dict[str, Any], boundary_reason: str) -> None:
    row['action'] = 'keep'
    row['mutated'] = False
    row['reason'] = 'boot-boundary-unproven:' + boundary_reason


def _mutation_error(row: Dict[str, Any], exc: Exception) -> None:
    row['status'] = 'mutation-error'
    row['action'] = 'keep'
    row['mutated'] = False
    row['reason'] = type(exc).__name__ + ':' + str(exc)[:120]


def audit_active_sessions(paths: RuntimePaths, apply: bool, boot_time: float,
                          probe: Callable[[int], Dict[str, Any]], stamp: str) -> Dict[str, Any]:
    path = Path(paths.grok_active_sessions)
    row = base_row('grok-active-sessions', path, 'active-sessions-json')
    if not path.exists():
        return row
    try:
        blob = read_json_blob(path)
    except (OSError, RuntimeError) as exc:
        row.update({'status': 'unreadable', 'reason': type(exc).__name__})
        return row
    if _json_read_limited(row, blob):
        return row
    file_mtime = blob['mtime']

    data_for_boundary = blob['data'] if isinstance(blob['data'], Mapping) else None
    preboot, boundary_reason, boundary_detail = file_boot_boundary(path, data_for_boundary, boot_time, mtime=file_mtime)
    row['preboot'] = preboot
    row['bootProof'] = boundary_reason
    if boundary_detail:
        row['mtime'] = boundary_detail.get('mtime')

    if not blob['ok']:
        row['status'] = 'corrupt-json'
        if not preboot:
            _mark_unprebooted(row, boundary_reason)
            return row
        if not apply:
            row['action'] = 'would-repair'
            row['reason'] = 'corrupt-json-preboot'
            return row
        try:
            archived = archive_bytes(path, blob['raw'], paths.archive_root, stamp, row['id'])
            verify_snapshot(path, blob['sha256'], blob['mtimeNs'])
            atomic_write_json(path, [])
            row.update({
                'status': 'corrupt-json-healed', 'action': 'repaired', 'mutated': True,
                'reason': 'corrupt-json-preboot', 'archivePath': archived['path'],
            })
        except Exception as exc:
            _mutation_error(row, exc)
        return row

    data = blob['data']
    entries: Optional[List[Any]] = None
    container_key: Optional[str] = None
    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        for key in ('sessions', 'activeSessions', 'active_sessions'):
            if isinstance(data.get(key), list):
                entries = data[key]
                container_key = key
                break
    if entries is None:
        row['status'] = 'unknown-schema'
        row['reason'] = 'active-sessions-schema-unrecognized'
        return row

    stale_indexes: List[int] = []
    entry_proofs: List[Dict[str, Any]] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            continue
        pid = extract_pid(entry)
        if not pid:
            continue
        entry_preboot, entry_boundary = entry_boot_boundary(entry, file_mtime, boot_time)
        evidence = evaluate_pid_record(pid, entry, file_mtime, entry_preboot, 'grok', probe, boot_time)
        if entry_preboot and evidence['status'] in ('dead', 'reused'):
            stale_indexes.append(index)
            entry_proofs.append({
                'index': index, 'pid': pid, 'pidState': evidence['processState'],
                'proof': evidence['proof'], 'boundary': entry_boundary,
            })

    encoding_repair = bool(blob['bom'])
    if not stale_indexes and not encoding_repair:
        row['status'] = 'ok'
        row['reason'] = 'no-proven-stale-sessions'
        return row
    if encoding_repair and not stale_indexes and not preboot:
        row['status'] = 'json-bom'
        _mark_unprebooted(row, boundary_reason)
        return row

    row['status'] = 'stale-active-sessions' if stale_indexes else 'json-bom'
    row['staleEntryCount'] = len(stale_indexes)
    row['staleEntries'] = entry_proofs[:20]
    if not apply:
        row['action'] = 'would-rewrite'
        row['reason'] = 'proven-preboot-stale-entries' if stale_indexes else 'bom-preboot'
        return row

    try:
        archived = archive_bytes(path, blob['raw'], paths.archive_root, stamp, row['id'])
        verify_snapshot(path, blob['sha256'], blob['mtimeNs'])
        stale_set = set(stale_indexes)
        new_entries = [entry for index, entry in enumerate(entries) if index not in stale_set]
        if container_key and isinstance(data, dict):
            new_data = dict(data)
            new_data[container_key] = new_entries
        else:
            new_data = new_entries
        atomic_write_json(path, new_data)
        row.update({
            'action': 'rewritten', 'mutated': True,
            'reason': 'removed-proven-preboot-stale-entries' if stale_indexes else 'canonicalized-bom-json',
            'archivePath': archived['path'], 'remainingEntryCount': len(new_entries),
        })
    except Exception as exc:
        _mutation_error(row, exc)
    return row


def audit_json_pid_target(target_id: str, path: Path, service_hint: str,
                          paths: RuntimePaths, apply: bool, boot_time: float,
                          probe: Callable[[int], Dict[str, Any]], stamp: str,
                          require_lock: bool = False, lock_unheld: bool = False,
                          transaction: bool = False) -> Dict[str, Any]:
    path = Path(path)
    row = base_row(target_id, path, 'transaction-json' if transaction else 'pid-json')
    if not path.exists():
        return row
    try:
        blob = read_json_blob(path)
    except (OSError, RuntimeError) as exc:
        row.update({'status': 'unreadable', 'reason': type(exc).__name__})
        return row
    if _json_read_limited(row, blob):
        return row

    data = blob['data'] if isinstance(blob['data'], Mapping) else None
    preboot, boundary_reason, boundary_detail = file_boot_boundary(path, data, boot_time, mtime=blob['mtime'])
    row['preboot'] = preboot
    row['bootProof'] = boundary_reason
    if boundary_detail:
        row['mtime'] = boundary_detail.get('mtime')
        if boundary_detail.get('newestRecordedTime'):
            row['newestRecordedTime'] = boundary_detail['newestRecordedTime']

    if not blob['ok']:
        row['status'] = 'corrupt-json'
        if transaction:
            row['reason'] = 'transaction-phase-unproven'
        elif not preboot:
            _mark_unprebooted(row, boundary_reason)
        elif require_lock and not lock_unheld:
            row['reason'] = 'runtime-lock-held-or-unproven'
        elif not apply:
            row['action'] = 'would-quarantine'
            row['reason'] = 'corrupt-json-preboot'
        else:
            try:
                archived = quarantine_file(path, paths.archive_root, stamp, target_id, blob['sha256'],
                                           mtime_ns=blob['mtimeNs'])
                row.update({'action': 'quarantined', 'mutated': True,
                            'reason': 'corrupt-json-preboot', 'archivePath': archived['path']})
            except Exception as exc:
                _mutation_error(row, exc)
        return row

    if data is None:
        row['status'] = 'unknown-schema'
        row['reason'] = 'json-top-level-not-object'
        return row
    pid = extract_pid(data)
    row['pid'] = pid
    if not pid:
        row['status'] = 'no-pid'
        row['reason'] = 'pid-missing'
        return row

    evidence = evaluate_pid_record(pid, data, blob['mtime'], preboot, service_hint, probe, boot_time)
    row['pidState'] = evidence['processState']
    row['pidProof'] = evidence['proof']
    if evidence.get('createTime'):
        row['processCreateTime'] = evidence['createTime']
    if evidence.get('serviceMatch') is not None:
        row['serviceMatch'] = evidence['serviceMatch']

    if evidence['status'] not in ('dead', 'reused'):
        row['status'] = 'ok' if evidence['status'] == 'live' else 'pid-unknown'
        row['reason'] = 'pid-live' if evidence['status'] == 'live' else 'pid-state-unproven'
        return row

    row['status'] = 'stale-pid-dead' if evidence['status'] == 'dead' else 'stale-pid-reused'
    if not preboot:
        _mark_unprebooted(row, boundary_reason)
        return row
    if transaction:
        phase = data.get('phase')
        if not isinstance(phase, str) or phase not in TERMINAL_TRANSACTION_PHASES:
            row['status'] = 'recovery-state-preserved'
            row['reason'] = 'nonterminal-transaction-recovery-state'
            return row
        row['phase'] = phase
    if require_lock and not lock_unheld:
        row['reason'] = 'runtime-lock-held-or-unproven'
        return row
    if not apply:
        row['action'] = 'would-archive'
        row['reason'] = 'proven-' + evidence['status'] + '-preboot'
        return row
    try:
        archived = quarantine_file(path, paths.archive_root, stamp, target_id, blob['sha256'],
                                   mtime_ns=blob['mtimeNs'])
        row.update({'action': 'archived', 'mutated': True,
                    'reason': 'proven-' + evidence['status'] + '-preboot',
                    'archivePath': archived['path']})
    except Exception as exc:
        _mutation_error(row, exc)
    return row


def audit_plain_pid_file(target_id: str, path: Path, service_hint: str,
                         paths: RuntimePaths, apply: bool, boot_time: float,
                         probe: Callable[[int], Dict[str, Any]], stamp: str) -> Dict[str, Any]:
    path = Path(path)
    row = base_row(target_id, path, 'pid-file')
    if not path.exists():
        return row
    try:
        mutation_path_guard(path)
        raw = path.read_bytes()
    except (OSError, RuntimeError) as exc:
        row.update({'status': 'unreadable', 'reason': type(exc).__name__})
        return row
    digest = sha256_bytes(raw)
    _file_row_common(row, digest, len(raw))
    preboot, boundary_reason, _detail = file_boot_boundary(path, None, boot_time)
    row['preboot'] = preboot
    row['bootProof'] = boundary_reason

    text = raw.decode('ascii', 'ignore').strip()
    strict = re.fullmatch(r'(\d{1,7})', text)
    corrupt = bool(raw.count(b'\x00')) or strict is None
    if corrupt:
        row['status'] = 'corrupt-pid-file'
        if not preboot:
            _mark_unprebooted(row, boundary_reason)
        elif not apply:
            row['action'] = 'would-quarantine'
            row['reason'] = 'corrupt-pid-file-preboot'
        else:
            try:
                archived = quarantine_file(path, paths.archive_root, stamp, target_id, digest)
                row.update({'action': 'quarantined', 'mutated': True,
                            'reason': 'corrupt-pid-file-preboot', 'archivePath': archived['path']})
            except Exception as exc:
                _mutation_error(row, exc)
        return row

    pid = int(strict.group(1))
    row['pid'] = pid
    try:
        file_mtime = path.stat().st_mtime
    except OSError:
        file_mtime = 0.0
    evidence = evaluate_pid_record(pid, {'pid': pid}, file_mtime, preboot, service_hint, probe, boot_time)
    row['pidState'] = evidence['processState']
    row['pidProof'] = evidence['proof']
    if evidence['status'] not in ('dead', 'reused'):
        row['status'] = 'ok' if evidence['status'] == 'live' else 'pid-unknown'
        row['reason'] = 'pid-live' if evidence['status'] == 'live' else 'pid-state-unproven'
        return row
    row['status'] = 'stale-pid-dead' if evidence['status'] == 'dead' else 'stale-pid-reused'
    if not preboot:
        _mark_unprebooted(row, boundary_reason)
    elif not apply:
        row['action'] = 'would-archive'
        row['reason'] = 'proven-' + evidence['status'] + '-preboot'
    else:
        try:
            archived = quarantine_file(path, paths.archive_root, stamp, target_id, digest)
            row.update({'action': 'archived', 'mutated': True,
                        'reason': 'proven-' + evidence['status'] + '-preboot',
                        'archivePath': archived['path']})
        except Exception as exc:
            _mutation_error(row, exc)
    return row


def audit_operation_lock(path: Path, boot_time: Optional[float], lock_state: str) -> Dict[str, Any]:
    path = Path(path)
    row = base_row('g2-operation-lock', path, 'byte-lock')
    if not path.exists():
        return row
    try:
        mutation_path_guard(path)
        stat = path.stat()
    except (OSError, RuntimeError) as exc:
        row.update({'status': 'unreadable', 'reason': type(exc).__name__})
        return row
    row['exists'] = True
    row['size'] = stat.st_size
    row['lockState'] = lock_state
    preboot, boundary_reason, _detail = file_boot_boundary(path, None, boot_time)
    row['preboot'] = preboot
    row['bootProof'] = boundary_reason

    if lock_state == 'held':
        row['status'] = 'held'
        row['reason'] = 'runtime-operation-active-or-unproven'
        return row
    if lock_state != 'unheld':
        row['status'] = 'unproven'
        row['reason'] = 'lock-state-' + lock_state
        return row

    row.update(status='ok', reason='coordination-lock-preserved')
    return row


def audit_autostart_sweep(paths: RuntimePaths, apply: bool, boot_time: float, stamp: str) -> List[Dict[str, Any]]:
    root = Path(paths.sweep_dir)
    if not root.exists():
        row = base_row('autostart-sweep', root, 'json-directory')
        return [row]
    if not root.is_dir():
        row = base_row('autostart-sweep', root, 'json-directory')
        row.update({'exists': True, 'status': 'not-directory', 'reason': 'expected-directory'})
        return [row]
    try:
        mutation_path_guard(root)
        latest = root / 'last-sweep.json'
        files = sorted((p for p in root.rglob('*.json') if p.is_file()),
                       key=lambda path: (path != latest, str(path).lower()))
    except (OSError, RuntimeError) as exc:
        row = base_row('autostart-sweep', root, 'json-directory')
        row.update({'exists': True, 'status': 'unreadable', 'reason': type(exc).__name__})
        return [row]
    truncated = len(files) > MAX_SWEEP_FILES
    files = files[:MAX_SWEEP_FILES]
    rows: List[Dict[str, Any]] = []
    for path in files:
        try:
            rel = path.relative_to(root).as_posix()
        except ValueError:
            rel = path.name
        target_id = 'autostart-sweep:' + rel
        row = base_row(target_id, path, 'sweep-json')
        try:
            if not path.resolve().is_relative_to(root.resolve()):
                raise RuntimeError('sweep-path-outside-root')
            blob = read_json_blob(path)
        except (OSError, RuntimeError) as exc:
            row.update({'status': 'unreadable', 'reason': type(exc).__name__})
            rows.append(row)
            continue
        if _json_read_limited(row, blob):
            rows.append(row)
            continue
        data = blob['data'] if isinstance(blob['data'], Mapping) else None
        preboot, boundary_reason, _detail = file_boot_boundary(path, data, boot_time, mtime=blob['mtime'])
        row['preboot'] = preboot
        row['bootProof'] = boundary_reason
        if path == latest and blob['ok'] and preboot:
            row.update(status='stale-sweep-preboot', reason='sweep-report-predates-boot', action='would-archive')
            if apply:
                try:
                    archived = quarantine_file(path, paths.archive_root, stamp, target_id, blob['sha256'],
                                               mtime_ns=blob['mtimeNs'])
                    row.update(action='archived', mutated=True, archivePath=archived['path'])
                except Exception as exc:
                    _mutation_error(row, exc)
        elif blob['ok'] and not blob['bom']:
            row['status'] = 'ok'
            row['reason'] = 'valid-json'
        elif blob['ok'] and blob['bom']:
            row['status'] = 'json-bom'
            if not preboot:
                _mark_unprebooted(row, boundary_reason)
            elif not apply:
                row['action'] = 'would-repair'
                row['reason'] = 'bom-json-preboot'
            else:
                try:
                    archived = archive_bytes(path, blob['raw'], paths.archive_root, stamp, target_id)
                    verify_snapshot(path, blob['sha256'], blob['mtimeNs'])
                    atomic_write_json(path, blob['data'])
                    row.update({'action': 'repaired', 'mutated': True,
                                'reason': 'bom-json-canonicalized', 'archivePath': archived['path']})
                except Exception as exc:
                    _mutation_error(row, exc)
        else:
            row['status'] = 'corrupt-json'
            if not preboot:
                _mark_unprebooted(row, boundary_reason)
            elif not apply:
                row['action'] = 'would-quarantine'
                row['reason'] = 'corrupt-json-preboot'
            else:
                try:
                    archived = quarantine_file(path, paths.archive_root, stamp, target_id, blob['sha256'],
                                               mtime_ns=blob['mtimeNs'])
                    row.update({'action': 'quarantined', 'mutated': True,
                                'reason': 'corrupt-json-preboot', 'archivePath': archived['path']})
                except Exception as exc:
                    _mutation_error(row, exc)
        rows.append(row)
    if not rows:
        row = base_row('autostart-sweep', root, 'json-directory')
        row.update({'exists': True, 'status': 'ok', 'reason': 'no-json-files'})
        rows.append(row)
    if truncated:
        row = base_row('autostart-sweep:truncated', root, 'json-directory')
        row.update({'exists': True, 'status': 'truncated', 'reason': 'max-files-' + str(MAX_SWEEP_FILES)})
        rows.append(row)
    return rows


def audit_previous_receipt(paths: RuntimePaths, apply: bool, boot_time: Optional[float],
                           stamp: str) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    path = paths.receipt
    row = base_row('post-boot-runtime-state:' + path.name, path, 'runtime-receipt')
    if not path.exists():
        return row, None
    try:
        blob = read_json_blob(path)
        if _json_read_limited(row, blob):
            return row, None
        data = blob['data'] if isinstance(blob['data'], Mapping) else None
        preboot, proof, _ = file_boot_boundary(path, data, boot_time, mtime=blob['mtime'])
        row.update(status='ok', reason='receipt-retained', preboot=preboot, bootProof=proof)
        if preboot:
            row.update(status='stale-receipt-preboot', reason='receipt-predates-boot', action='would-archive')
            if apply:
                archived = archive_bytes(path, blob['raw'], paths.archive_root, stamp, row['id'])
                row.update(action='archived', archivePath=archived['path'])
        return row, blob
    except (OSError, RuntimeError) as exc:
        _mutation_error(row, exc)
        return row, None


def validate_runtime_paths(paths: RuntimePaths, apply: bool, persist_receipt: bool) -> None:
    g2_dirs = {paths.g2_runtime.resolve(), (paths.root / 'run' / 'g2-runtime').resolve()}
    state_files = (paths.grok_active_sessions, paths.hermes_pid, paths.ollama_pid)
    sweep = paths.sweep_dir.resolve()
    if any(path.resolve().is_relative_to(g2) for g2 in g2_dirs for path in state_files) or any(
        sweep.is_relative_to(g2) or g2.is_relative_to(sweep) for g2 in g2_dirs
    ):
        raise RuntimeError('state-path-overlaps-g2-runtime')
    if not persist_receipt:
        return
    receipt = paths.receipt.resolve()
    state_dirs = (*g2_dirs, sweep, paths.archive_root.resolve())
    if not apply:
        state_dirs += ((paths.root / 'var' / 'post-boot-runtime-state').resolve(),)
    if any(receipt == path.resolve() for path in state_files) or any(
        receipt.is_relative_to(path) for path in state_dirs
    ):
        raise RuntimeError('receipt-overlaps-runtime-state')
    mutation_path_guard(paths.receipt)


def write_receipt(path: Path, payload: Mapping[str, Any]) -> None:
    atomic_write_json(Path(path), dict(payload))


def summarize(rows: Iterable[Mapping[str, Any]]) -> Dict[str, int]:
    rows = list(rows)
    return {
        'targets': len(rows),
        'existing': sum(1 for row in rows if row.get('exists')),
        'stale': sum(1 for row in rows if str(row.get('status', '')).startswith('stale-')),
        'corrupt': sum(1 for row in rows if 'corrupt' in str(row.get('status', ''))),
        'mutated': sum(1 for row in rows if row.get('mutated')),
        'planned': sum(1 for row in rows if str(row.get('action', '')).startswith('would-')),
        'errors': sum(1 for row in rows if row.get('status') in ('mutation-error', 'unreadable')),
    }


def run_audit(paths: RuntimePaths, apply: bool = False, boot_time: Optional[float] = None,
              probe_pid: Optional[Callable[[int], Dict[str, Any]]] = None,
              write_dry_run_receipt: bool = False) -> Dict[str, Any]:
    """Audit all configured runtime state and optionally apply proven repairs."""
    paths = RuntimePaths(
        root=Path(paths.root),
        grok_active_sessions=Path(paths.grok_active_sessions),
        g2_runtime=Path(paths.g2_runtime),
        hermes_pid=Path(paths.hermes_pid),
        ollama_pid=Path(paths.ollama_pid),
        sweep_dir=Path(paths.sweep_dir),
        archive_root=Path(paths.archive_root),
        receipt=Path(paths.receipt),
    )
    persist_receipt = apply or write_dry_run_receipt
    validate_runtime_paths(paths, apply, persist_receipt)
    probe = probe_pid or globals()['probe_pid']
    boot = float(boot_time) if boot_time is not None else system_boot_time()
    stamp = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    rows: List[Dict[str, Any]] = []
    operation_path = paths.g2_runtime / 'operation.lock'
    held_lock: Optional[ByteLock] = None
    lock_state = 'missing'
    lock_unheld = False

    rows.append(audit_active_sessions(paths, apply, boot, probe, stamp))
    try:
        if apply:
            if operation_path.exists() and not operation_path.is_symlink():
                try:
                    if operation_path.stat().st_size >= 1:
                        held_lock = ByteLock(operation_path)
                        lock_unheld = held_lock.acquire()
                        lock_state = 'unheld' if lock_unheld else 'held'
                    else:
                        lock_state = 'empty-unproven'
                except OSError:
                    lock_state = 'unreadable'
            lock_probe_state = lock_state
        else:
            lock_probe = probe_byte_lock(operation_path)
            lock_probe_state = str(lock_probe.get('state') or 'unknown')
            lock_state = lock_probe_state
            lock_unheld = lock_probe_state == 'unheld'

        rows.append(audit_json_pid_target(
            'g2-candidate', paths.g2_runtime / 'candidate.json', 'g2', paths, apply,
            boot, probe, stamp, require_lock=True, lock_unheld=lock_unheld, transaction=False))
        rows.append(audit_json_pid_target(
            'g2-transaction', paths.g2_runtime / 'transaction.json', 'g2', paths, apply,
            boot, probe, stamp, require_lock=True, lock_unheld=lock_unheld, transaction=True))
        rows.append(audit_operation_lock(operation_path, boot, lock_probe_state))
    finally:
        if held_lock is not None:
            held_lock.release()
    rows.append(audit_json_pid_target(
        'hermes-gateway-pid', paths.hermes_pid, 'hermes', paths, apply, boot, probe, stamp))
    rows.append(audit_plain_pid_file('ollama-pid', paths.ollama_pid, 'ollama', paths, apply, boot, probe, stamp))
    rows.extend(audit_autostart_sweep(paths, apply, boot, stamp))
    previous, snapshot = audit_previous_receipt(paths, apply, boot, stamp)
    rows.append(previous)
    if persist_receipt:
        try:
            if snapshot is not None:
                verify_snapshot(paths.receipt, snapshot['sha256'], snapshot['mtimeNs'])
            elif previous['status'] != 'missing' or paths.receipt.exists():
                raise RuntimeError('receipt-snapshot-unproven')
            previous['mutated'] = previous['action'] == 'archived'
        except (OSError, RuntimeError) as exc:
            if previous['status'] not in ('unreadable', 'mutation-error'):
                _mutation_error(previous, exc)
            persist_receipt = False

    receipt: Dict[str, Any] = {
        'schema': SCHEMA,
        'mode': 'apply' if apply else 'dry-run',
        'generatedAt': utc_iso(),
        'bootTime': utc_iso(boot) if boot is not None else None,
        'root': str(paths.root),
        'psutilAvailable': psutil is not None,
        'receiptWritten': persist_receipt,
        'redaction': 'receipt contains paths, file hashes, pids, timestamps, and reason codes only; command lines and session payload values are omitted',
        'safety': {
            'managePyTouched': False,
            'operationLockPreserved': True,
            'g2MutationRequiresUnheldOperationLock': True,
            'nonTerminalTransactionPreserved': True,
        },
        'summary': summarize(rows),
        'targets': rows,
    }
    if persist_receipt:
        write_receipt(paths.receipt, receipt)
    return receipt


def default_paths(root: Optional[Path] = None) -> RuntimePaths:
    project_root = Path(root) if root else Path(__file__).resolve().parents[1]
    local_appdata = Path(os.environ.get('LOCALAPPDATA') or (Path.home() / 'AppData' / 'Local'))
    grok_home = Path(os.environ.get('GROK_HOME') or (Path.home() / '.grok'))
    ollama_home = Path(os.environ.get('OLLAMA_HOME') or (local_appdata / 'Ollama'))
    return RuntimePaths(
        root=project_root,
        grok_active_sessions=grok_home / 'active_sessions.json',
        g2_runtime=project_root / 'run' / 'g2-runtime',
        hermes_pid=local_appdata / 'hermes' / 'gateway.pid',
        ollama_pid=ollama_home / 'ollama.pid',
        sweep_dir=project_root / 'var' / 'autostart-sweep',
        archive_root=project_root / 'var' / 'post-boot-runtime-state' / 'archive',
        receipt=project_root / 'var' / 'post-boot-runtime-state' / 'latest.json',
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', dest='apply', action='store_false', help='audit only (default)')
    mode.add_argument('--apply', dest='apply', action='store_true', help='apply proven repairs')
    parser.set_defaults(apply=False)
    parser.add_argument('--root', type=Path, default=None, help='demo-1 project root')
    parser.add_argument('--grok-active-sessions', type=Path, default=None)
    parser.add_argument('--g2-runtime', type=Path, default=None)
    parser.add_argument('--hermes-pid', type=Path, default=None)
    parser.add_argument('--ollama-pid', type=Path, default=None)
    parser.add_argument('--sweep-dir', type=Path, default=None)
    parser.add_argument('--archive-root', type=Path, default=None)
    parser.add_argument('--receipt', type=Path, default=None, help='write a receipt here; use a separate output path in dry-run')
    parser.add_argument('--boot-time', default=None, help='ISO/epoch boot boundary override for tests')
    parser.add_argument('--json', action='store_true', help='print the full redacted receipt')
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    base = default_paths(args.root)
    paths = RuntimePaths(
        root=Path(args.root) if args.root else base.root,
        grok_active_sessions=args.grok_active_sessions or base.grok_active_sessions,
        g2_runtime=args.g2_runtime or base.g2_runtime,
        hermes_pid=args.hermes_pid or base.hermes_pid,
        ollama_pid=args.ollama_pid or base.ollama_pid,
        sweep_dir=args.sweep_dir or base.sweep_dir,
        archive_root=args.archive_root or base.archive_root,
        receipt=args.receipt or base.receipt,
    )
    boot_override: Optional[float] = None
    if args.boot_time:
        boot_override = parse_time_value(args.boot_time)
        if boot_override is None:
            print('invalid --boot-time', file=sys.stderr)
            return 2
    try:
        receipt = run_audit(paths, apply=args.apply, boot_time=boot_override,
                            write_dry_run_receipt=args.receipt is not None)
    except Exception as exc:  # noqa: BLE001 - CLI must fail closed with a compact error
        print('post_boot_runtime_state error: ' + type(exc).__name__ + ': ' + str(exc)[:160], file=sys.stderr)
        return 2
    compact = {
        'status': 'OK',
        'mode': receipt['mode'],
        'receipt': str(paths.receipt) if receipt['receiptWritten'] else None,
        'summary': receipt['summary'],
    }
    if args.json:
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(compact, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
