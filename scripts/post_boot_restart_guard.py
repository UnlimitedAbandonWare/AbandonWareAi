#!/usr/bin/env python3
"""Persistent boot-aware bounded restart guard.

The guard records why a service failed, authorizes a bounded number of restart
retries in a rolling time window, and converts repeated non-fatal crash loops
into an explicit HOLD_UNRECOVERABLE state.  Fatal auth/quota failures
(401/403/429) are never auto-retried and survive OS reboots until an operator
clears them.
"""

from __future__ import annotations

import argparse
import copy
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

SCHEMA = 'post-boot-restart-guard/v1'
DEFAULT_MAX_RETRIES = 3
DEFAULT_WINDOW_SECONDS = 30 * 60
DEFAULT_HEALTHY_RESET_SECONDS = 15 * 60
DEFAULT_LOCK_TIMEOUT_SECONDS = 5.0
DEFAULT_MAX_EVENTS = 100
DEFAULT_BACKOFF_BASE_SECONDS = 0
DEFAULT_BACKOFF_MULTIPLIER = 3
DEFAULT_BACKOFF_MAX_SECONDS = 300

ALLOW_RESTART = 'ALLOW_RESTART'
BACKOFF_WAIT = 'BACKOFF_WAIT'
HOLD_UNRECOVERABLE = 'HOLD_UNRECOVERABLE'
HOLD_FATAL = 'HOLD_FATAL'
HOLD_MANUAL_STOP = 'HOLD_MANUAL_STOP'
HEALTHY = 'HEALTHY'
RESTARTABLE = 'RESTARTABLE'
UNKNOWN = 'UNKNOWN'
ABSENT = 'ABSENT'

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE_PATH = ROOT / 'var' / 'post-boot-restart-guard' / 'state.json'

_FATAL_STATUS_CAUSES = {
    401: 'auth_401',
    403: 'forbidden_403',
    429: 'rate_limit_429',
}

_REMEDIATION = {
    'auth_401': 'Stop automatic restart. Renew or repair authentication credentials through the owned auth flow, then manually clear the fatal hold.',
    'forbidden_403': 'Stop automatic restart. Fix permissions, scopes, or provider authorization, then manually clear the fatal hold.',
    'rate_limit_429': 'Stop automatic restart. Wait for quota/rate-limit recovery or change the route/policy, then manually clear the fatal hold.',
    'missing_executable': 'Diagnose the launcher executable/path and repair the target; do not restart until the executable exists.',
    'dependency_missing': 'Install or repair the missing dependency before any further restart attempt.',
    'port_conflict': 'Identify the process owning the port and resolve ownership before relaunching.',
    'permission_denied': 'Fix filesystem/service permissions; repeated restart will not repair access denial.',
    'config_error': 'Fix the malformed or missing configuration before relaunching.',
    'timeout': 'Inspect startup logs and dependency readiness; retry only after the timeout cause is understood.',
    'resource_exhausted': 'Free memory/disk resources or reduce the service footprint before relaunching.',
    'exit_nonzero': 'Inspect the recorded failure evidence and fix the crash cause before further retries.',
    'unknown_crash': 'Inspect service logs and record a more specific root cause before further retries.',
    'restart_budget_exhausted': 'Do not loop restarts. Diagnose the newest root-cause event, repair the service, then manually clear or wait for a new boot/healthy evidence as policy allows.',
    'manual_stop': 'Automatic restart is excluded while manual stop is active. Clear the manual stop explicitly after maintenance is complete.',
}


def utc_iso(epoch_seconds):
    return datetime.fromtimestamp(float(epoch_seconds), tz=timezone.utc).isoformat().replace('+00:00', 'Z')


def compact_timestamp(epoch_seconds):
    return datetime.fromtimestamp(float(epoch_seconds), tz=timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')


def coerce_time(value=None):
    if value is None:
        return time.time()
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc).timestamp()
        return value.timestamp()
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        try:
            return float(text)
        except ValueError:
            pass
        try:
            return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()
        except ValueError as exc:
            raise ValueError('invalid time value: %r' % value) from exc
    raise ValueError('invalid time value type: %r' % type(value).__name__)


@lru_cache(maxsize=1)
def detect_boot_id():
    """Return a stable boot identifier, preferring exact OS boot time."""
    override = os.environ.get('POST_BOOT_RESTART_GUARD_BOOT_ID')
    if override:
        return override.strip() or 'unknown-boot'

    if os.name == 'nt':
        command = (
            "(Get-CimInstance Win32_OperatingSystem).LastBootUpTime."
            "ToUniversalTime().ToString('o')"
        )
        try:
            kwargs = {}
            if hasattr(subprocess, 'CREATE_NO_WINDOW'):
                kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
            completed = subprocess.run(
                ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command],
                capture_output=True, text=True, timeout=5, **kwargs)
            value = completed.stdout.strip().splitlines()
            if completed.returncode == 0 and value and value[0].strip():
                return 'windows-' + value[0].strip()
        except Exception:
            pass
        try:
            uptime_ms = ctypes.windll.kernel32.GetTickCount64()
            boot_epoch = int(time.time() - (uptime_ms / 1000.0))
            return 'windows-approx-%d' % (boot_epoch // 60)
        except Exception:
            return 'windows-unknown-boot'

    try:
        with open('/proc/stat', encoding='utf-8') as handle:
            for line in handle:
                if line.startswith('btime '):
                    return 'linux-btime-' + line.split()[1].strip()
    except Exception:
        pass

    if sys.platform == 'darwin':
        try:
            completed = subprocess.run(
                ['sysctl', '-n', 'kern.boottime'], capture_output=True, text=True, timeout=3)
            match = re.search(r'sec\s*=\s*(\d+)', completed.stdout)
            if completed.returncode == 0 and match:
                return 'darwin-btime-' + match.group(1)
        except Exception:
            pass
    return 'unknown-boot'


def redact_text(text, limit=800):
    if text is None:
        return ''
    value = str(text)
    value = re.sub(r'(?i)\b(authorization)(\s*[:=]\s*)(?:bearer\s+)?[^\s,;]+', r'\1\2<redacted>', value)
    value = re.sub(r'(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+', 'Bearer <redacted>', value)
    value = re.sub(
        r'(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|token|secret|password|passwd|client[_-]?secret)(\s*[:=]\s*)[^\s,;]+',
        r'\1\2<redacted>', value)
    value = re.sub(r'\bsk-[A-Za-z0-9][A-Za-z0-9_-]{6,}\b', 'sk-<redacted>', value)
    value = value.replace('\x00', '\\x00')
    if len(value) > limit:
        return value[:limit] + '...<truncated>'
    return value


def _first_status_in_text(text):
    patterns = [
        r'(?i)\bhttp(?:[_ -]?status(?:[_ -]?code)?)?\D{0,12}(401|403|429)\b',
        r'(?i)\bstatus(?:\s*code)?["\']?\s*[:=]\s*["\']?(401|403|429)\b',
        r'(?i)\berror\D{0,8}(401|403|429)\b',
        r'(?i)\b(401|403|429)\s+(?:unauthorized|forbidden|too many requests)\b',
        r'(?i)\b(?:unauthorized|forbidden|rate[_ -]?limited|quota[_ -]?exceeded)\b[^\n]{0,40}\b(401|403|429)\b',
        r'(?m)^\s*(401|403|429)\s*$',
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            try:
                return int(match.group(1))
            except (TypeError, ValueError):
                return None
    lowered = text.lower()
    if 'unauthorized' in lowered or 'invalid authentication' in lowered:
        return 401
    if 'forbidden' in lowered or 'access denied by provider' in lowered:
        return 403
    if 'rate limit' in lowered or 'rate_limit' in lowered or 'quota exceeded' in lowered:
        return 429
    return None


def classify_failure(exit_code=None, stderr=None, stdout=None, reason=None, http_status=None):
    parts = []
    for value in (reason, stderr, stdout):
        if value:
            parts.append(str(value))
    evidence_raw = '\n'.join(parts)
    evidence = redact_text(evidence_raw)
    lowered = evidence_raw.lower()

    status = None
    if http_status is not None:
        try:
            status = int(http_status)
        except (TypeError, ValueError):
            status = None
    if status not in _FATAL_STATUS_CAUSES:
        status = _first_status_in_text(evidence_raw)
    if status is None and exit_code in _FATAL_STATUS_CAUSES:
        status = int(exit_code)

    if status in _FATAL_STATUS_CAUSES:
        cause = _FATAL_STATUS_CAUSES[status]
        summaries = {
            'auth_401': 'authentication failed with HTTP 401',
            'forbidden_403': 'authorization failed with HTTP 403',
            'rate_limit_429': 'rate limit or quota failed with HTTP 429',
        }
        return {
            'cause': cause,
            'fatal': True,
            'httpStatus': status,
            'summary': summaries[cause],
            'remediation': _REMEDIATION[cause],
            'evidence': evidence,
        }

    if exit_code in (126, 127) or any(token in lowered for token in (
            'is not recognized as an internal or external command',
            'no such file or directory', 'filenotfounderror', 'cannot find the file',
            'cannot find the path', 'executable not found', 'missing executable')):
        cause = 'missing_executable'
    elif any(token in lowered for token in (
            'modulenotfounderror', 'importerror', 'classnotfoundexception',
            'dependency missing', 'missing dependency', 'dll load failed')):
        cause = 'dependency_missing'
    elif ('port' in lowered and ('in use' in lowered or 'already' in lowered)) or 'address already in use' in lowered:
        cause = 'port_conflict'
    elif 'permission denied' in lowered or 'access is denied' in lowered or 'access denied' in lowered:
        cause = 'permission_denied'
    elif any(token in lowered for token in (
            'config error', 'invalid config', 'missing config', 'jsondecodeerror',
            'yaml scanner error', 'parse error', 'malformed configuration')):
        cause = 'config_error'
    elif 'timed out' in lowered or 'timeout' in lowered:
        cause = 'timeout'
    elif 'outofmemory' in lowered or 'out of memory' in lowered or 'disk full' in lowered:
        cause = 'resource_exhausted'
    elif exit_code not in (None, 0):
        cause = 'exit_nonzero'
    else:
        cause = 'unknown_crash'

    summaries = {
        'missing_executable': 'executable or launcher target missing',
        'dependency_missing': 'required dependency is missing',
        'port_conflict': 'required port is already owned by another process',
        'permission_denied': 'service launch denied by permissions',
        'config_error': 'service configuration is missing or malformed',
        'timeout': 'service start or readiness probe timed out',
        'resource_exhausted': 'service failed because system resources were exhausted',
        'exit_nonzero': 'service exited with a non-zero exit code',
        'unknown_crash': 'service crashed for an unclassified non-fatal reason',
    }
    return {
        'cause': cause,
        'fatal': False,
        'httpStatus': None,
        'summary': summaries[cause],
        'remediation': _REMEDIATION[cause],
        'evidence': evidence,
    }


class _FileLock:
    def __init__(self, path, timeout=DEFAULT_LOCK_TIMEOUT_SECONDS):
        self.path = Path(path)
        self.timeout = float(timeout)
        self.handle = None
        self._locked = False

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.path, 'a+b')
        self.handle.seek(0, os.SEEK_END)
        if self.handle.tell() == 0:
            self.handle.write(b'\0')
            self.handle.flush()
        self.handle.seek(0)

        if os.name == 'nt':
            import msvcrt
            deadline = time.time() + self.timeout
            while True:
                try:
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
                    self._locked = True
                    break
                except OSError:
                    if time.time() >= deadline:
                        self.handle.close()
                        self.handle = None
                        raise TimeoutError('restart guard state lock timeout: %s' % self.path)
                    time.sleep(0.05)
        else:
            try:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX)
                self._locked = True
            except ImportError:
                self._locked = False
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if self.handle is not None and self._locked:
                self.handle.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    try:
                        import fcntl
                        fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
                    except ImportError:
                        pass
        finally:
            if self.handle is not None:
                self.handle.close()
            self.handle = None
            self._locked = False
        return False


def empty_state(now=None):
    at = coerce_time(now)
    return {
        'schema': SCHEMA,
        'createdAt': at,
        'createdAtUtc': utc_iso(at),
        'updatedAt': at,
        'updatedAtUtc': utc_iso(at),
        'services': {},
    }


class RestartGuard:
    def __init__(self, state_path=None, max_retries=DEFAULT_MAX_RETRIES,
                 window_seconds=DEFAULT_WINDOW_SECONDS,
                 healthy_reset_seconds=DEFAULT_HEALTHY_RESET_SECONDS,
                 boot_id=None, max_events=DEFAULT_MAX_EVENTS,
                 lock_timeout=DEFAULT_LOCK_TIMEOUT_SECONDS,
                 backoff_base_seconds=DEFAULT_BACKOFF_BASE_SECONDS,
                 backoff_multiplier=DEFAULT_BACKOFF_MULTIPLIER,
                 backoff_max_seconds=DEFAULT_BACKOFF_MAX_SECONDS):
        self.state_path = Path(state_path) if state_path else DEFAULT_STATE_PATH
        self.lock_path = self.state_path.with_name(self.state_path.name + '.lock')
        self.max_retries = int(max_retries)
        if self.max_retries < 0:
            raise ValueError('max_retries must be >= 0')
        self.window_seconds = int(window_seconds)
        if self.window_seconds <= 0:
            raise ValueError('window_seconds must be > 0')
        self.healthy_reset_seconds = int(healthy_reset_seconds)
        if self.healthy_reset_seconds <= 0:
            raise ValueError('healthy_reset_seconds must be > 0')
        self.boot_id = boot_id
        self.max_events = int(max_events)
        self.lock_timeout = float(lock_timeout)
        self.backoff_base_seconds = float(backoff_base_seconds)
        if self.backoff_base_seconds < 0:
            raise ValueError('backoff_base_seconds must be >= 0')
        self.backoff_multiplier = float(backoff_multiplier)
        if self.backoff_multiplier < 1:
            raise ValueError('backoff_multiplier must be >= 1')
        self.backoff_max_seconds = float(backoff_max_seconds)
        if self.backoff_max_seconds <= 0:
            raise ValueError('backoff_max_seconds must be > 0')

    def _boot(self, boot_id=None):
        return str(boot_id or self.boot_id or detect_boot_id())

    @contextmanager
    def _locked_state(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        with _FileLock(self.lock_path, timeout=self.lock_timeout):
            state = self._read_state()
            yield state
            self._write_state(state)

    def _read_state(self):
        if not self.state_path.exists():
            return empty_state()
        try:
            with open(self.state_path, encoding='utf-8') as handle:
                state = json.load(handle)
            if not isinstance(state, dict) or not isinstance(state.get('services'), dict):
                raise ValueError('restart guard state has invalid shape')
            if state.get('schema') != SCHEMA:
                state['schema'] = SCHEMA
            return state
        except Exception:
            at = time.time()
            quarantine = self.state_path.with_name(
                self.state_path.name + '.corrupt-' + compact_timestamp(at))
            try:
                shutil.copy2(self.state_path, quarantine)
            except Exception:
                pass
            return empty_state(at)

    def _write_state(self, state):
        at = time.time()
        state['schema'] = SCHEMA
        state['updatedAt'] = at
        state['updatedAtUtc'] = utc_iso(at)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_name(self.state_path.name + '.tmp-' + uuid.uuid4().hex)
        with open(tmp, 'w', encoding='utf-8', newline='\n') as handle:
            json.dump(state, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.state_path)

    def _validate_service(self, service):
        value = str(service or '').strip()
        if not value:
            raise ValueError('service name is required')
        if len(value) > 128 or any(ord(ch) < 32 for ch in value):
            raise ValueError('service name is invalid')
        return value

    def _new_service(self, service, now, boot):
        return {
            'service': service,
            'status': UNKNOWN,
            'bootId': boot,
            'createdAt': now,
            'createdAtUtc': utc_iso(now),
            'updatedAt': now,
            'updatedAtUtc': utc_iso(now),
            'failureEvents': [],
            'restartEvents': [],
            'manualClears': [],
            'manualStop': None,
            'manualStopEvents': [],
            'manualStopClears': [],
            'counterResetAt': 0.0,
            'lastCounterReset': {
                'at': 0.0,
                'timeUtc': None,
                'bootId': boot,
                'reason': 'initial_state',
            },
            'bootResetCount': 0,
            'hold': None,
            'healthySince': None,
            'lastHealthyAt': None,
            'lastFailureAt': None,
        }

    def _get_service(self, state, service, now, boot):
        services = state.setdefault('services', {})
        if service not in services or not isinstance(services.get(service), dict):
            services[service] = self._new_service(service, now, boot)
        return services[service]

    def _reset_counters(self, svc, now, boot, reason):
        svc['counterResetAt'] = now
        svc['lastCounterReset'] = {
            'at': now,
            'timeUtc': utc_iso(now),
            'bootId': boot,
            'reason': reason,
        }
        hold = svc.get('hold')
        if hold and not hold.get('fatal'):
            svc['hold'] = None

    def _is_known_boot_id(self, boot):
        if boot is None:
            return False
        text = str(boot).strip().lower()
        return bool(text) and text not in {'unknown', 'none', 'unavailable', 'null', 'boot-unknown', '0'}

    def _apply_boot(self, svc, now, boot):
        if not self._is_known_boot_id(boot):
            return False
        current = svc.get('bootId')
        if current == boot:
            return False
        if not self._is_known_boot_id(current):
            svc['bootId'] = boot
            svc['updatedAt'] = now
            svc['updatedAtUtc'] = utc_iso(now)
            return False
        svc['previousBootId'] = current
        svc['bootId'] = boot
        svc['bootResetCount'] = int(svc.get('bootResetCount') or 0) + 1
        svc['healthySince'] = None
        hold = svc.get('hold')
        fatal = bool(hold and hold.get('fatal'))
        self._reset_counters(svc, now, boot, 'new_os_boot')
        if fatal:
            svc['hold'] = hold
            svc['status'] = HOLD_FATAL
        else:
            svc['hold'] = None
            svc['status'] = UNKNOWN
        if svc.get('manualStop'):
            svc['status'] = HOLD_MANUAL_STOP
        svc['updatedAt'] = now
        svc['updatedAtUtc'] = utc_iso(now)
        return True

    def _prepare_service(self, state, service, now, boot, create=True):
        services = state.setdefault('services', {})
        if service not in services and not create:
            return None
        svc = self._get_service(state, service, now, boot)
        self._apply_boot(svc, now, boot)
        return svc

    def _budget(self, svc, now, boot):
        reset_at = float(svc.get('counterResetAt') or 0.0)
        window_start = now - self.window_seconds
        effective_boot = boot if self._is_known_boot_id(boot) else svc.get('bootId')

        def active(event):
            try:
                at = float(event.get('at'))
            except Exception:
                return False
            return (
                event.get('bootId') == effective_boot
                and at >= reset_at
                and at >= window_start
            )

        failures = [event for event in svc.get('failureEvents', []) if isinstance(event, dict) and active(event)]
        restarts = [event for event in svc.get('restartEvents', []) if isinstance(event, dict) and active(event)]
        return {
            'failureCount': len(failures),
            'restartCount': len(restarts),
            'maxRetries': self.max_retries,
            'windowSeconds': self.window_seconds,
            'counterResetAt': reset_at,
            'counterResetAtUtc': utc_iso(reset_at) if reset_at else None,
            'windowStart': window_start,
            'windowStartUtc': utc_iso(window_start),
        }

    def _append_capped(self, items, event):
        items.append(event)
        if self.max_events > 0 and len(items) > self.max_events:
            del items[:-self.max_events]

    def _event_fingerprint(self, service, exit_code, classification):
        import hashlib
        basis = '|'.join([
            service,
            str(exit_code),
            classification.get('cause') or '',
            classification.get('evidence') or '',
        ])
        return hashlib.sha256(basis.encode('utf-8')).hexdigest()[:16]

    def _record_failure_in_service(self, svc, service, exit_code=None, stderr=None, stdout=None,
                                   reason=None, http_status=None, now=None, boot=None):
        classification = classify_failure(
            exit_code=exit_code, stderr=stderr, stdout=stdout, reason=reason, http_status=http_status)
        event = {
            'service': service,
            'at': now,
            'timeUtc': utc_iso(now),
            'bootId': boot,
            'exitCode': exit_code,
            'cause': classification['cause'],
            'fatal': classification['fatal'],
            'httpStatus': classification['httpStatus'],
            'summary': classification['summary'],
            'remediation': classification['remediation'],
            'evidence': classification['evidence'],
            'fingerprint': self._event_fingerprint(service, exit_code, classification),
        }
        events = svc.setdefault('failureEvents', [])
        self._append_capped(events, event)
        svc['lastFailureAt'] = now
        svc['lastFailureAtUtc'] = utc_iso(now)
        svc['healthySince'] = None

        if event['fatal']:
            svc['hold'] = {
                'state': HOLD_FATAL,
                'reason': event['cause'],
                'cause': event['cause'],
                'fatal': True,
                'latchedAt': now,
                'timeUtc': utc_iso(now),
                'bootId': boot,
                'summary': event['summary'],
                'remediation': event['remediation'],
                'fingerprint': event['fingerprint'],
            }
            svc['status'] = HOLD_FATAL
        elif svc.get('status') not in (HOLD_FATAL, HOLD_UNRECOVERABLE):
            svc['status'] = RESTARTABLE
        if svc.get('manualStop'):
            svc['status'] = HOLD_MANUAL_STOP

        svc['updatedAt'] = now
        svc['updatedAtUtc'] = utc_iso(now)
        return copy.deepcopy(event)

    def _latch_unrecoverable(self, svc, now, boot):
        hold = svc.get('hold')
        if hold and hold.get('state') == HOLD_UNRECOVERABLE:
            return hold
        latest = None
        events = svc.get('failureEvents') or []
        if events:
            latest = events[-1]
        hold = {
            'state': HOLD_UNRECOVERABLE,
            'reason': 'restart_budget_exhausted',
            'cause': 'restart_budget_exhausted',
            'fatal': False,
            'latchedAt': now,
            'timeUtc': utc_iso(now),
            'bootId': boot,
            'summary': 'bounded restart retry budget exhausted',
            'remediation': _REMEDIATION['restart_budget_exhausted'],
            'latestFailureFingerprint': latest.get('fingerprint') if latest else None,
            'latestFailureCause': latest.get('cause') if latest else None,
        }
        svc['hold'] = hold
        svc['status'] = HOLD_UNRECOVERABLE
        svc['updatedAt'] = now
        svc['updatedAtUtc'] = utc_iso(now)
        return hold

    def _backoff_required_seconds(self, budget):
        if self.backoff_base_seconds <= 0:
            return 0.0
        attempts = max(
            int(budget.get('failureCount') or 0),
            int(budget.get('restartCount') or 0),
        )
        exponent = max(0, attempts - 1)
        delay = float(self.backoff_base_seconds)
        for _ in range(exponent):
            delay *= self.backoff_multiplier
            if delay >= self.backoff_max_seconds:
                return float(self.backoff_max_seconds)
        return min(delay, float(self.backoff_max_seconds))

    def _latest_restart_activity_at(self, svc):
        values = []
        for key in ('lastFailureAt', 'lastRestartAuthorizedAt'):
            try:
                value = svc.get(key)
                if value is not None:
                    values.append(float(value))
            except (TypeError, ValueError):
                pass
        return max(values) if values else None

    def _backoff_wait(self, svc, budget, now):
        required = self._backoff_required_seconds(budget)
        if required <= 0:
            return None
        last_activity = self._latest_restart_activity_at(svc)
        if last_activity is None:
            return None
        elapsed = float(now) - last_activity
        if elapsed + 1e-9 >= required:
            return None
        retry_after = round(required - elapsed, 6)
        return {
            'baseSeconds': self.backoff_base_seconds,
            'multiplier': self.backoff_multiplier,
            'maxSeconds': self.backoff_max_seconds,
            'requiredSeconds': round(required, 6),
            'elapsedSeconds': round(elapsed, 6),
            'retryAfterSeconds': retry_after,
            'lastActivityAt': last_activity,
            'lastActivityAtUtc': utc_iso(last_activity),
        }

    def _decision(self, service, allowed, status, reason, now, boot, used_before,
                  restart_recorded, hold=None, retry_after_seconds=None, backoff=None,
                  manual_stop=None):
        remaining = max(0, self.max_retries - (used_before + (1 if restart_recorded else 0)))
        result = {
            'service': service,
            'allowed': bool(allowed),
            'status': status,
            'reason': reason,
            'at': now,
            'timeUtc': utc_iso(now),
            'bootId': boot,
            'restartRecorded': bool(restart_recorded),
            'retry': {
                'max': self.max_retries,
                'windowSeconds': self.window_seconds,
                'usedBefore': used_before,
                'used': used_before + (1 if restart_recorded else 0),
                'remaining': remaining,
            },
            'hold': copy.deepcopy(hold) if hold else None,
        }
        if retry_after_seconds is not None:
            result['retryAfterSeconds'] = retry_after_seconds
        if backoff is not None:
            result['backoff'] = copy.deepcopy(backoff)
        if manual_stop is not None:
            result['manualStop'] = copy.deepcopy(manual_stop)
        return result

    def _authorize_in_service(self, svc, service, now, boot, reason=None):
        budget = self._budget(svc, now, boot)
        used_before = int(budget['restartCount'])
        hold = svc.get('hold')

        manual_stop = svc.get('manualStop')
        if manual_stop:
            return self._decision(
                service, False, HOLD_MANUAL_STOP, 'manual_stop',
                now, boot, used_before, False, hold=manual_stop, manual_stop=manual_stop)
        if hold and hold.get('fatal'):
            return self._decision(
                service, False, HOLD_FATAL, hold.get('reason') or 'fatal_hold',
                now, boot, used_before, False, hold=hold)
        if hold and hold.get('state') == HOLD_UNRECOVERABLE:
            return self._decision(
                service, False, HOLD_UNRECOVERABLE, hold.get('reason') or 'restart_budget_exhausted',
                now, boot, used_before, False, hold=hold)

        backoff = self._backoff_wait(svc, budget, now)
        if backoff:
            return self._decision(
                service, False, BACKOFF_WAIT, 'backoff_wait',
                now, boot, used_before, False, retry_after_seconds=backoff['retryAfterSeconds'],
                backoff=backoff)

        if used_before >= self.max_retries:
            hold = self._latch_unrecoverable(svc, now, boot)
            return self._decision(
                service, False, HOLD_UNRECOVERABLE, 'restart_budget_exhausted',
                now, boot, used_before, False, hold=hold)

        event = {
            'service': service,
            'at': now,
            'timeUtc': utc_iso(now),
            'bootId': boot,
            'reason': reason or 'restart_authorized',
        }
        self._append_capped(svc.setdefault('restartEvents', []), event)
        svc['lastRestartAuthorizedAt'] = now
        svc['lastRestartAuthorizedAtUtc'] = utc_iso(now)
        if svc.get('status') not in (HOLD_FATAL, HOLD_UNRECOVERABLE):
            svc['status'] = RESTARTABLE
        svc['updatedAt'] = now
        svc['updatedAtUtc'] = utc_iso(now)
        return self._decision(
            service, True, ALLOW_RESTART, 'restart_budget_available',
            now, boot, used_before, True, hold=None)

    def record_failure(self, service, exit_code=None, stderr=None, stdout=None, reason=None,
                       http_status=None, now=None, boot_id=None):
        service = self._validate_service(service)
        at = coerce_time(now)
        boot = self._boot(boot_id)
        with self._locked_state() as state:
            svc = self._prepare_service(state, service, at, boot, create=True)
            return self._record_failure_in_service(
                svc, service, exit_code=exit_code, stderr=stderr, stdout=stdout,
                reason=reason, http_status=http_status, now=at, boot=boot)

    def authorize_restart(self, service, reason=None, now=None, boot_id=None):
        service = self._validate_service(service)
        at = coerce_time(now)
        boot = self._boot(boot_id)
        with self._locked_state() as state:
            svc = self._prepare_service(state, service, at, boot, create=True)
            return self._authorize_in_service(svc, service, at, boot, reason=reason)

    def handle_failure(self, service, exit_code=None, stderr=None, stdout=None, reason=None,
                       http_status=None, now=None, boot_id=None):
        service = self._validate_service(service)
        at = coerce_time(now)
        boot = self._boot(boot_id)
        with self._locked_state() as state:
            svc = self._prepare_service(state, service, at, boot, create=True)
            failure = self._record_failure_in_service(
                svc, service, exit_code=exit_code, stderr=stderr, stdout=stdout,
                reason=reason, http_status=http_status, now=at, boot=boot)
            restart = self._authorize_in_service(svc, service, at, boot, reason='failure_restart')
            return {'failure': failure, 'restart': restart}

    def mark_manual_stop(self, service, reason='manual-stop', now=None, boot_id=None):
        service = self._validate_service(service)
        at = coerce_time(now)
        boot = self._boot(boot_id)
        with self._locked_state() as state:
            svc = self._prepare_service(state, service, at, boot, create=True)
            event = {
                'service': service,
                'state': HOLD_MANUAL_STOP,
                'reason': redact_text(reason or 'manual-stop', limit=240),
                'cause': 'manual_stop',
                'fatal': False,
                'latchedAt': at,
                'at': at,
                'timeUtc': utc_iso(at),
                'bootId': boot,
                'summary': 'service manually stopped by operator',
                'remediation': _REMEDIATION['manual_stop'],
            }
            svc['manualStop'] = copy.deepcopy(event)
            self._append_capped(svc.setdefault('manualStopEvents', []), event)
            svc['status'] = HOLD_MANUAL_STOP
            svc['updatedAt'] = at
            svc['updatedAtUtc'] = utc_iso(at)
            return {
                'service': service,
                'manualStop': True,
                'status': HOLD_MANUAL_STOP,
                'reason': event['reason'],
                'hold': copy.deepcopy(event),
                'at': at,
                'timeUtc': utc_iso(at),
                'bootId': boot,
            }

    def clear_manual_stop(self, service, reason='manual-stop-clear', now=None, boot_id=None):
        service = self._validate_service(service)
        at = coerce_time(now)
        boot = self._boot(boot_id)
        with self._locked_state() as state:
            svc = self._prepare_service(state, service, at, boot, create=True)
            manual_stop = svc.get('manualStop')
            cleared = bool(manual_stop)
            clear_event = {
                'service': service,
                'at': at,
                'timeUtc': utc_iso(at),
                'bootId': boot,
                'reason': redact_text(reason or 'manual-stop-clear', limit=240),
            }
            if cleared:
                self._append_capped(svc.setdefault('manualStopClears', []), clear_event)
                svc['manualStop'] = None

            hold = svc.get('hold')
            if cleared or svc.get('status') == HOLD_MANUAL_STOP:
                if hold and hold.get('fatal'):
                    svc['status'] = HOLD_FATAL
                elif hold and hold.get('state') == HOLD_UNRECOVERABLE:
                    svc['status'] = HOLD_UNRECOVERABLE
                elif self._budget(svc, at, boot)['failureCount']:
                    svc['status'] = RESTARTABLE
                else:
                    svc['status'] = UNKNOWN
            svc['updatedAt'] = at
            svc['updatedAtUtc'] = utc_iso(at)
            return {
                'service': service,
                'cleared': cleared,
                'status': svc.get('status'),
                'reason': clear_event['reason'],
                'at': at,
                'timeUtc': utc_iso(at),
                'bootId': boot,
            }

    def record_healthy(self, service, uptime_seconds=None, now=None, boot_id=None):
        service = self._validate_service(service)
        at = coerce_time(now)
        boot = self._boot(boot_id)
        with self._locked_state() as state:
            svc = self._prepare_service(state, service, at, boot, create=True)
            hold = svc.get('hold')
            if svc.get('manualStop'):
                svc['lastHealthyAt'] = at
                svc['lastHealthyAtUtc'] = utc_iso(at)
                svc['status'] = HOLD_MANUAL_STOP
                svc['updatedAt'] = at
                svc['updatedAtUtc'] = utc_iso(at)
                return {
                    'service': service,
                    'healthy': True,
                    'cleared': False,
                    'status': HOLD_MANUAL_STOP,
                    'reason': 'manual_stop_preserved',
                    'at': at,
                    'timeUtc': utc_iso(at),
                    'bootId': boot,
                }
            if hold and hold.get('fatal'):
                svc['lastHealthyAt'] = at
                svc['lastHealthyAtUtc'] = utc_iso(at)
                return {
                    'service': service,
                    'healthy': True,
                    'cleared': False,
                    'status': HOLD_FATAL,
                    'reason': 'fatal_hold_preserved',
                    'at': at,
                    'timeUtc': utc_iso(at),
                    'bootId': boot,
                }

            uptime = None
            if uptime_seconds is not None:
                try:
                    uptime = max(0.0, float(uptime_seconds))
                except (TypeError, ValueError):
                    raise ValueError('uptime_seconds must be numeric')
                healthy_since = at - uptime
                existing = svc.get('healthySince')
                if existing is not None:
                    healthy_since = min(float(existing), healthy_since)
                svc['healthySince'] = healthy_since
            elif svc.get('healthySince') is None:
                svc['healthySince'] = at

            healthy_since = float(svc.get('healthySince') or at)
            sustained_seconds = max(0.0, at - healthy_since)
            svc['lastHealthyAt'] = at
            svc['lastHealthyAtUtc'] = utc_iso(at)

            if sustained_seconds >= self.healthy_reset_seconds:
                self._reset_counters(svc, at, boot, 'sustained_healthy_window')
                svc['hold'] = None
                svc['status'] = HEALTHY
                svc['healthySince'] = healthy_since
                svc['updatedAt'] = at
                svc['updatedAtUtc'] = utc_iso(at)
                return {
                    'service': service,
                    'healthy': True,
                    'cleared': True,
                    'resetReason': 'sustained_healthy_window',
                    'status': HEALTHY,
                    'healthySince': healthy_since,
                    'healthySinceUtc': utc_iso(healthy_since),
                    'sustainedSeconds': sustained_seconds,
                    'at': at,
                    'timeUtc': utc_iso(at),
                    'bootId': boot,
                }

            if svc.get('status') not in (HOLD_UNRECOVERABLE, HOLD_FATAL):
                svc['status'] = HEALTHY if not self._budget(svc, at, boot)['failureCount'] else RESTARTABLE
            svc['updatedAt'] = at
            svc['updatedAtUtc'] = utc_iso(at)
            return {
                'service': service,
                'healthy': True,
                'cleared': False,
                'status': svc.get('status'),
                'healthySince': healthy_since,
                'healthySinceUtc': utc_iso(healthy_since),
                'sustainedSeconds': sustained_seconds,
                'requiredSeconds': self.healthy_reset_seconds,
                'at': at,
                'timeUtc': utc_iso(at),
                'bootId': boot,
            }

    def clear(self, service, reason='manual-clear', now=None, boot_id=None):
        service = self._validate_service(service)
        at = coerce_time(now)
        boot = self._boot(boot_id)
        with self._locked_state() as state:
            svc = self._prepare_service(state, service, at, boot, create=True)
            clear_event = {
                'service': service,
                'at': at,
                'timeUtc': utc_iso(at),
                'bootId': boot,
                'reason': redact_text(reason or 'manual-clear', limit=240),
            }
            self._append_capped(svc.setdefault('manualClears', []), clear_event)
            svc['hold'] = None
            self._reset_counters(svc, at, boot, 'manual_clear')
            svc['status'] = HOLD_MANUAL_STOP if svc.get('manualStop') else UNKNOWN
            svc['healthySince'] = None
            svc['updatedAt'] = at
            svc['updatedAtUtc'] = utc_iso(at)
            return {
                'service': service,
                'cleared': True,
                'status': svc['status'],
                'reason': clear_event['reason'],
                'at': at,
                'timeUtc': utc_iso(at),
                'bootId': boot,
            }

    def _public_service(self, svc, now, boot):
        row = copy.deepcopy(svc)
        manual_stop = row.get('manualStop')
        if manual_stop:
            row['underlyingHold'] = row.get('hold')
            row['hold'] = copy.deepcopy(manual_stop)
        row['budget'] = self._budget(svc, now, boot)
        return row

    def status(self, service=None, now=None, boot_id=None):
        at = coerce_time(now)
        boot = self._boot(boot_id)
        with self._locked_state() as state:
            if service is not None:
                name = self._validate_service(service)
                svc = self._prepare_service(state, name, at, boot, create=False)
                if svc is None:
                    return {
                        'service': name,
                        'status': ABSENT,
                        'bootId': boot,
                        'budget': {
                            'failureCount': 0,
                            'restartCount': 0,
                            'maxRetries': self.max_retries,
                            'windowSeconds': self.window_seconds,
                        },
                    }
                self._apply_boot(svc, at, boot)
                return self._public_service(svc, at, boot)

            services = state.setdefault('services', {})
            result = copy.deepcopy(state)
            rows = {}
            for name, svc in services.items():
                if isinstance(svc, dict):
                    self._apply_boot(svc, at, boot)
                    rows[name] = self._public_service(svc, at, boot)
            result['services'] = rows
            return result

    def diagnose(self, service, now=None, boot_id=None):
        row = self.status(service, now=now, boot_id=boot_id)
        if row.get('status') == ABSENT:
            return {
                'service': row.get('service'),
                'status': ABSENT,
                'cause': 'no_recorded_failure',
                'summary': 'service has no restart-guard state',
                'remediation': 'record a failure before diagnosis',
                'eventCount': 0,
            }
        events = row.get('failureEvents') or []
        latest = events[-1] if events else None
        hold = row.get('hold') or {}
        if latest:
            return {
                'service': row.get('service'),
                'status': row.get('status'),
                'cause': latest.get('cause'),
                'fatal': bool(latest.get('fatal')),
                'summary': latest.get('summary'),
                'remediation': latest.get('remediation'),
                'evidence': latest.get('evidence'),
                'fingerprint': latest.get('fingerprint'),
                'eventCount': len(events),
                'hold': hold,
                'budget': row.get('budget'),
            }
        return {
            'service': row.get('service'),
            'status': row.get('status'),
            'cause': hold.get('cause') or 'no_recorded_failure',
            'fatal': bool(hold.get('fatal')),
            'summary': hold.get('summary') or 'no failure has been recorded',
            'remediation': hold.get('remediation') or 'no action required',
            'evidence': '',
            'fingerprint': hold.get('fingerprint') or hold.get('latestFailureFingerprint'),
            'eventCount': 0,
            'hold': hold,
            'budget': row.get('budget'),
        }


def _print_result(result, as_json=True):
    if as_json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


def build_parser():
    parser = argparse.ArgumentParser(description='Boot-aware bounded service restart guard')
    parser.add_argument('--state', default=str(DEFAULT_STATE_PATH), help='restart guard state JSON path')
    parser.add_argument('--boot-id', default=None, help='boot identity override for tests/integration')
    parser.add_argument('--max-retries', type=int, default=DEFAULT_MAX_RETRIES)
    parser.add_argument('--window-seconds', type=int, default=DEFAULT_WINDOW_SECONDS)
    parser.add_argument('--healthy-reset-seconds', type=int, default=DEFAULT_HEALTHY_RESET_SECONDS)
    parser.add_argument('--backoff-base', '--backoff-base-seconds', dest='backoff_base_seconds',
                        type=float, default=DEFAULT_BACKOFF_BASE_SECONDS)
    parser.add_argument('--backoff-multiplier', type=float, default=DEFAULT_BACKOFF_MULTIPLIER)
    parser.add_argument('--backoff-max-seconds', '--backoff-max', dest='backoff_max_seconds',
                        type=float, default=DEFAULT_BACKOFF_MAX_SECONDS)
    sub = parser.add_subparsers(dest='command', required=True)

    def add_service(name):
        cmd = sub.add_parser(name)
        cmd.add_argument('--service', required=True)
        cmd.add_argument('--json', action='store_true')
        return cmd

    authorize = add_service('authorize')
    authorize.add_argument('--reason', default='restart_authorized')

    failure = add_service('failure')
    failure.add_argument('--exit-code', type=int, default=None)
    failure.add_argument('--stderr', default='')
    failure.add_argument('--stdout', default='')
    failure.add_argument('--reason', default='')
    failure.add_argument('--http-status', type=int, default=None)

    handle = add_service('handle-failure')
    handle.add_argument('--exit-code', type=int, default=None)
    handle.add_argument('--stderr', default='')
    handle.add_argument('--stdout', default='')
    handle.add_argument('--reason', default='')
    handle.add_argument('--http-status', type=int, default=None)

    healthy = add_service('healthy')
    healthy.add_argument('--uptime-seconds', type=float, default=None)

    status = sub.add_parser('status')
    status.add_argument('--service', default=None)
    status.add_argument('--json', action='store_true')

    diagnose = add_service('diagnose')

    clear = add_service('clear')
    clear.add_argument('--reason', default='manual-clear')

    manual_stop = add_service('manual-stop')
    manual_stop.add_argument('--reason', default='manual-stop')

    clear_manual_stop = add_service('clear-manual-stop')
    clear_manual_stop.add_argument('--reason', default='manual-stop-clear')
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    guard = RestartGuard(
        state_path=args.state,
        max_retries=args.max_retries,
        window_seconds=args.window_seconds,
        healthy_reset_seconds=args.healthy_reset_seconds,
        boot_id=args.boot_id,
        backoff_base_seconds=args.backoff_base_seconds,
        backoff_multiplier=args.backoff_multiplier,
        backoff_max_seconds=args.backoff_max_seconds,
    )
    try:
        if args.command == 'authorize':
            result = guard.authorize_restart(args.service, reason=args.reason)
            decision = result
        elif args.command == 'failure':
            result = guard.record_failure(
                args.service, exit_code=args.exit_code, stderr=args.stderr,
                stdout=args.stdout, reason=args.reason, http_status=args.http_status)
            decision = None
        elif args.command == 'handle-failure':
            result = guard.handle_failure(
                args.service, exit_code=args.exit_code, stderr=args.stderr,
                stdout=args.stdout, reason=args.reason, http_status=args.http_status)
            decision = result['restart']
        elif args.command == 'healthy':
            result = guard.record_healthy(args.service, uptime_seconds=args.uptime_seconds)
            decision = None
        elif args.command == 'status':
            result = guard.status(args.service)
            decision = None
        elif args.command == 'diagnose':
            result = guard.diagnose(args.service)
            decision = None
        elif args.command == 'clear':
            result = guard.clear(args.service, reason=args.reason)
            decision = None
        elif args.command == 'manual-stop':
            result = guard.mark_manual_stop(args.service, reason=args.reason)
            decision = None
        elif args.command == 'clear-manual-stop':
            result = guard.clear_manual_stop(args.service, reason=args.reason)
            decision = None
        else:
            parser.error('unknown command')
            return 2
    except Exception as exc:
        print(json.dumps({'error': type(exc).__name__, 'message': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    _print_result(result, as_json=getattr(args, 'json', False))
    if decision is not None and not decision.get('allowed'):
        if decision.get('status') == HOLD_FATAL:
            return 3
        if decision.get('status') == HOLD_UNRECOVERABLE:
            return 4
        if decision.get('status') == HOLD_MANUAL_STOP:
            return 5
        if decision.get('status') == BACKOFF_WAIT:
            return 6
    return 0


if __name__ == '__main__':
    sys.exit(main())
