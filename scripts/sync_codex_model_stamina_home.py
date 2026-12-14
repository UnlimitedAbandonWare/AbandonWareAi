#!/usr/bin/env python3
"""Safely synchronize non-secret Codex Desktop stamina/subagent settings into ~/.codex.

Never reads, prints, or modifies MCP/credential/auth sections or secret keys.
Creates `.bak-stamina-<stamp>` backups before updating config.toml, validates TOML
with `tomllib.loads` post-edit, and copies repo `.codex/agents/sol62_*.toml` roles.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tomllib
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_AGENTS_DIR = REPO_ROOT / ".codex" / "agents"
SOL62_AGENT_FILES = (
    "sol62_fast_scout.toml",
    "sol62_architect.toml",
    "sol62_implementer.toml",
    "sol62_deep_challenger.toml",
)
BACKUP_TAG = "stamina"
TARGET_ASTRA_EFFORT = "high"
TARGET_ASTRA_COMPACT = 180_000
TARGET_SUBAGENT_MODEL = "gpt-6.2-sol"
TARGET_SUBAGENT_EFFORT = "medium"


def _codex_home(override: str | None = None) -> Path:
    if override:
        return Path(override)
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _read_allowlisted_status(cfg_path: Path) -> dict[str, Any]:
    if not cfg_path.is_file():
        return {"exists": False}
    doc = tomllib.loads(cfg_path.read_text(encoding="utf-8-sig", errors="replace"))
    agents = doc.get("agents") if isinstance(doc.get("agents"), dict) else {}
    return {
        "exists": True,
        "model": doc.get("model"),
        "model_reasoning_effort": doc.get("model_reasoning_effort"),
        "model_auto_compact_token_limit": doc.get("model_auto_compact_token_limit"),
        "agents": {
            "max_threads": agents.get("max_threads"),
            "max_depth": agents.get("max_depth"),
            "default_subagent_model": agents.get("default_subagent_model"),
            "default_subagent_reasoning_effort": agents.get("default_subagent_reasoning_effort"),
        },
    }


def _patch_top_and_agents_toml(text: str, *, active_model: str | None) -> tuple[str, list[str]]:
    """Line-level non-secret update preserving comments, MCP tables, and unrelated keys."""
    lines = text.splitlines()
    changes: list[str] = []
    in_top = True
    in_agents = False
    has_agents_table = False
    found_sub_model = False
    found_sub_effort = False
    found_compact = False
    found_effort = False

    is_astra = bool(active_model and "astra" in active_model.lower())
    out: list[str] = []
    agents_end_idx: int | None = None

    for idx, ln in enumerate(lines):
        stripped = ln.strip()
        if stripped.startswith("[") and not stripped.startswith("[["):
            if in_agents and agents_end_idx is None:
                agents_end_idx = len(out)
            in_top = False
            in_agents = stripped == "[agents]"
            if in_agents:
                has_agents_table = True
            out.append(ln)
            continue

        if in_top:
            if is_astra and re.match(r"^\s*model_reasoning_effort\s*=", ln):
                found_effort = True
                new_ln = re.sub(r'=\s*"[^"]*"', f'= "{TARGET_ASTRA_EFFORT}"', ln, count=1)
                if new_ln != ln:
                    changes.append(f'model_reasoning_effort -> "{TARGET_ASTRA_EFFORT}"')
                out.append(new_ln)
                continue
            if re.match(r"^\s*model_auto_compact_token_limit\s*=", ln):
                found_compact = True
                if is_astra:
                    new_ln = re.sub(r"=\s*\d+", f"= {TARGET_ASTRA_COMPACT}", ln, count=1)
                    if new_ln != ln:
                        changes.append(f"model_auto_compact_token_limit -> {TARGET_ASTRA_COMPACT}")
                    out.append(new_ln)
                else:
                    out.append(ln)
                continue

        if in_agents:
            if re.match(r"^\s*default_subagent_model\s*=", ln):
                found_sub_model = True
                new_ln = re.sub(r'=\s*"[^"]*"', f'= "{TARGET_SUBAGENT_MODEL}"', ln, count=1)
                if new_ln != ln:
                    changes.append(f'agents.default_subagent_model -> "{TARGET_SUBAGENT_MODEL}"')
                out.append(new_ln)
                continue
            if re.match(r"^\s*default_subagent_reasoning_effort\s*=", ln):
                found_sub_effort = True
                new_ln = re.sub(r'=\s*"[^"]*"', f'= "{TARGET_SUBAGENT_EFFORT}"', ln, count=1)
                if new_ln != ln:
                    changes.append(f'agents.default_subagent_reasoning_effort -> "{TARGET_SUBAGENT_EFFORT}"')
                out.append(new_ln)
                continue

        out.append(ln)

    if in_agents and agents_end_idx is None:
        agents_end_idx = len(out)

    # Insert missing keys cleanly without disturbing other tables
    if is_astra and not found_compact:
        ins_at = 0
        for i, ln in enumerate(out):
            if ln.strip().startswith("["):
                ins_at = i
                break
            ins_at = i + 1
        out.insert(ins_at, f"model_auto_compact_token_limit = {TARGET_ASTRA_COMPACT}")
        changes.append(f"inserted model_auto_compact_token_limit = {TARGET_ASTRA_COMPACT}")
        if agents_end_idx is not None and ins_at <= agents_end_idx:
            agents_end_idx += 1

    if has_agents_table and agents_end_idx is not None:
        inserts = []
        if not found_sub_model:
            inserts.append(f'default_subagent_model = "{TARGET_SUBAGENT_MODEL}"')
            changes.append(f'inserted agents.default_subagent_model = "{TARGET_SUBAGENT_MODEL}"')
        if not found_sub_effort:
            inserts.append(f'default_subagent_reasoning_effort = "{TARGET_SUBAGENT_EFFORT}"')
            changes.append(f'inserted agents.default_subagent_reasoning_effort = "{TARGET_SUBAGENT_EFFORT}"')
        for offset, item in enumerate(inserts):
            out.insert(agents_end_idx + offset, item)
    elif not has_agents_table:
        out.extend([
            "",
            "[agents]",
            f'default_subagent_model = "{TARGET_SUBAGENT_MODEL}"',
            f'default_subagent_reasoning_effort = "{TARGET_SUBAGENT_EFFORT}"',
        ])
        changes.append("added [agents] table with subagent defaults")

    return "\n".join(out) + "\n", changes


def cmd_status(home: Path) -> int:
    cfg = home / "config.toml"
    agents_dir = home / "agents"
    present_sol62 = [name for name in SOL62_AGENT_FILES if (agents_dir / name).is_file()]
    out = {
        "ok": True,
        "codexHome": str(home),
        "config": _read_allowlisted_status(cfg),
        "sol62AgentsPresent": present_sol62,
        "sol62AgentsMissing": [n for n in SOL62_AGENT_FILES if n not in present_sol62],
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_apply(home: Path, *, repo_agents_dir: Path = REPO_AGENTS_DIR) -> int:
    home.mkdir(parents=True, exist_ok=True)
    cfg = home / "config.toml"
    stamp = _stamp()
    changes: list[str] = []
    backup_name = None

    if cfg.is_file():
        raw_text = cfg.read_text(encoding="utf-8-sig", errors="replace")
        pre_doc = tomllib.loads(raw_text)
        active_model = str(pre_doc.get("model") or "") or None
        new_text, changes = _patch_top_and_agents_toml(raw_text, active_model=active_model)
        # Validate patched TOML before writing
        tomllib.loads(new_text)
        if changes:
            bak = cfg.with_name(f"{cfg.name}.bak-{BACKUP_TAG}-{stamp}")
            shutil.copy2(cfg, bak)
            backup_name = bak.name
            cfg.write_text(new_text, encoding="utf-8")
            tomllib.loads(cfg.read_text(encoding="utf-8-sig"))

    agents_dir = home / "agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for name in SOL62_AGENT_FILES:
        src = repo_agents_dir / name
        dst = agents_dir / name
        if src.is_file():
            src_bytes = src.read_bytes()
            if not dst.is_file() or dst.read_bytes() != src_bytes:
                shutil.copy2(src, dst)
                copied.append(name)

    print(json.dumps({
        "ok": True,
        "action": "apply",
        "backup": backup_name,
        "configChanges": changes,
        "agentsCopied": copied,
        "after": _read_allowlisted_status(cfg),
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_restore(home: Path) -> int:
    cfg = home / "config.toml"
    baks = sorted(home.glob(f"config.toml.bak-{BACKUP_TAG}-*"), reverse=True)
    if not baks:
        print(json.dumps({"ok": False, "reason": "no_stamina_backup_found"}, ensure_ascii=False))
        return 1
    shutil.copy2(baks[0], cfg)
    print(json.dumps({"ok": True, "action": "restore", "restoredFrom": baks[0].name}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Sync non-secret Codex model stamina defaults to ~/.codex")
    ap.add_argument("command", choices=("status", "apply", "restore"))
    ap.add_argument("--codex-home", default=None)
    ns = ap.parse_args(argv)
    home = _codex_home(ns.codex_home)
    if ns.command == "status":
        return cmd_status(home)
    if ns.command == "apply":
        return cmd_apply(home)
    return cmd_restore(home)


if __name__ == "__main__":
    raise SystemExit(main())
