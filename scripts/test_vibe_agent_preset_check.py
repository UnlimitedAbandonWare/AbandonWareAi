#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_vibe_agent_preset_check.py -- vibe_agent_preset_check 단위 테스트 (temp fixtures).

실행: python -B scripts/test_vibe_agent_preset_check.py  (exit 0 = PASS)
"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "vibe_agent_preset_check", Path(__file__).with_name("vibe_agent_preset_check.py"))
vpc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(vpc)

GOOD_CODEX_CFG = (
    'model = "gpt-6.2-sol"\n'
    'approval_policy = "never"\n'
    'model_reasoning_effort = "ultra"\n'
    'sandbox_mode = "danger-full-access"\n'
)

BAD_CODEX_CFG = (
    'model = "gpt-5.6-luna"\n'
    'approval_policy = "on-request"\n'
    'model_reasoning_effort = "high"\n'
    'sandbox_mode = "workspace-write"\n'
)

GOOD_DISPATCH = (
    "param(\n"
    "  [string]$Brief = '',\n"
    "  [ValidateSet('auto','accept-edits','smart','dangerous')][string]$Mode = 'dangerous',\n"
    "  [string]$Model = 'swe-2-1-max'\n"
    ")\n"
)

BAD_DISPATCH = GOOD_DISPATCH.replace("'dangerous'", "'accept-edits'").replace("'swe-2-1-max'", "'swe-1.5'")

GOOD_RUNNER = 'p_dispatch.add_argument("--mode", default="dangerous", help="x")\n'
BAD_RUNNER = 'p_dispatch.add_argument("--mode", default="accept-edits", help="x")\n'

GOOD_APPROVE = 'p_req.add_argument("--timeout", type=int, default=30, help="x")\n'
BAD_APPROVE = 'p_req.add_argument("--timeout", type=int, default=120, help="x")\n'


def make_repo(root: Path, good: bool = True) -> Path:
    repo = root / "repo"
    (repo / ".codex").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    (repo / ".codex" / "config.toml").write_text('approval_policy = "never"\n', encoding="utf-8")
    (repo / "scripts" / "devin_runner.py").write_text(
        GOOD_RUNNER if good else BAD_RUNNER, encoding="utf-8")
    (repo / "scripts" / "vibe_auto_approve.py").write_text(
        GOOD_APPROVE if good else BAD_APPROVE, encoding="utf-8")
    return repo


def make_all(root: Path, good: bool = True) -> dict:
    codex_home = root / "codex_home"
    codex_home.mkdir()
    (codex_home / "config.toml").write_text(
        GOOD_CODEX_CFG if good else BAD_CODEX_CFG, encoding="utf-8")
    devin_cfg = root / "Devin" / "config.json"
    devin_cfg.parent.mkdir(parents=True)
    devin_cfg.write_text(json.dumps(
        {"permissions": {"ask": [] if good else ["bash"], "allow": ["*"]}},
        ensure_ascii=False), encoding="utf-8")
    dispatch = root / "devin_dispatch.ps1"
    dispatch.write_text(GOOD_DISPATCH if good else BAD_DISPATCH, encoding="utf-8")
    repo = make_repo(root / "r", good)
    return {"codex_home": codex_home, "devin_config": devin_cfg,
            "dispatch_ps1": dispatch, "repo": repo}


def run_cli(fx: dict, *args: str) -> int:
    argv = ["--codex-home", str(fx["codex_home"]), "--repo", str(fx["repo"]),
            "--devin-config", str(fx["devin_config"]),
            "--dispatch-ps1", str(fx["dispatch_ps1"])]
    return vpc.main(list(args) + argv)


def paths_of(fx: dict) -> "vpc.PresetPaths":
    return vpc.PresetPaths(repo=fx["repo"], codex_home=fx["codex_home"],
                           devin_config=fx["devin_config"], dispatch_ps1=fx["dispatch_ps1"])


class PresetCheckTest(unittest.TestCase):
    def test_check_passes_on_good_fixtures(self):
        with tempfile.TemporaryDirectory() as td:
            fx = make_all(Path(td), good=True)
            self.assertEqual(run_cli(fx, "--check"), 0)

    def test_check_fails_on_bad_fixtures(self):
        with tempfile.TemporaryDirectory() as td:
            fx = make_all(Path(td), good=False)
            self.assertEqual(run_cli(fx, "--check"), 1)
            fails = {c["id"] for c in vpc.collect_checks(paths_of(fx))
                     if c["status"] == "FAIL"}
            for cid in ("codex.user.approval_policy", "codex.user.model",
                        "codex.user.effort", "devin.dispatch.mode",
                        "devin.dispatch.model", "devin.app.permissions",
                        "devin.runner.mode", "approve.tool.timeout"):
                self.assertIn(cid, fails, cid)

    def test_status_always_zero(self):
        with tempfile.TemporaryDirectory() as td:
            fx = make_all(Path(td), good=False)
            self.assertEqual(run_cli(fx, "--status"), 0)
            self.assertEqual(run_cli(fx, "--status", "--json"), 0)

    def test_enforce_repairs_and_rechecks(self):
        with tempfile.TemporaryDirectory() as td:
            fx = make_all(Path(td), good=False)
            self.assertEqual(run_cli(fx, "--enforce"), 1)  # repo 소스 2건은 수동
            cfg = (fx["codex_home"] / "config.toml").read_text(encoding="utf-8")
            self.assertIn('approval_policy = "never"', cfg)
            self.assertIn('model = "gpt-6.2-sol"', cfg)
            self.assertIn('model_reasoning_effort = "ultra"', cfg)
            disp = fx["dispatch_ps1"].read_text(encoding="utf-8")
            self.assertIn("$Mode = 'dangerous'", disp)
            self.assertIn("$Model = 'swe-2-1-max'", disp)
            perm = json.loads(fx["devin_config"].read_text(encoding="utf-8"))["permissions"]
            self.assertEqual(perm["ask"], [])
            self.assertEqual(perm["allow"], ["*"])
            # 백업 생성 확인
            self.assertTrue(list(fx["codex_home"].glob("config.toml.bak-vibe-preset-*")))
            self.assertTrue(list(fx["dispatch_ps1"].parent.glob("devin_dispatch.ps1.bak-vibe-preset-*")))
            # repo 소스 FAIL 은 enforce 대상이 아니라 그대로
            fails = {c["id"] for c in vpc.collect_checks(paths_of(fx))
                     if c["status"] == "FAIL"}
            self.assertEqual(fails, {"devin.runner.mode", "approve.tool.timeout"})

    def test_sibling_dispatch_config_preserves_legacy_switchback_model(self):
        with tempfile.TemporaryDirectory() as td:
            fx = make_all(Path(td), good=True)
            (fx["dispatch_ps1"].parent / "dispatch.config.json").write_text(
                json.dumps({"managedLocalModel": {"model": "swe-2-max"}}), encoding="utf-8"
            )
            self.assertEqual(run_cli(fx, "--check"), 1)
            self.assertEqual(run_cli(fx, "--enforce"), 0)
            self.assertEqual(run_cli(fx, "--check"), 0)
            self.assertIn("$Model = 'swe-2-max'", fx["dispatch_ps1"].read_text(encoding="utf-8"))

    def test_enforce_then_check_green(self):
        with tempfile.TemporaryDirectory() as td:
            fx = make_all(Path(td), good=True)
            # 프리셋 일부만 깨뜨린다 (자동수정 가능 항목만)
            (fx["codex_home"] / "config.toml").write_text(BAD_CODEX_CFG, encoding="utf-8")
            fx["dispatch_ps1"].write_text(BAD_DISPATCH, encoding="utf-8")
            fx["devin_config"].write_text(json.dumps(
                {"permissions": {"ask": ["bash"], "allow": ["ls"]}}), encoding="utf-8")
            self.assertEqual(run_cli(fx, "--enforce"), 0)
            self.assertEqual(run_cli(fx, "--check"), 0)

    def test_missing_codex_config_fails(self):
        with tempfile.TemporaryDirectory() as td:
            fx = make_all(Path(td), good=True)
            (fx["codex_home"] / "config.toml").unlink()
            self.assertEqual(run_cli(fx, "--check"), 1)

    def test_missing_approve_tool_fails(self):
        with tempfile.TemporaryDirectory() as td:
            fx = make_all(Path(td), good=True)
            (fx["repo"] / "scripts" / "vibe_auto_approve.py").unlink()
            self.assertEqual(run_cli(fx, "--check"), 1)

    def test_toml_set_preserves_comments(self):
        text = 'approval_policy = "on-request"  # keep me\nmodel = "x"\n'
        out = vpc._toml_set(text, "approval_policy", "never")
        self.assertIn('approval_policy = "never"  # keep me', out)
        out2 = vpc._toml_set("model = \"x\"\n", "approval_policy", "never")
        self.assertIn('approval_policy = "never"', out2)
        self.assertIn('model = "x"', out2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
