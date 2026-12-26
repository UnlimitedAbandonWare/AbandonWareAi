"""Windows-only file boundaries for the local organizer."""
import ctypes as c
from contextlib import contextmanager, ExitStack, nullcontext
import msvcrt
import os
from pathlib import Path
import re
from ctypes import wintypes as w

from inventory import INVALID, SCRIPTS, digest, excluded_tree, open_script, plain, safe_name, win

win.SetFileInformationByHandle.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
win.FindFirstStreamW.restype = w.HANDLE
win.FindNextStreamW.argtypes = [w.HANDLE, c.c_void_p]
win.FindClose.argtypes = [w.HANDLE]
win.CreateMutexW.restype = w.HANDLE
BAD = (0x400 | 0x1000 | 0x40000 | 0x400000)


def valid_part(part):
    if (part in ("", ".", "..") or part[-1] in " ." or Path(part).is_reserved()
            or re.search(r'[\\/:*?"<>|\x00-\x1f]', part)):
        raise ValueError("bad-component")


def boundary(folder):
    p = Path(folder)
    if not re.fullmatch(r"[a-zA-Z]:", p.drive) or not p.is_absolute() or len(p.parts) < 2:
        raise ValueError("single-local-folder-required")
    if win.GetDriveTypeW(p.anchor) != 3 or p == Path.home() or p == Path.home().parent:
        raise ValueError("protected-root")
    for key in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData",
                "OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        base = os.environ.get(key)
        if base and p.is_relative_to(Path(base)):
            raise ValueError("protected-location")
    current = Path(p.anchor)
    for part in p.parts[1:]:
        valid_part(part)
        if not safe_name(part):
            raise ValueError("protected-location")
        current /= part
        plain(current, True)
        if excluded_tree(current):
            raise ValueError("git-or-environment")
    if p.resolve(strict=True) != p:
        raise ValueError("alias")
    return p


def safe_relative(name):
    if not isinstance(name, str) or not name or Path(name).suffix.lower() not in SCRIPTS:
        raise ValueError("invalid-script")
    for part in name.split("/"):
        valid_part(part)
        if not safe_name(part):
            raise ValueError("protected")
    return Path(name)


def ensure_absent(p):
    try:
        p.lstat()
    except FileNotFoundError:
        return
    raise FileExistsError("destination-occupied")


def no_streams(p):
    # WIN32_FIND_STREAM_DATA contains a signed 64-bit size and 296 WCHARs.
    data = c.create_string_buffer(8 + 296 * 2)
    h = win.FindFirstStreamW(str(p), 0, c.byref(data), 0)
    if h == INVALID:
        raise ValueError("stream-check-unavailable")
    try:
        if (c.wstring_at(c.addressof(data) + 8) != "::$DATA"
                or win.FindNextStreamW(h, c.byref(data)) or c.get_last_error() != 38):
            raise ValueError("additional-stream")
    finally:
        win.FindClose(h)


@contextmanager
def pin_folder(path):
    before = plain(path, True)
    # FILE_SHARE_READ | FILE_SHARE_WRITE. Deny directory rename during the operation.
    h = win.CreateFileW(str(path), 0x80, 3, None, 3, 0x02200000, None)
    if h == INVALID:
        raise c.WinError(c.get_last_error())
    try:
        if not os.path.samestat(before, plain(path, True)):
            raise ValueError("directory-changed")
        yield
    finally:
        win.CloseHandle(h)


@contextmanager
def writer(root):
    st = plain(root, True)
    name = "Local\\WindowsDevTools-{}-{}".format(st.st_dev, st.st_ino)
    handle = win.CreateMutexW(None, False, name)
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        if c.get_last_error() == 183:
            raise ValueError("busy")
        with ExitStack() as stack:
            for path in [*reversed(root.parents), root]:
                stack.enter_context(pin_folder(path))
            if not os.path.samestat(st, plain(boundary(root), True)):
                raise ValueError("root-changed")
            yield
    finally:
        win.CloseHandle(handle)


def pin_subdirs(stack, base, parts, create=False):
    here = base
    for part in parts:
        valid_part(part)
        here /= part
        if create:
            here.mkdir(exist_ok=True)
        stack.enter_context(pin_folder(here))
        if excluded_tree(here):
            raise ValueError("protected-directory")
    return here


@contextmanager
def pinned_script(path, expected, moving):
    before = plain(path)
    if not before.st_ino or before.st_file_attributes & (0x1 | BAD) or before.st_size > 1024 * 1024:
        raise ValueError("unmovable")
    # DELETE access allows rename by this handle. Other writers and renames are denied.
    with open_script(path, moving) as stream:
        fd = stream.fileno()
        after = plain(path)
        if not os.path.samestat(after, os.fstat(fd)) or not os.path.samestat(before, after):
            raise ValueError("identity-changed")
        no_streams(path)
        stamp = [after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns,
                 digest(stream.read(1024 * 1024 + 1))]
        if stamp != expected:
            raise ValueError("changed")
        yield msvcrt.get_osfhandle(fd)


class Rename(c.Structure):
    _fields_ = [("ReplaceIfExists", w.DWORD), ("RootDirectory", w.HANDLE),
                ("FileNameLength", w.DWORD), ("FileName", w.WCHAR * 1)]


def rename_checked(src, dst, keep, item):
    # A restore returns the saved copy. It never modifies the working original.
    def original():
        return pinned_script(keep, item["kept"], False) if keep is not None else nullcontext()

    with original(), pinned_script(src, item["stamp"], True) as handle:
        ensure_absent(dst)
        if plain(dst.parent, True).st_dev != item["stamp"][0]:
            raise ValueError("other-volume")
        name = str(dst).encode("utf-16-le")
        buf = c.create_string_buffer(c.sizeof(Rename) + len(name))
        info = Rename.from_buffer(buf)
        info.ReplaceIfExists = 0
        info.FileNameLength = len(name)
        c.memmove(c.addressof(buf) + Rename.FileName.offset, name, len(name))
        if not win.SetFileInformationByHandle(handle, 3, buf, len(buf)):
            raise c.WinError(c.get_last_error())
    ensure_absent(src)
    with pinned_script(dst, item["stamp"], False), original():
        pass
