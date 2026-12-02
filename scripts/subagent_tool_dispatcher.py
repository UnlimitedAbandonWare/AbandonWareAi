#!/usr/bin/env python3
"""subagent_tool_dispatcher.py — right-place tool/skill dispatch for spawned
subagents (P11-style "child lost the path" prevention).

Maps two evidence sources to exactly one skill + one pre-debug command:

  failure fingerprints  : P-ids produced by scripts/agent_session_watch.py.
    Collected from --parent-session-file (a bounded `scan --file` subprocess),
    or — when the file is absent — the newest report under
    var/diagnostics/ (session-watch-*.json or any watch report JSON).

  target file classes   : --target-files decides when no P-rule matched:
    .java/.kt/.kts/gradle -> demo1-staged-method + focused gradle test
    js/ts/html/css or display/frontend paths -> demo1-meta-display-verification +
        Debug-Meta-Display status warmup
    orchestra/signal/handoff paths -> demo1-session-preflight-cockpit +
        agent_quick_signal inbox probe
    .py/.pyi script paths (incl. agy/antigravity tooling) ->
        demo1-staged-method + py_compile syntax gate
    anything else (ASK_ONCE default) -> demo1-session-preflight-cockpit +
        agent_signal_digest.py

Default stdout is the paste-ready 3-line inject block:
    @<skill>
    Project Root: <abs path>
    pre-debug: <one command>
--json emits the full structured recommendation instead.

Headless policy (uaw:codex-bg-exec-reuse): a pre-debug command that starts
with a raw interactive .bat/.cmd is re-emitted through the headless
`scripts/dot_bat_run.py` runner (CREATE_NO_WINDOW, timeout, receipt trace);
a .ps1 lead is re-emitted as a `-WindowStyle Hidden` powershell call. The
JSON `headlessExec` block also advertises `scripts/codex_batch_exec.py` for
batched file slice/exists/hash reads so subagents never spawn interactive
BAT/PS1 consoles directly. Helper children spawn with CREATE_NO_WINDOW on
Windows so no console pops mid-turn.
Exit codes: 0 dispatched, 2 usage, 1 error.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

SCHEMA = "awx.subagent-tool-dispatch.v1"
SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
DEFAULT_DIAG_DIR = Path("var") / "diagnostics"
SKILLS_DIR = Path(".agents") / "skills"
SKILL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
SKILL_RESOLUTION_SCHEMA = "awx.skill-target-resolution.v1"

# Headless execution recommendations (docs/agents-rules/DEMO1-CODEX-BG-EXEC-AND-REUSE.md)
HEADLESS_BAT_RUNNER = "python -B scripts/dot_bat_run.py"
HEADLESS_FILE_INSPECTOR = "python -B scripts/codex_batch_exec.py"
HEADLESS_POLICY = ("prefer headless dot_bat_run.py / codex_batch_exec.py "
                   "over raw interactive BAT/PS1 calls (CREATE_NO_WINDOW, "
                   "no console pop)")

# Unified hidden-spawn helper shared with other scripts; fail-soft so the
# dispatcher still works when the module is absent.
try:
    sys.path.insert(0, str(SCRIPTS))
    import owned_windows_process as _owp
except Exception:
    _owp = None


def _hidden_spawn_kwargs() -> dict:
    """Windows: spawned helper children must not pop a console window
    (CREATE_NO_WINDOW). Non-Windows platforms get no extra kwargs."""
    if _owp is not None:
        try:
            return _owp.headless_popen_kwargs()
        except Exception:
            pass
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def _headless_wrap_cmd(cmd: str) -> tuple:
    """Re-emit a raw interactive BAT/CMD/PS1 pre-debug command through the
    headless runner. Returns (command, wrapped). Non-BAT/PS1 commands
    (python -B ...) pass through unchanged."""
    text = str(cmd or "").strip()
    if not text:
        return cmd, False
    first, _, rest = text.partition(" ")
    bare = first.strip('"').lstrip("./\\")
    low = bare.lower()
    rest = rest.strip()
    if low.endswith((".bat", ".cmd")):
        timeout = " --timeout 900" if "gradlew" in low else ""
        tail = (" -- " + rest) if rest else ""
        return ("%s %s%s%s" % (HEADLESS_BAT_RUNNER, first.strip('"'),
                               timeout, tail), True)
    if low.endswith(".ps1"):
        tail = (" " + rest) if rest else ""
        return ("powershell -NoProfile -ExecutionPolicy Bypass "
                "-WindowStyle Hidden -File %s%s"
                % (first.strip('"'), tail), True)
    return cmd, False

SEVERITY_RANK = {"auto": 0, "warn": 1, "info": 2}

PATTERN_RULES = {
    # P11 path-not-found / P1 stale-preimage: child cannot see the tree ->
    # re-anchor on evidence debugging + recovery-status guide.
    "P11": {"skill": "@demo1-evidence-debugging",
            "cmd": "python -B scripts/agent_recovery_status.py "
                   "guide --reason in-output-command-failure"},
    "P1": {"skill": "@demo1-evidence-debugging",
           "cmd": "python -B scripts/agent_recovery_status.py "
                  "guide --reason apply-patch-context-miss"},
    # P15 lock pileup / lease contention -> scope-lease inventory first.
    "P15": {"skill": "@demo1-lease-conflict-autoflow",
            "cmd": "python -B scripts/agent_scope_lease.py who"},
}
PATTERN_HINTS = ("lock", "lease")

JAVA_EXT = {".java", ".kt", ".kts"}
JAVA_FILES = {"build.gradle", "build.gradle.kts", "settings.gradle.kts",
              "gradlew.bat", "gradlew"}
WEB_EXT = {".js", ".jsx", ".ts", ".tsx", ".html", ".css", ".vue", ".svelte"}
WEB_MARKERS = ("static/", "assets/", "frontend/", "receiver", "interview",
               "meta/index", "display")
ORCH_MARKERS = ("orchestra", "agent-handoff", "signal", "handoff",
                "quick_signal")
PY_EXT = {".py", ".pyi"}

JAVA_RULE = {"skill": "@demo1-staged-method"}
WEB_RULE = {"skill": "@demo1-meta-display-verification",
            "cmd": "Debug-Meta-Display.bat -Action status"}
ORCH_RULE = {"skill": "@demo1-session-preflight-cockpit",
             "cmd": "python -B scripts/agent_quick_signal.py "
                    "inbox --agent devin"}
DEFAULT_RULE = {"skill": "@demo1-session-preflight-cockpit",
                "cmd": "python -B scripts/agent_signal_digest.py"}
PY_RULE = {"skill": "@demo1-staged-method"}


def _path_within(child: Path, parent: Path) -> bool:
    try:
        child_text = os.path.normcase(str(child.resolve()))
        parent_text = os.path.normcase(str(parent.resolve()))
        return os.path.commonpath((child_text, parent_text)) == parent_text
    except (OSError, ValueError):
        return False


def _skill_target_name(root: Path, target) -> tuple:
    raw = str(target or "").strip().strip('"')
    if raw.startswith("@"):
        raw = raw[1:].strip()
    if not raw:
        return None, "empty-skill-target"
    if SKILL_NAME_RE.fullmatch(raw):
        return raw, None
    try:
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = Path(root) / candidate
        resolved = candidate.resolve()
        skills_root = (Path(root) / SKILLS_DIR).resolve()
    except (OSError, RuntimeError):
        return None, "skill-path-unresolvable"
    if not _path_within(resolved, skills_root):
        return None, "skill-path-outside-root"
    rel = os.path.relpath(str(resolved), str(skills_root))
    parts = Path(rel).parts
    if len(parts) == 1:
        name = parts[0]
    elif len(parts) == 2 and parts[1].lower() == "skill.md":
        name = parts[0]
    else:
        return None, "invalid-skill-path"
    if not SKILL_NAME_RE.fullmatch(name):
        return None, "invalid-skill-name"
    return name, None


def _frontmatter_redirect(root: Path, skill_name: str):
    path = Path(root) / SKILLS_DIR / skill_name / "SKILL.md"
    try:
        head = path.read_bytes()[:8192].decode("utf-8-sig", errors="replace")
    except OSError:
        return None
    lines = head.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = re.match(r"^redirect\s*:\s*(\S+)", line)
        if match:
            return match.group(1).strip().strip("\"'")
    return None


def _skill_file(root: Path, skill_name: str) -> Path:
    return Path(root) / SKILLS_DIR / skill_name / "SKILL.md"


def _resolve_skill_once(root: Path, target) -> dict:
    raw_input = str(target or "").strip()
    name, error = _skill_target_name(root, target)
    result = {"input": raw_input, "requested": name or raw_input.lstrip("@"),
              "status": None, "skillName": None, "path": None,
              "reason": error, "chain": []}
    if error:
        return result
    if not _skill_file(root, name).is_file():
        result["reason"] = "skill-target-missing"
        return result
    current = name
    seen = {name}
    chain = []
    for _ in range(3):
        redirect = _frontmatter_redirect(root, current)
        if not redirect:
            break
        if not SKILL_NAME_RE.fullmatch(redirect):
            result["reason"] = "invalid-alias-target"
            result["chain"] = chain
            return result
        if redirect in seen:
            chain.append({"from": current, "to": redirect})
            result["reason"] = "alias-cycle"
            result["chain"] = chain
            return result
        chain.append({"from": current, "to": redirect})
        seen.add(redirect)
        current = redirect
        if not _skill_file(root, current).is_file():
            result["reason"] = "alias-target-missing"
            result["chain"] = chain
            return result
    if _frontmatter_redirect(root, current):
        result["reason"] = "alias-depth"
        result["chain"] = chain
        return result
    result.update({
        "status": "alias" if current != name else "present",
        "skillName": current,
        "path": (SKILLS_DIR / current / "SKILL.md").as_posix(),
        "reason": None,
        "chain": chain,
    })
    return result


def resolve_skill_target(root: Path, target, *, required: bool = True,
                         fallbacks=None) -> dict:
    """Resolve a repo-local skill name/path to a live `.agents/skills` target."""
    root = Path(root).resolve()
    primary = _resolve_skill_once(root, target)
    attempts = [primary]
    chosen = primary if primary["status"] in ("present", "alias") else None
    fallback_used = False
    if isinstance(fallbacks, (str, Path)):
        fallbacks = (fallbacks,)
    if chosen is None:
        for fallback in fallbacks or ():
            attempt = _resolve_skill_once(root, fallback)
            attempts.append(attempt)
            if attempt["status"] in ("present", "alias"):
                chosen = attempt
                fallback_used = True
                break
    if chosen is not None:
        status = "optional_fallback" if fallback_used else chosen["status"]
        reason = chosen.get("reason")
    elif required:
        status = "required_missing"
        reason = primary.get("reason") or "skill-target-missing"
    else:
        status = "optional_fallback"
        reason = primary.get("reason") or "skill-target-missing"
    skill_name = chosen.get("skillName") if chosen else None
    return {
        "schemaVersion": SKILL_RESOLUTION_SCHEMA,
        "input": str(target or "").strip(),
        "requested": primary.get("requested"),
        "status": status,
        "skill": "@%s" % skill_name if skill_name else None,
        "skillName": skill_name,
        "path": chosen.get("path") if chosen else None,
        "required": bool(required),
        "reason": reason,
        "aliasChain": chosen.get("chain") if chosen else primary.get("chain", []),
        "attempts": [dict(item) for item in attempts],
    }


def _canon(path: str) -> str:
    return str(path or "").replace("\\", "/").strip().lower()


def _guess_agent(session_file: Path) -> str:
    name = session_file.name.lower()
    parts = "/".join(session_file.parts).lower()
    if name.startswith("rollout-"):
        return "codex"
    if name in ("chat_history.jsonl", "events.jsonl") or ".grok" in parts:
        return "grok"
    # agy session stores live under $AGY_HOME (~/.gemini/antigravity-cli);
    # without this branch they fall through to the codex parser and a real
    # fingerprint set reads back as a clean scan.
    if "antigravity" in parts or ".gemini" in parts:
        return "agy"
    if "devin" in parts or "appdata" in parts:
        return "devin"
    return "codex"


def _report_patterns(report: object) -> list | None:
    """None means unobserved/invalid; an empty list is a valid clean report."""
    if not isinstance(report, dict) or not isinstance(report.get("sessions"), list):
        return None
    found = []
    for session in report["sessions"]:
        if not isinstance(session, dict) or not isinstance(session.get("findings"), list):
            return None
        for finding in session["findings"]:
            if (not isinstance(finding, dict) or not isinstance(finding.get("pattern"), str)
                    or not finding["pattern"] or finding["pattern"] == "E0"):
                return None
            found.append({"id": finding["pattern"], "name": finding.get("name"),
                          "severity": finding.get("severity")})
    return found


def _patterns_from_session_file(root: Path, session_file: Path,
                                agent: str) -> tuple:
    """Run the parent scan; None patterns preserve scan failure as unobserved."""
    cmd = [sys.executable, "-B", str(SCRIPTS / "agent_session_watch.py"),
           "scan", "--agent", agent, "--file", str(session_file),
           "--since-hours", "1000000"]
    try:
        proc = subprocess.run(cmd, cwd=str(root), capture_output=True,
                              text=True, timeout=90,
                              **_hidden_spawn_kwargs())
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, "watch-scan-failed:%s" % type(exc).__name__
    try:
        report = json.loads(proc.stdout.strip())
    except ValueError:
        return None, "watch-scan-non-json(exit=%s)" % proc.returncode
    found = _report_patterns(report)
    # The watcher uses 3/4 for findings, not process failure. A zero-file
    # report or E0 scan-error cannot establish that this parent was clean.
    if (proc.returncode not in (0, 3, 4) or found is None
            or not report["sessions"] or report.get("filesScanned") == 0):
        return None, "watch-scan-unobserved(exit=%s)" % proc.returncode
    return found, "session-file:%s" % session_file


def _diag_candidates(diag_dir: Path) -> list:
    """(mtime, path) pairs newest-first; a file vanishing between rglob and
    stat is skipped instead of raising OSError through dispatch()."""
    pairs = []
    for path in diag_dir.rglob("*.json"):
        try:
            if path.is_file():
                pairs.append((path.stat().st_mtime, path))
        except OSError:
            continue
    pairs.sort(key=lambda pair: pair[0], reverse=True)
    return pairs


def _patterns_from_diag_dir(root: Path, diag_dir: Path) -> tuple:
    """Newest watch report JSON under diag dir; (patterns, note)."""
    if not diag_dir.is_dir():
        return None, "diag-dir-absent:%s" % diag_dir
    candidates = _diag_candidates(diag_dir)
    for _mtime, path in candidates[:8]:
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (isinstance(report, dict) and isinstance(report.get("sessions"), list)
                and (not report["sessions"] or report.get("filesScanned") == 0)):
            # A completed scan of zero files is evidence of no observation,
            # not a clean session and not permission to revive older findings.
            return None, "diag-report-unobserved:%s" % path
        found = _report_patterns(report)
        if found is not None:
            return found, "diag-report:%s" % path
    return None, "diag-dir-empty:%s" % diag_dir


def _rule_for_pattern(pid: str):
    if pid in PATTERN_RULES:
        return PATTERN_RULES[pid], "pattern:%s" % pid
    return None, None


def _rule_for_target(path: str):
    canon = _canon(path)
    raw_name = str(path or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = canon.rsplit("/", 1)[-1]
    ext = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    if ext in JAVA_EXT or name in JAVA_FILES:
        stem = raw_name.rsplit(".", 1)[0]
        cmd = (".\\gradlew.bat test --tests \"*%s*\"" % stem
               if stem and ext in JAVA_EXT
               else ".\\gradlew.bat test --tests <Fqcn>")
        return {"skill": JAVA_RULE["skill"], "cmd": cmd}, "target:java"
    if ext in WEB_EXT or any(m in canon for m in WEB_MARKERS):
        return dict(WEB_RULE), "target:web-display"
    if any(m in canon for m in ORCH_MARKERS):
        return dict(ORCH_RULE), "target:orchestration"
    if ext in PY_EXT:
        return {"skill": PY_RULE["skill"],
                "cmd": "python -B -m py_compile \"%s\"" % path}, \
            "target:python-script"
    return None, None


def dispatch(root: Path, session_file: str = None, target_files=None,
             agent: str = None, diag_dir: str = None,
             patterns_override=None, task_goal: str = "",
             access: str = "read-only") -> dict:
    patterns = []
    evidence = []
    observed = False
    origin = "none"
    parent_state = "not-requested"
    if patterns_override:
        patterns = [{"id": p.strip(), "name": None, "severity": None}
                    for p in patterns_override if p.strip()]
        evidence.append("patterns-flag")
        observed, origin = True, "explicit-patterns"
    else:
        sf = Path(session_file) if session_file else None
        if sf is not None and sf.is_file():
            found, note = _patterns_from_session_file(
                root, sf, agent or _guess_agent(sf))
            observed = found is not None
            patterns.extend(found or [])
            parent_state = "observed" if observed else "unobserved"
            if observed:
                origin = "parent-session"
            evidence.append(note)
        elif sf is not None:
            evidence.append("session-file-missing:%s" % sf)
            parent_state = "missing"
        if not observed:
            ddir = Path(diag_dir) if diag_dir else root / DEFAULT_DIAG_DIR
            if not Path(ddir).is_absolute():
                ddir = root / ddir
            found, note = _patterns_from_diag_dir(root, Path(ddir))
            observed = found is not None
            patterns.extend(found or [])
            origin = "diagnostic-fallback"
            evidence.append(note)

    ranked = sorted(patterns,
                    key=lambda p: (SEVERITY_RANK.get(
                        str(p.get("severity")), 3), str(p.get("id"))))
    seen, unique = set(), []
    for p in ranked:
        if p["id"] not in seen:
            seen.add(p["id"])
            unique.append(p)

    rule, matched = None, None
    for p in unique:
        rule, matched = _rule_for_pattern(p["id"])
        if rule:
            break
        if any(h in str(p.get("name") or "").lower() for h in PATTERN_HINTS):
            rule, matched = dict(PATTERN_RULES["P15"]), \
                "pattern:%s(name-hint)" % p["id"]
            break
    if rule is None:
        for t in target_files or []:
            rule, matched = _rule_for_target(t)
            if rule:
                break
    if rule is None:
        rule, matched = dict(DEFAULT_RULE), "default:unmapped"

    skill_resolution = resolve_skill_target(
        root, rule["skill"], required=True,
        fallbacks=rule.get("fallbacks"))
    if skill_resolution["status"] == "required_missing" or not skill_resolution.get("skill"):
        raise ValueError("required-missing-skill:%s:%s"
                         % (skill_resolution.get("requested"),
                            skill_resolution.get("reason")))
    rule = dict(rule)
    rule["skill"] = skill_resolution["skill"]

    pre_debug, wrapped = _headless_wrap_cmd(rule["cmd"])
    headless_exec = {
        "batRunner": "%s <bat-or-alias> [-- args...]" % HEADLESS_BAT_RUNNER,
        "fileInspector": "%s --slice <path:start:end> [--exists PATH ...]"
                         % HEADLESS_FILE_INSPECTOR,
        "policy": HEADLESS_POLICY,
        "wrapped": wrapped,
        "rawPreDebugCommand": rule["cmd"] if wrapped else None,
    }
    block = [rule["skill"], "Project Root: %s" % root,
             "pre-debug: %s" % pre_debug]
    base_dispatch = {"schemaVersion": SCHEMA, "action": "dispatch",
            "projectRoot": str(root), "patterns": unique,
            "targets": list(target_files or []),
            "evidenceSource": evidence, "matchedRule": matched,
            "observationState": ("observed-findings" if patterns else "observed-empty") if observed else "unobserved",
            "parentObservationState": parent_state, "evidenceOrigin": origin,
            "skill": rule["skill"], "skillResolution": skill_resolution,
            "preDebugCommand": pre_debug,
            "headlessExec": headless_exec,
            "block": block, "injectText": "\n".join(block)}
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        try:
            import devin_fleet_supervisor_helper as sup_helper
            active_fleets = sup_helper.find_active_workspace_fleets(root)
            if active_fleets:
                base_dispatch["activeFleets"] = [
                    {k: f.get(k) for k in ("manifest", "status", "counts", "supervisor")} for f in active_fleets[:5]
                ]
        except (ImportError, OSError, ValueError, TypeError):
            pass
        from scripts.orch.dyn.bridges import recommend_subagent_loadout
        return recommend_subagent_loadout(base_dispatch, task_goal=task_goal, access=access)
    except (ImportError, OSError, ValueError, TypeError):
        return base_dispatch


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    d = sub.add_parser("dispatch")
    d.add_argument("--root", default=str(ROOT))
    d.add_argument("--parent-session-file", default=None,
                   help="parent rollout/transcript jsonl; scanned via "
                        "agent_session_watch.py scan --file")
    d.add_argument("--agent", default=None,
                   choices=("codex", "grok", "devin", "cline", "agy"),
                   help="session-file parser agent (default: filename "
                        "heuristic)")
    d.add_argument("--target-files", default=None,
                   help="comma-separated repo-relative target paths")
    d.add_argument("--diag-dir", default=None,
                   help="watch report dir (default <root>/var/diagnostics)")
    d.add_argument("--patterns", default=None,
                   help="explicit P-id list (P11,P15,...) overriding "
                        "evidence scan — probe/testing hook")
    d.add_argument("--goal", default="", help="optional task goal for loadout tailoring")
    d.add_argument("--access", default="read-only", choices=("read-only", "edit"))
    d.add_argument("--json", action="store_true",
                   help="emit structured JSON instead of the 3-line block")
    args = parser.parse_args(argv)

    targets = []
    if args.target_files:
        targets = [t.strip() for t in args.target_files.split(",")
                   if t.strip()]
    patterns_override = ([p.strip() for p in args.patterns.split(",")
                          if p.strip()] if args.patterns else None)
    try:
        result = dispatch(Path(args.root).resolve(),
                          session_file=args.parent_session_file,
                          target_files=targets,
                          agent=args.agent, diag_dir=args.diag_dir,
                          patterns_override=patterns_override,
                          task_goal=args.goal, access=args.access)
    except (OSError, ValueError) as exc:
        print(json.dumps({"schemaVersion": SCHEMA, "action": "dispatch",
                          "status": "error", "reason": str(exc)},
                         ensure_ascii=False))
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(result["injectText"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
