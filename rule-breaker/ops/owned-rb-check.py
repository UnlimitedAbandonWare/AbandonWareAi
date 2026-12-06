"""Run a trusted Windows checker in an owned Job and emit one cleanup receipt."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time


class ReceiptParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid_arguments")


def parse_args():
    parser = ReceiptParser(description=__doc__)
    parser.add_argument("--job-module", type=Path,
                        default=Path(__file__).resolve().with_name("owned_windows_process.py"))
    parser.add_argument("--timeout-ms", type=int, required=True)
    control, command = sys.argv[1:], []
    if "--" in control:
        separator = control.index("--")
        control, command = control[:separator], control[separator + 1:]
    options = parser.parse_args(control)
    if not command or not 1 <= options.timeout_ms <= 300_000:
        raise ValueError("invalid_arguments")
    executable = Path(command[0])
    if not executable.is_absolute() or executable.suffix.lower() != ".exe" or not executable.is_file():
        raise ValueError("invalid_arguments")
    if not options.job_module.is_absolute() or options.job_module.name != "owned_windows_process.py":
        raise ValueError("invalid_arguments")
    return options.job_module, options.timeout_ms, command


def load_job(module_file):
    spec = importlib.util.spec_from_file_location("owned_windows_process", module_file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Job


def watch_parent(control, invalid_control):
    try:
        value = os.read(sys.stdin.fileno(), 1)
        if value not in (b"", b"C"):
            invalid_control.set()
    except OSError:
        invalid_control.set()
    control.set()


def wait_for_checker(process, deadline, control, invalid_control):
    while True:
        if control.is_set():
            return ("control_failed" if invalid_control.is_set() else "cancelled"), None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "timed_out", None
        exit_code = process.poll()
        if exit_code is not None:
            return "exited", exit_code
        control.wait(min(remaining, 0.05))


def execute(job_type, timeout_ms, command, receipt):
    deadline = time.monotonic() + timeout_ms / 1000
    control, invalid_control = threading.Event(), threading.Event()
    watcher = threading.Thread(target=watch_parent, args=(control, invalid_control), daemon=True)
    watcher.start()
    checker_environment = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TEMP", "TMP")
                           if key in os.environ}
    job = job_type()
    launched = False
    try:
        if control.is_set():
            receipt["status"] = "control_failed" if invalid_control.is_set() else "cancelled"
        else:
            process = job.launch(command, shell=False, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 creationflags=subprocess.CREATE_NO_WINDOW, env=checker_environment)
            launched = True
            receipt["status"], receipt["exitCode"] = wait_for_checker(
                process, deadline, control, invalid_control)
        proof = job.stop()
        for key in ("descendantsConfirmed", "remainingProcesses", "endpointCount", "portsConfirmed"):
            receipt[key] = proof[key]
    except OSError:
        if not launched:
            receipt["status"] = "launch_failed"
    finally:
        job.close()


def main():
    receipt = {"status": "invalid_arguments", "exitCode": None, "descendantsConfirmed": False,
               "remainingProcesses": None, "endpointCount": None, "portsConfirmed": False}
    try:
        module_file, timeout_ms, command = parse_args()
    except (OSError, ValueError):
        pass
    else:
        if os.name != "nt":
            receipt["status"] = "unsupported_platform"
        else:
            receipt["status"] = "dependency_unavailable"
            try:
                job_type = load_job(module_file)
            except (OSError, ImportError, AttributeError, SyntaxError):
                pass
            else:
                receipt["status"] = "launch_failed"
                try:
                    execute(job_type, timeout_ms, command, receipt)
                except OSError:
                    pass
    print(json.dumps(receipt, separators=(",", ":")), flush=True)
    confirmed = receipt["descendantsConfirmed"] and receipt["remainingProcesses"] == 0 and receipt["portsConfirmed"]
    return 0 if confirmed else 2


if __name__ == "__main__":
    sys.exit(main())
