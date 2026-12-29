"""로컬 격리 검사. 예약 서비스, 서버, 실제 작업자는 호출하지 않는다."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import windowless_task as runtime
import windowless_task_plan as plan

# 실제 작업 파일은 복사하지 않는다. 작업 이름만 같은 무해한 대역을 만든다.
PROBE = r'''
import ctypes, hashlib, importlib.metadata, json, os, subprocess, sys, time
from pathlib import Path
root = Path(__file__).absolute().parent.parent
assert root == Path.cwd() and (root / "isolated.fixture").is_file()
kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.GetConsoleWindow.restype = ctypes.c_void_p
window = bool(kernel.GetConsoleWindow())
members = (ctypes.c_uint32 * 16)()
count = kernel.GetConsoleProcessList(members, len(members))
assert 0 < count <= len(members) and {os.getpid(), os.getppid()} <= set(members[:count])
def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
def matches(a, b):
    return Path(a).resolve() == Path(b).resolve()
venv = Path(os.environ["LOCALAPPDATA"]) / "hermes/hermes-agent/venv"
packages = sorted((m.metadata.get("Name"), m.version) for m in importlib.metadata.distributions())
import yaml, psutil
assert all(Path(m.__file__).is_relative_to(venv) for m in (yaml, psutil))
assert matches(psutil.Process(os.getppid()).exe(), venv / "Scripts/pythonw.exe")
assert matches(sys.prefix, venv) and matches(sys.exec_prefix, venv)
assert matches(sys.executable, venv / "Scripts/pythonw.exe")
assert matches(sys.base_prefix, Path(os.environ["AWX_TEST_GUI"]).parent)
assert sys.dont_write_bytecode and Path(sys.path[0]) == root / "scripts"
assert sys.argv == [str(Path(__file__)), os.environ["AWX_TEST_VERB"]]
for _ in range(12):
    window |= bool(kernel.GetConsoleWindow())
    time.sleep(.005)
report = dict(window=window, shimShared=True, count=len(packages), packages=fingerprint(packages),
              args=fingerprint(sys.argv), prefix=fingerprint([sys.prefix, sys.exec_prefix,
              sys.base_prefix, sys.executable, sys.path]), cwd=fingerprint(os.getcwd()),
              marker=os.environ["AWX_TEST_MARKER"], enc=[sys.stdout.encoding, sys.stderr.encoding])
(root / "var" / "probe.json").write_text(json.dumps(report), encoding="utf-8")
if os.environ.get("AWX_TEST_INHERIT") == "yes":
    wait = """import time
from pathlib import Path
Path('holding').touch()
until = time.monotonic() + 4
while time.monotonic() < until and not Path('released').exists():
    time.sleep(.02)
Path('finished').write_text('ok' if Path('released').exists() else 'timeout')
"""
    subprocess.Popen([os.environ["AWX_TEST_GUI"], "-I", "-B", "-S", "-c", wait],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=sys.stderr)
    until = time.monotonic() + 4
    while not Path('holding').is_file() and time.monotonic() < until:
        time.sleep(.01)
    assert Path('holding').is_file()
sys.stdout.buffer.write(b'{"status":"PARTIAL"}\n' + b'A' * 450000)
sys.stderr.buffer.write(b'test-only-diagnostic' * 5000)
sys.exit(int(os.environ["AWX_TEST_RC"]))
'''


def fixture(name, root, child):
    script, verb = runtime.JOBS[name]
    boot = verb == "--watchdog-tick"
    logon = ("<LogonTrigger><Enabled>true</Enabled><UserId>S-1-5-21-100-200-300-999</UserId>"
             "<Delay>PT15S</Delay></LogonTrigger>") if boot else ""
    chat = script == "vibe_chat_autorefresh.py"
    wd = root.as_posix() if chat else str(root)
    xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task xmlns="{plan.NS[1:-1]}">
  <RegistrationInfo><URI>\\{name}</URI></RegistrationInfo>
  <Triggers>{logon}<TimeTrigger><Repetition><Interval>PT{5 if boot else 1}M</Interval></Repetition>
    <StartBoundary>2026-12-04T12:01:{'10' if chat else '36'}+09:00</StartBoundary>
    <Enabled>true</Enabled></TimeTrigger></Triggers>
  <Principals><Principal id="Local"><UserId>S-1-5-21-100-200-300-999</UserId><LogonType>InteractiveToken</LogonType>
    <RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <Enabled>true</Enabled><Hidden>{'false' if chat else 'true'}</Hidden>
    <ExecutionTimeLimit>PT{30 if boot else 45}M</ExecutionTimeLimit></Settings>
  <Actions Context="Local"><Exec>
    <Command>{child}</Command>
    <Arguments>-B "{root / 'scripts' / script}" {verb}</Arguments>
    <WorkingDirectory>{wd}</WorkingDirectory>
  </Exec></Actions>
</Task>
"""
    return xml.replace("\n", "\r\n").encode("utf-16")


@unittest.skipUnless(os.name == "nt", "Windows 전용")
class WindowlessTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory(prefix="awx GUI 격리 ")
        self.addCleanup(home.cleanup)
        self.root = Path(home.name).resolve()
        self.assertNotEqual(self.root, runtime.ROOT)
        self.scripts = self.root / "scripts"
        self.scripts.mkdir()
        (self.root / "isolated.fixture").touch()
        (self.root / "var").mkdir()
        self.proof = self.root / "var/probe.json"
        for name in ("windowless_task.py", "owned_windows_process.py"):
            shutil.copyfile(Path(__file__).parent / name, self.scripts / name)
        for name, _ in runtime.JOBS.values():
            (self.scripts / name).write_text(PROBE, encoding="utf-8")
        self.gui, self.child = runtime.interpreters()
        for module in (runtime, plan):
            ctx = patch.object(module, "ROOT", self.root)
            ctx.start()
            self.addCleanup(ctx.stop)
        self.env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "PATH", "PATHEXT",
                    "ComSpec", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE") if k in os.environ}
        self.env.update(AWX_TEST_GUI=str(self.gui), AWX_TEST_MARKER="only-fixture")

    def pair(self, job):
        original = fixture(job, self.root, self.child)
        proposed, diff = plan.candidate(job, original, plan.digest(original))
        a, b = (data.decode("utf-16").splitlines(keepends=True) for data in (original, proposed))
        self.assertEqual(len(a), len(b))
        self.assertEqual([l.strip().split(">")[0] for l, r in zip(a, b) if l != r],
                         ["<Command", "<Arguments"])
        self.assertEqual(diff.count("\n+<"), 2)
        return original, proposed

    def run_job(self, job, xml, code, *, baseline=False, no_streams=False):
        script, verb = runtime.JOBS[job]
        parsed = ET.fromstring(xml)
        get = lambda key: plan.one(parsed, "Actions/Exec/" + key).text
        exe, args, cwd = get("Command"), get("Arguments"), Path(get("WorkingDirectory"))
        self.assertEqual(cwd, self.root)
        self.assertEqual(Path(exe), self.child if baseline else self.gui)
        self.assertIn(f'"{self.scripts / script}" {verb}', args)
        self.assertEqual((self.scripts / script).read_text(encoding="utf-8"), PROBE)
        self.assertTrue((cwd / "isolated.fixture").is_file())
        self.proof.unlink(missing_ok=True)
        cmd = f'"{exe}" {args}'
        env = dict(self.env, AWX_TEST_RC=str(code), AWX_TEST_VERB=verb)
        # 기준 실행에만 외부 창 차단을 적용한다. 후보는 자체 실행 옵션으로 검증한다.
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if baseline else {}
        if not no_streams:
            options.update(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with subprocess.Popen(cmd, executable=exe, cwd=cwd, env=env, close_fds=True, **options) as p:
            out, err = p.communicate()
        out, err = out or b"", err or b""
        self.assertEqual(p.returncode, code, f"stdout={len(out)} stderr={len(err)}")
        self.assertTrue(self.proof.is_file())
        data = json.loads(self.proof.read_text(encoding="utf-8"))
        self.assertIs(data["window"], False)
        self.assertIs(data["shimShared"], True)
        self.assertEqual(data["marker"], "only-fixture")
        self.assertEqual(len(out), 0 if no_streams else 450021)
        self.assertEqual(len(err), 0 if no_streams else 100000)
        return data, hashlib.sha256(out).digest(), hashlib.sha256(err).digest()

    def test_logon_command_only_accepts_named_owner(self):
        for name, (script, flags) in runtime.LOGON_JOBS.items():
            (self.scripts / script).touch()
            argv = runtime.logon_command(name)
            self.assertEqual(Path(argv[0]).name.lower(), "powershell.exe")
            self.assertEqual(argv[argv.index("-File") + 1:], [str(self.scripts / script), *flags])
            self.assertEqual(argv[argv.index("-WindowStyle") + 1], "Hidden")
            self.assertIn("-NonInteractive", argv)
            self.assertEqual(runtime.main([name, "extra"]), 126)
        self.assertEqual(runtime.main(["arbitrary.ps1"]), 126)

    def test_refresh_jobs(self):
        self.compare("AWX-Chat-Source-Refresh", (0, 1, 2))
        self.compare("AWX-Preview-Refresh", (0, 2))

    def test_boot_job_separate(self):
        self.compare("AWX-PostBootRecovery", (0, 2, 3))

    def compare(self, name, codes):
        original, proposed = self.pair(name)
        for code in codes:
            with self.subTest(task=name, code=code):
                base = self.run_job(name, original, code, baseline=True)
                result = self.run_job(name, proposed, code)
                self.assertEqual(base, result)
                if code:
                    log = self.root / "var" / (runtime.JOBS[name][0] + ".launcher-errors.jsonl")
                    row = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
                    self.assertEqual(row["code"], code)
                    self.assertIsNone(row["stderrBytes"])
                data = result[0]
                print(name, "rc", code, "packages", data["count"], data["packages"][:12],
                      "consoleHWND", int(data["window"]), "sharedShim", data["shimShared"],
                      "streams", *data["enc"])

    def test_no_redirected_handles_and_redacted_error(self):
        for name, code in (("AWX-Chat-Source-Refresh", 0), ("AWX-Preview-Refresh", 37),
                           ("AWX-PostBootRecovery", 2)):
            with self.subTest(task=name):
                _, proposed = self.pair(name)
                self.run_job(name, proposed, code, no_streams=True)
                path = self.root / "var" / (runtime.JOBS[name][0] + ".launcher-errors.jsonl")
                log = path.read_text(encoding="utf-8")
                self.assertNotIn("test-only-diagnostic", log)
                record = json.loads(log)
                self.assertEqual((record["stage"], record["code"], record["stderrBytes"]),
                                 ("worker", code, 100000))

    def test_inherited_stderr_does_not_delay_worker_exit(self):
        job = "AWX-PostBootRecovery"
        self.env["AWX_TEST_INHERIT"] = "yes"
        _, proposed = self.pair(job)
        try:
            self.run_job(job, proposed, 3, no_streams=True)
        finally:
            (self.root / "released").touch()
            end = time.monotonic() + 5
            done = self.root / "finished"
            while time.monotonic() < end and not (done.exists() and done.stat().st_size):
                time.sleep(.02)
        self.assertEqual(done.read_text(), "ok")
        row = json.loads((self.root / "var/post_boot_recover.py.launcher-errors.jsonl").read_text())
        self.assertEqual(row["code"], 3)
        self.assertIsNone(row["stderrBytes"])

    def test_fail_closed(self):
        name = "AWX-Preview-Refresh"
        raw, _ = self.pair(name)
        with self.assertRaises(ValueError):
            plan.candidate(name, raw, "0" * 64)
        for old, new in (("tick", "refresh"), ("PT1M", "PT2M"), ("IgnoreNew", "Parallel"),
                         ("LeastPrivilege", "HighestAvailable"), ("InteractiveToken", "Password"),
                         ("</Actions>", "<Exec/></Actions>"), ("<Exec>", "<Exec><Unknown/>"),
                         ("preview_runtime.py", "another.py"), ("<Task ", "<!DOCTYPE Task><Task "),
                         ("<WorkingDirectory>", "<WorkingDirectory>other"), ("<Enabled>true", "<Enabled>false")):
            changed = raw.decode("utf-16").replace(old, new).encode("utf-16")
            self.assertNotEqual(raw, changed)
            with self.subTest(change=old), self.assertRaises(ValueError):
                plan.candidate(name, changed, plan.digest(changed))
        self.assertFalse(self.proof.exists())

    def test_mismatched_logon_id(self):
        name = "AWX-PostBootRecovery"
        raw, _ = self.pair(name)
        changed = raw.decode("utf-16").replace("-300-999", "-300-998", 1).encode("utf-16")
        with self.assertRaisesRegex(ValueError, "logon-user"):
            plan.candidate(name, changed, plan.digest(changed))

    def test_launch_error_stays_local(self):
        job = "AWX-Chat-Source-Refresh"
        args = runtime.command(job, self.child)
        entry = str(self.scripts / "windowless_task.py")
        with subprocess.Popen([str(self.gui), "-I", "-S", "-B", entry, *args[:-1], "wrong"],
                              cwd=self.root, env=self.env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            proc.communicate()
        self.assertEqual(proc.returncode, 126)
        self.assertFalse(self.proof.exists())
        (self.scripts / runtime.JOBS[job][0]).unlink()
        with subprocess.Popen([str(self.gui), "-I", "-S", "-B", entry, *args],
                              cwd=self.root, env=self.env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            proc.communicate()
        self.assertEqual(proc.returncode, 126)
        log = self.root / "var/vibe_chat_autorefresh.py.launcher-errors.jsonl"
        record = json.loads(log.read_text(encoding="utf-8"))
        self.assertEqual(record["stage"], "FileNotFoundError")
        self.assertEqual(record["code"], 126)
        self.assertFalse(self.proof.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
