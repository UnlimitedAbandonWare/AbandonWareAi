"""Per-task work journal for agent handoff continuity on this checkout.

Records who claimed which scope, what was planned/applied/verified, and where
preimage bytes live. A journal is not a lock and not a backup: target-scoped
source leases stay with __patch_drop__/source_edit_session.ps1 and per-change
preimage/postimage bytes stay with scripts/codex_work_checkpoint.py cycle
directories in the same task directory. A journal entry never authorizes an
edit and never proves verification; it records what the calling agent reported.

Storage: data/agent-handoff/codex-autonomy/<taskId>/journal.json. The
"codex-autonomy" directory name is historical; records are agent-neutral and
the agent identity is a recorded field. Per-task files keep concurrent writers
from sharing one mutable record; never append to another task's journal.

Actions (positional, pick exactly one):
  open     create a journal: --task <slug> (auto -xxxxxxxx suffix) or
           --task-id <exactId>, plus --agent + --purpose + repeatable --scope
  note     append one event: --task --kind --text [--ref repeatable] [--commit SHA]
           experience lines: PATTERN:, PITFALL:, FOLLOWUP:
  close    close the journal: --task --result --summary
           [--check-evidence] [--idempotent] [--no-status-doc]
  status   print journal JSON: --task      ('show' is NOT an action -> status)
           [--compact] one-line summary instead of the full JSON journal
  list     list journals [--active] [--compact]
  handoff  build handoff packet: --task [--out] [--resume-card]
           [--acceptance-ref] [--run-ref]

Exit codes: 0 = success (JSON on stdout), 2 = bad arguments or journal-rule
violation (stdout carries {"status":"error","reason":"..."} for rule misses;
argparse usage errors go to stderr).

Related tools/docs:
  scripts/codex_work_checkpoint.py        preimage/postimage cycle bytes
  scripts/agent_scope_lease.py            target-scoped source leases
  scripts/status_doc.py                   docs/PROJECT_STATUS.md section-4 row
  scripts/run_verified_command.py         bound run.json receipt validation
  scripts/task_context.py                 task context locations
  scripts/codex_parallel_lib.py           recent journal scan used by list
  tools/codex-context/resume_card.py      handoff --resume-card generator
  __patch_drop__/source_edit_session.ps1  source-edit lease session
  docs/PROJECT_STATUS.md                  section-4 close rows
  docs/agents-rules/DEMO1-WORK-LEDGER.md           work-ledger procedure
  docs/agents-rules/DEMO1-AGENT-GUARD-COMMON.md    shared agent guard rules
  docs/agents-rules/DEMO1-DEVIN-MULTI-SESSION.md   unique taskId per session
  docs/agents-rules/DEMO1-DEVIN-ONE-TURN-CYCLE.md  one-turn journal cycle
  docs/agents-rules/DEMO1-ENTRY-CARD.md            session entry card
  docs/agents-rules/DEMO1-GOAL-SWITCH.md           goal-switch barrier
  docs/agents-rules/DEMO1-ROUTING-TABLE.md         task-type routing table
"""
from __future__ import annotations

from contextlib import contextmanager
import errno
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))

# [WHY pytk-D01] Heavy or single-path imports load on first attribute access so
# module import and --help pay only for what the invoked action actually uses.
class _LazyModule:
    def __init__(self, target):
        self.__dict__["_target"] = target
        self.__dict__["_module"] = None

    def _load(self):
        module = self.__dict__["_module"]
        if module is None:
            module = self.__dict__["_module"] = __import__(self.__dict__["_target"])
        return module

    def __getattr__(self, name):
        return getattr(self._load(), name)


argparse = _LazyModule("argparse")
ck = _LazyModule("codex_work_checkpoint")
importlib = _LazyModule("importlib.util")
subprocess = _LazyModule("subprocess")

BASE = "data/agent-handoff/codex-autonomy"
SCHEMA = "awx.work_journal.v1"
STATUS_DOC = "docs/PROJECT_STATUS.md"
STATUS_TABLE_KEY = "| 시각(UTC) | taskId |"
KINDS = {"plan", "preserve", "change", "verify", "hold", "external-change",
         "recovery", "report", "info", "lease_conflict", "lease_reclaim"}
RESULTS = {"verified", "partial", "blocked", "abandoned", "superseded"}
SECRET_SUFFIXES = {".key", ".pem", ".pfx", ".p12", ".jks"}
PROTECTED_PARTS = {".git", ".codex", ".secrets"}
TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}")
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,55}")
COMMIT_HEX = r"[0-9a-fA-F]{7,64}"
COMMIT_SHA = re.compile(COMMIT_HEX)
COMMIT_REF = re.compile(r"commit:[ \t]*(" + COMMIT_HEX + r")", re.IGNORECASE)
COMMIT_NOTE = re.compile(
    r"(?<![\w-])(?:auto:committed=|commit:)[ \t]*`?(" + COMMIT_HEX + r")(?![\w-])",
    re.IGNORECASE,
)
EXPERIENCE_FIELDS = {
    "intent": "designIntent",
    "constraint": "constraints",
    "pattern": "reusablePatterns",
    "pitfall": "failedApproaches",
    "failed-approach": "failedApproaches",
    "followup": "followUps",
    "follow-up": "followUps",
    "decision": "decisions",
    "report-ref": "reportRefs",
    "metric-delta": "metricDeltas",
}
EXPERIENCE_LINE = re.compile(
    r"^[ \t]*(?:[-*+][ \t]+)?(" + "|".join(EXPERIENCE_FIELDS) + r"):[ \t]*(.+)$",
    re.IGNORECASE,
)
MAX_EVENTS = 512
MAX_TEXT = 2000
MAX_PURPOSE = 500
MAX_NAME = 120
MAX_REFS = 32
MAX_SCOPE = 64
MAX_JOURNALS = 256
RECENT_JOURNAL_DIRECTORIES = 64
_UPDATE_LOCKS = threading.local()


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def journal_task_id(value):
    ck.require(isinstance(value, str) and TASK_ID.fullmatch(value), "invalid-task-id")
    return value


def ref_path(root, value):
    path = ck.relative_path(root, value)
    parts = [p.casefold() for p in Path(value).parts]
    ck.require(not (set(parts) & PROTECTED_PARTS) and not Path(value).name.startswith(".env")
               and Path(value).suffix.lower() not in SECRET_SUFFIXES, "protected-ref-path")
    return path


def task_dir(root, task_id):
    journal_task_id(task_id)
    return ck.relative_path(root, BASE + "/" + task_id)


def _json_load(data):
    # [WHY cv20-15] Tolerant decode: a BOM'd or partially corrupt UTF-8 journal
    # must produce the file's reason, never a bare decode/io exception.
    return json.loads(data.decode("utf-8-sig", errors="replace"))


def _read_journal(directory, task_id):
    target = directory / "journal.json"
    data = ck.contents(target)
    ck.require(data is not None, "journal-missing")
    ck.require(len(data) <= 256 * 1024, "journal-oversize")
    try:
        journal = _json_load(data)
    except ValueError:
        raise ck.CheckpointError("journal-unparseable") from None
    ck.require(isinstance(journal, dict) and journal.get("schemaVersion") == SCHEMA and journal.get("taskId") == task_id,
               "journal-identity-changed")
    return journal


def load(root, task_id, locked=True):
    # [WHY cv20-15] Read-only callers pass locked=False: save() publishes via a
    # staged file + atomic os.replace, so a status read never sees a torn file
    # and must not queue behind a writer holding journal.lock (close evidence
    # can hold it for a 90s guard subprocess).
    directory = task_dir(root, task_id)
    if not locked:
        return directory, _read_journal(directory, task_id)
    with _journal_update_lock(directory):
        return directory, _read_journal(directory, task_id)


def save(directory, journal):
    journal["updatedAtUtc"] = utcnow()
    staged = directory / (".journal-" + uuid.uuid4().hex + ".tmp")
    try:
        ck.write_json(staged, journal)
        ck.require(staged.stat().st_size <= 256 * 1024, "journal-oversize")
        if journal.get("desktopContinuity") and (directory / "journal.json").exists():
            # Preserve the last *published* generation. Recovery must never promote a staged write.
            previous = _read_journal(directory, journal["taskId"])
            ck.write_json(directory / "journal.previous.json", previous)
        os.replace(staged, directory / "journal.json")
    finally:
        staged.unlink(missing_ok=True)


@contextmanager
def _journal_update_lock(directory, timeout=120):
    """Serialize this task's read/modify/replace; process exit releases the lock.

    Keep the lock file: unlinking it can split waiting writers across inodes.
    Lock ownership comes from the OS handle, never its age or a recorded PID.
    """
    ck.require(directory.is_dir(), "journal-missing")
    held = getattr(_UPDATE_LOCKS, "held", None)
    if held is None:
        held = _UPDATE_LOCKS.held = set()
    key = (os.getpid(), os.path.normcase(str(directory.resolve())))
    if key in held:
        # close evidence calls handoff -> load within this same transaction.
        yield
        return
    with (directory / "journal.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            def acquire():
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            def release():
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            def acquire():
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            def release():
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        deadline = time.monotonic() + timeout
        while True:
            try:
                acquire()
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                ck.require(time.monotonic() < deadline, "journal-update-busy")
                time.sleep(0.05)
        held.add(key)
        try:
            yield
        finally:
            held.remove(key)
            release()


def text_field(value, limit, reason):
    ck.require(isinstance(value, str) and 0 < len(value.strip()) and len(value) <= limit, reason)
    ck.secret_free(value.encode("utf-8"))
    return value.strip()


def ref_list(root, values, limit):
    values = values or []
    ck.require(isinstance(values, list) and len(values) <= limit, "ref-list-bounds")
    for value in values:
        ref_path(root, value)
    return [str(v).replace("\\", "/") for v in values]


def open_journal(root, task_id, agent, purpose, scope):
    root = ck.root_path(root)
    directory = task_dir(root, task_id)
    ck.require(not directory.exists(), "task-dir-already-exists")
    journal = {
        "schemaVersion": SCHEMA,
        "taskId": task_id,
        "agent": text_field(agent, MAX_NAME, "agent-required"),
        "purpose": text_field(purpose, MAX_PURPOSE, "purpose-required"),
        "plannedScope": ref_list(root, scope, MAX_SCOPE),
        "status": "in_progress",
        "result": None,
        "startedAtUtc": utcnow(),
        "updatedAtUtc": utcnow(),
        "endedAtUtc": None,
        "events": [],
    }
    directory.mkdir(parents=True, exist_ok=False)
    with _journal_update_lock(directory):
        save(directory, journal)
    # 조회값은 호출자에게만 전달한다. 새 저널의 결과나 검증 근거로 복사하지 않는다.
    if os.environ.get("CODEX_THREAD_ID") and journal["plannedScope"]:
        try:
            from awx_local_work_memory import lookup
            prior = lookup(root, journal["plannedScope"], recover=True)
            if prior:
                return {**journal, "localMemoryContext": prior}
        except Exception:
            return {**journal, "localMemoryContext": "HOLD: local-memory-lookup"}
    return journal


def _note_refs(root, refs, commit):
    refs = refs or []
    ck.require(isinstance(refs, list) and len(refs) <= MAX_REFS, "ref-list-bounds")
    paths, commits = [], []
    if commit is not None:
        ck.require(isinstance(commit, str) and COMMIT_SHA.fullmatch(commit), "invalid-commit-sha")
        commits.append(commit.lower())
    for ref in refs:
        if isinstance(ref, str) and ref.lower().startswith("commit:"):
            match = COMMIT_REF.fullmatch(ref)
            ck.require(match is not None, "invalid-commit-sha")
            commits.append(match[1].lower())
        else:
            paths.append(ref)
    return ref_list(root, paths, MAX_REFS), list(dict.fromkeys(commits))


def _desktop_source(root, paths):
    """Only explicitly scoped source files. Never hash auth/config or follow links."""
    from agy_dot_relay import fast_file_sha256, fast_git_anchor, tc
    branch, head = fast_git_anchor(root)
    hashes = {}
    for path in paths:
        ck.require(tc.CHECKOUT_PATH_RE.fullmatch(path), "step-source-path-required")
        ref_path(root, path)
        hashes[path] = fast_file_sha256(root, path)
    return {"branch": branch, "head": head, "files": hashes}


def _steps(journal):
    return {e["step"]["id"]: e["step"] for e in journal["events"] if "step" in e}


def _step_record(root, journal, name, state, owner, run_id, paths, after, cycle):
    for value in [name, owner, *(after or [])]:
        journal_task_id(value)
    ck.require(state in ("ACTIVE", "PENDING", "INTERRUPTED", "DONE"), "invalid-step-state")
    ck.require(paths and set(paths) <= set(journal["plannedScope"]), "step-outside-scope")
    ck.require(name not in (after or []) and len(after or []) <= MAX_SCOPE, "invalid-dependency")
    previous = _steps(journal)
    old = previous.get(name, {})
    if run_id:
        journal_task_id(run_id)
    if old.get("state") in ("ACTIVE", "INTERRUPTED"):
        ck.require(owner == old["owner"] and run_id == old["runId"]
                   and state != "PENDING", "preserve-existing-owner-and-run")
        ck.require(set(paths) == set(old["source"]["files"]) and set(after or []) == set(old["after"]),
                   "preserve-existing-scope-and-dependencies")
    ck.require(state != "ACTIVE" or run_id, "active-run-required")
    ck.require(not (run_id and state == "PENDING"), "pending-run-already-bound")
    record = {"id": name, "state": state, "owner": owner, "runId": run_id,
              "after": list(dict.fromkeys(after or [])), "source": _desktop_source(root, paths)}
    if state == "DONE":
        journal_task_id(cycle)
        ck.require(not any(k != name and v.get("cycle") == cycle for k, v in previous.items()),
                   "checkpoint-already-claimed")
        record["cycle"] = cycle
        evidence = _step_evidence(root, journal["taskId"], record)
        ck.require(evidence is not None, "step-checkpoint-not-current")
        record["checkpointSha256"] = evidence
        pins = {dep: previous.get(dep, {}).get("checkpointSha256") for dep in record["after"]}
        ck.require(all(pins.values()), "unverified-prerequisite")
        record["prerequisites"] = pins
    if old.get("state") == "DONE":
        ck.require(state == "DONE" and owner == old["owner"] and run_id == old["runId"]
                   and set(paths) == set(old["source"]["files"])
                   and set(after or []) == set(old["after"]), "completed-step-requires-new-id")
    ck.secret_free(json.dumps(record).encode())
    return record


def _step_evidence(root, task_id, step):
    """Check the entire recorded verification unit, including the pinned receipt."""
    folder = task_dir(root, task_id) / journal_task_id(step["cycle"])
    raw = ck.contents(folder / "checkpoint.json")
    manifest_bytes = ck.contents(folder / "manifest.json")
    if not raw or not manifest_bytes:
        return None
    state, manifest = _json_load(raw), _json_load(manifest_bytes)
    if state.get("run") != folder.relative_to(root).as_posix():
        return None
    paths = step["source"]["files"]
    targets = manifest["targets"]
    if not paths or len(targets) != len(paths) or {t["path"] for t in targets} != set(paths):
        return None
    if any(_current_evidence(state, manifest, manifest_bytes, root, t)["verificationStatus"] != "PASS"
           for t in targets):
        return None
    return ck.digest(raw)


def _read_resume_journal(root, task_id):
    folder = task_dir(root, task_id)
    try:
        return _read_journal(folder, task_id), "CURRENT"
    except ck.CheckpointError as exc:
        if str(exc) not in ("journal-missing", "journal-unparseable"):
            raise
        raw = ck.contents(folder / "journal.previous.json")
        ck.require(raw and len(raw) <= 256 * 1024, "previous-journal-unavailable")
        prior = _json_load(raw)
        ck.require(prior.get("taskId") == task_id and prior.get("schemaVersion") == SCHEMA,
                   "previous-journal-identity-changed")
        return prior, "PREVIOUS_REVIEW_ONLY"


def _resume_actions(root, journal, basis, blocked):
    steps = _steps(journal)
    action, occupied, reusable = {}, set(), set()
    for name, step in steps.items():
        source, state = step["source"], step["state"]
        paths = source["files"]
        reason = "RECONCILE"
        if state in ("ACTIVE", "INTERRUPTED"):
            reason = "PRESERVE_RUN" if state == "ACTIVE" else "REVIEW_INTERRUPTION"
        elif basis == "CURRENT" and paths and all(paths.values()) and source.get("head"):
            try:
                if source == _desktop_source(root, paths) and set(paths) <= set(journal["plannedScope"]):
                    pins = {dep: steps.get(dep, {}).get("checkpointSha256") for dep in step["after"]}
                    if (state == "DONE" and pins == step.get("prerequisites") and all(pins.values())
                            and step["checkpointSha256"] == _step_evidence(root, journal["taskId"], step)):
                        reusable.add(name)
                        reason = "WAIT_DEPENDENCY"
                    elif state == "PENDING":
                        reason = "WAIT_DEPENDENCY"
            except (OSError, ValueError, TypeError, KeyError, ck.CheckpointError):
                pass
        if reason != "WAIT_DEPENDENCY":
            occupied.update(p.casefold() for p in paths)
        action[name] = {"owner": step["owner"], "runId": step["runId"], "action": reason,
                        "paths": list(paths), "after": step["after"], "cycle": step.get("cycle"),
                        "head": source["head"], "state": state}
    # A proof cannot outlive a changed prerequisite, nor overlap a live writer.
    passed = set()
    while True:
        new = {n for n in reusable - passed if set(steps[n]["after"]) <= passed
               and not occupied.intersection(p.casefold() for p in action[n]["paths"])}
        if not new:
            break
        passed.update(new)
    for name in passed:
        action[name]["action"] = "REUSE_SOURCE_CHECK"
    for name, row in action.items():
        if row["action"] != "WAIT_DEPENDENCY" or name in reusable or not set(row["after"]) <= passed:
            continue
        paths = {p.casefold() for p in row["paths"]}
        if occupied & paths:
            row["action"] = "WAIT_OWNER"
        elif journal["status"] != "in_progress" or (blocked and row["owner"].casefold() in ("agy", "antigravity", "antigravity_desktop")):
            row["action"] = "HOLD"
        else:
            row["action"] = "CHECK_ADMISSION"
            occupied.update(paths)
    return action


def resume_plan(root, task_id):
    """Advisory only. No locks on the hot path, no replay, lease transfer or source restore."""
    root = ck.root_path(root)
    journal, basis = _read_resume_journal(root, task_id)
    experience = _handoff_experience(journal, "NOT_CHECKED")
    history = experience["agentContinuity"]
    interruption = journal.get("desktopInterruption", {})
    from agy_dot_relay import fast_git_anchor, acknowledged_resume
    current_head = fast_git_anchor(root)[1]
    handback = bool(interruption and basis == "CURRENT" and acknowledged_resume(root, journal, current_head))
    actions = _resume_actions(root, journal, basis, bool(interruption) and not handback)
    for event in journal["events"]:
        if "step" in event:
            actions[event["step"]["id"]]["summary"] = event["text"][:240]
    plan = {"taskId": task_id, "basis": basis, "status": journal["status"],
            "agent": journal["agent"], "goal": journal["purpose"], "currentHead": current_head,
            "localHandbackMatches": handback,
            "intent": (experience["designIntent"] or [None])[-1], "constraints": experience["constraints"],
            "avoid": history["avoid"], "pattern": history["reuse"], "next": history["nextAction"],
            "latestCommit": history["latestCommit"], "interruption": interruption,
            "steps": actions, "reuse": [n for n, r in actions.items() if r["action"] == "REUSE_SOURCE_CHECK"],
            "ready": [n for n, r in actions.items() if r["action"] == "CHECK_ADMISSION"],
            "authority": "review-only; check current lease, run status, dependencies and capacity before assignment"}
    ck.require(current_head == fast_git_anchor(root)[1], "checkout-changed-during-resume")
    if basis == "CURRENT":
        ck.require(journal == _read_journal(task_dir(root, task_id), task_id), "journal-changed-during-resume")
    ck.secret_free(json.dumps(plan, ensure_ascii=False).encode())
    return plan


def add_note(root, task_id, kind, text, refs, *, commit=None, step=None, state=None,
             owner=None, run_id=None, after=None, cycle=None, conversation_id=None):
    root = ck.root_path(root)
    with _journal_update_lock(task_dir(root, task_id)):
        directory, journal = load(root, task_id)
        if journal["status"] != "in_progress":
            raise ck.CheckpointError("journal-closed",
                                     {"journalStatus": journal["status"],
                                      "journalResult": journal.get("result")})
        ck.require(kind in KINDS, "invalid-event-kind allowed:" + ",".join(sorted(KINDS)))
        ck.require(len(journal["events"]) < MAX_EVENTS, "journal-event-cap")
        text = text_field(text, MAX_TEXT, "note-text-required")
        paths, commits = _note_refs(root, refs, commit)
        event = {
            "at": utcnow(),
            "kind": kind,
            "text": text,
            "refs": paths,
        }
        if commits:
            event["commits"] = commits
        if conversation_id:
            ck.require(str(uuid.UUID(conversation_id)) == conversation_id.lower(), "invalid-desktop-conversation")
            ck.require(journal.get("desktopConversation") in (None, conversation_id.lower()) or kind == "recovery",
                       "conversation-change-requires-owner-recovery")
            journal["desktopConversation"] = conversation_id.lower()
            journal["desktopContinuity"] = True
        if step:
            event["step"] = _step_record(root, journal, step, state, owner, run_id, paths, after, cycle)
            journal["desktopContinuity"] = True
        else:
            ck.require(not any((state, owner, run_id, after, cycle)), "step-required")
            if any(line.strip().lower().startswith(("intent:", "constraint:")) for line in text.splitlines()):
                journal["desktopContinuity"] = True
        journal["events"].append(event)
        save(directory, journal)
    return journal


def _status_cell(text, limit):
    # One table cell: strip pipes/newlines/control chars so the row stays a
    # single `| ... |` line for status_doc.check_row.
    text = re.sub(r"[\x00-\x1f\x7f]", " ", str(text))
    return (text.replace("|", "/").strip() or "-")[:limit].strip() or "-"


def touch_status_doc(root, journal):
    """Append one §4 row to docs/PROJECT_STATUS.md for a closed task.

    Never raises and never blocks the close: the doc write reuses
    status_doc.py read->append-row semantics (fresh sha256 + expect-sha), and
    any miss returns a `warning` dict with a retry hint — an unrecorded close
    is a visible statusDoc warning, not a silent drop.
    """
    try:
        import status_doc as sd
    except ImportError:
        return {"status": "warning", "reason": "status-doc-module-missing",
                "retry": "python -B scripts/status_doc.py read --file docs/PROJECT_STATUS.md --key \"| taskId |\""}
    try:
        path = ck.relative_path(root, STATUS_DOC)
        if not path.is_file():
            return {"status": "skipped", "reason": "status-doc-absent"}
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        scope_list = [str(p) for p in journal.get("plannedScope", [])]
        scope = ", ".join(scope_list[:3])
        if len(scope_list) > 3:
            scope += " +" + str(len(scope_list) - 3)
        summary = ""
        for event in reversed(journal.get("events", [])):
            if event.get("kind") == "report":
                summary = str(event.get("text") or "")
                break
        line = "| {} | {} | {} | {} | {} |".format(
            stamp, journal.get("taskId"), _status_cell(scope, 90),
            _status_cell(summary, 220), journal.get("result"))
        probe = sd.read(str(path), STATUS_TABLE_KEY)
        if probe.get("matches") != 1:
            return {"status": "warning",
                    "reason": "status-table-key-" + ("missing" if not probe.get("matches") else "ambiguous"),
                    "retry": "python -B scripts/status_doc.py append-row --file docs/PROJECT_STATUS.md --after-key \"<§4 header row>\" --expect-sha256 <fresh-sha256> --line-file <row-file>"}
        applied = sd.append_row(str(path), STATUS_TABLE_KEY, line, probe["sha256"])
        if applied.get("status") == "applied":
            return {"status": "applied", "afterSha256": applied.get("afterSha256"),
                    "insertedAfterLine": applied.get("insertedAfterLine")}
        return {"status": "warning", "reason": str(applied.get("reason", "conflict")),
                "retry": "python -B scripts/status_doc.py read --file docs/PROJECT_STATUS.md --key \"| taskId |\" then append-row with the fresh sha256"}
    except (OSError, ValueError, KeyError, TypeError) as error:
        return {"status": "warning", "reason": "status-doc-io:" + str(error)[:160],
                "retry": "python -B scripts/status_doc.py append-row --file docs/PROJECT_STATUS.md --after-key \"| 시각(UTC) | taskId |\" --expect-sha256 <fresh-sha256> --line-file <row-file>"}


def close_journal(root, task_id, result, summary, touch_status=True,
                  check_evidence=False, idempotent=False, *, auto_commit=False,
                  queue_daily=False, commit_dry_run=False, reuse_verify_receipt=None,
                  transition=None, perf_receipt=None, rollback_on_verify_fail=False,
                  checkpoint_on_defer=False):
    root = ck.root_path(root)
    with _journal_update_lock(task_dir(root, task_id)):
        directory, journal = load(root, task_id)
        ck.require(result in RESULTS, "invalid-close-result allowed:" + ",".join(sorted(RESULTS)))
        if journal["status"] == "closed" and idempotent:
            if journal.get("result") != result:
                raise ck.CheckpointError("journal-close-result-mismatch",
                                         {"journalResult": journal.get("result")})
            if check_evidence and result == "verified":
                check_close_evidence(root, task_id)
            return {**journal, "alreadyClosed": True}
        if journal["status"] != "in_progress":
            raise ck.CheckpointError("journal-already-closed",
                                     {"journalStatus": journal["status"],
                                      "journalResult": journal.get("result")})
        # The daily queue cannot preserve a requested risk transition or its evidence.
        if auto_commit and result == "verified" and queue_daily and (
                transition or perf_receipt or rollback_on_verify_fail or checkpoint_on_defer):
            raise ck.CheckpointError("risk-transition-daily-queue-incompatible")
        if check_evidence and result == "verified":
            check_close_evidence(root, task_id)
        journal["events"].append({
            "at": utcnow(),
            "kind": "report",
            "text": text_field(summary, MAX_TEXT, "summary-required"),
            "refs": [],
        })
        journal["status"] = "closed"
        journal["result"] = result
        journal["endedAtUtc"] = utcnow()
        save(directory, journal)
    # 확정된 저널만 대화별 로컬 기억으로 전달한다. 실패해도 원래 종료 판정은 보존한다.
    if os.environ.get("CODEX_THREAD_ID"):
        try:
            from awx_local_work_memory import register
            memory = register(root, task_id)
            if memory:
                journal["localMemory"] = memory
        except Exception:
            journal["localMemory"] = {"status": "HOLD"}
    # The commit helper can call back into the journal, so release journal.lock first.
    advisory = commit_advisory(root, journal)
    interrupted_cp = (auto_commit and result in {"partial", "blocked"}
                      and (transition == "interruption_checkpoint" or checkpoint_on_defer))
    if auto_commit and (result == "verified" or interrupted_cp):
        eff_tr = "interruption_checkpoint" if interrupted_cp else transition
        journal = record_auto_commit(
            root, task_id, advisory, queue_daily and not interrupted_cp, commit_dry_run, reuse_verify_receipt,
            transition=eff_tr, perf_receipt=perf_receipt,
            rollback_on_verify_fail=rollback_on_verify_fail, checkpoint_on_defer=checkpoint_on_defer,
        )
    journal["commitAdvisory"] = advisory
    if touch_status:
        # Report-only field: appended after the journal file is saved so a doc
        # write failure can never reopen or corrupt the closed journal.
        journal["statusDoc"] = touch_status_doc(root, journal)
    return journal


def commit_advisory(root, journal):
    report = {"paths": [], "command": None}
    if not journal.get("plannedScope"):
        return report
    from git_auto_commit_orchestrator import selected_diff
    from git_auto_commit_policy import CycleError, exact_root, safe_regular, selectable
    from git_backlog_triage import overlap, ownership

    try:
        if not exact_root(root):
            return {**report, "deferred": "not-repo-root"}
        scope = sorted({path for path in journal["plannedScope"]
                        if selectable(path) and safe_regular(root, path, missing=True)})
        images = {path: "present" if (root / path).is_file() else None for path in scope}
        dirty = selected_diff(root, scope, images) if scope else []
        if not dirty:
            return report
        blocked, _, _ = ownership(root, journal["taskId"], journal["agent"])
        if any(overlap(path, foreign) for path in dirty for foreign in blocked):
            return {**report, "deferred": "foreign-lease-or-claim"}
        if any(images[path] is None for path in dirty):
            return {**report, "paths": dirty, "deferred": "deletion-requires-explicit-unit"}
    except (CycleError, OSError, TypeError, ValueError) as exc:
        return {**report, "deferred": str(exc) if isinstance(exc, CycleError) else "advisory-unavailable"}
    command = ["python", "-B", "scripts/git_auto_commit_orchestrator.py", "--repo", ".",
               "--task-id", journal["taskId"], "--agent", journal["agent"],
               "--purpose", journal["purpose"][:260], "--auto-verify", "--json"]
    for path in dirty:
        command.extend(("--path", path))
    out = {"paths": dirty, "command": command}
    try:
        import git_auto_commit_risk as risk_mod
        pre_ok, _ = risk_mod.has_valid_pre_backup(root, journal["agent"], journal["taskId"], dirty)
        ev = risk_mod.evaluate_risk(dirty, has_pre_backup=pre_ok)
        out["risk"] = {k: ev[k] for k in ("riskTier", "affectedDomains", "requiresPreBackup", "hasPreBackup", "holdReason")}
    except Exception:
        pass
    return out


def record_auto_commit(root, task_id, advisory, queue_daily, dry_run, reuse_receipt, *,
                       transition=None, perf_receipt=None, rollback_on_verify_fail=False,
                       checkpoint_on_defer=False):
    from git_auto_commit_orchestrator import HELPER_TIMEOUT, VERIFY_TIMEOUT
    from git_auto_commit_policy import CycleError, tool_json

    result = {"outcome": "deferred", "deferred": advisory.get("deferred", "no-uncommitted-owned-paths")}
    command = advisory["command"]
    use_risk_runner = bool(transition or perf_receipt or rollback_on_verify_fail or checkpoint_on_defer)
    risk_hold = (advisory.get("risk") or {}).get("holdReason")
    if command and risk_hold and not use_risk_runner:
        result["deferred"] = risk_hold
    elif command:
        if use_risk_runner and not queue_daily:
            script = "git_auto_commit_risk.py"
            args = ["run", *command[3:]]
            if transition:
                args.extend(("--transition", transition))
            if perf_receipt:
                args.extend(("--perf-receipt", str(perf_receipt)))
            if rollback_on_verify_fail:
                args.append("--rollback-on-verify-fail")
            if checkpoint_on_defer:
                args.append("--checkpoint-on-defer")
            if dry_run:
                args.append("--dry-run")
        else:
            script = "git_auto_commit_orchestrator.py"
            args = list(command[3:])
            try:
                import git_auto_commit_risk as risk_mod
                exp_tr = risk_mod.extract_journal_experience(root, task_id, command[command.index("--agent") + 1], advisory["paths"])
                if exp_tr:
                    args.extend(("--experience-json", json.dumps(exp_tr, ensure_ascii=False)))
            except Exception:
                pass
            if dry_run or queue_daily:
                args.append("--dry-run")
            if queue_daily:
                args.append("--queue-daily")
        if reuse_receipt:
            args.extend(("--reuse-verify-receipt", str(reuse_receipt)))
        try:
            code, payload = tool_json(root, script, args,
                                      24 * VERIFY_TIMEOUT + HELPER_TIMEOUT + 120)
            keep = ("outcome", "committed", "deferred", "receipt", "queuedUnit",
                    "verificationReuse", "risk", "recovery", "rollback", "performance", "deferredCheckpoint")
            result = {key: payload[key] for key in keep if key in payload}
            result["exit"] = code
        except (CycleError, OSError, ValueError):
            result["deferred"] = "orchestrator-result-unavailable"
    sha = result.get("committed")
    if result.get("outcome") == "committed" and sha and COMMIT_SHA.fullmatch(sha):
        text = f"AUTO:committed={sha}"
    elif result.get("outcome") in {"backed_up", "checkpointed"}:
        ref = (result.get("recovery") or {}).get("ref") or "shadow"
        text = f"AUTO:{result['outcome']}={ref}"
    else:
        reason = result.get("deferred") or ("queued-daily" if result.get("queuedUnit")
                                           else "dry-run" if result.get("outcome") == "plan"
                                           else result.get("outcome") or "orchestrator-result-unavailable")
        text = f"AUTO:deferred={reason}"
    event = {"at": utcnow(), "kind": "report", "text": text, "refs": []}
    if sha and COMMIT_SHA.fullmatch(sha):
        event["commits"] = [sha]
    with _journal_update_lock(task_dir(root, task_id)):
        directory, journal = load(root, task_id)
        journal["events"].append(event)
        journal["autoCommit"] = result
        save(directory, journal)
    return journal


def _hidden_subprocess_kwargs():
    # [WHY w15] Helper subprocesses stay console-window-free on Windows; POSIX
    # callers get an empty dict (creationflags is Windows-only).
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def _bounded_tail(text, limit=400):
    return " ".join(str(text or "").split())[:limit]


def check_close_evidence(root, task_id):
    """Opt-in final source check; it neither releases leases nor changes receipts."""
    packet = handoff(root, task_id, write=False)
    evidence = packet["sourceCloseEvidence"]
    ck.require(evidence["status"] == "PASS", "journal-close-evidence-" + evidence["status"])
    paths = sorted(row["path"] for row in evidence["files"])
    ck.require(0 < len(paths) <= MAX_SCOPE, "journal-close-target-set")
    planned = packet.get("plannedScope") or []
    ck.require(not planned or {p.casefold() for p in paths} == {p.casefold() for p in planned},
               "journal-close-incomplete-scope")
    command = [sys.executable, "-B", str(Path(__file__).with_name("agent_scope_lease.py")),
               "--root", str(root), "check", "--strict", "--task", task_id]
    for path in paths:
        command += ["--path", path]
    guard_trace = {"exitCode": None, "stderrTail": "", "error": None}
    try:
        checked = subprocess.run(command, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=90,
                                 **_hidden_subprocess_kwargs())
    except (OSError, subprocess.TimeoutExpired) as error:
        guard_trace["error"] = type(error).__name__
        raise ck.CheckpointError("journal-close-guard-unavailable",
                                 {"guard": guard_trace}) from None
    guard_trace["exitCode"] = checked.returncode
    tail = _bounded_tail(checked.stderr)
    if tail:
        guard_trace["stderrTail"] = tail
    rows = []
    for line in checked.stdout.splitlines():
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                rows.append(value)
        except ValueError:
            pass
    if not (checked.returncode == 0 and rows and rows[-1].get("allowed") is True):
        raise ck.CheckpointError("journal-close-guard-rejected",
                                 {"guard": guard_trace})
    current = handoff(root, task_id, write=False)["sourceCloseEvidence"]
    ck.require(current == evidence, "journal-close-evidence-changed")


def _current_file_digest(path, digest_cache=None):
    if digest_cache is None:
        return ck.digest(ck.contents(path))
    key = str(path)
    if key not in digest_cache:
        digest_cache[key] = ck.digest(ck.contents(path))
    return digest_cache[key]


def _current_evidence(state, manifest, manifest_bytes, root, target, digest_cache=None):
    name = target["path"]
    posts = state.get("postimages")
    posts = posts if isinstance(posts, dict) else {}
    post_recorded = name in posts
    expected = posts[name] if post_recorded else target.get("preimageSha256")
    current = _current_file_digest(ck.relative_path(root, name), digest_cache)
    manifest_matches = (state.get("manifestSha256") == ck.digest(manifest_bytes)
                        and manifest.get("version") == 1 and manifest.get("root") == str(root))
    binding_matches = manifest_matches and current == expected
    status = state.get("status")
    exit_code = state.get("verificationExitCode")
    if status in ("hold", "restoring") or not manifest_matches:
        verdict = "HOLD"
    elif type(exit_code) is int and exit_code != 0:
        verdict = "FAIL"
    elif not binding_matches:
        verdict = "INVALIDATED"
    elif (status == "verified" and post_recorded and type(exit_code) is int
          and exit_code == 0 and isinstance(state.get("commandId"), str)
          and state["commandId"].strip()
          and state.get("verificationEvidenceMode") == "caller-observed"):
        verdict = "PASS"
    else:
        verdict = "NOT_RUN"
    return {"postimageRecorded": post_recorded, "postimageSha256": posts.get(name),
            "currentSha256": current, "sourceBindingBasis": "postimage" if post_recorded else "preimage",
            "sourceBindingMatches": binding_matches, "manifestBindingMatches": manifest_matches,
            "verificationStatus": verdict}


def _recorded_verdict(state):
    """Historical command observation; current file drift cannot rewrite it."""
    code = state.get("verificationExitCode")
    if type(code) is int:
        return "PASS" if code == 0 else "FAIL"
    return "UNKNOWN"


def _acceptance_evidence(root, journal, refs, latest_files):
    """Use the existing full runner validator, then check journal/claim scope.

    This adapter grants no authority. Verifier identity remains caller-declared.
    Receipt integrity is owned only by run_verified_command's validator.
    """
    results = []
    for ref in ref_list(root, refs, MAX_REFS):
        result = {"ref": ref, "status": "NOT_RUN", "verificationKind": None,
                  "provenance": "local-hash-bound; verifier identity caller-declared",
                  "receiptValidation": {"validator": "run_verified_command.validate_bound_receipt", "status": "NOT_RUN"}}
        try:
            claim_bytes = ref_path(root, ref).read_bytes()
            ck.require(len(claim_bytes) <= 256 * 1024, "acceptance-claim-oversize")
            claim = _json_load(claim_bytes)
            kind = claim.get("verificationKind")
            ck.require(kind in ("author-check", "independent-acceptance", "runtime-verification"),
                       "acceptance-kind-missing")
            result["verificationKind"] = kind
            run_path = ref_path(root, claim["runRef"])
            ck.require(run_path.name == "run.json", "acceptance-run-record-name-required")
            raw = run_path.read_bytes()
            ck.require(len(raw) <= 256 * 1024, "acceptance-receipt-oversize")
            ck.require(claim.get("runSha256") == ck.digest(raw), "acceptance-receipt-sha-mismatch")
            receipt = _json_load(raw)
            binding, owner = receipt.get("contractBinding") or {}, receipt.get("ownerRun") or {}
            for field in ("candidateId", "runId", "commandId", "verifierId"):
                ck.require(isinstance(claim.get(field), str) and TASK_ID.fullmatch(claim[field]),
                           "acceptance-identity-missing")
            ck.require(claim["runId"] == receipt.get("runId")
                       and claim["commandId"] == binding.get("commandId")
                       and claim["candidateId"] == binding.get("stageId")
                       and binding.get("taskId") == journal["taskId"]
                       and kind == receipt.get("scope"), "acceptance-identity-mismatch")
            ck.require(claim["verifierId"] == owner.get("agentHost")
                       and (kind != "independent-acceptance" or claim["verifierId"] != journal["agent"]),
                       "acceptance-verifier-mismatch")
            candidates, tests = claim.get("candidateFiles"), claim.get("testFiles")
            ck.require(isinstance(candidates, list) and isinstance(tests, list)
                       and 0 < len(candidates) <= MAX_SCOPE and 0 < len(tests) <= MAX_SCOPE,
                       "acceptance-file-set-missing")
            names = [r["path"] for r in candidates + tests]
            ck.require(all(isinstance(n, str) for n in names)
                       and len({n.casefold() for n in names}) == len(names), "acceptance-file-set-duplicate")
            ck.require(journal.get("plannedScope") and set(journal["plannedScope"]).issubset(set(names)),
                       "acceptance-planned-scope-incomplete")
            test_names = {r["path"] for r in tests}
            expected = {r["path"]: r["currentSha256"] for r in latest_files if r["path"] not in test_names}
            tested_targets = {r["path"]: r["currentSha256"] for r in latest_files if r["path"] in test_names}
            ck.require(expected and {r["path"]: r["sha256"] for r in candidates} == expected
                       and all({r["path"]: r["sha256"] for r in tests}.get(n) == digest
                               for n, digest in tested_targets.items())
                       and sorted(binding.get("sourceFiles", [])) == sorted(r["path"] for r in candidates)
                       and sorted(binding.get("testFiles", [])) == sorted(r["path"] for r in tests),
                       "acceptance-candidate-test-set-mismatch")
            ck.require({r["path"]: r.get("sha256") for r in receipt.get("sourceIdentity", [])}
                       == {r["path"]: r["sha256"] for r in candidates + tests}, "acceptance-tested-sha-mismatch")
            # Retain the existing protected-ref rule before the validator reads
            # the bound contract, source/tests, log or JUnit artifacts.
            for name in names + [receipt["contractPath"]]:
                ref_path(root, name)
            for name in [receipt["log"]] + [r["path"] for r in receipt["resultFiles"]]:
                ref_path(root, (run_path.parent / name).relative_to(root).as_posix())
            from run_verified_command import validate_bound_receipt
            checked = validate_bound_receipt(run_path.parent, expected_phase="GREEN", expected_root=root)
            result["receiptValidation"].update(status="PASS" if checked.get("ok") is True else "INVALIDATED",
                                                 diagnostics=checked.get("diagnostics"))
            ck.require(checked.get("ok") is True, "acceptance-runner-receipt-invalid")
            ck.require(receipt.get("processExit", {}).get("confirmed") is True
                       and type(receipt.get("exitCode")) is int and receipt["exitCode"] == 0
                       and type(receipt.get("verificationExitCode")) is int and receipt["verificationExitCode"] == 0,
                       "acceptance-execution-unconfirmed")
            ck.require(checked.get("report") == receipt and ck.digest(run_path.read_bytes()) == ck.digest(raw),
                       "acceptance-receipt-changed-during-validation")
            result.update(status="PASS", candidateId=claim["candidateId"], runId=claim["runId"],
                          commandId=claim["commandId"], runSha256=ck.digest(raw))
            if kind == "runtime-verification":
                result.update(status="NOT_RUN", reason="source-receipt-does-not-prove-served-runtime")
        except (ck.CheckpointError, OSError, ValueError, KeyError, TypeError, AttributeError, ImportError) as error:
            result.update(status="INVALIDATED", reason=str(error) if isinstance(error, ck.CheckpointError)
                          else "acceptance-unreadable-or-invalid")
        results.append(result)
    return results


def _runner_states(root, journal, refs, latest_files, digest_cache=None):
    """Consume explicit runner refs, with recorded IDs and current file hashes.

    Reading a stored running record cannot prove a child is still alive. This
    does not call status/stop, launch a service or accept another author's work.
    """
    linked = list(refs or [])
    for event in journal.get("events", []):
        if event.get("kind") == "verify":
            linked.extend(ref for ref in event.get("refs", []) if Path(ref).name == "run.json")
    linked = list(dict.fromkeys(linked))
    expected = {r["path"]: r["postimageSha256"] for r in latest_files if r["postimageRecorded"]}
    candidate_scope_complete = bool(latest_files) and all(r["postimageRecorded"] for r in latest_files)
    rows = []
    for ref in ref_list(root, linked, MAX_REFS):
        row = {"recordType": "execution", "ref": ref, "runId": None, "savedStatus": "UNKNOWN",
               "observation": "stored-record-only", "approvalPending": None,
               "failures": None, "failureReasonsStatus": "UNKNOWN", "failureReasonsSource": ref + "#failures",
               "lastCommand": {"commandId": None, "exitCode": None, "status": "UNKNOWN", "action": None}}
        try:
            raw = ref_path(root, ref).read_bytes()
            ck.require(len(raw) <= 256 * 1024, "runner-receipt-oversize")
            receipt = _json_load(raw)
            ck.require(isinstance(receipt.get("runId"), str) and TASK_ID.fullmatch(receipt["runId"]),
                       "runner-run-id-missing")
            code, verification = receipt.get("exitCode"), receipt.get("verificationExitCode")
            confirmed = receipt.get("processExit", {}).get("confirmed") is True
            command_status = "UNKNOWN"
            if ((type(code) is int and code != 0) or (type(verification) is int and verification != 0)
                    or receipt.get("status") == "failed"):
                command_status = "FAIL"
            elif (type(code) is int and code == 0 and type(verification) is int and verification == 0
                  and confirmed and receipt.get("status") == "passed" and receipt.get("failures") == []):
                command_status = "PASS"
            owner, served = receipt.get("ownerRun") or {}, receipt.get("servedReceipt") or {}
            failures = receipt.get("failures")
            reasons_known = isinstance(failures, list) and all(
                isinstance(code, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]{0,199}", code) for code in failures)
            if reasons_known:
                try:
                    ck.secret_free(json.dumps(failures).encode("utf-8"))
                except ck.CheckpointError:
                    reasons_known = False
            row.update(failures=failures if reasons_known else None,
                       failureReasonsStatus="RECORDED" if reasons_known else "UNKNOWN")
            row.update(runId=receipt["runId"], runIdBasis="recorded-execution-run", runSha256=ck.digest(raw),
                       savedStatus=receipt.get("status"), startedAt=receipt.get("startedAt"), endedAt=receipt.get("endedAt"),
                       verificationExitCode=verification, processExitConfirmed=confirmed,
                       commandSha256=receipt.get("commandSha256"),
                       lastCommand={"commandId": owner.get("commandId"), "exitCode": code,
                                    "status": command_status, "action": owner.get("phase")},
                       approvalPending=receipt.get("approvalPending") if type(receipt.get("approvalPending")) is bool else None,
                       servedReceipt={k: served.get(k) for k in ("servedFromRunId", "statusAtServe", "servedAt", "servedSha256")},
                       testCountsBySource=receipt.get("testCountsBySource"),
                       retryOf={k: receipt["retryOf"].get(k) for k in
                                ("runId", "previousStatus", "previousExitCode", "exitObservation", "scope", "commandSha256")}
                                if isinstance(receipt.get("retryOf"), dict) else None)
            identities = receipt.get("sourceIdentity")
            ck.require(isinstance(identities, list), "runner-source-identity-missing")
            bindings = []
            for identity in identities[:200]:
                binding = {"status": "UNKNOWN", "candidateBindingStatus": "NOT_RUN"}
                try:
                    ck.require(identity.get("kind") == "file" and not identity.get("truncated")
                               and identity.get("complete") is not False, "runner-source-incomplete")
                    path = Path(identity["path"])
                    path = (path if path.is_absolute() else Path(receipt["cwd"]) / path).resolve()
                    name = path.relative_to(root).as_posix()
                    current = _current_file_digest(ref_path(root, name), digest_cache)
                    tested = identity.get("sha256")
                    ck.require(isinstance(tested, str) and re.fullmatch(r"[0-9a-f]{64}", tested), "runner-source-sha-missing")
                    binding.update(path=name, testedSha256=tested, currentSha256=current,
                                   status="PASS" if tested == current else "INVALIDATED")
                    if name in expected:
                        binding.update(candidateSha256=expected[name], candidateBindingStatus=(
                            "PASS" if expected[name] == tested == current else "INVALIDATED"))
                except (ck.CheckpointError, OSError, ValueError, KeyError, TypeError, AttributeError):
                    binding["reason"] = "runner-source-incomplete-protected-or-unavailable"
                bindings.append(binding)
            complete = bool(bindings) and len(identities) <= 200 and all(b["status"] == "PASS" for b in bindings)
            covered = {b.get("path") for b in bindings if b["candidateBindingStatus"] == "PASS"}
            row.update(sourceBindings=bindings, sourceBindingsComplete=complete,
                       omittedSourceCount=max(0, len(identities) - 200),
                       candidateCoverageStatus="PASS" if complete and candidate_scope_complete and set(expected).issubset(covered) else "NOT_RUN",
                       candidateCoverageBasis="checkpoint target source hashes only; test scope and acceptance separate",
                       acceptanceStatus="NOT_RUN", acceptanceBasis="command/source observations are not independent acceptance")
        except (ck.CheckpointError, OSError, ValueError, KeyError, TypeError, AttributeError):
            row["reason"] = "runner-receipt-unreadable-or-invalid"
        rows.append(row)
    return rows


def journal_experience(journal):
    """Interpret journal notes and typed references without inferring acceptance."""
    commits = []
    if isinstance(journal.get("commits"), list):
        commits.extend(sha.lower() for sha in journal["commits"]
                       if isinstance(sha, str) and COMMIT_SHA.fullmatch(sha))
    notes = {field: {} for field in EXPERIENCE_FIELDS.values()}
    recent = {}
    prior = [journal.get(field) for field in ("purpose", "summary", "report")]
    if isinstance(journal.get("notes"), list):
        prior.extend(journal["notes"])
    events = journal.get("events")
    for event in [*prior, *(events if isinstance(events, list) else [])]:
        if isinstance(event, str):
            event = {"text": event}
        if not isinstance(event, dict):
            continue
        text = "\n".join(event[field] for field in ("text", "note", "summary", "message", "detail")
                         if isinstance(event.get(field), str))
        stored = event.get("commits")
        if isinstance(stored, list):
            commits.extend(sha.lower() for sha in stored
                           if isinstance(sha, str) and COMMIT_SHA.fullmatch(sha))
        refs = event.get("refs")
        if isinstance(refs, list):
            for ref in refs:
                if isinstance(ref, str) and (match := COMMIT_REF.fullmatch(ref)):
                    commits.append(match[1].lower())
        commits.extend(match[1].lower() for match in COMMIT_NOTE.finditer(text))
        for line in text.splitlines():
            match = EXPERIENCE_LINE.fullmatch(line)
            if not match or not (value := " ".join(match[2].split())):
                continue
            field = EXPERIENCE_FIELDS[match[1].lower()]
            key = value.casefold()
            if key not in notes[field]:
                try:
                    ck.secret_free(value.encode("utf-8"))
                except (ck.CheckpointError, UnicodeEncodeError):
                    continue
                notes[field][key] = value
            recent[field] = notes[field][key][:240]

    return {
        "resolvedCommits": list(dict.fromkeys(commits)),
        **{field: list(values.values()) for field, values in notes.items()},
    }, recent, commits[-1] if commits else None


def _handoff_experience(journal, verification_status):
    experience, recent, latest_commit = journal_experience(journal)
    return {
        **experience,
        "agentContinuity": {
            "taskId": journal["taskId"],
            "reportedBy": journal["agent"],
            "status": journal["status"],
            "basis": "journal-reported",
            "sourceVerification": verification_status,
            "latestCommit": latest_commit,
            "reuse": recent.get("reusablePatterns"),
            "avoid": recent.get("failedApproaches"),
            "nextAction": recent.get("followUps"),
        },
    }


def journal_verification(root, journal):
    """Validate the latest linked GREEN source receipt and retain its actual test count."""
    root = Path(root).resolve()
    verify_events = [e for e in journal.get("events", [])
                     if isinstance(e, dict) and e.get("kind") == "verify"]
    if not verify_events:
        return {"status": "NOT_RUN", "reason": "journal-verify-event-missing"}
    event = verify_events[-1]
    refs = event.get("refs")
    run_refs = list(dict.fromkeys(ref for ref in refs
                                  if isinstance(ref, str) and Path(ref).name == "run.json")) if isinstance(refs, list) else []
    if len(run_refs) != 1:
        reason = "journal-run-ref-missing" if not run_refs else "journal-run-ref-ambiguous"
        return {"status": "NOT_RUN", "reason": reason}
    try:
        run_path = ref_path(root, run_refs[0])
        raw = ck.contents(run_path)
        ck.require(raw is not None and len(raw) <= 256 * 1024, "journal-run-ref-unreadable")
        receipt = _json_load(raw)
        bound = receipt["contractBinding"]
        scope = journal.get("plannedScope")
        names = bound["sourceFiles"] + bound["testFiles"]
        ck.require(scope and set(scope).issubset(names) and bound["taskId"] == journal["taskId"],
                   "journal-run-scope-mismatch")
        ck.require(receipt.get("scope") in ("verification", "author-check", "independent-acceptance"),
                   "journal-run-kind-unsupported")
        for name in [*names, receipt["contractPath"]]:
            ref_path(root, name)
        for name in [receipt["log"], *(r["path"] for r in receipt["resultFiles"])]:
            ref_path(root, (run_path.parent / name).relative_to(root).as_posix())
        from run_verified_command import evidence_executed_tests, validate_bound_receipt
        checked = validate_bound_receipt(run_path.parent, expected_phase="GREEN", expected_root=root)
        ck.require(checked.get("ok") is True and checked.get("report") == receipt
                   and receipt.get("processExit", {}).get("confirmed") is True,
                   "journal-run-receipt-invalid")
        closing = journal.get("endedAtUtc")
        if closing:
            ck.require(datetime.fromisoformat(receipt["endedAt"]) <= datetime.fromisoformat(closing),
                       "journal-run-after-close")
        count = evidence_executed_tests(receipt)
        ck.require(type(count) is int and count > 0, "journal-run-executed-count-missing")
        return {"status": "PASS", "kind": "source-check", "verifiedAt": receipt["endedAt"],
                "verifiedCheckCount": count, "sourceIdentity": receipt["sourceIdentity"],
                "requestedSuites": receipt["expectedSuites"]}
    except (ck.CheckpointError, OSError, ValueError, KeyError, TypeError, AttributeError, ImportError):
        return {"status": "INVALIDATED", "reason": "journal-run-receipt-unbound-or-invalid"}


def handoff(root, task_id, out=None, write=True, acceptance_refs=None, run_refs=None):
    """Compact handoff packet (awx.handoff.v1): goal, approved scope, files with
    current hashes, verification runs, unresolved holds, recovery locations.
    A receiving agent re-verifies current bytes before acting — the packet is a
    map, not proof. Never carries raw conversation or secret values."""
    root = ck.root_path(root)
    directory, journal = load(root, task_id)
    files, runs, unresolved, latest, run_states = [], [], [], {}, []
    digest_cache = {}
    for cycle in sorted(directory.glob("*/checkpoint.json")):
        try:
            checkpoint_bytes = cycle.read_bytes()
            state = _json_load(checkpoint_bytes)
            manifest_bytes = (cycle.parent / "manifest.json").read_bytes()
            manifest = _json_load(manifest_bytes)
        except (OSError, ValueError):
            unresolved.append({"cycle": cycle.parent.name, "status": "hold",
                               "blocking": "checkpoint-unreadable", "targets": []})
            continue
        rel = str(cycle.parent.relative_to(directory)).replace("\\", "/")
        if state.get("run") != cycle.parent.relative_to(root).as_posix():
            unresolved.append({"cycle": rel, "status": "hold",
                               "blocking": "checkpoint-run-mismatch", "targets": []})
            continue
        for target in manifest.get("targets", []):
            evidence = _current_evidence(state, manifest, manifest_bytes, root, target, digest_cache)
            row = {
                "path": target["path"], "cycle": rel,
                "preimageSha256": target.get("preimageSha256"),
                "cycleStatus": state.get("status"),
                "checkpointSha256": ck.digest(checkpoint_bytes),
                "recordedVerificationStatus": _recorded_verdict(state),
                "recordedAtUtc": manifest.get("createdAtUtc") or state.get("updatedAtUtc") or "",
                "startTimeRecorded": bool(manifest.get("createdAtUtc")),
                **evidence,
            }
            files.append(row)
            key = str(target["path"]).casefold()
            order = (str(state.get("updatedAtUtc") or ""), rel)
            if key not in latest or order > latest[key][0]:
                latest[key] = (order, row)
        if "verificationExitCode" in state:
            runs.append({"cycle": rel, "commandId": state.get("commandId"),
                         "exitCode": state.get("verificationExitCode"),
                         "failureClass": state.get("failureClass")})
        run_states.append({"recordType": "checkpoint", "cycle": rel, "runId": state.get("runId"),
                           "checkpointRun": state.get("run") or rel,
                           "runIdBasis": "recorded-execution-run" if state.get("runId") else "UNKNOWN",
                           "savedStatus": state.get("status"), "savedAtUtc": state.get("updatedAtUtc"),
                           "nextAction": state.get("nextAction"),
                           "lastCommand": {"commandId": state.get("commandId"),
                                           "exitCode": state.get("verificationExitCode"),
                                           "status": _recorded_verdict(state), "action": state.get("lastAction")},
                           "approvalPending": state.get("approvalPending") if type(state.get("approvalPending")) is bool else None})
        if state.get("status") in ("prepared", "hold", "restoring", "sealed"):
            unresolved.append({"cycle": rel, "status": state.get("status"),
                               "blocking": state.get("firstBlockingRule"),
                               "targets": [t["path"] for t in manifest.get("targets", [])]})
    latest_files = [entry[1] for _, entry in sorted(latest.items())]
    run_states.extend(_runner_states(root, journal, run_refs, latest_files, digest_cache))
    statuses = {row["verificationStatus"] for row in latest_files}
    if unresolved:
        statuses.add("HOLD" if any(row["status"] in ("hold", "restoring")
                                  for row in unresolved) else "NOT_RUN")
    close_status = next((status for status in ("HOLD", "INVALIDATED", "FAIL", "NOT_RUN")
                         if status in statuses), "PASS" if latest_files else "NOT_RUN")
    lineage = []
    for key in sorted(latest):
        history = sorted((r for r in files if r["path"].casefold() == key),
                         key=lambda r: (r["recordedAtUtc"], r["cycle"]))
        previous, entries = None, []
        for row in history:
            link = "initial" if previous is None else "unlinked"
            if previous is not None:
                if row["preimageSha256"] == previous["postimageSha256"]:
                    link = "postimage"
                elif (previous["cycleStatus"] == "rolled_back"
                      and row["preimageSha256"] == previous["preimageSha256"]):
                    link = "restored-preimage"
            entries.append({"cycle": row["cycle"], "baselineSha256": row["preimageSha256"],
                            "postimageSha256": row["postimageSha256"], "baselineLink": link,
                            "previousCycle": previous["cycle"] if previous else None,
                            "recordedVerificationStatus": row["recordedVerificationStatus"],
                            "currentVerificationStatus": row["verificationStatus"]})
            previous = row
        lineage.append({"path": history[0]["path"], "initialBaselineSha256": history[0]["preimageSha256"],
                        "orderBasis": "manifest-createdAtUtc-or-checkpoint-updatedAtUtc; cycle-tiebreak",
                        "orderStatus": "RECORDED" if all(r["startTimeRecorded"] for r in history) else "INFERRED",
                        "runs": entries})
    # Include explicitly linked execution receipts as well as checkpoints.
    # Current source acceptance remains separate from historical command exits.
    observations = [r["lastCommand"]["status"] for r in run_states]
    procedure_status = ("FAIL" if "FAIL" in observations else
                        "UNKNOWN" if "UNKNOWN" in observations else "PASS" if observations else "NOT_RUN")
    accepted = _acceptance_evidence(root, journal, acceptance_refs, latest_files)
    def acceptance_stage(kind):
        rows = [r for r in accepted if r["verificationKind"] == kind]
        return {"status": ("INVALIDATED" if any(r["status"] != "PASS" for r in rows)
                           else "PASS" if rows else "NOT_RUN"), "receiptCount": len(rows)}
    applied = [r for r in latest_files if r["verificationStatus"] == "PASS"]
    modified = sum(r["postimageSha256"] != r["preimageSha256"] for r in applied)
    unchanged = len(applied) - modified
    application_scope_matches = (bool(latest_files) and
                                 {r["path"] for r in latest_files} == set(journal.get("plannedScope", [])))
    stages = {"planCompletion": {"status": "UNKNOWN", "basis": "not-inferred-from-journal-status"},
              "authorCheck": {"status": close_status, "fileCount": len(latest_files),
                              "basis": "checkpoint-caller-observed"},
              "independentAcceptance": acceptance_stage("independent-acceptance"),
              "sourceApplication": {"status": ("UNKNOWN" if not application_scope_matches else
                                                  close_status if close_status != "PASS" else "PASS" if modified else "NO_CHANGE"),
                                    "modifiedCount": modified if application_scope_matches else 0,
                                    "noChangeCount": unchanged if application_scope_matches else 0,
                                    "plannedScopeMatches": application_scope_matches,
                                    "scope": "checkpoint-declared-targets"},
              "runtimeVerification": {"status": "NOT_RUN",
                                      "reason": "source-receipts-do-not-validate-served-runtime",
                                      "receiptCount": sum(r["verificationKind"] == "runtime-verification" for r in accepted)}}
    packet = {
        "schemaVersion": "awx.handoff.v1",
        "taskId": journal["taskId"], "agent": journal["agent"],
        "purpose": journal["purpose"], "status": journal["status"],
        "result": journal.get("result"), "plannedScope": journal["plannedScope"],
        "generatedAtUtc": utcnow(),
        "files": files, "verificationRuns": runs,
        "runStates": run_states, "sourceLineage": lineage,
        "procedureEvidence": {"status": procedure_status, "basis": "all-recorded-commands; later-PASS-does-not-rewrite-failure"},
        "acceptanceEvidence": accepted, "completionStages": stages,
        "unresolved": unresolved,
        "sourceCloseEvidence": {"status": close_status, "files": latest_files},
        "events": [{"at": e["at"], "kind": e["kind"],
                    "text": e["text"][:500]} for e in journal.get("events", [])[-40:]],
        **_handoff_experience(journal, close_status),
        "recovery": {"taskDir": str(directory.relative_to(root)).replace("\\", "/"),
                     "restore": "codex_work_checkpoint.py restore --run <cycle>"},
        "receiverMust": "re-read files and compare currentSha256 before editing",
    }
    if journal.get("desktopContinuity"):
        resume = resume_plan(root, task_id)
        ck.require(resume["basis"] == "CURRENT" and journal == load(root, task_id)[1],
                   "journal-changed-during-handoff")
        packet["desktopContinuity"] = {
            "currentHead": resume["currentHead"], "interruption": resume["interruption"],
            "steps": list(_steps(journal).values()), "actions": resume["steps"],
            "reuse": resume["reuse"], "ready": resume["ready"],
            "authority": resume["authority"],
        }
    if write:
        out_path = ref_path(root, out) if out else directory / "handoff.json"
        ck.write_json(out_path, packet)
    return packet


# [WHY 2026-10-25] Card+packet publish as one staged pair, packet receipt last:
# [WHY 2026-10-25] a failed packet commit rolls the card back, so a resume pair
# [WHY 2026-10-25] can never reference a card its receipt packet rejected.
def _write_handoff_resume(packet_path, card_path, packet, card_bytes):
    """Stage both files; publish the receipt last and undo an observed commit error."""
    ck.no_links(packet_path)
    previous = ck.contents(card_path)
    nonce = uuid.uuid4().hex
    card_stage = card_path.with_name(card_path.name + "." + nonce + ".tmp")
    packet_stage = packet_path.with_name(packet_path.name + "." + nonce + ".tmp")
    backup = card_path.with_name(card_path.name + "." + nonce + ".before.tmp")
    card_uncommitted = False
    try:
        for path, data in [(card_stage, card_bytes), *([(backup, previous)] if previous is not None else [])]:
            with path.open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        ck.write_json(packet_stage, packet)
        os.replace(card_stage, card_path)
        card_uncommitted = True
        try:
            os.replace(packet_stage, packet_path)
        except OSError:
            if previous is None:
                card_path.unlink()
            else:
                os.replace(backup, card_path)
            card_uncommitted = False
            raise
        card_uncommitted = False
    finally:
        for path in (card_stage, packet_stage):
            path.unlink(missing_ok=True)
        if not card_uncommitted:
            backup.unlink(missing_ok=True)


def list_journals(root, active_only, *, recent_directory_limit=None):
    # [WHY 2026-10-25] Inventory must see exactly what the lane consumer sees — a
    # [WHY 2026-10-25] stale or duplicate journal would otherwise mislead resume;
    # [WHY 2026-10-25] discovery diagnostics expose when the scan was bounded.
    # Share the bounded metadata-first selector with the actual lane consumer.
    from codex_parallel_lib import recent_journals
    root = ck.root_path(root)
    rows, discovery = [], {}
    for journal in recent_journals(root, MAX_JOURNALS, active_only=active_only,
                                   diagnostics=discovery, recent_directory_limit=recent_directory_limit):
        rows.append({
            "taskId": journal.get("taskId"),
            "agent": journal.get("agent"),
            "status": journal.get("status"),
            "result": journal.get("result"),
            "startedAtUtc": journal.get("startedAtUtc"),
            "updatedAtUtc": journal.get("updatedAtUtc"),
            "eventCount": len(journal.get("events", [])),
            "scopeCount": len(journal.get("plannedScope", [])),
            "purpose": str(journal.get("purpose", ""))[:120],
        })
    return {"schemaVersion": "awx.work_journal.list.v1", "activeOnly": active_only,
            "journalRoot": BASE, "tasks": rows, "discovery": discovery}


# [WHY 2026-10-25] dot and Grok Bot scan active autonomy lanes in one grep-able
# [WHY 2026-10-25] line each instead of paging multi-KB JSON; list rows are
# [WHY 2026-10-25] already bounded by list_journals so compact only reformats.
def compact_lines(result, active_only):
    rows = result.get("tasks") or []
    if not rows:
        return ["ACTIVE_JOURNALS=0" if active_only else "JOURNALS=0"]
    return ["{} | {} | {} | files={} | updated={}".format(
        _status_cell(row.get("taskId"), MAX_NAME),
        _status_cell(row.get("status"), 32),
        _status_cell(row.get("agent"), MAX_NAME),
        row.get("scopeCount", 0),
        _status_cell(row.get("updatedAtUtc"), 40)) for row in rows]


def _status_compact_line(journal):
    # [WHY cv20-15] Same pipe-separated lane grammar as `list --compact`; full
    # journal JSON stays the default contract when --compact is absent.
    return "{} | {} | {} | events={} | files={} | updated={}".format(
        _status_cell(journal.get("taskId"), MAX_NAME),
        _status_cell(journal.get("status"), 32),
        _status_cell(journal.get("result") or "-", 32),
        len(journal.get("events") or []),
        len(journal.get("plannedScope") or []),
        _status_cell(journal.get("updatedAtUtc"), 40))


def _error_payload(args, error):
    if not isinstance(error, ck.CheckpointError):
        return {"status": "error", "reason": "journal-io-or-evidence-error"}
    # Keep typed checkpoint diagnostics and the legacy generic failure envelope.
    payload = {"status": "error", "reason": str(error), "action": getattr(args, "action", None)}
    task = getattr(args, "task", None) or getattr(args, "task_id", None)
    if task:
        payload["taskId"] = task
    detail = getattr(error, "detail", None)
    if detail is not None:
        payload["detail"] = detail
    return payload


_EPILOG = """\
실행 예시 (examples):
  python -B scripts/work_journal.py list --active                 진행 중 저널 확인
  python -B scripts/work_journal.py list --active --compact       레인 스캔용 한 줄/저널
  python -B scripts/work_journal.py open --task fix-foo --agent devin-x --purpose "한 줄 목적" --scope scripts/foo.py
  python -B scripts/work_journal.py note --task <taskId> --kind plan --text "계획 한 줄" --ref scripts/foo.py
  python -B scripts/work_journal.py close --task <taskId> --result verified --summary "검증 요약" --no-status-doc
  python -B scripts/work_journal.py status --task <taskId> --compact   한 줄 상태 요약
  python -B scripts/work_journal.py handoff --task <taskId>       handoff.json 패킷 출력

흔한 실수: 'show'라는 action은 없다 -> status 사용. open의 --task는 slug(소문자/
숫자/하이픈)라 -xxxxxxxx 접미사가 자동으로 붙는다; 정확한 ID는 --task-id로.
"""


def main():
    # [WHY cv20-15 pyux] cp949 콘솔/파이프에서 UnicodeEncodeError 방지: stdout/
    # stderr를 UTF-8 + errors='replace'로 고정한다. JSON은 ASCII라 바이트
    # 계약이 그대로이고, compact/stderr의 한글도 UTF-8 소비자에게 온전히 간다.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass

    # [WHY pyux 2026-11-10] 인자 오류 시 올바른 예시 한 줄을 stderr에 덧붙인다.
    # 종료코드 2와 'prog: error: <msg>' 형식은 그대로 유지한다.
    class _JournalArgumentParser(argparse.ArgumentParser):
        def error(self, message):
            self.print_usage(sys.stderr)
            self.exit(2, "%s: error: %s\n" % (self.prog, message) +
                      "hint: actions = open|note|close|status|list|handoff|resume "
                      "('show' 없음 -> status). 예: python -B "
                      "scripts/work_journal.py status --task <taskId>\n")

    parser = _JournalArgumentParser(
        description=__doc__, epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("open", "note", "close", "status", "list", "handoff", "resume"),
                        help="저널 동작 ('show' 없음 -> status 사용)")
    parser.add_argument("--root", default=".")
    parser.add_argument("--task", help="Slug for open (auto-suffixed) or exact taskId otherwise")
    parser.add_argument("--task-id", help="Exact taskId for open (no auto-suffix)")
    parser.add_argument("--agent", help="Worker/agent name recorded at open")
    parser.add_argument("--step", help="note: stable step identifier, scoped to this task")
    parser.add_argument("--conversation-id", help="note: owner-bound Desktop conversation UUID")
    parser.add_argument("--owner", help="note: current step owner")
    parser.add_argument("--state", choices=("PENDING", "ACTIVE", "INTERRUPTED", "DONE"))
    parser.add_argument("--after", action="append", help="note: prerequisite step, repeatable")
    parser.add_argument("--run-id", help="note: retain original execution ID")
    parser.add_argument("--cycle", help="note: verified checkpoint directory for DONE")
    parser.add_argument("--purpose", help="One-line task purpose recorded at open")
    parser.add_argument("--scope", action="append", default=[], help="Planned repo-relative path")
    parser.add_argument("--kind", help="Event kind: " + ",".join(sorted(KINDS)))
    parser.add_argument("--text", help="Event or summary text; env names only, never values")
    parser.add_argument("--ref", action="append", default=[],
                        help="Repo-relative evidence path or, for note, commit:<sha>")
    parser.add_argument("--commit", help="note: reported commit SHA (7–64 hex digits)")
    parser.add_argument("--result", help="Close result: " + ",".join(sorted(RESULTS)))
    parser.add_argument("--summary", help="Closing summary")
    parser.add_argument("--active", action="store_true", help="list: only in_progress tasks")
    parser.add_argument("--recent-journals", action="store_true", help="list: bounded advisory directory sample")
    # [WHY 2026-10-25] --compact/--one-line: one lane line per journal for lane
    # [WHY 2026-10-25] scans; JSON output stays the default contract.
    parser.add_argument("--compact", "--one-line", action="store_true",
                        help="list/status: one '<task_id> | <status> | ... | updated=<ts>' line per journal")
    parser.add_argument("--json", action="store_true",
                        help="explicit JSON stdout (the default contract; overrides --compact)")
    parser.add_argument("--no-status-doc", action="store_true",
                        help="close: skip the PROJECT_STATUS §4 row append")
    parser.add_argument("--out", help="handoff: optional repo-relative output path")
    parser.add_argument("--acceptance-ref", action="append", default=[],
                        help="handoff: exact candidate/source/test/run binding packet (report only)")
    parser.add_argument("--run-ref", action="append", default=[], help="handoff: explicit run_verified_command run.json")
    parser.add_argument("--resume-card", help="handoff: opt-in repo-relative *RESUME.md output; --text/--ref carry caller context")
    parser.add_argument("--latest-instruction-ref", help="resume card: independently confirmed current user reference")
    parser.add_argument("--expected-revision", type=int, help="resume card: independently confirmed current state revision")
    parser.add_argument("--check-evidence", action="store_true",
                        help="close: require current verified checkpoint targets and strict scope check")
    parser.add_argument("--idempotent", action="store_true",
                        help="close: accept an already closed journal with the same result without writing")
    parser.add_argument("--auto-commit", action="store_true", help="close: run the local commit cycle when verified")
    parser.add_argument("--queue-daily", action="store_true", help="close: queue a reviewed dry-run unit")
    parser.add_argument("--commit-dry-run", action="store_true", help="close: preview the local commit")
    parser.add_argument("--reuse-verify-receipt", type=Path, help="close: reuse a fresh bound verification receipt")
    parser.add_argument("--transition", help="close: state-transition trigger for risk-based auto-commit")
    parser.add_argument("--perf-receipt", type=Path, help="close: measured baseline-vs-candidate performance JSON")
    parser.add_argument("--rollback-on-verify-fail", action="store_true", help="close: selectively rollback owned postimages on failure")
    parser.add_argument("--checkpoint-on-defer", action="store_true", help="close: save isolated shadow checkpoint on defer/interruption")
    args = parser.parse_args()
    try:
        ck.require(not args.resume_card or args.action == "handoff", "resume-card-requires-handoff")
        ck.require(not args.acceptance_ref or args.action == "handoff", "acceptance-ref-requires-handoff")
        ck.require(not args.run_ref or args.action == "handoff", "run-ref-requires-handoff")
        ck.require(args.commit is None or args.action == "note", "commit-requires-note")
        ck.require(not args.auto_commit or args.action == "close", "auto-commit-requires-close")
        ck.require(args.auto_commit or not (args.queue_daily or args.commit_dry_run or args.reuse_verify_receipt
                                            or args.transition or args.perf_receipt or args.rollback_on_verify_fail
                                            or args.checkpoint_on_defer),
                   "commit-options-require-auto-commit")
        if args.action == "open":
            if args.task_id:
                task_id = journal_task_id(args.task_id)
            else:
                ck.require(isinstance(args.task, str) and SLUG.fullmatch(args.task),
                           "invalid-task-slug")
                task_id = args.task + "-" + uuid.uuid4().hex[:8]
            ck.require(args.agent and args.purpose, "agent-and-purpose-required")
            result = open_journal(args.root, task_id, args.agent, args.purpose, args.scope)
            try:
                from task_context import locations
                context_root, _, _, context_task = locations(args.root, task_id)
                pointer = context_task / "context/current.json"
                if pointer.is_file():
                    relative = (pointer.relative_to(context_root).as_posix()
                                if pointer.is_relative_to(context_root) else "journal/" + task_id + "/context/current.json")
                    print("[task-context] 이전 문맥: " + relative + " (verify로 신선도 확인)", file=sys.stderr)
            except Exception:
                pass
        elif args.action == "note":
            ck.require(args.task and args.kind and args.text, "task-kind-text-required")
            result = add_note(args.root, args.task, args.kind, args.text, args.ref, commit=args.commit,
                              step=args.step, owner=args.owner, state=args.state, after=args.after,
                              run_id=args.run_id, cycle=args.cycle, conversation_id=args.conversation_id)
        elif args.action == "resume":
            ck.require(args.task, "task-required")
            result = resume_plan(args.root, args.task)
        elif args.action == "close":
            ck.require(args.task and args.result and args.summary, "task-result-summary-required")
            result = close_journal(args.root, args.task, args.result, args.summary,
                                   touch_status=not args.no_status_doc,
                                   check_evidence=args.check_evidence, idempotent=args.idempotent,
                                   auto_commit=args.auto_commit, queue_daily=args.queue_daily,
                                   commit_dry_run=args.commit_dry_run,
                                   reuse_verify_receipt=args.reuse_verify_receipt,
                                   transition=args.transition, perf_receipt=args.perf_receipt,
                                   rollback_on_verify_fail=args.rollback_on_verify_fail,
                                   checkpoint_on_defer=args.checkpoint_on_defer)
        elif args.action == "status":
            ck.require(args.task, "task-required")
            # [WHY cv20-15] status is read-only: skip the writer lock so a
            # query never queues behind a close holding journal.lock.
            _, result = load(ck.root_path(args.root), args.task, locked=False)
            # [WHY 2026-10-25 pattern] --compact prints one summary line and
            # returns before the JSON dump; --json keeps the full contract.
            if args.compact and not args.json:
                print(_status_compact_line(result))
                return 0
        elif args.action == "handoff":
            ck.require(args.task, "task-required")
            # [WHY 2026-10-25] Card is built/budget-checked before any write and each
            # [WHY 2026-10-25] appended fact stays journal-reported / NOT_CHECKED:
            # [WHY 2026-10-25] the card is a resume hint, never verified state.
            if args.resume_card:
                root = ck.root_path(args.root)
                card_path = ref_path(root, args.resume_card)
                ck.require(card_path.name.casefold().endswith("resume.md"), "resume-card-markdown-name-required")
                packet_path = ref_path(root, args.out) if args.out else task_dir(root, args.task) / "handoff.json"
                ck.require(card_path != packet_path, "resume-card-output-overlap")
                generator = Path(__file__).resolve().parent.parent / "tools/codex-context/resume_card.py"
                spec = importlib.util.spec_from_file_location("journal_resume_card", generator)
                resume = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(resume)
                selection = resume.current_task_status(args.task, root, args.latest_instruction_ref, args.expected_revision)
                result = handoff(root, args.task, write=False, acceptance_refs=args.acceptance_ref, run_refs=args.run_ref)
                card = resume.build_card(args.task, root, status_selection=selection)
                facts = ["", "- journal claim: status={} result={} (reported; not current user authority)".format(
                            result["status"], result.get("result")),
                         "- source evidence: {} (checkpoint/current hashes only)".format(result["sourceCloseEvidence"]["status"]),
                         "- deployment/runtime/device: NOT_CHECKED_BY_HANDOFF"]
                if args.text:
                    facts.append("- caller context (caller supplied): " + json.dumps(
                        text_field(args.text, MAX_TEXT, "resume-context-required"), ensure_ascii=False))
                facts += ["- evidence ref: " + ref for ref in ref_list(root, args.ref, MAX_REFS)]
                card = resume.enforce_budget(card + "\n".join(facts) + "\n")
                card_bytes = card.encode("utf-8")
                ck.require(len(card.splitlines()) <= resume.MAX_LINES and len(card_bytes) <= resume.MAX_BYTES,
                           "resume-card-budget-exceeded")
                result["resumeCard"] = {"path": card_path.relative_to(root).as_posix(),
                    "sha256": ck.digest(card_bytes), "bytes": len(card_bytes), "lines": len(card.splitlines()),
                    "generator": "tools/codex-context/resume_card.py", "generatorSha256": ck.digest(generator.read_bytes()),
                    "userStatusBound": selection[3] is not None, "nativeInjection": "NOT_RUN"}
                # Validate both outputs and budget first; selected journals/checkpoints stay read-only.
                _write_handoff_resume(packet_path, card_path, result, card_bytes)
            else:
                result = handoff(args.root, args.task, args.out, acceptance_refs=args.acceptance_ref, run_refs=args.run_ref)
        else:
            recent_limit = RECENT_JOURNAL_DIRECTORIES if args.recent_journals else None
            result = list_journals(args.root, args.active, recent_directory_limit=recent_limit)
            # [WHY 2026-10-25] compact mode prints lane lines and returns before
            # [WHY 2026-10-25] the JSON dump, so consumers of the JSON contract
            # [WHY 2026-10-25] see byte-identical output when the flag is absent.
            if args.compact and not args.json:
                for line in compact_lines(result, args.active):
                    print(line)
                return 0
        print(json.dumps(result, ensure_ascii=True))
        return 0
    except (ck.CheckpointError, OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps(_error_payload(args, error), ensure_ascii=True))
        return 2


if __name__ == "__main__":
    sys.exit(main())
