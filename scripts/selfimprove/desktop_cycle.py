"""Reconcile Desktop self-correction observations and existing work journals."""

from __future__ import annotations

import argparse
from datetime import timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from common import bounded, output_lock, read_json, utc, write_json


ROOT = Path(__file__).resolve().parents[2]
STATE = "var/selfimprove/desktop-cycle"
SCHEMA = "awx.selfimprove.desktop-cycle.v1"
CADENCE = {
    "runtime": 30, "interference": 30, "homepage": 60, "rag": 120,
    "recovery": 120, "regression": 360, "skills": 1440, "outcomes": 1440,
    "legacy": 10080,
}
PRIORITY = ("runtime", "homepage", "rag", "regression", "interference", "recovery", "skills", "legacy")
STOP_REASONS = ("authentication", "permission", "rate-limit", "delivery-unknown", "ownership", "unreproduced", "failed-verification", "approval-required")


def command(root, args, timeout):
    return subprocess.run(args, cwd=root, capture_output=True, encoding="utf-8",
                          errors="replace", timeout=timeout, check=False,
                          env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})


def observation(status, reason, **details):
    return {"status": status, "reason": reason, **details}


def boot_observation(root, now):
    receipt = read_json(bounded(root, "var/post-boot-recovery/latest.json"), {})
    finished = receipt.get("finishedAtUtc")
    if receipt.get("dryRun") is not False or not finished or not timedelta() <= now - utc(finished) <= timedelta(minutes=20):
        return observation("NOT_RUN", "watchdog-receipt-missing-or-stale")
    status = receipt.get("status")
    if status not in {"PASS", "PARTIAL", "FAIL", "OK"}:
        return observation("NOT_RUN", "watchdog-status-unrecognized")
    rag = receipt.get("services", {}).get("rag-backend-18180", {})
    if rag.get("status") in {"FAIL", "FAILED", "HELD"}:
        return observation("FAIL", "watchdog-rag-unhealthy", watchdog=status)
    return observation("PASS" if status in {"PASS", "OK"} else "HOLD", "watchdog-observed",
                       watchdog=status, receiptUtc=finished)


def homepage(root, now):
    rel = f"var/chat-browser-verify/desktop-cycle-{now:%Y%m%dT%H%M%S%f}.json"
    path = bounded(root, rel)
    run = command(root, ["node", "scripts/chat_public_browser_verify.mjs", "--url",
                         "https://abandonwareai.kro.kr/chat", "--out", rel, "--timeout-ms", "16000"], 45)
    report = read_json(path, {})
    if report.get("schema") != "awx.chat-public-browser-verify.v1":
        return observation("NOT_RUN", "browser-receipt-missing")
    no_replay = {401: "authentication", 403: "permission", 429: "rate-limit"}
    for section in ("navigation", "heartbeat"):
        http = report.get(section, {}).get("httpStatus")
        if http in no_replay:
            return observation("HOLD", no_replay[http], evidence=rel, hardStop=True)
    band = "PASS" if run.returncode == 0 and report.get("verdict") == "PASS" else "FAIL"
    return observation(band, "browser-shell-and-disclosure", evidence=rel, productQuality="NOT_RUN",
                       releaseIdentity="NOT_RUN", consoleErrors=report.get("console", {}).get("errorCount"))


def probe(root, lane, now):
    py = [sys.executable, "-B"]
    if lane == "runtime":
        return boot_observation(root, now)
    if lane == "homepage":
        return homepage(root, now)
    commands = {
        "interference": (py + ["scripts/agent_obs_cli.py", "admission"], 30),
        "rag": (py + ["-m", "pytest", "-q", "-p", "no:cacheprovider", "scripts/test_dynamic_rag_benchmark.py"], 40),
        "recovery": (py + ["scripts/post_boot_checkpoint_resume.py", "--compact", "--plan-resume"], 60),
        "regression": (["node", "--test", "--test-reporter=tap", "scripts/chat_ui_incomplete_final_tests.cjs"], 30),
        "skills": (py + ["scripts/selfimprove/run.py", "scheduled-report", "--hours", "24", "--max-seconds", "12"], 30),
        "legacy": (py + ["scripts/wiki_lint.py"], 30),
    }
    args, limit = commands[lane]
    run = command(root, args, limit)
    if lane == "interference":
        data = json.loads(run.stdout)
        admission = data.get("admission", {})
        if run.returncode or not data.get("ok") or data.get("stale") or data.get("degraded"):
            return observation("NOT_RUN", "admission-snapshot-unavailable")
        held = admission.get("recommendedAction") != "ADMIT_NORMAL" or bool(data.get("directives"))
        return observation("HOLD" if held else "PASS", "shared-admission-snapshot",
                           effectiveSlots=admission.get("effectiveSlots"), directives=len(data.get("directives", [])))
    if lane == "recovery":
        line = next((line for line in run.stdout.splitlines() if line.startswith("POST_BOOT_CHECKPOINT_RESUME ")), "")
        values = {k: int(v) for k, v in re.findall(r"\b(resumableFleets|resumableVerify|resumable|activePids)=(\d+)", line)}
        return observation("PASS" if run.returncode == 0 and values else "NOT_RUN", "read-only-recovery-plan", **values)
    if lane == "skills":
        data = json.loads(run.stdout)
        return observation("PASS" if run.returncode == 0 and data.get("status") == "PASS" else "HOLD",
                           "redacted-session-report", files=data.get("files"), incidents=len(data.get("incidents", [])))
    failed = run.returncode == 1
    if lane == "regression":
        failed = failed and bool(re.search(r"^# fail [1-9]\d*$", run.stdout, re.MULTILINE))
    elif lane == "rag":
        failed = failed and bool(re.search(r"\b[1-9]\d* failed\b", run.stdout))
    return observation("PASS" if run.returncode == 0 else "FAIL" if failed else "NOT_RUN",
                       f"{lane}-local-check", exitCode=run.returncode)


def new_state():
    return {"schema": SCHEMA, "lanes": {}, "cases": {}, "ticks": 0, "suppressed": 0,
            "observations": 0, "usableObservations": 0, "recurrences": 0, "accepted": 0,
            "claimed": 0, "elevated": 0, "failedVerification": 0, "resolutionSeconds": 0}


def paused(directory):
    return read_json(bounded(directory, "pause.json"), {}).get("paused", False) is not False


def state_at(directory):
    state = read_json(bounded(directory, "state.json"), None)
    if state is None:
        return new_state()
    if set(new_state()) - state.keys() or state.get("schema") != SCHEMA:
        raise ValueError("unrecognized-state")
    return state


def due(state, lane, now):
    last = state["lanes"].get(lane, {}).get("checkedAt")
    slot_seconds = CADENCE[lane] * 60
    return last is None or int(now.timestamp()) // slot_seconds > int(utc(last).timestamp()) // slot_seconds


def remember(state, lane, result, now):
    previous = state["lanes"].get(lane, {})
    state["lanes"][lane] = {**result, "checkedAt": now.isoformat()}
    if lane == "outcomes":
        return
    state["observations"] += 1
    state["usableObservations"] += result["status"] in {"PASS", "FAIL"}
    if lane not in PRIORITY:
        return
    for item in state["cases"].values():
        if item["lane"] == lane and item["state"] in {"OBSERVED", "READY"}:
            if result["status"] == "PASS" or (result["status"] == "FAIL" and result["reason"] != item["reason"]):
                item["state"] = "CLEARED"
            elif result["status"] != "FAIL":
                item["state"] = "OBSERVED"
    if result["status"] != "FAIL":
        return
    key = f"{lane}:{result['reason']}"
    case = state["cases"].get(key)
    if case is None or case["state"] in {"CLEARED", "ACCEPTED"}:
        recurrence = case is not None and case["state"] == "ACCEPTED"
        state["recurrences"] += recurrence
        generation = case["generation"] + 1 if case else 1
        signature = sha256(key.encode("utf-8")).hexdigest()[:10]
        case = {"lane": lane, "reason": result["reason"], "generation": generation,
                "taskId": f"desktop-correction-{lane}-{signature}-{generation}", "state": "OBSERVED",
                "firstSeen": now.isoformat(), "previousAcceptedTask": case["taskId"] if recurrence else None}
        state["cases"][key] = case
    else:
        state["suppressed"] += 1
        if case["state"] == "OBSERVED" and previous.get("status") == "FAIL" and previous.get("reason") == case["reason"]:
            case["state"] = "READY"
    case["lastSeen"] = now.isoformat()
    case["lastEvidence"] = result.get("evidence")


def tick(root, directory, state, clock=utc, check=probe):
    if paused(directory):
        return []
    state["ticks"] += 1
    ran = []
    for lane in CADENCE:
        now = clock()
        if paused(directory):
            break
        if state["lanes"].get(lane, {}).get("hardStop") or not due(state, lane, now):
            continue
        started = time.monotonic()
        try:
            result = observation("RECORDED", "local-collector-snapshot") if lane == "outcomes" else check(root, lane, now)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            result = observation("NOT_RUN", "probe-unavailable")
        result["elapsedMs"] = round((time.monotonic() - started) * 1000)
        result["finishedAt"] = clock().isoformat()
        remember(state, lane, result, now)
        write_json(bounded(directory, "state.json"), state)
        ran.append(lane)
    if not ran:
        state["ticks"] -= 1
    return ran


def claim(directory, state, now):
    if paused(directory) or any(case["state"] == "CLAIMED" for case in state["cases"].values()):
        return None
    ready = [case for case in state["cases"].values() if case["state"] == "READY"
             and not due(state, case["lane"], now)]
    if not ready:
        return None
    case = min(ready, key=lambda row: (PRIORITY.index(row["lane"]), row["firstSeen"]))
    case.update(state="CLAIMED", claimedAt=now.isoformat())
    state["claimed"] += 1
    write_json(bounded(directory, "state.json"), state)
    return case


def clear_hard_stop(directory, state, lane):
    if not state["lanes"].get(lane, {}).get("hardStop"):
        raise ValueError("lane-has-no-hard-stop")
    state["lanes"][lane]["hardStop"] = False
    write_json(bounded(directory, "state.json"), state)


def close_case(root, directory, state, task, action, reason, acceptance_refs=()):
    matches = [case for case in state["cases"].values() if case["taskId"] == task and case["state"] == "CLAIMED"]
    if len(matches) != 1 or paused(directory):
        raise ValueError("case-not-claimed-or-paused")
    case = matches[0]
    now = utc()
    if action == "accept":
        sys.path.insert(0, str(root / "scripts"))
        import work_journal

        if not acceptance_refs:
            raise ValueError("independent-acceptance-ref-required")
        packet = work_journal.handoff(root, task, write=False, acceptance_refs=acceptance_refs)
        stages = packet["completionStages"]
        if not all(stages[stage]["status"] == "PASS" for stage in ("authorCheck", "sourceApplication", "independentAcceptance")):
            raise ValueError("current-source-or-independent-acceptance-missing")
        case.update(state="ACCEPTED", closedAt=now.isoformat(), acceptanceRefs=list(acceptance_refs))
        state["accepted"] += 1
        state["resolutionSeconds"] += int((now - utc(case["firstSeen"])).total_seconds())
    else:
        case.update(state="ELEVATED", closedAt=now.isoformat(), escalation=reason)
        state["elevated"] += 1
        state["failedVerification"] += reason == "failed-verification"
    write_json(bounded(directory, "state.json"), state)
    return case


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("tick", "status", "pause", "resume", "claim", "accept", "elevate", "clear-hold"))
    parser.add_argument("--task")
    parser.add_argument("--reason", choices=STOP_REASONS)
    parser.add_argument("--lane", choices=CADENCE)
    parser.add_argument("--acceptance-ref", action="append", default=[])
    args = parser.parse_args()
    if (args.action in {"accept", "elevate"}) != bool(args.task) or (args.action == "elevate") != bool(args.reason):
        parser.error("accept needs --task; elevate needs --task and --reason")
    if (args.action == "clear-hold") != bool(args.lane):
        parser.error("clear-hold needs --lane")
    if (args.action == "accept") != bool(args.acceptance_ref):
        parser.error("accept needs --acceptance-ref")
    try:
        directory = bounded(ROOT, STATE)
        if args.action in {"pause", "resume"}:
            with output_lock(directory, "control.lock"):
                write_json(bounded(directory, "pause.json"), {"paused": args.action == "pause"})
            result = {"paused": paused(directory)}
        else:
            with output_lock(directory):
                state = state_at(directory)
                if args.action == "claim":
                    result = {"case": claim(directory, state, utc())}
                elif args.action in {"accept", "elevate"}:
                    result = {"case": close_case(ROOT, directory, state, args.task, args.action,
                                                 args.reason, args.acceptance_ref)}
                elif args.action == "clear-hold":
                    clear_hard_stop(directory, state, args.lane)
                    result = {"clearedLane": args.lane}
                else:
                    ran = tick(ROOT, directory, state) if args.action == "tick" else []
                    result = {**state, "ran": ran, "paused": paused(directory)}
        print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
        return 0
    except BlockingIOError:
        print('{"status":"HOLD","reason":"cycle-already-running"}')
        return 2
    except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
        print(json.dumps({"status": "HOLD", "reason": type(exc).__name__}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
