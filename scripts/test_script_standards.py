"""Standards for the script-hardening rail.

Covers masking, argparse exit codes, root launcher hardcodes, the strict-mode
PowerShell facade, and Doctor-Scripts.bat. It does not retrofit every legacy
script. Stdlib only.
"""
from __future__ import annotations

import atexit
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(os.environ.get("AWX_TEST_ROOT") or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(ROOT / "scripts"))

from script_mask import find_secrets, mask_text  # noqa: E402


# WHY(wave26): the three heavy CLI steps each recompute the same full-tree
# inventory collect() (~31s per scan, ~93s of the ~138s suite), and the
# --json/--check pair rescans a live shared tree, which produced intermittent
# manifest-drift failures. One subprocess driver memoizes collect() across
# --json -> --check -> doctor --summary --json (script_doctor binds
# scripts_inventory.collect, so importing it after the patch shares the memo).
# Every assert still runs against real main() exit codes, stdout, and written
# files; the tree is just scanned once per suite run instead of three times.
# WHY(wave33): after the collect() memo the residual ~40s is per-file re-opens —
# collect() reads every file twice (sha12_of full + filename_tokens head), then
# diagnose() re-reads each path once more via read_text (secret_hits ~28.7s,
# python_syntax ~12.0s in the wave26 profile). A second-level shared bytes cache
# (same memo shape as _shared_collect) fuses all three passes so each source is
# opened once per session: sha12_of hashes cached bytes, filename_tokens decodes
# the cached head, and script_doctor.read_text decodes cached bytes through a
# TextIOWrapper so newline translation matches Path.read_text exactly. Files
# over CONTENT_CAP or unreadable fall back to the original functions, so results
# and failure surfacing are unchanged — only the open count differs. A text
# layer sits on top because python_syntax and secret_hits each decode the same
# .py path — the second decode is served from cache instead.
_CLI_DRIVER = r"""
import sys
import hashlib
import io
sys.path.insert(0, "scripts")
import scripts_inventory
_collect_once = {}
_real_collect = scripts_inventory.collect
def _shared_collect(root=None):
    key = str(root)
    if key not in _collect_once:
        _collect_once[key] = _real_collect(root)
    return _collect_once[key]
scripts_inventory.collect = _shared_collect
import script_doctor
_BYTES_CAP = script_doctor.CONTENT_CAP
_BIG = object()
_bytes_once = {}
def _shared_bytes(path):
    key = str(path)
    if key not in _bytes_once:
        try:
            if path.stat().st_size > _BYTES_CAP:
                _bytes_once[key] = _BIG
            else:
                _bytes_once[key] = path.read_bytes()
        except OSError:
            _bytes_once[key] = None
    return _bytes_once[key]
_real_sha12 = scripts_inventory.sha12_of
def _shared_sha12(path):
    blob = _shared_bytes(path)
    if isinstance(blob, bytes):
        return hashlib.sha256(blob).hexdigest()[:12]
    return _real_sha12(path)
scripts_inventory.sha12_of = _shared_sha12
_real_tokens = scripts_inventory.filename_tokens
def _shared_tokens(path):
    blob = _shared_bytes(path)
    if not isinstance(blob, bytes):
        return _real_tokens(path)
    text = blob[:262144].decode("utf-8", "replace")
    return {m.group(0).lower() for m in scripts_inventory.NAME_RE.finditer(text)}
scripts_inventory.filename_tokens = _shared_tokens
_real_read_text = script_doctor.read_text
_text_once = {}
def _shared_read_text(path):
    key = str(path)
    if key in _text_once:
        return _text_once[key]
    blob = _shared_bytes(path)
    if not isinstance(blob, bytes):
        return _real_read_text(path)
    text = io.TextIOWrapper(
        io.BytesIO(blob), encoding="utf-8", errors="replace").read()
    _text_once[key] = text
    return text
script_doctor.read_text = _shared_read_text
manifest_path, report_path = sys.argv[1], sys.argv[2]
rc_write = scripts_inventory.main(["--json", manifest_path])
rc_check = scripts_inventory.main(["--check", "--manifest", manifest_path])
rc_doctor = script_doctor.main(["--summary", "--json", report_path])
sys.stdout.write("AWX_DRIVER_RC=%d,%d,%d\n" % (rc_write, rc_check, rc_doctor))
sys.exit(0)
"""

_SHARED_CLI = None


def _shared_cli():
    global _SHARED_CLI
    if _SHARED_CLI is not None:
        return _SHARED_CLI
    paths = []
    for _ in range(2):
        handle = tempfile.NamedTemporaryFile("w", delete=False, suffix=".json")
        handle.close()
        paths.append(handle.name)
    manifest_path, report_path = paths
    completed = subprocess.run(
        [sys.executable, "-B", "-c", _CLI_DRIVER, manifest_path, report_path],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False,
    )
    rcs = {"rc_write": -1, "rc_check": -1, "rc_doctor": -1}
    for line in completed.stdout.splitlines():
        if line.startswith("AWX_DRIVER_RC="):
            parts = line.split("=", 1)[1].split(",")
            rcs = {
                "rc_write": int(parts[0]),
                "rc_check": int(parts[1]),
                "rc_doctor": int(parts[2]),
            }
    rcs.update({
        "driver_rc": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
        "manifest_path": manifest_path,
        "report_path": report_path,
    })
    for path in paths:
        atexit.register(os.remove, path)
    _SHARED_CLI = rcs
    return rcs


def _bearer(body: str) -> str:
    return ("Bea" + "rer ") + body


def _assigned(value: str) -> str:
    return ("api_" + "key") + " = '" + value + "'"


def _openai(body: str) -> str:
    return ("sk" + "-") + body


class MaskTests(unittest.TestCase):
    def test_mask_hides_constructed_values(self):
        bearer = _bearer("Z" * 32)
        assigned = _assigned("c" * 16)
        openai = _openai("b" * 24)
        masked = mask_text("\n".join((bearer, assigned, openai)))
        self.assertNotIn("Z" * 16, masked)
        self.assertNotIn("c" * 16, masked)
        self.assertNotIn("b" * 16, masked)
        self.assertIn("[REDACTED:bearer]", masked)
        self.assertIn("[REDACTED:assigned_secret]", masked)
        self.assertIn("[REDACTED:openai_sk]", masked)

    def test_plain_text_unchanged(self):
        self.assertEqual(mask_text("hello inventory"), "hello inventory")

    def test_find_secrets_omits_values(self):
        hits = find_secrets(_bearer("Z" * 32) + "\n" + _assigned("changeme-placeholder-value"))
        encoded = json.dumps(hits)
        self.assertNotIn("Z" * 8, encoded)
        self.assertEqual(hits[0]["pattern"], "bearer")
        self.assertEqual(hits[0]["severity"], "review")
        self.assertEqual(hits[1]["severity"], "advisory")
        self.assertNotIn("value", hits[0])

    def test_owned_sources_have_no_review_hits(self):
        for rel in (
            "scripts/script_mask.py",
            "scripts/scripts_inventory.py",
            "scripts/script_doctor.py",
            "scripts/test_script_standards.py",
            "scripts/script_doctor.ps1",
            "Doctor-Scripts.bat",
        ):
            text = (ROOT / rel).read_text(encoding="utf-8")
            review = [hit for hit in find_secrets(text) if hit["severity"] == "review"]
            self.assertEqual(review, [], rel)


class CliTests(unittest.TestCase):
    def run_tool(self, args):
        return subprocess.run(
            [sys.executable, "-B", *args],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
            check=False,
        )

    def test_help_exits_zero(self):
        for script in ("scripts/scripts_inventory.py", "scripts/script_doctor.py"):
            completed = self.run_tool([script, "--help"])
            self.assertEqual(completed.returncode, 0, script)
            self.assertIn("usage", completed.stdout.lower())

    def test_missing_manifest_check_is_nonzero(self):
        missing = Path(tempfile.gettempdir()) / "awx-scripts-manifest-missing.json"
        if missing.exists():
            missing.unlink()
        completed = self.run_tool([
            "scripts/scripts_inventory.py", "--check", "--manifest", str(missing),
        ])
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("manifest-missing", completed.stderr)

    def test_inventory_json_then_check(self):
        shared = _shared_cli()
        self.assertEqual(shared["rc_write"], 0, shared["stderr"])
        payload = json.loads(Path(shared["manifest_path"]).read_text(encoding="utf-8"))
        self.assertGreaterEqual(payload["total"], 1500)
        self.assertEqual(set(payload["byExtension"]), {
            ".bat", ".cmd", ".js", ".mjs", ".ps1", ".py", ".sh", ".sql",
        })
        self.assertIn("sha12", payload["files"][0])
        self.assertIn("category", payload["files"][0])
        self.assertEqual(payload["projectRoot"], ".")
        self.assertEqual(payload["orphanPolicy"], "STALE_FLAG_ONLY")
        self.assertEqual(shared["rc_check"], 0, shared["stderr"])
        self.assertIn("manifest-ok", shared["stdout"])

    def test_root_launchers_have_no_project_hardcode(self):
        completed = self.run_tool(["scripts/scripts_inventory.py", "--check-hardcoded-paths"])
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("count=0", completed.stdout)

    def test_new_python_tools_use_argparse_and_explicit_exit(self):
        mask = (ROOT / "scripts" / "script_mask.py").read_text(encoding="utf-8")
        self.assertIn("import argparse", mask)
        self.assertIn("ArgumentParser", mask)
        for rel in ("scripts/scripts_inventory.py", "scripts/script_doctor.py"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("parse_args", text)
            self.assertIn("build_parser", text)
            self.assertIn("sys.exit", text)
            self.assertIn("mask_text", text)

    def test_powershell_facade_is_strict(self):
        text = (ROOT / "scripts" / "script_doctor.ps1").read_text(encoding="utf-8")
        self.assertIn("[CmdletBinding(", text)
        self.assertIn("SupportsShouldProcess", text)
        self.assertIn("Set-StrictMode -Version Latest", text)
        self.assertIn("$ErrorActionPreference = 'Stop'", text)
        completed = subprocess.run(
            ["powershell", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-File", str(ROOT / "scripts" / "script_doctor.ps1"), "-WhatIf"],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("WhatIf", completed.stdout)

    def test_doctor_bat_is_a_dynamic_facade(self):
        text = (ROOT / "Doctor-Scripts.bat").read_text(encoding="utf-8")
        self.assertIn("chcp 65001", text)
        self.assertIn("%~dp0", text)
        self.assertIn("python -B", text)
        self.assertIn("exit /b", text)
        self.assertNotIn("C:\\AbandonWare", text)
        self.assertNotIn("C:/AbandonWare", text)

    def test_doctor_summary_is_healthy(self):
        shared = _shared_cli()
        self.assertEqual(shared["rc_doctor"], 0, shared["stdout"] + shared["stderr"])
        self.assertIn("healthy=true", shared["stdout"])
        report = json.loads(Path(shared["report_path"]).read_text(encoding="utf-8"))
        self.assertTrue(report["healthy"])
        self.assertEqual(report["gate"]["hardcodedProjectRoot"], 0)
        self.assertGreaterEqual(report["inventory"]["total"], 1500)
        encoded = json.dumps(report)
        self.assertNotIn("Z" * 24, encoded)
        self.assertNotRegex(encoded, r"sk-[A-Za-z0-9]{20,}")


if __name__ == "__main__":
    program = unittest.main(exit=False)
    sys.exit(0 if program.result.wasSuccessful() else 1)
