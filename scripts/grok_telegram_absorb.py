#!/usr/bin/env python3
r"""grok_telegram_absorb.py - Absorbs GrokBot skills, memory, and persona into grok-telegram bridge.

Installs GrokBot assets and verifies the existing workspace:
1. C:\Users\nninn\grokbot-tools\grok-telegram\work\.agents\skills (30 skills)
2. Existing shared profile, journal and facts are verified in work\memory.
   The archive's memory directory is never copied by sync.
3. C:\Users\nninn\grokbot-tools\grok-telegram\work\AGENTS.md (GrokBot persona & UAW conductor rules)
4. C:\Users\nninn\.grok\skills (global Grok CLI skills)
5. C:\Users\nninn\.grok\rules\uaw-grokbot.md (global rule)

Usage:
  python -B scripts/grok_telegram_absorb.py sync
  python -B scripts/grok_telegram_absorb.py verify
  python -B scripts/grok_telegram_absorb.py handoff --task "<exact checkpoint task>"
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

SOURCE_ROOT = Path(r"C:\Users\nninn\grokbot-tools\session-absorb-20261111\source")
WORK_DIR = Path(r"C:\Users\nninn\grokbot-tools\grok-telegram\work")
GLOBAL_GROK = Path.home() / ".grok"


def portable_handoff(task: str) -> dict:
    """Read only the requested task from the current, unexpired account context."""
    import grokbot_account_hub as hub
    from memsync import LockBusy

    unavailable = {"status": "unavailable", "reason": "no_matching_current_task"}
    if not task or hub.redact(task) != task:
        return unavailable
    try:
        with hub.Lock(str(hub.lane_dir() / "account_hub.lock"), wait=1):
            if not hub.state_path().is_file():
                return unavailable
            state = hub.load_state()
            active = [sid for sid in hub.SLOT_IDS
                      if isinstance(state["slots"].get(sid), dict)
                      and state["slots"][sid].get("active") is True]
            if len(active) != 1 or not hub._stored_tag(state["slots"][active[0]]):
                return unavailable
            checkpoint, source = hub._previous_context(state, active[0])
    except (LockBusy, OSError, TypeError):
        return unavailable
    if checkpoint.get("task") != task or not hub._live_context(checkpoint):
        return unavailable
    return {"status": "ready", "task": task, "expires_at": checkpoint["expires_at"],
            "source": source, "authority_transferred": False}


def sync_grokbot_to_telegram() -> dict:
    result = {"status": "ok", "skills_copied": 0, "memory_copied": 0, "rules_installed": 0}
    if not SOURCE_ROOT.is_dir():
        return {"status": "error", "message": f"SOURCE_ROOT not found: {SOURCE_ROOT}"}

    # 1. Target directories
    work_skills = WORK_DIR / ".agents" / "skills"
    work_bots = WORK_DIR / "bots"
    global_skills = GLOBAL_GROK / "skills"
    global_rules = GLOBAL_GROK / "rules"

    work_skills.mkdir(parents=True, exist_ok=True)
    work_bots.mkdir(parents=True, exist_ok=True)
    global_skills.mkdir(parents=True, exist_ok=True)
    global_rules.mkdir(parents=True, exist_ok=True)

    # 2. Copy skills
    src_skills = SOURCE_ROOT / "skills"
    if src_skills.is_dir():
        for skill_dir in src_skills.iterdir():
            if skill_dir.is_dir():
                dest1 = work_skills / skill_dir.name
                dest2 = global_skills / skill_dir.name
                shutil.copytree(skill_dir, dest1, dirs_exist_ok=True)
                shutil.copytree(skill_dir, dest2, dirs_exist_ok=True)
                result["skills_copied"] += 1

    # 3. Copy bots roster. Session context is read through portable_handoff().
    src_bots = SOURCE_ROOT / "bots"
    if src_bots.is_dir():
        for bot_file in src_bots.iterdir():
            if bot_file.is_file():
                shutil.copy2(bot_file, work_bots / bot_file.name)

    # 5. Check work AGENTS.md
    agents_md = WORK_DIR / "AGENTS.md"
    if not agents_md.is_file():
        # fallback create basic
        agents_md.write_text(
            "# GrokBot Telegram SSOT\n\n- Role: UAW Conductor\n- Tone: Polite Korean, conclusion first\n",
            encoding="utf-8"
        )

    # 6. Global Grok rule
    global_rule = global_rules / "uaw-grokbot.md"
    if not global_rule.is_file():
        global_rule.write_text(
            "# Grok CLI Global Operating Rule: GrokBot Persona\n- Tone: Polite Korean, conclusion first\n",
            encoding="utf-8"
        )
    result["rules_installed"] += 1

    # 7. Vibe-coding permission grant (project .grok/config.toml inside the
    # bounded work dir). allow rules auto-approve matching tools before the
    # prompt-policy step; folder trust still gates them. Keep in sync with
    # scripts/grok_telegram_vibe.py PERMISSION_TOML.
    perm_cfg = WORK_DIR / ".grok" / "config.toml"
    if not perm_cfg.is_file() or "[permission]" not in perm_cfg.read_text(encoding="utf-8"):
        try:
            import grok_telegram_vibe
            grant = grok_telegram_vibe.PERMISSION_TOML
        except ImportError:
            grant = "[permission]\nallow = [\n  \"Read\",\n  \"Grep\",\n  \"Edit\",\n  \"Write\",\n  \"Bash\",\n]\n"
        if perm_cfg.is_file():
            merged = perm_cfg.read_text(encoding="utf-8").rstrip() + "\n\n" + grant
            perm_cfg.write_text(merged, encoding="utf-8")
        else:
            perm_cfg.parent.mkdir(parents=True, exist_ok=True)
            perm_cfg.write_text(grant, encoding="utf-8")
        result["permission_config_installed"] = 1

    return result


def verify_absorption() -> dict:
    report = {
        "work_agents_md": (WORK_DIR / "AGENTS.md").is_file(),
        "work_skills_count": len(list((WORK_DIR / ".agents" / "skills").iterdir())) if (WORK_DIR / ".agents" / "skills").is_dir() else 0,
        "work_memory_count": len(list((WORK_DIR / "memory").iterdir())) if (WORK_DIR / "memory").is_dir() else 0,
        "global_skills_count": len(list((GLOBAL_GROK / "skills").iterdir())) if (GLOBAL_GROK / "skills").is_dir() else 0,
        "global_rule": (GLOBAL_GROK / "rules" / "uaw-grokbot.md").is_file(),
    }
    report["work_permission_config"] = (
        (WORK_DIR / ".grok" / "config.toml").is_file()
        and "[permission]" in (WORK_DIR / ".grok" / "config.toml").read_text(encoding="utf-8")
    )
    report["all_pass"] = (
        report["work_agents_md"]
        and report["work_skills_count"] >= 25
        and report["work_memory_count"] >= 3
        and report["global_skills_count"] >= 25
        and report["global_rule"]
        and report["work_permission_config"]
    )
    return report


def main():
    parser = argparse.ArgumentParser(description="GrokBot skill & memory absorption")
    parser.add_argument("action", choices=["sync", "verify", "handoff"], default="verify", nargs="?")
    parser.add_argument("--task", help="exact curated checkpoint task for handoff")
    args = parser.parse_args()
    if (args.action == "handoff") != (args.task is not None):
        parser.error("--task is required for handoff and unavailable for other actions")

    if args.action == "sync":
        res = sync_grokbot_to_telegram()
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.action == "verify":
        res = verify_absorption()
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        res = portable_handoff(args.task)
        print(json.dumps(res, ensure_ascii=True))
        return 0 if res["status"] == "ready" else 3


if __name__ == "__main__":
    raise SystemExit(main())
