import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'post_boot_helpers.ps1'
STAGED_CONFIG = ROOT / 'data' / 'agent-handoff' / 'post-boot-20261127' / 'staged_configs' / 'startup.d' / 'desktop-helpers.json'
PROMOTED_CONFIG = ROOT / 'configs' / 'post-boot.d' / 'desktop-helpers.json'
CONFIG = PROMOTED_CONFIG if PROMOTED_CONFIG.is_file() else STAGED_CONFIG


def load_json(path):
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def task_xml(command, arguments, hidden=True, multiple_instances='IgnoreNew'):
    hidden_text = 'true' if hidden else 'false'
    return """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Settings>
    <MultipleInstancesPolicy>%s</MultipleInstancesPolicy>
    <Hidden>%s</Hidden>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>%s</Command>
      <Arguments>%s</Arguments>
    </Exec>
  </Actions>
</Task>
""" % (xml_escape(multiple_instances), hidden_text, xml_escape(command), xml_escape(arguments))


def write_xml(directory, task_name, text):
    safe = ''.join(ch if ch.isalnum() or ch in '_.-' else '_' for ch in task_name)
    path = Path(directory) / (safe + '.xml')
    path.write_text(text, encoding='utf-8')
    return path


class TestPostBoot09Helpers(unittest.TestCase):
    def run_helpers(self, args, timeout=45):
        cmd = [
            'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', str(SCRIPT),
        ] + [str(arg) for arg in args]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=str(ROOT))

    def output_json(self, completed):
        lines = [line for line in completed.stdout.splitlines() if line.strip().startswith('{')]
        self.assertTrue(lines, 'expected JSON stdout; stdout=%r stderr=%r' % (completed.stdout, completed.stderr))
        return json.loads(lines[-1])

    def test_config_defines_windowless_single_instance_helpers_and_deprecated_links(self):
        cfg = load_json(STAGED_CONFIG)
        self.assertEqual('post-boot-startup-dropin/v1', cfg['schema'])
        services = {row['id']: row for row in cfg['services']}
        self.assertEqual({'sandboxdoctor', 'mouse-nudge', 'rulecheck-autolaunch'}, set(services))
        for sid, row in services.items():
            self.assertEqual('tier4_on_task', row['tier'], sid)
            self.assertTrue(row['conditions']['windowless'], sid)
            self.assertTrue(row['helper']['singleInstance'], sid)
            cmd_blob = json.dumps(row.get('command', [])).lower()
            self.assertNotIn('cmd.exe', cmd_blob, sid)
            action = row['helper'].get('action') or {}
            self.assertNotIn('cmd.exe', json.dumps(action).lower(), sid)
            exe = str(row['helper'].get('executable', '')).lower()
            self.assertNotIn('cmd.exe', exe, sid)
        self.assertEqual('AWX-CodexSandboxDoctor.lnk', services['sandboxdoctor']['helper']['startupShortcut']['name'])
        self.assertEqual('mouse_nudge.lnk', services['mouse-nudge']['helper']['startupShortcut']['name'])

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_powershell_parser_accepts_script(self):
        escaped = str(SCRIPT).replace("'", "''")
        cmd = (
            "$t=$null;$e=$null;"
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{escaped}',[ref]$t,[ref]$e);"
            "if($e.Count -gt 0){$e | ForEach-Object { Write-Error ($_.Message) }; exit 1};"
            "Write-Output 'PARSE_OK'"
        )
        completed = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', cmd],
            capture_output=True, text=True, timeout=30, cwd=str(ROOT),
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn('PARSE_OK', completed.stdout)

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_dry_run_detects_non_hidden_task_and_duplicate_startup_shortcut(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            xml_dir = base / 'tasks'
            startup = base / 'startup'
            xml_dir.mkdir()
            startup.mkdir()
            write_xml(
                xml_dir,
                'AWX-CodexSandboxDoctor',
                task_xml(
                    'powershell.exe',
                    '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "${projectRoot}/scripts/codex_sandbox_doctor.ps1" -Action Heal -WithBrief'.replace('${projectRoot}', str(ROOT)),
                    hidden=False,
                    multiple_instances='IgnoreNew',
                ),
            )
            (startup / 'AWX-CodexSandboxDoctor.lnk').write_bytes(b'fake-lnk')

            completed = self.run_helpers([
                '-DryRun',
                '-ConfigPath', STAGED_CONFIG,
                '-Helper', 'sandboxdoctor',
                '-TaskXmlRoot', xml_dir,
                '-StartupFolder', startup,
            ])
            self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
            payload = self.output_json(completed)
            self.assertEqual('DRY_RUN', payload['status'])
            self.assertEqual(1, payload['helperCount'])
            self.assertEqual(1, payload['invalidCount'])
            row = payload['helpers'][0]
            self.assertFalse(row['ok'])
            self.assertIn('scheduled-task-not-hidden', row['defects'])
            self.assertIn('startup-shortcut-duplicate-present', row['defects'])
            self.assertTrue(row['windowless'])

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_run_verifies_compliant_hidden_scheduled_task_helpers_with_zero_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            xml_dir = base / 'tasks'
            startup = base / 'startup'
            xml_dir.mkdir()
            startup.mkdir()
            write_xml(
                xml_dir,
                'AWX-CodexSandboxDoctor',
                task_xml(
                    'powershell.exe',
                    '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "C:\\AbandonWare\\demo-1\\demo-1\\src\\scripts\\codex_sandbox_doctor.ps1" -Action Heal -WithBrief',
                    hidden=True,
                    multiple_instances='IgnoreNew',
                ),
            )
            write_xml(
                xml_dir,
                'RulecheckAutoLaunch',
                task_xml(
                    'powershell.exe',
                    '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "C:\\Users\\nninn\\grokbot-tools\\rulecheck-autolaunch\\autolaunch.ps1"',
                    hidden=True,
                    multiple_instances='IgnoreNew',
                ),
            )

            ps_cmd = (
                f"& '{str(SCRIPT).replace(chr(39), chr(39)*2)}' -Run "
                f"-ConfigPath '{str(STAGED_CONFIG).replace(chr(39), chr(39)*2)}' "
                "-Helper @('sandboxdoctor','rulecheck-autolaunch') "
                f"-TaskXmlRoot '{str(xml_dir).replace(chr(39), chr(39)*2)}' "
                f"-StartupFolder '{str(startup).replace(chr(39), chr(39)*2)}'"
            )
            completed = subprocess.run(
                ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', ps_cmd],
                capture_output=True, text=True, timeout=45, cwd=str(ROOT),
            )
            self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
            payload = self.output_json(completed)
            self.assertEqual('VERIFIED', payload['status'])
            self.assertEqual(0, payload['invalidCount'])
            self.assertEqual(2, payload['verifiedCount'])
            self.assertFalse(payload['mutated'])
            for row in payload['helpers']:
                self.assertTrue(row['ok'], row)
                self.assertEqual([], row['defects'])
                self.assertTrue(row['windowless'])

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_run_holds_when_task_defects_exist_without_mutating_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            xml_dir = base / 'tasks'
            startup = base / 'startup'
            xml_dir.mkdir()
            startup.mkdir()
            write_xml(
                xml_dir,
                'AWX-CodexSandboxDoctor',
                task_xml(
                    'cmd.exe',
                    '/c codex_sandbox_doctor.ps1',
                    hidden=False,
                    multiple_instances='Parallel',
                ),
            )

            completed = self.run_helpers([
                '-Run',
                '-ConfigPath', STAGED_CONFIG,
                '-Helper', 'sandboxdoctor',
                '-TaskXmlRoot', xml_dir,
                '-StartupFolder', startup,
            ])
            self.assertEqual(2, completed.returncode, completed.stderr + completed.stdout)
            payload = self.output_json(completed)
            self.assertEqual('HOLD', payload['status'])
            self.assertEqual(1, payload['invalidCount'])
            self.assertEqual('none', payload['taskMutation'])
            self.assertFalse(payload['mutated'])


if __name__ == '__main__':
    unittest.main()
