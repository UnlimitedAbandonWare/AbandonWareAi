"""Small UTF-8 and path-bound storage contract shared by the six commands."""
from datetime import datetime, timezone
from contextlib import contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import time


def utc(value=None):
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    return utc(datetime.fromisoformat(str(value).replace("Z", "+00:00")))


def digest(value):
    return hashlib.sha256(value).hexdigest()


def bounded(root, name):
    root = Path(root).resolve()
    target = Path(name)
    if target.is_absolute() or ".." in target.parts:
        raise ValueError("path-outside-root")
    path = root / target
    for part in (path, *path.parents):
        if part == root.parent:
            break
        if part.is_symlink():
            raise ValueError("linked-path-refused")
        if part.exists() and getattr(part.stat(), "st_file_attributes", 0) & 0x400:
            raise ValueError("reparse-path-refused")
    if not path.resolve().is_relative_to(root):
        raise ValueError("path-outside-root")
    return path


def read_json(path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8-sig"))


_UNCHECKED = object()


def _current_bytes(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _file_identity(info):
    """Unknown regular-file metadata is not proof of ownership."""
    values = [getattr(info, name, None) for name in
              ("st_dev", "st_ino", "st_nlink", "st_mode", "st_file_attributes")]
    if (any(type(value) is not int for value in values) or values[0] < 0 or
            values[1] <= 0 or values[2] <= 0 or not stat.S_ISREG(values[3]) or values[4] & 0x400):
        return None
    return values[0], values[1]


def _file_kernel():
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel.CloseHandle.restype = ctypes.c_int
    kernel.SetFileInformationByHandle.argtypes = [ctypes.c_void_p, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_uint32]
    kernel.SetFileInformationByHandle.restype = ctypes.c_int
    return kernel


@contextmanager
def _owned_temp(path, identity):
    """Pin the current name exclusively; a reowned/unknown object is untouched."""
    if os.name != "nt" or identity is None:
        yield None
        return
    import ctypes
    import msvcrt
    kernel = _file_kernel()
    # GENERIC_READ|DELETE; no sharing; OPEN_EXISTING; no reparse traversal.
    handle = kernel.CreateFileW(str(Path(path).absolute()), 0x80010000, 0, None, 3, 0x200080, None)
    if handle == ctypes.c_void_p(-1).value:
        yield None
        return
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    try:
        try:
            current = _file_identity(os.fstat(fd))
        except OSError:
            current = None
        yield (kernel, handle, fd) if current == identity else None
    finally:
        os.close(fd)


def _cleanup_temp(path, identity):
    import ctypes
    with _owned_temp(path, identity) as owned:
        if owned is None:
            return False
        kernel, handle, _ = owned
        disposition = ctypes.c_ubyte(1)
        # FILE_DISPOSITION_INFO; deletion belongs to this held object, not its name.
        return bool(kernel.SetFileInformationByHandle(handle, 4,
            ctypes.byref(disposition), ctypes.sizeof(disposition)))


def _update_queue(path, data, expected):
    """Windows regular-file update pinned to one handle; no namespace replace.

    Deny other read/write/delete opens, then compare through that same handle. A
    failed write gets one preimage restoration attempt before the handle closes.
    Process/power loss during in-place writing is not an atomic transaction.
    """
    if os.name != "nt":
        return {"status": "CONFLICT", "reason": "exclusive-update-unavailable"}
    import ctypes
    import msvcrt
    kernel = _file_kernel()
    # GENERIC_READ|WRITE; no sharing; OPEN_EXISTING; open reparse object.
    handle = kernel.CreateFileW(str(path.absolute()), 0xC0000000, 0, None, 3, 0x200080, None)
    if handle == ctypes.c_void_p(-1).value:
        code = ctypes.get_last_error()
        if code in (32, 33):
            raise BlockingIOError("queue-exclusive-busy")
        if code in (2, 3):
            return {"status": "CONFLICT", "reason": "queue-changed-before-update", "currentSha256": None}
        raise ctypes.WinError(code)
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    try:
        before = os.fstat(fd)
        identity = _file_identity(before)
        if identity is None:
            return {"status": "CONFLICT", "reason": "queue-metadata-unavailable"}
        if before.st_nlink != 1:
            return {"status": "CONFLICT", "reason": "queue-hardlink-alias-refused"}
        current = os.read(fd, 65537)
        if current == data:
            return {"status": "UNCHANGED", "currentSha256": digest(current)}
        if current != expected or not before.st_ino:
            return {"status": "CONFLICT", "reason": "queue-changed-before-update",
                    "currentSha256": digest(current)}
        update_conflict = None
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            if os.write(fd, data) != len(data):
                raise OSError("queue-short-write")
            os.ftruncate(fd, len(data))
            os.fsync(fd)
            after = os.fstat(fd)
            if _file_identity(after) != identity:
                update_conflict = "queue-metadata-changed"
                raise OSError("queue-identity-drift")
            if after.st_nlink != 1:
                update_conflict = "queue-hardlink-created-during-update"
                raise OSError("queue-link-count-changed")
        except OSError:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                if os.write(fd, expected) != len(expected):
                    raise OSError("queue-short-restore")
                os.ftruncate(fd, len(expected))
                os.fsync(fd)
            except OSError:
                return {"status": "ERROR_RECOVERY_REQUIRED", "reason": "queue-rollback-failed",
                        "preimageSha256": digest(expected), "currentSha256": None}
            if update_conflict:
                return {"status": "CONFLICT", "reason": update_conflict,
                        "currentSha256": digest(expected), "preimageRestored": True}
            raise
        return {"status": "WRITTEN", "currentSha256": digest(data),
                "writeMode": "windows-exclusive-in-place", "fileIdentityPreserved": True}
    finally:
        os.close(fd)


def write_text(path, text, *, expected=_UNCHECKED):
    """Stage first; create-only for missing queues, exclusive update on Windows.

    Ordinary artifact calls keep their previous atomic replacement contract.
    Queue updates require an exact preimage under a handle denying read/write/delete
    sharing. Unsupported platforms preserve existing queues as conflicts.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    guarded = expected is not _UNCHECKED
    data = text.encode("utf-8")
    with output_lock(path.parent, name=path.name+".lock") if guarded else nullcontext():
        def state():
            current = _current_bytes(path)
            return {"status": "UNCHANGED" if current == data else "CONFLICT",
                    "expectedSha256": digest(expected) if expected is not None else None,
                    "currentSha256": digest(current) if current is not None else None,
                    "proposedSha256": digest(data)}, current

        if guarded:
            result, current = state()
            if current == data or current != expected:
                return result
        fd, temporary = tempfile.mkstemp(prefix=path.name+".", suffix=".tmp", dir=path.parent)
        try:
            temporary_identity = _file_identity(os.fstat(fd))
        except OSError:
            temporary_identity = None
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
            if guarded:
                result, current = state()
                if current == data or current != expected:
                    return result
            if guarded:
                if expected is not None:
                    return {**result, **_update_queue(path, data, expected)}
                with _owned_temp(temporary, temporary_identity) as owned:
                    if owned is None:
                        return {**result, "status": "CONFLICT", "reason": "queue-stage-owner-unconfirmed"}
                    if os.read(owned[2], len(data)+1) != data:
                        return {**result, "status": "CONFLICT", "reason": "queue-stage-content-changed"}
                    try:
                        os.link(temporary, path)
                    except FileExistsError:
                        result, current = state()
                        return {**result, "reason": "queue-created-before-publish"}
                return {**result, "status": "WRITTEN", "currentSha256": digest(data)}
            os.replace(temporary, path)
        finally:
            _cleanup_temp(temporary, temporary_identity)


def write_json(path, data):
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2)+"\n")


def events(output):
    path = output / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def inspect_json_artifact(path, *, jsonl=False):
    """Inspect a JSON or JSONL artifact without silencing NUL/decode corruption."""
    path = Path(path)
    if not path.exists():
        return {"status": "missing", "path": path.name, "bytes": 0, "nulBytes": 0,
                "sha256": None, "errorClass": None}
    raw = path.read_bytes()
    nul_bytes = raw.count(b"\x00")
    info = {"status": "ok", "path": path.name, "bytes": len(raw), "nulBytes": nul_bytes,
            "sha256": digest(raw), "errorClass": None}
    if nul_bytes:
        info["status"] = "corrupt"
        info["errorClass"] = "NulByteCorruption"
        return info
    try:
        text = raw.decode("utf-8" if jsonl else "utf-8-sig")
        if jsonl:
            for line in text.splitlines():
                if line.strip():
                    json.loads(line)
        else:
            json.loads(text)
    except (UnicodeDecodeError, ValueError) as exc:
        info["status"] = "corrupt"
        info["errorClass"] = type(exc).__name__
    return info


def archive_corrupt_artifact(output, path, report):
    """Preserve corrupt artifact bytes under corrupt-archive before unlinking live path."""
    path = Path(path)
    raw = path.read_bytes()
    expected_sha = digest(raw)
    stamp = utc().strftime("%Y%m%dT%H%M%SZ")
    archive_dir = Path(output) / "corrupt-archive"
    archive_dir.mkdir(parents=True, exist_ok=True)
    archive_path = archive_dir / f"{path.name}.{stamp}-{expected_sha[:12]}.bak"
    fd, temporary = tempfile.mkstemp(prefix=archive_path.name + ".", suffix=".tmp", dir=archive_dir)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, archive_path)
    except BaseException:
        if Path(temporary).exists():
            Path(temporary).unlink()
        raise
    if digest(archive_path.read_bytes()) != expected_sha:
        raise ValueError("corrupt-archive-hash-mismatch")
    receipt = {
        "schema": "awx.selfimprove.corrupt-archive.v1",
        "archivedAtUtc": utc().isoformat(),
        "artifact": path.name,
        "archiveFile": archive_path.name,
        "bytes": len(raw),
        "nulBytes": report.get("nulBytes", raw.count(b"\x00")),
        "sha256": expected_sha,
        "errorClass": report.get("errorClass") or "CorruptArtifact",
    }
    receipts_path = archive_dir / "receipts.jsonl"
    prior = receipts_path.read_text(encoding="utf-8") if receipts_path.exists() else ""
    write_text(receipts_path, prior + json.dumps(receipt, ensure_ascii=False) + "\n")
    path.unlink()
    return receipt


@contextmanager
def output_lock(output, name="analysis.lock"):
    """Nonblocking OS lock; process death releases it without stealing a lease."""
    output.mkdir(parents=True,exist_ok=True)
    with (output/name).open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            except OSError as error:
                raise BlockingIOError("analysis-busy") from error
        else:
            import fcntl
            fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:
                fcntl.flock(stream.fileno(),fcntl.LOCK_UN)


def unc_long(path):
    """Extended-length form so deep trees work where MAX_PATH stays enforced."""
    text = str(Path(path).absolute())
    if os.name == "nt" and not text.startswith("\\\\?\\"):
        return "\\\\?\\" + text
    return text


def plain(path):
    """Inverse of unc_long; strip the prefix for root-relative math."""
    text = str(path)
    return Path(text[4:]) if text.startswith("\\\\?\\") else Path(path)


def walk_files(base, names, diagnostics, deadline=None):
    """Walk evidence names, pruning generated caches and private auth artifacts."""
    def unreadable(error):
        diagnostics["unreadable"] += 1
        classes = diagnostics.setdefault("error_classes",{})
        key = "walk:"+type(error).__name__
        classes[key] = classes.get(key,0)+1
    for directory, dirs, files in os.walk(unc_long(base),followlinks=False,onerror=unreadable):
        if deadline is not None and time.monotonic() >= deadline:
            diagnostics["partial"] = True
            return
        dirs[:] = [name for name in dirs if name not in
                   (".git",".auth","auth","binary","before","gradle-cache","build","quarantine","caches","node_modules",".venv")
                   and not Path(directory,name).is_symlink()]
        for name in files:
            if name in names:
                yield Path(directory,name)
