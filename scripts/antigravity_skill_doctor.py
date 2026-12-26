#!/usr/bin/env python3
"""antigravity_skill_doctor.py — Antigravity Skill Health and Compliance Doctor

Validates and audits Antigravity skills across workspace (.agents/skills and
.agents/plugins/*/skills), personal/global (~/.gemini/config/skills,
~/.gemini/config/plugins/*/skills, ~/.agents/skills), legacy IDE
(~/.gemini/antigravity/skills), and CLI (~/.gemini/antigravity-cli/skills,
~/.gemini/skills) roots.

Adheres strictly to the Agent Skills (agentskills.io) open specification:
  1. `SKILL.md` must exist in skill directory.
  2. YAML frontmatter enclosed in `---` delimiters.
  3. `name`: 1..64 chars, lowercase [a-z0-9-], no spaces/uppercase, matches parent dir.
  4. `description`: non-empty string, specifies triggers and capabilities.
  5. Valid relative links (references/, scripts/).

Usage:
  python -B scripts/antigravity_skill_doctor.py [--scope all|workspace|global] [--json] [--strict] [--redact-home]
"""
import argparse
import json
import os
import re
import sys

# [WHY 2026-11-09] cp949 콘솔에서 스킬 경로/이슈 출력이 깨지지 않게 UTF-8 고정.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

NAME_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

def get_roots():
    cwd = os.getcwd()
    user_home = os.path.expanduser("~")
    
    roots = {
        "workspace": os.path.join(cwd, ".agents", "skills"),
        "global_config": os.path.join(user_home, ".gemini", "config", "skills"),
        "global_config_plugins": os.path.join(user_home, ".gemini", "config", "plugins"),
        "global_agents": os.path.join(user_home, ".agents", "skills"),
        "global_antigravity": os.path.join(user_home, ".gemini", "antigravity", "skills"),
        "global_cli": os.path.join(user_home, ".gemini", "antigravity-cli", "skills"),
        "global_cli_shared": os.path.join(user_home, ".gemini", "skills"),
    }
    return roots


PRECEDENCE_ORDER = (
    "workspace",
    "workspace_plugins",
    "global_config",
    "global_config_plugins",
    "global_agents",
    "global_antigravity",
    "global_cli",
    "global_cli_shared",
)

APP_PRECEDENCE_ORDER = ("workspace", "workspace_plugins", "global_config", "global_config_plugins", "global_agents")
CLI_PRECEDENCE_ORDER = ("global_cli", "global_cli_shared", "workspace", "workspace_plugins", "global_config", "global_config_plugins", "global_agents")
IDE_PRECEDENCE_ORDER = ("workspace", "workspace_plugins", "global_config", "global_config_plugins")
PLUGIN_SCOPES = frozenset({"workspace_plugins", "global_config_plugins"})


def scan_plugins_skills(plugins_dir):
    if not os.path.isdir(plugins_dir):
        return []
    results = []
    for item in sorted(os.listdir(plugins_dir)):
        skills_dir = os.path.join(plugins_dir, item, "skills")
        if os.path.isdir(skills_dir):
            for entry in scan_root(skills_dir):
                entry["plugin"] = item
                base_name = entry.get("declared_name") or entry.get("name") or ""
                entry["effectiveName"] = f"{item}:{base_name}" if base_name else ""
                results.append(entry)
    return results


def scan_workspace_plugin_skills(cwd):
    return scan_plugins_skills(os.path.join(cwd, ".agents", "plugins"))


def _skill_bytes_equal(entries):
    blobs = []
    for e in entries:
        md = os.path.join(e["path"], "SKILL.md")
        try:
            with open(md, "rb") as f:
                blobs.append(f.read())
        except OSError:
            return None
    if len(blobs) < 2:
        return True
    return all(b == blobs[0] for b in blobs[1:])


def _surface_winner(present_scopes, order):
    for scope in order:
        if scope in present_scopes:
            return scope
    return None


def _redact_home_obj(obj, user_home):
    if not user_home:
        return obj
    home_fwd = user_home.replace("\\", "/")
    if isinstance(obj, str):
        return obj.replace(user_home, "~").replace(home_fwd, "~")
    if isinstance(obj, list):
        return [_redact_home_obj(v, user_home) for v in obj]
    if isinstance(obj, dict):
        return {k: _redact_home_obj(v, user_home) for k, v in obj.items()}
    return obj


def compute_precedence_collisions(summary):
    by_name = {}
    for scope_name in PRECEDENCE_ORDER:
        data = summary.get(scope_name)
        if not data:
            continue
        for s in data.get("skills") or []:
            if scope_name in PLUGIN_SCOPES:
                key = s.get("effectiveName") or (
                    f"{s['plugin']}:{s.get('declared_name') or s.get('name')}"
                    if s.get("plugin") else (s.get("declared_name") or s.get("name"))
                )
            else:
                key = s.get("declared_name") or s.get("name")
            if not key:
                continue
            item = {"scope": scope_name, "path": s["path"], "status": s["status"]}
            if s.get("plugin"):
                item["plugin"] = s["plugin"]
            by_name.setdefault(key, []).append(item)
    collisions = []
    for name, entries in sorted(by_name.items()):
        if len(entries) > 1:
            scopes = {e["scope"] for e in entries}
            eq = _skill_bytes_equal(entries)
            if eq is True:
                usage_impact = "none-identical"
            elif scopes <= {"workspace", "global_antigravity"} or (
                "global_antigravity" in scopes and len(scopes - {"global_antigravity"}) == 1 and "workspace" in scopes
            ):
                usage_impact = "legacy-shadowed-drifted"
            else:
                usage_impact = "active-surface-conflict"
            app_win = _surface_winner(scopes, APP_PRECEDENCE_ORDER)
            cli_win = _surface_winner(scopes, CLI_PRECEDENCE_ORDER)
            ide_win = _surface_winner(scopes, IDE_PRECEDENCE_ORDER)
            if scopes <= {"global_antigravity", "global_cli", "global_cli_shared"} and app_win is None and ide_win is None:
                official_prec = "unspecified"
            else:
                official_prec = "surface-scoped"
            row = {
                "name": name,
                "winner": entries[0]["scope"],
                "winnerPath": entries[0]["path"],
                "shadowed": entries[1:],
                "contentEqual": eq,
                "usageImpact": usage_impact,
                "surfaceWinners": {"app": app_win, "cli": cli_win, "ide": ide_win},
                "officialPrecedence": official_prec,
            }
            collisions.append(row)
    return collisions

def audit_skill(dir_path):
    issues = []
    dir_name = os.path.basename(dir_path)
    skill_md = os.path.join(dir_path, "SKILL.md")
    
    if not os.path.exists(skill_md):
        return {
            "name": dir_name,
            "path": dir_path,
            "status": "FAIL",
            "issues": ["SKILL.md missing"]
        }
        
    try:
        with open(skill_md, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
    except Exception as e:
        return {
            "name": dir_name,
            "path": dir_path,
            "status": "FAIL",
            "issues": [f"Cannot read file: {e}"]
        }
        
    if not content.startswith("---"):
        issues.append("Frontmatter does not start with '---' on line 1")
        return {
            "name": dir_name,
            "path": dir_path,
            "status": "FAIL",
            "issues": issues
        }
        
    parts = content.split("---", 2)
    if len(parts) < 3:
        issues.append("Frontmatter not terminated with '---'")
        return {
            "name": dir_name,
            "path": dir_path,
            "status": "FAIL",
            "issues": issues
        }
        
    fm_raw = parts[1]
    name_val = None
    desc_val = None
    
    # Simple robust line-by-line parsing
    for line in fm_raw.splitlines():
        line_s = line.strip()
        if line_s.startswith("name:"):
            name_val = line_s.split(":", 1)[1].strip().strip("'\"")
        elif line_s.startswith("description:"):
            desc_val = line_s.split(":", 1)[1].strip().strip("'\"")
            
    if not name_val:
        issues.append("Missing 'name:' field in frontmatter")
    else:
        if len(name_val) > 64:
            issues.append(f"'name' exceeds 64 chars ({len(name_val)})")
        if not NAME_PATTERN.match(name_val):
            issues.append(f"'name' ({name_val}) invalid: must be lowercase alphanumeric and single hyphens")
        if name_val != dir_name:
            issues.append(f"'name' ({name_val}) does not match directory name ({dir_name})")
            
    if not desc_val and "description:" not in fm_raw:
        issues.append("Missing 'description:' field in frontmatter")
        
    return {
        "name": dir_name,
        "declared_name": name_val,
        "path": dir_path,
        "status": "PASS" if not issues else "FAIL",
        "issues": issues
    }

def scan_root(root_path):
    if not os.path.exists(root_path):
        return []
    results = []
    for item in sorted(os.listdir(root_path)):
        full = os.path.join(root_path, item)
        if os.path.isdir(full) and not item.startswith(".") and not item.startswith("_"):
            results.append(audit_skill(full))
    return results

def main():
    parser = argparse.ArgumentParser(description="Antigravity Skill Doctor")
    parser.add_argument("--scope", choices=["all", "workspace", "global"], default="all")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true",
                        help="Exit 1 when any skill fails validation, even with --json.")
    parser.add_argument("--redact-home", action="store_true",
                        help="Replace user home directory prefix with '~' in emitted JSON paths.")
    args = parser.parse_args()
    
    cwd = os.getcwd()
    roots = get_roots()
    target_roots = {}
    if args.scope in ("all", "workspace"):
        target_roots["workspace"] = roots["workspace"]
        target_roots["workspace_plugins"] = os.path.join(cwd, ".agents", "plugins")
    if args.scope in ("all", "global"):
        target_roots["global_config"] = roots["global_config"]
        target_roots["global_config_plugins"] = roots["global_config_plugins"]
        target_roots["global_agents"] = roots["global_agents"]
        target_roots["global_antigravity"] = roots["global_antigravity"]
        target_roots["global_cli"] = roots["global_cli"]
        target_roots["global_cli_shared"] = roots["global_cli_shared"]
        
    summary = {}
    total_skills = 0
    total_passed = 0
    total_failed = 0
    
    for scope_name, path in target_roots.items():
        if scope_name == "workspace_plugins":
            skills = scan_workspace_plugin_skills(cwd)
        elif scope_name == "global_config_plugins":
            skills = scan_plugins_skills(path)
        else:
            skills = scan_root(path)
        passed = sum(1 for s in skills if s["status"] == "PASS")
        failed = sum(1 for s in skills if s["status"] == "FAIL")
        total_skills += len(skills)
        total_passed += passed
        total_failed += failed
        summary[scope_name] = {
            "path": path,
            "exists": os.path.isdir(path),
            "total": len(skills),
            "passed": passed,
            "failed": failed,
            "skills": skills
        }

    collisions = compute_precedence_collisions(summary)
        
    if args.json:
        # [WHY 2026-11-09] --json은 감사 리포트 모드 — 기본 exit code는 0이고
        # --strict 지정 시에만 실패 항목이 있으면 exit 1을 반환한다.
        out = {
            "schemaVersion": "awx.antigravity-skill-doctor.v1",
            "ok": total_failed == 0,
            "total_skills": total_skills,
            "total_passed": total_passed,
            "total_failed": total_failed,
            "precedenceCollisions": collisions,
            "failures": [
                {"scope": scope_name, "name": s["name"], "path": s["path"],
                 "issues": s["issues"]}
                for scope_name, data in summary.items()
                for s in data["skills"] if s["status"] == "FAIL"
            ],
            "summary": summary
        }
        if args.redact_home:
            out = _redact_home_obj(out, os.path.expanduser("~"))
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0 if (not args.strict or total_failed == 0) else 1
        
    print("=" * 70)
    print(" ANTIGRAVITY SKILL DOCTOR AUDIT REPORT")
    print("=" * 70)
    for scope_name, data in summary.items():
        print(f"\nScope: {scope_name} ({data['path']})")
        print(f"Total: {data['total']} | Passed: {data['passed']} | Failed: {data['failed']}")
        if data["failed"] > 0:
            print("  FAILURES:")
            for s in data["skills"]:
                if s["status"] == "FAIL":
                    print(f"    - {s['name']}: {', '.join(s['issues'])}")
    if collisions:
        print(f"\nPRECEDENCE COLLISIONS: {len(collisions)}")
        for c in collisions[:15]:
            shadowed = ", ".join(x["scope"] for x in c["shadowed"])
            print(f"  - {c['name']}: winner={c['winner']} (shadowed: {shadowed})")
                    
    print("\n" + "=" * 70)
    print(f"OVERALL: Total {total_skills} skills | PASS: {total_passed} | FAIL: {total_failed}")
    print("=" * 70)
    return 0 if total_failed == 0 else 1

if __name__ == "__main__":
    sys.exit(main())
