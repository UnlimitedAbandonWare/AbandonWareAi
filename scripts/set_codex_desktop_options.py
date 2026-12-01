#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""set_codex_desktop_options.py -- Codex Desktop 옵션 동기화 (auto-approve).

PASTE_DEVIN_codex-desktop-auto-approve_20261110 D2:
  ~/.codex 환경을 백업 후 자동 갱신한다.
    - config.toml: approval_policy = "never"   (실행 승인 카드 구조적 차단)
    - config.toml: approvals_reviewer           (기본 preserve — 아래 주의)
    - rules/default.rules: 일반형 prompt -> allow (파괴형 변형은 forbidden 유지)
    - rules/demo1-ask-step-search.md: 메시지/질문 자동 진행(zero-question) 규칙
    - rules/vibe-zero-question.md: headless exec·process-reuse 가이드 포함 동기화

approvals_reviewer 정책 (중요):
  2026-10-18 사용자 결정 "auto-review OFF" (config.toml 주석,
  config.toml.bak-noautoreview-20261018-151511, DEMO1-SPLIT-EXEC-20261018,
  awx_codex_review_adapter.py SETTINGS, test_codex_desktop_vibe.py:76)로
  기본은 "user" 유지(preserve). 사용자의 새 명시 지시가 있을 때만
    python -B scripts/set_codex_desktop_options.py apply --reviewer auto
  로 변경한다.

구현 재사용: scripts/codex_desktop_vibe.py (백업·인코딩·규칙 완화·문서 상수).
백업 네임스페이스는 .bak-opts-* 로 분리해 `codex_desktop_vibe.py restore`와
충돌하지 않는다.

Commands:
  status   현재 옵션·규칙 상태 출력
  apply    백업 후 동기화 (idempotent)
  restore  가장 최근 .bak-opts-* 로 복원

기본 대상: %USERPROFILE%\\.codex (CODEX_HOME env 또는 --codex-home).
"""
from __future__ import annotations

import argparse
import importlib.util
import re
import shutil
import sys
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "codex_desktop_vibe", Path(__file__).with_name("codex_desktop_vibe.py"))
vibe = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(vibe)

BACKUP_TAG = "opts"
TARGETS = ("config.toml", "rules/default.rules", "rules/demo1-ask-step-search.md",
           "rules/vibe-zero-question.md")


def backup(path: Path, stamp: str, log: list[str]) -> Path | None:
    """<name>.bak-opts-<stamp> 백업 — .bak-vibe-* 네임스페이스와 분리."""
    if not path.exists():
        log.append(f"backup SKIP missing {path.name}")
        return None
    dst = path.with_name(f"{path.name}.bak-{BACKUP_TAG}-{stamp}")
    shutil.copy2(path, dst)
    log.append(f"backup {path.name} -> {dst.name}")
    return dst


def ensure_approvals_reviewer(cfg_path: Path, value: str, log: list[str]) -> bool:
    """config.toml approvals_reviewer 를 value 로 맞춘다. 변경 시 True."""
    raw = vibe._read_raw(cfg_path)
    text = vibe._decode(cfg_path, raw)
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        if re.match(r"^\s*approvals_reviewer\s*=", ln):
            new = re.sub(r'=\s*"[^"]*"', f'= "{value}"', ln, count=1)
            if new == ln:
                log.append(f'config.toml approvals_reviewer already "{value}"')
                return False
            lines[i] = new
            vibe._write_like_source(cfg_path, raw, "\n".join(lines) + "\n")
            log.append(f'config.toml approvals_reviewer -> "{value}"')
            return True
    ins = next((i for i, ln in enumerate(lines)
                if re.match(r"^\s*approval_policy\s*=", ln)), 0)
    lines.insert(ins + 1, f'approvals_reviewer = "{value}"')
    vibe._write_like_source(cfg_path, raw, "\n".join(lines) + "\n")
    log.append(f'config.toml approvals_reviewer inserted "{value}"')
    return True


def cmd_apply(home: Path, reviewer: str) -> int:
    log: list[str] = []
    stamp = vibe._stamp()
    if not home.exists():
        print(f"ERROR codex_home missing: {home}", file=sys.stderr)
        return 2
    cfg = home / "config.toml"
    rules_dir = home / "rules"
    rules_dir.mkdir(exist_ok=True)

    if cfg.exists():
        backup(cfg, stamp, log)
        vibe.ensure_approval_never(cfg, log)
        if reviewer == "preserve":
            cur = re.search(r'^\s*approvals_reviewer\s*=\s*"([^"]*)"',
                            vibe._decode(cfg), re.M)
            log.append(
                f'approvals_reviewer keep "{cur.group(1) if cur else "(unset)"}"'
                " (2026-10-18 user decision auto-review OFF; --reviewer 로 변경)")
        else:
            ensure_approvals_reviewer(cfg, reviewer, log)
    else:
        log.append("config.toml missing -> skip approval options")

    drules = rules_dir / "default.rules"
    if drules.exists():
        backup(drules, stamp, log)
    vibe.relax_default_rules(drules, log)

    ask = rules_dir / "demo1-ask-step-search.md"
    if ask.exists():
        backup(ask, stamp, log)
    vibe.write_if_changed(ask, vibe.ASK_STEP_SEARCH_MD, log)

    zq = rules_dir / "vibe-zero-question.md"
    if zq.exists():
        backup(zq, stamp, log)
    vibe.write_if_changed(zq, vibe.VIBE_ZERO_QUESTION_MD, log)

    for ln in log:
        print(ln)
    return 0


def cmd_restore(home: Path) -> int:
    restored, missing = [], []
    for rel in TARGETS:
        target = home / rel
        baks = sorted(
            target.parent.glob(target.name + f".bak-{BACKUP_TAG}-*"),
            reverse=True)
        if baks:
            shutil.copy2(baks[0], target)
            restored.append(f"{rel} <- {baks[0].name}")
        else:
            missing.append(rel)
    for ln in restored:
        print(f"restored {ln}")
    for ln in missing:
        print(f"no {BACKUP_TAG} backup for {ln}")
    return 0 if restored else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Codex Desktop option sync (auto-approve)")
    ap.add_argument("command", choices=["status", "apply", "restore"])
    ap.add_argument("--codex-home", default=None,
                    help="default: %%USERPROFILE%%\\.codex or CODEX_HOME")
    ap.add_argument("--json", action="store_true", help="status as JSON")
    ap.add_argument("--reviewer", choices=["preserve", "auto", "user"],
                    default="preserve",
                    help="approvals_reviewer handling (default: preserve — "
                         "2026-10-18 user decision auto-review OFF 유지)")
    ns = ap.parse_args(argv)
    home = vibe.codex_home(ns.codex_home)
    if ns.command == "status":
        return vibe.cmd_status(home, ns.json)
    if ns.command == "apply":
        return cmd_apply(home, ns.reviewer)
    if ns.command == "restore":
        return cmd_restore(home)
    return 2


if __name__ == "__main__":
    sys.exit(main())
