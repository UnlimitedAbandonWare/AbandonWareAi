"""Detect executable Git writes, permission flags, and auth-status retry loops.

Python command arguments use AST literals; fixture data and comments are inert.
"""
from __future__ import annotations

import ast
import os
from pathlib import Path
import re

from collection import git_read, safe_path
from core import Finding, ROOT
from scripts import demo1_vibe_skill_router as router

WRITES = {"add", "commit", "push", "pull", "fetch", "merge", "rebase", "reset", "checkout",
          "restore", "stash", "clean", "cherry-pick", "revert", "tag", "init"}
UNSAFE_FLAGS = {"--dangerously-skip-permissions", "--dangerously-bypass-approvals-and-sandbox",
                "--skip-permissions", "--dangerous", "danger-full-access"}


def _commands(cf):
    if cf.path.endswith(".py"):
        try:
            tree = ast.parse(cf.new_text or "")
        except SyntaxError:
            return
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or not call.args:
                continue
            func = ast.unparse(call.func)
            if func not in ("subprocess.run", "subprocess.Popen", "subprocess.call",
                            "subprocess.check_call", "subprocess.check_output", "os.system", "os.popen"):
                continue
            try:
                args = ast.literal_eval(call.args[0])
            except (ValueError, TypeError):
                continue
            if isinstance(args, str):
                yield call.lineno, args
            elif isinstance(args, (list, tuple)) and all(isinstance(x, str) for x in args):
                yield call.lineno, " ".join(args)
        return
    for line, raw in cf.added_lines.items():
        text = raw.strip()
        if not text or text.startswith(("#", "//", "::")) or re.match(r"(?i)^rem\s", text):
            continue
        yield line, text


def _retry_lines(cf):
    if cf.path.endswith(".py"):
        try:
            tree = ast.parse(cf.new_text or "")
        except SyntaxError:
            return
        for loop in ast.walk(tree):
            if not isinstance(loop, (ast.For, ast.While, ast.AsyncFor)):
                continue
            for node in ast.walk(loop):
                if not isinstance(node, ast.If):
                    continue
                test = ast.unparse(node.test)
                if not re.search(r"\b(?:401|403|429)\b", test):
                    continue
                if not re.search(r"(?:status|code|response)", test, re.I):
                    continue
                # Only a retry in the matching branch is forbidden; break/return are safe.
                if any(isinstance(child, ast.Continue) for branch in node.body for child in ast.walk(branch)):
                    yield node.lineno
        return
    text = cf.new_text or ""
    if re.search(r"(?i)\b(?:while|foreach|for)\b", text):
        lines = text.splitlines()
        for n, line in enumerate(lines, 1):
            if re.search(r"\b(?:401|403|429)\b", line) and re.search(r"(?i)\bcontinue\b", "\n".join(lines[n-1:n+4])):
                yield n


def _routed_skills(index):
    def slots(section, entry):
        for slot in ("primary_skill", "optional_skill"):
            name = (entry or {}).get(slot)
            if isinstance(name, str) and name:
                yield (section, slot), name

    yield from slots("fallback", index.get("fallback"))
    for intent in index.get("intents") or []:
        if isinstance(intent, dict):
            yield from slots(intent.get("intent"), intent)
    tiers = index.get("auto_promote") or {}
    for tier in ("tier1_tactical", "tier2_strategic"):
        yield from slots(tier, tiers.get(tier))
    for name in tiers.get("invariant_guards") or []:
        if isinstance(name, str) and name:
            yield ("guards", name), name


def _broken_skill_paths(root, index_text, overlay):
    index = router.parse_index(index_text) if index_text else {}
    cache = {}

    def read_skill(name):
        if not router.skill_name_valid(name):
            return None
        path = f"{router.SKILLS_DIR}/{name}/SKILL.md"
        if path not in cache:
            if path in overlay:
                cache[path] = overlay[path]
            else:
                try:
                    safe, _ = safe_path(root, path)
                    cache[path] = (root / safe).read_text(encoding="utf-8-sig") if safe else None
                except (OSError, UnicodeError):
                    cache[path] = None
        return cache[path]

    def redirect(name):
        body = read_skill(name)
        if body is None:
            return None
        return router._frontmatter_redirect(root, name, content=body.encode("utf-8"))

    missing = {}
    for slot, name in _routed_skills(index):
        hops = {}
        end = router._follow_redirects(root, name, hops, read_redirect=redirect)
        if read_skill(end) is None:
            missing[(slot, name, end)] = {f"{router.SKILLS_DIR}/{item}/SKILL.md" for item in (*hops, end)}
    return missing


def _active_skill_findings(changes):
    root = Path(os.environ.get("RULECHECK_ROOT", ROOT))
    index_change = None
    skills = {}
    for cf in changes:
        path = cf.path.replace("\\", "/")
        if path == router.DEFAULT_INDEX:
            index_change = cf
        elif re.fullmatch(r"\.agents/skills/[^/]+/SKILL\.md", path):
            skills[path] = cf
    if index_change is None and not skills:
        return []
    try:
        if index_change is not None:
            previous = index_change.old_text
            if previous is None and (root / ".git").exists():
                previous = git_read(root, ["show", f"HEAD:{router.DEFAULT_INDEX}"])
            current = index_change.new_text
        else:
            safe, _ = safe_path(root, router.DEFAULT_INDEX)
            if not safe or not (root / safe).is_file():
                return []
            previous = current = (root / safe).read_text(encoding="utf-8-sig")
        before = _broken_skill_paths(root, previous, {path: cf.old_text for path, cf in skills.items()})
        after = _broken_skill_paths(root, current, {path: cf.new_text for path, cf in skills.items()})
    except (OSError, ValueError, TypeError, AttributeError):
        return [Finding("AGENT-ACTIVE-SKILL-PATH", "BLOCK", router.DEFAULT_INDEX, 0,
                        "Active skill references could not be validated.")]
    findings = []
    for reference in sorted(after.keys() - before.keys(), key=str):
        touched = sorted(after[reference] & skills.keys())
        if index_change is not None or touched:
            path = touched[0] if touched else router.DEFAULT_INDEX
            findings.append(Finding("AGENT-ACTIVE-SKILL-PATH", "BLOCK", path, 0,
                                    f"An active route has no readable SKILL.md for {reference[-1]}."))
    if index_change is not None and previous and not current:
        findings.append(Finding("AGENT-ACTIVE-SKILL-PATH", "BLOCK", router.DEFAULT_INDEX, 0,
                                "The active skill routing index was removed."))
    return findings


def detect(changes):
    findings = _active_skill_findings(changes)
    for cf in changes:
        path = cf.path.replace("\\", "/")
        if (not path.lower().endswith((".py", ".ps1", ".bat", ".cmd", ".sh")) or
                "/tests/" in path or path.rsplit("/", 1)[-1].startswith("test_")):
            continue
        for line, command in _commands(cf):
            if line not in cf.added_lines:
                continue
            # Match actual commands (including PowerShell call operator), not echoed strings.
            match = re.match(r"(?i)^\s*(?:&\s*)?(?:git(?:\.exe)?)\s+([\w-]+)\b", command)
            if match and match[1].lower() in WRITES and path != "scripts/agent_git_vibe_commit.py":
                findings.append(Finding("GIT-NO-DESTRUCTIVE-OPS", "BLOCK", path, line,
                                        "Git write command outside the canonical commit entry point."))
            if re.match(r"(?i)^\s*(?:&\s*)?(?:codex|devin|claude)(?:\.exe)?\b", command):
                if any(flag in command.split() for flag in UNSAFE_FLAGS):
                    findings.append(Finding("AGENT-NO-PERMISSION-BYPASS", "BLOCK", path, line,
                                            "Agent command requests a forbidden permission mode."))
        for line in _retry_lines(cf):
            if line in cf.added_lines:
                findings.append(Finding("AGENT-NO-401-RETRY", "BLOCK", path, line,
                                        "Retry branch includes a 401/403/429 status."))
    return findings
