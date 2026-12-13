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

    def alive(self) -> bool:
        result = self.kernel32.WaitForSingleObject(self.handle, 0)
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
            if not process.alive():
                break
            if now < next_sample:
                time.sleep(max(0.0, min(0.01, next_sample - now, remaining)))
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
