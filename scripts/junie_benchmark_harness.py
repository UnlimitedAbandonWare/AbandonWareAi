#!/usr/bin/env python3
"""Staged 1->2->3->5 benchmark & 7-workload evaluator for JetBrains Junie Lite CLI."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import junie_provider_adapter as adapter  # noqa: E402

DEFAULT_OUT_DIR = REPO_ROOT / "data" / "agent-handoff" / "junie-integration" / "bench-latest"
HALT_OUTCOMES = frozenset({
    "AUTH_REQUIRED", "AUTH_FAILED_401", "ACCESS_DENIED_403",
    "RATE_LIMITED_429", "CAPACITY_EXHAUSTED", "HEADLESS_FREE_AUTH_UNSUPPORTED",
})

SEVEN_WORKLOADS: tuple[dict[str, object], ...] = (
    {
        "id": "w1_java17_spring_analysis",
        "category": "Java 17 / Spring Boot analysis",
        "access": "read-only",
        "task": (
            "Read main/java/com/example/lms/api/ChatApiController.java and "
            "main/java/com/example/lms/service/ChatService.java. "
            "List the primary HTTP chat endpoints and service entrypoints with exact file:line references. "
            "Do NOT modify any files."
        ),
        "expectedTokens": ["ChatApiController", "ChatService"],
    },
    {
        "id": "w2_lc4j_rag_analysis_fix",
        "category": "LangChain4j 1.0.1 RAG analysis & fix",
        "access": "read-only",
        "task": (
            "Inspect build.gradle.kts and main/java/com/example/lms/gptsearch/decision/DynamicRagRoutePolicy.java. "
            "Confirm the langchain4j dependency pin version and summarize the 5 routing tiers with exact file:line citations. "
            "Do NOT modify any files."
        ),
        "expectedTokens": ["1.0.1", "DynamicRagRoutePolicy"],
    },
    {
        "id": "w3_junit_author_and_diagnose",
        "category": "Unit test authoring & failure diagnosis",
        "access": "read-only",
        "task": (
            "Inspect src/test/java/com/example/lms/agent/roster/PromptAgentTest.java and "
            "main/java/com/example/lms/prompt/StandardPromptBuilder.java. "
            "Explain how unit tests verify prompt construction and list 2 edge cases to test. "
            "Do NOT modify any files."
        ),
        "expectedTokens": ["StandardPromptBuilder", "PromptAgentTest"],
    },
    {
        "id": "w4_simple_bug_ui_fix",
        "category": "Simple bug & UI fix",
        "access": "read-only",
        "task": (
            "Read main/resources/static/js/chat-answer-renderer.js (first 120 lines) and "
            "identify the function that closes unfinished markdown code fences with exact line numbers. "
            "Do NOT modify any files."
        ),
        "expectedTokens": ["closeUnfinishedCodeFence"],
    },
    {
        "id": "w5_multifile_handoff",
        "category": "Multi-file edit & Devin-Junie handoff",
        "access": "read-only",
        "task": (
            "Read scripts/junie_free_policy.py and scripts/junie_provider_adapter.py. "
            "Summarize how billing guards and handoff-export/handoff-import preimage SHA-256 checks work. "
            "Do NOT modify any files."
        ),
        "expectedTokens": ["junie-lite", "managed-agent-handoff.v1"],
    },
    {
        "id": "w6_context_guideline_compliance",
        "category": "Project guidelines & context compliance",
        "access": "read-only",
        "task": (
            "Read the top 80 lines of AGENTS.md and GEMINI.md. "
            "State the forbidden git operations, dependency pin rule for dev.langchain4j, and primary /chat surface URL. "
            "Do NOT modify any files."
        ),
        "expectedTokens": ["1.0.1", "abandonwareai.kro.kr/chat"],
    },
    {
        "id": "w7_self_verify_and_report",
        "category": "Self-verification & evidence report",
        "access": "read-only",
        "task": (
            "Run `python -B scripts/manual_ops_verify.py --json` (if present, else `python -B -m py_compile scripts/junie_free_policy.py`) "
            "and report the exact command and exit code without modifying any files."
        ),
        "expectedTokens": ["exit"],
    },
)


def evaluate_task_result(
    spec: dict[str, object],
    receipt: dict[str, object],
    *,
    verify_exit: int = 0,
    verify_output: str = "",
) -> dict[str, object]:
    """Require real outcome OK + non-billing + verification pass + real diff for edits."""
    access = str(spec.get("access") or "read-only")
    changed = receipt.get("changedFiles") or []
    edit_verified = (access != "edit") or (
        isinstance(changed, list) and len(changed) > 0
        and all(isinstance(c, dict) and c.get("postSha256") != c.get("preSha256") for c in changed)
    )
    tokens = [str(t).lower() for t in (spec.get("expectedTokens") or [])]
    excerpt = str(receipt.get("resultExcerpt") or "").lower()
    content_match = all(tok in excerpt for tok in tokens) if tokens else True
    passed = (
        bool(receipt.get("ok"))
        and receipt.get("outcome") == "OK"
        and not bool(receipt.get("billingRisk"))
        and receipt.get("exitCode") == 0
        and verify_exit == 0
        and edit_verified
        and content_match
    )
    fail_reasons: list[str] = []
    if not receipt.get("ok") or receipt.get("outcome") != "OK":
        fail_reasons.append(f"outcome:{receipt.get('outcome') or receipt.get('reason')}")
    if receipt.get("billingRisk"):
        fail_reasons.append("billing_risk")
    if verify_exit != 0:
        fail_reasons.append(f"verify_exit:{verify_exit}")
    if not edit_verified:
        fail_reasons.append("no_verified_file_diff")
    if not content_match:
        fail_reasons.append("missing_expected_evidence_tokens")
    return {
        "id": spec.get("id"),
        "category": spec.get("category"),
        "verdict": "PASS" if passed else "FAIL",
        "reasons": fail_reasons,
        "outcome": receipt.get("outcome"),
        "observedModels": receipt.get("observedModels") or [],
        "totalCost": receipt.get("totalCost", 0.0),
        "durationMs": receipt.get("durationMs", 0),
        "verifyExit": verify_exit,
        "verifyOutput": verify_output[:200],
    }


def _stage_tasks(conc: int, workloads: tuple[dict[str, object], ...]) -> list[dict[str, object]]:
    tasks: list[dict[str, object]] = []
    for idx in range(conc):
        w = workloads[idx % len(workloads)]
        tasks.append({
            "worker": f"s{conc}-w{idx + 1}-{w['id']}",
            "access": "read-only",
            "task": w["task"],
            "allowed_paths": [],
        })
    return tasks


HALT_OUTCOMES = frozenset({
    "AUTH_REQUIRED",
    "AUTH_FAILED_401",
    "ACCESS_DENIED_403",
    "RATE_LIMITED_429",
    "CAPACITY_EXHAUSTED",
    "HEADLESS_FREE_AUTH_UNSUPPORTED",
})


def run_benchmark(
    *,
    stages: list[int],
    project: Path = REPO_ROOT,
    out_dir: Path = DEFAULT_OUT_DIR,
    dry_run: bool = False,
    max_steps: int = 12,
    timeout: int = 180,
) -> dict[str, object]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stage_reports: list[dict[str, object]] = []
    halt_reason: str | None = None
    max_verified_conc = 0

    for conc in stages:
        if halt_reason:
            stage_reports.append({
                "concurrency": conc, "status": "SKIPPED_AFTER_HALT",
                "haltReason": halt_reason, "results": [],
            })
            continue
        batch_tasks = _stage_tasks(conc, SEVEN_WORKLOADS)
        res = adapter.run_parallel_tasks(
            batch_tasks,
            concurrency=conc,
            project=project,
            out_dir=out_dir / f"stage-{conc}",
            dry_run=dry_run,
            default_max_steps=max_steps,
            default_timeout=timeout,
        )
        rows = res.get("results") or []
        latencies = [int(r.get("durationMs") or 0) for r in rows if isinstance(r, dict)]
        models = sorted({m for r in rows if isinstance(r, dict) for m in (r.get("observedModels") or [])})
        sessions = [r.get("sessionId") for r in rows if isinstance(r, dict) and r.get("sessionId")]
        total_cost = round(sum(float(r.get("totalCost") or 0.0) for r in rows if isinstance(r, dict)), 6)
        billing_risk = any(bool(r.get("billingRisk")) for r in rows if isinstance(r, dict))
        row_halt = next(
            (str(r.get("outcome")) for r in rows if isinstance(r, dict) and r.get("outcome") in HALT_OUTCOMES),
            None,
        )
        res_reason = res.get("reason")
        if (
            res.get("haltedReason")
            or res_reason in ("host_headroom_exceeded", "junie_disabled", "concurrency_exceeds_cap")
            or row_halt
            or billing_risk
            or total_cost > 0
        ):
            if billing_risk or total_cost > 0:
                halt_reason = "billing_risk_detected"
            elif row_halt:
                halt_reason = row_halt
            else:
                halt_reason = str(res.get("haltedReason") or res_reason)
        stage_ok = bool(res.get("ok")) and not halt_reason
        if stage_ok and not dry_run:
            max_verified_conc = max(max_verified_conc, conc)

        stage_reports.append({
            "concurrency": conc,
            "status": "DRY_RUN" if dry_run else ("PASS" if stage_ok else "FAIL"),
            "ok": stage_ok,
            "total": res.get("totalTasks", len(batch_tasks)),
            "succeeded": res.get("succeeded", 0),
            "uniqueSessions": len(set(sessions)),
            "observedModels": models,
            "totalCost": total_cost,
            "billingRisk": billing_risk,
            "wallDurationMs": res.get("durationMs", 0),
            "latencyMinMs": min(latencies) if latencies else 0,
            "latencyMedianMs": int(statistics.median(latencies)) if latencies else 0,
            "latencyMaxMs": max(latencies) if latencies else 0,
            "ramFreeGb": res.get("ramFreeGb"),
            "cpuPct": res.get("cpuPct"),
            "haltReason": halt_reason,
        })

    comparison = [
        {"agent": "Devin (swe-2-1-max)", "role": "Complex multi-file implementation & independent ops", "cost": "Standard Desktop/CLI Free on eligible Pro/Max/Teams; verify current account", "maxConcurrency": 20},
        {"agent": "SOL 6.2 (gpt-6.2-sol ultra)", "role": "Architecture, root-cause, dual cross-verification", "cost": "ChatGPT OAuth", "maxConcurrency": 2},
        {"agent": "Junie Lite (junie-lite)", "role": "Simple/medium edits, tests, bug/UI tweaks, overflow", "cost": "Free (JetBrains acct, recheck 2026-12-31)", "maxConcurrency": max_verified_conc or 1},
    ]

    report = {
        "schema": "awx.junie-benchmark.v1",
        "timestampUtc": datetime.now(timezone.utc).isoformat(),
        "dryRun": dry_run,
        "stagesRequested": stages,
        "maxVerifiedConcurrency": max_verified_conc,
        "haltedReason": halt_reason,
        "stages": stage_reports,
        "comparison": comparison,
        "ok": (halt_reason is None) and all(s["ok"] for s in stage_reports if s["status"] != "SKIPPED_AFTER_HALT"),
    }
    (out_dir / "benchmark-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "benchmark-report.md").write_text(render_markdown(report), encoding="utf-8")
    return report


def render_markdown(report: dict[str, object]) -> str:
    lines = [
        "# Junie Lite Staged Benchmark Report",
        f"- Timestamp (UTC): `{report.get('timestampUtc')}`",
        f"- Dry-run: `{report.get('dryRun')}` | Max Verified Concurrency: `{report.get('maxVerifiedConcurrency')}` | Halted: `{report.get('haltedReason')}`",
        "",
        "## Staged Concurrency Results",
        "| Concurrency | Status | Succeeded/Total | Observed Models | Cost | Median ms | Wall ms |",
        "|---:|---|---|---|---:|---:|---:|",
    ]
    for st in report.get("stages") or []:
        if not isinstance(st, dict):
            continue
        lines.append(
            f"| {st.get('concurrency')} | {st.get('status')} | {st.get('succeeded', 0)}/{st.get('total', 0)} | "
            f"{','.join(st.get('observedModels') or []) or '-'} | {st.get('totalCost', 0.0)} | "
            f"{st.get('latencyMedianMs', 0)} | {st.get('wallDurationMs', 0)} |"
        )
    lines.extend(["", "## Agent Role Comparison", "| Agent | Primary Role | Policy/Cost |", "|---|---|---|"])
    for c in report.get("comparison") or []:
        if isinstance(c, dict):
            lines.append(f"| {c['agent']} | {c['role']} | {c['cost']} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Staged Junie Lite benchmark harness")
    ap.add_argument("--stages", default="1,2,3,5")
    ap.add_argument("--project", default=str(REPO_ROOT))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-steps", type=int, default=12)
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    stages = [max(1, min(5, int(s.strip()))) for s in args.stages.split(",") if s.strip()]
    report = run_benchmark(
        stages=stages,
        project=Path(args.project),
        out_dir=Path(args.out_dir),
        dry_run=args.dry_run,
        max_steps=args.max_steps,
        timeout=args.timeout,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(report))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
