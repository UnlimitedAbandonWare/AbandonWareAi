"""Exercise the Windows post-boot entry points without applying recovery plans.

Recovery lock and receipt files belong to a temporary state directory. The
standalone sweep uses the controller's WhatIfPreference convention for logs.
The existing sweep regression suite also tests its ordinary diagnostic receipt.
Child output stays captured because even a failed probe may contain local data.
"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
import venv

from scripts import env_session_ensure, post_boot_health, post_boot_recover


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
RULE_BREAKER = ROOT.parents[2] / "rule-breaker"
SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
POWERSHELL = (
    str(SYSTEM32 / "WindowsPowerShell/v1.0/powershell.exe"),
    "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
)
TICKER = "devin-sub-ticker"
SWEEP = "check_and_autostart_services.ps1"
CONTROLLER = "post_boot_env_ctl.ps1"
TIMEOUT = 180

UNITTEST_FILES = (
    "test_env_session_ensure_eye.py",
    "test_post_boot_health_usability.py", "tests/test_post_boot_03_health.py",
    "test_post_boot_recover_hardening.py", "tests/test_post_boot_02_recover.py",
    "test_memsync_post_boot_recovery.py", "test_post_boot_runtime_state_heal.py",
    "test_root_bat_wrappers.py", "tests/test_post_boot_04_installer.py",
    "tests/test_post_boot_06_hermes.py", "tests/test_post_boot_09_helpers.py",
    "tests/test_post_boot_10_openclaw.py", "tests/test_post_boot_13_hubs.py",
    "test_post_boot_checkpoint_reconcile.py", "tests/test_post_boot_checkpoint_resume.py",
    "test_eye_cooldown_directive.py",
)
PYTEST_FILES = (
    "test_root_wrappers_health.py", "test_agent_eye_acceptance_12scenarios.py",
    # This mixed module has pytest functions in addition to its unittest class.
    "test_env_session_ensure_eye.py",
)
POWERSHELL_TESTS = (
    "test_rule_breaker_post_boot.ps1", "test_check_autostart_idempotency.ps1",
    "test_post_boot_task_installer.ps1", "test_post_boot_hubs_idempotency.ps1",
    "test_post_boot_env_ctl.ps1",
)
NODE_TESTS = (
    "test/health-readiness.test.js", "test/ctx-kv-profile.test.js",
    "test/report.test.js", "test/ollama-lifecycle.test.js",
)

MUTATION_FIELDS = {
    "mutated", "receiptwritten", "pidskilled", "killedpids", "killcount",
    "processeskilled", "servicemutations", "schedulerwrites", "spawned",
}
RECOVERY_DRY_STATUSES = {
    "ATTACHED", "WOULD_RECOVER", "OBSERVED", "INACTIVE_ON_DEMAND", "HELD",
    "MANUAL_STOPPED", "GATED_AUTH", "GATED_NETWORK", "BACKOFF_WAIT",
}
SWEEP_DRY_STATUSES = {
    "ALREADY_RUNNING_PRESERVED", "ALREADY_LAUNCHING_PRESERVED",
    "DRYRUN_WOULD_START", "DRYRUN_WOULD_REPAIR", "CHECK_DEFERRED",
}
SWEEP_COMPONENTS = (
    "Caddy-HTTPS-443", "RAG-Backend-18180", "Ollama-Embed-11435", "RuleBreaker",
    "MemSync", "LiveState", "DevinDispatchWatch", "DevinSubTick",
)

# Fail with locations only. These checks cover obvious credential literals and
# direct sinks; the focused tests below exercise dynamic decisions separately.
SECRET_LITERAL = re.compile(
    r"\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9_]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|AIza[A-Za-z0-9_-]{30,}|xox[baprs]-[A-Za-z0-9-]{16,}|"
    r"\d{7,12}:[A-Za-z0-9_-]{30,}|eyJ[A-Za-z0-9_-]{12,}\.eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,})\b"
    r"|\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|password)"
    r"[\"']?\s*[:=]\s*[\"'][A-Za-z0-9_+/=-]{12,}[\"']"
    r"|\bBearer\s+[A-Za-z0-9_.+/=-]{20,}\b", re.I,
)
RAW_ENV_PRINT = re.compile(
    r"(?:\b(?:print|Write-Host|Write-Output|echo)\b).*"
    r"(?:\$env:(?:\w*?(?:KEY|TOKEN|SECRET|PASSWORD))\b|"
    r"%(?:\w*?(?:KEY|TOKEN|SECRET|PASSWORD))%|"
    r"os\.environ(?:\.get\(|\[)[\"'][\w_]*(?:KEY|TOKEN|SECRET|PASSWORD)[\"'])",
    re.I,
)
AGY = re.compile(r"antigravity|\bAgyAutoTriggerTick\b|\bagy(?:\.exe|\.cmd|\.bat)\b", re.I)
DIRECT_LAUNCH = re.compile(
    r"\b(?:Register-ScheduledTask|Start-ScheduledTask|New-ScheduledTaskAction|"
    r"Start-Process|schtasks(?:\.exe)?|subprocess\.(?:run|Popen|call|check_call|check_output)|start\s+\")\b",
    re.I,
)
PROCESS_STOP = re.compile(
    r"\b(?:Stop-Process|Stop-Service|Restart-Service|taskkill(?:\.exe)?|killall|pkill|"
    r"TerminateProcess)\b|\.(?:kill|terminate)\s*\(", re.I,
)
AUTH_RETRY = re.compile(
    r"\b(?:retry_on_status|status_forcelist|retryable(?:Http)?(?:Codes|Statuses))\b"
    r"[\"']?\s*[:=]\s*[^\r\n]*(?<!\d)(?:401|403|429)(?!\d)", re.I,
)
COMMAND_KEYS = {"command", "args", "arguments", "executable", "execute", "taskname", "launcher"}


def dicts(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from dicts(child)


def powershell(script, *args):
    return [*POWERSHELL, "-File", str(SCRIPTS / script), *args]


def ps_command(code):
    return [*POWERSHELL, "-Command", code]


def guarded_dry_run(script, arguments, *, what_if=False):
    # Use child-scope guards for direct PowerShell entry points. The controller
    # also launches its own child shells using its production dry-run flags.
    deny = (
        "Start-Process", "Stop-Process", "Start-Service", "Stop-Service", "Restart-Service",
        "Register-ScheduledTask", "Unregister-ScheduledTask", "Enable-ScheduledTask",
        "Disable-ScheduledTask", "Set-ScheduledTask", "Start-ScheduledTask", "Stop-ScheduledTask",
    )
    guards = " ".join(f"function {name} {{ exit 93 }}" for name in deny)
    preference = "$WhatIfPreference = $true; " if what_if else ""
    return ps_command(f"{guards} {preference}& './scripts/{script}' -DryRun {arguments}; exit $LASTEXITCODE")


class PostBootDryRunE2E(unittest.TestCase):
    def run_child(self, label, argv, *, cwd=ROOT, allowed=(0,), bare_python=False, python_on_path=None, python_utf8=True):
        env = dict(os.environ, PYTHONIOENCODING="utf-8",
                   PYTHONDONTWRITEBYTECODE="1", AWX_SUPPRESS_UI_ALERTS="1")
        if python_utf8:
            env["PYTHONUTF8"] = "1"
        else:
            env.pop("PYTHONUTF8", None)
        if python_on_path is not None:
            env["PATH"] = os.pathsep.join((str(python_on_path), env.get("PATH", "")))
        if bare_python:
            env.pop("PYTHONPATH", None)
        else:
            env["PYTHONPATH"] = str(SCRIPTS)
        try:
            result = subprocess.run(
                argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                encoding="utf-8", errors="replace", timeout=TIMEOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            self.fail(f"{label}: exceeded {TIMEOUT}s")
        except OSError as exc:
            self.fail(f"{label}: launch failed ({type(exc).__name__})")
        failures = re.findall(r"(?m)^(?:FAIL|ERROR): (test_\w+)", result.stderr)
        failures += re.findall(r"(?m)^(?:FAILED|ERROR) scripts[\\/][\w.\\/]+::(test_\w+)", result.stdout)
        counts = re.findall(r"(?m)^(?:TEST_SUMMARY: \d+ pass, \d+ fail|# fail \d+)$", result.stdout)
        self.assertIn(result.returncode, allowed,
                      f"{label}: exit={result.returncode}, failures={failures}, summaries={counts}; "
                      f"stderrLines={len(result.stderr.splitlines())}")
        return result

    def clean_output(self, label, result):
        self.assertFalse(bool(result.stderr.strip()), f"{label}: unexpected stderr")
        for stream in (result.stdout, result.stderr):
            if SECRET_LITERAL.search(stream):
                self.fail(f"{label}: credential-shaped output")
        return result.stdout.lstrip("\ufeff").strip()

    def read_json(self, label, result):
        try:
            report = json.loads(self.clean_output(label, result))
        except ValueError:
            self.fail(f"{label}: expected one JSON report")
        self.assertIsInstance(report, dict, f"{label}: expected a JSON object")
        for obj in dicts(report):
            for key, value in obj.items():
                if key.casefold() in MUTATION_FIELDS:
                    self.assertTrue(value is False or type(value) is int and value == 0 or value == [],
                                    f"{label}: unexpected mutation indicator {key}")
        return report

    def python_json(self, script, *args, allowed=(0,), interpreter=sys.executable, bare_python=False):
        argv = [interpreter, "-B", *(["-S"] if bare_python else []), str(SCRIPTS / script), *args]
        return self.read_json(script, self.run_child(script, argv, allowed=allowed, bare_python=bare_python))

    def require_row(self, rows, key, value):
        matches = [row for row in rows if row.get(key) == value]
        self.assertEqual(len(matches), 1, f"expected one {key}={value} row")
        return matches[0]

    def assert_health(self, report):
        self.assertTrue(report["probeErrors"] == [], "health reported probe errors")
        self.assertIsInstance(report["bootTime"], str, "boot time was not observed")
        try:
            boot = datetime.fromisoformat(report["bootTime"].replace("Z", "+00:00"))
        except ValueError:
            self.fail("boot time is not ISO 8601")
        self.assertIsNotNone(boot.utcoffset(), "boot time lacks an offset")
        self.assertLess(boot, datetime.now(timezone.utc))
        self.require_row(report["services"], "key", "spring-dev")
        self.require_row(report["agentUsability"]["checks"], "key", TICKER)

    def read_sweep(self):
        output = self.clean_output(SWEEP, self.run_child(SWEEP, guarded_dry_run(SWEEP, "-Headless", what_if=True)))
        verdict = re.findall(r"(?m)^SWEEP_RESULT: ([A-Z_]+)$", output)
        self.assertEqual(len(verdict), 1, "expected one sweep verdict")
        self.assertIn(verdict[0], {"ALL_PRESERVED", "OBSERVATION_DEFERRED", "DRYRUN_WOULD_RECOVER"})
        rows = re.findall(r"(?m)^\[[^\]\n]+\]\[((?!INFO\])[A-Z_]+)\] ([\w-]+):", output)
        self.assertEqual(tuple(name for _, name in rows), SWEEP_COMPONENTS)
        for status, name in rows:
            self.assertIn(status, SWEEP_DRY_STATUSES, name)

    def controller(self, action):
        # BUSY is only possible while another controller holds the shared mutex.
        # Allow one bounded wait for that in-flight invocation; missing is fatal.
        for attempt in range(2):
            self.assertTrue((SCRIPTS / CONTROLLER).is_file(), "post-boot controller is missing")
            result = self.run_child(CONTROLLER, powershell(CONTROLLER, "-Action", action, "-DryRun", "-Json"),
                                    allowed=(0, 3) if action == "status" else (0,))
            report = self.read_json(CONTROLLER, result)
            if report.get("status") != "BUSY":
                break
            if attempt == 0:
                time.sleep(1)
        if action == "status" and report.get("status") == "BUSY":
            self.skipTest("controller mutex held by an in-flight invocation")
        self.assertIs(report["dryRun"], True)
        self.assertEqual(report["action"], action)
        self.assertEqual(report["exitCode"], 0)
        self.assertEqual(result.returncode, 0)
        self.assertIn(report["status"], {"OK", "DEGRADED", "HELD"})
        self.assertTrue(report["steps"])
        for step in report["steps"]:
            if action == "recover" and step["name"] == "watchdog" and step["status"] == "ALREADY_RUNNING":
                self.assertEqual(step["exitCode"], 3)
                self.assertEqual(step["detail"]["status"], "ALREADY_RUNNING")
                self.assertEqual(step["detail"]["reason"], "single-instance-lock-held")
            else:
                self.assertIn(step["status"], {"OK", "DEGRADED", "HELD", "PLANNED"}, step["name"])
        return report

    def test_recent_run_scan_keeps_order_without_restating_every_path(self):
        from scripts import post_boot_checkpoint_resume as checkpoint
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            (base / "unrelated.txt").touch()
            for index in range(8):
                path = base / str(index)
                path.mkdir()
                os.utime(path, (1700000000 + index, 1700000000 + index))
            original = Path.stat
            with patch.object(Path, "stat", autospec=True, side_effect=original) as stat:
                paths, info = checkpoint._recent_subdirs(base, 3)
            self.assertEqual(paths, [base / str(i) for i in (7, 6, 5)])
            self.assertTrue(info["truncated"])
            self.assertEqual(info["scanned"], 3)
            self.assertIsNone(info["error"])
            self.assertTrue(all(call.args[0] == base for call in stat.call_args_list))

    def test_compact_plan_does_not_print_ambiguous_fleet_job_ids(self):
        from scripts import post_boot_checkpoint_resume as checkpoint
        item = {"type": "fleetJob", "id": "test-12345678:" + "a" * 32,
                "exactRunId": "fixture-123", "canonicalState": "HELD"}
        original = dict(item)
        summary = "\n".join(checkpoint.compact_plan_lines({"items": [item]}))
        self.assertIsNone(SECRET_LITERAL.search(summary))
        self.assertIn("runId=fixture-123", summary)
        self.assertIn("canonical=HELD", summary)
        self.assertEqual(item, original)

    def test_env_session_read_only_twice(self):
        for invocation in (1, 2):
            with self.subTest(invocation=invocation):
                report = self.python_json("env_session_ensure.py", "--json")
                if report["status"] == "HELD":
                    held = [row for row in report["services"] if row["status"] == "held"]
                    self.assertTrue(held)
                    self.assertEqual(report["heldServices"], [row["id"] for row in held])
                    self.assertTrue(all(row.get("hold") for row in held))
                    self.assertEqual(report["downServices"], [])
                    self.assertEqual(report["recovery"]["reason"], "all-down-services-held")
                    self.assertIs(report["healthy"], False)
                else:
                    self.assertIn(report["status"], {"HEALTHY", "DEGRADED", "UNKNOWN"})
                self.assertIs(report["ensure"], False)
                self.assertIs(report["refreshMeta"], False)
                self.assertIs(report["recovery"]["spawned"], False)
                self.require_row(report["services"], "id", TICKER)

    def test_health_read_only_twice(self):
        for invocation in (1, 2):
            with self.subTest(invocation=invocation):
                self.assert_health(self.python_json("post_boot_health.py", "--json", allowed=(0, 2)))

    def test_recover_dry_run_twice(self):
        with tempfile.TemporaryDirectory(prefix="post-boot-w19-") as scratch:
            for invocation in (1, 2):
                with self.subTest(invocation=invocation):
                    report = self.python_json("post_boot_recover.py", "--dry-run", "--compact", "--state-dir", scratch)
                    self.assertIs(report["dryRun"], True)
                    self.assertEqual(report["status"], "DRY_RUN")
                    self.assertTrue(report["services"])
                    self.assertIn(TICKER, report["bridges"])
                    for row in (*report["services"].values(), *report["bridges"].values()):
                        self.assertIn(row["status"], RECOVERY_DRY_STATUSES, row["name"])
                        self.assertFalse({"recovery", "retryDecision"} & row.keys(), row["name"])
                    for stage in report["stages"]:
                        self.assertIn(stage["status"], {"DONE", "PARTIAL"}, stage["name"])
                    runtime = self.require_row(report["stages"], "name", "locks_ports")["detail"]["runtimeState"]
                    self.assertEqual((runtime["status"], runtime["mode"]), ("DONE", "dry-run"))
                    self.assertEqual({p.name for p in Path(scratch).iterdir()}, {"latest.json", "recover.lock"})

    def test_runtime_state_dry_run_twice(self):
        for invocation in (1, 2):
            with self.subTest(invocation=invocation):
                report = self.python_json("post_boot_runtime_state.py", "--dry-run", "--json")
                self.assertEqual(report["mode"], "dry-run")
                self.assertIs(report["receiptWritten"], False)
                self.assertEqual(report["summary"]["mutated"], 0)
                self.assertEqual(report["summary"]["errors"], 0)
                self.assertTrue(report["targets"])
                self.assertTrue(all(row["mutated"] is False for row in report["targets"]))

    def test_autostart_sweep_dry_run_twice(self):
        for invocation in (1, 2):
            with self.subTest(invocation=invocation):
                self.read_sweep()

    def test_rule_breaker_dry_run_twice(self):
        script = "post_boot_rule_breaker.ps1"
        for invocation in (1, 2):
            with self.subTest(invocation=invocation):
                report = self.read_json(script, self.run_child(script, guarded_dry_run(script, "-Json")))
                self.assertIs(report["dryRun"], True)
                self.assertEqual(report["status"], "DRY_RUN")
                self.assertEqual(report["actions"], [])

    def test_status_controller_twice(self):
        for invocation in (1, 2):
            with self.subTest(invocation=invocation):
                report = self.controller("status")
                for name in ("health", "env-session", "task-audit", "checkpoint"):
                    self.require_row(report["steps"], "name", name)

    def test_other_dry_run_entry_points(self):
        with self.subTest(entry="controller-recover"):
            steps = self.controller("recover")["steps"]
            for name in ("runtime-state", "service-sweep", "watchdog", "rule-breaker", "health"):
                self.require_row(steps, "name", name)
            self.assertEqual(self.require_row(steps, "name", "live-state")["status"], "PLANNED")
        with self.subTest(entry="Vibe.bat env"):
            report = self.read_json("Vibe.bat env", self.run_child("Vibe.bat env", [
                str(SYSTEM32 / "cmd.exe"), "/d", "/c", "Vibe.bat", "env", "help", "-DryRun", "-Json", "-Headless",
            ]))
            self.assertEqual(report["action"], "help")
            self.assertIs(report["dryRun"], True)
            self.assertIs(report["headless"], True)
        with self.subTest(entry="checkpoint-resume"):
            script = "post_boot_checkpoint_resume.py"
            result = self.run_child(script, [sys.executable, "-B", str(SCRIPTS / script), "--compact", "--plan-resume"])
            output = self.clean_output(script, result)
            self.assertRegex(output, r"(?m)^POST_BOOT_CHECKPOINT_RESUME\b")
            self.assertRegex(output, r"(?m)^RESUME_PLAN\b")
        for script in ("install_post_boot_task.ps1", "post_boot_task_cutover.ps1"):
            with self.subTest(entry=script):
                report = self.read_json(script, self.run_child(script, guarded_dry_run(script, "")))
                self.assertEqual(report["mode"], "DryRun")
                self.assertEqual(report["status"], "DRY_RUN")
                self.assertIs(report["mutated"], False)

    def test_windows_health_without_psutil(self):
        uv = (Path(os.environ["APPDATA"]) / "uv/python/cpython-3.11-windows-x86_64-none/python.exe")
        report = self.python_json("post_boot_health.py", "--json", allowed=(0, 2),
                                  interpreter=str(uv) if uv.is_file() else sys.executable, bare_python=True)
        self.assert_health(report)
        live_state = self.require_row(report["agentUsability"]["checks"], "key", "live-state")
        self.assertEqual(live_state["classification"], "healthy")
        spring = self.require_row(report["services"], "key", "spring-dev")
        self.assertNotEqual(spring["status"], "foreign_port_conflict")

    def test_in_process_windows_probe_fallback(self):
        listener = {"pid": 1234, "address": "127.0.0.1", "port": 18180}
        with patch.object(post_boot_health, "psutil", None), \
                patch.object(post_boot_health, "_windows_tcp_listeners", return_value=[listener]) as tcp, \
                patch.object(post_boot_health.SystemProbe, "_windows_boot_time", return_value=123.0) as boot:
            probe = post_boot_health.SystemProbe()
            self.assertIsNone(probe.psutil)
            self.assertEqual(probe.listeners([18180]), [listener])
            self.assertEqual(probe.boot_time(), 123.0)
        tcp.assert_called_once_with({18180})
        boot.assert_called_once_with()

    def test_idle_ticker_agrees_across_entry_points(self):
        # Same idle state for all four adapters: no ticker PID, no active runs,
        # valid launcher and fresh dispatch-watch/scheduled-task evidence.
        with tempfile.TemporaryDirectory(prefix="post-boot-idle-") as scratch:
            tools = Path(scratch)
            ticker = tools / "devin-sub"
            runs = ticker / "runs"
            runs.mkdir(parents=True)
            script = ticker / "devin_sub.py"
            script.touch()
            (ticker / "active_index.json").write_text(json.dumps({
                "version": 5, "ids": [], "sig": runs.stat().st_mtime_ns,
            }), encoding="utf-8")
            dispatch = tools / "devin-dispatch"
            dispatch.mkdir()
            (dispatch / "dispatch.config.json").write_text("{}", encoding="utf-8")
            (dispatch / "last-watch.json").write_text('{"actions": []}', encoding="utf-8")
            payload = json.dumps({"ok": True, "tickerAlive": 0, "states": {}})
            with patch.dict(os.environ, {"AWX_TOOLS_ROOT": scratch, "DEVIN_SUB_ROOT": str(ticker)}):
                fast = env_session_ensure._check_devin_sub_receipt()
            with patch.object(post_boot_health, "DEVIN_SUB_PY", script), patch.object(
                post_boot_health, "run_probe_command", return_value={"exitCode": 0, "stdout": payload, "stderr": ""},
            ):
                health = post_boot_health.assess_devin_sub_ticker_usability(
                    Mock(), {"now": time.time()}, {"positiveSources": ["scheduled-task:DevinSubTick"]},
                )
            runner = Mock(return_value=subprocess.CompletedProcess([], 0, payload, ""))
            with patch.object(post_boot_recover, "devin_sub_root", return_value=ticker), patch.object(
                post_boot_recover, "tools_root", return_value=tools,
            ):
                recovery = post_boot_recover.probe_devin_sub_ticker(ROOT, runner)
        self.assertEqual((fast["status"], fast["detail"]), ("healthy", "ticker-idle-clean"))
        self.assertEqual(health["classification"], "healthy")
        self.assertFalse(health["tickerProcessLive"])
        self.assertEqual(recovery, {"status": "healthy", "detail": "idle-clean"})
        self.assertEqual(runner.call_args.args[0][-1], "pool-status")
        cmd = r"""
$tokens = $null
$errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $PWD 'scripts/check_and_autostart_services.ps1'), [ref]$tokens, [ref]$errors)
if ($errors) { exit 1 }
foreach ($definition in $ast.EndBlock.Statements) {
    if ($definition -is [Management.Automation.Language.FunctionDefinitionAst] -and
        $definition.Name -in @('Invoke-DevinSubTickCheck', 'New-ResultRow')) {
        . ([scriptblock]::Create($definition.Extent.Text))
    }
}
$DryRun = $true
function Get-DevinSubTickObservation {
    @{ ScriptExists=$true; TickProcessCount=0; BusyCount=0; Task=@{State='Ready'} }
}
function Start-Detached { exit 93 }
function Start-ScheduledTask { exit 93 }
Invoke-DevinSubTickCheck | ConvertTo-Json -Compress
"""
        sweep = self.read_json("idle ticker sweep", self.run_child("idle ticker sweep", ps_command(cmd)))
        self.assertEqual(sweep["Component"], "DevinSubTick")
        self.assertEqual(sweep["Status"], "ALREADY_RUNNING_PRESERVED")
        self.assertIn("queue idle (busy runs=0)", sweep["Detail"])

    def test_safety_invariants(self):
        configs = sorted((ROOT / "configs/post-boot.d").glob("*.json"))
        self.assertTrue(configs)
        files = [*configs, *sorted(SCRIPTS.glob("post_boot_*.ps1")), *sorted(SCRIPTS.glob("post_boot_*.py")),
                 SCRIPTS / SWEEP, SCRIPTS / "install_post_boot_task.ps1",
                 *(ROOT / name for name in ("Vibe.bat", "Doctor-Scripts.bat", "Watch-Agents.bat"))]
        for path in files:
            with self.subTest(path=path.relative_to(ROOT).as_posix()):
                source = path.read_text(encoding="utf-8-sig")
                if path in configs:
                    doc = json.loads(source)
                    if path.name in {"desktop-helpers.json", "hubs.json", "rule-breaker.json"}:
                        self.assertIn("Antigravity", doc["accountProtection"]["excluded"])
                    for row in dicts(doc):
                        for key, value in row.items():
                            if key.casefold() in COMMAND_KEYS and AGY.search(json.dumps(value)):
                                self.fail(f"Antigravity in config {key}")
                for number, line in enumerate(source.splitlines(), 1):
                    if SECRET_LITERAL.search(line):
                        self.fail(f"credential literal at line {number}")
                    if line.lstrip().startswith(("#", "::")):
                        continue
                    if RAW_ENV_PRINT.search(line):
                        self.fail(f"raw credential print at line {number}")
                    if DIRECT_LAUNCH.search(line) and AGY.search(line):
                        self.fail(f"Antigravity launch at line {number}")
                    if PROCESS_STOP.search(line) and re.search(r"\bcaddy\b", line, re.I):
                        self.fail(f"Caddy stop at line {number}")
                    if AUTH_RETRY.search(line):
                        self.fail(f"auth retry at line {number}")
                if path.name == SWEEP:
                    self.assertFalse(bool(PROCESS_STOP.search(source)), "sweep contains a process stop primitive")
        self.assertEqual(post_boot_recover.FATAL_HTTP_CODES, {401, 403, 429})
        self.assertIn("HOLD_FATAL", (SCRIPTS / "post_boot_restart_guard.py").read_text(encoding="utf-8-sig"))

    def test_auth_or_rate_hold_prevents_replay(self):
        spec = post_boot_recover.ServiceSpec("fixture", "services", "http", "dropin-command", ports=(1,), http_path="/")
        for status in (401, 403, 429):
            with self.subTest(status=status):
                retry = Mock()
                retry.hold_info.side_effect = [None, {"state": "HOLD_FATAL", "reason": f"http_{status}"}]
                runner = Mock(side_effect=AssertionError("unexpected service launch"))
                with patch.object(post_boot_recover, "loopback_http_status", return_value=status) as probe:
                    for _ in range(2):
                        row = post_boot_recover.ensure_stage_specs(
                            "services", [spec], {"runner": runner}, retry, {"status": "up"},
                            {"status": "healthy"}, dry_run=False, watchdog_tick=True,
                        )[spec.name]
                        self.assertEqual((row["status"], row["guardStatus"]), ("HELD", "HOLD_FATAL"))
                probe.assert_called_once()
                retry.latch_fatal.assert_called_once_with(spec.name, f"http_{status}")
                retry.authorize.assert_not_called()
                runner.assert_not_called()

    def test_focused_regression_suites(self):
        for file in UNITTEST_FILES:
            with self.subTest(suite=file, runner="unittest"):
                self.run_child(file, [sys.executable, "-B", "-m", "unittest", f"scripts/{file}"], python_utf8=False)
        for file in PYTEST_FILES:
            with self.subTest(suite=file, runner="pytest"), tempfile.TemporaryDirectory(
                prefix="post-boot-pytest-", dir=ROOT / "var",
            ) as tmp:
                scratch = Path(tmp)
                python_on_path = None
                if file == "test_root_wrappers_health.py":
                    # where.exe must be able to enumerate python.exe on PATH.
                    # Use a real disposable interpreter for the wrapper subprocesses.
                    venv.EnvBuilder(with_pip=False).create(scratch / "python")
                    python_on_path = scratch / "python/Scripts"
                self.run_child(file, [
                    sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q",
                    "--basetemp", str(scratch / "cases"), f"scripts/{file}",
                ], python_on_path=python_on_path, python_utf8=False)
        for file in POWERSHELL_TESTS:
            with self.subTest(suite=file, runner="PowerShell 5.1"):
                self.run_child(file, powershell(file))
        with self.subTest(suite="Rule Breaker Node"):
            self.run_child("Rule Breaker Node", ["node.exe", "--test", *NODE_TESTS], cwd=RULE_BREAKER)


if __name__ == "__main__":
    unittest.main()
