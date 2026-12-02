#!/usr/bin/env python3
"""Unit and live PS1-parity tests for headless Devin Python hooks."""

from __future__ import annotations

import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_TRIAGE = ROOT / ".codex" / "hooks" / "source_edit_triage.py"
PS_TRIAGE = ROOT / ".codex" / "hooks" / "source_edit_triage.ps1"
PY_PRE_EDIT = ROOT / "scripts" / "devin_pre_edit_guard.py"
PS_PRE_EDIT = ROOT / "scripts" / "devin_pre_edit_guard.ps1"
HOOKS_JSON = ROOT / ".devin" / "hooks.v1.json"


class TestDevinHeadlessHooks(unittest.TestCase):
    def test_hooks_config_uses_headless_python_for_migrated_hooks(self) -> None:
        cfg = json.loads(HOOKS_JSON.read_text(encoding="utf-8-sig"))
        cmds: list[str] = []
        for _event, groups in cfg.items():
            for grp in groups:
                for hook in grp.get("hooks") or []:
                    cmds.append(str(hook.get("command") or ""))
        joined = "\n".join(cmds)
        self.assertIn("source_edit_triage.py", joined)
        self.assertIn("devin_pre_edit_guard.py", joined)
        self.assertIn("agent_work_guard.py hook --root C:/AbandonWare/demo-1/demo-1/src", joined)
        self.assertNotIn("source_edit_triage.ps1", joined)
        self.assertNotIn("devin_pre_edit_guard.ps1", joined)
        self.assertNotIn("agent_work_guard.ps1", joined)

    def test_triage_and_pre_edit_match_ps1_contracts(self) -> None:
        triage_payload = json.dumps({"prompt": "fix main/java/com/example/lms/ChatService.java"}).encode("utf-8")
        p_py = subprocess.run([sys.executable, "-B", str(PY_TRIAGE)], input=triage_payload, capture_output=True, cwd=str(ROOT), timeout=15)
        p_ps = subprocess.run(["powershell", "-WindowStyle", "Hidden", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(PS_TRIAGE)], input=triage_payload, capture_output=True, cwd=str(ROOT), timeout=20)
        self.assertEqual(p_py.returncode, p_ps.returncode)
        self.assertEqual(p_py.stdout, p_ps.stdout)

        # Isolated root for lease, outside-root, create-on-existing, preimage-missing, and --file-path
        tmp = Path(tempfile.mkdtemp(prefix="devin_hook_parity_"))
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        (tmp / "main" / "java").mkdir(parents=True)
        (tmp / "main" / "java" / "Keep.java").write_text("class Keep {}", encoding="utf-8")
        (tmp / "main" / "java" / "Locked.java").write_text("class Locked {}", encoding="utf-8")
        (tmp / "__patch_drop__" / "source-edit-locks" / "foreign.lock").mkdir(parents=True)
        lease_contract = ROOT / "__patch_drop__" / "source_edit_lease_contract.ps1"
        if lease_contract.exists():
            (tmp / "__patch_drop__" / "source_edit_lease_contract.ps1").write_bytes(lease_contract.read_bytes())
        expires = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=20)).isoformat()
        (tmp / "__patch_drop__" / "source-edit-locks" / "foreign.lock" / "lease.json").write_text(
            json.dumps({"topic": "foreign", "leaseId": "b" * 32, "targetPaths": ["main/java/Locked.java"], "expiresAtUtc": expires}),
            encoding="utf-8",
        )
        env = {**os.environ, "DEVIN_PROJECT_DIR": str(tmp)}

        cases = [
            ("allow_edit", {"hook_event_name": "PreToolUse", "tool_name": "edit", "tool_input": {"file_path": "main/java/Keep.java"}}),
            ("allow_write_new", {"hook_event_name": "PreToolUse", "tool_name": "write", "tool_input": {"file_path": "main/java/BrandNew.java"}}),
            ("missing_edit", {"hook_event_name": "PreToolUse", "tool_name": "edit", "tool_input": {"file_path": "main/java/Absent.java"}}),
            ("add_existing", {"hook_event_name": "PreToolUse", "tool_name": "apply_patch", "tool_input": {"patch": "*** Begin Patch\n*** Add File: main/java/Keep.java\n+x\n*** End Patch"}}),
            ("foreign_lease", {"hook_event_name": "PreToolUse", "tool_name": "edit", "tool_input": {"file_path": "main/java/Locked.java"}}),
            ("outside_root", {"hook_event_name": "PreToolUse", "tool_name": "write", "tool_input": {"file_path": "C:/Windows/System32/drivers/etc/hosts"}}),
        ]
        for name, event in cases:
            with self.subTest(case=name):
                raw = json.dumps(event).encode("utf-8")
                py_res = subprocess.run([sys.executable, "-B", str(PY_PRE_EDIT)], input=raw, capture_output=True, cwd=str(tmp), env=env, timeout=15)
                ps_res = subprocess.run(["powershell", "-WindowStyle", "Hidden", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(PS_PRE_EDIT)], input=raw, capture_output=True, cwd=str(tmp), env=env, timeout=20)
                self.assertEqual(py_res.returncode, ps_res.returncode, f"{name}: {py_res.stderr!r} vs {ps_res.stderr!r}")
                if py_res.returncode == 2:
                    self.assertEqual(json.loads(py_res.stdout.decode("utf-8")).get("decision"), "block")

        # --file-path CLI parity
        cli_ok = subprocess.run([sys.executable, "-B", str(PY_PRE_EDIT), "--file-path", "main/java/Keep.java"], capture_output=True, cwd=str(tmp), env=env, timeout=15)
        self.assertEqual(cli_ok.returncode, 0)
        cli_block = subprocess.run([sys.executable, "-B", str(PY_PRE_EDIT), "--file-path", "main/java/Absent.java"], capture_output=True, cwd=str(tmp), env=env, timeout=15)
        self.assertEqual(cli_block.returncode, 2)

        # Canonical Codex PreToolUse apply_patch sends patch text under tool_input.command
        cmd_missing = json.dumps({
            "hook_event_name": "PreToolUse",
            "tool_name": "apply_patch",
            "tool_input": {"command": "*** Begin Patch\n*** Update File: main/java/Absent.java\n@@\n-a\n+b\n*** End Patch"},
        }).encode("utf-8")
        cmd_res = subprocess.run([sys.executable, "-B", str(PY_PRE_EDIT)], input=cmd_missing, capture_output=True, cwd=str(tmp), env=env, timeout=15)
        self.assertEqual(cmd_res.returncode, 2)
        self.assertEqual(json.loads(cmd_res.stdout.decode("utf-8")).get("decision"), "block")

        # Malformed JSON -> exit 1 + devin-pre-edit-guard-error
        bad = subprocess.run([sys.executable, "-B", str(PY_PRE_EDIT)], input=b"{bad", capture_output=True, cwd=str(tmp), env=env, timeout=15)
        self.assertEqual(bad.returncode, 1)
        self.assertIn(b"devin-pre-edit-guard-error:", bad.stderr)

    def test_headless_latency_beats_powershell(self) -> None:
        ev = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "edit", "tool_input": {"file_path": "AGENTS.md"}}).encode("utf-8")
        with tempfile.TemporaryDirectory(prefix="headless-latency-") as directory:
            root = Path(directory)
            (root / "AGENTS.md").write_text("# fixture\n", encoding="utf-8")
            env = dict(os.environ, DEVIN_PROJECT_DIR=str(root))
            t0 = time.perf_counter()
            res = subprocess.run([sys.executable, "-B", str(PY_PRE_EDIT)], input=ev,
                                 capture_output=True, cwd=root, env=env, timeout=15)
            dt_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(res.returncode, 0)
        self.assertLess(dt_ms, 500.0)


if __name__ == "__main__":
    unittest.main()
