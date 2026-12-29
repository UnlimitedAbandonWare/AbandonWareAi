"""허용된 예약 작업 전용 GUI 진입점. 예약 등록이나 프로세스 종료는 하지 않는다."""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).absolute().parent.parent
JOBS = {
    "AWX-Chat-Source-Refresh": ("vibe_chat_autorefresh.py", "tick"),
    "AWX-Preview-Refresh": ("preview_runtime.py", "tick"),
    "AWX-PostBootRecovery": ("post_boot_recover.py", "--watchdog-tick"),
}


LOGON_JOBS = {
    "AWX-HermesEnsure": ("post_boot_hermes_launch.ps1", ("-Headless",)),
    "AWX-HubsEnsure": ("post_boot_hubs_ctl.ps1", ("-Ensure",)),
    "AWX-RuleBreakerEnsure": ("post_boot_rule_breaker.ps1", ("-Headless",)),
}


def logon_command(name: str) -> list[str]:
    script, flags = LOGON_JOBS[name]
    shell = plain(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe")
    return [str(shell), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
            "-ExecutionPolicy", "Bypass", "-File", str(plain(ROOT / "scripts" / script)), *flags]


def plain(path: Path) -> Path:
    """예약 작업이 쓰는 로컬 경로에서 링크로 실행 대상이 바뀌는 것을 거절한다."""
    if not path.is_absolute() or len(path.drive) != 2 or ".." in path.parts:
        raise ValueError("local-path")
    for item in (*reversed(path.parents), path):
        if item.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("reparse")
    return path


def subsystem(path: Path) -> int:
    with plain(path).open("rb") as source:
        if source.read(2) != b"MZ":
            raise ValueError("dos")
        source.seek(60)
        offset, = struct.unpack("<I", source.read(4))
        source.seek(offset)
        if source.read(4) != b"PE\0\0":
            raise ValueError("pe")
        source.seek(offset + 24)
        if struct.unpack("<H", source.read(2))[0] not in (0x10B, 0x20B):
            raise ValueError("optional-header")
        source.seek(offset + 92)
        return struct.unpack("<H", source.read(2))[0]


def interpreters() -> tuple[Path, Path]:
    venv = Path(os.environ["LOCALAPPDATA"]) / "hermes/hermes-agent/venv"
    child = venv / "Scripts/pythonw.exe"
    config = plain(venv / "pyvenv.cfg").read_text(encoding="utf-8-sig")
    home, = (Path(v.split("=", 1)[1].strip()) for v in config.splitlines()
             if v.partition("=")[0].strip().lower() == "home")
    # uv의 버전 별칭은 등록하지 않고 같은 로컬 디렉터리의 실제 버전으로 고정한다.
    if plain(home.parent) != Path(os.environ["APPDATA"]) / "uv/python":
        raise ValueError("unexpected-home")
    base = home.resolve(strict=True)
    if base.parent != home.parent or not base.name.startswith("cpython-"):
        raise ValueError("base-path")
    gui = base / "pythonw.exe"
    if subsystem(gui) != 2 or subsystem(child) != 3:
        raise ValueError("subsystem")
    return gui, child


def command(name: str, child: Path) -> list[str]:
    script, verb = JOBS[name]
    return [str(child), "-B", str(ROOT / "scripts" / script), verb]


def wait_worker(proc) -> tuple[int, int | None]:
    """기존 리다이렉트를 유지하고 직접 실행한 작업의 종료 코드만 전달한다."""
    if proc.stderr is None:
        return proc.wait(), None
    # 콘솔이 없을 때만 별도 읽기 핸들로 오류를 배출한다. 원문은 저장하지 않는다.
    fd = os.dup(proc.stderr.fileno())
    proc.stderr.close()
    size = 0

    def drain():
        nonlocal size
        try:
            while chunk := os.read(fd, 65536):
                size += len(chunk)
        except OSError:
            size = None
        finally:
            os.close(fd)

    reader = threading.Thread(target=drain, daemon=True)
    try:
        reader.start()
    except RuntimeError:
        os.close(fd)
        raise
    code = proc.wait()
    # 손자가 쓰기 핸들을 상속해도 EOF를 무한 대기하지 않는다. 미확정 바이트 수는 null이다.
    reader.join(timeout=0.25)
    return code, None if reader.is_alive() else size


def launch(argv: list[str], report) -> int:
    # 기존 작업의 전체 명령행과 cwd를 그대로 넘긴다. 다른 프로세스나 큐를 제어하지 않는다.
    plain(ROOT / "scripts/owned_windows_process.py")
    sys.path.append(str(ROOT / "scripts"))
    from owned_windows_process import headless_popen_kwargs

    with subprocess.Popen(argv, cwd=ROOT, stdin=subprocess.DEVNULL, bufsize=0,
                          stdout=sys.stdout if sys.stdout is not None else subprocess.DEVNULL,
                          stderr=sys.stderr if sys.stderr is not None else subprocess.PIPE,
                          **headless_popen_kwargs(detach=False)) as proc:
        code, size = wait_worker(proc)
    if code or size or (size is None and sys.stderr is None):
        report("worker", code, size)
    return code


def main(argv: list[str]) -> int:
    if os.name != "nt" or Path.cwd() != ROOT:
        return 126
    logon = len(argv) == 1 and argv[0] in LOGON_JOBS
    if logon:
        name = argv[0]
    elif len(argv) == 4:
        name = next((n for n in JOBS if command(n, Path(argv[0])) == argv), None)
        if name is None:
            return 126
    else:
        return 126
    # 기존 작업 로그는 작업자가 쓴다. 추가 오류 기록에는 원문·명령행·환경값을 남기지 않는다.
    script, _ = (LOGON_JOBS if logon else JOBS)[name]
    log = ROOT / "var" / (script + ".launcher-errors.jsonl")
    try:
        plain(log.parent)
        if log.exists() or log.is_symlink():
            if plain(log).stat().st_nlink != 1 or not log.is_file():
                return 126
        sink = log.open("a", encoding="utf-8")
    except (OSError, ValueError):
        return 126
    with sink:
        def report(stage, code, size=None):
            row = dict(time=int(time.time()), stage=stage, code=code, stderrBytes=size)
            try:
                sink.write(json.dumps(row) + "\n")
                sink.flush()
            except OSError:
                if sys.stderr is not None:
                    print("launcher-error-log-unavailable", file=sys.stderr)

        try:
            gui, child = interpreters()
            ctypes.windll.kernel32.GetConsoleWindow.restype = ctypes.c_void_p
            if (Path(sys.executable) != gui or (not logon and argv != command(name, child))
                    or not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode)
                    or ctypes.windll.kernel32.GetConsoleWindow()):
                report("identity", 126)
                return 126
            if logon:
                return launch(logon_command(name), report)
            plain(Path(argv[2]))
            return launch(argv, report)
        except (OSError, ValueError, KeyError, ImportError, RuntimeError, struct.error) as exc:
            report(type(exc).__name__, 126)
            return 126


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
