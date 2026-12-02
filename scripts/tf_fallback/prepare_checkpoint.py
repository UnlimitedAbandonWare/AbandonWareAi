"""Build the TF watchdog's bounded, read-only handoff from a Codex checkpoint."""

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from checkpoint_doctor import check_launch_state, file_digest, read_contract, state_write_lock


def read_small(path, limit):
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise ValueError("checkpoint-path-unverified") from None
    if (not path.is_file() or path.is_symlink() or info.st_size > limit or
            getattr(info, "st_file_attributes", 0) & 0x400):
        raise ValueError("checkpoint-path-unverified")
    file_digest(path)  # Use the same protected-path and ancestor checks as the state doctor.
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("checkpoint-input-too-large")
    return data.decode("utf-8-sig")


def prepare(root, run_dir, reason):
    root = root.absolute()
    run_dir = run_dir.absolute()
    if (reason not in {"ratelimit", "stall", "timeout"} or
            run_dir.parent != root / "var/grokbot-codex-runs"):
        raise ValueError("checkpoint-trigger-unverified")
    native_exit = read_small(run_dir / "exit_code.txt", 32).strip()
    if not re.fullmatch(r"-?[0-9]+", native_exit) or int(native_exit) == 0:
        raise ValueError("checkpoint-terminal-unverified")
    meta = json.loads(read_small(run_dir / "meta.json", 32768))
    binding = meta["continuity"]
    operation = meta["operation"]
    task, revision, digest = binding["taskId"], binding["revision"], binding["stateSha256"]
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", task) or
            not re.fullmatch(r"[a-f0-9]{64}", digest) or
            not re.fullmatch(r"[a-f0-9]{32}", operation["attemptId"]) or
            Path(meta["runDir"]) != run_dir or operation["taskId"] != task or
            operation["revision"] != revision):
        raise ValueError("checkpoint-binding-unverified")
    deadline = datetime.fromisoformat(operation["deadlineUtc"].replace("Z", "+00:00"))
    if (deadline.tzinfo is None or deadline <= datetime.now(timezone.utc) or
            type(operation["taskAttemptNumber"]) is not int or
            type(operation["maxTaskAttempts"]) is not int or
            not 1 <= operation["taskAttemptNumber"] <= operation["maxTaskAttempts"]):
        raise ValueError("checkpoint-operation-expired")
    task_digest = hashlib.sha256(task.encode()).hexdigest()
    if run_dir.name != f"task-{task_digest}-{operation['attemptId']}":
        raise ValueError("checkpoint-run-unverified")
    state = root / "data/agent-handoff/codex-autonomy" / task / "state.md"
    if file_digest(state) != digest:
        raise ValueError("checkpoint-changed")
    doc = read_contract(state)
    ref = doc["instructionRef"]
    if hashlib.sha256(ref.encode()).hexdigest() != operation["instructionRefSha256"]:
        raise ValueError("checkpoint-instruction-unverified")
    if not check_launch_state(root, task, ref, revision, digest)["allowed"]:
        raise ValueError("checkpoint-inactive")
    with state_write_lock(state):
        if file_digest(state) != digest:
            raise ValueError("checkpoint-changed")
        doc = read_contract(state)
        if file_digest(state) != digest:
            raise ValueError("checkpoint-changed")
        if not doc["remaining"] or doc["blockers"]:
            raise ValueError("checkpoint-no-ready-work")
        return {"task": task, "revision": revision, "stateSha256": digest, "run": run_dir.name,
                "reason": reason, "goal": doc["goal"], "remaining": doc["remaining"][0],
                "nextAction": doc["nextAction"]}


def handoff_text(value):
    # Legacy dispatch recognizes write-scope markers even inside sentences.
    # The checkpoint provides text context, and carries no authority to name write targets.
    if (not isinstance(value, str) or not value.strip() or len(value) > 600 or
            re.search(r"(?i)(?:수정\s*(?:허용|대상|범위)|허용\s*파일|pinned|allowed\s*files|"
                      r"source\s*files|test\s*files|comment\s*files|write\s*scope)\s*[:(]", value)):
        raise ValueError("checkpoint-text-refused")
    return " ".join(value.split())


def render(card):
    lines = [
        "# Checkpoint handoff",
        "READ-ONLY",
        "Access: read-only",
        f"Parent task {card['task']} revision {card['revision']}",
        f"Checkpoint SHA256 {card['stateSha256']}",
        f"Previous run {card['run']} ended with {card['reason']}",
        f"Goal — {handoff_text(card['goal'])}",
        f"Remaining acceptance — {handoff_text(card['remaining'])}",
        f"Next action — {handoff_text(card['nextAction'])}",
        "Verify the next step in scope and report evidence to the parent. Do not edit source, "
        "invoke other agents, replay previous commands, or read transcripts or secrets.",
    ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--reason", required=True)
    args = parser.parse_args()
    try:
        card = prepare(args.root, args.run_dir, args.reason)
        brief = render(card)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        print(json.dumps({"ok": False, "reason": "checkpoint-handoff-unverified"}))
        return 5
    print(json.dumps({"ok": True, "brief": brief,
                      "sha256": hashlib.sha256(brief.encode("utf-8")).hexdigest()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
