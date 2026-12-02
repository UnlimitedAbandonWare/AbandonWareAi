"""Offline tests for the Junie Lite provider recommendation."""

import unittest
from pathlib import Path

from scripts import devin_orch_router as router


class JunieProviderRouteTest(unittest.TestCase):
    enabled = {"junie_lite_enabled": True}
    available = {"available": True}
    unit_test = {"task_class": "unit_test", "difficulty": "low"}

    def route(self, task=None, **kwargs):
        return router.recommend_provider_route(self.unit_test if task is None else task, **kwargs)

    def test_default_off_keeps_managed_devin_even_under_pressure(self):
        config = Path(router.__file__).resolve().parents[1] / "configs" / "agent-roles.yaml"
        self.assertRegex(config.read_text(encoding="utf-8"), r"(?m)^junie_lite_enabled:\s*(?:true|false)\s*$")
        for off_cfg in (None, {"junie_lite_enabled": False}):
            with self.subTest(off_cfg=off_cfg):
                result = self.route(roles_config=off_cfg, junie_state=self.available, devin_state={"saturated": True})
                self.assertEqual(result["provider"], "devin")
                self.assertEqual(result["model"], "swe-2-1-max")
                self.assertFalse(result["junieEligible"])
                self.assertTrue(result["rollbackSafe"])

    def test_enabled_routes_bounded_work_to_healthy_junie(self):
        for task_class in ("simple_edit", "unit_test", "bug_fix", "ui_tweak", "read_audit", "bounded_refactor"):
            with self.subTest(task_class=task_class):
                task = {"task_class": task_class, "difficulty": "medium"}
                result = self.route(task, roles_config=self.enabled, junie_state=self.available)
                self.assertEqual(result["provider"], "junie-lite")
                self.assertEqual(result["model"], "junie-lite")
                self.assertTrue(result["junieEligible"])
        self.assertNotIn("junie-lite", router.VALID_MODELS)
        self.assertNotIn("junie-lite", router.FREE_POOL_MODELS)

    def test_high_difficulty_and_configured_scope_keep_ordinary_work_on_devin(self):
        for task, config, d_state in (
            ({"task_class": "bug_fix", "difficulty": "high"}, self.enabled, None),
            ({"task_class": "bug_fix", "difficulty": "high"}, self.enabled, {"status": "saturated"}),
            ({"task_class": "documentation", "difficulty": "high"}, self.enabled, {"promo_expired": True}),
            (self.unit_test, {**self.enabled, "junie_lite_scope": ["ui_tweak"]}, None),
        ):
            with self.subTest(task=task, config=config, devin_state=d_state):
                result = self.route(task, roles_config=config, junie_state=self.available, devin_state=d_state)
                self.assertEqual(result["provider"], "devin")
                self.assertFalse(result["junieEligible"])

    def test_devin_pressure_and_expiry_enable_fallback(self):
        task = {"task_class": "documentation", "difficulty": "medium"}
        for pressure in ("promo_expired", "rate_limited", "saturated", "unavailable"):
            with self.subTest(pressure=pressure):
                result = self.route(task, roles_config=self.enabled, junie_state=self.available,
                                    devin_state={"status": pressure})
                self.assertEqual(result["provider"], "junie-lite")
        config = {**self.enabled, "junie_lite_fallback_on_devin_pressure": False}
        result = self.route(task, roles_config=config, junie_state=self.available,
                            devin_state={"saturated": True})
        self.assertEqual(result["provider"], "devin")

    def test_missing_or_blocked_junie_stays_ineligible(self):
        for health in (
            None, {}, {"available": False}, {"available": True, "healthy": False},
            {"installed": True, "ok": True}, {"available": True, "billingRisk": True},
            {"available": True, "capacity_exhausted": True},
            *({"available": True, "httpStatus": code} for code in (401, 403, 429)),
            *({"available": True, "outcome": outcome} for outcome in (
                "AUTH_REQUIRED", "AUTH_FAILED_401", "ACCESS_DENIED_403",
                "RATE_LIMITED_429", "CAPACITY_EXHAUSTED", "HEADLESS_FREE_AUTH_UNSUPPORTED",
            )),
        ):
            with self.subTest(health=health):
                result = self.route(roles_config=self.enabled, junie_state=health,
                                    devin_state={"status": "saturated"})
                self.assertEqual(result["provider"], "devin")
                self.assertFalse(result["junieEligible"])

    def test_architecture_root_cause_multi_seam_and_verification_stay_on_sol(self):
        for details in (
            {"task_class": "architecture"}, {"goal": "Find the root cause"},
            {"task_class": "root_cause_analysis"}, {"task_class": "multi_seam_edit"},
            {"goal": "Perform a multi-seam edit"}, {"role": "sol-verifier"},
            {"role": "sol_verification"}, {"goal": "Independent verification"},
        ):
            with self.subTest(details=details):
                task = {**self.unit_test, **details}
                result = self.route(task, roles_config=self.enabled, junie_state=self.available,
                                    devin_state={"promo_expired": True})
                self.assertEqual(result["provider"], "sol")
                self.assertEqual(result["model"], "gpt-6.2-sol")
                self.assertFalse(result["junieEligible"])


if __name__ == "__main__":
    unittest.main()
