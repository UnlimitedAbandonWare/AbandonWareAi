#!/usr/bin/env python3
"""Single preflight for a Codex parallel-lane session.

Contract DEMO1-DEVIN-CODEX-PARALLEL-LANES-20261002 (DV9, absorbs DV2-DV4).
One read-only command answers: same-goal duplicate? role? who is writing
overlapping paths right now? unclaimed edits? stale claims? quota left?
What to run next?

  python -B scripts/codex_parallel_preflight.py --root . \
      --goal-key "DEMO1-X" --lane plan-ab12cd34/A --scope a.java,b.java \
      --agent codex-lane-a --json

JSON fields: role, lane, verdict, duplicates[], liveWriters[],
unclaimedEdits[], staleClaims{count,candidates[]}, overlappingClaims[],
quota{}, laneViolation[], nextCommands[], summaryKo, toolSelection{}. Advisory by default;
--strict exits 7 when the requested write scope is blocked.
--one-line/--for-dot prints a single compact PARALLEL_PREFLIGHT line instead.
"""
from __future__ import annotations

import argparse
import hashlib
from datetime import datetime, timezone
import json
import os
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_parallel_lib as lib
import codex_lane_quota as quota

SCHEMA = "awx.parallel-preflight.v1"


def live_writers(root, scope):
    """Open cooperative writers touching the requested paths."""
    now_writers = []
    state = lib.load_coop_state(root)
    for writer in (state.get("writers") or {}).values():
        if writer.get("state") not in lib.WRITER_OPEN:
            continue
        age = lib.age_seconds(writer.get("heartbeatAtUtc"))
        if age is None or age > 300:
            continue
        hits = lib.overlapping(scope, [lib.canon(c) for c in
                                       writer.get("changedPaths") or []])
        if not hits:
            continue
        now_writers.append({"kind": "coop-writer",
                            "editBatchId": writer.get("editBatchId"),
                            "agent": writer.get("agent"),
                            "taskId": writer.get("taskId"),
                            "heartbeatAgeSeconds": round(age, 1),
                            "paths": hits})
    return now_writers


def overlapping_claims(root, scope, exclude_task=None, archived=()):
    out = []
    for claim in lib.iter_claims(root):
        if claim.get("released") or claim.get("taskId") == exclude_task:
            continue
        if (claim.get("taskId"), claim.get("topic"), claim.get("claimedAtUtc")) in archived:
            continue
        hits = lib.overlapping(scope, [lib.canon(t.get("path"))
                                       for t in claim.get("targets") or []])
        hits += lib.overlapping(scope, [lib.canon(r)
                                        for r in claim.get("reservePaths") or []])
        if hits:
            out.append({"taskId": claim.get("taskId"), "agent": claim.get("agent"),
                        "topic": claim.get("topic"), "paths": sorted(set(hits))})
    for lease in lib.iter_source_leases(root, resolve_manifest=True):
        if lib.lease_owned_by_task(lease, exclude_task):
            continue
        hits = lib.overlapping(scope, lease["targetPaths"])
        if hits:
            out.append({"lease": lease.get("_topic"), "paths": hits,
                        "expiresAtUtc": lease.get("expiresAtUtc")})
    return out


# [WHY 2026-11-25 CT13] Chat-tool collision guard: Codex desktop and the
# fleet must not edit the same chat tool. Pure advisory — journals arrive
# already loaded; no filesystem, no network, no leases (lease-taking stays
# with agent_scope_lease).
DEFAULT_CHAT_TOOL_PATHS = (
    "chat_patch_verify_cycle.py",
    "chat_public_browser_verify.mjs",
    "main_chat_target_probe.py",
    "vibe_chat_refresh.py",
)


def chat_tool_collisions(journals, tool_paths=None):
    """Chat tool paths that appear in some journal's plannedScope.

    `journals` is an iterable of journal dicts carrying `plannedScope` (a
    generator is fine — scopes are materialized once); `tool_paths` defaults
    to the four chat tools. Returns the sorted canonical tool paths that a
    planned scope could touch."""
    tools = DEFAULT_CHAT_TOOL_PATHS if tool_paths is None else tool_paths
    scopes = set()
    for journal in journals or []:
        if not isinstance(journal, dict):
            continue
        for entry in journal.get("plannedScope") or []:
            canon_entry = lib.canon(entry)
            if canon_entry:
                scopes.add(canon_entry)
    hits = set()
    for tool in tools or []:
        canon_tool = lib.canon(tool)
        if canon_tool and any(_scope_covers_tool(s, canon_tool) for s in scopes):
            hits.add(canon_tool)
    return sorted(hits)


def _scope_covers_tool(canon_scope, canon_tool):
    """Planned-scope entry could touch the tool: exact/dir prefix either way,
    same basename (`scripts/<tool>` vs bare `<tool>`), or a bare tool name —
    scripts-resident by convention — under the scoped dir."""
    if lib.paths_overlap(canon_scope, canon_tool):
        return True
    if canon_scope.rsplit("/", 1)[-1] == canon_tool.rsplit("/", 1)[-1]:
        return True
    return "/" not in canon_tool and lib.paths_overlap(
        canon_scope, "scripts/" + canon_tool)


def lane_violations(root, plan, lane_id):
    """Evidence that a lane's tagged journals wrote outside writeScope.
    VERIFIER lanes may write nothing outside data/agent-handoff."""
    lane = lib.plan_lane(plan, lane_id)
    if lane is None:
        return []
    allowed = [lib.canon(p) for p in lane.get("writeScope") or []]
    allowed += ["data/agent-handoff", "var/"]  # own ledger is always allowed
    out = []
    for journal in lib.iter_journals(root):
        plan_tag, lane_tag = lib.lane_tag(journal)
        if plan_tag != plan.get("planId") or lane_tag != lane_id:
            continue
        for path in lib.checkpoint_changed_paths(root, journal.get("taskId")):
            if not any(lib.paths_overlap(path, a) for a in allowed if a):
                out.append({"taskId": journal.get("taskId"),
                            "path": path,
                            "laneRole": lane.get("role"),
                            "rule": "write-outside-writeScope"})
    return out


def quota_summary(root, plan, lane_id):
    if plan is None:
        return {"available": "no-plan"}
    try:
        state = quota.load_state(root, plan["planId"])
    except quota.QuotaError:
        return {"available": "error"}
    now = datetime.now(timezone.utc)
    lane = lib.plan_lane(plan, lane_id)
    policy = plan.get("quotaPolicy") or {}
    used_smoke = len((state.get("consumption") or {}).get("chat-smoke") or [])
    live = quota.live_tokens(state, now)
    gradle_live = [t for t in live if t.get("resource") == "gradle"]
    gpu_taken = any(t.get("resource") == "ollama-gpu-load" for t in live)
    lane_cap = (lane or {}).get("quota", {}).get("chatSmoke", 0)
    return {"chatSmokePlanCap": policy.get("chatSmokePlanTotal", 2),
            "chatSmokeUsed": used_smoke,
            "chatSmokeLaneCap": lane_cap,
            "chatSmokeRemaining": max(0, min(policy.get("chatSmokePlanTotal", 2)
                                            - used_smoke, lane_cap)),
            "gradleLive": len(gradle_live),
            "gradleCap": policy.get("gradleConcurrent", 2),
            "ollamaGpuLoadFree": not gpu_taken}


def peer_occupied_paths(root, task_id, scope):
    """중복 목표 피어가 실제로 점유한 파일 — release 전 claim target, 열린 coop
    writer의 changedPaths, live lease targetPaths(lease.taskIdHash=sha256(taskId))
    중 내 scope와 겹치는 것의 합집합."""
    mine = [lib.canon(p) for p in scope or []]
    found = set()
    for claim in lib.iter_claims(root):
        if claim.get("released") or claim.get("taskId") != task_id:
            continue
        found.update(lib.overlapping(
            mine, [lib.canon(t.get("path")) for t in claim.get("targets") or []]))
        found.update(lib.overlapping(
            mine, [lib.canon(r) for r in claim.get("reservePaths") or []]))
    state = lib.load_coop_state(root)
    for writer in (state.get("writers") or {}).values():
        if writer.get("taskId") != task_id or writer.get("state") not in lib.WRITER_OPEN:
            continue
        found.update(lib.overlapping(
            mine, [lib.canon(c) for c in writer.get("changedPaths") or []]))
    for lease in lib.iter_source_leases(root):
        if not lib.lease_owned_by_task(lease, task_id) or lib.lease_lifecycle(lease) != "live":
            continue
        found.update(lib.overlapping(
            mine, [lib.canon(t) for t in lease.get("targetPaths") or []]))
    return sorted(p for p in found if p)


def summary_ko(verdict, role, dups, violations, quota_info):
    if violations:
        return f"레인 위반 {len(violations)}건 — write 범위 밖 변경 감지, INTEGRATOR에 보고"
    if verdict == "DUPLICATE_GOAL_LIVE":
        peers = ", ".join(
            f"{d.get('taskId')}·점유{len(d.get('occupiedPaths') or [])}파일"
            for d in dups[:3]) or "-"
        return (f"같은 목표 라이브 중복 {len(dups)}건({peers}) — 이 채팅은 {role}: "
                "읽기 전용 검증 또는 사용자 확인 후 진행")
    if verdict == "DUPLICATE_GOAL_QUIET":
        return f"조용한 중복 목표 — {role}: 상대 마지막 checkpoint를 baseline으로 인수"
    if verdict == "SAME_GOAL_CLAIM_OVERLAP":
        return f"같은 목표의 미해제 쓰기 범위가 겹침 — {role}: 해제 확인 후 인수 가능"
    if verdict == "FOREIGN_CLAIM_OVERLAP":
        return f"다른 목표 claim/lease 겹침 — {role}: 비겹침 부분만 진행 가능"
    if verdict == "FOREIGN_WRITER_OVERLAP":
        return "다른 작업의 활성 편집 범위와 겹침 — 편집 종료 확인 후 다시 검사"
    if verdict == "SOURCE_LEASE_SCOPE_UNKNOWN":
        return "요청한 쓰기 범위의 임대 증거 미확인 — agent_scope_lease.py check로 확인"
    if role == "VERIFIER":
        return "읽기 전용 검증 진행 가능 — 점유 정보는 참고용"
    smoke = quota_info.get("chatSmokeRemaining") if isinstance(quota_info, dict) else None
    tail = f" · /chat 스모크 잔여 {smoke}회" if isinstance(smoke, int) else ""
    return f"진행 가능 — role={role}{tail}"


def build_next_commands(args, plan, lane_id, role):
    """Recommend writes only inside the lane's declared scope; advice is not authority."""
    if role not in {"OWNER", "TAKEOVER", "INTEGRATOR"}:
        return []
    lane = lib.plan_lane(plan, lane_id)
    paths = [p.strip() for p in (args.scope or "").split(",") if p.strip()]
    if plan is not None:
        declared = (lane or {}).get("writeScope")
        if not isinstance(declared, list) or not declared:
            return []
        allowed = [lib.canon(p) if isinstance(p, str) else None for p in declared]
        paths = paths or list(declared)
        requested = [lib.canon(p) for p in paths]
        # Overlap is symmetric; write containment must never include a parent.
        if (not all(allowed) or not all(requested)
                or any(not any(p == a or p.startswith(a + "/") for a in allowed)
                       for p in requested)):
            return []
    scope_args = " ".join("--path '" + p.replace("'", "''") + "'" for p in paths)
    task = args.task or "<taskId>"
    claim_task = f"--task {task}"
    if not args.task and lane is not None and role in {"OWNER", "TAKEOVER", "INTEGRATOR"}:
        # claim records --purpose in the journal only when opening a new task.
        purpose = f"[LANE: {plan['planId']}/{lane_id} role={role}]".replace("'", "''")
        claim_task = f"--slug <taskSlug> --purpose '{purpose}'"
    cmds = [
        f"python -B scripts/agent_scope_lease.py claim --agent {args.agent or '<agent>'} "
        f"{claim_task} {scope_args}".rstrip(),
        f"python -B scripts/coop_verify.py writer-begin --agent {args.agent or '<agent>'} "
        f"--task {task} {scope_args}".rstrip(),
    ]
    if plan is not None and lane_id:
        cmds.append(f"python -B scripts/codex_lane_quota.py acquire --plan "
                    f"{plan['planId']} --lane {lane_id} --resource gradle "
                    f"--build-host-id {(lane or {}).get('buildHostId', '<id>')} "
                    f"--owner {task}")
    return cmds


# [WHY 2026-10-25] Advisory-only contract: the pick comes from ONE explicit
# task's journal purpose — never inferred from goal key or peer journals — and
# the tool/skill/MCP is never executed (statuses stay NOT_RUN so the verifier
# can tell "adviser ran" apart from "tool ran").
def task_tool_selection(root, task):
    """Advisory from one explicit task; never execute its tool, skill or MCP."""
    packet = {"advisoryOnly": True, "selectionMode": "automatic-from-explicit-task",
              "executionStatus": "NOT_RUN", "skillExecutionStatus": "NOT_RUN",
              "mcpPreflight": {"status": "NOT_RUN", "reason": "connector-availability-not-probed"}}
    if not task:
        return {**packet, "status": "skipped", "reason": "task-not-provided"}
    # [WHY 2026-10-25] Strict task-id allowlist blocks traversal ("../outside")
    # before the JOURNAL_BASE join; an invalid id fails closed, file unopened.
    if not isinstance(task, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", task):
        return {**packet, "status": "error", "reason": "invalid-task-id"}
    phase = "task-journal"
    try:
        # Reuse the bounded, no-links metadata reader; never enumerate skills
        # or fall back to a different task when this task cannot be read.
        metadata = lib.journal_metadata(Path(root) / lib.JOURNAL_BASE / task / "journal.json",
                                         {"metadata_bytes": 0})
        if not isinstance(metadata, dict) or metadata.get("schemaVersion") != lib.JOURNAL_SCHEMA:
            return {**packet, "status": "error", "reason": "task-journal-schema-invalid"}
        purpose = metadata.get("purpose")
        if not isinstance(purpose, str) or not purpose.strip():
            return {**packet, "status": "skipped", "reason": "task-purpose-missing"}
        phase = "picker"
        from dot_tool_pick import pick
        choice = pick(Path(root), purpose)
        choice.pop("ask", None)  # purpose may be private; output only its hash
    # [WHY 2026-10-25] Phase-tagged reasons keep a journal denial distinct from
    # a picker denial, and raw exception text is never emitted — purposes and
    # paths may be private (tests assert the private marker stays absent).
    except (FileNotFoundError, NotADirectoryError):
        return {**packet, "status": "unavailable", "reason": phase + "-missing"}
    except PermissionError:
        return {**packet, "status": "denied", "reason": phase + "-access-denied"}
    except ImportError:
        return {**packet, "status": "unavailable", "reason": "picker-unavailable"}
    except (OSError, ValueError, TypeError):
        return {**packet, "status": "error", "reason": phase + "-invalid-or-unavailable"}
    # [WHY 2026-10-25] Output carries only sha256(purpose), never the purpose
    # itself — the journal purpose is user-private text; hash still lets a
    # reviewer confirm which input produced the pick.
    return {**packet, "status": "assessed", "inputSource": "task-journal-purpose",
            "inputSha256": hashlib.sha256(purpose.encode("utf-8")).hexdigest(), "pick": choice}


# [WHY 2026-10-25] One run scans all journals, then tool-selection re-reads the
# caller's own journal; a shared failure scope makes a denied file single-probe
# and keeps the "denied" verdict stable inside this invocation.
@lib.journal_metadata_failure_scope()
def run(root, args):
    plan, lane_id = None, None
    if args.lane:
        plan_id, _, lane_id = args.lane.partition("/")
        plan = lib.load_plan(root, plan_id)
        if plan is None:
            return {"schemaVersion": SCHEMA, "ok": False,
                    "reason": f"plan-missing:{plan_id}"}, 2
        # An explicit lane must establish identity before duplicate/owner logic.
        lane = lib.plan_lane(plan, lane_id)
        if (not lane_id.strip() or lane_id != lane_id.strip() or lane is None
                or not isinstance(lane.get("role"), str)
                or lane.get("role") not in
                {"OWNER", "TAKEOVER", "INTEGRATOR", "VERIFIER", "WAIT"}):
            return {"schemaVersion": SCHEMA, "ok": False,
                    "reason": f"lane-invalid:{lane_id}"}, 2
    scope = [lib.canon(p) for p in (args.scope or "").split(",") if p.strip()]
    if plan is not None and lane_id:
        lane = lib.plan_lane(plan, lane_id)
        if lane is not None and not scope:
            scope = list(lane.get("writeScope") or lane.get("readScope") or [])
    key = lib.normalize_key(args.goal_key) or \
        (lib.normalize_key(plan.get("goalKey")) if plan
         else "task:" + (args.task or "adhoc"))

    decision = lib.role_decision(root, key, scope, exclude_task=args.task,
                                 live_minutes=args.live_minutes,
                                 plan=plan, lane=lane_id)
    # [WHY 2026-11-07] A handoff is per-peer consent: it overrides only the
    # handing peer's own liveness. lib.role_decision skips the live check
    # whenever ANY handoff exists, so a second same-goal peer that is live
    # without a handoff would be masked into a TAKEOVER; keep it a HOLD.
    if decision["role"] == "TAKEOVER" and any(
            d.get("live") and not d.get("handoff")
            for d in decision.get("duplicates") or []):
        decision["role"] = "VERIFIER"
        decision["verdict"] = "DUPLICATE_GOAL_LIVE"
        decision["reason"] = ("same goal key + overlapping scope + live peer "
                              "without handoff alongside the handed-off peer")
    for dup in decision.get("duplicates") or []:
        dup["occupiedPaths"] = peer_occupied_paths(root, dup.get("taskId"), scope)
    if plan is not None and lane_id:
        lane = lib.plan_lane(plan, lane_id)
        if lane is not None and decision["role"] == "OWNER":
            # Plan role wins when no duplicate forces VERIFIER/TAKEOVER.
            decision["role"] = lane.get("role", decision["role"])
    violations = lane_violations(root, plan, lane_id) if plan and lane_id else []
    writers = live_writers(root, scope)
    edits = lib.unclaimed_edits(root, minutes=args.edit_minutes, scope=scope or None)
    stale = lib.stale_claims(root, hours=args.stale_hours)
    history = decision.get("historicalClaims") or []
    archived = [(row["taskId"], row["topic"], row["claimedAtUtc"]) for row in history]
    overlaps = overlapping_claims(root, scope, exclude_task=args.task, archived=archived)
    quota_info = quota_summary(root, plan, lane_id)

    verdict = decision["verdict"]
    if violations:
        verdict = "LANE_VIOLATION"
    elif (verdict not in HOLD_VERDICTS and decision["role"] in {"OWNER", "TAKEOVER", "INTEGRATOR"}
          and any(not args.task or writer["taskId"] != args.task
                  or (args.agent and writer["agent"] and writer["agent"] != args.agent)
                  for writer in writers)):
        verdict = "FOREIGN_WRITER_OVERLAP"
    body = {"schemaVersion": SCHEMA, "ok": True,
            "role": decision["role"], "verdict": verdict,
            "lane": args.lane or None, "goalKey": key,
            "duplicates": decision.get("duplicates") or [],
            "blockingClaims": decision.get("blockingClaims") or [],
            "baseline": decision.get("baseline"),
            "freeScope": decision.get("freeScope"),
            "liveWriters": writers,
            "unclaimedEdits": edits,
            "staleClaims": {"count": len(stale), "candidates": stale},
            "overlappingClaims": overlaps,
            "laneViolation": violations,
            "quota": quota_info,
            # [WHY 2026-10-25] Always-present field: even "skipped" reports an
            # explicit status+reason so consumers distinguish a real advisory
            # from a missing key or an unrun probe.
            "toolSelection": task_tool_selection(root, args.task),
            "nextCommands": ([] if verdict in HOLD_VERDICTS else
                             build_next_commands(args, plan, lane_id, decision["role"])),
            "summaryKo": summary_ko(verdict, decision["role"],
                                    decision.get("duplicates") or [],
                                    violations, quota_info)}
    if decision.get("sourceLeaseScanErrors"):
        body["sourceLeaseScanErrors"] = decision["sourceLeaseScanErrors"]
    if history:
        body["historicalClaims"] = history
    code = 7 if args.strict and verdict in HOLD_VERDICTS else 0
    return body, code


# [WHY 2026-10-25] Blocking verdicts only: a live duplicate, a foreign
# claim/lease overlap and a lane write-scope violation all block writes.
# Quiet/handoff duplicates can take over after an overlapping claim is released.
HOLD_VERDICTS = {"DUPLICATE_GOAL_LIVE", "FOREIGN_CLAIM_OVERLAP", "SAME_GOAL_CLAIM_OVERLAP",
                 "FOREIGN_WRITER_OVERLAP", "SOURCE_LEASE_SCOPE_UNKNOWN", "LANE_VIOLATION"}


def one_line(body):
    """`PARALLEL_PREFLIGHT status=<GO|HOLD> active_lanes=<n> overlaps=<n>`.

    Compact single-line verdict so dot can preflight a lane inside one chat
    message instead of parsing the full JSON body."""
    ok = body.get("ok", False)
    status = "GO" if ok and body.get("verdict") not in HOLD_VERDICTS else "HOLD"
    # [WHY 2026-10-25] active_lanes = live same-goal peers + open coop writers
    # touching scope; overlaps = foreign claims/live leases touching scope.
    # blockingClaims re-derives those same claims, so counting it too would
    # double-count one foreign claim.
    active = len(body.get("duplicates") or []) + len(body.get("liveWriters") or [])
    overlaps = len(body.get("overlappingClaims") or [])
    return (f"PARALLEL_PREFLIGHT status={status} "
            f"active_lanes={active} overlaps={overlaps}")


def main(argv=None):
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=".")
    parser.add_argument("--goal-key", default="")
    parser.add_argument("--lane", default="", help="planId/laneId")
    parser.add_argument("--scope", default="", help="콤마 구분 경로")
    parser.add_argument("--agent", default="")
    parser.add_argument("--task", default="")
    parser.add_argument("--live-minutes", type=int, default=lib.LIVE_MINUTES_DEFAULT)
    parser.add_argument("--edit-minutes", type=int, default=lib.EDIT_MINUTES_DEFAULT)
    parser.add_argument("--stale-hours", type=int, default=lib.STALE_CLAIM_HOURS)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--json", action="store_true", help="(호환용; 출력은 항상 JSON)")
    # [WHY 2026-10-25] --for-dot is an alias of --one-line: dispatched briefs
    # spell the flag either way, and one dest keeps both names on one attribute.
    parser.add_argument("--one-line", "--for-dot", dest="one_line",
                        action="store_true",
                        help="print one compact PARALLEL_PREFLIGHT line instead of JSON")
    args = parser.parse_args(argv)
    body, code = run(Path(args.root).resolve(), args)
    # [WHY 2026-10-25] --one-line replaces the whole stdout body, it does not
    # append to it: dot greps exactly one line, so stray JSON would break the
    # contract. Default (flag absent) output stays untouched.
    if args.one_line:
        print(one_line(body))
    else:
        print(json.dumps(body, ensure_ascii=True, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
