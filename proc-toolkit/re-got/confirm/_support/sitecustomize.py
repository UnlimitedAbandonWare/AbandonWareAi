"""Opt-in safety boundary for the single read-only confirmation live run."""
import os
from pathlib import Path
import subprocess
import sys


if os.environ.get("RE_GOT_CONFIRM_GUARD") == "live":
    owned = Path(__file__).resolve().parents[1]
    excluded = Path(r"C:\Users\nninn\grokbot-tools").resolve()

    def under(path, root):
        try:
            Path(os.fsdecode(path)).resolve().relative_to(root)
            return True
        except (ValueError, TypeError, OSError):
            return False

    def deny_signal(*args, **kwargs):
        raise PermissionError("confirm_guard:process_signal")

    subprocess.Popen.kill = deny_signal
    subprocess.Popen.terminate = deny_signal
    subprocess.Popen.send_signal = deny_signal
    os.kill = deny_signal
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    mutation_args = {"os.mkdir": (0,), "os.remove": (0,), "os.rmdir": (0,),
                     "os.rename": (0, 1), "os.link": (0, 1), "os.symlink": (0, 1),
                     "os.chmod": (0,), "os.utime": (0,), "shutil.copyfile": (1,),
                     "shutil.copymode": (1,), "shutil.copystat": (1,)}

    def audit(event, args):
        if event == "open" and not isinstance(args[0], int):
            path, mode, flags = args
            if os.path.normcase(os.fsdecode(path)) == os.path.normcase(os.devnull):
                return
            parts = Path(os.fsdecode(path)).resolve().parts
            if (under(path, excluded) or any(part.lower().startswith(".env") or
                    part.lower() in (".secrets", "auth.json") for part in parts)):
                raise PermissionError("confirm_guard:excluded_read")
            if (flags or 0) & write_flags and not under(path, owned):
                raise PermissionError("confirm_guard:external_write")
        elif event in mutation_args:
            if any(not under(args[index], owned) for index in mutation_args[event]):
                raise PermissionError("confirm_guard:external_mutation")
        elif event in ("socket.connect", "socket.bind", "socket.getaddrinfo",
                       "os.system", "os.posix_spawn", "os.exec", "os.kill", "os.killpg"):
            raise PermissionError("confirm_guard:external_operation")
        elif event == "subprocess.Popen":
            executable = args[0]
            if executable is None or Path(os.fsdecode(executable)).resolve() != Path(sys.executable).resolve():
                raise PermissionError("confirm_guard:non_python_child")

    sys.addaudithook(audit)
