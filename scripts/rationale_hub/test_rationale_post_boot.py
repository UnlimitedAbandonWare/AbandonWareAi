#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Post-boot rationale hub regression tests (mocked; no GitHub or network writes)."""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HUB_DIR = Path(__file__).resolve().parent
ROOT = HUB_DIR.parents[1]
sys.path.insert(0, str(HUB_DIR))

import rat_cli as cli  # noqa: E402


class RationalePostBootTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_store = cli.core.STORE
        cli.core.STORE = Path(self.tmp.name) / "store"
        cli.core.store_dirs()

    def tearDown(self):
        cli.core.STORE = self.old_store
        self.tmp.cleanup()

    @staticmethod
    def oversize_body() -> str:
        return "START\n" + ("a" * 35000) + "\nMIDDLE\n" + ("b" * 35000) + "\nEND"

    def pending_path(self, item_id: str) -> Path:
        return cli.core.STORE / "issues" / "pending" / f"{item_id}.json"

    def write_pending(self, item: dict) -> Path:
        path = self.pending_path(item["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(item, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return path

    def test_bound_issue_body_is_limited_and_points_to_full_local_copy(self):
        body = self.oversize_body()
        bounded, info = cli._bound_issue_body(body, "ISS-TEST")

        self.assertLessEqual(len(bounded), cli.ISSUE_BODY_LIMIT)
        self.assertIn("[TRUNCATED:", bounded)
        self.assertIn("Full redacted local copy:", bounded)
        self.assertTrue(bounded.startswith("START\n"))
        self.assertTrue(bounded.endswith("\nEND"))
        self.assertTrue(info["body_truncated"])
        self.assertEqual(info["body_original_chars"], len(body))
        artifact = Path(info["body_full_path"])
        self.assertTrue(artifact.is_file())
        self.assertEqual(artifact.read_text(encoding="utf-8"), body)

    def test_flush_normalizes_legacy_oversize_queue_before_mocked_flush(self):
        body = self.oversize_body()
        item = {
            "schema": cli.core.SCHEMA,
            "id": "ISS-LEGACY",
            "kind": "issue",
            "key": "daily-2026-12-03",
            "title": "legacy",
            "body": body,
            "labels": [],
            "record": "hourly-test",
            "created": "2026-12-03T00:00:00+09:00",
            "redacted": [],
            "repo": "example/repo",
        }
        path = self.write_pending(item)
        seen_lengths = []

        def fake_flush():
            queued = json.loads(path.read_text(encoding="utf-8"))
            seen_lengths.append(len(queued["body"]))
            return {"flushed": 0, "results": []}

        with mock.patch.object(cli.core, "flush_issues", fake_flush):
            result = cli._flush_issues_bounded()

        self.assertEqual(seen_lengths, [len(json.loads(path.read_text(encoding="utf-8"))["body"])])
        self.assertLessEqual(seen_lengths[0], cli.ISSUE_BODY_LIMIT)
        self.assertEqual(result["normalized_bodies"], 1)
        updated = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(updated["body_truncated"])
        self.assertIn("[TRUNCATED:", updated["body"])
        self.assertTrue(Path(updated["body_full_path"]).is_file())
        self.assertEqual(cli._normalize_pending_issue_bodies()["changed"], 0)

    def test_enqueue_issue_bounded_writes_only_bounded_body(self):
        item = cli._enqueue_issue_bounded("title", self.oversize_body(), [], key="daily-2026-12-03")
        queued = json.loads(self.pending_path(item["id"]).read_text(encoding="utf-8"))

        self.assertLessEqual(len(queued["body"]), cli.ISSUE_BODY_LIMIT)
        self.assertIn("[TRUNCATED:", queued["body"])
        self.assertTrue(queued["body_truncated"])
        self.assertTrue(Path(queued["body_full_path"]).is_file())

    def test_stored_full_body_reads_only_truncated_store_artifact(self):
        inside_dir = cli.core.STORE / "issues" / "truncated"
        inside_dir.mkdir(parents=True, exist_ok=True)
        inside = inside_dir / "inside.full.md"
        inside.write_text("inside full body", encoding="utf-8")
        outside = Path(self.tmp.name) / "outside.full.md"
        outside.write_text("outside full body", encoding="utf-8")

        inside_item = {"body": "bounded", "body_truncated": True, "body_full_path": str(inside)}
        outside_item = {"body": "bounded", "body_truncated": True, "body_full_path": str(outside)}
        self.assertEqual(cli._stored_full_body(inside_item), "inside full body")
        self.assertEqual(cli._stored_full_body(outside_item), "bounded")

    def test_run_hourly_prefers_hermes_python_and_repo_working_directory(self):
        src = (HUB_DIR / "run_hourly.ps1").read_text(encoding="utf-8")

        self.assertIn("hermes\\hermes-agent\\venv\\Scripts\\python.exe", src)
        self.assertIn("Set-Location -LiteralPath $root", src)
        self.assertLess(src.index("$hermesPy"), src.index("Get-Command python"))
        self.assertLess(src.index("Set-Location -LiteralPath $root"), src.index("& $py -B"))

    def run_probe_only(self, definitions: str, port: int = 53991) -> subprocess.CompletedProcess:
        script = str(HUB_DIR / "run_hub.ps1").replace("'", "''")
        command = definitions + f"\n& '{script}' -ProbeOnly -Port {port}\n"
        encoded = base64.b64encode(command.encode("utf-16le")).decode("ascii")
        return subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )

    def test_hub_probe_only_healthy_exit_zero_with_mocked_healthz(self):
        definitions = """
function Invoke-WebRequest {
  [CmdletBinding()] param([switch]$UseBasicParsing, [int]$TimeoutSec, [string]$Uri)
  [pscustomobject]@{ StatusCode = 200; Content = '{"ok":true}' }
}
"""
        result = self.run_probe_only(definitions)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("healthy", result.stdout)

    def test_hub_probe_only_owned_hub_process_exit_zero_without_network(self):
        definitions = r"""
function Invoke-WebRequest {
  [CmdletBinding()] param([switch]$UseBasicParsing, [int]$TimeoutSec, [string]$Uri)
  throw 'offline in test'
}
function Get-NetTCPConnection {
  [CmdletBinding()] param([int]$LocalPort, [string]$State)
  [pscustomobject]@{ OwningProcess = 4321 }
}
function Get-CimInstance {
  [CmdletBinding()] param([string]$ClassName, [string]$Filter)
  [pscustomobject]@{ Name = 'python.exe'; CommandLine = 'python -B C:/repo/scripts/rationale_hub/hub_server.py' }
}
"""
        result = self.run_probe_only(definitions)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("overlap", result.stdout)
        self.assertIn("4321", result.stdout)


if __name__ == "__main__":
    unittest.main()
