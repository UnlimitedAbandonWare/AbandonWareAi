"""Bind the existing continuity contract to one Codex or Antigravity execution."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

import checkpoint_doctor as doctor
from central_exec_coordinator import CoordError, Store
from demo1_vibe_skill_router import local_environment_intake

ROOT = Path(__file__).resolve().parents[1]
TASKS = Path("data/agent-handoff/codex-autonomy")
BINDINGS = Path("var/task-completion-gate")
IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}")
MAX_CONTINUATIONS = 16
POST_COMPACT_CONTEXT_LIMIT = 1200
WORK_STATES = {"PENDING", "RUNNING", "PARTIAL", "BLOCKED", "VERIFYING", "COMPLETED"}
RECOVERY_KINDS = {"source-check", "focused-test", "isolated-repro", "independent-review"}
RECOVERY_ROOTS = {"scripts", "docs", "src", "main", "tools", "tests", ".agents"}
RECOVERY_SUFFIXES = {".py", ".ps1", ".java", ".md", ".js", ".ts", ".cjs", ".tsv", ".txt"}
STOP_STATES = {"blocked", "blocked_auth", "blocked_rate_limit", "hold", "paused", "stopped",
               "cancelled", "canceled", "interrupted", "paused-by-user", "stopped-by-user"}
STOP_RESULT = re.compile(
    r"^[ \t]*(?:RESULT|LOOP_STATE):[ \t]*(?:BLOCKED(?:_AUTH|_RATE_LIMIT)?|HOLD|PAUSED|STOPPED|CANCELLED|CANCELED)\b",
    re.I | re.M)
RESUME_MARKER = "AWX_RESUME"
RESUME_REQUEST = re.compile(r"AWX_RESUME ([A-Za-z0-9][A-Za-z0-9_.-]{0,119}) (user:[^\s]{1,256}) ([1-9][0-9]{0,9}) ([0-9a-f]{64})")
STOP_PROVIDER_CODES = {"401", "403", "429"}
STOP_API_FAILURE = re.compile(r"^\[API 실패: [^\]\r\n]+\][^\r\n]*\(status: (?:401|403|429)\)[ \t]*\r?$", re.M)
CONTINUE_INDEPENDENT_LANES = "CONTINUE_INDEPENDENT_LANES"
ADVISORY_RESULT_KEYS = {"nextLaneGuidance"}
LANE_KEYED_ID = re.compile(
    r"(?:lane(?:[_ -]?id)?|work(?:[_ -]?item)|item)[\"']?\s*[:=]\s*[\"']?"
    r"([A-Za-z0-9][A-Za-z0-9_.-]{0,119})", re.I)
PROTECTED_NAMES = {".auth", ".codex", ".git", ".secrets", "auth.json", "credentials.json", "secrets.json"}
# The installed Antigravity CLI emits NO_TOOL_CALL for a normal text response.
AGY_NORMAL_STOPS = {"model_stop", "NO_TOOL_CALL"}
AGY_RECOVERABLE = re.compile(
    r"resource.?exhausted|quota|rate.?limit|\b429\b|context.{0,16}(limit|length|window|exhaust)"
    r"|max.steps|deadline.exceeded|timed?.?out", re.I)
AGY_NO_HANDOFF = re.compile(r"cancel|interrupt(ed|ion)|\b401\b|\b403\b|unauthorized|forbidden", re.I)


def safe_path(root, relative):
    path = root / relative
    if path.resolve() != path:
        raise ValueError("completion-path-redirected")
    return path


def task_path(root, task):
    return safe_path(root, TASKS / task / "state.md")


def binding_store(root, platform, session, execution):
    if platform not in {"codex", "agy"} or not all(
            isinstance(value, str) and IDENTITY.fullmatch(value) for value in (session, execution)):
        raise ValueError("completion-execution-invalid")
    key = hashlib.sha256(f"{platform}:{session}:{execution}".encode()).hexdigest()
    return Store(safe_path(root, BINDINGS / key))


def get_binding(store):
    path = store.state_path
    if not path.is_file():
        return None
    if path.is_symlink() or path.stat().st_size > doctor.MAX_STATE_BYTES:
        raise ValueError("completion-binding-invalid")
    binding = json.loads(path.read_bytes())
    if (not isinstance(binding, dict) or not isinstance(binding.get("task"), str)
            or not IDENTITY.fullmatch(binding["task"]) or not isinstance(binding.get("seen"), list)
            or not isinstance(binding.get("sources", []), list)
            or binding.get("reflectionTarget", "main") not in ("main", "dev")
            or not binding.get("instruction") or not binding.get("environment")):
        raise ValueError("completion-binding-invalid")
    return binding


def save_binding(store, binding):
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=store.dir, delete=False) as stream:
            staged = Path(stream.name)
            stream.write(json.dumps(binding, ensure_ascii=True).encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, store.state_path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def source_path(root, relative):
    path = Path(relative)
    if (not path.parts or path.is_absolute() or path.drive or ".." in path.parts
            or any(part in PROTECTED_NAMES or part.startswith(".env") for part in map(str.lower, path.parts))):
        raise ValueError("completion-source-path-invalid")
    return safe_path(root, path)


def intent_digest(doc):
    return hashlib.sha256(json.dumps([doc["goal"], doc["nonGoals"]],
                                     sort_keys=True).encode()).hexdigest()


def required_deliveries(doc):
    return sorted({
        hashlib.sha256(json.dumps([artifact["id"], delivery["method"], delivery["destination"],
                                   delivery["environment"]]).encode()).hexdigest()
        for artifact in doc["deliverables"] for delivery in artifact["deliveries"]
        if delivery["required"] and delivery["status"] not in {"CANCELLED", "SUPERSEDED"}
    })


def matches_contract(binding, doc):
    return ((doc["taskId"], doc["instructionRef"]) == (binding["task"], binding["instruction"])
            and binding.get("intentSha256", intent_digest(doc)) == intent_digest(doc)
            and set(binding.get("requiredDeliveries", [])) <= set(required_deliveries(doc)))


def saved_progress(root, session, anchor):
    if anchor["seen"]:
        return anchor
    execution = anchor.get("execution")
    if not isinstance(execution, str) or not IDENTITY.fullmatch(execution) or execution == "session-anchor":
        return anchor
    # Legacy writers persisted seen/pivoted on the active turn under the same anchor lock.
    turn = get_binding(binding_store(root, "codex", session, execution))
    fields = ("task", "instruction", "environment", "intentSha256", "sources", "fleetManifest", "reflectionTarget")
    if turn and all(turn.get(field) == anchor.get(field) for field in fields):
        return turn
    return anchor


def arm(root, platform, session, execution, task, instruction, environment, sources=(), fleet_manifest=None,
        reflection_target=None):
    if not IDENTITY.fullmatch(task) or not IDENTITY.fullmatch(environment):
        raise ValueError("completion-task-or-environment-invalid")
    store = binding_store(root, platform, session, execution)
    doc = doctor.read_contract(task_path(root, task))
    if (doc["taskId"], doc["instructionRef"], doc["taskStatus"]) != (task, instruction, "active"):
        raise ValueError("completion-arm-state-mismatch")
    obligations = required_deliveries(doc)
    if not obligations:
        raise ValueError("completion-required-deliverables-missing")
    paths = sorted({source_path(root, relative).relative_to(root).as_posix() for relative in sources})
    if len(paths) > 20:
        raise ValueError("completion-sources-too-many")
    binding = {"task": task, "instruction": instruction, "environment": environment, "execution": execution,
               "sources": paths, "seen": [], "intentSha256": intent_digest(doc),
               "requiredDeliveries": obligations}
    if reflection_target is not None:
        if reflection_target not in {"main", "dev"}:
            raise ValueError("completion-reflection-target-invalid")
        binding["reflectionTarget"] = reflection_target
    if fleet_manifest:
        from devin_fleet_progress import handoff_plan
        manifest = source_path(root, fleet_manifest)
        if platform != "codex" or manifest.parent != task_path(root, task).parent:
            raise ValueError("completion-fleet-task-mismatch")
        handoff_plan(root, manifest)
        binding["fleetManifest"] = manifest.relative_to(root).as_posix()
    anchor = (binding_store(root, platform, session, "session-anchor")
              if platform == "codex" and execution != "session-anchor" else None)
    with anchor.mutex(blocking=False) if anchor else nullcontext():
        anchored = get_binding(anchor) if anchor else None
        if anchored and anchored["task"] == task and anchored["instruction"] == instruction:
            if (not matches_contract(anchored, doc) or anchored["environment"] != environment
                    or (paths and not set(anchored.get("sources", [])) <= set(paths))
                    or (reflection_target and anchored.get("reflectionTarget", "main") != reflection_target)
                    or (fleet_manifest and anchored.get("fleetManifest")
                        and anchored["fleetManifest"] != binding["fleetManifest"])):
                raise ValueError("completion-resume-contract-changed")
            if not paths:
                binding["sources"] = anchored.get("sources", [])
            if anchored.get("reflectionTarget"):
                binding.setdefault("reflectionTarget", anchored["reflectionTarget"])
            if anchored.get("fleetManifest"):
                binding.setdefault("fleetManifest", anchored["fleetManifest"])
            progress = saved_progress(root, session, anchored)
            binding.update(seen=progress["seen"], pivoted=progress.get("pivoted", False),
                           legacySeen=progress.get("legacySeen"),
                           fleetSeen=anchored.get("fleetSeen", []),
                           usedProbes=sorted(set(anchored.get("usedProbes", []))
                                             | set(progress.get("usedProbes", []))))
        with store.mutex(blocking=False):
            previous = get_binding(store)
            if previous is not None and not (platform == "agy" and previous.get("closed") is True):
                if (previous.get("reflectionTarget") and previous["task"] == task
                        and previous["instruction"] == instruction):
                    binding.setdefault("reflectionTarget", previous["reflectionTarget"])
                same_target = (all(previous.get(key) == binding.get(key)
                                   for key in ("environment", "sources", "fleetManifest"))
                               and previous.get("reflectionTarget", "main") == binding.get("reflectionTarget", "main"))
                if same_target and matches_contract(previous, doc):
                    if not binding["seen"]:
                        binding.update(seen=previous["seen"], pivoted=previous.get("pivoted", False),
                                       legacySeen=previous.get("legacySeen"))
                    binding["usedProbes"] = sorted(set(binding.get("usedProbes", []))
                                                   | set(previous.get("usedProbes", [])))
                elif (previous["task"] != task or previous["environment"] != environment
                      or previous["instruction"] == instruction or doc["supersedes"] != previous["instruction"]):
                    raise ValueError("completion-execution-already-bound")
            save_binding(store, binding)
        if anchor:
            save_binding(anchor, binding)


def _cwd_in_root(root, cwd):
    if not isinstance(cwd, str) or not cwd.strip():
        return False
    try:
        return Path(cwd).resolve().is_relative_to(Path(root).resolve())
    except (OSError, ValueError):
        return False


def execution_key(root, platform, event):
    if platform == "codex":
        cwd = event.get("cwd")
        if event.get("hook_event_name") != "Stop" or not _cwd_in_root(root, cwd):
            return None
        session, turn = event.get("session_id"), event.get("turn_id")
        if not isinstance(session, str) or not IDENTITY.fullmatch(session):
            return None
        if turn is not None and (not isinstance(turn, str) or not IDENTITY.fullmatch(turn)):
            return None
        return session, turn
    reason = event.get("terminationReason")
    if not isinstance(reason, str) or not reason or event.get("fullyIdle") is not True:
        return None
    return agy_key(root, event)


def agy_intake_event(root, event):
    paths, session, prompt = (event.get(field) for field in ("workspacePaths", "conversationId", "lastUserInput"))
    if (not isinstance(session, str) or not IDENTITY.fullmatch(session)
            or not isinstance(prompt, str) or not prompt.strip() or not isinstance(paths, list)
            or not any(_cwd_in_root(root, p) for p in paths)):
        return None
    return session, prompt


def agy_key(root, event):
    valid = agy_intake_event(root, event)
    if valid is None:
        return None
    session, prompt = valid
    if local_environment_intake(prompt):
        return None
    return session, hashlib.sha256((session + "\0" + prompt).encode()).hexdigest()


def _intake_prehook_duplicate(root, event, ttl_sec=3.0, now_fn=None):
    session = str(event.get("conversationId") or "").strip()
    inv = event.get("invocationNum")
    prompt = str(event.get("lastUserInput") or "")
    if not session or type(inv) is not int:
        return False
    from awx_auto_trigger_engine import dedupe_hook_fire
    p_hash = hashlib.sha256(prompt.encode("utf-8", "ignore")).hexdigest()[:24]
    return dedupe_hook_fire(root, "agy-intake", session, f"{inv}:{p_hash}", ttl_sec=ttl_sec, now_fn=now_fn)


def announce_agy(root, event):
    key = agy_key(root, event) if event.get("invocationNum") == 0 else None
    if key is None:
        return {}
    session, execution = key
    return {"injectSteps": [{"systemMessage": {"systemMessage":
        f"Managed completion identity, if needed: --platform agy --session {session} --execution {execution}"}}]}


def task_resume_context(root, prompt, *, session=None):
    """Resolve an explicitly selected task without discovering a recent task or granting authority."""
    line = prompt.split("\n", 1)[0].rstrip("\r") if isinstance(prompt, str) else ""
    if not line.startswith(RESUME_MARKER + " ") and line != RESUME_MARKER:
        return None
    match = RESUME_REQUEST.fullmatch(line)
    if not match:
        raise ValueError("resume-request-invalid")
    task, instruction, revision, expected = match.groups()
    from awx_local_work_memory import resume_in_conversation
    from codex_work_checkpoint import no_links

    if not session or session != os.environ.get("CODEX_THREAD_ID"):
        return None
    store = binding_store(root, "codex", session, "session-anchor")
    no_links(store.state_path)
    binding = get_binding(store)
    if (not binding or binding.get("closed", False) is not False
            or (binding["task"], binding["instruction"]) != (task, instruction)
            or not resume_in_conversation(root, task, session)):
        return None
    no_links(root / TASKS / task / "state.md")
    no_links(root / TASKS / task / "state.md.mutex/state.lock")
    if not doctor.check_launch_state(root, task, instruction, int(revision), expected)["allowed"]:
        raise ValueError("resume-checkpoint-stale-or-inactive")
    # 상태 대조 중 연결이 바뀌면 재개 문구도 제공하지 않는다.
    no_links(store.state_path)
    if get_binding(store) != binding or not resume_in_conversation(root, task, session):
        return None
    return "현재 대화의 재개 조건을 확인했습니다. 기존 작업 범위와 검증 결과를 유지하세요."


def resume_codex_prompt(root, event):
    """격리 검토안 B4. 명시적 재개와 자동 기억 조회를 섞지 않는다."""
    if not isinstance(event, dict) or event.get("hook_event_name") != "UserPromptSubmit":
        return {}
    session, prompt, cwd = (event.get(k) for k in ("session_id", "prompt", "cwd"))
    if (not isinstance(session, str) or not IDENTITY.fullmatch(session)
            or session != os.environ.get("CODEX_THREAD_ID") or event.get("agent_id") is not None
            or not isinstance(prompt, str) or not prompt.strip()
            or not isinstance(cwd, str) or not Path(cwd).is_relative_to(root)
            or ".." in Path(cwd).parts):
        return {}
    try:
        from codex_work_checkpoint import no_links

        no_links(Path(cwd))
        if not _cwd_in_root(root, cwd) or not Path(cwd).is_dir():
            return {}
        if prompt.lstrip().split(None, 1)[0] == RESUME_MARKER:
            # 유효하지 않은 명시 요청을 일반 기억 조회로 바꾸지 않는다.
            match = RESUME_REQUEST.fullmatch(prompt.split("\n", 1)[0].rstrip("\r"))
            if not match:
                return {}
            from awx_hyperconnect_relay import assert_secret_free
            task = match.group(1)
            assert_secret_free(task)
            try:
                context = task_resume_context(root, prompt, session=session)
            except ValueError:
                return {}
            if not context:
                return {}
            return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}}
        store = binding_store(root, "codex", session, "session-anchor")
        no_links(store.state_path)
        binding = get_binding(store)
        if binding and binding.get("closed") is not True:
            return {}
        from awx_local_work_memory import prepare_session_offer, reserve_session_offer
        manual = prompt == "AWX_REOFFER"
        if not manual and prompt.lstrip().split(None, 1)[0] == "AWX_REOFFER":
            return {}
        turn = event.get("turn_id")
        if not isinstance(turn, str) or not IDENTITY.fullmatch(turn):
            return {}
        offer = prepare_session_offer(root, session)
        if not offer:
            return {}
        context, marker, legacy = offer
        result = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}}
        json.dumps(result, allow_nan=False)
        if not reserve_session_offer(marker, turn, manual, legacy):
            return {}
        return result
    except Exception:
        return {"systemMessage": "세션 기억 확인 보류"}


def resume_codex(root, event):
    cwd = event.get("cwd")
    if (event.get("hook_event_name") != "SessionStart" or event.get("source") not in {"resume", "compact"}
            or not _cwd_in_root(root, cwd)):
        return {}
    anchor = binding_store(root, "codex", event.get("session_id"), "session-anchor")
    binding = get_binding(anchor)
    if binding is None:
        return {}
    status = assess(root, binding)["status"]
    if status not in {"CONTINUE", "VERIFYING", "BLOCKED"}:
        return {}
    if status == "CONTINUE" and binding.get("fleetManifest"):
        resume_fleet(root, source_path(root, binding["fleetManifest"]))
    relative = (TASKS / binding["task"] / "state.md").as_posix()
    return {"hookSpecificOutput": {
        "hookEventName": "SessionStart",
        "additionalContext": f"Resume the bound task from {relative}. Reconcile run IDs and arm the current turn. "
                             "Recheck the recorded base, scope and current source. Carry observations and failed "
                             "approaches forward as evidence. Independently test hypotheses before reusing them.",
    }}


def resume_fleet(root, manifest):
    if not manifest.is_file():
        return False
    from devin_fleet_progress import start_handoff
    try:
        start_handoff(root, manifest)
    except (OSError, ValueError, CoordError):
        return False
    return True


def post_compact_prose(doc, compact=False):
    if compact:
        return ("Post-compaction: use the 8-step pre-ask investigation; continue runnable lanes "
                "with exact lane/run IDs; hold blocked lanes with evidence and resumeWhen; stop "
                "truthfully for all-blocked work, user stop/cancel, or 401/403/429.")
    return (f"Post-compaction posture for {doc['taskId']} r{doc['revision']}: before asking, run the "
            "8-step pre-ask investigation - parse request; establish approval scope; load rules/skills; "
            "gather local evidence; find an approved alternative; check reversibility/cost/risk; "
            "delegate or verify in approved lanes; record and act. Use lane-isolated continuation: "
            "continue independent runnable lanes with exact lane/run IDs; hold only externally blocked "
            "lanes with evidence and resumeWhen. Stop truthfully for all-blocked work, explicit user "
            "stop/cancel, or turn-level 401/403/429.")


def continuity_context(posture, candidate):
    text = json.dumps(candidate, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return posture + " Continuity state: " + text


def continuity_context_fits(posture, candidate):
    return len(continuity_context(posture, candidate).encode("utf-8")) <= POST_COMPACT_CONTEXT_LIMIT


def bounded_continuity_candidate(continuity, posture):
    candidate = {
        "statePath": continuity["statePath"],
        "stateSha256": continuity["stateSha256"],
        "runnableLaneCount": len(continuity["runnableLaneIds"]),
        "heldLaneCount": len(continuity["heldLaneIds"]),
        "runIdCount": len(continuity["runIds"]),
        "truncated": True,
    }
    if not continuity_context_fits(posture, candidate):
        return None
    hint = continuity.get("copyableResumeHint")
    if hint is not None:
        trial = dict(candidate)
        trial["copyableResumeHint"] = hint
        if continuity_context_fits(posture, trial):
            candidate = trial
    elif "resumeHintUnavailableReason" in continuity:
        trial = dict(candidate)
        trial["copyableResumeHint"] = None
        trial["resumeHintUnavailableReason"] = continuity["resumeHintUnavailableReason"]
        if continuity_context_fits(posture, trial):
            candidate = trial
    if continuity.get("nextProbe") is not None:
        trial = dict(candidate)
        trial["nextProbe"] = continuity["nextProbe"]
        if continuity_context_fits(posture, trial):
            candidate = trial
    entry_groups = [
        ("runnableLaneIds", list(continuity["runnableLaneIds"]), False),
        ("heldLaneIds", list(continuity["heldLaneIds"]), False),
        ("runIds", list(continuity["runIds"].items()), True),
    ]
    positions = [0] * len(entry_groups)
    while any(positions[index] < len(group[1]) for index, group in enumerate(entry_groups)):
        for index, (key, entries, mapping) in enumerate(entry_groups):
            if positions[index] >= len(entries):
                continue
            entry = entries[positions[index]]
            positions[index] += 1
            trial = dict(candidate)
            if mapping:
                run_ids = dict(candidate.get("runIds", {}))
                run_ids[entry[0]] = entry[1]
                trial["runIds"] = run_ids
            else:
                trial[key] = list(candidate.get(key, [])) + [entry]
            if continuity_context_fits(posture, trial):
                candidate = trial
    trial = dict(candidate)
    trial["laneDetails"] = "read statePath before resuming"
    if continuity_context_fits(posture, trial):
        candidate = trial
    return candidate


def bounded_continuity_score(candidate, continuity, full_prose):
    return (
        continuity.get("copyableResumeHint") is not None
        and candidate.get("copyableResumeHint") == continuity["copyableResumeHint"],
        continuity.get("nextProbe") is not None and candidate.get("nextProbe") == continuity["nextProbe"],
        (len(candidate.get("runnableLaneIds", [])) + len(candidate.get("heldLaneIds", []))
         + len(candidate.get("runIds", {}))),
        full_prose,
    )


def post_compact_posture(doc, state_path=None, state_sha256=None):
    posture = post_compact_prose(doc)
    if state_path is None or state_sha256 is None:
        return posture
    continuity = compaction_continuity(doc, state_path, state_sha256)
    slim = dict(continuity)
    slim.pop("lanes", None)
    compact = post_compact_prose(doc, compact=True)
    complete_options = []
    for shape_rank, candidate in ((2, continuity), (1, slim)):
        for full_prose, candidate_posture in ((True, posture), (False, compact)):
            if continuity_context_fits(candidate_posture, candidate):
                complete_options.append(((shape_rank, full_prose), candidate, candidate_posture))
    if complete_options:
        _, candidate, candidate_posture = max(complete_options, key=lambda option: option[0])
        return continuity_context(candidate_posture, candidate)
    options = []
    for full_prose, candidate_posture in ((True, posture), (False, compact)):
        bounded = bounded_continuity_candidate(continuity, candidate_posture)
        if bounded is not None:
            options.append((bounded_continuity_score(bounded, continuity, full_prose),
                            bounded, candidate_posture))
    if options:
        _, bounded, candidate_posture = max(options, key=lambda option: option[0])
        return continuity_context(candidate_posture, bounded)
    for candidate_posture in (posture, compact):
        if len(candidate_posture.encode("utf-8")) <= POST_COMPACT_CONTEXT_LIMIT:
            return candidate_posture
    return compact[:POST_COMPACT_CONTEXT_LIMIT]


def record_codex_compaction(root, event):
    """Record the exact task checkpoint before and after native compaction."""
    phase = {"PreCompact": "before", "PostCompact": "after"}.get(event.get("hook_event_name"))
    trigger = event.get("trigger")
    if phase is None or trigger not in {"manual", "auto"} or not _cwd_in_root(root, event.get("cwd")):
        return {}
    session, turn = event.get("session_id"), event.get("turn_id")
    source = binding_store(root, "codex", session, turn)
    binding = get_binding(source)
    if binding is None:
        return {}
    checkpoint = task_path(root, binding["task"])
    digest = doctor.file_digest(checkpoint)
    doc = doctor.read_contract(checkpoint)
    if (doc["taskStatus"] != "active" or not matches_contract(binding, doc)
            or doctor.file_digest(checkpoint) != digest):
        return {}
    record = {"phase": phase, "trigger": trigger, "taskId": doc["taskId"],
              "revision": doc["revision"], "observedAt": datetime.now(timezone.utc).isoformat(),
              "statePath": checkpoint.relative_to(root).as_posix(), "sha256": digest,
              "remainingCount": len(doc["remaining"])}
    store = Store(safe_path(root, source.dir.relative_to(root) / "compaction"))
    with store.mutex(blocking=False):
        evidence = {"generation": 0, "pending": None, "lastCompleted": None}
        if store.state_path.is_file():
            evidence = json.loads(store.state_path.read_bytes())
        unmatched_after = False
        if phase == "before":
            evidence["generation"] += 1
            evidence["pending"] = {**record, "generation": evidence["generation"]}
        else:
            pending = evidence["pending"]
            if pending is None or (pending["taskId"], pending["trigger"]) != (record["taskId"], trigger):
                unmatched_after = True
            else:
                evidence["lastCompleted"] = {"generation": pending["generation"], "before": pending, "after": record}
                evidence["pending"] = None
        if not unmatched_after:
            save_binding(store, evidence)
    if phase == "after":
        return {"hookSpecificOutput": {"hookEventName": "PostCompact",
                                       "additionalContext": post_compact_posture(
                                           doc, record["statePath"], record["sha256"])}}
    return {}


def work_status(item):
    value = item.get("status") if isinstance(item, dict) else None
    return value if isinstance(value, str) and value in WORK_STATES else "PARTIAL"


def has_external_evidence(item):
    return (isinstance(item, dict) and work_status(item) == "BLOCKED"
            and item.get("fallbacksExhausted") is True
            and all(isinstance(item.get(key), str) and item[key].strip()
                    for key in ("evidence", "resumeWhen")))


def lane_identity(item, position):
    if isinstance(item, dict):
        value = item.get("id")
        if isinstance(value, str) and value.strip():
            return value
    return f"lane-{position + 1}"


def lane_partition(items):
    lane_status = {lane_identity(item, index): work_status(item)
                   for index, item in enumerate(items)}
    held_pairs = [(index, item) for index, item in enumerate(items) if has_external_evidence(item)]
    runnable_pairs = [(index, item) for index, item in enumerate(items)
                      if _runnable_lane(item) and not any(
                          lane_status.get(dependency) not in {None, "COMPLETED"}
                          for dependency in lane_dependencies(item))]
    return lane_status, held_pairs, runnable_pairs


def lane_descriptor(item, position):
    lane = {"id": lane_identity(item, position), "status": work_status(item)}
    if isinstance(item, dict) and "runId" in item:
        lane["runId"] = item["runId"]
    return lane


def _runnable_lane(item):
    return not has_external_evidence(item)


def lane_text(value, limit=None):
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=True, sort_keys=True)
        except (TypeError, ValueError):
            text = str(value)
    text = re.sub(r"\s+", " ", text).strip()
    return text if limit is None or len(text) <= limit else text[:limit - 1] + "…"


def lane_dependencies(item):
    if not isinstance(item, dict):
        return set()
    dependencies = set()
    for field in ("dependencies", "dependsOn", "blockedBy"):
        value = item.get(field)
        if isinstance(value, str) and value.strip():
            dependencies.add(value)
        elif isinstance(value, list):
            dependencies.update(entry for entry in value if isinstance(entry, str) and entry.strip())
    return dependencies


def lane_label(lane):
    label = lane_text(lane["id"])
    if "runId" in lane:
        label += f" (runId {lane_text(lane['runId'])})"
    return label


def lane_guidance(doc, lane, item=None):
    parts = [f"Run lane {lane_text(lane['id'])} next"]
    if "runId" in lane:
        parts.append(f"reuse runId {lane_text(lane['runId'])} exactly")
    action = None
    if isinstance(item, dict):
        for field in ("nextAction", "nextCheck", "acceptanceCheck"):
            value = item.get(field)
            if isinstance(value, str) and value.strip():
                action = value
                break
    action = lane_text(action or doc.get("nextAction") or "the next authorized acceptance check", 180)
    parts.append(f"next authorized check: {action}")
    return "; ".join(parts) + "."


def copyable_resume_hint(doc, state_sha256):
    hint = (f"AWX_RESUME {doc['taskId']} {doc['instructionRef']} "
            f"{doc['revision']} {state_sha256}")
    return hint if RESUME_REQUEST.fullmatch(hint) else None


def resume_hint_unavailable_reason(doc, state_sha256):
    task = doc.get("taskId")
    instruction = doc.get("instructionRef")
    revision = doc.get("revision")
    if not isinstance(task, str) or not IDENTITY.fullmatch(task):
        return "taskId-outside-resume-grammar"
    if not isinstance(instruction, str) or not re.fullmatch(r"user:[^\s]{1,256}", instruction):
        return "instructionRef-outside-resume-grammar"
    if (isinstance(revision, bool) or not isinstance(revision, int)
            or not re.fullmatch(r"[1-9][0-9]{0,9}", str(revision))):
        return "revision-outside-resume-grammar"
    if not isinstance(state_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", state_sha256):
        return "stateSha256-outside-resume-grammar"
    return "generated-hint-outside-resume-grammar"


def sanitized_next_probe(probe):
    if not isinstance(probe, dict):
        return None
    clean = {}
    for key in sorted(probe):
        if not isinstance(key, str) or len(key) > 64:
            continue
        value = probe[key]
        if isinstance(value, (str, int, float, bool)) or value is None:
            clean[key] = value
    return clean or None


def continuity_lane_descriptor(item, position):
    lane = lane_descriptor(item, position)
    if not isinstance(item, dict):
        return lane
    probe = sanitized_next_probe(item.get("nextProbe"))
    if probe is not None:
        lane["nextProbe"] = probe
    if isinstance(item.get("resumeWhen"), str) and item["resumeWhen"].strip():
        lane["resumeWhen"] = lane_text(item["resumeWhen"], 240)
    dependencies = sorted(lane_dependencies(item))
    if dependencies:
        lane["dependencies"] = dependencies
    return lane


def compaction_continuity(doc, state_path, state_sha256):
    remaining = doc["remaining"] + doc["blockers"]
    _, held_pairs, runnable_pairs = lane_partition(remaining)
    held_positions = {index for index, _ in held_pairs}
    runnable_positions = {index for index, _ in runnable_pairs}
    lanes = []
    for index, item in enumerate(remaining):
        lane = continuity_lane_descriptor(item, index)
        lane["runnable"] = index in runnable_positions
        lane["held"] = index in held_positions
        lanes.append(lane)
    run_ids = {lane["id"]: lane["runId"] for lane in lanes if "runId" in lane}
    next_probe = next((lane["nextProbe"] for lane in lanes if lane["runnable"] and "nextProbe" in lane),
                      next((lane["nextProbe"] for lane in lanes if "nextProbe" in lane), None))
    hint = copyable_resume_hint(doc, state_sha256)
    continuity = {
        "statePath": state_path,
        "stateSha256": state_sha256,
        "copyableResumeHint": hint,
        "runnableLaneIds": [lane_identity(item, index) for index, item in runnable_pairs],
        "heldLaneIds": [lane_identity(item, index) for index, item in held_pairs],
        "runIds": run_ids,
        "nextProbe": next_probe,
        "lanes": lanes,
    }
    if hint is None:
        continuity["resumeHintUnavailableReason"] = resume_hint_unavailable_reason(doc, state_sha256)
    return continuity


def checkpoint_resume_details(root, task):
    relative = (TASKS / task / "state.md").as_posix()
    details = {"statePath": relative}
    try:
        checkpoint = task_path(root, task)
        digest = doctor.file_digest(checkpoint)
        doc = doctor.read_contract(checkpoint)
    except (OSError, ValueError, TypeError, KeyError):
        details["checkpointReadable"] = False
        return details, None
    details.update(checkpointReadable=True, revision=doc["revision"], stateSha256=digest,
                   taskStatus=doc["taskStatus"],
                   resumeHintFormat="AWX_RESUME <taskId> <instructionRef> <revision> <stateSha256>")
    return details, doc


def contract_mismatch_fields(binding, doc):
    mismatches = []
    if doc["taskId"] != binding["task"]:
        mismatches.append("taskId")
    if doc["instructionRef"] != binding["instruction"]:
        mismatches.append("instructionRef")
    if binding.get("intentSha256", intent_digest(doc)) != intent_digest(doc):
        mismatches.append("intentSha256")
    if not set(binding.get("requiredDeliveries", [])) <= set(required_deliveries(doc)):
        mismatches.append("requiredDeliveries")
    return mismatches


def recovery_hint_output(kind, **details):
    hint = {"schema": "completion-recovery-hint/v1", "kind": kind, "authorizing": False}
    hint.update({key: value for key, value in details.items() if value is not None})
    return {"recoveryHint": hint}


def unarmed_recovery_hint(platform, session, execution):
    return recovery_hint_output(
        "UNARMED",
        platform=platform,
        session=session,
        execution=execution,
        resumeHintFormat="AWX_RESUME <taskId> <instructionRef> <revision> <stateSha256>",
        evidenceNeeded=["active task checkpoint", "taskId", "instructionRef", "revision", "stateSha256"],
        resumeCondition=("Rebind only through an exact active AWX_RESUME request or an explicitly armed "
                         "managed turn inside the user-approved scope; this diagnostic grants no authority."),
    )


def stale_recovery_hint(root, binding):
    details = {"task": binding["task"]}
    try:
        checkpoint_details, doc = checkpoint_resume_details(root, binding["task"])
        details.update(checkpoint_details)
        if checkpoint_details.get("checkpointReadable"):
            details["contractMismatches"] = contract_mismatch_fields(binding, doc)
    except (TypeError, KeyError, ValueError):
        details["checkpointReadable"] = False
    details.update(
        evidenceNeeded=["current checkpoint preimage", "exact contract mismatch field",
                        "explicit user-approved resume or rebind scope"],
        resumeCondition=("Reconcile the recorded contract with the checkpoint, then rebind only through "
                         "exact AWX_RESUME validation or a new explicitly armed turn; this diagnostic "
                         "grants no authority."),
    )
    return recovery_hint_output("STALE", **details)


def anchor_mismatch_recovery_hint(root, binding, anchored, execution):
    mismatches = []
    if anchored.get("execution", execution) != execution:
        mismatches.append("execution")
    for field in ("task", "instruction", "environment", "intentSha256", "fleetManifest"):
        if anchored.get(field) != binding.get(field):
            mismatches.append(field)
    details = {"task": binding["task"], "eventExecution": execution,
               "anchorExecution": anchored.get("execution"), "mismatchedFields": mismatches}
    try:
        checkpoint_details, _ = checkpoint_resume_details(root, binding["task"])
        details.update(checkpoint_details)
    except (TypeError, KeyError, ValueError):
        details["checkpointReadable"] = False
    details.update(
        evidenceNeeded=["matching anchored execution", "unchanged task/instruction/environment/intent",
                        "explicit rebind evidence when the anchor is stale"],
        resumeCondition=("Use the currently anchored execution or rebind only after exact checkpoint "
                         "validation inside the user-approved scope; this diagnostic grants no authority."),
    )
    return recovery_hint_output("ANCHOR_MISMATCH", **details)


def fleet_continue_cap_receipt(binding, digest, seen):
    run_ids = {job["id"]: job["run_id"] for job in digest.get("jobs", [])
               if isinstance(job, dict) and isinstance(job.get("id"), str) and job.get("run_id")}
    resume_condition = ("Review the fleet manifest and checkpoint evidence, then start a fresh "
                        "explicitly armed continuation only inside user-approved scope; do not "
                        "continue this binding silently.")
    receipt = {
        "schema": "completion-fleet-cap-receipt/v1",
        "kind": "FLEET_CONTINUE_CAP",
        "authorizing": False,
        "task": binding["task"],
        "statePath": (TASKS / binding["task"] / "state.md").as_posix(),
        "fleetManifest": binding["fleetManifest"],
        "continuationCount": len(seen),
        "cap": MAX_CONTINUATIONS,
        "counts": digest.get("counts", {}),
        "runIds": run_ids,
        "resumeCondition": resume_condition,
        "resumeWhen": resume_condition,
    }
    return {"receipt": receipt}


def check_source_attestation(root, doc, sources, verified_images=None, accept_delivery=None):
    attestations = {}
    for artifact in doc["deliverables"]:
        for delivery in artifact["deliveries"]:
            if delivery["required"] and delivery["status"] in {"VERIFIED", "FOUND_VERIFIED"}:
                if accept_delivery is not None and not accept_delivery(artifact, delivery):
                    continue
                postimages = delivery["evidence"].get("sourcePostimages", {})
                if isinstance(postimages, dict):
                    for path in sources:
                        if isinstance(postimages.get(path), str):
                            attestations.setdefault(path, set()).add(postimages[path])
    for path in sources:
        try:
            current = doctor.file_digest(source_path(root, path))
        except (OSError, ValueError):
            return ["source-postimage-unavailable"]
        if attestations.get(path) != {current}:
            return ["source-postimage-unverified"]
        if verified_images is not None:
            verified_images[path] = current
    return []


def check_server_reflection(root, doc, sources, target):
    from rag_reflection_verifier import (
        PENDING_SERVER_REFLECTION, REFLECTION_NOT_VERIFIED, STAGES, inspect_sources,
        matches_fingerprint, observed_runtime, read_receipt, reflection_decision,
    )

    postimages, _, failed = inspect_sources(root, sources)
    result = (PENDING_SERVER_REFLECTION, REFLECTION_NOT_VERIFIED)
    if failed or not sources:
        return result
    live = None
    for artifact in doc["deliverables"]:
        if not any(delivery["required"] and delivery["status"] in {"VERIFIED", "FOUND_VERIFIED"}
                   for delivery in artifact["deliveries"]):
            continue
        try:
            relative = Path(artifact["source"]).relative_to(root)
            path = source_path(root, relative)
        except (OSError, ValueError):
            continue
        proof = read_receipt(path, expected_sha256=artifact["sha256"])
        stage, blocker = reflection_decision(proof, postimages=postimages, target=target, pending=True)
        if blocker is None:
            expected = proof["fingerprintEvidence"]["expected"]
            if live is None:
                live = observed_runtime(root, target, check_artifact=True)
            if (live.get("pidAlive") is True and live.get("httpStatus") == 200
                    and live.get("pid") == proof["localReflection"].get("pid")
                    and matches_fingerprint(expected, live)):
                return stage, None
            stage, blocker = PENDING_SERVER_REFLECTION, "RUNNING_BUILD_NO_LONGER_MATCHES"
        if STAGES.index(stage) > STAGES.index(result[0]) or (
                stage == result[0] and blocker != REFLECTION_NOT_VERIFIED):
            result = stage, blocker
    return result


def assess(root, binding):
    state = task_path(root, binding["task"])
    try:
        doc = doctor.read_contract(state)
    except (OSError, ValueError):
        return {"status": "VERIFYING", "task": binding["task"], "errors": ["checkpoint-unreadable"]}
    result = {"task": binding["task"], "revision": doc["revision"]}
    if not matches_contract(binding, doc):
        return {**result, "status": "STALE"}
    if doc["taskStatus"] in {"paused", "cancelled"}:
        return {**result, "status": doc["taskStatus"].upper()}
    if doc["remaining"] or doc["blockers"]:
        remaining = doc["remaining"] + doc["blockers"]
        counts = dict(Counter(work_status(item) for item in remaining))
        _, held_pairs, runnable_pairs = lane_partition(remaining)
        status = "BLOCKED" if not runnable_pairs else "CONTINUE"
        result = {**result, "status": status, "remaining": counts}
        if status == "CONTINUE" and held_pairs and runnable_pairs:
            runnable_lanes = [lane_descriptor(item, index) for index, item in runnable_pairs]
            first = runnable_lanes[0]
            held_lanes = [lane_descriptor(item, index) for index, item in held_pairs]
            result.update(
                continuationReason=CONTINUE_INDEPENDENT_LANES,
                runnableLanes=runnable_lanes,
                runnableLaneIds=[lane["id"] for lane in runnable_lanes],
                heldLanes=held_lanes,
                heldLaneIds=[lane["id"] for lane in held_lanes],
                nextRunnableLane=first,
                nextLaneGuidance=lane_guidance(doc, first, runnable_pairs[0][1]),
            )
        return result
    acceptance = doctor.check_continuity(
        state, expected_task=binding["task"], latest_ref=binding["instruction"],
        expected_revision=doc["revision"], complete=True, environment=binding["environment"],
    )
    errors = acceptance["errors"]
    if acceptance["allowed"]:
        errors = check_source_attestation(root, doc, binding.get("sources", []))
    if not errors:
        from rag_reflection_verifier import server_affecting_paths

        sources = binding.get("sources", [])
        target = binding.get("reflectionTarget")
        affected = server_affecting_paths(sources)
        if affected or target:
            stage, blocker = check_server_reflection(root, doc, affected or sources, target or "main")
            result["reflectionStage"] = stage
            if blocker:
                errors = [blocker]
    return {**result, "status": "VERIFYING" if errors else "COMPLETED", "errors": errors}


def inspect(root, platform, event):
    key = execution_key(root, platform, event)
    if key is None:
        return None
    execution = key[1] or "session-anchor"
    binding = get_binding(binding_store(root, platform, key[0], execution))
    return assess(root, binding) if binding is not None else None


def local_progress_receipt(root, artifact, delivery):
    if (not delivery["required"] or delivery["method"] != "file"
            or delivery["status"] not in {"VERIFIED", "FOUND_VERIFIED"}
            or delivery["evidence"].get("sha256") != artifact["sha256"]):
        return False
    try:
        path = source_path(root, Path(artifact["source"]).relative_to(root))
        destination = source_path(root, Path(delivery["destination"]).relative_to(root))
        return all(candidate.stat().st_size <= doctor.MAX_STATE_BYTES
                   and doctor.file_digest(candidate) == artifact["sha256"]
                   for candidate in {path, destination})
    except (OSError, ValueError):
        return False


def source_ready_postimages(root, binding, result):
    """Use verified source delivery while the runtime acceptance remains open."""
    from vibe_chat_autorefresh import packaged_path

    sources = [path for path in binding.get("sources", []) if packaged_path(path)]
    if not sources or result["status"] not in {"CONTINUE", "VERIFYING"}:
        return {}
    try:
        doc = doctor.read_contract(task_path(root, binding["task"]))
    except (OSError, ValueError):
        return {}
    if (doc["revision"] != result.get("revision") or not matches_contract(binding, doc)
            or doc["taskStatus"] not in {"active", "completed"}):
        return {}

    def approved(artifact, delivery):
        evidence = delivery["evidence"]
        return (delivery["environment"] == evidence.get("environment") == binding["environment"]
                and evidence.get("taskRevision") == doc["revision"]
                and evidence.get("version") == artifact["version"]
                and doctor.timestamp(evidence.get("observedAt"))
                and local_progress_receipt(root, artifact, delivery))

    images = {}
    return {} if check_source_attestation(root, doc, sources, images, approved) else images


def progress_snapshot(root, binding, result, doc=None):
    snapshot = {key: value for key, value in result.items()
                if key != "revision" and key not in ADVISORY_RESULT_KEYS}
    if doc is None:
        try:
            doc = doctor.read_contract(task_path(root, binding["task"]))
        except (OSError, ValueError):
            pass
    if doc is not None:
        snapshot["work"] = sorted({
            (str(item.get("id") or ""), work_status(item))
            for item in doc["remaining"] + doc["blockers"] if isinstance(item, dict)
        })
        snapshot["receipts"] = sorted({
            (artifact["id"], delivery["method"], delivery["destination"])
            for artifact in doc["deliverables"] for delivery in artifact["deliveries"]
            if local_progress_receipt(root, artifact, delivery)
        })
    digest = bound_fleet_digest(root, binding)
    if digest is not None:
        snapshot["fleet"] = bound_fleet_signature(digest)
    return snapshot


def progress_token_from_snapshot(snapshot, sources=None):
    # Preserve existing unbound tokens. Source hashes still gate completion and recovery probes.
    return hashlib.sha256(json.dumps({**snapshot, "sources": sources or {}}, sort_keys=True).encode()).hexdigest()


def progress_token(root, binding, result, doc=None):
    return progress_token_from_snapshot(progress_snapshot(root, binding, result, doc))


def reconcile_legacy_progress(root, binding, progress, snapshot, token):
    """Translate only retained tokens that match the exact old snapshot."""
    seen = progress["seen"]
    saved = progress.get("legacySeen")
    legacy_seen = set(seen if saved is None and binding.get("sources") else (saved or []))
    if token in seen:
        legacy_seen.discard(token)
    elif legacy_seen:
        digests = {}
        for relative in binding.get("sources", []):
            try:
                digests[relative] = doctor.file_digest(source_path(root, relative))
            except (OSError, ValueError):
                digests[relative] = None
        legacy = progress_token_from_snapshot(snapshot, digests)
        if legacy in legacy_seen and legacy in seen:
            seen[seen.index(legacy)] = token
            legacy_seen.remove(legacy)
    progress["legacySeen"] = sorted(legacy_seen)
    return progress["legacySeen"] != saved


def next_recovery_probe(root, binding, used):
    """Select an unused local check. A proposal never changes task evidence or permissions."""
    try:
        doc = doctor.read_contract(task_path(root, binding["task"]))
    except (OSError, ValueError):
        return None
    if doc["taskStatus"] != "active" or not matches_contract(binding, doc):
        return None
    for item in doc["remaining"]:
        if not isinstance(item, dict) or work_status(item) == "COMPLETED" or has_external_evidence(item):
            continue
        probe = item.get("nextProbe")
        if not isinstance(probe, dict):
            continue
        kind, relative, expected, selector = (probe.get(key) for key in ("kind", "path", "sha256", "selector"))
        if (not all(isinstance(value, str) for value in (kind, relative, expected, selector))
                or kind not in RECOVERY_KINDS or not IDENTITY.fullmatch(selector)
                or not re.fullmatch(r"[0-9a-f]{64}", expected)
                or not re.fullmatch(r"[A-Za-z0-9_./-]{1,240}", relative)):
            continue
        parts = relative.split("/")
        if parts[0] not in RECOVERY_ROOTS or any(part in {"", ".", ".."} for part in parts):
            continue
        key = f"{relative.casefold()}:{selector}"
        if key in used or Path(relative).suffix.lower() not in RECOVERY_SUFFIXES:
            continue
        try:
            source = source_path(root, relative)
            stat = source.stat()
            if not source.is_file() or stat.st_nlink != 1 or stat.st_size > 256 * 1024:
                continue
            with source.open("rb") as stream:
                current = stream.read(256 * 1024 + 1)
            if len(current) > 256 * 1024 or hashlib.sha256(current).hexdigest() != expected:
                continue
            if not re.search(r"(?<![\w.-])" + re.escape(selector) + r"(?![\w.-])",
                             current.decode("utf-8")):
                continue
        except (OSError, ValueError):
            continue
        return {"key": key, "label": f"{kind} {relative} ({selector})"}
    return None


def lane_ids_in_text(text):
    return {match.group(1) for match in LANE_KEYED_ID.finditer(text or "")}


def lane_attributed_text(text, lane_ids):
    if not lane_ids:
        return False
    if lane_ids_in_text(text) & lane_ids:
        return True
    return any(len(lane) <= 240 and re.search(r"(?<![\w.-])" + re.escape(lane) + r"(?![\w.-])", text)
               for lane in lane_ids)


def lane_attributed_near(message, start, lane_ids):
    line_start = message.rfind("\n", 0, start) + 1
    first_end = message.find("\n", start)
    if first_end == -1:
        chunk = message[line_start:]
    else:
        second_end = message.find("\n", first_end + 1)
        chunk = message[line_start:second_end if second_end != -1 else len(message)]
    return lane_attributed_text(chunk, lane_ids)


def lane_ids_for_binding(root, binding):
    if not isinstance(binding, dict):
        return set()
    try:
        doc = doctor.read_contract(task_path(root, binding["task"]))
    except (OSError, ValueError, TypeError, KeyError):
        return set()
    aliases = set()
    for item in doc["remaining"] + doc["blockers"]:
        if not isinstance(item, dict):
            continue
        for field in ("id", "runId"):
            value = item.get(field)
            if isinstance(value, str) and value.strip():
                aliases.add(value)
    return aliases


def lane_metadata_attributed(event, lane_ids):
    if not lane_ids:
        return False
    fields = ("lane", "laneId", "lane_id", "item", "itemId", "workItem", "workItemId", "runId")
    containers = [event]
    if isinstance(event.get("error"), dict):
        containers.append(event["error"])
    for container in containers:
        for field in fields:
            value = container.get(field)
            if isinstance(value, str) and value in lane_ids:
                return True
    return False


def codex_stop_disposition(event, lane_ids=(), include_message=False):
    signals = [str(event.get(key) or "") for key in ("stop_reason", "error", "reason", "status")]
    error = event.get("error")
    if isinstance(error, dict):
        signals.extend(str(error.get(key) or "") for key in ("status", "status_code", "statusCode", "code"))
    direct = [value.strip().lower() for value in signals]
    if any(value in STOP_STATES for value in direct):
        return "stop"
    lane_scoped = False
    if any(value in STOP_PROVIDER_CODES for value in direct):
        if not lane_metadata_attributed(event, lane_ids):
            return "stop"
        lane_scoped = True
    message = str(event.get("last_assistant_message") or "")
    tail = message[-4000:]
    for match in STOP_RESULT.finditer(tail):
        line_end = tail.find("\n", match.start())
        line = tail[match.start():line_end if line_end != -1 else len(tail)]
        kind_match = re.match(r"^[ \t]*(?:RESULT|LOOP_STATE):[ \t]*([A-Za-z_]+)", line, re.I)
        kind = kind_match.group(1).upper() if kind_match else ""
        if kind.startswith("BLOCKED") and lane_attributed_near(tail, match.start(), lane_ids):
            lane_scoped = True
        else:
            return "stop"
    for match in STOP_API_FAILURE.finditer(tail):
        if lane_attributed_near(tail, match.start(), lane_ids):
            lane_scoped = True
        else:
            return "stop"
    if include_message:
        signals.append(message)
    text = " ".join(signals).lower()
    compact = re.sub(r"\s+", "", text)
    if bool(re.search(
        r"(?:\bhttp(?:/[0-9.]+)?\s*(?:status|code)?\s*[:=]?\s*(?:401|403|429)\b"
        r"|(?:error|status[_ ]?code|rate[-_ ]?limit|too many requests|unauthorized|forbidden)\s*[:=]?\s*(?:http(?:/[0-9.]+)?\s*)?(?:401|403|429)\b"
        r"|\b(?:401|403|429)\b\s*(?:unauthorized|forbidden|too many|rate[-_ ]?limit|error)"
        r"|\bcircuit[-_ ]breaker\b)", text)
        or any(token in text for token in ("result: blocked", "paused-by-user", "rate_limit",
                                          "ratelimit", "quota_exhausted"))
        or any(token in compact for token in ('"status":"blocked"', '"status":"hold"', '"verdict":"blocked"'))):
        return "stop"
    return "lane" if lane_scoped else None


def codex_stop_requested(event, include_message=False):
    return codex_stop_disposition(event, include_message=include_message) is not None


def bound_fleet_digest(root, binding):
    relative = binding.get("fleetManifest")
    if not relative:
        return None
    try:
        manifest = source_path(root, relative)
        if manifest.parent != task_path(root, binding["task"]).parent:
            return None
        from devin_fleet_supervisor_helper import project_progress_manifest_digest

        digest = project_progress_manifest_digest(manifest)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    if (digest.get("ok") and digest.get("schema") == "devin-fleet-progress/v1"
            and digest.get("executionOwner") == "codex"):
        return digest
    return None


def bound_fleet_signature(digest):
    from devin_fleet_supervisor_helper import state_signature

    jobs = {job["id"]: job for job in digest["jobs"]}
    sol = digest.get("solReview") or {}
    return {
        "jobs": state_signature(jobs, digest["status"]),
        "counts": digest["counts"],
        "solStage": sol.get("stage") if isinstance(sol, dict) else None,
    }


def continue_bound_fleet(root, session):
    anchor = binding_store(root, "codex", session, "session-anchor")
    binding = get_binding(anchor)
    if not binding or binding.get("closed") or not binding.get("fleetManifest"):
        return {}
    with anchor.mutex(blocking=False):
        binding = get_binding(anchor)
        if not binding or binding.get("closed") or assess(root, binding)["status"] != "CONTINUE":
            return {}
        digest = bound_fleet_digest(root, binding)
        if (not digest or digest["status"] != "CONTINUE"
                or digest["recoveryStatus"] in {"paused", "stopped", "cancelled", "completed"}):
            return {}
        counts = digest["counts"]
        pending = max(0, counts["total"] - counts["accepted"] - counts["repaired"] - counts["skipped"])
        if counts["running"] == 0 and pending > 0 and counts["blocked4xx"] >= pending:
            return {}
        signature = progress_token_from_snapshot({
            "manifest": binding["fleetManifest"], "progress": bound_fleet_signature(digest),
        })
        seen = binding.setdefault("fleetSeen", [])
        if len(seen) >= MAX_CONTINUATIONS:
            return fleet_continue_cap_receipt(binding, digest, seen)
        if signature in seen:
            return {}
        seen.append(signature)
        save_binding(anchor, binding)
    from devin_fleet_supervisor_helper import format_active_fleet_block_reason

    return {"decision": "block", "reason": format_active_fleet_block_reason([digest])}


def record_local_stop(root, event, output):
    # 계속 진행하도록 반환한 턴은 종료로 기록하지 않는다.
    if output.get("decision") == "block" or not execution_key(root, "codex", event):
        return
    try:
        from awx_local_work_memory import observe
        observe(root, event)
    except Exception:
        sys.stderr.write("local-memory-stop-hold\n")


def hook(root, platform, event):
    key = execution_key(root, platform, event)
    if key is None:
        return {}
    if platform == "agy" and os.environ.get("AWX_AGY_WORKER_ORIGIN") != "devin":
        signal = event["terminationReason"] + " " + str(event.get("error") or "")[:1280]
        manifest = root / "data/agent-handoff/devin-fleet" / f"agy-{key[1][:24]}.fleet-progress.json"
        if (not AGY_NO_HANDOFF.search(signal)
                and (event["terminationReason"] in AGY_NORMAL_STOPS or AGY_RECOVERABLE.search(signal))
                and resume_fleet(root, manifest)):
            return {}
    store = binding_store(root, platform, key[0], key[1]) if key[1] else None
    armed = store is not None and store.state_path.is_file()
    if platform == "codex":
        lane_ids = lane_ids_for_binding(root, get_binding(store)) if armed else set()
        if codex_stop_disposition(event, lane_ids, include_message=not armed) == "stop":
            return {}
    if not armed:
        if platform == "agy":
            signal = str(event.get("terminationReason") or "") + " " + str(event.get("error") or "")
            if AGY_NO_HANDOFF.search(signal):
                return {}
        if platform == "codex" and os.environ.get("AWX_DISABLE_AUTO_FLEET_GATE") != "1":
            fleet = continue_bound_fleet(root, key[0])
            if fleet:
                return fleet
            anchor_store = binding_store(root, platform, key[0], "session-anchor")
            if anchor_store.state_path.is_file():
                try:
                    anchored = get_binding(anchor_store)
                except ValueError:
                    anchored = None
                if anchored and anchored.get("fleetManifest"):
                    return {}
        return unarmed_recovery_hint(platform, key[0], key[1])
    anchor = (binding_store(root, platform, key[0], "session-anchor")
              if platform == "codex" and key[1] != "session-anchor" else None)
    with anchor.mutex(blocking=False) if anchor else nullcontext(), store.mutex(blocking=False):
        binding = get_binding(store)
        if binding is None or binding.get("closed") is True:
            return {}
        anchored = get_binding(anchor) if anchor else None
        if anchored and (anchored.get("execution", key[1]) != key[1]
                         or any(anchored.get(field) != binding.get(field)
                                for field in ("task", "instruction", "environment", "intentSha256",
                                              "fleetManifest"))):
            return anchor_mismatch_recovery_hint(root, binding, anchored, key[1])
        if platform == "agy" and event["terminationReason"] not in AGY_NORMAL_STOPS:
            binding["closed"] = True
            save_binding(store, binding)
            return {}
        result = assess(root, binding)
        if platform == "codex" and binding.get("sources"):
            from vibe_chat_autorefresh import publish_source_ready
            images = source_ready_postimages(root, binding, result)
            if images:
                publish_source_ready(root, key[0], key[1], binding.get("reflectionTarget", "main"), images)
        # The session anchor owns progress for the same task across turns. Old
        # bindings may still have the latest history only in the active turn.
        progress = anchored if anchored is not None and anchored["seen"] else binding
        seen = progress["seen"]
        token, migrated = None, False
        if result["status"] in {"CONTINUE", "VERIFYING"}:
            snapshot = progress_snapshot(root, binding, result)
            token = progress_token_from_snapshot(snapshot)
            migrated = reconcile_legacy_progress(root, binding, progress, snapshot, token)
        progress_store = anchor if anchored is not None else store
        can_pivot = token in seen and platform == "codex" and event.get("stop_hook_active") is True
        pivot = can_pivot and not progress.get("pivoted")
        recovery = None
        if can_pivot and not pivot:
            used = set(binding.get("usedProbes", [])) | set((anchored or {}).get("usedProbes", []))
            recovery = next_recovery_probe(root, binding, used)
        if token is None or (token in seen and not (pivot or recovery)):
            if platform == "agy":
                binding["closed"] = True
                save_binding(store, binding)
            elif migrated:
                save_binding(progress_store, progress)
            if token is None and result.get("status") == "STALE":
                return stale_recovery_hint(root, binding)
            return {}
        if token not in seen:
            seen.append(token)
        progress["pivoted"] = bool(pivot or recovery)
        if recovery:
            progress["usedProbes"] = sorted(used | {recovery["key"]})
        save_binding(progress_store, progress)
    relative = (TASKS / result["task"] / "state.md").as_posix()
    if pivot:
        return {"decision": "block", "reason": f"No new evidence. Resume from {relative} with a different approach. "
                "Run one discriminating reproduction or independent check. Record any blocker and resume condition."}
    if recovery:
        return {"decision": "block", "reason": f"Try this distinct local check for {relative}: {recovery['label']}. "
                "Use the current scope and permissions. Record the result or the exact resume condition."}
    if result.get("continuationReason") == CONTINUE_INDEPENDENT_LANES:
        lanes = ", ".join(lane_label(lane) for lane in result.get("runnableLanes", []))
        guidance = result.get("nextLaneGuidance") or "Run the first runnable independent lane next."
        reason = (f"Completion gate {result['status']} ({CONTINUE_INDEPENDENT_LANES}). Resume from {relative}. "
                  f"{guidance} Runnable independent lanes: {lanes}. Keep externally blocked lanes held "
                  "with their exact resume conditions; do not end the session while independent runnable "
                  "work remains. Reconcile existing run IDs, then run the next authorized acceptance check. "
                  "Preserve blocked work and its exact resume condition.")
    else:
        reason = (f"Completion gate {result['status']}. Resume from {relative}. "
                  "Reconcile existing run IDs, then run the next authorized acceptance check. "
                  "Preserve blocked work and its exact resume condition.")
    return {
        "decision": "block" if platform == "codex" else "continue",
        "reason": reason,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    sub = parser.add_subparsers(dest="command", required=True)
    bind = sub.add_parser("arm")
    bind.add_argument("--platform", choices=("codex", "agy"), default="codex")
    bind.add_argument("--session")
    bind.add_argument("--execution")
    bind.add_argument("--task", required=True)
    bind.add_argument("--instruction", required=True)
    bind.add_argument("--environment", default="desktop")
    bind.add_argument("--source", action="append", default=[])
    bind.add_argument("--fleet-manifest")
    bind.add_argument("--reflection-target", choices=("main", "dev"))
    stop = sub.add_parser("hook")
    stop.add_argument("platform", choices=("codex", "agy"))
    sub.add_parser("agy-intake")
    sub.add_parser("codex-resume")
    sub.add_parser("codex-resume-prompt")
    sub.add_parser("codex-compaction")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command == "arm":
            session, execution = args.session, args.execution
            if args.platform == "codex" and session is None and execution is None:
                from vibe_chat_refresh import current_turn
                session, execution = current_turn()
            arm(root, args.platform, session, execution, args.task, args.instruction, args.environment,
                args.source, args.fleet_manifest, args.reflection_target)
            print('{"status":"ARMED"}')
        else:
            event = json.loads(sys.stdin.buffer.read(1024 * 1024))
            if not isinstance(event, dict):
                raise ValueError("completion-hook-event-invalid")
            if args.command == "agy-intake":
                output = {} if _intake_prehook_duplicate(root, event) else announce_agy(root, event)
            elif args.command == "codex-resume":
                output = resume_codex(root, event)
            elif args.command == "codex-resume-prompt":
                output = resume_codex_prompt(root, event)
            elif args.command == "codex-compaction":
                output = record_codex_compaction(root, event)
            else:
                output = hook(root, args.platform, event)
                if args.platform == "codex":
                    record_local_stop(root, event, output)
            print(json.dumps(output))
    except (ValueError, OSError, RuntimeError, CoordError):
        print('{"status":"ERROR","reason":"completion-binding-unavailable"}' if args.command == "arm" else '{}')
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
