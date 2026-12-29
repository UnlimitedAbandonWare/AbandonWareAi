"""Sample a Windows process CPU time and working-set RSS into an atomic JSON report."""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

SCHEMA = "awx.pid-resource-sample.v1"
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102
WAIT_FAILED = 0xFFFFFFFF
FILETIME_TICKS_PER_MILLISECOND = 10_000


class SamplerError(RuntimeError):
    """Raised when the target process cannot be sampled."""


class FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", wintypes.DWORD),
        ("dwHighDateTime", wintypes.DWORD),
    ]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


@dataclass(frozen=True)
class ProcessSample:
    at: float
    cpu_100ns: int
    rss_bytes: int


def _filetime_value(value: FILETIME) -> int:
    return (value.dwHighDateTime << 32) | value.dwLowDateTime


class WindowsProcessHandle:
    def __init__(self, pid: int):
        if os.name != "nt":
            raise SamplerError("pid_resource_sampler requires Windows Win32 process APIs")
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.psapi = ctypes.WinDLL("psapi", use_last_error=True)
        self._configure_api()
        access = PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ | SYNCHRONIZE
        handle = self.kernel32.OpenProcess(access, False, pid)
        if not handle:
            error = ctypes.get_last_error()
            raise SamplerError(f"OpenProcess failed for pid {pid} with Win32 error {error}")
        self.handle = handle

    def _configure_api(self):
        self.kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.kernel32.OpenProcess.restype = wintypes.HANDLE
        self.kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel32.CloseHandle.restype = wintypes.BOOL
        self.kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.kernel32.WaitForSingleObject.restype = wintypes.DWORD
        filetime_pointer = ctypes.POINTER(FILETIME)
        self.kernel32.GetProcessTimes.argtypes = [
            wintypes.HANDLE, filetime_pointer, filetime_pointer, filetime_pointer, filetime_pointer,
        ]
        self.kernel32.GetProcessTimes.restype = wintypes.BOOL
        self.psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD,
        ]
        self.psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

    def close(self):
        if getattr(self, "handle", None):
            self.kernel32.CloseHandle(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def alive(self, timeout_ms: int = 0) -> bool:
        result = self.kernel32.WaitForSingleObject(self.handle, timeout_ms)
        if result == WAIT_TIMEOUT:
            return True
        if result == WAIT_OBJECT_0:
            return False
        if result == WAIT_FAILED:
            error = ctypes.get_last_error()
            raise SamplerError(f"WaitForSingleObject failed with Win32 error {error}")
        return False

    def read(self) -> ProcessSample:
        at = time.monotonic()
        creation_time = FILETIME()
        exit_time = FILETIME()
        kernel_time = FILETIME()
        user_time = FILETIME()
        if not self.kernel32.GetProcessTimes(
            self.handle,
            ctypes.byref(creation_time),
            ctypes.byref(exit_time),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        ):
            error = ctypes.get_last_error()
            raise SamplerError(f"GetProcessTimes failed with Win32 error {error}")
        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        if not self.psapi.GetProcessMemoryInfo(self.handle, ctypes.byref(counters), counters.cb):
            error = ctypes.get_last_error()
            raise SamplerError(f"GetProcessMemoryInfo failed with Win32 error {error}")
        cpu_100ns = _filetime_value(kernel_time) + _filetime_value(user_time)
        return ProcessSample(at=at, cpu_100ns=cpu_100ns, rss_bytes=int(counters.WorkingSetSize))


def nearest_rank_percentile(values, percentile: float):
    ordered = sorted(values)
    index = math.ceil((percentile / 100.0) * len(ordered)) - 1
    return ordered[max(0, min(index, len(ordered) - 1))]


def summarize(pid: int, interval_ms: int, samples, duration_ms: int) -> dict:
    if not samples:
        raise ValueError("at least one process sample is required")
    rss_values = [sample.rss_bytes for sample in samples]
    first = samples[0]
    last = samples[-1]
    cpu_total_ms = max(0.0, (last.cpu_100ns - first.cpu_100ns) / FILETIME_TICKS_PER_MILLISECOND)
    cpu_window_ms = max(0.0, (last.at - first.at) * 1000.0)
    cpu_avg_pct = (cpu_total_ms / cpu_window_ms * 100.0) if cpu_window_ms > 0 else 0.0
    cpu_peak_pct = 0.0
    for previous, current in zip(samples, samples[1:]):
        wall_ms = (current.at - previous.at) * 1000.0
        if wall_ms <= 0:
            continue
        cpu_delta_ms = max(0.0, (current.cpu_100ns - previous.cpu_100ns) / FILETIME_TICKS_PER_MILLISECOND)
        cpu_peak_pct = max(cpu_peak_pct, cpu_delta_ms / wall_ms * 100.0)
    return {
        "schema": SCHEMA,
        "pid": pid,
        "sampleCount": len(samples),
        "durationMs": int(duration_ms),
        "intervalMs": int(interval_ms),
        "cpuTotalMs": round(cpu_total_ms, 3),
        "cpuAvgPct": round(cpu_avg_pct, 3),
        "cpuPeakPct": round(cpu_peak_pct, 3),
        "rssMinBytes": int(min(rss_values)),
        "rssAvgBytes": round(float(statistics.mean(rss_values)), 3),
        "rssP95Bytes": int(nearest_rank_percentile(rss_values, 95)),
        "rssPeakBytes": int(max(rss_values)),
    }


def collect_samples(pid: int, interval_ms: int, max_seconds: float, stop_file=None):
    interval_seconds = interval_ms / 1000.0
    started = time.monotonic()
    deadline = started + max_seconds
    stop_path = Path(stop_file) if stop_file else None
    samples = []
    with WindowsProcessHandle(pid) as process:
        samples.append(process.read())
        next_sample = started + interval_seconds
        while True:
            now = time.monotonic()
            remaining = deadline - now
            if remaining <= 0:
                break
            if stop_path is not None and stop_path.exists():
                break
            # A signalled process handle wakes immediately on exit. Only an
            # optional stop file needs polling between scheduled samples.
            delay = min(next_sample - now, remaining)
            if stop_path is not None:
                delay = min(delay, 0.05)
            if not process.alive(max(0, min(0xFFFFFFFE, math.ceil(delay * 1000)))):
                break
            if delay > 0:
                continue
            samples.append(process.read())
            next_sample += interval_seconds
            while next_sample <= time.monotonic():
                next_sample += interval_seconds
    duration_ms = int(round((time.monotonic() - started) * 1000.0))
    return samples, duration_ms


def write_json_atomic(path: Path, payload: dict):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent),
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
            json.dump(payload, output, indent=2, allow_nan=False)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        finally:
            raise


COMPARE = 'awx.next-login-sample.v1'


def logon_marker():
    """Only compare local session IDs. A new logon need not be a new kernel boot."""
    import hashlib
    import win32api
    import win32security as security
    handle = security.OpenProcessToken(win32api.GetCurrentProcess(), security.TOKEN_QUERY)
    try:
        luid = security.GetTokenInformation(handle, security.TokenStatistics)['AuthenticationId']
        return hashlib.sha256(str(luid).encode('ascii')).hexdigest()[:24]
    finally:
        handle.Close()


def desktop_sample():
    """A fixed window on stable PID/creation-time pairs. No command lines or titles."""
    import psutil
    import win32ts
    from datetime import datetime, timezone
    names = {'codex.exe', 'powershell.exe', 'pwsh.exe', 'devin.exe', 'cmd.exe'}

    def snapshot():
        rows, missed = {}, 0
        # One OS snapshot avoids opening hundreds of unrelated process handles.
        for _, pid, executable, _ in win32ts.WTSEnumerateProcesses(win32ts.WTS_CURRENT_SERVER_HANDLE):
            name = (executable or '').lower()
            if name not in names:
                continue
            try:
                proc = psutil.Process(pid)
                if proc.name().lower() != name:
                    continue
                with proc.oneshot():
                    mem, io, cpu = proc.memory_info(), proc.io_counters(), proc.cpu_times()
                    rows[proc.pid, proc.create_time()] = (name, mem.rss, mem.private, proc.num_handles(),
                                                         proc.num_threads(), cpu.user + cpu.system,
                                                         io.read_bytes + io.write_bytes)
            except psutil.Error:
                missed += 1
        return rows, missed

    stamp = datetime.now(timezone.utc).isoformat()
    start = time.monotonic()
    a, missed_a = snapshot()
    time.sleep(5)
    b, missed_b = snapshot()
    elapsed = time.monotonic() - start
    groups = {}
    for name in sorted(names):
        ids = [k for k in a.keys() & b.keys() if a[k][0] == b[k][0] == name]
        if not ids:
            continue
        groups[name] = dict(count=len(ids), rssBytes=sum(b[k][1] for k in ids),
                            privateBytes=sum(b[k][2] for k in ids), handles=sum(b[k][3] for k in ids),
                            threads=sum(b[k][4] for k in ids), oldestSec=int(time.time()-min(k[1] for k in ids)),
                            cpuMs=round(1000*sum(b[k][5]-a[k][5] for k in ids)),
                            ioBytes=sum(b[k][6]-a[k][6] for k in ids))
        groups[name]['cpuMsPerSec'] = round(groups[name]['cpuMs'] / elapsed, 2)
        groups[name]['ioBytesPerSec'] = round(groups[name]['ioBytes'] / elapsed)
    report = dict(startedAtUtc=stamp, durationMs=round(elapsed*1000), groups=groups,
                  missedReads=missed_a+missed_b, started=len(b.keys()-a.keys()), exited=len(a.keys()-b.keys()))
    try:
        sockets = psutil.net_connections(kind='tcp')
        report['listenerOwners'] = {
            str(port): sorted({c.pid for c in sockets if c.status == 'LISTEN' and c.laddr.port == port and c.pid})
            for port in (443, 18180, 18190, 18790, 18310, 18290, 11435, 18789, 18791)}
    except (psutil.Error, OSError) as exc:
        report['listenerError'] = type(exc).__name__
    try:
        import win32com.client
        service = win32com.client.Dispatch('Schedule.Service')
        service.Connect()
        folder = service.GetFolder('\\')
        report['tasks'] = {}
        for name in ('AWX-PostBootRecovery', 'AWX-HermesEnsure', 'AWX-HubsEnsure',
                     'AWX-RuleBreakerEnsure', 'AWX-Chat-Source-Refresh',
                     'Hermes_Gateway', 'MemHub', 'MemHubWaveRunner', 'MemHubWatchdog'):
            task = folder.GetTask(name)
            report['tasks'][name] = dict(lastRun=task.LastRunTime.isoformat(), result=task.LastTaskResult,
                                         state=task.State, enabled=bool(task.Enabled))
    except Exception as exc:
        report['taskError'] = type(exc).__name__
    # Pair the managed release record with its listener. This is not a fresh
    # archive hash or a substitute for a public browser check.
    runtime = Path(__file__).resolve().parents[1]/'run/g2-runtime'
    report['selected'] = {}
    for role, port in (('main', 18180), ('dev', 18190)):
        path = runtime/(role+'.json')
        try:
            if path.resolve() != path or path.stat().st_size > 1048576:
                continue
            row = json.loads(path.read_bytes().decode('utf-8-sig'))
            digest = row.get('jarSha256')
            if (type(row.get('pid')) is int and row['pid'] > 0 and isinstance(digest, str)
                    and len(digest) == 64 and all(c in '0123456789abcdef' for c in digest)):
                owners = report.get('listenerOwners', {}).get(str(port))
                report['selected'][role] = dict(pid=row['pid'], jarSha256=digest,
                                                soleListener=owners == [row['pid']] if owners is not None else None)
        except (OSError, ValueError, AttributeError):
            continue
    return report


def read_measurement(path):
    if path.resolve() != path or path.stat().st_size > 65536:
        raise ValueError('invalid-measurement-path')
    doc = json.loads(path.read_bytes())
    if doc['schema'] != COMPARE or type(doc['bootId']) is not int or not doc['logon']:
        raise ValueError('invalid-measurement-schema')
    return doc


def visible_consoles():
    """Visible console hosts on this desktop only. Never inspect titles or content."""
    import win32gui
    import win32process
    import win32ts
    if win32ts.ProcessIdToSessionId(os.getpid()) == 0 or not ctypes.windll.user32.GetShellWindow():
        raise OSError('desktop-unavailable')
    windows = set()

    def visit(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and not win32gui.IsIconic(hwnd):
            if win32gui.GetClassName(hwnd) in ('ConsoleWindowClass', 'CASCADIA_HOSTING_WINDOW_CLASS'):
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                cloaked = wintypes.DWORD()
                if ctypes.windll.dwmapi.DwmGetWindowAttribute(
                        wintypes.HWND(hwnd), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)):
                    raise OSError('cloak-check-unavailable')
                if right > left and bottom > top and not cloaked.value:
                    windows.add((hwnd, win32process.GetWindowThreadProcessId(hwnd)[1]))
        return True

    win32gui.EnumWindows(visit, None)
    return windows


def console_window_sample(stop, snapshot=visible_consoles):
    from datetime import datetime, timezone
    start = time.monotonic()
    report = dict(startedAtUtc=datetime.now(timezone.utc).isoformat(), frames=0, missed=0)
    seen = set()
    while time.monotonic() - start < 90:
        try:
            visible = snapshot()
        except Exception as exc:
            report.update(missed=report['missed']+1, error=type(exc).__name__)
            if report['missed'] >= 10:
                break
        else:
            if not report['frames']:
                report['initial'] = len(visible)
                report['initialOwners'] = sorted({pid for _, pid in visible})
            seen.update(visible)
            report.update(frames=report['frames']+1, peak=max(report.get('peak', 0), len(visible)),
                          new=len(seen)-report['initial'])
        if stop.wait(0.1):
            break
    if report['frames']:
        report['owners'] = sorted({pid for _, pid in seen})
    report['durationMs'] = round((time.monotonic()-start)*1000)
    return report


def start_console_sample():
    import threading
    stop, result = threading.Event(), {}

    def collect():
        result.update(console_window_sample(stop))

    thread = threading.Thread(target=collect, daemon=True)
    thread.start()

    def finish():
        stop.set()
        thread.join(timeout=0.2)
        return result if not thread.is_alive() and result else {'error': 'unavailable'}

    return finish


def login_console_probe(root, boot, marker=logon_marker):
    if (root.resolve() != root.absolute() or (root/'comparison-after.json').exists()
            or not (root/'comparison-before.json').is_file()):
        return
    before = read_measurement(root/'comparison-before.json')
    if before.get('observeConsoles') is not True:
        return
    login = marker()
    if boot == before['bootId'] and login == before['logon']:
        return
    if (root/'comparison-first.json').exists():
        first = read_measurement(root/'comparison-first.json')
        if boot != first['bootId'] or login != first['logon']:
            return
    return start_console_sample()


def record_next_login(root, receipt, marker=logon_marker, sample=desktop_sample):
    """Two observations on existing ticks only. Never start a service or a sampler daemon."""
    boot = receipt.get('bootId')
    if (type(boot) is not int or boot <= 0 or receipt.get('dryRun') is not False
            or receipt.get('watchdogTick') is not True or receipt.get('selectedServices') != []):
        return
    first, after = root/'comparison-first.json', root/'comparison-after.json'
    if after.exists() or root.resolve() != root.absolute():
        return

    before = read_measurement(root/'comparison-before.json')
    login = marker()
    if boot == before['bootId'] and login == before['logon']:
        return
    dest = first
    if first.exists():
        previous = read_measurement(first)
        if boot != previous['bootId'] or login != previous['logon']:
            return
        dest = after
    # Reserve each sample at most once, even under concurrent logon/watchdog calls.
    try:
        (root/(dest.name+'.started')).touch(exist_ok=False)
    except FileExistsError:
        return
    out = dict(schema=COMPARE, bootId=boot, logon=login, bootChanged=boot != before['bootId'],
               logonChanged=login != before['logon'], recovery=receipt.get('status'),
               recoveryStartedUtc=receipt.get('startedAtUtc'), recoveryFinishedUtc=receipt.get('finishedAtUtc'),
               services={name: {k: row.get(k) for k in ('status', 'action')}
                         for stage in ('services', 'bridges') for name, row in receipt.get(stage, {}).items()})
    if 'visibleConsoles' in receipt:
        out['visibleConsoles'] = receipt['visibleConsoles']
    try:
        out.update(sample())
        out['sameSelectedJar'] = {
            role: before['selected'][role]['jarSha256'] == row['jarSha256']
            for role, row in out.get('selected', {}).items() if role in before.get('selected', {})}
        out['delta'] = {name: {k: value-old[k] for k, value in row.items() if k in old}
                        for name, row in out['groups'].items() if (old := before['groups'].get(name))}
    except Exception as exc:
        out['measurementError'] = type(exc).__name__
    write_json_atomic(dest, out)


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, required=True, help="Windows process ID to sample")
    parser.add_argument("--interval-ms", type=int, default=250, help="sampling interval in milliseconds")
    parser.add_argument("--max-seconds", type=float, default=900, help="maximum sampling duration")
    parser.add_argument("--stop-file", type=Path, help="optional file whose appearance stops sampling")
    parser.add_argument("--out", type=Path, required=True, help="JSON output path")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.pid <= 0:
        parser.error("--pid must be a positive integer")
    if args.interval_ms <= 0:
        parser.error("--interval-ms must be a positive integer")
    if not math.isfinite(args.max_seconds) or args.max_seconds <= 0:
        parser.error("--max-seconds must be finite and positive")
    try:
        samples, duration_ms = collect_samples(
            args.pid, args.interval_ms, args.max_seconds, args.stop_file,
        )
        payload = summarize(args.pid, args.interval_ms, samples, duration_ms)
        write_json_atomic(args.out, payload)
    except (OSError, SamplerError, ValueError) as error:
        print(f"pid_resource_sampler: error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
