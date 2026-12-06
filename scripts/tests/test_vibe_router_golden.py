"""Golden-set regression for the vibe skill router.

Each line of fixtures/vibe_router_golden.jsonl is {id, ask, primary, optional?}.
primary null expects a no-match fallback. Fails when pass rate < 95%.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "vibe_router_golden.jsonl"
INSTALLED_SKILLS = {
    p.parent.name for p in (ROOT / ".agents" / "skills").glob("*/SKILL.md") if p.is_file()
}

# [WHY 2026-12-05] Mirrors scripts/test_demo1_vibe_skill_router_cases.py:23-60:
# fixtures/vibe_router_golden.jsonl is immutable historical contract data from
# before the 2026-11-23 skill-tree consolidation. Retired skill IDs (whose
# .agents/skills/<id>/SKILL.md folders were deleted) and S5/C1/C4's unified
# agy-directive-writer -> demo1-devin-directive-loop contract are re-pinned to
# their audited installed successors here without mutating the JSONL fixture.
RETIRED_SKILL_SUCCESSORS: dict[str, str | None] = {
    "agent-session-watchdog": "session-evidence-analysis",
    "awx-uaw-web-research": None,
    "build-error-miner": "demo1-evidence-debugging",
    "demo-1-agent-live-triage": "session-evidence-analysis",
    "demo1-adaptive-rule-lab": None,
    "demo1-adaptive-verifier-escalation": "scoped-blocker-recovery",
    "demo1-agent-admin-auto-session": None,
    "demo1-agent-api-spend-guard": None,
    "demo1-agent-change-plane": "demo1-shared-vision-orchestrator",
    "demo1-agent-code-evidence-gate": "demo1-agy-report-review",
    "demo1-agent-machine-context": None,
    "demo1-agents-md-budget": None,
    "demo1-agy-cli-entry": "agy-light-work",
    "demo1-agy-depth-router": "agy-light-work",
    "demo1-api-routing-inventory": "demo1-core-request-router",
    "demo1-api-spec-drift-guard": "demo1-core-request-router",
    "demo1-artifact-trace-curator": None,
    "demo1-bat-run-ledger": None,
    "demo1-caddy-auto-tls": None,
    "demo1-chat-session-debug": "demo1-evidence-debugging",
    "demo1-codex-auto-decide": "demo1-vibe-selfask-judge-auto",
    "demo1-codex-browser-agent": "virtual-chat-user",
    "demo1-codex-goal-intake-continue": "demo1-desktop-canonical-goal-intake",
    "demo1-codex-sandbox-doctor": "demo1-evidence-debugging",
    "demo1-completed-directive-cleanup": "demo1-devin-directive-loop",
    "demo1-conditional-local-git": "demo1-conditional-auto-commit",
    "demo1-conversate-hint-context": "demo1-core-request-router",
    "demo1-conversate-hint-evidence": "demo1-core-request-router",
    "demo1-demand-driven-external-proof": None,
    "demo1-devin-local-pin": "demo1-vibe-max-agency",
    "demo1-dot-control-tower": "demo1-devin-directive-loop",
    "demo1-gemini-search-worker": "demo1-cross-subsystem-guard",
    "demo1-git-commit-window": "demo1-conditional-auto-commit",
    "demo1-goal-blocked-loop-breaker": "scoped-blocker-recovery",
    "demo1-gpu-power-fallback": "demo1-core-request-router",
    "demo1-grok-subscription-review": None,
    "demo1-grokbot-role": "demo1-orchestra-synergy",
    "demo1-invisible-eye": "demo1-evidence-debugging",
    "demo1-live-test-window": "demo1-meta-display-webapp",
    "demo1-meta-display-db-export": "demo1-db-agent-cli",
    "demo1-meta-display-resume": "demo1-meta-display-webapp",
    "demo1-meta-display-simple-caption": "demo1-meta-display-webapp",
    "demo1-meta-display-sync-client": "demo1-meta-display-webapp",
    "demo1-mutable-spec-policy": "demo1-core-request-router",
    "demo1-nova-focus": "demo1-work-ledger",
    "demo1-path-registry": "agent-scope-lease",
    "demo1-rag-hybrid-eval": "rag-evidence-tracer",
    "demo1-rag-platform": "demo1-core-request-router",
    "demo1-rag-resilience-observability": "demo1-core-request-router",
    "demo1-reachability-first-debug": "demo1-evidence-debugging",
    "demo1-repairing-from-live-evidence": "demo1-evidence-debugging",
    "demo1-rtx3090-health-watch": "demo1-evidence-debugging",
    "demo1-search-recovery": "demo1-core-request-router",
    "demo1-session-context-prep": None,
    "demo1-superpowers-repo-evidence-guard": "demo1-work-ledger",
    "demo1-task-context": "demo1-codex-context-compaction",
    "demo1-toolchain-auto-select": None,
    "demo1-trace-dock-assist": "demo1-evidence-debugging",
    "demo1-triad-deliberation": "demo1-cross-subsystem-guard",
    "demo1-triangulating-counter-evidence": "demo1-evidence-debugging",
    "demo1-uaw-vibe-longrun": "demo1-staged-method",
    "demo1-vibe-git-auto-continue": "demo1-vibe-max-agency",
    "demo1-vibe-skill-router": "demo1-vibe-max-agency",
    "dot-brief-save": "demo1-devin-directive-loop",
    "nextjs-rag-bff": None,
    "objective-executor": "demo1-vibe-max-agency",
    "regression-check": "demo1-vibe-max-agency",
    "verify-boot": None,
}

# Explicit case-level splits where one retired umbrella skill split into two specialized survivors
CASE_LEVEL_REPINS: dict[str, str | None] = {
    "g08-git-commit-flow": "demo1-conditional-auto-commit",
    "g24-gitlock": "demo1-git-readonly-safe",
    "g83-q08": "demo1-conditional-auto-commit",
    "g37-reload": "demo1-meta-display-verification",
    "g56-p04": "demo1-chat-deploy-verify",
    "g60-p08": "demo1-meta-display-verification",
    "g82-q07": "demo1-chat-deploy-verify",
    "g87-q12": "demo1-meta-display-verification",
    "g43-agy-directive": "demo1-devin-directive-loop",
}

spec = importlib.util.spec_from_file_location(
    "demo1_vibe_skill_router", ROOT / "scripts" / "demo1_vibe_skill_router.py"
)
router = importlib.util.module_from_spec(spec)
spec.loader.exec_module(router)

INDEX = router.load_index(str(ROOT), ".agents/skills-intent-index.yaml")


def _load_cases():
    cases = []
    for raw in FIXTURE.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            case = json.loads(line)
            cid = case["id"]
            if cid in CASE_LEVEL_REPINS:
                case["primary"] = CASE_LEVEL_REPINS[cid]
            elif case.get("primary") in RETIRED_SKILL_SUCCESSORS:
                case["primary"] = RETIRED_SKILL_SUCCESSORS[case["primary"]]
            if case.get("optional") in RETIRED_SKILL_SUCCESSORS:
                case["optional"] = RETIRED_SKILL_SUCCESSORS[case["optional"]]
            cases.append(case)
    return cases


class GoldenRouterTest(unittest.TestCase):
    def test_golden_pass_rate(self):
        cases = _load_cases()
        self.assertGreaterEqual(len(cases), 100, "golden set needs 100+ cases")
        failures = []
        for case in cases:
            result = router.resolve(INDEX, case["ask"], str(ROOT))
            ok = result.get("primary") == case["primary"] and result.get("status") != "error"
            if ok and case.get("optional"):
                ok = result.get("optional") == case["optional"]
            if not ok:
                failures.append(
                    f"{case['id']}: want {case['primary']!r}"
                    + (f"/{case['optional']!r}" if case.get("optional") else "")
                    + f" got {result.get('primary')!r}/{result.get('optional')!r}"
                    + f" intent={result.get('intent')!r} status={result.get('status')!r}"
                )
        rate = (len(cases) - len(failures)) / len(cases)
        for line in failures:
            print("FAIL " + line, file=sys.stderr)
        print(
            f"golden pass rate: {rate:.1%} ({len(cases)-len(failures)}/{len(cases)})",
            file=sys.stderr,
        )
        self.assertGreaterEqual(rate, 0.95, "\n" + "\n".join(failures))

    def test_resolved_skills_exist(self):
        for case in _load_cases():
            result = router.resolve(INDEX, case["ask"], str(ROOT))
            self.assertNotEqual(
                result.get("status"), "error", f"{case['id']}: {result}"
            )
            for key in ("primary", "optional"):
                sk = result.get(key)
                if sk is not None:
                    self.assertIn(sk, INSTALLED_SKILLS, f"{case['id']} {key}={sk!r} missing")
            for guard in (result.get("guards") or []):
                self.assertIn(guard, INSTALLED_SKILLS, f"{case['id']} guard={guard!r} missing")


if __name__ == "__main__":
    unittest.main(verbosity=2)
