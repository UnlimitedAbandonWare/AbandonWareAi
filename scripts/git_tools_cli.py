"""Named commands for git_ship_easy; existing helpers retain policy ownership."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

SCRIPTS = Path(__file__).resolve().parent
PR_FIELDS = "number,title,state,url,headRefName,baseRefName,isDraft"
RUN_FIELDS = "databaseId,name,status,conclusion,headSha,headBranch,url,createdAt,updatedAt"


def add_subcommands(parser):
    sub = parser.add_subparsers(dest="command")
    for name in ("status", "snapshot", "guard", "doctor", "explain",
                 "commit-window", "ship", "pr", "ci"):
        p = sub.add_parser(name, help=f"noninteractive {name}")
        # SUPPRESS preserves a value supplied before the subcommand.
        p.add_argument("--root", default=argparse.SUPPRESS)
        p.add_argument("--git-exe", default=argparse.SUPPRESS)
        if name == "snapshot":
            p.add_argument("action", nargs="?", choices=("list", "take", "diff"), default="list")
            p.add_argument("--task-id")
            p.add_argument("--agent")
            p.add_argument("--stage", choices=("pre", "post"), default="pre")
            p.add_argument("--path", action="append", default=[])
        elif name == "doctor":
            p.add_argument("--owned-path", action="append", default=[])
        elif name == "explain":
            p.add_argument("scan", help="existing scanner JSON file")
        elif name == "commit-window":
            p.add_argument("action", nargs="?", choices=("status", "plan", "lock"), default="status")
            p.add_argument("--quiet-minutes", type=int)
        elif name == "ship":
            p.add_argument("--path", action="append", required=True)
            p.add_argument("--message-file", required=True)
            p.add_argument("--task-id")
            p.add_argument("--apply", action="store_true", help="explicit authorized local commit; never pushes")
        elif name in ("pr", "ci"):
            p.add_argument("action", nargs="?", choices=("list", "view"), default="list")
            p.add_argument("number", nargs="?", type=_positive)
            p.add_argument("--repo", help="OWNER/REPO (default: GitHub origin)")
            p.add_argument("--limit", type=_limit)
            if name == "pr":
                p.add_argument("--state", choices=("open", "closed", "merged", "all"))
            else:
                p.add_argument("--branch")
                p.add_argument("--commit", help="filter CI by full commit SHA")


def _positive(value):
    if not value.isdecimal() or int(value) < 1:
        raise argparse.ArgumentTypeError("positive numeric ID required")
    return int(value)


def _limit(value):
    result = _positive(value)
    if result > 100:
        raise argparse.ArgumentTypeError("limit must be 1..100")
    return result


def _run(argv, root, git_exe, timeout=120):
    env = dict(os.environ)
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0",
               AWX_NONINTERACTIVE="1", PYTHONUTF8="1", GH_PROMPT_DISABLED="1",
               GH_NO_UPDATE_NOTIFIER="1", GH_NO_EXTENSION_UPDATE_NOTIFIER="1",
               GH_HOST="github.com")
    git_path = Path(git_exe)
    if git_path.is_absolute():
        env["PATH"] = str(git_path.parent) + os.pathsep + env.get("PATH", "")
    return subprocess.run(argv, cwd=root, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


def _json_output(text):
    try:
        return json.loads(text)
    except ValueError:
        # Some legacy helpers precede their final JSON with a summary.
        lines = text.splitlines()
        return json.loads(lines[-1]) if lines else None


def _result(status, reason="", data=None, code=0, **extra):
    return code, {"status": status, "ok": status == "OK", "reasonCode": reason,
                  "data": data, **extra}


def _python(script, argv, root, git_exe):
    proc = _run([sys.executable, "-B", str(SCRIPTS / script), *argv], root, git_exe)
    try:
        data = _json_output(proc.stdout)
    except (ValueError, IndexError):
        return _result("ERROR", "owner-output-unreadable", code=proc.returncode or 2)
    if not isinstance(data, dict):
        return _result("ERROR", "owner-output-unreadable", code=proc.returncode or 2)
    return _result("OK" if proc.returncode == 0 else "ERROR",
                   "" if proc.returncode == 0 else "owner-command-failed",
                   data, max(1, proc.returncode) if proc.returncode else 0)


def _local(args, root, git_exe):
    name = args.command
    if name == "status":
        return _python("git_ship.py", ["--root", str(root), "--git-exe", git_exe,
                                      "status", "--json"], root, git_exe)
    if name == "guard":
        checks = {}
        code = 0
        # The authoritative staged gate already checks secret patterns.
        for label, script in (("stagedAndSecret", "git_staged_guard.py"),
                              ("optionalLock", "git_optional_lock_scan.py")):
            rc, check = _python(script, ["--root", str(root)], root, git_exe)
            checks[label] = check
            data = check.get("data") or {}
            proven = (data.get("ok") is True if label == "stagedAndSecret" else
                      isinstance(data.get("unprotected"), list) and not data["unprotected"])
            if rc or not proven:
                code = code or rc or 1
        return _result("OK" if code == 0 else "ERROR",
                       "" if code == 0 else "guard-not-clear", checks, code)
    if name == "snapshot":
        if args.action != "list" and (not args.task_id or
                args.action == "take" and (not args.agent or not args.path)):
            return _result("ERROR", "snapshot-owned-scope-required", code=2)
        argv = ["--repo", str(root), args.action]
        for key in ("task_id", "agent"):
            if getattr(args, key):
                argv += ["--" + key.replace("_", "-"), getattr(args, key)]
        if args.action != "list":
            argv += ["--stage", args.stage]
            for path in args.path:
                argv += ["--path", path]
        return _python("agent_git_snapshot.py", argv, root, git_exe)
    if name == "doctor":
        argv = ["--root", str(root), "--json"]
        for path in args.owned_path:
            argv += ["--owned-path", path]
        return _python("git_doctor.py", argv, root, git_exe)
    if name == "explain":
        return _python("git_guard_explain.py", [args.scan, "--root", str(root),
                                               "--staged"], root, git_exe)
    if name == "commit-window":
        argv = ["--root", str(root), args.action]
        if args.action == "plan":
            if args.quiet_minutes is not None:
                argv += ["--quiet-minutes", str(args.quiet_minutes)]
            argv += ["--git", git_exe]
        return _python("git_commit_window.py", argv, root, git_exe)
    # Named ship has no path to the user-facing commit+push workflow.
    argv = ["--repo", str(root), "--message-file", args.message_file]
    for path in args.path:
        argv += ["--path", path]
    if args.task_id:
        argv += ["--task-id", args.task_id]
    if not args.apply:
        argv += ["--dry-run"]
    return _python("agent_git_vibe_commit.py", argv, root, git_exe)


def _repo(args, root, git_exe):
    repo = args.repo
    if not repo:
        proc = _run([git_exe, "--no-optional-locks", "-C", str(root),
                     "config", "--get", "remote.origin.url"], root, git_exe, 20)
        remote = proc.stdout.strip() if proc.returncode == 0 else ""
        match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([^\s?#]+)", remote)
        repo = match.group(1).removesuffix(".git") if match else ""
    if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repo or "") or repo.split("/")[-1] in (".", ".."):
        return None
    return repo


def _gh_error(text, auth=False):
    low = text.lower()
    if re.search(r"(?:http\s*|status(?:\s+code)?[:= ]+)429\b", low) or "rate limit" in low:
        return "RATE_LIMITED", "github-rate-limited"
    if re.search(r"(?:http\s*|status(?:\s+code)?[:= ]+)403\b", low):
        return "FORBIDDEN", "github-forbidden"
    if any(s in low for s in ("connection", "resolve host", "no such host", "timeout", "timed out")):
        return "UNAVAILABLE", "github-network-unavailable"
    if re.search(r"(?:http\s*|status(?:\s+code)?[:= ]+)401\b", low) or any(
            s in low for s in ("not logged", "gh auth login", "invalid token", "token is invalid")):
        return "NEEDS_LOGIN", "github-auth-required"
    return "ERROR", "github-auth-check-failed" if auth else "github-command-failed"


def _github(args, root, git_exe):
    if (args.action == "view") != (args.number is not None):
        return _result("ERROR", "view-requires-id-list-forbids-id", code=2, ghCommands=0)
    if args.action == "view" and (args.limit is not None or
            any(getattr(args, key, None) is not None for key in ("state", "branch", "commit"))):
        return _result("ERROR", "view-list-filters-forbidden", code=2, ghCommands=0)
    if args.command == "ci" and args.commit and not re.fullmatch(r"[0-9a-fA-F]{40}", args.commit):
        return _result("ERROR", "full-commit-sha-required", code=2, ghCommands=0)
    gh = shutil.which("gh")
    if not gh:
        return _result("GH_NOT_INSTALLED", "gh-not-found", code=3,
                       nextCommand="winget install --id GitHub.cli --exact --scope user", ghCommands=0)
    repo = _repo(args, root, git_exe)
    if not repo:
        return _result("ERROR", "github-origin-or-repo-required", code=2, ghCommands=0)
    commands = 0
    try:
        # JSON auth mode exits zero even with authentication issues.
        commands += 1
        auth = _run([gh, "auth", "status", "--active", "--hostname", "github.com"], root, git_exe, 30)
        if auth.returncode:
            state, reason = _gh_error(auth.stderr + auth.stdout, auth=True)
            extra = {"nextCommand": "gh auth login"} if state == "NEEDS_LOGIN" else {}
            return _result(state, reason, code=3, ghCommands=commands, **extra)
        family = "pr" if args.command == "pr" else "run"
        fields = PR_FIELDS if family == "pr" else RUN_FIELDS
        argv = [gh, family, args.action]
        if args.number is not None:
            argv.append(str(args.number))
        else:
            argv += ["--limit", str(args.limit or 20)]
            if family == "pr":
                argv += ["--state", args.state or "open"]
            else:
                if args.branch:
                    argv += ["--branch", args.branch]
                if args.commit:
                    argv += ["--commit", args.commit]
        argv += ["--repo", "github.com/" + repo, "--json", fields]
        commands += 1
        proc = _run(argv, root, git_exe, 30)
        if proc.returncode:
            state, reason = _gh_error(proc.stderr)
            extra = {"nextCommand": "gh auth login"} if state == "NEEDS_LOGIN" else {}
            return _result(state, reason, code=3, ghCommands=commands, **extra)
        data = json.loads(proc.stdout)
        rows = data if args.action == "list" else [data]
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError("invalid gh output shape")
        identity = "number" if family == "pr" else "databaseId"
        if any(type(row.get(identity)) is not int or row[identity] < 1 for row in rows):
            raise ValueError("missing gh object identity")
        # Explicit fields: no auth output, bodies, logs, cookies or tokens.
        rows = [{key: row[key] for key in fields.split(",") if key in row} for row in rows]
        return _result("OK", data=rows if args.action == "list" else rows[0],
                       ghCommands=commands, count=len(rows))
    except subprocess.TimeoutExpired:
        return _result("UNAVAILABLE", "github-timeout", code=3, ghCommands=commands)
    except ValueError:
        return _result("ERROR", "github-output-unreadable", code=2, ghCommands=commands)
    except OSError:
        return _result("UNAVAILABLE", "gh-run-unavailable", code=3, ghCommands=commands)


def dispatch(args, git_exe):
    root = Path(args.root).resolve()
    if args.auto or args.menu or args.plan_only:
        code, result = _result("ERROR", "legacy-flags-with-named-command", code=2)
    else:
        try:
            code, result = (_github if args.command in ("pr", "ci") else _local)(args, root, git_exe)
        except subprocess.TimeoutExpired:
            code, result = _result("ERROR", "owner-timeout", code=3)
        except OSError:
            code, result = _result("ERROR", "owner-run-unavailable", code=3)
    result.update(schemaVersion="awx.git-tools.v1", command=args.command, exitCode=code)
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    print(f"{args.command}: {result['status']} {result['reasonCode']}".rstrip(), file=sys.stderr)
    return code
