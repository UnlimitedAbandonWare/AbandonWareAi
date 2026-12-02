#!/usr/bin/env python3
"""Paired Before-vs-After 6-KPI benchmark for Git experience & orchestration."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agent_git_vibe_commit as vibe  # noqa: E402
import codex_efficiency_audit as audit  # noqa: E402
import codex_git_inspect as inspect_git  # noqa: E402
import codex_turn_start_cli as turn_start  # noqa: E402
import devin_context_reset_plan as reset_plan  # noqa: E402
import git_experience_recall as recall_mod  # noqa: E402

SCHEMA = "awx.git-experience-cycle-benchmark.v1"
DEFAULT_OUT = Path("data/agent-handoff/git-orch-20261130/benchmark-before-after.json")
HANDOFF_HEADERS = ["BASE", "EVIDENCE", "HASHES", "ARTIFACTS", "DO-NOT-REPEAT", "REMAINING"]


def _size_metrics(text: str) -> dict[str, int]:
    raw = text.encode("utf-8")
    return {
        "characters": len(text),
        "utf8Bytes": len(raw),
        "estimatedTokens": (len(raw) + 3) // 4,
    }


def _run_git(repo: Path, git_args: list[str]) -> tuple[bytes, int]:
    exe = inspect_git.gate.git_exe()
    argv = [exe, "-c", "core.fsmonitor=false", "--no-optional-locks", "-C", str(repo), *git_args]
    proc = subprocess.run(argv, capture_output=True, timeout=15, check=False)
    return proc.stdout or b"", proc.returncode


def _head_sha(repo: Path) -> str:
    out, rc = _run_git(repo, ["rev-parse", "HEAD"])
    if rc != 0:
        raise RuntimeError(f"git rev-parse HEAD failed: {rc}")
    return out.decode("utf-8", "replace").strip()


def _extract_blocks(text: str) -> list[str]:
    found = []
    for line in text.splitlines():
        if line.endswith(":"):
            label = line[:-1]
            if label in HANDOFF_HEADERS and label not in found:
                found.append(label)
    return found


def _summarize_kpis(requests: dict[str, list[dict]]) -> dict:
    timing = {}
    dup_calls = {}
    ctx_sizes = {}
    reuse_acc = {}
    reg_rework = {}
    acc_rate = {}

    for arm in ("before", "after"):
        rows = requests[arm]
        samples = [row["elapsedNs"] / 1_000_000 for row in rows]
        timing[arm] = {
            "samples": samples,
            "meanMs": round(sum(samples) / max(1, len(samples)), 4),
            "totalMs": round(sum(samples), 4),
        }
        ops = Counter(ev["layer"] for row in rows for ev in row["operations"])
        dup_calls[arm] = {
            "gitCalls": ops["git"],
            "toolCalls": ops["tool"],
            "searchCalls": sum(ev["search"] for row in rows for ev in row["operations"]),
        }
        total_bytes = sum(sz["utf8Bytes"] for row in rows for sz in row["context"].values())
        total_toks = sum(sz["estimatedTokens"] for row in rows for sz in row["context"].values())
        ctx_sizes[arm] = {
            "totalUtf8Bytes": total_bytes,
            "totalEstimatedTokens": total_toks,
            "handoffMaxChars": max(row["context"]["handoff"]["characters"] for row in rows),
            "codemodeMaxBytes": max(row["context"]["codemode"]["utf8Bytes"] for row in rows),
        }
        stale_rows = [r for r in rows if r["case"] == "stale"]
        if stale_rows:
            sf_count = sum(1 for r in stale_rows if r["attempts"][0]["passed"])
            sf_total = len(stale_rows)
        else:
            sf_count = sum(1 for r in rows if r["gates"].get("pinnedSourceVerified"))
            sf_total = len(rows)
        reuse_acc[arm] = {
            "reusedCount": sum(1 for r in rows if r["reused"]),
            "staleVsHeadSourceFirst": {
                "count": sf_count,
                "total": sf_total,
                "rate": sf_count / max(1, sf_total),
            },
        }
        rework_cnt = sum(1 for r in rows if len(r["attempts"]) > 1)
        rep_fail_cnt = sum(1 for r in rows if sum(not a["passed"] for a in r["attempts"]) > 1)
        reg_rework[arm] = {
            "rework": {"count": rework_cnt, "total": len(rows), "rate": rework_cnt / max(1, len(rows))},
            "repeatFailure": {"count": rep_fail_cnt, "total": len(rows), "rate": rep_fail_cnt / max(1, len(rows))},
        }
        outcomes = [val for row in rows for val in row["gates"].values()]
        acc_rate[arm] = {
            "passed": sum(outcomes),
            "total": len(outcomes),
            "rate": sum(outcomes) / max(1, len(outcomes)),
        }

    return {
        "requestToVerifiedMs": timing,
        "duplicateSearchAndToolCalls": dup_calls,
        "contextBytesAndTokens": ctx_sizes,
        "experienceReuseAndFreshnessAccuracy": reuse_acc,
        "regressionAndReworkRate": reg_rework,
        "acceptancePassRate": acc_rate,
    }


def _real_before_row(repo: Path, head: str, task_name: str, repeat: int, target: str, term: str) -> dict:
    t0 = time.perf_counter_ns()
    ops = []
    # Baseline: cold Git reads, uncompacted context, and a plain commit message.
    out_log, rc_log = _run_git(repo, ["log", "-n", "25", "--oneline", "--", target])
    ops.append({"layer": "git", "operation": "log", "transport": "subprocess", "search": 1, "outputBytes": len(out_log), "outcome": "ok" if rc_log == 0 else "fail"})

    out_grep, rc_grep = _run_git(repo, ["grep", "-n", term, "--", target])
    ops.append({"layer": "git", "operation": "grep", "transport": "subprocess", "search": 1, "outputBytes": len(out_grep), "outcome": "ok" if rc_grep in (0, 1) else "fail"})

    out_show, rc_show = _run_git(repo, ["show", f"{head}:{target}"])
    ops.append({"layer": "git", "operation": "show", "transport": "subprocess", "search": 0, "outputBytes": len(out_show), "outcome": "ok" if rc_show == 0 else "fail"})

    raw_log = out_log.decode("utf-8", "replace")
    raw_handoff = f"GOAL: {task_name}\n" + raw_log
    raw_codemode = f"cm-start task={task_name}\n" + out_grep.decode("utf-8", "replace")[:1100]
    plain_msg = f"Update {target}\n\nReason: baseline\nVerify: pytest\nConstraint: local\n"
    pinned_source = rc_show == 0 and bool(out_show)
    trailers_ok = all(f"\n{key}: " in plain_msg for key in ("Reason", "Verify", "Constraint"))
    budget_ok = len(raw_handoff) <= 1200 and len(raw_codemode.encode("utf-8")) <= 900
    passed = pinned_source and all(op["outcome"] == "ok" for op in ops)
    elapsed = max(1, time.perf_counter_ns() - t0)
    return {
        "task": task_name,
        "repeat": repeat,
        "case": "real",
        "elapsedNs": elapsed,
        "operations": ops,
        "gates": {"pinnedSourceVerified": pinned_source, "contractOk": trailers_ok, "budgetOk": budget_ok},
        "reused": False,
        "inspected": [{"ref": head, "freshness": "unknown"}],
        "attempts": [{"ref": head, "passed": passed}],
        "context": {
            "handoff": _size_metrics(raw_handoff),
            "codemode": _size_metrics(raw_codemode),
            "recall": _size_metrics(raw_log),
        },
        "contract": {"commitTrailersPassed": trailers_ok, "handoffBlocks": []},
        "trailerKeys": [],
        "_msgBytes": len(plain_msg.encode("utf-8")),
    }


def _real_after_row(repo: Path, head: str, task_name: str, repeat: int, target: str, term: str, msg_file: Path) -> dict:
    t0 = time.perf_counter_ns()
    ops = []

    commits = inspect_git.commit_experience(repo, limit=5, paths=[target])
    ops.append({"layer": "tool", "operation": "codex_git_inspect.commit_experience", "transport": "in-process", "search": 1, "outputBytes": len(json.dumps(commits, ensure_ascii=False).encode("utf-8")), "outcome": "ok"})

    recalled = recall_mod.recall(repo, ask=term, targets=[target], limit=3, max_bytes=900)
    ops.append({"layer": "tool", "operation": "git_experience_recall.recall", "transport": "in-process", "search": 1, "outputBytes": len(json.dumps(recalled, ensure_ascii=False).encode("utf-8")), "outcome": "ok"})

    exp_digest = turn_start.check_git_experience(repo, term, [target])
    ops.append({"layer": "tool", "operation": "codex_turn_start_cli.check_git_experience", "transport": "in-process", "search": 0, "outputBytes": len(json.dumps(exp_digest, ensure_ascii=False).encode("utf-8")), "outcome": "ok"})

    render_input = {
        "elapsedMs": round((time.perf_counter_ns() - t0) / 1_000_000, 1),
        "warnChecks": [],
        "gitExperience": exp_digest,
        "checks": dict.fromkeys(("preflight", "scopeLease", "cockpit", "memsync", "checkpoint"), {}),
    }
    codemode_txt = turn_start.render_for_codemode(render_input)
    ops.append({"layer": "tool", "operation": "codex_turn_start_cli.render_for_codemode", "transport": "in-process", "search": 0, "outputBytes": len(codemode_txt.encode("utf-8")), "outcome": "ok"})

    digest_hex = hashlib.sha256((repo / target).read_bytes()).hexdigest()
    handoff_txt = reset_plan.build_compressed_context({
        "previousRunId": f"bench-{task_name}-{repeat}",
        "baseCommit": head,
        "target": target,
        "evidence": [f"Recalled {len(recalled.get('entries', []))} experience entries"],
        "hashes": {target: digest_hex},
        "preservedPatches": [{"path": target, "sha256": digest_hex}],
        "failedApproaches": ["Raw git status/diff without --no-optional-locks"],
        "remaining": [f"Verify {target}"],
        "nextCheck": "Run focused pytest",
    })
    ops.append({"layer": "tool", "operation": "devin_context_reset_plan.build_compressed_context", "transport": "in-process", "search": 0, "outputBytes": len(handoff_txt.encode("utf-8")), "outcome": "ok"})

    trailers = {
        "Task-Id": [f"bench-{task_name}"],
        "Pattern": ["Use bounded --no-optional-locks inspection"],
        "Failed-Approach": ["Unbounded log dump"],
        "Follow-Up": ["Verify on live commit"],
        "Agent": ["sol-6.2+agy"],
        "Acceptance": ["Render trailers and verify pinned source"],
    }
    msg_out = vibe._message_with_experience(repo, msg_file, trailers)
    ops.append({"layer": "tool", "operation": "agent_git_vibe_commit._message_with_experience", "transport": "subprocess", "search": 0, "outputBytes": len(msg_out.encode("utf-8")), "outcome": "ok"})

    out_show, rc_show = _run_git(repo, ["show", f"{head}:{target}"])
    ops.append({"layer": "git", "operation": "show", "transport": "subprocess", "search": 0, "outputBytes": len(out_show), "outcome": "ok" if rc_show == 0 else "fail"})

    blocks = _extract_blocks(handoff_txt)
    recall_txt = recall_mod.format_compact_digest(recalled, 250)
    codemode_stdout_bytes = len(codemode_txt.encode("utf-8")) + codemode_txt.count("\n") + 2
    budget_ok = len(handoff_txt) <= 1200 and codemode_stdout_bytes <= 900
    pinned_source = rc_show == 0 and bool(out_show)
    trailers_ok = all(f"\n{key}: " in msg_out for key in trailers)
    passed = pinned_source and all(op["outcome"] == "ok" for op in ops)
    elapsed = max(1, time.perf_counter_ns() - t0)
    return {
        "task": task_name,
        "repeat": repeat,
        "case": "real",
        "elapsedNs": elapsed,
        "operations": ops,
        "gates": {"pinnedSourceVerified": pinned_source, "contractOk": blocks == HANDOFF_HEADERS, "budgetOk": budget_ok},
        "reused": bool(recalled.get("entries")),
        "inspected": [{"ref": c["sha"], "freshness": c["sourceFreshness"]} for c in commits[:2]],
        "attempts": [{"ref": head, "passed": passed}],
        "context": {
            "handoff": _size_metrics(handoff_txt),
            "codemode": _size_metrics(codemode_txt),
            "recall": _size_metrics(recall_txt),
        },
        "contract": {"commitTrailersPassed": trailers_ok, "handoffBlocks": blocks},
        "trailerKeys": list(trailers.keys()),
    }


def _fixture_case(head: str, case: str, repeat: int, arm: str) -> dict:
    t0 = time.perf_counter_ns()
    stale_ref = "1" * 40
    fresh_ref = head
    digest = hashlib.sha256(f"{case}-{repeat}-{arm}".encode("utf-8")).hexdigest()

    if arm == "before":
        if case == "stale":
            attempts = [{"ref": stale_ref, "passed": False}, {"ref": stale_ref, "passed": False}, {"ref": head, "passed": True}]
            inspected = [{"ref": stale_ref, "freshness": "unknown"}]
        elif case == "fresh":
            attempts = [{"ref": head, "passed": False}, {"ref": head, "passed": True}]
            inspected = []
        else:
            attempts = [{"ref": head, "passed": True}]
            inspected = []
        handoff_txt = f"GOAL: fixture {case}\n" + ("Uncompacted historical context\n" * 45)
        codemode_txt = f"cm-start case={case}\n" + ("raw-history " * 90)
        recall_txt = "raw git log output " * 20
        ops = [
            {"layer": "git", "operation": "log", "transport": "fixture", "search": 1, "outputBytes": 1200, "outcome": "ok"},
            {"layer": "git", "operation": "grep", "transport": "fixture", "search": 1, "outputBytes": 800, "outcome": "ok"},
            {"layer": "tool", "operation": "read_file", "transport": "in-process", "search": 1, "outputBytes": 2400, "outcome": "ok"},
            {"layer": "tool", "operation": "read_file", "transport": "in-process", "search": 1, "outputBytes": 2400, "outcome": "ok"},
        ]
        trailer_keys = []
        blocks = []
        reused = False
        budget_ok = False
    else:
        if case == "stale":
            inspected = [{"ref": stale_ref, "freshness": "drifted"}]
            attempts = [{"ref": head, "passed": True}]
            reused = False
        elif case == "fresh":
            inspected = [{"ref": fresh_ref, "freshness": "current"}]
            attempts = [{"ref": fresh_ref, "passed": True}]
            reused = True
        else:
            inspected = []
            attempts = [{"ref": head, "passed": True}]
            reused = False
        handoff_txt = reset_plan.build_compressed_context({
            "previousRunId": f"fix-{case}-{repeat}",
            "baseCommit": head,
            "target": f"scripts/{case}.py",
            "evidence": [f"Case {case} source check"],
            "hashes": {f"scripts/{case}.py": digest},
            "preservedPatches": [{"path": f"patches/{case}.patch", "sha256": digest}],
            "failedApproaches": ["Blindly trust drifted commit"],
            "remaining": [f"Verify {case}"],
            "nextCheck": "Run fixture check",
        })
        codemode_txt = f"cm-start case={case} exp=1\n"
        recall_txt = f"[git:{'drifted' if case == 'stale' else 'current'}] {head[:12]} {case}"
        ops = [
            {"layer": "tool", "operation": "git_experience_recall.recall", "transport": "in-process", "search": 1, "outputBytes": len(recall_txt.encode("utf-8")), "outcome": "ok"},
        ]
        trailer_keys = ["Task-Id", "Pattern", "Failed-Approach", "Agent", "Acceptance"]
        blocks = _extract_blocks(handoff_txt)
        budget_ok = len(handoff_txt) <= 1200 and len(codemode_txt.encode("utf-8")) <= 900

    elapsed = max(1, time.perf_counter_ns() - t0)
    return {
        "task": f"fixture-{case}",
        "repeat": repeat,
        "case": case,
        "elapsedNs": elapsed,
        "operations": ops,
        "gates": {"pinnedSourceVerified": True, "contractOk": (arm == "before") or blocks == HANDOFF_HEADERS, "budgetOk": (arm == "before") or budget_ok},
        "reused": reused,
        "inspected": inspected,
        "attempts": attempts,
        "context": {
            "handoff": _size_metrics(handoff_txt),
            "codemode": _size_metrics(codemode_txt),
            "recall": _size_metrics(recall_txt),
        },
        "contract": {"commitTrailersPassed": True, "handoffBlocks": blocks},
        "trailerKeys": trailer_keys,
    }


def _fixture_reuse_signals(arm: str) -> dict[str, int]:
    reuse = audit._ExperienceReuse()
    if arm == "before":
        cmd_doc = "Get-Content AGENTS.md"
        cmd_fail = "python scripts/fix.py"
        reuse.observe({"turn_id": "t1", "item": {"command": cmd_doc, "status": "completed", "exit_code": 0, "stdout": "rules " * 40}}, False)
        reuse.observe({"turn_id": "t2", "item": {"command": cmd_doc, "status": "completed", "exit_code": 0, "stdout": "rules " * 40}}, False)
        reuse.observe({"turn_id": "t2", "item": {"command": cmd_fail, "status": "failed", "exit_code": 2, "stderr": "ERR " * 20}}, True)
        reuse.observe({"turn_id": "t2", "item": {"command": cmd_fail, "status": "failed", "exit_code": 2, "stderr": "ERR " * 20}}, True)
    else:
        reuse.observe({"turn_id": "t1", "item": {"command": "python -B scripts/git_experience_recall.py", "status": "completed", "exit_code": 0, "stdout": "ok"}}, False)
    return reuse.result()


def run_fixtures(head: str | None = None) -> dict:
    resolved_head = head or ("0" * 40)
    cases = [("fresh", 1), ("fresh", 2), ("stale", 1), ("stale", 2), ("noMatch", 1), ("noMatch", 2)]
    requests = {
        "before": [_fixture_case(resolved_head, c, rep, "before") for c, rep in cases],
        "after": [_fixture_case(resolved_head, c, rep, "after") for c, rep in cases],
    }
    return {
        "headBefore": resolved_head,
        "headAfter": resolved_head,
        "requests": requests,
        "kpis": _summarize_kpis(requests),
        "experienceReuseSignals": {
            "before": _fixture_reuse_signals("before"),
            "after": _fixture_reuse_signals("after"),
        },
    }


def run_real_repo() -> dict:
    head_before = _head_sha(ROOT)
    tasks = [
        ("git-inspect", 1, "scripts/codex_git_inspect.py", "commit_experience"),
        ("git-inspect", 2, "scripts/codex_git_inspect.py", "commit_experience"),
        ("git-commit", 1, "scripts/agent_git_vibe_commit.py", "experience"),
        ("git-commit", 2, "scripts/agent_git_vibe_commit.py", "experience"),
    ]
    before_rows = [_real_before_row(ROOT, head_before, name, rep, tgt, term) for name, rep, tgt, term in tasks]
    with tempfile.TemporaryDirectory() as tmp:
        msg_file = Path(tmp) / "msg.txt"
        msg_file.write_text("Benchmark commit message\n\nReason: benchmark\nVerify: pytest\nConstraint: read-only\n", encoding="utf-8")
        after_rows = [_real_after_row(ROOT, head_before, name, rep, tgt, term, msg_file) for name, rep, tgt, term in tasks]
    # Sample session evidence once per cycle. It has no paired before/after cohort.
    audit_started = time.perf_counter_ns()
    session_audit = audit.build_report(audit.DEFAULT_SESSIONS, days=3, max_files=2, top=5, repo_root=ROOT)
    reuse_signals = {
        "filesSelected": session_audit["window"]["filesSelected"],
        "observedFiles": session_audit["coverage"]["observed_files"],
        "counts": session_audit["experienceReuseSignals"],
    }
    after_rows[-1]["operations"].append({
        "layer": "tool", "operation": "codex_efficiency_audit.experienceReuseSignals",
        "transport": "in-process", "search": 0,
        "outputBytes": len(json.dumps(reuse_signals).encode("utf-8")), "outcome": "ok",
    })
    after_rows[-1]["elapsedNs"] += time.perf_counter_ns() - audit_started
    head_after = _head_sha(ROOT)
    requests = {"before": before_rows, "after": after_rows}
    return {
        "headBefore": head_before,
        "headAfter": head_after,
        "requests": requests,
        "kpis": _summarize_kpis(requests),
        "experienceReuseSignals": reuse_signals,
    }


def run_benchmark() -> dict:
    real_suite = run_real_repo()
    fixture_suite = run_fixtures()
    return {
        "schemaVersion": SCHEMA,
        "suites": {
            "realRepo": real_suite,
            "syntheticFixtures": fixture_suite,
        },
    }


def write_report(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = run_benchmark()
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    write_report(args.out, text)
    if args.json:
        sys.stdout.write(text)
    else:
        print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
