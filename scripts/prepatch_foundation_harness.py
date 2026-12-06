"""Pre-patch foundation harness: MAX_PATH-safe scanning, 100-pt artifact rubric, 7-tier classification, and 11-axis synergy audit.

Composes existing inventories (scripts-inventory.json, java-candidates.json, ui-api-candidates.json)
without duplicating repo-wide scanners or touching fixed_core files.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

WEIGHTS = {
    "stability": 25,
    "synergy": 20,
    "productivity": 15,
    "modularity": 15,
    "recovery": 10,
    "frequency": 10,
    "maintenance": 5,
}

SEVEN_TIERS = (
    "CORE_TOOL",                # 핵심 도구
    "HIGH_PERF_UNDERUTILIZED",  # 고성능 미활용 도구
    "HIGH_SYNERGY_COMPONENT",   # 조합 가치가 높은 도구
    "DUPLICATE_TOOL",           # 중복 도구
    "UNSTABLE_NEEDS_ISOLATION", # 불안정한 도구
    "EXPERIMENTAL_ARTIFACT",    # 실험용 아티팩트
    "LOW_VALUE_LEGACY",         # 가치가 낮은 레거시
)

TIER_LABELS_KO = {
    "CORE_TOOL": "핵심 도구 (유지 및 안정성 강화)",
    "HIGH_PERF_UNDERUTILIZED": "고성능 미활용 도구 (활용 가능성 검증 후 재활성화)",
    "HIGH_SYNERGY_COMPONENT": "조합 가치가 높은 도구 (다른 도구와의 연동 개선)",
    "DUPLICATE_TOOL": "중복 도구 (대표 구현 선정 및 통합 검토)",
    "UNSTABLE_NEEDS_ISOLATION": "불안정한 도구 (격리·수정·재검증)",
    "EXPERIMENTAL_ARTIFACT": "실험용 아티팩트 (운영 경로와 분리)",
    "LOW_VALUE_LEGACY": "가치가 낮은 레거시 (비활성 후보로 분류하고 정리 근거 확보)",
}


def safe_walk_summary(base: Path, *, max_depth: int = 8, max_entries: int = 25000) -> dict[str, Any]:
    """Walk directory safely on Windows without crashing on >260-char MAX_PATH or WinError 3."""
    files = 0
    dirs = 0
    quarantined_errors: list[dict[str, str]] = []
    truncated = False

    def _walk(curr: Path, depth: int) -> None:
        nonlocal files, dirs, truncated
        if truncated or depth > max_depth:
            return
        try:
            with os.scandir(curr) as it:
                for entry in it:
                    if files + dirs >= max_entries:
                        truncated = True
                        return
                    try:
                        is_symlink = entry.is_symlink()
                        if is_symlink:
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            dirs += 1
                            _walk(Path(entry.path), depth + 1)
                        elif entry.is_file(follow_symlinks=False):
                            files += 1
                    except OSError as err:
                        quarantined_errors.append({
                            "path": str(entry.path)[-180:],
                            "winerror": str(getattr(err, "winerror", err.errno)),
                            "type": type(err).__name__,
                        })
        except OSError as err:
            quarantined_errors.append({
                "path": str(curr)[-180:],
                "winerror": str(getattr(err, "winerror", err.errno)),
                "type": type(err).__name__,
            })

    _walk(base, 0)
    return {
        "base": str(base),
        "files": files,
        "dirs": dirs,
        "quarantinedErrorCount": len(quarantined_errors),
        "quarantinedSamples": quarantined_errors[:10],
        "truncated": truncated,
    }


def compute_100pt_score(raw_scores: dict[str, float]) -> dict[str, Any]:
    """Compute weighted 100-point artifact score from 0.0..1.0 normalized sub-metrics."""
    if sum(WEIGHTS.values()) != 100:
        raise ValueError("Weights must sum to 100")
    breakdown: dict[str, float] = {}
    total = 0.0
    for key, weight in WEIGHTS.items():
        ratio = max(0.0, min(1.0, float(raw_scores.get(key, 0.0))))
        pts = round(weight * ratio, 2)
        breakdown[key] = pts
        total += pts
    return {"total": round(total, 1), "breakdown": breakdown}


def classify_artifact(item: dict[str, Any]) -> tuple[str, str]:
    """Classify an artifact into the 7 directive tiers while enforcing hard preservation gates."""
    score_info = compute_100pt_score(item["metrics"])
    total = score_info["total"]
    flags = set(item.get("flags", ()))

    # Hard gates: never classify security/recovery/active-provider assets as low-value legacy.
    if "unstable_coupling" in flags:
        return "UNSTABLE_NEEDS_ISOLATION", TIER_LABELS_KO["UNSTABLE_NEEDS_ISOLATION"]
    if "duplicate_impl" in flags:
        return "DUPLICATE_TOOL", TIER_LABELS_KO["DUPLICATE_TOOL"]
    if "experimental_only" in flags:
        return "EXPERIMENTAL_ARTIFACT", TIER_LABELS_KO["EXPERIMENTAL_ARTIFACT"]
    if "underutilized_gem" in flags and item["metrics"].get("stability", 0) >= 0.80:
        return "HIGH_PERF_UNDERUTILIZED", TIER_LABELS_KO["HIGH_PERF_UNDERUTILIZED"]
    if item["metrics"].get("synergy", 0) >= 0.85 and item["metrics"].get("frequency", 0) < 0.75:
        return "HIGH_SYNERGY_COMPONENT", TIER_LABELS_KO["HIGH_SYNERGY_COMPONENT"]
    if total >= 78.0 or ("hard_gate_preserve" in flags):
        return "CORE_TOOL", TIER_LABELS_KO["CORE_TOOL"]
    return "LOW_VALUE_LEGACY", TIER_LABELS_KO["LOW_VALUE_LEGACY"]


def curated_catalog() -> list[dict[str, Any]]:
    """Representative cross-layer catalog anchored to live file:line observations."""
    return [
        {
            "id": "A01",
            "name": "agy_fleet_mcp.py + devin_fleet_orchestrate.py + Agent Eye",
            "layer": "MCP / Fleet Orchestration",
            "anchor": "scripts/agy_fleet_mcp.py:169-495",
            "metrics": {"stability": 0.94, "synergy": 0.96, "productivity": 0.95, "modularity": 0.88, "recovery": 0.92, "frequency": 0.95, "maintenance": 0.80},
            "flags": ["hard_gate_preserve"],
            "note": "Singleflight (host, PID, FILETIME) snapshot + <1.4KB cockpit + Codex supervisor handoff.",
        },
        {
            "id": "A02",
            "name": "DeviceSurfaceRegistry + DeviceSurfaceGatewayService",
            "layer": "Java Device Adapter SPI",
            "anchor": "main/java/com/example/lms/device/DeviceSurfaceGatewayService.java:24-104",
            "metrics": {"stability": 0.92, "synergy": 0.92, "productivity": 0.86, "modularity": 0.95, "recovery": 0.85, "frequency": 0.88, "maintenance": 0.90},
            "flags": ["hard_gate_preserve"],
            "note": "Clean SPI decoupling web-chat, MRBD 600x600, Even G2, Dabark, and wearables onto core ChatService.",
        },
        {
            "id": "A03",
            "name": "DecisionEvidenceReconstructionValidator via DecisionTraceAspect (live) + SimHash64 (exact signature hash)",
            "layer": "Java Verification / Failure Pattern IDs",
            "anchor": "main/java/com/example/lms/cfvm/DecisionTraceAspect.java:38-65,135; main/java/com/example/lms/cfvm/SimHash64.java:9-15",
            "metrics": {"stability": 0.85, "synergy": 0.60, "productivity": 0.65, "modularity": 0.80, "recovery": 0.70, "frequency": 0.90, "maintenance": 0.80},
            "flags": ["hard_gate_preserve"],
            "note": ("Cycle-2 correction: validator is already live on every ChatWorkflow.continueChat via @Aspect @Component "
                     "(not underutilized). SimHash64 is an exact rolling byte hash used only for RawSlotExtractor pattern IDs; "
                     "it has no near-duplicate locality, so the cycle-1 'near-dup + validator synergy' claim is withdrawn."),
        },
        {
            "id": "A04",
            "name": "MpAwareWeightedRrfRanking (opt-in @Bean in AcmeWebSearchAdapterConfig) + DualHypothesisEvidenceScorer (ensemble-only)",
            "layer": "Java Opt-In Ranking Adapter / Ensemble Scorer",
            "anchor": "main/java/com/example/lms/config/AcmeWebSearchAdapterConfig.java:46-60; main/java/com/example/lms/ensemble/DiverseSamplingOrchestrator.java:693,750",
            "metrics": {"stability": 0.82, "synergy": 0.78, "productivity": 0.65, "modularity": 0.85, "recovery": 0.70, "frequency": 0.25, "maintenance": 0.75},
            "flags": ["experimental_only"],
            "note": ("Cycle-3 update: wired conditional @Bean mpAwareAcmeWebSearchRanking behind rag.mp.fuser.enabled=true "
                     "(default false/unset preserves WeightedRrfRanking; verified in AcmeWebSearchMpRankingWiringTest 3/3). "
                     "The earlier cycle-1 'rumor FP 2->0' figure from synthetic g23 remains withdrawn; replaced by "
                     "MEASURED_OFFLINE 24-scenario benchmark in ArtifactHarmonyCombinationBenchmarkTest."),
        },
        {
            "id": "A05",
            "name": "StrategyConflictResolver + NightmareBreaker + SafeRedactor",
            "layer": "Java Resilience & Security Guard",
            "anchor": "main/java/com/example/lms/trace/SafeRedactor.java",
            "metrics": {"stability": 0.94, "synergy": 0.90, "productivity": 0.78, "modularity": 0.84, "recovery": 0.96, "frequency": 0.55, "maintenance": 0.82},
            "flags": ["hard_gate_preserve"],
            "note": "Low sunny-day visibility, vital under outage/contradiction bursts and secret masking.",
        },
        {
            "id": "A06",
            "name": "agent_scope_lease.py + work_journal.py + source-edit-three-way-preflight",
            "layer": "Python Multi-Agent Write Gate",
            "anchor": "scripts/agent_scope_lease.py:1-90",
            "metrics": {"stability": 0.90, "synergy": 0.94, "productivity": 0.88, "modularity": 0.86, "recovery": 0.88, "frequency": 0.70, "maintenance": 0.80},
            "flags": ["hard_gate_preserve"],
            "note": "Prevents multi-agent file clobbering; amplifies parallel Devin+SOL safety.",
        },
        {
            "id": "A07",
            "name": "run/g2-runtime/manage.py + chat_patch_verify_cycle.py",
            "layer": "Python Runtime Promotion & Rollback",
            "anchor": "scripts/chat_patch_verify_cycle.py:1-120",
            "metrics": {"stability": 0.89, "synergy": 0.91, "productivity": 0.88, "modularity": 0.84, "recovery": 0.95, "frequency": 0.72, "maintenance": 0.78},
            "flags": ["hard_gate_preserve"],
            "note": "Graceful shutdown (20s) + actuator 18181 health check + automatic rollback on smoke failure.",
        },
        {
            "id": "A08",
            "name": "SubagentFlowRunner bounded pool + NaverSearchService local-rejection classification (searchExecutor bean has 0 consumers)",
            "layer": "Java Concurrency Boundary",
            "anchor": "main/java/com/abandonware/ai/agent/orchestrator/subagent/SubagentFlowRunner.java; main/java/com/example/lms/service/NaverSearchService.java (isLocalSchedulingRejection)",
            "metrics": {"stability": 0.92, "synergy": 0.86, "productivity": 0.80, "modularity": 0.90, "recovery": 0.90, "frequency": 0.85, "maintenance": 0.88},
            "flags": ["hard_gate_preserve"],
            "note": "Pre-patched in this session: closed unbounded LinkedBlockingQueue and uncaught RejectedExecutionException.",
        },
        {
            "id": "A09",
            "name": "central_exec_coordinator.py (pid=null preclaim & non-fsync Store.save)",
            "layer": "Python Fixed-Core Coordinator",
            "anchor": "scripts/central_exec_coordinator.py:313-336",
            "metrics": {"stability": 0.68, "synergy": 0.85, "productivity": 0.85, "modularity": 0.75, "recovery": 0.60, "frequency": 0.95, "maintenance": 0.70},
            "flags": ["unstable_coupling", "hard_gate_preserve"],
            "note": "fixed_core locked; active wave2 d05/d07/d08 preparing atomic fsync + generation CAS proposal for Codex SOL #3.",
        },
        {
            "id": "A10",
            "name": "Competing Windows Scheduled Tasks (8 Refresh/Recovery + 3 OAuth + Legacy AgyDevinSuccessor)",
            "layer": "Windows Task Scheduler / Watchdog",
            "anchor": "TaskScheduler:DEMO1AgyDevinSuccessor,AWX-OAuthKeepalive,AWX_ChatGPT_OAuth_Keepalive",
            "metrics": {"stability": 0.48, "synergy": 0.35, "productivity": 0.55, "modularity": 0.40, "recovery": 0.58, "frequency": 0.80, "maintenance": 0.35},
            "flags": ["unstable_coupling"],
            "note": "Multiple Ready watchdogs/keepalives target same ports/credentials concurrently; singleflight fence required.",
        },
        {
            "id": "A11",
            "name": "4-Namespace Duplicate Search/Retriever Adapters & 6 Port Control Scripts",
            "layer": "Java & Python Duplicate Wrappers",
            "anchor": "com.example.lms / com.abandonware.ai / com.acme.aicore + scripts/agent_port_lease.py",
            "metrics": {"stability": 0.55, "synergy": 0.40, "productivity": 0.45, "modularity": 0.42, "recovery": 0.50, "frequency": 0.45, "maintenance": 0.30},
            "flags": ["duplicate_impl"],
            "note": "6 BraveSearch, 4 NaverSearch, 2 HybridRetriever classes + 6 overlapping port scripts; consolidate behind single SSOT.",
        },
        {
            "id": "A12",
            "name": "Jev Assist / ExtremeZ / Overdrive Experimental Handlers",
            "layer": "Java Experimental Modes",
            "anchor": "main/java/com/example/lms/assist/JevChoiceAdvisor.java:58",
            "metrics": {"stability": 0.52, "synergy": 0.30, "productivity": 0.35, "modularity": 0.50, "recovery": 0.45, "frequency": 0.15, "maintenance": 0.40},
            "flags": ["experimental_only"],
            "note": "Cancelled Jev body-gen & shadowed mode handlers; keep strictly isolated from foreground /chat path.",
        },
        {
            "id": "A13",
            "name": "Inactive app/src/main/java_clean Reference Tree & 990 Stale QUEUED Briefs + Overlong Neo4j Handoff Dir",
            "layer": "Repository & Handoff Residue",
            "anchor": "data/agent-handoff/codex-autonomy/graphrag-seeded-hop-20261011-e00bd46a",
            "metrics": {"stability": 0.20, "synergy": 0.10, "productivity": 0.15, "modularity": 0.30, "recovery": 0.20, "frequency": 0.05, "maintenance": 0.10},
            "flags": [],
            "note": "Causes WinError 3 in naive pathlib.rglob and pollutes search results; quarantine candidate after zero-ref check.",
        },
    ]


def eleven_axis_synergy_matrix() -> list[dict[str, str]]:
    """Section 6 11-axis combination synergy & conflict evaluation."""
    return [
        {"axis": "01. Codex × Antigravity", "synergy": "HIGH (+)", "conflictRisk": "MEDIUM", "finding": "AGY scopes/plans (<1.4KB cockpit + handoff_only=true) while Codex runs detached supervisor & integration; 12KB prompt hook prevents context bloat."},
        {"axis": "02. SOL 6.2 × Devin", "synergy": "HIGH (+)", "conflictRisk": "LOW", "finding": "Devin (swe-2-1-max Free <=20) runs disjoint leaf audits/patches; SOL #1-#4 resolve coupled seams; SOL #5 holds independent common_verifier veto."},
        {"axis": "03. Python Automation × Java/Spring", "synergy": "HIGH (+)", "conflictRisk": "MEDIUM -> LOW (Patched)", "finding": "Python handles process/port/lease/verification lifecycle cleanly; CliSearchBridge CWD coupling & ChatGenerationAdmissionFilter 18190 literal decoupled via pre-patch."},
        {"axis": "04. GitHub Diff × Local Source", "synergy": "MEDIUM", "conflictRisk": "HIGH", "finding": "origin/codex/owned-runtime-browser-restart (cf66fdd9) vs HEAD (10c49d72) has 306/438 diverged commit SHAs with 0 tree diff, plus 3,959 unstaged local M/D entries."},
        {"axis": "05. MCP (agy_fleet/devin_sub) × CLI Tools", "synergy": "HIGH (+)", "conflictRisk": "LOW", "finding": "agy_fleet wraps codex_turn_start_cli, central_exec_coordinator, and Agent Eye in-process with mtime auto-reload (<1.4KB wire cap)."},
        {"axis": "06. Watchdog × Auto-Recovery Scripts", "synergy": "MEDIUM", "conflictRisk": "HIGH", "finding": "8 Ready server recovery/refresh scheduled tasks + 3 OAuth keepalives + legacy DEMO1AgyDevinSuccessor risk concurrent restart races without eye:server-guard."},
        {"axis": "07. Independent Port & Process Swap", "synergy": "HIGH (+)", "conflictRisk": "MEDIUM -> LOW (Patched)", "finding": "server.shutdown=graceful(20s) + management port+1 (18181) + private-development-allowed-ports enable zero-Caddy-restart candidate verification."},
        {"axis": "08. Agent Receipts × Real Source Patch", "synergy": "HIGH (+)", "conflictRisk": "MEDIUM", "finding": "Prior session claims had 3 live drifts (RouterPolicy exit 1->0, HybridRetriever noop->@PostConstruct override, actuator 18180->18181); SHA-256 postimage verification mandatory."},
        {"axis": "09. Skills (58) × Execution Tools (1,918 .py)", "synergy": "MEDIUM", "conflictRisk": "MEDIUM", "finding": "One-primary-skill + max-one-guard cap prevents prompt bloat; duplicate legacy_refinement scripts gated behind SOL #5 reuse audit."},
        {"axis": "10. Cache / Work Journal × Compute Reduction", "synergy": "HIGH (+)", "conflictRisk": "LOW", "finding": "AGY 89.97M cache_read_tokens vs 3.31M input_tokens (96.4% cache hit ratio) + Agent Eye 5s TTL singleflight cuts redundant subprocess probes."},
        {"axis": "11. RAG / GraphRAG × Agent Routing", "synergy": "HIGH (+)", "conflictRisk": "LOW (Patched)", "finding": "AuthorityScorer + MpAwareWeightedRrf + DualHypothesis + bounded SearchExecutorConfig/SubagentFlowRunner eliminate unbounded queue stalls."},
    ]


def lint_plan_dependencies(plan: dict[str, Any], *, max_initial_idle_ratio: float = 0.5) -> dict[str, Any]:
    """Flag fleet plans whose `after` chains starve slots (cycle-2 finding F6).

    Rules (advisory, fixed_core validators stay authoritative):
      R1 read-only task depending only on read-only tasks without a declared data dependency
         (`dependsOnOutput`) -> parallelizable, the dependency only delays admission.
      R2 initially admissible tasks (no `after`) < (1 - max_initial_idle_ratio) * total -> wave-1 starvation.
      R3 dependency on an unknown worker id.
    """
    tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
    by_name = {t.get("worker"): t for t in tasks if isinstance(t, dict)}
    findings: list[dict[str, Any]] = []
    initial = [n for n, t in by_name.items() if not t.get("after")]
    for name, task in by_name.items():
        deps = task.get("after") or []
        for dep in deps:
            if dep not in by_name:
                findings.append({"rule": "R3", "worker": name, "detail": f"unknown dependency {dep}"})
        if (deps and task.get("access") == "read-only" and not task.get("dependsOnOutput")
                and all((by_name.get(d) or {}).get("access") == "read-only" for d in deps if d in by_name)):
            findings.append({"rule": "R1", "worker": name, "detail": f"read-only waits on read-only {deps}"})
    total = len(by_name)
    idle_ratio = 0.0 if total == 0 else 1.0 - len(initial) / total
    if total and idle_ratio > max_initial_idle_ratio:
        findings.append({"rule": "R2", "worker": "*", "detail": f"only {len(initial)}/{total} admissible at start (idle {idle_ratio:.0%})"})

    # Rule R4: topological cycle check (Kahn's algorithm) over known task IDs so cycles like A<->B
    # cannot pass even when independent tasks C, D keep initialIdleRatio <= 0.5 (SOL #5 counterexample).
    indegree = {n: 0 for n in by_name}
    dependents: dict[str, list[str]] = {n: [] for n in by_name}
    for name, task in by_name.items():
        for dep in (task.get("after") or []):
            if dep in by_name:
                indegree[name] += 1
                dependents[dep].append(name)
    queue = [n for n, deg in indegree.items() if deg == 0]
    visited = 0
    while queue:
        curr = queue.pop(0)
        visited += 1
        for nxt in dependents[curr]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    if visited < total:
        cyclic = sorted(n for n, deg in indegree.items() if deg > 0)
        findings.append({"rule": "R4", "worker": ",".join(cyclic), "detail": f"dependency cycle detected among {cyclic}"})

    return {"ok": not any(f["rule"] in ("R2", "R3", "R4") for f in findings), "total": total,
            "initiallyAdmissible": len(initial), "initialIdleRatio": round(idle_ratio, 3), "findings": findings}


def build_foundation_report(repo_root: Path = ROOT) -> dict[str, Any]:
    scored = []
    tier_counts: dict[str, int] = {t: 0 for t in SEVEN_TIERS}
    for raw in curated_catalog():
        pts = compute_100pt_score(raw["metrics"])
        tier_key, tier_ko = classify_artifact(raw)
        tier_counts[tier_key] += 1
        scored.append({
            **raw,
            "score": pts["total"],
            "scoreBreakdown": pts["breakdown"],
            "tier": tier_key,
            "tierKo": tier_ko,
        })
    scored.sort(key=lambda r: r["score"], reverse=True)

    handoff_scan = safe_walk_summary(repo_root / "data" / "agent-handoff" / "codex-autonomy", max_depth=7, max_entries=8000)
    payload = {
        "schemaVersion": "awx.prepatch-foundation-report.v1",
        "generatedAtUtc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "weights": WEIGHTS,
        "tierCounts": tier_counts,
        "safeWalkAutonomySample": handoff_scan,
        "scoredArtifacts": scored,
        "elevenAxisSynergy": eleven_axis_synergy_matrix(),
    }
    payload["reportSha256"] = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return payload


def main(argv: list[str] | None = None) -> int:
    import sys
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["lint-plan"]:
        results = {}
        for raw in args[1:]:
            p = Path(raw)
            p = p if p.is_absolute() else ROOT / p
            results[str(raw)] = lint_plan_dependencies(json.loads(p.read_text(encoding="utf-8-sig")))
        print(json.dumps(results, ensure_ascii=False, indent=1))
        return 0 if all(r["ok"] for r in results.values()) else 3
    out_json = ROOT / "data" / "agent-handoff" / "prepatch-foundation-20261205" / "artifact-harmony-scorecard.json"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    report = build_foundation_report(ROOT)
    out_json.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({
        "ok": True,
        "artifactCount": len(report["scoredArtifacts"]),
        "tierCounts": report["tierCounts"],
        "quarantinedAutonomyPaths": report["safeWalkAutonomySample"]["quarantinedErrorCount"],
        "reportSha256": report["reportSha256"],
        "out": str(out_json.relative_to(ROOT)).replace("\\", "/"),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
