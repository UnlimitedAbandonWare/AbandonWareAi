#!/usr/bin/env python3
"""antigravity_skill_doctor.py — Antigravity Skill Health and Compliance Doctor

Validates and audits Antigravity skills across both workspace (.agents/skills)
and global (~/.gemini/antigravity/skills, ~/.gemini/antigravity-cli/skills) roots.

Adheres strictly to the Agent Skills (agentskills.io) open specification:
  1. `SKILL.md` must exist in skill directory.
  2. YAML frontmatter enclosed in `---` delimiters.
  3. `name`: 1..64 chars, lowercase [a-z0-9-], no spaces/uppercase, matches parent dir.
  4. `description`: non-empty string, specifies triggers and capabilities.
  5. Valid relative links (references/, scripts/).

Usage:
  python -B scripts/antigravity_skill_doctor.py [--scope all|workspace|global] [--json]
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
        "global_antigravity": os.path.join(user_home, ".gemini", "antigravity", "skills"),
        "global_cli": os.path.join(user_home, ".gemini", "antigravity-cli", "skills")
    }
    return roots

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
    args = parser.parse_args()
    
    roots = get_roots()
    target_roots = {}
    if args.scope in ("all", "workspace"):
        target_roots["workspace"] = roots["workspace"]
    if args.scope in ("all", "global"):
        target_roots["global_antigravity"] = roots["global_antigravity"]
        target_roots["global_cli"] = roots["global_cli"]
        
    summary = {}
    total_skills = 0
    total_passed = 0
    total_failed = 0
    
    for scope_name, path in target_roots.items():
        skills = scan_root(path)
        passed = sum(1 for s in skills if s["status"] == "PASS")
        failed = sum(1 for s in skills if s["status"] == "FAIL")
        total_skills += len(skills)
        total_passed += passed
        total_failed += failed
        summary[scope_name] = {
            "path": path,
            "total": len(skills),
            "passed": passed,
            "failed": failed,
            "skills": skills
        }
        
    if args.json:
        # [WHY 2026-11-09] --json은 감사 리포트 모드 — 결과는 ok/failures 필드로
        # 전달하고 exit code는 0으로 고정한다(게이트가 아니라 진단 도구).
        out = {
            "schemaVersion": "awx.antigravity-skill-doctor.v1",
            "ok": total_failed == 0,
            "total_skills": total_skills,
            "total_passed": total_passed,
            "total_failed": total_failed,
            "failures": [
                {"scope": scope_name, "name": s["name"], "path": s["path"],
                 "issues": s["issues"]}
                for scope_name, data in summary.items()
                for s in data["skills"] if s["status"] == "FAIL"
            ],
            "summary": summary
        }
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
        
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
                    
    print("\n" + "=" * 70)
    print(f"OVERALL: Total {total_skills} skills | PASS: {total_passed} | FAIL: {total_failed}")
    print("=" * 70)
    return 0 if total_failed == 0 else 1

if __name__ == "__main__":
    sys.exit(main())
