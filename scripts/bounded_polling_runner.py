#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bounded_polling_runner.py: Prevents runaway polling loops (e.g. 3,151s stalls).
Enforces:
  1. Strict maximum timeout (default 60s).
  2. Optional --probe-only mode: checks once and immediately returns.
  3. Fail-soft fallback on timeout.
"""

import sys
import time
import argparse
import subprocess

DEFAULT_POLL_TIMEOUT_SEC = 60
DEFAULT_POLL_INTERVAL_SEC = 2

def poll_with_timeout(poll_func, interval=DEFAULT_POLL_INTERVAL_SEC, timeout=DEFAULT_POLL_TIMEOUT_SEC, fail_soft_value=None):
    """
    Executes poll_func every interval seconds until it returns a truthy value
    or until timeout seconds elapse. Returns fail_soft_value on timeout.
    """
    start_time = time.time()
    while True:
        try:
            res = poll_func()
            if res:
                return res
        except Exception as e:
            pass

        if (time.time() - start_time) >= timeout:
            return fail_soft_value

        time.sleep(interval)

def run_command_with_poll_bounds(cmd, timeout=DEFAULT_POLL_TIMEOUT_SEC, probe_only=False):
    """Executes a command with bounded execution time."""
    effective_timeout = 1 if probe_only else timeout
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=effective_timeout,
            shell=True
        )
        return proc.returncode, proc.stdout
    except subprocess.TimeoutExpired:
        return 124, f"TIMEOUT_BOUND_EXCEEDED: Exceeded {effective_timeout}s threshold"
    except Exception as e:
        return 1, f"ERROR: {e}"

def main():
    parser = argparse.ArgumentParser(description="Bounded polling runner")
    parser.add_argument("--command", required=True, help="Command to execute")
    parser.add_argument("--timeout", type=int, default=DEFAULT_POLL_TIMEOUT_SEC, help="Timeout in seconds")
    parser.add_argument("--probe-only", action="store_true", help="Check once with 1s timeout and exit")
    args = parser.parse_args()

    code, out = run_command_with_poll_bounds(args.command, timeout=args.timeout, probe_only=args.probe_only)
    print(out)
    sys.exit(code)

if __name__ == "__main__":
    main()
