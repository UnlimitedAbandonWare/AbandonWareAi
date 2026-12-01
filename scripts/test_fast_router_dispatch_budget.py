"""Compile the complete active router and fault-inject its provider interfaces.

The exhaustion case deliberately spends the whole allowance in available().
It asserts call admission, not an absolute latency or a live-provider outcome.
Other collaborators are explicit test doubles; no network or model is used.
"""
from pathlib import Path
import hashlib
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
JAVA_ROOT = ROOT / "main/java/com/example/lms/g2/fast"
SOURCES = [JAVA_ROOT / "FastPathRouter.java", JAVA_ROOT / "G2FastResult.java"]

DOUBLES = r'''
package com.example.lms.g2.fast;
import java.time.Duration;
import java.util.Optional;
class FastPathCache {
    record Entry(String content, String model) {}
    Optional<Entry> get(String question) { return Optional.empty(); }
    Optional<Entry> precomputed(String question) { return Optional.empty(); }
    void put(String question, Entry entry) {}
}
interface LocalModelClient {
    boolean available();
    Reply generate(String question, Duration budget, G2FastResult.TokenSink sink);
    record Reply(String content, String model, long firstTokenMs) {}
    class Failure extends RuntimeException {
        String reason() { return "unavailable"; }
    }
}
interface FallbackLlmClient {
    String answer(String question, Duration budget);
    String modelName();
}
'''

PROBE = r'''
package com.example.lms.g2.fast;
import java.time.Duration;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.locks.LockSupport;

public class FastRouterBudgetProbe {
    static int probes, generations, fallbacks;
    static Duration generatedBudget, fallbackBudget;
    static void require(boolean pass, String why) { if (!pass) throw new AssertionError(why); }
    static void consumeAllowance() {
        long start = System.nanoTime(), duration = TimeUnit.MILLISECONDS.toNanos(400);
        long remaining;
        while ((remaining = duration - (System.nanoTime() - start)) > 0) LockSupport.parkNanos(remaining);
    }
    public static void main(String[] args) {
        String mode = args[0];
        var local = new LocalModelClient() {
            public boolean available() {
                probes++;
                if (mode.equals("expired-probe")) consumeAllowance();
                return !mode.equals("unavailable");
            }
            public Reply generate(String question, Duration budget, G2FastResult.TokenSink sink) {
                generations++; generatedBudget = budget;
                return new Reply("local-answer", "synthetic-local", 1L);
            }
        };
        var fallback = new FallbackLlmClient() {
            public String answer(String question, Duration budget) {
                fallbacks++; fallbackBudget = budget;
                return "fallback-answer";
            }
            public String modelName() { return "synthetic-fallback"; }
        };
        Duration stageCap = Duration.ofMillis(mode.equals("zero-stage") ? 0 : mode.equals("negative-stage") ? -1 : 100);
        var config = new FastPathRouter.Config(false, false, !mode.equals("disabled"), true,
                stageCap, Duration.ZERO, Duration.ZERO);
        var router = new FastPathRouter(new FastPathCache(), local, fallback, config);
        var result = router.route(mode.equals("blank") ? " " : "synthetic-question", null, Duration.ofMillis(200));
        switch (mode) {
            case "expired-probe" -> {
                require(probes == 1, "exhaustion fixture must enter the liveness probe");
                require(generations == 0, "must not launch generation after liveness consumed the budget");
                require(fallbacks == 0, "must not launch fallback after budget exhaustion");
                require(result.route() == G2FastResult.Route.DEGRADED, "exhausted route must degrade");
                require(result.fallbackReason().contains("local_budget_skipped"), "report the skipped generation truthfully");
            }
            case "healthy" -> {
                require(probes == 1 && generations == 1 && fallbacks == 0, "healthy local routing changed");
                require(result.route() == G2FastResult.Route.LOCAL_MODEL, "local result lost");
                require(!generatedBudget.isZero() && !generatedBudget.isNegative(), "generation must receive positive allowance");
                require(generatedBudget.compareTo(Duration.ofMillis(100)) <= 0, "local slice exceeds stage cap");
            }
            case "unavailable", "disabled", "zero-stage", "negative-stage" -> {
                require(probes == (mode.equals("disabled") ? 0 : 1), "disabled provider must not be probed");
                require(generations == 0 && fallbacks == 1, "fallback contract changed");
                require(result.route() == G2FastResult.Route.FALLBACK_LLM, "usable fallback lost");
                require(!fallbackBudget.isZero() && !fallbackBudget.isNegative(), "fallback allowance must be positive");
                require(fallbackBudget.compareTo(Duration.ofMillis(200)) <= 0, "fallback received a renewed allowance");
            }
            case "blank" -> require(probes == 0 && generations == 0 && fallbacks == 0
                    && result.route() == G2FastResult.Route.DEGRADED, "blank input must do no provider work");
            default -> throw new AssertionError("unknown fixture");
        }
        System.out.println("PASS " + mode);
    }
}
'''


class FastRouterDispatchBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.javac, cls.java = shutil.which("javac"), shutil.which("java")
        if not cls.javac or not cls.java:
            raise RuntimeError("JDK required: complete-router behavior NOT_RUN")
        cls.source_hashes = {source: hashlib.sha256(source.read_bytes()).hexdigest() for source in SOURCES}
        cls.temp = tempfile.TemporaryDirectory(prefix="fast-router-budget-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.folder = Path(cls.temp.name)
        files = {"TestDoubles.java": DOUBLES, "FastRouterBudgetProbe.java": PROBE,
                 "org/slf4j/Logger.java": "package org.slf4j; public interface Logger { default void info(String f,Object... a) {} }",
                 "org/slf4j/LoggerFactory.java": "package org.slf4j; public class LoggerFactory { public static Logger getLogger(Class<?> c) { return new Logger() {}; } }"}
        fixture_files = []
        for name, content in files.items():
            path = cls.folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            fixture_files.append(path)
        result = subprocess.run([cls.javac, "-encoding", "UTF-8", "-d", str(cls.folder),
                                 *map(str, SOURCES + fixture_files)], capture_output=True,
                                text=True, encoding="utf-8", timeout=45)
        if result.returncode:
            raise AssertionError("active complete router did not compile:\n" + result.stderr)

    def scenario(self, name):
        for source, expected in self.source_hashes.items():
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), expected, "source changed after compilation")
        result = subprocess.run([self.java, "-cp", str(self.folder),
                                 "com.example.lms.g2.fast.FastRouterBudgetProbe", name],
                                capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "PASS " + name)

    def test_expired_liveness_probe_cannot_admit_a_new_generation(self):
        self.scenario("expired-probe")

    def test_healthy_local_stage_receives_positive_capped_budget(self):
        self.scenario("healthy")

    def test_unavailable_local_stage_can_use_remaining_fallback_budget(self):
        self.scenario("unavailable")

    def test_disabled_local_stage_is_not_probed(self):
        self.scenario("disabled")

    def test_blank_input_does_no_work(self):
        self.scenario("blank")

    def test_zero_stage_cap_cannot_become_unlimited_generation(self):
        self.scenario("zero-stage")

    def test_negative_stage_cap_cannot_become_default_generation(self):
        self.scenario("negative-stage")


if __name__ == "__main__":
    unittest.main(verbosity=2)
