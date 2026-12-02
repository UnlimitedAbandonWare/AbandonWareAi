"""Focused atomic-publication test for run/g2-runtime/launch.ps1.

Extracts the receipt publish block (same-directory temp file -> flushed
contents -> atomic rename) from launch.ps1 and executes it under
powershell.exe inside a temporary directory. Proves the destination
process.json is either complete JSON or absent when the write is forced to
fail, and that a partial write never replaces an existing receipt.
"""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LAUNCH_PS1 = ROOT / 'run' / 'g2-runtime' / 'launch.ps1'
POWERSHELL = shutil.which('powershell.exe') or shutil.which('powershell') or 'powershell.exe'

BEGIN_ANCHOR = '$receiptTemp='
END_ANCHOR = 'Remove-Item -LiteralPath $receiptTemp'
RECEIPT_FIELDS = ('pid=', 'created=', 'exe=', 'commandHash=',
                  'rootVisible=', 'mainClassVisible=')

HARNESS_TEMPLATE = """param([Parameter(Mandatory=$true)][string]$Dest)
$ErrorActionPreference='Stop'
$s=@{receipt=$Dest}
$receiptBody=@{pid=4321;created='2026-11-27T00:00:00.0000000Z';exe='C:\\jdk\\jdk-17.0.13\\bin\\java.exe';commandHash='0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef';rootVisible=$true;mainClassVisible=$true} | ConvertTo-Json -Compress
__PUBLISH_BLOCK__
"""


def extract_publish_block():
    lines = LAUNCH_PS1.read_text(encoding='utf-8').splitlines()
    starts = [i for i, line in enumerate(lines) if BEGIN_ANCHOR in line]
    ends = [i for i, line in enumerate(lines) if END_ANCHOR in line]
    if len(starts) != 1 or len(ends) != 1 or ends[0] <= starts[0]:
        raise AssertionError(
            'receipt publish block anchors not found uniquely in launch.ps1')
    return '\n'.join(lines[starts[0]:ends[0] + 1])


def run_publish(tmpdir, dest):
    harness = Path(tmpdir) / 'harness.ps1'
    harness.write_text(HARNESS_TEMPLATE.replace(
        '__PUBLISH_BLOCK__', extract_publish_block()), encoding='utf-8')
    return subprocess.run(
        [POWERSHELL, '-NoProfile', '-ExecutionPolicy', 'Bypass',
         '-File', str(harness), '-Dest', str(dest)],
        capture_output=True, text=True, timeout=60)


def leftover_tmps(root):
    return [p for p in Path(root).rglob('*') if p.name.endswith('.tmp')]


class LaunchReceiptAtomicTest(unittest.TestCase):
    def test_receipt_schema_fields_preserved(self):
        text = LAUNCH_PS1.read_text(encoding='utf-8')
        for field in RECEIPT_FIELDS:
            self.assertIn(field, text)

    def test_receipt_flushes_to_disk_before_publication_and_leaves_shutdown_to_manager(self):
        publish = extract_publish_block()
        self.assertLess(publish.index('$stream.Flush($true)'), publish.index('[IO.File]::Move'))
        self.assertLess(publish.index('$stream.Flush($true)'), publish.index('[IO.File]::Replace'))
        self.assertNotRegex(LAUNCH_PS1.read_text(encoding='utf-8'), r'(?i)\.Kill\(|Stop-Process|taskkill')

    def test_publish_writes_complete_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / 'run'
            run_dir.mkdir()
            dest = run_dir / 'process.json'
            proc = run_publish(tmp, dest)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(dest.is_file())
            raw = dest.read_bytes()
            self.assertTrue(raw.startswith(b'{'), 'receipt must not carry a BOM')
            receipt = json.loads(raw.decode('utf-8-sig'))
            self.assertEqual(receipt['pid'], 4321)
            self.assertEqual(receipt['exe'], r'C:\jdk\jdk-17.0.13\bin\java.exe')
            self.assertEqual(len(receipt['commandHash']), 64)
            self.assertIs(receipt['rootVisible'], True)
            self.assertIs(receipt['mainClassVisible'], True)
            self.assertEqual(leftover_tmps(tmp), [])

    def test_write_failure_without_existing_receipt_leaves_no_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'missing' / 'process.json'
            proc = run_publish(tmp, dest)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(dest.exists())
            self.assertEqual(leftover_tmps(tmp), [])

    def test_existing_receipt_replaced_on_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / 'run'
            run_dir.mkdir()
            dest = run_dir / 'process.json'
            dest.write_text('{"pid":1,"sentinel":true}', encoding='utf-8')
            proc = run_publish(tmp, dest)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            receipt = json.loads(dest.read_text(encoding='utf-8-sig'))
            self.assertEqual(receipt['pid'], 4321)
            self.assertNotIn('sentinel', receipt)
            self.assertEqual(leftover_tmps(tmp), [])

    def test_forced_failure_never_replaces_existing_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / 'run'
            run_dir.mkdir()
            dest = run_dir / 'process.json'
            sentinel = b'{"pid":1,"sentinel":true}\n'
            dest.write_bytes(sentinel)
            # Holding the destination open without delete sharing forces the
            # atomic rename (Replace/Move) to fail after the temp is written.
            with dest.open('r+b') as held:
                proc = run_publish(tmp, dest)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(dest.read_bytes(), sentinel)
            json.loads(dest.read_text(encoding='utf-8-sig'))
            self.assertEqual(leftover_tmps(tmp), [])


if __name__ == '__main__':
    unittest.main()
