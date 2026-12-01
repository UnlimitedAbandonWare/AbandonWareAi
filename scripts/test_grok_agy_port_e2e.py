#!/usr/bin/env python3
"""test_grok_agy_port_e2e.py — E2E audit harness for the Grok CLI <- Antigravity port (w20).

Two modes:

* Standalone self-check (default, what ``python -B -m unittest
  scripts.test_grok_agy_port_e2e`` runs): validates whatever exists so far —
  schema validators for .grok hooks / agents / commands / skills / roles /
  personas / config.toml, a live ``grok inspect --json`` discovery audit, an
  informational ``~/.grok`` install drift audit, and temp-fixture E2E
  simulations of the agy lifecycle hook and the session-intake pipeline.
  Passes cleanly even while sibling workers w01-w19 are still running.

* ``--strict-complete`` (post-integration gate, env GROK_AGY_PORT_STRICT=1):
  every w01..w20 deliverable must exist, be non-empty and pass schema
  validation; sibling worker unit tests are executed
  (``--no-worker-tests`` / GROK_AGY_PORT_NO_WORKER_TESTS=1 skips that lane);
  the ~/.grok install must be complete.

CLI:  python -B scripts/test_grok_agy_port_e2e.py [--strict-complete]
      [--no-worker-tests] [--audit] [--json] [unittest args...]
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import quote

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parents[1]
GROK_DIR = ROOT / ".grok"
HOME_GROK = Path(os.environ.get("GROK_HOME") or (Path.home() / ".grok"))
STRICT_ENV = "GROK_AGY_PORT_STRICT"
NO_WORKER_TESTS_ENV = "GROK_AGY_PORT_NO_WORKER_TESTS"
WORKER_TEST_TIMEOUT_S = int(os.environ.get("GROK_AGY_PORT_TEST_TIMEOUT", "300"))
GROK_INSPECT_TIMEOUT_S = int(os.environ.get("GROK_AGY_PORT_INSPECT_TIMEOUT", "120"))


def strict_mode() -> bool:
    return os.environ.get(STRICT_ENV) == "1"


def worker_tests_enabled() -> bool:
    return strict_mode() and os.environ.get(NO_WORKER_TESTS_ENV) != "1"


# ------------------------------------------------------------------ manifest
# 20-worker file-disjoint deliverables (SSOT:
# data/agent-handoff/grok-agy-port-20261125/state.md "Required Deliverables").
WORKER_DELIVERABLES = {
    "w01": ["scripts/grok_devin_fleet.py", "scripts/test_grok_devin_fleet.py"],
    "w02": ["scripts/grok_fanout_bridge.py", "scripts/test_grok_fanout_bridge.py"],
    "w03": ["scripts/grok_devin_supervisor_bridge.py",
            "scripts/test_grok_devin_supervisor_bridge.py"],
    "w04": ["scripts/grok_agy_intake.py", "scripts/test_grok_agy_intake.py"],
    "w05": ["scripts/grok_batch_review.py", "scripts/test_grok_batch_review.py"],
    "w06": ["scripts/grok_agy_hook.py", "scripts/test_grok_agy_hook.py",
            ".grok/hooks/agy-workflow-hooks.json"],
    "w07": [".grok/rules/00-agy-mechanism-ssot.md",
            ".grok/rules/01-agy-devin20-orchestration.md",
            ".grok/rules/02-agy-role-routing-and-gates.md"],
    "w08": [".grok/agents/agy-conductor.md", ".grok/agents/agy-directive-writer.md",
            ".grok/agents/agy-report-reviewer.md", ".grok/agents/agy-request-router.md",
            ".grok/agents/agy-light-editor.md"],
    "w09": [".grok/roles/agy-fleet-dispatcher.toml", ".grok/roles/agy-evidence-auditor.toml",
            ".grok/personas/agy-directive-architect.toml",
            ".grok/personas/agy-verdict-judge.toml",
            ".grok/personas/agy-light-doc-writer.toml"],
    "w10": [".grok/commands/devin20.md", ".grok/commands/agy-brief.md",
            ".grok/commands/agy-review.md", ".grok/commands/agy-pulse.md"],
    "w11": [".grok/skills/agy-devin20-fleet/SKILL.md",
            ".grok/skills/agy-devin-offload/SKILL.md",
            ".grok/skills/agy-devin-supervisor/SKILL.md"],
    "w12": [".grok/skills/agy-request-router/SKILL.md",
            ".grok/skills/agy-goal-intake/SKILL.md",
            ".grok/skills/agy-staged-method/SKILL.md",
            ".grok/skills/agy-selfask-auto/SKILL.md"],
    "w13": [".grok/skills/agy-directive-writer/SKILL.md",
            ".grok/skills/agy-directive-loop/SKILL.md",
            ".grok/skills/agy-report-review/SKILL.md",
            ".grok/skills/agy-light-work/SKILL.md"],
    "w14": [".grok/skills/agy-work-ledger/SKILL.md",
            ".grok/skills/agy-three-way-preflight/SKILL.md",
            ".grok/skills/agy-lease-autoflow/SKILL.md",
            ".grok/skills/agy-coop-verify/SKILL.md",
            ".grok/skills/agy-goal-complete-stop/SKILL.md"],
    "w15": [".grok/skills/agy-chat-deploy-verify/SKILL.md",
            ".grok/skills/agy-display-verify/SKILL.md",
            ".grok/skills/agy-db-and-triage/SKILL.md",
            ".grok/skills/agy-git-and-redaction-guard/SKILL.md"],
    "w16": ["scripts/grok_devin20_planner.py", "scripts/test_grok_devin20_planner.py"],
    "w17": ["scripts/agy_to_grok_bridge.py", "scripts/test_agy_to_grok_bridge.py"],
    "w18": ["scripts/grok_agy_port_install.py", "scripts/test_grok_agy_port_install.py"],
    "w19": ["docs/GROK_ANTIGRAVITY_PORT_GUIDE.md",
            "docs/agents-rules/DEMO1-GROK-CLI-AGY-MECHANISM.md"],
    "w20": ["scripts/test_grok_agy_port_e2e.py", "scripts/verify_grok_agy_port.ps1",
            ".grok/config.toml", "scripts/test_grok_config_mcp.py",
            "scripts/grok_agy_console.ps1", "scripts/test_grok_agy_console.py"],
}

# sibling worker test modules exercised by strict mode's worker-test lane
WORKER_TEST_MODULES = [
    "scripts.test_grok_devin_fleet",
    "scripts.test_grok_fanout_bridge",
    "scripts.test_grok_devin_supervisor_bridge",
    "scripts.test_grok_agy_intake",
    "scripts.test_grok_batch_review",
    "scripts.test_grok_agy_hook",
    "scripts.test_grok_devin20_planner",
    "scripts.test_agy_to_grok_bridge",
    "scripts.test_grok_agy_port_install",
    "scripts.test_grok_config_mcp",
    "scripts.test_grok_agy_console",
]

# Grok CLI 1.0.88+ native hook events (docs/user-guide/10-hooks.md);
# SubagentEnd is an accepted alias of SubagentStop.
KNOWN_HOOK_EVENTS = {
    "SessionStart", "SessionEnd", "UserPromptSubmit", "PreToolUse", "PostToolUse",
    "PostToolUseFailure", "PermissionDenied", "Stop", "StopFailure", "StopCancelled",
    "Notification", "SubagentStart", "SubagentStop", "SubagentEnd",
    "PreCompact", "PostCompact",
}

# ~/.grok install mirror (w18 spec): repo glob -> subdir under ~/.grok.
HOME_MIRROR_SPECS = [
    ("rules", ".grok/rules/0*.md", "rules"),
    ("agents", ".grok/agents/agy-*.md", "agents"),
    ("roles", ".grok/roles/agy-*.toml", "roles"),
    ("personas", ".grok/personas/agy-*.toml", "personas"),
    ("commands", ".grok/commands/*.md", "commands"),
    ("skills", ".grok/skills/agy-*/SKILL.md", "skills"),
]


def camel_to_snake(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")


def read_stable(path: Path, tries: int = 2, gap_s: float = 0.4) -> str:
    """Re-read once when the content changes mid-read (sibling worker writing)."""
    last = read_text(path)
    for _ in range(tries - 1):
        time.sleep(gap_s)
        cur = read_text(path)
        if cur == last:
            break
        last = cur
    return last


# ------------------------------------------------------------------ frontmatter
def parse_frontmatter(text: str):
    """Minimal YAML-frontmatter reader -> (fields dict, error or None).

    Handles ``key: value``, quoted scalars and folded/literal blocks
    (``key: >``, ``>-``, ``|``, ``|-``) plus a bare ``key:`` whose value is the
    indented block below it. Good enough to audit name/description presence.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, "missing opening --- frontmatter fence"
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() in ("---", "..."):
            end = i
            break
    if end is None:
        return {}, "missing closing --- frontmatter fence"
    fields = {}
    key = None
    for raw in lines[1:end]:
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", raw)
        if m and not raw.startswith((" ", "\t")):
            key, val = m.group(1), m.group(2).strip()
            if val in (">", ">-", ">+", "|", "|-", "|+"):
                fields[key] = []
            elif val == "":
                fields[key] = []
            else:
                fields[key] = val.strip("\"'")
                key = None
            continue
        if key is not None and raw.startswith((" ", "\t")):
            chunk = raw.strip()
            if isinstance(fields.get(key), list):
                fields[key].append(chunk)
            elif chunk:
                fields[key] = (str(fields.get(key) or "") + " " + chunk).strip()
    for k, v in list(fields.items()):
        if isinstance(v, list):
            fields[k] = " ".join(x for x in v if x).strip()
    return fields, None


# ------------------------------------------------------------------ validators
def validate_hook_file(path: Path) -> list:
    """Structural check of one .grok/hooks/*.json file -> list of issues."""
    issues = []
    try:
        data = json.loads(read_stable(path))
    except ValueError as err:
        return ["invalid JSON: %s" % err]
    if not isinstance(data, dict):
        return ["top level is not an object"]
    hooks = data.get("hooks")
    if not isinstance(hooks, dict) or not hooks:
        return ["missing or empty 'hooks' object"]
    for event, groups in hooks.items():
        if event not in KNOWN_HOOK_EVENTS:
            issues.append("unknown hook event %r" % event)
        if not isinstance(groups, list) or not groups:
            issues.append("event %s: matcher groups must be a non-empty list" % event)
            continue
        for gi, group in enumerate(groups):
            if not isinstance(group, dict):
                issues.append("event %s group %d: not an object" % (event, gi))
                continue
            matcher = group.get("matcher")
            if matcher is not None:
                if not isinstance(matcher, str):
                    issues.append("event %s group %d: matcher not a string" % (event, gi))
                else:
                    try:
                        re.compile(matcher)
                    except re.error as err:
                        issues.append("event %s group %d: bad matcher regex: %s" % (event, gi, err))
            handlers = group.get("hooks")
            if not isinstance(handlers, list) or not handlers:
                issues.append("event %s group %d: missing 'hooks' handler list" % (event, gi))
                continue
            for hi, h in enumerate(handlers):
                if not isinstance(h, dict):
                    issues.append("event %s group %d handler %d: not an object" % (event, gi, hi))
                    continue
                htype = h.get("type")
                if htype == "command":
                    if not isinstance(h.get("command"), str) or not h["command"].strip():
                        issues.append("event %s group %d handler %d: empty command" % (event, gi, hi))
                elif htype == "http":
                    if not isinstance(h.get("url"), str) or not h["url"].strip():
                        issues.append("event %s group %d handler %d: empty url" % (event, gi, hi))
                else:
                    issues.append("event %s group %d handler %d: unknown type %r"
                                  % (event, gi, hi, htype))
                timeout = h.get("timeout")
                if timeout is not None and (
                        not isinstance(timeout, (int, float)) or isinstance(timeout, bool)
                        or timeout <= 0):
                    issues.append("event %s group %d handler %d: bad timeout %r"
                                  % (event, gi, hi, timeout))
    return issues


def validate_agent_md(path: Path) -> list:
    issues = []
    fields, err = parse_frontmatter(read_stable(path))
    if err:
        return [err]
    for required in ("name", "description"):
        if not str(fields.get(required) or "").strip():
            issues.append("missing frontmatter %r" % required)
    name = str(fields.get("name") or "").strip()
    if name and name != path.stem:
        issues.append("frontmatter name %r != file stem %r" % (name, path.stem))
    pm = str(fields.get("permission_mode") or "").strip()
    if pm and pm not in ("default", "plan"):
        issues.append("unexpected permission_mode %r" % pm)
    if fields.get("agents_md") not in (None, "", "true", True):
        issues.append("agents_md not true")
    body = read_stable(path).split("---", 2)
    if len(body) < 3 or not body[2].strip():
        issues.append("empty agent body")
    return issues


def validate_command_md(path: Path) -> list:
    issues = []
    text = read_stable(path)
    fields, err = parse_frontmatter(text)
    if err:
        return [err]
    for required in ("name", "description"):
        if not str(fields.get(required) or "").strip():
            issues.append("missing frontmatter %r" % required)
    name = str(fields.get("name") or "").strip()
    if name and name != path.stem:
        issues.append("frontmatter name %r != file stem %r" % (name, path.stem))
    if "$ARGUMENTS" not in text and "argument-hint" not in fields:
        issues.append("no $ARGUMENTS placeholder and no argument-hint")
    return issues


def validate_skill_md(path: Path) -> list:
    issues = []
    fields, err = parse_frontmatter(read_stable(path))
    if err:
        return [err]
    for required in ("name", "description"):
        if not str(fields.get(required) or "").strip():
            issues.append("missing frontmatter %r" % required)
    name = str(fields.get("name") or "").strip()
    if name and name != path.parent.name:
        issues.append("frontmatter name %r != skill dir %r" % (name, path.parent.name))
    return issues


def _load_toml(path: Path):
    import tomllib
    return tomllib.loads(read_stable(path))


def validate_role_toml(path: Path) -> list:
    issues = []
    try:
        data = _load_toml(path)
    except Exception as err:
        return ["TOML parse error: %s" % err]
    if not isinstance(data.get("description"), str) or not data["description"].strip():
        issues.append("missing 'description'")
    cap = data.get("default_capability_mode")
    if cap is not None and cap not in ("all", "read-only"):
        issues.append("default_capability_mode %r not in {all, read-only}" % cap)
    return issues


def validate_persona_toml(path: Path) -> list:
    issues = []
    try:
        data = _load_toml(path)
    except Exception as err:
        return ["TOML parse error: %s" % err]
    for required in ("description", "instructions"):
        if not isinstance(data.get(required), str) or not data[required].strip():
            issues.append("missing %r" % required)
    for io_key in ("inputs", "outputs"):
        entries = data.get(io_key)
        if entries is None:
            continue
        if not isinstance(entries, list):
            issues.append("%s is not a list" % io_key)
            continue
        for i, entry in enumerate(entries):
            if not isinstance(entry, dict) or not str(entry.get("name") or "").strip():
                issues.append("%s[%d] missing 'name'" % (io_key, i))
    return issues


def validate_config_toml(path: Path) -> list:
    try:
        data = _load_toml(path)
    except Exception as err:
        return ["TOML parse error: %s" % err]
    if not isinstance(data, dict):
        return ["config did not parse to a table"]
    issues = []
    if "privacy" in data or "privacy_banner_acked" in data:
        issues.append("deprecated [privacy] / privacy_banner_acked key present")
    return issues


# ------------------------------------------------------------------ discovery
def grok_bin() -> str:
    env = os.environ.get("GROK_BIN")
    if env:
        return env
    found = shutil.which("grok") or shutil.which("grok.exe")
    if found:
        return found
    candidate = HOME_GROK / "bin" / ("grok.exe" if os.name == "nt" else "grok")
    return str(candidate) if candidate.is_file() else "grok"


def grok_inspect(timeout: int = GROK_INSPECT_TIMEOUT_S):
    """Run `grok inspect --json` at the repo root -> (data dict, error or None)."""
    try:
        proc = subprocess.run(
            [grok_bin(), "inspect", "--json"],
            capture_output=True, text=True, cwd=str(ROOT), timeout=timeout,
            encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        return None, "grok inspect failed to run: %s" % err
    if proc.returncode != 0:
        return None, "grok inspect exit %d: %s" % (proc.returncode, (proc.stderr or "")[:300])
    try:
        data = json.loads(proc.stdout)
    except ValueError as err:
        return None, "grok inspect output not JSON: %s" % err
    return data, None


def collect_deliverables():
    """-> {wNN: {"expected": [paths], "present": [...], "missing": [...], "empty": [...]}}"""
    report = {}
    for worker, paths in WORKER_DELIVERABLES.items():
        present, missing, empty = [], [], []
        for rel in paths:
            p = ROOT / rel.replace("/", os.sep)
            if not p.is_file():
                missing.append(rel)
            elif p.stat().st_size == 0:
                empty.append(rel)
                present.append(rel)
            else:
                present.append(rel)
        report[worker] = {"expected": list(paths), "present": present,
                          "missing": missing, "empty": empty}
    return report


# ------------------------------------------------------------------ home drift
def audit_home_drift(home: Path = None):
    """Compare repo .grok agy assets vs the ~/.grok installed mirror.

    -> {"status": ..., "home": str, "categories": {name: {expected, installed,
       missing, different}}} — informational; never touches the filesystem
       for writing.
    """
    home = Path(home or HOME_GROK)
    cats = {}
    total_expected = total_missing = total_diff = 0
    for name, repo_glob, home_sub in HOME_MIRROR_SPECS:
        expected = [
            p for p in sorted(ROOT.glob(repo_glob.replace("/", os.sep)))
            if ".bak" not in p.name.lower() and ".tmp" not in p.name.lower()
            and ".bak" not in p.parent.name.lower() and ".tmp" not in p.parent.name.lower()
        ]
        installed, missing, different = [], [], []
        for src in expected:
            if repo_glob.endswith("/SKILL.md"):
                dst = home / home_sub / src.parent.name / "SKILL.md"
            else:
                dst = home / home_sub / src.name
            if not dst.is_file():
                missing.append(src.name if not repo_glob.endswith("/SKILL.md")
                               else "%s/SKILL.md" % src.parent.name)
                continue
            installed.append(dst.name)
            try:
                if src.read_bytes() != dst.read_bytes():
                    different.append(dst.name)
            except OSError:
                different.append(dst.name)
        cats[name] = {"expected": len(expected), "installed": installed,
                      "missing": missing, "different": different}
        total_expected += len(expected)
        total_missing += len(missing)
        total_diff += len(different)
    hook_present = (home / "hooks" / "agy-workflow.json").is_file() or \
        (home / "hooks" / "agy-workflow-hooks.json").is_file()
    cats["hooks"] = {"expected": 1, "installed": ["agy-workflow.json"] if hook_present else [],
                     "missing": [] if hook_present else ["agy-workflow.json"],
                     "different": []}
    total_expected += 1
    total_missing += 0 if hook_present else 1
    if total_expected == 0 or total_missing == total_expected:
        status = "not-installed"
    elif total_missing:
        status = "partial"
    elif total_diff:
        status = "complete-drift"
    else:
        status = "complete-clean"
    return {"status": status, "home": str(home), "categories": cats,
            "expected": total_expected, "missing": total_missing,
            "different": total_diff}


# ------------------------------------------------------------------ subprocess
def run_script(script: Path, args, input_text="", env_extra=None, cwd=None, timeout=60):
    env = dict(os.environ)
    for key in ("AWX_AGY_WORKER_ORIGIN", "GROK_AGY_STOP_GATE", "GROK_HOOK_EVENT",
                "GROK_AGY_HOOK_LEDGER_DIR", "GROK_AGY_HOOK_DEVIN_SUB",
                "GROK_NO_KICK"):
        env.pop(key, None)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, "-B", str(script)] + list(args),
        input=input_text, capture_output=True, text=True,
        cwd=cwd or str(ROOT), env=env, timeout=timeout,
        encoding="utf-8", errors="replace",
    )


def run_hook_event(event: dict, env_extra=None, cwd=None):
    script = ROOT / "scripts" / "grok_agy_hook.py"
    return run_script(script, [], input_text=json.dumps(event),
                      env_extra=env_extra, cwd=cwd)


# ================================================================== tests
class TestManifest(unittest.TestCase):
    """The w01-w20 deliverable manifest itself must be well-formed."""

    def test_twenty_workers_ordered(self):
        self.assertEqual(list(WORKER_DELIVERABLES), ["w%02d" % i for i in range(1, 21)])

    def test_paths_unique_and_repo_relative(self):
        seen = {}
        for worker, paths in WORKER_DELIVERABLES.items():
            for rel in paths:
                norm = rel.replace("\\", "/").lower()
                self.assertFalse(os.path.isabs(rel), "%s: absolute path %s" % (worker, rel))
                self.assertNotIn("..", rel.split("/"), "%s: escaping path %s" % (worker, rel))
                other = seen.get(norm)
                self.assertIsNone(other, "path overlap: %s claimed by %s and %s"
                                  % (rel, worker, other))
                seen[norm] = worker

    def test_worker_test_modules_cover_script_workers(self):
        for module in WORKER_TEST_MODULES:
            rel = "scripts/" + module.split(".", 1)[1] + ".py"
            self.assertIn(rel, {p for ps in WORKER_DELIVERABLES.values() for p in ps},
                          "%s not in manifest" % module)


class TestSchemaAudit(unittest.TestCase):
    """Every .grok asset present on disk must satisfy the grok-cli schema.

    Missing files are skipped (siblings may not have delivered yet); present
    files must be valid — a half-written file is retried once via read_stable.
    """

    def _for_each(self, pattern, validator):
        checked, issues = 0, []
        for raw in sorted(glob.glob(str(ROOT / pattern.replace("/", os.sep)))):
            p = Path(raw)
            if not p.is_file():
                continue
            checked += 1
            for issue in validator(p):
                issues.append("%s: %s" % (p.relative_to(ROOT), issue))
        return checked, issues

    def test_hook_json_files(self):
        checked, issues = self._for_each(".grok/hooks/*.json", validate_hook_file)
        self.assertEqual(issues, [], "hook schema issues:\n" + "\n".join(issues))

    def test_hook_targets_resolve(self):
        """command handlers must point at files that exist (repo-relative)."""
        problems = []
        for raw in sorted(glob.glob(str(GROK_DIR / "hooks" / "*.json"))):
            p = Path(raw)
            try:
                data = json.loads(read_stable(p))
            except ValueError:
                continue
            for groups in (data.get("hooks") or {}).values():
                for group in groups or []:
                    for h in (group.get("hooks") or []):
                        cmd = h.get("command") or ""
                        m = re.search(r"((?:scripts|tools|\.grok)[\\/][\w.\-\\/]+)", cmd)
                        if m and not (ROOT / m.group(1)).exists():
                            problems.append("%s -> %s missing" % (p.name, m.group(1)))
        self.assertEqual(problems, [], "hook command targets missing:\n" + "\n".join(problems))

    def test_agent_files(self):
        checked, issues = self._for_each(".grok/agents/*.md", validate_agent_md)
        self.assertEqual(issues, [], "agent schema issues:\n" + "\n".join(issues))

    def test_command_files(self):
        checked, issues = self._for_each(".grok/commands/*.md", validate_command_md)
        self.assertEqual(issues, [], "command schema issues:\n" + "\n".join(issues))

    def test_skill_files(self):
        checked, issues = self._for_each(".grok/skills/*/SKILL.md", validate_skill_md)
        self.assertEqual(issues, [], "skill schema issues:\n" + "\n".join(issues))

    def test_role_toml_files(self):
        checked, issues = self._for_each(".grok/roles/*.toml", validate_role_toml)
        self.assertEqual(issues, [], "role schema issues:\n" + "\n".join(issues))

    def test_persona_toml_files(self):
        checked, issues = self._for_each(".grok/personas/*.toml", validate_persona_toml)
        self.assertEqual(issues, [], "persona schema issues:\n" + "\n".join(issues))

    def test_config_toml(self):
        cfg = GROK_DIR / "config.toml"
        if not cfg.is_file():
            self.skipTest(".grok/config.toml not present yet")
        self.assertEqual(validate_config_toml(cfg), [])

    def test_rules_markdown_nonempty_utf8(self):
        bad = []
        for p in sorted(GROK_DIR.glob("rules" + os.sep + "*.md")):
            text = read_stable(p)
            if not text.strip():
                bad.append("%s is empty" % p.name)
        self.assertEqual(bad, [])

    def test_validator_self_checks(self):
        """Validators must flag the defects they claim to catch."""
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            bad_hook = td / "bad.json"
            bad_hook.write_text(json.dumps({"hooks": {"Bogus": [{"hooks": [
                {"type": "command", "command": "x"}]}, {"NotAList": []}]}}),
                encoding="utf-8")
            issues = validate_hook_file(bad_hook)
            self.assertTrue(any("unknown hook event" in i for i in issues), issues)
            bad_agent = td / "x.md"
            bad_agent.write_text("---\nname: not-x\n---\nbody\n", encoding="utf-8")
            issues = validate_agent_md(bad_agent)
            self.assertTrue(any("description" in i for i in issues), issues)
            bad_role = td / "r.toml"
            bad_role.write_text('description = "d"\ndefault_capability_mode = "yolo"\n',
                                encoding="utf-8")
            issues = validate_role_toml(bad_role)
            self.assertTrue(any("capability_mode" in i for i in issues), issues)
            fm, err = parse_frontmatter("---\nname: a\ndescription: >\n  folded\n  text\n---\n")
            self.assertIsNone(err)
            self.assertEqual(fm["description"], "folded text")


class TestHookSimulation(unittest.TestCase):
    """Temp-fixture E2E: drive scripts/grok_agy_hook.py with synthetic events."""

    def setUp(self):
        self.script = ROOT / "scripts" / "grok_agy_hook.py"
        if not self.script.is_file():
            self.skipTest("scripts/grok_agy_hook.py not present yet")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.ledger = self.tmp / "ledger"
        self.devin_sub = self.tmp / "devin-sub"
        self.devin_sub.mkdir(parents=True)
        self.env = {"GROK_AGY_HOOK_LEDGER_DIR": str(self.ledger),
                    "GROK_AGY_HOOK_DEVIN_SUB": str(self.devin_sub)}

    def add_pending_batch(self, name="batch-e2e"):
        folder = self.devin_sub / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "result.json").write_text(
            json.dumps({"status": "DONE", "summary": "x"}), encoding="utf-8")

    def test_session_start_emits_system_message(self):
        proc = run_hook_event({"hook_event_name": "SessionStart",
                               "sessionId": "e2e-session", "cwd": str(ROOT)},
                              env_extra=self.env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip())
        self.assertIn("systemMessage", out)
        self.assertTrue((self.ledger / "events.jsonl").is_file())

    def test_observe_only_events_are_silent(self):
        for event in ("UserPromptSubmit", "PreToolUse"):
            proc = run_hook_event({"hook_event_name": event, "sessionId": "s",
                                   "cwd": str(ROOT), "tool_name": "x"},
                                  env_extra=self.env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "", "%s stdout not empty" % event)

    def test_post_tool_use_surfaces_pending_batch(self):
        self.add_pending_batch()
        proc = run_hook_event({"hook_event_name": "PostToolUse", "sessionId": "s",
                               "cwd": str(ROOT), "tool_name": "t"},
                              env_extra=self.env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip())
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("batch-e2e", ctx)

    def test_stop_gate_blocks_with_pending(self):
        self.add_pending_batch()
        env = dict(self.env, GROK_AGY_STOP_GATE="1")
        proc = run_hook_event({"hook_event_name": "Stop", "sessionId": "s",
                               "cwd": str(ROOT), "reason": "end_turn",
                               "stopHookActive": False},
                              env_extra=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip())
        self.assertEqual(out.get("decision"), "block")

    def test_stop_gate_off_is_silent(self):
        self.add_pending_batch()
        proc = run_hook_event({"hook_event_name": "Stop", "sessionId": "s",
                               "cwd": str(ROOT), "reason": "end_turn"},
                              env_extra=self.env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "")

    def test_devin_worker_origin_skips(self):
        env = dict(self.env, AWX_AGY_WORKER_ORIGIN="devin")
        proc = run_hook_event({"hook_event_name": "SessionStart", "sessionId": "s",
                               "cwd": str(ROOT)}, env_extra=env)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")


class TestIntakeSimulation(unittest.TestCase):
    """Temp-fixture E2E: a new grok session input becomes a PASTE_DEVIN brief."""

    SCRIPT = ROOT / "scripts" / "grok_agy_intake.py"

    def setUp(self):
        if not self.SCRIPT.is_file():
            self.skipTest("scripts/grok_agy_intake.py not present yet")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        t = self.tmp
        self.sessions, self.outbox = t / "sessions", t / "outbox"
        self.runs, self.copy = t / "runs", t / "copy"
        self.repo = t / "repo"
        for d in (self.sessions, self.outbox, self.runs, self.copy,
                  self.repo / "scripts"):
            d.mkdir(parents=True, exist_ok=True)
        (self.repo / "scripts" / "foo_probe.py").write_text(
            "# probe\n", encoding="utf-8")
        self.ledger = t / "ledger" / "grok-intake.json"
        self.kick_state = t / "kick.json"
        self.sid_dir = (self.sessions / quote(str(self.repo), safe="")
                        / "11111111-2222-3333-4444-555555555555")
        self.sid_dir.mkdir(parents=True)
        (self.sid_dir / "summary.json").write_text(json.dumps({
            "info": {"id": self.sid_dir.name, "cwd": str(self.repo)},
            "created_at": "2026-11-25T12:00:00Z"}), encoding="utf-8")
        self.chat = self.sid_dir / "chat_history.jsonl"
        self._append({"type": "user", "prompt_index": 0,
                      "content": [{"type": "text",
                                   "text": "<user_query>\n안녕\n</user_query>"}]})

    def _append(self, obj):
        with self.chat.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(obj, ensure_ascii=False) + "\n")

    def _age_chat(self, seconds):
        old = time.time() - seconds
        os.utime(self.chat, (old, old))

    def _args(self):
        return ["--once", "--live", "--no-kick",
                "--sessions-dir", str(self.sessions), "--outbox", str(self.outbox),
                "--repo", str(self.repo), "--runs", str(self.runs),
                "--briefs-copy", str(self.copy), "--ledger", str(self.ledger),
                "--kick-state", str(self.kick_state)]

    def test_bootstrap_then_brief(self):
        first = run_script(self.SCRIPT, self._args(), env_extra={"GROK_NO_KICK": "1"})
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("BOOTSTRAP", first.stdout)
        self._append({"type": "user", "prompt_index": 1,
                      "content": [{"type": "text", "text":
                                   "<user_query>\nscripts/foo_probe.py 안의 TODO 를 수정해줘\n"
                                   "</user_query>"}]})
        self._age_chat(700)  # > grace 6min and > quiet 90s
        second = run_script(self.SCRIPT, self._args(), env_extra={"GROK_NO_KICK": "1"})
        self.assertEqual(second.returncode, 0, second.stderr)
        briefs = list(self.outbox.glob("PASTE_DEVIN_grok-*.txt"))
        self.assertEqual(len(briefs), 1,
                         "expected 1 brief in outbox, got %s\n%s" % (briefs, second.stdout))
        body = briefs[0].read_text(encoding="utf-8-sig", errors="replace")
        self.assertIn("QUEUED #", body)
        self.assertIn("owner: grok", body)
        self.assertIn("scripts/foo_probe.py", body)

    def test_chitchat_and_private_are_skipped(self):
        self._append({"type": "user", "prompt_index": 1, "synthetic_reason": "reminder",
                      "content": [{"type": "text", "text": "synthetic"}]})
        first = run_script(self.SCRIPT, self._args(), env_extra={"GROK_NO_KICK": "1"})
        self.assertEqual(first.returncode, 0, first.stderr)
        self._append({"type": "user", "prompt_index": 1,
                      "content": [{"type": "text", "text":
                                   "<user_query>\napi_key=sk-abcdef1234567890 fix now\n"
                                   "</user_query>"}]})
        self._age_chat(700)
        second = run_script(self.SCRIPT, self._args(), env_extra={"GROK_NO_KICK": "1"})
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(list(self.outbox.glob("PASTE_DEVIN_grok-*.txt")), [])


class TestGrokInspectLive(unittest.TestCase):
    """Live audit: grok inspect --json must discover the repo .grok assets."""

    @classmethod
    def setUpClass(cls):
        cls.data, cls.err = grok_inspect()

    def setUp(self):
        if self.data is None:
            self.skipTest("grok inspect --json unavailable: %s" % self.err)

    def test_inspect_shape(self):
        for key in ("grokVersion", "projectInstructions", "hooks", "skills", "agents"):
            self.assertIn(key, self.data, "inspect missing key %s" % key)
        self.assertIsInstance(self.data["hooks"], list)
        self.assertIsInstance(self.data["skills"], list)

    def test_project_root_matches(self):
        want = os.path.normcase(os.path.normpath(str(ROOT)))
        got = os.path.normcase(os.path.normpath(str(self.data.get("projectRoot") or "")))
        self.assertEqual(want, got)

    def test_hooks_discovered(self):
        seen = {(h.get("event"), h.get("target")) for h in self.data["hooks"]
                if isinstance(h, dict)}
        missing = []
        for raw in sorted(glob.glob(str(GROK_DIR / "hooks" / "*.json"))):
            p = Path(raw)
            try:
                doc = json.loads(read_stable(p))
            except ValueError:
                continue
            for event, groups in (doc.get("hooks") or {}).items():
                for group in groups or []:
                    for h in (group.get("hooks") or []):
                        if h.get("type") != "command":
                            continue
                        key = (camel_to_snake(event), h.get("command"))
                        if key not in seen:
                            missing.append("%s %s -> %s" % (p.name, event, h.get("command")))
        self.assertEqual(missing, [],
                         "hook handlers not visible to grok inspect:\n" + "\n".join(missing))

    def test_agents_discovered(self):
        names = {a.get("name") for a in self.data["agents"] if isinstance(a, dict)}
        missing = [p.stem for p in sorted(GROK_DIR.glob("agents" + os.sep + "*.md"))
                   if p.stem not in names]
        self.assertEqual(missing, [], "agents not discovered: %s" % missing)

    def test_skills_discovered(self):
        names = {s.get("name") for s in self.data["skills"] if isinstance(s, dict)}
        missing = [p.parent.name for p in
                   sorted(GROK_DIR.glob("skills" + os.sep + "*" + os.sep + "SKILL.md"))
                   if p.parent.name not in names]
        self.assertEqual(missing, [], "skills not discovered: %s" % missing)

    def test_mcps_discovered(self):
        cfg = GROK_DIR / "config.toml"
        if not cfg.is_file():
            self.skipTest(".grok/config.toml not present")
        enabled = {
            m.get("name")
            for m in (self.data.get("mcpServers") or [])
            if isinstance(m, dict) and not m.get("disabled")
        }
        for needed in ("agy_fleet", "devin_sub", "awx-control-tower"):
            self.assertIn(needed, enabled, "MCP %s missing or disabled in grok inspect" % needed)

    def test_config_warnings_listed(self):
        warnings = self.data.get("configWarnings")
        self.assertIsInstance(warnings, (list, type(None)))
        self.assertFalse(warnings, "unexpected configWarnings: %r" % (warnings,))


class TestHomeDrift(unittest.TestCase):
    """~/.grok install drift audit — informational standalone, gated in strict."""

    def test_audit_runs_and_reports(self):
        report = audit_home_drift()
        self.assertIn(report["status"],
                      ("not-installed", "partial", "complete-clean", "complete-drift"))
        self.assertEqual(report["expected"],
                         report["missing"] + sum(len(c["installed"])
                                                 for c in report["categories"].values()))
        sys.stderr.write("\n[home-drift] status=%s expected=%d missing=%d different=%d\n"
                         % (report["status"], report["expected"],
                            report["missing"], report["different"]))
        if strict_mode():
            self.assertEqual(report["missing"], 0,
                             "~/.grok install incomplete: %s" %
                             {k: v["missing"] for k, v in report["categories"].items()
                              if v["missing"]})


class TestWorkerScripts(unittest.TestCase):
    """Every worker .py present on disk must compile (two attempts, tmp cfile)."""

    def test_worker_scripts_compile(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        failures = []
        for worker, paths in WORKER_DELIVERABLES.items():
            for rel in paths:
                if not rel.endswith(".py"):
                    continue
                p = ROOT / rel.replace("/", os.sep)
                if not p.is_file():
                    continue
                cfile = tmp / ("%s-%s.pyc" % (worker, p.stem))
                try:
                    py_compile.compile(str(p), cfile=str(cfile), doraise=True)
                except py_compile.PyCompileError:
                    time.sleep(0.4)  # sibling may be mid-write: one retry
                    try:
                        py_compile.compile(str(p), cfile=str(cfile), doraise=True)
                    except py_compile.PyCompileError as err:
                        failures.append("%s: %s" % (rel, err.msg.strip().splitlines()[-1]))
        self.assertEqual(failures, [], "compile failures:\n" + "\n".join(failures))


class TestStrictComplete(unittest.TestCase):
    """--strict-complete: all 20 worker deliverables exist, validate and pass."""

    def setUp(self):
        if not strict_mode():
            self.skipTest("standalone mode: set GROK_AGY_PORT_STRICT=1 or pass "
                          "--strict-complete after all 20 workers finish")

    def test_all_deliverables_present(self):
        report = collect_deliverables()
        missing = {w: r["missing"] + ["EMPTY:" + e for e in r["empty"]]
                   for w, r in report.items() if r["missing"] or r["empty"]}
        self.assertEqual(missing, {}, "deliverables missing/empty: %s" % missing)

    def test_core_rule_content(self):
        combined = ""
        for rel in WORKER_DELIVERABLES["w07"]:
            p = ROOT / rel.replace("/", os.sep)
            self.assertTrue(p.is_file(), rel)
            text = read_stable(p)
            self.assertGreater(len(text.encode("utf-8")), 400, rel)
            combined += text
        for marker in ("gpt-6.2-sol", "swe-2-1-max", "LIVE_STATE.md"):
            self.assertIn(marker, combined, "w07 rules missing marker %r" % marker)

    def test_agy_workflow_hooks_cover_lifecycle(self):
        p = GROK_DIR / "hooks" / "agy-workflow-hooks.json"
        self.assertTrue(p.is_file(), "agy-workflow-hooks.json missing")
        doc = json.loads(read_stable(p))
        events = set((doc.get("hooks") or {}).keys())
        for needed in ("SessionStart", "UserPromptSubmit", "PreToolUse",
                       "PostToolUse", "Stop"):
            self.assertIn(needed, events)

    def test_home_install_complete(self):
        report = audit_home_drift()
        self.assertEqual(report["missing"], 0,
                         "~/.grok install incomplete: %s" % report["categories"])

    def test_worker_unit_tests_pass(self):
        if not worker_tests_enabled():
            self.skipTest("worker-test lane disabled (GROK_AGY_PORT_NO_WORKER_TESTS=1)")
        failures = {}
        for module in WORKER_TEST_MODULES:
            rel = module.split(".", 1)[1] + ".py"
            if not (ROOT / "scripts" / rel.replace("/", os.sep)).is_file():
                failures[module] = "missing test file"
                continue
            try:
                proc = subprocess.run(
                    [sys.executable, "-B", "-m", "unittest", module],
                    capture_output=True, text=True, cwd=str(ROOT),
                    timeout=WORKER_TEST_TIMEOUT_S, encoding="utf-8", errors="replace")
            except subprocess.TimeoutExpired:
                failures[module] = "timeout>%ds" % WORKER_TEST_TIMEOUT_S
                continue
            if proc.returncode != 0:
                tail = (proc.stderr or proc.stdout or "").strip().splitlines()
                failures[module] = "exit %d: %s" % (
                    proc.returncode, tail[-1][:200] if tail else "")
        self.assertEqual(failures, {}, "worker unit tests failed: %s" % failures)


# ------------------------------------------------------------------ audit/CLI
def build_audit(strict: bool = False) -> dict:
    inspect, inspect_err = grok_inspect(timeout=30)
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "repo": str(ROOT), "strict": strict,
        "deliverables": collect_deliverables(),
        "home_drift": audit_home_drift(),
        "inspect": ({"ok": True, "grokVersion": inspect.get("grokVersion"),
                     "hooks": len(inspect.get("hooks") or []),
                     "skills": len(inspect.get("skills") or []),
                     "agents": len(inspect.get("agents") or [])}
                    if inspect else {"ok": False, "error": inspect_err}),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--strict-complete", action="store_true",
                        help="post-integration gate: assert all 20 deliverables")
    parser.add_argument("--no-worker-tests", action="store_true",
                        help="strict mode: skip running sibling worker unit tests")
    parser.add_argument("--audit", action="store_true",
                        help="print the JSON audit report and exit")
    parser.add_argument("--json", action="store_true", help="audit output as one line")
    args, rest = parser.parse_known_args(argv)
    if args.strict_complete:
        os.environ[STRICT_ENV] = "1"
    if args.no_worker_tests:
        os.environ[NO_WORKER_TESTS_ENV] = "1"
    if args.audit:
        report = build_audit(strict=strict_mode())
        indent = None if args.json else 1
        print(json.dumps(report, ensure_ascii=False, indent=indent))
        if strict_mode():
            missing = sum(len(r["missing"]) + len(r["empty"])
                          for r in report["deliverables"].values())
            return 1 if missing or report["home_drift"]["missing"] else 0
        return 0
    program = unittest.main(argv=[sys.argv[0]] + list(rest), exit=False)
    return 0 if program.result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
