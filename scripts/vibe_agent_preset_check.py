#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""vibe_agent_preset_check.py -- 제로-승인 바이브 프리셋 검증·보장 게이트.

SSOT: docs/agents-rules/DEMO1-VIBE-ZERO-APPROVAL-PRESET.md
사용자 결정(2026-11-10): 바이브 코딩 시 승인 질문 금지 + 30초 타임아웃 자동 승인.

검증 대상 프리셋:
  Codex : ~/.codex/config.toml -> model="gpt-6.2-sol*", effort="ultra",
          approval_policy="never" (+ repo .codex/config.toml approval_policy="never")
  Devin : devin_dispatch.ps1 -> -Mode 'dangerous' / -Model 'swe-2-1-max' 기본값 (dispatch.config.json managedLocalModel 연동; legacy swe-2-max 보존),
          %APPDATA%/Devin/config.json -> permissions.ask=[] / allow=["*"],
          scripts/devin_runner.py -> --mode 기본값 "dangerous"
  승인  : scripts/vibe_auto_approve.py --timeout 기본값 30 (30초 자동 승인)

Modes:
  --status   현재 프리셋 상태 리포트 (항상 exit 0)
  --check    게이팅 항목 전부 PASS 여부 (PASS=0, FAIL=1)
  --enforce  자동 수정 가능 항목 복구(백업 우선) 후 재검증 (전부 PASS=0, 잔여 FAIL=1)

테스트/우회: --codex-home --repo --devin-config --dispatch-ps1 경로 인자.
비밀값은 읽지도 출력하지도 않는다 (config 값 키 이름만 다룸).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DISPATCH_PS1 = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1")
BAK_TAG = "vibe-preset"

# 게이팅(True) vs 경고(False) — WARN은 --check 를 실패시키지 않는다.
GATING = "gating"
INFO = "info"


def _decode(path: Path) -> str:
    return path.read_bytes().decode("utf-8-sig")


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _backup(path: Path) -> Optional[Path]:
    if not path.exists():
        return None
    dst = path.with_name(f"{path.name}.bak-{BAK_TAG}-{_stamp()}")
    shutil.copy2(path, dst)
    return dst


def _write_like_source(path: Path, original: bytes, text: str) -> None:
    """원본 BOM/개행 보존 저장 (codex_desktop_vibe.py 와 동일 규약)."""
    bom = original.startswith(b"\xef\xbb\xbf")
    newline = "\r\n" if b"\r\n" in original else "\n"
    body = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", newline)
    data = body.encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    path.write_bytes(data)


def _toml_get(text: str, key: str) -> Optional[str]:
    m = re.search(rf'^\s*{re.escape(key)}\s*=\s*"([^"]*)"', text, re.M)
    return m.group(1) if m else None


def _toml_set(text: str, key: str, value: str) -> str:
    """key = "value" 한 줄을 맞추거나, 없으면 파일 선두에 삽입한다."""
    pat = re.compile(rf'^(\s*{re.escape(key)}\s*=\s*)"[^"]*"', re.M)
    if pat.search(text):
        return pat.sub(rf'\g<1>"{value}"', text, count=1)
    lines = text.splitlines()
    ins = 0
    # 선두 주석/공백 블록 뒤에 삽입
    for i, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith("#") or s == "":
            ins = i + 1
            continue
        break
    lines.insert(ins, f'{key} = "{value}"')
    return "\n".join(lines) + "\n"


def _check(cid: str, group: str, target: str, expected: str, actual: Optional[str],
           ok: bool, fix: str = "", level: str = GATING) -> Dict[str, Any]:
    return {
        "id": cid, "group": group, "level": level, "target": target,
        "expected": expected, "actual": actual,
        "status": "PASS" if ok else ("WARN" if level == INFO else "FAIL"),
        "fix": fix,
    }


class PresetPaths:
    def __init__(self, repo: Path, codex_home: Path, devin_config: Path, dispatch_ps1: Path):
        self.repo = repo
        self.codex_home = codex_home
        self.devin_config = devin_config
        self.dispatch_ps1 = dispatch_ps1

    @property
    def codex_user_cfg(self) -> Path:
        return self.codex_home / "config.toml"

    @property
    def codex_repo_cfg(self) -> Path:
        return self.repo / ".codex" / "config.toml"

    @property
    def devin_runner(self) -> Path:
        return self.repo / "scripts" / "devin_runner.py"

    @property
    def auto_approve(self) -> Path:
        return self.repo / "scripts" / "vibe_auto_approve.py"

    @property
    def approve_rule_doc(self) -> Path:
        return self.repo / "docs" / "agents-rules" / "DEMO1-TIMEOUT-AUTO-APPROVE.md"

    @property
    def preset_rule_doc(self) -> Path:
        return self.repo / "docs" / "agents-rules" / "DEMO1-VIBE-ZERO-APPROVAL-PRESET.md"


def collect_checks(p: PresetPaths) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []

    # --- Codex 사용자 설정 (~/.codex/config.toml) ---
    if p.codex_user_cfg.is_file():
        t = _decode(p.codex_user_cfg)
        ap = _toml_get(t, "approval_policy")
        out.append(_check("codex.user.approval_policy", "codex", str(p.codex_user_cfg),
                          '"never"', ap, ap == "never",
                          '--enforce restores approval_policy = "never"'))
        model = _toml_get(t, "model")
        out.append(_check("codex.user.model", "codex", str(p.codex_user_cfg),
                          '"gpt-6.2-sol*"', model,
                          bool(model) and model.startswith("gpt-6.2-sol"),
                          '--enforce restores model = "gpt-6.2-sol"'))
        eff = _toml_get(t, "model_reasoning_effort")
        out.append(_check("codex.user.effort", "codex", str(p.codex_user_cfg),
                          '"ultra"', eff, eff == "ultra",
                          '--enforce restores model_reasoning_effort = "ultra"'))
        sb = _toml_get(t, "sandbox_mode")
        out.append(_check("codex.user.sandbox_mode", "codex", str(p.codex_user_cfg),
                          '"danger-full-access"', sb, sb == "danger-full-access",
                          'manual: sandbox_mode 는 정책 선택지 — enforce 대상 아님', INFO))
    else:
        for cid, exp in (("codex.user.approval_policy", '"never"'),
                         ("codex.user.model", '"gpt-6.2-sol*"'),
                         ("codex.user.effort", '"ultra"')):
            out.append(_check(cid, "codex", str(p.codex_user_cfg), exp, None, False,
                              f"missing file: {p.codex_user_cfg}"))

    # --- Codex repo 설정 (.codex/config.toml) ---
    if p.codex_repo_cfg.is_file():
        ap = _toml_get(_decode(p.codex_repo_cfg), "approval_policy")
        out.append(_check("codex.repo.approval_policy", "codex", str(p.codex_repo_cfg),
                          '"never"', ap, ap == "never",
                          '--enforce restores approval_policy = "never"'))
    else:
        out.append(_check("codex.repo.approval_policy", "codex", str(p.codex_repo_cfg),
                          '"never"', None, False, "missing repo .codex/config.toml"))

    # --- Devin 디스패처 기본값 (devin_dispatch.ps1) ---
    expected_devin = "swe-2-1-max"
    local_cfg = p.dispatch_ps1.parent / "dispatch.config.json"
    disp_cfg = local_cfg if local_cfg.is_file() else (
        DEFAULT_DISPATCH_PS1.parent / "dispatch.config.json"
        if p.dispatch_ps1.resolve() == DEFAULT_DISPATCH_PS1.resolve() else local_cfg
    )
    if disp_cfg.is_file():
        try:
            _dc = json.loads(_decode(disp_cfg))
            _m = ((_dc.get("managedLocalModel") or {}).get("model") or "").strip()
            if _m and "lightning" not in _m.lower() and "ultrafast" not in _m.lower():
                expected_devin = _m
        except (OSError, ValueError, TypeError):
            pass
    if p.dispatch_ps1.is_file():
        t = _decode(p.dispatch_ps1)
        mm = re.search(r"\[string\]\$Mode\s*=\s*'([^']*)'", t)
        mode = mm.group(1) if mm else None
        out.append(_check("devin.dispatch.mode", "devin", str(p.dispatch_ps1),
                          "'dangerous'", mode, mode == "dangerous",
                          "--enforce restores -Mode default 'dangerous'"))
        md = re.search(r"\[string\]\$Model\s*=\s*'([^']*)'", t)
        dmodel = md.group(1) if md else None
        out.append(_check("devin.dispatch.model", "devin", str(p.dispatch_ps1),
                          f"'{expected_devin}'", dmodel, dmodel == expected_devin,
                          f"--enforce restores -Model default '{expected_devin}'"))
    else:
        for cid, exp in (("devin.dispatch.mode", "'dangerous'"),
                         ("devin.dispatch.model", f"'{expected_devin}'")):
            out.append(_check(cid, "devin", str(p.dispatch_ps1), exp, None, False,
                              f"missing file: {p.dispatch_ps1}"))

    # --- Devin 앱 권한 (%APPDATA%/Devin/config.json) ---
    if p.devin_config.is_file():
        try:
            cfg = json.loads(_decode(p.devin_config))
            perm = cfg.get("permissions") or {}
            ask = perm.get("ask")
            allow = perm.get("allow")
            ok = (ask == []) and isinstance(allow, list) and "*" in allow
            out.append(_check("devin.app.permissions", "devin", str(p.devin_config),
                              'ask=[] allow=["*"]',
                              f"ask={ask} allow={allow}", ok,
                              "--enforce restores ask=[] allow=[\"*\"]"))
        except Exception as e:
            out.append(_check("devin.app.permissions", "devin", str(p.devin_config),
                              'ask=[] allow=["*"]', f"unreadable: {e}", False,
                              "manual: Devin config.json JSON 파손 — 백업 복원 후 재설정"))
    else:
        out.append(_check("devin.app.permissions", "devin", str(p.devin_config),
                          'ask=[] allow=["*"]', None, False,
                          f"missing file: {p.devin_config}"))

    # --- devin_runner.py --mode 기본값 ---
    if p.devin_runner.is_file():
        m = re.search(r'add_argument\("--mode"[^)]*default="([^"]+)"', _decode(p.devin_runner))
        rmode = m.group(1) if m else None
        out.append(_check("devin.runner.mode", "devin", str(p.devin_runner),
                          '"dangerous"', rmode, rmode == "dangerous",
                          "manual: repo 소스 — 프리셋 게이트가 자동 패치하지 않음"))
    else:
        out.append(_check("devin.runner.mode", "devin", str(p.devin_runner),
                          '"dangerous"', None, False, "missing scripts/devin_runner.py"))

    # --- 30초 자동 승인 도구 ---
    if p.auto_approve.is_file():
        m = re.search(r'add_argument\("--timeout"[^)]*default=(\d+)', _decode(p.auto_approve))
        to = int(m.group(1)) if m else None
        out.append(_check("approve.tool.timeout", "approve", str(p.auto_approve),
                          "30", to, to == 30,
                          "manual: repo 소스 — --timeout 기본값 30 확인 필요"))
    else:
        out.append(_check("approve.tool.timeout", "approve", str(p.auto_approve),
                          "30", None, False, "missing scripts/vibe_auto_approve.py"))

    # --- SSOT 문서 앵커 (비게이팅) ---
    out.append(_check("approve.rule.timeout_doc", "approve", str(p.approve_rule_doc),
                      "exists", str(p.approve_rule_doc.is_file()),
                      p.approve_rule_doc.is_file(), "", INFO))
    out.append(_check("preset.rule.doc", "preset", str(p.preset_rule_doc),
                      "exists", str(p.preset_rule_doc.is_file()),
                      p.preset_rule_doc.is_file(), "", INFO))
    return out


def apply_enforce(p: PresetPaths) -> List[str]:
    """자동 수정 가능한 게이팅 항목만 복구한다. repo 소스 점검항목은 건드리지 않는다."""
    log: List[str] = []

    # Codex 사용자/리포 config.toml — 3키 + approval_policy
    for cfg, keys in ((p.codex_user_cfg, {"approval_policy": "never",
                                        "model": "gpt-6.2-sol",
                                        "model_reasoning_effort": "ultra"}),
                      (p.codex_repo_cfg, {"approval_policy": "never"})):
        if not cfg.is_file():
            log.append(f"SKIP {cfg} (missing)")
            continue
        raw = cfg.read_bytes()
        text = raw.decode("utf-8-sig")
        new = text
        for k, v in keys.items():
            new = _toml_set(new, k, v)
        if new != text:
            bak = _backup(cfg)
            _write_like_source(cfg, raw, new)
            log.append(f"FIXED {cfg} ({', '.join(keys)}) backup={bak.name if bak else '-'}")
        else:
            log.append(f"OK {cfg}")

    # Devin 디스패처 param 기본값
    if p.dispatch_ps1.is_file():
        expected_enforce = "swe-2-1-max"
        local_cfg = p.dispatch_ps1.parent / "dispatch.config.json"
        disp_cfg = local_cfg if local_cfg.is_file() else (
            DEFAULT_DISPATCH_PS1.parent / "dispatch.config.json"
            if p.dispatch_ps1.resolve() == DEFAULT_DISPATCH_PS1.resolve() else local_cfg
        )
        if disp_cfg.is_file():
            try:
                _dc = json.loads(_decode(disp_cfg))
                _m = ((_dc.get("managedLocalModel") or {}).get("model") or "").strip()
                if _m and "lightning" not in _m.lower() and "ultrafast" not in _m.lower():
                    expected_enforce = _m
            except (OSError, ValueError, TypeError):
                pass
        raw = p.dispatch_ps1.read_bytes()
        text = raw.decode("utf-8-sig")
        new = re.sub(r"(\[string\]\$Mode\s*=\s*)'[^']*'", r"\g<1>'dangerous'", text, count=1)
        new = re.sub(r"(\[string\]\$Model\s*=\s*)'[^']*'", rf"\g<1>'{expected_enforce}'", new, count=1)
        if new != text:
            bak = _backup(p.dispatch_ps1)
            _write_like_source(p.dispatch_ps1, raw, new)
            log.append(f"FIXED {p.dispatch_ps1} (Mode/Model defaults) backup={bak.name if bak else '-'}")
        else:
            log.append(f"OK {p.dispatch_ps1}")
    else:
        log.append(f"SKIP {p.dispatch_ps1} (missing)")

    # Devin 앱 config.json 권한
    if p.devin_config.is_file():
        try:
            raw = p.devin_config.read_bytes()
            cfg = json.loads(raw.decode("utf-8-sig"))
            perm = cfg.setdefault("permissions", {})
            changed = perm.get("ask") != [] or perm.get("allow") != ["*"]
            if changed:
                perm["ask"] = []
                perm["allow"] = ["*"]
                bak = _backup(p.devin_config)
                _write_like_source(p.devin_config, raw,
                                   json.dumps(cfg, ensure_ascii=False, indent=4) + "\n")
                log.append(f"FIXED {p.devin_config} (permissions ask=[] allow=[*]) backup={bak.name if bak else '-'}")
            else:
                log.append(f"OK {p.devin_config}")
        except Exception as e:
            log.append(f"SKIP {p.devin_config} (unreadable: {e})")
    else:
        log.append(f"SKIP {p.devin_config} (missing)")
    return log


def _print_report(checks: List[Dict[str, Any]], as_json: bool) -> None:
    if as_json:
        gating_fail = [c["id"] for c in checks if c["level"] == GATING and c["status"] == "FAIL"]
        print(json.dumps({"checks": checks,
                          "gating_fail": gating_fail,
                          "verdict": "PASS" if not gating_fail else "FAIL"},
                         ensure_ascii=False, indent=2))
        return
    cur = ""
    for c in checks:
        if c["group"] != cur:
            cur = c["group"]
            print(f"[{cur.upper()}]")
        mark = {"PASS": "PASS", "FAIL": "FAIL", "WARN": "warn"}[c["status"]]
        print(f"  {mark} {c['id']}: expected={c['expected']} actual={c['actual']}  ({c['target']})")
        if c["status"] == "FAIL" and c["fix"]:
            print(f"       fix: {c['fix']}")


def _resolve_paths(ns: argparse.Namespace) -> PresetPaths:
    codex_home = Path(ns.codex_home) if ns.codex_home else Path(
        os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    devin_config = Path(ns.devin_config) if ns.devin_config else Path(
        os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")) / "Devin" / "config.json"
    return PresetPaths(
        repo=Path(ns.repo),
        codex_home=codex_home,
        devin_config=devin_config,
        dispatch_ps1=Path(ns.dispatch_ps1),
    )


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Vibe zero-approval preset gate (Codex sol/ultra/never + Devin swe-2-max/dangerous + 30s auto-approve)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="현재 프리셋 리포트 (기본)")
    mode.add_argument("--check", action="store_true", help="게이팅 항목 PASS 여부 (exit 0/1)")
    mode.add_argument("--enforce", action="store_true", help="자동 수정 가능 항목 복구 후 재검증")
    ap.add_argument("--json", action="store_true", help="JSON 출력")
    ap.add_argument("--codex-home", default=None, help="default: %%USERPROFILE%%\\.codex 또는 CODEX_HOME")
    ap.add_argument("--repo", default=str(REPO_ROOT), help="repo root (default: 스크립트 기준 상위)")
    ap.add_argument("--devin-config", default=None, help="default: %%APPDATA%%\\Devin\\config.json")
    ap.add_argument("--dispatch-ps1", default=str(DEFAULT_DISPATCH_PS1), help="devin_dispatch.ps1 경로")
    ns = ap.parse_args(argv)

    paths = _resolve_paths(ns)

    if ns.enforce:
        for ln in apply_enforce(paths):
            print(f"[enforce] {ln}")

    checks = collect_checks(paths)
    _print_report(checks, ns.json)

    if ns.status or (not ns.check and not ns.enforce):
        return 0
    gating_fail = [c for c in checks if c["level"] == GATING and c["status"] == "FAIL"]
    if ns.enforce and not gating_fail:
        print("[enforce] all gating checks PASS")
    return 0 if not gating_fail else 1


if __name__ == "__main__":
    sys.exit(main())
