"""Run the named local actions available to the scoped Grok CLI profile."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
PREFIX = "python -B scripts/grok_scoped_exec.py "
ACTIONS = {
    "git-status": ("scripts/git_ship_easy.py", "status"),
    "git-policy": ("scripts/conditional_local_git.py", "check", "--", "git", "status"),
    "commit-window": ("scripts/git_ship_easy.py", "commit-window", "status"),
    "worktrees": ("scripts/agent_worktree.py", "list"),
    "fleet-health": ("data/agent-handoff/git-auto-20261129/watch_git_auto_fleet.py", "--once"),
}


def cadence_binding():
    task = os.environ.get("AWX_GROK_CADENCE_TASK", "")
    plan = os.environ.get("AWX_GROK_CADENCE_PLAN", "")
    if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", task) and re.fullmatch(r"[a-f0-9]{64}", plan):
        return task, plan
    return None


def allowed_hook_call(root, event, command):
    actions = (*ACTIONS, "python-check 0", "python-check 1")
    if cadence_binding():
        actions += ("cadence-wake",)
    if not command.startswith(PREFIX) or command[len(PREFIX):] not in actions:
        return False
    if event.get("toolInputTruncated") or event.get("tool_input_truncated"):
        return False
    args = event.get("toolInput") or event.get("tool_input")
    if not isinstance(args, dict) or args.get("command") != command:
        return False
    if any(event.get(key) is not None and event[key] != args for key in ("toolInput", "tool_input")):
        return False
    cwd_keys = ("cwd", "workdir", "working_directory", "workingDirectory", "current_dir")
    for key in cwd_keys:
        value = args.get(key)
        if value in (None, "", "."):
            continue
        if not isinstance(value, str) or os.path.normcase(value.rstrip("/\\")) != os.path.normcase(str(root)):
            return False
    background_keys = ("is_background", "run_in_background", "runInBackground", "background", "detach")
    timeout = args.get("timeout")
    return (not any(args.get(key) for key in background_keys) and args.get("block_until_ms") is None
            and (timeout is None or (type(timeout) is int and timeout > 0)))


def run_child(path, arguments=(), *, isolated=False):
    started = time.monotonic()
    argv = [sys.executable, *(["-I"] if isolated else []), "-B", str(path), *arguments]
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        with subprocess.Popen(argv, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr) as child:
            try:
                code = child.wait(timeout=120)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
                code = 124
            stdout.seek(0)
            output = stdout.read(512_001)
    return {"childPid": child.pid, "childExit": code, "elapsedMs": round((time.monotonic() - started) * 1000),
            "stdoutSha256": hashlib.sha256(output).hexdigest()}, output


def python_check(value):
    # The input is data in a trusted template. This path never evaluates model-supplied code.
    program = f"value = {value}\nprint(value + 41)\nraise SystemExit(0 if value == 1 else 3)\n"
    with tempfile.TemporaryDirectory(prefix="awx-grok-check-") as directory:
        script = Path(directory) / "check.py"
        script.write_text(program, encoding="utf-8")
        receipt, output = run_child(script, isolated=True)
    receipt.update(scriptSha256=hashlib.sha256(program.encode()).hexdigest(),
                   result=int(output.strip()) if output.strip() in {b"41", b"42"} else None)
    receipt["reason"] = "check_input_zero" if receipt["childExit"] == 3 and value == 0 else ""
    if receipt["childExit"] == 0 and receipt["result"] != 42:
        receipt["reason"] = "output_unverified"
    return receipt


def owner_fields(action, data):
    if not isinstance(data, dict):
        return None
    schema = data.get("schemaVersion")
    if action == "fleet-health" and data.get("ok") is True:
        return {key: data[key] for key in ("status", "counts", "supervisor")}
    if action == "git-policy" and schema == "awx.conditional-local-git.v1" and data.get("ok") is True:
        return {"verdict": data["verdict"]} if data.get("verdict") == "allow-local" else None
    if action == "worktrees" and schema == "awx.agent-worktree.v1" and isinstance(data.get("worktrees"), list):
        return {"worktreeCount": len(data["worktrees"])}
    if schema != "awx.git-tools.v1" or data.get("ok") is not True or not isinstance(data.get("data"), dict):
        return None
    result = data["data"]
    if action == "commit-window" and result.get("state") in {"open", "closed", "expired"}:
        return {"commitWindowState": result["state"]}
    if action == "git-status" and result.get("ok") is True:
        counts = {key: result.get(key) for key in ("changedCount", "stagedCount", "ahead", "behind")}
        lock = result.get("indexLock")
        if isinstance(lock, dict) and type(lock.get("present")) is bool:
            return {**{key: value for key, value in counts.items() if type(value) is int},
                    "indexLockPresent": lock["present"]}
    return None


def wake_cadence():
    binding = cadence_binding()
    if not binding:
        return {"childExit": 2, "reason": "cadence_scope_missing"}
    task, plan = binding
    shell = Path(os.environ["WINDIR"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    argv = [str(shell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(ROOT / "scripts/grok_fleet_schedule.ps1"), "-Action", "Kick",
            "-TaskId", task, "-ExpectedPlanSha256", plan]
    start = time.monotonic()
    with subprocess.Popen(argv, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as child:
        try:
            output, _ = child.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate(timeout=5)
            return {"childExit": 124, "reason": "cadence_wake_timeout"}
    try:
        data = json.loads(output)
    except ValueError:
        data = {}
    receipt = {"childPid": child.pid, "childExit": child.returncode, "elapsedMs": round((time.monotonic() - start) * 1000)}
    if (child.returncode == 0 and data.get("taskName") == "AWX-GrokFleet-" + task
            and (data.get("configured") or {}).get("planSha256") == plan):
        receipt.update(ownerOutputVerified=True, taskId=task, wakeRequested=data.get("wakeRequested") is True)
    else:
        receipt["reason"] = "cadence_wake_unverified"
    return receipt


def run_action(action, value):
    if action == "python-check":
        return python_check(value)
    if action == "cadence-wake":
        return wake_cadence()
    script, *arguments = ACTIONS[action]
    receipt, output = run_child(ROOT / script, arguments)
    try:
        data = json.loads(output)
    except ValueError:
        data = None
    fields = owner_fields(action, data)
    if fields is not None:
        receipt["ownerOutputVerified"] = True
        receipt.update(fields)
    elif receipt["childExit"] == 0:
        receipt["reason"] = "output_unverified"
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=(*ACTIONS, "python-check", "cadence-wake"))
    parser.add_argument("value", nargs="?", type=int, choices=(0, 1))
    args = parser.parse_args()
    if (args.action == "python-check") != (args.value is not None):
        parser.error("only python-check takes a value")
    try:
        receipt = run_action(args.action, args.value)
    except (OSError, subprocess.SubprocessError):
        receipt = {"childExit": None, "reason": "child_unavailable"}
    receipt["action"] = args.action
    receipt["ok"] = receipt["childExit"] == 0 and not receipt.get("reason")
    print(json.dumps(receipt))
    return 0 if receipt["ok"] else receipt["childExit"] or 2


if __name__ == "__main__":
    sys.exit(main())
