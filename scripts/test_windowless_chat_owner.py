"""사용자가 기존 터미널에서 실행하는 채팅 전용 대역 시험. 등록·실제 작업 실행 없음."""
import ctypes as c
from ctypes import wintypes as w
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import threading
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import windowless_task_plan as plan
import test_windowless_task as fixture

JOB = "AWX-Chat-Source-Refresh"


def owner_matches(raw):
    principal = plan.one(ET.fromstring(raw), "Principals/Principal/UserId").text
    expected = hashlib.sha256(principal.encode("ascii")).hexdigest()
    # SID 원문은 인자·출력에 넣지 않는다. 현재 로컬 프로세스의 사용자만 비교한다.
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    check = ("$s=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value;"
             "$h=[Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::ASCII.GetBytes($s));"
             "[BitConverter]::ToString($h).Replace('-','')")
    with subprocess.Popen([str(ps), "-NoProfile", "-NonInteractive", "-Command", check],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW) as process:
        output = process.communicate()[0]
        return process.returncode == 0 and output.strip().lower() == expected.encode("ascii")


def desktop():
    api = c.windll.user32
    api.GetForegroundWindow.restype = w.HWND
    foreground = api.GetForegroundWindow()
    consoles = set()

    @c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def observe(handle, unused):
        name = c.create_unicode_buffer(80)
        if api.IsWindowVisible(w.HWND(handle)):
            api.GetClassNameW(w.HWND(handle), name, len(name))
            if name.value in {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"}:
                consoles.add(handle)
        return True

    if not foreground or not api.EnumWindows(observe, 0):
        raise RuntimeError("desktop-unavailable")
    return foreground, consoles


def run():
    if os.name != "nt" or len(sys.argv) != 3 or not sys.dont_write_bytecode or not sys.flags.isolated:
        raise ValueError("usage")
    with plan.plain(Path(sys.argv[1])).open("rb") as stream:
        raw = stream.read(65537)
    plan.candidate(JOB, raw, sys.argv[2].lower())
    if not owner_matches(raw):
        print("HOLD SID_MISMATCH_OR_UNAVAILABLE")
        return 2
    before, consoles = desktop()
    stop = threading.Event()
    counts = [0, 0, 0]

    def sample():
        try:
            while not stop.wait(.02):
                active, now = desktop()
                counts[0] += 1
                counts[1] += int(active != before)
                counts[2] += int(bool(now - consoles))
        except Exception:
            counts[0] = -1

    observer = threading.Thread(target=sample, daemon=True)
    test = fixture.WindowlessTest()
    observer.start()
    try:
        test.setUp()
        test.compare(JOB, (0, 1, 2))
        _, proposed = test.pair(JOB)
        test.run_job(JOB, proposed, 1, no_streams=True)
    finally:
        stop.set()
        observer.join(1)
        if not test.doCleanups():
            raise RuntimeError("fixture-cleanup")
    print("samples=%d focus_changes=%d new_console_samples=%d" % tuple(counts))
    if observer.is_alive() or counts[0] <= 0 or any(counts[1:]):
        print("HOLD DESKTOP_OBSERVATION")
        return 2
    print("PASS CHAT_FIXTURE_ONLY")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(run())
    except Exception as exc:
        print("HOLD", type(exc).__name__)
        raise SystemExit(2)
