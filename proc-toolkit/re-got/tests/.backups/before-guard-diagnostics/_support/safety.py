"""Keep fixture tests offline and their temporary writes in the owned lane."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def install():
    root = Path(os.environ["RE_GOT_TEST_WRITE_ROOT"]).resolve()
    owned = Path(__file__).resolve().parents[1]
    original_mkdtemp = tempfile.mkdtemp
    original_mkstemp = tempfile.mkstemp

    def inside(path):
        try:
            Path(os.fsdecode(path)).resolve().relative_to(owned)
            return True
        except (ValueError, TypeError):
            return False

    def destination(directory):
        return directory if directory is not None and inside(directory) else str(root)

    def mkdtemp(suffix=None, prefix=None, dir=None):
        return original_mkdtemp(suffix, prefix, destination(dir))

    def mkstemp(suffix=None, prefix=None, dir=None, text=False):
        return original_mkstemp(suffix, prefix, destination(dir), text)

    tempfile.mkdtemp = mkdtemp
    tempfile.mkstemp = mkstemp
    tempfile.tempdir = str(root)

    def prohibited_signal(*args, **kwargs):
        raise PermissionError("integration_guard:process_signal")

    # Even synthetic timeout tests must not terminate processes in this lane.
    subprocess.Popen.kill = prohibited_signal
    subprocess.Popen.terminate = prohibited_signal
    subprocess.Popen.send_signal = prohibited_signal
    os.kill = prohibited_signal

    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    mutations = {
        "os.mkdir": (0,), "os.remove": (0,), "os.rmdir": (0,),
        "os.rename": (0, 1), "os.link": (0, 1), "os.symlink": (0, 1),
        "os.chmod": (0,), "os.utime": (0,), "shutil.copyfile": (1,),
        "shutil.copymode": (1,), "shutil.copystat": (1,),
    }

    def audit(event, args):
        if event == "open" and not isinstance(args[0], int):
            path, mode, flags = args
            parts = Path(os.fsdecode(path)).parts
            if any(p.lower().startswith(".env") or p.lower() in (".secrets", "auth.json")
                   for p in parts):
                # Synthetic protected-name fixtures may be created, never read.
                if not ((flags or 0) & write_flags):
                    raise PermissionError("integration_guard:protected_read")
            if ((flags or 0) & write_flags) and not inside(path):
                raise PermissionError("integration_guard:write_outside_tests")
        elif event in mutations:
            for index in mutations[event]:
                if not inside(args[index]):
                    raise PermissionError("integration_guard:mutation_outside_tests")
        elif event.startswith("socket.") and event in (
                "socket.connect", "socket.bind", "socket.getaddrinfo"):
            raise PermissionError("integration_guard:network")
        elif event == "subprocess.Popen":
            command = args[1]
            executable = args[0]
            if executable is None:
                if isinstance(command, (tuple, list)):
                    executable = command[0]
                else:
                    first = re.match(r'\s*(?:"([^"]+)"|(\S+))', command)
                    executable = (first.group(1) or first.group(2)) if first else ""
            executable = Path(os.fsdecode(executable)).resolve()
            if executable != Path(sys.executable).resolve():
                raise PermissionError("integration_guard:non_python_child")
        elif event in ("os.system", "os.posix_spawn", "os.exec", "os.kill", "os.killpg"):
            raise PermissionError("integration_guard:process_control")

    sys.addaudithook(audit)
