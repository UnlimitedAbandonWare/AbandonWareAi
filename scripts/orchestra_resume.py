"""Freeze or check source-bound Orchestra continuation inputs without writing the store."""

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from types import ModuleType

from codex_git_inspect import AMBIENT_GIT_ENV, gate
from run_verified_command import bound_identity, bound_stability, exact_file

SCHEMA = "awx.orchestra-resume.v1"
VALIDATOR = "scripts/orchestra_signal.py"
TOOLS = (
    "scripts/orchestra_resume.py",
    VALIDATOR,
    "scripts/owned_file_lock.py",
    "scripts/central_exec_coordinator.py",
    "scripts/agent_worktree.py",
    "scripts/orchestra_paste.py",
)
SKILL = ".agents/skills/demo1-swe21-sol-orchestrator/SKILL.md"
PROTECTED_PART = re.compile(r"(?i)^(?:auth\.json|\.env.*|\.secrets|\.git)$|secret|token|credential")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def checkout_head(root):
    # Use pipes: the general Git runner creates temporary capture files.
    env = {key: value for key, value in os.environ.items() if key not in AMBIENT_GIT_ENV}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    result = subprocess.run([gate.git_exe(), "--no-optional-locks", "-c", "core.fsmonitor=false",
                             "-C", str(root), "rev-parse", "--show-toplevel", "HEAD"],
                            stdin=subprocess.DEVNULL, capture_output=True, env=env, timeout=10)
    lines = result.stdout.decode("utf-8").splitlines()
    require(result.returncode == 0 and len(lines) == 2, "head-unverified")
    require(Path(lines[0]).resolve(strict=True) == root, "git-root-mismatch")
    require(re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", lines[1]), "head-unverified")
    return lines[1]


def safe_file(root, name):
    require(isinstance(name, str) and all(
        part and part not in (".", "..") and part.rstrip(" .") == part
        and not PROTECTED_PART.search(part) for part in name.split("/")
    ), "protected-or-invalid-path")
    path = exact_file(root, name)
    for component in (path, *path.parents):
        if component == root:
            break
        attrs = component.lstat()
        require(not (getattr(attrs, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
                "reparse-path")
    require(path.stat().st_size <= 4 * 1024 * 1024, "evidence-file-too-large")
    return path


def read_signal(root, store, signal_id, validator):
    require(isinstance(signal_id, str) and re.fullmatch(r"[0-9a-f]{12}", signal_id),
            "invalid-signal-id")
    base = root / store
    hits = [p for section in ("inbox", "outbox") for p in (base / section).glob("*/" + signal_id + ".json")]
    archived = base / "archive" / (signal_id + ".json")
    if archived.exists() or archived.is_symlink():
        hits.append(archived)
    require(len(hits) == 1, "missing-or-ambiguous-signal")
    relative = hits[0].relative_to(root).as_posix()
    path = safe_file(root, relative)
    doc, _, fingerprint = validator.read_signal_snapshot(path)
    require(doc.get("id") == signal_id and not validator.validate_signal(doc), "invalid-signal")
    return doc, {"path": relative, "sha256": fingerprint["sha256"]}


def observe(root, identity, expected=None):
    receiver = identity["receiver"]
    store = identity["store"]
    require(receiver in ("agy", "codex"), "invalid-receiver")
    require(isinstance(store, str) and re.fullmatch(r"[a-zA-Z0-9._/-]+", store)
            and all(p not in ("", ".", "..") for p in store.split("/")), "invalid-store")
    require(identity["parentId"] != identity["signalId"], "self-parent")
    start_head = checkout_head(root)
    if expected is not None:
        require(start_head == expected["sourceCommit"], "source-commit-changed")
    tool_stats = bound_stability(root, TOOLS)
    tools = bound_identity(root, TOOLS)
    if expected is not None:
        require(tools == expected["tools"], "tool-revision-changed")
    validator_path = safe_file(root, VALIDATOR)
    require(validator_path.resolve().parent == Path(__file__).resolve().parent, "validator-root-mismatch")
    code = validator_path.read_bytes()
    validator_sha = digest(code)
    require(next(row["sha256"] for row in tools if row["path"] == VALIDATOR) == validator_sha,
            "validator-changed-before-execution")
    if expected is not None:
        require(expected["executedValidatorSha256"] == validator_sha, "validator-revision-changed")
    validator = ModuleType("orchestra_signal")
    validator.__file__ = str(validator_path)
    exec(compile(code, str(validator_path), "exec"), validator.__dict__)

    signal, signal_record = read_signal(root, store, identity["signalId"], validator)
    parent, parent_record = read_signal(root, store, identity["parentId"], validator)
    require(signal["fromTask"] == parent["fromTask"] == identity["taskId"]
            and isinstance(identity["taskId"], str) and identity["taskId"], "task-mismatch")
    require(signal["parentId"] == parent["id"] and signal["id"] in parent["children"], "lineage-mismatch")
    require(signal.get("continuation") is True and signal["status"] != "dropped"
            and signal["from"] == ("codex" if receiver == "agy" else "agy")
            and signal_record["path"] == f"{store}/inbox/{receiver}/{signal['id']}.json"
            and signal["kind"] in ("codex-brief", "patch-report", "verify-finding")
            and "methodPolicy" not in signal, "direction-mismatch")

    paths = sorted(set(signal["files"] + [SKILL]) - set(TOOLS))
    for path in paths:
        safe_file(root, path)
    source_stats = bound_stability(root, paths)
    sources = bound_identity(root, paths)
    signals = [parent_record, signal_record]
    current_signals = [read_signal(root, store, row["id"], validator)[1] for row in (parent, signal)]
    require(checkout_head(root) == start_head and bound_stability(root, TOOLS) == tool_stats
            and bound_stability(root, paths) == source_stats
            and current_signals == signals,
            "inputs-changed-during-check")
    return {"schemaVersion": SCHEMA, "identity": identity, "sourceCommit": start_head,
            "signals": signals, "tools": tools, "sources": sources, "executedValidatorSha256": validator_sha}


def check(root, receipt_path, expected_sha):
    payload = safe_file(root, receipt_path).read_bytes()
    require(digest(payload) == expected_sha, "checkpoint-fingerprint-mismatch")
    expected = json.loads(payload.decode("utf-8-sig"))
    require(expected.get("schemaVersion") == SCHEMA, "unsupported-checkpoint-version")
    actual = observe(root, expected["identity"], expected)
    for key, reason in (("signals", "signal-revision-changed"), ("sources", "source-preimage-changed")):
        require(actual[key] == expected[key], reason)
    return {**actual, "checkpointSha256": expected_sha, "status": "PASS"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    freeze = actions.add_parser("freeze", help="print the current revision of an existing continuation")
    for option in ("task", "parent", "signal", "receiver", "store"):
        freeze.add_argument("--" + option, required=True)
    verify = actions.add_parser("check", help="verify an existing frozen revision")
    verify.add_argument("--receipt", required=True)
    verify.add_argument("--expect-sha256", required=True, help="SHA-256 supplied by the sender")
    args = parser.parse_args(argv)
    try:
        root = Path.cwd().resolve(strict=True)
        result = check(root, args.receipt, args.expect_sha256) if args.action == "check" else observe(
            root, {"taskId": args.task, "parentId": args.parent, "signalId": args.signal,
                   "receiver": args.receiver, "store": args.store})
    except (ValueError, OSError, KeyError, TypeError, AttributeError, RuntimeError, subprocess.TimeoutExpired) as error:
        reason = str(error) if type(error) is ValueError and re.fullmatch(r"[a-z-]+", str(error)) else "invalid-or-unreadable-checkpoint"
        print(json.dumps({"schemaVersion": SCHEMA, "status": "HOLD", "reason": reason}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
