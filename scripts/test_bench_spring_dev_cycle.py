"""Exercise both Spring benchmark policies against identical acceptance checks."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import bench_spring_dev_cycle as bench


SCENARIOS = ("initial_build", "no_change_rerun", "partial_source_edit",
             "build_failure", "stale_jar_running", "port_conflict")
METRIC_GROUPS = (
    {"totalCycleMs", "timeToAcceptanceMs", "measuredWallMs", "modeledWorkMs", "modeledBuildRestartReworkMs"},
    {"buildCount", "restartCount"},
    {"toolCallCount"},
    {"redundantExecutionCount"},
    {"unnecessaryRetryCount"},
    {"agentWaitAndHandoffMs"},
    {"failureRecoveryMs"},
    {"functionalVerificationPassRate", "finalAcceptancePassRate"},
    {"reworkRate"},
    {"tokenTelemetry"},
)


class BenchSpringDevCycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trials = bench.benchmark()
        cls.scenarios, cls.aggregate = bench.summarize(cls.trials)

    def test_each_arm_passes_the_same_acceptance_for_all_six_scenarios(self):
        self.assertEqual(tuple(self.scenarios), SCENARIOS)
        self.assertTrue(bench.acceptance_complete(self.trials))
        for name, arms in self.trials.items():
            self.assertEqual(set(arms), {"baseline", "improved"})
            baseline = arms["baseline"]
            expected = set(baseline["acceptanceAttempts"][-1])
            self.assertTrue(expected)
            for arm, row in arms.items():
                with self.subTest(name=name, arm=arm):
                    attempts = row["acceptanceAttempts"]
                    self.assertEqual(row["finalAcceptancePassRate"], 100.0)
                    self.assertEqual(row["functionalVerificationPassRate"]["finalAcceptance"], 100.0)
                    self.assertTrue(all(attempts[-1].values()))
                    for attempt in attempts:
                        self.assertEqual(set(attempt), expected)
                    self.assertEqual(row["functionalVerificationPassRate"]["firstPass"],
                                     100.0 if all(attempts[0].values()) else 0.0)
                    self.assertEqual(row["reworkRate"], 100.0 if len(attempts) > 1 else 0.0)

    def test_initial_build_serves_the_jar_and_records_fingerprint(self):
        for row in self.trials["initial_build"].values():
            self.assertEqual((row["buildCount"], row["restartCount"]), (1, 1))
            self.assertEqual(row["observations"]["servedBuildIds"], [bench.CURRENT])
            self.assertTrue(row["acceptanceAttempts"][-1]["fingerprintRecorded"])

    def test_verified_reuse_and_static_plan_skip_work(self):
        reuse = self.trials["no_change_rerun"]
        self.assertTrue(reuse["improved"]["observations"]["artifactReuse"]["reuseAllowed"])
        self.assertEqual((reuse["improved"]["buildCount"], reuse["improved"]["restartCount"]), (0, 0))
        self.assertEqual((reuse["baseline"]["buildCount"], reuse["baseline"]["restartCount"]), (1, 1))
        static = self.trials["partial_source_edit"]
        plan = static["improved"]["observations"]["plan"]
        self.assertEqual(plan["tier"], "STATIC")
        self.assertFalse(plan["buildNeeded"])
        self.assertEqual((static["baseline"]["buildCount"], static["improved"]["buildCount"]), (1, 0))

    def test_selective_recovery_replays_neither_compile_nor_429(self):
        baseline, improved = (self.trials["build_failure"][arm] for arm in bench.ARMS)
        self.assertEqual((baseline["unnecessaryRetryCount"], improved["unnecessaryRetryCount"]), (2, 0))
        outcomes = improved["observations"]["diagnoses"]
        for kind in ("compile", "rateLimit"):
            self.assertFalse(outcomes[kind]["retryable"])
            self.assertEqual(outcomes[kind]["maxRetries"], 0)
        self.assertEqual(outcomes["lock"]["maxRetries"], 1)
        self.assertEqual(improved["observations"]["executor"], "sol-6.2")
        self.assertGreater(baseline["failureRecoveryMs"], improved["failureRecoveryMs"])

    def test_stale_jar_causes_only_legacy_to_reverify(self):
        baseline, improved = (self.trials["stale_jar_running"][arm] for arm in bench.ARMS)
        self.assertEqual(baseline["observations"]["preDeploy"]["artifactVerdict"], "FRESH")
        self.assertTrue(baseline["observations"]["preDeploy"]["freshnessPassed"])
        self.assertEqual(improved["observations"]["preDeploy"]["jarVerdict"], "STALE_JAR")
        self.assertEqual(improved["observations"]["preDeploy"]["classesVerdict"], "FRESH")
        self.assertFalse(improved["observations"]["preDeploy"]["freshnessPassed"])
        self.assertEqual(baseline["observations"]["servedBuildIds"], [bench.STALE, bench.CURRENT])
        self.assertEqual(improved["observations"]["servedBuildIds"], [bench.CURRENT])
        self.assertEqual((baseline["reworkRate"], improved["reworkRate"]), (100.0, 0.0))

    def test_port_collision_is_recovered_without_signalling_incumbent(self):
        baseline, improved = (self.trials["port_conflict"][arm] for arm in bench.ARMS)
        self.assertTrue(baseline["observations"]["legacyBindCollided"])
        self.assertEqual(improved["observations"]["foreignStop"],
                         {"verdict": "refused-port-lease", "actions": []})
        self.assertEqual((baseline["reworkRate"], improved["reworkRate"]), (100.0, 0.0))

    def test_ten_metric_groups_reconcile_for_each_arm_and_aggregate(self):
        tokens = bench.observed_tokens()
        self.assertEqual(len(METRIC_GROUPS), 10)
        for name, arms in {**self.scenarios, "aggregate": self.aggregate}.items():
            for arm, row in arms.items():
                with self.subTest(name=name, arm=arm):
                    for metric_group in METRIC_GROUPS:
                        self.assertFalse(metric_group - row.keys())
                    self.assertGreater(row["measuredWallMs"], 0)
                    self.assertEqual(row["modeledWorkMs"], sum(row["modeledBuildRestartReworkMs"].values()))
                    self.assertEqual(row["totalCycleMs"], bench.add(row["measuredWallMs"], row["modeledWorkMs"]))
                    self.assertEqual(row["timeToAcceptanceMs"], row["totalCycleMs"])
                    self.assertEqual(row["finalAcceptancePassRate"], 100.0)
                    self.assertEqual(set(row["tokenTelemetry"]), {
                        "observedSessionTokens24", "observedTruncatedWasteTokens", "avoidablePerCycleTokensEstimate"})
                    for key in bench.OBSERVED_KEYS:
                        self.assertEqual(row["tokenTelemetry"][key], tokens[key])
                    if name in self.trials:
                        self.assertEqual(row["toolCallCount"], len(self.trials[name][arm]["calls"]))
        for arm in bench.ARMS:
            rows = [arms[arm] for arms in self.scenarios.values()]
            total = self.aggregate[arm]
            for key in (*bench.TIME_KEYS, *bench.COUNT_KEYS, "timeToAcceptanceMs"):
                self.assertEqual(total[key], bench.add(*(row[key] for row in rows)))
            for phase, rate in total["functionalVerificationPassRate"].items():
                self.assertEqual(rate, round(sum(row["functionalVerificationPassRate"][phase] for row in rows)
                                             / len(rows), 6))
            self.assertEqual(total["reworkRate"], round(sum(row["reworkRate"] for row in rows) / len(rows), 6))
            self.assertEqual(total["tokenTelemetry"][bench.TOKEN_KEY],
                             sum(row["tokenTelemetry"][bench.TOKEN_KEY] for row in rows))
        self.assertGreater(self.aggregate["baseline"]["tokenTelemetry"][bench.TOKEN_KEY], 0)
        self.assertEqual(self.aggregate["improved"]["tokenTelemetry"][bench.TOKEN_KEY], 0)

    def test_improved_reaches_acceptance_sooner_across_the_cycle(self):
        baseline, improved = (self.aggregate[arm] for arm in bench.ARMS)
        self.assertLess(improved["timeToAcceptanceMs"], baseline["timeToAcceptanceMs"])
        # One JVM startup can dominate a cold pair's wall time. Validate the
        # per-scenario policy savings separately from the aggregate timing.
        for name, arms in self.scenarios.items():
            with self.subTest(name=name):
                self.assertLess(arms["improved"]["modeledWorkMs"], arms["baseline"]["modeledWorkMs"])

    def test_missing_audit_does_not_block_benchmark_telemetry(self):
        with TemporaryDirectory() as folder:
            result = bench.observed_tokens(Path(folder) / "missing-audit.json")
        self.assertEqual(result, {key: None for key in bench.OBSERVED_KEYS})

    def test_lease_is_released_on_fixture_failure(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaisesRegex(ValueError, "fixture"):
                with bench.leased_port(root) as port:
                    raise ValueError("fixture")
            self.assertNotIn(port, bench.PROTECTED_PORTS)
            self.assertFalse(bench.lease(root, "owner-of", "--port", str(port), "--json").json()["leased"])


if __name__ == "__main__":
    unittest.main()
