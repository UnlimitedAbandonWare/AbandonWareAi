"""Offline contract tests for the Devin Free model policy."""

import unittest
from datetime import datetime, timedelta, timezone

from devin_free_model_policy import select_model


KST = timezone(timedelta(hours=9))
MAX_END = datetime(2026, 11, 17, 15, tzinfo=timezone.utc)
FLASH_END = datetime(2026, 11, 18, 15, tzinfo=timezone.utc)
TICK = timedelta(microseconds=1)


def variant(uid, tier="Free"):
    return {"model_uid": uid, "cost_tier": tier}


class FreeModelPolicyTest(unittest.TestCase):
    def setUp(self):
        self.policy = {
            "maxUntilExclusive": "2026-11-18T00:00:00+09:00",
            "flashUntilExclusive": "2026-11-18T15:00:00Z",
            "maxModels": ["max-preferred", "max-secondary"],
            "flashModels": ["flash-promotion"],
            "fallbackModels": ["fallback-free"],
            "paidFallback": False,
        }
        self.catalog = {"families": [
            {"variants": [variant("max-secondary"), variant("fallback-free")]},
            {"variants": [variant("flash-promotion"), variant("max-preferred")]},
        ]}

    def select(self, now, *, catalog=None):
        return select_model(self.policy, self.catalog if catalog is None else catalog, now)

    def test_exclusive_boundaries_in_utc_and_kst(self):
        cases = (
            (MAX_END - TICK, "max-preferred", "max", MAX_END),
            (MAX_END, "flash-promotion", "flash", FLASH_END),
            (FLASH_END - TICK, "flash-promotion", "flash", FLASH_END),
            (FLASH_END, "fallback-free", "fallback", None),
        )
        for zone in (timezone.utc, KST):
            for now, model, phase, expiry in cases:
                with self.subTest(zone=zone, now=now):
                    self.assertEqual(self.select(now.astimezone(zone)), {
                        "model": model,
                        "phase": phase,
                        "reason": "selected",
                        "valid_until": expiry,
                    })

    def test_order_comes_from_policy_and_skips_ineligible_variants(self):
        self.policy["maxModels"] = [
            "missing", "paid", "lowercase", "max-preferred", "max-secondary",
        ]
        self.catalog["families"][0]["variants"].extend([
            variant("paid", "Paid"), variant("lowercase", "free"),
        ])
        self.assertEqual(self.select(MAX_END - TICK)["model"], "max-preferred")

    def test_does_not_infer_a_model_from_a_family_name(self):
        self.policy["maxModels"] = ["Devin Max"]
        self.catalog["families"][0]["name"] = "Devin Max"
        self.assertEqual(self.select(MAX_END - TICK), {
            "model": None, "phase": "max", "reason": "no_free_model", "valid_until": MAX_END,
        })

    def test_promotion_is_excluded_from_fallback_at_expiry(self):
        self.policy["fallbackModels"] = ["flash-promotion", "fallback-free"]
        self.assertEqual(self.select(FLASH_END - TICK)["model"], "flash-promotion")
        self.assertEqual(self.select(FLASH_END)["model"], "fallback-free")
        self.policy["fallbackModels"] = ["flash-promotion"]
        self.assertIsNone(self.select(FLASH_END)["model"])

    def test_paid_only_and_empty_catalog_never_supply_a_model(self):
        cases = ({"families": [{"variants": [variant("fallback-free", "Paid")]}]},
                 {"families": []})
        for catalog in cases:
            with self.subTest(catalog=catalog):
                self.assertEqual(self.select(FLASH_END, catalog=catalog), {
                    "model": None, "phase": "fallback",
                    "reason": "no_free_model", "valid_until": None,
                })

    def test_no_eligible_variant_keeps_the_active_window_and_expiry(self):
        self.catalog["families"][1]["variants"][0] = variant("flash-promotion", "Paid")
        self.assertEqual(self.select(MAX_END), {
            "model": None, "phase": "flash",
            "reason": "no_free_model", "valid_until": FLASH_END,
        })

    def test_duplicate_uid_invalidates_the_snapshot_even_across_families(self):
        for tier in ("Free", "Paid"):
            catalog = {"families": [
                {"variants": [variant("max-preferred"), variant("max-secondary")]},
                {"variants": [variant("max-preferred", tier)]},
            ]}
            with self.subTest(tier=tier):
                self.assertEqual(self.select(MAX_END - TICK, catalog=catalog), {
                    "model": None, "phase": "max",
                    "reason": "duplicate_model_uid", "valid_until": MAX_END,
                })

    def test_malformed_catalog_fails_closed(self):
        cases = (None, {}, {"families": {}}, {"families": [None]},
                 {"families": [{"variants": {}}]},
                 {"families": [{"variants": [None]}]},
                 {"families": [{"variants": [{"cost_tier": "Free"}]}]},
                 {"families": [{"variants": [{"model_uid": "fallback-free"}]}]})
        for catalog in cases:
            with self.subTest(catalog=catalog):
                self.assertEqual(select_model(self.policy, catalog, FLASH_END), {
                    "model": None, "phase": "fallback",
                    "reason": "invalid_catalog", "valid_until": None,
                })

    def test_invalid_policy_fails_closed(self):
        cases = (
            ("maxUntilExclusive", "2026-11-18T00:00:00"),
            ("maxUntilExclusive", "2026-11-18X00:00:00+09:00"),
            ("maxUntilExclusive", MAX_END),
            ("flashUntilExclusive", "2026-11-31T15:00:00Z"),
            ("flashUntilExclusive", "2026-11-17T14:59:59Z"),
            ("paidFallback", True),
            ("paidFallback", 0),
            ("paidFallback", None),
            ("maxModels", "max-preferred"),
            ("flashModels", [None]),
            ("fallbackModels", [""]),
        )
        for key, value in cases:
            with self.subTest(key=key, value=value):
                policy = {**self.policy, key: value}
                self.assertEqual(select_model(policy, self.catalog, MAX_END - TICK), {
                    "model": None, "phase": "fallback",
                    "reason": "invalid_policy", "valid_until": None,
                })
        for key in self.policy:
            with self.subTest(missing=key):
                policy = self.policy.copy()
                del policy[key]
                self.assertEqual(select_model(policy, self.catalog, MAX_END)["reason"],
                                 "invalid_policy")

    def test_invalid_now_fails_closed_instead_of_using_local_time(self):
        for now in (MAX_END.replace(tzinfo=None), MAX_END.isoformat(), None):
            with self.subTest(now=now):
                self.assertEqual(self.select(now), {
                    "model": None, "phase": "fallback",
                    "reason": "invalid_now", "valid_until": None,
                })

    def test_equal_cutoffs_allow_an_empty_flash_window(self):
        self.policy["flashUntilExclusive"] = MAX_END.isoformat()
        self.assertEqual(self.select(MAX_END - TICK)["phase"], "max")
        self.assertEqual(self.select(MAX_END)["phase"], "fallback")


if __name__ == "__main__":
    unittest.main()
