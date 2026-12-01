"""dot_morning_dispatch_recovery.py - pt343u morning recovery issuer.

Diagnosis this tool exists for: the DEMO1-DOT-Bounded-Autonomy scheduled
tick kept exit 0 while doing nothing - the wrapper still feeds the static
t337u goals doc whose three goal cursors are all failed/attempts=1
(retry_exhausted), so every core plan lands on NOOP/nothing_actionable.
Fix = fresh file-disjoint goal input + an issuer that reuses the existing
engine (dot_bounded_autonomy.plan_tick, imported read-only) and adds the
gates the old queue violated:

  * owned workspace route - every allowedFile under data/agent-handoff/
    (the t341u g2 noninteractive AskForApprovalNever denial class is
    structurally impossible; a real user denial is final, never replayed)
  * fenced tool + validator existence - the referenced skill/script and
    the focused_test target must exist in the live tree (the t341u g3
    wrong-validator/candidatesUNKNOWN class becomes a pre-admission
    rejection, not a runtime HOLD)
  * runtime-09 admission boundary - no new admissions at/after
    2026-11-09T09:00:00+09:00 (=00:00Z); a closed boundary reports
    GUARD_CLOSED honestly instead of emitting intents.

This issuer never launches a Codex, never edits the scheduled task, and
never writes under var/dot-bounded-autonomy (01 core is its single
publisher). Output is a bounded plan + optional adapted goals.v1 doc that
the DOT-owned wrapper consumes via its existing -GoalsPath parameter or
the DOT_BA_GOALS env override. Empty useful backlog -> honest NOOP.

Exit codes: 0 ok (ADMIT/NOOP/GUARD_CLOSED), 1 input/state error,
2 usage, 6 evidence unavailable.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

SCHEMA_PLAN = "awx.t343u.morning-recovery.plan.v1"
SCHEMA_STATUS = "awx.t343u.morning-recovery.status.v1"
SCHEMA_ADAPTED = "awx.dot-bounded-autonomy.goals.v1"

# pt343u: 2026-11-09T09:00:00+09:00 binding; no new admissions at/after it.
BOUNDARY_UTC_DEFAULT = "2026-11-09T00:00:00+00:00"
TARGET_TOTAL_WORKERS = 5        # directive: target 5 incl existing real workers
DISPATCH_INTENT_CAP = 3         # directive: controlled DOT calls <= 3
OWNED_ROUTE_PREFIX = "data/agent-handoff/"
STATE_DIR = "var/dot-bounded-autonomy"

_KIND_MAP = {
    "test": "test-regression", "review": "evidence", "decision": "evidence",
    "patch": "patch", "test-regression": "test-regression",
    "source-failure": "source-failure", "queued-brief": "queued-brief",
    "integration": "integration", "evidence": "evidence", "verify": "verify",
}
_PRIORITY_MAP = {"high": 2, "medium": 3, "low": 4}
_CMD_FILE_RE = re.compile(
    r"^(?:python(?:\.exe)?\s+-B\s+|node(?:\.exe)?\s+(?:--test\s+)?|"
    r"powershell(?:\.exe)?\s+-NoProfile\s+-ExecutionPolicy\s+Bypass\s+-File\s+)"
    r"([\w./\\-]+\.(?:py|ps1|js|cjs|mjs))")


def _import_engine():
    """기존 엔진 모듈을 읽기 전용으로 재사용한다 (수정/복제 아님)."""
    try:
        import dot_bounded_autonomy as dba
    except ImportError as exc:  # pragma: no cover - env-dependent
        raise RuntimeError("engine-import-failed:%s" % exc)
    return dba


def _sha256(path: Path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _free_ram_gb():
    """ctypes stdlib RAM probe; unmeasurable -> None (engine semantics)."""
    try:
        class _Mem(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        info = _Mem()
        info.dwLength = ctypes.sizeof(_Mem)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):
            return None
        return round(info.ullAvailPhys / (1024 ** 3), 2)
    except (AttributeError, OSError, ValueError):
        return None


def admission_open(now_epoch: float, boundary_epoch: float) -> bool:
    """runtime-09 가드: 경계 시각 이전에만 신규 admission 허용."""
    return float(now_epoch) < float(boundary_epoch)


def _iso_z(text):
    """입력 ISO를 epoch으로; 실패 시 None."""
    import datetime
    try:
        parsed = datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed.timestamp()


def _iso(epoch):
    import datetime
    return datetime.datetime.fromtimestamp(
        epoch, datetime.timezone.utc).isoformat(timespec="seconds")


def load_queue_doc(path: Path):
    """targets.json(queue|goals) 또는 goals.v1(goals|items) -> (rows, meta, err)."""
    if not path.is_file():
        return None, {}, "queue-doc-missing"
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None, {}, "queue-doc-unreadable"
    meta = {k: doc.get(k) for k in
            ("schemaVersion", "lane", "taskId", "purpose") if k in doc} \
        if isinstance(doc, dict) else {}
    if isinstance(doc, dict):
        rows = doc.get("queue") or doc.get("goals") or doc.get("items") or []
    elif isinstance(doc, list):
        rows = doc
    else:
        return None, meta, "queue-doc-schema"
    if not isinstance(rows, list):
        return None, meta, "queue-doc-schema"
    return rows, meta, None


def adapt_goal_07(row, now_epoch, dba):
    """t337u-07 스키마 행 -> goals.v1 행 (래퍼 Convert-Goal 의미와 동일).
    반환: (v1_row|None, reject_reason|None)."""
    if not isinstance(row, dict):
        return None, "goal_not_object"
    gid = str(row.get("id") or "").strip()
    if not gid:
        return None, "goal_id_invalid"
    status = str(row.get("status") or "").strip()
    if status != "READY":
        return None, "status_%s" % (status or "missing")
    if row.get("depends_on"):
        return None, "depends_on_unmet"
    deadline = None
    if row.get("expiresKST"):
        deadline = _iso_z(row.get("expiresKST"))
        if deadline is None:
            return None, "expires_unparsed"
        if deadline <= now_epoch:
            return None, "expired"
    kind = _KIND_MAP.get(str(row.get("kind") or "").strip().lower(), "evidence")
    files = row.get("allowed_files")
    if isinstance(files, dict):
        files = list(files.keys())
    allowed = [str(f).strip() for f in (files or []) if str(f).strip()]
    hashes = {}
    pre = row.get("expected_preimagehash") or {}
    for key, val in pre.items():
        v = str(val)
        if v == "ABSENT":
            hashes[str(key)] = None
        else:
            m = re.fullmatch(r"(?:sha256:)?([0-9a-fA-F]{64})", v)
            if m:
                hashes[str(key)] = m.group(1).lower()
    cmd = row.get("focused_test")
    cmd = str(cmd).strip() if isinstance(cmd, str) else None
    if cmd and not dba._trust_command(cmd):
        cmd = None
    title = str(row.get("goal") or row.get("title") or gid)
    title = re.sub(r"[\x00-\x1f]+", " ", title).strip()[:160]
    ev = row.get("evidence")
    if isinstance(ev, list):
        ev = " | ".join(str(e).strip() for e in ev)
    v1 = {
        "id": gid,
        "provenActionable": True,
        "ownProject": True,
        "kind": kind,
        "title": title,
        "allowedFiles": allowed,
        "targetHashes": hashes,
        "testCommand": cmd,
        "evidence": str(ev or "")[:200],
        "priority": _PRIORITY_MAP.get(str(row.get("priority") or "").lower(), 3),
        "deadlineUtc": deadline,
        "issuer": str(row.get("issuer") or "t343u-morning-issuer")[:100],
    }
    return v1, None


def _validator_target(cmd):
    """testCommand에서 실행 대상 스크립트 경로를 뽑는다 (존재성 검사용)."""
    if not cmd:
        return None
    cmd = cmd.strip()
    if re.match(r"^\.?[\\/]?gradlew", cmd):
        return "gradlew.bat"
    m = _CMD_FILE_RE.match(cmd)
    return m.group(1).replace("\\", "/") if m else None


def validate_row(row, v1, root: Path, denied_ids):
    """엔진 normalize 이전의 발행자 검증: 소유 경로/도구/검증자/리플레이."""
    checks = {"goalId": row.get("id") if isinstance(row, dict) else None,
              "ok": True, "reasons": []}
    files = (v1 or {}).get("allowedFiles") or []
    owned = [f for f in files
             if str(f).replace("\\", "/").casefold().startswith(OWNED_ROUTE_PREFIX)]
    checks["ownedRoute"] = len(files) > 0 and len(owned) == len(files)
    if not checks["ownedRoute"]:
        checks["reasons"].append("route_not_owned")
    tool = str((row or {}).get("tool") or "").strip()
    checks["tool"] = tool or None
    checks["toolExists"] = bool(tool) and (root / tool).is_file()
    if tool and not checks["toolExists"]:
        checks["reasons"].append("tool_missing")
    skill = str((row or {}).get("skill") or "").strip()
    checks["skill"] = skill or None
    checks["skillExists"] = (not skill) or \
        (root / ".agents" / "skills" / skill / "SKILL.md").is_file()
    if skill and not checks["skillExists"]:
        checks["reasons"].append("skill_missing")
    cmd = (v1 or {}).get("testCommand")
    target = _validator_target(cmd)
    checks["validator"] = cmd
    checks["validatorTarget"] = target
    # 검증자가 목표 자체의 allowedFiles 안에 새로 생기는 체크 스크립트면
    # (self-created) 존재 요구를 면제한다. repo 스크립트를 가리키면 실존해야 함
    # - t341u g3 의 'docs/kb 산출물 + docs/wiki 검증자' 오 차단.
    self_created = target is not None and target in files
    checks["validatorExists"] = bool(cmd) and (
        self_created or (target is not None and (root / target).is_file()))
    if not cmd:
        checks["reasons"].append("validator_absent")
    elif not checks["validatorExists"]:
        checks["reasons"].append("validator_missing:%s" % (target or cmd))
    replay = str((row or {}).get("replayOf") or "").strip()
    checks["replayOf"] = replay or None
    if replay and replay != "never" and replay in denied_ids:
        checks["reasons"].append("never_replay:%s" % replay)
    if replay and replay not in ("never",) and replay in denied_ids:
        checks["ok"] = False
    if checks["reasons"]:
        checks["ok"] = False
    return checks


def build_inventory(state, active_workers, free_ram_gb, tick_detail=None):
    """엔진 inventory 맵 구성. 활성 워커 수는 호출자/관측값만 사용한다."""
    inv = {
        "activeDotCodex": int(active_workers or 0),
        "unknownDotCodex": 0,
        "freeRamGB": free_ram_gb,
        "cooldownUntil": (state.get("rateLimit") or {}).get("cooldownUntil"),
        "authBlockUntil": state.get("authBlockUntil"),
        "stopSentinel": False,
        "unknownGoalHashes": [],
        "blockedTargets": [],
    }
    if isinstance(tick_detail, dict):
        inv["observedActiveJobs"] = tick_detail.get("activeJobs")
        inv["observedAt"] = tick_detail.get("ts")
    return inv


def cmd_plan(args, dba) -> int:
    root = Path(args.root).resolve()
    now = _iso_z(args.now) if args.now else time.time()
    if now is None:
        print(json.dumps({"error": "now-unparsed", "value": args.now}))
        return 2
    boundary = _iso_z(args.boundary_utc) if args.boundary_utc else \
        _iso_z(BOUNDARY_UTC_DEFAULT)
    guard = {"boundaryUtc": _iso(boundary), "nowUtc": _iso(now),
             "open": admission_open(now, boundary),
             "reason": None if admission_open(now, boundary)
             else "admission_boundary_09_kst"}

    rows, meta, err = load_queue_doc(Path(args.goals))
    state_path = Path(args.state)
    try:
        state = json.loads(state_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        state = None
    plan = {
        "schemaVersion": SCHEMA_PLAN,
        "lane": "t343u/morning",
        "taskId": meta.get("taskId"),
        "generatedAtUtc": _iso(now),
        "guard09": guard,
        "engine": {"module": "scripts/dot_bounded_autonomy.py",
                   "sha256": _sha256(SCRIPT_DIR / "dot_bounded_autonomy.py"),
                   "reusedFunctions": ["normalize_goal", "goal_hash",
                                       "plan_tick", "_trust_command",
                                       "_epoch", "_iso"]},
        "input": {"goalsPath": str(args.goals), "queueMeta": meta,
                  "queueError": err,
                  "statePath": str(args.state),
                  "stateSha256": _sha256(state_path),
                  "statePresent": state is not None},
        "capacity": {"targetTotalWorkers": TARGET_TOTAL_WORKERS,
                     "dispatchIntentCap": DISPATCH_INTENT_CAP,
                     "existingRealWorkers": int(args.active_workers or 0)},
        "decision": None, "reason": None,
        "validation": [], "admissions": [], "dispatchIntents": [],
        "queued": [], "skipped": [], "rejected": [],
        "handoff": {
            "goalsDoc": "data/agent-handoff/t343u/morning/targets.json",
            "consumeVia": [
                "scripts/dot_autonomy_tick.ps1 -GoalsPath <abs targets.json>",
                "DOT_BA_GOALS=<abs adapted goals.v1> + existing task action"],
            "note": "dispatch intents are data only - the DOT-owned "
                    "launcher executes; this issuer never spawns Codex"},
    }
    if err or state is None:
        plan["decision"], plan["reason"] = "NOOP", err or "state-unreadable"
        print(json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=True))
        return 1

    # 07 스키마 -> goals.v1 어댑트 + 발행자 검증 (엔진 이전 단계)
    denied_ids = {str(j.get("goalId")) for j in (state.get("jobs") or {}).values()
                  if (j.get("lastError") or {}).get("class") == "UserDenied"
                  or "user_denied" in (j.get("failures") or [])}
    adapted, adapter_rejects = [], {}
    for row in rows:
        if isinstance(row, dict) and "provenActionable" in row:
            adapted.append(row)  # already goals.v1
            continue
        v1, why = adapt_goal_07(row, now, dba)
        if v1 is None:
            adapter_rejects[row.get("id") if isinstance(row, dict) else "?"] = why
        else:
            adapted.append((row, v1))
    # validate 원본행 기준 (07 또는 v1)
    checked = []
    for item in adapted:
        src_row, v1 = item if isinstance(item, tuple) else (item, item)
        chk = validate_row(src_row, v1, root, denied_ids)
        chk["goalHash"] = dba.goal_hash(dba.normalize_goal(v1)[0]) \
            if dba.normalize_goal(v1)[0] else None
        plan["validation"].append(chk)
        if chk["ok"]:
            checked.append(v1)
        else:
            plan["rejected"].append({"goalId": chk["goalId"],
                                     "reasons": chk["reasons"]})
    plan["input"]["adaptedEligible"] = len(checked)
    plan["input"]["adapterRejected"] = adapter_rejects

    inv = build_inventory(state, args.active_workers, args.free_ram_gb
                          if args.free_ram_gb is not None else _free_ram_gb())
    plan["capacity"]["freeRamGB"] = inv["freeRamGB"]
    slots5 = max(0, TARGET_TOTAL_WORKERS - int(args.active_workers or 0))
    plan["capacity"]["slotsForTarget5"] = slots5

    engine_state = dict(state)
    if args.max_codex is not None:
        cfg = dict(engine_state.get("config") or {})
        cfg["maxCodex"] = int(args.max_codex)
        engine_state["config"] = cfg
    engine_plan = dba.plan_tick(engine_state, checked, inv, now)
    plan["enginePlan"] = {
        "action": engine_plan.get("action"), "reason": engine_plan.get("reason"),
        "actionable": engine_plan.get("actionable"),
        "capacity": engine_plan.get("capacity"),
        "noop": engine_plan.get("noop")}
    plan["admissions"] = engine_plan.get("admissions") or []
    plan["queued"] = engine_plan.get("queued") or []
    plan["skipped"] = engine_plan.get("skipped") or []
    for rej in engine_plan.get("rejected") or []:
        plan["rejected"].append(rej)

    if not guard["open"]:
        plan["decision"], plan["reason"] = "GUARD_CLOSED", guard["reason"]
        # 경계 이후에는 admission을 전부 큐 보류로 되돌리고 (실행 불가 표시),
        # 이미 skipped/rejected 된 행에도 경계 사유를 표시한다.
        for adm in plan["admissions"]:
            plan["queued"].append({"goalId": adm.get("goalId"),
                                   "goalHash": adm.get("goalHash"),
                                   "reason": "admission_boundary_09_kst"})
        plan["admissions"] = []
        for row in plan["skipped"]:
            row["queuedButGuardClosed"] = True
        for row in plan["rejected"]:
            row["queuedButGuardClosed"] = True
    elif plan["admissions"]:
        plan["decision"] = "ADMIT"
        intents = []
        for adm in plan["admissions"][:DISPATCH_INTENT_CAP]:
            intents.append({
                "jobId": adm.get("jobId"), "goalId": adm.get("goalId"),
                "taskId": adm.get("taskId"), "goalHash": adm.get("goalHash"),
                "kind": adm.get("kind"), "priority": adm.get("priority"),
                "staggerIndex": adm.get("staggerIndex"),
                "notBeforeUtc": adm.get("notBeforeUtc"),
                "launchVia": "dot-cli-kit", "mode": "intent-only"})
            if len(intents) >= slots5:
                break
        plan["dispatchIntents"] = intents
    else:
        plan["decision"] = "NOOP"
        plan["reason"] = engine_plan.get("reason") or "nothing_actionable"

    if args.emit_adapted:
        out = Path(args.emit_adapted)
        rel = os.path.relpath(out.resolve(), root).replace("\\", "/")
        if not rel.casefold().startswith(OWNED_ROUTE_PREFIX):
            plan["emitError"] = "emit-path-not-owned:%s" % rel
            print(json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=True))
            return 6
        doc = {"schemaVersion": SCHEMA_ADAPTED,
               "adaptedFrom": str(args.goals).replace("\\", "/"),
               "adaptedAt": _iso(now), "adapter": "dot_morning_dispatch_recovery.py",
               "goals": checked}
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        plan["emitted"] = rel
    print(json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_status(args, dba) -> int:
    state_path = Path(args.state)
    try:
        state = json.loads(state_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        print(json.dumps({"schemaVersion": SCHEMA_STATUS,
                          "error": "state-unreadable"}))
        return 1
    cursor = state.get("goalCursor") or {}
    jobs = state.get("jobs") or {}
    out = {
        "schemaVersion": SCHEMA_STATUS,
        "atUtc": _iso(time.time()),
        "statePath": str(state_path),
        "enabled": state.get("enabled"),
        "tick": state.get("tick"),
        "cursorCounts": {},
        "consumedGoalHashes": sorted(k for k, v in cursor.items()
                                     if v.get("status") in
                                     ("failed", "denied", "done", "hold")),
        "openJobs": [j.get("jobId") for j in jobs.values()
                     if j.get("status") in
                     ("queued", "running", "awaiting_approval",
                      "launch_failed")],
        "jobs": {jid: {"status": j.get("status"), "goalId": j.get("goalId"),
                       "failures": j.get("failures")}
                 for jid, j in jobs.items()},
    }
    for cur in cursor.values():
        key = cur.get("status") or "?"
        out["cursorCounts"][key] = out["cursorCounts"].get(key, 0) + 1
    print(json.dumps(out, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="dot_morning_dispatch_recovery",
                                 description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="bounded admission plan (intent data only)")
    p.add_argument("--goals", required=True, help="targets.json / goals doc")
    p.add_argument("--state", default=str(DEFAULT_ROOT / STATE_DIR / "state.json"))
    p.add_argument("--root", default=str(DEFAULT_ROOT))
    p.add_argument("--now", default=None, help="ISO epoch override (tests)")
    p.add_argument("--boundary-utc", default=None,
                   help="admission boundary override (tests)")
    p.add_argument("--active-workers", type=int, default=0,
                   help="existing real DOT workers (observed count)")
    p.add_argument("--free-ram-gb", type=float, default=None)
    p.add_argument("--max-codex", type=int, default=None,
                   help="engine maxCodex override (clamped 3..5 by engine)")
    p.add_argument("--emit-adapted", default=None,
                   help="write adapted goals.v1 doc (data/agent-handoff/ only)")
    s = sub.add_parser("status", help="read-only loop status summary")
    s.add_argument("--state", default=str(DEFAULT_ROOT / STATE_DIR / "state.json"))
    args = ap.parse_args(argv)
    try:
        dba = _import_engine()
    except RuntimeError as exc:
        print(json.dumps({"error": str(exc)}))
        return 6
    if args.cmd == "plan":
        return cmd_plan(args, dba)
    return cmd_status(args, dba)


if __name__ == "__main__":
    sys.exit(main())
