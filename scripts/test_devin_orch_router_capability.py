#!/usr/bin/env python3
"""Unit tests for capability-aware routing, fallback switching, and Sol escalation in devin_orch_router."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devin_orch_router as router  # noqa: E402


class TestCapabilityRouting(unittest.TestCase):
    def test_prefers_available_low_latency_playwright_and_excludes_unavailable(self) -> None:
        class FakeReg:
            def resolve(self, capability: str, scope: str | None = None):
                self.last = (capability, scope)
                return [
                    {
                        "id": "computer_use",
                        "transport": "mcp",
                        "allowed_scope": "read-only",
                        "configured": True,
                        "probe_status": "available",
                        "est_latency_ms": 7000,
                        "est_token_overhead": 1400,
                    },
                    {
                        "id": "playwright",
                        "transport": "cli",
                        "allowed_scope": "read-only",
                        "configured": True,
                        "probe_status": "available",
                        "est_latency_ms": 2200,
                        "est_token_overhead": 350,
                    },
                    {
                        "id": "antigravity_browser",
                        "transport": "builtin",
                        "allowed_scope": "read-only",
                        "configured": False,
                        "probe_status": "not_configured",
                        "reason_code": "origin_not_in_allowlist",
                    },
                ]

        reg = FakeReg()
        routed = router.route_task(
            {"worker": "w-ui", "goal": "Verify /chat DOM in browser", "access": "read-only", "capability": "browser_verify"},
            registry=reg,
        )
        tr = routed["toolRoute"]
        self.assertTrue(tr["registryBacked"])
        self.assertEqual(tr["primary"]["id"], "playwright")
        self.assertEqual([c["id"] for c in tr["fallbackChain"]], ["computer_use"])
        self.assertEqual(tr["blockedCandidates"][0]["id"], "antigravity_browser")
        self.assertEqual(tr["blockedCandidates"][0]["skipReason"], "tool_not_configured")

    def test_non_retryable_429_skips_same_provider_and_holds_when_exhausted(self) -> None:
        class RateLimitedReg:
            def resolve(self, capability: str, scope: str | None = None):
                return [
                    {
                        "id": "exa_mcp",
                        "provider": "exa",
                        "transport": "mcp",
                        "allowed_scope": "read-only",
                        "configured": True,
                        "probe_status": "available",
                        "est_latency_ms": 1000,
                        "est_token_overhead": 400,
                    },
                    {
                        "id": "exa_api",
                        "provider": "exa",
                        "transport": "http",
                        "allowed_scope": "read-only",
                        "configured": True,
                        "probe_status": "available",
                        "est_latency_ms": 1300,
                        "est_token_overhead": 450,
                    },
                    {
                        "id": "gemini_google_search",
                        "provider": "google",
                        "transport": "builtin",
                        "allowed_scope": "read-only",
                        "configured": True,
                        "probe_status": "available",
                        "est_latency_ms": 1200,
                        "est_token_overhead": 380,
                    },
                ]

        plan = router.resolve_tool_route(
            {"goal": "Run web search", "access": "read-only", "capability": "search_web"},
            registry=RateLimitedReg(),
        )
        self.assertEqual(plan["primary"]["id"], "exa_mcp")
        sw = router.next_fallback_tool(plan, "exa_mcp", failure_kind="429")
        self.assertEqual(sw["action"], "SWITCH_TOOL")
        self.assertFalse(sw["retryAllowed"])
        # Must NOT fall back to exa_api on the same 429 quota group
        self.assertEqual(sw["selected"]["id"], "gemini_google_search")

        # Exhausted 401/403 hold
        solo = {
            "primary": {"id": "exa_api", "provider": "exa"},
            "fallbackChain": [{"id": "exa_mcp", "provider": "exa"}],
            "solEscalation": {"escalate": True, "model": "gpt-6.2-sol", "role": "sol-architect"},
        }
        held = router.next_fallback_tool(solo, "exa_api", failure_kind="401")
        self.assertEqual(held["action"], "HOLD_NO_RETRY")
        self.assertIsNone(held["selected"])

    def test_scope_mismatch_and_queue_saturation_sol_escalation(self) -> None:
        class ReadOnlyToolReg:
            def resolve(self, capability: str, scope: str | None = None):
                return [
                    {
                        "id": "ro_tool",
                        "transport": "cli",
                        "allowed_scope": "read-only",
                        "configured": True,
                        "probe_status": "available",
                    },
                    {
                        "id": "edit_tool",
                        "transport": "cli",
                        "allowed_scope": "edit",
                        "configured": True,
                        "probe_status": "available",
                    },
                ]

        routed = router.route_task(
            {
                "worker": "w-arch",
                "goal": "Fix P0 chat coordinator architecture race",
                "priority": "P0",
                "access": "edit",
                "allowed_paths": ["scripts/central_exec_coordinator.py"],
                "repeatedFailures": 2,
            },
            registry=ReadOnlyToolReg(),
            queue_state={"pending": 9, "maxConcurrent": 3},
        )
        tr = routed["toolRoute"]
        self.assertEqual(tr["primary"]["id"], "edit_tool")
        self.assertEqual(tr["blockedCandidates"][0]["skipReason"], "scope_mismatch")
        self.assertTrue(tr["solEscalation"]["escalate"])
        self.assertEqual(tr["solEscalation"]["model"], "gpt-6.2-sol")
        self.assertIn("high_complexity_architecture", tr["solEscalation"]["reasons"])
        self.assertIn("devin_queue_saturated_p0", tr["solEscalation"]["reasons"])

    def test_code_edit_capability_uses_managed_free_primary_model(self) -> None:
        with mock.patch.object(router, "managed_model_id", return_value="swe-2-1-max"):
            routed = router.route_task({
                "worker": "w-edit",
                "goal": "Apply a scoped script fix",
                "access": "edit",
                "allowed_paths": ["scripts/example.py"],
                "capability": "code_edit",
            })
        self.assertEqual(routed["model"], "swe-2-1-max")
        self.assertEqual(routed["toolRoute"]["capability"], "code_edit")
        self.assertTrue(routed["routeReason"].startswith("managed-primary-"))

    def test_missing_registry_never_claims_available(self) -> None:
        class EmptyReg:
            def resolve(self, capability: str, scope: str | None = None):
                return []

        plan = router.resolve_tool_route(
            {"goal": "Unknown check", "access": "read-only", "capability": "search_docs"},
            registry=EmptyReg(),
        )
        self.assertFalse(plan["registryBacked"])
        self.assertEqual(plan["primary"]["probe_status"], "not_probed")


if __name__ == "__main__":
    unittest.main()
