import os
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / 'scripts' / 'configure_desktop_vibe_startup.ps1'
PROXY_TASK = 'Demo1-ExistingService-AtLogon'
MAIN_TASK = 'AWX-G2-Main-Recovery'
TASK_NS = 'http://schemas.microsoft.com/windows/2004/02/mit/task'
NS = {'task': TASK_NS}


def ps_single_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def extract_installer_function(text):
    start = text.index('function Get-InstalledTaskXml')
    end = text.index('\nforeach ($path in @($root, $appStartup', start)
    return text[start:end].strip() + '\n'


def baseline_task_xml(name, role):
    time_trigger = ''
    if role == 'main':
        time_trigger = '''    <TimeTrigger>
      <StartBoundary>2026-11-27T00:00:00+09:00</StartBoundary>
      <Repetition><Interval>PT5M</Interval><StopAtDurationEnd>true</StopAtDurationEnd></Repetition>
    </TimeTrigger>
'''
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<Task version="1.3" xmlns="{TASK_NS}">
  <RegistrationInfo><URI>\\{name}</URI></RegistrationInfo>
  <Principals>
    <Principal id="Author"><UserId>fixture-user</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <StartWhenAvailable>true</StartWhenAvailable>
    <Enabled>true</Enabled>
  </Settings>
  <Triggers>
    <LogonTrigger><UserId>fixture-user</UserId></LogonTrigger>
{time_trigger}  </Triggers>
  <Actions Context="Author">
    <Exec><Command>original-{role}.exe</Command><Arguments>original-{role}</Arguments><WorkingDirectory>original-{role}</WorkingDirectory></Exec>
  </Actions>
</Task>
'''


def write_installer_fixture(fixture, installer_text):
    worker = fixture / 'desktop_vibe_recovery.py'
    pythonw = fixture / 'pythonw.exe'
    root = fixture / 'root'
    for role, name in (('proxy', PROXY_TASK), ('main', MAIN_TASK)):
        (fixture / f'{name}.xml').write_text(baseline_task_xml(name, role), encoding='utf-8')

    function_text = extract_installer_function(installer_text)
    harness = (
        '$fixtureRoot = ' + ps_single_quote(fixture) + '\n'
        '$proxy = ' + ps_single_quote(PROXY_TASK) + '\n'
        '$main = ' + ps_single_quote(MAIN_TASK) + '\n'
        '$pythonw = ' + ps_single_quote(pythonw) + '\n'
        '$worker = ' + ps_single_quote(worker) + '\n'
        '$root = ' + ps_single_quote(root) + '\n'
        "function Get-ScheduledTask { throw 'live-scheduler-access-forbidden' }\n"
        "function Register-ScheduledTask { throw 'live-scheduler-write-forbidden' }\n"
        "function Export-ScheduledTask { throw 'live-scheduler-export-forbidden' }\n"
        'function Get-BaselineTaskXml([string]$Name) {\n'
        '    $xmlPath = Join-Path $fixtureRoot "$Name.xml"\n'
        '    [xml]$xml = [IO.File]::ReadAllText($xmlPath)\n'
        '    return $xml\n'
        '}\n\n'
        + function_text + '\n'
        '$proxyXml = Get-InstalledTaskXml $proxy\n'
        '$mainXml = Get-InstalledTaskXml $main\n'
        "[IO.File]::WriteAllText((Join-Path $fixtureRoot 'proxy-installed.xml'), $proxyXml.OuterXml, [Text.UTF8Encoding]::new($false))\n"
        "[IO.File]::WriteAllText((Join-Path $fixtureRoot 'main-installed.xml'), $mainXml.OuterXml, [Text.UTF8Encoding]::new($false))\n"
        "Write-Output 'FIXTURE_OK'\n"
    )
    harness_path = fixture / 'harness.ps1'
    harness_path.write_text(harness, encoding='utf-8')
    return harness_path, worker, root


def task_description(path):
    root = ET.parse(path).getroot()
    triggers = root.find('task:Triggers', NS)
    settings = root.find('task:Settings', NS)
    action = root.find('task:Actions/task:Exec', NS)
    principal = root.find('task:Principals/task:Principal', NS)
    time_trigger = triggers.find('task:TimeTrigger', NS)
    interval = None if time_trigger is None else time_trigger.findtext('task:Repetition/task:Interval', namespaces=NS)
    return {
        'logonTriggers': len(triggers.findall('task:LogonTrigger', NS)),
        'timeTriggers': len(triggers.findall('task:TimeTrigger', NS)),
        'interval': interval,
        'multipleInstances': settings.findtext('task:MultipleInstancesPolicy', namespaces=NS),
        'principalLogonType': principal.findtext('task:LogonType', namespaces=NS),
        'arguments': action.findtext('task:Arguments', namespaces=NS),
        'workingDirectory': action.findtext('task:WorkingDirectory', namespaces=NS),
    }


class DesktopVibeStartupTaskContractTest(unittest.TestCase):
    def assert_installer_text_contract(self, text):
        self.assertIn("$proxy = 'Demo1-ExistingService-AtLogon'", text)
        self.assertIn("$main = 'AWX-G2-Main-Recovery'", text)
        self.assertIn('$logon.Count -ne 1 -or @($proxyTask.Triggers).Count -ne 1', text)
        self.assertIn("throw 'proxy-trigger-drift'", text)
        self.assertIn('$timer = $xml.ImportNode($existingMain.Task.Triggers.TimeTrigger, $true)', text)
        self.assertIn('[void]$xml.Task.Triggers.AppendChild($timer)', text)
        self.assertIn('$settings = $xml.ImportNode($existingMain.Task.Settings, $true)', text)
        self.assertIn("$task.Settings.MultipleInstances -ne 'IgnoreNew'", text)
        self.assertNotIn('New-ScheduledTask', text)

        register_lines = [line.strip() for line in text.splitlines() if 'Register-ScheduledTask' in line]
        self.assertEqual(3, len(register_lines), register_lines)
        self.assertTrue(all('-Force' in line for line in register_lines), register_lines)
        self.assertEqual(1, sum('-TaskName $proxy' in line for line in register_lines), register_lines)
        self.assertEqual(1, sum('-TaskName $main' in line for line in register_lines), register_lines)
        self.assertEqual(1, sum('-TaskName $name' in line for line in register_lines), register_lines)

        already_installed = text.index("Write-Output 'ALREADY_INSTALLED'")
        proxy_registration = text.index("Register-ScheduledTask -TaskPath '\\' -TaskName $proxy")
        scheduler_readback = text.index("$stage = 'scheduler-readback'")
        duplicate_move = text.index('[IO.File]::Move($duplicate, $savedDuplicate)')
        self.assertLess(already_installed, proxy_registration)
        self.assertLess(proxy_registration, scheduler_readback)
        self.assertLess(scheduler_readback, duplicate_move)

    @unittest.skipUnless(os.name == 'nt' and shutil.which('powershell.exe'), 'Windows PowerShell fixture required')
    def test_extracted_installer_builds_separate_logon_plus_periodic_ignorenew_tasks(self):
        installer_text = INSTALLER.read_text(encoding='utf-8')
        self.assert_installer_text_contract(installer_text)

        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp)
            harness_path, worker, root = write_installer_fixture(fixture, installer_text)
            completed = subprocess.run(
                [
                    'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                    '-File', str(harness_path),
                ],
                capture_output=True, text=True, timeout=30, cwd=str(ROOT),
            )
            self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
            self.assertIn('FIXTURE_OK', completed.stdout)

            descriptions = {
                'proxy': task_description(fixture / 'proxy-installed.xml'),
                'main': task_description(fixture / 'main-installed.xml'),
            }
            for role in ('proxy', 'main'):
                with self.subTest(role=role):
                    row = descriptions[role]
                    self.assertEqual(1, row['logonTriggers'])
                    self.assertEqual(1, row['timeTriggers'])
                    self.assertEqual('PT5M', row['interval'])
                    self.assertEqual('IgnoreNew', row['multipleInstances'])
                    self.assertEqual('InteractiveToken', row['principalLogonType'])
                    self.assertEqual(f'-B "{worker}" {role}', row['arguments'])
                    self.assertEqual(str(root), row['workingDirectory'])
            self.assertNotEqual(descriptions['proxy']['arguments'], descriptions['main']['arguments'])


if __name__ == '__main__':
    unittest.main()
