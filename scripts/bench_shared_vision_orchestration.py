#!/usr/bin/env python3
"""Compare two orchestration policies on identical, offline fixtures."""

import argparse
import io
import json
import shutil
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import rag_server_coord as rag
import shared_vision_arbiter as arbiter
import shared_vision_hub as hub


DOMAIN_MAP = Path(__file__).resolve().parents[1] / "configs/shared_vision_domains.json"
HEAD = "a" * 40
OLD_HEAD = "b" * 40
ARTIFACT = "c" * 64
CHAT = "main/java/com/example/lms/service/ChatService.java"
WORKER = "bench-worker"
TASK = "bench-task"


def write_text(root, rel, content):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def write_json(root, rel, data):
    write_text(root, rel, json.dumps(data) + "\n")


def ratio(numerator, denominator):
    return {"numerator": numerator, "denominator": denominator,
            "value": round(numerator / denominator, 6)}


def task(agent, path, symbol="", **fields):
    return {"agent": agent, "taskId": agent + "-task", "paths": [path],
            "symbols": [f"{path}::{symbol}"] if symbol else [], **fields}


def decision(root, owner, proposal, v2, authoritative=False):
    if not v2:
        # The modeled legacy scheduler sees exact paths held by existing work.
        return "WAIT" if set(owner["paths"]) & set(proposal["paths"]) else "START"
    snapshot = {"claims" if authoritative else "agents": [owner]}
    config = arbiter.load_domain_config(root / "configs/shared_vision_domains.json")
    result = arbiter.decide_action(snapshot, proposal, domain_config=config, head=HEAD)
    return result["verdict"]


def starts(verdict):
    # COORDINATE_NOTIFY stays outside immediate admission in this simulation.
    return verdict in {"START", "PARALLEL_OK"}


def conflict_escape(root, v2):
    fixtures = (
        (task("owner", CHAT, "answer"), task("new", CHAT, "answer")),
        (task("owner", "fixture/edit"), task("new", "fixture/edit/file.py")),
        (task("owner", CHAT), task("new", "main/resources/application.yml")),
        (task("owner", "fixture/a.py", needsRestart=True),
         task("new", "fixture/b.py", needsRestart=True)),
    )
    escaped = sum(starts(decision(root, owner, proposal, v2)) for owner, proposal in fixtures)
    return {"conflict_escape_rate": ratio(escaped, len(fixtures))}


def duplicate_rework(root, v2):
    goal = "Add trace evidence to the chat answer"
    fixtures = (
        (task("owner", CHAT, "answer", goal=goal), task("new", CHAT, "formatAnswer", goal=goal), True),
        (task("owner", CHAT, goal=goal),
         task("new", "main/java/com/example/lms/service/ChatWorkflow.java", goal=goal), True),
        (task("owner", CHAT, "answer", goal=goal),
         task("new", CHAT, "buildPrompt", goal="Limit memory input length"), False),
    )
    # Requests without a semantic duplicate block require a new work item,
    # including requests deferred until a file is free.
    repeated = false_blocks = duplicates = 0
    for owner, proposal, is_duplicate in fixtures:
        blocked = decision(root, owner, proposal, v2) == "BLOCK_DUPLICATE"
        duplicates += is_duplicate
        repeated += is_duplicate and not blocked
        false_blocks += blocked and not is_duplicate
    return {"duplicate_rework_rate": ratio(repeated, duplicates),
            "false_duplicate_blocks": false_blocks}


def parallel_schedule(root, v2):
    fixtures = (
        ("fixture/a.py", "fixture/a.py", "parse", "format", False),
        ("fixture/a.py", "fixture/b.py", "parse", "format", False),
        ("fixture/a.py", "fixture/a.py", "parse", "parse", False),
        ("fixture/a.py", "fixture/a.py", "parse", "format", True),
    )
    duration = 2
    makespan = waiting = 0
    for old_path, new_path, old_symbol, new_symbol, claimed in fixtures:
        verdict = decision(root, task("owner", old_path, old_symbol),
                           task("new", new_path, new_symbol), v2, authoritative=claimed)
        start_tick = 0 if starts(verdict) else duration
        waiting += start_tick
        makespan += start_tick + duration
    jobs = 2 * len(fixtures)
    return {"parallel_throughput_jobs_per_tick": ratio(jobs, makespan),
            "wait_ratio": ratio(waiting, jobs * duration + waiting)}


def dead_owner_recovery(root, v2):
    owners = {101: "dead", 102: "reused", 103: "live", 104: "unknown"}
    expected = {"owner-101-task", "owner-102-task"}
    state_path = root / "store/state.json"
    write_json(root, "store/state.json", {
        "agents": [task(f"owner-{pid}", f"fixture/{pid}.py", pid=pid) for pid in owners],
    })

    def owner_probe(entry):
        state = owners[entry["pid"]]
        return {"state": state, "bound": True,
                **{kind: state == kind for kind in ("dead", "reused", "live")}}

    snapshot = arbiter.load_snapshot(state_path)
    if v2:
        with patch.object(arbiter, "owner_probe", side_effect=owner_probe):
            result = arbiter.reclaim_dead(snapshot, apply=True, store_dir=root / "store",
                                          state_path=state_path)
        if result["applyError"]:
            raise RuntimeError(result["applyError"])
    # Score recovery against persisted state, including protection of uncertain owners.
    remaining = {row["taskId"] for row in arbiter.iter_state_entries(arbiter.load_snapshot(state_path))}
    removed = {f"owner-{pid}-task" for pid in owners} - remaining
    return {"dead_owner_recovery_rate": ratio(len(removed & expected), len(expected)),
            "false_reclaims": len(removed - expected)}


def hub_json(root, *args):
    output = io.StringIO()
    with redirect_stdout(output):
        code = hub.main([*args, "--root", str(root), "--store", str(root / "store"), "--json"])
    if code:
        raise RuntimeError(f"hub {args[0]} exited {code}")
    return json.loads(output.getvalue())


def compaction_continuity(root, v2):
    write_text(root, CHAT, "class ChatService {}\n")
    fields = {
        "taskId": TASK, "editingFiles": [CHAT], "symbols": [f"{CHAT}::answer"],
        "dependsOn": ["upstream-task"], "baseCommit": HEAD,
        "verificationReceipt": "synthetic-check-pass", "nextAction": "recheck candidate hash",
    }
    # Both arms start from the same context. Resume consumes only persisted data.
    if v2:
        hub_json(root, "register", "--agent", WORKER, "--task-id", fields["taskId"],
                 "--path", CHAT, "--symbol", fields["symbols"][0],
                 "--depends-on", fields["dependsOn"][0], "--base-commit", fields["baseCommit"],
                 "--verification-receipt", fields["verificationReceipt"])
        hub_json(root, "checkpoint", "--agent", WORKER, "--task-id", TASK,
                 "--data", json.dumps({"nextAction": fields["nextAction"]}))
        checkpoint = hub_json(root, "resume-packet", "--task-id", TASK)["checkpoint"]
        resumed = {**checkpoint["agentEntry"], **checkpoint["data"]}
    else:
        # The modeled legacy handoff persists only the task, path and free-text next action.
        write_json(root, "handoff.json", {key: fields[key] for key in ("taskId", "editingFiles", "nextAction")})
        resumed = json.loads((root / "handoff.json").read_text(encoding="utf-8"))
    return {"compaction_continuity_retention": ratio(
        sum(resumed.get(key) == value for key, value in fields.items()), len(fields))}


def stale_integration(root, v2):
    write_text(root, CHAT, "class ChatService {}\n")
    preimage = arbiter.sha256_file(root, CHAT)["sha256"]
    entry = task("bench", CHAT, baseCommit=HEAD, preimages={CHAT: preimage})
    snapshot = {"tasks": [entry]}
    stale_blocks = false_blocks = stale_count = 0
    for head, changed in ((HEAD, False), (OLD_HEAD, False), (HEAD, True), (OLD_HEAD, True)):
        write_text(root, CHAT, "class Changed {}\n" if changed else "class ChatService {}\n")
        stale = changed or head != HEAD
        if v2:
            result = arbiter.pre_integration_check(snapshot, entry["taskId"], root=root, head=head)
            blocked = not result["integrationReady"]
        else:
            # Legacy trusts the recorded clean base and does not recheck it at integration.
            blocked = not entry.get("baseCommit")
        stale_count += stale
        stale_blocks += stale and blocked
        false_blocks += not stale and blocked
    return {"stale_base_integration_block_rate": ratio(stale_blocks, stale_count),
            "false_integration_blocks": false_blocks}


def runtime_http(info_build, info_commit, healthy):
    health = (200, {"status": "UP"}) if healthy else (503, {"status": "DOWN"})
    responses = {
        ("GET", "http://127.0.0.1:18181/actuator/health"): health,
        ("GET", "http://127.0.0.1:18181/actuator/info"):
            (200, {"awx": {"buildId": info_build}, "git": {"commit": {"id": info_commit}}}),
        ("GET", "http://127.0.0.1:18180/chat"): (200, {}),
        ("POST", "http://127.0.0.1:18180/api/chat/sync"): (400, {}),
    }

    def request(method, url, body=None):
        status, payload = responses[method, url]
        return {"status": status, "body": json.dumps(payload), "contentType": "application/json"}

    return request


def rag_source_match(root, v2):
    write_text(root, CHAT, "class ChatService {}\n")
    fingerprint = rag.live_source_fingerprints(root)
    if not fingerprint["available"]:
        raise RuntimeError("fixture source fingerprint unavailable")
    write_json(root, "var/chat-vibe-refresh/cycles/bench/build.json", {
        "buildId": "bench-build", "sha256": ARTIFACT,
        "packagedDigestsSha256": fingerprint["packagedDigestsSha256"],
        "sourceProvenance": {"archiveBuildId": "bench-build", "archiveCommit": HEAD},
        "verifiedAt": "2026-01-01T00:00:00Z",
    })
    fixtures = (
        ("matched", rag.HEALTHY), ("source", rag.STALE), ("artifact", rag.STALE),
        ("build", rag.STALE), ("commit", rag.STALE), ("health", rag.UNHEALTHY),
    )
    correct = 0
    for drift, expected in fixtures:
        write_text(root, CHAT, "class Changed {}\n" if drift == "source" else "class ChatService {}\n")
        release = "d" * 12 if drift == "artifact" else ARTIFACT[:12]
        write_json(root, "run/g2-runtime/current.json", {"release": f"boot-{release}"})
        request = runtime_http("old-build" if drift == "build" else "bench-build",
                               OLD_HEAD if drift == "commit" else HEAD, drift != "health")
        if v2:
            with patch.object(rag, "http_request", side_effect=request):
                actual = rag.classify(rag.verify_source_match(root), {})
        else:
            health = request("GET", "http://127.0.0.1:18181/actuator/health")
            chat = request("GET", "http://127.0.0.1:18180/chat")
            actual = rag.HEALTHY if health["status"] == chat["status"] == 200 else rag.UNHEALTHY
        correct += actual == expected
    return {"rag_source_match_detection_accuracy": ratio(correct, len(fixtures))}


SCENARIOS = (
    conflict_escape, duplicate_rework, parallel_schedule, dead_owner_recovery,
    compaction_continuity, stale_integration, rag_source_match,
)


def benchmark():
    results = {}
    with TemporaryDirectory(prefix="shared-vision-bench-") as temp:
        for scenario in SCENARIOS:
            arms = {}
            for arm, v2 in (("legacy_baseline", False), ("shared_vision_v2", True)):
                root = Path(temp) / scenario.__name__ / arm
                config = root / "configs/shared_vision_domains.json"
                config.parent.mkdir(parents=True)
                shutil.copyfile(DOMAIN_MAP, config)
                arms[arm] = scenario(root, v2)
            results[scenario.__name__] = arms
    return {"schemaVersion": "awx.shared-vision.bench.v1", "mode": "offline-fixtures",
            "legacyBaseline": "modeled policies", "timingUnit": "logical ticks", "scenarios": results}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the JSON report")
    parser.add_argument("--out", type=Path, help="also write the JSON report to this path")
    args = parser.parse_args(argv)
    result = benchmark()
    report = json.dumps(result) + "\n"
    if args.out:
        args.out.write_text(report, encoding="utf-8", newline="\n")
    if args.json:
        print(report, end="")
    else:
        for name, arms in result["scenarios"].items():
            print(f"{name} {json.dumps(arms)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
