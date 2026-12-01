"""Serialize ownership of existing lock markers across local processes."""

import errno
import json
import os
import socket
import stat
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from central_exec_coordinator import pid_state


class OwnerLockBusy(RuntimeError):
    pass


def _check_marker(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise OwnerLockBusy("invalid-lock-path")


def _try_guard(fd):
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _owner_exited(raw, host):
    try:
        owner = json.loads(raw)
    except (ValueError, UnicodeError):
        return False
    if (not isinstance(owner, dict) or owner.get("format") != "awx.owned-lock.v1"
            or owner.get("host") != host or type(owner.get("pid")) is not int
            or not 0 < owner["pid"] < 2**31):
        return False
    state, start = pid_state(owner["pid"])
    recorded_start = owner.get("pidStart")
    return state == "exited" or (
        state == "alive" and type(recorded_start) is int and start is not None
        and start != recorded_start
    )


def _read_marker(path):
    _check_marker(path)
    try:
        with path.open("rb") as marker:
            return marker.read(4096)
    except FileNotFoundError:
        return None


def _publish_marker(path, marker):
    staged = None
    try:
        # Publish only complete bytes, including when the process exits while
        # writing. A legacy writer can still win the original marker pathname.
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".owner-pending",
                                         delete=False) as stream:
            staged = Path(stream.name)
            stream.write(marker)
        if os.name == "nt":
            os.rename(staged, path)  # rename refuses an existing destination on Windows
        else:
            os.link(staged, path)
    except FileExistsError:
        return False
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
    return True


@contextmanager
def owned_file_lock(path, *, timeout=0, poll=0.05):
    """The persistent byte lock serializes marker creation, reclaim and removal."""
    guard = path.with_name(path.name + ".guard")
    _check_marker(guard)
    deadline = time.monotonic() + timeout if timeout > 0 else None
    host = socket.gethostname().casefold()
    _, start = pid_state(os.getpid())
    marker = json.dumps({"format": "awx.owned-lock.v1", "host": host,
                         "pid": os.getpid(), "pidStart": start,
                         "generation": uuid4().hex}).encode("utf-8")
    while True:
        with guard.open("a+b") as handle:
            try:
                _try_guard(handle.fileno())
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
            else:
                prior = _read_marker(path)
                if prior is not None and _owner_exited(prior, host):
                    path.unlink()
                    prior = None
                if prior is None and _publish_marker(path, marker):
                    try:
                        yield
                    finally:
                        if _read_marker(path) == marker:
                            path.unlink()
                    return
        if deadline is None or time.monotonic() >= deadline:
            raise OwnerLockBusy("lock-busy")
        time.sleep(poll)
