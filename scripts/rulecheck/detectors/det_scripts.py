"""Detect executable Git writes, permission flags, and auth-status retry loops.

Python command arguments use AST literals; fixture data and comments are inert.
"""
from __future__ import annotations

import ast
import re

from core import Finding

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


def detect(changes):
    findings = []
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
